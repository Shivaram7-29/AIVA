"""Automated tests for Phase 2B Coding Round execution, grading & sanitization."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Callable, Optional
from unittest import mock

from fastapi.testclient import TestClient
import httpx

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import coding_bank  # noqa: E402
import coding_router  # noqa: E402
from coding_sandbox import Judge0Provider  # noqa: E402
import main  # noqa: E402


_LANG_CATALOG = [
    {"id": 113, "name": "Python (3.14)"},
    {"id": 91, "name": "Java (JDK 17.0.6)"},
    {"id": 105, "name": "C++ (GCC 14.1.0)"},
    {"id": 102, "name": "JavaScript (Node.js 22.08.0)"},
]


def _b64(text: Optional[str]) -> str:
    return base64.b64encode((text or "").encode("utf-8")).decode("ascii")


def _unb64(text: Optional[str]) -> str:
    if not text:
        return ""
    return base64.b64decode("".join(text.split())).decode("utf-8", errors="replace")


class ScriptedJudge0Mock:
    """Thread-safe Judge0 HTTP MockTransport recorder with programmable verdicts."""

    def __init__(self, resolver: Callable[[dict], dict]):
        self.resolver = resolver
        self.submissions: list[dict] = []
        self._tokens: dict[str, dict] = {}
        self._counter = 0
        self._lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/languages"):
            return httpx.Response(200, json=_LANG_CATALOG)

        if request.url.path.endswith("/submissions") and request.method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            req_record = {
                "language_id": body.get("language_id"),
                "source_code": _unb64(body.get("source_code")),
                "stdin": _unb64(body.get("stdin")),
                "expected_output": (
                    _unb64(body.get("expected_output"))
                    if "expected_output" in body
                    else None
                ),
            }
            if "compiler_options" in body:
                req_record["compiler_options"] = body["compiler_options"]
            with self._lock:
                self.submissions.append(req_record)
            decision = self.resolver(req_record)
            http_status = int(decision.get("http_status", 201))
            if http_status >= 400:
                return httpx.Response(http_status, json=decision.get("error_json", {"error": "mock error"}))

            with self._lock:
                self._counter += 1
                token = f"tok-{self._counter}"
                self._tokens[token] = decision
            return httpx.Response(201, json={"token": token})

        if "/submissions/" in request.url.path and request.method == "GET":
            token = request.url.path.split("/submissions/", 1)[1]
            with self._lock:
                decision = self._tokens.get(token, {})
            if decision.get("poll_http_status"):
                code = int(decision["poll_http_status"])
                return httpx.Response(code, json={"error": f"poll error {code}"})

            if decision.get("always_queued"):
                return httpx.Response(
                    200,
                    json={
                        "token": token,
                        "status": {"id": 1, "description": "In Queue"},
                        "stdout": None,
                        "stderr": None,
                        "compile_output": None,
                        "message": None,
                        "time": None,
                        "memory": None,
                    },
                )

            status_id = int(decision.get("status_id", 3))
            desc_map = {
                3: "Accepted",
                4: "Wrong Answer",
                5: "Time Limit Exceeded",
                6: "Compilation Error",
                11: "Runtime Error (NZEC)",
                13: "Internal Error",
            }
            stdout_val = decision.get("stdout", "")
            stderr_val = decision.get("stderr", "")
            compile_val = decision.get("compile_output", "")
            return httpx.Response(
                200,
                json={
                    "token": token,
                    "status": {"id": status_id, "description": desc_map.get(status_id, "Other")},
                    "stdout": _b64(stdout_val),
                    "stderr": _b64(stderr_val),
                    "compile_output": _b64(compile_val),
                    "message": _b64(decision.get("message", "")),
                    "time": decision.get("time", "0.015"),
                    "memory": decision.get("memory", 10240),
                    "exit_code": decision.get("exit_code", 0 if status_id == 3 else 1),
                    "exit_signal": decision.get("exit_signal"),
                },
            )

        return httpx.Response(404, json={"error": "unknown endpoint"})

    def make_provider(self, *, max_poll_wait: float = 15.0, base_url: Optional[str] = None) -> Judge0Provider:
        return Judge0Provider(
            base_url=base_url,
            http_client=httpx.Client(transport=httpx.MockTransport(self.handler)),
            max_retries=0,
            retry_base_delay=0.0,
            poll_interval_seconds=0.0,
            poll_timeout_seconds=max_poll_wait,
        )


def _solve_by_expected(req: dict) -> dict:
    """Default solver: maps marker comments in mock code to deterministic verdicts."""
    code = req["source_code"]
    expected = req.get("expected_output") or ""
    if "SOLVE_CE" in code:
        return {"status_id": 6, "compile_output": "SyntaxError: invalid token at line 1"}
    if "SOLVE_RE" in code:
        return {"status_id": 11, "stderr": f"ZeroDivisionError on stdin={req['stdin']!r}"}
    if "SOLVE_TLE" in code:
        return {"status_id": 5, "time": "2.001"}
    if "SOLVE_MLE" in code:
        return {"status_id": 11, "memory": 262144, "stderr": "MemoryError: out of memory"}
    if "SOLVE_WA" in code:
        return {"status_id": 3, "stdout": f"WRONG_OUT_FOR_{req['stdin']}\n"}
    if "SOLVE_OK" in code:
        return {"status_id": 3, "stdout": expected, "time": "0.012", "memory": 9400}
    return {"status_id": 3, "stdout": expected, "time": "0.020", "memory": 8192}


class CodingPhase2BExecutionTests(unittest.TestCase):
    def setUp(self):
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("JUDGE0_")}
        env_patcher = mock.patch.dict(os.environ, clean_env, clear=True)
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._coding_dir = os.path.join(self._tmp_dir.name, "coding")
        self._apt_dir = os.path.join(self._tmp_dir.name, "aptitude")
        os.makedirs(self._coding_dir, exist_ok=True)
        os.makedirs(self._apt_dir, exist_ok=True)
        self._orig_coding_dir = coding_router._CODING_ATTEMPTS_DIR
        self._orig_aptitude_dir = main._APTITUDE_ATTEMPTS_DIR
        self._orig_sandbox_provider = coding_router._sandbox_provider
        coding_router._CODING_ATTEMPTS_DIR = self._coding_dir
        main._APTITUDE_ATTEMPTS_DIR = self._apt_dir
        with coding_router._coding_storage_lock:
            coding_router._coding_session_active.clear()
            coding_router._coding_idempotency_keys.clear()
            coding_router._coding_exec_rate_history.clear()
            coding_router._coding_attempt_exec_locks.clear()
        self.api = TestClient(main.app)

    def tearDown(self):
        main._wait_for_aptitude_generations()
        with coding_router._coding_storage_lock:
            coding_router._coding_session_active.clear()
            coding_router._coding_idempotency_keys.clear()
            coding_router._coding_exec_rate_history.clear()
            coding_router._coding_attempt_exec_locks.clear()
        coding_router._sandbox_provider = self._orig_sandbox_provider
        coding_router._CODING_ATTEMPTS_DIR = self._orig_coding_dir
        main._APTITUDE_ATTEMPTS_DIR = self._orig_aptitude_dir
        self._tmp_dir.cleanup()

    def _start_attempt(self, session_id: str) -> dict:
        res = self.api.post("/coding/start", headers={"X-Client-Session": session_id})
        self.assertEqual(res.status_code, 200)
        return res.json()

    def test_run_samples_auto_saves_draft_and_handles_all_verdicts(self):
        mock_j0 = ScriptedJudge0Mock(_solve_by_expected)
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-samples")
        aid = attempt["attempt_id"]
        prob = attempt["problems"][0]
        pid = prob["id"]
        sample_count = len(prob["sample_test_cases"])

        # 1. Passing sample run auto-saves draft and executes ONLY visible sample cases
        ok_code = "print(input())  # SOLVE_OK"
        run_ok = self.api.post(
            f"/coding/{aid}/run",
            headers={"X-Client-Session": "phase2b-samples"},
            json={"problem_id": pid, "language": "python", "source_code": ok_code, "mode": "samples"},
        )
        self.assertEqual(run_ok.status_code, 200)
        body = run_ok.json()
        self.assertEqual(body["mode"], "samples")
        self.assertTrue(body["draft_saved"])
        self.assertTrue(body["all_passed"])
        self.assertEqual(body["overall_verdict"], "accepted")
        self.assertEqual(body["passed_count"], sample_count)
        self.assertEqual(body["total_count"], sample_count)
        self.assertEqual(len(mock_j0.submissions), sample_count)
        for case_res in body["results"]:
            self.assertFalse(case_res["is_hidden"])
            self.assertTrue(case_res["passed"])
            self.assertIn("input", case_res)
            self.assertIn("expected_output", case_res)
            self.assertIn("actual_output", case_res)

        # Draft persisted immediately, while question_submissions remains untouched by /run
        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-samples"}).json()
        self.assertEqual(restored["drafts"][pid]["python"], ok_code)
        self.assertEqual(restored["question_submissions"], {})

        # 2. Wrong answer, compilation error, runtime error, TLE, MLE
        for tag, expected_verdict in (
            ("SOLVE_WA", "wrong_answer"),
            ("SOLVE_CE", "compilation_error"),
            ("SOLVE_RE", "runtime_error"),
            ("SOLVE_TLE", "time_limit_exceeded"),
            ("SOLVE_MLE", "memory_limit_exceeded"),
        ):
            r = self.api.post(
                f"/coding/{aid}/run",
                headers={"X-Client-Session": "phase2b-samples"},
                json={"problem_id": pid, "language": "python", "source_code": f"# {tag}", "mode": "samples"},
            )
            self.assertEqual(r.status_code, 200)
            payload = r.json()
            self.assertFalse(payload["all_passed"])
            self.assertEqual(payload["overall_verdict"], expected_verdict)

    def test_custom_stdin_execution_output_truncation_and_validation(self):
        big_out = "X" * 24000

        def custom_resolver(req: dict) -> dict:
            return {
                "status_id": 3,
                "stdout": f"ECHO:{req['stdin']}|BIG:{big_out}",
                "stderr": "warn: sample stderr",
                "time": "0.025",
                "memory": 11264,
            }

        mock_j0 = ScriptedJudge0Mock(custom_resolver)
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-custom")
        aid = attempt["attempt_id"]
        pid = attempt["problems"][0]["id"]

        res = self.api.post(
            f"/coding/{aid}/run",
            headers={"X-Client-Session": "phase2b-custom"},
            json={
                "problem_id": pid,
                "language": "python",
                "source_code": "import sys\nprint(sys.stdin.read())",
                "mode": "custom",
                "custom_input": "hello\nworld\n",
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["mode"], "custom")
        self.assertTrue(data["draft_saved"])
        self.assertEqual(data["verdict"], "accepted")
        self.assertIn("ECHO:hello\nworld\n|BIG:", data["stdout"])
        self.assertTrue(data["stdout"].endswith("...[output truncated]"))
        self.assertLessEqual(len(data["stdout"].encode("utf-8")), coding_router.CODING_MAX_OUTPUT_BYTES + 64)
        self.assertEqual(data["stderr"], "warn: sample stderr")
        self.assertEqual(len(mock_j0.submissions), 1)
        self.assertIsNone(mock_j0.submissions[0]["expected_output"])

        # Custom execution must NOT create a verified question submission
        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-custom"}).json()
        self.assertEqual(restored["question_submissions"], {})

        # Validation rejects empty code, oversized custom_input, unknown mode & unknown problem
        empty_r = self.api.post(
            f"/coding/{aid}/run",
            headers={"X-Client-Session": "phase2b-custom"},
            json={"problem_id": pid, "language": "python", "source_code": "   \n ", "mode": "custom"},
        )
        self.assertEqual(empty_r.status_code, 400)

        huge_in_r = self.api.post(
            f"/coding/{aid}/run",
            headers={"X-Client-Session": "phase2b-custom"},
            json={
                "problem_id": pid,
                "language": "python",
                "source_code": "print(1)",
                "mode": "custom",
                "custom_input": "a" * (262144 + 5),
            },
        )
        self.assertEqual(huge_in_r.status_code, 400)

        bad_mode_r = self.api.post(
            f"/coding/{aid}/run",
            headers={"X-Client-Session": "phase2b-custom"},
            json={"problem_id": pid, "language": "python", "source_code": "print(1)", "mode": "hidden"},
        )
        self.assertEqual(bad_mode_r.status_code, 400)

    def test_four_language_execution_sends_exact_judge0_runtime_ids(self):
        mock_j0 = ScriptedJudge0Mock(
            lambda req: {"status_id": 3, "stdout": req.get("expected_output") or "ok"}
        )
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-langs")
        aid = attempt["attempt_id"]
        pid = attempt["problems"][0]["id"]

        expected_ids = {"python": 113, "java": 91, "cpp": 105, "javascript": 102}
        for lang, expected_id in expected_ids.items():
            before_len = len(mock_j0.submissions)
            r = self.api.post(
                f"/coding/{aid}/run",
                headers={"X-Client-Session": "phase2b-langs"},
                json={
                    "problem_id": pid,
                    "language": lang,
                    "source_code": f"// custom {lang} SOLVE_OK",
                    "mode": "custom",
                    "custom_input": "1 2\n",
                },
            )
            self.assertEqual(r.status_code, 200)
            recorded = mock_j0.submissions[before_len]
            self.assertEqual(recorded["language_id"], expected_id)
            if lang == "cpp":
                self.assertNotIn("compiler_options", recorded)

    def test_question_submit_partial_scoring_resubmit_and_hidden_sanitization(self):
        secret_stderr = "HIDDEN_ERR_SECRET_9912"
        secret_stdout = "HIDDEN_STDOUT_SECRET_7788"

        def scripted_grader(req: dict) -> dict:
            code = req["source_code"]
            if "PARTIAL_SOLN" in code:
                # Fail hidden cases (identified by hidden_set injected below) while passing samples + subset of hidden
                if req["stdin"] in hidden_set:
                    idx = hidden_inputs.index(req["stdin"])
                    if idx % 2 == 1:
                        return {
                            "status_id": 11,
                            "stdout": secret_stdout,
                            "stderr": secret_stderr,
                            "compile_output": "secret_compile_note",
                        }
                return {"status_id": 3, "stdout": req["expected_output"] or ""}
            return {"status_id": 3, "stdout": req["expected_output"] or ""}

        mock_j0 = ScriptedJudge0Mock(scripted_grader)
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-qsubmit")
        aid = attempt["attempt_id"]
        easy_prob = attempt["problems"][0]
        pid = easy_prob["id"]
        server_attempt = coding_router._load_coding_attempt(aid)
        server_easy = server_attempt["problems"][0]
        hidden_inputs = [c["input"] for c in server_easy["hidden_test_cases"]]
        hidden_set = set(hidden_inputs)
        hidden_expected = [c["expected_output"] for c in server_easy["hidden_test_cases"]]
        total_cases = len(server_easy["sample_test_cases"]) + len(server_easy["hidden_test_cases"])

        # 1. Partial submission (some cases pass, some fail)
        part_res = self.api.post(
            f"/coding/{aid}/questions/{pid}/submit",
            headers={"X-Client-Session": "phase2b-qsubmit"},
            json={"language": "python", "source_code": "# PARTIAL_SOLN"},
        )
        self.assertEqual(part_res.status_code, 200)
        part_data = part_res.json()
        self.assertEqual(part_data["total_test_cases"], total_cases)
        self.assertGreater(part_data["passed_test_cases"], 0)
        self.assertLess(part_data["passed_test_cases"], total_cases)
        self.assertEqual(part_data["evaluation_status"], "partially_solved")
        self.assertGreater(part_data["score"], 0)
        self.assertLess(part_data["score"], 20)

        # Hidden test cases must NEVER leak inputs, expected outputs, actual stdout, or stderr
        dumped = json.dumps(part_data)
        self.assertNotIn(secret_stderr, dumped)
        self.assertNotIn(secret_stdout, dumped)
        for hidden_in, hidden_exp in zip(hidden_inputs, hidden_expected):
            # Only verify unique hidden inputs not matching tiny sample tokens like "0"/"1"
            if len(hidden_in.strip()) >= 8 and hidden_in.strip() not in json.dumps(easy_prob):
                self.assertNotIn(hidden_in.strip(), dumped)
            if len(hidden_exp.strip()) >= 8 and hidden_exp.strip() not in json.dumps(easy_prob):
                self.assertNotIn(hidden_exp.strip(), dumped)
        for case_res in part_data["test_case_results"]:
            if case_res["is_hidden"]:
                self.assertNotIn("input", case_res)
                self.assertNotIn("expected_output", case_res)
                self.assertNotIn("actual_output", case_res)
                self.assertNotIn("stderr", case_res)
                self.assertNotIn("compile_output", case_res)

        # 2. Re-submit full solution -> updates stored verified score cleanly to 20/20
        full_res = self.api.post(
            f"/coding/{aid}/questions/{pid}/submit",
            headers={"X-Client-Session": "phase2b-qsubmit"},
            json={"language": "python", "source_code": "# FULL_SOLN SOLVE_OK"},
        )
        self.assertEqual(full_res.status_code, 200)
        full_data = full_res.json()
        self.assertEqual(full_data["evaluation_status"], "solved")
        self.assertEqual(full_data["overall_verdict"], "accepted")
        self.assertEqual(full_data["score"], 20)
        self.assertEqual(full_data["passed_test_cases"], total_cases)

        # Restoring attempt returns sanitized question_submissions with latest verified record
        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-qsubmit"}).json()
        self.assertEqual(restored["question_submissions"][pid]["score"], 20)
        self.assertNotIn(secret_stderr, json.dumps(restored))
        self.assertNotIn(secret_stdout, json.dumps(restored))

    def test_final_submit_reuses_verified_grades_drafts_and_marks_unattempted(self):
        exec_log: list[str] = []

        def graded_resolver(req: dict) -> dict:
            code = req["source_code"]
            exec_log.append(code)
            if "EASY_VERIFIED" in code or "MEDIUM_DRAFT" in code:
                return {"status_id": 3, "stdout": req["expected_output"] or ""}
            if "HARD_PASS" in code:
                return {"status_id": 3, "stdout": req["expected_output"] or ""}
            return {"status_id": 3, "stdout": "WRONG"}

        mock_j0 = ScriptedJudge0Mock(graded_resolver)
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-final")
        aid = attempt["attempt_id"]
        easy_id = attempt["problems"][0]["id"]
        med_id = attempt["problems"][1]["id"]
        hard_id = attempt["problems"][2]["id"]

        # Step 1: Individually submit Easy -> 20/20 verified
        q_sub = self.api.post(
            f"/coding/{aid}/questions/{easy_id}/submit",
            headers={"X-Client-Session": "phase2b-final"},
            json={"language": "python", "source_code": "# EASY_VERIFIED"},
        )
        self.assertEqual(q_sub.status_code, 200)
        self.assertEqual(q_sub.json()["score"], 20)

        # Step 2: Save modified Medium draft (WITHOUT clicking per-question submit)
        self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "phase2b-final"},
            json={"problem_id": med_id, "language": "cpp", "code": "// MEDIUM_DRAFT"},
        )

        # Step 3: Leave Hard completely untouched / boilerplate-only
        self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "phase2b-final"},
            json={
                "problem_id": hard_id,
                "language": "python",
                "code": attempt["problems"][2]["starter_code"]["python"],
            },
        )

        exec_log.clear()

        # Final submit: Easy reused (0 calls), Medium graded (30/30), Hard unattempted (0 calls -> 0)
        final_res = self.api.post(
            f"/coding/{aid}/submit",
            headers={"X-Client-Session": "phase2b-final"},
            json={"auto_submitted": False},
        )
        self.assertEqual(final_res.status_code, 200)
        data = final_res.json()

        self.assertEqual(data["status"], "submitted")
        self.assertFalse(data["provisional"])
        self.assertEqual(data["grading_status"], "completed")
        self.assertFalse(data["grading_unavailable"])
        self.assertEqual(data["score"], 50)
        self.assertEqual(data["total_points"], 100)
        self.assertEqual(data["solved_count"], 2)
        self.assertEqual(data["partially_solved_count"], 0)
        self.assertEqual(data["attempted_count"], 0)
        self.assertEqual(data["unattempted_count"], 1)

        summaries = {item["problem_id"]: item for item in data["problem_summaries"]}
        self.assertEqual(summaries[easy_id]["evaluation_status"], "solved")
        self.assertEqual(summaries[easy_id]["score"], 20)
        self.assertEqual(summaries[med_id]["evaluation_status"], "solved")
        self.assertEqual(summaries[med_id]["score"], 30)
        self.assertEqual(summaries[hard_id]["evaluation_status"], "unattempted")
        self.assertEqual(summaries[hard_id]["score"], 0)

        # Verify Easy verified code was NOT re-executed and Medium draft WAS executed
        self.assertTrue(any("MEDIUM_DRAFT" in code for code in exec_log))
        self.assertFalse(any("EASY_VERIFIED" in code for code in exec_log))

        # Verify locked state rejects further /run, /questions/submit, /draft, /submit with 409
        for method_call in (
            lambda: self.api.post(
                f"/coding/{aid}/run",
                headers={"X-Client-Session": "phase2b-final"},
                json={"problem_id": easy_id, "language": "python", "source_code": "print(1)"},
            ),
            lambda: self.api.post(
                f"/coding/{aid}/questions/{med_id}/submit",
                headers={"X-Client-Session": "phase2b-final"},
                json={"language": "python", "source_code": "print(1)"},
            ),
            lambda: self.api.post(
                f"/coding/{aid}/submit",
                headers={"X-Client-Session": "phase2b-final"},
                json={},
            ),
        ):
            self.assertEqual(method_call().status_code, 409)

        # GET returns identical locked final scorecard
        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-final"})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["score"], 50)
        self.assertFalse(restored.json()["provisional"])

    def test_judge0_502_503_429_and_timeout_failures_preserve_state_and_never_fake_accept(self):
        attempt = self._start_attempt("phase2b-outage")
        aid = attempt["attempt_id"]
        easy_id = attempt["problems"][0]["id"]
        med_id = attempt["problems"][1]["id"]

        # First verify Easy while Judge0 is healthy
        healthy_j0 = ScriptedJudge0Mock(
            lambda req: {"status_id": 3, "stdout": req.get("expected_output") or ""}
        )
        coding_router._sandbox_provider = healthy_j0.make_provider()
        ok_sub = self.api.post(
            f"/coding/{aid}/questions/{easy_id}/submit",
            headers={"X-Client-Session": "phase2b-outage"},
            json={"language": "python", "source_code": "# VALID_EASY"},
        )
        self.assertEqual(ok_sub.status_code, 200)
        self.assertEqual(ok_sub.json()["score"], 20)

        # Now test HTTP 502, 503, 429, and polling timeout on /run and /questions/{id}/submit
        for err_kwargs, expected_http in (
            ({"http_status": 502, "error_json": {"error": "Bad Gateway"}}, 503),
            ({"http_status": 503, "error_json": {"error": "Service Unavailable"}}, 503),
            ({"http_status": 429, "error_json": {"error": "Rate limit"}}, 429),
            ({"always_queued": True}, 503),
        ):
            failing_j0 = ScriptedJudge0Mock(lambda req, k=err_kwargs: dict(k))
            coding_router._sandbox_provider = failing_j0.make_provider(max_poll_wait=0.0)

            run_fail = self.api.post(
                f"/coding/{aid}/run",
                headers={"X-Client-Session": "phase2b-outage"},
                json={"problem_id": med_id, "language": "javascript", "source_code": "console.log(1);"},
            )
            self.assertEqual(run_fail.status_code, expected_http)
            self.assertNotEqual(run_fail.json().get("overall_verdict"), "accepted")

            q_fail = self.api.post(
                f"/coding/{aid}/questions/{med_id}/submit",
                headers={"X-Client-Session": "phase2b-outage"},
                json={"language": "javascript", "source_code": "console.log(2);"},
            )
            self.assertEqual(q_fail.status_code, expected_http)

            # Verify Easy verified submission & saved Medium draft were preserved intact!
            restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-outage"}).json()
            self.assertEqual(restored["question_submissions"][easy_id]["score"], 20)
            self.assertEqual(restored["drafts"][med_id]["javascript"], "console.log(2);")

        # Finally test Judge0 502 outage during final POST /submit with unverified Medium draft
        bad_gw = ScriptedJudge0Mock(lambda req: {"http_status": 502, "error_json": {"error": "CF 502"}})
        coding_router._sandbox_provider = bad_gw.make_provider()
        final_outage = self.api.post(
            f"/coding/{aid}/submit",
            headers={"X-Client-Session": "phase2b-outage"},
            json={},
        )
        self.assertEqual(final_outage.status_code, 200)
        out = final_outage.json()
        self.assertEqual(out["status"], "submitted")
        self.assertTrue(out["provisional"])
        self.assertEqual(out["grading_status"], "pending_execution")
        self.assertTrue(out["grading_unavailable"])
        self.assertIsNone(out["score"])  # NEVER fake 0 marks for Judge0 downtime
        self.assertEqual(out["pending_count"], 1)
        summaries = {s["problem_id"]: s for s in out["problem_summaries"]}
        self.assertEqual(summaries[easy_id]["score"], 20)  # Verified score retained!
        self.assertEqual(summaries[med_id]["evaluation_status"], "pending_execution")
        self.assertIsNone(summaries[med_id]["score"])

    def test_ownership_expiry_and_rate_limit_enforcement(self):
        mock_j0 = ScriptedJudge0Mock(
            lambda req: {"status_id": 3, "stdout": req.get("expected_output") or ""}
        )
        coding_router._sandbox_provider = mock_j0.make_provider()

        fake_now = [4_000_000.0]

        def clock():
            return fake_now[0]

        with mock.patch("coding_router.time.time", side_effect=clock):
            attempt = self._start_attempt("phase2b-owner")
            aid = attempt["attempt_id"]
            pid = attempt["problems"][0]["id"]

            # Wrong session blocked (403)
            self.assertEqual(
                self.api.post(
                    f"/coding/{aid}/run",
                    headers={"X-Client-Session": "intruder"},
                    json={"problem_id": pid, "language": "python", "source_code": "print(1)"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.api.post(
                    f"/coding/{aid}/questions/{pid}/submit",
                    headers={"X-Client-Session": "intruder"},
                    json={"language": "python", "source_code": "print(1)"},
                ).status_code,
                403,
            )

            # Burst exceeding CODING_EXEC_RATE_LIMIT_MAX triggers HTTP 429 without invoking Judge0
            mock_j0.submissions.clear()
            for idx in range(coding_router.CODING_EXEC_RATE_LIMIT_MAX):
                r = self.api.post(
                    f"/coding/{aid}/run",
                    headers={"X-Client-Session": "phase2b-owner"},
                    json={
                        "problem_id": pid,
                        "language": "python",
                        "source_code": f"print({idx})",
                        "mode": "custom",
                        "custom_input": "x",
                    },
                )
                self.assertEqual(r.status_code, 200)
            count_before_limit = len(mock_j0.submissions)
            limited = self.api.post(
                f"/coding/{aid}/run",
                headers={"X-Client-Session": "phase2b-owner"},
                json={
                    "problem_id": pid,
                    "language": "python",
                    "source_code": "print('blocked')",
                    "mode": "custom",
                },
            )
            self.assertEqual(limited.status_code, 429)
            self.assertEqual(len(mock_j0.submissions), count_before_limit)

            # Advance clock past 90-minute expiry -> /run auto-finalizes & returns 409
            fake_now[0] += 5500.0
            expired_run = self.api.post(
                f"/coding/{aid}/run",
                headers={"X-Client-Session": "phase2b-owner"},
                json={"problem_id": pid, "language": "python", "source_code": "print(99)"},
            )
            self.assertEqual(expired_run.status_code, 409)
            restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-owner"}).json()
            self.assertEqual(restored["status"], "auto_submitted")

    def test_concurrent_question_submit_and_final_submit_thread_safety(self):
        mock_j0 = ScriptedJudge0Mock(
            lambda req: {"status_id": 3, "stdout": req.get("expected_output") or ""}
        )
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-concurrent")
        aid = attempt["attempt_id"]
        p0 = attempt["problems"][0]["id"]
        p1 = attempt["problems"][1]["id"]

        # Parallel individual submissions + parallel final submit calls
        def submit_p0():
            return self.api.post(
                f"/coding/{aid}/questions/{p0}/submit",
                headers={"X-Client-Session": "phase2b-concurrent"},
                json={"language": "python", "source_code": "# p0 SOLVE_OK"},
            ).status_code

        def submit_p1():
            return self.api.post(
                f"/coding/{aid}/questions/{p1}/submit",
                headers={"X-Client-Session": "phase2b-concurrent"},
                json={"language": "java", "source_code": "// p1 SOLVE_OK"},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f0 = pool.submit(submit_p0)
            f1 = pool.submit(submit_p1)
            s0, s1 = f0.result(), f1.result()

        self.assertEqual((s0, s1), (200, 200))

        def submit_final():
            return self.api.post(
                f"/coding/{aid}/submit",
                headers={"X-Client-Session": "phase2b-concurrent"},
                json={},
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            finals = [f.result() for f in [pool.submit(submit_final) for _ in range(3)]]

        statuses = sorted(r.status_code for r in finals)
        self.assertEqual(statuses, [200, 409, 409])
        winner = next(r.json() for r in finals if r.status_code == 200)
        self.assertEqual(winner["score"], 50)
        self.assertFalse(winner["provisional"])
        self.assertEqual(winner["grading_status"], "completed")

    def test_fix1_pending_grading_retry_recovers_without_unlocking_code_and_handles_concurrency(self):
        phase = {"mode": "fail_med_and_hard"}

        def outage_then_recover(req: dict) -> dict:
            code = req["source_code"]
            if phase["mode"] == "fail_med_and_hard":
                if "MED_SOLN" in code or "HARD_SOLN" in code:
                    return {"http_status": 503, "error_json": {"error": "Judge0 down"}}
            elif phase["mode"] == "fail_hard_only":
                if "HARD_SOLN" in code:
                    return {"http_status": 503, "error_json": {"error": "Judge0 hard outage"}}
            return {"status_id": 3, "stdout": req.get("expected_output") or ""}

        mock_j0 = ScriptedJudge0Mock(outage_then_recover)
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-fix1")
        aid = attempt["attempt_id"]
        easy_id = attempt["problems"][0]["id"]
        med_id = attempt["problems"][1]["id"]
        hard_id = attempt["problems"][2]["id"]

        # Verify Easy immediately while service is up (20/20)
        self.assertEqual(
            self.api.post(
                f"/coding/{aid}/questions/{easy_id}/submit",
                headers={"X-Client-Session": "phase2b-fix1"},
                json={"language": "python", "source_code": "# EASY_SOLN"},
            ).status_code,
            200,
        )
        # Save Medium (30) and Hard (50) drafts
        for pid, code in ((med_id, "# MED_SOLN"), (hard_id, "# HARD_SOLN")):
            self.api.patch(
                f"/coding/{aid}/draft",
                headers={"X-Client-Session": "phase2b-fix1"},
                json={"problem_id": pid, "language": "python", "code": code},
            )

        # Retry before assessment is submitted -> 409
        self.assertEqual(
            self.api.post(
                f"/coding/{aid}/retry-grading",
                headers={"X-Client-Session": "phase2b-fix1"},
            ).status_code,
            409,
        )

        # Final submit while Medium + Hard fail -> locked submitted state + pending_execution
        sub = self.api.post(
            f"/coding/{aid}/submit",
            headers={"X-Client-Session": "phase2b-fix1"},
            json={},
        )
        self.assertEqual(sub.status_code, 200)
        sub_data = sub.json()
        orig_submitted_at = sub_data["submitted_at"]
        self.assertEqual(sub_data["status"], "submitted")
        self.assertTrue(sub_data["provisional"])
        self.assertEqual(sub_data["grading_status"], "pending_execution")
        self.assertIsNone(sub_data["score"])

        # Retry endpoint rejects any draft/code modification payload (422) and non-owners (403)
        self.assertEqual(
            self.api.post(
                f"/coding/{aid}/retry-grading",
                headers={"X-Client-Session": "phase2b-fix1"},
                json={"drafts": {med_id: {"python": "# TAMPER"}}},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.api.post(
                f"/coding/{aid}/retry-grading",
                headers={"X-Client-Session": "intruder"},
            ).status_code,
            403,
        )

        # Retry 1: Medium succeeds, Hard still fails -> Medium verified score persisted cleanly
        phase["mode"] = "fail_hard_only"
        retry1 = self.api.post(
            f"/coding/{aid}/retry-grading",
            headers={"X-Client-Session": "phase2b-fix1"},
        )
        self.assertEqual(retry1.status_code, 200)
        r1_data = retry1.json()
        self.assertEqual(r1_data["submitted_at"], orig_submitted_at)
        self.assertEqual(r1_data["grading_status"], "pending_execution")
        self.assertIsNone(r1_data["score"])
        r1_map = {s["problem_id"]: s for s in r1_data["problem_summaries"]}
        self.assertEqual(r1_map[easy_id]["score"], 20)
        self.assertEqual(r1_map[med_id]["score"], 30)
        self.assertEqual(r1_map[hard_id]["evaluation_status"], "pending_execution")

        # Retry 2 (concurrent retries once Judge0 recovers): only Hard is graded, winner=200, losers=409
        phase["mode"] = "healthy"
        mock_j0.submissions.clear()

        def do_retry():
            return self.api.post(
                f"/coding/{aid}/retry-grading",
                headers={"X-Client-Session": "phase2b-fix1"},
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            retries = [f.result() for f in [pool.submit(do_retry) for _ in range(3)]]

        self.assertEqual(sorted(r.status_code for r in retries), [200, 409, 409])
        completed = next(r.json() for r in retries if r.status_code == 200)
        self.assertFalse(completed["provisional"])
        self.assertEqual(completed["grading_status"], "completed")
        self.assertEqual(completed["score"], 100)
        self.assertEqual(completed["submitted_at"], orig_submitted_at)
        self.assertEqual(completed["drafts"][med_id]["python"], "# MED_SOLN")
        self.assertTrue(all("HARD_SOLN" in s["source_code"] for s in mock_j0.submissions))

        # Subsequent retry after completion -> 409 Conflict
        self.assertEqual(
            self.api.post(
                f"/coding/{aid}/retry-grading",
                headers={"X-Client-Session": "phase2b-fix1"},
            ).status_code,
            409,
        )

    def test_fix2_score_integrity_cleared_reverted_changed_and_language_switch(self):
        def grader(req: dict) -> dict:
            if "PASS_CODE" in req["source_code"]:
                return {"status_id": 3, "stdout": req.get("expected_output") or ""}
            return {"status_id": 3, "stdout": "WRONG_OUT"}

        mock_j0 = ScriptedJudge0Mock(grader)
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-fix2")
        aid = attempt["attempt_id"]
        p0 = attempt["problems"][0]
        p1 = attempt["problems"][1]
        p2 = attempt["problems"][2]

        # Verify all 3 in python initially (100 pts total)
        for p in (p0, p1, p2):
            r = self.api.post(
                f"/coding/{aid}/questions/{p['id']}/submit",
                headers={"X-Client-Session": "phase2b-fix2"},
                json={"language": "python", "source_code": "# PASS_CODE"},
            )
            self.assertEqual(r.status_code, 200)

        # Case A: Clear p0 draft -> verified score invalidated immediately and scores 0 on submit
        self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "phase2b-fix2"},
            json={"problem_id": p0["id"], "language": "python", "code": "   "},
        )
        # Case B: Revert p1 draft back to starter boilerplate -> invalidated and scores 0 on submit
        self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "phase2b-fix2"},
            json={"problem_id": p1["id"], "language": "python", "code": p1["starter_code"]["python"]},
        )

        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-fix2"}).json()
        self.assertNotIn(p0["id"], restored["question_submissions"])
        self.assertNotIn(p1["id"], restored["question_submissions"])
        self.assertIn(p2["id"], restored["question_submissions"])

        # Case C: Inline drafts on final submit switches p2 to wrong C++ code -> MUST NOT reuse Python 50 pts!
        final_res = self.api.post(
            f"/coding/{aid}/submit",
            headers={"X-Client-Session": "phase2b-fix2"},
            json={
                "drafts": {
                    p2["id"]: {
                        "python": "# PASS_CODE",
                        "cpp": "// WRONG_CPP_SUBMISSION",
                    }
                }
            },
        )
        self.assertEqual(final_res.status_code, 200)
        final = final_res.json()
        self.assertEqual(final["grading_status"], "completed")
        self.assertEqual(final["score"], 0)
        summaries = {s["problem_id"]: s for s in final["problem_summaries"]}
        self.assertEqual(summaries[p0["id"]]["evaluation_status"], "unattempted")
        self.assertEqual(summaries[p1["id"]]["evaluation_status"], "unattempted")
        self.assertEqual(summaries[p2["id"]]["selected_language"], "cpp")
        self.assertEqual(summaries[p2["id"]]["evaluation_status"], "attempted")
        self.assertEqual(summaries[p2["id"]]["score"], 0)

    def test_fix3_concurrent_question_submit_reverse_order_and_patch_draft_race(self):
        # 3A: Simulate two concurrent /questions/{id}/submit arriving seq=1 then seq=2,
        # forcing req1 (seq=1) to enter _use_attempt_exec_lock AFTER req2 (seq=2) finishes.
        mock_j0 = ScriptedJudge0Mock(
            lambda req: {"status_id": 3, "stdout": req.get("expected_output") or ""}
        )
        coding_router._sandbox_provider = mock_j0.make_provider()

        attempt = self._start_attempt("phase2b-fix3a")
        aid = attempt["attempt_id"]
        pid = attempt["problems"][0]["id"]

        orig_lock_cm = coding_router._use_attempt_exec_lock
        req1_paused = threading.Event()
        req2_finished = threading.Event()
        gate_lock = threading.Lock()
        first_caller = {"seen": False}

        import contextlib

        @contextlib.contextmanager
        def reverse_order_lock(target_id: str):
            is_first = False
            if target_id == aid:
                with gate_lock:
                    if not first_caller["seen"]:
                        first_caller["seen"] = True
                        is_first = True
            if is_first:
                req1_paused.set()
                req2_finished.wait(timeout=5.0)
            with orig_lock_cm(target_id):
                yield

        results: dict[str, tuple[int, dict]] = {}

        def run_req1():
            results["req1"] = (
                lambda r: (r.status_code, r.json())
            )(
                self.api.post(
                    f"/coding/{aid}/questions/{pid}/submit",
                    headers={"X-Client-Session": "phase2b-fix3a"},
                    json={"language": "python", "source_code": "# OLD_V1"},
                )
            )

        with mock.patch("coding_router._use_attempt_exec_lock", side_effect=reverse_order_lock):
            t1 = threading.Thread(target=run_req1)
            t1.start()
            self.assertTrue(req1_paused.wait(timeout=5.0))
            req2_res = self.api.post(
                f"/coding/{aid}/questions/{pid}/submit",
                headers={"X-Client-Session": "phase2b-fix3a"},
                json={"language": "python", "source_code": "# NEW_V2"},
            )
            req2_finished.set()
            t1.join(timeout=5.0)

        self.assertEqual(req2_res.status_code, 200)
        self.assertEqual(results["req1"][0], 409)
        self.assertFalse(any("OLD_V1" in s["source_code"] for s in mock_j0.submissions))
        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-fix3a"}).json()
        self.assertEqual(restored["drafts"][pid]["python"], "# NEW_V2")
        self.assertEqual(restored["question_submissions"][pid]["submitted_code"], "# NEW_V2")

        # 3B: Concurrent PATCH /draft arriving while /questions/{id}/submit is inside Judge0
        attempt_b = self._start_attempt("phase2b-fix3b")
        aid_b = attempt_b["attempt_id"]
        pid_b = attempt_b["problems"][0]["id"]
        in_judge0 = threading.Event()
        patch_done = threading.Event()

        def paused_solver(req: dict) -> dict:
            if "SLOW_V1" in req["source_code"] and not in_judge0.is_set():
                in_judge0.set()
                patch_done.wait(timeout=5.0)
            return {"status_id": 3, "stdout": req.get("expected_output") or ""}

        coding_router._sandbox_provider = ScriptedJudge0Mock(paused_solver).make_provider()
        slow_res: dict[str, int] = {}

        def run_slow_submit():
            slow_res["status"] = self.api.post(
                f"/coding/{aid_b}/questions/{pid_b}/submit",
                headers={"X-Client-Session": "phase2b-fix3b"},
                json={"language": "python", "source_code": "# SLOW_V1"},
            ).status_code

        t_slow = threading.Thread(target=run_slow_submit)
        t_slow.start()
        self.assertTrue(in_judge0.wait(timeout=5.0))

        patch_r = self.api.patch(
            f"/coding/{aid_b}/draft",
            headers={"X-Client-Session": "phase2b-fix3b"},
            json={"problem_id": pid_b, "language": "python", "code": "# PATCH_V2"},
        )
        self.assertEqual(patch_r.status_code, 200)
        patch_done.set()
        t_slow.join(timeout=5.0)

        self.assertEqual(slow_res["status"], 409)
        restored_b = self.api.get(f"/coding/{aid_b}", headers={"X-Client-Session": "phase2b-fix3b"}).json()
        self.assertEqual(restored_b["drafts"][pid_b]["python"], "# PATCH_V2")
        self.assertEqual(restored_b["question_submissions"], {})

    def test_fix4_rechecks_expiry_after_waiting_on_exec_lock(self):
        fake_now = [5_000_000.0]

        def clock():
            return fake_now[0]

        in_exec = threading.Event()
        allow_finish = threading.Event()
        events_log: list[tuple[str, Optional[str]]] = []

        def barrier_solver(req: dict) -> dict:
            events_log.append((req["source_code"], req.get("expected_output")))
            if "HOLDER_REQ" in req["source_code"] and not in_exec.is_set():
                in_exec.set()
                allow_finish.wait(timeout=5.0)
            return {"status_id": 3, "stdout": req.get("expected_output") or ""}

        coding_router._sandbox_provider = ScriptedJudge0Mock(barrier_solver).make_provider()

        orig_lock_cm = coding_router._use_attempt_exec_lock
        waiter_entered = threading.Event()

        import contextlib

        @contextlib.contextmanager
        def tracking_lock(target_id: str):
            if in_exec.is_set():
                waiter_entered.set()
            with orig_lock_cm(target_id):
                yield

        # 4A: POST /run waiting on exec_lock across expiry -> 409, never runs custom stdin, auto-finalizes
        with mock.patch("coding_router.time.time", side_effect=clock):
            attempt = self._start_attempt("phase2b-fix4a")
            aid = attempt["attempt_id"]
            p0 = attempt["problems"][0]["id"]
            p1 = attempt["problems"][1]["id"]

            holder_out: dict[str, int] = {}
            waiter_out: dict[str, int] = {}

            def run_holder():
                holder_out["status"] = self.api.post(
                    f"/coding/{aid}/run",
                    headers={"X-Client-Session": "phase2b-fix4a"},
                    json={
                        "problem_id": p0,
                        "language": "python",
                        "source_code": "# HOLDER_REQ",
                        "mode": "custom",
                        "custom_input": "a",
                    },
                ).status_code

            def run_waiter():
                waiter_out["status"] = self.api.post(
                    f"/coding/{aid}/run",
                    headers={"X-Client-Session": "phase2b-fix4a"},
                    json={
                        "problem_id": p1,
                        "language": "python",
                        "source_code": "# LATE_CUSTOM_WAITER",
                        "mode": "custom",
                        "custom_input": "custom_after_wait",
                    },
                ).status_code

            with mock.patch("coding_router._use_attempt_exec_lock", side_effect=tracking_lock):
                t_hold = threading.Thread(target=run_holder)
                t_hold.start()
                self.assertTrue(in_exec.wait(timeout=5.0))

                t_wait = threading.Thread(target=run_waiter)
                t_wait.start()
                self.assertTrue(waiter_entered.wait(timeout=5.0))

                fake_now[0] += 5500.0
                allow_finish.set()
                t_hold.join(timeout=5.0)
                t_wait.join(timeout=5.0)

        self.assertEqual(holder_out["status"], 200)
        self.assertEqual(waiter_out["status"], 409)
        # Custom waiter must NEVER execute custom stdin (expected_output=None for custom mode)
        self.assertFalse(
            any(code == "# LATE_CUSTOM_WAITER" and exp is None for code, exp in events_log)
        )
        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "phase2b-fix4a"}).json()
        self.assertEqual(restored["status"], "auto_submitted")
        self.assertTrue(restored["timed_out"])

        # 4B: POST /questions/{id}/submit waiting on exec_lock across expiry -> 409 & auto-finalizes
        fake_now[0] = 5_100_000.0
        in_exec.clear()
        allow_finish.clear()
        waiter_entered.clear()
        with mock.patch("coding_router.time.time", side_effect=clock):
            attempt_b = self._start_attempt("phase2b-fix4b")
            aid_b = attempt_b["attempt_id"]
            b_p0 = attempt_b["problems"][0]["id"]
            b_p1 = attempt_b["problems"][1]["id"]
            b_out: dict[str, int] = {}

            def run_q_waiter():
                b_out["q_waiter"] = self.api.post(
                    f"/coding/{aid_b}/questions/{b_p1}/submit",
                    headers={"X-Client-Session": "phase2b-fix4b"},
                    json={"language": "python", "source_code": "# LATE_Q_WAITER"},
                ).status_code

            def run_b_holder():
                b_out["holder"] = self.api.post(
                    f"/coding/{aid_b}/run",
                    headers={"X-Client-Session": "phase2b-fix4b"},
                    json={
                        "problem_id": b_p0,
                        "language": "python",
                        "source_code": "# HOLDER_REQ",
                        "mode": "custom",
                        "custom_input": "x",
                    },
                ).status_code

            with mock.patch("coding_router._use_attempt_exec_lock", side_effect=tracking_lock):
                th = threading.Thread(target=run_b_holder)
                th.start()
                self.assertTrue(in_exec.wait(timeout=5.0))
                tw = threading.Thread(target=run_q_waiter)
                tw.start()
                self.assertTrue(waiter_entered.wait(timeout=5.0))
                fake_now[0] += 5500.0
                allow_finish.set()
                th.join(timeout=5.0)
                tw.join(timeout=5.0)

        self.assertEqual(b_out["holder"], 200)
        self.assertEqual(b_out["q_waiter"], 409)
        restored_b = self.api.get(f"/coding/{aid_b}", headers={"X-Client-Session": "phase2b-fix4b"}).json()
        self.assertEqual(restored_b["status"], "auto_submitted")

    def test_fix5_in_memory_map_cleanup_and_active_lock_retention(self):
        fake_now = [6_000_000.0]

        def clock():
            return fake_now[0]

        lock_entered = threading.Event()
        lock_release = threading.Event()

        def slow_custom(req: dict) -> dict:
            if "HOLD_LOCK" in req["source_code"]:
                lock_entered.set()
                lock_release.wait(timeout=5.0)
            return {"status_id": 3, "stdout": "ok"}

        coding_router._sandbox_provider = ScriptedJudge0Mock(slow_custom).make_provider()

        with mock.patch("coding_router.time.time", side_effect=clock):
            res = self.api.post(
                "/coding/start",
                headers={"X-Client-Session": "phase2b-fix5", "X-Idempotency-Key": "idem-fix5-1"},
            )
            self.assertEqual(res.status_code, 200)
            aid = res.json()["attempt_id"]
            pid = res.json()["problems"][0]["id"]
            self.assertIn("idem-fix5-1", coding_router._coding_idempotency_keys)

            # Verify lock entry stays present with users>=1 while running, then auto-evicts at users==0
            holder_status: dict[str, int] = {}

            def run_hold():
                holder_status["code"] = self.api.post(
                    f"/coding/{aid}/run",
                    headers={"X-Client-Session": "phase2b-fix5"},
                    json={
                        "problem_id": pid,
                        "language": "python",
                        "source_code": "# HOLD_LOCK",
                        "mode": "custom",
                        "custom_input": "x",
                    },
                ).status_code

            t = threading.Thread(target=run_hold)
            t.start()
            self.assertTrue(lock_entered.wait(timeout=5.0))
            with coding_router._coding_storage_lock:
                self.assertIn(aid, coding_router._coding_attempt_exec_locks)
                self.assertGreaterEqual(coding_router._coding_attempt_exec_locks[aid].users, 1)
            lock_release.set()
            t.join(timeout=5.0)
            self.assertEqual(holder_status["code"], 200)
            self.assertEqual(len(coding_router._coding_attempt_exec_locks), 0)

            # Old rate history pruned cleanly when window elapses and empty bucket removed
            self.assertIn("phase2b-fix5", coding_router._coding_exec_rate_history)
            fake_now[0] += coding_router.CODING_EXEC_RATE_LIMIT_WINDOW_SECONDS + 10.0

            # Seed an unrelated stale expired idempotency key and finalize current attempt
            with coding_router._coding_storage_lock:
                coding_router._coding_idempotency_keys["very-old-idem"] = (1000.0, "deadbeef1234")

            final = self.api.post(
                f"/coding/{aid}/submit",
                headers={"X-Client-Session": "phase2b-fix5"},
                json={},
            )
            self.assertEqual(final.status_code, 200)
            self.assertNotIn("idem-fix5-1", coding_router._coding_idempotency_keys)
            self.assertNotIn("very-old-idem", coding_router._coding_idempotency_keys)
            self.assertNotIn("phase2b-fix5", coding_router._coding_exec_rate_history)
            self.assertEqual(len(coding_router._coding_attempt_exec_locks), 0)


if __name__ == "__main__":
    unittest.main()

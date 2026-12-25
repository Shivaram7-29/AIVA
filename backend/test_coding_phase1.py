"""Automated tests for Phase 1 Coding Round problem bank and Judge0 CE sandbox provider."""

from __future__ import annotations

import base64
import copy
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import httpx

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import coding_bank  # noqa: E402
import coding_sandbox  # noqa: E402


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


class CodingBankTests(unittest.TestCase):
    def test_bank_has_exact_9_problems_and_balanced_difficulty_distribution(self):
        bank = coding_bank.load_coding_bank()
        problems = bank["problems"]
        self.assertEqual(len(problems), 9)

        diff_counts = {"Easy": 0, "Medium": 0, "Hard": 0}
        ids = set()
        topics = set()

        for prob in problems:
            ids.add(prob["id"])
            diff_counts[prob["difficulty"]] += 1
            topics.add(prob["topic"])
            self.assertEqual(
                set(prob["starter_code"].keys()),
                {"python", "java", "cpp", "javascript"},
            )
            self.assertGreaterEqual(len(prob["sample_test_cases"]), 2)
            self.assertGreaterEqual(len(prob["hidden_test_cases"]), 5)
            self.assertLessEqual(len(prob["hidden_test_cases"]), 8)

        self.assertEqual(len(ids), 9)
        self.assertEqual(diff_counts, {"Easy": 3, "Medium": 3, "Hard": 3})
        self.assertGreaterEqual(len(topics), 6)
        self.assertEqual(
            Path(coding_bank.DEFAULT_CODING_BANK_PATH).resolve(),
            (BACKEND_DIR / "coding_bank.json").resolve(),
        )
        first_unique = coding_bank.get_problem("first-unique-character")
        self.assertIn("import java.util.*;", first_unique["starter_code"]["java"])

    def test_public_payload_never_exposes_hidden_tests_or_reference_solutions(self):
        public_list = coding_bank.list_public_problems()
        self.assertEqual(len(public_list), 9)
        for item in public_list:
            self.assertNotIn("hidden_test_cases", item)
            self.assertNotIn("reference_solutions", item)
            self.assertGreaterEqual(item["hidden_test_count"], 5)
            self.assertEqual(
                item["total_test_count"],
                len(item["sample_test_cases"]) + item["hidden_test_count"],
            )

        easy_only = coding_bank.list_public_problems(difficulty="Easy")
        self.assertEqual(len(easy_only), 3)
        self.assertTrue(all(p["difficulty"] == "Easy" for p in easy_only))

    def test_validator_rejects_missing_hidden_cases_or_languages(self):
        bank = copy.deepcopy(coding_bank.load_coding_bank())
        broken = copy.deepcopy(bank)
        broken["problems"][0]["hidden_test_cases"] = broken["problems"][0]["hidden_test_cases"][:2]
        with self.assertRaises(coding_bank.CodingBankError):
            coding_bank.validate_coding_bank(broken)

        broken2 = copy.deepcopy(bank)
        del broken2["problems"][1]["starter_code"]["cpp"]
        with self.assertRaises(coding_bank.CodingBankError):
            coding_bank.validate_coding_bank(broken2)

        with self.assertRaises(coding_bank.CodingBankError):
            coding_bank.get_problem("non-existent-problem")

    def test_all_bank_reference_solutions_match_all_visible_and_hidden_expected_outputs(self):
        """Static QA check verifying coding_bank.json test cases match curated reference code."""
        bank = coding_bank.load_coding_bank()
        for prob in bank["problems"]:
            cases = coding_bank.get_problem_test_cases(prob["id"], include_hidden=True)
            py_code = prob["reference_solutions"]["python"]
            for case in cases:
                proc = subprocess.run(
                    [sys.executable, "-c", py_code],
                    input=case["input"],
                    text=True,
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=f"{prob['id']} failed: {proc.stderr}")
                self.assertEqual(
                    coding_sandbox.normalize_output(proc.stdout),
                    coding_sandbox.normalize_output(case["expected_output"]),
                    msg=f"Mismatch on {prob['id']} case #{case['index']}",
                )


_MODERN_JUDGE0_CATALOG = [
    {"id": 113, "name": "Python (3.14)", "is_archived": False},
    {"id": 91, "name": "Java (JDK 17.0.6)", "is_archived": False},
    {"id": 105, "name": "C++ (GCC 14.1.0)", "is_archived": False},
    {"id": 102, "name": "JavaScript (Node.js 22.08.0)", "is_archived": False},
    {"id": 70, "name": "Python (2.7.17)", "is_archived": False},
    {"id": 63, "name": "JavaScript (Node.js 12.14.0)", "is_archived": False},
    {"id": 52, "name": "C++ (GCC 7.4.0)", "is_archived": False},
]


class Judge0ProviderTests(unittest.TestCase):
    def setUp(self):
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("JUDGE0_")}
        patcher = mock.patch.dict(os.environ, clean_env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_provider(self, handler, *, serve_default_languages: bool = True, **kwargs):
        def wrapped(request: httpx.Request) -> httpx.Response:
            if serve_default_languages and request.method == "GET" and request.url.path.endswith("/languages"):
                return httpx.Response(200, json=_MODERN_JUDGE0_CATALOG)
            return handler(request)

        transport = httpx.MockTransport(wrapped)
        client = httpx.Client(transport=transport)
        return coding_sandbox.Judge0Provider(
            http_client=client,
            poll_interval_seconds=0.0,
            retry_base_delay=0.0,
            **kwargs,
        )

    def test_default_official_public_endpoint_and_modern_languages(self):
        clean_env = {k: v for k, v in os.environ.items() if k not in ("JUDGE0_BASE_URL", "JUDGE0_API_URL", "JUDGE0_API_KEY")}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            provider = self._make_provider(lambda req: httpx.Response(200, json=[]))
        self.assertEqual(provider.base_url, "https://api.onlinecompiler.io/api/judge0")
        self.assertEqual(provider.api_key, "")
        self.assertEqual(provider.max_concurrent_executions, 3)
        self.assertEqual(provider.resolve_language_id("python"), 113)
        self.assertEqual(provider.resolve_language_id("java"), 91)
        self.assertEqual(provider.resolve_language_id("cpp"), 105)
        self.assertEqual(provider.resolve_language_id("javascript"), 102)

        verified = provider.verify_languages()
        self.assertEqual(verified["python"]["name"], "Python (3.14)")
        self.assertEqual(verified["java"]["name"], "Java (JDK 17.0.6)")
        self.assertEqual(verified["cpp"]["compiler_options"], "-std=c++17")
        self.assertEqual(verified["javascript"]["name"], "JavaScript (Node.js 22.08.0)")

        with self.assertRaises(coding_sandbox.SandboxValidationError):
            provider.resolve_language_id("ruby")

    def test_rejects_missing_archived_or_incompatible_language_versions(self):
        # 1. Missing configured ID -> fails rather than silently switching to another runtime
        missing_provider = self._make_provider(
            lambda _req: httpx.Response(
                200,
                json=[
                    {"id": 91, "name": "Java (JDK 17.0.6)", "is_archived": False},
                    {"id": 105, "name": "C++ (GCC 14.1.0)", "is_archived": False},
                    {"id": 102, "name": "JavaScript (Node.js 22.08.0)", "is_archived": False},
                    {"id": 70, "name": "Python (2.7.17)", "is_archived": False},
                ],
            ),
            serve_default_languages=False,
        )
        with self.assertRaises(coding_sandbox.SandboxUnavailableError):
            missing_provider.execute("print(1)", "python")

        # 2. Archived ID rejected cleanly
        archived_catalog = [
            dict(item, is_archived=(item["id"] == 91))
            for item in _MODERN_JUDGE0_CATALOG
        ]
        archived_provider = self._make_provider(
            lambda _req: httpx.Response(200, json=archived_catalog),
            serve_default_languages=False,
        )
        with self.assertRaises(coding_sandbox.SandboxUnavailableError):
            archived_provider.verify_languages()

        # 3. Override pointing to incompatible runtime (Node.js 12 or Python 2.7) must raise, not run silently
        with mock.patch.dict(os.environ, {"JUDGE0_LANG_ID_JAVASCRIPT": "63"}):
            incompat_provider = self._make_provider(lambda _req: httpx.Response(500))
            with self.assertRaises(coding_sandbox.SandboxUnavailableError):
                incompat_provider.execute("console.log(1)", "javascript")

        # 4. Valid override (e.g. GCC 9.2.0 ID 54 for C++ with -std=c++17 compiler_options) succeeds cleanly
        with mock.patch.dict(os.environ, {"JUDGE0_LANG_ID_CPP": "54"}):
            gcc9_catalog = list(_MODERN_JUDGE0_CATALOG) + [
                {"id": 54, "name": "C++ (GCC 9.2.0)", "is_archived": False}
            ]
            captured_bodies = []

            def cpp_override_handler(req: httpx.Request) -> httpx.Response:
                if req.url.path.endswith("/languages"):
                    return httpx.Response(200, json=gcc9_catalog)
                if req.method == "POST":
                    captured_bodies.append(json.loads(req.content.decode("utf-8")))
                    return httpx.Response(201, json={"token": "tok-cpp"})
                return httpx.Response(
                    200,
                    json={"token": "tok-cpp", "status": {"id": 3, "description": "Accepted"}, "stdout": _b64("ok")},
                )

            valid_override = self._make_provider(
                cpp_override_handler,
                serve_default_languages=False,
                base_url="https://ce.judge0.com",
            )
            out = valid_override.execute("int main(){return 0;}", "cpp", expected_output="ok")
            self.assertTrue(out["passed"])
            self.assertEqual(captured_bodies[0]["language_id"], 54)
            self.assertEqual(captured_bodies[0]["compiler_options"], "-std=c++17")

        # 5. Live OnlineCompiler.io modern catalog passes with default IDs (no env override needed)
        online_catalog = [
            {"id": 113, "name": "Python (3.14)"},
            {"id": 91, "name": "Java (OpenJDK 25)"},
            {"id": 105, "name": "C++ (GCC 15)"},
            {"id": 102, "name": "JavaScript (Node.js 24)"},
        ]
        oc_provider = self._make_provider(
            lambda _req: httpx.Response(200, json=online_catalog),
            serve_default_languages=False,
        )
        oc_verified = oc_provider.verify_languages()
        self.assertEqual(oc_verified["python"]["id"], 113)
        self.assertEqual(oc_verified["java"]["name"], "Java (OpenJDK 25)")
        self.assertEqual(oc_verified["cpp"]["name"], "C++ (GCC 15)")
        self.assertEqual(oc_verified["javascript"]["name"], "JavaScript (Node.js 24)")

        # 6. Old OpenJDK 11 is still rejected cleanly
        old_java_catalog = [
            dict(item, name="Java (OpenJDK 11)") if item["id"] == 91 else item
            for item in online_catalog
        ]
        with mock.patch.dict(os.environ, {"JUDGE0_LANG_ID_PYTHON": "113"}):
            old_java_provider = self._make_provider(
                lambda _req: httpx.Response(200, json=old_java_catalog),
                serve_default_languages=False,
            )
            with self.assertRaises(coding_sandbox.SandboxUnavailableError):
                old_java_provider.verify_languages()

    def test_submission_uses_base64_and_polls_async_until_accepted(self):
        seen_requests = []
        poll_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal poll_count
            seen_requests.append((request.method, str(request.url)))

            if request.method == "POST" and request.url.path.endswith("/submissions"):
                self.assertEqual(request.url.params.get("base64_encoded"), "true")
                self.assertEqual(request.url.params.get("wait"), "false")
                body = json.loads(request.content.decode("utf-8"))
                self.assertEqual(base64.b64decode(body["source_code"]).decode("utf-8"), "print('hi')\n")
                self.assertEqual(base64.b64decode(body["stdin"]).decode("utf-8"), "42\n")
                self.assertEqual(base64.b64decode(body["expected_output"]).decode("utf-8"), "hi")
                self.assertEqual(body["language_id"], 113)
                return httpx.Response(201, json={"token": "tok-123"})

            if request.method == "GET" and request.url.path.endswith("/submissions/tok-123"):
                self.assertEqual(request.url.params.get("base64_encoded"), "true")
                poll_count += 1
                if poll_count == 1:
                    return httpx.Response(200, json={"token": "tok-123", "status": {"id": 1, "description": "In Queue"}})
                if poll_count == 2:
                    return httpx.Response(200, json={"token": "tok-123", "status": {"id": 2, "description": "Processing"}})
                return httpx.Response(
                    200,
                    json={
                        "token": "tok-123",
                        "status": {"id": 3, "description": "Accepted"},
                        "stdout": _b64("hi\n"),
                        "stderr": None,
                        "compile_output": None,
                        "message": None,
                        "time": "0.018",
                        "memory": 9420,
                        "exit_code": 0,
                        "exit_signal": None,
                    },
                )
            return httpx.Response(404, json={"error": "unexpected"})

        provider = self._make_provider(handler)
        result = provider.execute("print('hi')\n", "python", "42\n", expected_output="hi")
        self.assertEqual(poll_count, 3)
        self.assertTrue(result["passed"])
        self.assertEqual(result["verdict"], "accepted")
        self.assertEqual(result["stdout"], "hi\n")
        self.assertEqual(result["time_ms"], 18)
        self.assertEqual(result["memory_kb"], 9420)

    def test_normalizes_all_required_execution_statuses(self):
        cases = [
            (
                "Wrong Answer",
                {"status": {"id": 4, "description": "Wrong Answer"}, "stdout": _b64("99")},
                "wrong_answer",
                False,
            ),
            (
                "Time Limit Exceeded",
                {"status": {"id": 5, "description": "Time Limit Exceeded"}},
                "time_limit_exceeded",
                False,
            ),
            (
                "Compilation Error",
                {
                    "status": {"id": 6, "description": "Compilation Error"},
                    "compile_output": _b64("Main.java:5: error: ';' expected"),
                },
                "compilation_error",
                False,
            ),
            (
                "Runtime Error",
                {
                    "status": {"id": 11, "description": "Runtime Error (NZEC)"},
                    "stderr": _b64("ZeroDivisionError: division by zero"),
                },
                "runtime_error",
                False,
            ),
            (
                "Memory Limit Exceeded via SIGKILL",
                {
                    "status": {"id": 12, "description": "Runtime Error (Other)"},
                    "exit_signal": 9,
                    "memory": 262140,
                },
                "memory_limit_exceeded",
                False,
            ),
            (
                "Memory Limit Exceeded via stderr",
                {
                    "status": {"id": 11, "description": "Runtime Error (NZEC)"},
                    "stderr": _b64("MemoryError\n"),
                },
                "memory_limit_exceeded",
                False,
            ),
        ]

        for label, raw_payload, expected_verdict, expected_passed in cases:
            with self.subTest(label=label):
                out = coding_sandbox.normalize_judge0_result(raw_payload, memory_limit_kb=262144)
                self.assertEqual(out["verdict"], expected_verdict)
                self.assertEqual(out["passed"], expected_passed)

        with self.assertRaises(coding_sandbox.SandboxUnavailableError):
            coding_sandbox.normalize_judge0_result({"status": {"id": 13, "description": "Internal Error"}})

    def test_handles_network_errors_queue_overload_and_transient_retries(self):
        # 1. Persistent queue overload (503) -> SandboxOverloadError
        attempts = 0

        def queue_full_handler(_req):
            nonlocal attempts
            attempts += 1
            return httpx.Response(503, json={"error": "queue is full"})

        overload_provider = self._make_provider(queue_full_handler, max_retries=2)
        with self.assertRaises(coding_sandbox.SandboxOverloadError):
            overload_provider.execute("print(1)", "python")
        self.assertEqual(attempts, 3)

        # 2. Recoverable transient 503 followed by success
        retry_calls = 0

        def recovering_handler(req: httpx.Request) -> httpx.Response:
            nonlocal retry_calls
            retry_calls += 1
            if retry_calls == 1:
                return httpx.Response(503, json={"error": "queue is full"})
            if req.method == "POST":
                return httpx.Response(201, json={"token": "tok-ok"})
            return httpx.Response(200, json={"token": "tok-ok", "status": {"id": 3, "description": "Accepted"}, "stdout": _b64("1")})

        recovering_provider = self._make_provider(recovering_handler, max_retries=2)
        res = recovering_provider.execute("print(1)", "python", expected_output="1")
        self.assertTrue(res["passed"])

        # 3. Network failure on submission -> SandboxUnavailableError
        def network_fail(req):
            raise httpx.ConnectError("DNS lookup failed", request=req)

        net_provider = self._make_provider(network_fail, max_retries=1, verify_languages_on_use=False)
        with self.assertRaises(coding_sandbox.SandboxUnavailableError):
            net_provider.execute("print(1)", "python")

        net_lang_provider = self._make_provider(network_fail, max_retries=0, serve_default_languages=False)
        with self.assertRaises(coding_sandbox.SandboxUnavailableError):
            net_lang_provider.verify_languages()

        # 4. Rate limit -> SandboxRateLimitError
        rate_provider = self._make_provider(lambda _r: httpx.Response(429, json={"error": "rate limit"}), max_retries=0)
        with self.assertRaises(coding_sandbox.SandboxRateLimitError):
            rate_provider.execute("print(1)", "python")

        # 5. Polling timeout while stuck in queue -> SandboxOverloadError
        def stuck_queue_handler(req: httpx.Request) -> httpx.Response:
            if req.method == "POST":
                return httpx.Response(201, json={"token": "tok-stuck"})
            return httpx.Response(200, json={"token": "tok-stuck", "status": {"id": 1, "description": "In Queue"}})

        stuck_provider = self._make_provider(stuck_queue_handler, poll_timeout_seconds=0.0)
        with self.assertRaises(coding_sandbox.SandboxOverloadError):
            stuck_provider.execute("print(1)", "python")

    def test_evaluate_test_cases_hides_secret_inputs_and_short_circuits_compile_errors(self):
        cases = coding_bank.get_problem_test_cases("pair-sum-target", include_hidden=True)
        submission_count = 0

        # Fail the first hidden test case to confirm hidden outputs stay redacted
        def mixed_handler(req: httpx.Request) -> httpx.Response:
            nonlocal submission_count
            if req.method == "POST":
                submission_count += 1
                idx = submission_count
                return httpx.Response(201, json={"token": f"tok-{idx}"})
            tok_idx = int(req.url.path.rsplit("-", 1)[-1])
            if tok_idx == 3:
                return httpx.Response(
                    200,
                    json={
                        "token": f"tok-{tok_idx}",
                        "status": {"id": 4, "description": "Wrong Answer"},
                        "stdout": _b64("9 9"),
                        "time": "0.025",
                        "memory": 12000,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "token": f"tok-{tok_idx}",
                    "status": {"id": 3, "description": "Accepted"},
                    "stdout": _b64(cases[tok_idx - 1]["expected_output"]),
                    "time": "0.015",
                    "memory": 10000,
                },
            )

        provider = self._make_provider(mixed_handler)
        summary = provider.evaluate_test_cases("print('0 1')", "python", cases)
        self.assertEqual(summary["total_count"], len(cases))
        self.assertEqual(summary["visible_passed"], 2)
        self.assertEqual(summary["hidden_passed"], len(cases) - 3)
        self.assertEqual(summary["overall_verdict"], "wrong_answer")
        self.assertEqual(summary["max_time_ms"], 25)
        self.assertEqual(summary["max_memory_kb"], 12000)

        for item in summary["results"]:
            if item["is_hidden"]:
                self.assertNotIn("input", item)
                self.assertNotIn("expected_output", item)
                self.assertNotIn("actual_output", item)
                self.assertNotIn("stderr", item)
            else:
                self.assertIn("input", item)
                self.assertIn("expected_output", item)
                self.assertIn("actual_output", item)

        # Compilation error short-circuit test
        ce_posts = 0

        def ce_handler(req: httpx.Request) -> httpx.Response:
            nonlocal ce_posts
            if req.method == "POST":
                ce_posts += 1
                return httpx.Response(201, json={"token": "tok-ce"})
            return httpx.Response(
                200,
                json={
                    "token": "tok-ce",
                    "status": {"id": 6, "description": "Compilation Error"},
                    "compile_output": _b64("syntax error"),
                },
            )

        ce_provider = self._make_provider(ce_handler)
        ce_summary = ce_provider.evaluate_test_cases("bad syntax", "cpp", cases)
        self.assertEqual(ce_posts, 1)
        self.assertEqual(ce_summary["overall_verdict"], "compilation_error")
        self.assertEqual(ce_summary["passed_count"], 0)
        self.assertEqual(ce_summary["compile_error"], "syntax error")

    def test_validation_guards_block_empty_or_oversized_inputs(self):
        provider = self._make_provider(lambda _r: httpx.Response(500))
        with self.assertRaises(coding_sandbox.SandboxValidationError):
            provider.execute("   ", "python")
        with self.assertRaises(coding_sandbox.SandboxValidationError):
            provider.execute("x" * (coding_sandbox.MAX_SOURCE_CODE_BYTES + 1), "python")

    def test_env_base_url_and_x_auth_token_header_behavior(self):
        seen_headers: list[tuple[str, str, Optional[str]]] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen_headers.append((req.method, req.url.path, req.headers.get("X-Auth-Token")))
            if req.url.path.endswith("/languages"):
                return httpx.Response(200, json=_MODERN_JUDGE0_CATALOG)
            if req.method == "POST":
                return httpx.Response(201, json={"token": "tok-auth"})
            return httpx.Response(
                200,
                json={"token": "tok-auth", "status": {"id": 3, "description": "Accepted"}, "stdout": _b64("ok")},
            )

        with mock.patch.dict(
            os.environ,
            {
                "JUDGE0_BASE_URL": "https://custom.judge0.example/api/judge0/",
                "JUDGE0_API_KEY": "dummy-header-token-value",
            },
        ):
            provider = coding_sandbox.Judge0Provider(
                http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                poll_interval_seconds=0.0,
                retry_base_delay=0.0,
            )
            self.assertEqual(provider.base_url, "https://custom.judge0.example/api/judge0")
            out = provider.execute("print('ok')", "python", expected_output="ok")
            self.assertTrue(out["passed"])

        self.assertTrue(len(seen_headers) >= 3)
        for _method, _path, tok in seen_headers:
            self.assertEqual(tok, "dummy-header-token-value")

        # When JUDGE0_API_KEY is unset, X-Auth-Token header is omitted cleanly
        seen_headers.clear()
        clean_env = {k: v for k, v in os.environ.items() if k != "JUDGE0_API_KEY"}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            no_key_provider = coding_sandbox.Judge0Provider(
                http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                poll_interval_seconds=0.0,
                retry_base_delay=0.0,
            )
            out2 = no_key_provider.execute("print('ok')", "python", expected_output="ok")
            self.assertTrue(out2["passed"])
        for _method, _path, tok in seen_headers:
            self.assertIsNone(tok)

    def test_concurrency_capped_to_at_most_three_simultaneous_runs(self):
        import threading
        import time as _time
        from concurrent.futures import ThreadPoolExecutor

        lock = threading.Lock()
        active = 0
        max_active = 0

        def handler(req: httpx.Request) -> httpx.Response:
            nonlocal active, max_active
            if req.url.path.endswith("/languages"):
                return httpx.Response(200, json=_MODERN_JUDGE0_CATALOG)
            if req.method == "POST":
                with lock:
                    active += 1
                    if active > max_active:
                        max_active = active
                _time.sleep(0.03)
                return httpx.Response(201, json={"token": "tok-c"})
            with lock:
                active -= 1
            return httpx.Response(
                200,
                json={"token": "tok-c", "status": {"id": 3, "description": "Accepted"}, "stdout": _b64("ok")},
            )

        provider = coding_sandbox.Judge0Provider(
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
            poll_interval_seconds=0.0,
            retry_base_delay=0.0,
            verify_languages_on_use=False,
            max_concurrent_executions=9,  # Must still clamp <= 3
        )
        self.assertEqual(provider.max_concurrent_executions, 3)

        with ThreadPoolExecutor(max_workers=9) as pool:
            results = list(pool.map(lambda _i: provider.execute("print('ok')", "python", expected_output="ok"), range(9)))

        self.assertEqual(len(results), 9)
        self.assertTrue(all(r["passed"] for r in results))
        self.assertLessEqual(max_active, 3)
        self.assertEqual(active, 0)

    def test_strips_raw_html_and_redacts_api_key_in_upstream_errors(self):
        html_with_title = (
            "<!DOCTYPE html><html><head><title>502 Bad Gateway | Proxy</title></head>"
            "<body><h1>Bad Gateway</h1><script>alert(1)</script></body></html>"
        )
        html_no_title = "<!DOCTYPE html><html><body><div>Downstream outage</div></body></html>"

        p_title = self._make_provider(
            lambda _r: httpx.Response(502, text=html_with_title, headers={"content-type": "text/html"}),
            max_retries=0,
        )
        with self.assertRaises(coding_sandbox.SandboxUnavailableError) as ctx1:
            p_title.execute("print(1)", "python")
        self.assertNotIn("<!DOCTYPE", ctx1.exception.detail)
        self.assertNotIn("<html", ctx1.exception.detail.lower())
        self.assertIn("502 Bad Gateway | Proxy", ctx1.exception.detail)

        p_notitle = self._make_provider(
            lambda _r: httpx.Response(503, text=html_no_title, headers={"content-type": "text/html"}),
            max_retries=0,
        )
        with self.assertRaises(coding_sandbox.SandboxOverloadError) as ctx2:
            p_notitle.execute("print(1)", "python")
        self.assertNotIn("<!DOCTYPE", ctx2.exception.detail)
        self.assertNotIn("<div", ctx2.exception.detail.lower())

        p_200_html = self._make_provider(
            lambda _r: httpx.Response(200, text=html_with_title, headers={"content-type": "text/html"}),
            max_retries=0,
        )
        with self.assertRaises(coding_sandbox.SandboxUnavailableError) as ctx3:
            p_200_html.execute("print(1)", "python")
        self.assertNotIn("<!DOCTYPE", ctx3.exception.detail)

        p_key_echo = self._make_provider(
            lambda _r: httpx.Response(429, json={"error": "Rejected key dummy-secret-value-123"}),
            max_retries=0,
            api_key="dummy-secret-value-123",
        )
        with self.assertRaises(coding_sandbox.SandboxRateLimitError) as ctx4:
            p_key_echo.execute("print(1)", "python")
        self.assertNotIn("dummy-secret-value-123", ctx4.exception.detail)
        self.assertIn("[redacted]", ctx4.exception.detail)

    def test_omits_compiler_options_for_onlinecompiler_but_keeps_for_judge0_ce(self):
        captured: list[dict] = []

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("/languages"):
                return httpx.Response(200, json=_MODERN_JUDGE0_CATALOG)
            if req.method == "POST":
                captured.append(json.loads(req.content.decode("utf-8")))
                return httpx.Response(201, json={"token": "tok-opt"})
            return httpx.Response(
                200,
                json={"token": "tok-opt", "status": {"id": 3, "description": "Accepted"}, "stdout": _b64("ok")},
            )

        oc_provider = self._make_provider(handler, base_url="https://api.onlinecompiler.io/api/judge0")
        oc_res = oc_provider.execute("int main(){return 0;}", "cpp", expected_output="ok")
        self.assertTrue(oc_res["passed"])
        self.assertNotIn("compiler_options", captured[-1])

        oc_apex_provider = self._make_provider(handler, base_url="https://onlinecompiler.io/api/judge0")
        oc_apex_provider.execute("int main(){return 0;}", "cpp", expected_output="ok")
        self.assertNotIn("compiler_options", captured[-1])

        ce_provider = self._make_provider(handler, base_url="https://ce.judge0.com")
        ce_res = ce_provider.execute("int main(){return 0;}", "cpp", expected_output="ok")
        self.assertTrue(ce_res["passed"])
        self.assertEqual(captured[-1].get("compiler_options"), "-std=c++17")

        lookalike_provider = self._make_provider(handler, base_url="https://notonlinecompiler.io/api/judge0")
        lookalike_provider.execute("int main(){return 0;}", "cpp", expected_output="ok")
        self.assertEqual(captured[-1].get("compiler_options"), "-std=c++17")


if __name__ == "__main__":
    unittest.main()

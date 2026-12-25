"""Automated tests for Phase 2A Coding Round attempt lifecycle, timing, persistence & security."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import coding_bank  # noqa: E402
import coding_router  # noqa: E402
from coding_sandbox import Judge0Provider  # noqa: E402
import main  # noqa: E402


def _offline_unavailable_provider() -> Judge0Provider:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/languages"):
            return httpx.Response(
                200,
                json=[
                    {"id": 113, "name": "Python (3.14)"},
                    {"id": 91, "name": "Java (JDK 17.0.6)"},
                    {"id": 105, "name": "C++ (GCC 14.1.0)"},
                    {"id": 102, "name": "JavaScript (Node.js 22.08.0)"},
                ],
            )
        return httpx.Response(503, json={"error": "Offline hermetic mock: Judge0 unavailable"})

    return Judge0Provider(
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
        retry_base_delay=0.0,
        poll_interval_seconds=0.0,
    )


class CodingPhase2ALifecycleTests(unittest.TestCase):
    def setUp(self):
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
        coding_router._sandbox_provider = _offline_unavailable_provider()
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

    def test_start_selects_balanced_100pt_assessment_and_hides_secrets(self):
        res = self.api.post("/coding/start", headers={"X-Client-Session": "student-1"})
        self.assertEqual(res.status_code, 200)
        data = res.json()

        self.assertEqual(data["status"], "in_progress")
        self.assertEqual(data["total_problems"], 3)
        self.assertEqual(data["total_points"], 100)
        self.assertEqual(data["duration_seconds"], 5400)
        self.assertGreater(data["remaining_seconds"], 5390)
        self.assertEqual(set(data["supported_languages"]), {"python", "java", "cpp", "javascript"})

        problems = data["problems"]
        self.assertEqual(len(problems), 3)
        self.assertEqual([p["difficulty"] for p in problems], ["Easy", "Medium", "Hard"])
        self.assertEqual([p["points"] for p in problems], [20, 30, 50])
        self.assertEqual(len({p["id"] for p in problems}), 3)

        # Public payload must never leak hidden test cases or reference solutions
        raw_text = json.dumps(data)
        self.assertNotIn("hidden_test_cases", raw_text)
        self.assertNotIn("reference_solutions", raw_text)
        for p in problems:
            self.assertNotIn("hidden_test_cases", p)
            self.assertNotIn("reference_solutions", p)
            self.assertEqual(set(p["starter_code"].keys()), {"python", "java", "cpp", "javascript"})
            self.assertGreaterEqual(p["hidden_test_count"], 5)

        # Persisted server-side snapshot must retain hidden test cases (and zero leftover .tmp files)
        files = os.listdir(self._coding_dir)
        self.assertEqual(files, [f"{data['attempt_id']}.json"])
        stored = coding_router._load_coding_attempt(data["attempt_id"])
        self.assertEqual(stored["client_session"], "student-1")
        for server_prob in stored["problems"]:
            self.assertGreaterEqual(len(server_prob["hidden_test_cases"]), 5)
            self.assertNotIn("reference_solutions", server_prob)

    def test_random_selection_varies_across_sessions(self):
        selected_tuples = set()
        for idx in range(12):
            res = self.api.post("/coding/start", headers={"X-Client-Session": f"batch-{idx}"})
            self.assertEqual(res.status_code, 200)
            ids = tuple(p["id"] for p in res.json()["problems"])
            self.assertEqual(len(set(ids)), 3)
            selected_tuples.add(ids)
        self.assertGreater(len(selected_tuples), 1)

    def test_save_and_restore_drafts_for_all_four_languages(self):
        start = self.api.post("/coding/start", headers={"X-Client-Session": "coder-a"}).json()
        aid = start["attempt_id"]
        p0, p1, p2 = [p["id"] for p in start["problems"]]

        samples = {
            (p0, "python"): "print('py-solution')\n",
            (p0, "java"): "public class Main { public static void main(String[] a) {} }\n",
            (p1, "cpp"): "#include <iostream>\nint main(){return 0;}\n",
            (p2, "javascript"): "console.log('js-solution');\n",
        }
        for idx, ((pid, lang), code) in enumerate(samples.items()):
            patch = self.api.patch(
                f"/coding/{aid}/draft",
                headers={"X-Client-Session": "coder-a"},
                json={
                    "problem_id": pid,
                    "language": lang,
                    "code": code,
                    "selected_language": lang,
                    "current_index": min(2, idx),
                    # Extra tampered fields must be ignored cleanly
                    "expires_at": 9999999999,
                    "score": 100,
                },
            )
            self.assertEqual(patch.status_code, 200)

        restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "coder-a"}).json()
        self.assertEqual(restored["status"], "in_progress")
        self.assertEqual(restored["selected_language"], "javascript")
        self.assertEqual(restored["current_index"], 2)
        self.assertEqual(restored["drafts"][p0]["python"], samples[(p0, "python")])
        self.assertEqual(restored["drafts"][p0]["java"], samples[(p0, "java")])
        self.assertEqual(restored["drafts"][p1]["cpp"], samples[(p1, "cpp")])
        self.assertEqual(restored["drafts"][p2]["javascript"], samples[(p2, "javascript")])
        self.assertLessEqual(restored["remaining_seconds"], 5400)
        self.assertNotIn("hidden_test_cases", json.dumps(restored))

    def test_draft_validation_and_invalid_attempt_id_rejection(self):
        start = self.api.post("/coding/start", headers={"X-Client-Session": "val-user"}).json()
        aid = start["attempt_id"]
        valid_pid = start["problems"][0]["id"]
        unassigned_pid = next(
            p["id"]
            for p in coding_bank.load_coding_bank()["problems"]
            if p["id"] not in {x["id"] for x in start["problems"]}
        )

        # Invalid language
        bad_lang = self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "val-user"},
            json={"problem_id": valid_pid, "language": "ruby", "code": "puts 1"},
        )
        self.assertEqual(bad_lang.status_code, 400)

        # Unassigned problem ID
        bad_prob = self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "val-user"},
            json={"problem_id": unassigned_pid, "language": "python", "code": "print(1)"},
        )
        self.assertEqual(bad_prob.status_code, 400)

        # Oversized source code
        oversized = self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "val-user"},
            json={
                "problem_id": valid_pid,
                "language": "python",
                "code": "a" * (coding_router.MAX_SOURCE_CODE_BYTES + 1),
            },
        )
        self.assertEqual(oversized.status_code, 400)

        # Tampered / traversal attempt IDs
        self.assertEqual(self.api.get("/coding/bad").status_code, 400)
        self.assertEqual(self.api.get("/coding/bad$id1234").status_code, 400)
        self.assertIn(self.api.get("/coding/..%2F..%2Fsecret").status_code, (400, 404))
        with self.assertRaises(coding_router.HTTPException) as ctx:
            coding_router._coding_file_path("../secret")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(self.api.get("/coding/nonexistent123456").status_code, 404)

    def test_session_ownership_enforced(self):
        start = self.api.post("/coding/start", headers={"X-Client-Session": "owner-session"}).json()
        aid = start["attempt_id"]
        pid = start["problems"][0]["id"]

        for caller_headers in ({}, {"X-Client-Session": "other-session"}):
            self.assertEqual(self.api.get(f"/coding/{aid}", headers=caller_headers).status_code, 403)
            self.assertEqual(
                self.api.patch(
                    f"/coding/{aid}/draft",
                    headers=caller_headers,
                    json={"problem_id": pid, "language": "python", "code": "print(1)"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.api.post(f"/coding/{aid}/submit", headers=caller_headers, json={}).status_code,
                403,
            )

    def test_duplicate_start_protection_and_idempotency(self):
        h1 = {"X-Client-Session": "sess-dup", "X-Idempotency-Key": "click-1"}
        r1 = self.api.post("/coding/start", headers=h1)
        self.assertEqual(r1.status_code, 200)
        aid1 = r1.json()["attempt_id"]

        # Replaying identical idempotency key returns same attempt without duplicating files
        r1_replay = self.api.post("/coding/start", headers=h1)
        self.assertEqual(r1_replay.status_code, 200)
        self.assertEqual(r1_replay.json()["attempt_id"], aid1)
        self.assertEqual(len(os.listdir(self._coding_dir)), 1)

        # Distinct request without idempotency match while active returns 409 Conflict
        r_dup = self.api.post(
            "/coding/start",
            headers={"X-Client-Session": "sess-dup", "X-Idempotency-Key": "click-2"},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Independent student session is NEVER blocked (even if reusing idempotency key string)
        r_other = self.api.post(
            "/coding/start",
            headers={"X-Client-Session": "sess-other", "X-Idempotency-Key": "click-1"},
        )
        self.assertEqual(r_other.status_code, 200)
        self.assertNotEqual(r_other.json()["attempt_id"], aid1)

        # After submitting first attempt, sess-dup can cleanly start a fresh attempt
        sub = self.api.post(f"/coding/{aid1}/submit", headers={"X-Client-Session": "sess-dup"}, json={})
        self.assertEqual(sub.status_code, 200)
        r_after = self.api.post(
            "/coding/start",
            headers={"X-Client-Session": "sess-dup", "X-Idempotency-Key": "click-3"},
        )
        self.assertEqual(r_after.status_code, 200)
        self.assertNotEqual(r_after.json()["attempt_id"], aid1)

    def test_timer_expiry_rejects_drafts_auto_finalizes_and_blocks_late_code(self):
        fake_now = [1_000_000.0]

        def clock():
            return fake_now[0]

        with mock.patch("coding_router.time.time", side_effect=clock):
            start = self.api.post("/coding/start", headers={"X-Client-Session": "timed-user"}).json()
            aid = start["attempt_id"]
            p0 = start["problems"][0]["id"]

            # Save pre-expiry draft at +1200s (remaining should be 4200s)
            fake_now[0] += 1200.0
            ok_patch = self.api.patch(
                f"/coding/{aid}/draft",
                headers={"X-Client-Session": "timed-user"},
                json={"problem_id": p0, "language": "python", "code": "print('pre-expiry')"},
            )
            self.assertEqual(ok_patch.status_code, 200)
            self.assertEqual(ok_patch.json()["remaining_seconds"], 4200)

            # Advance past 90-minute deadline (+5401s total)
            fake_now[0] = 1_000_000.0 + 5401.0

            late_patch = self.api.patch(
                f"/coding/{aid}/draft",
                headers={"X-Client-Session": "timed-user"},
                json={"problem_id": p0, "language": "python", "code": "print('too-late')"},
            )
            self.assertEqual(late_patch.status_code, 409)

            # Attempting to submit after auto-finalization returns 409; GET restores auto-submitted result
            restored = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "timed-user"})
            self.assertEqual(restored.status_code, 200)
            res_data = restored.json()
            self.assertEqual(res_data["status"], "auto_submitted")
            self.assertTrue(res_data["auto_submitted"])
            self.assertTrue(res_data["timed_out"])
            self.assertTrue(res_data["provisional"])
            self.assertEqual(res_data["time_taken_seconds"], 5400)
            self.assertIsNone(res_data["score"])
            self.assertEqual(res_data["drafts"][p0]["python"], "print('pre-expiry')")

        # Also test past-grace submit payload ignoring late inline drafts
        fake_now[0] = 2_000_000.0
        with mock.patch("coding_router.time.time", side_effect=clock):
            s2 = self.api.post("/coding/start", headers={"X-Client-Session": "timed-user-2"}).json()
            aid2 = s2["attempt_id"]
            p2_0 = s2["problems"][0]["id"]
            self.api.patch(
                f"/coding/{aid2}/draft",
                headers={"X-Client-Session": "timed-user-2"},
                json={"problem_id": p2_0, "language": "python", "code": "print('valid')"},
            )
            fake_now[0] = 2_000_000.0 + 5430.0  # past 15s grace
            sub2 = self.api.post(
                f"/coding/{aid2}/submit",
                headers={"X-Client-Session": "timed-user-2"},
                json={"auto_submitted": False, "drafts": {p2_0: {"python": "print('cheated')"}}},
            )
            self.assertEqual(sub2.status_code, 200)
            self.assertTrue(sub2.json()["timed_out"])
            self.assertEqual(sub2.json()["drafts"][p2_0]["python"], "print('valid')")

    def test_provisional_submit_locks_attempt_and_blocks_duplicate_finalization(self):
        start = self.api.post("/coding/start", headers={"X-Client-Session": "sub-user"}).json()
        aid = start["attempt_id"]
        p0 = start["problems"][0]["id"]

        self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "sub-user"},
            json={"problem_id": p0, "language": "cpp", "code": "int main(){return 0;}"},
        )

        sub1 = self.api.post(
            f"/coding/{aid}/submit",
            headers={"X-Client-Session": "sub-user"},
            json={"auto_submitted": False},
        )
        self.assertEqual(sub1.status_code, 200)
        result = sub1.json()
        self.assertEqual(result["status"], "submitted")
        self.assertTrue(result["provisional"])
        self.assertEqual(result["grading_status"], "pending_execution")
        self.assertIsNone(result["score"])
        self.assertEqual(result["total_points"], 100)
        self.assertEqual(len(result["problem_summaries"]), 3)
        self.assertTrue(result["problem_summaries"][0]["has_saved_code"])
        self.assertEqual(result["problem_summaries"][0]["saved_languages"], ["cpp"])
        self.assertIsNone(result["problem_summaries"][0]["passed_test_cases"])
        self.assertNotIn("hidden_test_cases", json.dumps(result))
        self.assertNotIn("reference_solutions", json.dumps(result))

        # Duplicate submit and post-submit edits must fail with 409 Conflict
        sub2 = self.api.post(f"/coding/{aid}/submit", headers={"X-Client-Session": "sub-user"}, json={})
        self.assertEqual(sub2.status_code, 409)
        late_draft = self.api.patch(
            f"/coding/{aid}/draft",
            headers={"X-Client-Session": "sub-user"},
            json={"problem_id": p0, "language": "python", "code": "print(1)"},
        )
        self.assertEqual(late_draft.status_code, 409)

        # GET returns locked provisional result
        final_get = self.api.get(f"/coding/{aid}", headers={"X-Client-Session": "sub-user"}).json()
        self.assertEqual(final_get["status"], "submitted")
        self.assertTrue(final_get["provisional"])

    def test_restart_recovery_preserves_active_timer_and_finalizes_expired(self):
        fake_now = [3_000_000.0]

        def clock():
            return fake_now[0]

        with mock.patch("coding_router.time.time", side_effect=clock):
            active = self.api.post("/coding/start", headers={"X-Client-Session": "restart-active"}).json()
            active_id = active["attempt_id"]
            expired = self.api.post("/coding/start", headers={"X-Client-Session": "restart-expired"}).json()
            expired_id = expired["attempt_id"]

            # Seed an interrupted corrupt/incomplete attempt file on disk
            corrupt_id = "corruptcoding123"
            coding_router._save_coding_attempt(
                {
                    "attempt_id": corrupt_id,
                    "client_session": "restart-corrupt",
                    "status": "initializing",
                    "started_at": None,
                    "expires_at": None,
                    "problems": [],
                }
            )

            # Advance clock 2000s (active still has 3400s left; set expired past deadline to test startup finalize)
            exp_obj = coding_router._load_coding_attempt(expired_id)
            exp_obj["expires_at"] = 3_000_000.0 + 1500.0
            coding_router._save_coding_attempt(exp_obj)
            fake_now[0] = 3_000_000.0 + 2000.0

            # Clear in-memory tracking maps and trigger FastAPI lifespan startup
            with coding_router._coding_storage_lock:
                coding_router._coding_session_active.clear()
                coding_router._coding_idempotency_keys.clear()

            with TestClient(main.app) as restarted_api:
                # Active attempt retains exact remaining time (~3400s, NEVER reset to 5400s!)
                restored_active = restarted_api.get(
                    f"/coding/{active_id}", headers={"X-Client-Session": "restart-active"}
                )
                self.assertEqual(restored_active.status_code, 200)
                self.assertEqual(restored_active.json()["status"], "in_progress")
                self.assertEqual(restored_active.json()["remaining_seconds"], 3400)
                self.assertEqual(restored_active.json()["started_at"], active["started_at"])
                self.assertEqual(restored_active.json()["expires_at"], active["expires_at"])

                # Session duplicate protection remains intact across restart
                dup = restarted_api.post(
                    "/coding/start", headers={"X-Client-Session": "restart-active"}
                )
                self.assertEqual(dup.status_code, 409)

                # Expired attempt was finalized during startup recovery
                restored_exp = restarted_api.get(
                    f"/coding/{expired_id}", headers={"X-Client-Session": "restart-expired"}
                ).json()
                self.assertEqual(restored_exp["status"], "auto_submitted")
                self.assertTrue(restored_exp["timed_out"])

                # Interrupted incomplete attempt marked failed
                restored_corrupt = restarted_api.get(
                    f"/coding/{corrupt_id}", headers={"X-Client-Session": "restart-corrupt"}
                ).json()
                self.assertEqual(restored_corrupt["status"], "failed")

    def test_consecutive_attempts_do_not_repeat_previous_problem_ids(self):
        fake_now = [4_000_000.0]

        def clock():
            return fake_now[0]

        prev_ids: set[str] | None = None
        with mock.patch("coding_router.time.time", side_effect=clock):
            for idx in range(10):
                fake_now[0] = 4_000_000.0 + idx * 100.0
                start_res = self.api.post(
                    "/coding/start",
                    headers={"X-Client-Session": "no-repeat-session"},
                )
                self.assertEqual(start_res.status_code, 200)
                attempt = start_res.json()
                current_ids = {p["id"] for p in attempt["problems"]}
                self.assertEqual(len(current_ids), 3)
                if prev_ids is not None:
                    self.assertEqual(
                        prev_ids & current_ids,
                        set(),
                        f"Attempt {idx} repeated problem(s): {prev_ids & current_ids}",
                    )
                prev_ids = current_ids
                sub_res = self.api.post(
                    f"/coding/{attempt['attempt_id']}/submit",
                    headers={"X-Client-Session": "no-repeat-session"},
                    json={},
                )
                self.assertEqual(sub_res.status_code, 200)

        # Verify helper returns the most recent attempt's IDs and isolates by session
        found = coding_router._find_most_recent_attempt_problem_ids("no-repeat-session")
        self.assertEqual(found, prev_ids)
        self.assertIsNone(coding_router._find_most_recent_attempt_problem_ids("brand-new-session"))
        self.assertIsNone(coding_router._find_most_recent_attempt_problem_ids(None))

    def test_select_assessment_problems_falls_back_when_tier_has_only_one_problem(self):
        bank = coding_bank.load_coding_bank()
        easy_one = next(p for p in bank["problems"] if p["difficulty"] == "Easy")
        med_pool = [p for p in bank["problems"] if p["difficulty"] == "Medium"][:2]
        hard_one = next(p for p in bank["problems"] if p["difficulty"] == "Hard")

        single_tier_bank = {
            "version": bank.get("version", "1.0.0"),
            "languages": bank["languages"],
            "problems": [easy_one, med_pool[0], hard_one],
        }
        all_excluded = {easy_one["id"], med_pool[0]["id"], hard_one["id"]}
        with mock.patch.object(coding_bank, "load_coding_bank", return_value=single_tier_bank):
            picked = coding_router._select_assessment_problems(exclude_ids=all_excluded)
        self.assertEqual([p["id"] for p in picked], [easy_one["id"], med_pool[0]["id"], hard_one["id"]])
        self.assertEqual(sum(p["points"] for p in picked), 100)

        # Mixed bank: 1 Easy (falls back), 2 Medium (must avoid excluded), 1 Hard (falls back)
        mixed_bank = {
            "version": bank.get("version", "1.0.0"),
            "languages": bank["languages"],
            "problems": [easy_one, med_pool[0], med_pool[1], hard_one],
        }
        with mock.patch.object(coding_bank, "load_coding_bank", return_value=mixed_bank):
            picked_mixed = coding_router._select_assessment_problems(exclude_ids=all_excluded)
        picked_ids = {p["id"] for p in picked_mixed}
        self.assertIn(easy_one["id"], picked_ids)
        self.assertIn(med_pool[1]["id"], picked_ids)
        self.assertNotIn(med_pool[0]["id"], picked_ids)
        self.assertIn(hard_one["id"], picked_ids)

    def test_aptitude_routes_still_registered_and_unaffected(self):
        route_paths = set(main.app.openapi()["paths"].keys())
        self.assertIn("/aptitude/start", route_paths)
        self.assertIn("/aptitude/{attempt_id}", route_paths)
        self.assertIn("/coding/start", route_paths)
        self.assertIn("/coding/{attempt_id}", route_paths)
        self.assertIn("/coding/{attempt_id}/draft", route_paths)
        self.assertIn("/coding/{attempt_id}/submit", route_paths)


if __name__ == "__main__":
    unittest.main()

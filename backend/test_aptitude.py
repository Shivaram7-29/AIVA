"""Comprehensive unit and API tests for the 60-question aptitude assessment engine."""

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import main  # noqa: E402


def _make_batch_questions(section: str, counts: dict, batch_tag: str, start_seq: int = 1) -> list:
    items = []
    seq = start_seq
    for diff in ("Easy", "Medium", "Hard"):
        for _ in range(counts.get(diff, 0)):
            correct_letter = ("A", "B", "C", "D")[(seq - 1) % 4]
            items.append({
                "id": 1,
                "question": f"{section} {diff} placement problem #{seq} ({batch_tag}): compute unique value {seq * 7}?",
                "options": {
                    "A": f"Choice A-{seq}-{batch_tag}",
                    "B": f"Choice B-{seq}-{batch_tag}",
                    "C": f"Choice C-{seq}-{batch_tag}",
                    "D": f"Choice D-{seq}-{batch_tag}",
                },
                "correct": correct_letter,
                "section": section,
                "difficulty": diff,
                "explanation": f"Step-by-step solution for {section} item {seq} yielding option {correct_letter}.",
            })
            seq += 1
    return items


class _DynamicFakeGroq:
    """Fake Groq client kept for testing unrelated helper paths."""

    def __init__(self):
        self.calls = []
        self.call_counter = 0
        self._lock = threading.Lock()
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        import re

        with self._lock:
            self.calls.append(kwargs)
            self.call_counter += 1
            call_num = self.call_counter
            prompt = kwargs["messages"][1]["content"]
            section = "Numerical Ability"
            for sec in main._APTITUDE_SECTIONS:
                if f'section "{sec}"' in prompt:
                    section = sec
                    break

        counts = {}
        for diff in ("Easy", "Medium", "Hard"):
            m = re.search(rf"(\d+)\s+{diff}", prompt)
            if m:
                counts[diff] = int(m.group(1))
        items = _make_batch_questions(section, counts, f"c{call_num}", start_seq=call_num * 100)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"questions": items})), finish_reason="stop")]
        )


class AptitudeEngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_attempts_dir = main._APTITUDE_ATTEMPTS_DIR
        self._orig_client = main.client
        self._orig_fallbacks = main.GROQ_FALLBACK_MODELS
        self._orig_budget = main.groq_token_budget
        main._APTITUDE_ATTEMPTS_DIR = self._tmp_dir.name
        main.GROQ_FALLBACK_MODELS = []
        main.groq_token_budget = main.GroqTokenBudget(budget=main.FREE_TPM_BUDGET, window_seconds=0.01)
        main._groq_result_cache.clear()
        self.api_client = TestClient(main.app)

    def tearDown(self):
        main._wait_for_aptitude_generations()
        with main._aptitude_storage_lock:
            main._aptitude_gen_futures.clear()
            main._aptitude_session_active.clear()
            main._aptitude_idempotency_keys.clear()
        main._APTITUDE_ATTEMPTS_DIR = self._orig_attempts_dir
        main.client = self._orig_client
        main.GROQ_FALLBACK_MODELS = self._orig_fallbacks
        main.groq_token_budget = self._orig_budget
        self._tmp_dir.cleanup()

    def _start_attempt(self, session: str | None = "student-default", idem_key: str | None = None):
        headers = {}
        if session is not None:
            headers["X-Client-Session"] = session
        if idem_key is not None:
            headers["X-Idempotency-Key"] = idem_key
        res = self.api_client.post("/aptitude/start", headers=headers)
        self.assertEqual(res.status_code, 200)
        return res.json(), headers

    def test_start_returns_60_verified_questions_immediately_without_groq(self):
        main.client = None  # Proves deterministic engine does NOT call Groq
        data, _ = self._start_attempt(session="student-no-groq")

        self.assertEqual(data["status"], "in_progress")
        self.assertIsNotNone(data["started_at"])
        self.assertIsNotNone(data["expires_at"])
        self.assertEqual(data["total_questions"], 60)
        self.assertEqual(data["duration_seconds"], 3600)
        self.assertGreater(data["remaining_seconds"], 3590)
        self.assertEqual(data["progress"]["questions_generated"], 60)
        self.assertEqual(data["progress"]["percentage"], 100)

        questions = data["questions"]
        self.assertEqual(len(questions), 60)
        self.assertEqual([q["id"] for q in questions], list(range(1, 61)))

        sec_counts = {s: 0 for s in main._APTITUDE_SECTIONS}
        sec_diff = {s: {"Easy": 0, "Medium": 0, "Hard": 0} for s in main._APTITUDE_SECTIONS}
        for q in questions:
            self.assertNotIn("correct", q)
            self.assertNotIn("correct_answer", q)
            self.assertNotIn("explanation", q)
            self.assertNotIn("template_id", q)
            self.assertEqual(set(q["options"].keys()), {"A", "B", "C", "D"})
            self.assertTrue(all(str(v).strip() for v in q["options"].values()))
            self.assertNotIn("$", q["question"])
            sec_counts[q["section"]] += 1
            sec_diff[q["section"]][q["difficulty"]] += 1

        for sec in main._APTITUDE_SECTIONS:
            self.assertEqual(sec_counts[sec], 20)
            self.assertEqual(sec_diff[sec], {"Easy": 6, "Medium": 10, "Hard": 4})

        stored = main._load_aptitude_attempt(data["attempt_id"])
        self.assertEqual(stored["client_session"], "student-no-groq")
        self.assertTrue(all(q.get("template_id") for q in stored["questions"]))
        for q in stored["questions"]:
            self.assertNotIn("$", q["explanation"])

    def test_generate_endpoint_enforces_60_hides_answers_and_respects_session(self):
        main.client = None
        bad = self.api_client.post("/aptitude/generate?count=20")
        self.assertEqual(bad.status_code, 400)

        ok = self.api_client.post(
            "/aptitude/generate",
            headers={"X-Client-Session": "gen-user", "X-Idempotency-Key": "gen-k1"},
        )
        self.assertEqual(ok.status_code, 200)
        payload = ok.json()
        self.assertEqual(payload["status"], "in_progress")
        self.assertEqual(len(payload["questions"]), 60)
        self.assertNotIn("correct", payload["questions"][0])
        self.assertNotIn("explanation", payload["questions"][0])

        replay = self.api_client.post(
            "/aptitude/generate",
            headers={"X-Client-Session": "gen-user", "X-Idempotency-Key": "gen-k1"},
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["attempt_id"], payload["attempt_id"])

        wrong_owner = self.api_client.get(
            f"/aptitude/{payload['attempt_id']}",
            headers={"X-Client-Session": "other-user"},
        )
        self.assertEqual(wrong_owner.status_code, 403)

    def test_consecutive_attempts_for_same_session_have_zero_repeats(self):
        main.client = None
        d1, _ = self._start_attempt(session="repeat-check", idem_key="rc-1")
        d2, _ = self._start_attempt(session="repeat-check", idem_key="rc-2")
        self.assertNotEqual(d1["attempt_id"], d2["attempt_id"])

        s1 = main._load_aptitude_attempt(d1["attempt_id"])
        s2 = main._load_aptitude_attempt(d2["attempt_id"])
        t1 = {q["template_id"] for q in s1["questions"]}
        t2 = {q["template_id"] for q in s2["questions"]}
        self.assertEqual(len(t1), 60)
        self.assertEqual(len(t2), 60)
        self.assertEqual(t1 & t2, set())

        # Third attempt via /aptitude/generate with the same session also avoids attempt #2 templates
        r3 = self.api_client.post(
            "/aptitude/generate",
            headers={"X-Client-Session": "repeat-check", "X-Idempotency-Key": "rc-3"},
        )
        self.assertEqual(r3.status_code, 200)
        s3 = main._load_aptitude_attempt(r3.json()["attempt_id"])
        t3 = {q["template_id"] for q in s3["questions"]}
        self.assertEqual(t2 & t3, set())

    def test_session_ownership_enforced_across_endpoints_and_idempotency(self):
        main.client = None
        owner_data, owner_headers = self._start_attempt(session="owner-alpha", idem_key="shared-idem")
        attempt_id = owner_data["attempt_id"]

        # Different session reusing identical idempotency key must NOT receive owner's attempt
        hijack_start = self.api_client.post(
            "/aptitude/start",
            headers={"X-Client-Session": "intruder-beta", "X-Idempotency-Key": "shared-idem"},
        )
        self.assertEqual(hijack_start.status_code, 200)
        self.assertNotEqual(hijack_start.json()["attempt_id"], attempt_id)

        # Wrong session rejected on GET, PATCH, and POST /submit
        intruder_headers = {"X-Client-Session": "intruder-beta"}
        self.assertEqual(self.api_client.get(f"/aptitude/{attempt_id}", headers=intruder_headers).status_code, 403)
        self.assertEqual(
            self.api_client.patch(f"/aptitude/{attempt_id}/progress", headers=intruder_headers, json={"answers": {"1": "A"}}).status_code,
            403,
        )
        self.assertEqual(
            self.api_client.post(f"/aptitude/{attempt_id}/submit", headers=intruder_headers, json={"answers": {"1": "A"}}).status_code,
            403,
        )

        # Missing session header also rejected for session-owned attempt
        self.assertEqual(self.api_client.get(f"/aptitude/{attempt_id}").status_code, 403)
        self.assertEqual(self.api_client.patch(f"/aptitude/{attempt_id}/progress", json={"answers": {"1": "A"}}).status_code, 403)
        self.assertEqual(self.api_client.post(f"/aptitude/{attempt_id}/submit", json={"answers": {"1": "A"}}).status_code, 403)

        # Same owner succeeds on GET, PATCH, and POST /submit
        self.assertEqual(self.api_client.get(f"/aptitude/{attempt_id}", headers=owner_headers).status_code, 200)
        self.assertEqual(
            self.api_client.patch(f"/aptitude/{attempt_id}/progress", headers=owner_headers, json={"answers": {"1": "A"}}).status_code,
            200,
        )
        self.assertEqual(
            self.api_client.post(f"/aptitude/{attempt_id}/submit", headers=owner_headers, json={"answers": {"1": "A"}}).status_code,
            200,
        )

        # Session-less new attempt rejects caller with a session header
        anon_data, _ = self._start_attempt(session=None)
        anon_id = anon_data["attempt_id"]
        self.assertEqual(self.api_client.get(f"/aptitude/{anon_id}", headers=intruder_headers).status_code, 403)
        self.assertEqual(self.api_client.get(f"/aptitude/{anon_id}").status_code, 200)

        # Legacy pre-Stage-2 attempt file without "client_session" key stays safely readable
        legacy_id = "legacyprestage2"
        legacy_doc = main._load_aptitude_attempt(anon_id)
        legacy_doc["attempt_id"] = legacy_id
        legacy_doc.pop("client_session", None)
        main._save_aptitude_attempt(legacy_doc)
        self.assertEqual(self.api_client.get(f"/aptitude/{legacy_id}", headers=intruder_headers).status_code, 200)

    def test_idempotency_replay_returns_same_attempt_for_same_session(self):
        main.client = None
        first, headers = self._start_attempt(session="idem-owner", idem_key="req-99")
        retry, _ = self._start_attempt(session="idem-owner", idem_key="req-99")
        self.assertEqual(first["attempt_id"], retry["attempt_id"])
        self.assertEqual(self.api_client.get(f"/aptitude/{first['attempt_id']}", headers=headers).status_code, 200)

    def test_backend_grading_unanswered_not_correct_and_immutable_submit(self):
        ready, headers = self._start_attempt(session="grading-student")
        attempt_id = ready["attempt_id"]

        stored = main._load_aptitude_attempt(attempt_id)
        answers = {}
        expected_correct = 0
        expected_incorrect = 0

        for idx, q in enumerate(stored["questions"]):
            if idx < 30:
                answers[str(q["id"])] = q["correct"]
                expected_correct += 1
            elif idx < 40:
                wrong = next(opt for opt in ("A", "B", "C", "D") if opt != q["correct"])
                answers[str(q["id"])] = wrong
                expected_incorrect += 1

        patch_res = self.api_client.patch(
            f"/aptitude/{attempt_id}/progress",
            headers=headers,
            json={"answers": answers, "marked_for_review": [1, 5, 45], "current_index": 12},
        )
        self.assertEqual(patch_res.status_code, 200)

        restore_res = self.api_client.get(f"/aptitude/{attempt_id}", headers=headers)
        self.assertEqual(restore_res.status_code, 200)
        restore_data = restore_res.json()
        self.assertEqual(restore_data["marked_for_review"], [1, 5, 45])
        self.assertEqual(restore_data["current_index"], 12)
        self.assertNotIn("correct", restore_data["questions"][0])

        submit_res = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
            headers=headers,
            json={"answers": answers, "auto_submitted": False},
        )
        self.assertEqual(submit_res.status_code, 200)
        result = submit_res.json()

        self.assertEqual(result["total_questions"], 60)
        self.assertEqual(result["score"], expected_correct)
        self.assertEqual(result["correct_count"], expected_correct)
        self.assertEqual(result["incorrect_count"], expected_incorrect)
        self.assertEqual(result["unanswered_count"], 20)
        self.assertEqual(result["accuracy_percentage"], 50.0)
        self.assertEqual(len(result["review"]), 60)

        unanswered_reviews = [r for r in result["review"] if r["status"] == "unanswered"]
        self.assertEqual(len(unanswered_reviews), 20)
        self.assertTrue(all(not r["is_correct"] and r["selected_answer"] is None for r in unanswered_reviews))
        self.assertTrue(all(r["explanation"] for r in result["review"]))

        self.assertEqual(sum(s["total"] for s in result["section_scores"].values()), 60)
        self.assertEqual(sum(d["total"] for d in result["difficulty_scores"].values()), 60)

        all_correct = {str(q["id"]): q["correct"] for q in stored["questions"]}
        second_res = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
            headers=headers,
            json={"answers": all_correct, "auto_submitted": False},
        )
        self.assertEqual(second_res.status_code, 409)
        final_get = self.api_client.get(f"/aptitude/{attempt_id}", headers=headers).json()
        self.assertEqual(final_get["score"], expected_correct)

    def test_tampered_answers_and_expired_deadline_are_rejected(self):
        ready, headers = self._start_attempt(session="expiry-student")
        attempt_id = ready["attempt_id"]

        bad_qid = self.api_client.post(f"/aptitude/{attempt_id}/submit", headers=headers, json={"answers": {"999": "A"}})
        self.assertEqual(bad_qid.status_code, 400)

        bad_opt = self.api_client.post(f"/aptitude/{attempt_id}/submit", headers=headers, json={"answers": {"1": "Z"}})
        self.assertEqual(bad_opt.status_code, 400)

        stored = main._load_aptitude_attempt(attempt_id)
        q1_correct = stored["questions"][0]["correct"]
        self.api_client.patch(f"/aptitude/{attempt_id}/progress", headers=headers, json={"answers": {"1": q1_correct}})

        expired = main._load_aptitude_attempt(attempt_id)
        expired["started_at"] = time.time() - 4000
        expired["expires_at"] = time.time() - 60
        main._save_aptitude_attempt(expired)

        all_correct = {str(q["id"]): q["correct"] for q in stored["questions"]}
        late_res = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
            headers=headers,
            json={"answers": all_correct, "auto_submitted": False},
        )
        self.assertEqual(late_res.status_code, 200)
        late_data = late_res.json()
        self.assertTrue(late_data["auto_submitted"])
        self.assertTrue(late_data["timed_out"])
        self.assertEqual(late_data["score"], 1)
        self.assertEqual(late_data["unanswered_count"], 59)

    def test_get_auto_finalizes_expired_attempt_with_draft_answers(self):
        ready, headers = self._start_attempt(session="autofin-student")
        attempt_id = ready["attempt_id"]
        stored = main._load_aptitude_attempt(attempt_id)

        draft = {str(stored["questions"][i]["id"]): stored["questions"][i]["correct"] for i in range(3)}
        self.api_client.patch(f"/aptitude/{attempt_id}/progress", headers=headers, json={"answers": draft})

        expired = main._load_aptitude_attempt(attempt_id)
        expired["started_at"] = time.time() - 3650
        expired["expires_at"] = time.time() - 5
        main._save_aptitude_attempt(expired)

        get_res = self.api_client.get(f"/aptitude/{attempt_id}", headers=headers)
        self.assertEqual(get_res.status_code, 200)
        data = get_res.json()
        self.assertEqual(data["status"], "auto_submitted")
        self.assertTrue(data["auto_submitted"])
        self.assertEqual(data["score"], 3)
        self.assertEqual(data["unanswered_count"], 57)

    def test_section_and_difficulty_score_calculations_exact(self):
        ready, headers = self._start_attempt(session="scores-student")
        attempt_id = ready["attempt_id"]
        stored = main._load_aptitude_attempt(attempt_id)

        answers = {}
        for q in stored["questions"]:
            if q["section"] == "Numerical Ability":
                answers[str(q["id"])] = q["correct"]
            elif q["section"] == "Logical Reasoning":
                if q["difficulty"] in ("Easy", "Hard"):
                    answers[str(q["id"])] = q["correct"]
                else:
                    answers[str(q["id"])] = next(o for o in ("A", "B", "C", "D") if o != q["correct"])
            elif q["section"] == "Verbal Ability" and q["difficulty"] == "Easy":
                answers[str(q["id"])] = q["correct"]

        res = self.api_client.post(f"/aptitude/{attempt_id}/submit", headers=headers, json={"answers": answers})
        self.assertEqual(res.status_code, 200)
        result = res.json()

        self.assertEqual(result["score"], 36)
        self.assertEqual(result["correct_count"], 36)
        self.assertEqual(result["incorrect_count"], 10)
        self.assertEqual(result["unanswered_count"], 14)
        self.assertEqual(result["accuracy_percentage"], 60.0)
        self.assertEqual(result["section_scores"]["Numerical Ability"]["correct"], 20)
        self.assertEqual(result["section_scores"]["Numerical Ability"]["percentage"], 100.0)
        self.assertEqual(result["section_scores"]["Logical Reasoning"]["correct"], 10)
        self.assertEqual(result["section_scores"]["Logical Reasoning"]["incorrect"], 10)
        self.assertEqual(result["section_scores"]["Logical Reasoning"]["percentage"], 50.0)
        self.assertEqual(result["section_scores"]["Verbal Ability"]["correct"], 6)
        self.assertEqual(result["section_scores"]["Verbal Ability"]["unanswered"], 14)
        self.assertEqual(result["section_scores"]["Verbal Ability"]["percentage"], 30.0)
        self.assertEqual(result["difficulty_scores"]["Easy"]["correct"], 18)
        self.assertEqual(result["difficulty_scores"]["Easy"]["percentage"], 100.0)
        self.assertEqual(result["difficulty_scores"]["Medium"]["correct"], 10)
        self.assertEqual(result["difficulty_scores"]["Medium"]["incorrect"], 10)
        self.assertEqual(result["difficulty_scores"]["Medium"]["unanswered"], 10)
        self.assertEqual(result["difficulty_scores"]["Hard"]["correct"], 8)
        self.assertEqual(result["difficulty_scores"]["Hard"]["unanswered"], 4)

    def test_startup_recovery_and_orphan_detection_for_legacy_generating_files(self):
        interrupted_progress = main._initial_aptitude_progress()
        interrupted_progress["sections"]["Numerical Ability"]["generated"] = 20
        interrupted_progress["sections"]["Numerical Ability"]["status"] = "completed"
        interrupted_progress["sections"]["Logical Reasoning"]["status"] = "generating"
        interrupted_progress["current_section"] = "Logical Reasoning"
        interrupted_progress["questions_generated"] = 20
        interrupted_id = "interrupted123"
        main._save_aptitude_attempt({
            "attempt_id": interrupted_id,
            "status": "generating",
            "duration_seconds": 3600,
            "started_at": None,
            "expires_at": None,
            "started_at_iso": None,
            "expires_at_iso": None,
            "questions": [],
            "progress": interrupted_progress,
            "error": None,
            "error_status": None,
            "draft_answers": {},
            "marked_for_review": [],
            "current_index": 0,
        })

        active_ready, active_headers = self._start_attempt(session="active-owner")
        active_id = active_ready["attempt_id"]

        with TestClient(main.app) as restarted_client:
            failed_payload = restarted_client.get(f"/aptitude/{interrupted_id}").json()
            self.assertEqual(failed_payload["status"], "failed")
            self.assertIn("restarted", failed_payload["error"].lower())

            still_ok = restarted_client.get(f"/aptitude/{active_id}", headers=active_headers).json()
            self.assertEqual(still_ok["status"], "in_progress")
            self.assertEqual(len(still_ok["questions"]), 60)

        orphan_id = "orphanattempt2"
        main._save_aptitude_attempt({
            "attempt_id": orphan_id,
            "status": "generating",
            "duration_seconds": 3600,
            "started_at": None,
            "expires_at": None,
            "started_at_iso": None,
            "expires_at_iso": None,
            "questions": [],
            "progress": main._initial_aptitude_progress(),
            "error": None,
            "error_status": None,
        })
        orphan_data = self.api_client.get(f"/aptitude/{orphan_id}").json()
        self.assertEqual(orphan_data["status"], "failed")
        self.assertEqual(orphan_data["error_status"], 503)

    def test_cross_section_mismatch_and_missing_explanation_rejected(self):
        seen = []
        bad_section = {
            "question": "A train moves at 60 km/h for 3 hours, find total distance covered?",
            "options": {"A": "180 km", "B": "120 km", "C": "90 km", "D": "200 km"},
            "correct": "A",
            "section": "Verbal Ability",
            "difficulty": "Easy",
            "explanation": "Distance = speed * time = 180 km.",
        }
        self.assertIsNone(main._validate_and_clean_aptitude_item(bad_section, "Numerical Ability", seen))
        no_explanation = dict(bad_section, section="Numerical Ability", explanation="short")
        self.assertIsNone(main._validate_and_clean_aptitude_item(no_explanation, "Numerical Ability", seen))

    def test_truncated_json_salvages_complete_question_objects(self):
        truncated = (
            '{"questions":[{"question":"First complete item?","options":{"A":"1","B":"2","C":"3","D":"4"},'
            '"correct":"A","difficulty":"Hard","explanation":"Because {1} is correct."},'
            '{"question":"Second truncated item","options":{"A":"1","B":'
        )
        salvaged = main._recover_partial_aptitude_items(truncated)
        self.assertEqual(len(salvaged), 1)
        self.assertEqual(salvaged[0]["question"], "First complete item?")

    def test_aptitude_helper_uses_low_reasoning_effort_without_affecting_other_calls(self):
        fake = _DynamicFakeGroq()
        main.client = fake
        questions = main._generate_full_aptitude_assessment()
        self.assertEqual(len(questions), 60)
        self.assertTrue(fake.calls)
        for req in fake.calls:
            self.assertEqual(req.get("reasoning_effort"), "low")

        fake.calls.clear()
        main._groq_result_cache.clear()
        main.call_ai_json("Return {\"ok\": true}", max_tokens=300)
        self.assertEqual(len(fake.calls), 1)
        self.assertNotIn("reasoning_effort", fake.calls[0])


if __name__ == "__main__":
    unittest.main()

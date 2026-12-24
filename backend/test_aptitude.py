"""Comprehensive unit and API tests for the 60-question aptitude assessment engine."""

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import groq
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
                "id": 1,  # Deliberately duplicate ID from AI to verify backend assigns unique IDs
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
    """Simulates fresh Groq MCQ batch generation driven by prompt section & difficulty counts."""

    def __init__(self, fail_first_for_section=None, inject_bad_items=False):
        self.calls = []
        self.call_counter = 0
        self._lock = threading.Lock()
        self.fail_first_for_section = fail_first_for_section
        self.failed_once = False
        self.inject_bad_items = inject_bad_items
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        with self._lock:
            self.calls.append(kwargs)
            self.call_counter += 1
            call_num = self.call_counter
            should_fail_json = False
            prompt = kwargs["messages"][1]["content"]

            section = "Numerical Ability"
            for sec in main._APTITUDE_SECTIONS:
                if f'section "{sec}"' in prompt:
                    section = sec
                    break

            if self.fail_first_for_section == section and not self.failed_once:
                self.failed_once = True
                should_fail_json = True

        if should_fail_json:
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="{not valid json"), finish_reason="length")]
            )

        counts = {}
        for diff in ("Easy", "Medium", "Hard"):
            import re
            m = re.search(rf"(\d+)\s+{diff}", prompt)
            if m:
                counts[diff] = int(m.group(1))

        batch_tag = f"c{call_num}"
        items = _make_batch_questions(section, counts, batch_tag, start_seq=call_num * 100)

        if self.inject_bad_items and call_num == 1 and items:
            # Drop the last item and prepend a duplicate + invalid option item to trigger targeted repair
            dup = dict(items[0])
            bad_opts = dict(items[1])
            bad_opts["options"] = {"A": "Same", "B": "Same", "C": "Other", "D": "Another"}
            items = [dup, bad_opts] + items[:-1]

        payload = json.dumps({"questions": items})
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=payload), finish_reason="stop")]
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

    def _start_and_wait(self, timeout: float = 15.0):
        start_res = self.api_client.post("/aptitude/start")
        self.assertEqual(start_res.status_code, 200)
        start_data = start_res.json()
        self.assertEqual(start_data["status"], "generating")
        self.assertIsNone(start_data["started_at"])
        self.assertIsNone(start_data["expires_at"])
        self.assertEqual(start_data["questions"], [])

        attempt_id = start_data["attempt_id"]
        deadline = time.time() + timeout
        latest = start_data
        while time.time() < deadline:
            poll_res = self.api_client.get(f"/aptitude/{attempt_id}")
            self.assertEqual(poll_res.status_code, 200)
            latest = poll_res.json()
            if latest["status"] != "generating":
                return start_data, latest
            time.sleep(0.02)
        self.fail(f"Aptitude generation timed out in state: {latest}")

    def test_start_generates_60_valid_questions_and_hides_answers(self):
        fake = _DynamicFakeGroq()
        main.client = fake

        start_data, data = self._start_and_wait()
        self.assertEqual(start_data["progress"]["questions_generated"], 0)
        self.assertEqual(start_data["progress"]["total_questions"], 60)

        self.assertEqual(data["status"], "in_progress")
        self.assertIsNotNone(data["started_at"])
        self.assertIsNotNone(data["expires_at"])
        self.assertEqual(data["total_questions"], 60)
        self.assertEqual(data["duration_seconds"], 3600)
        self.assertGreater(data["remaining_seconds"], 3590)

        questions = data["questions"]
        self.assertEqual(len(questions), 60)

        # Unique IDs 1..60
        ids = [q["id"] for q in questions]
        self.assertEqual(len(set(ids)), 60)
        self.assertEqual(set(ids), set(range(1, 61)))

        # Verify section and difficulty counts & zero leaked answer keys
        sec_counts = {s: 0 for s in main._APTITUDE_SECTIONS}
        sec_diff = {s: {"Easy": 0, "Medium": 0, "Hard": 0} for s in main._APTITUDE_SECTIONS}

        for q in questions:
            self.assertNotIn("correct", q)
            self.assertNotIn("correct_answer", q)
            self.assertNotIn("explanation", q)
            self.assertEqual(set(q["options"].keys()), {"A", "B", "C", "D"})
            self.assertTrue(all(str(v).strip() for v in q["options"].values()))
            sec_counts[q["section"]] += 1
            sec_diff[q["section"]][q["difficulty"]] += 1

        for sec in main._APTITUDE_SECTIONS:
            self.assertEqual(sec_counts[sec], 20)
            self.assertEqual(sec_diff[sec], {"Easy": 6, "Medium": 10, "Hard": 4})

    def test_fresh_attempts_do_not_reuse_cached_tests(self):
        fake = _DynamicFakeGroq()
        main.client = fake

        _, d1 = self._start_and_wait()
        _, d2 = self._start_and_wait()
        self.assertEqual(d1["status"], "in_progress")
        self.assertEqual(d2["status"], "in_progress")

        q1 = [q["question"] for q in d1["questions"]]
        q2 = [q["question"] for q in d2["questions"]]
        self.assertNotEqual(d1["attempt_id"], d2["attempt_id"])
        self.assertEqual(set(q1) & set(q2), set())
        self.assertGreaterEqual(len(fake.calls), 12)

    def test_malformed_and_duplicate_ai_responses_trigger_repair_and_never_fail_silently(self):
        fake = _DynamicFakeGroq(fail_first_for_section="Logical Reasoning", inject_bad_items=True)
        main.client = fake

        _, data = self._start_and_wait()
        self.assertEqual(data["status"], "in_progress")
        self.assertEqual(len(data["questions"]), 60)

        # Verify repaired attempt still has 6/10/4 per section
        for sec in main._APTITUDE_SECTIONS:
            sec_qs = [q for q in data["questions"] if q["section"] == sec]
            self.assertEqual(len(sec_qs), 20)
            for diff, expected in (("Easy", 6), ("Medium", 10), ("Hard", 4)):
                self.assertEqual(len([q for q in sec_qs if q["difficulty"] == diff]), expected)

    def test_incomplete_ai_output_transitions_to_failed_never_partial_test(self):
        class _AlwaysEmptyGroq:
            def __init__(self):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

            def create(self, **kwargs):
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content='{"questions": []}'), finish_reason="stop")]
                )

        main.client = _AlwaysEmptyGroq()
        _, failed = self._start_and_wait()
        attempt_id = failed["attempt_id"]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["questions"], [])
        self.assertIsNone(failed["started_at"])
        self.assertIsNone(failed["expires_at"])
        self.assertEqual(failed["error_status"], 502)
        self.assertTrue(failed["error"])

        patch_res = self.api_client.patch(f"/aptitude/{attempt_id}/progress", json={"answers": {}})
        self.assertEqual(patch_res.status_code, 409)
        submit_res = self.api_client.post(f"/aptitude/{attempt_id}/submit", json={"answers": {}})
        self.assertEqual(submit_res.status_code, 409)

        sync_res = self.api_client.post("/aptitude/generate")
        self.assertEqual(sync_res.status_code, 502)

    def test_generate_endpoint_enforces_60_and_hides_answers(self):
        bad = self.api_client.post("/aptitude/generate?count=20")
        self.assertEqual(bad.status_code, 400)

        main.client = _DynamicFakeGroq()
        ok = self.api_client.post("/aptitude/generate")
        self.assertEqual(ok.status_code, 200)
        payload = ok.json()
        self.assertEqual(len(payload["questions"]), 60)
        self.assertNotIn("correct", payload["questions"][0])

    def test_backend_grading_unanswered_not_correct_and_immutable_submit(self):
        main.client = _DynamicFakeGroq()
        _, ready = self._start_and_wait()
        attempt_id = ready["attempt_id"]

        stored = main._load_aptitude_attempt(attempt_id)
        answers = {}
        expected_correct = 0
        expected_incorrect = 0

        # Answer 40 questions: first 30 right, next 10 wrong, last 20 unanswered
        for idx, q in enumerate(stored["questions"]):
            if idx < 30:
                answers[str(q["id"])] = q["correct"]
                expected_correct += 1
            elif idx < 40:
                wrong = next(opt for opt in ("A", "B", "C", "D") if opt != q["correct"])
                answers[str(q["id"])] = wrong
                expected_incorrect += 1

        # Save progress first (including marked for review)
        patch_res = self.api_client.patch(
            f"/aptitude/{attempt_id}/progress",
            json={"answers": answers, "marked_for_review": [1, 5, 45], "current_index": 12},
        )
        self.assertEqual(patch_res.status_code, 200)

        # Verify GET restores state without leaking answer keys
        restore_res = self.api_client.get(f"/aptitude/{attempt_id}")
        self.assertEqual(restore_res.status_code, 200)
        restore_data = restore_res.json()
        self.assertEqual(restore_data["marked_for_review"], [1, 5, 45])
        self.assertEqual(restore_data["current_index"], 12)
        self.assertNotIn("correct", restore_data["questions"][0])

        # Submit
        submit_res = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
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

        # Unanswered items must have status 'unanswered' and is_correct False
        unanswered_reviews = [r for r in result["review"] if r["status"] == "unanswered"]
        self.assertEqual(len(unanswered_reviews), 20)
        self.assertTrue(all(not r["is_correct"] and r["selected_answer"] is None for r in unanswered_reviews))
        self.assertTrue(all(r["explanation"] for r in result["review"]))

        # Section totals sum to 60 and difficulty totals sum to 60
        self.assertEqual(sum(s["total"] for s in result["section_scores"].values()), 60)
        self.assertEqual(sum(d["total"] for d in result["difficulty_scores"].values()), 60)

        # Second submission must fail with 409 and NOT alter stored score
        all_correct = {str(q["id"]): q["correct"] for q in stored["questions"]}
        second_res = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
            json={"answers": all_correct, "auto_submitted": False},
        )
        self.assertEqual(second_res.status_code, 409)
        final_get = self.api_client.get(f"/aptitude/{attempt_id}").json()
        self.assertEqual(final_get["score"], expected_correct)

    def test_tampered_answers_and_expired_deadline_are_rejected(self):
        main.client = _DynamicFakeGroq()
        _, ready = self._start_and_wait()
        attempt_id = ready["attempt_id"]

        # Invalid question ID rejected
        bad_qid = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
            json={"answers": {"999": "A"}},
        )
        self.assertEqual(bad_qid.status_code, 400)

        # Invalid option rejected
        bad_opt = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
            json={"answers": {"1": "Z"}},
        )
        self.assertEqual(bad_opt.status_code, 400)

        # Save 1 pre-expiry draft answer, then force attempt expiration past grace period
        stored = main._load_aptitude_attempt(attempt_id)
        q1_correct = stored["questions"][0]["correct"]
        self.api_client.patch(
            f"/aptitude/{attempt_id}/progress",
            json={"answers": {"1": q1_correct}},
        )

        expired = main._load_aptitude_attempt(attempt_id)
        expired["started_at"] = time.time() - 4000
        expired["expires_at"] = time.time() - 60
        main._save_aptitude_attempt(expired)

        # Late submit tries to send all 60 correct answers — server must grade ONLY pre-expiry draft (score = 1)
        all_correct = {str(q["id"]): q["correct"] for q in stored["questions"]}
        late_res = self.api_client.post(
            f"/aptitude/{attempt_id}/submit",
            json={"answers": all_correct, "auto_submitted": False},
        )
        self.assertEqual(late_res.status_code, 200)
        late_data = late_res.json()
        self.assertTrue(late_data["auto_submitted"])
        self.assertTrue(late_data["timed_out"])
        self.assertEqual(late_data["score"], 1)
        self.assertEqual(late_data["unanswered_count"], 59)

    def test_get_auto_finalizes_expired_attempt_with_draft_answers(self):
        main.client = _DynamicFakeGroq()
        _, ready = self._start_and_wait()
        attempt_id = ready["attempt_id"]
        stored = main._load_aptitude_attempt(attempt_id)

        # Save 3 correct draft answers before expiry
        draft = {str(stored["questions"][i]["id"]): stored["questions"][i]["correct"] for i in range(3)}
        self.api_client.patch(f"/aptitude/{attempt_id}/progress", json={"answers": draft})

        # Simulate timer expiration
        expired = main._load_aptitude_attempt(attempt_id)
        expired["started_at"] = time.time() - 3650
        expired["expires_at"] = time.time() - 5
        main._save_aptitude_attempt(expired)

        get_res = self.api_client.get(f"/aptitude/{attempt_id}")
        self.assertEqual(get_res.status_code, 200)
        data = get_res.json()
        self.assertEqual(data["status"], "auto_submitted")
        self.assertTrue(data["auto_submitted"])
        self.assertEqual(data["score"], 3)
        self.assertEqual(data["unanswered_count"], 57)

    def test_model_fallback_works_during_aptitude_generation(self):
        class _FallbackFakeGroq(_DynamicFakeGroq):
            def create(self, **kwargs):
                if kwargs.get("model") == main.GROQ_MODEL:
                    req = SimpleNamespace(request=None, status_code=404, headers={})
                    raise groq.NotFoundError("model decommissioned", response=req, body={})
                return super().create(**kwargs)

        main.GROQ_FALLBACK_MODELS = ["openai/gpt-oss-20b"]
        main.client = _FallbackFakeGroq()
        _, ready = self._start_and_wait()
        self.assertEqual(ready["status"], "in_progress")
        self.assertEqual(len(ready["questions"]), 60)

    def test_section_and_difficulty_score_calculations_exact(self):
        main.client = _DynamicFakeGroq()
        _, ready = self._start_and_wait()
        attempt_id = ready["attempt_id"]
        stored = main._load_aptitude_attempt(attempt_id)

        # Answer all Numerical Ability correctly (20/20), half of Logical Reasoning correctly (10 right, 10 wrong),
        # and all Easy questions in Verbal Ability correctly (6 right, 14 unanswered).
        answers = {}
        for q in stored["questions"]:
            if q["section"] == "Numerical Ability":
                answers[str(q["id"])] = q["correct"]
            elif q["section"] == "Logical Reasoning":
                if q["difficulty"] in ("Easy", "Hard"):  # 6 + 4 = 10 correct
                    answers[str(q["id"])] = q["correct"]
                else:  # 10 Medium incorrect
                    answers[str(q["id"])] = next(o for o in ("A", "B", "C", "D") if o != q["correct"])
            elif q["section"] == "Verbal Ability" and q["difficulty"] == "Easy":
                answers[str(q["id"])] = q["correct"]

        res = self.api_client.post(f"/aptitude/{attempt_id}/submit", json={"answers": answers})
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

        # Easy: 6 + 6 + 6 = 18/18 (100%)
        self.assertEqual(result["difficulty_scores"]["Easy"]["correct"], 18)
        self.assertEqual(result["difficulty_scores"]["Easy"]["percentage"], 100.0)
        # Medium: 10 (Num) + 0 (Log) + 0 (Verb) = 10/30
        self.assertEqual(result["difficulty_scores"]["Medium"]["correct"], 10)
        self.assertEqual(result["difficulty_scores"]["Medium"]["incorrect"], 10)
        self.assertEqual(result["difficulty_scores"]["Medium"]["unanswered"], 10)
        # Hard: 4 (Num) + 4 (Log) + 0 (Verb) = 8/12
        self.assertEqual(result["difficulty_scores"]["Hard"]["correct"], 8)
        self.assertEqual(result["difficulty_scores"]["Hard"]["unanswered"], 4)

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

    def test_aptitude_uses_low_reasoning_effort_without_affecting_other_calls(self):
        fake = _DynamicFakeGroq()
        main.client = fake

        _, ready = self._start_and_wait()
        self.assertEqual(ready["status"], "in_progress")
        self.assertTrue(fake.calls)
        for req in fake.calls:
            self.assertEqual(req.get("reasoning_effort"), "low")

        # Verify unrelated Groq calls do NOT set reasoning_effort
        fake.calls.clear()
        main._groq_result_cache.clear()
        main.call_ai_json("Return {\"ok\": true}", max_tokens=300)
        self.assertEqual(len(fake.calls), 1)
        self.assertNotIn("reasoning_effort", fake.calls[0])

    def test_async_progress_tracks_only_validated_batches_and_delays_timer(self):
        batch1_done = threading.Event()
        release_rest = threading.Event()

        class _GatedFakeGroq(_DynamicFakeGroq):
            def create(self, **kwargs):
                call_num = len(self.calls) + 1
                if call_num == 2:
                    batch1_done.set()
                    if not release_rest.wait(timeout=5.0):
                        raise RuntimeError("Gate timed out in test")
                return super().create(**kwargs)

        main.client = _GatedFakeGroq()
        start_res = self.api_client.post("/aptitude/start")
        self.assertEqual(start_res.status_code, 200)
        start_data = start_res.json()
        attempt_id = start_data["attempt_id"]

        self.assertEqual(start_data["status"], "generating")
        self.assertIsNone(start_data["started_at"])
        self.assertIsNone(start_data["expires_at"])
        self.assertEqual(start_data["progress"]["questions_generated"], 0)
        self.assertEqual(start_data["questions"], [])

        # Wait until batch #1 has validated and batch #2 is paused before Groq responds
        self.assertTrue(batch1_done.wait(timeout=5.0))
        time.sleep(0.05)

        mid_res = self.api_client.get(f"/aptitude/{attempt_id}")
        self.assertEqual(mid_res.status_code, 200)
        mid = mid_res.json()
        self.assertEqual(mid["status"], "generating")
        self.assertIsNone(mid["started_at"])
        self.assertIsNone(mid["expires_at"])
        self.assertEqual(mid["questions"], [])
        self.assertEqual(mid["progress"]["current_section"], "Numerical Ability")
        self.assertEqual(mid["progress"]["questions_generated"], 7)
        self.assertEqual(mid["progress"]["sections"]["Numerical Ability"]["generated"], 7)
        self.assertEqual(mid["progress"]["sections"]["Numerical Ability"]["status"], "generating")
        self.assertEqual(mid["progress"]["sections"]["Logical Reasoning"]["generated"], 0)
        self.assertEqual(mid["progress"]["sections"]["Verbal Ability"]["generated"], 0)

        # Progress and submit endpoints must reject writes while generating
        self.assertEqual(
            self.api_client.patch(f"/aptitude/{attempt_id}/progress", json={"answers": {}}).status_code,
            409,
        )
        self.assertEqual(
            self.api_client.post(f"/aptitude/{attempt_id}/submit", json={"answers": {}}).status_code,
            409,
        )

        before_release = time.time()
        release_rest.set()

        deadline = time.time() + 10.0
        ready = mid
        while time.time() < deadline:
            poll = self.api_client.get(f"/aptitude/{attempt_id}").json()
            if poll["status"] != "generating":
                ready = poll
                break
            time.sleep(0.02)

        self.assertEqual(ready["status"], "in_progress")
        self.assertEqual(ready["progress"]["questions_generated"], 60)
        self.assertEqual(ready["progress"]["percentage"], 100)
        self.assertEqual(len(ready["questions"]), 60)
        self.assertNotIn("correct", ready["questions"][0])
        self.assertNotIn("explanation", ready["questions"][0])
        self.assertIsNotNone(ready["started_at"])
        self.assertIsNotNone(ready["expires_at"])
        stored = main._load_aptitude_attempt(attempt_id)
        self.assertGreaterEqual(stored["started_at"], before_release - 0.5)
        self.assertAlmostEqual(stored["expires_at"] - stored["started_at"], 3600.0, places=2)

    def test_startup_recovery_marks_interrupted_attempts_failed_without_resuming(self):
        fake = _DynamicFakeGroq()
        main.client = fake

        # Seed an interrupted 'generating' attempt and an unaffected 'in_progress' attempt on disk
        interrupted_progress = main._initial_aptitude_progress()
        interrupted_progress["sections"]["Numerical Ability"]["generated"] = 20
        interrupted_progress["sections"]["Numerical Ability"]["status"] = "completed"
        interrupted_progress["sections"]["Logical Reasoning"]["status"] = "generating"
        interrupted_progress["current_section"] = "Logical Reasoning"
        interrupted_progress["questions_generated"] = 20
        interrupted_id = "interrupted123"
        main._save_aptitude_attempt(
            {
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
            }
        )

        # Also create an active 'in_progress' attempt that must NOT be disturbed by startup recovery
        _, active_ready = self._start_and_wait()
        active_id = active_ready["attempt_id"]
        calls_before_restart = len(fake.calls)

        # Entering TestClient context runs FastAPI lifespan startup handler
        with TestClient(main.app) as restarted_client:
            self.assertEqual(len(fake.calls), calls_before_restart)  # Never resumed Groq automatically

            res = restarted_client.get(f"/aptitude/{interrupted_id}")
            self.assertEqual(res.status_code, 200)
            failed_payload = res.json()
            self.assertEqual(failed_payload["status"], "failed")
            self.assertEqual(failed_payload["questions"], [])
            self.assertIsNone(failed_payload["started_at"])
            self.assertIsNone(failed_payload["expires_at"])
            self.assertIn("restarted", failed_payload["error"].lower())
            self.assertEqual(failed_payload["progress"]["sections"]["Numerical Ability"]["status"], "completed")
            self.assertEqual(failed_payload["progress"]["sections"]["Logical Reasoning"]["status"], "failed")

            # Active in_progress attempt remains intact without exposing answer keys
            still_ok = restarted_client.get(f"/aptitude/{active_id}").json()
            self.assertEqual(still_ok["status"], "in_progress")
            self.assertEqual(len(still_ok["questions"]), 60)
            self.assertNotIn("correct", still_ok["questions"][0])
            self.assertNotIn("explanation", still_ok["questions"][0])

    def test_orphaned_detection_marks_dead_job_failed_without_touching_active_job(self):
        # 1. Truly orphaned attempt on disk with no active future in _aptitude_gen_futures
        orphan_id = "orphanattempt1"
        main._save_aptitude_attempt(
            {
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
            }
        )

        # 2. Genuinely active job held open in background
        worker_entered = threading.Event()
        release_worker = threading.Event()

        class _ActiveBlockingFakeGroq(_DynamicFakeGroq):
            def create(self, **kwargs):
                worker_entered.set()
                if not release_worker.wait(timeout=8.0):
                    raise RuntimeError("Worker gate timed out")
                return super().create(**kwargs)

        main.client = _ActiveBlockingFakeGroq()
        start_res = self.api_client.post("/aptitude/start")
        self.assertEqual(start_res.status_code, 200)
        active_id = start_res.json()["attempt_id"]
        self.assertTrue(worker_entered.wait(timeout=5.0))

        # Active job must NOT be marked failed by GET or startup sweep while genuinely running
        self.assertEqual(main._recover_interrupted_aptitude_attempts(), 1)  # Only orphan recovered
        active_poll = self.api_client.get(f"/aptitude/{active_id}").json()
        self.assertEqual(active_poll["status"], "generating")

        # Save another orphan to verify GET /aptitude/{id} marks it failed directly on read
        orphan2_id = "orphanattempt2"
        main._save_aptitude_attempt(
            {
                "attempt_id": orphan2_id,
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
            }
        )
        orphan_res = self.api_client.get(f"/aptitude/{orphan2_id}")
        self.assertEqual(orphan_res.status_code, 200)
        orphan_data = orphan_res.json()
        self.assertEqual(orphan_data["status"], "failed")
        self.assertEqual(orphan_data["error_status"], 503)
        self.assertIsNone(orphan_data["started_at"])
        self.assertIsNone(orphan_data["expires_at"])
        self.assertEqual(orphan_data["questions"], [])
        self.assertEqual(orphan_data["progress"]["sections"]["Numerical Ability"]["status"], "failed")

        # Active job still finishes cleanly when unblocked
        release_worker.set()
        deadline = time.time() + 10.0
        final_active = active_poll
        while time.time() < deadline:
            poll = self.api_client.get(f"/aptitude/{active_id}").json()
            if poll["status"] != "generating":
                final_active = poll
                break
            time.sleep(0.02)
        self.assertEqual(final_active["status"], "in_progress")
        self.assertEqual(len(final_active["questions"]), 60)

    def test_two_simultaneous_generations_complete_independently(self):
        main.client = _DynamicFakeGroq()
        r1 = self.api_client.post("/aptitude/start", headers={"X-Client-Session": "student-1"})
        r2 = self.api_client.post("/aptitude/start", headers={"X-Client-Session": "student-2"})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        id1 = r1.json()["attempt_id"]
        id2 = r2.json()["attempt_id"]
        self.assertNotEqual(id1, id2)

        deadline = time.time() + 15.0
        res1, res2 = r1.json(), r2.json()
        while time.time() < deadline and (res1["status"] == "generating" or res2["status"] == "generating"):
            res1 = self.api_client.get(f"/aptitude/{id1}").json()
            res2 = self.api_client.get(f"/aptitude/{id2}").json()
            time.sleep(0.02)

        self.assertEqual(res1["status"], "in_progress")
        self.assertEqual(res2["status"], "in_progress")
        self.assertEqual(len(res1["questions"]), 60)
        self.assertEqual(len(res2["questions"]), 60)
        qset1 = {q["question"] for q in res1["questions"]}
        qset2 = {q["question"] for q in res2["questions"]}
        self.assertEqual(qset1 & qset2, set())

    def test_queue_admission_limit_rejects_excess_and_cleans_completed_futures(self):
        both_workers_busy = threading.Event()
        release_all = threading.Event()
        blocked_count = 0
        count_lock = threading.Lock()

        class _TwoSlotBlockerFakeGroq(_DynamicFakeGroq):
            def create(self, **kwargs):
                nonlocal blocked_count
                if not release_all.is_set():
                    with count_lock:
                        blocked_count += 1
                        if blocked_count >= 2:
                            both_workers_busy.set()
                    if not release_all.wait(timeout=10.0):
                        raise RuntimeError("Queue blocker timed out")
                return super().create(**kwargs)

        main.client = _TwoSlotBlockerFakeGroq()
        admitted_ids = []
        for idx in range(4):  # 2 running + 2 queued = capacity 4
            res = self.api_client.post("/aptitude/start", headers={"X-Client-Session": f"user-{idx}"})
            self.assertEqual(res.status_code, 200)
            admitted_ids.append(res.json()["attempt_id"])
            if idx == 1:
                self.assertTrue(both_workers_busy.wait(timeout=5.0))

        self.assertEqual(len(main._aptitude_gen_futures), 4)
        files_before_reject = set(os.listdir(self._tmp_dir.name))

        # 5th request must be rejected with 503 and NOT create a persistent file on disk
        rejected = self.api_client.post("/aptitude/start", headers={"X-Client-Session": "user-5"})
        self.assertEqual(rejected.status_code, 503)
        self.assertIn("busy", rejected.json()["detail"].lower())
        self.assertEqual(set(os.listdir(self._tmp_dir.name)), files_before_reject)

        # Unblock all workers, wait for completion, and verify completed futures are cleaned up
        release_all.set()
        main._wait_for_aptitude_generations(timeout=20.0)
        self.assertEqual(len(main._aptitude_gen_futures), 0)

        for aid in admitted_ids:
            done = self.api_client.get(f"/aptitude/{aid}").json()
            self.assertEqual(done["status"], "in_progress")
            self.assertEqual(len(done["questions"]), 60)

        # Subsequent request succeeds immediately now that futures were cleaned up
        _, after_clear = self._start_and_wait()
        self.assertEqual(after_clear["status"], "in_progress")
        self.assertEqual(len(main._aptitude_gen_futures), 0)

    def test_duplicate_start_protection_per_session_and_supersede(self):
        worker_entered = threading.Event()
        release_worker = threading.Event()

        class _SingleGateFakeGroq(_DynamicFakeGroq):
            def create(self, **kwargs):
                worker_entered.set()
                if not release_worker.is_set() and not release_worker.wait(timeout=8.0):
                    raise RuntimeError("Session gate timed out")
                return super().create(**kwargs)

        main.client = _SingleGateFakeGroq()

        first = self.api_client.post(
            "/aptitude/start",
            headers={"X-Client-Session": "session-alpha", "X-Idempotency-Key": "req-1"},
        )
        self.assertEqual(first.status_code, 200)
        aid1 = first.json()["attempt_id"]
        self.assertTrue(worker_entered.wait(timeout=5.0))

        # Identical idempotency key returns same attempt without spawning duplicate job
        idem_retry = self.api_client.post(
            "/aptitude/start",
            headers={"X-Client-Session": "session-alpha", "X-Idempotency-Key": "req-1"},
        )
        self.assertEqual(idem_retry.status_code, 200)
        self.assertEqual(idem_retry.json()["attempt_id"], aid1)
        self.assertEqual(len(main._aptitude_gen_futures), 1)

        # Different request from same active session is rejected with 429
        dup_session = self.api_client.post(
            "/aptitude/start",
            headers={"X-Client-Session": "session-alpha", "X-Idempotency-Key": "req-2"},
        )
        self.assertEqual(dup_session.status_code, 429)

        # Independent student session is NEVER blocked
        other_student = self.api_client.post(
            "/aptitude/start",
            headers={"X-Client-Session": "session-beta", "X-Idempotency-Key": "req-b1"},
        )
        self.assertEqual(other_student.status_code, 200)
        self.assertNotEqual(other_student.json()["attempt_id"], aid1)

        # Leaving via Return to Setup allows same session to supersede cleanly without harming session-beta
        fresh_after_leave = self.api_client.post(
            "/aptitude/start",
            headers={
                "X-Client-Session": "session-alpha",
                "X-Idempotency-Key": "req-3",
                "X-Supersede-Attempt": aid1,
            },
        )
        self.assertEqual(fresh_after_leave.status_code, 200)
        self.assertNotEqual(fresh_after_leave.json()["attempt_id"], aid1)

        release_worker.set()
        main._wait_for_aptitude_generations(timeout=20.0)

    def test_failure_in_second_section_marks_section_failed_and_preserves_progress(self):
        class _FailLogicalSectionFakeGroq(_DynamicFakeGroq):
            def create(self, **kwargs):
                prompt = kwargs["messages"][1]["content"]
                if 'section "Logical Reasoning"' in prompt:
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content='{"questions": []}'), finish_reason="stop")]
                    )
                return super().create(**kwargs)

        main.client = _FailLogicalSectionFakeGroq()
        _, failed = self._start_and_wait()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["questions"], [])
        self.assertIsNone(failed["started_at"])
        self.assertIsNone(failed["expires_at"])
        self.assertEqual(failed["progress"]["questions_generated"], 20)
        self.assertEqual(failed["progress"]["sections"]["Numerical Ability"]["status"], "completed")
        self.assertEqual(failed["progress"]["sections"]["Numerical Ability"]["generated"], 20)
        self.assertEqual(failed["progress"]["sections"]["Logical Reasoning"]["status"], "failed")
        self.assertEqual(failed["progress"]["sections"]["Verbal Ability"]["status"], "pending")


if __name__ == "__main__":
    unittest.main()

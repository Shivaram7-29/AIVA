import os
import sys
import tempfile
import unittest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(__file__))

import main  # noqa: E402
import job_coding_prep  # noqa: E402
import coding_router  # noqa: E402


class _FakeProvider:
    def __init__(self, verdict="accepted"):
        self.verdict = verdict

    def evaluate_test_cases(self, source_code, language, cases, cpu_time_limit=2.0, memory_limit_kb=262144):
        passed = len(cases) if self.verdict == "accepted" else 0
        results = [
            {
                "case_id": c.get("case_id", f"c{i}"),
                "is_sample": c.get("is_sample", True),
                "status": "accepted" if self.verdict == "accepted" else "wrong_answer",
                "passed": self.verdict == "accepted",
                "input": c.get("input", ""),
                "expected_output": c.get("expected_output", ""),
                "actual_output": c.get("expected_output", "") if self.verdict == "accepted" else "wrong",
                "stderr": "",
                "time_ms": 12,
                "memory_kb": 1024,
            }
            for i, c in enumerate(cases)
        ]
        return {
            "overall_verdict": self.verdict,
            "passed_count": passed,
            "total_count": len(cases),
            "visible_passed": sum(1 for r in results if r["is_sample"] and r["passed"]),
            "visible_total": sum(1 for r in results if r["is_sample"]),
            "hidden_passed": sum(1 for r in results if not r["is_sample"] and r["passed"]),
            "hidden_total": sum(1 for r in results if not r["is_sample"]),
            "compile_error": None,
            "max_time_ms": 12,
            "max_memory_kb": 1024,
            "results": results,
        }


class JobCodingPrepTests(unittest.TestCase):
    def test_recommend_run_submit_and_user_job_isolation(self):
        orig_progress_dir = job_coding_prep._PROGRESS_DIR
        orig_users_file = main._USERS_FILE
        orig_get_provider = coding_router._get_sandbox_provider

        with tempfile.TemporaryDirectory() as tmpdir:
            job_coding_prep._PROGRESS_DIR = os.path.join(tmpdir, "progress")
            os.makedirs(job_coding_prep._PROGRESS_DIR, exist_ok=True)
            main._USERS_FILE = os.path.join(tmpdir, "users.json")

            try:
                client = TestClient(main.app)

                # Unauthenticated rejected
                self.assertEqual(
                    client.post("/job-coding-prep/recommend", json={"title": "SDE Intern"}).status_code,
                    401,
                )

                # Create two users with signed Bearer tokens
                res_a = client.post(
                    "/auth/signup",
                    json={"name": "Alice", "email": "alice@example.com", "password": "password123"},
                )
                res_b = client.post(
                    "/auth/signup",
                    json={"name": "Bob", "email": "bob@example.com", "password": "password123"},
                )
                headers_a = {"Authorization": f"Bearer {res_a.json()['token']}"}
                headers_b = {"Authorization": f"Bearer {res_b.json()['token']}"}

                # 1. Different jobs produce relevant 10-question sets with verified LeetCode URLs
                ai_job = {
                    "job_id": "ai-101",
                    "title": "AI/ML Intern",
                    "company": "NeuralWorks",
                    "description": "Python, NLP, LLM, strings, and algorithms.",
                    "required_skills": ["Python", "NLP"],
                    "programming_languages": ["Python"],
                }
                fe_job = {
                    "job_id": "fe-202",
                    "title": "Frontend Developer",
                    "company": "PixelCraft",
                    "description": "JavaScript, React, DOM, and UI engineering.",
                    "required_skills": ["JavaScript", "React"],
                    "programming_languages": ["JavaScript"],
                }

                rec_ai = client.post("/job-coding-prep/recommend", json=ai_job, headers=headers_a)
                rec_fe = client.post("/job-coding-prep/recommend", json=fe_job, headers=headers_a)
                self.assertEqual(rec_ai.status_code, 200)
                self.assertEqual(rec_fe.status_code, 200)

                ai_data = rec_ai.json()
                fe_data = rec_fe.json()
                self.assertEqual(len(ai_data["questions"]), 10)
                self.assertEqual(len(fe_data["questions"]), 10)
                self.assertNotEqual(ai_data["recommended_topics"], fe_data["recommended_topics"])
                for q in ai_data["questions"]:
                    self.assertTrue(q["leetcode_url"].startswith("https://leetcode.com/problems/"))
                    self.assertIn(q["difficulty"], ("Easy", "Medium", "Hard"))
                    self.assertFalse(q["solved"])
                    self.assertNotIn("reference_solutions", q)
                    self.assertNotIn("hidden_test_cases", q)
                    if q["id"] == "valid-anagram":
                        self.assertNotIn("sorted(s)", q["starter_code"]["python"])

                # Clicking Prepare again for same job does not create duplicate and preserves exact question order
                rec_ai_again = client.post("/job-coding-prep/recommend", json=ai_job, headers=headers_a).json()
                self.assertEqual(
                    [q["id"] for q in rec_ai_again["questions"]],
                    [q["id"] for q in ai_data["questions"]],
                )
                preps_list = client.get("/job-coding-prep/preparations", headers=headers_a).json()
                self.assertEqual(preps_list["total"], 2)  # ai_job + fe_job

                # Same company with a different role creates its own separate workspace
                ai_job_2 = {
                    "job_id": "ai-102",
                    "title": "Backend Engineer",
                    "company": "NeuralWorks",
                    "location": "Remote",
                    "description": "FastAPI and PostgreSQL.",
                }
                client.post("/job-coding-prep/recommend", json=ai_job_2, headers=headers_a)
                preps_list_after = client.get("/job-coding-prep/preparations", headers=headers_a).json()
                self.assertEqual(preps_list_after["total"], 3)
                self.assertTrue(all(p["status"] == "Not Started" for p in preps_list_after["preparations"]))

                target_q = ai_data["questions"][0]
                ai_job_key = ai_data["job_key"]
                fe_job_key = fe_data["job_key"]

                # 2. Wrong answer does NOT mark solved
                coding_router._get_sandbox_provider = lambda: _FakeProvider("wrong_answer")
                sub_fail = client.post(
                    "/job-coding-prep/submit",
                    json={
                        "job_key": ai_job_key,
                        "problem_id": target_q["id"],
                        "language": "python",
                        "source_code": "print(0)",
                    },
                    headers=headers_a,
                )
                self.assertEqual(sub_fail.status_code, 200)
                self.assertFalse(sub_fail.json()["solved"])

                # 3. Run samples does NOT mark solved
                coding_router._get_sandbox_provider = lambda: _FakeProvider("accepted")
                run_ok = client.post(
                    "/job-coding-prep/run",
                    json={
                        "problem_id": target_q["id"],
                        "language": "python",
                        "source_code": "print(1)",
                        "mode": "samples",
                    },
                    headers=headers_a,
                )
                self.assertEqual(run_ok.status_code, 200)
                self.assertEqual(run_ok.json()["overall_verdict"], "accepted")
                prog_after_run = client.get(f"/job-coding-prep/progress/{ai_job_key}", headers=headers_a).json()
                self.assertEqual(prog_after_run["solved_ids"], [])

                # 4. Accepted submit marks solved for user A + ai_job_key only
                sub_ok = client.post(
                    "/job-coding-prep/submit",
                    json={
                        "job_key": ai_job_key,
                        "problem_id": target_q["id"],
                        "language": "python",
                        "source_code": "print(1)",
                    },
                    headers=headers_a,
                )
                self.assertEqual(sub_ok.status_code, 200)
                self.assertTrue(sub_ok.json()["solved"])

                # Continue Preparation (GET /preparations/{job_key}) restores exact order, solved state, and In Progress status
                continued = client.get(f"/job-coding-prep/preparations/{ai_job_key}", headers=headers_a).json()
                self.assertEqual(continued["solved_count"], 1)
                self.assertEqual(continued["status"], "In Progress")
                self.assertEqual(
                    [q["id"] for q in continued["questions"]],
                    [q["id"] for q in ai_data["questions"]],
                )

                # Separate per job
                fe_prog_a = client.get(f"/job-coding-prep/progress/{fe_job_key}", headers=headers_a).json()
                self.assertEqual(fe_prog_a["solved_ids"], [])

                # Separate per user (Bob cannot see Alice's preparations or progress)
                preps_b = client.get("/job-coding-prep/preparations", headers=headers_b).json()
                self.assertEqual(preps_b["total"], 0)
                self.assertEqual(
                    client.get(f"/job-coding-prep/preparations/{ai_job_key}", headers=headers_b).status_code,
                    404,
                )
                ai_prog_b = client.get(f"/job-coding-prep/progress/{ai_job_key}", headers=headers_b).json()
                self.assertEqual(ai_prog_b["solved_ids"], [])
            finally:
                job_coding_prep._PROGRESS_DIR = orig_progress_dir
                main._USERS_FILE = orig_users_file
                coding_router._get_sandbox_provider = orig_get_provider


if __name__ == "__main__":
    unittest.main()

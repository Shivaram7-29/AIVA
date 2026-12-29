"""Focused regression tests for the Groq free-plan request guard."""

import asyncio
import json
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path

import pymupdf


BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import main  # noqa: E402


class _FakeUpload:
    def __init__(self, contents: bytes, filename: str = "resume.pdf"):
        self.content_type = "application/pdf"
        self.filename = filename
        self._contents = contents

    async def read(self) -> bytes:
        return self._contents


class _FakeGroq:
    def __init__(self, response: str = '{"ok": true}'):
        self.calls = []
        self.response = response
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        response = self.response
        if isinstance(response, list):
            response = response.pop(0)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=response),
                    finish_reason="stop",
                )
            ]
        )


def _make_pdf(text: str) -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    result = document.tobytes()
    document.close()
    return result


class GroqBudgetTests(unittest.TestCase):
    def test_interview_answer_returns_feedback_without_next_question(self):
        original = main.call_ai_json
        try:
            main.call_ai_json = lambda prompt, max_tokens=0: {
                "feedback": {
                    "score": 8,
                    "verdict": "Strong answer",
                    "acceptable": True,
                    "strengths": ["Clear explanation"],
                    "weaknesses": ["Add a concrete metric"],
                    "better_answer": "I would add one measurable project outcome.",
                    "actionable_feedback": "Use one specific example next time.",
                },
                "next_question": {"question": "This must not be returned"},
            }
            response = asyncio.run(main.evaluate_answer(main.AnswerRequest(
                question="Tell me about yourself.",
                answer="I am a computer science student with a backend project.",
                role="Software Engineer",
                interview_type="HR",
            )))
        finally:
            main.call_ai_json = original

        self.assertIn("feedback", response)
        self.assertNotIn("next_question", response)
        self.assertEqual(response["feedback"]["score"], 8)
        self.assertTrue(response["feedback"]["acceptable"])

    def test_interview_next_is_a_separate_explicit_operation(self):
        original = main.call_ai_json
        try:
            main.call_ai_json = lambda prompt, max_tokens=0: {
                "question": "Tell me about a project where you improved reliability.",
                "question_number": 2,
                "difficulty": "Medium",
                "topic": "Projects",
                "hint": "Use the situation, action, result structure.",
            }
            response = asyncio.run(main.next_interview_question(main.NextInterviewQuestionRequest(
                role="Software Engineer",
                interview_type="HR",
                question_number=1,
                current_question="Tell me about yourself.",
                current_answer="I built a backend project.",
                current_feedback={"score": 7, "weaknesses": ["Add detail"]},
                history=[{"question": "Tell me about yourself.", "answer": "I built a backend project.", "score": 7}],
            )))
        finally:
            main.call_ai_json = original

        self.assertEqual(response["question_number"], 2)
        self.assertIn("reliability", response["question"])

    def test_interview_start_normalises_one_question(self):
        original = main.call_ai_json
        try:
            main.call_ai_json = lambda prompt, max_tokens=0: {
                "question": "Why do you want this role?",
                "question_number": 1,
                "difficulty": "Easy",
                "topic": "Motivation",
            }
            response = asyncio.run(main.start_interview(main.StartInterviewRequest(
                role="Data Scientist",
                interview_type="Technical",
            )))
        finally:
            main.call_ai_json = original

        self.assertEqual(response["question_number"], 1)
        self.assertEqual(response["topic"], "Motivation")

    def test_hr_start_always_uses_introduction_phase(self):
        response = asyncio.run(main.start_interview(main.StartInterviewRequest(
            role="Data Scientist",
            interview_type="HR",
        )))

        self.assertEqual(response["question_number"], 1)
        self.assertEqual(response["topic"], "Introduction")
        self.assertEqual(response["phase"], "introduction")
        self.assertIn("introduce yourself", response["question"].lower())

    def test_interview_prompt_uses_compact_resume_profile(self):
        original = main.call_ai_json
        captured = {}
        try:
            def fake_call(prompt, max_tokens=0):
                captured["prompt"] = prompt
                return {
                    "question": "Can you explain the LangChain project?",
                    "question_number": 1,
                    "difficulty": "Medium",
                    "topic": "Projects",
                }

            main.call_ai_json = fake_call
            asyncio.run(main.start_interview(main.StartInterviewRequest(
                role="ML Engineer",
                interview_type="Technical",
                candidate_profile={
                    "programming_languages": ["Python"],
                    "technologies": ["LangChain", "RAG"],
                    "projects": ["Built a RAG-based application"],
                },
            )))
        finally:
            main.call_ai_json = original

        self.assertIn("LangChain", captured["prompt"])
        self.assertIn("RAG-based application", captured["prompt"])
        self.assertIn("verified details", captured["prompt"])

    def test_coding_next_prompt_stays_coding_and_adapts_difficulty(self):
        original = main.call_ai_json
        captured = {}
        try:
            def fake_call(prompt, max_tokens=0):
                captured["prompt"] = prompt
                return {
                    "question": "How would you detect a cycle in a linked list?",
                    "question_number": 2,
                    "difficulty": "Medium",
                    "topic": "Linked Lists",
                }

            main.call_ai_json = fake_call
            asyncio.run(main.next_interview_question(main.NextInterviewQuestionRequest(
                role="Software Engineer",
                interview_type="Coding",
                question_number=1,
                current_question="Find two numbers that add up to a target.",
                current_answer="I would use a hash map.",
                current_feedback={"score": 9, "weaknesses": []},
                current_difficulty="Easy",
                history=[{
                    "question": "Find two numbers that add up to a target.",
                    "answer": "I would use a hash map.",
                    "score": 9,
                }],
            )))
        finally:
            main.call_ai_json = original

        self.assertIn("ROUND RULES — CODING", captured["prompt"])
        self.assertIn("Do not ask HR", captured["prompt"])
        self.assertIn("Increase difficulty", captured["prompt"])
        self.assertIn('CURRENT DIFFICULTY: "Easy"', captured["prompt"])

    def test_pdf_extraction_uses_pymupdf(self):
        pdf = _make_pdf("Skills\nPython, React\nEducation\nB.Tech Computer Science")
        text, pages = main._extract_pdf_text(pdf)
        self.assertEqual(pages, 1)
        self.assertIn("Python, React", text)

    def test_resume_compaction_preserves_required_sections(self):
        sections = "\n\n".join(
            [
                "SUMMARY\n" + "Candidate summary. " * 120,
                "EXPERIENCE\n" + "Built production services with measurable results. " * 180,
                "PROJECTS\n" + "Project used Python, React, SQL and REST APIs. " * 180,
                "SKILLS\nPython React SQL Git Docker",
                "EDUCATION\nB.Tech Computer Science, Example University, 2026",
                "CERTIFICATIONS\nAWS Cloud Practitioner",
                "ACHIEVEMENTS\nHackathon finalist",
            ]
        )
        compacted = main._compact_resume_for_ai(sections, max_tokens=1800)
        for label in ("SUMMARY", "EXPERIENCE", "PROJECTS", "SKILLS",
                      "EDUCATION", "CERTIFICATIONS", "ACHIEVEMENTS"):
            self.assertIn(f"[{label}]", compacted)
        self.assertIn("B.Tech Computer Science", compacted)
        self.assertIn("AWS Cloud Practitioner", compacted)
        self.assertLessEqual(main._estimate_tokens(compacted), 1800)

    def test_combined_prompt_compacts_jobs_and_deduplicates_descriptions(self):
        resume = "\n".join(
            [
                "EXPERIENCE",
                "Built APIs with Python and FastAPI.",
                "PROJECTS",
                "Created a React frontend backed by REST services.",
                "SKILLS",
                "Python React FastAPI SQL",
                "EDUCATION",
                "B.Tech Computer Science",
                "CERTIFICATIONS",
                "Cloud fundamentals",
            ]
        ) * 200
        jobs = [
            {
                "id": str(index),
                "title": f"Junior Python Developer {index}",
                "company": "Example Co",
                "location": "India",
                "description": "Python REST API SQL required. " * 100,
            }
            for index in range(10)
        ]
        prompt = main._build_combined_recommend_prompt(
            resume, jobs, candidate_profile={"target_roles": ["Python Developer"]}
        )
        self.assertLessEqual(main._estimate_tokens(prompt), 5200)
        self.assertEqual(prompt.count("(same description as another listing"), 9)
        self.assertNotIn("\nredirect_url:", prompt)
        self.assertNotIn('"redirect_url":', prompt)

    def test_mocked_transport_receives_safe_total_request(self):
        fake = _FakeGroq()
        old_client = main.client
        old_fallbacks = main.GROQ_FALLBACK_MODELS
        try:
            main.client = fake
            main.GROQ_FALLBACK_MODELS = []
            main._groq_chat("RESUME:\n" + ("large resume line. " * 10000),
                            max_tokens=8192)
        finally:
            main.client = old_client
            main.GROQ_FALLBACK_MODELS = old_fallbacks

        self.assertEqual(len(fake.calls), 1)
        request = fake.calls[0]
        prompt = request["messages"][1]["content"]
        total = (
            main._estimate_tokens(request["messages"][0]["content"])
            + main._estimate_tokens(prompt)
            + request["max_tokens"]
        )
        self.assertLessEqual(total, main._GROQ_SAFE_REQUEST_TOKENS)
        self.assertLess(request["max_tokens"], 8192)

    def test_agent_pipeline_mocked_end_to_end(self):
        pdf = _make_pdf(
            "EXPERIENCE\nPython intern\nPROJECTS\nReact and FastAPI project\n"
            "SKILLS\nPython React FastAPI SQL\nEDUCATION\nB.Tech Computer Science\n"
            "CERTIFICATIONS\nAWS Cloud Practitioner"
        )
        jobs = [
            {
                "id": "job-1",
                "title": "Junior Python Developer",
                "company": "Example Co",
                "location": "India",
                "description": "Required: Python, REST APIs, SQL.",
                "salary_min": 100,
                "salary_max": 200,
                "created": "2026-09-01",
                "redirect_url": "https://example.com/job-1",
            }
        ]
        profile = {
            "name": "Candidate",
            "location": "India",
            "email": "candidate@example.com",
            "education": [{"degree": "B.Tech"}],
            "programming_languages": ["Python"],
            "frameworks": ["FastAPI", "React"],
            "libraries": [],
            "databases": ["SQL"],
            "cloud_devops": [],
            "technical_skills": ["REST APIs"],
            "soft_skills": [],
            "projects": ["React and FastAPI project"],
            "work_experience": ["Python intern"],
            "certifications": ["AWS Cloud Practitioner"],
            "target_roles": ["Python Developer"],
            "experience_level": "Entry Level",
        }
        matching = {
            "candidate_profile": {
                "name": "Candidate",
                "programming_languages": ["Python"],
                "frameworks_and_tools": ["FastAPI", "React"],
                "skills": [],
                "experience": ["Python intern"],
                "target_roles": ["Python Developer"],
                "education": ["B.Tech"],
            },
            "matched_jobs": [{
                "job_id": "job-1",
                "title": "Junior Python Developer",
                "company": "Example Co",
                "location": "India",
                "match_score": 88,
                "matched_skills": ["Python", "REST APIs"],
                "missing_skills": [],
                "experience_match": "Strong",
                "evidence": ["Python internship and FastAPI project"],
                "match_summary": "Strong technical alignment for an entry-level role.",
            }],
        }

        old_search = main._smart_search_adzuna
        old_client = main.client
        old_fallbacks = main.GROQ_FALLBACK_MODELS

        fake = _FakeGroq(json.dumps(matching))

        try:
            main.client = fake
            main.GROQ_FALLBACK_MODELS = []
            main.groq_token_budget.reset_for_tests()
            main._groq_result_cache.clear()
            main._smart_search_adzuna = lambda queries, location: (jobs, [])
            results = [
                asyncio.run(main.agent_run(
                    _FakeUpload(pdf), location="India", target_role=""
                ))
                for _ in range(3)
            ]
            result = results[-1]
        finally:
            main._smart_search_adzuna = old_search
            main.client = old_client
            main.GROQ_FALLBACK_MODELS = old_fallbacks

        # The normal Job Search path now uses deterministic profile/query
        # extraction and exactly one compact semantic matching call.
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual([item["jobs_found"] for item in results], [1, 1, 1])
        for request in fake.calls:
            request_tokens = (
                main._estimate_tokens(request["messages"][0]["content"])
                + main._estimate_tokens(request["messages"][1]["content"])
                + request["max_tokens"]
            )
            self.assertLessEqual(request_tokens, main._GROQ_SAFE_REQUEST_TOKENS)
        self.assertEqual(result["candidate_profile"]["name"], "Candidate")
        self.assertEqual(result["matched_jobs"][0]["job_id"], "job-1")
        self.assertEqual(result["matched_jobs"][0]["match_score"], 88)
        self.assertEqual(result["matched_jobs"][0]["redirect_url"],
                         "https://example.com/job-1")
        self.assertEqual(result["_debug"]["jobs_after_filter"], 1)
        self.assertEqual(result["_debug"]["ai_mode"], "groq")

    def test_rolling_budget_waits_instead_of_overbooking(self):
        budget = main.GroqTokenBudget(budget=100, window_seconds=0.01)
        budget.reserve(70)
        self.assertEqual(budget.used(), 70)
        budget.reserve(30)
        self.assertLessEqual(budget.used(), 100)

    def test_groq_cache_avoids_duplicate_transport_calls(self):
        fake = _FakeGroq('{"cached": true}')
        old_client = main.client
        old_fallbacks = main.GROQ_FALLBACK_MODELS
        try:
            main.client = fake
            main.GROQ_FALLBACK_MODELS = []
            main.groq_token_budget.reset_for_tests()
            main._groq_result_cache.clear()
            first = main._groq_chat("cache me", max_tokens=300)
            second = main._groq_chat("cache me", max_tokens=300)
        finally:
            main.client = old_client
            main.GROQ_FALLBACK_MODELS = old_fallbacks
        self.assertEqual(first, second)
        self.assertEqual(len(fake.calls), 1)

    def test_deterministic_fallback_returns_evidence_and_missing_skills(self):
        resume = (
            "Alex Candidate\n"
            "EXPERIENCE\nPython intern building REST APIs with FastAPI.\n"
            "PROJECTS\nBuilt a React dashboard backed by PostgreSQL.\n"
            "SKILLS\nPython FastAPI React PostgreSQL\n"
            "EDUCATION\nB.Tech Computer Science\n"
        )
        profile = main._build_deterministic_candidate_profile(resume, "fresher")
        result = main._deterministic_match_jobs(
            resume,
            [{
                "id": "job-2",
                "title": "Junior Python Developer",
                "company": "Example",
                "location": "India",
                "description": "Required: Python, FastAPI, Docker. 2 years experience.",
            }],
            profile,
            "India",
        )[0]
        self.assertIn("Python", result["matched_skills"])
        self.assertIn("Docker", result["missing_skills"])
        self.assertTrue(result["evidence"])
        self.assertGreaterEqual(result["match_score"], 1)

    def test_agent_returns_jobs_when_groq_is_unconfigured(self):
        pdf = _make_pdf(
            "Alex Candidate\nEXPERIENCE\nPython intern building REST APIs.\n"
            "PROJECTS\nReact dashboard\nSKILLS\nPython React FastAPI\n"
            "EDUCATION\nB.Tech Computer Science"
        )
        jobs = [{
            "id": "fallback-job",
            "title": "Junior Python Developer",
            "company": "Example Co",
            "location": "India",
            "description": "Required: Python, FastAPI, Docker.",
            "redirect_url": "https://example.com/fallback-job",
        }]
        old_search = main._smart_search_adzuna
        old_client = main.client
        old_fallbacks = main.GROQ_FALLBACK_MODELS
        try:
            main.client = None
            main.GROQ_FALLBACK_MODELS = []
            main._smart_search_adzuna = lambda queries, location: (jobs, [])
            result = asyncio.run(main.agent_run(
                _FakeUpload(pdf), location="India", target_role=""
            ))
        finally:
            main._smart_search_adzuna = old_search
            main.client = old_client
            main.GROQ_FALLBACK_MODELS = old_fallbacks
        self.assertEqual(result["jobs_found"], 1)
        self.assertEqual(result["matched_jobs"][0]["job_id"], "fallback-job")
        self.assertEqual(result["_debug"]["ai_mode"], "deterministic_fallback")

    def test_browser_agent_mapping_is_deterministic_and_does_not_invent(self):
        profile = {
            "name": "Alex Candidate",
            "email": "alex@example.com",
            "phone": "+91 9000000000",
            "university": "Example University",
        }
        prepared = {"form_fields": {}, "application_answers": {}}
        email_field = {
            "label": "Email Address", "name": "email", "input_type": "email",
            "context": "", "required": True,
        }
        work_auth_field = {
            "label": "Are you authorized to work?", "name": "work_auth",
            "input_type": "text", "context": "", "required": True,
        }
        self.assertEqual(
            main._map_agent_field(email_field, profile, prepared)[:2],
            ("alex@example.com", "candidate_profile.email"),
        )
        value, source, reason = main._map_agent_field(work_auth_field, profile, prepared)
        self.assertEqual((value, source), ("", ""))
        self.assertIn("Required field", reason)

    def test_agent_profile_ignores_placeholders_and_prefers_logged_in_user(self):
        profile = {"name": "Other Person", "email": "other@example.com", "phone": "Not specified"}
        form_fields = {"full_name": "Other Person", "email": "other@example.com", "linkedin": "N/A"}
        main._apply_candidate_user_override(profile, form_fields, {"name": "Logged In User", "email": "me@example.com"})
        self.assertEqual(profile["email"], "me@example.com")
        self.assertEqual(form_fields["email"], "me@example.com")
        self.assertEqual(profile["name"], "Logged In User")
        prepared = {"form_fields": form_fields, "application_answers": {}}
        self.assertEqual(main._agent_profile_value(profile, prepared, "phone"), "")
        self.assertEqual(main._agent_profile_value(profile, prepared, "linkedin"), "")

    def test_browser_agent_submit_handles_slow_response_and_prevents_duplicate_retry(self):
        class FakeLocator:
            def __init__(self, count_val=1, text_val="", click_exc=None, text_exc=None):
                self._count = count_val
                self._text = text_val
                self._click_exc = click_exc
                self._text_exc = text_exc
                self.click_calls = 0

            @property
            def first(self):
                return self

            def count(self):
                return self._count

            def is_visible(self):
                return True

            def nth(self, _idx):
                return self

            def click(self, timeout=None):
                self.click_calls += 1
                if self._click_exc:
                    raise self._click_exc

            def inner_text(self, timeout=None):
                if self._text_exc:
                    raise self._text_exc
                return self._text

        class FakePage:
            def __init__(self, submit_loc, body_loc, url="https://jobs.example.com/apply"):
                self.url = url
                self._submit_loc = submit_loc
                self._body_loc = body_loc

            def title(self):
                return "Apply"

            def wait_for_load_state(self, *_args, **_kwargs):
                raise main.PlaywrightTimeoutError("navigation timeout")

            def wait_for_timeout(self, _ms):
                pass

            def locator(self, selector):
                if selector == "body":
                    return self._body_loc
                if "password" in selector:
                    return FakeLocator(count_val=0)
                if selector == "input,textarea,select":
                    return FakeLocator(count_val=1)
                return self._submit_loc

        # Case 1: Submit clicked, page body times out -> Verification Required, no duplicate retry
        submit_loc = FakeLocator(count_val=1)
        body_loc = FakeLocator(text_exc=main.PlaywrightTimeoutError("body timeout"))
        worker = main.BrowserApplicationWorker("https://jobs.example.com/apply", {}, {}, {}, "resume.pdf")
        worker.page = FakePage(submit_loc, body_loc)
        worker.mapped_fields = []
        # Fast-forward deadline by temporarily overriding time.monotonic in _detect_submission_outcome
        orig_monotonic = main.time.monotonic
        ticks = iter([0.0, 15.0, 15.0])
        main.time.monotonic = lambda: next(ticks, 15.0)
        try:
            result = worker.submit({})
        finally:
            main.time.monotonic = orig_monotonic
        self.assertEqual(result["status"], "Submitted - Verification Required")
        self.assertEqual(submit_loc.click_calls, 1)
        self.assertTrue(worker.submit_attempted)
        retry_result = worker.submit({})
        self.assertTrue(retry_result.get("already_attempted"))
        self.assertEqual(submit_loc.click_calls, 1)

        # Case 2: Click itself times out -> Verification Required, never retries
        click_timeout_loc = FakeLocator(count_val=1, click_exc=main.PlaywrightTimeoutError("click timeout"))
        worker2 = main.BrowserApplicationWorker("https://jobs.example.com/apply", {}, {}, {}, "resume.pdf")
        worker2.page = FakePage(click_timeout_loc, FakeLocator(text_val=""))
        res2 = worker2.submit({})
        self.assertEqual(res2["status"], "Submitted - Verification Required")
        self.assertTrue(worker2.submit_attempted)
        self.assertEqual(click_timeout_loc.click_calls, 1)

        # Case 3: Post-submit CAPTCHA -> Manual Verification Required (not Submitted)
        captcha_body = FakeLocator(text_val="please complete recaptcha before continuing")
        worker3 = main.BrowserApplicationWorker("https://jobs.example.com/apply", {}, {}, {}, "resume.pdf")
        worker3.page = FakePage(FakeLocator(count_val=1), captcha_body)
        # First call to _agent_sync_blockers (pre-fill) returns no captcha, post-click returns captcha
        call_count = {"n": 0}
        orig_blockers = main._agent_sync_blockers
        def fake_blockers(_page):
            call_count["n"] += 1
            return [] if call_count["n"] == 1 else ["CAPTCHA detected; complete it manually."]
        main._agent_sync_blockers = fake_blockers
        try:
            res3 = worker3.submit({})
        finally:
            main._agent_sync_blockers = orig_blockers
        self.assertEqual(res3["status"], "Manual Verification Required")

        # Case 4: Confirmed submission
        ok_body = FakeLocator(text_val="Thank you for applying! Your application was submitted.")
        worker4 = main.BrowserApplicationWorker("https://jobs.example.com/apply", {}, {}, {}, "resume.pdf")
        worker4.page = FakePage(FakeLocator(count_val=1), ok_body)
        res4 = worker4.submit({})
        self.assertEqual(res4["status"], "Submitted")

    def test_browser_agent_preserves_external_url_and_blocks_adzuna_search_urls(self):
        class FakeLocator:
            def __init__(self, count_val=1, text_val=""):
                self._count = count_val
                self._text = text_val

            @property
            def first(self):
                return self

            def count(self):
                return self._count

            def is_visible(self):
                return True

            def nth(self, _idx):
                return self

            def click(self, timeout=None):
                pass

            def inner_text(self, timeout=None):
                return self._text

        class RedirectingSubmitPage:
            def __init__(self, start_url, post_submit_url, body_text):
                self.url = start_url
                self._post_submit_url = post_submit_url
                self._body_text = body_text

            def title(self):
                return "Application"

            def wait_for_load_state(self, *_args, **_kwargs):
                self.url = self._post_submit_url

            def wait_for_timeout(self, _ms):
                pass

            def locator(self, selector):
                if selector == "body":
                    return FakeLocator(text_val=self._body_text)
                if "password" in selector:
                    return FakeLocator(count_val=0)
                if selector == "input,textarea,select":
                    return FakeLocator(count_val=1)
                loc = FakeLocator(count_val=1)
                orig_click = loc.click
                def click_and_nav(timeout=None):
                    orig_click(timeout=timeout)
                    self.url = self._post_submit_url
                loc.click = click_and_nav
                return loc

        # 1. If post-submit navigates to an Adzuna search URL with a generated answer query,
        #    it must NOT report Submitted and must return the preserved external application URL.
        original_ats_url = "https://boards.greenhouse.io/acme/jobs/12345"
        adzuna_search_url = (
            "https://www.adzuna.in/search?q=The+candidate+is+eager+to+apply+their+strong+Python+skills"
        )
        worker = main.BrowserApplicationWorker(original_ats_url, {}, {}, {}, "resume.pdf")
        worker.page = RedirectingSubmitPage(
            original_ats_url,
            adzuna_search_url,
            "Search results for The candidate is eager to apply",
        )
        result = worker.submit({})
        self.assertEqual(result["status"], "Submitted - Verification Required")
        self.assertEqual(result["url"], original_ats_url)
        self.assertNotIn("adzuna.in/search", result["url"])

        # 2. Disallowed URLs (Adzuna search, localhost dashboard, empty) are rejected by _select_safe_verification_url
        self.assertEqual(
            main._select_safe_verification_url(
                adzuna_search_url,
                "http://localhost:5173/dashboard",
                "http://127.0.0.1:8000/",
                "",
            ),
            "",
        )
        # 3. Missing URL fallback returns empty string rather than inventing a URL
        worker_no_url = main.BrowserApplicationWorker("http://localhost:5173/dashboard", {}, {}, {}, "resume.pdf")
        self.assertEqual(worker_no_url.original_app_url, "")

    def test_application_tracker_save_duplicate_isolation_and_outcomes(self):
        import tempfile
        from fastapi.testclient import TestClient

        orig_dir = main._APPLICATIONS_DIR
        orig_users_file = main._USERS_FILE
        with tempfile.TemporaryDirectory() as tmpdir:
            apps_dir = main.os.path.join(tmpdir, "apps")
            main.os.makedirs(apps_dir, exist_ok=True)
            main._APPLICATIONS_DIR = apps_dir
            main._USERS_FILE = main.os.path.join(tmpdir, "users.json")
            try:
                client = TestClient(main.app)

                # Unauthenticated or forged X-User-Id without valid Bearer token is rejected
                self.assertEqual(client.get("/applications").status_code, 401)
                self.assertEqual(client.get("/applications", headers={"X-User-Id": "user-a"}).status_code, 401)
                self.assertEqual(
                    client.get("/applications", headers={"Authorization": "Bearer invalid.token"}).status_code,
                    401,
                )

                # Sign up two distinct users to obtain cryptographically signed Bearer tokens
                signup_a = client.post(
                    "/auth/signup",
                    json={"name": "User A", "email": "usera@example.com", "password": "password123"},
                )
                self.assertEqual(signup_a.status_code, 200)
                token_a = signup_a.json()["token"]
                user_a_id = signup_a.json()["user"]["id"]

                signup_b = client.post(
                    "/auth/signup",
                    json={"name": "User B", "email": "userb@example.com", "password": "password123"},
                )
                self.assertEqual(signup_b.status_code, 200)
                token_b = signup_b.json()["token"]

                headers_a = {"Authorization": f"Bearer {token_a}"}
                headers_b = {"Authorization": f"Bearer {token_b}"}

                # Tampering with token signature is rejected
                tampered_token = token_a[:-4] + ("AAAA" if not token_a.endswith("AAAA") else "BBBB")
                self.assertEqual(
                    client.get("/applications", headers={"Authorization": f"Bearer {tampered_token}"}).status_code,
                    401,
                )

                payload = {
                    "job_title": "Backend Engineer",
                    "company": "Acme Corp",
                    "location": "Bangalore",
                    "employment_type": "Full Time",
                    "description": "Build FastAPI services.",
                    "job_url": "https://www.adzuna.in/land/ad/999",
                    "external_application_url": "https://boards.greenhouse.io/acme/jobs/999",
                    "job_id": "job-999",
                    "submission_status": "Submitted - Verification Required",
                }

                # 1. Save uncertain submission for user-a (even if body tries to spoof user_id)
                res_save = client.post("/applications", json={**payload, "user_id": "spoofed"}, headers=headers_a)
                self.assertEqual(res_save.status_code, 200)
                body_a = res_save.json()
                app_id = body_a["app_id"]
                self.assertEqual(body_a["application"]["submission_status"], "Submitted - Verification Required")
                self.assertEqual(body_a["application"]["outcome"], "Awaiting response")
                self.assertEqual(body_a["application"]["user_id"], user_a_id)

                # 2. Prevent duplicate save for same user
                res_dup = client.post("/applications", json=payload, headers=headers_a)
                self.assertEqual(res_dup.status_code, 409)

                # 3. User isolation: user-b cannot see or modify user-a's application even if forging X-User-Id
                spoofed_headers_b = {**headers_b, "X-User-Id": user_a_id}
                res_list_b = client.get("/applications", headers=spoofed_headers_b)
                self.assertEqual(res_list_b.status_code, 200)
                self.assertEqual(res_list_b.json()["total"], 0)
                self.assertEqual(client.get(f"/applications/{app_id}", headers=spoofed_headers_b).status_code, 403)
                self.assertEqual(
                    client.patch(f"/applications/{app_id}", json={"outcome": "Shortlisted"}, headers=spoofed_headers_b).status_code,
                    403,
                )
                self.assertEqual(client.delete(f"/applications/{app_id}", headers=spoofed_headers_b).status_code, 403)

                # 4. User-a sees their application
                res_list_a = client.get("/applications", headers=headers_a)
                self.assertEqual(res_list_a.status_code, 200)
                self.assertEqual(res_list_a.json()["total"], 1)

                # 5. Outcome updates preserve submission_status and persist across reads
                res_short = client.patch(
                    f"/applications/{app_id}",
                    json={"outcome": "Shortlisted"},
                    headers=headers_a,
                )
                self.assertEqual(res_short.status_code, 200)
                self.assertEqual(res_short.json()["application"]["outcome"], "Shortlisted")
                self.assertEqual(res_short.json()["application"]["submission_status"], "Submitted - Verification Required")

                res_rej = client.patch(
                    f"/applications/{app_id}",
                    json={"outcome": "Rejected"},
                    headers=headers_a,
                )
                self.assertEqual(res_rej.status_code, 200)
                self.assertEqual(res_rej.json()["application"]["outcome"], "Rejected")

                # Verify persistence via GET
                res_get = client.get(f"/applications/{app_id}", headers=headers_a)
                self.assertEqual(res_get.status_code, 200)
                self.assertEqual(res_get.json()["outcome"], "Rejected")
                self.assertEqual(res_get.json()["submission_status"], "Submitted - Verification Required")
            finally:
                main._APPLICATIONS_DIR = orig_dir
                main._USERS_FILE = orig_users_file

    def test_playwright_available_and_missing_executable_error_is_clear(self):
        self.assertTrue(main.PLAYWRIGHT_AVAILABLE)
        from fastapi.testclient import TestClient

        orig_start = main.BrowserApplicationWorker.start
        main.BrowserApplicationWorker.start = lambda _self: (_ for _ in ()).throw(
            RuntimeError("Executable doesn't exist at C:\\ms-playwright\\chromium")
        )
        try:
            client = TestClient(main.app)
            res = client.post(
                "/application/agent/start",
                files={"file": ("resume.pdf", b"%PDF-1.4\n%fake\n", "application/pdf")},
                data={"job": '{"redirect_url": "https://jobs.example.com/apply"}', "prepared": "{}"},
            )
            self.assertEqual(res.status_code, 503)
            self.assertIn("Chromium browser executable is missing", res.json()["detail"])
        finally:
            main.BrowserApplicationWorker.start = orig_start


if __name__ == "__main__":
    unittest.main()
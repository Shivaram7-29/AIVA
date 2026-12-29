import os
import sys
import types
import unittest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(__file__))

import main  # noqa: E402
import interview_voice  # noqa: E402


class InterviewVoiceTests(unittest.TestCase):
    def test_voice_config_and_no_secret_exposure(self):
        client = TestClient(main.app)
        res = client.get("/interview/voice/config")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["tts_provider"], "edge-tts")
        self.assertEqual(data["tts_voice"], "en-US-GuyNeural")
        self.assertEqual(data["tts_rate"], "-12%")
        self.assertEqual(data["stt_provider"], "groq-whisper")
        self.assertNotIn("api_key", str(data).lower())

    def test_tts_endpoint_validation_success_and_fallback_status(self):
        client = TestClient(main.app)

        # Empty text rejected on both buffered and streaming endpoints
        self.assertEqual(client.post("/interview/voice/tts", json={"text": "   "}).status_code, 400)
        self.assertEqual(client.post("/interview/voice/tts/stream", json={"text": "   "}).status_code, 400)

        orig_synth = interview_voice.synthesize_speech_bytes

        async def fake_synth(text, voice=None, rate="+0%"):
            return b"ID3-fake-mp3-bytes", "audio/mpeg"

        interview_voice.synthesize_speech_bytes = fake_synth
        try:
            res = client.post("/interview/voice/tts", json={"text": "Welcome to the interview."})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.headers["content-type"], "audio/mpeg")
            self.assertEqual(res.content, b"ID3-fake-mp3-bytes")
        finally:
            interview_voice.synthesize_speech_bytes = orig_synth

        async def failing_synth(text, voice=None, rate="+0%"):
            raise RuntimeError("network unreachable")

        interview_voice.synthesize_speech_bytes = failing_synth
        try:
            res_err = client.post("/interview/voice/tts", json={"text": "Hello"})
            self.assertEqual(res_err.status_code, 503)
        finally:
            interview_voice.synthesize_speech_bytes = orig_synth

    def test_transcribe_endpoint_validation_and_groq_whisper(self):
        client = TestClient(main.app)

        # Empty audio rejected
        res_empty = client.post(
            "/interview/voice/transcribe",
            files={"file": ("empty.webm", b"", "audio/webm")},
        )
        self.assertEqual(res_empty.status_code, 400)

        orig_getter = interview_voice._groq_client_getter

        class FakeTranscriptions:
            def create(self, **_kwargs):
                return types.SimpleNamespace(text="I used hash maps to optimize lookups.")

        fake_client = types.SimpleNamespace(
            audio=types.SimpleNamespace(transcriptions=FakeTranscriptions())
        )
        interview_voice.configure_groq_client_getter(lambda: fake_client)
        try:
            res_ok = client.post(
                "/interview/voice/transcribe",
                files={"file": ("answer.webm", b"fake-audio-bytes", "audio/webm")},
            )
            self.assertEqual(res_ok.status_code, 200)
            body = res_ok.json()
            self.assertEqual(body["text"], "I used hash maps to optimize lookups.")
            self.assertEqual(body["provider"], "groq-whisper")
        finally:
            interview_voice.configure_groq_client_getter(orig_getter)

        # Missing Groq client returns 503
        interview_voice.configure_groq_client_getter(lambda: None)
        try:
            res_no_client = client.post(
                "/interview/voice/transcribe",
                files={"file": ("answer.webm", b"fake-audio-bytes", "audio/webm")},
            )
            self.assertEqual(res_no_client.status_code, 503)
        finally:
            interview_voice.configure_groq_client_getter(orig_getter)

    def test_interview_start_and_feedback_include_conversational_fields(self):
        client = TestClient(main.app)
        res = client.post(
            "/interview/start",
            json={"role": "Backend Engineer", "interview_type": "HR", "candidate_profile": {}},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("spoken_intro", data)
        self.assertIn("Arjun Mehta", data["spoken_intro"])
        self.assertTrue(data["question"])

        fb = main._normalise_interview_feedback({
            "score": 8,
            "verdict": "Good",
            "strengths": ["Clear structure"],
            "weaknesses": ["Missing example"],
            "better_answer": "I built two REST APIs using FastAPI.",
        })
        self.assertTrue(fb["spoken_acknowledgement"])
        self.assertTrue(fb["spoken_coaching"])

    def test_word_boundary_conversion_and_timings_endpoint(self):
        wb = interview_voice._word_boundary_to_timing({
            "type": "WordBoundary",
            "offset": 10_000_000,  # 1000 ms
            "duration": 4_500_000,  # 450 ms
            "text": "Hello",
        })
        self.assertEqual(wb, {"word": "Hello", "startMs": 1000.0, "endMs": 1450.0})

        interview_voice._store_timings_entry("test-stream-1", [wb], done=True)
        client = TestClient(main.app)
        res = client.get("/interview/voice/tts/timings/test-stream-1")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["done"])
        self.assertEqual(len(body["timings"]), 1)
        self.assertEqual(body["timings"][0]["word"], "Hello")

        res_missing = client.get("/interview/voice/tts/timings/unknown-stream")
        self.assertEqual(res_missing.status_code, 200)
        self.assertEqual(res_missing.json()["timings"], [])


if __name__ == "__main__":
    unittest.main()

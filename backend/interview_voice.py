"""Modular voice services (STT via Groq Whisper + TTS via edge-tts) for AI Interview."""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import Any, Callable, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

try:
    import edge_tts
    EDGE_TTS_AVAILABLE = True
except ImportError:
    edge_tts = None
    EDGE_TTS_AVAILABLE = False

DEFAULT_TTS_VOICE = os.getenv("INTERVIEW_TTS_VOICE", "en-US-GuyNeural")
DEFAULT_TTS_RATE = os.getenv("INTERVIEW_TTS_RATE", "-12%")
DEFAULT_STT_MODEL = os.getenv("INTERVIEW_STT_MODEL", "whisper-large-v3-turbo")
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB
TTS_ATTEMPT_TIMEOUT_SECONDS = 3.5
_TTS_CACHE_MAX = 32
_TTS_TIMINGS_MAX = 64
_tts_cache: dict[tuple[str, str, str], tuple[bytes, list[dict[str, Any]]]] = {}
_tts_timings_store: dict[str, dict[str, Any]] = {}

router = APIRouter(prefix="/interview/voice", tags=["interview-voice"])

_groq_client_getter: Optional[Callable[[], Any]] = None


def configure_groq_client_getter(getter: Callable[[], Any]) -> None:
    global _groq_client_getter
    _groq_client_getter = getter


def _get_groq_client() -> Any:
    return _groq_client_getter() if _groq_client_getter else None


def _store_timings_entry(stream_id: str, timings: list[dict[str, Any]], done: bool = False) -> None:
    if len(_tts_timings_store) >= _TTS_TIMINGS_MAX and stream_id not in _tts_timings_store:
        _tts_timings_store.pop(next(iter(_tts_timings_store)), None)
    _tts_timings_store[stream_id] = {"timings": timings, "done": done}


def _word_boundary_to_timing(item: dict[str, Any]) -> Optional[dict[str, Any]]:
    if item.get("type") != "WordBoundary":
        return None
    word = str(item.get("text") or "").strip()
    if not word:
        return None
    offset_ticks = float(item.get("offset") or 0.0)
    duration_ticks = float(item.get("duration") or 0.0)
    start_ms = round(offset_ticks / 10000.0, 2)
    end_ms = round((offset_ticks + max(0.0, duration_ticks)) / 10000.0, 2)
    return {"word": word, "startMs": start_ms, "endMs": max(start_ms + 20.0, end_ms)}


async def _stream_edge_tts_with_timings(text: str, voice: str, rate: str) -> tuple[bytes, list[dict[str, Any]]]:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate, boundary="WordBoundary")
    chunks: list[bytes] = []
    timings: list[dict[str, Any]] = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
        else:
            wb = _word_boundary_to_timing(chunk)
            if wb:
                timings.append(wb)
    return b"".join(chunks), timings


async def synthesize_speech_bytes(
    text: str,
    voice: Optional[str] = None,
    rate: Optional[str] = None,
    timings_out: Optional[list[dict[str, Any]]] = None,
) -> tuple[bytes, str]:
    """Synthesize speech audio using edge-tts with bounded timeout, fallback voice, and small cache."""
    if not EDGE_TTS_AVAILABLE:
        raise RuntimeError("edge-tts is not installed in the backend environment.")
    clean = " ".join(str(text or "").split()).strip()
    if not clean:
        raise ValueError("Text for speech synthesis cannot be empty.")
    if len(clean) > 2500:
        clean = clean[:2500]
    chosen_voice = (voice or DEFAULT_TTS_VOICE).strip() or DEFAULT_TTS_VOICE
    chosen_rate = (rate or DEFAULT_TTS_RATE).strip() or DEFAULT_TTS_RATE
    cache_key = (clean, chosen_voice, chosen_rate)
    if cache_key in _tts_cache:
        cached_bytes, cached_timings = _tts_cache[cache_key]
        if timings_out is not None:
            timings_out.extend(cached_timings)
        return cached_bytes, "audio/mpeg"

    candidate_voices = list(dict.fromkeys([chosen_voice, "en-US-BrianNeural", "en-US-AndrewNeural"]))

    last_exc: Optional[Exception] = None
    for candidate_voice in candidate_voices:
        try:
            audio_bytes, timings = await asyncio.wait_for(
                _stream_edge_tts_with_timings(clean, candidate_voice, chosen_rate),
                timeout=TTS_ATTEMPT_TIMEOUT_SECONDS,
            )
            if audio_bytes:
                if len(_tts_cache) >= _TTS_CACHE_MAX:
                    _tts_cache.pop(next(iter(_tts_cache)), None)
                _tts_cache[cache_key] = (audio_bytes, timings)
                if timings_out is not None:
                    timings_out.extend(timings)
                return audio_bytes, "audio/mpeg"
        except Exception as exc:
            last_exc = exc
            await asyncio.sleep(0.1)
    raise RuntimeError(f"TTS provider failed after retry: {last_exc or 'empty audio'}")


def transcribe_audio_bytes(audio_bytes: bytes, filename: str = "answer.webm", content_type: str = "audio/webm") -> dict[str, str]:
    """Transcribe recorded candidate audio using Groq Whisper (request-based, non-streaming)."""
    if not audio_bytes:
        raise ValueError("Audio file is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio file exceeds 10MB limit.")

    client = _get_groq_client()
    if client is None:
        raise RuntimeError("Groq AI client is unavailable. Configure GROQ_API_KEY in backend/.env.")

    safe_name = filename or "answer.webm"
    result = client.audio.transcriptions.create(
        file=(safe_name, audio_bytes, content_type or "audio/webm"),
        model=DEFAULT_STT_MODEL,
        language="en",
        response_format="json",
    )
    transcript = str(getattr(result, "text", "") or "").strip()
    return {
        "text": transcript,
        "model": DEFAULT_STT_MODEL,
        "provider": "groq-whisper",
    }


class TTSRequest(BaseModel):
    text: str
    voice: Optional[str] = None
    rate: str = DEFAULT_TTS_RATE


@router.get("/config")
async def get_voice_config():
    return {
        "tts_provider": "edge-tts",
        "tts_voice": DEFAULT_TTS_VOICE,
        "tts_rate": DEFAULT_TTS_RATE,
        "tts_available": EDGE_TTS_AVAILABLE,
        "stt_provider": "groq-whisper",
        "stt_model": DEFAULT_STT_MODEL,
        "stt_available": _get_groq_client() is not None,
    }


@router.post("/tts")
async def interview_tts(req: TTSRequest):
    if not str(req.text or "").strip():
        raise HTTPException(status_code=400, detail="Text cannot be empty.")
    try:
        audio_bytes, media_type = await synthesize_speech_bytes(req.text, voice=req.voice, rate=req.rate)
        clean = " ".join(str(req.text or "").split()).strip()[:2500]
        chosen_voice = (req.voice or DEFAULT_TTS_VOICE).strip() or DEFAULT_TTS_VOICE
        cached = _tts_cache.get((clean, chosen_voice, req.rate))
        timings = list(cached[1]) if cached else []
        stream_id = uuid.uuid4().hex[:16]
        _store_timings_entry(stream_id, timings, done=True)
        return Response(
            content=audio_bytes,
            media_type=media_type,
            headers={"X-TTS-Stream-Id": stream_id},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        print(f"[InterviewVoice][TTS] Synthesis failed: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=503, detail=f"Voice synthesis unavailable: {type(exc).__name__}")


@router.get("/tts/timings/{stream_id}")
async def interview_tts_timings(stream_id: str):
    entry = _tts_timings_store.get(stream_id)
    if not entry:
        return {"stream_id": stream_id, "done": True, "timings": []}
    return {
        "stream_id": stream_id,
        "done": bool(entry.get("done")),
        "timings": list(entry.get("timings") or []),
    }


@router.post("/tts/stream")
async def interview_tts_stream(req: TTSRequest):
    """Stream edge-tts MP3 chunks as soon as the first audio chunk arrives, recording WordBoundary timings."""
    clean = " ".join(str(req.text or "").split()).strip()
    if not clean:
        raise HTTPException(status_code=400, detail="Text cannot be empty.")
    if not EDGE_TTS_AVAILABLE:
        raise HTTPException(status_code=503, detail="edge-tts is not installed.")
    if len(clean) > 2500:
        clean = clean[:2500]
    chosen_voice = (req.voice or DEFAULT_TTS_VOICE).strip() or DEFAULT_TTS_VOICE
    cache_key = (clean, chosen_voice, req.rate)
    stream_id = uuid.uuid4().hex[:16]
    if cache_key in _tts_cache:
        cached_bytes, cached_timings = _tts_cache[cache_key]
        _store_timings_entry(stream_id, list(cached_timings), done=True)
        return Response(
            content=cached_bytes,
            media_type="audio/mpeg",
            headers={"X-TTS-Stream-Id": stream_id},
        )

    # Acquire the first chunk before returning StreamingResponse so failures return 503 cleanly
    candidate_voices = list(dict.fromkeys([chosen_voice, "en-US-BrianNeural"]))
    first_chunk: Optional[bytes] = None
    active_gen = None
    active_voice = chosen_voice
    initial_timings: list[dict[str, Any]] = []
    last_exc: Optional[Exception] = None

    for candidate in candidate_voices:
        try:
            communicate = edge_tts.Communicate(
                text=clean,
                voice=candidate,
                rate=req.rate,
                boundary="WordBoundary",
            )
            gen = communicate.stream()
            temp_timings: list[dict[str, Any]] = []

            async def _next_audio_chunk(stream_gen):
                async for item in stream_gen:
                    if item.get("type") == "audio" and item.get("data"):
                        return item["data"]
                    wb = _word_boundary_to_timing(item)
                    if wb:
                        temp_timings.append(wb)
                return None

            chunk = await asyncio.wait_for(_next_audio_chunk(gen), timeout=TTS_ATTEMPT_TIMEOUT_SECONDS)
            if chunk:
                first_chunk = chunk
                active_gen = gen
                active_voice = candidate
                initial_timings = temp_timings
                break
        except Exception as exc:
            last_exc = exc

    if not first_chunk or active_gen is None:
        print(f"[InterviewVoice][TTS-Stream] Failed: {last_exc}")
        raise HTTPException(status_code=503, detail="Streaming voice synthesis unavailable.")

    _store_timings_entry(stream_id, list(initial_timings), done=False)

    async def audio_stream():
        collected = [first_chunk]
        timings_ref = _tts_timings_store[stream_id]["timings"]
        yield first_chunk
        try:
            async for item in active_gen:
                if item.get("type") == "audio" and item.get("data"):
                    data = item["data"]
                    collected.append(data)
                    yield data
                else:
                    wb = _word_boundary_to_timing(item)
                    if wb:
                        timings_ref.append(wb)
            full_bytes = b"".join(collected)
            _tts_timings_store[stream_id]["done"] = True
            if full_bytes and len(_tts_cache) < _TTS_CACHE_MAX:
                _tts_cache[(clean, active_voice, req.rate)] = (full_bytes, list(timings_ref))
        except Exception as exc:
            _tts_timings_store[stream_id]["done"] = True
            print(f"[InterviewVoice][TTS-Stream] Mid-stream error: {type(exc).__name__}: {exc}")

    return StreamingResponse(
        audio_stream(),
        media_type="audio/mpeg",
        headers={"X-TTS-Stream-Id": stream_id},
    )


@router.post("/transcribe")
async def interview_transcribe(file: UploadFile = File(...)):
    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="Recorded audio is empty.")
    if len(contents) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=400, detail="Audio exceeds 10MB limit.")
    try:
        return await asyncio.to_thread(
            transcribe_audio_bytes,
            contents,
            file.filename or "answer.webm",
            file.content_type or "audio/webm",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        print(f"[InterviewVoice][STT] Transcription failed: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=502, detail=f"Speech transcription failed: {type(exc).__name__}")

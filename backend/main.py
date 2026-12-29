from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware

from pydantic import BaseModel, Field
from typing import Any, List, Dict, Optional
import pymupdf  # PyMuPDF (modern import — the legacy 'import fitz' alias is deprecated)
import json
import asyncio
import os
import sys
import time
import traceback
import urllib.request
import urllib.parse
from groq import Groq
import groq
from dotenv import load_dotenv
import hashlib
import hmac
import base64
import secrets
import datetime
import math
import random
import re as stdlib_re
import threading
import tempfile
import uuid
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor

from coding_router import recover_interrupted_coding_attempts, router as coding_router
import job_coding_prep
import interview_voice

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
    PLAYWRIGHT_AVAILABLE = True
    _PLAYWRIGHT_IMPORT_ERROR = ""
except ImportError as _pw_exc:
    sync_playwright = None
    PlaywrightTimeoutError = TimeoutError
    PLAYWRIGHT_AVAILABLE = False
    _PLAYWRIGHT_IMPORT_ERROR = f"{type(_pw_exc).__name__}: {_pw_exc}"
    print(f"[BrowserAgent] Playwright import failed in {sys.executable}: {_PLAYWRIGHT_IMPORT_ERROR}")

# Load environment variables from .env file
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    _recover_interrupted_aptitude_attempts()
    recover_interrupted_coding_attempts()
    yield


app = FastAPI(title="InterviewAI Backend", lifespan=_app_lifespan)

# Allow React frontend (localhost:5173) to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-TTS-Stream-Id"],
)
app.include_router(coding_router)
job_coding_prep.configure_auth_resolver(lambda req: _resolve_application_user_id(req))
app.include_router(job_coding_prep.router)
interview_voice.configure_groq_client_getter(lambda: client)
app.include_router(interview_voice.router)

# ---------- Configure Groq AI (FREE — no billing required) ----------
GROQ_API_KEY = os.getenv("GROQ_API_KEY")

# The model to use — configurable via the GROQ_MODEL environment variable.
# NOTE: Groq decommissioned 'llama-3.3-70b-versatile' (free/developer tier) on
# 2026-08-16. 'openai/gpt-oss-120b' is the current FREE production model and
# fully supports JSON-object mode. Override via backend/.env if needed:
#   GROQ_MODEL=openai/gpt-oss-120b
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_MODEL = (os.getenv("GROQ_MODEL") or "").strip() or DEFAULT_GROQ_MODEL

# Fallback chain — used only when the configured model is unavailable
# (decommissioned / not found for the account). Kept as a separate env var so
# deployments can pin exactly one model if they want strict behaviour.
_GROQ_FALLBACK_ENV = (os.getenv("GROQ_FALLBACK_MODELS") or "").strip()
if _GROQ_FALLBACK_ENV:
    GROQ_FALLBACK_MODELS = [m.strip() for m in _GROQ_FALLBACK_ENV.split(",") if m.strip()]
else:
    GROQ_FALLBACK_MODELS = [m for m in [DEFAULT_GROQ_MODEL, "openai/gpt-oss-20b"] if m != GROQ_MODEL]

def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


# Groq's free plan limit is organization-wide TPM, not a per-request limit.
# Keep both values configurable while defaulting to a conservative budget that
# leaves room for token-estimation differences and other callers in the org.
_GROQ_FREE_TPM_LIMIT = 8000
FREE_TPM_BUDGET = _env_int("GROQ_FREE_TPM_BUDGET", 6000, 1000, _GROQ_FREE_TPM_LIMIT)
_GROQ_SAFE_REQUEST_TOKENS = _env_int(
    "GROQ_SAFE_REQUEST_TOKENS", 5500, 1000, max(1000, FREE_TPM_BUDGET - 200)
)
_GROQ_SAFE_INPUT_TOKENS = _env_int(
    "GROQ_SAFE_INPUT_TOKENS", 4200, 800, max(800, _GROQ_SAFE_REQUEST_TOKENS - 700)
)
_GROQ_MIN_OUTPUT_TOKENS = 256
_GROQ_MAX_OUTPUT_TOKENS = 4096
_GROQ_MAX_RETRIES = 1             # one header-aware retry for transient errors
_GROQ_CACHE_TTL_SECONDS = 600
_GROQ_CACHE_MAX_ENTRIES = 128


class GroqTokenBudget:
    """Process-wide rolling-window reservation guard for Groq organization TPM.

    Reservations use the conservative estimate sent to the SDK
    (system prompt + user prompt + max completion). They are intentionally not
    released after a response: Groq counts the actual usage in its rolling
    window, and holding the estimate is safer than allowing a burst.
    """

    def __init__(self, budget: int = FREE_TPM_BUDGET, window_seconds: float = 60.0):
        self.budget = int(budget)
        self.window_seconds = float(window_seconds)
        self._reservations = deque()
        self._lock = threading.Lock()

    def _purge(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._reservations and self._reservations[0][0] <= cutoff:
            self._reservations.popleft()

    def used(self) -> int:
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            return sum(tokens for _timestamp, tokens in self._reservations)

    def estimated_wait_seconds(self, tokens: int) -> float:
        """Estimate seconds reserve(tokens) would block under the rolling TPM budget."""
        tokens = max(1, int(tokens))
        if tokens > self.budget:
            return float("inf")
        with self._lock:
            now = time.monotonic()
            self._purge(now)
            used = sum(item_tokens for _timestamp, item_tokens in self._reservations)
            if used + tokens <= self.budget:
                return 0.0
            need_to_free = used + tokens - self.budget
            freed = 0
            for ts, item_tokens in self._reservations:
                freed += item_tokens
                if freed >= need_to_free:
                    return max(0.05, ts + self.window_seconds - now + 0.25)
            return self.window_seconds

    def reserve(self, tokens: int) -> None:
        tokens = max(1, int(tokens))
        if tokens > self.budget:
            raise ValueError(
                f"Groq request estimate ({tokens}) exceeds rolling budget ({self.budget})."
            )
        while True:
            with self._lock:
                now = time.monotonic()
                self._purge(now)
                used = sum(item_tokens for _timestamp, item_tokens in self._reservations)
                if used + tokens <= self.budget:
                    self._reservations.append((now, tokens))
                    return
                wait_for = max(
                    0.05,
                    self._reservations[0][0] + self.window_seconds - now + 0.25,
                )
            print(
                f"[Groq] rolling budget full (used={used}, requested={tokens}, "
                f"budget={self.budget}); waiting {wait_for:.2f}s"
            )
            time.sleep(wait_for)

    def reset_for_tests(self) -> None:
        with self._lock:
            self._reservations.clear()


groq_token_budget = GroqTokenBudget()
_groq_result_cache: dict[str, tuple[float, str, str]] = {}
_groq_cache_lock = threading.Lock()

if GROQ_API_KEY:
    client = Groq(api_key=GROQ_API_KEY, max_retries=0)  # retries handled here with backoff
    print(f"[OK] Groq AI configured successfully (model: {GROQ_MODEL})")
else:
    client = None
    print("[WARN] GROQ_API_KEY not found in .env — AI analysis will be unavailable")
    print("[INFO] Get your FREE API key at: https://console.groq.com (no credit card needed)")


class _GroqModelUnavailable(Exception):
    """Internal signal: the configured Groq model does not exist for this
    account (decommissioned / wrong id) — a fallback model should be tried."""


_GROQ_SYSTEM_PROMPT = (
    "You are a helpful AI assistant. Always respond with valid JSON when asked "
    "for JSON output. No markdown fences, no extra text."
)


def _estimate_tokens(text: str) -> int:
    """Conservative, dependency-free token estimate for English/JSON prompts."""
    if not text:
        return 0
    # Four characters/token is a useful upper-bound estimate for these prompts.
    return max(1, (len(str(text)) + 3) // 4)


_RESUME_HEADING_ALIASES = {
    "summary": ("summary", "objective", "profile", "about me"),
    "experience": ("experience", "work experience", "employment", "internship",
                   "professional experience", "work history"),
    "projects": ("projects", "academic projects", "personal projects",
                 "project experience"),
    "skills": ("skills", "technical skills", "core skills", "technologies",
               "programming languages", "technical proficiencies"),
    "education": ("education", "academic background", "qualifications"),
    "certifications": ("certifications", "certificates", "courses",
                       "licenses"),
    "achievements": ("achievements", "awards", "accomplishments",
                     "competitive programming"),
}


def _normalise_heading(line: str) -> str:
    """Return a short heading candidate without changing resume content."""
    value = stdlib_re.sub(r"^[\s#>*•\-|]+|[:\s]+$", "", line.strip().lower())
    value = stdlib_re.sub(r"\s+", " ", value)
    return value


def _resume_section_name(line: str) -> str | None:
    """Recognise common resume headings while avoiding ordinary prose lines."""
    heading = _normalise_heading(line)
    if not heading or len(heading) > 48 or heading.endswith("."):
        return None
    for section, aliases in _RESUME_HEADING_ALIASES.items():
        if heading in aliases:
            return section
    # Many exported resumes use all-caps headings such as "WORK EXPERIENCE".
    raw = line.strip()
    if raw and raw == raw.upper() and len(raw.split()) <= 5:
        for section, aliases in _RESUME_HEADING_ALIASES.items():
            if heading in aliases:
                return section
    return None


def _split_resume_sections(resume_text: str) -> tuple[str, dict[str, str]]:
    """Split a resume into labelled sections without dropping any section."""
    lines = str(resume_text or "").splitlines()
    preamble: list[str] = []
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        section = _resume_section_name(line)
        if section:
            current = section
            sections.setdefault(section, [])
            continue
        if current is None:
            preamble.append(line)
        else:
            sections[current].append(line)
    return "\n".join(preamble).strip(), {
        name: "\n".join(values).strip()
        for name, values in sections.items()
        if "\n".join(values).strip()
    }


def _clip_section(text: str, char_budget: int) -> str:
    """Clip at a line boundary and preserve both the beginning and ending."""
    text = str(text or "").strip()
    if len(text) <= char_budget:
        return text
    if char_budget < 120:
        return text[:char_budget].rstrip() + "…"
    head = int(char_budget * 0.72)
    tail = char_budget - head
    return text[:head].rstrip() + "\n[… section compacted …]\n" + text[-tail:].lstrip()


def _compact_resume_for_ai(resume_text: str, max_tokens: int = 2800) -> str:
    """Keep important resume sections while fitting a predictable token budget.

    This is section-aware rather than a blind prefix slice. Skills, education,
    projects, experience, certifications, and the contact/header preamble all
    receive space, with long experience/project sections retaining both ends.
    """
    text = str(resume_text or "").strip()
    if _estimate_tokens(text) <= max_tokens:
        return text

    preamble, sections = _split_resume_sections(text)
    # Character budgets are weighted toward evidence-bearing sections. Scale
    # them to the requested budget while reserving a minimum for every section
    # that exists, so a long resume cannot erase certifications or education.
    weights = {
        "preamble": 1,
        "summary": 1,
        "experience": 4,
        "projects": 4,
        "skills": 2,
        "education": 2,
        "certifications": 2,
        "achievements": 1,
    }
    active_sections = [name for name in weights
                       if (preamble if name == "preamble" else sections.get(name))]
    target_chars = max(2400, max_tokens * 4 - 300)
    minimum_chars = min(500, max(220, target_chars // max(1, len(active_sections))))
    minimum_total = minimum_chars * len(active_sections)
    remaining_chars = max(0, target_chars - minimum_total)
    weight_total = sum(weights[name] for name in active_sections) or 1
    budgets = {
        name: minimum_chars + int(remaining_chars * weights[name] / weight_total)
        for name in active_sections
    }
    blocks: list[str] = []
    if preamble:
        blocks.append("[HEADER]\n" + _clip_section(preamble, budgets["preamble"]))
    for section in ("summary", "experience", "projects", "skills", "education",
                    "certifications", "achievements"):
        value = sections.get(section)
        if value:
            blocks.append(f"[{section.upper()}]\n" +
                          _clip_section(value, budgets[section]))

    compacted = "\n\n".join(blocks).strip()
    if _estimate_tokens(compacted) <= max_tokens:
        return compacted

    # A resume without recognisable headings still gets a balanced head/tail
    # view. This fallback is only used after the section-aware pass above.
    char_budget = max(1200, max_tokens * 4)
    return _clip_section(compacted or text, char_budget)


def _compact_job_description(description: str, max_chars: int = 320) -> str:
    """Retain opening requirements and closing details from one job posting."""
    text = stdlib_re.sub(r"\s+", " ", str(description or "")).strip()
    if len(text) <= max_chars:
        return text
    head = int(max_chars * 0.68)
    tail = max_chars - head
    return text[:head].rstrip() + " … " + text[-tail:].lstrip()


def _compact_jobs_for_ai(jobs: list, max_jobs: int = 10,
                         description_chars: int = 320) -> str:
    """Build a small job block and avoid repeating identical descriptions."""
    blocks: list[str] = []
    seen_descriptions: set[str] = set()
    for idx, job in enumerate(jobs[:max_jobs], start=1):
        description = _compact_job_description(job.get("description", ""),
                                                description_chars)
        description_key = stdlib_re.sub(r"[^a-z0-9]+", " ",
                                        description.lower()).strip()
        if description_key and description_key in seen_descriptions:
            description = "(same description as another listing; use this job's title and metadata)"
        elif description_key:
            seen_descriptions.add(description_key)
        blocks.append(
            f"JOB {idx}\n"
            f"id: {str(job.get('id', ''))[:80]}\n"
            f"title: {str(job.get('title', ''))[:160]}\n"
            f"company: {str(job.get('company', ''))[:120]}\n"
            f"location: {str(job.get('location', ''))[:120]}\n"
            f"description: {description}\n"
        )
    return "\n".join(blocks)


def _compact_prompt_to_budget(prompt: str, max_input_tokens: int) -> str:
    """Compact known resume/job payload blocks before the final safety guard."""
    text = str(prompt or "")
    resume_match = stdlib_re.search(
        r"(RESUME\s*:\s*(?:\"\"\"|```)?\s*)(.*?)(\s*(?:\"\"\"|```)?\s*(?:REAL JOB LISTINGS|STRICT EXTRACTION RULES|ROLE-SPECIFIC REQUIREMENTS|CANDIDATE EXPERIENCE LEVEL|═|$))",
        text,
        flags=stdlib_re.IGNORECASE | stdlib_re.DOTALL,
    )
    if resume_match:
        compacted_resume = _compact_resume_for_ai(
            resume_match.group(2), max_tokens=min(3000, max_input_tokens // 2)
        )
        text = text[:resume_match.start(2)] + compacted_resume + text[resume_match.end(2):]

    jobs_match = stdlib_re.search(
        r"(REAL JOB LISTINGS\s*:\s*)(.*?)(\s*═|$)",
        text,
        flags=stdlib_re.IGNORECASE | stdlib_re.DOTALL,
    )
    if jobs_match and _estimate_tokens(jobs_match.group(2)) > 0:
        job_lines = jobs_match.group(2)
        # The dedicated builders already compact jobs. This second pass mainly
        # protects older endpoints that construct the block themselves.
        job_lines = _clip_section(job_lines, max(800, max_input_tokens // 3 * 4))
        text = text[:jobs_match.start(2)] + job_lines + text[jobs_match.end(2):]

    if _estimate_tokens(text) <= max_input_tokens:
        return text

    # Keep the instructions/schema at both ends if an older endpoint still
    # contains a very large static prompt. Input payloads were compacted above.
    char_budget = max_input_tokens * 4
    return _clip_section(text, char_budget)


def _prepare_groq_request(prompt: str, requested_output_tokens: int) -> tuple[str, int]:
    """Return a prompt/output pair that fits the configured request budget."""
    output_cap = max(_GROQ_MIN_OUTPUT_TOKENS, min(
        int(requested_output_tokens), _GROQ_MAX_OUTPUT_TOKENS
    ))
    system_tokens = _estimate_tokens(_GROQ_SYSTEM_PROMPT)
    input_budget = min(
        _GROQ_SAFE_INPUT_TOKENS,
        max(800, _GROQ_SAFE_REQUEST_TOKENS - output_cap - system_tokens - 40),
    )
    prepared = _compact_prompt_to_budget(prompt, input_budget)
    prompt_tokens = _estimate_tokens(prepared)
    output_cap = max(
        _GROQ_MIN_OUTPUT_TOKENS,
        min(output_cap, _GROQ_SAFE_REQUEST_TOKENS - prompt_tokens - system_tokens - 40),
    )
    total_estimate = prompt_tokens + output_cap + system_tokens
    print(f"[Groq] request estimate: input={prompt_tokens}, output={output_cap}, "
          f"total={total_estimate} (safe limit={_GROQ_SAFE_REQUEST_TOKENS})")
    return prepared, output_cap


def _response_headers(error_or_response) -> dict:
    """Return lower-case response headers when the SDK exposes them."""
    response = getattr(error_or_response, "response", None) or error_or_response
    headers = getattr(response, "headers", None)
    if headers is None and isinstance(response, dict):
        headers = response.get("headers")
    if not headers:
        return {}
    try:
        return {str(key).lower(): str(value) for key, value in headers.items()}
    except AttributeError:
        return {}


def _duration_seconds(value: str | None) -> float | None:
    """Parse Groq retry/reset values such as '1s', '2m59.5s', or '500ms'."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    total = 0.0
    found = False
    for number, unit in stdlib_re.findall(
        r"(\d+(?:\.\d+)?)\s*(ms|us|s|m|h)", text
    ):
        found = True
        amount = float(number)
        total += amount / 1000 if unit == "ms" else (
            amount / 1_000_000 if unit == "us" else (
                amount * 60 if unit == "m" else (
                    amount * 3600 if unit == "h" else amount
                )
            )
        )
    if found:
        return total
    try:
        return max(0.0, float(text))
    except ValueError:
        return None


def _rate_limit_wait_seconds(error, attempt: int) -> float:
    """Use Groq's headers first, with exponential backoff only as fallback."""
    headers = _response_headers(error)
    for name in ("retry-after", "x-ratelimit-reset-tokens"):
        parsed = _duration_seconds(headers.get(name))
        if parsed is not None:
            return max(0.25, parsed + 0.5)
    return min(30.0, 1.5 * (2 ** max(0, attempt - 1)))


def _groq_cache_key(model: str, prompt: str, max_tokens: int,
                    json_mode: bool, temperature: float) -> str:
    value = json.dumps(
        [model, prompt, int(max_tokens), bool(json_mode), float(temperature)],
        ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _get_cached_groq_result(cache_key: str) -> tuple[str, str] | None:
    now = time.monotonic()
    with _groq_cache_lock:
        cached = _groq_result_cache.get(cache_key)
        if not cached:
            return None
        created, content, finish_reason = cached
        if now - created > _GROQ_CACHE_TTL_SECONDS:
            _groq_result_cache.pop(cache_key, None)
            return None
        return content, finish_reason


def _cache_groq_result(cache_key: str, content: str, finish_reason: str) -> None:
    with _groq_cache_lock:
        if len(_groq_result_cache) >= _GROQ_CACHE_MAX_ENTRIES:
            oldest_key = min(_groq_result_cache, key=lambda key: _groq_result_cache[key][0])
            _groq_result_cache.pop(oldest_key, None)
        _groq_result_cache[cache_key] = (time.monotonic(), content, finish_reason)


def _groq_chat_once(model: str, prompt: str, max_tokens: int,
                    json_mode: bool, temperature: float,
                    use_cache: bool = True,
                    reasoning_effort: Optional[str] = None) -> tuple:
    """Single Groq chat completion with full error handling.

    Returns (content: str, finish_reason: str).
    Raises HTTPException with a clear, actionable status code on failure:
      503 — missing/invalid API key
      429 — rate limited (after one retry with backoff)
      502 — model unavailable, network failure, or upstream Groq error
    """
    kwargs = dict(
        messages=[
            {"role": "system", "content": _GROQ_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if reasoning_effort and "gpt-oss" in model.lower():
        kwargs["reasoning_effort"] = reasoning_effort

    cache_key = _groq_cache_key(model, prompt, max_tokens, json_mode, temperature)
    if use_cache:
        cached = _get_cached_groq_result(cache_key)
        if cached is not None:
            print("[Groq] cache hit — no tokens reserved")
            return cached

    request_tokens = (
        _estimate_tokens(_GROQ_SYSTEM_PROMPT)
        + _estimate_tokens(prompt)
        + int(max_tokens)
    )
    groq_token_budget.reserve(request_tokens)
    attempt = 0
    while True:
        attempt += 1
        try:
            completion = client.chat.completions.create(**kwargs)
            choice = completion.choices[0]
            content = (choice.message.content or "").strip()
            finish_reason = getattr(choice, "finish_reason", "") or ""
            response_headers = _response_headers(completion)
            if response_headers.get("x-ratelimit-remaining-tokens"):
                print(
                    "[Groq] provider remaining tokens="
                    f"{response_headers['x-ratelimit-remaining-tokens']} "
                    f"reset={response_headers.get('x-ratelimit-reset-tokens', 'unknown')}"
                )
            if use_cache:
                _cache_groq_result(cache_key, content, finish_reason)
            return content, finish_reason

        except groq.AuthenticationError:
            traceback.print_exc()
            raise HTTPException(
                status_code=503,
                detail="GROQ_API_KEY was rejected by Groq (authentication failed). "
                       "Please check that the key in backend/.env is valid and active.",
            )
        except groq.PermissionDeniedError:
            traceback.print_exc()
            raise HTTPException(
                status_code=503,
                detail="GROQ_API_KEY does not have permission for this model. "
                       "Try setting GROQ_MODEL=openai/gpt-oss-120b in backend/.env.",
            )
        except groq.NotFoundError as e:
            # 404 — the model id does not exist (e.g. decommissioned model).
            raise _GroqModelUnavailable(f"model '{model}' not found: {e}")
        except groq.RateLimitError as e:
            if attempt <= _GROQ_MAX_RETRIES:
                wait = _rate_limit_wait_seconds(e, attempt)
                print(f"[WARN] Groq 429 rate limit — retrying in {wait:.2f}s "
                      f"from provider headers when available ({e})")
                time.sleep(wait)
                groq_token_budget.reserve(request_tokens)
                continue
            raise HTTPException(
                status_code=429,
                detail="Groq rate limit exceeded after a header-aware retry. "
                       "The free-plan rolling token budget is temporarily exhausted.",
            )
        except groq.APITimeoutError as e:
            if attempt <= _GROQ_MAX_RETRIES:
                print(f"[WARN] Groq request timed out — retrying ({e})")
                groq_token_budget.reserve(request_tokens)
                continue
            raise HTTPException(
                status_code=502,
                detail="Groq AI request timed out. Please try again.",
            )
        except groq.APIConnectionError as e:
            if attempt <= _GROQ_MAX_RETRIES:
                wait = 1.5 * attempt
                print(f"[WARN] Could not reach Groq — retrying in {wait:.1f}s ({e})")
                time.sleep(wait)
                groq_token_budget.reserve(request_tokens)
                continue
            raise HTTPException(
                status_code=502,
                detail="Could not reach the Groq AI service (network error). "
                       "Check your internet connection and try again.",
            )
        except groq.InternalServerError as e:
            if attempt <= _GROQ_MAX_RETRIES:
                wait = 1.5 * attempt
                print(f"[WARN] Groq internal error — retrying in {wait:.1f}s ({e})")
                time.sleep(wait)
                groq_token_budget.reserve(request_tokens)
                continue
            raise HTTPException(
                status_code=502,
                detail="Groq AI service error (upstream). Please try again.",
            )
        except groq.BadRequestError as e:
            # 400 — bad request (e.g. model doesn't support json mode with these params)
            body = str(e)
            if getattr(e, "status_code", None) == 413 or "413" in body:
                print("[ERROR] Groq 413 request too large after compaction guard.")
                raise HTTPException(
                    status_code=502,
                    detail="Groq rejected the request as too large (413). "
                           "The resume/job payload was compacted but this model "
                           "still rejected it; try a shorter resume.",
                )
            if "reasoning" in body.lower() and "reasoning_effort" in kwargs:
                print("[WARN] Groq rejected reasoning_effort — retrying without reasoning_effort")
                kwargs.pop("reasoning_effort", None)
                groq_token_budget.reserve(request_tokens)
                continue
            if "json" in body.lower() and json_mode:
                # Retry once WITHOUT json mode — the caller's parser handles fences.
                print("[WARN] Groq rejected JSON mode — retrying without response_format")
                kwargs.pop("response_format", None)
                json_mode = False
                groq_token_budget.reserve(request_tokens)
                continue
            traceback.print_exc()
            raise HTTPException(
                status_code=502,
                detail=f"Groq rejected the AI request: {body[:300]}",
            )
        except groq.APIStatusError as e:
            traceback.print_exc()
            raise HTTPException(
                status_code=502,
                detail=f"Groq API error {e.status_code}: {str(e)[:300]}",
            )


def _groq_chat(prompt: str, max_tokens: int = 4096,
               json_mode: bool = True, temperature: float = 0.7,
               use_cache: bool = True,
               reasoning_effort: Optional[str] = None) -> tuple:
    """Groq chat call with automatic model-fallback.

    Tries GROQ_MODEL first; only if that exact model is unavailable
    (decommissioned / not found), retries down GROQ_FALLBACK_MODELS so a
    deprecated model id never turns into a hard outage.
    Returns (content: str, finish_reason: str).
    """
    if client is None:
        raise HTTPException(
            status_code=503,
            detail="AI is not available. Please set GROQ_API_KEY in backend/.env file. "
                   "Get your FREE key at https://console.groq.com (no credit card needed)."
        )

    prompt, max_tokens = _prepare_groq_request(prompt, max_tokens)

    models_to_try = [GROQ_MODEL] + [m for m in GROQ_FALLBACK_MODELS if m and m != GROQ_MODEL]
    model_errors = []
    for model in models_to_try:
        try:
            content, finish_reason = _groq_chat_once(
                model, prompt, max_tokens, json_mode, temperature,
                use_cache=use_cache, reasoning_effort=reasoning_effort,
            )
            if model != GROQ_MODEL:
                print(f"[WARN] Fell back to Groq model '{model}' — set a working GROQ_MODEL in backend/.env")
            return content, finish_reason
        except _GroqModelUnavailable as e:
            print(f"[WARN] Groq model unavailable: {e}")
            model_errors.append(str(e))

    raise HTTPException(
        status_code=502,
        detail="The configured Groq model is unavailable (decommissioned or invalid). "
               f"Tried: {', '.join(models_to_try)}. "
               "Fix: set GROQ_MODEL=openai/gpt-oss-120b (or another model from "
               "https://console.groq.com/docs/models) in backend/.env.",
    )


def call_ai(prompt: str, max_tokens: int = 4096, temperature: float = 0.7) -> str:
    """Call Groq AI with json_object mode (returns a JSON dict as text)."""
    content, _finish = _groq_chat(prompt, max_tokens=max_tokens, json_mode=True, temperature=temperature)
    if not content:
        raise HTTPException(
            status_code=502,
            detail="AI returned an empty response. Please try again.",
        )
    return content


def call_ai_raw(prompt: str, max_tokens: int = 4096, temperature: float = 0.7) -> str:
    """Call Groq AI WITHOUT json_object mode — allows returning JSON arrays."""
    content, _finish = _groq_chat(prompt, max_tokens=max_tokens, json_mode=False, temperature=temperature)
    if not content:
        raise HTTPException(
            status_code=502,
            detail="AI returned an empty response. Please try again.",
        )
    return content


def call_ai_json(prompt: str, max_tokens: int = 4096, temperature: float = 0.4) -> dict:
    """Call Groq AI and parse the JSON response.

    - Parses defensively (markdown fences, stray prose, code blocks).
    - Does not issue an unbounded parse retry. Callers that need a larger
      response must choose a larger bounded budget explicitly; Job Search
      uses its deterministic fallback when JSON is malformed.
    Raises HTTPException(502) with a clear message when no valid JSON comes back.
    """
    content, _finish_reason = _groq_chat(prompt, max_tokens=max_tokens, json_mode=True, temperature=temperature)
    if not content:
        raise HTTPException(status_code=502, detail="AI returned an empty response. Please try again.")

    try:
        return clean_json_response(content)
    except (json.JSONDecodeError, ValueError):
        # Log a useful excerpt for debugging, then fail with a clear error.
        print("[ERROR] Groq returned unparseable JSON. First 500 chars:\n" + content[:500])
        raise HTTPException(
            status_code=502,
            detail="AI returned an invalid JSON response. Please try again. "
                   "If this keeps happening, try a different GROQ_MODEL in backend/.env.",
        )


# ---------- AI Analysis Prompt ----------
def build_analysis_prompt(resume_text: str, target_role: str) -> str:
    # Determine role category to inject role-specific requirements into the prompt
    role_lower = target_role.lower()

    if any(k in role_lower for k in ["mobile", "android", "ios", "flutter", "react native", "swift", "kotlin"]):
        role_category = "MOBILE_DEVELOPMENT"
        role_skills_required = "Flutter, React Native, Swift (iOS), Kotlin (Android), Dart, Xcode, Android Studio, Play Store deployment, REST API integration, Firebase, App performance optimization, UI/UX for mobile"
        role_skills_nice = "State management (Redux/Provider/Riverpod), GraphQL, CI/CD for mobile (Fastlane), push notifications, offline storage"
        role_penalty_note = "If the resume is heavy on ML/Data Science/NLP/CV but has NO mobile frameworks or app projects, the score MUST be 30-55 max. ML skills do NOT count toward mobile development fitness."

    elif any(k in role_lower for k in ["ml", "machine learning", "ai", "data science", "deep learning", "nlp", "computer vision"]):
        role_category = "ML_AI_DATA_SCIENCE"
        role_skills_required = "Python, scikit-learn, TensorFlow or PyTorch, Pandas, NumPy, data preprocessing, model evaluation, Jupyter Notebooks, statistical analysis, feature engineering"
        role_skills_nice = "Hugging Face Transformers, MLflow, model deployment (Flask/FastAPI), SQL for data, Kaggle competitions, research papers"
        role_penalty_note = "If the resume has strong ML projects, Python, and relevant libraries, this is a strong match. Score 65-90 based on project depth and ML internship/certification quality."

    elif any(k in role_lower for k in ["frontend", "front end", "ui", "react", "vue", "angular"]):
        role_category = "FRONTEND"
        role_skills_required = "HTML, CSS, JavaScript, React.js or Vue.js or Angular, responsive design, REST API consumption, Git, browser dev tools, CSS frameworks like Tailwind or Bootstrap"
        role_skills_nice = "TypeScript, Next.js, testing (Jest/Cypress), Figma, web performance optimization, accessibility"
        role_penalty_note = "If the resume is ML-heavy with no web/frontend projects or frameworks, score must reflect the mismatch (30-55 max)."

    elif any(k in role_lower for k in ["backend", "back end", "node", "django", "spring", "api", "server"]):
        role_category = "BACKEND"
        role_skills_required = "Any backend language (Node.js, Python/Django/Flask, Java/Spring, Go), REST API design, SQL databases, authentication (JWT/OAuth), Git, basic cloud deployment"
        role_skills_nice = "Microservices, Docker, Redis, message queues (Kafka/RabbitMQ), system design basics, GraphQL"
        role_penalty_note = "ML projects alone are insufficient for backend roles. Score must reflect presence of actual server-side projects and API knowledge."

    elif any(k in role_lower for k in ["fullstack", "full stack", "full-stack", "mern", "mean"]):
        role_category = "FULLSTACK"
        role_skills_required = "Frontend (React/Vue) + Backend (Node/Django/Flask/Spring), REST APIs, SQL or NoSQL databases, Git, deployment (Vercel/Heroku/AWS), authentication"
        role_skills_nice = "TypeScript, Docker, CI/CD, system design basics, cloud services"
        role_penalty_note = "If resume is ML-only with no web projects, score must be 30-55. Full stack requires BOTH frontend and backend evidence."

    elif any(k in role_lower for k in ["devops", "cloud", "sre", "platform", "infrastructure", "aws", "azure", "gcp"]):
        role_category = "DEVOPS_CLOUD"
        role_skills_required = "Linux/Shell scripting, Docker, Kubernetes basics, CI/CD pipelines (GitHub Actions/Jenkins), AWS or Azure or GCP fundamentals, Git, networking basics"
        role_skills_nice = "Terraform, Ansible, monitoring (Prometheus/Grafana), cloud certifications (AWS CCP, AZ-900)"
        role_penalty_note = "ML/Data Science skills are largely irrelevant to DevOps. Score must penalize heavy ML resumes applying to DevOps roles."

    elif any(k in role_lower for k in ["data analyst", "business analyst", "bi", "power bi", "tableau"]):
        role_category = "DATA_ANALYST"
        role_skills_required = "SQL, Excel, Python (Pandas/NumPy), data visualization (Matplotlib/Seaborn/Tableau/Power BI), statistical analysis, business insight communication"
        role_skills_nice = "Power BI, Tableau, A/B testing, dashboard design, stakeholder reporting"
        role_penalty_note = "ML model building is not the primary requirement. Focus on SQL, visualization, and analytical thinking."

    elif any(k in role_lower for k in ["cybersecurity", "security", "ethical hacking", "penetration", "soc"]):
        role_category = "CYBERSECURITY"
        role_skills_required = "Networking (TCP/IP, DNS, HTTP), Linux, Python for scripting, basic cryptography, vulnerability scanning tools (Nmap, Burp Suite, Metasploit), OWASP top 10"
        role_skills_nice = "CEH or CompTIA Security+ certification, CTF competitions, SIEM tools, incident response basics"
        role_penalty_note = "ML skills are a mismatch for cybersecurity. Score should heavily favor security tools, networking knowledge, and CTF participation."

    elif any(k in role_lower for k in ["product manager", "product management", "pm"]):
        role_category = "PRODUCT_MANAGEMENT"
        role_skills_required = "Product thinking, user story writing, market research, wireframing (Figma/Balsamiq), data-driven decision making, stakeholder communication, Agile/Scrum basics"
        role_skills_nice = "SQL for analytics, A/B testing understanding, competitor analysis, roadmap planning"
        role_penalty_note = "Technical skills matter less than product sense, communication, and analytical ability. Score based on leadership, projects with product impact, and communication quality in the resume."

    else:  # Generic Software Engineer / SDE
        role_category = "SOFTWARE_ENGINEER"
        role_skills_required = "Data Structures & Algorithms, OOP, at least one programming language proficient (C++/Java/Python), SQL, OS basics, Computer Networks basics, Git, problem-solving"
        role_skills_nice = "System design basics, REST API, any web framework, competitive programming profiles (LeetCode/Codeforces), internship at a tech company"
        role_penalty_note = "A strong ML resume can still score 60-75 if the candidate shows strong DSA, good CGPA, and solid projects. But lack of DSA or low problem-solving evidence caps the score at 60."

    return f"""You are a senior Campus Placement Resume Analyst at "InterviewAI". You specialize in evaluating BTech/Engineering fresher resumes specifically for the role the candidate has chosen.

═══════════════════════════════════════════════════
CANDIDATE PROFILE:
- Status: BTech FRESHER or final-year engineering student
- Target Role: {target_role}
- Role Category Detected: {role_category}
═══════════════════════════════════════════════════

RESUME TEXT:
\"\"\"
{resume_text}
\"\"\"

═══════════════════════════════════════════════════
ROLE-SPECIFIC REQUIREMENTS FOR "{target_role}":
Must-Have Skills: {role_skills_required}
Nice-to-Have: {role_skills_nice}
Scoring Note: {role_penalty_note}
═══════════════════════════════════════════════════

SCORING ALGORITHM (apply in this order):

STEP 1 — Role Match Score (0-40 points):
- Count how many MUST-HAVE skills for "{target_role}" appear in the resume
- Award points proportionally. 0 must-have skills = 0 pts, all must-have = 40 pts
- Do NOT give points for skills that are irrelevant to this role

STEP 2 — Project Quality Score (0-25 points):
- 0-8 pts: No projects or very basic (Hello World level)
- 9-15 pts: 1-2 projects, but not relevant to target role or poorly described
- 16-20 pts: 2-3 decent role-relevant projects with tech stack mentioned
- 21-25 pts: Strong projects with deployment, measurable results, or internship-based

STEP 3 — Experience & Achievements Score (0-20 points):
- Internships (especially at known companies): up to 10 pts
- Competitive programming profiles (LeetCode/CF with count): up to 5 pts
- Relevant certifications for this role: up to 5 pts

STEP 4 — Resume Quality Score (0-15 points):
- Clear, ATS-friendly format, quantified achievements, good CGPA (7+): up to 15 pts

FINAL SCORE = Sum of all 4 steps (0-100)

═══════════════════════════════════════════════════
TASK:
Based on the above, produce a STRICT JSON analysis with NO extra text, NO markdown.

RULES YOU MUST FOLLOW:
1. "score" MUST reflect how well this resume matches "{target_role}" specifically — NOT a generic resume quality score
2. "missing_skills" MUST list only skills relevant to "{target_role}" that are ABSENT from the resume. Do NOT list ML skills as missing for a Mobile Dev role. Do NOT list mobile skills as missing for an ML role.
3. "suggestions" MUST be 100% derived from the ACTUAL resume content and the specific "{target_role}". Do NOT use generic boilerplate. Reference actual skills or projects FROM THE RESUME. For example: "Since you have Python skills, build a REST API with FastAPI and deploy it on Railway to demonstrate backend skills for this role."
4. "strengths" MUST reference ACTUAL items from the resume (project names, internship companies, certifications, coding profiles)
5. "role_fit" MUST reflect genuine alignment: if resume is ML-heavy and role is Mobile Dev, say "Weak Fit" with clear reason
6. All extracted skills MUST actually appear in the resume — never hallucinate skills

OUTPUT FORMAT (return ONLY this JSON object):
{{
  "score": <integer 0-100, calculated using the 4-step algorithm above>,
  "summary": "<2-3 sentences: candidate's background, strongest skills, and honest readiness for {target_role}>",
  "role_fit": "<Strong Fit / Moderate Fit / Weak Fit> — <1 sentence explaining WHY based on skill alignment>",
  "skills": {{
    "programming_languages": ["<only languages actually listed in resume, max 5>"],
    "ml_ai": ["<only ML/AI/Data skills actually in resume, max 5, empty array [] if none>"],
    "tools_frameworks": ["<only tools/frameworks/libraries actually in resume, max 5>"],
    "databases": ["<only databases actually in resume, max 3>"],
    "others": ["<other skills like Git, Linux, cloud, soft skills, max 3>"]
  }},
  "missing_skills": ["<3-5 high-impact skills for {target_role} that are MISSING from this resume. Must be specific to {target_role}, not generic>"],
  "strengths": ["<2-3 strengths that reference SPECIFIC items from the resume — project names, internship company, certification names, coding platform handles>"],
  "suggestions": ["<3-5 actionable suggestions that are SPECIFIC to this candidate's resume AND the {target_role} role. Each suggestion must mention a skill already in the resume OR a gap identified, and give a concrete action like building a specific type of project, getting a named certification, or adding a specific section to the resume>"],
  "project_feedback": ["<2-3 points of feedback referencing ACTUAL projects from the resume — are they relevant to {target_role}? What specific improvements would make them stand out to recruiters hiring for {target_role}?>"]
}}
"""


def clean_json_response(text: str):
    """Clean AI response and parse JSON defensively.

    Handles: markdown code fences, stray prose before/after the JSON,
    and leading/trailing whitespace. Returns a dict or list.
    Raises ValueError (json.JSONDecodeError is a subclass) on failure.
    """
    if text is None:
        raise ValueError("AI returned an empty response")
    text = str(text).strip()
    if not text:
        raise ValueError("AI returned an empty response")

    # Remove markdown code blocks ```json ... ``` / ``` ... ```
    text = stdlib_re.sub(r"```(?:json)?\s*(.*?)\s*```", r"\1", text, flags=stdlib_re.DOTALL).strip()

    # 1) Direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 2) Extract the outermost JSON object/array embedded in prose
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            candidate = text[start:end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue

    raise ValueError(f"AI response is not valid JSON (first 200 chars: {text[:200]!r})")


# ---------- Type-safe coercion helpers (AI output is never fully trusted) ----------

def _safe_int(value, default: int = 0, lo: int = None, hi: int = None) -> int:
    """Coerce anything (int / float / '85' / '85%' / None / garbage) to int.
    Never raises — falls back to `default`. Optionally clamps to [lo, hi]."""
    n = default
    try:
        if value is None:
            return default
        if isinstance(value, bool):
            n = int(value)
        elif isinstance(value, (int, float)):
            n = int(value)
        else:
            s = str(value).strip().replace("%", "").split("/")[0].strip()
            m = stdlib_re.search(r"-?\d+(?:\.\d+)?", s)
            if not m:
                return default
            n = int(float(m.group(0)))
    except (ValueError, TypeError, OverflowError):
        return default
    if lo is not None and n < lo:
        n = lo
    if hi is not None and n > hi:
        n = hi
    return n


def _safe_str_list(value, max_items: int = 50) -> list:
    """Coerce anything (list / string / None / dict) into a clean list[str].
    A bare string becomes a one-item list; dict values that are strings are kept.
    Never raises."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value] if value.strip() else []
    elif isinstance(value, dict):
        value = [v for v in value.values() if isinstance(v, str)]
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if isinstance(item, (str, int, float)) and str(item).strip():
            out.append(str(item).strip())
        if len(out) >= max_items:
            break
    return out


# ---------- Deterministic profile and matching fallback --------------------
# These are deliberately conservative. They keep Job Search useful during a
# Groq outage without pretending that keyword overlap is equivalent to AI
# reasoning or inventing resume evidence.
_SKILL_ALIASES = {
    "Python": ("python",),
    "Java": ("java",),
    "JavaScript": ("javascript", "js"),
    "TypeScript": ("typescript", "ts"),
    "C++": ("c++",),
    "C#": ("c#", "c sharp"),
    "SQL": ("sql",),
    "React": ("react", "react.js", "reactjs"),
    "Angular": ("angular",),
    "Vue": ("vue", "vue.js", "vuejs"),
    "Node.js": ("node.js", "nodejs", "node"),
    "Django": ("django",),
    "Flask": ("flask",),
    "FastAPI": ("fastapi",),
    "Spring Boot": ("spring boot",),
    ".NET": (".net", "asp.net"),
    "REST APIs": ("rest api", "restful", "rest apis"),
    "GraphQL": ("graphql",),
    "HTML": ("html",),
    "CSS": ("css",),
    "Tailwind CSS": ("tailwind",),
    "PostgreSQL": ("postgresql", "postgres"),
    "MySQL": ("mysql",),
    "MongoDB": ("mongodb", "mongo db"),
    "SQLite": ("sqlite",),
    "Redis": ("redis",),
    "Pandas": ("pandas",),
    "NumPy": ("numpy",),
    "Scikit-learn": ("scikit-learn", "sklearn"),
    "TensorFlow": ("tensorflow",),
    "PyTorch": ("pytorch",),
    "Machine Learning": ("machine learning", "model training"),
    "Deep Learning": ("deep learning",),
    "NLP": ("nlp", "natural language processing"),
    "LLM / Generative AI": ("llm", "large language model", "generative ai", "genai"),
    "LangChain": ("langchain",),
    "Docker": ("docker",),
    "Kubernetes": ("kubernetes", "k8s"),
    "AWS": ("aws", "amazon web services"),
    "Azure": ("azure",),
    "GCP": ("gcp", "google cloud"),
    "Git": ("git", "github"),
    "Linux": ("linux",),
    "Selenium": ("selenium",),
    "Power BI": ("power bi",),
    "Tableau": ("tableau",),
}


def _skill_alias_present(text: str, alias: str) -> bool:
    """Match a skill without treating short terms as arbitrary substrings."""
    haystack = str(text or "").lower()
    needle = str(alias or "").lower().strip()
    if not needle:
        return False
    if len(needle) <= 3 and needle.isalnum():
        return stdlib_re.search(rf"\b{stdlib_re.escape(needle)}\b", haystack) is not None
    return needle in haystack


def _skills_in_text(text: str) -> list[str]:
    found = []
    for skill, aliases in _SKILL_ALIASES.items():
        if any(_skill_alias_present(text, alias) for alias in aliases):
            found.append(skill)
    return found


def _meaningful_lines(text: str, limit: int = 8) -> list[str]:
    lines = []
    for raw_line in str(text or "").splitlines():
        line = stdlib_re.sub(r"\s+", " ", raw_line).strip(" •\t")
        if line and len(line) >= 3 and line not in lines:
            lines.append(line[:280])
        if len(lines) >= limit:
            break
    return lines


def _build_deterministic_candidate_profile(
    resume_text: str,
    experience_level: str = "",
    target_role: str = "",
) -> dict:
    """Create a compact, evidence-preserving profile without an AI call."""
    preamble, sections = _split_resume_sections(resume_text)
    header_lines = _meaningful_lines(preamble, limit=6)
    name = "Not specified"
    for line in header_lines:
        if (
            len(line) <= 80
            and "@" not in line
            and not stdlib_re.search(r"https?://|linkedin|github|\\d{5,}", line.lower())
            and len(line.split()) <= 6
        ):
            name = line
            break

    email_match = stdlib_re.search(
        r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
        resume_text,
        flags=stdlib_re.IGNORECASE,
    )
    skills = _skills_in_text(resume_text)
    programming = [
        skill for skill in skills
        if skill in {"Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "SQL"}
    ]
    frameworks = [
        skill for skill in skills
        if skill not in set(programming)
        and skill not in {"Machine Learning", "Deep Learning", "NLP", "LLM / Generative AI"}
    ]
    data_skills = [
        skill for skill in skills
        if skill in {"SQL", "PostgreSQL", "MySQL", "MongoDB", "SQLite", "Redis"}
    ]
    cloud = [skill for skill in skills if skill in {"Docker", "Kubernetes", "AWS", "Azure", "GCP", "Linux"}]
    query_roles = _extract_search_queries_from_resume(
        resume_text, max_queries=5, experience_level=experience_level
    ) if "_extract_search_queries_from_resume" in globals() else []
    if target_role.strip():
        query_roles = [target_role.strip()] + [q for q in query_roles if q.lower() != target_role.strip().lower()]

    return {
        "name": name,
        "email": email_match.group(0) if email_match else "Not specified",
        "location": "Not specified",
        "education": _meaningful_lines(sections.get("education", ""), limit=6),
        "programming_languages": programming,
        "frameworks_and_tools": frameworks[:20],
        "frameworks": frameworks[:20],
        "libraries": [skill for skill in skills if skill in {"Pandas", "NumPy", "Scikit-learn", "TensorFlow", "PyTorch", "LangChain"}],
        "databases": data_skills,
        "cloud_devops": cloud,
        "technical_skills": skills[:30],
        "soft_skills": [],
        "projects": _meaningful_lines(sections.get("projects", ""), limit=6),
        "work_experience": _meaningful_lines(sections.get("experience", ""), limit=6),
        "certifications": _meaningful_lines(sections.get("certifications", ""), limit=6),
        "target_roles": query_roles[:8],
        "experience_level": experience_level or "junior",
    }


def _job_required_skills(job: dict) -> list[str]:
    """Extract only skills with an explicit requirement signal."""
    title = str(job.get("title", ""))
    description = str(job.get("description", ""))
    combined = f"{title}\n{description}"
    required_signal = stdlib_re.search(
        r"\b(required|requirements?|must have|mandatory|qualifications?|"
        r"what you(?:'ll| will) need|proficien(?:t|cy)|experience with)\b",
        description,
        flags=stdlib_re.IGNORECASE,
    )
    required = []
    for skill in _skills_in_text(combined):
        if any(_skill_alias_present(title, alias) for alias in _SKILL_ALIASES[skill]):
            required.append(skill)
            continue
        if required_signal:
            required.append(skill)
    return required[:8]


def _resume_evidence_for_skill(resume_text: str, skill: str) -> str | None:
    aliases = _SKILL_ALIASES.get(skill, (skill.lower(),))
    for line in str(resume_text or "").splitlines():
        clean = stdlib_re.sub(r"\s+", " ", line).strip(" •\t")
        if clean and any(_skill_alias_present(clean, alias) for alias in aliases):
            return clean[:220]
    return None


def _extract_job_required_years(description: str) -> int:
    """Extract candidate-required years of experience from a job description.

    Ignores company background statements such as 'with 10 years of industry experience'
    or 'company has 15 years of experience'.
    """
    desc = str(description or "").lower()
    company_context = stdlib_re.compile(
        r'(?:'
        r'\b(?:with|celebrating|over|past|last|serving for|more than)\s+\d+\+?\s*years?\s+(?:of\s+)?(?:industry\s+|market\s+|corporate\s+|business\s+)?(?:experience|excellence|service|presence|history|heritage|in\s+business)'
        r'|'
        r'\b(?:we|our company|the company|our firm|the firm|our agency|the agency|our team|the team|business|organization)\s+(?:has|have)\s+(?:over\s+|more than\s+)?\d+\+?\s*years?\s+(?:of\s+)?(?:experience|excellence|service|presence|history)'
        r'|'
        r'\b\d+\+?\s*years?\s+(?:of\s+)?(?:industry\s+experience|excellence|service|in business|operating|in the market)'
        r'|'
        r'\b(?:founded|established|operating for|in business for)\s+(?:over\s+|more than\s+)?\d+\+?\s*years?'
        r')',
        stdlib_re.IGNORECASE,
    )
    cleaned = company_context.sub(" ", desc)
    patterns = [
        r'(?:minimum|min\.?|at least|require[sd]?|must have|should have|looking for)\s+(?:a minimum of\s+)?(\d+)\+?\s*(?:to\s*\d+\s*)?years?',
        r'(\d+)\+?\s*(?:to\s*\d+\s*)?years?(?:\s+of)?\s+(?:[\w\s]{0,25})?experience\s+(?:is\s+)?(?:required|needed|mandatory|must|preferred)',
        r'(?:experience\s*[:\-]\s*)(\d+)\+?\s*years?',
        r'(?:required|requirements|qualifications)[\s\S]{0,100}?(\d+)\+?\s*years?',
        r'(\d+)\+?\s*(?:to\s*\d+\s*)?years?(?:\s+of)?\s+(?:relevant\s+|work\s+|professional\s+|hands-on\s+|software\s+|engineering\s+|platform\s+)+experience',
        r'(\d+)\+?\s*years?\s+experience\b',
    ]
    found_years = []
    for pat in patterns:
        for match in stdlib_re.finditer(pat, cleaned):
            for g in match.groups():
                if g:
                    found_years.append(int(g))
    return max(found_years) if found_years else 0


def _deterministic_match_job(
    resume_text: str,
    job: dict,
    profile: dict,
    location: str = "",
    target_role: str = "",
) -> dict:
    resume_lower = str(resume_text or "").lower()
    title = str(job.get("title", "")).strip()
    description = str(job.get("description", "")).strip()
    job_text = f"{title}\n{description}"
    candidate_skills = set(_skills_in_text(resume_text))
    job_skills = set(_skills_in_text(job_text))
    required = _job_required_skills(job)
    matched = [skill for skill in required if skill in candidate_skills]
    if not matched:
        matched = [skill for skill in job_skills if skill in candidate_skills][:8]
    missing = [skill for skill in required if skill not in candidate_skills][:4]

    # --- Role relevance ---
    role_words = set(stdlib_re.findall(r"[a-z][a-z0-9+#.]{2,}", title.lower()))
    role_sources = " ".join(
        [target_role, " ".join(_safe_str_list(profile.get("target_roles"))), resume_lower]
    ).lower()
    role_words -= {"and", "the", "for", "with", "from", "job", "role"}
    role_overlap = len([word for word in role_words if word in role_sources])
    role_score = min(1.0, role_overlap / max(2, min(5, len(role_words)))) if role_words else 0.0

    # --- Skill coverage with depth penalty ---
    # A single-skill match (1/1) is NOT equivalent to a multi-skill match (5/5).
    # Apply a coverage-depth factor so that matching 1 out of 1 required skill
    # yields a lower effective score than matching 5 out of 5.
    total_relevant = len(required) if required else len(job_skills)
    matched_count = len(matched)
    if total_relevant > 0:
        raw_coverage = matched_count / total_relevant
    else:
        raw_coverage = 0.0
    # Depth factor: reward broader matches.  1 match -> 0.5, 2 -> 0.7, 3 -> 0.82,
    # 4 -> 0.89, 5+ -> ~0.93+.  This means 1/1 match gives 0.5 * 1.0 = 0.5
    # while 5/5 gives 0.93 * 1.0 = 0.93.
    depth_factor = min(1.0, 1.0 - (0.5 / max(1, matched_count)))
    skill_score = raw_coverage * depth_factor

    # --- Experience level matching ---
    level = str(profile.get("experience_level", "junior")).lower()
    title_lower = title.lower()
    senior_title = any(term in title_lower for term in _SENIOR_TITLE_KEYWORDS)
    entry_signals = {"junior", "fresher", "intern", "trainee", "entry level",
                     "entry-level", "graduate", "associate"}
    is_entry_level_job = any(sig in title_lower or sig in description.lower()
                            for sig in entry_signals)
    required_years = _extract_job_required_years(description)

    if senior_title and level in {"fresher", "junior"}:
        experience_match, experience_score = "Partial", 0.2
    elif is_entry_level_job and level in {"fresher", "junior"} and required_years < 3:
        # Explicit entry-level job matched with a fresher/junior candidate
        experience_match, experience_score = "Strong", 1.0
    elif required_years >= 5 and level not in {"senior"}:
        experience_match, experience_score = "Partial", 0.3
    elif required_years >= 3 and level in {"fresher", "junior"}:
        experience_match, experience_score = "Partial", 0.4
    elif required_years >= 1 and level == "fresher":
        experience_match, experience_score = "Partial", 0.55
    elif level == "fresher" and not is_entry_level_job and not required_years:
        # Job has no explicit experience info and candidate is a fresher
        experience_match, experience_score = "Not specified", 0.6
    elif level == "junior" and not required_years and not senior_title:
        experience_match, experience_score = "Not specified", 0.7
    else:
        experience_match, experience_score = "Strong", 1.0

    # --- Location ---
    job_location = str(job.get("location", "")).lower()
    location_lower = str(location or "").lower()
    location_score = 1.0 if (
        not location_lower or location_lower in job_location or
        job_location in location_lower or "india" in job_location
    ) else 0.35

    # --- Final score ---
    # Weights: skills 50, role 15, experience 25, location 10
    # This gives experience a bigger impact and reduces title-word inflation.
    score = round(
        max(0.0, min(100.0,
            skill_score * 50 + role_score * 15 +
            experience_score * 25 + location_score * 10
        ))
    )

    # --- Evidence ---
    evidence = []
    for skill in matched[:3]:
        snippet = _resume_evidence_for_skill(resume_text, skill)
        if snippet:
            evidence.append(f"{skill}: {snippet}")
    if not evidence:
        evidence = _meaningful_lines(
            sections_text if (sections_text := resume_text) else "", limit=1
        )

    # --- Summary ---
    summary = (
        f"Deterministic match based on {matched_count} overlapping technical "
        f"skill(s) out of {total_relevant} relevant."
    )
    if experience_match == "Partial":
        summary += " Experience or seniority requirements may not be met."
    elif experience_match == "Not specified":
        summary += " Job does not specify experience requirements."
    if matched_count <= 1 and total_relevant > 0:
        summary += f" Only {matched_count} skill overlap — limited evidence of fit."

    return {
        "job_id": str(job.get("id", "")),
        "title": title,
        "company": str(job.get("company", "")),
        "location": str(job.get("location", "")),
        "match_score": score,
        "matched_skills": matched[:8],
        "missing_skills": missing,
        "experience_match": experience_match,
        "evidence": evidence[:3],
        "match_summary": summary,
    }


def _deterministic_match_jobs(
    resume_text: str,
    jobs: list,
    profile: dict,
    location: str = "",
    target_role: str = "",
) -> list:
    results = [
        _deterministic_match_job(resume_text, job, profile, location, target_role)
        for job in jobs
    ]
    return sorted(results, key=lambda item: item["match_score"], reverse=True)


# ---------- Endpoints ----------

@app.get("/")
@app.get("/health")
def root():
    """Health check endpoint"""
    return {
        "status": "ok",
        "message": "InterviewAI Backend is running",
        "ai_enabled": client is not None,
        "ai_provider": "Groq (FREE)",
        "model": GROQ_MODEL
    }


@app.post("/upload")
async def upload_resume(file: UploadFile = File(...)):
    """
    Accepts a PDF file, extracts text using PyMuPDF, and returns it.
    """
    # 1. Validate file type
    if file.content_type != "application/pdf":
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are accepted. Please upload a .pdf file."
        )

    # 2. Read file bytes
    contents = await file.read()

    # 3. Validate file size (5MB max)
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=400,
            detail="File size exceeds 5MB limit."
        )

    # 4. Extract text from PDF using PyMuPDF (modern API)
    try:
        pdf_document = pymupdf.open(stream=contents, filetype="pdf")
        extracted_text = ""
        page_count = len(pdf_document)

        for page_num in range(page_count):
            page = pdf_document[page_num]
            extracted_text += str(page.get_text())

        pdf_document.close()

    except Exception as e:
        traceback.print_exc()
        raise HTTPException(
            status_code=400,
            detail=f"Failed to process PDF: The file may be corrupted or not a valid PDF. ({str(e)[:150]})"
        )

    # 5. Check if any text was extracted
    if not extracted_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Could not extract any text from the PDF. It may be a scanned image. Please upload a text-based PDF."
        )

    return {
        "filename": file.filename,
        "pages": page_count,
        "text": extracted_text.strip()
    }


@app.post("/analyze")
async def analyze_resume(file: UploadFile = File(...), target_role: str = Form("Machine Learning Engineer")):
    """
    Accepts a PDF file, extracts text, then sends it to Groq AI for analysis.
    Returns structured resume analysis with score, skills, and suggestions.
    """

    # 1. Validate file type
    if file.content_type != "application/pdf":
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are accepted. Please upload a .pdf file."
        )

    # 2. Read and validate file
    contents = await file.read()

    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=400,
            detail="File size exceeds 5MB limit."
        )

    # 3. Extract text from PDF
    try:
        pdf_document = pymupdf.open(stream=contents, filetype="pdf")
        extracted_text = ""
        page_count = len(pdf_document)

        for page_num in range(page_count):
            page = pdf_document[page_num]
            extracted_text += str(page.get_text())

        pdf_document.close()

    except Exception as e:
        traceback.print_exc()
        raise HTTPException(
            status_code=400,
            detail=f"Failed to process PDF: The file may be corrupted or not a valid PDF. ({str(e)[:150]})"
        )

    if not extracted_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Could not extract any text from the PDF."
        )

    # 4. Send to Groq AI for analysis
    try:
        prompt = build_analysis_prompt(extracted_text.strip(), target_role)
        analysis = call_ai_json(prompt, max_tokens=1800)
        if not isinstance(analysis, dict):
            raise ValueError("AI analysis response was not a JSON object")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"AI analysis failed: {type(e).__name__}: {str(e)[:200]}"
        )

    # 5. Return structured result
    return {
        "filename": file.filename,
        "pages": page_count,
        "target_role": target_role,
        "analysis": analysis
    }


# ============================================================
#  APTITUDE ASSESSMENT ENGINE — 60-Question Validated Test
# ============================================================

try:
    import aptitude_engine as _aptitude_engine
except ImportError:
    from . import aptitude_engine as _aptitude_engine

_APTITUDE_SECTIONS = ("Numerical Ability", "Logical Reasoning", "Verbal Ability")
_APTITUDE_SECTION_COUNT = 20
_APTITUDE_TOTAL_QUESTIONS = 60
_APTITUDE_DIFFICULTY_ORDER = ("Easy", "Medium", "Hard")
_APTITUDE_DIFFICULTY_TARGET = {"Easy": 6, "Medium": 10, "Hard": 4}
_APTITUDE_TOTAL_DIFFICULTY_TARGET = {
    diff: count * len(_APTITUDE_SECTIONS)
    for diff, count in _APTITUDE_DIFFICULTY_TARGET.items()
}
_APTITUDE_VALID_OPTIONS = ("A", "B", "C", "D")
_APTITUDE_DURATION_SECONDS = 60 * 60
_APTITUDE_SUBMIT_GRACE_SECONDS = 15
_APTITUDE_PROGRESS_GRACE_SECONDS = 2
_APTITUDE_ATTEMPTS_DIR = os.path.join(os.path.dirname(__file__), "data", "aptitude_attempts")
os.makedirs(_APTITUDE_ATTEMPTS_DIR, exist_ok=True)
_APTITUDE_MAX_RUNNING_JOBS = 2
_APTITUDE_MAX_QUEUED_JOBS = 2
_APTITUDE_MAX_ACTIVE_JOBS = _APTITUDE_MAX_RUNNING_JOBS + _APTITUDE_MAX_QUEUED_JOBS
_APTITUDE_RESTART_ERROR_MESSAGE = (
    "Assessment generation was interrupted because the server restarted. Please start a new attempt."
)
_APTITUDE_ORPHAN_ERROR_MESSAGE = (
    "Assessment generation stopped unexpectedly (no active background job). Please start a new attempt."
)
_aptitude_storage_lock = threading.RLock()
_aptitude_gen_executor = ThreadPoolExecutor(
    max_workers=_APTITUDE_MAX_RUNNING_JOBS, thread_name_prefix="aptitude-gen"
)
_aptitude_gen_futures: dict[str, Any] = {}
_aptitude_session_active: dict[str, str] = {}
_aptitude_idempotency_keys: dict[str, tuple[float, str]] = {}

_APTITUDE_SECTION_ALIASES = {
    "numerical ability": "Numerical Ability",
    "numerical": "Numerical Ability",
    "quant": "Numerical Ability",
    "quantitative": "Numerical Ability",
    "quantitative aptitude": "Numerical Ability",
    "logical reasoning": "Logical Reasoning",
    "reasoning ability": "Logical Reasoning",
    "reasoning": "Logical Reasoning",
    "logical": "Logical Reasoning",
    "verbal ability": "Verbal Ability",
    "verbal": "Verbal Ability",
    "english": "Verbal Ability",
}

_APTITUDE_SECTION_BATCH_FOCUSES = {
    "Numerical Ability": (
        "Number Systems, HCF & LCM, Percentages, Profit & Loss",
        "Simple & Compound Interest, Time & Work, Pipes & Cisterns",
        "Speed/Time/Distance, Ratios, Averages, Mixtures & Data Interpretation",
    ),
    "Logical Reasoning": (
        "Number/Letter Series, Coding-Decoding, Blood Relations",
        "Direction Sense, Syllogisms, Analogies, Odd One Out",
        "Order & Ranking, Linear Seating (4-5 people), Statement & Conclusion",
    ),
    "Verbal Ability": (
        "Sentence Correction, Error Spotting, Subject-Verb Agreement",
        "Fill in the Blanks (vocabulary/prepositions), Synonyms & Antonyms",
        "Short Reading Comprehension (2-3 line passage + question), Para-jumbles, Idioms & Phrases",
    ),
}


def _aptitude_file_path(attempt_id: str, attempts_dir: Optional[str] = None) -> str:
    safe_id = stdlib_re.sub(r"[^a-zA-Z0-9_\-]", "", str(attempt_id or ""))
    if not safe_id:
        raise HTTPException(status_code=400, detail="Invalid assessment attempt ID.")
    target_dir = attempts_dir or _APTITUDE_ATTEMPTS_DIR
    return os.path.join(target_dir, f"{safe_id}.json")


def _load_aptitude_attempt(attempt_id: str, attempts_dir: Optional[str] = None) -> dict:
    filepath = _aptitude_file_path(attempt_id, attempts_dir=attempts_dir)
    with _aptitude_storage_lock:
        if not os.path.exists(filepath):
            raise HTTPException(status_code=404, detail="Aptitude assessment attempt not found.")
        with open(filepath, "r", encoding="utf-8") as handle:
            return json.load(handle)


def _save_aptitude_attempt(attempt: dict, attempts_dir: Optional[str] = None) -> None:
    target_dir = attempts_dir or _APTITUDE_ATTEMPTS_DIR
    filepath = _aptitude_file_path(attempt.get("attempt_id", ""), attempts_dir=target_dir)
    os.makedirs(target_dir, exist_ok=True)
    with _aptitude_storage_lock:
        fd, tmp_path = tempfile.mkstemp(
            prefix="aptitude-", suffix=".tmp", dir=target_dir
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(attempt, handle, indent=2, ensure_ascii=False)
            os.replace(tmp_path, filepath)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


def _normalise_aptitude_section(raw_value: Any, expected_section: Optional[str] = None) -> Optional[str]:
    text = stdlib_re.sub(r"\s+", " ", str(raw_value or "")).strip().lower()
    if not text:
        return expected_section if expected_section in _APTITUDE_SECTIONS else None
    resolved = _APTITUDE_SECTION_ALIASES.get(text)
    if not resolved:
        for alias, canonical in _APTITUDE_SECTION_ALIASES.items():
            if alias in text:
                resolved = canonical
                break
    if not resolved:
        return None
    if expected_section and resolved != expected_section:
        return None
    return resolved


def _normalise_aptitude_difficulty(raw_value: Any) -> Optional[str]:
    text = str(raw_value or "").strip().lower()
    mapping = {"easy": "Easy", "medium": "Medium", "hard": "Hard"}
    return mapping.get(text)


def _normalise_aptitude_options(raw_options: Any) -> Optional[dict[str, str]]:
    if not isinstance(raw_options, dict):
        return None
    normalized: dict[str, str] = {}
    for raw_key, raw_val in raw_options.items():
        key = str(raw_key or "").strip().upper()
        if key not in _APTITUDE_VALID_OPTIONS:
            continue
        if not isinstance(raw_val, (str, int, float)) or isinstance(raw_val, bool):
            continue
        val = stdlib_re.sub(r"\s+", " ", str(raw_val)).strip()
        if not val:
            return None
        normalized[key] = val
    if set(normalized.keys()) != set(_APTITUDE_VALID_OPTIONS):
        return None
    distinct_values = {val.lower() for val in normalized.values()}
    if len(distinct_values) != 4:
        return None
    return {opt: normalized[opt] for opt in _APTITUDE_VALID_OPTIONS}


def _normalise_aptitude_correct(raw_correct: Any, options: dict[str, str]) -> Optional[str]:
    text = stdlib_re.sub(r"^(?:option|ans|answer)\s*[:\-]?\s*", "", str(raw_correct or "").strip(), flags=stdlib_re.IGNORECASE)
    text = text.strip().rstrip(").:").upper()
    if text in _APTITUDE_VALID_OPTIONS and text in options:
        return text
    return None


def _question_fingerprint(text: str) -> tuple[str, set[str]]:
    clean = stdlib_re.sub(r"[^a-z0-9\s]", " ", str(text or "").lower())
    clean = stdlib_re.sub(r"\s+", " ", clean).strip()
    tokens = {tok for tok in clean.split() if len(tok) > 1 or tok.isdigit()}
    return clean, tokens


def _is_near_duplicate_aptitude_question(
    question_text: str,
    seen_fingerprints: list[tuple[str, set[str]]],
) -> bool:
    clean, tokens = _question_fingerprint(question_text)
    if not clean:
        return True
    prefix = clean[:90]
    for prev_clean, prev_tokens in seen_fingerprints:
        if clean == prev_clean:
            return True
        if len(prefix) >= 60 and prev_clean.startswith(prefix):
            return True
        if len(tokens) >= 5 and len(prev_tokens) >= 5:
            union_size = len(tokens | prev_tokens)
            if union_size and (len(tokens & prev_tokens) / union_size) >= 0.85:
                return True
    return False


def _validate_and_clean_aptitude_item(
    raw_item: Any,
    expected_section: Optional[str],
    seen_fingerprints: list[tuple[str, set[str]]],
) -> Optional[dict]:
    if not isinstance(raw_item, dict):
        return None
    question_text = stdlib_re.sub(r"\s+", " ", str(raw_item.get("question", ""))).strip()
    if len(question_text) < 10:
        return None
    if _is_near_duplicate_aptitude_question(question_text, seen_fingerprints):
        return None
    section = _normalise_aptitude_section(
        raw_item.get("section") or raw_item.get("topic"),
        expected_section=expected_section,
    )
    if not section:
        return None
    difficulty = _normalise_aptitude_difficulty(raw_item.get("difficulty"))
    if not difficulty:
        return None
    options = _normalise_aptitude_options(raw_item.get("options"))
    if not options:
        return None
    correct = _normalise_aptitude_correct(raw_item.get("correct"), options)
    if not correct:
        return None
    explanation = stdlib_re.sub(r"\s+", " ", str(raw_item.get("explanation", ""))).strip()
    if len(explanation) < 8:
        return None

    return {
        "question": question_text,
        "options": options,
        "correct": correct,
        "section": section,
        "topic": section,
        "difficulty": difficulty,
        "explanation": explanation,
    }


def _build_aptitude_batch_prompt(
    section: str,
    difficulty_counts: dict[str, int],
    seed: str,
    batch_focus: str,
    avoid_stems: list[str],
) -> str:
    total = sum(difficulty_counts.values())
    ordered_diffs = ("Hard", "Medium", "Easy")
    active_diffs = [diff for diff in ordered_diffs if difficulty_counts.get(diff, 0) > 0]
    diff_parts = ", ".join(
        f"{difficulty_counts[diff]} {diff}" for diff in active_diffs
    )
    if len(active_diffs) == 1:
        diff_rule = f'"difficulty" MUST be "{active_diffs[0]}"'
    else:
        diff_choices = "|".join(f'"{d}"' for d in active_diffs)
        diff_rule = f'"difficulty" ({diff_choices})'
    avoid_block = ""
    if avoid_stems:
        trimmed = [stdlib_re.sub(r"\s+", " ", s).strip()[:48] for s in avoid_stems[-10:]]
        avoid_block = "\nAvoid repeating/paraphrasing these stems: " + " | ".join(trimmed)
    return (
        f'Generate exactly {total} fresh campus-placement MCQs (TCS NQT level) for section "{section}".\n'
        f"Exact difficulty order and count: {diff_parts}.\n"
        f"Focus topics: {batch_focus}.\n"
        f"Variation seed: {seed}.{avoid_block}\n"
        'Rules: Keep questions, options, and 1-sentence explanations concise. Each item must be standalone and distinct (never share passages), '
        'with "question", "options" (exact keys A,B,C,D with 4 distinct non-empty choices), '
        '"correct" (single letter A/B/C/D), "section" ("' + section + '"), '
        f'{diff_rule}, and "explanation".\n'
        'Output ONLY compact minified single-line JSON (no indentation, no markdown): {"questions":[...]}'
    )


def _recover_partial_aptitude_items(text: str) -> list[dict]:
    """Salvage complete question dicts from a truncated JSON array/object response."""
    raw = str(text or "")
    array_start = raw.find("[")
    if array_start == -1:
        return []
    items: list[dict] = []
    in_string = False
    escape = False
    depth = 0
    obj_start = -1
    for idx in range(array_start + 1, len(raw)):
        ch = raw[idx]
        if escape:
            escape = False
            continue
        if in_string:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                obj_start = idx
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and obj_start != -1:
                    candidate = raw[obj_start:idx + 1]
                    obj_start = -1
                    try:
                        parsed_obj = json.loads(candidate)
                        if isinstance(parsed_obj, dict):
                            items.append(parsed_obj)
                    except json.JSONDecodeError:
                        continue
        elif ch == "]" and depth == 0:
            break
    return items


def _request_aptitude_batch(
    section: str,
    difficulty_counts: dict[str, int],
    seed: str,
    batch_focus: str,
    avoid_stems: list[str],
) -> list[dict]:
    total = sum(difficulty_counts.values())
    prompt = _build_aptitude_batch_prompt(section, difficulty_counts, seed, batch_focus, avoid_stems)
    # With reasoning_effort="low" on gpt-oss models, 7/7/6 batches fit comfortably
    # within <=1,660 output tokens (keeping total request <=~1,980 tokens so 3 batches
    # fit in one 6,000 TPM rolling window instead of 2).
    max_tokens = min(1660, max(1100, total * 240))
    content, finish_reason = _groq_chat(
        prompt,
        max_tokens=max_tokens,
        json_mode=False,
        temperature=0.75,
        use_cache=False,
        reasoning_effort="low",
    )
    if not content:
        return []
    try:
        parsed = clean_json_response(content)
    except (json.JSONDecodeError, ValueError) as exc:
        salvaged = _recover_partial_aptitude_items(content)
        print(
            f"[WARN] Aptitude batch JSON parse failed (finish_reason={finish_reason}); "
            f"salvaged {len(salvaged)} complete items ({exc})"
        )
        return salvaged
    if isinstance(parsed, dict):
        items = parsed.get("questions")
        if not isinstance(items, list):
            items = next((v for v in parsed.values() if isinstance(v, list)), [])
    elif isinstance(parsed, list):
        items = parsed
    else:
        return []
    return items if isinstance(items, list) else []


def _generate_section_questions(
    section: str,
    attempt_seed: str,
    seen_fingerprints: list[tuple[str, set[str]]],
    progress_callback: Optional[Any] = None,
) -> list[dict]:
    buckets: dict[str, list[dict]] = {diff: [] for diff in _APTITUDE_DIFFICULTY_ORDER}
    section_stems: list[str] = []

    def _emit(message: str) -> None:
        if progress_callback:
            progress_callback(section, buckets, message)

    def _consume(raw_items: list[dict], label: str) -> None:
        accepted = 0
        rejected_invalid = 0
        rejected_full = 0
        for raw in raw_items:
            cleaned = _validate_and_clean_aptitude_item(raw, section, seen_fingerprints)
            if not cleaned:
                rejected_invalid += 1
                continue
            diff = cleaned["difficulty"]
            if len(buckets[diff]) >= _APTITUDE_DIFFICULTY_TARGET[diff]:
                rejected_full += 1
                continue
            seen_fingerprints.append(_question_fingerprint(cleaned["question"]))
            section_stems.append(cleaned["question"])
            buckets[diff].append(cleaned)
            accepted += 1
        counts_summary = {d: len(buckets[d]) for d in _APTITUDE_DIFFICULTY_ORDER}
        print(
            f"[Aptitude] {section} ({label}): raw={len(raw_items)}, accepted={accepted}, "
            f"invalid_or_dup={rejected_invalid}, bucket_full={rejected_full}, buckets={counts_summary}"
        )
        sec_done = sum(len(buckets[d]) for d in _APTITUDE_DIFFICULTY_ORDER)
        _emit(
            f"Validated {sec_done}/{_APTITUDE_SECTION_COUNT} {section} questions"
            if sec_done < _APTITUDE_SECTION_COUNT
            else f"Completed {section} ({_APTITUDE_SECTION_COUNT}/{_APTITUDE_SECTION_COUNT})"
        )

    focus_list = _APTITUDE_SECTION_BATCH_FOCUSES[section]
    initial_batches = (
        ({"Hard": 2, "Medium": 3, "Easy": 2}, focus_list[0]),
        ({"Hard": 2, "Medium": 3, "Easy": 2}, focus_list[1]),
        ({"Medium": 4, "Easy": 2}, focus_list[2]),
    )
    for idx, (diff_plan, focus) in enumerate(initial_batches, start=1):
        pacing_note = " (pacing within AI rate limit)" if groq_token_budget.used() > 4000 else ""
        _emit(f"Generating {section} (batch {idx}/3){pacing_note}...")
        batch_seed = f"{attempt_seed}-{section[:3].lower()}-b{idx}-{uuid.uuid4().hex[:6]}"
        _consume(_request_aptitude_batch(section, diff_plan, batch_seed, focus, section_stems), f"b{idx}")

    max_repairs = 6
    repair_num = 0
    while repair_num < max_repairs:
        deficit = {
            diff: _APTITUDE_DIFFICULTY_TARGET[diff] - len(buckets[diff])
            for diff in _APTITUDE_DIFFICULTY_ORDER
            if len(buckets[diff]) < _APTITUDE_DIFFICULTY_TARGET[diff]
        }
        if not deficit:
            break
        repair_num += 1
        capped_deficit: dict[str, int] = {}
        budget_left = 7
        for diff, count in deficit.items():
            if budget_left <= 0:
                break
            take = min(count, budget_left)
            if take > 0:
                capped_deficit[diff] = take
                budget_left -= take
        missing_total = sum(deficit.values())
        pacing_note = " (pacing within AI rate limit)" if groq_token_budget.used() > 4000 else ""
        _emit(f"Generating remaining {missing_total} {section} question(s){pacing_note}...")
        focus = focus_list[(repair_num - 1) % len(focus_list)]
        batch_seed = f"{attempt_seed}-{section[:3].lower()}-r{repair_num}-{uuid.uuid4().hex[:6]}"
        _consume(
            _request_aptitude_batch(section, capped_deficit, batch_seed, focus, section_stems),
            f"r{repair_num}",
        )

    for diff in _APTITUDE_DIFFICULTY_ORDER:
        if len(buckets[diff]) != _APTITUDE_DIFFICULTY_TARGET[diff]:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"AI could not generate the required {section} difficulty distribution "
                    f"({diff}: got {len(buckets[diff])}, expected {_APTITUDE_DIFFICULTY_TARGET[diff]}). "
                    "Please try starting the assessment again."
                ),
            )

    section_questions = buckets["Easy"] + buckets["Medium"] + buckets["Hard"]
    random.shuffle(section_questions)
    return section_questions


def _validate_aptitude_assessment(questions: list[dict]) -> None:
    if len(questions) != _APTITUDE_TOTAL_QUESTIONS:
        raise ValueError(f"Expected {_APTITUDE_TOTAL_QUESTIONS} questions, got {len(questions)}.")

    ids = [q.get("id") for q in questions]
    if len(set(ids)) != _APTITUDE_TOTAL_QUESTIONS:
        raise ValueError("Duplicate question IDs detected in generated assessment.")

    section_counts = {sec: 0 for sec in _APTITUDE_SECTIONS}
    section_diff_counts = {
        sec: {diff: 0 for diff in _APTITUDE_DIFFICULTY_ORDER}
        for sec in _APTITUDE_SECTIONS
    }
    seen: list[tuple[str, set[str]]] = []

    for q in questions:
        sec = q.get("section")
        diff = q.get("difficulty")
        if sec not in section_counts:
            raise ValueError(f"Invalid question section: {sec!r}")
        if diff not in _APTITUDE_DIFFICULTY_ORDER:
            raise ValueError(f"Invalid question difficulty: {diff!r}")
        options = q.get("options")
        if not isinstance(options, dict) or set(options.keys()) != set(_APTITUDE_VALID_OPTIONS):
            raise ValueError(f"Question {q.get('id')} does not have exact options A, B, C, D.")
        if any(not str(options[k]).strip() for k in _APTITUDE_VALID_OPTIONS):
            raise ValueError(f"Question {q.get('id')} has an empty option.")
        if q.get("correct") not in _APTITUDE_VALID_OPTIONS:
            raise ValueError(f"Question {q.get('id')} has invalid correct answer: {q.get('correct')!r}")
        if not str(q.get("explanation", "")).strip():
            raise ValueError(f"Question {q.get('id')} is missing an explanation.")
        if _is_near_duplicate_aptitude_question(q.get("question", ""), seen):
            raise ValueError(f"Duplicate or near-duplicate question detected at ID {q.get('id')}.")
        seen.append(_question_fingerprint(q["question"]))
        section_counts[sec] += 1
        section_diff_counts[sec][diff] += 1

    for sec in _APTITUDE_SECTIONS:
        if section_counts[sec] != _APTITUDE_SECTION_COUNT:
            raise ValueError(f"Section {sec} has {section_counts[sec]} questions, expected {_APTITUDE_SECTION_COUNT}.")
        for diff, expected in _APTITUDE_DIFFICULTY_TARGET.items():
            if section_diff_counts[sec][diff] != expected:
                raise ValueError(
                    f"Section {sec} difficulty {diff} has {section_diff_counts[sec][diff]} questions, expected {expected}."
                )


def _generate_full_aptitude_assessment(progress_callback: Optional[Any] = None) -> list[dict]:
    attempt_seed = uuid.uuid4().hex[:10]
    seen_fingerprints: list[tuple[str, set[str]]] = []
    all_questions: list[dict] = []
    for section in _APTITUDE_SECTIONS:
        all_questions.extend(
            _generate_section_questions(
                section,
                attempt_seed,
                seen_fingerprints,
                progress_callback=progress_callback,
            )
        )

    numbered: list[dict] = []
    for idx, question in enumerate(all_questions, start=1):
        item = dict(question)
        item["id"] = idx
        numbered.append(item)

    _validate_aptitude_assessment(numbered)
    return numbered


def _public_aptitude_question(q: dict) -> dict:
    return {
        "id": q["id"],
        "question": q["question"],
        "options": q["options"],
        "section": q["section"],
        "topic": q["section"],
        "difficulty": q["difficulty"],
    }


def _validate_submitted_answers(raw_answers: Any, valid_ids: set[int]) -> dict[str, Optional[str]]:
    if not isinstance(raw_answers, dict):
        raise HTTPException(status_code=400, detail="'answers' must be a JSON object mapping question IDs to options.")
    cleaned: dict[str, Optional[str]] = {}
    for raw_qid, raw_opt in raw_answers.items():
        try:
            qid = int(str(raw_qid).strip())
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Invalid question ID in answers: {raw_qid!r}")
        if qid not in valid_ids:
            raise HTTPException(status_code=400, detail=f"Submitted answer references unknown question ID: {qid}")
        if raw_opt is None or (isinstance(raw_opt, str) and not raw_opt.strip()):
            continue
        opt = str(raw_opt).strip().upper()
        if opt not in _APTITUDE_VALID_OPTIONS:
            raise HTTPException(status_code=400, detail=f"Invalid option {raw_opt!r} for question {qid}. Must be A, B, C, or D.")
        cleaned[str(qid)] = opt
    return cleaned


def _validate_marked_ids(raw_marked: Any, valid_ids: set[int]) -> list[int]:
    if raw_marked is None:
        return []
    if not isinstance(raw_marked, list):
        raise HTTPException(status_code=400, detail="'marked_for_review' must be an array of question IDs.")
    seen: list[int] = []
    for item in raw_marked:
        try:
            qid = int(item)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Invalid marked_for_review question ID: {item!r}")
        if qid not in valid_ids:
            raise HTTPException(status_code=400, detail=f"marked_for_review contains unknown question ID: {qid}")
        if qid not in seen:
            seen.append(qid)
    return seen


def _grade_aptitude_attempt(
    attempt: dict,
    answers_map: dict[str, Optional[str]],
    auto_submitted: bool,
    timed_out: bool,
    now: float,
) -> dict:
    questions = attempt["questions"]
    total_questions = len(questions)
    correct_count = 0
    incorrect_count = 0
    unanswered_count = 0

    section_stats = {
        sec: {"correct": 0, "incorrect": 0, "unanswered": 0, "total": 0}
        for sec in _APTITUDE_SECTIONS
    }
    difficulty_stats = {
        diff: {"correct": 0, "incorrect": 0, "unanswered": 0, "total": 0}
        for diff in _APTITUDE_DIFFICULTY_ORDER
    }
    review: list[dict] = []

    for q in questions:
        qid = q["id"]
        sec = q["section"]
        diff = q["difficulty"]
        selected = answers_map.get(str(qid))
        correct_ans = q["correct"]

        section_stats[sec]["total"] += 1
        difficulty_stats[diff]["total"] += 1

        if selected is None:
            status = "unanswered"
            is_correct = False
            unanswered_count += 1
            section_stats[sec]["unanswered"] += 1
            difficulty_stats[diff]["unanswered"] += 1
        elif selected == correct_ans:
            status = "correct"
            is_correct = True
            correct_count += 1
            section_stats[sec]["correct"] += 1
            difficulty_stats[diff]["correct"] += 1
        else:
            status = "incorrect"
            is_correct = False
            incorrect_count += 1
            section_stats[sec]["incorrect"] += 1
            difficulty_stats[diff]["incorrect"] += 1

        review.append({
            "id": qid,
            "question": q["question"],
            "options": q["options"],
            "section": sec,
            "topic": sec,
            "difficulty": diff,
            "selected_answer": selected,
            "correct_answer": correct_ans,
            "is_correct": is_correct,
            "status": status,
            "explanation": q["explanation"],
        })

    for bucket in list(section_stats.values()) + list(difficulty_stats.values()):
        bucket["percentage"] = round((bucket["correct"] / bucket["total"]) * 100, 1) if bucket["total"] else 0.0

    started_at = float(attempt["started_at"])
    duration = int(attempt.get("duration_seconds", _APTITUDE_DURATION_SECONDS))
    time_taken_seconds = duration if timed_out else min(duration, max(0, int(round(now - started_at))))
    accuracy_percentage = round((correct_count / total_questions) * 100, 1) if total_questions else 0.0

    return {
        "attempt_id": attempt["attempt_id"],
        "status": "auto_submitted" if auto_submitted else "submitted",
        "auto_submitted": auto_submitted,
        "timed_out": timed_out,
        "total_questions": total_questions,
        "score": correct_count,
        "correct_count": correct_count,
        "incorrect_count": incorrect_count,
        "unanswered_count": unanswered_count,
        "accuracy_percentage": accuracy_percentage,
        "duration_seconds": duration,
        "time_taken_seconds": time_taken_seconds,
        "started_at": attempt["started_at_iso"],
        "expires_at": attempt["expires_at_iso"],
        "submitted_at": datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).isoformat(),
        "section_scores": section_stats,
        "difficulty_scores": difficulty_stats,
        "review": review,
    }


def _finalize_aptitude_attempt(
    attempt: dict,
    answers_map: dict[str, Optional[str]],
    auto_submitted: bool,
    timed_out: bool,
    now: float,
) -> dict:
    result = _grade_aptitude_attempt(attempt, answers_map, auto_submitted, timed_out, now)
    attempt["status"] = result["status"]
    attempt["submitted_at"] = now
    attempt["submitted_at_iso"] = result["submitted_at"]
    attempt["submitted_answers"] = answers_map
    attempt["result"] = result
    _save_aptitude_attempt(attempt)
    return result


def _initial_aptitude_progress() -> dict:
    return {
        "current_section": _APTITUDE_SECTIONS[0],
        "questions_generated": 0,
        "total_questions": _APTITUDE_TOTAL_QUESTIONS,
        "percentage": 0,
        "status_message": "Starting assessment generation...",
        "sections": {
            sec: {
                "generated": 0,
                "target": _APTITUDE_SECTION_COUNT,
                "status": "generating" if idx == 0 else "pending",
                "difficulty": {diff: 0 for diff in _APTITUDE_DIFFICULTY_ORDER},
            }
            for idx, sec in enumerate(_APTITUDE_SECTIONS)
        },
    }


def _public_aptitude_payload(attempt: dict, now: Optional[float] = None) -> dict:
    status = attempt.get("status")
    if status in ("submitted", "auto_submitted") and attempt.get("result"):
        return attempt["result"]
    duration = int(attempt.get("duration_seconds", _APTITUDE_DURATION_SECONDS))
    if status == "generating":
        return {
            "attempt_id": attempt["attempt_id"],
            "status": "generating",
            "total_questions": _APTITUDE_TOTAL_QUESTIONS,
            "total": _APTITUDE_TOTAL_QUESTIONS,
            "duration_seconds": duration,
            "started_at": None,
            "expires_at": None,
            "remaining_seconds": duration,
            "progress": attempt.get("progress") or _initial_aptitude_progress(),
            "error": None,
            "questions": [],
        }
    if status == "failed":
        return {
            "attempt_id": attempt["attempt_id"],
            "status": "failed",
            "total_questions": _APTITUDE_TOTAL_QUESTIONS,
            "total": _APTITUDE_TOTAL_QUESTIONS,
            "duration_seconds": duration,
            "started_at": None,
            "expires_at": None,
            "remaining_seconds": duration,
            "progress": attempt.get("progress") or _initial_aptitude_progress(),
            "error": attempt.get("error") or "Failed to generate aptitude assessment.",
            "error_status": int(attempt.get("error_status") or 502),
            "questions": [],
        }
    now_ts = time.time() if now is None else now
    expires_at = float(attempt["expires_at"])
    remaining = max(0, int(math.ceil(expires_at - now_ts)))
    return {
        "attempt_id": attempt["attempt_id"],
        "status": status,
        "total_questions": len(attempt["questions"]),
        "total": len(attempt["questions"]),
        "duration_seconds": duration,
        "started_at": attempt["started_at_iso"],
        "expires_at": attempt["expires_at_iso"],
        "remaining_seconds": remaining,
        "progress": attempt.get("progress"),
        "sections": [
            {
                "name": sec,
                "count": _APTITUDE_SECTION_COUNT,
                "difficulty_distribution": dict(_APTITUDE_DIFFICULTY_TARGET),
            }
            for sec in _APTITUDE_SECTIONS
        ],
        "difficulty_distribution": dict(_APTITUDE_TOTAL_DIFFICULTY_TARGET),
        "draft_answers": attempt.get("draft_answers", {}),
        "marked_for_review": attempt.get("marked_for_review", []),
        "current_index": int(attempt.get("current_index", 0)),
        "questions": [_public_aptitude_question(q) for q in attempt["questions"]],
    }


def _update_aptitude_generation_progress(
    attempt_id: str,
    attempts_dir: str,
    section: str,
    buckets: dict[str, list[dict]],
    status_message: str,
) -> None:
    with _aptitude_storage_lock:
        attempt = _load_aptitude_attempt(attempt_id, attempts_dir=attempts_dir)
        if attempt.get("status") != "generating":
            return
        progress = attempt.get("progress") or _initial_aptitude_progress()
        diff_counts = {diff: len(buckets[diff]) for diff in _APTITUDE_DIFFICULTY_ORDER}
        sec_total = sum(diff_counts.values())
        sec_entry = progress["sections"].get(section, {})
        sec_entry["generated"] = sec_total
        sec_entry["target"] = _APTITUDE_SECTION_COUNT
        sec_entry["difficulty"] = diff_counts
        sec_entry["status"] = "completed" if sec_total >= _APTITUDE_SECTION_COUNT else "generating"
        progress["sections"][section] = sec_entry
        progress["current_section"] = section
        progress["status_message"] = status_message
        total_gen = sum(item["generated"] for item in progress["sections"].values())
        progress["questions_generated"] = total_gen
        progress["percentage"] = round((total_gen / _APTITUDE_TOTAL_QUESTIONS) * 100)
        attempt["progress"] = progress
        _save_aptitude_attempt(attempt, attempts_dir=attempts_dir)


def _mark_aptitude_attempt_failed(
    attempt: dict,
    message: str,
    error_status: int = 502,
    attempts_dir: Optional[str] = None,
) -> dict:
    with _aptitude_storage_lock:
        progress = attempt.get("progress")
        if not isinstance(progress, dict):
            progress = _initial_aptitude_progress()
        sections = progress.get("sections")
        if isinstance(sections, dict):
            for sec_entry in sections.values():
                if isinstance(sec_entry, dict) and sec_entry.get("status") == "generating":
                    sec_entry["status"] = "failed"
        progress["status_message"] = message
        attempt["status"] = "failed"
        attempt["started_at"] = None
        attempt["expires_at"] = None
        attempt["started_at_iso"] = None
        attempt["expires_at_iso"] = None
        attempt["questions"] = []
        attempt["error"] = message
        attempt["error_status"] = int(error_status)
        attempt["progress"] = progress
        _save_aptitude_attempt(attempt, attempts_dir=attempts_dir)
        return attempt


def _cleanup_aptitude_future(attempt_id: str, _future: Optional[Any] = None) -> None:
    with _aptitude_storage_lock:
        _aptitude_gen_futures.pop(attempt_id, None)
        for sid in [k for k, aid in _aptitude_session_active.items() if aid == attempt_id]:
            _aptitude_session_active.pop(sid, None)


def _prune_completed_aptitude_futures() -> None:
    with _aptitude_storage_lock:
        for aid in [k for k, fut in _aptitude_gen_futures.items() if fut.done()]:
            _aptitude_gen_futures.pop(aid, None)
        for sid in [k for k, aid in _aptitude_session_active.items() if aid not in _aptitude_gen_futures]:
            _aptitude_session_active.pop(sid, None)
        now_ts = time.monotonic()
        for key in [
            k
            for k, (ts, aid) in _aptitude_idempotency_keys.items()
            if (now_ts - ts) > 300.0 and aid not in _aptitude_gen_futures
        ]:
            _aptitude_idempotency_keys.pop(key, None)


def _has_active_aptitude_job(attempt_id: str) -> bool:
    with _aptitude_storage_lock:
        future = _aptitude_gen_futures.get(attempt_id)
        if future is None:
            return False
        if future.done():
            _cleanup_aptitude_future(attempt_id, future)
            return False
        return True


def _recover_interrupted_aptitude_attempts(attempts_dir: Optional[str] = None) -> int:
    target_dir = attempts_dir or _APTITUDE_ATTEMPTS_DIR
    if not os.path.isdir(target_dir):
        return 0
    recovered = 0
    with _aptitude_storage_lock:
        _prune_completed_aptitude_futures()
        for name in os.listdir(target_dir):
            if not name.endswith(".json"):
                continue
            attempt_id = name[:-5]
            if _has_active_aptitude_job(attempt_id):
                continue
            filepath = os.path.join(target_dir, name)
            try:
                with open(filepath, "r", encoding="utf-8") as handle:
                    attempt = json.load(handle)
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            if not isinstance(attempt, dict) or attempt.get("status") != "generating":
                continue
            _mark_aptitude_attempt_failed(
                attempt,
                _APTITUDE_RESTART_ERROR_MESSAGE,
                error_status=503,
                attempts_dir=target_dir,
            )
            recovered += 1
    if recovered:
        print(f"[Aptitude] Marked {recovered} interrupted generation attempt(s) as failed after startup.")
    return recovered


def _run_aptitude_generation_job(attempt_id: str, attempts_dir: str) -> None:
    def _on_progress(section: str, buckets: dict[str, list[dict]], message: str) -> None:
        _update_aptitude_generation_progress(attempt_id, attempts_dir, section, buckets, message)

    try:
        questions = _generate_full_aptitude_assessment(progress_callback=_on_progress)
        with _aptitude_storage_lock:
            attempt = _load_aptitude_attempt(attempt_id, attempts_dir=attempts_dir)
            now = time.time()
            expires_at = now + _APTITUDE_DURATION_SECONDS
            attempt["status"] = "in_progress"
            attempt["started_at"] = now
            attempt["expires_at"] = expires_at
            attempt["started_at_iso"] = datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).isoformat()
            attempt["expires_at_iso"] = datetime.datetime.fromtimestamp(expires_at, tz=datetime.timezone.utc).isoformat()
            attempt["questions"] = questions
            attempt["error"] = None
            attempt["error_status"] = None
            progress = attempt.get("progress") or _initial_aptitude_progress()
            for sec in _APTITUDE_SECTIONS:
                progress["sections"][sec] = {
                    "generated": _APTITUDE_SECTION_COUNT,
                    "target": _APTITUDE_SECTION_COUNT,
                    "status": "completed",
                    "difficulty": dict(_APTITUDE_DIFFICULTY_TARGET),
                }
            progress["current_section"] = None
            progress["questions_generated"] = _APTITUDE_TOTAL_QUESTIONS
            progress["percentage"] = 100
            progress["status_message"] = "All 60 questions validated and ready."
            attempt["progress"] = progress
            _save_aptitude_attempt(attempt, attempts_dir=attempts_dir)
    except HTTPException as exc:
        with _aptitude_storage_lock:
            try:
                attempt = _load_aptitude_attempt(attempt_id, attempts_dir=attempts_dir)
            except HTTPException:
                return
            _mark_aptitude_attempt_failed(
                attempt,
                str(exc.detail),
                error_status=exc.status_code,
                attempts_dir=attempts_dir,
            )
    except Exception as exc:
        traceback.print_exc()
        error_msg = f"Failed to generate aptitude assessment: {type(exc).__name__}: {str(exc)[:200]}"
        with _aptitude_storage_lock:
            try:
                attempt = _load_aptitude_attempt(attempt_id, attempts_dir=attempts_dir)
            except HTTPException:
                return
            _mark_aptitude_attempt_failed(
                attempt,
                error_msg,
                error_status=500,
                attempts_dir=attempts_dir,
            )
    finally:
        _cleanup_aptitude_future(attempt_id)


def _wait_for_aptitude_generations(timeout: float = 15.0) -> None:
    with _aptitude_storage_lock:
        futures = list(_aptitude_gen_futures.values())
    for future in futures:
        future.result(timeout=timeout)


def _create_aptitude_attempt_async(
    client_session: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    supersede_attempt_id: Optional[str] = None,
) -> dict:
    clean_session = (client_session or "").strip()[:128] or None
    clean_idem = (idempotency_key or "").strip()[:128] or None
    clean_supersede = (supersede_attempt_id or "").strip()[:128] or None

    with _aptitude_storage_lock:
        _prune_completed_aptitude_futures()

        if clean_idem and clean_idem in _aptitude_idempotency_keys:
            _ts, prev_id = _aptitude_idempotency_keys[clean_idem]
            try:
                existing = _load_aptitude_attempt(prev_id)
                if existing.get("status") in ("generating", "in_progress"):
                    return _public_aptitude_payload(existing)
            except HTTPException:
                _aptitude_idempotency_keys.pop(clean_idem, None)

        if clean_session and clean_supersede:
            if _aptitude_session_active.get(clean_session) == clean_supersede:
                _aptitude_session_active.pop(clean_session, None)

        if clean_session and clean_session in _aptitude_session_active:
            active_id = _aptitude_session_active[clean_session]
            if _has_active_aptitude_job(active_id):
                raise HTTPException(
                    status_code=429,
                    detail="An assessment is already generating for your session. Please wait for it to complete or return to setup.",
                )
            _aptitude_session_active.pop(clean_session, None)

        if len(_aptitude_gen_futures) >= _APTITUDE_MAX_ACTIVE_JOBS:
            raise HTTPException(
                status_code=503,
                detail=(
                    "The assessment generator is currently busy "
                    f"(maximum {_APTITUDE_MAX_RUNNING_JOBS} running and {_APTITUDE_MAX_QUEUED_JOBS} queued requests). "
                    "Please wait a moment and try again."
                ),
            )

        attempt_id = uuid.uuid4().hex
        attempts_dir = _APTITUDE_ATTEMPTS_DIR
        attempt = {
            "attempt_id": attempt_id,
            "status": "generating",
            "duration_seconds": _APTITUDE_DURATION_SECONDS,
            "created_at": time.time(),
            "started_at": None,
            "expires_at": None,
            "started_at_iso": None,
            "expires_at_iso": None,
            "questions": [],
            "progress": _initial_aptitude_progress(),
            "error": None,
            "error_status": None,
            "draft_answers": {},
            "marked_for_review": [],
            "current_index": 0,
            "submitted_at": None,
            "submitted_at_iso": None,
            "submitted_answers": None,
            "result": None,
        }
        _save_aptitude_attempt(attempt, attempts_dir=attempts_dir)
        try:
            future = _aptitude_gen_executor.submit(_run_aptitude_generation_job, attempt_id, attempts_dir)
        except Exception as exc:
            filepath = _aptitude_file_path(attempt_id, attempts_dir=attempts_dir)
            if os.path.exists(filepath):
                try:
                    os.remove(filepath)
                except OSError:
                    pass
            raise HTTPException(
                status_code=503,
                detail="Assessment generator is temporarily unavailable. Please try again.",
            ) from exc

        _aptitude_gen_futures[attempt_id] = future
        future.add_done_callback(lambda fut, aid=attempt_id: _cleanup_aptitude_future(aid, fut))
        if clean_session:
            _aptitude_session_active[clean_session] = attempt_id
        if clean_idem:
            _aptitude_idempotency_keys[clean_idem] = (time.monotonic(), attempt_id)
        return _public_aptitude_payload(attempt)


def _completed_aptitude_progress() -> dict:
    return {
        "current_section": None,
        "questions_generated": _APTITUDE_TOTAL_QUESTIONS,
        "total_questions": _APTITUDE_TOTAL_QUESTIONS,
        "percentage": 100,
        "status_message": "All 60 questions validated and ready.",
        "sections": {
            sec: {
                "generated": _APTITUDE_SECTION_COUNT,
                "target": _APTITUDE_SECTION_COUNT,
                "status": "completed",
                "difficulty": dict(_APTITUDE_DIFFICULTY_TARGET),
            }
            for sec in _APTITUDE_SECTIONS
        },
    }


def _normalize_aptitude_session_token(value: Optional[str]) -> Optional[str]:
    clean = (value or "").strip()[:128]
    return clean or None


def _verify_aptitude_ownership(attempt: dict, caller_session: Optional[str]) -> None:
    if "client_session" not in attempt:
        # Preserve safe read/write compatibility for legacy pre-Stage-2 attempt files.
        return
    owner_session = attempt.get("client_session")
    if owner_session is not None and caller_session != owner_session:
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to access or modify this aptitude assessment attempt.",
        )
    if owner_session is None and caller_session is not None:
        raise HTTPException(
            status_code=403,
            detail="Session ownership mismatch for this aptitude assessment attempt.",
        )


def _find_most_recent_aptitude_template_ids(
    client_session: Optional[str],
    attempts_dir: Optional[str] = None,
) -> Optional[set[str]]:
    if not client_session:
        return None
    target_dir = attempts_dir or _APTITUDE_ATTEMPTS_DIR
    if not os.path.isdir(target_dir):
        return None
    best_sort_key: Optional[tuple[float, float, str]] = None
    best_ids: Optional[set[str]] = None
    for name in os.listdir(target_dir):
        if not name.endswith(".json"):
            continue
        filepath = os.path.join(target_dir, name)
        try:
            with open(filepath, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("client_session") != client_session:
            continue
        questions = data.get("questions")
        if not isinstance(questions, list) or not questions:
            continue
        tids = {str(q["template_id"]) for q in questions if isinstance(q, dict) and q.get("template_id")}
        if not tids:
            continue
        try:
            mtime = os.path.getmtime(filepath)
        except OSError:
            mtime = 0.0
        ts = float(data.get("created_at") or data.get("started_at") or 0.0)
        sort_key = (ts, mtime, str(data.get("attempt_id") or name))
        if best_sort_key is None or sort_key > best_sort_key:
            best_sort_key = sort_key
            best_ids = tids
    return best_ids


def _create_deterministic_aptitude_attempt(
    client_session: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    supersede_attempt_id: Optional[str] = None,
) -> dict:
    clean_session = _normalize_aptitude_session_token(client_session)
    clean_idem = _normalize_aptitude_session_token(idempotency_key)
    clean_supersede = _normalize_aptitude_session_token(supersede_attempt_id)

    with _aptitude_storage_lock:
        _prune_completed_aptitude_futures()
        now = time.time()

        if clean_idem and clean_idem in _aptitude_idempotency_keys:
            _ts, prev_id = _aptitude_idempotency_keys[clean_idem]
            try:
                existing = _load_aptitude_attempt(prev_id)
                if existing.get("client_session") == clean_session:
                    status = existing.get("status")
                    if status == "generating":
                        return _public_aptitude_payload(existing, now=now)
                    if status == "in_progress" and existing.get("expires_at") is not None and now < float(existing["expires_at"]):
                        return _public_aptitude_payload(existing, now=now)
            except HTTPException:
                _aptitude_idempotency_keys.pop(clean_idem, None)

        if clean_session and clean_supersede:
            if _aptitude_session_active.get(clean_session) == clean_supersede:
                _aptitude_session_active.pop(clean_session, None)

        if clean_session and clean_session in _aptitude_session_active:
            active_id = _aptitude_session_active[clean_session]
            if _has_active_aptitude_job(active_id):
                raise HTTPException(
                    status_code=429,
                    detail="An assessment is already generating for your session. Please wait for it to complete or return to setup.",
                )
            _aptitude_session_active.pop(clean_session, None)

        attempts_dir = _APTITUDE_ATTEMPTS_DIR
        exclude_ids = _find_most_recent_aptitude_template_ids(clean_session, attempts_dir=attempts_dir)
        questions = _aptitude_engine.generate_aptitude_assessment(exclude_template_ids=exclude_ids)

        expires_at = now + _APTITUDE_DURATION_SECONDS
        attempt_id = uuid.uuid4().hex
        attempt = {
            "attempt_id": attempt_id,
            "client_session": clean_session,
            "idempotency_key": clean_idem,
            "status": "in_progress",
            "duration_seconds": _APTITUDE_DURATION_SECONDS,
            "created_at": now,
            "started_at": now,
            "expires_at": expires_at,
            "started_at_iso": datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).isoformat(),
            "expires_at_iso": datetime.datetime.fromtimestamp(expires_at, tz=datetime.timezone.utc).isoformat(),
            "questions": questions,
            "progress": _completed_aptitude_progress(),
            "error": None,
            "error_status": None,
            "draft_answers": {},
            "marked_for_review": [],
            "current_index": 0,
            "submitted_at": None,
            "submitted_at_iso": None,
            "submitted_answers": None,
            "result": None,
        }
        _save_aptitude_attempt(attempt, attempts_dir=attempts_dir)
        if clean_idem:
            _aptitude_idempotency_keys[clean_idem] = (time.monotonic(), attempt_id)
        return _public_aptitude_payload(attempt, now=now)


def _create_aptitude_attempt_sync() -> dict:
    questions = _generate_full_aptitude_assessment()
    now = time.time()
    expires_at = now + _APTITUDE_DURATION_SECONDS
    attempt_id = uuid.uuid4().hex
    attempt = {
        "attempt_id": attempt_id,
        "status": "in_progress",
        "duration_seconds": _APTITUDE_DURATION_SECONDS,
        "started_at": now,
        "expires_at": expires_at,
        "started_at_iso": datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).isoformat(),
        "expires_at_iso": datetime.datetime.fromtimestamp(expires_at, tz=datetime.timezone.utc).isoformat(),
        "questions": questions,
        "draft_answers": {},
        "marked_for_review": [],
        "current_index": 0,
        "submitted_at": None,
        "submitted_at_iso": None,
        "submitted_answers": None,
        "result": None,
    }
    _save_aptitude_attempt(attempt)
    return _public_aptitude_payload(attempt, now=now)


class AptitudeProgressRequest(BaseModel):
    answers: Optional[Dict[str, Optional[str]]] = None
    marked_for_review: Optional[List[int]] = None
    current_index: Optional[int] = None


class AptitudeSubmitRequest(BaseModel):
    answers: Dict[str, Optional[str]] = Field(default_factory=dict)
    auto_submitted: bool = False


@app.post("/aptitude/start")
async def start_aptitude_test(
    x_client_session: Optional[str] = Header(default=None),
    x_idempotency_key: Optional[str] = Header(default=None),
    x_supersede_attempt: Optional[str] = Header(default=None),
):
    """Create a verified 60-question aptitude attempt immediately using the deterministic engine."""
    try:
        return _create_deterministic_aptitude_attempt(
            client_session=x_client_session,
            idempotency_key=x_idempotency_key,
            supersede_attempt_id=x_supersede_attempt,
        )
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to start aptitude assessment: {type(e).__name__}: {str(e)[:200]}")


@app.post("/aptitude/generate")
async def generate_aptitude_test(
    count: int = _APTITUDE_TOTAL_QUESTIONS,
    x_client_session: Optional[str] = Header(default=None),
    x_idempotency_key: Optional[str] = Header(default=None),
    x_supersede_attempt: Optional[str] = Header(default=None),
):
    """Compatibility route: creates a verified 60-question assessment without exposing answer keys."""
    if count != _APTITUDE_TOTAL_QUESTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Assessment must contain exactly {_APTITUDE_TOTAL_QUESTIONS} questions (20 per section).",
        )
    try:
        return _create_deterministic_aptitude_attempt(
            client_session=x_client_session,
            idempotency_key=x_idempotency_key,
            supersede_attempt_id=x_supersede_attempt,
        )
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to generate questions: {type(e).__name__}: {str(e)[:200]}")


@app.get("/aptitude/{attempt_id}")
async def get_aptitude_attempt(
    attempt_id: str,
    x_client_session: Optional[str] = Header(default=None),
):
    """Return generation progress, active attempt state (without answer keys), or finalized grading result."""
    clean_session = _normalize_aptitude_session_token(x_client_session)
    with _aptitude_storage_lock:
        attempt = _load_aptitude_attempt(attempt_id)
        _verify_aptitude_ownership(attempt, clean_session)
        now = time.time()
        if attempt.get("status") == "generating" and not _has_active_aptitude_job(attempt_id):
            attempt = _mark_aptitude_attempt_failed(
                attempt,
                _APTITUDE_ORPHAN_ERROR_MESSAGE,
                error_status=503,
            )
            return _public_aptitude_payload(attempt, now=now)
        if (
            attempt.get("status") == "in_progress"
            and attempt.get("expires_at") is not None
            and now >= float(attempt["expires_at"])
        ):
            return _finalize_aptitude_attempt(
                attempt,
                attempt.get("draft_answers", {}),
                auto_submitted=True,
                timed_out=True,
                now=now,
            )
        return _public_aptitude_payload(attempt, now=now)


@app.patch("/aptitude/{attempt_id}/progress")
async def update_aptitude_progress(
    attempt_id: str,
    req: AptitudeProgressRequest,
    x_client_session: Optional[str] = Header(default=None),
):
    """Persist draft selections, review flags, and question index while the timer is active."""
    clean_session = _normalize_aptitude_session_token(x_client_session)
    with _aptitude_storage_lock:
        attempt = _load_aptitude_attempt(attempt_id)
        _verify_aptitude_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status in ("submitted", "auto_submitted"):
            raise HTTPException(status_code=409, detail="Assessment has already been finalized.")
        if status == "generating":
            raise HTTPException(status_code=409, detail="Assessment is still generating.")
        if status != "in_progress" or attempt.get("expires_at") is None:
            raise HTTPException(status_code=409, detail="Assessment is not active.")
        now = time.time()
        if now > float(attempt["expires_at"]) + _APTITUDE_PROGRESS_GRACE_SECONDS:
            _finalize_aptitude_attempt(
                attempt,
                attempt.get("draft_answers", {}),
                auto_submitted=True,
                timed_out=True,
                now=now,
            )
            raise HTTPException(status_code=409, detail="Assessment time has expired and the test was auto-submitted.")

        valid_ids = {q["id"] for q in attempt["questions"]}
        if req.answers is not None:
            attempt["draft_answers"] = _validate_submitted_answers(req.answers, valid_ids)
        if req.marked_for_review is not None:
            attempt["marked_for_review"] = _validate_marked_ids(req.marked_for_review, valid_ids)
        if req.current_index is not None:
            attempt["current_index"] = max(0, min(len(attempt["questions"]) - 1, int(req.current_index)))
        _save_aptitude_attempt(attempt)
        return {
            "attempt_id": attempt_id,
            "status": attempt["status"],
            "remaining_seconds": max(0, int(math.ceil(float(attempt["expires_at"]) - now))),
        }


@app.post("/aptitude/{attempt_id}/submit")
async def submit_aptitude_test(
    attempt_id: str,
    req: AptitudeSubmitRequest,
    x_client_session: Optional[str] = Header(default=None),
):
    """Authoritatively grade and finalize an aptitude assessment on the backend."""
    clean_session = _normalize_aptitude_session_token(x_client_session)
    with _aptitude_storage_lock:
        attempt = _load_aptitude_attempt(attempt_id)
        _verify_aptitude_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status in ("submitted", "auto_submitted"):
            raise HTTPException(
                status_code=409,
                detail="This assessment has already been submitted and cannot be modified.",
            )
        if status == "generating":
            raise HTTPException(status_code=409, detail="Assessment is still generating and cannot be submitted yet.")
        if status != "in_progress" or attempt.get("expires_at") is None:
            raise HTTPException(status_code=409, detail="Assessment generation failed and cannot be submitted.")

        valid_ids = {q["id"] for q in attempt["questions"]}
        submitted_answers = _validate_submitted_answers(req.answers, valid_ids)

        now = time.time()
        expires_at = float(attempt["expires_at"])
        past_grace = now > expires_at + _APTITUDE_SUBMIT_GRACE_SECONDS
        timed_out = now > expires_at
        auto_submitted = bool(req.auto_submitted or timed_out)
        # If the submission arrives past the grace window, grade only pre-expiry saved answers.
        answers_to_grade = attempt.get("draft_answers", {}) if past_grace else submitted_answers

        return _finalize_aptitude_attempt(
            attempt,
            answers_to_grade,
            auto_submitted=auto_submitted,
            timed_out=timed_out,
            now=now,
        )


class StartInterviewRequest(BaseModel):
    role: str = "Software Engineer"
    interview_type: str = "Technical"
    candidate_profile: Dict[str, Any] = Field(default_factory=dict)


@app.post("/interview/start")
async def start_interview(req: StartInterviewRequest):
    """Start a mock interview. Returns the first question."""
    intro_prefix = (
        f"Hi, I'm Arjun Mehta, your AI interviewer for this {req.interview_type} round "
        f"for the {req.role} role. I'll ask one question at a time, listen to your response, "
        f"share quick coaching, and follow up naturally. Let's begin."
    )

    if req.interview_type.strip().lower() == "hr":
        payload = _normalise_interview_question({
            "question": "Hi, welcome to the interview. Please introduce yourself.",
            "question_number": 1,
            "difficulty": "Easy",
            "topic": "Introduction",
            "phase": "introduction",
            "hint": "Keep it concise and focus on your background.",
        }, 1)
        payload["spoken_intro"] = intro_prefix
        return payload

    profile_context = _format_candidate_profile(req.candidate_profile)
    round_guidance = _interview_round_guidance(req.interview_type)
    prompt = f"""You are an expert AI interviewer conducting a {req.interview_type} round for a {req.role} position.
Generate only the FIRST question. Do not generate an evaluation or any follow-up question.
{profile_context}

INTERVIEW TYPE:
- HR: Introduction, strengths/weaknesses, teamwork, why this company, career goals, situational questions
- Technical: Core CS concepts — DSA, OOP, DBMS, OS, CN relevant to {req.role}
- Coding: A coding problem with clear input/output, fresher difficulty level

{round_guidance}

Return ONLY this JSON:
{{
  "question": "The interview question",
  "question_number": 1,
  "difficulty": "Easy",
  "topic": "Topic area",
  "hint": "A subtle hint (1 line)"
}}
No extra text."""

    try:
        result = call_ai_json(prompt, max_tokens=1024)
        payload = _normalise_interview_question(result, 1)
        payload["spoken_intro"] = intro_prefix
        return payload
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to start interview: {type(e).__name__}: {str(e)[:200]}")


class AnswerRequest(BaseModel):
    question: str
    answer: str
    role: str = "Software Engineer"
    interview_type: str = "Technical"
    question_number: int = 1
    current_difficulty: str = "Easy"
    include_next: bool = False
    total_questions: int = 8
    history: List[Dict[str, Any]] = Field(default_factory=list)
    candidate_profile: Dict[str, Any] = Field(default_factory=dict)


@app.post("/interview/answer")
async def evaluate_answer(req: AnswerRequest):
    """Evaluate the submitted answer with natural spoken coaching, optionally generating the next question in one call."""
    if not req.answer.strip():
        raise HTTPException(status_code=400, detail="Answer cannot be empty.")

    history_text = _format_interview_history(req.history)
    profile_context = _format_candidate_profile(req.candidate_profile)
    round_guidance = _interview_round_guidance(req.interview_type)
    should_generate_next = bool(req.include_next and req.question_number < req.total_questions)
    next_num = req.question_number + 1
    hr_phase = _hr_phase(next_num) if (should_generate_next and req.interview_type.strip().lower() == "hr") else ""

    next_question_block = ""
    if should_generate_next:
        next_question_block = f"""
ALSO generate Question #{next_num} in the same JSON under "next_question" (do NOT repeat prior questions; ask a contextual follow-up or move naturally to the next topic; {f'HR phase: {hr_phase}; ' if hr_phase else ''}adapt difficulty gradually from {req.current_difficulty})."""

    next_question_schema = ""
    if should_generate_next:
        next_question_schema = f""",
  "next_question": {{
    "question": "One natural interview question for #{next_num}",
    "question_number": {next_num},
    "difficulty": "Easy / Medium / Hard",
    "topic": "Topic area",
    "phase": "{hr_phase}",
    "hint": "A subtle hint in one line"
  }}"""

    prompt = f"""You are a warm, encouraging, realistic human AI interviewer conducting a {req.interview_type} round for {req.role}.
Evaluate the candidate's answer below.
{profile_context}
{history_text}
{round_guidance}

CURRENT QUESTION #{req.question_number}: "{req.question}"
CANDIDATE'S ANSWER: "{req.answer}"

For HR questions, accept multiple reasonable answers and evaluate communication, clarity,
confidence, structure, ownership, and evidence. For technical/coding questions, correctness
and reasoning matter more. For coding questions also evaluate problem understanding,
algorithm choice, optimization, time complexity, space complexity, edge cases, and code
quality if code is provided.

IMPORTANT FOR "spoken_coaching":
Write a concise, natural, human-sounding spoken coaching response (3 to 5 sentences, ~15-25 seconds when spoken aloud) tailored specifically to the candidate's actual answer above:
1. Briefly state what was good about their answer.
2. Point out what was missing or could be stronger.
3. Explain specifically how to improve it.
4. Give a concrete, natural better example phrasing ("You could phrase it like this: '...'").
Be encouraging like a mentor. Do NOT read numeric scores, bullet lists, or markdown aloud.{next_question_block}

Return ONLY this JSON:
{{
  "feedback": {{
    "score": 1-10,
    "verdict": "Excellent / Good / Average / Needs Improvement",
    "acceptable": true,
    "strengths": ["max 2 points"],
    "weaknesses": ["max 2 points"],
    "better_answer": "A concise stronger answer or a corrected approach (3-5 lines)",
    "actionable_feedback": "One short action for the next answer",
    "spoken_coaching": "Natural 3-5 sentence spoken coaching including strength, gap, how to improve, and a better phrasing example"
   }}{next_question_schema}
}}
No extra text."""

    try:
        result = call_ai_json(prompt, max_tokens=1500 if should_generate_next else 1150)
        if not isinstance(result, dict) or not isinstance(result.get("feedback"), dict):
            raise ValueError("AI evaluation response did not contain a feedback object")
        response_payload: Dict[str, Any] = {"feedback": _normalise_interview_feedback(result["feedback"])}
        if should_generate_next and isinstance(result.get("next_question"), dict):
            try:
                response_payload["next_question"] = _normalise_interview_question(result["next_question"], next_num)
            except Exception:
                pass
        return response_payload
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to evaluate answer: {type(e).__name__}: {str(e)[:200]}")


class NextInterviewQuestionRequest(BaseModel):
    role: str = "Software Engineer"
    interview_type: str = "Technical"
    question_number: int = 1
    current_question: str
    current_answer: str
    current_feedback: Dict[str, Any] = Field(default_factory=dict)
    current_difficulty: str = "Easy"
    history: List[Dict[str, Any]] = Field(default_factory=list)
    candidate_profile: Dict[str, Any] = Field(default_factory=dict)


def _format_interview_history(history: List[Dict[str, Any]]) -> str:
    """Keep context compact while retaining the current interview's thread."""
    if not history:
        return ""
    lines = ["PREVIOUS INTERVIEW CONTEXT:"]
    for item in history[-5:]:
        question = str(item.get("question", "")).strip()[:500]
        answer = str(item.get("answer", "")).strip()[:900]
        score = item.get("score")
        score_text = f", score {score}/10" if score is not None else ""
        if question and answer:
            lines.append(f"- Q: {question}\n  A: {answer}{score_text}")
    return "\n".join(lines)


def _format_candidate_profile(profile: Dict[str, Any]) -> str:
    """Render a bounded resume-derived profile for each compact interview prompt."""
    if not isinstance(profile, dict):
        return ""
    aliases = (
        ("skills", "Skills"),
        ("technical_skills", "Technical skills"),
        ("programming_languages", "Programming languages"),
        ("frameworks_and_tools", "Technologies and frameworks"),
        ("frameworks", "Frameworks"),
        ("libraries", "Libraries"),
        ("technologies", "Technologies"),
        ("databases", "Databases"),
        ("cloud_devops", "Cloud and DevOps"),
        ("projects", "Projects"),
        ("work_experience", "Experience"),
        ("experience", "Experience"),
        ("education", "Education"),
        ("certifications", "Certifications"),
        ("achievements", "Achievements"),
    )
    lines = []
    seen = set()
    for key, label in aliases:
        value = profile.get(key)
        if not value or label in seen:
            continue
        if isinstance(value, list):
            items = [str(item).strip()[:220] for item in value if str(item).strip()][:6]
        else:
            items = [str(value).strip()[:220]]
        if items:
            seen.add(label)
            lines.append(f"- {label}: {'; '.join(items)}")
    if not lines:
        return ""
    return (
        "\nCANDIDATE RESUME PROFILE (use only these verified details):\n"
        + "\n".join(lines)
        + "\nAsk about this profile only when relevant; never invent missing details.\n"
    )


def _hr_phase(question_number: int) -> str:
    phases = (
        "introduction",
        "background",
        "motivation",
        "resume",
        "strengths",
        "behavioral",
        "career",
        "closing",
    )
    index = max(1, _safe_int(question_number, 1)) - 1
    return phases[min(index, len(phases) - 1)]


def _interview_round_guidance(interview_type: str) -> str:
    round_name = str(interview_type or "Technical").strip().lower()
    if round_name == "hr":
        return """ROUND RULES — HR:
- Ask behavioral, interpersonal, motivation, teamwork, communication, ownership, and situational questions.
- Do not ask DSA, coding, or random technical internship questions in this round.
- Do not repeat generic introductions; move through different HR topics and use relevant resume projects only for behavioral follow-ups.
- Prefer a natural follow-up when the previous answer reveals a meaningful challenge, decision, or collaboration story."""
    if round_name == "coding":
        return """ROUND RULES — CODING:
- Ask only programming, DSA, algorithm, data-structure, debugging, or complexity questions.
- Do not ask HR, motivation, internship, or generic introduction questions.
- Ask the candidate to explain the approach before code when appropriate, then probe brute force, optimization, time/space complexity, and edge cases.
- Progress through approachable entry-level topics such as arrays, strings, hash maps, linked lists, stacks, queues, binary search, trees, and basic graphs."""
    return """ROUND RULES — TECHNICAL:
- Ask only technical questions relevant to the selected role, such as CS fundamentals, systems, databases, APIs, ML, or the candidate's verified technologies.
- Do not switch into HR or coding-only questions unless the technical question genuinely requires that reasoning.
- Build naturally on prior topics without repeating a question."""


def _difficulty_guidance(score: Any, interview_type: str) -> str:
    if str(interview_type or "").strip().lower() != "coding":
        return ""
    numeric_score = _safe_int(score, 0, lo=0, hi=10)
    if numeric_score >= 8:
        return "CODING DIFFICULTY: Increase difficulty by one reasonable step, such as Easy to Medium or Medium to Medium+."
    if numeric_score >= 5:
        return "CODING DIFFICULTY: Keep a similar difficulty or make a small increase; do not jump to a hard problem."
    return "CODING DIFFICULTY: Stay at the current approachable difficulty and clarify fundamentals before increasing complexity."


def _normalise_interview_question(result: Any, question_number: int) -> dict:
    if not isinstance(result, dict):
        raise ValueError("AI interview response was not a JSON object")
    question = str(result.get("question", "")).strip()
    if not question:
        raise ValueError("AI interview response did not contain a question")
    return {
        "question": question,
        "question_number": question_number,
        "difficulty": str(result.get("difficulty", "Medium")).strip() or "Medium",
        "topic": str(result.get("topic", "General")).strip() or "General",
        "phase": str(result.get("phase", "")).strip(),
        "hint": str(result.get("hint", "")).strip(),
    }


def _normalise_interview_feedback(result: Any) -> dict:
    if not isinstance(result, dict):
        raise ValueError("AI feedback was not an object")
    score = _safe_int(result.get("score"), 0, lo=0, hi=10)
    strengths = result.get("strengths", [])
    weaknesses = result.get("weaknesses", [])
    if not isinstance(strengths, list):
        strengths = [str(strengths)] if strengths else []
    if not isinstance(weaknesses, list):
        weaknesses = [str(weaknesses)] if weaknesses else []
    acceptable = result.get("acceptable")
    if not isinstance(acceptable, bool):
        acceptable = score >= 5
    spoken_coaching = str(result.get("spoken_coaching") or result.get("spoken_acknowledgement") or "").strip()
    better_ans = str(result.get("better_answer", "")).strip()
    if not spoken_coaching:
        strength_part = str(strengths[0]).strip() if strengths else "You shared a clear starting point."
        weakness_part = str(weaknesses[0]).strip() if weaknesses else "Adding a concrete example would make it stronger."
        spoken_coaching = (
            f"{strength_part} However, {weakness_part} "
            + (f"You could phrase it like this: {better_ans}" if better_ans else "")
        ).strip()
    return {
        "score": score,
        "verdict": str(result.get("verdict", "Needs Improvement")).strip() or "Needs Improvement",
        "acceptable": acceptable,
        "strengths": [str(item).strip() for item in strengths[:3] if str(item).strip()],
        "weaknesses": [str(item).strip() for item in weaknesses[:3] if str(item).strip()],
        "better_answer": better_ans,
        "actionable_feedback": str(result.get("actionable_feedback", "")).strip(),
        "spoken_coaching": spoken_coaching,
        "spoken_acknowledgement": spoken_coaching,
    }


@app.post("/interview/next")
async def next_interview_question(req: NextInterviewQuestionRequest):
    """Generate exactly one next question after the frontend completes the speech gate."""
    if not req.current_question.strip() or not req.current_answer.strip():
        raise HTTPException(status_code=400, detail="The current question and answer are required.")

    history_text = _format_interview_history(req.history)
    profile_context = _format_candidate_profile(req.candidate_profile)
    round_guidance = _interview_round_guidance(req.interview_type)
    next_question_number = req.question_number + 1
    hr_phase = _hr_phase(next_question_number) if req.interview_type.strip().lower() == "hr" else ""
    feedback = req.current_feedback
    feedback_summary = (
        f"CURRENT ANSWER SCORE: {feedback.get('score', '')}/10\n"
        f"CURRENT FEEDBACK: {', '.join(map(str, feedback.get('weaknesses', [])[:2]))}"
    )
    prompt = f"""You are an expert {req.interview_type} interviewer for a {req.role} position.
Generate exactly ONE next question for question #{next_question_number}.
Use the prior context to make it connected and natural. Do not evaluate the candidate
and do not generate any additional question.

{profile_context}
{history_text}
{round_guidance}
{f"CURRENT HR PHASE (controlled by application logic): {hr_phase}" if hr_phase else ""}
CURRENT QUESTION: "{req.current_question}"
CURRENT ANSWER: "{req.current_answer[:1200]}"
CURRENT DIFFICULTY: "{req.current_difficulty}"
{feedback_summary}
{_difficulty_guidance(feedback.get('score'), req.interview_type)}

Maintain the selected round. Do not repeat a prior question. Decide whether to ask a
focused follow-up or move to the next topic. For HR, keep the conversation behavioral
and interpersonal. For Coding, ask exactly one programming/DSA question and adapt
difficulty gradually from the current performance.

Return ONLY this JSON:
{{
  "question": "One interview question",
  "question_number": {next_question_number},
  "difficulty": "Easy / Medium / Hard",
  "topic": "Topic area",
  "phase": "{hr_phase}",
  "hint": "A subtle hint in one line"
}}
No extra text."""

    try:
        result = call_ai_json(prompt, max_tokens=900)
        return _normalise_interview_question(result, next_question_number)
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to generate next interview question: {type(e).__name__}: {str(e)[:200]}")


# ============================================================
#  RESUME-BASED JOB MATCHING  — /jobs/match
# ============================================================

def _extract_pdf_text(contents: bytes) -> tuple:
    """
    Shared helper: extract text + page count from raw PDF bytes.
    Raises HTTPException on invalid/empty PDF.
    Returns (text: str, page_count: int).
    """
    try:
        pdf_document = pymupdf.open(stream=contents, filetype="pdf")
        extracted_text = ""
        page_count = len(pdf_document)
        for page_num in range(page_count):
            extracted_text += str(pdf_document[page_num].get_text())
        pdf_document.close()
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=400, detail=f"Failed to process PDF: The file may be corrupted or not a valid PDF. ({str(e)[:150]})")

    if not extracted_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Could not extract text from the PDF. It may be a scanned image. Please upload a text-based PDF."
        )
    return extracted_text.strip(), page_count


def build_job_match_prompt(resume_text: str, target_role: str = "") -> str:
    """
    Evidence-based prompt that extracts a structured candidate profile AND
    suggests suitable job roles — all in a single Groq call.

    Comprehensive rules ensure:
    - Profile is built from ALL resume sections (summary, experience, projects,
      skills, education, certifications).
    - Technology equivalence is recognised (e.g. LangChain + Gemma 3 + GenAI
      internship = LLM/GenAI experience) without false equating unrelated tools.
    - missing_skills is precise: a broader skill is NOT marked missing when
      narrower explicit evidence covers it.
    - Scoring is transparent and balanced.
    - Evidence is mandatory for every claim.
    """
    role_hint = f"\nThe candidate has expressed interest in: {target_role}." if target_role.strip() else ""

    return f"""You are a precise, evidence-based career analysis AI for job-seekers.
Analyse the resume below. Return ONE JSON object with exactly two keys:
"candidate_profile" and "recommended_roles".{role_hint}

RESUME:
\"\"\"
{resume_text}
\"\"\"

══════════════════════════════════════════════════════════════
PART 1 — COMPREHENSIVE CANDIDATE PROFILE EXTRACTION
══════════════════════════════════════════════════════════════

Before matching, build the candidate profile by scanning ALL of these resume
sections thoroughly:
  • Summary / Objective
  • Work Experience / Internships (role, company, responsibilities, technologies used)
  • Education (degree, branch, institution, year, GPA)
  • Projects (name, description, technologies, outcomes)
  • Skills / Technical Skills / Programming Languages
  • Frameworks, Libraries, Tools
  • Certifications
  • Achievements / Awards / Competitive Programming

STRICT EXTRACTION RULES (violations are not acceptable):
1. ONLY include information that is EXPLICITLY written in the resume. Do not infer or assume.
2. If a skill, tool, technology, or experience is NOT clearly stated, do NOT include it anywhere.
3. Do not invent project details, responsibilities, or outcomes not stated in the resume.
4. If a field has no evidence in the resume, use an empty array [].
5. Certifications must only include items the resume explicitly labels as a certificate or course.
6. programming_languages must include ALL programming languages explicitly named in the resume.
7. frameworks_and_tools must include ALL frameworks, libraries, and tools explicitly named.
8. experience must capture EACH internship/job with role title, company, and key technologies.
9. projects must capture EACH project with name, key technologies, and a 1-line description.

══════════════════════════════════════════════════════════════
PART 2 — JOB MATCHING RULES
══════════════════════════════════════════════════════════════

For EACH recommended role, apply ALL of the following rules:

──────────────────────────────────────────────────────────────
RULE A — TECHNOLOGY-TO-CAPABILITY EQUIVALENCE (precision rule)
──────────────────────────────────────────────────────────────
When determining if the candidate has a capability, accept these equivalences
ONLY when the resume genuinely demonstrates them through projects, internships,
or work experience (NOT just skills/tool listings):

  LangChain + any named LLM (Gemma, GPT, LLaMA, Claude, Mistral, etc.)
    in a project/internship/work experience
    = GenAI / LLM-related experience
    = "Large Language Models" or "LLM" is a MATCHED capability, NOT missing
    = "LLM experience" or "LLMs experience" is MATCHED, NOT missing

  GenAI internship or "Generative AI" or "(GenAI)" role
    = GenAI / LLM-related experience
    = "Large Language Models" or "LLM" is a MATCHED capability, NOT missing

  Multilingual PDF summarization using LangChain and Gemma 3
    = GenAI / LLM experience (project demonstrates LLM usage)

  Flask or Django or FastAPI project described
    = Python backend / web framework experience
    = "Python backend" or "web framework" is a MATCHED capability

  RESTful endpoints or REST API described
    = API development experience

  TensorFlow or PyTorch project described
    = deep learning / ML framework experience

  Scikit-learn, K-Means, clustering, model training described
    = machine learning experience

  React/TypeScript/Angular/Vue used in a project
    = frontend development experience

  SQLite/MySQL/MongoDB/PostgreSQL queries or usage described
    = database experience

  Docker/Kubernetes mentioned in projects or tools
    = containerization / DevOps experience

CRITICAL — These are MATCHED when supported by evidence:
  If the resume mentions "LangChain" AND "Gemma 3" in a project or internship,
  then "Large Language Models (LLMs) experience" is MATCHED — do NOT list it as missing.
  If the resume has a "(GenAI)" internship using these tools, LLM experience is MATCHED.

IMPORTANT — DO NOT falsely equate:
  ✗ Flask does NOT mean FastAPI or Django.
  ✗ React does NOT mean Angular or Vue.
  ✗ Python does NOT mean Django.
  ✗ LangChain alone (without a named LLM or GenAI context) does NOT prove LLM experience.
  ✗ Pandas listed in skills does NOT prove Data Analysis (only tool mention, not capability).

──────────────────────────────────────────────────────────────
RULE B — MISSING-SKILL PRECISION (critical rule)
──────────────────────────────────────────────────────────────
Before adding ANY skill to missing_skills, you MUST verify ALL of these:

  1. Is this skill genuinely required for this specific role? (Not just commonly associated.)
  2. Did I scan ALL resume sections: summary, experience, projects, skills,
     education, certifications, tools?
  3. Is there ZERO explicit evidence for this capability across the entire resume?
  4. Is there NO technology equivalence that covers it (Rule A)?
     e.g., if the resume has LangChain + Gemma 3 + GenAI internship, then
     "Large Language Models (LLMs) experience" is NOT missing.
  5. Is this a technical/domain CAPABILITY — not seniority, years, or soft skills?

COMPLETELY FORBIDDEN in missing_skills (never include regardless of role):
  ✗ "senior-level experience" or "years of experience" (any form)
  ✗ "professional experience" or "seniority"
  ✗ "leadership experience" or "management experience"
  ✗ Communication skills, teamwork, or generic soft skills
  ✗ Any broader skill where narrower explicit evidence covers it
     (e.g., do NOT list "LLM experience" as missing when the resume
      contains LangChain + Gemma 3 + GenAI internship)
  ✗ "Large Language Models experience" or "LLMs experience" when the resume
    has LangChain + named LLM + GenAI context (Rule A covers this)

──────────────────────────────────────────────────────────────
RULE C — KEY_SKILLS_MATCHED EVIDENCE MANDATE
──────────────────────────────────────────────────────────────
For EVERY item in key_skills_matched, the evidence array MUST contain a direct
resume reference that genuinely supports that capability.

Do NOT mark a skill as matched merely because:
  ✗ The technology appears in a skills list (tool mention ≠ capability)
  ✗ The skill is commonly associated with another demonstrated skill

What DOES constitute valid evidence:
  ✓ Python in programming_languages → supports "Python" as matched
  ✓ "Developed a Flask-based backend" in a project → supports "Python backend"
  ✓ "LangChain and Gemma 3" in GenAI internship → supports "LLM/GenAI experience"
  ✓ "RESTful endpoints" in experience → supports "API development"
  ✓ "React/TypeScript frontend" in project → supports "frontend development"

──────────────────────────────────────────────────────────────
RULE D — BALANCED MATCH SCORE (transparent scoring)
──────────────────────────────────────────────────────────────
Calculate match_score using this balanced algorithm:

STEP 1 — Technical Skill Match (0-40 points):
  Count how many key technical requirements for this role the resume explicitly
  demonstrates (using Rule A equivalences). Award proportionally.
  Do NOT give 40/40 for just 2-3 technology name matches. Require substantive
  alignment of capabilities with role responsibilities.

STEP 2 — Experience & Project Quality (0-30 points):
  0-10: No relevant experience or projects
  11-20: 1-2 relevant projects or a relevant internship
  21-30: Strong relevant projects + internship with matching technologies

STEP 3 — Education & Certifications (0-15 points):
  Relevant degree (CS/IT/related): up to 10
  Relevant certifications: up to 5

STEP 4 — Role Alignment (0-15 points):
  How well the candidate's demonstrated capabilities align with the core
  responsibilities of this specific role (not just title match).
  If the role is senior/lead and the candidate is entry-level, cap this at 5.
  If the role is entry-level and the candidate is entry-level, allow full 15.

FINAL SCORE = Sum of all 4 steps (0-100)

Do NOT give 90+ simply because 1-2 skills match.
Do NOT give 70-80 when only 2-3 technologies match but core responsibilities don't align.
Do NOT heavily penalize lack of professional experience for entry-level roles
when the candidate has relevant internship/project experience.

──────────────────────────────────────────────────────────────
RULE E — EVIDENCE QUALITY
──────────────────────────────────────────────────────────────
Each evidence entry must be a concise paraphrase referencing ACTUAL resume content.
Prefer mentioning:
  • Internship (e.g., "GenAI internship at Broadrange AI using LangChain and Gemma 3")
  • Project (e.g., "Route Optimization using Python, Scikit-learn, K-Means++")
  • Technology (e.g., "React/TypeScript frontend with backend APIs")
  • Responsibility (e.g., "Designed secure RESTful endpoints")

Do NOT invent evidence. If you cannot find clear evidence, lower match_score instead.

──────────────────────────────────────────────────────────────
RULE F — ENTRY-LEVEL FAIRNESS
──────────────────────────────────────────────────────────────
For entry-level/junior roles:
  • Do NOT heavily penalize lack of multi-year professional experience.
  • Relevant internship experience counts toward capability evidence.
  • Relevant academic projects count toward skill evidence.
  • Score should reflect demonstrated CAPABILITIES, not years of work history.

──────────────────────────────────────────────────────────────
RULE G — ROLE RECOMMENDATION GUIDELINES
──────────────────────────────────────────────────────────────
  • Recommend 4-6 realistic entry-level/junior roles supported by resume evidence.
  • Do NOT suggest senior or specialist roles unsupported by the resume.
  • career_level must be exactly one of: "Entry Level", "Junior", or "Mid Level".
  • Include roles that leverage the candidate's STRONGEST demonstrated capabilities.
  • NEVER recommend roles with "Senior", "Lead", "Principal", "Staff", or "Architect"
    in the title for a fresher/entry-level candidate.

══════════════════════════════════════════════════════════════
Return ONLY this JSON (no markdown, no extra text):
══════════════════════════════════════════════════════════════
{{
  "candidate_profile": {{
    "name": "<full name as written in resume, or 'Not specified'>",
    "education": ["<degree, branch, institution, year — copy exactly from resume, one entry per line>"],
    "skills": ["<only soft/general skills explicitly stated in resume>"],
    "programming_languages": ["<only languages explicitly listed in resume>"],
    "frameworks_and_tools": ["<only frameworks, libraries, and tools explicitly named in resume>"],
    "experience": ["<internship or job: exact role title @ company name, duration — one entry per position, empty array if none>"],
    "projects": ["<project name — 1-line description using only details stated in resume>"],
    "certifications": ["<certification name — issuer, only if explicitly mentioned in resume>"],
    "target_roles": ["<3-5 broad job role titles genuinely supported by resume evidence>"]
  }},
  "recommended_roles": [
    {{
      "role_title": "<specific entry-level job title>",
      "match_score": <integer 0-100, calculated using the 4-step balanced algorithm>,
      "match_reason": "<1-2 sentences explaining the match using only resume facts>",
      "key_skills_matched": ["<skills present in BOTH the resume AND this role's requirements, each backed by evidence>"],
      "missing_skills": ["<2-4 genuinely missing technical skills required for this role and ABSENT from the resume — see Rule B>"],
      "evidence": ["<1-3 direct resume references supporting the matched skills — see Rule E>"],
      "career_level": "<Entry Level | Junior | Mid Level>",
      "job_categories": ["<1-2 industry tags, e.g. 'Data Science', 'Web Development'>"]
    }}
  ]
}}"""


@app.post("/jobs/match")
async def match_jobs(
    file: UploadFile = File(...),
    target_role: str = Form("")
):
    """
    Accepts a resume PDF and an optional target role preference.
    Extracts text, profiles the candidate via Groq AI, and returns
    a structured candidate profile + recommended job roles.
    Does NOT fetch real job listings — roles are AI-suggested based on resume.
    """

    # 1. Validate file type
    if file.content_type != "application/pdf":
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are accepted. Please upload a .pdf file."
        )

    # 2. Read and validate file size
    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    # 3. Extract text (reuses shared helper — no duplication)
    resume_text, page_count = _extract_pdf_text(contents)

    # 4. Build prompt and call Groq (single call for profile + roles)
    try:
        prompt = build_job_match_prompt(resume_text, target_role)
        result = call_ai_json(prompt, max_tokens=1100)
        if not isinstance(result, dict):
            raise ValueError("AI response was not a JSON object")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Job matching failed: {type(e).__name__}: {str(e)[:200]}")

    # 5. Return structured response
    return {
        "filename": file.filename,
        "pages": page_count,
        "target_role_preference": target_role or None,
        "candidate_profile": result.get("candidate_profile", {}) if isinstance(result.get("candidate_profile", {}), dict) else {},
        "recommended_roles": _safe_str_list(result.get("recommended_roles", [])),
    }


# ============================================================
#  ADZUNA JOB SEARCH  — GET /jobs/search
#
#  ATTRIBUTION NOTICE (for frontend implementation):
#  Adzuna requires attribution when displaying job listings.
#  The frontend MUST display: "Powered by Adzuna" with a link
#  to https://www.adzuna.in/ wherever these results are shown.
# ============================================================

# Adzuna base URL — country code 'in' targets the Indian job market
_ADZUNA_BASE = "https://api.adzuna.com/v1/api/jobs/in/search"
_ADZUNA_RESULTS_PER_PAGE = 10  # Keep small to conserve free-tier quota


@app.get("/jobs/search")
def search_jobs(
    query: str,
    location: str = "India",
    page: int = 1,
):
    """
    Search real job listings via the Adzuna Jobs API.
    Credentials are read from environment variables and are never
    included in the API response.

    Query params:
      - query    (required): job title / keywords, e.g. 'Python Developer'
      - location (optional): city or region, default 'India'
      - page     (optional): result page number, default 1

    Returns up to 10 jobs per request to conserve Adzuna quota.
    """

    # 1. Load credentials from environment — never hardcode or log these
    app_id = os.getenv("ADZUNA_APP_ID")
    app_key = os.getenv("ADZUNA_APP_KEY")

    if not app_id or not app_key:
        raise HTTPException(
            status_code=503,
            detail="Job search is unavailable. ADZUNA_APP_ID and ADZUNA_APP_KEY "
                   "must be set in backend/.env."
        )

    # 2. Validate page number
    if page < 1:
        raise HTTPException(status_code=400, detail="'page' must be 1 or greater.")

    # 3. Build Adzuna API URL using urllib (stdlib — no new dependency needed)
    params = urllib.parse.urlencode({
        "app_id": app_id,
        "app_key": app_key,
        "what": query.strip(),
        "where": location.strip(),
        "results_per_page": _ADZUNA_RESULTS_PER_PAGE,
        "content-type": "application/json",
    })
    url = f"{_ADZUNA_BASE}/{page}?{params}"

    # 4. Call Adzuna — handle network and API errors gracefully
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as response:
            raw = json.loads(response.read().decode("utf-8"))

    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")
        raise HTTPException(
            status_code=502,
            detail=f"Adzuna API error {e.code}: {error_body[:200]}"
        )
    except urllib.error.URLError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Could not reach Adzuna API: {str(e.reason)}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Job search failed: {str(e)}"
        )

    # 5. Normalise each job — only expose useful fields, no credentials
    jobs = []
    for job in raw.get("results", []):
        jobs.append({
            "id": job.get("id", ""),
            "title": job.get("title", ""),
            "company": job.get("company", {}).get("display_name", "Not specified"),
            "location": job.get("location", {}).get("display_name", location),
            "description": job.get("description", ""),
            "salary_min": job.get("salary_min"),   # may be None
            "salary_max": job.get("salary_max"),   # may be None
            "created": job.get("created", ""),
            "redirect_url": job.get("redirect_url", ""),
        })

    # 6. Return structured response — credentials are NOT included
    return {
        "query": query,
        "location": location,
        "count": len(jobs),
        "jobs": jobs,
    }


# ============================================================
#  REAL-JOB AI MATCHING  — POST /jobs/match-real
#
#  Accepts: resume PDF  +  jobs JSON array (from /jobs/search)
#  Returns: up to 5 ranked jobs with resume-to-job compatibility
#  Uses ONE Groq call. No Adzuna calls. No fake data.
# ============================================================

MAX_MATCH_JOBS = 5          # return at most 5 ranked results
MAX_DESC_CHARS  = 400       # truncate job description in prompt to save tokens


def _strip_markdown_url(url: str) -> str:
    """
    Safety net: if the AI (or any layer) accidentally wraps a URL in Markdown
    link syntax like [text](https://...) or <https://...>, strip it and return
    the bare URL.  The primary defence is never giving the AI the redirect_url
    at all; this function is a belt-and-braces fallback.
    """
    import re
    url = url.strip()
    # Match [any text](url) — capture the url part
    md_match = re.match(r'^\[.*?\]\((.+?)\)$', url)
    if md_match:
        return md_match.group(1).strip()
    # Match <url> (angle-bracket form)
    ab_match = re.match(r'^<(.+?)>$', url)
    if ab_match:
        return ab_match.group(1).strip()
    return url


def _build_real_match_prompt(resume_text: str, jobs: list) -> str:
    """
    Build a concise single-call Groq prompt that:
      1. Derives a candidate profile strictly from the resume text.
      2. Compares the candidate against every provided job.
      3. Returns a JSON object with 'matched_jobs' list, sorted by match_score desc.

    The prompt is intentionally compact to minimise free-tier token usage.
    redirect_url is intentionally excluded from the prompt — the backend
    always restores it from the original client-supplied data.
    """
    # Summarise each job compactly for the prompt.
    # redirect_url is intentionally NOT included — the AI must never see or
    # touch it so it cannot corrupt the value.
    jobs_block = ""
    for idx, job in enumerate(jobs, start=1):
        desc = (job.get("description") or "").strip()
        desc_snippet = desc[:MAX_DESC_CHARS] + ("..." if len(desc) > MAX_DESC_CHARS else "")
        jobs_block += (
            f"JOB {idx}:\n"
            f"  job_id: {job.get('id', '')}\n"
            f"  title: {job.get('title', '')}\n"
            f"  company: {job.get('company', '')}\n"
            f"  location: {job.get('location', '')}\n"
            f"  description: {desc_snippet}\n\n"
        )

    return f"""You are a strict AI job-matching engine. You will be given a resume and a list of real job postings.

TASK:
1. Extract a concise candidate profile from the resume (skills, experience, education, tools).
2. Compare the candidate against EACH job listing.
3. Return a JSON object with a single key "matched_jobs" containing a list of results sorted by match_score descending.

RESUME:
\"\"\"
{resume_text}
\"\"\"

REAL JOB LISTINGS:
{jobs_block}

STRICT RULES (violations are unacceptable):
- Base EVERY score and field ONLY on information explicitly present in the resume and the job description above.
- Do NOT invent skills, experience, tools, education, or job requirements.
- Do NOT give a high match_score just because the job title sounds similar.
- Compare actual: skills, technologies, experience requirements, education, and role responsibilities.
- If a job requires experience the resume does NOT demonstrate, reduce match_score accordingly.
- matched_skills: only skills present in BOTH the resume AND the job requirements.
- missing_skills: skills the job requires that are ABSENT from the resume.
- evidence: 1-3 short direct paraphrases from the resume that support the match.

TECHNOLOGY-TO-CAPABILITY EQUIVALENCES (accept when resume demonstrates them):
  LangChain + any named LLM (Gemma, GPT, LLaMA, Claude, Mistral) = GenAI/LLM experience
  GenAI internship or "(GenAI)" role = GenAI/LLM experience
  Flask/Django/FastAPI project = Python backend / web framework
  TensorFlow/PyTorch project = deep learning / ML framework
  Scikit-learn, K-Means, model training = machine learning
  React/TypeScript/Angular/Vue project = frontend development
  SQLite/MySQL/MongoDB/PostgreSQL usage = database experience
  Docker/Kubernetes = containerization / DevOps

CRITICAL: If the resume has LangChain + named LLM + GenAI context, then
"Large Language Models experience" or "LLM experience" is MATCHED, NOT missing.

DO NOT falsely equate: Flask=FastAPI, React=Angular, Python=Django, LangChain alone=LLM, Pandas=Data Analysis.

SENIORITY vs TECHNICAL SKILLS (CRITICAL separation):
- Technical skills and seniority are COMPLETELY DIFFERENT. NEVER mix them.
- missing_skills MUST ONLY contain missing technical/domain CAPABILITIES.
- Experience/seniority gaps belong EXCLUSIVELY in experience_match and match_summary.
- NEVER put in missing_skills: "years of experience", "senior-level", "professional experience",
  "leadership experience", "management experience", or any seniority phrasing.

- experience_match rules (use EXACTLY one of these values):
    "Strong"  = skills matched AND experience level fits the job requirements.
    "Partial" = skills match well BUT candidate lacks required experience/seniority. USE THIS for a junior/fresher candidate with strong technical skills applying to a mid/senior role or role requiring 3+ years.
    "Weak"    = significant TECHNICAL mismatch (not merely a seniority gap).
    "Not specified" = the job description does not provide enough information to determine whether the experience requirement is met.
- A fresher/junior candidate must NOT receive "Strong" for a role requiring 3+ years or carrying a senior/lead/principal title. Use "Partial" instead and explain in match_summary.
- Do NOT assign "Strong" simply because the job title matches or the description is vague.
- match_summary: 1-2 concise sentences distinguishing technical alignment from experience/seniority alignment.
  BAD: "Candidate lacks full-stack development." (wrong when resume shows React+Flask project)
  GOOD: "Candidate demonstrates Python, Flask, and full-stack capabilities, but has less professional experience than the senior-level requirement."
- Do NOT write "Meets all the job requirements" unless EVERY important requirement is explicitly supported.
- Do NOT include redirect_url in your response. The field will be populated by the server.

SCORING RULES (follow strictly):
  90-100: 4+ matched skills with evidence AND experience requirements met.
  75-89:  3+ matched skills with evidence; minor gaps or slight seniority shortfall.
  55-74:  2 matched skills OR moderate technical gaps OR significant seniority gap.
  35-54:  1 matched skill only OR major technical gaps.
  <35:    No meaningful skill overlap.
A single overlapping skill must NOT produce a score above 54 regardless of title relevance.
If the candidate is a fresher and the job requires 3+ years or has a senior title, cap the score at 74 even with strong technical alignment.

Return ONLY this JSON (no markdown, no extra text):
{{
  "matched_jobs": [
    {{
      "job_id": "<exact job_id from listing>",
      "title": "<exact title from listing>",
      "company": "<exact company from listing>",
      "location": "<exact location from listing>",
      "match_score": <integer 0-100>,
      "matched_skills": ["<skill in both resume and job>"],
      "missing_skills": ["<skill required by job but absent from resume>"],
      "experience_match": "<Strong | Partial | Weak | Not specified>",
      "evidence": ["<direct resume reference supporting this match>"],
      "match_summary": "<1-2 sentence summary>"
    }}
  ]
}}"""


@app.post("/jobs/match-real")
async def match_real_jobs(
    file: UploadFile = File(...),
    jobs: str = Form(...),
):
    """
    Match a resume PDF against a list of REAL Adzuna jobs (provided by the client
    from a prior call to GET /jobs/search).

    multipart/form-data fields:
      - file : resume PDF (required)
      - jobs : JSON string — the 'jobs' array from /jobs/search (required)

    Returns up to 5 jobs ranked by AI-assessed resume compatibility.
    Makes exactly ONE Groq API call. Does NOT call Adzuna.
    """

    # ── 1. Validate PDF ────────────────────────────────────────────────────────
    if file.content_type != "application/pdf":
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are accepted. Please upload a .pdf file.",
        )

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    # ── 2. Validate and parse jobs JSON ────────────────────────────────────────
    try:
        jobs_list = json.loads(jobs)
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(
            status_code=400,
            detail="'jobs' field must be a valid JSON array string.",
        )

    if not isinstance(jobs_list, list):
        raise HTTPException(
            status_code=400,
            detail="'jobs' must be a JSON array (list) of job objects.",
        )

    # Filter to only well-formed job objects (must have at least an id or title)
    valid_jobs = [
        j for j in jobs_list
        if isinstance(j, dict) and (j.get("id") or j.get("title"))
    ]

    # Graceful handling: empty list → return empty result immediately
    if not valid_jobs:
        return {
            "filename": file.filename,
            "matched_jobs": [],
        }

    # Cap to MAX_MATCH_JOBS before building the prompt to save tokens
    jobs_to_match = valid_jobs[:MAX_MATCH_JOBS]

    # ── 3. Extract resume text (reuses shared helper) ──────────────────────────
    resume_text, _page_count = _extract_pdf_text(contents)
    profile = _build_deterministic_candidate_profile(
        resume_text, experience_level=_detect_experience_level(resume_text)
    )

    # ── 4. Single bounded Groq call, with deterministic fail-safe ─────────────
    ai_mode = "groq"
    try:
        prompt = _build_real_match_prompt(resume_text, jobs_to_match)
        ai_result = call_ai_json(prompt, max_tokens=1200)
        if not isinstance(ai_result, dict):
            raise ValueError("AI response was not a JSON object")
    except HTTPException as exc:
        ai_mode = "deterministic_fallback"
        print(f"[WARN] Real-job matching fell back after HTTP {exc.status_code}: {exc.detail}")
        ai_result = {
            "matched_jobs": _deterministic_match_jobs(
                resume_text, jobs_to_match, profile
            ),
        }
    except Exception as e:
        traceback.print_exc()
        ai_mode = "deterministic_fallback"
        ai_result = {
            "matched_jobs": _deterministic_match_jobs(
                resume_text, jobs_to_match, profile
            ),
        }

    # ── 5. Extract, sanitise, and sort matched jobs ────────────────────────────
    raw_matched = ai_result.get("matched_jobs", [])
    if not isinstance(raw_matched, list):
        raw_matched = []

    # Build a lookup so we can restore exact redirect_url from the original data
    # (guard against the AI accidentally altering it)
    original_url_map: dict = {
        str(j.get("id", "")): j.get("redirect_url", "")
        for j in jobs_to_match
    }

    sanitised: list = []
    for item in raw_matched:
        if not isinstance(item, dict):
            continue

        job_id = str(item.get("job_id", ""))

        # Always restore the original redirect_url — never use the AI's version.
        # Then run _strip_markdown_url() as a belt-and-braces guard in case
        # anything downstream accidentally introduced Markdown link syntax.
        redirect_url = _strip_markdown_url(
            original_url_map.get(job_id, item.get("redirect_url", ""))
        )

        sanitised.append({
            "job_id":          job_id,
            "title":           str(item.get("title", "")),
            "company":         str(item.get("company", "")),
            "location":        str(item.get("location", "")),
            "match_score":     _safe_int(item.get("match_score"), 0, lo=0, hi=100),
            "matched_skills":  _safe_str_list(item.get("matched_skills")),
            "missing_skills":  _safe_str_list(item.get("missing_skills")),
            "experience_match": str(item.get("experience_match", "Weak")),
            "evidence":        _safe_str_list(item.get("evidence")),
            "match_summary":   str(item.get("match_summary", "")),
            "redirect_url":    redirect_url,
        })

    # Sort descending by match_score; return at most MAX_MATCH_JOBS entries
    sanitised.sort(key=lambda x: x["match_score"], reverse=True)
    sanitised = sanitised[:MAX_MATCH_JOBS]

    # ── 6. Return final response ───────────────────────────────────────────────
    return {
        "filename":     file.filename,
        "matched_jobs": sanitised,
        "_debug": {"ai_mode": ai_mode},
    }


# ============================================================
#  AUTOMATIC RESUME → ADZUNA → AI MATCHING  — POST /jobs/recommend
#
#  Full pipeline in ONE request:
#    1. Extract resume text
#    2. Deterministic Python → derive search queries (NO Groq call)
#    3. max 2-3 Adzuna searches (internal helper, no HTTP self-call)
#    4. Deduplicate + basic filter → select max 5 jobs
#    5. ONE Groq call → candidate_profile + ranked matched_jobs
#
#  Total Groq calls per request : 1
#  Total Adzuna calls per request: 2 (target_role given) / 3 (inferred)
#  No new dependencies. No HTTP self-calls.
# ============================================================

# Keyword terms that strongly suggest a senior/specialist role not suitable
# for freshers. Used for both soft and hard filtering depending on context.
_SENIOR_KEYWORDS = {
    "senior", "sr.", "sr ", "lead", "principal", "staff", "head of",
    "director", "vp", "vice president", "manager", "architect",
    "10+ years", "8+ years", "7+ years", "6+ years", "5+ years",
}

# Keywords that indicate a mid/senior role in job TITLE only (no description needed)
_SENIOR_TITLE_KEYWORDS = {
    "senior", "sr.", "sr ", "lead", "principal", "staff",
    "director", "vp", "vice president", "manager", "architect",
    "head of", "chief", "cto", "ceo", "coo",
}


def _detect_experience_level(resume_text: str) -> str:
    """
    Deterministic detection of candidate experience level from resume text.
    Returns one of: 'fresher', 'junior', 'mid', 'senior'.

    Detection heuristics (in priority order):
    1. If resume explicitly says 'fresher', 'freshers', 'entry level' → 'fresher'
    2. If work experience section has only internships or no work history → 'fresher'
    3. If resume mentions < 2 years total professional experience → 'junior'
    4. If resume mentions 2-5 years experience → 'mid'
    5. If resume mentions 5+ years or has senior/lead titles → 'senior'
    6. Default for student resumes (BTech/BSc/BE with graduation year >= 2024) → 'fresher'
    """
    text_lower = resume_text.lower()

    # Check explicit fresher/entry-level indicators
    fresher_indicators = [
        "fresher", "freshers", "entry level", "entry-level",
        "looking for internship", "seeking internship",
        "no experience", "0 years",
    ]
    if any(ind in text_lower for ind in fresher_indicators):
        return "fresher"

    # Check for recent/future graduation year (student or very recent grad)
    import re as _re
    current_year = datetime.datetime.now().year
    grad_years = _re.findall(r'\b(20\d{2})\b', resume_text)
    recent_grad_years = [int(y) for y in grad_years if current_year - 1 <= int(y) <= current_year + 1]

    # Check for internship-only experience (no full-time roles)
    has_internship = any(kw in text_lower for kw in ["intern", "internship", "trainee"])
    has_fulltime = any(kw in text_lower for kw in ["full-time", "fulltime", "employed at", "working at",
                                                      "associate ", "engineer at", "developer at"])

    # Check for years of experience
    years_patterns = _re.findall(r'(\d+)\+?\s*years?\s+(?:of\s+)?experience', text_lower)
    max_years = max(int(y) for y in years_patterns) if years_patterns else 0

    # Decision logic
    if max_years >= 5:
        return "senior"
    if max_years >= 2:
        return "mid"
    if max_years >= 1:
        return "junior"

    # No explicit years — use heuristics
    if has_fulltime and not has_internship:
        return "mid"  # Has full-time work but no years mentioned
    if has_internship and not has_fulltime:
        return "fresher"  # Only internships = fresher
    if recent_grad_years:
        return "fresher"  # Recent/upcoming graduation = fresher

    # Check for student indicators
    student_indicators = ["b.tech", "btech", "b.e", "be ", "b.sc", "bsc",
                         "m.tech", "mtech", "m.e", "me ", "m.sc", "msc",
                         "student", "pursuing", "final year", "3rd year", "4th year"]
    if any(ind in text_lower for ind in student_indicators):
        return "fresher"

    # Check for senior-level title claims in the resume
    if any(kw in text_lower for kw in ["senior developer", "senior engineer", "lead developer",
                                        "tech lead", "principal engineer"]):
        return "senior"

    # Default: if we can't determine, assume junior (safer than assuming senior)
    return "junior"


def _search_adzuna_jobs(query: str, location: str, page: int = 1) -> list:
    """
    Internal Adzuna search helper shared by /jobs/search and /jobs/recommend.
    Reuses the same urllib logic, constants, and normalisation already in place.
    Returns a list of normalised job dicts (same shape as /jobs/search).
    Raises HTTPException on credential/network errors.
    Credentials are never included in the returned data.
    """
    app_id  = os.getenv("ADZUNA_APP_ID")
    app_key = os.getenv("ADZUNA_APP_KEY")

    if not app_id or not app_key:
        raise HTTPException(
            status_code=503,
            detail="Job search is unavailable. ADZUNA_APP_ID and ADZUNA_APP_KEY "
                   "must be set in backend/.env.",
        )

    params = urllib.parse.urlencode({
        "app_id":           app_id,
        "app_key":          app_key,
        "what":             query.strip(),
        "where":            location.strip(),
        "results_per_page": _ADZUNA_RESULTS_PER_PAGE,
        "content-type":     "application/json",
    })
    url = f"{_ADZUNA_BASE}/{page}?{params}"

    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise HTTPException(
            status_code=502,
            detail=f"Adzuna API error {e.code}: {body[:200]}",
        )
    except urllib.error.URLError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Could not reach Adzuna API: {str(e.reason)}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Adzuna search failed: {str(e)}",
        )

    jobs = []
    for job in raw.get("results", []):
        employment_parts = [
            str(job.get(k, "")).replace("_", " ").strip()
            for k in ("contract_time", "contract_type")
            if job.get(k)
        ]
        jobs.append({
            "id":              job.get("id", ""),
            "title":           job.get("title", ""),
            "company":         job.get("company", {}).get("display_name", "Not specified"),
            "location":        job.get("location", {}).get("display_name", location),
            "description":     job.get("description", ""),
            "employment_type": ", ".join(dict.fromkeys(p.title() for p in employment_parts if p)),
            "salary_min":      job.get("salary_min"),
            "salary_max":      job.get("salary_max"),
            "created":         job.get("created", ""),
            "redirect_url":    job.get("redirect_url", ""),
        })
    return jobs


def _filter_and_select_jobs(raw_jobs: list, max_jobs: int = MAX_MATCH_JOBS,
                             experience_level: str = "") -> list:
    """
    Deduplicate by Adzuna job ID, apply senior-role filtering, prefer recent
    jobs, and return at most max_jobs entries.

    Filtering strategy depends on experience_level:
    - 'fresher': AGGRESSIVE — remove any job whose title contains senior/lead/
      principal keywords. Also penalise jobs whose description requires 3+ years.
    - 'junior': MODERATE — remove jobs whose title has senior keywords AND
      description mentions 3+ years experience.
    - 'mid'/'senior'/other: CONSERVATIVE — only remove if BOTH title has senior
      keyword AND description mentions 5+ years (original soft filter).
    """
    is_fresher = experience_level == "fresher"
    is_junior  = experience_level == "junior"

    seen_ids: set = set()
    unique: list  = []

    for job in raw_jobs:
        job_id = str(job.get("id", ""))
        if not job_id or job_id in seen_ids:
            continue
        seen_ids.add(job_id)
        unique.append(job)

    def _title_is_senior(job: dict) -> bool:
        """Check if the job TITLE contains senior-level keywords."""
        title = (job.get("title") or "").lower()
        return any(kw in title for kw in _SENIOR_TITLE_KEYWORDS)

    def _desc_requires_experience(job: dict, min_years: int = 5) -> bool:
        """Check if the description requires N+ years of experience."""
        desc = (job.get("description") or "").lower()
        import re as _re
        # Match patterns like '3+ years', '5+ years', '3 years experience'
        years_matches = _re.findall(r'(\d+)\+?\s*years?', desc)
        for y in years_matches:
            if int(y) >= min_years:
                return True
        # Also check word-based year requirements
        word_years = {
            "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        }
        for word, num in word_years.items():
            if num >= min_years and f"{word} years" in desc:
                return True
        return False

    if is_fresher:
        # AGGRESSIVE: remove any job with senior title OR description requiring 3+ years
        filtered = [
            j for j in unique
            if not _title_is_senior(j) and not _desc_requires_experience(j, min_years=3)
        ]
    elif is_junior:
        # MODERATE: remove jobs with senior title AND (description requiring 3+ years OR title is very senior)
        very_senior_titles = {"principal", "director", "vp", "vice president", "architect", "staff", "head of"}
        def _is_very_senior_title(job):
            title = (job.get("title") or "").lower()
            return any(kw in title for kw in very_senior_titles)
        filtered = [
            j for j in unique
            if not _is_very_senior_title(j)
            and not (_title_is_senior(j) and _desc_requires_experience(j, min_years=3))
        ]
    else:
        # CONSERVATIVE: original soft filter — both title senior AND desc 5+ years
        filtered = [
            j for j in unique
            if not (_title_is_senior(j) and _desc_requires_experience(j, min_years=5))
        ]

    # If filtering removed everything, fall back to the full deduplicated list
    if not filtered:
        filtered = unique

    # Prefer recent jobs — sort by 'created' descending (ISO 8601 string sort is correct)
    filtered.sort(key=lambda j: j.get("created", ""), reverse=True)

    return filtered[:max_jobs]


# ── Deterministic role/query extraction — no Groq call needed ────────────────
# Maps technology/skill keywords found in raw resume text to generic job role
# search queries that work well with Adzuna's keyword search.
# Ordered by specificity: more specific patterns are checked first.
_ROLE_PATTERNS: list[tuple[list[str], str]] = [
    # Mobile
    (["flutter", "dart"],                             "Flutter Developer"),
    (["kotlin", "android studio"],                    "Android Developer"),
    (["swift", "xcode"],                              "iOS Developer"),
    (["react native"],                                "React Native Developer"),
    # Data / ML / AI
    (["tensorflow", "pytorch", "keras"],              "Machine Learning Engineer"),
    (["nlp", "natural language processing"],          "NLP Engineer"),
    (["computer vision", "opencv"],                   "Computer Vision Engineer"),
    (["scikit-learn", "sklearn", "pandas", "numpy"],  "Data Science"),
    (["power bi", "tableau", "data visuali"],         "Data Analyst"),
    # Web frontend
    (["react.js", "reactjs", "react js"],             "React Developer"),
    (["vue.js", "vuejs", "nuxt"],                     "Vue.js Developer"),
    (["angular"],                                     "Angular Developer"),
    (["next.js", "nextjs"],                           "Next.js Developer"),
    # Web backend / fullstack
    (["django", "flask", "fastapi"],                  "Python Developer"),
    (["node.js", "nodejs", "express.js"],             "Node.js Developer"),
    (["spring boot", "spring framework"],             "Java Developer"),
    (["asp.net", "c#", ".net core"],                  ".NET Developer"),
    (["golang", "go lang"],                           "Go Developer"),
    (["ruby on rails"],                               "Ruby on Rails Developer"),
    (["php", "laravel"],                              "PHP Developer"),
    (["mern", "mean"],                                "Full Stack Developer"),
    # DevOps / Cloud
    (["kubernetes", "docker", "helm"],                "DevOps Engineer"),
    (["terraform", "ansible"],                        "Infrastructure Engineer"),
    (["aws", "amazon web services"],                  "AWS Cloud Engineer"),
    (["azure"],                                       "Azure Cloud Engineer"),
    (["gcp", "google cloud"],                         "GCP Cloud Engineer"),
    # Cybersecurity
    (["penetration testing", "pentest", "burp suite"], "Cybersecurity Engineer"),
    (["ethical hacking", "ceh", "comptia security"],  "Cybersecurity Analyst"),
    # General / fallback
    (["python"],                                      "Python Developer"),
    (["java"],                                        "Java Developer"),
    (["javascript", "typescript"],                    "JavaScript Developer"),
    (["c++"],                                         "C++ Developer"),
    (["sql", "mysql", "postgresql"],                  "Software Engineer"),
]


def _extract_search_queries_from_resume(resume_text: str, max_queries: int = 3,
                                         experience_level: str = "") -> list[str]:
    """
    Deterministic Python-only role inference from raw resume text.
    Scans the lowercased resume for technology/skill keywords and maps them
    to Adzuna-friendly job role search strings.
    No Groq call. No external calls. Never invents information.
    Returns up to max_queries unique role strings.

    When experience_level is 'fresher' or 'junior', generates BOTH:
    - Entry-level prefixed queries (e.g. "Junior Python Developer")
    - Plain queries (e.g. "Python Developer")
    This maximises the chance of finding fresher-appropriate jobs on Adzuna.
    """
    text_lower = resume_text.lower()
    found: list[str] = []
    for keywords, role in _ROLE_PATTERNS:
        if any(kw in text_lower for kw in keywords):
            if role not in found:
                found.append(role)
        if len(found) >= max_queries:
            break

    # Add experience-level prefixes for fresher/junior candidates
    is_entry_level = experience_level in ("fresher", "junior")
    if is_entry_level and found:
        prefixed: list[str] = []
        for role in found:
            # Generate multiple entry-level query variants
            prefixed.append(f"Junior {role}")
            prefixed.append(f"Entry Level {role}")
            if experience_level == "fresher":
                prefixed.append(f"{role} Fresher")
        # Put prefixed queries first (higher priority), then plain queries as fallback
        # Deduplicate while preserving order
        all_queries = prefixed + found
        seen = set()
        unique_queries = []
        for q in all_queries:
            if q not in seen:
                seen.add(q)
                unique_queries.append(q)
        return unique_queries[:max_queries * 3]  # Allow more queries for entry-level

    return found


def _build_combined_recommend_prompt_legacy(resume_text: str, jobs: list) -> str:
    """
    Single Groq prompt for /jobs/recommend.
    Asks for TWO top-level keys in one JSON response:
      - "candidate_profile" : structured candidate summary derived from the resume
      - "matched_jobs"      : ranked job-match results (same schema as /jobs/match-real)

    redirect_url is excluded from the job listings sent to the AI.
    The backend restores exact URLs from the original Adzuna data.
    """
    jobs_block = ""
    for idx, job in enumerate(jobs, start=1):
        desc = (job.get("description") or "").strip()
        desc_snippet = desc[:MAX_DESC_CHARS] + ("..." if len(desc) > MAX_DESC_CHARS else "")
        jobs_block += (
            f"JOB {idx}:\n"
            f"  job_id: {job.get('id', '')}\n"
            f"  title: {job.get('title', '')}\n"
            f"  company: {job.get('company', '')}\n"
            f"  location: {job.get('location', '')}\n"
            f"  description: {desc_snippet}\n\n"
        )

    return f"""You are a precise AI career assistant and evidence-based job-matching engine.

You will be given a resume and a list of real job postings.
Return ONE JSON object with exactly two top-level keys: "candidate_profile" and "matched_jobs".

RESUME:
\"\"\"
{resume_text}
\"\"\"

REAL JOB LISTINGS:
{jobs_block}

════════════════════════════════════════════
PART 1 — CANDIDATE PROFILE EXTRACTION
════════════════════════════════════════════

Extract ONLY information explicitly stated in the resume. Do NOT infer or invent.

- "name": full name as written, or "Not specified".
- "programming_languages": only languages explicitly listed.
- "frameworks_and_tools": only frameworks/libraries/tools explicitly named.
- "skills": only general/soft skills explicitly stated.
- "experience": only internships or jobs explicitly described (empty array if none).
- "target_roles": 2-4 realistic job role titles genuinely supported by resume evidence.
- "education": degree, branch, institution, year — copy exactly from resume.

════════════════════════════════════════════
PART 2 — JOB MATCHING RULES
════════════════════════════════════════════

For EACH job, independently scan the ENTIRE resume from scratch.
Do not reuse evidence from a previous job's analysis.
Do not focus only on the first relevant project you find.

────────────────────────────────────────────
RULE 1 — SEMANTIC SKILL EQUIVALENCE
────────────────────────────────────────────
Do NOT mark a skill as missing merely because the resume uses different wording.
Accept these equivalences ONLY when the resume genuinely supports them:
  backend development = back-end = server-side = Flask/Django/FastAPI project described
  frontend development = front-end = React/Vue/Angular work described
  REST API = RESTful API
  Git = GitHub = version control
  relational database = MySQL = PostgreSQL = SQL database work
  machine learning = ML
  full-stack = demonstrated both frontend AND backend in the same context (see Rule 2A)
Apply an equivalence ONLY when the evidence genuinely supports it.
Do NOT invent equivalences to inflate the score.

TECHNOLOGY-TO-CAPABILITY EQUIVALENCES (accept when resume genuinely demonstrates):
  LangChain + any named LLM (Gemma, GPT, LLaMA, Claude, Mistral, etc.) in a project/internship
    = GenAI / LLM-related experience
    = "Large Language Models" or "LLM" is MATCHED, NOT missing
    = "LLM experience" or "LLMs experience" is MATCHED, NOT missing

  GenAI internship or "(GenAI)" role or "Generative AI" work
    = GenAI / LLM-related experience
    = "Large Language Models" or "LLM" is MATCHED, NOT missing

  Flask or Django or FastAPI project with endpoints
    = Python backend / web framework / API development

  TensorFlow or PyTorch used in a project
    = deep learning / ML framework experience

  Scikit-learn, K-Means, model training in a project
    = machine learning experience

  React/TypeScript/Angular/Vue used in a project
    = frontend development experience

  SQLite/MySQL/MongoDB/PostgreSQL queries or usage
    = database experience

  Docker/Kubernetes in projects
    = containerization / DevOps experience

CRITICAL — If the resume has LangChain + Gemma 3 + GenAI internship, then:
  "Large Language Models (LLMs) experience" is MATCHED — do NOT list it as missing.

DO NOT falsely equate:
  ✗ Flask = FastAPI or Django
  ✗ React = Angular or Vue
  ✗ Python = Django
  ✗ LangChain alone (without named LLM) = LLM experience
  ✗ Pandas in skills = Data Analysis capability

────────────────────────────────────────────
RULE 2A — FULL-STACK EVIDENCE (precision rule)
────────────────────────────────────────────
"Full-stack development" is a MATCHED capability when the resume shows BOTH frontend
and backend work in the same project, role, or clearly connected context.

Sufficient evidence — any of these patterns is enough:
  ✓ A project description combining a React/Angular/Vue frontend with a Python/Node/Java backend
  ✓ "full-stack compliance automation platform integrating React/TypeScript frontend with backend APIs"
  ✓ "Built a web application with React frontend and Flask/Django/FastAPI backend"
  ✓ Any sentence describing frontend + backend integration in ONE project or role
  ✓ A project explicitly called a "full-stack application", "full-stack platform", etc.

"Full-stack" is NOT matched when:
  ✗ React and Python appear only in separate skills lists, with no connecting project description
  ✗ Two completely independent projects each cover only one side

IMPORTANT: Do NOT require the resume to literally say "full-stack developer".
A project description like "compliance automation platform integrating a React/TypeScript
frontend with backend APIs" IS sufficient evidence for full-stack development.

When full-stack IS matched, the evidence entry must quote or paraphrase the specific
project/role description that shows the frontend+backend combination.

────────────────────────────────────────────
RULE 2B — DATA ANALYSIS vs PANDAS (precision rule)
────────────────────────────────────────────
Do NOT automatically equate "Pandas listed in skills" with "Data Analysis experience".
"Data Analysis" is a MATCHED skill only when the resume shows actual analysis work, such as:
  ✓ Analyzing/exploring datasets
  ✓ Data cleaning or preprocessing
  ✓ Exploratory data analysis (EDA)
  ✓ Statistical analysis
  ✓ Feature/data analysis for a model
  ✓ Data visualization or reporting insights from data

If the resume only lists Pandas as a tool without demonstrated analysis work, it is
correct to keep "Data Analysis" in missing_skills IF AND ONLY IF the job actually
requires Data Analysis. If the job does not require it, do not add it regardless.

────────────────────────────────────────────
RULE 2C — DATABASE EVIDENCE (precision rule)
────────────────────────────────────────────
Treat database capability as MATCHED when the resume explicitly demonstrates relevant
database work. Sufficient evidence includes ANY of:
  ✓ SQLite / SQLite3 queries or optimization
  ✓ MySQL, PostgreSQL, MongoDB, or any named database
  ✓ CRUD operations
  ✓ Database design or schema creation
  ✓ Data retrieval, indexing, or query optimization
  ✓ ORM usage (SQLAlchemy, Django ORM, Mongoose, etc.)

Do NOT require the exact phrase "database management".
For example: "Optimized SQLite3 database queries for efficient data retrieval and reduced
response latency" IS sufficient evidence for database capability.
Do NOT put "database management" or "database experience" in missing_skills when such
explicit evidence exists in the resume.

────────────────────────────────────────────
RULE 2D — FRONTEND EVIDENCE (precision rule)
────────────────────────────────────────────
Treat frontend development as MATCHED when the resume explicitly contains:
  ✓ React, Angular, or Vue (listed in skills or used in a project)
  ✓ TypeScript or JavaScript used in a frontend context
  ✓ HTML/CSS/JavaScript frontend development
  ✓ Any project describing a frontend application, UI, or frontend/backend integration

Do NOT put "frontend development" in missing_skills when the resume contains React,
TypeScript, Angular, or Vue with any project context.

────────────────────────────────────────────
RULE 3 — SKILL vs EXPERIENCE LEVEL (STRICTLY separate — this is critical)
────────────────────────────────────────────
Technical skills and seniority/experience requirements are COMPLETELY DIFFERENT things.
NEVER mix them.

Example: job requires "5+ years Python" and resume shows Python in projects/internship.
  → Python IS a matched skill (candidate has the capability).
  → "5+ years" is NOT satisfied → reflect in experience_match ("Partial") and match_summary.
  → Do NOT put "Python", "backend development", or "full-stack" in missing_skills
    just because the candidate lacks seniority or years.

missing_skills MUST ONLY contain missing technical/domain CAPABILITIES.
Experience/seniority gaps belong EXCLUSIVELY in experience_match and match_summary.

────────────────────────────────────────────
RULE 4 — USE THE WHOLE RESUME
────────────────────────────────────────────
Consider ALL resume sections when matching each job:
  programming_languages, frameworks_and_tools, skills, experience, projects, certifications.
Do not base the match primarily on one project or one section.

────────────────────────────────────────────
RULE 5 — MATCHED-SKILL EVIDENCE IS MANDATORY
────────────────────────────────────────────
For EVERY item in matched_skills, the evidence array MUST contain direct resume
evidence that genuinely supports that exact capability.

Do NOT mark a skill as matched merely because:
  ✗ The technology appears in the frameworks/tools or skills list (tool mention ≠ capability)
  ✗ The skill is commonly associated with another demonstrated skill
  ✗ The model believes the candidate probably has the capability

What DOES constitute valid evidence:
  ✓ Python in programming_languages → supports "Python" as a matched skill
  ✓ "Developed a Flask backend" in a project → supports "backend development"
  ✓ "Optimized SQLite3 queries" in a project → supports "database" capability
  ✓ "Built React/TypeScript frontend + Flask backend" in one project → supports both
     "frontend development" and "full-stack development"
  ✓ "Analysed datasets using Pandas" in a project/role → supports "Data Analysis"

What does NOT constitute valid evidence:
  ✗ Pandas listed in skills/tools only → does NOT prove "Data Analysis"
  ✗ React listed in frameworks/tools only → does NOT prove "frontend development"
     unless a project explicitly uses it in a frontend context
  ✗ "Python Developer" in target_roles → does NOT prove any specific Python capability

If you cannot find direct evidence for a matched skill anywhere in the resume, REMOVE
that skill from matched_skills.

For PREFERRED skills (Tier 2 — Rule 10):
  ✓ May appear in matched_skills ONLY if the resume contains direct supporting evidence.
  ✗ Must NOT appear in missing_skills regardless of resume evidence.
  ✓ May be mentioned in match_summary.

evidence field: provide 1-3 short direct paraphrases from the resume. Each evidence
entry must correspond to at least one item in matched_skills.

────────────────────────────────────────────
RULE 6 — MISSING SKILLS
────────────────────────────────────────────
For EACH candidate missing skill, you must answer YES to ALL of the following before
adding it. If any answer is NO, do NOT add the skill to missing_skills.

  1. Does THIS specific job description explicitly require or clearly expect this capability?
     (Do not infer from job title alone. Find the exact sentence or requirement.)
  2. Did I scan ALL resume sections: summary, skills, languages, projects, experience,
     tools, databases, and certifications?
  3. Did I find zero explicit evidence for this capability across the entire resume?
  4. Is this a technical/domain CAPABILITY — not seniority, years, or soft skills?
  5. Is this NOT covered by a semantic equivalence (Rules 1, 2A, 2C, 2D)?
     (e.g., SQLite3 queries = database capability; React project = frontend capability)
  6. Is this NOT a responsibility or duty from the job description that does not
     represent a distinct learnable technical skill?
  7. Would a reasonable recruiter consider this a genuine skill gap for this specific role?

COMPLETELY FORBIDDEN in missing_skills (never include regardless of job):
  ✗ "senior-level experience"
  ✗ "years of experience" (any form: 3+ years, 5+ years, etc.)
  ✗ "professional experience"
  ✗ "seniority"
  ✗ "junior/mid/senior level"
  ✗ "experience duration"
  ✗ Any phrasing referring to how long someone has worked
  ✗ Communication skills, teamwork, or generic soft skills
  ✗ Inferred requirements not stated in the job description

These belong in experience_match and match_summary only.

────────────────────────────────────────────
RULE 7 — MATCH SCORE (evidence-based, not title-based)
────────────────────────────────────────────
90–100: Excellent technical alignment; experience requirements reasonably met.
75–89:  Strong technical alignment; minor gaps or experience-level limitations.
60–74:  Moderate alignment; several meaningful technical gaps.
40–59:  Limited alignment; significant technical gaps.
<40:    Poor alignment; fundamental skill mismatch.
Do NOT lower the score merely because the candidate has fewer years of experience
if technical skill alignment is strong. Reflect the experience gap in experience_match.

────────────────────────────────────────────
RULE 8 — EXPERIENCE_MATCH (use EXACTLY one value)
────────────────────────────────────────────
"Strong"  = Technical requirements are strongly demonstrated AND the experience/seniority
             requirement is also reasonably satisfied by the resume evidence.

"Partial" = Technical alignment is strong or reasonable, BUT professional experience,
             years, or seniority is meaningfully below the job requirement.
             USE THIS for a junior/fresher candidate with strong technical skills
             applying to a mid or senior role.

"Weak"    = There is a SIGNIFICANT TECHNICAL mismatch (not merely a seniority gap).
             Do NOT use "Weak" just because the candidate is junior.
             A junior candidate with good technical alignment = "Partial", not "Weak".

"Unknown" = The job description is too vague to reliably assess experience requirements.
             Do NOT use "Unknown" merely because the candidate is junior.

────────────────────────────────────────────
RULE 9 — MATCH_SUMMARY (2 sentences max)
────────────────────────────────────────────
Accurately distinguish: technical capabilities the candidate has, technical gaps, and
experience/seniority gaps.
  BAD: "Candidate lacks full-stack development." (wrong when resume shows React+Flask project)
  GOOD: "Candidate demonstrates Python, Flask backend, and full-stack development capabilities,
         but has less professional experience than the senior-level requirement."
Only write "meets all requirements" if the resume genuinely supports all important requirements.

────────────────────────────────────────────
RULE 10 — REQUIRED vs PREFERRED vs OPTIONAL REQUIREMENTS
────────────────────────────────────────────
Before adding ANY item to missing_skills, determine how the job description
classifies that requirement. Apply the correct tier:

TIER 1 — REQUIRED (may appear in missing_skills if absent from resume)
The JD uses language such as:
  "Required Skills", "Required Qualifications", "Must have", "Mandatory",
  "Strong knowledge of", "Proficiency in", "Essential",
  "Experience with X" when clearly listed under required/core skills.

TIER 2 — PREFERRED / NICE-TO-HAVE (do NOT put in missing_skills)
The JD uses language such as:
  "Preferred", "Nice to have", "Preferred qualifications", "Desirable",
  "Preferred experience", "Good to have", "Advantageous".
If genuinely useful context, you may mention it in match_summary only.

TIER 3 — OPTIONAL / ADDED ADVANTAGE (NEVER put in missing_skills)
The JD uses language such as:
  "added advantage", "not mandatory", "optional", "bonus", "a plus",
  "familiarity is a plus", "exposure is a plus", "would be a bonus".

Concrete example:
  JD says: "Familiarity with Rust API ecosystem is an added advantage, though not mandatory."
  Candidate has no Rust evidence.
  CORRECT: missing_skills does NOT include Rust. It may appear in match_summary.
  WRONG:   missing_skills: ["Rust API experience"]

TIER 4 — EXPERIENCE / SENIORITY (NEVER put in missing_skills)
  years of experience, 3+ years, 5+ years, senior-level, leadership experience.
  These belong in experience_match and match_summary only.

IMPORTANT: If you cannot classify a JD requirement into Tier 1 (clearly required),
default to NOT adding it to missing_skills.

────────────────────────────────────────────
RULE 11 — RESPONSE FORMAT
────────────────────────────────────────────
- Do NOT include redirect_url — the server populates it.
- Do NOT modify job_id, company, title, or location values.
- Sort matched_jobs by match_score descending.

────────────────────────────────────────────
RULE 12 — FINAL CONSISTENCY CHECK (apply before outputting each job)
────────────────────────────────────────────
Before writing each matched_jobs entry, verify ALL of the following:
  A. Every matched_skill has direct resume evidence that genuinely supports it.
  B. Every missing_skill is a genuine technical/domain capability gap — not a seniority gap.
  C. NOTHING in missing_skills relates to seniority, years of experience, or professional
     experience duration. If you find any, REMOVE it and reflect it in experience_match instead.
  D. Full-stack development is recognized in matched_skills whenever the resume contains
     explicit connected frontend + backend project evidence (project description combining both).
  E. experience_match reflects seniority/experience gaps: junior + strong tech = "Partial" not "Weak".
  F. Evidence entries directly support their corresponding matched_skills.
  G. The entire resume (all sections) was scanned for this specific job.
  H. Frontend development is NOT in missing_skills when the resume contains React, TypeScript,
     Angular, or Vue with any project context.
  I. Database capability is NOT in missing_skills when the resume contains any explicit
     database work (SQLite, MySQL, MongoDB, CRUD, query optimization, ORM usage, etc.).
  J. Every missing_skill has a clear, specific requirement in THIS job's description.
     If you cannot quote the job-description sentence that requires it, REMOVE it.
  K. No preferred/nice-to-have/optional/added-advantage skill appears in missing_skills.
     If the JD classifies a skill as Tier 2 or Tier 3 (Rule 10), REMOVE it from missing_skills.
     It may appear in match_summary only.
  L. The entire job description was read to classify each requirement as
     Required / Preferred / Optional before finalising missing_skills.
  M. Every matched_skills item has direct supporting evidence in the resume.
     If a skill is listed in matched_skills but no evidence sentence supports it, REMOVE
     the skill from matched_skills. A tool/library mention alone is not evidence.
  N. Pandas in skills/tools alone does NOT prove Data Analysis. React in skills/tools
     alone does NOT prove frontend development. Only project/experience descriptions
     that demonstrate the actual activity constitute valid evidence.
  O. Job-title bias check: the job title (e.g. "Python Developer") must NOT restrict
     which resume evidence is considered. If the JD body requires frontend, backend, or
     full-stack capabilities, apply the same full-resume scan that would be applied to
     any other role. Resume evidence that supports those requirements must be recognised.
  P. Skill-name fidelity: when a matched skill directly corresponds to wording used in
     the JD, output the JD's terminology. For example, if the JD says
     "database management", output "database management", not "database".
  Q. FRONTEND EVIDENCE OVERRIDE: If the resume contains any project or role description
     that shows a frontend technology (React, Angular, Vue, TypeScript, JavaScript, etc.)
     integrated with backend APIs or backend logic in the SAME project context, then
     "frontend development" is a PRESENT capability.
     When the JD requires "front-end technologies", "frontend development", "frontend
     experience", "full-stack", or equivalent wording, DO NOT place "frontend development"
     in missing_skills.
     Example: "Built a full-stack compliance automation platform integrating a
     React/TypeScript frontend with backend APIs" IS sufficient evidence for both
     frontend development and full-stack development.
  R. DATABASE TERMINOLOGY: If the JD uses the phrase "database management" and the resume
     demonstrates explicit database work (SQLite/MySQL/PostgreSQL/MongoDB queries, CRUD
     operations, schema design, ORM usage, or query optimisation), output the matched skill
     as "database management" to preserve JD terminology, not as "database" alone.

Correct any inconsistencies before outputting.

────────────────────────────────────────────
RULE 13 — JOB-INDEPENDENT RESUME SCAN AND SKILL-NAME FIDELITY
────────────────────────────────────────────
PART A — JOB-SPECIFIC REQUIREMENTS MUST NOT SUPPRESS EXISTING EVIDENCE

For EVERY job, scan the ENTIRE resume independently. Do not allow the job title to
restrict which resume evidence you consider.

Specifically:
  ✓ If the JD requires both front-end and back-end technology experience, and the
    resume contains explicit connected project evidence such as:
    "Built a full-stack compliance automation platform integrating a React/TypeScript
    frontend with backend APIs"
    then recognize ALL of: frontend development, backend development, and full-stack
    development as matched skills — regardless of whether the job title is
    "Python Developer", "Full Stack Developer", or anything else.
  ✓ The job BODY requirements (what the JD text actually asks for) determine which
    skills are relevant, not the job title.

PART B — SKILL-NAME FIDELITY

When a matched skill directly corresponds to wording used in THIS job's description,
preserve the JD's exact terminology in matched_skills.

Examples:
  JD says "database management" → output "database management", not "database"
  JD says "front-end development" → output "front-end development", not "frontend"
  JD says "RESTful API development" → output "RESTful API development", not "REST API"

Do not invent JD terminology. Only apply this where the JD actually uses that phrase.

════════════════════════════════════════════
Return ONLY this JSON (no markdown, no extra text):
{{
  "candidate_profile": {{
    "name": "<full name or Not specified>",
    "programming_languages": ["<languages>"],
    "frameworks_and_tools": ["<tools>"],
    "skills": ["<soft/general skills>"],
    "experience": ["<internship/job entries>"],
    "target_roles": ["<2-4 role titles>"],
    "education": ["<degree, branch, institution, year>"]
  }},
  "matched_jobs": [
    {{
      "job_id": "<exact job_id>",
      "title": "<exact title>",
      "company": "<exact company>",
      "location": "<exact location>",
      "match_score": <integer 0-100>,
      "matched_skills": ["<skill supported by direct resume evidence>"],
      "missing_skills": ["<technical skill required by job AND genuinely absent from resume>"],
      "experience_match": "<Strong | Partial | Weak | Unknown>",
      "evidence": ["<direct resume reference that supports the matched skill>"],
      "match_summary": "<1-2 sentences: technical alignment + experience/seniority alignment>"
    }}
  ]
}}"""


@app.post("/jobs/recommend")
async def recommend_jobs(
    file: UploadFile = File(...),
    target_role: str = Form(""),
    location: str    = Form("Bangalore"),
):
    """
    Automatic Resume → Adzuna → AI matching pipeline.

    multipart/form-data fields:
      - file        : resume PDF (required)
      - target_role : preferred job role (optional — inferred from resume if omitted)
      - location    : city/region for Adzuna search (optional, default 'Bangalore')

    Pipeline (1 Groq call total):
      1. Extract resume text  [no AI]
      2. Derive search queries via deterministic Python  [no AI]
      3. 2 Adzuna searches (target_role given) / 3 (inferred)  [no AI]
      4. Deduplicate + soft-filter → max 5 jobs  [no AI]
      5. ONE Groq call → candidate_profile + matched_jobs
    """

    # ── 1. Validate and read PDF ───────────────────────────────────────────────
    if file.content_type != "application/pdf":
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are accepted. Please upload a .pdf file.",
        )

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    # ── 2. Extract resume text (shared helper — no AI) ─────────────────────────
    resume_text, _pages = _extract_pdf_text(contents)

    # ── 2.5. Detect experience level (deterministic — no AI) ──────────────────
    experience_level = _detect_experience_level(resume_text)
    profile = _build_deterministic_candidate_profile(
        resume_text, experience_level=experience_level, target_role=target_role
    )

    # ── 3. Determine Adzuna search queries — purely deterministic, NO Groq ─────
    search_queries: list[str] = []

    if target_role.strip():
        # When the caller provides an explicit role, use it exactly as-is.
        # Also add an entry-level variant if the candidate is a fresher.
        search_queries.append(target_role.strip())
        if experience_level in ("fresher", "junior"):
            search_queries.append(f"Junior {target_role.strip()}")
            search_queries.append(f"Entry Level {target_role.strip()}")
    else:
        # No explicit role → deterministic keyword scan of resume text, max 3
        search_queries = _extract_search_queries_from_resume(resume_text, max_queries=3,
                                                              experience_level=experience_level)

    if not search_queries:
        return {
            "filename":          file.filename,
            "location":          location,
            "target_role":       None,
            "candidate_profile": {},
            "jobs_found":        0,
            "matched_jobs":      [],
            "message":           "Could not determine suitable job roles from the resume. "
                                 "Please provide a target_role parameter.",
        }

    # ── 4. Adzuna searches (internal helper — no HTTP self-call, no AI) ────────
    all_raw_jobs: list  = []
    adzuna_errors: list = []  # (query, error_summary) tuples

    for query in search_queries:
        try:
            results = _search_adzuna_jobs(query, location)
            all_raw_jobs.extend(results)
        except HTTPException as he:
            # Adzuna returned an HTTP error (4xx/5xx) — log and continue
            adzuna_errors.append(f"[{query!r}] {he.detail}")
        except Exception as exc:
            # Network-level error (timeout, DNS, SSL, etc.) — log and continue
            adzuna_errors.append(f"[{query!r}] Network error: {str(exc)[:120]}")

    # Only fail hard when EVERY query failed and we have nothing to show
    if not all_raw_jobs:
        error_summary = " | ".join(adzuna_errors) if adzuna_errors else "No results returned."
        raise HTTPException(
            status_code=502,
            detail=f"All Adzuna searches failed: {error_summary}",
        )

    # Record how many queries succeeded for the debug block later
    queries_succeeded = len(search_queries) - len(adzuna_errors)

    # ── 5. Deduplicate, filter, select max 5 (no AI) ──────────────────────────
    jobs_to_match = _filter_and_select_jobs(all_raw_jobs, max_jobs=MAX_MATCH_JOBS,
                                             experience_level=experience_level)

    if not jobs_to_match:
        return {
            "filename":          file.filename,
            "location":          location,
            "target_role":       target_role or None,
            "candidate_profile": {},
            "jobs_found":        0,
            "matched_jobs":      [],
            "message":           "No suitable jobs found on Adzuna for the searched roles. "
                                 "Try a different role or location.",
        }

    # Snapshot real Adzuna data before handing anything to AI
    original_url_map: dict = {
        str(j.get("id", "")): j.get("redirect_url", "")
        for j in jobs_to_match
    }
    original_meta_map: dict = {
        str(j.get("id", "")): {
            "description":     j.get("description", ""),
            "employment_type": j.get("employment_type", ""),
            "salary_min":      j.get("salary_min"),
            "salary_max":      j.get("salary_max"),
            "created":         j.get("created", ""),
        }
        for j in jobs_to_match
    }

    # ── 6. ONE bounded Groq call — profile + job matching combined ─────────────
    ai_mode = "groq"
    fallback_reason = None
    try:
        prompt    = _build_combined_recommend_prompt(
            resume_text, jobs_to_match, candidate_profile=profile
        )
        ai_result = call_ai_json(prompt, max_tokens=1000)
        if not isinstance(ai_result, dict):
            raise ValueError("AI response was not a JSON object")
    except HTTPException as exc:
        ai_mode = "deterministic_fallback"
        fallback_reason = str(exc.detail)[:240]
        print(f"[WARN] Recommendation fell back after HTTP {exc.status_code}: {fallback_reason}")
        ai_result = {
            "candidate_profile": profile,
            "matched_jobs": _deterministic_match_jobs(
                resume_text, jobs_to_match, profile, location, target_role
            ),
        }
    except Exception as e:
        traceback.print_exc()
        ai_mode = "deterministic_fallback"
        fallback_reason = f"{type(e).__name__}: {str(e)[:200]}"
        ai_result = {
            "candidate_profile": profile,
            "matched_jobs": _deterministic_match_jobs(
                resume_text, jobs_to_match, profile, location, target_role
            ),
        }

    # ── 7. Extract candidate_profile from AI response ──────────────────────────
    cp = ai_result.get("candidate_profile", {})
    if not isinstance(cp, dict):
        cp = {}

    response_profile = {
        "name":                  str(cp.get("name") or profile.get("name", "Not specified")),
        "skills":                _safe_str_list(cp.get("skills") or profile.get("technical_skills")),
        "programming_languages": _safe_str_list(cp.get("programming_languages") or profile.get("programming_languages")),
        "frameworks_and_tools":  _safe_str_list(cp.get("frameworks_and_tools") or profile.get("frameworks_and_tools")),
        "libraries":             _safe_str_list(cp.get("libraries") or profile.get("libraries")),
        "databases":             _safe_str_list(cp.get("databases") or profile.get("databases")),
        "cloud_devops":          _safe_str_list(cp.get("cloud_devops") or profile.get("cloud_devops")),
        "projects":               _safe_str_list(cp.get("projects") or profile.get("projects")),
        "experience":            _safe_str_list(cp.get("experience") or profile.get("work_experience")),
        "work_experience":       _safe_str_list(cp.get("work_experience") or profile.get("work_experience")),
        "education":             _safe_str_list(cp.get("education") or profile.get("education")),
        "certifications":        _safe_str_list(cp.get("certifications") or profile.get("certifications")),
        "achievements":          _safe_str_list(cp.get("achievements") or profile.get("achievements")),
        "target_roles":          _safe_str_list(cp.get("target_roles") or profile.get("target_roles")),
        "experience_level":      experience_level,
    }

    # ── 8. Sanitise matched_jobs + restore original Adzuna URLs ───────────────
    raw_matched = ai_result.get("matched_jobs", [])
    if not isinstance(raw_matched, list):
        raw_matched = []

    sanitised: list = []
    for item in raw_matched:
        if not isinstance(item, dict):
            continue

        job_id = str(item.get("job_id", ""))
        meta   = original_meta_map.get(job_id, {})

        # Always restore the original Adzuna redirect_url — AI never touches it
        redirect_url = _strip_markdown_url(
            original_url_map.get(job_id, item.get("redirect_url", ""))
        )

        sanitised.append({
            "job_id":           job_id,
            "title":            str(item.get("title", "")),
            "company":          str(item.get("company", "")),
            "location":         str(item.get("location", "")),
            "match_score":      _safe_int(item.get("match_score"), 0, lo=0, hi=100),
            "matched_skills":   _safe_str_list(item.get("matched_skills")),
            "missing_skills":   _safe_str_list(item.get("missing_skills")),
            "experience_match": str(item.get("experience_match", "Unknown")),
            "evidence":         _safe_str_list(item.get("evidence")),
            "match_summary":    str(item.get("match_summary", "")),
            # Real Adzuna metadata — sourced from API, NOT from the AI
            "description":      str(meta.get("description", item.get("description", ""))),
            "employment_type":  str(meta.get("employment_type", item.get("employment_type", ""))),
            "salary_min":       meta.get("salary_min"),
            "salary_max":       meta.get("salary_max"),
            "created":          meta.get("created", ""),
            "redirect_url":     redirect_url,
        })

    sanitised.sort(key=lambda x: x["match_score"], reverse=True)
    sanitised = sanitised[:MAX_MATCH_JOBS]

    # ── 9. Return final response ───────────────────────────────────────────────
    response: dict = {
        "filename":          file.filename,
        "location":          location,
        "target_role":       target_role or None,
        "candidate_profile": response_profile,
        "jobs_found":        len(sanitised),
        "matched_jobs":      sanitised,
        # Lightweight debug — no credentials, no resume text
        "_debug": {
            "queries_attempted":  len(search_queries),
            "queries_succeeded":  queries_succeeded,
            "queries":            search_queries,
            "experience_level":   experience_level,
            "ai_mode":             ai_mode,
            "fallback_reason":     fallback_reason,
        },
    }
    # Surface partial Adzuna errors as a non-fatal warning
    if adzuna_errors:
        response["_debug"]["adzuna_warnings"] = adzuna_errors
    return response


# The original prompt above remains available for compatibility/debugging, but
# production paths use this compact version. The old prompt repeated a long
# rulebook plus the full resume and was the source of the free-tier overflow.
def _build_combined_recommend_prompt(
    resume_text: str,
    jobs: list,
    candidate_profile: dict | None = None,
) -> str:
    """Build the bounded prompt used by recommendation and agent endpoints."""
    compact_resume = _compact_resume_for_ai(resume_text, max_tokens=1800)
    compact_jobs = _compact_jobs_for_ai(
        jobs, max_jobs=MAX_RANK_JOBS, description_chars=240
    )
    profile_block = ""
    if isinstance(candidate_profile, dict):
        # The profile is already AI-extracted, so include only useful structured
        # facts rather than serialising any large/debug fields.
        profile_keys = (
            "name", "education", "programming_languages", "frameworks",
            "libraries", "databases", "cloud_devops", "technical_skills",
            "soft_skills", "projects", "work_experience", "certifications",
            "target_roles", "experience_level",
        )
        compact_profile = {
            key: candidate_profile[key]
            for key in profile_keys
            if key in candidate_profile
        }
        profile_block = (
            "\nEXTRACTED PROFILE HINTS (verify against resume evidence):\n"
            + json.dumps(compact_profile, ensure_ascii=False, separators=(",", ":"))
            + "\n"
        )

    return f"""You are an evidence-based job matching engine. Use only the resume and
real job data below. Return valid JSON only, with exactly "candidate_profile" and
"matched_jobs" keys.

RESUME EVIDENCE:
<<<
{compact_resume}
>>>
{profile_block}
REAL JOB LISTINGS:
{compact_jobs}

For every job, scan all resume sections independently. Match only capabilities
with direct evidence; technology names in a bare skills list are not proof of
experience unless the resume also shows the relevant work. Recognise equivalent
wording only when the evidence supports it (for example REST/RESTful, SQL
database work, or React frontend work). Treat frontend and backend in one
project as full-stack evidence. Pandas alone is not data-analysis evidence.

SCORING RULES (follow strictly):
  90-100: 4+ matched skills with evidence AND experience requirements met.
  75-89:  3+ matched skills with evidence; minor gaps or slight seniority shortfall.
  55-74:  2 matched skills OR moderate technical gaps OR significant seniority gap.
  35-54:  1 matched skill only OR major technical gaps.
  <35:    No meaningful skill overlap.
A single overlapping skill must NOT produce a score above 54 regardless of title
relevance. If the candidate is a fresher and the job requires 3+ years or has a
senior title, cap the score at 74 even with strong technical alignment.

EXPERIENCE_MATCH RULES:
  "Strong"  = skills matched AND experience level fits the job requirements.
  "Partial" = skills match well BUT candidate lacks required experience/seniority.
  "Weak"    = significant technical mismatch (not merely a seniority gap).
  "Not specified" = job does not state experience requirements clearly.
A fresher/junior candidate must NOT receive "Strong" for a role requiring 3+ years
or carrying a senior/lead/principal title. Use "Partial" instead and explain in
match_summary.

missing_skills may contain only technical/domain capabilities explicitly required
by that job and absent from the entire resume. Never put preferred, optional,
soft-skill, or years/seniority gaps there. Put seniority gaps in experience_match
and the summary. For entry-level candidates with strong technical evidence use
"Partial", not "Weak", for a seniority gap. Every matched skill needs 1-3
short evidence references. Keep each summary to one sentence and sort jobs by
match_score descending. Do not include redirect_url; the server restores it.

Return this exact shape:
{{
  "candidate_profile": {{
    "name": "Not specified",
    "programming_languages": [],
    "frameworks_and_tools": [],
    "skills": [],
    "experience": [],
    "target_roles": [],
    "education": []
  }},
  "matched_jobs": [{{
    "job_id": "exact id from listing",
    "title": "exact title",
    "company": "exact company",
    "location": "exact location",
    "match_score": 0,
    "matched_skills": [],
    "missing_skills": [],
    "experience_match": "Strong | Partial | Weak | Unknown",
    "evidence": [],
    "match_summary": "one concise sentence"
  }}]
}}"""


# ============================================================
#  FEATURE 1 — ENHANCED RESUME EXTRACTION  — POST /resume/extract
#
#  Deep extraction of candidate profile from resume PDF.
#  Returns structured: name, location, education, skills,
#  projects, experience, certifications, target roles, etc.
#  Uses one Groq call. No hallucination.
# ============================================================

def _build_enhanced_resume_prompt(resume_text: str) -> str:
    compact_resume = _compact_resume_for_ai(resume_text, max_tokens=3200)
    return f"""You are a precise resume analysis AI. Extract ALL relevant information from the resume below.

RESUME:
\"\"\"
{compact_resume}
\"\"\"

STRICT EXTRACTION RULES:
1. ONLY include information EXPLICITLY written in the resume.
2. Do NOT infer, assume, or invent any skill, tool, or experience.
3. If a field has no evidence, use an empty array [] or "Not specified".
4. Certifications must only include items the resume explicitly labels as certificates/courses.
5. For target_roles, infer 3-5 realistic job role titles based ONLY on demonstrated skills and experience.

Return ONLY this JSON (no markdown, no extra text):
{{
  "name": "<full name or Not specified>",
  "location": "<city/state/country or Not specified>",
  "email": "<email or Not specified>",
  "phone": "<phone or Not specified>",
  "education": [
    {{
      "degree": "<e.g. B.Tech>",
      "branch": "<e.g. Computer Science>",
      "institution": "<university/college name>",
      "year": "<graduation year or expected>",
      "gpa": "<GPA/CGPA or Not specified>"
    }}
  ],
  "programming_languages": ["<only languages explicitly listed>"],
  "frameworks": ["<only frameworks explicitly listed>"],
  "libraries": ["<only libraries explicitly listed>"],
  "databases": ["<only databases explicitly listed>"],
  "cloud_devops": ["<only cloud/DevOps tools explicitly listed>"],
  "technical_skills": ["<only technical skills explicitly stated>"],
  "soft_skills": ["<only soft skills explicitly stated>"],
  "projects": [
    {{
      "name": "<project name>",
      "description": "<1-2 line description using only resume details>",
      "technologies": ["<technologies used>"]
    }}
  ],
  "work_experience": [
    {{
      "role": "<job/internship title>",
      "company": "<company name>",
      "duration": "<time period>",
      "description": "<key responsibilities/achievements>"
    }}
  ],
  "certifications": ["<certification name - issuer>"],
  "achievements": ["<awards, hackathons, competitive programming, etc.>"],
  "target_roles": ["<3-5 realistic job role titles supported by resume evidence>"],
  "experience_level": "<Entry Level | Junior | Mid Level | Senior>",
  "years_of_experience": "<0 if fresher, otherwise approximate years>"
}}"""


@app.post("/resume/extract")
async def extract_resume_profile(file: UploadFile = File(...)):
    """
    Enhanced resume extraction — returns a deeply structured candidate profile.
    """
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    resume_text, page_count = _extract_pdf_text(contents)

    try:
        prompt = _build_enhanced_resume_prompt(resume_text)
        profile = call_ai_json(prompt, max_tokens=1600)
        if not isinstance(profile, dict):
            raise ValueError("AI profile response was not a JSON object")
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Resume extraction failed: {type(e).__name__}: {str(e)[:200]}")

    return {
        "filename": file.filename,
        "pages": page_count,
        "profile": profile,
        "resume_text": resume_text
    }


# ============================================================
#  FEATURE 2 — INTELLIGENT MULTI-QUERY JOB SEARCH
#  POST /jobs/smart-search
#
#  Generates diverse search queries deterministically from the resume
#  profile, then searches Adzuna with multiple queries. This endpoint does not
#  spend Groq tokens because query generation does not need semantic reasoning.
#  Returns aggregated, deduplicated results.
# ============================================================

def _build_search_queries_prompt(profile: dict, experience_level: str = "") -> str:
    """Generate diverse job search queries from candidate profile."""

    # Build experience-level-specific instructions
    is_entry_level = experience_level in ("fresher", "junior")
    level_instructions = ""
    if is_entry_level:
        level_instructions = """
CRITICAL — ENTRY-LEVEL/JUNIOR CANDIDATE:
This candidate is a fresher/junior. You MUST generate entry-level-appropriate queries.

For EVERY target role, generate these variants:
  1. "Junior {Role}"      e.g. "Junior Python Developer"
  2. "Entry Level {Role}" e.g. "Entry Level Software Engineer"
  3. "{Role} Fresher"     e.g. "Python Developer Fresher"
  4. "Associate {Role}"   e.g. "Associate Software Engineer"

Do NOT generate any of these for a fresher:
  ✗ "Senior {Role}"
  ✗ "Lead {Role}"
  ✗ "Principal {Role}"
  ✗ "Staff {Role}"
  ✗ "Architect" or "Manager" roles

At least 60% of your queries MUST include "Junior", "Entry Level", "Fresher", or "Associate" prefix.
The remaining queries may be plain role names (e.g. "Python Developer") but never senior variants.
"""
    else:
        level_instructions = """
The candidate appears to be mid-level or experienced. Include a mix of:
  - Plain role queries (e.g. "Python Developer")
  - Level-appropriate queries if the profile suggests a specific level
  - Do NOT add "Junior" or "Entry Level" prefixes unless the profile indicates that level.
"""

    return f"""You are an expert job search strategist. Given a candidate's profile, generate diverse job search queries.

CANDIDATE PROFILE:
{json.dumps(profile, indent=2)}

CANDIDATE EXPERIENCE LEVEL: {experience_level or "Unknown"}
{level_instructions}
Generate 6-8 diverse search queries that would find relevant jobs for this candidate.
Consider:
- Their target roles (use each as a separate query)
- Combinations of their key skills (e.g. "Python Backend Developer", "React Frontend Engineer")
- Their experience level — see instructions above
- Alternative role titles (e.g. "Software Engineer" for "Python Developer")
- Their specific tech stack combinations

Rules:
1. Each query should be a concise job search term (2-5 words)
2. Include role variations: "Software Engineer", "Software Developer", "SDE"
3. Include technology-specific roles: "Python Developer", "React Developer"
4. Do NOT repeat the same query
5. Keep queries Adzuna-friendly (common job title keywords)
6. NEVER include "Senior", "Lead", "Principal", "Staff", "Architect", or "Manager" in queries for entry-level candidates

Return ONLY this JSON (no markdown, no extra text):
{{
  "search_queries": ["query1", "query2", ...]
}}"""


def _smart_search_adzuna(queries: list, location: str, max_per_query: int = 5) -> tuple:
    """Search Adzuna with multiple queries. Returns (all_jobs, errors)."""
    all_jobs = []
    errors = []
    for query in queries:
        try:
            results = _search_adzuna_jobs(query, location)
            # Tag each job with the query that found it
            for job in results[:max_per_query]:
                job["_search_query"] = query
            all_jobs.extend(results[:max_per_query])
        except HTTPException as he:
            errors.append(f"[{query}] {he.detail}")
        except Exception as exc:
            errors.append(f"[{query}] Network error: {str(exc)[:120]}")
    return all_jobs, errors


@app.post("/jobs/smart-search")
async def smart_search_jobs(
    file: UploadFile = File(...),
    location: str = Form("India"),
    target_role: str = Form(""),
):
    """
    Intelligent multi-query job search:
    1. Extract a compact resume profile deterministically
    2. Generate diverse search queries deterministically
    3. Search Adzuna with each query
    4. Deduplicate and return aggregated results
    """
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    resume_text, page_count = _extract_pdf_text(contents)

    # Detect experience level (deterministic — no AI)
    experience_level = _detect_experience_level(resume_text)

    profile = _build_deterministic_candidate_profile(
        resume_text, experience_level=experience_level, target_role=target_role
    )

    # Query generation is intentionally deterministic; semantic matching is
    # only needed by the ranking endpoints.
    search_queries = _extract_search_queries_from_resume(
        resume_text, max_queries=3, experience_level=experience_level
    )

    # If target_role provided, add it as primary query
    if target_role.strip():
        search_queries = [target_role.strip()] + [q for q in search_queries if q.lower() != target_role.strip().lower()]
        # Add entry-level variant for freshers
        if experience_level in ("fresher", "junior"):
            junior_query = f"Junior {target_role.strip()}"
            if junior_query not in search_queries:
                search_queries.insert(1, junior_query)

    # Ensure we have queries
    if not search_queries:
        search_queries = _extract_search_queries_from_resume(resume_text, max_queries=5,
                                                              experience_level=experience_level)

    # Limit to three focused queries to conserve Adzuna quota.
    search_queries = search_queries[:3]

    # Step 3: Search Adzuna with all queries
    all_raw_jobs, adzuna_errors = _smart_search_adzuna(search_queries, location)

    if not all_raw_jobs:
        # Distinguish real configuration failures from genuinely empty results.
        cred_errors = [e for e in adzuna_errors if "must be set" in e]
        if cred_errors:
            raise HTTPException(status_code=503, detail=cred_errors[0])
        if adzuna_errors and len(adzuna_errors) == len(search_queries):
            raise HTTPException(
                status_code=502,
                detail=f"All Adzuna searches failed: {' | '.join(adzuna_errors)[:400]}",
            )
        return {
            "filename": file.filename,
            "candidate_profile": profile,
            "search_queries": search_queries,
            "jobs_found": 0,
            "jobs": [],
            "message": "No jobs found for the searched queries. Try a different location.",
            "_debug": {"queries": search_queries, "errors": adzuna_errors, "ai_mode": "not_needed"}
        }

    # Step 4: Deduplicate
    seen_ids = set()
    unique_jobs = []
    for job in all_raw_jobs:
        job_id = str(job.get("id", ""))
        if not job_id or job_id in seen_ids:
            continue
        seen_ids.add(job_id)
        unique_jobs.append(job)

    # Apply senior filter (experience-level-aware)
    filtered = _filter_and_select_jobs(unique_jobs, max_jobs=20, experience_level=experience_level)

    # Sort by recency
    filtered.sort(key=lambda j: j.get("created", ""), reverse=True)

    profile["experience_level"] = experience_level

    return {
        "filename": file.filename,
        "candidate_profile": profile,
        "search_queries": search_queries,
        "jobs_found": len(filtered),
        "jobs": filtered,
        "_debug": {
            "queries_attempted": len(search_queries),
            "queries": search_queries,
            "experience_level": experience_level,
            "errors": adzuna_errors if adzuna_errors else None
        }
    }


# ============================================================
#  FEATURE 3 — BATCH JOB MATCHING + RANKING
#  POST /jobs/match-rank
#
#  Accepts: resume PDF + jobs JSON array
#  Returns: candidate_profile + ranked matched_jobs (up to 10)
#  Reuses the existing evidence-based matching system.
# ============================================================

MAX_RANK_JOBS = 10

@app.post("/jobs/match-rank")
async def match_and_rank_jobs(
    file: UploadFile = File(...),
    jobs: str = Form(...),
):
    """
    Match resume against jobs AND rank them.
    Same matching logic as /jobs/match-real but supports up to 10 jobs
    and returns a richer ranked result.
    """
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    try:
        jobs_list = json.loads(jobs)
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="'jobs' must be a valid JSON array string.")

    if not isinstance(jobs_list, list):
        raise HTTPException(status_code=400, detail="'jobs' must be a JSON array.")

    valid_jobs = [j for j in jobs_list if isinstance(j, dict) and (j.get("id") or j.get("title"))]

    if not valid_jobs:
        return {"filename": file.filename, "candidate_profile": {}, "matched_jobs": []}

    # Cap to MAX_RANK_JOBS
    jobs_to_match = valid_jobs[:MAX_RANK_JOBS]

    resume_text, _page_count = _extract_pdf_text(contents)
    experience_level = _detect_experience_level(resume_text)
    profile = _build_deterministic_candidate_profile(
        resume_text, experience_level=experience_level
    )

    # Use one bounded combined prompt; retain deterministic results if Groq is
    # missing or temporarily rate-limited.
    ai_mode = "groq"
    fallback_reason = None
    try:
        prompt = _build_combined_recommend_prompt(
            resume_text, jobs_to_match, candidate_profile=profile
        )
        ai_result = call_ai_json(prompt, max_tokens=1400)
        if not isinstance(ai_result, dict):
            raise ValueError("AI response was not a JSON object")
    except HTTPException as exc:
        ai_mode = "deterministic_fallback"
        fallback_reason = str(exc.detail)[:240]
        print(f"[WARN] Batch matching fell back after HTTP {exc.status_code}: {fallback_reason}")
        ai_result = {
            "candidate_profile": profile,
            "matched_jobs": _deterministic_match_jobs(
                resume_text, jobs_to_match, profile
            ),
        }
    except Exception as e:
        traceback.print_exc()
        ai_mode = "deterministic_fallback"
        fallback_reason = f"{type(e).__name__}: {str(e)[:200]}"
        ai_result = {
            "candidate_profile": profile,
            "matched_jobs": _deterministic_match_jobs(
                resume_text, jobs_to_match, profile
            ),
        }

    # Extract profile
    cp = ai_result.get("candidate_profile", {})
    if not isinstance(cp, dict):
        cp = {}

    response_profile = {
        "name": str(cp.get("name") or profile.get("name", "Not specified")),
        "skills": _safe_str_list(cp.get("skills") or profile.get("technical_skills")),
        "programming_languages": _safe_str_list(
            cp.get("programming_languages") or profile.get("programming_languages")
        ),
        "frameworks_and_tools": _safe_str_list(
            cp.get("frameworks_and_tools") or profile.get("frameworks_and_tools")
        ),
        "experience": _safe_str_list(cp.get("experience") or profile.get("work_experience")),
        "target_roles": _safe_str_list(cp.get("target_roles") or profile.get("target_roles")),
        "experience_level": experience_level,
    }

    # Sanitise matched jobs + restore URLs
    original_url_map = {str(j.get("id", "")): j.get("redirect_url", "") for j in jobs_to_match}
    original_meta_map = {
        str(j.get("id", "")): {
            "salary_min": j.get("salary_min"),
            "salary_max": j.get("salary_max"),
            "created": j.get("created", ""),
            "description": j.get("description", ""),
        }
        for j in jobs_to_match
    }

    raw_matched = ai_result.get("matched_jobs", [])
    if not isinstance(raw_matched, list):
        raw_matched = []

    sanitised = []
    for item in raw_matched:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("job_id", ""))
        meta = original_meta_map.get(job_id, {})
        redirect_url = _strip_markdown_url(original_url_map.get(job_id, item.get("redirect_url", "")))

        sanitised.append({
            "job_id": job_id,
            "title": str(item.get("title", "")),
            "company": str(item.get("company", "")),
            "location": str(item.get("location", "")),
            "match_score": _safe_int(item.get("match_score"), 0, lo=0, hi=100),
            "matched_skills": _safe_str_list(item.get("matched_skills")),
            "missing_skills": _safe_str_list(item.get("missing_skills")),
            "experience_match": str(item.get("experience_match", "Unknown")),
            "evidence": _safe_str_list(item.get("evidence")),
            "match_summary": str(item.get("match_summary", "")),
            "salary_min": meta.get("salary_min"),
            "salary_max": meta.get("salary_max"),
            "created": meta.get("created", ""),
            "redirect_url": redirect_url,
        })

    # Rank: sort by match_score descending
    sanitised.sort(key=lambda x: x["match_score"], reverse=True)
    sanitised = sanitised[:MAX_RANK_JOBS]

    return {
        "filename": file.filename,
        "candidate_profile": response_profile,
        "jobs_found": len(sanitised),
        "matched_jobs": sanitised,
        "_debug": {
            "ai_mode": ai_mode,
            "fallback_reason": fallback_reason,
        },
    }


# ============================================================
#  FEATURE 5 — APPLICATION AGENT
#  POST /application/prepare
#  POST /application/cover-letter
#
#  Prepares application data and generates cover letters.
#  Does NOT auto-submit — user must confirm.
# ============================================================

def _build_cover_letter_prompt(
    candidate_profile: dict,
    job: dict,
    resume_text: str
) -> str:
    """Generate a tailored cover letter for a specific job application."""
    return f"""You are a professional cover letter writer. Write a tailored cover letter for this job application.

CANDIDATE PROFILE:
{json.dumps(candidate_profile, indent=2)}

JOB DETAILS:
Title: {job.get('title', '')}
Company: {job.get('company', '')}
Location: {job.get('location', '')}
Description: {job.get('description', '')[:600]}

FULL RESUME TEXT (for evidence grounding):
\"\"\"
{resume_text[:2000]}
\"\"\"

RULES:
1. Address the letter to the hiring manager at the company.
2. Reference the specific job title and company name.
3. Highlight skills and experience from the resume that match the job requirements.
4. Mention specific projects or achievements that are relevant.
5. Keep it professional and concise (3-4 paragraphs).
6. Do NOT invent skills, experience, or achievements not in the resume.
7. Use the candidate's actual name from the profile.
8. Express enthusiasm for the role and company.
9. Close with a professional sign-off.

Return ONLY this JSON (no markdown, no extra text):
{{
  "cover_letter": "<the full cover letter text>",
  "key_highlights": ["<2-3 specific resume points referenced in the letter>"]
}}"""


@app.post("/application/cover-letter")
async def generate_cover_letter(
    file: UploadFile = File(...),
    job: str = Form(...),
):
    """
    Generate a tailored cover letter for a specific job.
    - file: resume PDF
    - job: JSON string of the job object
    """
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    try:
        job_data = json.loads(job)
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="'job' must be a valid JSON object string.")

    resume_text, _ = _extract_pdf_text(contents)

    # Extract profile first
    try:
        profile_prompt = _build_enhanced_resume_prompt(resume_text)
        profile = call_ai_json(profile_prompt, max_tokens=1600)
        if not isinstance(profile, dict):
            profile = {"name": "Not specified"}
    except HTTPException:
        raise
    except Exception:
        profile = {"name": "Not specified"}

    # Generate cover letter
    try:
        cl_prompt = _build_cover_letter_prompt(profile, job_data, resume_text)
        cl_result = call_ai_json(cl_prompt, max_tokens=1400)
        if not isinstance(cl_result, dict):
            raise ValueError("AI cover letter response was not a JSON object")
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Cover letter generation failed: {type(e).__name__}: {str(e)[:200]}")

    return {
        "cover_letter": str(cl_result.get("cover_letter", "")),
        "key_highlights": _safe_str_list(cl_result.get("key_highlights")),
        "candidate_name": profile.get("name", "Not specified"),
        "job_title": job_data.get("title", ""),
        "company": job_data.get("company", ""),
    }


def _build_application_prep_prompt(
    candidate_profile: dict,
    job: dict,
    resume_text: str
) -> str:
    """Prepare application data: map resume to common form fields, generate answers."""
    return f"""You are an AI application assistant. Help prepare a job application.

CANDIDATE PROFILE:
{json.dumps(candidate_profile, indent=2)}

JOB DETAILS:
Title: {job.get('title', '')}
Company: {job.get('company', '')}
Location: {job.get('location', '')}
Description: {job.get('description', '')[:600]}

RESUME TEXT:
\"\"\"
{resume_text[:2000]}
\"\"\"

TASK:
1. Map the candidate's information to common application form fields.
2. Generate answers for common application questions using ONLY resume evidence.
3. Identify any information gaps that the user might need to fill manually.

Return ONLY this JSON (no markdown, no extra text):
{{
  "form_fields": {{
    "full_name": "<from resume>",
    "email": "<from resume>",
    "phone": "<from resume>",
    "location": "<from resume>",
    "education": "<highest degree, institution, year>",
    "experience_years": "<years or 'Fresher'>",
    "current_role": "<most recent role or 'Student'>",
    "linkedin": "<or Not specified>",
    "portfolio": "<or Not specified>",
    "github": "<or Not specified>"
  }},
  "application_answers": {{
    "why_this_company": "<2-3 sentences: why the candidate wants to work at this company, grounded in resume>",
    "why_this_role": "<2-3 sentences: why the candidate is suited for this specific role>",
    "relevant_experience": "<2-3 sentences: most relevant experience from resume>",
    "key_strengths": "<2-3 sentences: strengths most relevant to this job>"
  }},
  "information_gaps": ["<list of fields that could not be filled from resume, e.g. 'LinkedIn URL', 'Portfolio URL'>"],
  "application_url": "<the job's redirect_url if available, otherwise empty string>"
}}"""


@app.post("/application/prepare")
async def prepare_application(
    file: UploadFile = File(...),
    job: str = Form(...),
    candidate_user: str = Form("{}"),
):
    """
    Prepare a job application:
    - Maps resume info to form fields
    - Generates answers for common questions
    - Identifies information gaps
    - Does NOT submit the application
    """
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    try:
        job_data = json.loads(job)
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="'job' must be a valid JSON object string.")

    resume_text, _ = _extract_pdf_text(contents)

    # Extract profile
    try:
        profile_prompt = _build_enhanced_resume_prompt(resume_text)
        profile = call_ai_json(profile_prompt, max_tokens=1600)
        if not isinstance(profile, dict):
            profile = {"name": "Not specified"}
    except HTTPException:
        raise
    except Exception:
        profile = {"name": "Not specified"}

    # Prepare application
    try:
        prep_prompt = _build_application_prep_prompt(profile, job_data, resume_text)
        prep_result = call_ai_json(prep_prompt, max_tokens=1500)
        if not isinstance(prep_result, dict):
            raise ValueError("AI application response was not a JSON object")
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Application preparation failed: {type(e).__name__}: {str(e)[:200]}")

    # Include the job's redirect URL for the frontend to open
    app_url = job_data.get("redirect_url", "") or prep_result.get("form_fields", {}).get("application_url", "")

    form_fields = prep_result.get("form_fields", {})
    application_answers = prep_result.get("application_answers", {})
    if not isinstance(form_fields, dict):
        form_fields = {}
    if not isinstance(application_answers, dict):
        application_answers = {}

    try:
        candidate_user_data = json.loads(candidate_user or "{}")
    except (json.JSONDecodeError, ValueError):
        candidate_user_data = {}
    _apply_candidate_user_override(profile, form_fields, candidate_user_data)

    return {
        "candidate_name": str(profile.get("name", "Not specified")),
        "candidate_profile": profile,
        "job_title": str(job_data.get("title", "")),
        "company": str(job_data.get("company", "")),
        "form_fields": {str(k): str(v) for k, v in form_fields.items() if isinstance(v, (str, int, float))},
        "application_answers": {str(k): str(v) for k, v in application_answers.items() if isinstance(v, (str, int, float))},
        "information_gaps": _safe_str_list(prep_result.get("information_gaps")),
        "application_url": app_url,
        "can_auto_submit": False,  # We never auto-submit
        "requires_manual_completion": bool(prep_result.get("information_gaps", [])),
    }


# ============================================================
#  FEATURE 5B — GUARDED BROWSER APPLICATION AGENT
#
#  Playwright handles common forms only. CAPTCHA, login, MFA, anti-bot
#  challenges, ambiguous controls, missing values, and unclear outcomes stop
#  the agent; no protection is bypassed and submit always requires confirm=true.
# ============================================================

_AGENT_TTL = 30 * 60
_AGENT_MAX_SESSIONS = 8
_agent_sessions = {}
_agent_lock = threading.Lock()


@dataclass
class BrowserApplicationSession:
    session_id: str
    job: dict
    prepared: dict
    profile: dict
    resume_path: str
    worker: object
    playwright: object = None
    browser: object = None
    context: object = None
    page: object = None
    fields: list = field(default_factory=list)
    mapped_fields: list = field(default_factory=list)
    missing_fields: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    status: str = "starting"
    created_at: float = field(default_factory=time.monotonic)


def _agent_url(url: str) -> str:
    parsed = urllib.parse.urlparse(str(url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="The application URL must be a valid http(s) URL.")
    return parsed.geturl()


def _is_disallowed_verification_url(url: str) -> bool:
    """Return True if URL is an Adzuna search URL, AIVA dashboard URL, or invalid."""
    raw = str(url or "").strip()
    if not raw:
        return True
    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return True
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return True
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    query = urllib.parse.parse_qs(parsed.query or "")
    if host in {"localhost", "127.0.0.1", "::1"}:
        return True
    if "adzuna." in host:
        if path.startswith("/search") or "/jobs/search" in path:
            return True
        if any(k in query for k in ("q", "what", "where")):
            return True
    return False


def _select_safe_verification_url(*candidates: str) -> str:
    for candidate in candidates:
        cleaned = str(candidate or "").strip()
        if cleaned and not _is_disallowed_verification_url(cleaned):
            return cleaned
    return ""


_PLACEHOLDER_PROFILE_VALUES = {
    "not specified", "n/a", "na", "none", "null", "unknown", "unavailable", "-", "--",
}


def _clean_profile_str(value) -> str:
    if value in (None, "", [], {}):
        return ""
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    text = text.strip()
    if text.lower() in _PLACEHOLDER_PROFILE_VALUES:
        return ""
    return text


def _apply_candidate_user_override(profile: dict, form_fields: dict, candidate_user: dict) -> None:
    """Ensure the currently logged-in candidate's identity takes precedence over stale/other-person PDF data."""
    if not isinstance(candidate_user, dict):
        return
    user_email = _clean_profile_str(candidate_user.get("email"))
    user_name = _clean_profile_str(candidate_user.get("name"))
    if user_email:
        if isinstance(profile, dict):
            profile["email"] = user_email
        if isinstance(form_fields, dict):
            form_fields["email"] = user_email
    if user_name:
        if isinstance(profile, dict):
            profile["name"] = user_name
        if isinstance(form_fields, dict):
            form_fields["full_name"] = user_name


def _agent_profile_value(profile: dict, prepared: dict, *keys: str) -> str:
    form_fields = prepared.get("form_fields", {}) if isinstance(prepared, dict) else {}
    if not isinstance(form_fields, dict):
        form_fields = {}
    for key in keys:
        for source in (profile, form_fields):
            cleaned = _clean_profile_str(source.get(key))
            if cleaned:
                return cleaned
    return ""


def _agent_name_parts(profile: dict, prepared: dict) -> tuple[str, str, str]:
    full = _agent_profile_value(profile, prepared, "full_name", "name", "candidate_name")
    parts = full.split()
    return full, (parts[0] if parts else ""), (" ".join(parts[1:]) if len(parts) > 1 else "")


def _agent_hint(field_data: dict) -> str:
    return stdlib_re.sub(
        r"\s+", " ",
        " ".join(str(field_data.get(key, "") or "") for key in
                  ("label", "name", "placeholder", "aria_label", "context")),
    ).strip().lower()


def _agent_answer(question: str, answers: dict) -> str:
    if not isinstance(answers, dict):
        return ""
    words = set(stdlib_re.sub(r"[^a-z0-9]+", " ", question.lower()).split())
    best, score = "", 0
    for key, value in answers.items():
        key_words = set(stdlib_re.sub(r"[^a-z0-9]+", " ", str(key).lower()).split())
        current = len(words & key_words)
        if str(key).lower().replace("_", " ") in question.lower():
            current += 3
        if current > score and value not in (None, ""):
            best, score = str(value), current
    return best


def _map_agent_field(field_data: dict, profile: dict, prepared: dict) -> tuple[str, str, str]:
    hint = _agent_hint(field_data)
    input_type = str(field_data.get("input_type", "")).lower()
    if input_type == "file" or hint in {"resume", "cv"} or "resume upload" in hint:
        return "__RESUME_UPLOAD__", "uploaded_resume", ""
    full, first, last = _agent_name_parts(profile, prepared)
    values = {
        "full_name": full,
        "first_name": first,
        "last_name": last,
        "email": _agent_profile_value(profile, prepared, "email"),
        "phone": _agent_profile_value(profile, prepared, "phone", "mobile"),
        "location": _agent_profile_value(profile, prepared, "location", "city"),
        "linkedin": _agent_profile_value(profile, prepared, "linkedin", "linkedin_url"),
        "github": _agent_profile_value(profile, prepared, "github", "github_url"),
        "portfolio": _agent_profile_value(profile, prepared, "portfolio", "portfolio_url"),
        "university": _agent_profile_value(profile, prepared, "university", "college", "institution"),
        "degree": _agent_profile_value(profile, prepared, "degree"),
        "graduation_year": _agent_profile_value(profile, prepared, "graduation_year", "year"),
        "experience_years": _agent_profile_value(profile, prepared, "experience_years"),
        "current_role": _agent_profile_value(profile, prepared, "current_role"),
    }
    patterns = [
        ("email", r"\be[- ]?mail\b"), ("phone", r"\b(phone|mobile|telephone|cell)\b"),
        ("linkedin", r"\blinked[\s-]?in\b"), ("github", r"\bgithub\b"),
        ("portfolio", r"\b(portfolio|personal website|website)\b"),
        ("first_name", r"\b(first|given)\s+name\b"), ("last_name", r"\b(last|family|sur)\s*name\b"),
        ("full_name", r"\b(full|legal|your)\s+name\b"),
        ("university", r"\b(university|college|school|institution)\b"),
        ("degree", r"\b(degree|qualification)\b"),
        ("graduation_year", r"\b(graduat|passing|completion).{0,20}\byear\b"),
        ("experience_years", r"\b(years?|months?)\s+(of\s+)?experience\b"),
        ("current_role", r"\b(current|present)\s+(role|title|position)\b"),
        ("location", r"\b(city|location|address|country|state)\b"),
    ]
    for key, pattern in patterns:
        if stdlib_re.search(pattern, hint):
            value = values[key]
            return value, f"candidate_profile.{key}", "" if value else "Missing from candidate profile"
    answer = _agent_answer(hint, prepared.get("application_answers", {}))
    if answer:
        return answer, "prepared_application_answer", ""
    return "", "", "Required field could not be determined from the candidate profile" if field_data.get("required") else "Optional field not mapped"


async def _agent_extract_fields(page) -> list:
    return await page.evaluate("""() => Array.from(document.querySelectorAll('input,textarea,select')).map((el,i) => {
      const id = `placement-agent-field-${i}`; el.setAttribute('data-placement-agent-field', id);
      const label = el.labels?.length ? Array.from(el.labels).map(x => x.innerText || x.textContent || '').join(' ') : '';
      const parent = el.closest('label,fieldset,.form-group,[role="group"]') || el.parentElement;
      return {field_id:id, selector:`[data-placement-agent-field="${id}"]`, tag:el.tagName.toLowerCase(),
        input_type:(el.getAttribute('type') || el.tagName).toLowerCase(), label:label.trim(),
        name:el.getAttribute('name') || '', placeholder:el.getAttribute('placeholder') || '',
        aria_label:el.getAttribute('aria-label') || '', context:(parent?.innerText || '').replace(/\\s+/g,' ').trim().slice(0,220),
        required:el.required || el.getAttribute('aria-required') === 'true',
        options:el.tagName.toLowerCase() === 'select' ? Array.from(el.options).map(x => ({label:x.textContent.trim(),value:x.value})) : [],
        value:el.value || ''};
    }).filter(x => !['hidden','submit','button','reset'].includes(x.input_type))""")


async def _agent_blockers(page) -> list:
    try:
        body = (await page.locator("body").inner_text(timeout=5000))[:16000].lower()
    except Exception:
        body = ""
    text = f"{(await page.title()).lower()} {page.url.lower()} {body}"
    warnings = []
    if await page.locator('input[type="password"]').count():
        warnings.append("Login is required before the application form can be accessed.")
    for pattern, message in [
        (r"recaptcha|g-recaptcha|hcaptcha|captcha", "CAPTCHA detected; complete it manually."),
        (r"multi-factor|two-factor|one-time password|\botp\b|verification code", "MFA/OTP verification detected; complete it manually."),
        (r"access denied|automated access|unusual traffic|robot check|anti[- ]bot", "The website is blocking automated access."),
    ]:
        if stdlib_re.search(pattern, text):
            warnings.append(message)
    if stdlib_re.search(r"\b(sign in|log in|login)\b", f"{(await page.title()).lower()} {body}") and not await page.locator("input,textarea,select").count():
        warnings.append("The application page requires a login before a form is available.")
    return list(dict.fromkeys(warnings))


async def _agent_fill_field(page, field_data: dict, value: str) -> tuple[bool, str]:
    locator = page.locator(field_data["selector"]).first
    try:
        kind = field_data.get("input_type", "").lower()
        if kind == "file":
            await locator.set_input_files(value)
            ok = await locator.evaluate("(el) => !!(el.files && el.files.length)")
            return bool(ok), "uploaded" if ok else "upload could not be verified"
        if field_data.get("tag") == "select":
            chosen = next((x for x in field_data.get("options", []) if x.get("value") == value), None)
            if not chosen:
                chosen = next((x for x in field_data.get("options", []) if value.lower() in str(x.get("label", "")).lower()), None)
            if chosen:
                await locator.select_option(chosen.get("value", ""))
                return True, "selected"
            return False, "no matching dropdown option"
        if kind in {"checkbox", "radio"}:
            if value.lower() in {"true", "yes", "1", "on"}:
                await locator.check()
                return True, "checked"
            return False, "requires an explicit user choice"
        await locator.fill(str(value))
        return True, "filled"
    except Exception as exc:
        return False, f"could not fill field: {type(exc).__name__}"


def _agent_sync_extract_fields(page) -> list:
    return page.evaluate("""() => Array.from(document.querySelectorAll('input,textarea,select')).map((el,i) => {
      const id = `placement-agent-field-${i}`; el.setAttribute('data-placement-agent-field', id);
      const label = el.labels?.length ? Array.from(el.labels).map(x => x.innerText || x.textContent || '').join(' ') : '';
      const parent = el.closest('label,fieldset,.form-group,[role="group"]') || el.parentElement;
      return {field_id:id, selector:`[data-placement-agent-field="${id}"]`, tag:el.tagName.toLowerCase(),
        input_type:(el.getAttribute('type') || el.tagName).toLowerCase(), label:label.trim(),
        name:el.getAttribute('name') || '', placeholder:el.getAttribute('placeholder') || '',
        aria_label:el.getAttribute('aria-label') || '', context:(parent?.innerText || '').replace(/\\s+/g,' ').trim().slice(0,220),
        required:el.required || el.getAttribute('aria-required') === 'true',
        options:el.tagName.toLowerCase() === 'select' ? Array.from(el.options).map(x => ({label:x.textContent.trim(),value:x.value})) : [],
        value:el.value || ''};
    }).filter(x => !['hidden','submit','button','reset','search'].includes(x.input_type))""")


def _agent_sync_blockers(page) -> list:
    try:
        body = page.locator("body").inner_text(timeout=5000)[:16000].lower()
    except Exception:
        body = ""
    title = page.title().lower()
    text = f"{title} {page.url.lower()} {body}"
    warnings = []
    if page.locator('input[type="password"]').count():
        warnings.append("Login is required before the application form can be accessed.")
    for pattern, message in [
        (r"recaptcha|g-recaptcha|hcaptcha|captcha", "CAPTCHA detected; complete it manually."),
        (r"multi-factor|two-factor|one-time password|\botp\b|verification code", "MFA/OTP verification detected; complete it manually."),
        (r"access denied|automated access|unusual traffic|robot check|anti[- ]bot", "The website is blocking automated access."),
    ]:
        if stdlib_re.search(pattern, text):
            warnings.append(message)
    if stdlib_re.search(r"\b(sign in|log in|login)\b", f"{title} {body}") and not page.locator("input,textarea,select").count():
        warnings.append("The application page requires a login before a form is available.")
    return list(dict.fromkeys(warnings))


def _agent_sync_fill_field(page, field_data: dict, value: str) -> tuple[bool, str]:
    locator = page.locator(field_data["selector"]).first
    try:
        kind = field_data.get("input_type", "").lower()
        if kind == "file":
            locator.set_input_files(value)
            ok = locator.evaluate("(el) => !!(el.files && el.files.length)")
            return bool(ok), "uploaded" if ok else "upload could not be verified"
        if field_data.get("tag") == "select":
            chosen = next((x for x in field_data.get("options", []) if x.get("value") == value), None)
            if not chosen:
                chosen = next((x for x in field_data.get("options", []) if value.lower() in str(x.get("label", "")).lower()), None)
            if chosen:
                locator.select_option(chosen.get("value", ""))
                return True, "selected"
            return False, "no matching dropdown option"
        if kind in {"checkbox", "radio"}:
            if value.lower() in {"true", "yes", "1", "on"}:
                locator.check()
                return True, "checked"
            return False, "requires an explicit user choice"
        locator.fill(str(value))
        return True, "filled"
    except Exception as exc:
        return False, f"could not fill field: {type(exc).__name__}"


def _agent_missing_items(mapped_fields: list) -> list:
    return [{
        "field_id": item["field_id"],
        "label": item.get("label") or item.get("name") or item.get("placeholder") or "Required field",
        "reason": item.get("missing_reason") or "Required field needs your input",
    } for item in mapped_fields if item.get("required") and (
        not item.get("value") or item.get("fill_status", "").startswith(("could not", "requires"))
    )]


class BrowserApplicationWorker:
    """Owns Playwright and its browser on one dedicated thread.

    Windows' default asyncio event loop cannot spawn Playwright's driver
    subprocess. The sync API is safe here because every Playwright operation,
    including launch and cleanup, is serialized on this worker thread.
    """
    def __init__(self, app_url, job, prepared, profile, resume_path):
        self.app_url, self.job, self.prepared = app_url, job, prepared
        self.profile, self.resume_path = profile, resume_path
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="placementai-playwright")
        self.pw = self.browser = self.context = self.page = None
        self.fields, self.mapped_fields, self.warnings = [], [], []
        self.original_app_url = _select_safe_verification_url(app_url)
        self.external_application_url = self.original_app_url
        self.current_url = self.original_app_url or app_url
        self.status, self.closed = "starting", False
        self.submit_attempted = False

    async def call(self, method, *args):
        loop = asyncio.get_running_loop()
        fn = getattr(self, method)
        return await loop.run_in_executor(self.executor, lambda: fn(*args))

    def start(self):
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(headless=True)
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.page.goto(self.app_url, wait_until="domcontentloaded", timeout=30000)
        self.page.wait_for_timeout(500)
        landed_url = self.page.url
        safe_landed = _select_safe_verification_url(landed_url, self.original_app_url)
        if safe_landed:
            self.external_application_url = safe_landed
        self.current_url = self.external_application_url
        if _is_disallowed_verification_url(landed_url):
            self.warnings.append(
                "This listing redirected to a job search page instead of an application form. Open the original job listing manually."
            )
        self.fields = _agent_sync_extract_fields(self.page)
        self.warnings = _agent_sync_blockers(self.page)
        for original in self.fields:
            value, source, reason = _map_agent_field(original, self.profile, self.prepared)
            item = dict(original)
            item.update(value=value, source=source, missing_reason=reason)
            self.mapped_fields.append(item)
        if self.warnings:
            self.status = "blocked"
        elif not self.fields:
            self.status = "form_not_detected"
            self.warnings.append("No standard application form fields were detected.")
        else:
            self.status = "ready"
            for item in self.mapped_fields:
                value = item.get("value", "")
                if value:
                    item["fill_status"] = _agent_sync_fill_field(
                        self.page, item, self.resume_path if value == "__RESUME_UPLOAD__" else value
                    )[1]
            if _agent_missing_items(self.mapped_fields):
                self.status = "needs_user_input"
        return self.state()

    def state(self):
        return {
            "fields": self.fields, "mapped_fields": self.mapped_fields,
            "missing_fields": _agent_missing_items(self.mapped_fields),
            "warnings": list(dict.fromkeys(self.warnings)), "status": self.status,
            "url": self.current_url,
        }

    def _find_submit_control(self):
        locator = self.page.locator(
            'button[type="submit"],input[type="submit"],button:has-text("Submit Application"),button:has-text("Submit")'
        )
        total = locator.count()
        if total == 0:
            return None
        if total == 1:
            return locator.first
        visible = []
        for idx in range(total):
            candidate = locator.nth(idx)
            try:
                if candidate.is_visible():
                    visible.append(candidate)
            except Exception:
                continue
        return visible[0] if len(visible) == 1 else None

    def _read_page_signals(self) -> tuple[str, str]:
        url = ""
        body = ""
        try:
            url = self.page.url or ""
        except Exception:
            url = self.current_url or ""
        try:
            body = self.page.locator("body").inner_text(timeout=3000)[:16000].lower()
        except Exception:
            body = ""
        return url, body

    def _detect_submission_outcome(self, pre_submit_url: str) -> tuple[str, str, str]:
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=8000)
        except PlaywrightTimeoutError:
            pass
        except Exception:
            pass

        success_re = stdlib_re.compile(
            r"application (was |has been )?submitted|thank you( for applying)?|thanks for applying|"
            r"application received|we have received your application|confirmation number|"
            r"successfully applied|you have applied"
        )
        success_url_re = stdlib_re.compile(
            r"/(thank[-_]?you|confirmation|submitted|success|application[-_]?received)\b"
        )
        error_re = stdlib_re.compile(
            r"application failed|could not submit|submission error|unable to submit|"
            r"please fix the following|please enter a valid|this field is required"
        )

        deadline = time.monotonic() + 12.0
        preserved_url = _select_safe_verification_url(
            self.external_application_url,
            self.original_app_url,
            pre_submit_url,
        )
        while True:
            url, body = self._read_page_signals()
            url_is_disallowed = bool(url and _is_disallowed_verification_url(url))

            try:
                blockers = _agent_sync_blockers(self.page)
            except Exception:
                blockers = []
            if blockers:
                self.warnings.extend(blockers)
                return (
                    "Manual Verification Required",
                    f"Submission paused for manual verification: {blockers[0]}",
                    preserved_url,
                )

            if url_is_disallowed:
                return (
                    "Submitted - Verification Required",
                    "The page navigated to a search results page instead of an application confirmation. Verify the application manually on the original external application page.",
                    preserved_url,
                )

            if body and error_re.search(body):
                return "Failed", "The external site reported a submission error.", preserved_url

            if success_re.search(body) or (url and url != pre_submit_url and success_url_re.search(url.lower())):
                confirmed_url = _select_safe_verification_url(url, preserved_url)
                return "Submitted", "Submission success was detected.", confirmed_url

            if time.monotonic() >= deadline:
                break
            try:
                self.page.wait_for_timeout(500)
            except Exception:
                break

        return (
            "Submitted - Verification Required",
            "The submit action was sent, but the external page did not finish responding or show a clear confirmation. Verify the application manually before re-applying.",
            preserved_url,
        )

    def submit(self, values):
        if self.submit_attempted:
            return {
                "error": "Submission was already attempted for this session. Verify the application manually instead of retrying.",
                "already_attempted": True,
            }
        if self.warnings:
            return {"error": "Manual intervention is required before submission."}
        for item in self.mapped_fields:
            if item.get("field_id") in values:
                item["value"], item["source"] = str(values[item["field_id"]]), "user_review"
                item["fill_status"] = _agent_sync_fill_field(self.page, item, item["value"])[1]
        missing = _agent_missing_items(self.mapped_fields)
        if missing:
            self.status = "needs_user_input"
            return {"error": "Required fields are still missing.", "missing_fields": missing}

        post_fill_blockers = _agent_sync_blockers(self.page)
        if post_fill_blockers:
            self.warnings.extend(post_fill_blockers)
            self.status = "blocked"
            return {"error": "Manual intervention is required before submission."}

        submit_control = self._find_submit_control()
        if submit_control is None:
            self.warnings.append("The final submit control was ambiguous or unavailable; submit manually.")
            return {"error": "The final submit control was ambiguous or unavailable. Continue manually."}

        pre_submit_url = self.page.url
        self.submit_attempted = True
        try:
            submit_control.click(timeout=15000)
        except PlaywrightTimeoutError:
            url = _select_safe_verification_url(
                self.external_application_url,
                self.original_app_url,
                pre_submit_url,
            )
            self.status = "Submitted - Verification Required"
            return {
                "status": self.status,
                "message": "The external page did not finish responding after clicking submit. Verify the application manually before re-applying.",
                "url": url,
                "missing_fields": [],
                "fields": self.mapped_fields,
            }

        status, message, url = self._detect_submission_outcome(pre_submit_url)
        safe_url = _select_safe_verification_url(
            url,
            self.external_application_url,
            self.original_app_url,
        )
        self.status = status
        return {"status": status, "message": message, "url": safe_url, "missing_fields": [], "fields": self.mapped_fields}

    def close(self):
        if self.closed:
            return
        self.closed = True
        for resource, method in ((self.context, "close"), (self.browser, "close"), (self.pw, "stop")):
            if resource:
                try:
                    getattr(resource, method)()
                except Exception:
                    pass


async def _agent_refresh_missing(session: BrowserApplicationSession):
    session.missing_fields = _agent_missing_items(session.mapped_fields)


def _agent_review(session: BrowserApplicationSession) -> dict:
    state = session.worker.state()
    session.fields = state["fields"]
    session.mapped_fields = state["mapped_fields"]
    session.missing_fields = state["missing_fields"]
    session.warnings = state["warnings"]
    session.status = state["status"]
    return {
        "session_id": session.session_id, "status": session.status, "job": session.job,
        "external_url": state["url"], "form_detected": bool(session.fields),
        "fields": [{key: item.get(key, "") for key in
                    ("field_id", "label", "input_type", "required", "value", "source", "fill_status")}
                   for item in session.mapped_fields],
        "missing_fields": session.missing_fields, "warnings": list(dict.fromkeys(session.warnings)),
        "can_submit": session.status == "ready" and not session.missing_fields,
        "requires_manual_intervention": bool(session.warnings or session.missing_fields),
    }


async def _agent_get(session_id: str) -> BrowserApplicationSession:
    with _agent_lock:
        session = _agent_sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Application agent session not found or expired.")
    if time.monotonic() - session.created_at > _AGENT_TTL:
        await _agent_close(session_id)
        raise HTTPException(status_code=404, detail="Application agent session expired.")
    return session


async def _agent_close(session_id: str):
    with _agent_lock:
        session = _agent_sessions.pop(session_id, None)
    if not session:
        return
    try:
        await session.worker.call("close")
    except Exception:
        pass
    try:
        session.worker.executor.shutdown(wait=True, cancel_futures=True)
    except Exception:
        pass
    try:
        os.remove(session.resume_path)
    except OSError:
        pass


class ApplicationAgentSubmit(BaseModel):
    confirm: bool = False
    values: Dict[str, str] = {}


@app.post("/application/agent/start")
async def start_application_agent(
    file: UploadFile = File(...),
    job: str = Form(...),
    prepared: str = Form("{}"),
    candidate_user: str = Form("{}"),
):
    if not PLAYWRIGHT_AVAILABLE:
        print(f"[BrowserAgent] Playwright unavailable in {sys.executable}: {_PLAYWRIGHT_IMPORT_ERROR}")
        raise HTTPException(status_code=503, detail="Browser automation is unavailable. Install backend requirements and run `python -m playwright install chromium`, then retry.")
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")
    try:
        job_data, prepared_data = json.loads(job), json.loads(prepared or "{}")
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="'job' and 'prepared' must be valid JSON.")
    if not isinstance(job_data, dict) or not isinstance(prepared_data, dict):
        raise HTTPException(status_code=400, detail="'job' and 'prepared' must be JSON objects.")
    app_url = _agent_url(job_data.get("redirect_url") or prepared_data.get("application_url"))
    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")
    with _agent_lock:
        if len(_agent_sessions) >= _AGENT_MAX_SESSIONS:
            raise HTTPException(status_code=429, detail="Too many active browser sessions. Close one and retry.")
    profile = prepared_data.get("candidate_profile", {})
    if not isinstance(profile, dict):
        profile = {}
    else:
        profile = dict(profile)
    form_fields = prepared_data.get("form_fields", {})
    if not isinstance(form_fields, dict):
        form_fields = {}
    else:
        form_fields = dict(form_fields)
    prepared_data["form_fields"] = form_fields
    try:
        candidate_user_data = json.loads(candidate_user or "{}")
    except (json.JSONDecodeError, ValueError):
        candidate_user_data = {}
    _apply_candidate_user_override(profile, form_fields, candidate_user_data)
    prepared_data["candidate_profile"] = profile
    handle = tempfile.NamedTemporaryFile(prefix="placementai-resume-", suffix=".pdf", delete=False)
    handle.write(contents); handle.close()
    worker = BrowserApplicationWorker(app_url, job_data, prepared_data, profile, handle.name)
    try:
        state = await worker.call("start")
        session = BrowserApplicationSession(uuid.uuid4().hex, job_data, prepared_data, profile, handle.name, worker)
        session.fields, session.mapped_fields = state["fields"], state["mapped_fields"]
        session.warnings, session.status = state["warnings"], state["status"]
        session.missing_fields = state["missing_fields"]
        with _agent_lock:
            _agent_sessions[session.session_id] = session
        return _agent_review(session)
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[BrowserAgent] Browser launch/start failed in {sys.executable}: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        try:
            await worker.call("close")
            worker.executor.shutdown(wait=True, cancel_futures=True)
        except Exception:
            pass
        try: os.remove(handle.name)
        except OSError: pass
        if "executable doesn't exist" in str(exc).lower():
            raise HTTPException(
                status_code=503,
                detail="Chromium browser executable is missing in the backend environment. Run `python -m playwright install chromium` in backend/.venv and retry.",
            )
        raise HTTPException(status_code=502, detail=f"Could not open the application page: {type(exc).__name__}. Try completing it manually.")


def _agent_application_record(session: BrowserApplicationSession, status: str, result: str, url: str) -> dict:
    job, prepared = session.job, session.prepared
    return {
        "job_title": str(job.get("title", "")), "company": str(job.get("company", "")),
        "job_url": str(job.get("redirect_url", "") or url), "job_id": str(job.get("job_id", job.get("id", ""))),
        "location": str(job.get("location", "")), "match_score": int(job.get("match_score", 0) or 0),
        "matched_skills": _safe_str_list(job.get("matched_skills")), "missing_skills": _safe_str_list(job.get("missing_skills")),
        "experience_match": str(job.get("experience_match", "")), "match_summary": str(job.get("match_summary", "")),
        "cover_letter": str(prepared.get("cover_letter", "")), "application_answers": prepared.get("application_answers", {}),
        "status": status, "current_stage": status, "submission_status": status, "submission_result": result,
        "verification_url": url, "resume_used": True, "resume_filename": str(prepared.get("resume_filename", "uploaded-resume.pdf")),
        "missing_information": session.missing_fields, "submitted_at": datetime.datetime.now().isoformat(),
    }


@app.get("/application/agent/{session_id}")
async def application_agent_review(session_id: str):
    return _agent_review(await _agent_get(session_id))


@app.post("/application/agent/{session_id}/submit")
async def application_agent_submit(session_id: str, request: ApplicationAgentSubmit):
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required before submission.")
    session = await _agent_get(session_id)
    if getattr(session.worker, "submit_attempted", False):
        raise HTTPException(
            status_code=409,
            detail="Submission was already attempted for this session. Verify the application manually instead of retrying.",
        )
    if session.warnings:
        raise HTTPException(status_code=409, detail="Manual intervention is required before submission.")
    try:
        result = await session.worker.call("submit", request.values)
        if result.get("error"):
            if result.get("missing_fields"):
                session.missing_fields = result["missing_fields"]
                session.status = "needs_user_input"
            else:
                session.warnings.append(result["error"])
            raise HTTPException(status_code=409, detail=result["error"])
        status, message, url = result["status"], result["message"], result["url"]
        safe_url = _select_safe_verification_url(
            url,
            getattr(session.worker, "external_application_url", ""),
            getattr(session.worker, "original_app_url", ""),
            session.job.get("redirect_url", ""),
            session.prepared.get("application_url", ""),
        )
        session.status = status
        session.mapped_fields = result.get("fields", session.mapped_fields)
        session.missing_fields = result.get("missing_fields", [])
        record = _agent_application_record(session, status, message, safe_url)
        response = {
            "session_id": session.session_id,
            "status": status,
            "message": message,
            "application": record,
            "verification_url": safe_url,
        }
        await _agent_close(session_id)
        return response
    except PlaywrightTimeoutError:
        if getattr(session.worker, "submit_attempted", False):
            await _agent_close(session_id)
        raise HTTPException(status_code=502, detail="The external page did not finish responding. Verify the application manually.")
    except HTTPException:
        raise
    except Exception as exc:
        if getattr(session.worker, "submit_attempted", False):
            await _agent_close(session_id)
        raise HTTPException(status_code=502, detail=f"Submission could not be verified: {type(exc).__name__}.")


@app.post("/application/agent/{session_id}/continue-manually")
async def application_agent_continue_manually(session_id: str):
    session = await _agent_get(session_id)
    result = {"external_url": session.worker.state()["url"], "message": "Automation paused. Complete the application manually."}
    await _agent_close(session_id)
    return result


# ============================================================
#  FEATURE 6 — APPLICATION TRACKING
#  JSON file-based storage (no new DB dependency)
#
#  POST   /applications          — Create/save an application
#  GET    /applications          — List all applications
#  GET    /applications/{app_id} — Get one application
#  PATCH  /applications/{app_id} — Update status
#  DELETE /applications/{app_id} — Delete an application
# ============================================================

_APPLICATIONS_DIR = os.path.join(os.path.dirname(__file__), "data", "applications")
os.makedirs(_APPLICATIONS_DIR, exist_ok=True)


def _app_file_path(app_id: str) -> str:
    # Sanitize app_id to prevent path traversal
    safe_id = stdlib_re.sub(r'[^a-zA-Z0-9_\-]', '', app_id)
    return os.path.join(_APPLICATIONS_DIR, f"{safe_id}.json")


def _load_applications() -> list:
    """Load all applications from JSON files."""
    apps = []
    for fname in os.listdir(_APPLICATIONS_DIR):
        if fname.endswith(".json"):
            try:
                with open(os.path.join(_APPLICATIONS_DIR, fname), "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        apps.append(loaded)
            except Exception:
                continue
    # Sort by date_applied descending
    apps.sort(key=lambda a: a.get("date_applied", a.get("date_found", "")), reverse=True)
    return apps


def _save_application(app_data: dict) -> str:
    """Save an application to a JSON file. Returns app_id."""
    app_id = app_data.get("app_id", "")
    if not app_id:
        # Generate unique ID
        raw = f"{app_data.get('job_url', '')}{app_data.get('company', '')}{app_data.get('job_title', '')}{datetime.datetime.now().isoformat()}"
        app_id = hashlib.md5(raw.encode()).hexdigest()[:16]
        app_data["app_id"] = app_id

    filepath = _app_file_path(app_id)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(app_data, f, indent=2, default=str)
    return app_id


_VALID_OUTCOMES = ("Awaiting response", "Shortlisted", "Rejected")
_USERS_FILE = os.path.join(os.path.dirname(__file__), "data", "users.json")
_AUTH_SECRET_FILE = os.path.join(os.path.dirname(__file__), "data", ".auth_secret")
_AUTH_TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60
_auth_lock = threading.Lock()


def _get_auth_secret() -> bytes:
    env_secret = os.environ.get("AIVA_AUTH_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    os.makedirs(os.path.dirname(_AUTH_SECRET_FILE), exist_ok=True)
    if os.path.exists(_AUTH_SECRET_FILE):
        try:
            with open(_AUTH_SECRET_FILE, "r", encoding="utf-8") as f:
                existing = f.read().strip()
                if existing:
                    return existing.encode("utf-8")
        except OSError:
            pass
    generated = secrets.token_hex(32)
    try:
        with open(_AUTH_SECRET_FILE, "w", encoding="utf-8") as f:
            f.write(generated)
    except OSError:
        pass
    return generated.encode("utf-8")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _issue_auth_token(user: dict) -> str:
    now = int(time.time())
    payload = {
        "sub": str(user["id"]),
        "email": str(user.get("email", "")),
        "name": str(user.get("name", "")),
        "is_demo": bool(user.get("is_demo", False)),
        "iat": now,
        "exp": now + _AUTH_TOKEN_TTL_SECONDS,
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_get_auth_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def _verify_auth_token(token: str) -> dict:
    raw = str(token or "").strip()
    if "." not in raw:
        raise HTTPException(status_code=401, detail="Invalid or missing authentication token.")
    payload_b64, sig_b64 = raw.split(".", 1)
    expected_sig = hmac.new(_get_auth_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    try:
        provided_sig = _b64url_decode(sig_b64)
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    if not hmac.compare_digest(expected_sig, provided_sig):
        raise HTTPException(status_code=401, detail="Invalid authentication token signature.")
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=401, detail="Malformed authentication token.")
    if not isinstance(payload, dict) or not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid authentication token payload.")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=401, detail="Authentication token expired. Please sign in again.")
    return payload


def _hash_password(password: str, salt: str = "") -> tuple[str, str]:
    actual_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), actual_salt.encode("utf-8"), 120_000
    ).hex()
    return actual_salt, digest


def _load_users() -> list:
    os.makedirs(os.path.dirname(_USERS_FILE), exist_ok=True)
    if not os.path.exists(_USERS_FILE):
        return []
    try:
        with open(_USERS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_users(users: list) -> None:
    os.makedirs(os.path.dirname(_USERS_FILE), exist_ok=True)
    with open(_USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, indent=2)


def _public_user(user: dict) -> dict:
    return {
        "id": str(user["id"]),
        "name": str(user.get("name", "")),
        "email": str(user.get("email", "")),
        "provider": str(user.get("provider", "local")),
        "isDemo": bool(user.get("is_demo", False)),
    }


class AuthSignUpRequest(BaseModel):
    name: str
    email: str
    password: str


class AuthLoginRequest(BaseModel):
    email: str
    password: str


class AuthProfileUpdateRequest(BaseModel):
    name: str
    email: str


@app.post("/auth/signup")
async def auth_signup(payload: AuthSignUpRequest):
    clean_name = payload.name.strip()
    clean_email = payload.email.strip().lower()
    if len(clean_name) < 2:
        raise HTTPException(status_code=400, detail="Name must be at least 2 characters.")
    if "@" not in clean_email or "." not in clean_email:
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if len(payload.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
    with _auth_lock:
        users = _load_users()
        if any(str(u.get("email", "")).lower() == clean_email for u in users):
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        salt, pw_hash = _hash_password(payload.password)
        new_user = {
            "id": f"usr_{uuid.uuid4().hex[:12]}",
            "name": clean_name,
            "email": clean_email,
            "salt": salt,
            "password_hash": pw_hash,
            "provider": "local",
            "is_demo": False,
            "created_at": datetime.datetime.now().isoformat(),
        }
        users.append(new_user)
        _save_users(users)
    return {"user": _public_user(new_user), "token": _issue_auth_token(new_user)}


@app.post("/auth/login")
async def auth_login(payload: AuthLoginRequest):
    clean_email = payload.email.strip().lower()
    with _auth_lock:
        users = _load_users()
        match = next((u for u in users if str(u.get("email", "")).lower() == clean_email), None)
    if not match:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    _, candidate_hash = _hash_password(payload.password, match.get("salt", ""))
    if not hmac.compare_digest(candidate_hash, match.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    return {"user": _public_user(match), "token": _issue_auth_token(match)}


@app.post("/auth/demo")
async def auth_demo():
    demo_user = {
        "id": "demo-user",
        "name": "Demo User",
        "email": "demo@placementai.com",
        "provider": "demo",
        "is_demo": True,
    }
    return {"user": _public_user(demo_user), "token": _issue_auth_token(demo_user)}


@app.get("/auth/me")
async def auth_me(request: Request):
    user_id = _resolve_application_user_id(request)
    auth_header = request.headers.get("authorization", "")
    token = auth_header.split(" ", 1)[1].strip()
    claims = _verify_auth_token(token)
    return {
        "user": {
            "id": user_id,
            "name": claims.get("name", ""),
            "email": claims.get("email", ""),
            "isDemo": bool(claims.get("is_demo", False)),
        }
    }


@app.patch("/auth/profile")
async def auth_update_profile(payload: AuthProfileUpdateRequest, request: Request):
    user_id = _resolve_application_user_id(request)
    clean_name = payload.name.strip()
    clean_email = payload.email.strip().lower()
    if len(clean_name) < 2 or "@" not in clean_email:
        raise HTTPException(status_code=400, detail="Valid name and email are required.")
    with _auth_lock:
        users = _load_users()
        updated_user = None
        for u in users:
            if u.get("id") == user_id:
                u["name"] = clean_name
                u["email"] = clean_email
                updated_user = u
                break
        if updated_user is not None:
            _save_users(users)
    if updated_user is None:
        updated_user = {
            "id": user_id,
            "name": clean_name,
            "email": clean_email,
            "provider": "demo",
            "is_demo": user_id == "demo-user",
        }
    return {"user": _public_user(updated_user), "token": _issue_auth_token(updated_user)}


def _resolve_application_user_id(request: Request, explicit_user_id: str = "") -> str:
    """Derive authenticated user_id strictly from a cryptographically verified Bearer token."""
    auth_header = request.headers.get("authorization", "").strip()
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required. Sign in to manage applications.")
    token = auth_header.split(" ", 1)[1].strip()
    claims = _verify_auth_token(token)
    cleaned = stdlib_re.sub(r"[^a-zA-Z0-9_\-@.]", "", str(claims.get("sub", "")).strip())
    if not cleaned:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    return cleaned


class ApplicationCreate(BaseModel):
    job_title: str
    company: str
    job_url: str = ""
    external_application_url: str = ""
    job_id: str = ""
    location: str = ""
    employment_type: str = ""
    description: str = ""
    match_score: int = 0
    matched_skills: List[str] = []
    missing_skills: List[str] = []
    experience_match: str = ""
    match_summary: str = ""
    cover_letter: str = ""
    application_answers: Dict = {}
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    submission_status: str = "Saved"
    date_applied: str = ""
    user_id: str = ""


class ApplicationUpdate(BaseModel):
    status: Optional[str] = None
    outcome: Optional[str] = None
    notes: Optional[str] = None
    cover_letter: Optional[str] = None


@app.post("/applications")
async def create_application(app: ApplicationCreate, request: Request):
    """
    Create a new application record isolated to the authenticated user.
    Checks for duplicates per user based on job_url, external_application_url, or job_id+company.
    """
    user_id = _resolve_application_user_id(request, app.user_id)
    safe_external_url = _select_safe_verification_url(app.external_application_url)
    safe_job_url = _select_safe_verification_url(app.job_url) or str(app.job_url or "").strip()

    existing = [a for a in _load_applications() if a.get("user_id") == user_id]
    for existing_app in existing:
        if safe_job_url and existing_app.get("job_url") == safe_job_url:
            raise HTTPException(status_code=409, detail="Application already saved for this job.")
        if safe_external_url and existing_app.get("external_application_url") == safe_external_url:
            raise HTTPException(status_code=409, detail="Application already saved for this job.")
        if (
            app.job_id
            and existing_app.get("job_id") == app.job_id
            and app.company
            and existing_app.get("company") == app.company
        ):
            raise HTTPException(status_code=409, detail="Application already saved for this job.")

    now = datetime.datetime.now().isoformat()
    submission_status = str(app.submission_status or "Saved").strip() or "Saved"
    date_applied = str(app.date_applied or "").strip()
    if not date_applied and submission_status != "Saved":
        date_applied = now

    app_data = {
        "app_id": "",
        "user_id": user_id,
        "job_title": app.job_title,
        "company": app.company,
        "job_url": safe_job_url,
        "external_application_url": safe_external_url,
        "verification_url": safe_external_url,
        "job_id": app.job_id,
        "location": app.location,
        "employment_type": app.employment_type,
        "description": app.description,
        "match_score": app.match_score,
        "matched_skills": app.matched_skills,
        "missing_skills": app.missing_skills,
        "experience_match": app.experience_match,
        "match_summary": app.match_summary,
        "cover_letter": app.cover_letter,
        "application_answers": app.application_answers,
        "salary_min": app.salary_min,
        "salary_max": app.salary_max,
        "submission_status": submission_status,
        "status": submission_status,
        "outcome": "Awaiting response",
        "notes": "",
        "date_found": now,
        "date_applied": date_applied,
        "current_stage": submission_status,
    }

    raw = f"{user_id}{safe_job_url}{safe_external_url}{app.company}{app.job_title}{now}"
    app_id = hashlib.md5(raw.encode()).hexdigest()[:16]
    app_data["app_id"] = app_id

    _save_application(app_data)

    return {"app_id": app_id, "message": "Application saved successfully.", "application": app_data}


@app.get("/applications")
async def list_applications(request: Request):
    """List all tracked applications belonging to the authenticated user."""
    user_id = _resolve_application_user_id(request)
    apps = [a for a in _load_applications() if a.get("user_id") == user_id]
    for item in apps:
        if not item.get("submission_status"):
            item["submission_status"] = item.get("status", "Saved")
        if not item.get("outcome"):
            item["outcome"] = "Awaiting response"
    return {"applications": apps, "total": len(apps)}


@app.get("/applications/{app_id}")
async def get_application(app_id: str, request: Request):
    """Get a specific application by ID for the authenticated user."""
    user_id = _resolve_application_user_id(request)
    filepath = _app_file_path(app_id)
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="Application not found.")
    with open(filepath, "r", encoding="utf-8") as f:
        app_data = json.load(f)
    if app_data.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="You do not have access to this application.")
    return app_data


@app.patch("/applications/{app_id}")
async def update_application(app_id: str, update: ApplicationUpdate, request: Request):
    """Update an application's status, recruiter outcome, or notes for the authenticated user."""
    user_id = _resolve_application_user_id(request)
    filepath = _app_file_path(app_id)
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="Application not found.")

    with open(filepath, "r", encoding="utf-8") as f:
        app_data = json.load(f)

    if app_data.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="You do not have access to this application.")

    if update.status:
        valid_statuses = [
            "Saved", "Applying", "Applied", "Assessment", "Interview",
            "Submitted", "Submitted - Verification Required", "Manual Verification Required",
            "Failed", "Rejected", "Offer",
        ]
        if update.status not in valid_statuses:
            raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of: {valid_statuses}")
        app_data["status"] = update.status
        app_data["submission_status"] = update.status
        app_data["current_stage"] = update.status
        if update.status == "Applied" and not app_data.get("date_applied"):
            app_data["date_applied"] = datetime.datetime.now().isoformat()

    if update.outcome is not None:
        if update.outcome not in _VALID_OUTCOMES:
            raise HTTPException(status_code=400, detail=f"Invalid outcome. Must be one of: {list(_VALID_OUTCOMES)}")
        app_data["outcome"] = update.outcome

    if update.notes is not None:
        app_data["notes"] = update.notes

    if update.cover_letter is not None:
        app_data["cover_letter"] = update.cover_letter

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(app_data, f, indent=2, default=str)

    return {"message": "Application updated.", "application": app_data}


@app.delete("/applications/{app_id}")
async def delete_application(app_id: str, request: Request):
    """Delete an application record belonging to the authenticated user."""
    user_id = _resolve_application_user_id(request)
    filepath = _app_file_path(app_id)
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="Application not found.")
    with open(filepath, "r", encoding="utf-8") as f:
        app_data = json.load(f)
    if app_data.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="You do not have access to this application.")
    os.remove(filepath)
    return {"message": "Application deleted."}


# ============================================================
#  FULL PIPELINE — POST /agent/run
#
#  Complete Resume → Search → Match → Rank pipeline in one call.
#  Returns everything the frontend needs for the full workflow.
# ============================================================

@app.post("/agent/run")
async def agent_run(
    file: UploadFile = File(...),
    location: str = Form("India"),
    target_role: str = Form(""),
):
    """
    Complete Resume → Search → Match pipeline.

    Profile extraction, experience detection, query generation, filtering, and
    ranking preparation are deterministic. One compact Groq call is used for
    semantic matching when available; a deterministic matcher keeps the same
    response contract when Groq is unavailable or rate-limited.
    """
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    contents = await file.read()
    if len(contents) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit.")

    resume_text, page_count = _extract_pdf_text(contents)

    # Detect experience level and build a compact profile (no AI).
    experience_level = _detect_experience_level(resume_text)
    profile = _build_deterministic_candidate_profile(
        resume_text, experience_level=experience_level, target_role=target_role
    )

    # Query generation is deterministic: no extra Groq request is needed.
    search_queries = _extract_search_queries_from_resume(
        resume_text, max_queries=3, experience_level=experience_level
    )

    if target_role.strip():
        search_queries = [target_role.strip()] + [q for q in search_queries if q.lower() != target_role.strip().lower()]
        # Add entry-level variant for freshers
        if experience_level in ("fresher", "junior"):
            junior_query = f"Junior {target_role.strip()}"
            if junior_query not in search_queries:
                search_queries.insert(1, junior_query)
            entry_query = f"Entry Level {target_role.strip()}"
            if entry_query not in search_queries:
                search_queries.insert(2, entry_query)

    if not search_queries:
        search_queries = _extract_search_queries_from_resume(resume_text, max_queries=5,
                                                              experience_level=experience_level)

    # Three focused searches are enough to diversify results without wasting
    # Adzuna quota or delaying the single matching request.
    search_queries = search_queries[:3]

    # Step 3: Search Adzuna
    all_raw_jobs, adzuna_errors = _smart_search_adzuna(search_queries, location)

    if not all_raw_jobs:
        # Distinguish real configuration failures from genuinely empty results.
        cred_errors = [e for e in adzuna_errors if "must be set" in e]
        if cred_errors:
            raise HTTPException(status_code=503, detail=cred_errors[0])
        if adzuna_errors and len(adzuna_errors) == len(search_queries):
            raise HTTPException(
                status_code=502,
                detail=f"All Adzuna searches failed: {' | '.join(adzuna_errors)[:400]}",
            )
        return {
            "filename": file.filename,
            "candidate_profile": profile,
            "search_queries": search_queries,
            "jobs_found": 0,
            "matched_jobs": [],
            "message": "No jobs found. Try a different location or role.",
        }

    # Step 4: Deduplicate and filter (experience-level-aware)
    filtered = _filter_and_select_jobs(all_raw_jobs, max_jobs=MAX_RANK_JOBS,
                                       experience_level=experience_level)

    if not filtered:
        return {
            "filename": file.filename,
            "candidate_profile": profile,
            "search_queries": search_queries,
            "jobs_found": 0,
            "matched_jobs": [],
            "message": "No suitable jobs found after filtering.",
        }

    # Snapshot original data
    original_url_map = {str(j.get("id", "")): j.get("redirect_url", "") for j in filtered}
    original_meta_map = {
        str(j.get("id", "")): {
            "salary_min": j.get("salary_min"),
            "salary_max": j.get("salary_max"),
            "created": j.get("created", ""),
            "description": j.get("description", ""),
        }
        for j in filtered
    }

    # Step 5: One bounded AI matching call. If it cannot complete, preserve the
    # user-visible job search with deterministic scoring rather than returning
    # 429/500/502 or an empty result.
    ai_mode = "groq"
    fallback_reason = None
    try:
        match_prompt = _build_combined_recommend_prompt(
            resume_text, filtered, candidate_profile=profile
        )
        match_result = call_ai_json(match_prompt, max_tokens=1200)
        if not isinstance(match_result, dict):
            raise ValueError("AI matching response was not a JSON object")
    except HTTPException as exc:
        ai_mode = "deterministic_fallback"
        fallback_reason = str(exc.detail)[:240]
        print(f"[WARN] Job matching fell back after HTTP {exc.status_code}: {fallback_reason}")
        match_result = {
            "candidate_profile": profile,
            "matched_jobs": _deterministic_match_jobs(
                resume_text, filtered, profile, location, target_role
            ),
        }
    except Exception as e:
        traceback.print_exc()
        ai_mode = "deterministic_fallback"
        fallback_reason = f"{type(e).__name__}: {str(e)[:200]}"
        match_result = {
            "candidate_profile": profile,
            "matched_jobs": _deterministic_match_jobs(
                resume_text, filtered, profile, location, target_role
            ),
        }

    # Extract AI profile (may be richer than step 1)
    cp = match_result.get("candidate_profile", {})
    if not isinstance(cp, dict):
        cp = {}

    # Build response profile
    response_profile = {
        "name": str(cp.get("name") or profile.get("name", "Not specified")),
        "skills": _safe_str_list(
            cp.get("skills") or profile.get("technical_skills") or profile.get("soft_skills")
        ),
        "programming_languages": _safe_str_list(cp.get("programming_languages") or profile.get("programming_languages")),
        "frameworks_and_tools": _safe_str_list(
            cp.get("frameworks_and_tools") or profile.get("frameworks_and_tools")
        ),
        "experience": _safe_str_list(
            cp.get("experience") or profile.get("work_experience")
        ),
        "target_roles": _safe_str_list(cp.get("target_roles") or profile.get("target_roles")),
        # Merge enhanced profile fields
        "location": str(profile.get("location", "Not specified")),
        "email": str(profile.get("email", "Not specified")),
        "education": (
            cp.get("education") if isinstance(cp.get("education"), list)
            and cp.get("education") else profile.get("education", [])
        ),
        "databases": _safe_str_list(cp.get("databases") or profile.get("databases")),
        "cloud_devops": _safe_str_list(
            cp.get("cloud_devops") or profile.get("cloud_devops")
        ),
        "certifications": _safe_str_list(
            cp.get("certifications") or profile.get("certifications")
        ),
        "experience_level": experience_level or profile.get("experience_level", "Entry Level"),
    }

    # Sanitise matched jobs
    raw_matched = match_result.get("matched_jobs", [])
    if not isinstance(raw_matched, list):
        raw_matched = []

    sanitised = []
    for item in raw_matched:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("job_id", ""))
        meta = original_meta_map.get(job_id, {})
        redirect_url = _strip_markdown_url(original_url_map.get(job_id, item.get("redirect_url", "")))

        sanitised.append({
            "job_id": job_id,
            "title": str(item.get("title", "")),
            "company": str(item.get("company", "")),
            "location": str(item.get("location", "")),
            "match_score": _safe_int(item.get("match_score"), 0, lo=0, hi=100),
            "matched_skills": _safe_str_list(item.get("matched_skills")),
            "missing_skills": _safe_str_list(item.get("missing_skills")),
            "experience_match": str(item.get("experience_match", "Unknown")),
            "evidence": _safe_str_list(item.get("evidence")),
            "match_summary": str(item.get("match_summary", "")),
            "salary_min": meta.get("salary_min"),
            "salary_max": meta.get("salary_max"),
            "created": meta.get("created", ""),
            "redirect_url": redirect_url,
        })

    # Rank by match_score descending
    sanitised.sort(key=lambda x: x["match_score"], reverse=True)
    sanitised = sanitised[:MAX_RANK_JOBS]

    return {
        "filename": file.filename,
        "candidate_profile": response_profile,
        "search_queries": search_queries,
        "jobs_found": len(sanitised),
        "matched_jobs": sanitised,
        "_debug": {
            "queries": search_queries,
            "experience_level": experience_level,
            "total_jobs_from_adzuna": len(all_raw_jobs),
            "jobs_after_filter": len(filtered),
            "adzuna_errors": adzuna_errors if adzuna_errors else None,
            "ai_mode": ai_mode,
            "fallback_reason": fallback_reason,
        }
    }
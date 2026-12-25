"""FastAPI router and JSON persistence repository for Coding Round assessment lifecycle.

Includes Phase 2A attempt creation, draft persistence, session ownership, recovery,
and Phase 2B remote Judge0 execution, custom stdin, hidden-test evaluation, and
deterministic scoring. Never executes student code locally or via AI.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import datetime
import json
import math
import os
import random
import re as stdlib_re
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt

import coding_bank
from coding_sandbox import (
    DEFAULT_CPU_TIME_LIMIT,
    DEFAULT_MEMORY_LIMIT_KB,
    DEFAULT_WALL_TIME_LIMIT,
    Judge0Provider,
    MAX_SOURCE_CODE_BYTES,
    MAX_STDIN_BYTES,
    SandboxError,
    sanitize_test_case_outcome,
)

CODING_DIFFICULTY_ORDER = ("Easy", "Medium", "Hard")
CODING_DIFFICULTY_POINTS = {"Easy": 20, "Medium": 30, "Hard": 50}
CODING_TOTAL_PROBLEMS = 3
CODING_TOTAL_POINTS = 100
CODING_DURATION_SECONDS = 90 * 60
CODING_SUBMIT_GRACE_SECONDS = 15
CODING_DEFAULT_LANGUAGE = "python"
CODING_MAX_OUTPUT_BYTES = 16384
CODING_EXEC_RATE_LIMIT_MAX = 15
CODING_EXEC_RATE_LIMIT_WINDOW_SECONDS = 60.0
CODING_HINT_MAX_LEVEL = 3
CODING_HINT_MAX_PER_ATTEMPT = 6
CODING_HINT_RATE_LIMIT_MAX = 8
CODING_HINT_RATE_LIMIT_WINDOW_SECONDS = 60.0
CODING_HINT_MAX_TPM_WAIT_SECONDS = 12.0
CODING_IDEMPOTENCY_TTL_SECONDS = CODING_DURATION_SECONDS + CODING_SUBMIT_GRACE_SECONDS + 3600

_ATTEMPT_ID_PATTERN = stdlib_re.compile(r"^[a-zA-Z0-9_-]{8,64}$")
_GROQ_KEY_PATTERN = stdlib_re.compile(r"gsk_[A-Za-z0-9_-]{10,}")
_FENCED_CODE_START_PATTERN = stdlib_re.compile(r"(```|~~~)")
_CODE_DEF_PATTERNS = (
    stdlib_re.compile(r"(?m)^\s*def\s+[a-zA-Z_]\w*\s*\([^)]*\)\s*(?:->[^:]+)?\s*:"),
    stdlib_re.compile(r"(?m)^\s*class\s+Solution\b"),
    stdlib_re.compile(r"(?m)^\s*(?:async\s+)?function\s+[a-zA-Z_$][\w$]*\s*\([^)]*\)\s*\{"),
    stdlib_re.compile(
        r"(?m)^\s*(?:const|let|var)\s+[a-zA-Z_$][\w$]*\s*=\s*(?:async\s*)?(?:\([^)]*\)|[a-zA-Z_$][\w$]*)\s*=>\s*\{"
    ),
    stdlib_re.compile(
        r"(?m)^\s*(?:public|private|protected|static)\s+(?:static\s+)?"
        r"(?:int|long|long\s+long|void|boolean|bool|double|String|vector\s*<[^>]+>|List\s*<[^>]+>|auto)\b[^{\n]*\{"
    ),
    stdlib_re.compile(
        r"(?m)^\s*(?:int|long\s+long|bool|void|vector\s*<[^>]+>)\s+[a-zA-Z_]\w*\s*\([^;{\n]*\)\s*\{"
    ),
)
_FULL_CODE_SOLUTION_MARKERS = (
    "if __name__",
    "public static void main",
    "public class main",
    "int main(",
    "#include <",
    "#include<",
    "using namespace std",
    "sys.stdin.read",
    "bufferedreader",
    "inputstreamreader",
    "fs.readfilesync",
    "require('fs')",
    'require("fs")',
    "module.exports",
)
_CODING_ATTEMPTS_DIR = os.path.join(os.path.dirname(__file__), "data", "coding_attempts")
os.makedirs(_CODING_ATTEMPTS_DIR, exist_ok=True)


@dataclass
class _AttemptLockEntry:
    """Reference-counted per-attempt lock entry for race-free idle cleanup."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    users: int = 0


_coding_storage_lock = threading.RLock()
_coding_session_active: dict[str, str] = {}
_coding_idempotency_keys: dict[str, tuple[float, str]] = {}
_coding_attempt_exec_locks: dict[str, _AttemptLockEntry] = {}
_coding_attempt_hint_locks: dict[str, _AttemptLockEntry] = {}
_coding_hint_inflight_slots: dict[str, set[str]] = {}
_coding_exec_rate_history: dict[str, deque[float]] = {}
_coding_hint_rate_history: dict[str, deque[float]] = {}
_sandbox_provider: Optional[Judge0Provider] = None

router = APIRouter(prefix="/coding", tags=["Coding Assessment"])


def _get_sandbox_provider() -> Judge0Provider:
    global _sandbox_provider
    if _sandbox_provider is None:
        _sandbox_provider = Judge0Provider(
            request_timeout=10.0,
            poll_timeout_seconds=25.0,
            poll_interval_seconds=0.4,
            max_retries=1,
            retry_base_delay=0.3,
            verify_languages_on_use=True,
        )
    return _sandbox_provider


def _prune_idempotency_keys_locked(now: float, *, remove_attempt_id: Optional[str] = None) -> None:
    """Prune expired or finalized idempotency records cleanly (caller holds _coding_storage_lock)."""
    expired = [
        key
        for key, (ts, aid) in _coding_idempotency_keys.items()
        if (now - ts) >= CODING_IDEMPOTENCY_TTL_SECONDS
        or (remove_attempt_id is not None and aid == remove_attempt_id)
    ]
    for key in expired:
        _coding_idempotency_keys.pop(key, None)


def _prune_rate_bucket_map_locked(
    rate_map: dict[str, deque[float]], now: float, window_seconds: float
) -> None:
    cutoff = now - window_seconds
    empty_keys: list[str] = []
    for key, bucket in rate_map.items():
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            empty_keys.append(key)
    for key in empty_keys:
        rate_map.pop(key, None)


def _prune_rate_history_locked(now: float) -> None:
    """Evict expired timestamps and remove empty session buckets (caller holds _coding_storage_lock)."""
    _prune_rate_bucket_map_locked(
        _coding_exec_rate_history, now, CODING_EXEC_RATE_LIMIT_WINDOW_SECONDS
    )
    _prune_rate_bucket_map_locked(
        _coding_hint_rate_history, now, CODING_HINT_RATE_LIMIT_WINDOW_SECONDS
    )


@contextlib.contextmanager
def _use_scoped_attempt_lock(lock_map: dict[str, _AttemptLockEntry], lock_key: str):
    """Acquire a reference-counted lock and safely evict idle entries once unreferenced."""
    with _coding_storage_lock:
        entry = lock_map.get(lock_key)
        if entry is None:
            entry = _AttemptLockEntry()
            lock_map[lock_key] = entry
        entry.users += 1
    try:
        with entry.lock:
            yield
    finally:
        with _coding_storage_lock:
            entry.users = max(0, entry.users - 1)
            if entry.users == 0 and lock_map.get(lock_key) is entry:
                lock_map.pop(lock_key, None)


def _use_attempt_exec_lock(attempt_id: str):
    return _use_scoped_attempt_lock(_coding_attempt_exec_locks, attempt_id)


def _use_attempt_hint_lock(lock_key: str):
    return _use_scoped_attempt_lock(_coding_attempt_hint_locks, lock_key)


class CodingDraftRequest(BaseModel):
    problem_id: Optional[str] = None
    language: Optional[str] = None
    code: Optional[str] = None
    selected_language: Optional[str] = None
    current_index: Optional[int] = None


class CodingRunRequest(BaseModel):
    problem_id: str
    language: str
    source_code: str
    mode: str = "samples"
    custom_input: Optional[str] = None


class CodingQuestionSubmitRequest(BaseModel):
    language: str
    source_code: Optional[str] = None


class CodingSubmitRequest(BaseModel):
    auto_submitted: bool = False
    drafts: Optional[Dict[str, Dict[str, str]]] = Field(default=None)


class CodingRetryGradingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CodingHintRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: StrictInt
    language: Optional[str] = None


# ---------------------------------------------------------------------------
# Repository helpers (isolated for future SQLite / PostgreSQL migration)
# ---------------------------------------------------------------------------


def _normalize_header_token(value: Optional[str]) -> Optional[str]:
    clean = (value or "").strip()[:128]
    return clean or None


def _coding_file_path(attempt_id: str, attempts_dir: Optional[str] = None) -> str:
    raw_id = str(attempt_id or "").strip()
    if not _ATTEMPT_ID_PATTERN.fullmatch(raw_id):
        raise HTTPException(status_code=400, detail="Invalid coding assessment attempt ID.")
    target_dir = os.path.abspath(attempts_dir or _CODING_ATTEMPTS_DIR)
    filepath = os.path.abspath(os.path.join(target_dir, f"{raw_id}.json"))
    if not filepath.startswith(target_dir + os.sep):
        raise HTTPException(status_code=400, detail="Invalid coding assessment attempt ID.")
    return filepath


def _load_coding_attempt(attempt_id: str, attempts_dir: Optional[str] = None) -> dict[str, Any]:
    filepath = _coding_file_path(attempt_id, attempts_dir=attempts_dir)
    with _coding_storage_lock:
        if not os.path.exists(filepath):
            raise HTTPException(status_code=404, detail="Coding assessment attempt not found.")
        try:
            with open(filepath, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise HTTPException(status_code=500, detail="Stored coding attempt is corrupted.") from exc
        if not isinstance(data, dict) or data.get("attempt_id") != attempt_id:
            raise HTTPException(status_code=500, detail="Stored coding attempt record is invalid.")
        return data


def _save_coding_attempt(attempt: dict[str, Any], attempts_dir: Optional[str] = None) -> None:
    target_dir = os.path.abspath(attempts_dir or _CODING_ATTEMPTS_DIR)
    filepath = _coding_file_path(attempt.get("attempt_id", ""), attempts_dir=target_dir)
    os.makedirs(target_dir, exist_ok=True)
    with _coding_storage_lock:
        fd, tmp_path = tempfile.mkstemp(prefix="coding-", suffix=".tmp", dir=target_dir)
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


def _list_coding_attempt_files(attempts_dir: Optional[str] = None) -> list[str]:
    target_dir = os.path.abspath(attempts_dir or _CODING_ATTEMPTS_DIR)
    if not os.path.isdir(target_dir):
        return []
    files: list[str] = []
    for name in os.listdir(target_dir):
        if not name.endswith(".json"):
            continue
        stem = name[:-5]
        if _ATTEMPT_ID_PATTERN.fullmatch(stem):
            files.append(os.path.join(target_dir, name))
    return files


# ---------------------------------------------------------------------------
# Problem selection, sanitization, validation & finalization helpers
# ---------------------------------------------------------------------------


def _snapshot_problem_for_attempt(problem: dict[str, Any], difficulty: str) -> dict[str, Any]:
    """Build immutable server-side problem snapshot (retains hidden tests, drops reference solutions)."""
    snapshot = copy.deepcopy(problem)
    snapshot.pop("reference_solutions", None)
    snapshot["points"] = CODING_DIFFICULTY_POINTS[difficulty]
    return snapshot


def _find_most_recent_attempt_problem_ids(
    client_session: Optional[str],
    attempts_dir: Optional[str] = None,
) -> Optional[set[str]]:
    """Return the problem IDs from the caller's most recent coding attempt, if any."""
    if not client_session:
        return None
    best_sort_key: Optional[tuple[float, float, str]] = None
    best_ids: Optional[set[str]] = None

    for filepath in _list_coding_attempt_files(attempts_dir=attempts_dir):
        try:
            with open(filepath, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("client_session") != client_session:
            continue
        problems = data.get("problems")
        if not isinstance(problems, list) or not problems:
            continue
        ids = {str(p["id"]) for p in problems if isinstance(p, dict) and p.get("id")}
        if not ids:
            continue
        try:
            created_ts = float(data.get("created_at") or data.get("started_at") or 0.0)
        except (TypeError, ValueError):
            created_ts = 0.0
        try:
            submitted_ts = float(data.get("submitted_at") or 0.0)
        except (TypeError, ValueError):
            submitted_ts = 0.0
        sort_key = (created_ts, submitted_ts, filepath)
        if best_sort_key is None or sort_key > best_sort_key:
            best_sort_key = sort_key
            best_ids = ids

    return best_ids


def _select_assessment_problems(
    bank_path: Optional[str] = None,
    exclude_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Select 1 Easy (20), 1 Medium (30), and 1 Hard (50) unique problem."""
    bank = coding_bank.load_coding_bank(bank_path=bank_path)
    problems = bank["problems"]
    excluded = exclude_ids or set()
    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for diff in CODING_DIFFICULTY_ORDER:
        base_pool = [p for p in problems if p.get("difficulty") == diff and p.get("id") not in seen_ids]
        if not base_pool:
            raise HTTPException(
                status_code=500,
                detail=f"Coding problem bank does not have an available {diff} problem.",
            )
        filtered_pool = [p for p in base_pool if p.get("id") not in excluded]
        pool = filtered_pool if filtered_pool else base_pool
        chosen = random.choice(pool)
        seen_ids.add(chosen["id"])
        selected.append(_snapshot_problem_for_attempt(chosen, diff))

    if len(selected) != CODING_TOTAL_PROBLEMS or len(seen_ids) != CODING_TOTAL_PROBLEMS:
        raise HTTPException(status_code=500, detail="Failed to select unique coding problems.")
    total_pts = sum(int(p.get("points", 0)) for p in selected)
    if total_pts != CODING_TOTAL_POINTS:
        raise HTTPException(status_code=500, detail="Invalid coding assessment points configuration.")
    return selected


def _enforce_session_ownership(attempt: dict[str, Any], caller_session: Optional[str]) -> None:
    owner_session = attempt.get("client_session")
    if owner_session is not None and caller_session != owner_session:
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to access or modify this coding assessment attempt.",
        )
    if owner_session is None and caller_session is not None:
        raise HTTPException(
            status_code=403,
            detail="Session ownership mismatch for this coding assessment attempt.",
        )


def _validate_language(raw_lang: Any) -> str:
    lang = str(raw_lang or "").strip().lower()
    if lang not in coding_bank.SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported language {raw_lang!r}. Supported languages: "
                f"{', '.join(coding_bank.SUPPORTED_LANGUAGES)}."
            ),
        )
    return lang


def _validate_source_code(code: Any) -> str:
    if not isinstance(code, str):
        raise HTTPException(status_code=400, detail="'code' must be a string.")
    if len(code.encode("utf-8")) > MAX_SOURCE_CODE_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"Source code exceeds maximum allowed size of {MAX_SOURCE_CODE_BYTES} bytes.",
        )
    return code


def _validate_drafts_map(raw_drafts: Any, valid_problem_ids: set[str]) -> dict[str, dict[str, str]]:
    if not isinstance(raw_drafts, dict):
        raise HTTPException(status_code=400, detail="'drafts' must be a JSON object.")
    cleaned: dict[str, dict[str, str]] = {}
    for raw_pid, lang_map in raw_drafts.items():
        pid = str(raw_pid or "").strip()
        if pid not in valid_problem_ids:
            raise HTTPException(status_code=400, detail=f"Unknown problem ID in drafts: {pid!r}")
        if not isinstance(lang_map, dict):
            raise HTTPException(status_code=400, detail=f"Draft map for {pid!r} must be an object.")
        cleaned[pid] = {}
        for raw_lang, code in lang_map.items():
            lang = _validate_language(raw_lang)
            cleaned[pid][lang] = _validate_source_code(code)
    return cleaned


def _public_coding_payload(attempt: dict[str, Any], now: Optional[float] = None) -> dict[str, Any]:
    status = attempt.get("status")
    if status in ("submitted", "auto_submitted") and attempt.get("result"):
        return copy.deepcopy(attempt["result"])
    if status == "failed":
        return {
            "attempt_id": attempt["attempt_id"],
            "status": "failed",
            "total_problems": CODING_TOTAL_PROBLEMS,
            "total_points": CODING_TOTAL_POINTS,
            "duration_seconds": int(attempt.get("duration_seconds", CODING_DURATION_SECONDS)),
            "started_at": attempt.get("started_at_iso"),
            "expires_at": attempt.get("expires_at_iso"),
            "remaining_seconds": 0,
            "error": attempt.get("error") or "Coding assessment attempt failed.",
            "problems": [],
        }

    now_ts = time.time() if now is None else now
    expires_at = float(attempt["expires_at"])
    remaining = max(0, int(math.ceil(expires_at - now_ts)))
    q_subs = _public_question_submissions(attempt.get("question_submissions", {}))
    raw_hints = attempt.get("hints") if isinstance(attempt.get("hints"), dict) else {}
    hints_used = _count_unlocked_hints(attempt)
    return {
        "attempt_id": attempt["attempt_id"],
        "status": status,
        "total_problems": len(attempt["problems"]),
        "total_points": int(attempt.get("total_points", CODING_TOTAL_POINTS)),
        "difficulty_points": dict(CODING_DIFFICULTY_POINTS),
        "supported_languages": list(coding_bank.SUPPORTED_LANGUAGES),
        "duration_seconds": int(attempt.get("duration_seconds", CODING_DURATION_SECONDS)),
        "started_at": attempt["started_at_iso"],
        "expires_at": attempt["expires_at_iso"],
        "remaining_seconds": remaining,
        "selected_language": attempt.get("selected_language", CODING_DEFAULT_LANGUAGE),
        "selected_language_by_problem": copy.deepcopy(attempt.get("selected_language_by_problem", {})),
        "current_index": int(attempt.get("current_index", 0)),
        "drafts": copy.deepcopy(attempt.get("drafts", {})),
        "question_submissions": q_subs,
        "hints": copy.deepcopy(raw_hints),
        "hints_limit": CODING_HINT_MAX_PER_ATTEMPT,
        "hints_used": hints_used,
        "hints_remaining": max(0, CODING_HINT_MAX_PER_ATTEMPT - hints_used),
        "problems": [coding_bank.public_problem_payload(p) for p in attempt["problems"]],
    }


def _truncate_output(text: Optional[str], max_bytes: int = CODING_MAX_OUTPUT_BYTES) -> str:
    raw = str(text or "")
    encoded = raw.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return raw
    clipped = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return clipped + "\n...[output truncated]"


def _validate_non_empty_source_code(code: Any) -> str:
    validated = _validate_source_code(code)
    if not validated.strip():
        raise HTTPException(status_code=400, detail="Source code cannot be empty.")
    return validated


def _validate_custom_input(custom_input: Optional[str]) -> str:
    if custom_input is None:
        return ""
    if not isinstance(custom_input, str):
        raise HTTPException(status_code=400, detail="'custom_input' must be a string.")
    if len(custom_input.encode("utf-8")) > MAX_STDIN_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"Custom input exceeds maximum allowed size of {MAX_STDIN_BYTES} bytes.",
        )
    return custom_input


def _find_problem_in_attempt(attempt: dict[str, Any], problem_id: str) -> dict[str, Any]:
    clean_pid = str(problem_id or "").strip()
    for prob in attempt.get("problems", []):
        if prob.get("id") == clean_pid:
            return prob
    raise HTTPException(
        status_code=400,
        detail=f"Problem ID {problem_id!r} is not part of this coding attempt.",
    )


def _check_sliding_rate_limit(
    rate_map: dict[str, deque[float]],
    key: str,
    max_requests: int,
    window_seconds: float,
    now: float,
    detail_message: str,
) -> None:
    with _coding_storage_lock:
        _prune_rate_history_locked(now)
        bucket = rate_map.get(key)
        if bucket is not None and len(bucket) >= max_requests:
            raise HTTPException(status_code=429, detail=detail_message)
        if bucket is None:
            bucket = deque()
            rate_map[key] = bucket
        bucket.append(now)


def _check_execution_rate_limit(attempt: dict[str, Any], now: float) -> None:
    key = str(attempt.get("client_session") or attempt.get("attempt_id"))
    _check_sliding_rate_limit(
        _coding_exec_rate_history,
        key,
        CODING_EXEC_RATE_LIMIT_MAX,
        CODING_EXEC_RATE_LIMIT_WINDOW_SECONDS,
        now,
        (
            f"Too many execution requests (limit {CODING_EXEC_RATE_LIMIT_MAX} runs per "
            f"{int(CODING_EXEC_RATE_LIMIT_WINDOW_SECONDS)}s). Please wait briefly before retrying."
        ),
    )


def _check_hint_rate_limit(attempt: dict[str, Any], now: float) -> None:
    key = str(attempt.get("client_session") or attempt.get("attempt_id"))
    _check_sliding_rate_limit(
        _coding_hint_rate_history,
        key,
        CODING_HINT_RATE_LIMIT_MAX,
        CODING_HINT_RATE_LIMIT_WINDOW_SECONDS,
        now,
        (
            f"Too many hint requests (limit {CODING_HINT_RATE_LIMIT_MAX} requests per "
            f"{int(CODING_HINT_RATE_LIMIT_WINDOW_SECONDS)}s). Please wait briefly before retrying."
        ),
    )


def _count_unlocked_hints(attempt: dict[str, Any]) -> int:
    hints_map = attempt.get("hints")
    if not isinstance(hints_map, dict):
        return 0
    total = 0
    for prob_hints in hints_map.values():
        if isinstance(prob_hints, dict):
            total += len(prob_hints)
    return total


def _scrub_secret_tokens(text: str) -> str:
    return _GROQ_KEY_PATTERN.sub("[redacted]", str(text or ""))


_HINT_LEVEL_SPECS: dict[int, tuple[str, str]] = {
    1: (
        "Conceptual Direction",
        "Give high-level intuition and the key mathematical or logical observation plus an important edge case. "
        "Do NOT name full algorithms/implementation steps unnecessarily and do NOT provide code.",
    ),
    2: (
        "Algorithm & Data Structure Guidance",
        "Suggest the appropriate data structure(s) or algorithmic paradigm, expected time/space complexity "
        "compatible with the stated constraints, and core invariants. Do NOT write code snippets or full pseudocode.",
    ),
    3: (
        "Implementation Strategy",
        "Provide clear step-by-step implementation guidance tailored for the chosen programming language "
        "(state/variable setup, traversal order, boundary checks, and stdin/stdout handling notes). "
        "STRICTLY FORBIDDEN: Do NOT output complete working code, full functions, main() functions, or fenced code blocks.",
    ),
}


def _build_coding_hint_prompt(
    prob_public: dict[str, Any],
    level: int,
    language: str,
    prior_hints: dict[str, dict[str, Any]],
) -> str:
    """Build a bounded, secret-free prompt for progressive DSA hint generation."""
    level_title, level_rule = _HINT_LEVEL_SPECS[level]
    constraints_text = "\n".join(f"- {c}" for c in prob_public.get("constraints", []))
    samples_summary = []
    for idx, sample in enumerate(prob_public.get("sample_test_cases", [])[:2], start=1):
        samples_summary.append(
            f"Sample {idx}: Input={sample['input'].strip()!r} -> Output={sample['expected_output'].strip()!r}"
        )

    prior_lines = []
    for prev_lv in sorted(int(k) for k in prior_hints if str(k).isdigit() and int(k) < level):
        entry = prior_hints.get(str(prev_lv), {})
        prior_lines.append(
            f"- Level {prev_lv} ({entry.get('focus_area', 'Prior')}): {str(entry.get('hint', ''))[:220]}"
        )
    prior_section = "\n".join(prior_lines) if prior_lines else "None yet."

    return (
        f"You are an expert DSA coding assessment tutor assisting a candidate during a timed test.\n"
        f"Provide Progressive Hint Level {level} of 3 ({level_title}) for the problem below.\n\n"
        f"PROBLEM METADATA (STRICT — DO NOT INVENT CONSTRAINTS):\n"
        f"- Title: {prob_public['title']}\n"
        f"- Difficulty: {prob_public['difficulty']}\n"
        f"- Topic: {prob_public['topic']}\n"
        f"- Target Language: {language}\n"
        f"- Statement: {prob_public['statement']}\n"
        f"- Input Format: {prob_public['input_format']}\n"
        f"- Output Format: {prob_public['output_format']}\n"
        f"- Constraints:\n{constraints_text}\n"
        f"- Visible Samples:\n" + "\n".join(samples_summary) + "\n\n"
        f"PREVIOUS HINTS ALREADY SHOWN TO CANDIDATE:\n{prior_section}\n\n"
        f"STRICT RULES FOR LEVEL {level}:\n"
        f"1. {level_rule}\n"
        f"2. Build directly upon any prior hints without repeating them verbatim.\n"
        f"3. Respect the exact constraints and I/O format above without inventing new limits.\n"
        f"4. NEVER include full working code, function bodies, main() wrappers, markdown ``` blocks, or complete solutions.\n\n"
        f"Return STRICT JSON ONLY matching this exact schema:\n"
        f'{{\n'
        f'  "level": {level},\n'
        f'  "title": "<short 3-6 word hint heading>",\n'
        f'  "focus_area": "<2-4 word technique tag>",\n'
        f'  "hint": "<concise 2-4 sentence progressive guidance under 900 chars>"\n'
        f'}}'
    )


def _looks_like_code_solution(text: str) -> bool:
    """Detect fenced code, entrypoints, function definitions, or dense executable code blocks."""
    raw = str(text or "")
    lowered = raw.lower()
    if _FENCED_CODE_START_PATTERN.search(raw):
        return True
    if any(marker in lowered for marker in _FULL_CODE_SOLUTION_MARKERS):
        return True

    lines = [line for line in raw.splitlines() if line.strip()]
    if any(pattern.search(raw) for pattern in _CODE_DEF_PATTERNS):
        if len(lines) >= 3 or ";" in raw or "return " in lowered:
            return True

    # Detect multi-line executable statement density across Python / JS / Java / C++
    semicolon_or_brace_lines = 0
    python_exec_lines = 0
    for line in lines:
        stripped = line.strip()
        if stripped.endswith(";") or stripped.endswith("{") or stripped == "}":
            semicolon_or_brace_lines += 1
        if stdlib_re.match(
            r"^(?:import\s+\w+|from\s+\w+\s+import\b|def\s+\w+\s*\(|elif\b.*:|else\s*:|return\b|for\s+[\w,\s()]+\s+in\s+.*:|while\s+.*:)$",
            stripped,
        ):
            python_exec_lines += 1

    if semicolon_or_brace_lines >= 4 or python_exec_lines >= 4:
        return True
    return False


def _validate_and_sanitize_hint(
    raw_parsed: Any,
    prob: dict[str, Any],
    level: int,
) -> dict[str, Any]:
    """Validate structured AI hint JSON and guarantee no full code or secret leakage."""
    if not isinstance(raw_parsed, dict):
        raise HTTPException(
            status_code=502,
            detail="AI hint service returned an unexpected response format. Please retry.",
        )

    cleaned_hint = _scrub_secret_tokens(str(raw_parsed.get("hint") or "")).strip()
    raw_title = _scrub_secret_tokens(str(raw_parsed.get("title") or "")).strip()
    raw_focus = _scrub_secret_tokens(str(raw_parsed.get("focus_area") or "")).strip()

    if len(cleaned_hint) < 15:
        raise HTTPException(
            status_code=502,
            detail="Generated hint did not meet guidance-only safety criteria. Please retry.",
        )

    for text_field in (cleaned_hint, raw_title, raw_focus):
        if text_field and _looks_like_code_solution(text_field):
            raise HTTPException(
                status_code=502,
                detail="Generated hint did not meet guidance-only safety criteria. Please retry.",
            )

    # Guard against hidden test case strings ever appearing verbatim
    visible_corpus = "\n".join(
        [
            str(prob.get("statement", "")),
            str(prob.get("input_format", "")),
            str(prob.get("output_format", "")),
            *[str(c.get("input", "")) for c in prob.get("sample_test_cases", [])],
            *[str(c.get("expected_output", "")) for c in prob.get("sample_test_cases", [])],
        ]
    )
    combined_hint_text = "\n".join(part for part in (cleaned_hint, raw_title, raw_focus) if part)
    for hidden_case in prob.get("hidden_test_cases", []):
        for field_key in ("input", "expected_output"):
            val = str(hidden_case.get(field_key) or "").strip()
            if len(val) >= 8 and val not in visible_corpus and val in combined_hint_text:
                raise HTTPException(
                    status_code=502,
                    detail="AI hint failed hidden test protection check. Please retry.",
                )

    # Guard against verbatim reference solution snippets across all fields
    ref_solutions: dict[str, Any] = {}
    try:
        bank_prob = coding_bank.get_problem(prob["id"])
        ref_solutions = bank_prob.get("reference_solutions") or {}
    except Exception:
        ref_solutions = prob.get("reference_solutions") or {}

    normalized_hint_compact = "".join(combined_hint_text.split())
    for ref_code in ref_solutions.values():
        compact_ref = "".join(str(ref_code or "").split())
        if len(compact_ref) >= 40 and compact_ref in normalized_hint_compact:
            raise HTTPException(
                status_code=502,
                detail="Generated hint leaked excessive solution code. Please retry.",
            )

    if len(cleaned_hint) > 1200:
        cleaned_hint = cleaned_hint[:1197].rstrip() + "..."

    default_title = _HINT_LEVEL_SPECS[level][0]
    title = raw_title[:80] if raw_title else default_title
    focus_area = raw_focus[:60] if raw_focus else str(prob.get("topic") or "Algorithm")

    return {
        "level": level,
        "title": title,
        "focus_area": focus_area,
        "hint": cleaned_hint,
    }


def _resolve_main_module():
    """Resolve active main module regardless of entrypoint (main vs backend.main)."""
    import sys

    return (
        sys.modules.get("main")
        or sys.modules.get("backend.main")
        or __import__("main")
    )


def _call_groq_for_coding_hint(prompt: str) -> dict[str, Any]:
    """Invoke main.py's shared Groq chat + 6000 TPM token-budget pipeline cleanly."""
    app_main = _resolve_main_module()

    # Fast-fail before hitting long rolling-budget sleeps that exceed interactive UI timeouts
    budget = getattr(app_main, "groq_token_budget", None)
    if getattr(app_main, "client", None) is not None and budget is not None:
        estimate_fn = getattr(app_main, "_estimate_tokens", None)
        wait_fn = getattr(budget, "estimated_wait_seconds", None)
        if callable(estimate_fn) and callable(wait_fn):
            sys_prompt = getattr(app_main, "_GROQ_SYSTEM_PROMPT", "")
            est_tokens = min(
                int(getattr(app_main, "_GROQ_SAFE_REQUEST_TOKENS", 5500)),
                int(estimate_fn(sys_prompt)) + int(estimate_fn(prompt)) + 650,
            )
            est_wait = float(wait_fn(est_tokens))
            if est_wait > CODING_HINT_MAX_TPM_WAIT_SECONDS:
                retry_secs = (
                    int(math.ceil(est_wait))
                    if math.isfinite(est_wait)
                    else 60
                )
                raise HTTPException(
                    status_code=429,
                    headers={"Retry-After": str(max(1, retry_secs))},
                    detail=(
                        "AI hint service is temporarily waiting on the shared Groq token budget. "
                        f"Please wait ~{max(1, retry_secs)}s and retry."
                    ),
                )

    try:
        content, _finish_reason = app_main._groq_chat(
            prompt,
            max_tokens=650,
            json_mode=True,
            temperature=0.35,
            use_cache=False,
            reasoning_effort="low",
        )
        parsed = app_main.clean_json_response(content)
        if not isinstance(parsed, dict):
            raise ValueError("Hint JSON must be an object.")
        return parsed
    except HTTPException as exc:
        safe_detail = _scrub_secret_tokens(str(exc.detail or "AI hint request failed."))
        if exc.status_code == 429:
            raise HTTPException(
                status_code=429,
                headers=getattr(exc, "headers", None),
                detail=safe_detail
                if "shared Groq token budget" in safe_detail
                else "AI hint token rate limit temporarily reached. Please wait briefly and try again.",
            ) from exc
        if exc.status_code == 503:
            raise HTTPException(
                status_code=503,
                detail="AI hint service is currently unavailable. Please continue solving or retry shortly.",
            ) from exc
        raise HTTPException(
            status_code=502 if exc.status_code >= 500 else exc.status_code,
            detail=safe_detail,
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail="AI hint service failed to generate a valid structured hint. Please try again.",
        ) from exc


def _build_problem_cases(prob: dict[str, Any], *, include_hidden: bool) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for idx, case in enumerate(prob.get("sample_test_cases", []), start=1):
        cases.append(
            {
                "index": idx,
                "is_hidden": False,
                "input": case["input"],
                "expected_output": case["expected_output"],
                "weight": float(case.get("weight", 1.0)),
            }
        )
    if include_hidden:
        offset = len(cases)
        for idx, case in enumerate(prob.get("hidden_test_cases", []), start=offset + 1):
            cases.append(
                {
                    "index": idx,
                    "is_hidden": True,
                    "input": case["input"],
                    "expected_output": case["expected_output"],
                    "weight": float(case.get("weight", 1.0)),
                }
            )
    return cases


def _compute_weighted_score(
    prob: dict[str, Any],
    cases: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
) -> int | float:
    max_points = int(prob.get("points", CODING_DIFFICULTY_POINTS.get(prob["difficulty"], 0)))
    weights = [max(0.0, float(case.get("weight", 1.0))) for case in cases]
    total_weight = sum(weights)
    if total_weight <= 0 or not outcomes:
        return 0
    passed_weight = sum(w for w, out in zip(weights, outcomes) if out.get("passed"))
    raw = round(max_points * (passed_weight / total_weight), 2)
    if abs(raw - round(raw)) < 1e-9:
        return int(round(raw))
    return raw


def _evaluation_status_from_summary(passed_count: int, total_count: int) -> str:
    if total_count > 0 and passed_count == total_count:
        return "solved"
    if passed_count > 0:
        return "partially_solved"
    return "attempted"


def _sanitize_case_list_for_client(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for item in results:
        is_hidden = bool(item.get("is_hidden", False))
        cleaned.append(
            sanitize_test_case_outcome(
                int(item.get("case_index", 0)),
                {
                    "passed": bool(item.get("passed", False)),
                    "verdict": item.get("verdict", "wrong_answer"),
                    "status_label": item.get("status_label", ""),
                    "stdout": _truncate_output(item.get("actual_output")),
                    "stderr": _truncate_output(item.get("stderr")),
                    "compile_output": _truncate_output(item.get("compile_output")),
                    "time_ms": item.get("time_ms"),
                    "memory_kb": item.get("memory_kb"),
                },
                is_hidden=is_hidden,
                case_input=item.get("input") if not is_hidden else None,
                expected_output=item.get("expected_output") if not is_hidden else None,
            )
        )
    return cleaned


def _public_question_submissions(raw_subs: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_subs, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for pid, sub in raw_subs.items():
        if not isinstance(sub, dict):
            continue
        safe = copy.deepcopy(sub)
        if isinstance(safe.get("test_case_results"), list):
            safe["test_case_results"] = _sanitize_case_list_for_client(safe["test_case_results"])
        out[pid] = safe
    return out


def _evaluate_problem_submission(
    provider: Judge0Provider,
    prob: dict[str, Any],
    language: str,
    source_code: str,
    evaluated_at: float,
) -> dict[str, Any]:
    """Deterministically evaluate code across visible + hidden test cases via Judge0Provider."""
    cases = _build_problem_cases(prob, include_hidden=True)
    cpu_limit = min(5.0, max(0.5, float(prob.get("time_limit_seconds", DEFAULT_CPU_TIME_LIMIT))))
    memory_limit = min(524288, max(65536, int(prob.get("memory_limit_kb", DEFAULT_MEMORY_LIMIT_KB))))
    summary = provider.evaluate_test_cases(
        source_code,
        language,
        cases,
        cpu_time_limit=cpu_limit,
        memory_limit_kb=memory_limit,
    )
    sanitized_results = _sanitize_case_list_for_client(summary["results"])
    score = _compute_weighted_score(prob, cases, sanitized_results)
    max_points = int(prob.get("points", CODING_DIFFICULTY_POINTS.get(prob["difficulty"], 0)))
    eval_status = _evaluation_status_from_summary(summary["passed_count"], summary["total_count"])
    return {
        "problem_id": prob["id"],
        "language": language,
        "submitted_code": source_code,
        "evaluation_status": eval_status,
        "overall_verdict": summary["overall_verdict"],
        "passed_test_cases": summary["passed_count"],
        "total_test_cases": summary["total_count"],
        "visible_passed": summary["visible_passed"],
        "visible_total": summary["visible_total"],
        "hidden_passed": summary["hidden_passed"],
        "hidden_total": summary["hidden_total"],
        "score": score,
        "max_points": max_points,
        "compile_error": _truncate_output(summary.get("compile_error")),
        "max_time_ms": summary["max_time_ms"],
        "max_memory_kb": summary["max_memory_kb"],
        "submitted_at": datetime.datetime.fromtimestamp(
            evaluated_at, tz=datetime.timezone.utc
        ).isoformat(),
        "test_case_results": sanitized_results,
    }


def _select_latest_code_for_problem(
    prob: dict[str, Any],
    drafts: dict[str, Any],
    selected_lang: str,
    verified_sub: Optional[dict[str, Any]],
) -> tuple[str, Optional[str], bool]:
    """Return (language, source_code_or_none, matches_verified_submission)."""
    pid = prob["id"]
    prob_drafts = drafts.get(pid) if isinstance(drafts.get(pid), dict) else {}
    starter = prob.get("starter_code", {})

    def _is_modified(lang_key: str, code_val: Any) -> bool:
        if not isinstance(code_val, str):
            return False
        stripped = code_val.strip()
        if not stripped:
            return False
        baseline = str(starter.get(lang_key, "")).strip()
        return stripped != baseline

    chosen_lang = (
        selected_lang
        if selected_lang in coding_bank.SUPPORTED_LANGUAGES
        else CODING_DEFAULT_LANGUAGE
    )
    chosen_code: Optional[str] = None
    if _is_modified(chosen_lang, prob_drafts.get(chosen_lang)):
        chosen_code = prob_drafts[chosen_lang]
    else:
        for cand_lang in coding_bank.SUPPORTED_LANGUAGES:
            cand_code = prob_drafts.get(cand_lang)
            if _is_modified(cand_lang, cand_code):
                chosen_lang = cand_lang
                chosen_code = cand_code
                break

    if verified_sub:
        ver_lang = verified_sub.get("language")
        ver_code = verified_sub.get("submitted_code")
        if chosen_code is not None:
            if chosen_lang == ver_lang and chosen_code == ver_code:
                return chosen_lang, chosen_code, True
            return chosen_lang, chosen_code, False

        # When chosen_code is None (only empty/boilerplate code exists), allow verified match
        # strictly if the draft saved for ver_lang itself is literally still equal to ver_code.
        saved_for_ver = prob_drafts.get(ver_lang) if isinstance(ver_lang, str) else None
        if (
            isinstance(ver_lang, str)
            and isinstance(ver_code, str)
            and isinstance(saved_for_ver, str)
            and saved_for_ver == ver_code
            and saved_for_ver.strip()
            and (chosen_lang == ver_lang or chosen_lang not in prob_drafts)
        ):
            return ver_lang, ver_code, True
        return chosen_lang, None, False

    return chosen_lang, chosen_code, False


def _invalidate_stale_question_submission_locked(
    attempt: dict[str, Any], prob: dict[str, Any]
) -> None:
    """Remove verified problem result if current draft/language no longer matches verified_code."""
    q_subs = attempt.get("question_submissions")
    if not isinstance(q_subs, dict):
        return
    pid = prob["id"]
    verified = q_subs.get(pid)
    if not isinstance(verified, dict):
        return
    selected_lang = attempt.get("selected_language_by_problem", {}).get(
        pid, attempt.get("selected_language", CODING_DEFAULT_LANGUAGE)
    )
    _chosen_lang, _latest_code, matches = _select_latest_code_for_problem(
        prob, attempt.get("drafts", {}), selected_lang, verified
    )
    if not matches:
        q_subs.pop(pid, None)


def _bump_draft_seq_locked(attempt: dict[str, Any], problem_id: str) -> int:
    next_seq = int(attempt.get("mutation_seq", 0)) + 1
    attempt["mutation_seq"] = next_seq
    attempt.setdefault("draft_seq", {})[problem_id] = next_seq
    return next_seq


def _apply_code_mutation_locked(
    attempt: dict[str, Any],
    prob: dict[str, Any],
    language: str,
    code: str,
) -> int:
    """Atomically save code draft, update selected language, bump seq, and drop stale scores."""
    pid = prob["id"]
    attempt.setdefault("drafts", {}).setdefault(pid, {})[language] = code
    attempt.setdefault("selected_language_by_problem", {})[pid] = language
    attempt["selected_language"] = language
    seq = _bump_draft_seq_locked(attempt, pid)
    _invalidate_stale_question_submission_locked(attempt, prob)
    return seq


def _merge_inline_drafts_locked(
    attempt: dict[str, Any], inline_drafts: dict[str, dict[str, str]]
) -> None:
    """Merge final-submit inline drafts and sync selected language before grading."""
    problems_by_id = {p["id"]: p for p in attempt.get("problems", [])}
    drafts_store = attempt.setdefault("drafts", {})
    lang_map_store = attempt.setdefault("selected_language_by_problem", {})

    for pid, lang_map in inline_drafts.items():
        if not isinstance(lang_map, dict) or not lang_map:
            continue
        prob = problems_by_id.get(pid)
        prob_drafts = drafts_store.setdefault(pid, {})
        starter = (prob or {}).get("starter_code", {})

        changed_langs = [
            lang for lang, new_code in lang_map.items() if prob_drafts.get(lang) != new_code
        ]
        prob_drafts.update(lang_map)

        target_lang: Optional[str] = None
        for lang in reversed(changed_langs):
            candidate = prob_drafts.get(lang, "")
            if candidate.strip() and candidate.strip() != str(starter.get(lang, "")).strip():
                target_lang = lang
                break
        if target_lang is None and changed_langs:
            target_lang = changed_langs[-1]
        elif target_lang is None and len(lang_map) == 1:
            target_lang = next(iter(lang_map.keys()))

        if target_lang is not None:
            lang_map_store[pid] = target_lang
            attempt["selected_language"] = target_lang

        _bump_draft_seq_locked(attempt, pid)
        if prob is not None:
            _invalidate_stale_question_submission_locked(attempt, prob)


def _build_graded_result(
    attempt: dict[str, Any],
    *,
    auto_submitted: bool,
    timed_out: bool,
    submitted_at: float,
    grading_error: Optional[str] = None,
) -> dict[str, Any]:
    started_at = float(attempt["started_at"])
    duration = int(attempt.get("duration_seconds", CODING_DURATION_SECONDS))
    effective_submit = float(attempt["expires_at"]) if timed_out else submitted_at
    time_taken_seconds = (
        duration if timed_out else min(duration, max(0, int(round(effective_submit - started_at))))
    )
    drafts = attempt.get("drafts", {})
    lang_map = attempt.get("selected_language_by_problem", {})
    default_lang = attempt.get("selected_language", CODING_DEFAULT_LANGUAGE)
    q_subs = attempt.get("question_submissions", {}) if isinstance(attempt.get("question_submissions"), dict) else {}

    problem_summaries: list[dict[str, Any]] = []
    counts = {"solved": 0, "partially_solved": 0, "attempted": 0, "unattempted": 0, "pending": 0}
    total_points = 0
    earned_sum: float = 0.0
    any_pending = False

    for prob in attempt["problems"]:
        pid = prob["id"]
        max_pts = int(prob.get("points", CODING_DIFFICULTY_POINTS.get(prob["difficulty"], 0)))
        total_points += max_pts
        prob_drafts = drafts.get(pid) if isinstance(drafts.get(pid), dict) else {}
        saved_langs = sorted(str(k) for k in prob_drafts.keys())
        has_code = any(bool(str(v).strip()) for v in prob_drafts.values())
        hidden_count = len(prob.get("hidden_test_cases", []))
        sample_count = len(prob.get("sample_test_cases", []))
        total_cases = sample_count + hidden_count
        prob_lang = lang_map.get(pid, default_lang)

        verified = q_subs.get(pid) if isinstance(q_subs.get(pid), dict) else None
        chosen_lang, latest_code, matches_verified = _select_latest_code_for_problem(
            prob, drafts, prob_lang, verified
        )

        if verified and matches_verified:
            eval_status = verified["evaluation_status"]
            prob_score = verified["score"]
            earned_sum += float(prob_score)
            counts[eval_status] = counts.get(eval_status, 0) + 1
            problem_summaries.append(
                {
                    "problem_id": pid,
                    "title": prob["title"],
                    "difficulty": prob["difficulty"],
                    "topic": prob["topic"],
                    "points": max_pts,
                    "selected_language": verified.get("language", chosen_lang),
                    "saved_languages": saved_langs,
                    "has_saved_code": has_code,
                    "evaluation_status": eval_status,
                    "overall_verdict": verified.get("overall_verdict"),
                    "passed_test_cases": verified.get("passed_test_cases"),
                    "total_test_cases": verified.get("total_test_cases", total_cases),
                    "visible_passed": verified.get("visible_passed", 0),
                    "visible_total": verified.get("visible_total", sample_count),
                    "hidden_passed": verified.get("hidden_passed", 0),
                    "hidden_total": verified.get("hidden_total", hidden_count),
                    "score": prob_score,
                    "max_time_ms": verified.get("max_time_ms"),
                    "max_memory_kb": verified.get("max_memory_kb"),
                    "test_case_results": _sanitize_case_list_for_client(
                        verified.get("test_case_results", [])
                    ),
                }
            )
        elif latest_code is None:
            counts["unattempted"] += 1
            problem_summaries.append(
                {
                    "problem_id": pid,
                    "title": prob["title"],
                    "difficulty": prob["difficulty"],
                    "topic": prob["topic"],
                    "points": max_pts,
                    "selected_language": prob_lang,
                    "saved_languages": saved_langs,
                    "has_saved_code": has_code,
                    "evaluation_status": "unattempted",
                    "overall_verdict": "unattempted",
                    "passed_test_cases": 0,
                    "total_test_cases": total_cases,
                    "visible_passed": 0,
                    "visible_total": sample_count,
                    "hidden_passed": 0,
                    "hidden_total": hidden_count,
                    "score": 0,
                    "max_time_ms": None,
                    "max_memory_kb": None,
                    "test_case_results": [],
                }
            )
        else:
            any_pending = True
            counts["pending"] += 1
            problem_summaries.append(
                {
                    "problem_id": pid,
                    "title": prob["title"],
                    "difficulty": prob["difficulty"],
                    "topic": prob["topic"],
                    "points": max_pts,
                    "selected_language": chosen_lang,
                    "saved_languages": saved_langs,
                    "has_saved_code": has_code,
                    "evaluation_status": "pending_execution",
                    "overall_verdict": None,
                    "passed_test_cases": None,
                    "total_test_cases": total_cases,
                    "visible_passed": None,
                    "visible_total": sample_count,
                    "hidden_passed": None,
                    "hidden_total": hidden_count,
                    "score": None,
                    "max_time_ms": None,
                    "max_memory_kb": None,
                    "test_case_results": [],
                }
            )

    if any_pending:
        provisional = True
        grading_status = "pending_execution"
        final_score = None
        grading_note = (
            f"Assessment locked and drafts preserved, but grading is pending because execution "
            f"service was unavailable: {grading_error or 'Judge0 unreachable'}."
        )
    else:
        provisional = False
        grading_status = "completed"
        rounded = round(earned_sum, 2)
        final_score = int(round(rounded)) if abs(rounded - round(rounded)) < 1e-9 else rounded
        grading_note = "All submitted solutions were deterministically evaluated against visible and hidden test cases."

    return {
        "attempt_id": attempt["attempt_id"],
        "status": "auto_submitted" if auto_submitted else "submitted",
        "provisional": provisional,
        "grading_status": grading_status,
        "grading_unavailable": any_pending,
        "grading_error": grading_error if any_pending else None,
        "grading_note": grading_note,
        "auto_submitted": bool(auto_submitted),
        "timed_out": bool(timed_out),
        "total_problems": len(attempt["problems"]),
        "total_points": total_points,
        "score": final_score,
        "solved_count": counts["solved"],
        "partially_solved_count": counts["partially_solved"],
        "attempted_count": counts["attempted"],
        "unattempted_count": counts["unattempted"],
        "pending_count": counts["pending"],
        "duration_seconds": duration,
        "time_taken_seconds": time_taken_seconds,
        "started_at": attempt["started_at_iso"],
        "expires_at": attempt["expires_at_iso"],
        "submitted_at": datetime.datetime.fromtimestamp(submitted_at, tz=datetime.timezone.utc).isoformat(),
        "drafts": copy.deepcopy(drafts),
        "problem_summaries": problem_summaries,
    }


def _finalize_coding_attempt_with_held_lock(
    attempt_id: str,
    *,
    retry_pending_only: bool = False,
    auto_submitted: bool = False,
    timed_out: bool = False,
    now: float = 0.0,
    attempts_dir: Optional[str] = None,
    inline_drafts: Optional[dict[str, dict[str, str]]] = None,
    reject_if_finalized: bool = False,
) -> dict[str, Any]:
    """Core finalization & pending-retry grader (caller MUST hold attempt exec_lock)."""
    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id, attempts_dir=attempts_dir)
        status = attempt.get("status")

        if retry_pending_only:
            if status not in ("submitted", "auto_submitted"):
                raise HTTPException(
                    status_code=409,
                    detail="Coding assessment must be submitted before retrying grading.",
                )
            existing_result = attempt.get("result") or {}
            if existing_result.get("grading_status") != "pending_execution":
                raise HTTPException(
                    status_code=409,
                    detail="Grading for this coding assessment has already been completed.",
                )
            eff_auto = bool(existing_result.get("auto_submitted", status == "auto_submitted"))
            eff_timed_out = bool(existing_result.get("timed_out", False))
            eff_submitted_at = float(attempt.get("submitted_at") or now)
        else:
            eff_auto = auto_submitted
            eff_timed_out = timed_out
            eff_submitted_at = now
            if status in ("submitted", "auto_submitted"):
                if reject_if_finalized:
                    raise HTTPException(
                        status_code=409,
                        detail="This coding assessment has already been finalized and cannot be modified.",
                    )
                if attempt.get("result"):
                    return copy.deepcopy(attempt["result"])
            if status != "in_progress" or attempt.get("expires_at") is None:
                raise HTTPException(status_code=409, detail="Coding assessment is not active.")
            if inline_drafts:
                _merge_inline_drafts_locked(attempt, inline_drafts)
                _save_coding_attempt(attempt, attempts_dir=attempts_dir)

        problems_snapshot = copy.deepcopy(attempt.get("problems", []))
        drafts_snapshot = copy.deepcopy(attempt.get("drafts", {}))
        lang_map_snapshot = copy.deepcopy(attempt.get("selected_language_by_problem", {}))
        default_lang = attempt.get("selected_language", CODING_DEFAULT_LANGUAGE)
        existing_subs = copy.deepcopy(attempt.get("question_submissions", {}))

    # Grade unverified modified problems outside _coding_storage_lock
    newly_verified: dict[str, dict[str, Any]] = {}
    grading_error: Optional[str] = None
    provider = _get_sandbox_provider()
    eval_ts = now if retry_pending_only else eff_submitted_at

    for prob in problems_snapshot:
        pid = prob["id"]
        prob_lang = lang_map_snapshot.get(pid, default_lang)
        verified = existing_subs.get(pid) if isinstance(existing_subs.get(pid), dict) else None
        chosen_lang, latest_code, matches_verified = _select_latest_code_for_problem(
            prob, drafts_snapshot, prob_lang, verified
        )
        if matches_verified or latest_code is None:
            continue
        try:
            newly_verified[pid] = _evaluate_problem_submission(
                provider,
                prob,
                chosen_lang,
                latest_code,
                evaluated_at=eval_ts,
            )
        except SandboxError as exc:
            # Preserve attempt, drafts, and prior verified submissions; mark remaining ungraded pending
            grading_error = exc.detail
            break

    with _coding_storage_lock:
        latest_attempt = _load_coding_attempt(attempt_id, attempts_dir=attempts_dir)
        latest_status = latest_attempt.get("status")

        if retry_pending_only:
            if latest_status not in ("submitted", "auto_submitted"):
                raise HTTPException(
                    status_code=409,
                    detail="Coding assessment must be submitted before retrying grading.",
                )
            latest_existing_result = latest_attempt.get("result") or {}
            if latest_existing_result.get("grading_status") != "pending_execution":
                raise HTTPException(
                    status_code=409,
                    detail="Grading for this coding assessment has already been completed.",
                )
            eff_auto = bool(
                latest_existing_result.get("auto_submitted", latest_status == "auto_submitted")
            )
            eff_timed_out = bool(latest_existing_result.get("timed_out", False))
            eff_submitted_at = float(latest_attempt.get("submitted_at") or eff_submitted_at)
        else:
            if latest_status in ("submitted", "auto_submitted"):
                if reject_if_finalized:
                    raise HTTPException(
                        status_code=409,
                        detail="This coding assessment has already been finalized and cannot be modified.",
                    )
                if latest_attempt.get("result"):
                    return copy.deepcopy(latest_attempt["result"])
            if latest_status != "in_progress" or latest_attempt.get("expires_at") is None:
                raise HTTPException(status_code=409, detail="Coding assessment is not active.")

        subs_store = latest_attempt.setdefault("question_submissions", {})
        subs_store.update(newly_verified)

        problems_by_id = {p["id"]: p for p in latest_attempt.get("problems", [])}
        for stale_pid in list(subs_store.keys()):
            prob_obj = problems_by_id.get(stale_pid)
            if prob_obj is not None:
                _invalidate_stale_question_submission_locked(latest_attempt, prob_obj)

        result = _build_graded_result(
            latest_attempt,
            auto_submitted=eff_auto,
            timed_out=eff_timed_out,
            submitted_at=eff_submitted_at,
            grading_error=grading_error,
        )
        latest_attempt["status"] = result["status"]
        latest_attempt["submitted_at"] = eff_submitted_at
        latest_attempt["submitted_at_iso"] = result["submitted_at"]
        latest_attempt["result"] = result
        _save_coding_attempt(latest_attempt, attempts_dir=attempts_dir)

        owner = latest_attempt.get("client_session")
        if owner and _coding_session_active.get(owner) == attempt_id:
            _coding_session_active.pop(owner, None)
        _prune_idempotency_keys_locked(now or eff_submitted_at, remove_attempt_id=attempt_id)
        _prune_rate_history_locked(now or eff_submitted_at)
        _coding_hint_inflight_slots.pop(attempt_id, None)

        return copy.deepcopy(result)


def _finalize_coding_attempt_safe(
    attempt_id: str,
    *,
    retry_pending_only: bool = False,
    auto_submitted: bool = False,
    timed_out: bool = False,
    now: float = 0.0,
    attempts_dir: Optional[str] = None,
    inline_drafts: Optional[dict[str, dict[str, str]]] = None,
    reject_if_finalized: bool = False,
) -> dict[str, Any]:
    """Acquire attempt execution lock safely outside storage locks and finalize or retry grading."""
    with _use_attempt_exec_lock(attempt_id):
        return _finalize_coding_attempt_with_held_lock(
            attempt_id,
            retry_pending_only=retry_pending_only,
            auto_submitted=auto_submitted,
            timed_out=timed_out,
            now=now,
            attempts_dir=attempts_dir,
            inline_drafts=inline_drafts,
            reject_if_finalized=reject_if_finalized,
        )


def recover_interrupted_coding_attempts(attempts_dir: Optional[str] = None) -> dict[str, int]:
    """Recover persisted coding attempts on startup without resetting active timers."""
    target_dir = attempts_dir or _CODING_ATTEMPTS_DIR
    now = time.time()
    summary = {"active_restored": 0, "expired_finalized": 0, "corrupt_failed": 0}
    expired_entries: list[tuple[str, float]] = []

    with _coding_storage_lock:
        _coding_session_active.clear()
        _prune_idempotency_keys_locked(now)
        _prune_rate_history_locked(now)
        idle_locks = [aid for aid, entry in _coding_attempt_exec_locks.items() if entry.users == 0]
        for aid in idle_locks:
            _coding_attempt_exec_locks.pop(aid, None)
        idle_hint_locks = [key for key, entry in _coding_attempt_hint_locks.items() if entry.users == 0]
        for key in idle_hint_locks:
            _coding_attempt_hint_locks.pop(key, None)
        _coding_hint_inflight_slots.clear()

        for filepath in _list_coding_attempt_files(attempts_dir=target_dir):
            try:
                with open(filepath, "r", encoding="utf-8") as handle:
                    attempt = json.load(handle)
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            if not isinstance(attempt, dict) or not attempt.get("attempt_id"):
                continue

            status = attempt.get("status")
            if status in ("submitted", "auto_submitted", "failed"):
                _prune_idempotency_keys_locked(now, remove_attempt_id=attempt.get("attempt_id"))
                continue

            started_at = attempt.get("started_at")
            expires_at = attempt.get("expires_at")
            problems = attempt.get("problems")
            if (
                status != "in_progress"
                or started_at is None
                or expires_at is None
                or not isinstance(problems, list)
                or len(problems) != CODING_TOTAL_PROBLEMS
            ):
                attempt["status"] = "failed"
                attempt["error"] = "Coding assessment attempt was interrupted in an incomplete state."
                _save_coding_attempt(attempt, attempts_dir=target_dir)
                _prune_idempotency_keys_locked(now, remove_attempt_id=attempt.get("attempt_id"))
                summary["corrupt_failed"] += 1
                continue

            if now >= float(expires_at):
                expired_entries.append((attempt["attempt_id"], float(expires_at)))
            else:
                owner = attempt.get("client_session")
                if owner:
                    _coding_session_active[owner] = attempt["attempt_id"]
                idem = attempt.get("idempotency_key")
                if idem:
                    _coding_idempotency_keys[idem] = (now, attempt["attempt_id"])
                summary["active_restored"] += 1

    # Finalize expired attempts strictly outside _coding_storage_lock to preserve lock ordering
    for exp_id, exp_at in expired_entries:
        _finalize_coding_attempt_safe(
            exp_id,
            auto_submitted=True,
            timed_out=True,
            now=exp_at,
            attempts_dir=target_dir,
        )
        summary["expired_finalized"] += 1

    return summary


# ---------------------------------------------------------------------------
# FastAPI endpoints
# ---------------------------------------------------------------------------


@router.post("/start")
async def start_coding_assessment(
    x_client_session: Optional[str] = Header(default=None),
    x_idempotency_key: Optional[str] = Header(default=None),
    x_supersede_attempt: Optional[str] = Header(default=None),
):
    """Create a 3-problem 90-minute coding assessment attempt or return idempotent duplicate."""
    clean_session = _normalize_header_token(x_client_session)
    clean_idem = _normalize_header_token(x_idempotency_key)
    clean_supersede = _normalize_header_token(x_supersede_attempt)

    for _ in range(3):
        expired_to_finalize: Optional[tuple[str, float]] = None

        with _coding_storage_lock:
            now = time.time()
            _prune_idempotency_keys_locked(now)
            _prune_rate_history_locked(now)

            # 1. Exact idempotency key replay returns existing active attempt without duplicating or resetting timer
            if clean_idem and clean_idem in _coding_idempotency_keys:
                _ts, prev_id = _coding_idempotency_keys[clean_idem]
                try:
                    existing = _load_coding_attempt(prev_id)
                    if existing.get("client_session") == clean_session:
                        if existing.get("status") == "in_progress":
                            if now >= float(existing["expires_at"]):
                                expired_to_finalize = (existing["attempt_id"], now)
                            else:
                                return _public_coding_payload(existing, now=now)
                except HTTPException:
                    _coding_idempotency_keys.pop(clean_idem, None)

            # 2. Prevent accidental duplicate creation for the same active client session
            if expired_to_finalize is None and clean_session:
                if clean_supersede and _coding_session_active.get(clean_session) == clean_supersede:
                    _coding_session_active.pop(clean_session, None)

                active_id = _coding_session_active.get(clean_session)
                if active_id:
                    try:
                        active_attempt = _load_coding_attempt(active_id)
                    except HTTPException:
                        _coding_session_active.pop(clean_session, None)
                        active_attempt = None

                    if active_attempt is not None:
                        if active_attempt.get("status") == "in_progress":
                            if now >= float(active_attempt["expires_at"]):
                                expired_to_finalize = (active_attempt["attempt_id"], now)
                            else:
                                raise HTTPException(
                                    status_code=409,
                                    detail=(
                                        f"An active coding assessment ({active_id}) is already in progress "
                                        "for this session. Resume it or submit before starting a new one."
                                    ),
                                )
                        else:
                            _coding_session_active.pop(clean_session, None)

            if expired_to_finalize is None:
                exclude_ids = _find_most_recent_attempt_problem_ids(clean_session)
                selected_problems = _select_assessment_problems(exclude_ids=exclude_ids)
                attempt_id = uuid.uuid4().hex
                expires_at = now + CODING_DURATION_SECONDS
                attempt = {
                    "attempt_id": attempt_id,
                    "client_session": clean_session,
                    "idempotency_key": clean_idem,
                    "status": "in_progress",
                    "duration_seconds": CODING_DURATION_SECONDS,
                    "total_points": CODING_TOTAL_POINTS,
                    "created_at": now,
                    "started_at": now,
                    "expires_at": expires_at,
                    "started_at_iso": datetime.datetime.fromtimestamp(
                        now, tz=datetime.timezone.utc
                    ).isoformat(),
                    "expires_at_iso": datetime.datetime.fromtimestamp(
                        expires_at, tz=datetime.timezone.utc
                    ).isoformat(),
                    "problems": selected_problems,
                    "drafts": {prob["id"]: {} for prob in selected_problems},
                    "question_submissions": {},
                    "hints": {prob["id"]: {} for prob in selected_problems},
                    "mutation_seq": 0,
                    "draft_seq": {prob["id"]: 0 for prob in selected_problems},
                    "selected_language": CODING_DEFAULT_LANGUAGE,
                    "selected_language_by_problem": {
                        prob["id"]: CODING_DEFAULT_LANGUAGE for prob in selected_problems
                    },
                    "current_index": 0,
                    "submitted_at": None,
                    "submitted_at_iso": None,
                    "result": None,
                }
                _save_coding_attempt(attempt)

                if clean_session:
                    _coding_session_active[clean_session] = attempt_id
                if clean_idem:
                    _coding_idempotency_keys[clean_idem] = (now, attempt_id)

                return _public_coding_payload(attempt, now=now)

        # Release _coding_storage_lock before finalizing expired prior attempt
        exp_id, exp_now = expired_to_finalize
        await asyncio.to_thread(
            _finalize_coding_attempt_safe,
            exp_id,
            auto_submitted=True,
            timed_out=True,
            now=exp_now,
        )

    raise HTTPException(
        status_code=409,
        detail="Concurrent assessment expiration in progress. Please retry starting the assessment.",
    )


@router.get("/{attempt_id}")
async def get_coding_attempt(
    attempt_id: str,
    x_client_session: Optional[str] = Header(default=None),
):
    """Restore active coding attempt or return finalized result."""
    clean_session = _normalize_header_token(x_client_session)
    should_finalize_now: Optional[float] = None
    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id)
        _enforce_session_ownership(attempt, clean_session)
        now = time.time()
        if (
            attempt.get("status") == "in_progress"
            and attempt.get("expires_at") is not None
            and now >= float(attempt["expires_at"])
        ):
            should_finalize_now = now
        else:
            return _public_coding_payload(attempt, now=now)

    return await asyncio.to_thread(
        _finalize_coding_attempt_safe,
        attempt_id,
        auto_submitted=True,
        timed_out=True,
        now=should_finalize_now,
    )


@router.patch("/{attempt_id}/draft")
async def save_coding_draft(
    attempt_id: str,
    req: CodingDraftRequest,
    x_client_session: Optional[str] = Header(default=None),
):
    """Save code drafts per problem & language, selected language, and active index."""
    clean_session = _normalize_header_token(x_client_session)
    expired_now: Optional[float] = None
    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id)
        _enforce_session_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status in ("submitted", "auto_submitted"):
            raise HTTPException(status_code=409, detail="Coding assessment has already been finalized.")
        if status != "in_progress" or attempt.get("expires_at") is None:
            raise HTTPException(status_code=409, detail="Coding assessment is not active.")

        now = time.time()
        expires_at = float(attempt["expires_at"])
        if now >= expires_at:
            expired_now = now
        else:
            problems_by_id = {p["id"]: p for p in attempt["problems"]}
            target_pid: Optional[str] = None
            target_prob: Optional[dict[str, Any]] = None
            if req.problem_id is not None:
                target_pid = str(req.problem_id).strip()
                target_prob = problems_by_id.get(target_pid)
                if target_prob is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Problem ID {req.problem_id!r} is not part of this coding attempt.",
                    )

            target_lang: Optional[str] = None
            if req.language is not None:
                target_lang = _validate_language(req.language)

            selected_lang: Optional[str] = None
            if req.selected_language is not None:
                selected_lang = _validate_language(req.selected_language)

            if req.code is not None:
                if target_prob is None or not target_pid:
                    raise HTTPException(
                        status_code=400,
                        detail="'problem_id' is required when saving 'code'.",
                    )
                code_lang = target_lang or selected_lang
                if not code_lang:
                    raise HTTPException(
                        status_code=400,
                        detail="'language' is required when saving 'code'.",
                    )
                validated_code = _validate_source_code(req.code)
                _apply_code_mutation_locked(attempt, target_prob, code_lang, validated_code)
            elif selected_lang is not None or target_lang is not None:
                chosen_lang = selected_lang or target_lang
                attempt["selected_language"] = chosen_lang
                if target_pid and target_prob is not None:
                    prev_lang = attempt.get("selected_language_by_problem", {}).get(target_pid)
                    attempt.setdefault("selected_language_by_problem", {})[target_pid] = chosen_lang
                    if prev_lang != chosen_lang:
                        _invalidate_stale_question_submission_locked(attempt, target_prob)
                        if target_pid not in attempt.get("question_submissions", {}):
                            _bump_draft_seq_locked(attempt, target_pid)

            if req.current_index is not None:
                attempt["current_index"] = max(
                    0, min(len(attempt["problems"]) - 1, int(req.current_index))
                )

            _save_coding_attempt(attempt)
            return {
                "attempt_id": attempt_id,
                "status": attempt["status"],
                "selected_language": attempt.get("selected_language", CODING_DEFAULT_LANGUAGE),
                "current_index": int(attempt.get("current_index", 0)),
                "remaining_seconds": max(0, int(math.ceil(expires_at - now))),
            }

    await asyncio.to_thread(
        _finalize_coding_attempt_safe,
        attempt_id,
        auto_submitted=True,
        timed_out=True,
        now=expired_now,
    )
    raise HTTPException(
        status_code=409,
        detail="Coding assessment timer has expired and the attempt was auto-submitted.",
    )


@router.post("/{attempt_id}/run")
async def run_coding_code(
    attempt_id: str,
    req: CodingRunRequest,
    x_client_session: Optional[str] = Header(default=None),
):
    """Run code against visible sample test cases or custom stdin via Judge0."""
    clean_session = _normalize_header_token(x_client_session)
    expired_now: Optional[float] = None

    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id)
        _enforce_session_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status in ("submitted", "auto_submitted"):
            raise HTTPException(status_code=409, detail="Coding assessment has already been finalized.")
        if status != "in_progress" or attempt.get("expires_at") is None:
            raise HTTPException(status_code=409, detail="Coding assessment is not active.")

        now = time.time()
        if now >= float(attempt["expires_at"]):
            expired_now = now
        else:
            prob = copy.deepcopy(_find_problem_in_attempt(attempt, req.problem_id))
            language = _validate_language(req.language)
            source_code = _validate_non_empty_source_code(req.source_code)
            mode = str(req.mode or "samples").strip().lower()
            if mode not in ("samples", "custom"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported run mode {req.mode!r}. Expected 'samples' or 'custom'.",
                )
            custom_stdin = _validate_custom_input(req.custom_input) if mode == "custom" else ""

            _check_execution_rate_limit(attempt, now)
            _apply_code_mutation_locked(attempt, prob, language, source_code)
            _save_coding_attempt(attempt)

    if expired_now is not None:
        await asyncio.to_thread(
            _finalize_coding_attempt_safe,
            attempt_id,
            auto_submitted=True,
            timed_out=True,
            now=expired_now,
        )
        raise HTTPException(
            status_code=409,
            detail="Coding assessment timer has expired and the attempt was auto-submitted.",
        )

    def _execute_run() -> dict[str, Any]:
        with _use_attempt_exec_lock(attempt_id):
            expired_after_wait: Optional[float] = None
            with _coding_storage_lock:
                latest = _load_coding_attempt(attempt_id)
                latest_status = latest.get("status")
                if latest_status in ("submitted", "auto_submitted"):
                    raise HTTPException(
                        status_code=409,
                        detail="Coding assessment has already been finalized.",
                    )
                if latest_status != "in_progress" or latest.get("expires_at") is None:
                    raise HTTPException(status_code=409, detail="Coding assessment is not active.")
                check_now = time.time()
                if check_now >= float(latest["expires_at"]):
                    expired_after_wait = check_now

            if expired_after_wait is not None:
                _finalize_coding_attempt_with_held_lock(
                    attempt_id,
                    auto_submitted=True,
                    timed_out=True,
                    now=expired_after_wait,
                )
                raise HTTPException(
                    status_code=409,
                    detail="Coding assessment timer has expired and the attempt was auto-submitted.",
                )

            provider = _get_sandbox_provider()
            cpu_limit = min(5.0, max(0.5, float(prob.get("time_limit_seconds", DEFAULT_CPU_TIME_LIMIT))))
            wall_limit = max(DEFAULT_WALL_TIME_LIMIT, cpu_limit * 2.5)
            memory_limit = min(
                524288, max(65536, int(prob.get("memory_limit_kb", DEFAULT_MEMORY_LIMIT_KB)))
            )

            try:
                if mode == "custom":
                    outcome = provider.execute(
                        source_code,
                        language,
                        stdin=custom_stdin,
                        cpu_time_limit=cpu_limit,
                        wall_time_limit=wall_limit,
                        memory_limit_kb=memory_limit,
                    )
                    return {
                        "attempt_id": attempt_id,
                        "problem_id": prob["id"],
                        "language": language,
                        "mode": "custom",
                        "draft_saved": True,
                        "verdict": outcome["verdict"],
                        "status_label": outcome["status_label"],
                        "stdout": _truncate_output(outcome.get("stdout")),
                        "stderr": _truncate_output(outcome.get("stderr")),
                        "compile_output": _truncate_output(outcome.get("compile_output")),
                        "time_ms": outcome.get("time_ms"),
                        "memory_kb": outcome.get("memory_kb"),
                    }

                sample_cases = _build_problem_cases(prob, include_hidden=False)
                summary = provider.evaluate_test_cases(
                    source_code,
                    language,
                    sample_cases,
                    cpu_time_limit=cpu_limit,
                    memory_limit_kb=memory_limit,
                )
                return {
                    "attempt_id": attempt_id,
                    "problem_id": prob["id"],
                    "language": language,
                    "mode": "samples",
                    "draft_saved": True,
                    "overall_verdict": summary["overall_verdict"],
                    "all_passed": summary["all_passed"],
                    "passed_count": summary["passed_count"],
                    "total_count": summary["total_count"],
                    "compile_error": _truncate_output(summary.get("compile_error")),
                    "max_time_ms": summary["max_time_ms"],
                    "max_memory_kb": summary["max_memory_kb"],
                    "results": _sanitize_case_list_for_client(summary["results"]),
                }
            except SandboxError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return await asyncio.to_thread(_execute_run)


@router.post("/{attempt_id}/questions/{question_id}/submit")
async def submit_coding_question(
    attempt_id: str,
    question_id: str,
    req: CodingQuestionSubmitRequest,
    x_client_session: Optional[str] = Header(default=None),
):
    """Evaluate a single problem against visible + hidden test cases via Judge0 and store result."""
    clean_session = _normalize_header_token(x_client_session)
    expired_now: Optional[float] = None
    captured_seq = 0

    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id)
        _enforce_session_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status in ("submitted", "auto_submitted"):
            raise HTTPException(status_code=409, detail="Coding assessment has already been finalized.")
        if status != "in_progress" or attempt.get("expires_at") is None:
            raise HTTPException(status_code=409, detail="Coding assessment is not active.")

        now = time.time()
        if now >= float(attempt["expires_at"]):
            expired_now = now
        else:
            prob = copy.deepcopy(_find_problem_in_attempt(attempt, question_id))
            language = _validate_language(req.language)
            if req.source_code is not None:
                source_code = _validate_non_empty_source_code(req.source_code)
            else:
                saved = attempt.get("drafts", {}).get(prob["id"], {}).get(language)
                if saved is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"No saved source code found for problem {prob['id']} in language {language}.",
                    )
                source_code = _validate_non_empty_source_code(saved)

            _check_execution_rate_limit(attempt, now)
            captured_seq = _apply_code_mutation_locked(attempt, prob, language, source_code)
            _save_coding_attempt(attempt)

    if expired_now is not None:
        await asyncio.to_thread(
            _finalize_coding_attempt_safe,
            attempt_id,
            auto_submitted=True,
            timed_out=True,
            now=expired_now,
        )
        raise HTTPException(
            status_code=409,
            detail="Coding assessment timer has expired and the attempt was auto-submitted.",
        )

    def _execute_question_submit() -> dict[str, Any]:
        with _use_attempt_exec_lock(attempt_id):
            expired_after_wait: Optional[float] = None
            with _coding_storage_lock:
                latest = _load_coding_attempt(attempt_id)
                latest_status = latest.get("status")
                if latest_status in ("submitted", "auto_submitted"):
                    raise HTTPException(
                        status_code=409,
                        detail="Coding assessment has already been finalized.",
                    )
                if latest_status != "in_progress" or latest.get("expires_at") is None:
                    raise HTTPException(status_code=409, detail="Coding assessment is not active.")
                check_now = time.time()
                if check_now >= float(latest["expires_at"]):
                    expired_after_wait = check_now
                else:
                    latest_seq = int((latest.get("draft_seq") or {}).get(prob["id"], 0))
                    if latest_seq != captured_seq:
                        raise HTTPException(
                            status_code=409,
                            detail="Submission was superseded by a newer code update or submission.",
                        )

            if expired_after_wait is not None:
                _finalize_coding_attempt_with_held_lock(
                    attempt_id,
                    auto_submitted=True,
                    timed_out=True,
                    now=expired_after_wait,
                )
                raise HTTPException(
                    status_code=409,
                    detail="Coding assessment timer has expired and the attempt was auto-submitted.",
                )

            provider = _get_sandbox_provider()
            try:
                verified_record = _evaluate_problem_submission(
                    provider,
                    prob,
                    language,
                    source_code,
                    evaluated_at=time.time(),
                )
            except SandboxError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

            verified_record["submitted_seq"] = captured_seq

            with _coding_storage_lock:
                refreshed = _load_coding_attempt(attempt_id)
                if refreshed.get("status") != "in_progress":
                    raise HTTPException(
                        status_code=409,
                        detail="Coding assessment has already been finalized.",
                    )
                refreshed_seq = int((refreshed.get("draft_seq") or {}).get(prob["id"], 0))
                if refreshed_seq != captured_seq:
                    raise HTTPException(
                        status_code=409,
                        detail="Submission was superseded by a newer code update or submission made during evaluation.",
                    )
                refreshed.setdefault("question_submissions", {})[prob["id"]] = verified_record
                _save_coding_attempt(refreshed)

            return {
                "attempt_id": attempt_id,
                "problem_id": prob["id"],
                "language": verified_record["language"],
                "evaluation_status": verified_record["evaluation_status"],
                "overall_verdict": verified_record["overall_verdict"],
                "passed_test_cases": verified_record["passed_test_cases"],
                "total_test_cases": verified_record["total_test_cases"],
                "visible_passed": verified_record["visible_passed"],
                "visible_total": verified_record["visible_total"],
                "hidden_passed": verified_record["hidden_passed"],
                "hidden_total": verified_record["hidden_total"],
                "score": verified_record["score"],
                "max_points": verified_record["max_points"],
                "compile_error": verified_record.get("compile_error", ""),
                "max_time_ms": verified_record["max_time_ms"],
                "max_memory_kb": verified_record["max_memory_kb"],
                "submitted_at": verified_record["submitted_at"],
                "test_case_results": _sanitize_case_list_for_client(
                    verified_record["test_case_results"]
                ),
            }

    return await asyncio.to_thread(_execute_question_submit)


@router.post("/{attempt_id}/submit")
async def submit_coding_attempt(
    attempt_id: str,
    req: Optional[CodingSubmitRequest] = None,
    x_client_session: Optional[str] = Header(default=None),
):
    """Finalize, evaluate unverified drafts via Judge0, and lock student drafts permanently."""
    clean_session = _normalize_header_token(x_client_session)
    payload = req or CodingSubmitRequest()

    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id)
        _enforce_session_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status in ("submitted", "auto_submitted"):
            raise HTTPException(
                status_code=409,
                detail="This coding assessment has already been finalized and cannot be modified.",
            )
        if status != "in_progress" or attempt.get("expires_at") is None:
            raise HTTPException(status_code=409, detail="Coding assessment is not active.")

        now = time.time()
        expires_at = float(attempt["expires_at"])
        past_grace = now > expires_at + CODING_SUBMIT_GRACE_SECONDS
        timed_out = now >= expires_at
        auto_submitted = bool(payload.auto_submitted or timed_out)

        inline_drafts: Optional[dict[str, dict[str, str]]] = None
        if payload.drafts is not None:
            valid_ids = {p["id"] for p in attempt["problems"]}
            validated_map = _validate_drafts_map(payload.drafts, valid_ids)
            if not past_grace:
                inline_drafts = validated_map

    return await asyncio.to_thread(
        _finalize_coding_attempt_safe,
        attempt_id,
        auto_submitted=auto_submitted,
        timed_out=timed_out,
        now=now,
        inline_drafts=inline_drafts,
        reject_if_finalized=True,
    )


@router.post("/{attempt_id}/retry-grading")
async def retry_coding_grading(
    attempt_id: str,
    req: Optional[CodingRetryGradingRequest] = None,
    x_client_session: Optional[str] = Header(default=None),
):
    """Idempotently retry Judge0 grading on frozen drafts while grading_status == 'pending_execution'."""
    _ = req
    clean_session = _normalize_header_token(x_client_session)

    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id)
        _enforce_session_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status not in ("submitted", "auto_submitted"):
            raise HTTPException(
                status_code=409,
                detail="Coding assessment must be submitted before retrying grading.",
            )
        existing_result = attempt.get("result") or {}
        if existing_result.get("grading_status") != "pending_execution":
            raise HTTPException(
                status_code=409,
                detail="Grading for this coding assessment has already been completed.",
            )

    return await asyncio.to_thread(
        _finalize_coding_attempt_safe,
        attempt_id,
        retry_pending_only=True,
        now=time.time(),
    )


def _build_hint_response_payload(
    attempt: dict[str, Any],
    problem_id: str,
    hint_record: dict[str, Any],
    *,
    cached: bool,
) -> dict[str, Any]:
    prob_hints = (attempt.get("hints") or {}).get(problem_id, {})
    unlocked_levels = sorted(int(k) for k in prob_hints if str(k).isdigit())
    used = _count_unlocked_hints(attempt)
    return {
        "attempt_id": attempt["attempt_id"],
        "problem_id": problem_id,
        "level": int(hint_record["level"]),
        "title": hint_record["title"],
        "focus_area": hint_record["focus_area"],
        "hint": hint_record["hint"],
        "ai_generated": True,
        "cached": bool(cached),
        "created_at": hint_record["created_at"],
        "hints_used": used,
        "hints_limit": CODING_HINT_MAX_PER_ATTEMPT,
        "hints_remaining": max(0, CODING_HINT_MAX_PER_ATTEMPT - used),
        "unlocked_levels": unlocked_levels,
    }


@router.post("/{attempt_id}/questions/{question_id}/hint")
async def request_coding_hint(
    attempt_id: str,
    question_id: str,
    req: CodingHintRequest,
    x_client_session: Optional[str] = Header(default=None),
):
    """Generate or return a cached progressive AI hint without exposing hidden tests or grading code."""
    clean_session = _normalize_header_token(x_client_session)
    expired_now: Optional[float] = None
    cached_response: Optional[dict[str, Any]] = None

    with _coding_storage_lock:
        attempt = _load_coding_attempt(attempt_id)
        _enforce_session_ownership(attempt, clean_session)
        status = attempt.get("status")
        if status in ("submitted", "auto_submitted"):
            raise HTTPException(
                status_code=409,
                detail="Hints are unavailable after the coding assessment has been finalized.",
            )
        if status != "in_progress" or attempt.get("expires_at") is None:
            raise HTTPException(status_code=409, detail="Coding assessment is not active.")

        now = time.time()
        if now >= float(attempt["expires_at"]):
            expired_now = now
        else:
            prob = copy.deepcopy(_find_problem_in_attempt(attempt, question_id))
            try:
                level = int(req.level)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="Hint level must be 1, 2, or 3.") from exc
            if isinstance(req.level, bool) or level < 1 or level > CODING_HINT_MAX_LEVEL:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid hint level. Allowed levels are 1, 2, and 3.",
                )

            prob_hints = (attempt.get("hints") or {}).get(prob["id"], {})
            if str(level) in prob_hints:
                cached_response = _build_hint_response_payload(
                    attempt, prob["id"], prob_hints[str(level)], cached=True
                )
            else:
                unlocked = sorted(int(k) for k in prob_hints if str(k).isdigit())
                expected_next = (unlocked[-1] + 1) if unlocked else 1
                if level != expected_next:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Hint level {level} is locked. Request level {expected_next} first.",
                    )
                slot_id = f"{prob['id']}:{level}"
                inflight_slots = _coding_hint_inflight_slots.get(attempt_id, set())
                effective_used = _count_unlocked_hints(attempt) + len(inflight_slots)
                if slot_id not in inflight_slots and effective_used >= CODING_HINT_MAX_PER_ATTEMPT:
                    raise HTTPException(
                        status_code=429,
                        detail=(
                            f"Maximum limit of {CODING_HINT_MAX_PER_ATTEMPT} AI hints reached for this "
                            "coding assessment attempt."
                        ),
                    )

                default_lang = attempt.get("selected_language", CODING_DEFAULT_LANGUAGE)
                prob_lang = (attempt.get("selected_language_by_problem") or {}).get(
                    prob["id"], default_lang
                )
                target_language = _validate_language(req.language) if req.language is not None else prob_lang
                prior_snapshot = copy.deepcopy(prob_hints)
                prob_public = coding_bank.public_problem_payload(prob)

    if expired_now is not None:
        await asyncio.to_thread(
            _finalize_coding_attempt_safe,
            attempt_id,
            auto_submitted=True,
            timed_out=True,
            now=expired_now,
        )
        raise HTTPException(
            status_code=409,
            detail="Coding assessment timer has expired and the attempt was auto-submitted.",
        )

    if cached_response is not None:
        return cached_response

    def _generate_and_persist_hint() -> dict[str, Any]:
        slot_id = f"{prob['id']}:{level}"
        lock_key = f"{attempt_id}:{slot_id}"
        with _use_attempt_hint_lock(lock_key):
            expired_after_wait: Optional[float] = None
            reserved_slot = False

            def _release_reserved_slot_locked() -> None:
                nonlocal reserved_slot
                if reserved_slot:
                    bucket = _coding_hint_inflight_slots.get(attempt_id)
                    if bucket is not None:
                        bucket.discard(slot_id)
                        if not bucket:
                            _coding_hint_inflight_slots.pop(attempt_id, None)
                    reserved_slot = False

            try:
                with _coding_storage_lock:
                    latest = _load_coding_attempt(attempt_id)
                    latest_status = latest.get("status")
                    if latest_status in ("submitted", "auto_submitted"):
                        raise HTTPException(
                            status_code=409,
                            detail="Hints are unavailable after the coding assessment has been finalized.",
                        )
                    if latest_status != "in_progress" or latest.get("expires_at") is None:
                        raise HTTPException(status_code=409, detail="Coding assessment is not active.")
                    check_now = time.time()
                    if check_now >= float(latest["expires_at"]):
                        expired_after_wait = check_now
                    else:
                        latest_prob_hints = (latest.get("hints") or {}).get(prob["id"], {})
                        if str(level) in latest_prob_hints:
                            return _build_hint_response_payload(
                                latest, prob["id"], latest_prob_hints[str(level)], cached=True
                            )
                        inflight_slots = _coding_hint_inflight_slots.setdefault(attempt_id, set())
                        other_inflight = len(inflight_slots - {slot_id})
                        if _count_unlocked_hints(latest) + other_inflight >= CODING_HINT_MAX_PER_ATTEMPT:
                            if not inflight_slots:
                                _coding_hint_inflight_slots.pop(attempt_id, None)
                            raise HTTPException(
                                status_code=429,
                                detail=(
                                    f"Maximum limit of {CODING_HINT_MAX_PER_ATTEMPT} AI hints reached for this "
                                    "coding assessment attempt."
                                ),
                            )
                        # Charge burst rate limit only on uncached generation attempts (never cached hits)
                        try:
                            _check_hint_rate_limit(latest, check_now)
                        except HTTPException:
                            if not inflight_slots:
                                _coding_hint_inflight_slots.pop(attempt_id, None)
                            raise
                        inflight_slots.add(slot_id)
                        reserved_slot = True

                if expired_after_wait is not None:
                    _finalize_coding_attempt_safe(
                        attempt_id,
                        auto_submitted=True,
                        timed_out=True,
                        now=expired_after_wait,
                    )
                    raise HTTPException(
                        status_code=409,
                        detail="Coding assessment timer has expired and the attempt was auto-submitted.",
                    )

                prompt = _build_coding_hint_prompt(prob_public, level, target_language, prior_snapshot)
                raw_parsed = _call_groq_for_coding_hint(prompt)
                validated = _validate_and_sanitize_hint(raw_parsed, prob, level)

                hint_record = {
                    "level": level,
                    "title": validated["title"],
                    "focus_area": validated["focus_area"],
                    "hint": validated["hint"],
                    "language": target_language,
                    "ai_generated": True,
                    "created_at": datetime.datetime.fromtimestamp(
                        time.time(), tz=datetime.timezone.utc
                    ).isoformat(),
                }

                with _coding_storage_lock:
                    refreshed = _load_coding_attempt(attempt_id)
                    if refreshed.get("status") != "in_progress":
                        _release_reserved_slot_locked()
                        raise HTTPException(
                            status_code=409,
                            detail="Coding assessment has already been finalized.",
                        )
                    hints_store = refreshed.setdefault("hints", {})
                    prob_store = hints_store.setdefault(prob["id"], {})
                    if str(level) in prob_store:
                        _release_reserved_slot_locked()
                        return _build_hint_response_payload(
                            refreshed, prob["id"], prob_store[str(level)], cached=True
                        )
                    inflight_slots = _coding_hint_inflight_slots.get(attempt_id, set())
                    other_inflight = len(inflight_slots - {slot_id})
                    if _count_unlocked_hints(refreshed) + other_inflight >= CODING_HINT_MAX_PER_ATTEMPT:
                        _release_reserved_slot_locked()
                        raise HTTPException(
                            status_code=429,
                            detail=(
                                f"Maximum limit of {CODING_HINT_MAX_PER_ATTEMPT} AI hints reached for this "
                                "coding assessment attempt."
                            ),
                        )
                    prob_store[str(level)] = hint_record
                    _release_reserved_slot_locked()
                    _save_coding_attempt(refreshed)
                    return _build_hint_response_payload(refreshed, prob["id"], hint_record, cached=False)
            finally:
                if reserved_slot:
                    with _coding_storage_lock:
                        _release_reserved_slot_locked()

    return await asyncio.to_thread(_generate_and_persist_hint)

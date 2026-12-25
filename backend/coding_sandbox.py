"""Sandboxed remote code execution provider backed by a Judge0-compatible API.

Default endpoint: OnlineCompiler.io (https://api.onlinecompiler.io/api/judge0).

Security invariants:
- NEVER executes submitted student code inside the FastAPI process or on the host OS.
- NEVER silently falls back to local execution or another external service.
- Always strips hidden test case inputs, expected outputs, and raw stdout from client payloads.
"""

from __future__ import annotations

import base64
import html
import os
import random
import re
import threading
import time
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

DEFAULT_JUDGE0_URL = "https://api.onlinecompiler.io/api/judge0"
DEFAULT_MAX_CONCURRENT_EXECUTIONS = 3
MAX_SOURCE_CODE_BYTES = 65536
MAX_STDIN_BYTES = 262144
DEFAULT_CPU_TIME_LIMIT = 2.0
DEFAULT_WALL_TIME_LIMIT = 5.0
DEFAULT_MEMORY_LIMIT_KB = 262144  # 256 MB

_HTML_MARKER_RE = re.compile(
    r"<!doctype\s+html|<html\b|<head\b|<body\b|<title\b|<script\b|<style\b|<div\b|<p\b|<h[1-6]\b|<br\b|</[a-z]+>",
    re.IGNORECASE,
)
_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _is_onlinecompiler_url(base_url: str) -> bool:
    """Return True when the Judge0 endpoint targets onlinecompiler.io."""
    host = (urlparse(str(base_url or "").strip()).hostname or "").lower().rstrip(".")
    return host == "onlinecompiler.io" or host.endswith(".onlinecompiler.io")


def _clean_upstream_error_text(raw_text: Any, *, max_len: int = 240) -> str:
    """Strip raw HTML error pages (e.g. Cloudflare/proxy 502) into concise plain text."""
    text = str(raw_text or "").strip()
    if not text:
        return ""
    if _HTML_MARKER_RE.search(text):
        title_match = _HTML_TITLE_RE.search(text)
        if title_match:
            title_text = html.unescape(_HTML_TAG_RE.sub(" ", title_match.group(1)))
            title_text = " ".join(title_text.split()).strip()
            if title_text:
                return title_text[:max_len]
        return ""
    collapsed = " ".join(text.split())
    if len(collapsed) > max_len:
        return collapsed[: max_len - 3].rstrip() + "..."
    return collapsed

_JUDGE0_RESULT_FIELDS = (
    "token,stdout,stderr,compile_output,message,time,memory,status,exit_code,exit_signal"
)

# Official Judge0 CE modern language runtimes (configurable via JUDGE0_LANG_ID_<LANG>)
LANGUAGE_SPECS: dict[str, dict[str, Any]] = {
    "python": {
        "id": 113,
        "name": "Python (3.14)",
        "env_var": "JUDGE0_LANG_ID_PYTHON",
        "compiler_options": None,
        "compatible_prefixes": (
            "python (3.12",
            "python (3.13",
            "python (3.14",
            "python (3.11",
            "python (3.",
        ),
    },
    "java": {
        "id": 91,
        "name": "Java (JDK 17.0.6)",
        "env_var": "JUDGE0_LANG_ID_JAVA",
        "compiler_options": None,
        "compatible_prefixes": (
            "java (jdk 17",
            "java (jdk 18",
            "java (jdk 19",
            "java (jdk 2",
            "java (openjdk 17",
            "java (openjdk 18",
            "java (openjdk 19",
            "java (openjdk 2",
        ),
    },
    "cpp": {
        "id": 105,
        "name": "C++ (GCC 14.1.0)",
        "env_var": "JUDGE0_LANG_ID_CPP",
        "compiler_options": "-std=c++17",
        "compatible_prefixes": (
            "c++ (gcc 1",
            "c++ (gcc 9",
            "c++ (clang 1",
        ),
    },
    "javascript": {
        "id": 102,
        "name": "JavaScript (Node.js 22.08.0)",
        "env_var": "JUDGE0_LANG_ID_JAVASCRIPT",
        "compiler_options": None,
        "compatible_prefixes": (
            "javascript (node.js 24",
            "javascript (node.js 22",
            "javascript (node.js 20",
            "javascript (node.js 18",
        ),
    },
}


def configured_language_id(language: str) -> int:
    """Resolve the configured Judge0 language ID, honoring env overrides safely."""
    key = str(language or "").strip().lower()
    if key not in LANGUAGE_SPECS:
        raise SandboxValidationError(
            f"Unsupported language {language!r}. Supported: {', '.join(LANGUAGE_SPECS.keys())}."
        )
    spec = LANGUAGE_SPECS[key]
    env_var = spec.get("env_var")
    raw_override = (os.getenv(env_var) or "").strip() if env_var else ""
    if raw_override:
        try:
            parsed = int(raw_override)
        except ValueError as exc:
            raise SandboxValidationError(
                f"Invalid integer in {env_var}={raw_override!r}."
            ) from exc
        if parsed <= 0:
            raise SandboxValidationError(
                f"{env_var} must be a positive integer, got {parsed}."
            )
        return parsed
    return int(spec["id"])


def is_compatible_runtime_name(language: str, remote_name: str) -> bool:
    """Return True if a Judge0 /languages name matches the required modern runtime family."""
    key = str(language or "").strip().lower()
    spec = LANGUAGE_SPECS.get(key)
    if not spec:
        return False
    lowered = str(remote_name or "").strip().lower()
    return any(lowered.startswith(prefix) for prefix in spec["compatible_prefixes"])


class SandboxError(Exception):
    """Base error for sandboxed code execution failures."""

    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.detail = detail
        self.status_code = int(status_code)


class SandboxValidationError(SandboxError):
    """Raised when submission inputs fail validation before or at Judge0."""

    def __init__(self, detail: str):
        super().__init__(detail, status_code=400)


class SandboxRateLimitError(SandboxError):
    """Raised when Judge0 rejects submissions due to rate limits (HTTP 429)."""

    def __init__(self, detail: str = "Code execution rate limit exceeded. Please wait briefly and try again."):
        super().__init__(detail, status_code=429)


class SandboxOverloadError(SandboxError):
    """Raised when Judge0 queue is full (HTTP 503) or polling times out waiting in queue."""

    def __init__(self, detail: str = "Code execution queue is currently busy. Please retry shortly."):
        super().__init__(detail, status_code=503)


class SandboxUnavailableError(SandboxError):
    """Raised when the official Judge0 CE service is unreachable or returns an internal error."""

    def __init__(self, detail: str = "Remote Judge0 execution service is temporarily unavailable."):
        super().__init__(detail, status_code=503)


def _b64_encode(value: Optional[str]) -> str:
    raw = (value or "").encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def _b64_decode(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        return str(value)
    cleaned = "".join(value.split())
    if not cleaned:
        return ""
    try:
        return base64.b64decode(cleaned, validate=False).decode("utf-8", errors="replace")
    except Exception:
        return value


def normalize_output(text: Optional[str]) -> str:
    """Normalize line endings and trailing whitespace per line for deterministic judging."""
    if not text:
        return ""
    normalized_lines = [
        line.rstrip() for line in str(text).replace("\r\n", "\n").splitlines()
    ]
    return "\n".join(normalized_lines).strip()


def _parse_time_ms(raw_time: Any) -> Optional[int]:
    if raw_time is None or raw_time == "":
        return None
    try:
        return max(0, int(round(float(raw_time) * 1000)))
    except (TypeError, ValueError):
        return None


def _parse_memory_kb(raw_memory: Any) -> Optional[int]:
    if raw_memory is None or raw_memory == "":
        return None
    try:
        return max(0, int(round(float(raw_memory))))
    except (TypeError, ValueError):
        return None


def _is_memory_limit_exceeded(
    status_id: int,
    description: str,
    message: str,
    stderr: str,
    exit_signal: Optional[int],
    memory_kb: Optional[int],
    memory_limit_kb: int,
) -> bool:
    combined = f"{description} {message}".lower()
    if "memory limit" in combined or "mle" in combined:
        return True
    if status_id in (7, 10, 11, 12):
        if exit_signal == 9:
            return True
        if memory_kb is not None and memory_limit_kb > 0 and memory_kb >= int(memory_limit_kb * 0.95):
            return True
        lower_err = stderr.lower()
        if any(marker in lower_err for marker in ("memoryerror", "outofmemoryerror", "std::bad_alloc")):
            return True
    return False


def normalize_judge0_result(
    payload: dict[str, Any],
    *,
    expected_output: Optional[str] = None,
    memory_limit_kb: int = DEFAULT_MEMORY_LIMIT_KB,
) -> dict[str, Any]:
    """Normalize raw Judge0 submission JSON (base64_encoded=true) into clean deterministic fields."""
    status_obj = payload.get("status")
    if not isinstance(status_obj, dict):
        raise SandboxUnavailableError("Judge0 returned a response without a valid status object.")

    try:
        status_id = int(status_obj.get("id"))
    except (TypeError, ValueError) as exc:
        raise SandboxUnavailableError("Judge0 returned an invalid status ID.") from exc

    description = str(status_obj.get("description") or "").strip()
    stdout = _b64_decode(payload.get("stdout"))
    stderr = _b64_decode(payload.get("stderr"))
    compile_output = _b64_decode(payload.get("compile_output"))
    message = _b64_decode(payload.get("message"))
    time_ms = _parse_time_ms(payload.get("time"))
    memory_kb = _parse_memory_kb(payload.get("memory"))
    exit_code = payload.get("exit_code")
    exit_signal = payload.get("exit_signal")
    token = str(payload.get("token") or "")

    if status_id == 13:
        clean_msg = _clean_upstream_error_text(message)
        detail = f"Judge0 reported an internal execution error{f': {clean_msg}' if clean_msg else '.'}"
        raise SandboxUnavailableError(detail)

    if status_id == 3:
        if expected_output is not None and normalize_output(stdout) != normalize_output(expected_output):
            verdict = "wrong_answer"
            passed = False
            status_label = "Wrong Answer"
        else:
            verdict = "accepted"
            passed = True
            status_label = "Accepted"
    elif status_id == 4:
        verdict = "wrong_answer"
        passed = False
        status_label = "Wrong Answer"
    elif status_id == 5:
        verdict = "time_limit_exceeded"
        passed = False
        status_label = "Time Limit Exceeded"
    elif status_id in (6, 14):
        verdict = "compilation_error"
        passed = False
        status_label = description or "Compilation Error"
    elif status_id in (7, 8, 9, 10, 11, 12):
        if _is_memory_limit_exceeded(
            status_id,
            description,
            message,
            stderr,
            exit_signal if isinstance(exit_signal, int) else None,
            memory_kb,
            memory_limit_kb,
        ):
            verdict = "memory_limit_exceeded"
            status_label = "Memory Limit Exceeded"
        else:
            verdict = "runtime_error"
            status_label = description or "Runtime Error"
        passed = False
    else:
        raise SandboxUnavailableError(
            f"Unexpected Judge0 status ID {status_id} ({description or 'unknown'})."
        )

    return {
        "token": token,
        "status_id": status_id,
        "status_label": status_label,
        "verdict": verdict,
        "passed": passed,
        "stdout": stdout,
        "stderr": stderr,
        "compile_output": compile_output,
        "message": message,
        "time_ms": time_ms,
        "memory_kb": memory_kb,
        "exit_code": exit_code,
        "exit_signal": exit_signal,
    }


def sanitize_test_case_outcome(
    case_index: int,
    outcome: dict[str, Any],
    *,
    is_hidden: bool,
    case_input: Optional[str] = None,
    expected_output: Optional[str] = None,
) -> dict[str, Any]:
    """Strip hidden inputs, expected outputs, and stdout from client-facing test results."""
    base = {
        "case_index": int(case_index),
        "is_hidden": bool(is_hidden),
        "passed": bool(outcome["passed"]),
        "verdict": outcome["verdict"],
        "status_label": outcome["status_label"],
        "time_ms": outcome["time_ms"],
        "memory_kb": outcome["memory_kb"],
    }
    if not is_hidden:
        base["input"] = case_input or ""
        base["expected_output"] = expected_output or ""
        base["actual_output"] = outcome["stdout"]
        base["stderr"] = outcome["stderr"]
        base["compile_output"] = outcome["compile_output"]
    return base


class Judge0Provider:
    """HTTP client adapter for Judge0-compatible APIs (default: OnlineCompiler.io)."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        *,
        api_key: Optional[str] = None,
        http_client: Optional[httpx.Client] = None,
        request_timeout: float = 10.0,
        poll_timeout_seconds: float = 25.0,
        poll_interval_seconds: float = 0.4,
        max_retries: int = 2,
        retry_base_delay: float = 0.6,
        verify_languages_on_use: bool = True,
        max_concurrent_executions: int = DEFAULT_MAX_CONCURRENT_EXECUTIONS,
    ):
        env_base_url = (os.getenv("JUDGE0_BASE_URL") or "").strip()
        env_legacy_url = (os.getenv("JUDGE0_API_URL") or "").strip()
        resolved_url = (base_url or env_base_url or env_legacy_url or DEFAULT_JUDGE0_URL).rstrip("/")
        self.base_url = resolved_url
        env_api_key = (os.getenv("JUDGE0_API_KEY") or "").strip()
        self.api_key = (api_key if api_key is not None else env_api_key).strip()
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=request_timeout)
        self.poll_timeout_seconds = float(poll_timeout_seconds)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.max_retries = max(0, int(max_retries))
        self.retry_base_delay = float(retry_base_delay)
        self.verify_languages_on_use = bool(verify_languages_on_use)
        # OnlineCompiler.io free tier allows max 4 simultaneous runs; cap at <= 3 by default.
        self.max_concurrent_executions = max(
            1, min(DEFAULT_MAX_CONCURRENT_EXECUTIONS, int(max_concurrent_executions))
        )
        self._execution_semaphore = threading.BoundedSemaphore(self.max_concurrent_executions)
        self._verified_languages: Optional[dict[str, dict[str, Any]]] = None

    def _auth_headers(self) -> Optional[dict[str, str]]:
        if self.api_key:
            return {"X-Auth-Token": self.api_key}
        return None

    def _scrub_and_clean_error(self, raw_text: Any) -> str:
        cleaned = _clean_upstream_error_text(raw_text)
        if cleaned and self.api_key and len(self.api_key) >= 6:
            cleaned = cleaned.replace(self.api_key, "[redacted]")
        return cleaned

    def _extract_error_message(self, response: httpx.Response, parsed: Optional[dict[str, Any]]) -> str:
        raw = (parsed or {}).get("error") or (parsed or {}).get("message")
        if raw is None or not str(raw).strip():
            raw = (response.text or "")[:8192]
        return self._scrub_and_clean_error(raw)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def supported_languages(self) -> list[dict[str, Any]]:
        return [
            {
                "key": key,
                "name": (self._verified_languages or {}).get(key, {}).get("name", spec["name"]),
                "language_id": (
                    (self._verified_languages or {}).get(key, {}).get("id")
                    or configured_language_id(key)
                ),
                "compiler_options": spec.get("compiler_options"),
            }
            for key, spec in LANGUAGE_SPECS.items()
        ]

    def resolve_language_id(self, language: str) -> int:
        key = str(language or "").strip().lower()
        target_id = configured_language_id(key)
        if self._verified_languages and key in self._verified_languages:
            return int(self._verified_languages[key]["id"])
        return target_id

    def _fetch_languages_catalog(self) -> list[dict[str, Any]]:
        try:
            response = self._client.get(
                f"{self.base_url}/languages",
                headers=self._auth_headers(),
            )
        except httpx.TimeoutException as exc:
            raise SandboxUnavailableError(
                f"Timed out contacting Judge0 languages endpoint: {self._scrub_and_clean_error(exc)}"
            ) from exc
        except httpx.RequestError as exc:
            raise SandboxUnavailableError(
                f"Could not reach Judge0 languages endpoint: {self._scrub_and_clean_error(exc)}"
            ) from exc

        if response.status_code == 429:
            err_msg = self._extract_error_message(response, None)
            raise SandboxRateLimitError(
                f"Judge0 /languages rate limit exceeded{f': {err_msg}' if err_msg else '.'}"
            )
        if response.status_code >= 400:
            parsed: Optional[dict[str, Any]] = None
            try:
                raw_json = response.json()
                if isinstance(raw_json, dict):
                    parsed = raw_json
            except ValueError:
                parsed = None
            err_msg = self._extract_error_message(response, parsed)
            raise SandboxUnavailableError(
                f"Judge0 GET /languages returned HTTP {response.status_code}{f': {err_msg}' if err_msg else '.'}"
            )
        try:
            items = response.json()
        except ValueError as exc:
            raise SandboxUnavailableError("Judge0 GET /languages returned invalid JSON.") from exc

        if not isinstance(items, list):
            raise SandboxUnavailableError("Unexpected Judge0 /languages payload shape.")
        return [entry for entry in items if isinstance(entry, dict)]

    def verify_languages(self, *, force: bool = False) -> dict[str, dict[str, Any]]:
        """Verify configured language IDs against Judge0 GET /languages without fallback to incompatible versions."""
        if self._verified_languages is not None and not force:
            return dict(self._verified_languages)

        items = self._fetch_languages_catalog()
        by_id = {
            entry["id"]: entry
            for entry in items
            if isinstance(entry.get("id"), int)
        }

        verified: dict[str, dict[str, Any]] = {}
        for key, spec in LANGUAGE_SPECS.items():
            target_id = configured_language_id(key)
            entry = by_id.get(target_id)
            if not entry:
                raise SandboxUnavailableError(
                    f"Configured Judge0 runtime ID {target_id} for {key!r} ({spec['name']}) "
                    f"was not found on {self.base_url}/languages."
                )
            if entry.get("is_archived") is True:
                raise SandboxUnavailableError(
                    f"Configured Judge0 runtime ID {target_id} for {key!r} is archived on {self.base_url}."
                )
            remote_name = str(entry.get("name") or "").strip()
            if not is_compatible_runtime_name(key, remote_name):
                raise SandboxUnavailableError(
                    f"Judge0 runtime ID {target_id} for {key!r} points to incompatible runtime "
                    f"{remote_name!r} (expected {spec['name']}). Refusing to run on incompatible version."
                )
            verified[key] = {
                "id": target_id,
                "name": remote_name,
                "compiler_options": spec.get("compiler_options"),
            }

        self._verified_languages = verified
        return dict(verified)

    def refresh_languages(self) -> dict[str, int]:
        """Verify and return configured Judge0 runtime IDs from /languages."""
        verified = self.verify_languages(force=True)
        return {key: int(info["id"]) for key, info in verified.items()}

    def _request_with_retries(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        last_error: Optional[SandboxError] = None

        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=self._auth_headers(),
                )
            except httpx.TimeoutException as exc:
                last_error = SandboxUnavailableError(
                    f"Request to Judge0 timed out: {self._scrub_and_clean_error(exc)}"
                )
            except httpx.RequestError as exc:
                last_error = SandboxUnavailableError(
                    f"Network error while contacting Judge0: {self._scrub_and_clean_error(exc)}"
                )
            else:
                status_code = response.status_code
                parsed: Optional[dict[str, Any]] = None
                try:
                    raw_json = response.json()
                    if isinstance(raw_json, dict):
                        parsed = raw_json
                except ValueError:
                    parsed = None

                if status_code < 400:
                    if parsed is None:
                        cleaned_body = self._scrub_and_clean_error((response.text or "")[:8192])
                        raise SandboxUnavailableError(
                            f"Judge0 returned invalid JSON payload{f': {cleaned_body}' if cleaned_body else '.'}"
                        )
                    return parsed

                err_msg = self._extract_error_message(response, parsed)
                if status_code == 429:
                    last_error = SandboxRateLimitError(
                        f"Judge0 API rate limit reached{f': {err_msg}' if err_msg else '.'}"
                    )
                elif status_code == 503 or "queue is full" in err_msg.lower():
                    last_error = SandboxOverloadError(
                        f"Judge0 submission queue is full{f': {err_msg}' if err_msg else '.'}"
                    )
                elif status_code in (500, 502, 504):
                    last_error = SandboxUnavailableError(
                        f"Judge0 service returned HTTP {status_code}{f': {err_msg}' if err_msg else '.'}"
                    )
                elif status_code == 422 or 400 <= status_code < 500:
                    raise SandboxValidationError(
                        f"Judge0 rejected submission (HTTP {status_code}){f': {err_msg}' if err_msg else '.'}"
                    )
                else:
                    last_error = SandboxUnavailableError(
                        f"Judge0 returned unexpected HTTP {status_code}{f': {err_msg}' if err_msg else '.'}"
                    )

            if attempt < self.max_retries and self.retry_base_delay > 0:
                delay = self.retry_base_delay * (2 ** attempt) + random.uniform(0, 0.1)
                time.sleep(delay)

        assert last_error is not None
        raise last_error

    def create_submission(
        self,
        source_code: str,
        language: str,
        stdin: str = "",
        *,
        expected_output: Optional[str] = None,
        cpu_time_limit: float = DEFAULT_CPU_TIME_LIMIT,
        wall_time_limit: float = DEFAULT_WALL_TIME_LIMIT,
        memory_limit_kb: int = DEFAULT_MEMORY_LIMIT_KB,
    ) -> str:
        """Create an async submission on Judge0 CE and return its token."""
        if not isinstance(source_code, str) or not source_code.strip():
            raise SandboxValidationError("Source code cannot be empty.")
        if len(source_code.encode("utf-8")) > MAX_SOURCE_CODE_BYTES:
            raise SandboxValidationError(
                f"Source code exceeds maximum size of {MAX_SOURCE_CODE_BYTES} bytes."
            )
        if not isinstance(stdin, str):
            raise SandboxValidationError("stdin must be a string.")
        if len(stdin.encode("utf-8")) > MAX_STDIN_BYTES:
            raise SandboxValidationError(
                f"Standard input exceeds maximum size of {MAX_STDIN_BYTES} bytes."
            )

        key = str(language or "").strip().lower()
        if key not in LANGUAGE_SPECS:
            raise SandboxValidationError(
                f"Unsupported language {language!r}. Supported: {', '.join(LANGUAGE_SPECS.keys())}."
            )
        if self.verify_languages_on_use and self._verified_languages is None:
            self.verify_languages()

        language_id = self.resolve_language_id(key)
        compiler_options = LANGUAGE_SPECS[key].get("compiler_options")
        body: dict[str, Any] = {
            "source_code": _b64_encode(source_code),
            "language_id": language_id,
            "stdin": _b64_encode(stdin),
            "cpu_time_limit": float(cpu_time_limit),
            "wall_time_limit": float(wall_time_limit),
            "memory_limit": int(memory_limit_kb),
        }
        if compiler_options and not _is_onlinecompiler_url(self.base_url):
            body["compiler_options"] = compiler_options
        if expected_output is not None:
            body["expected_output"] = _b64_encode(expected_output)

        data = self._request_with_retries(
            "POST",
            "/submissions",
            params={"base64_encoded": "true", "wait": "false"},
            json_body=body,
        )
        token = str(data.get("token") or "").strip()
        if not token:
            raise SandboxUnavailableError("Judge0 did not return a submission token.")
        return token

    def get_submission_raw(self, token: str) -> dict[str, Any]:
        """Fetch raw submission record by token using Base64 encoding."""
        clean_token = str(token or "").strip()
        if not clean_token:
            raise SandboxValidationError("Submission token cannot be empty.")
        return self._request_with_retries(
            "GET",
            f"/submissions/{clean_token}",
            params={"base64_encoded": "true", "fields": _JUDGE0_RESULT_FIELDS},
        )

    def poll_submission(
        self,
        token: str,
        *,
        expected_output: Optional[str] = None,
        memory_limit_kb: int = DEFAULT_MEMORY_LIMIT_KB,
    ) -> dict[str, Any]:
        """Poll Judge0 until execution completes or timeout is exceeded."""
        deadline = time.monotonic() + self.poll_timeout_seconds
        last_status_id = 1
        while True:
            payload = self.get_submission_raw(token)
            status_obj = payload.get("status")
            if not isinstance(status_obj, dict) or status_obj.get("id") is None:
                raise SandboxUnavailableError("Judge0 polling response missing status.")
            status_id = int(status_obj["id"])
            last_status_id = status_id
            if status_id not in (1, 2):
                return normalize_judge0_result(
                    payload,
                    expected_output=expected_output,
                    memory_limit_kb=memory_limit_kb,
                )
            if time.monotonic() >= deadline:
                if last_status_id == 1:
                    raise SandboxOverloadError(
                        "Execution timed out waiting in Judge0 public queue. Please try again."
                    )
                raise SandboxUnavailableError(
                    "Judge0 execution did not finish before polling timeout."
                )
            if self.poll_interval_seconds > 0:
                time.sleep(self.poll_interval_seconds)

    def execute(
        self,
        source_code: str,
        language: str,
        stdin: str = "",
        *,
        expected_output: Optional[str] = None,
        cpu_time_limit: float = DEFAULT_CPU_TIME_LIMIT,
        wall_time_limit: float = DEFAULT_WALL_TIME_LIMIT,
        memory_limit_kb: int = DEFAULT_MEMORY_LIMIT_KB,
    ) -> dict[str, Any]:
        """Submit code asynchronously and poll until a final deterministic verdict is returned."""
        with self._execution_semaphore:
            token = self.create_submission(
                source_code,
                language,
                stdin,
                expected_output=expected_output,
                cpu_time_limit=cpu_time_limit,
                wall_time_limit=wall_time_limit,
                memory_limit_kb=memory_limit_kb,
            )
            return self.poll_submission(
                token,
                expected_output=expected_output,
                memory_limit_kb=memory_limit_kb,
            )

    def evaluate_test_cases(
        self,
        source_code: str,
        language: str,
        test_cases: list[dict[str, Any]],
        *,
        cpu_time_limit: float = DEFAULT_CPU_TIME_LIMIT,
        memory_limit_kb: int = DEFAULT_MEMORY_LIMIT_KB,
    ) -> dict[str, Any]:
        """Run code deterministically across sample + hidden test cases without leaking hidden data."""
        sanitized_results: list[dict[str, Any]] = []
        compile_error_detail = ""
        passed_count = 0
        visible_passed = 0
        visible_total = 0
        hidden_passed = 0
        hidden_total = 0
        max_time_ms: Optional[int] = None
        max_memory_kb: Optional[int] = None

        for idx, case in enumerate(test_cases, start=1):
            case_idx = int(case.get("index", idx))
            is_hidden = bool(case.get("is_hidden", False))
            case_input = str(case.get("input", ""))
            expected = str(case.get("expected_output", ""))

            if is_hidden:
                hidden_total += 1
            else:
                visible_total += 1

            if compile_error_detail:
                sanitized_results.append(
                    sanitize_test_case_outcome(
                        case_idx,
                        {
                            "passed": False,
                            "verdict": "compilation_error",
                            "status_label": "Compilation Error",
                            "stdout": "",
                            "stderr": "",
                            "compile_output": compile_error_detail,
                            "time_ms": None,
                            "memory_kb": None,
                        },
                        is_hidden=is_hidden,
                        case_input=case_input,
                        expected_output=expected,
                    )
                )
                continue

            outcome = self.execute(
                source_code,
                language,
                case_input,
                expected_output=expected,
                cpu_time_limit=cpu_time_limit,
                wall_time_limit=max(DEFAULT_WALL_TIME_LIMIT, cpu_time_limit * 2.5),
                memory_limit_kb=memory_limit_kb,
            )

            if outcome["verdict"] == "compilation_error":
                compile_error_detail = outcome["compile_output"] or outcome["stderr"] or "Compilation Error"

            if outcome["passed"]:
                passed_count += 1
                if is_hidden:
                    hidden_passed += 1
                else:
                    visible_passed += 1

            if outcome["time_ms"] is not None:
                max_time_ms = outcome["time_ms"] if max_time_ms is None else max(max_time_ms, outcome["time_ms"])
            if outcome["memory_kb"] is not None:
                max_memory_kb = outcome["memory_kb"] if max_memory_kb is None else max(max_memory_kb, outcome["memory_kb"])

            sanitized_results.append(
                sanitize_test_case_outcome(
                    case_idx,
                    outcome,
                    is_hidden=is_hidden,
                    case_input=case_input,
                    expected_output=expected,
                )
            )

        total_count = len(test_cases)
        all_passed = total_count > 0 and passed_count == total_count
        if compile_error_detail:
            overall_verdict = "compilation_error"
        elif all_passed:
            overall_verdict = "accepted"
        else:
            first_fail = next((r for r in sanitized_results if not r["passed"]), None)
            overall_verdict = first_fail["verdict"] if first_fail else "wrong_answer"

        return {
            "passed_count": passed_count,
            "total_count": total_count,
            "visible_passed": visible_passed,
            "visible_total": visible_total,
            "hidden_passed": hidden_passed,
            "hidden_total": hidden_total,
            "all_passed": all_passed,
            "overall_verdict": overall_verdict,
            "compile_error": compile_error_detail,
            "max_time_ms": max_time_ms,
            "max_memory_kb": max_memory_kb,
            "results": sanitized_results,
        }

/* ============================================================================
 * PlacementAI — Coding Round API, Storage & Domain Helpers
 * Pure JS helpers (kept separate from JSX components for React Fast Refresh).
 * ========================================================================== */

import { extractError } from '../../lib/api';

export const API_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

export const CODING_ACTIVE_ATTEMPT_KEY = 'placementai_coding_active_attempt';
export const CODING_CLIENT_SESSION_KEY = 'placementai_coding_client_id';
export const CODING_SUPERSEDED_ATTEMPT_KEY = 'placementai_coding_superseded_attempt';

export const CODING_DURATION_SECONDS = 90 * 60;
export const CODING_CUSTOM_STDIN_MAX_BYTES = 262144;
export const CODING_SOURCE_MAX_BYTES = 65536;

export const LANGUAGE_OPTIONS = [
  { id: 'python', label: 'Python', runtimeLabel: 'Python 3.12.5', fileName: 'solution.py', tabSize: 4 },
  { id: 'java', label: 'Java', runtimeLabel: 'Java JDK 17', fileName: 'Main.java', tabSize: 4 },
  { id: 'cpp', label: 'C++', runtimeLabel: 'C++17 (GCC 14)', fileName: 'main.cpp', tabSize: 4 },
  { id: 'javascript', label: 'JavaScript', runtimeLabel: 'Node.js 22', fileName: 'solution.js', tabSize: 2 },
];

export const LANGUAGE_META_BY_ID = Object.fromEntries(
  LANGUAGE_OPTIONS.map((item) => [item.id, item])
);

export const makeToken = (prefix = 'coding') => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
};

export const getOrCreateCodingClientSession = () => {
  try {
    const existing = window.localStorage.getItem(CODING_CLIENT_SESSION_KEY);
    if (existing && existing.trim()) return existing.trim();
    const created = makeToken('coding-client');
    window.localStorage.setItem(CODING_CLIENT_SESSION_KEY, created);
    return created;
  } catch {
    return null;
  }
};

export const readStoredCodingAttempt = () => {
  try {
    const raw = window.localStorage.getItem(CODING_ACTIVE_ATTEMPT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch {
    return null;
  }
};

export const writeStoredCodingAttempt = (payload) => {
  try {
    window.localStorage.setItem(CODING_ACTIVE_ATTEMPT_KEY, JSON.stringify(payload));
  } catch {
    // Keep assessment functional if storage quota is full.
  }
};

export const clearStoredCodingAttempt = () => {
  try {
    window.localStorage.removeItem(CODING_ACTIVE_ATTEMPT_KEY);
  } catch {
    // Ignore storage errors.
  }
};

export const readSupersededCodingAttemptId = () => {
  try {
    return window.localStorage.getItem(CODING_SUPERSEDED_ATTEMPT_KEY) || null;
  } catch {
    return null;
  }
};

export const writeSupersededCodingAttemptId = (attemptId) => {
  try {
    if (attemptId) window.localStorage.setItem(CODING_SUPERSEDED_ATTEMPT_KEY, attemptId);
  } catch {
    // Ignore storage errors.
  }
};

export const clearSupersededCodingAttemptId = () => {
  try {
    window.localStorage.removeItem(CODING_SUPERSEDED_ATTEMPT_KEY);
  } catch {
    // Ignore storage errors.
  }
};

export const formatTimer = (totalSeconds) => {
  const safe = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
};

export const formatReadableDuration = (totalSeconds) => {
  const safe = Math.max(0, Math.round(Number(totalSeconds) || 0));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  if (mins === 0) return `${secs}s`;
  return `${mins}m ${String(secs).padStart(2, '0')}s`;
};

export const formatTimestampUtc = (isoString) => {
  if (!isoString) return '—';
  const parsed = new Date(isoString);
  if (Number.isNaN(parsed.getTime())) return isoString;
  return parsed.toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
};

export const utf8ByteLength = (text) => {
  try {
    return new TextEncoder().encode(String(text || '')).length;
  } catch {
    return String(text || '').length;
  }
};

export const resolveProblemCode = (problem, draftsMap, language) => {
  if (!problem) return '';
  const lang = LANGUAGE_META_BY_ID[language] ? language : 'python';
  const saved = draftsMap?.[problem.id]?.[lang];
  if (typeof saved === 'string') return saved;
  return problem.starter_code?.[lang] || '';
};

export const hasModifiedDraft = (problem, draftsMap) => {
  if (!problem || !draftsMap?.[problem.id]) return false;
  const probDrafts = draftsMap[problem.id];
  return Object.entries(probDrafts).some(([lang, code]) => {
    if (typeof code !== 'string') return false;
    const trimmed = code.trim();
    if (!trimmed) return false;
    const baseline = String(problem.starter_code?.[lang] || '').trim();
    return trimmed !== baseline;
  });
};

export const formatVerdictLabel = (verdict) => {
  const labels = {
    accepted: 'Accepted',
    wrong_answer: 'Wrong Answer',
    compilation_error: 'Compilation Error',
    runtime_error: 'Runtime Error',
    time_limit_exceeded: 'Time Limit Exceeded',
    memory_limit_exceeded: 'Memory Limit Exceeded',
    solved: 'Solved',
    partially_solved: 'Partially Solved',
    attempted: 'Attempted',
    unattempted: 'Unattempted',
    pending_execution: 'Pending Execution',
  };
  return labels[verdict] || (verdict ? String(verdict).replace(/_/g, ' ') : 'Pending');
};

export const getDifficultyPillStyle = (difficulty) => {
  const styles = {
    Easy: {
      background: 'rgba(255, 255, 255, 0.05)',
      color: 'rgba(255, 255, 255, 0.8)',
      border: '1px solid rgba(255, 255, 255, 0.12)',
    },
    Medium: {
      background: 'rgba(255, 255, 255, 0.1)',
      color: 'rgba(255, 255, 255, 0.92)',
      border: '1px solid rgba(255, 255, 255, 0.2)',
    },
    Hard: {
      background: 'rgba(255, 255, 255, 0.16)',
      color: '#FFFFFF',
      border: '1px solid rgba(255, 255, 255, 0.34)',
    },
  };
  return styles[difficulty] || styles.Easy;
};

export class CodingApiError extends Error {
  constructor(message, { status = 0, data = null, isNetwork = false, isTimeout = false } = {}) {
    super(message);
    this.name = 'CodingApiError';
    this.status = status;
    this.data = data;
    this.isNetwork = isNetwork;
    this.isTimeout = isTimeout;
  }
}

export async function codingRequest(
  path,
  {
    method = 'GET',
    clientSession = null,
    headers = {},
    body,
    timeoutMs = 45000,
    timeoutMessage = null,
    networkMessage = null,
  } = {},
) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);

  const reqHeaders = { ...headers };
  if (clientSession) {
    reqHeaders['X-Client-Session'] = clientSession;
  }
  if (body !== undefined) {
    reqHeaders['Content-Type'] = 'application/json';
  }

  let response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method,
      headers: reqHeaders,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    window.clearTimeout(timer);
    if (err?.name === 'AbortError') {
      throw new CodingApiError(
        timeoutMessage ||
          'Request timed out waiting for the code execution server. Your local code draft is safe.',
        { status: 504, isTimeout: true },
      );
    }
    throw new CodingApiError(
      networkMessage ||
        'Unable to reach the backend service. Check your connection — your draft remains saved locally.',
      { status: 0, isNetwork: true },
    );
  }
  window.clearTimeout(timer);

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (!response.ok) {
    const defaultByStatus = {
      403: 'Session ownership mismatch: you cannot access another session’s coding attempt.',
      404: 'Coding assessment attempt could not be found.',
      409: 'This coding assessment state changed or has already been finalized.',
      429: 'Execution rate limit reached. Wait briefly before running code again.',
      502: 'Remote Judge0 execution sandbox returned a gateway error (502). Your draft is saved.',
      503: 'Remote Judge0 execution sandbox is temporarily unavailable (503). Your draft is saved.',
    };
    const fallback = defaultByStatus[response.status] || `Request failed (HTTP ${response.status}).`;
    const msg = extractError(data, fallback);
    throw new CodingApiError(msg, { status: response.status, data });
  }

  return data;
}

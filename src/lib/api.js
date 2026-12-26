/* ============================================================================
 * PlacementAI (AIVA) — API helpers
 * Shared utilities for talking to the FastAPI backend.
 * ========================================================================== */

export const API_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

/**
 * Safe API error extraction.
 *
 * FastAPI returns `detail` as a string for HTTPException, but as an ARRAY of
 * objects for request-validation errors. Stringify anything non-string so the
 * UI never shows "[object Object]" or "undefined".
 */
export const extractError = (data, fallback = 'Something went wrong. Please try again.') => {
  if (!data) return fallback;
  const detail = data.detail ?? data.message;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (detail != null) {
    try {
      const text = JSON.stringify(detail);
      if (text && text !== 'null' && text !== '[]') return text;
    } catch { /* ignore */ }
  }
  return fallback;
};

/**
 * Fetch tracked applications summary from FastAPI (GET /applications).
 * Uses a short timeout and fails gracefully when the backend is offline.
 */
export const fetchApplicationsSummary = async ({ timeoutMs = 4000, signal } = {}) => {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  const onExternalAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      window.clearTimeout(timer);
      return { ok: false, offline: true, applications: [], total: 0 };
    }
    signal.addEventListener('abort', onExternalAbort, { once: true });
  }

  try {
    const res = await fetch(`${API_URL}/applications`, { signal: controller.signal });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      return {
        ok: false,
        offline: false,
        error: extractError(data, 'Failed to load applications.'),
        applications: [],
        total: 0,
      };
    }
    const applications = Array.isArray(data?.applications) ? data.applications : [];
    const total = typeof data?.total === 'number' ? data.total : applications.length;
    return { ok: true, offline: false, applications, total };
  } catch {
    return { ok: false, offline: true, applications: [], total: 0 };
  } finally {
    window.clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onExternalAbort);
  }
};

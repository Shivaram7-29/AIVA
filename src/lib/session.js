/* ============================================================================
 * PlacementAI (AIVA) — Local Session, Settings & Dashboard Snapshot Service
 * Clean persistence adapter used because backend/ does not expose auth or
 * settings endpoints yet. Swap the functions in this module to real FastAPI
 * calls later without changing UI components.
 * ========================================================================== */

export const AUTH_SESSION_KEY = 'aiva_auth_session';
export const REGISTERED_USERS_KEY = 'aiva_registered_users';
export const USER_SETTINGS_KEY = 'aiva_user_settings';

const API_URL = import.meta.env?.VITE_API_URL || 'http://127.0.0.1:8000';

// Existing module keys (read-only on Dashboard; never mutated here).
const CANDIDATE_PROFILE_KEY = 'placementai_candidate_profile';
const APTITUDE_ATTEMPT_KEY = 'placementai_aptitude_active_attempt';
const CODING_ATTEMPT_KEY = 'placementai_coding_active_attempt';

export const DEFAULT_USER_FALLBACK = {
  id: 'demo-guest',
  name: 'Demo User',
  email: 'demo@placementai.com',
  initials: 'DU',
  isDemo: true,
};

export const DEFAULT_SETTINGS = {
  appearance: {
    reduceMotion: false,
    compact: false,
  },
  ai: {
    voiceEnabled: true,
    detailedFeedback: true,
    autoSaveTranscripts: true,
    autoGenerateAnswers: false,
    interviewDifficulty: 'standard',
  },
  preferences: {
    defaultLocation: 'India',
    autoMatch: true,
    saveHistory: true,
  },
  notifications: {
    newMatches: true,
    interviewReminders: true,
    applicationStatus: false,
    weeklyReport: true,
  },
};

export const getInitials = (name, email = '') => {
  const cleanName = String(name || '').trim();
  if (cleanName) {
    const parts = cleanName.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return parts[0].slice(0, 2).toUpperCase();
  }
  const cleanEmail = String(email || '').trim();
  if (cleanEmail) return cleanEmail.slice(0, 2).toUpperCase();
  return 'DU';
};

const safeReadJson = (key, fallback = null) => {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    return parsed ?? fallback;
  } catch {
    return fallback;
  }
};

const safeWriteJson = (key, value) => {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
};

const safeRemove = (key) => {
  try {
    window.localStorage.removeItem(key);
  } catch {
    // Ignore storage removal errors.
  }
};

const hashPassword = async (password, salt = '') => {
  const input = `aiva-v1:${salt.toLowerCase()}:${password}`;
  if (typeof crypto !== 'undefined' && crypto.subtle && typeof TextEncoder !== 'undefined') {
    const bytes = new TextEncoder().encode(input);
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('');
  }
  // Lightweight deterministic fallback for non-secure contexts without crypto.subtle.
  let h = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return `fnv-${(h >>> 0).toString(16)}`;
};

const makeId = () => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `user-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
};

const normalizeEmail = (email) => String(email || '').trim().toLowerCase();

const wait = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms));

const readUsers = () => {
  const list = safeReadJson(REGISTERED_USERS_KEY, []);
  return Array.isArray(list) ? list : [];
};

const buildSession = (account, provider = 'local', token = '') => ({
  id: account.id,
  name: account.name.trim(),
  email: normalizeEmail(account.email),
  initials: getInitials(account.name, account.email),
  provider,
  isDemo: provider === 'demo' || Boolean(account.isDemo),
  token: token || account.token || '',
  signedInAt: new Date().toISOString(),
});

export const getAuthHeaders = () => {
  const session = readSession();
  if (!session?.token) return {};
  return { Authorization: `Bearer ${session.token}` };
};

export const ensureAuthToken = async () => {
  const current = readSession();
  if (current?.token) return current.token;
  if (!current || current.isDemo) {
    const res = await fetch(`${API_URL}/auth/demo`, { method: 'POST' });
    const data = await res.json();
    if (!res.ok) throw new Error(data?.detail || 'Authentication failed.');
    const session = buildSession(data.user, 'demo', data.token);
    saveSession(session);
    return session.token;
  }
  return '';
};

/* ── Auth / Session Adapter ──────────────────────────────────────────────── */
export const readSession = () => {
  const stored = safeReadJson(AUTH_SESSION_KEY, null);
  if (!stored || typeof stored !== 'object' || !stored.email) return null;
  return {
    ...stored,
    initials: stored.initials || getInitials(stored.name, stored.email),
  };
};

export const saveSession = (session) => {
  if (!session) {
    safeRemove(AUTH_SESSION_KEY);
    return null;
  }
  const normalized = {
    ...session,
    initials: getInitials(session.name, session.email),
  };
  safeWriteJson(AUTH_SESSION_KEY, normalized);
  return normalized;
};

export const clearSession = () => {
  safeRemove(AUTH_SESSION_KEY);
};

export const signUpUser = async ({ name, email, password }) => {
  const cleanName = String(name || '').trim();
  const cleanEmail = normalizeEmail(email);
  const res = await fetch(`${API_URL}/auth/signup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: cleanName, email: cleanEmail, password }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || 'Could not create account.');
  }
  const session = buildSession(data.user, 'local', data.token);
  return saveSession(session);
};

export const signInUser = async ({ email, password }) => {
  const cleanEmail = normalizeEmail(email);
  const res = await fetch(`${API_URL}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: cleanEmail, password }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || 'Invalid email or password.');
  }
  const session = buildSession(data.user, 'local', data.token);
  return saveSession(session);
};

export const signInDemoUser = async () => {
  try {
    const res = await fetch(`${API_URL}/auth/demo`, { method: 'POST' });
    const data = await res.json();
    if (res.ok && data?.token) {
      return saveSession(buildSession(data.user, 'demo', data.token));
    }
  } catch {
    // Allow demo UI navigation even when backend is offline.
  }
  await wait(150);
  const session = buildSession(
    { id: 'demo-user', name: 'Demo User', email: 'demo@placementai.com' },
    'demo'
  );
  return saveSession(session);
};

export const updateSessionProfile = async ({ name, email }) => {
  const cleanName = String(name || '').trim();
  const cleanEmail = normalizeEmail(email);
  const current = readSession();

  if (current?.token) {
    const res = await fetch(`${API_URL}/auth/profile`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${current.token}`,
      },
      body: JSON.stringify({ name: cleanName, email: cleanEmail }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data?.detail || 'Could not update profile.');
    }
    return saveSession(buildSession(data.user, current.provider || 'local', data.token));
  }

  return saveSession(
    buildSession({ id: 'demo-user', name: cleanName, email: cleanEmail }, 'demo')
  );
};

/* ── Settings Adapter ────────────────────────────────────────────────────── */
export const mergeSettings = (raw) => {
  const safe = raw && typeof raw === 'object' ? raw : {};
  return {
    appearance: { ...DEFAULT_SETTINGS.appearance, ...(safe.appearance || {}) },
    ai: { ...DEFAULT_SETTINGS.ai, ...(safe.ai || {}) },
    preferences: { ...DEFAULT_SETTINGS.preferences, ...(safe.preferences || {}) },
    notifications: { ...DEFAULT_SETTINGS.notifications, ...(safe.notifications || {}) },
  };
};

export const readSettings = () => mergeSettings(safeReadJson(USER_SETTINGS_KEY, null));

export const saveSettings = (settings) => {
  const merged = mergeSettings(settings);
  safeWriteJson(USER_SETTINGS_KEY, merged);
  return merged;
};

export const resetSettings = () => {
  const fresh = mergeSettings(DEFAULT_SETTINGS);
  safeWriteJson(USER_SETTINGS_KEY, fresh);
  return fresh;
};

export const applyAppearancePreferences = (settings) => {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  const reduceMotion = Boolean(settings?.appearance?.reduceMotion);
  const compact = Boolean(settings?.appearance?.compact);

  root.dataset.reduceMotion = reduceMotion ? 'true' : 'false';
  root.dataset.density = compact ? 'compact' : 'comfortable';
};

/* ── Read-only Dashboard Local Snapshot ──────────────────────────────────── */
const countProfileSkills = (profile) => {
  if (!profile || typeof profile !== 'object') return 0;
  const buckets = [
    profile.programming_languages,
    profile.frameworks_and_tools,
    profile.frameworks,
    profile.databases,
    profile.cloud_devops,
  ];
  const unique = new Set();
  for (const list of buckets) {
    if (Array.isArray(list)) {
      list.forEach((item) => {
        if (typeof item === 'string' && item.trim()) unique.add(item.trim().toLowerCase());
      });
    }
  }
  return unique.size;
};

export const readLocalDashboardSnapshot = () => {
  const profile = safeReadJson(CANDIDATE_PROFILE_KEY, null);
  const aptitudeAttempt = safeReadJson(APTITUDE_ATTEMPT_KEY, null);
  const codingAttempt = safeReadJson(CODING_ATTEMPT_KEY, null);

  const resumeSkillsCount = countProfileSkills(profile);
  const hasResumeProfile = Boolean(
    profile && (resumeSkillsCount > 0 || profile.name || profile.target_roles?.length)
  );
  const hasActiveAptitude = Boolean(aptitudeAttempt?.attemptId);
  const hasActiveCoding = Boolean(codingAttempt?.attemptId);

  return {
    candidateName: typeof profile?.name === 'string' && profile.name.trim() ? profile.name.trim() : null,
    resumeSkillsCount,
    targetRolesCount: Array.isArray(profile?.target_roles) ? profile.target_roles.length : 0,
    hasResumeProfile,
    hasActiveAptitude,
    hasActiveCoding,
    activeAssessmentsCount: Number(hasActiveAptitude) + Number(hasActiveCoding),
  };
};

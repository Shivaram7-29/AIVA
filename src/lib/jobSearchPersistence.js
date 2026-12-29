export const JOB_SEARCH_STORAGE_PREFIX = 'aiva_job_search_state:';

export const getStorageUserId = (user) => {
  if (!user || typeof user !== 'object') return 'guest';
  return String(user.id || user.email || 'guest').trim() || 'guest';
};

export const getJobSearchStorageKey = (user) =>
  `${JOB_SEARCH_STORAGE_PREFIX}${getStorageUserId(user)}`;

export const createDefaultJobSearchState = (user = null) => ({
  userId: getStorageUserId(user),
  file: null,
  resumeMeta: null,
  currentStep: 0,
  profile: null,
  matchedJobs: [],
  searchQueries: [],
  location: 'India',
  targetRole: '',
});

export const serializeJobSearchState = (user, state) => {
  const userId = getStorageUserId(user);
  const safe = state && typeof state === 'object' ? state : {};
  const hasResults = Array.isArray(safe.matchedJobs) && safe.matchedJobs.length > 0;
  const restoredStep = safe.currentStep === 4 && (hasResults || safe.profile) ? 4 : 0;

  return {
    userId,
    resumeMeta:
      safe.resumeMeta && typeof safe.resumeMeta === 'object'
        ? {
            name: String(safe.resumeMeta.name || ''),
            size: Number(safe.resumeMeta.size || 0),
            type: String(safe.resumeMeta.type || 'application/pdf'),
          }
        : null,
    currentStep: restoredStep,
    profile: safe.profile || null,
    matchedJobs: Array.isArray(safe.matchedJobs) ? safe.matchedJobs : [],
    searchQueries: Array.isArray(safe.searchQueries) ? safe.searchQueries : [],
    location: typeof safe.location === 'string' ? safe.location : 'India',
    targetRole: typeof safe.targetRole === 'string' ? safe.targetRole : '',
  };
};

export const readJobSearchState = (
  user,
  storage = typeof window !== 'undefined' ? window.sessionStorage : null
) => {
  const fallback = createDefaultJobSearchState(user);
  if (!storage) return fallback;
  try {
    const raw = storage.getItem(getJobSearchStorageKey(user));
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return fallback;
    if (parsed.userId !== getStorageUserId(user)) return fallback;
    return {
      ...fallback,
      ...serializeJobSearchState(user, parsed),
      file: null,
    };
  } catch {
    return fallback;
  }
};

export const writeJobSearchState = (
  user,
  state,
  storage = typeof window !== 'undefined' ? window.sessionStorage : null
) => {
  if (!storage) return false;
  try {
    const payload = serializeJobSearchState(user, state);
    storage.setItem(getJobSearchStorageKey(user), JSON.stringify(payload));
    return true;
  } catch {
    return false;
  }
};

export const clearJobSearchStateForUser = (
  user,
  storage = typeof window !== 'undefined' ? window.sessionStorage : null
) => {
  if (!storage) return;
  try {
    storage.removeItem(getJobSearchStorageKey(user));
  } catch {
    // Ignore storage removal errors.
  }
};

export const clearAllJobSearchStates = (
  storage = typeof window !== 'undefined' ? window.sessionStorage : null
) => {
  if (!storage) return;
  try {
    const keysToRemove = [];
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key && key.startsWith(JOB_SEARCH_STORAGE_PREFIX)) {
        keysToRemove.push(key);
      }
    }
    keysToRemove.forEach((key) => storage.removeItem(key));
  } catch {
    // Ignore storage errors.
  }
};

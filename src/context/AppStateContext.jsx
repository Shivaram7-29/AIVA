import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import {
  DEFAULT_USER_FALLBACK,
  applyAppearancePreferences,
  clearSession,
  readSession,
  readSettings,
  resetSettings,
  saveSettings,
  signInDemoUser,
  signInUser,
  signUpUser,
  updateSessionProfile,
} from '../lib/session';
import {
  clearAllJobSearchStates,
  clearJobSearchStateForUser,
  createDefaultJobSearchState,
  getStorageUserId,
  readJobSearchState,
  writeJobSearchState,
} from '../lib/jobSearchPersistence';

/* ============================================================================
 * PlacementAI (AIVA) — App State Context
 * Exposes reactive auth session & user preferences across Login, Settings,
 * DashboardLayout, and Dashboard. Swapping to real backend endpoints only
 * requires updating src/lib/session.js.
 * ========================================================================== */

const AppStateContext = createContext(null);

export const AppStateProvider = ({ children }) => {
  const [user, setUser] = useState(() => readSession());
  const [settings, setSettings] = useState(() => readSettings());
  const displayUser = user || DEFAULT_USER_FALLBACK;
  const currentStorageUserId = getStorageUserId(displayUser);

  const [jobSearchState, setJobSearchState] = useState(() => readJobSearchState(displayUser));
  const [loadedSearchUserId, setLoadedSearchUserId] = useState(currentStorageUserId);

  // Sync jobSearchState when authenticated user changes (prevents cross-user leakage)
  useEffect(() => {
    if (loadedSearchUserId !== currentStorageUserId) {
      setJobSearchState(readJobSearchState(displayUser));
      setLoadedSearchUserId(currentStorageUserId);
    }
  }, [currentStorageUserId, loadedSearchUserId, displayUser]);

  const updateJobSearchState = useCallback(
    (updater) => {
      setJobSearchState((prev) => {
        const next = typeof updater === 'function' ? updater(prev) : { ...prev, ...updater };
        writeJobSearchState(displayUser, next);
        return next;
      });
    },
    [displayUser]
  );

  const resetJobSearchState = useCallback(() => {
    clearJobSearchStateForUser(displayUser);
    setJobSearchState(createDefaultJobSearchState(displayUser));
  }, [displayUser]);

  // Apply appearance & reduced-motion attributes immediately on load and updates.
  useEffect(() => {
    applyAppearancePreferences(settings);
  }, [settings]);

  const signIn = useCallback(async (credentials) => {
    const session = await signInUser(credentials);
    setUser(session);
    return session;
  }, []);

  const signUp = useCallback(async (payload) => {
    const session = await signUpUser(payload);
    setUser(session);
    return session;
  }, []);

  const signInDemo = useCallback(async () => {
    const session = await signInDemoUser();
    setUser(session);
    return session;
  }, []);

  const signOut = useCallback(() => {
    clearSession();
    clearAllJobSearchStates();
    try {
      window.localStorage.removeItem('placementai_candidate_profile');
      window.sessionStorage.removeItem('aiva_job_coding_prep_context');
    } catch {
      // Ignore storage removal errors.
    }
    setJobSearchState(createDefaultJobSearchState(DEFAULT_USER_FALLBACK));
    setUser(null);
  }, []);

  const updateProfile = useCallback(async (profile) => {
    const updated = await updateSessionProfile(profile);
    setUser(updated);
    return updated;
  }, []);

  const saveUserSettings = useCallback((nextSettings) => {
    const saved = saveSettings(nextSettings);
    setSettings(saved);
    return saved;
  }, []);

  const resetUserSettings = useCallback(() => {
    const fresh = resetSettings();
    setSettings(fresh);
    return fresh;
  }, []);

  const value = useMemo(
    () => ({
      user,
      displayUser,
      isAuthenticated: Boolean(user),
      settings,
      jobSearchState,
      updateJobSearchState,
      resetJobSearchState,
      signIn,
      signUp,
      signInDemo,
      signOut,
      updateProfile,
      saveUserSettings,
      resetUserSettings,
    }),
    [
      user,
      displayUser,
      settings,
      jobSearchState,
      updateJobSearchState,
      resetJobSearchState,
      signIn,
      signUp,
      signInDemo,
      signOut,
      updateProfile,
      saveUserSettings,
      resetUserSettings,
    ]
  );

  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>;
};

// eslint-disable-next-line react-refresh/only-export-components
export const useAppState = () => {
  const ctx = useContext(AppStateContext);
  if (!ctx) {
    throw new Error('useAppState must be used inside <AppStateProvider>.');
  }
  return ctx;
};

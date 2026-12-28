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
    try {
      window.localStorage.removeItem('placementai_candidate_profile');
    } catch {
      // Ignore storage removal errors.
    }
    setUser(null);
  }, []);

  const updateProfile = useCallback((profile) => {
    const updated = updateSessionProfile(profile);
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
      displayUser: user || DEFAULT_USER_FALLBACK,
      isAuthenticated: Boolean(user),
      settings,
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
      settings,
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

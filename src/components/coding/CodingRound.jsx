import React, { useState, useEffect, useCallback, useRef } from 'react';
import { LoadingState } from '../ui';
import CodingSetup from './CodingSetup';
import CodingWorkspace from './CodingWorkspace';
import CodingResults from './CodingResults';
import CodingConfirmModal from './CodingConfirmModal';
import {
  CODING_DURATION_SECONDS,
  CODING_SOURCE_MAX_BYTES,
  clearStoredCodingAttempt,
  clearSupersededCodingAttemptId,
  codingRequest,
  getOrCreateCodingClientSession,
  hasModifiedDraft,
  makeToken,
  readStoredCodingAttempt,
  readSupersededCodingAttemptId,
  resolveProblemCode,
  utf8ByteLength,
  writeStoredCodingAttempt,
  writeSupersededCodingAttemptId,
} from './codingApi';

const DRAFT_DEBOUNCE_MS = 800;

const CodingRound = () => {
  const [stage, setStage] = useState(() => {
    const stored = readStoredCodingAttempt();
    return stored?.attemptId ? 'loading' : 'setup';
  });
  const [attemptId, setAttemptId] = useState(null);
  const [problems, setProblems] = useState([]);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [defaultLanguage, setDefaultLanguage] = useState('python');
  const [selectedLanguageByProblem, setSelectedLanguageByProblem] = useState({});
  const [drafts, setDrafts] = useState({});
  const [questionSubmissions, setQuestionSubmissions] = useState({});
  const [hintsByProblem, setHintsByProblem] = useState({});
  const [hintsLimit, setHintsLimit] = useState(6);
  const [hintsRemaining, setHintsRemaining] = useState(6);
  const [hintsOpen, setHintsOpen] = useState(false);
  const [isRequestingHint, setIsRequestingHint] = useState(false);
  const [hintErrorByProblem, setHintErrorByProblem] = useState({});
  const [sampleRunsByProblem, setSampleRunsByProblem] = useState({});
  const [sampleErrorsByProblem, setSampleErrorsByProblem] = useState({});
  const [customInputByProblem, setCustomInputByProblem] = useState({});
  const [customRunsByProblem, setCustomRunsByProblem] = useState({});
  const [customErrorsByProblem, setCustomErrorsByProblem] = useState({});
  const [submissionErrorsByProblem, setSubmissionErrorsByProblem] = useState({});
  const [consoleTab, setConsoleTab] = useState('samples');

  const [timeLeft, setTimeLeft] = useState(CODING_DURATION_SECONDS);
  const [saveState, setSaveState] = useState('idle');
  const [error, setError] = useState('');
  const [retryFinalSubmitAuto, setRetryFinalSubmitAuto] = useState(null);
  const [resumableAttemptId, setResumableAttemptId] = useState(null);

  const [isStarting, setIsStarting] = useState(false);
  const [isRunningSamples, setIsRunningSamples] = useState(false);
  const [isRunningCustom, setIsRunningCustom] = useState(false);
  const [isSubmittingQuestion, setIsSubmittingQuestion] = useState(false);
  const [isSubmittingAssessment, setIsSubmittingAssessment] = useState(false);
  const [isRetryingGrading, setIsRetryingGrading] = useState(false);
  const [confirmModalType, setConfirmModalType] = useState(null); // 'finish' | 'reset' | null
  const [resultData, setResultData] = useState(null);

  const clientSessionRef = useRef(getOrCreateCodingClientSession());
  const attemptIdRef = useRef(attemptId);
  const stageRef = useRef(stage);
  const problemsRef = useRef(problems);
  const draftsRef = useRef(drafts);
  const defaultLanguageRef = useRef(defaultLanguage);
  const selectedLangByProbRef = useRef(selectedLanguageByProblem);
  const currentIndexRef = useRef(currentIndex);
  const pendingEditsRef = useRef({});
  const debounceTimerRef = useRef(null);
  const flushInFlightRef = useRef(null);
  const syncAttemptStateRef = useRef(null);
  const timerAnchorRef = useRef({ baseRemaining: CODING_DURATION_SECONDS, syncedAtMs: 0 });
  const submitLockRef = useRef(false);
  const hintInFlightRef = useRef(null);
  const autoExpireFiredRef = useRef(false);
  const startIdempotencyRef = useRef(null);
  const autoExpireHandlerRef = useRef(null);

  useEffect(() => {
    attemptIdRef.current = attemptId;
    stageRef.current = stage;
    problemsRef.current = problems;
    draftsRef.current = drafts;
    defaultLanguageRef.current = defaultLanguage;
    selectedLangByProbRef.current = selectedLanguageByProblem;
    currentIndexRef.current = currentIndex;
  }, [attemptId, stage, problems, drafts, defaultLanguage, selectedLanguageByProblem, currentIndex]);

  const syncLocalSnapshot = useCallback((nextAttemptId, overrides = {}) => {
    if (!nextAttemptId) return;
    writeStoredCodingAttempt({
      attemptId: nextAttemptId,
      isFinalized: Boolean(overrides.isFinalized),
      currentIndex: overrides.currentIndex ?? currentIndexRef.current,
      defaultLanguage: overrides.defaultLanguage ?? defaultLanguageRef.current ?? 'python',
      selectedLanguageByProblem:
        overrides.selectedLanguageByProblem ?? selectedLangByProbRef.current,
      unsyncedDrafts: overrides.unsyncedDrafts ?? pendingEditsRef.current,
    });
  }, []);

  const syncServerTimer = useCallback((remainingSeconds) => {
    const safeRemaining = Math.max(0, Math.ceil(Number(remainingSeconds) || 0));
    timerAnchorRef.current = {
      baseRemaining: safeRemaining,
      syncedAtMs: Date.now(),
    };
    setTimeLeft(safeRemaining);
  }, []);

  const transitionToResults = useCallback((resultPayload) => {
    if (debounceTimerRef.current) {
      window.clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    pendingEditsRef.current = {};
    hintInFlightRef.current = null;
    autoExpireFiredRef.current = true;
    setIsRequestingHint(false);
    setResultData(resultPayload);
    setAttemptId(resultPayload.attempt_id);
    setStage('results');
    setConfirmModalType(null);
    setRetryFinalSubmitAuto(null);
    setError('');
    writeStoredCodingAttempt({
      attemptId: resultPayload.attempt_id,
      isFinalized: true,
    });
    clearSupersededCodingAttemptId();
  }, []);

  const applyActivePayload = useCallback(
    (payload, storedSnapshot = null, options = {}) => {
      const serverDrafts = payload.drafts && typeof payload.drafts === 'object' ? payload.drafts : {};
      const mergedDrafts = { ...serverDrafts };
      const unsynced = storedSnapshot?.unsyncedDrafts;
      const dirtyToSync = {};

      if (unsynced && typeof unsynced === 'object') {
        Object.entries(unsynced).forEach(([pid, langMap]) => {
          if (!langMap || typeof langMap !== 'object') return;
          mergedDrafts[pid] = { ...(mergedDrafts[pid] || {}) };
          Object.entries(langMap).forEach(([lang, code]) => {
            if (typeof code === 'string' && serverDrafts?.[pid]?.[lang] !== code) {
              mergedDrafts[pid][lang] = code;
              dirtyToSync[pid] = { ...(dirtyToSync[pid] || {}), [lang]: code };
            }
          });
        });
      }

      const restoredLangMap = {
        ...(payload.selected_language_by_problem || {}),
        ...(storedSnapshot?.selectedLanguageByProblem || {}),
      };
      const nextIndex = Math.max(
        0,
        Math.min(
          Math.max(0, (payload.problems?.length || 1) - 1),
          Number(payload.current_index ?? storedSnapshot?.currentIndex ?? 0),
        ),
      );

      pendingEditsRef.current = dirtyToSync;
      autoExpireFiredRef.current = false;
      submitLockRef.current = false;

      setAttemptId(payload.attempt_id);
      setProblems(Array.isArray(payload.problems) ? payload.problems : []);
      setDrafts(mergedDrafts);
      setQuestionSubmissions(payload.question_submissions || {});
      const restoredHints = payload.hints && typeof payload.hints === 'object' ? payload.hints : {};
      const hasAnyRestoredHints = Object.values(restoredHints).some(
        (hMap) => hMap && typeof hMap === 'object' && Object.keys(hMap).length > 0,
      );
      setHintsByProblem(restoredHints);
      setHintsLimit(Number(payload.hints_limit ?? 6));
      setHintsRemaining(Number(payload.hints_remaining ?? 6));
      setHintErrorByProblem({});
      setHintsOpen(hasAnyRestoredHints);
      setDefaultLanguage(payload.selected_language || 'python');
      setSelectedLanguageByProblem(restoredLangMap);
      setCurrentIndex(nextIndex);
      setResumableAttemptId(null);
      if (options.clearError !== false) {
        setError('');
        setRetryFinalSubmitAuto(null);
      }
      syncServerTimer(payload.remaining_seconds);
      setStage('active');
      syncLocalSnapshot(payload.attempt_id, {
        isFinalized: false,
        currentIndex: nextIndex,
        defaultLanguage: payload.selected_language || 'python',
        selectedLanguageByProblem: restoredLangMap,
        unsyncedDrafts: dirtyToSync,
      });

      return dirtyToSync;
    },
    [syncLocalSnapshot, syncServerTimer],
  );

  const flushPendingDrafts = useCallback(async () => {
    if (debounceTimerRef.current) {
      window.clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    if (flushInFlightRef.current) {
      return flushInFlightRef.current;
    }

    let promise = null;
    const runFlushLoop = async () => {
      // Yield one microtask so flushInFlightRef.current = promise is assigned before finally can run
      await Promise.resolve();
      try {
        let flushedAny = false;
        while (true) {
          const activeId = attemptIdRef.current;
          if (!activeId || stageRef.current !== 'active') return true;

          const queued = pendingEditsRef.current;
          const entries = [];
          Object.entries(queued).forEach(([pid, langMap]) => {
            if (!langMap || typeof langMap !== 'object') return;
            Object.entries(langMap).forEach(([language, code]) => {
              entries.push({ pid, language, code });
            });
          });

          if (entries.length === 0) {
            if (flushedAny) {
              setSaveState('saved');
            }
            return true;
          }

          setSaveState('saving');
          for (const item of entries) {
            const res = await codingRequest(`/coding/${activeId}/draft`, {
              method: 'PATCH',
              clientSession: clientSessionRef.current,
              timeoutMs: 15000,
              body: {
                problem_id: item.pid,
                language: item.language,
                code: item.code,
                current_index: currentIndexRef.current,
              },
            });
            flushedAny = true;
            if (pendingEditsRef.current[item.pid]?.[item.language] === item.code) {
              const nextQueued = { ...pendingEditsRef.current };
              const probMap = { ...(nextQueued[item.pid] || {}) };
              delete probMap[item.language];
              if (Object.keys(probMap).length === 0) {
                delete nextQueued[item.pid];
              } else {
                nextQueued[item.pid] = probMap;
              }
              pendingEditsRef.current = nextQueued;
            }
            if (typeof res?.remaining_seconds === 'number') {
              syncServerTimer(res.remaining_seconds);
            }
          }
          syncLocalSnapshot(activeId, { unsyncedDrafts: pendingEditsRef.current });
        }
      } catch (err) {
        const activeId = attemptIdRef.current;
        setSaveState('local_only');
        syncLocalSnapshot(activeId, { unsyncedDrafts: pendingEditsRef.current });
        if (err.status === 409 && activeId && syncAttemptStateRef.current) {
          await syncAttemptStateRef.current(
            activeId,
            { unsyncedDrafts: pendingEditsRef.current },
            { preserveErrorMessage: err.message },
          );
          return false;
        }
        setError(err.message);
        return false;
      } finally {
        if (flushInFlightRef.current === promise) {
          flushInFlightRef.current = null;
        }
      }
    };

    promise = runFlushLoop();
    flushInFlightRef.current = promise;
    return promise;
  }, [syncLocalSnapshot, syncServerTimer]);

  const scheduleDraftFlush = useCallback(() => {
    if (debounceTimerRef.current) {
      window.clearTimeout(debounceTimerRef.current);
    }
    debounceTimerRef.current = window.setTimeout(() => {
      debounceTimerRef.current = null;
      flushPendingDrafts();
    }, DRAFT_DEBOUNCE_MS);
  }, [flushPendingDrafts]);

  const syncAttemptState = useCallback(
    async (targetId, storedSnapshot = null, options = {}) => {
      try {
        const data = await codingRequest(`/coding/${targetId}`, {
          clientSession: clientSessionRef.current,
          timeoutMs: 15000,
        });
        if (data.status === 'in_progress') {
          const hasPreservedError = Boolean(options.preserveErrorMessage);
          const unsynced = applyActivePayload(data, storedSnapshot, {
            clearError: !hasPreservedError,
          });
          if (hasPreservedError) {
            setError(options.preserveErrorMessage);
          } else if (unsynced && Object.keys(unsynced).length > 0) {
            window.setTimeout(() => {
              flushPendingDrafts();
            }, 50);
          }
          return true;
        }
        if (data.status === 'submitted' || data.status === 'auto_submitted') {
          transitionToResults(data);
          return true;
        }
        if (data.status === 'failed') {
          clearStoredCodingAttempt();
          setAttemptId(null);
          setStage('setup');
          setError(data.error || 'Previous coding attempt failed.');
          return false;
        }
      } catch (err) {
        if (err.status === 403 || err.status === 404) {
          clearStoredCodingAttempt();
          setAttemptId(null);
        }
        setStage('setup');
        setError(options.preserveErrorMessage || err.message);
        return false;
      }
      return false;
    },
    [applyActivePayload, flushPendingDrafts, transitionToResults],
  );

  useEffect(() => {
    syncAttemptStateRef.current = syncAttemptState;
  }, [syncAttemptState]);

  // Restore saved attempt on mount (never auto-creates a new attempt)
  useEffect(() => {
    const stored = readStoredCodingAttempt();
    if (!stored?.attemptId) return undefined;

    let cancelled = false;
    const restore = async () => {
      if (cancelled) return;
      await syncAttemptState(stored.attemptId, stored);
    };
    restore();

    return () => {
      cancelled = true;
    };
  }, [syncAttemptState]);

  const handleFinalSubmit = useCallback(
    async (isAutoSubmitted = false) => {
      const activeId = attemptIdRef.current;
      if (!activeId || submitLockRef.current) return;
      submitLockRef.current = true;
      setIsSubmittingAssessment(true);
      setRetryFinalSubmitAuto(null);
      setError('');

      try {
        if (debounceTimerRef.current) {
          window.clearTimeout(debounceTimerRef.current);
          debounceTimerRef.current = null;
        }

        // Flush pending debounced edits cleanly, falling back to inline drafts if needed
        await flushPendingDrafts();
        const remainingUnsynced = pendingEditsRef.current;
        const bodyPayload = {
          auto_submitted: Boolean(isAutoSubmitted),
        };
        if (remainingUnsynced && Object.keys(remainingUnsynced).length > 0) {
          bodyPayload.drafts = remainingUnsynced;
        }

        const result = await codingRequest(`/coding/${activeId}/submit`, {
          method: 'POST',
          clientSession: clientSessionRef.current,
          timeoutMs: 90000,
          body: bodyPayload,
        });
        transitionToResults(result);
      } catch (err) {
        if (err.status === 409 || err.isTimeout || err.isNetwork) {
          try {
            const latest = await codingRequest(`/coding/${activeId}`, {
              clientSession: clientSessionRef.current,
              timeoutMs: 15000,
            });
            if (latest.status === 'submitted' || latest.status === 'auto_submitted') {
              transitionToResults(latest);
              return;
            }
            if (latest.status === 'in_progress') {
              syncServerTimer(latest.remaining_seconds);
              submitLockRef.current = false;
              setConfirmModalType(null);
              setRetryFinalSubmitAuto(Boolean(isAutoSubmitted));
              setError(
                err.isTimeout || err.isNetwork
                  ? 'Final submission timed out or was interrupted, and your attempt is still active with drafts preserved. Click Try again or Finish Assessment to retry.'
                  : err.message,
              );
              return;
            }
          } catch {
            // Fall through keeping drafts and providing safe retry.
          }
          if (err.isTimeout || err.isNetwork) {
            setRetryFinalSubmitAuto(Boolean(isAutoSubmitted));
          }
        }
        submitLockRef.current = false;
        setConfirmModalType(null);
        setError(err.message);
      } finally {
        setIsSubmittingAssessment(false);
      }
    },
    [flushPendingDrafts, syncServerTimer, transitionToResults],
  );

  useEffect(() => {
    autoExpireHandlerRef.current = () => handleFinalSubmit(true);
  }, [handleFinalSubmit]);

  // Smooth server-anchored countdown + periodic 30s server resync
  useEffect(() => {
    if (stage !== 'active' || !attemptId) return undefined;

    const tick = () => {
      const { baseRemaining, syncedAtMs } = timerAnchorRef.current;
      if (!syncedAtMs) return;
      const elapsed = Math.floor((Date.now() - syncedAtMs) / 1000);
      const nextRemaining = Math.max(0, baseRemaining - elapsed);
      setTimeLeft(nextRemaining);
      if (nextRemaining <= 0 && !autoExpireFiredRef.current && !submitLockRef.current) {
        autoExpireFiredRef.current = true;
        if (autoExpireHandlerRef.current) {
          autoExpireHandlerRef.current();
        }
      }
    };

    const tickInterval = window.setInterval(tick, 250);
    const serverResync = async () => {
      if (document.visibilityState === 'hidden') return;
      const currentId = attemptIdRef.current;
      if (!currentId || stageRef.current !== 'active') return;
      try {
        const res = await codingRequest(`/coding/${currentId}`, {
          clientSession: clientSessionRef.current,
          timeoutMs: 15000,
        });
        if (res.status === 'submitted' || res.status === 'auto_submitted') {
          transitionToResults(res);
        } else if (res.status === 'in_progress') {
          syncServerTimer(res.remaining_seconds);
          if (res.hints && typeof res.hints === 'object') {
            setHintsByProblem(res.hints);
          }
          if (typeof res.hints_limit === 'number') {
            setHintsLimit(res.hints_limit);
          }
          if (typeof res.hints_remaining === 'number') {
            setHintsRemaining(res.hints_remaining);
          }
        }
      } catch {
        // Ignore transient background resync errors; timer anchor continues locally.
      }
    };

    const syncInterval = window.setInterval(serverResync, 30000);
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        tick();
        serverResync();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      window.clearInterval(tickInterval);
      window.clearInterval(syncInterval);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [stage, attemptId, syncServerTimer, transitionToResults]);

  // Clean up debounce timer on unmount
  useEffect(() => {
    return () => {
      if (debounceTimerRef.current) {
        window.clearTimeout(debounceTimerRef.current);
      }
    };
  }, []);

  const handleStartAssessment = async () => {
    if (isStarting) return;
    setIsStarting(true);
    setError('');
    setResumableAttemptId(null);

    if (!startIdempotencyRef.current) {
      startIdempotencyRef.current = makeToken('start-idem');
    }
    const headers = {
      'X-Idempotency-Key': startIdempotencyRef.current,
    };
    const supersededId = readSupersededCodingAttemptId();
    if (supersededId) {
      headers['X-Supersede-Attempt'] = supersededId;
    }

    try {
      const data = await codingRequest('/coding/start', {
        method: 'POST',
        clientSession: clientSessionRef.current,
        headers,
        timeoutMs: 20000,
      });
      startIdempotencyRef.current = null;
      clearSupersededCodingAttemptId();
      if (data.status === 'submitted' || data.status === 'auto_submitted') {
        transitionToResults(data);
      } else {
        applyActivePayload(data);
      }
    } catch (err) {
      if (err.status === 409) {
        startIdempotencyRef.current = null;
        const match = String(err.message || '').match(/\(([a-zA-Z0-9_-]{8,64})\)/);
        if (match?.[1]) {
          setResumableAttemptId(match[1]);
        }
      }
      setError(err.message);
    } finally {
      setIsStarting(false);
    }
  };

  const handleCodeChange = useCallback(
    (problemId, language, nextValue) => {
      if (!problemId || stageRef.current !== 'active' || submitLockRef.current) return;

      setDrafts((prev) => ({
        ...prev,
        [problemId]: {
          ...(prev[problemId] || {}),
          [language]: nextValue,
        },
      }));

      setQuestionSubmissions((prev) => {
        const verified = prev[problemId];
        if (!verified) return prev;
        if (verified.language === language && verified.submitted_code === nextValue) {
          return prev;
        }
        const next = { ...prev };
        delete next[problemId];
        return next;
      });

      pendingEditsRef.current = {
        ...pendingEditsRef.current,
        [problemId]: {
          ...(pendingEditsRef.current[problemId] || {}),
          [language]: nextValue,
        },
      };

      setSaveState('saving');
      syncLocalSnapshot(attemptIdRef.current, { unsyncedDrafts: pendingEditsRef.current });
      scheduleDraftFlush();
    },
    [scheduleDraftFlush, syncLocalSnapshot],
  );

  const handleSelectProblem = useCallback(
    async (nextIndex) => {
      setCurrentIndex(nextIndex);
      syncLocalSnapshot(attemptIdRef.current, { currentIndex: nextIndex });
      const activeId = attemptIdRef.current;
      if (!activeId) return;
      try {
        const res = await codingRequest(`/coding/${activeId}/draft`, {
          method: 'PATCH',
          clientSession: clientSessionRef.current,
          timeoutMs: 10000,
          body: { current_index: nextIndex },
        });
        if (typeof res?.remaining_seconds === 'number') {
          syncServerTimer(res.remaining_seconds);
        }
      } catch {
        // Navigation stays responsive locally even if background PATCH drops.
      }
    },
    [syncLocalSnapshot, syncServerTimer],
  );

  const handleChangeLanguage = useCallback(
    async (nextLanguage) => {
      const currentProblem = problemsRef.current[currentIndexRef.current];
      if (!currentProblem || stageRef.current !== 'active' || submitLockRef.current) return;
      const pid = currentProblem.id;

      const updatedMap = {
        ...selectedLangByProbRef.current,
        [pid]: nextLanguage,
      };
      setDefaultLanguage(nextLanguage);
      setSelectedLanguageByProblem(updatedMap);
      syncLocalSnapshot(attemptIdRef.current, {
        defaultLanguage: nextLanguage,
        selectedLanguageByProblem: updatedMap,
      });

      try {
        const res = await codingRequest(`/coding/${attemptIdRef.current}/draft`, {
          method: 'PATCH',
          clientSession: clientSessionRef.current,
          timeoutMs: 10000,
          body: {
            problem_id: pid,
            selected_language: nextLanguage,
          },
        });
        if (typeof res?.remaining_seconds === 'number') {
          syncServerTimer(res.remaining_seconds);
        }
      } catch (err) {
        if (err.status === 409) {
          syncAttemptState(attemptIdRef.current);
        }
      }
    },
    [syncAttemptState, syncLocalSnapshot, syncServerTimer],
  );

  const handleConfirmResetStarter = useCallback(async () => {
    const problem = problemsRef.current[currentIndexRef.current];
    if (!problem || !attemptIdRef.current) return;
    const pid = problem.id;
    const lang = selectedLangByProbRef.current[pid] || defaultLanguage || 'python';
    const starter = problem.starter_code?.[lang] || '';

    setConfirmModalType(null);
    handleCodeChange(pid, lang, starter);
    await flushPendingDrafts();
  }, [defaultLanguage, flushPendingDrafts, handleCodeChange]);

  const handleConflictRefresh = useCallback(
    async (err) => {
      if (err.status === 409 && attemptIdRef.current) {
        await syncAttemptState(
          attemptIdRef.current,
          { unsyncedDrafts: pendingEditsRef.current },
          { preserveErrorMessage: err.message },
        );
      } else {
        setError(err.message);
      }
    },
    [syncAttemptState],
  );

  const handleRunSamples = useCallback(async () => {
    const activeId = attemptIdRef.current;
    const initialProblem = problemsRef.current[currentIndexRef.current];
    if (!initialProblem || !activeId || submitLockRef.current) return;

    let targetProblemId = initialProblem.id;
    setError('');
    setRetryFinalSubmitAuto(null);
    setSampleErrorsByProblem((prev) => ({ ...prev, [targetProblemId]: null }));
    setConsoleTab('samples');
    setIsRunningSamples(true);
    try {
      // Fix 1: Flush pending draft edits cleanly before invoking execution
      const flushedOk = await flushPendingDrafts();
      if (!flushedOk || stageRef.current !== 'active' || submitLockRef.current) {
        return;
      }

      const problem = problemsRef.current[currentIndexRef.current];
      if (!problem) return;
      targetProblemId = problem.id;
      setSampleErrorsByProblem((prev) => ({ ...prev, [targetProblemId]: null }));
      const lang =
        (problem && selectedLangByProbRef.current[problem.id]) ||
        defaultLanguageRef.current ||
        'python';
      const code = resolveProblemCode(problem, draftsRef.current, lang);

      if (!code.trim()) {
        setError('Source code cannot be empty before running samples.');
        return;
      }
      if (utf8ByteLength(code) > CODING_SOURCE_MAX_BYTES) {
        setError('Source code exceeds the 64 KB limit.');
        return;
      }

      const res = await codingRequest(`/coding/${activeId}/run`, {
        method: 'POST',
        clientSession: clientSessionRef.current,
        timeoutMs: 60000,
        body: {
          problem_id: problem.id,
          language: lang,
          source_code: code,
          mode: 'samples',
        },
      });
      if (attemptIdRef.current !== activeId || stageRef.current !== 'active') return;
      setSampleRunsByProblem((prev) => ({ ...prev, [problem.id]: res }));
      setSampleErrorsByProblem((prev) => ({ ...prev, [problem.id]: null }));
    } catch (err) {
      if (attemptIdRef.current === activeId && stageRef.current === 'active' && err.status !== 409) {
        setSampleErrorsByProblem((prev) => ({
          ...prev,
          [targetProblemId]: { status: err.status, message: err.message },
        }));
      }
      await handleConflictRefresh(err);
    } finally {
      setIsRunningSamples(false);
    }
  }, [flushPendingDrafts, handleConflictRefresh]);

  const handleRunCustom = useCallback(async () => {
    const activeId = attemptIdRef.current;
    const initialProblem = problemsRef.current[currentIndexRef.current];
    if (!initialProblem || !activeId || submitLockRef.current) return;

    let targetProblemId = initialProblem.id;
    setError('');
    setRetryFinalSubmitAuto(null);
    setCustomErrorsByProblem((prev) => ({ ...prev, [targetProblemId]: null }));
    setConsoleTab('custom');
    setIsRunningCustom(true);
    try {
      const flushedOk = await flushPendingDrafts();
      if (!flushedOk || stageRef.current !== 'active' || submitLockRef.current) {
        return;
      }

      const problem = problemsRef.current[currentIndexRef.current];
      if (!problem) return;
      targetProblemId = problem.id;
      setCustomErrorsByProblem((prev) => ({ ...prev, [targetProblemId]: null }));
      const lang =
        (problem && selectedLangByProbRef.current[problem.id]) ||
        defaultLanguageRef.current ||
        'python';
      const code = resolveProblemCode(problem, draftsRef.current, lang);
      const stdinText = customInputByProblem[problem.id] || '';

      if (!code.trim()) {
        setError('Source code cannot be empty before executing custom input.');
        return;
      }

      const res = await codingRequest(`/coding/${activeId}/run`, {
        method: 'POST',
        clientSession: clientSessionRef.current,
        timeoutMs: 60000,
        body: {
          problem_id: problem.id,
          language: lang,
          source_code: code,
          mode: 'custom',
          custom_input: stdinText,
        },
      });
      if (attemptIdRef.current !== activeId || stageRef.current !== 'active') return;
      setCustomRunsByProblem((prev) => ({ ...prev, [problem.id]: res }));
      setCustomErrorsByProblem((prev) => ({ ...prev, [problem.id]: null }));
    } catch (err) {
      if (attemptIdRef.current === activeId && stageRef.current === 'active' && err.status !== 409) {
        setCustomErrorsByProblem((prev) => ({
          ...prev,
          [targetProblemId]: { status: err.status, message: err.message },
        }));
      }
      await handleConflictRefresh(err);
    } finally {
      setIsRunningCustom(false);
    }
  }, [flushPendingDrafts, customInputByProblem, handleConflictRefresh]);

  const handleSubmitQuestion = useCallback(async () => {
    const activeId = attemptIdRef.current;
    const initialProblem = problemsRef.current[currentIndexRef.current];
    if (!initialProblem || !activeId || submitLockRef.current) return;

    let targetProblemId = initialProblem.id;
    setError('');
    setRetryFinalSubmitAuto(null);
    setSubmissionErrorsByProblem((prev) => ({ ...prev, [targetProblemId]: null }));
    setConsoleTab('submission');
    setIsSubmittingQuestion(true);
    try {
      // Fix 1: Cancel pending debounce & flush edits BEFORE starting Judge0 evaluation
      const flushedOk = await flushPendingDrafts();
      if (!flushedOk || stageRef.current !== 'active' || submitLockRef.current) {
        return;
      }

      const problem = problemsRef.current[currentIndexRef.current];
      if (!problem) return;
      targetProblemId = problem.id;
      setSubmissionErrorsByProblem((prev) => ({ ...prev, [targetProblemId]: null }));
      const lang =
        (problem && selectedLangByProbRef.current[problem.id]) ||
        defaultLanguageRef.current ||
        'python';
      const code = resolveProblemCode(problem, draftsRef.current, lang);

      if (!code.trim()) {
        setError('Source code cannot be empty when submitting a solution.');
        return;
      }

      const res = await codingRequest(`/coding/${activeId}/questions/${problem.id}/submit`, {
        method: 'POST',
        clientSession: clientSessionRef.current,
        timeoutMs: 75000,
        body: {
          language: lang,
          source_code: code,
        },
      });
      if (attemptIdRef.current !== activeId || stageRef.current !== 'active') return;
      setQuestionSubmissions((prev) => ({
        ...prev,
        [problem.id]: { ...res, submitted_code: code },
      }));
      setSubmissionErrorsByProblem((prev) => ({ ...prev, [problem.id]: null }));
    } catch (err) {
      if (attemptIdRef.current === activeId && stageRef.current === 'active' && err.status !== 409) {
        setSubmissionErrorsByProblem((prev) => ({
          ...prev,
          [targetProblemId]: { status: err.status, message: err.message },
        }));
      }
      await handleConflictRefresh(err);
    } finally {
      setIsSubmittingQuestion(false);
    }
  }, [flushPendingDrafts, handleConflictRefresh]);

  const handleRetryGrading = useCallback(async () => {
    const targetId = resultData?.attempt_id || attemptIdRef.current;
    if (!targetId || isRetryingGrading) return;
    setIsRetryingGrading(true);
    setError('');
    try {
      const updated = await codingRequest(`/coding/${targetId}/retry-grading`, {
        method: 'POST',
        clientSession: clientSessionRef.current,
        timeoutMs: 90000,
      });
      transitionToResults(updated);
    } catch (err) {
      if (err.status === 409) {
        try {
          const latest = await codingRequest(`/coding/${targetId}`, {
            clientSession: clientSessionRef.current,
            timeoutMs: 15000,
          });
          transitionToResults(latest);
          if (latest.grading_status === 'completed') return;
        } catch {
          // Fall through to showing error banner.
        }
      }
      setError(err.message);
    } finally {
      setIsRetryingGrading(false);
    }
  }, [resultData, isRetryingGrading, transitionToResults]);

  const handleRequestHint = useCallback(
    async (requestedLevel) => {
      const activeId = attemptIdRef.current;
      const problem = problemsRef.current[currentIndexRef.current];
      if (
        !activeId ||
        !problem ||
        stageRef.current !== 'active' ||
        submitLockRef.current ||
        hintInFlightRef.current
      ) {
        return;
      }

      const requestToken = `${activeId}:${problem.id}:${Number(requestedLevel)}:${makeToken('hint')}`;
      hintInFlightRef.current = requestToken;

      const lang =
        selectedLangByProbRef.current[problem.id] ||
        defaultLanguageRef.current ||
        'python';

      setHintsOpen(true);
      setHintErrorByProblem((prev) => ({ ...prev, [problem.id]: '' }));
      setIsRequestingHint(true);
      try {
        const res = await codingRequest(`/coding/${activeId}/questions/${problem.id}/hint`, {
          method: 'POST',
          clientSession: clientSessionRef.current,
          timeoutMs: 45000,
          timeoutMessage:
            'AI hint request timed out while waiting for guidance. Checking whether your hint saved on the server…',
          networkMessage:
            'Unable to reach the AI hint service right now. Your code drafts remain preserved.',
          body: {
            level: Number(requestedLevel),
            language: lang,
          },
        });
        if (attemptIdRef.current !== activeId || stageRef.current !== 'active') {
          return;
        }
        setHintsByProblem((prev) => ({
          ...prev,
          [problem.id]: {
            ...(prev[problem.id] || {}),
            [String(res.level)]: res,
          },
        }));
        if (typeof res?.hints_limit === 'number') {
          setHintsLimit(res.hints_limit);
        }
        if (typeof res?.hints_remaining === 'number') {
          setHintsRemaining(res.hints_remaining);
        }
      } catch (err) {
        if (attemptIdRef.current !== activeId || stageRef.current !== 'active') {
          return;
        }
        if (err.status === 409) {
          await handleConflictRefresh(err);
          return;
        }
        if (err.isTimeout || err.isNetwork) {
          try {
            const latest = await codingRequest(`/coding/${activeId}`, {
              clientSession: clientSessionRef.current,
              timeoutMs: 12000,
            });
            if (attemptIdRef.current !== activeId || stageRef.current !== 'active') {
              return;
            }
            if (latest.status === 'submitted' || latest.status === 'auto_submitted') {
              transitionToResults(latest);
              return;
            }
            if (latest.status === 'in_progress') {
              syncServerTimer(latest.remaining_seconds);
              if (latest.hints && typeof latest.hints === 'object') {
                setHintsByProblem(latest.hints);
              }
              if (typeof latest.hints_limit === 'number') {
                setHintsLimit(latest.hints_limit);
              }
              if (typeof latest.hints_remaining === 'number') {
                setHintsRemaining(latest.hints_remaining);
              }
              const unlockedOnServer =
                latest.hints?.[problem.id]?.[String(Number(requestedLevel))];
              if (unlockedOnServer) {
                setHintErrorByProblem((prev) => ({ ...prev, [problem.id]: '' }));
                return;
              }
            }
          } catch {
            // Fall through keeping the accurate hint timeout/network error.
          }
        }
        if (attemptIdRef.current !== activeId || stageRef.current !== 'active') {
          return;
        }
        setHintErrorByProblem((prev) => ({ ...prev, [problem.id]: err.message }));
      } finally {
        if (hintInFlightRef.current === requestToken) {
          hintInFlightRef.current = null;
          setIsRequestingHint(false);
        }
      }
    },
    [handleConflictRefresh, syncServerTimer, transitionToResults],
  );

  const handleStartNewFromResults = useCallback(() => {
    if (resultData?.attempt_id) {
      writeSupersededCodingAttemptId(resultData.attempt_id);
    }
    clearStoredCodingAttempt();
    pendingEditsRef.current = {};
    hintInFlightRef.current = null;
    submitLockRef.current = false;
    setIsRequestingHint(false);
    autoExpireFiredRef.current = false;
    startIdempotencyRef.current = null;
    setResultData(null);
    setAttemptId(null);
    setProblems([]);
    setCurrentIndex(0);
    setDefaultLanguage('python');
    setSelectedLanguageByProblem({});
    setDrafts({});
    setQuestionSubmissions({});
    setHintsByProblem({});
    setHintsLimit(6);
    setHintsRemaining(6);
    setHintsOpen(false);
    setHintErrorByProblem({});
    setSampleRunsByProblem({});
    setSampleErrorsByProblem({});
    setCustomInputByProblem({});
    setCustomRunsByProblem({});
    setCustomErrorsByProblem({});
    setSubmissionErrorsByProblem({});
    setConsoleTab('samples');
    setSaveState('idle');
    setResumableAttemptId(null);
    setRetryFinalSubmitAuto(null);
    setError('');
    setStage('setup');
  }, [resultData]);

  // Confirmation modal summary statistics for Finish Assessment
  const currentProblem = problems[currentIndex];
  const verifiedCount = problems.filter((p) => Boolean(questionSubmissions[p.id])).length;
  const unsubmittedModifiedCount = problems.filter(
    (p) => !questionSubmissions[p.id] && hasModifiedDraft(p, drafts),
  ).length;
  const untouchedCount = Math.max(0, problems.length - verifiedCount - unsubmittedModifiedCount);

  if (stage === 'loading') {
    return (
      <LoadingState
        message="Restoring coding assessment…"
        subMessage="Synchronizing timer and saved drafts with server."
      />
    );
  }

  if (stage === 'results') {
    return (
      <CodingResults
        result={resultData}
        error={error}
        onDismissError={() => setError('')}
        onRetryGrading={handleRetryGrading}
        isRetryingGrading={isRetryingGrading}
        onStartNew={handleStartNewFromResults}
      />
    );
  }

  if (stage === 'setup') {
    return (
      <CodingSetup
        onStart={handleStartAssessment}
        isStarting={isStarting}
        error={error}
        onDismissError={() => setError('')}
        onResumeAttempt={(id) => {
          setStage('loading');
          syncAttemptState(id);
        }}
        resumableAttemptId={resumableAttemptId}
      />
    );
  }

  return (
    <>
      <CodingWorkspace
        problems={problems}
        currentIndex={currentIndex}
        onSelectProblem={handleSelectProblem}
        selectedLanguageByProblem={selectedLanguageByProblem}
        defaultLanguage={defaultLanguage}
        onChangeLanguage={handleChangeLanguage}
        drafts={drafts}
        onCodeChange={handleCodeChange}
        questionSubmissions={questionSubmissions}
        timeLeft={timeLeft}
        saveState={saveState}
        error={error}
        onRetryError={
          retryFinalSubmitAuto !== null
            ? () => handleFinalSubmit(retryFinalSubmitAuto)
            : undefined
        }
        onDismissError={() => {
          setError('');
          setRetryFinalSubmitAuto(null);
        }}
        consoleTab={consoleTab}
        onConsoleTabChange={setConsoleTab}
        sampleRunsByProblem={sampleRunsByProblem}
        sampleErrorsByProblem={sampleErrorsByProblem}
        customInput={(currentProblem && customInputByProblem[currentProblem.id]) || ''}
        onCustomInputChange={(val) => {
          if (!currentProblem) return;
          setCustomInputByProblem((prev) => ({ ...prev, [currentProblem.id]: val }));
        }}
        customRunResult={(currentProblem && customRunsByProblem[currentProblem.id]) || null}
        customError={(currentProblem && customErrorsByProblem[currentProblem.id]) || null}
        submissionError={(currentProblem && submissionErrorsByProblem[currentProblem.id]) || null}
        onRunSamples={handleRunSamples}
        onRunCustom={handleRunCustom}
        onSubmitQuestion={handleSubmitQuestion}
        onRequestReset={() => setConfirmModalType('reset')}
        onRequestFinish={() => setConfirmModalType('finish')}
        isRunningSamples={isRunningSamples}
        isRunningCustom={isRunningCustom}
        isSubmittingQuestion={isSubmittingQuestion}
        isSubmittingAssessment={isSubmittingAssessment}
        hintsByProblem={hintsByProblem}
        hintsRemaining={hintsRemaining}
        hintsLimit={hintsLimit}
        hintsOpen={hintsOpen}
        onToggleHintsOpen={setHintsOpen}
        onRequestHint={handleRequestHint}
        isRequestingHint={isRequestingHint}
        hintErrorByProblem={hintErrorByProblem}
        onDismissHintError={(pid) =>
          setHintErrorByProblem((prev) => ({ ...prev, [pid]: '' }))
        }
        isLocked={isSubmittingAssessment}
      />

      <CodingConfirmModal
        open={confirmModalType === 'finish'}
        title="Finish & Submit Assessment?"
        description="Once submitted, all code drafts are permanently locked and unverified edited drafts will be deterministically graded against hidden test cases."
        stats={[
          { label: 'Verified Submissions', value: `${verifiedCount} / ${problems.length}` },
          { label: 'Edited (Pending Grading)', value: String(unsubmittedModifiedCount) },
          { label: 'Unattempted', value: String(untouchedCount) },
        ]}
        warning={
          untouchedCount > 0
            ? `${untouchedCount} question(s) have no modified code and will receive 0 points.`
            : null
        }
        confirmLabel="Submit Assessment"
        cancelLabel="Return to Workspace"
        isBusy={isSubmittingAssessment}
        onConfirm={() => handleFinalSubmit(false)}
        onCancel={() => setConfirmModalType(null)}
      />

      <CodingConfirmModal
        open={confirmModalType === 'reset'}
        title="Reset to Starter Code?"
        description="This will replace your current code for the active language on this problem with the default starter template."
        warning="If this problem was previously submitted, modifying the draft will clear its verified submission badge until re-submitted."
        confirmLabel="Reset Code"
        cancelLabel="Keep Draft"
        onConfirm={handleConfirmResetStarter}
        onCancel={() => setConfirmModalType(null)}
      />
    </>
  );
};

export default CodingRound;

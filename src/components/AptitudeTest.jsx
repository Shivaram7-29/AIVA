import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import { motion as Motion, AnimatePresence } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import {
  Clock,
  BookOpen,
  CheckCircle2,
  ChevronRight,
  Flag,
  Sparkles,
  Trophy,
  BarChart3,
  RotateCcw,
  ArrowRight,
  XCircle,
  BrainCircuit,
  Layers,
  Loader2,
  AlertTriangle,
  MinusCircle,
} from 'lucide-react';
import { PageHeader, ScoreRing, ErrorBanner, LoadingState } from './ui';
import { extractError } from '../lib/api';

const API_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';
const ACTIVE_ATTEMPT_STORAGE_KEY = 'placementai_aptitude_active_attempt';
const CLIENT_SESSION_STORAGE_KEY = 'placementai_aptitude_client_id';
const SUPERSEDED_ATTEMPT_STORAGE_KEY = 'placementai_aptitude_superseded_attempt';
const START_LOCK_STORAGE_KEY = 'placementai_aptitude_start_lock';
const TOTAL_DURATION_SECONDS = 60 * 60;

const SECTION_META = [
  {
    name: 'Numerical Ability',
    count: 20,
    desc: 'Number Systems, Percentages, Profit & Loss, SI/CI, Time & Work, Speed & Distance, Ratios, DI',
  },
  {
    name: 'Logical Reasoning',
    count: 20,
    desc: 'Series, Coding-Decoding, Blood Relations, Direction Sense, Seating Arrangement, Syllogisms',
  },
  {
    name: 'Verbal Ability',
    count: 20,
    desc: 'Sentence Correction, Error Spotting, Vocabulary, Synonyms & Antonyms, Para-jumbles, Reading Comprehension',
  },
];

const DIFFICULTY_META = [
  { name: 'Easy', expected: 18 },
  { name: 'Medium', expected: 30 },
  { name: 'Hard', expected: 12 },
];

const readStoredAttempt = () => {
  try {
    const raw = window.localStorage.getItem(ACTIVE_ATTEMPT_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch {
    return null;
  }
};

const writeStoredAttempt = (payload) => {
  try {
    window.localStorage.setItem(ACTIVE_ATTEMPT_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // Keep assessment playable even if browser storage is unavailable.
  }
};

const clearStoredAttempt = () => {
  try {
    window.localStorage.removeItem(ACTIVE_ATTEMPT_STORAGE_KEY);
  } catch {
    // Ignore storage errors.
  }
};

const makeClientToken = (prefix = 'aiva') => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
};

const getOrCreateClientSessionId = () => {
  try {
    const existing = window.localStorage.getItem(CLIENT_SESSION_STORAGE_KEY);
    if (existing && existing.trim()) return existing.trim();
    const created = makeClientToken('client');
    window.localStorage.setItem(CLIENT_SESSION_STORAGE_KEY, created);
    return created;
  } catch {
    return null;
  }
};

const buildClientHeaders = (extra = {}) => {
  const headers = { ...extra };
  const clientSessionId = getOrCreateClientSessionId();
  if (clientSessionId) headers['X-Client-Session'] = clientSessionId;
  return headers;
};

const readSupersededAttemptId = () => {
  try {
    return window.localStorage.getItem(SUPERSEDED_ATTEMPT_STORAGE_KEY) || null;
  } catch {
    return null;
  }
};

const writeSupersededAttemptId = (id) => {
  try {
    if (id) window.localStorage.setItem(SUPERSEDED_ATTEMPT_STORAGE_KEY, id);
  } catch {
    // Ignore storage errors.
  }
};

const clearSupersededAttemptId = () => {
  try {
    window.localStorage.removeItem(SUPERSEDED_ATTEMPT_STORAGE_KEY);
  } catch {
    // Ignore storage errors.
  }
};

const acquireCrossTabStartLock = () => {
  try {
    const raw = window.localStorage.getItem(START_LOCK_STORAGE_KEY);
    if (raw) {
      const ts = Number(raw);
      if (Number.isFinite(ts) && Date.now() - ts < 5000) return false;
    }
    window.localStorage.setItem(START_LOCK_STORAGE_KEY, String(Date.now()));
    return true;
  } catch {
    return true;
  }
};

const releaseCrossTabStartLock = () => {
  try {
    window.localStorage.removeItem(START_LOCK_STORAGE_KEY);
  } catch {
    // Ignore storage errors.
  }
};

const formatDuration = (seconds) => {
  const safe = Math.max(0, Number(seconds) || 0);
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
};

const Timer = ({ seconds }) => {
  const isLow = seconds <= 300;
  return (
    <div
      className="flex items-center gap-2 px-3 py-2 rounded-lg"
      style={{
        background: isLow ? 'rgba(255,255,255,0.08)' : 'rgba(255,255,255,0.04)',
        border: `1px solid ${isLow ? 'rgba(255,255,255,0.28)' : 'rgba(255,255,255,0.1)'}`,
      }}
    >
      <Clock
        className={`w-3.5 h-3.5 ${isLow ? 'text-white animate-soft-pulse' : 'text-white/40'}`}
        strokeWidth={1.5}
      />
      <span className="font-mono font-medium text-[13px] text-white" data-testid="aptitude-timer">
        {formatDuration(seconds)}
      </span>
    </div>
  );
};

const DifficultyBadge = ({ difficulty }) => {
  const styles = {
    Easy: { background: 'rgba(255,255,255,0.06)', color: 'rgba(255,255,255,0.75)', border: '1px solid rgba(255,255,255,0.1)' },
    Medium: { background: 'rgba(255,255,255,0.1)', color: 'rgba(255,255,255,0.9)', border: '1px solid rgba(255,255,255,0.18)' },
    Hard: { background: 'rgba(255,255,255,0.16)', color: '#FFFFFF', border: '1px solid rgba(255,255,255,0.3)' },
  }[difficulty] || { background: 'rgba(255,255,255,0.06)', color: 'rgba(255,255,255,0.75)', border: '1px solid rgba(255,255,255,0.1)' };

  return (
    <span className="text-[11px] px-2.5 py-1 rounded-lg font-medium" style={styles}>
      {difficulty}
    </span>
  );
};

const AptitudeTest = () => {
  const navigate = useNavigate();
  const [stage, setStage] = useState('setup');
  const [attemptId, setAttemptId] = useState(null);
  const [questions, setQuestions] = useState([]);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [answers, setAnswers] = useState({});
  const [markedForReview, setMarkedForReview] = useState([]);
  const [deadlineMs, setDeadlineMs] = useState(null);
  const [timeLeft, setTimeLeft] = useState(TOTAL_DURATION_SECONDS);
  const [showConfirmModal, setShowConfirmModal] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isStarting, setIsStarting] = useState(false);
  const [generationProgress, setGenerationProgress] = useState(null);
  const [pollWarning, setPollWarning] = useState('');
  const [pollExhausted, setPollExhausted] = useState(false);
  const [pollRetryNonce, setPollRetryNonce] = useState(0);
  const [resultData, setResultData] = useState(null);
  const [reviewFilter, setReviewFilter] = useState('all');
  const [reviewSectionFilter, setReviewSectionFilter] = useState('all');
  const [error, setError] = useState('');

  const submitLockRef = useRef(false);
  const autoExpireFiredRef = useRef(false);
  const isStartingRef = useRef(false);
  const pollFailuresRef = useRef(0);
  const pollInFlightRef = useRef(false);
  const attemptIdRef = useRef(null);
  const answersRef = useRef(answers);
  const markedRef = useRef(markedForReview);
  const currentIndexRef = useRef(currentIndex);

  useEffect(() => {
    attemptIdRef.current = attemptId;
  }, [attemptId]);

  useEffect(() => {
    answersRef.current = answers;
  }, [answers]);

  useEffect(() => {
    markedRef.current = markedForReview;
  }, [markedForReview]);

  useEffect(() => {
    currentIndexRef.current = currentIndex;
  }, [currentIndex]);

  const persistLocalDraft = useCallback(
    (nextAttemptId, nextDeadlineMs, nextAnswers, nextMarked, nextIndex) => {
      if (!nextAttemptId) return;
      writeStoredAttempt({
        attemptId: nextAttemptId,
        deadlineMs: nextDeadlineMs,
        answers: nextAnswers,
        markedForReview: nextMarked,
        currentIndex: nextIndex,
      });
    },
    [],
  );

  const syncServerProgress = useCallback(
    async (targetAttemptId, nextAnswers, nextMarked, nextIndex) => {
      if (!targetAttemptId) return;
      try {
        const res = await fetch(`${API_URL}/aptitude/${targetAttemptId}/progress`, {
          method: 'PATCH',
          headers: buildClientHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            answers: nextAnswers,
            marked_for_review: nextMarked,
            current_index: nextIndex,
          }),
        });
        if (res.status === 409) {
          if (attemptIdRef.current !== targetAttemptId) return;
          const checkRes = await fetch(`${API_URL}/aptitude/${targetAttemptId}`, {
            headers: buildClientHeaders(),
          });
          const checkData = await checkRes.json();
          if (attemptIdRef.current !== targetAttemptId) return;
          if (checkRes.ok && (checkData.status === 'submitted' || checkData.status === 'auto_submitted')) {
            setResultData(checkData);
            setShowConfirmModal(false);
            setStage('result');
          }
        }
      } catch {
        // Local storage retains progress if a background sync fails transiently.
      }
    },
    [],
  );

  const applyActivePayload = useCallback(
    (data, storedOverrides = null) => {
      const nextQuestions = Array.isArray(data.questions) ? data.questions : [];
      const remaining = Math.max(0, Number(data.remaining_seconds ?? TOTAL_DURATION_SECONDS));
      const nextDeadlineMs = Date.now() + remaining * 1000;
      const validIds = new Set(nextQuestions.map((q) => q.id));

      const rawAnswers =
        storedOverrides && storedOverrides.attemptId === data.attempt_id && storedOverrides.answers
          ? storedOverrides.answers
          : data.draft_answers || {};
      const cleanAnswers = {};
      Object.entries(rawAnswers).forEach(([k, v]) => {
        const idNum = Number(k);
        if (validIds.has(idNum) && typeof v === 'string' && v.trim()) {
          cleanAnswers[idNum] = v;
        }
      });

      const rawMarked =
        storedOverrides && storedOverrides.attemptId === data.attempt_id && Array.isArray(storedOverrides.markedForReview)
          ? storedOverrides.markedForReview
          : data.marked_for_review || [];
      const cleanMarked = rawMarked.map(Number).filter((id) => validIds.has(id));

      const rawIndex =
        storedOverrides && storedOverrides.attemptId === data.attempt_id && Number.isInteger(storedOverrides.currentIndex)
          ? storedOverrides.currentIndex
          : Number(data.current_index || 0);
      const safeIndex = nextQuestions.length
        ? Math.max(0, Math.min(nextQuestions.length - 1, rawIndex))
        : 0;

      attemptIdRef.current = data.attempt_id;
      setAttemptId(data.attempt_id);
      setQuestions(nextQuestions);
      setAnswers(cleanAnswers);
      setMarkedForReview(cleanMarked);
      setCurrentIndex(safeIndex);
      setDeadlineMs(nextDeadlineMs);
      setTimeLeft(remaining);
      setResultData(null);
      setShowConfirmModal(false);
      submitLockRef.current = false;
      autoExpireFiredRef.current = false;

      persistLocalDraft(data.attempt_id, nextDeadlineMs, cleanAnswers, cleanMarked, safeIndex);
      setStage('test');
    },
    [persistLocalDraft],
  );

  const submitAssessment = useCallback(
    async ({ autoSubmitted = false, targetAttemptId = null } = {}) => {
      const activeAttemptId = targetAttemptId || attemptIdRef.current;
      if (!activeAttemptId || submitLockRef.current) return;
      submitLockRef.current = true;
      setIsSubmitting(true);
      setError('');

      const payloadAnswers = {};
      Object.entries(answersRef.current || {}).forEach(([qid, opt]) => {
        if (opt) payloadAnswers[String(qid)] = opt;
      });

      try {
        const res = await fetch(`${API_URL}/aptitude/${activeAttemptId}/submit`, {
          method: 'POST',
          headers: buildClientHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({
            answers: payloadAnswers,
            auto_submitted: autoSubmitted,
          }),
        });
        const data = await res.json();
        if (attemptIdRef.current !== activeAttemptId) return;
        if (res.status === 409) {
          const checkRes = await fetch(`${API_URL}/aptitude/${activeAttemptId}`, {
            headers: buildClientHeaders(),
          });
          const checkData = await checkRes.json();
          if (attemptIdRef.current !== activeAttemptId) return;
          if (!checkRes.ok) throw new Error(extractError(checkData));
          setResultData(checkData);
          setShowConfirmModal(false);
          setStage('result');
          return;
        }
        if (!res.ok) throw new Error(extractError(data, 'Could not submit assessment.'));
        setResultData(data);
        setShowConfirmModal(false);
        setStage('result');
      } catch (err) {
        submitLockRef.current = false;
        setError(
          err.message === 'Failed to fetch'
            ? 'Cannot connect to backend to grade your assessment. Your answers are preserved locally — please try submitting again.'
            : err.message,
        );
      } finally {
        setIsSubmitting(false);
      }
    },
    [],
  );

  // Restore active or finalized attempt across browser refreshes.
  useEffect(() => {
    const stored = readStoredAttempt();
    if (!stored?.attemptId) return;

    let cancelled = false;
    const restore = async () => {
      setStage('restoring');
      setError('');
      try {
        const res = await fetch(`${API_URL}/aptitude/${stored.attemptId}`, {
          headers: buildClientHeaders(),
        });
        const data = await res.json();
        if (cancelled) return;
        if (res.status === 404 || res.status === 403) {
          clearStoredAttempt();
          if (res.status === 403) {
            setError(extractError(data, 'Saved assessment belongs to a different session. Please start a new attempt.'));
          }
          setStage('setup');
          return;
        }
        if (!res.ok) throw new Error(extractError(data));

        if (data.status === 'generating') {
          attemptIdRef.current = data.attempt_id;
          setAttemptId(data.attempt_id);
          setGenerationProgress(data.progress || null);
          setPollWarning('');
          setPollExhausted(false);
          pollFailuresRef.current = 0;
          setStage('generating');
          return;
        }

        if (data.status === 'failed') {
          clearStoredAttempt();
          attemptIdRef.current = null;
          setAttemptId(null);
          setError(data.error || 'Previous assessment generation failed. Please try again.');
          setStage('setup');
          return;
        }

        if (data.status === 'submitted' || data.status === 'auto_submitted') {
          attemptIdRef.current = data.attempt_id;
          setAttemptId(data.attempt_id);
          setResultData(data);
          setStage('result');
          return;
        }

        if (Number(data.remaining_seconds) <= 0) {
          attemptIdRef.current = data.attempt_id;
          setAttemptId(data.attempt_id);
          setQuestions(Array.isArray(data.questions) ? data.questions : []);
          const localAns = stored.answers || {};
          answersRef.current = localAns;
          await submitAssessment({ autoSubmitted: true, targetAttemptId: data.attempt_id });
          return;
        }

        applyActivePayload(data, stored);
        if (stored.answers || stored.markedForReview) {
          syncServerProgress(
            data.attempt_id,
            stored.answers || {},
            stored.markedForReview || [],
            stored.currentIndex || 0,
          );
        }
      } catch (err) {
        if (cancelled) return;
        setError(
          err.message === 'Failed to fetch'
            ? 'Cannot connect to backend to restore your in-progress test. Make sure FastAPI is running.'
            : err.message,
        );
        setStage('setup');
      }
    };

    restore();
    return () => {
      cancelled = true;
    };
  }, [applyActivePayload, submitAssessment, syncServerProgress]);

  // Poll async generation job until all 60 questions are validated or failed.
  useEffect(() => {
    if (stage !== 'generating' || !attemptId || pollExhausted) return;

    let cancelled = false;
    let intervalId = null;

    const pollOnce = async () => {
      if (cancelled || pollInFlightRef.current) return;
      pollInFlightRef.current = true;
      try {
        const res = await fetch(`${API_URL}/aptitude/${attemptId}`, {
          headers: buildClientHeaders(),
        });
        if (cancelled) return;
        if (res.status === 404) {
          clearStoredAttempt();
          attemptIdRef.current = null;
          setAttemptId(null);
          setGenerationProgress(null);
          setError('Assessment generation session expired or was not found. Please start again.');
          setStage('setup');
          return;
        }
        const data = await res.json();
        if (cancelled) return;
        if (!res.ok) throw new Error(extractError(data));

        pollFailuresRef.current = 0;
        setPollWarning('');
        setPollExhausted(false);

        if (data.status === 'generating') {
          setGenerationProgress(data.progress || null);
          return;
        }

        if (data.status === 'in_progress') {
          if (!Array.isArray(data.questions) || data.questions.length !== 60) {
            throw new Error('Backend returned an incomplete assessment. Please try again.');
          }
          applyActivePayload(data);
          return;
        }

        if (data.status === 'failed') {
          clearStoredAttempt();
          attemptIdRef.current = null;
          setAttemptId(null);
          setGenerationProgress(null);
          setError(data.error || 'AI could not complete the 60-question assessment. Please try again.');
          setStage('setup');
          return;
        }

        if (data.status === 'submitted' || data.status === 'auto_submitted') {
          setResultData(data);
          setStage('result');
        }
      } catch (err) {
        if (cancelled) return;
        pollFailuresRef.current += 1;
        if (pollFailuresRef.current >= 5) {
          setPollExhausted(true);
          setPollWarning(
            err.message === 'Failed to fetch'
              ? 'Connection to the backend was interrupted. Your generation job is preserved — click Try again to resume.'
              : err.message,
          );
          if (intervalId) {
            window.clearInterval(intervalId);
            intervalId = null;
          }
        } else {
          setPollWarning('Connection hiccup — reconnecting to generation status…');
        }
      } finally {
        pollInFlightRef.current = false;
      }
    };

    pollOnce();
    intervalId = window.setInterval(pollOnce, 1200);
    return () => {
      cancelled = true;
      pollInFlightRef.current = false;
      if (intervalId) window.clearInterval(intervalId);
    };
  }, [stage, attemptId, pollExhausted, pollRetryNonce, applyActivePayload]);

  // Deadline-based countdown timer: stays accurate across tab switches & navigation.
  useEffect(() => {
    if (stage !== 'test' || !deadlineMs) return;

    const tick = () => {
      const remaining = Math.max(0, Math.ceil((deadlineMs - Date.now()) / 1000));
      setTimeLeft(remaining);
      if (remaining <= 0 && !submitLockRef.current && !autoExpireFiredRef.current) {
        autoExpireFiredRef.current = true;
        setShowConfirmModal(false);
        submitAssessment({ autoSubmitted: true });
      }
    };

    tick();
    const intervalId = window.setInterval(tick, 250);
    return () => window.clearInterval(intervalId);
  }, [stage, deadlineMs, submitAssessment]);

  const startTest = async () => {
    if (isStartingRef.current || stage === 'generating') return;
    isStartingRef.current = true;
    setIsStarting(true);
    setError('');
    setPollWarning('');
    setPollExhausted(false);
    pollFailuresRef.current = 0;

    let lockAcquired = false;
    try {
      // If another tab in this browser already has a generating attempt, attach instead of duplicating.
      const existing = readStoredAttempt();
      if (existing?.attemptId) {
        try {
          const checkRes = await fetch(`${API_URL}/aptitude/${existing.attemptId}`, {
            headers: buildClientHeaders(),
          });
          if (checkRes.ok) {
            const checkData = await checkRes.json();
            if (checkData.status === 'generating' && checkData.attempt_id) {
              attemptIdRef.current = checkData.attempt_id;
              setAttemptId(checkData.attempt_id);
              setGenerationProgress(checkData.progress || null);
              setStage('generating');
              return;
            }
          }
        } catch {
          // Proceed cleanly if checking existing attempt failed transiently.
        }
      }

      lockAcquired = acquireCrossTabStartLock();
      if (!lockAcquired) {
        throw new Error('Another request to start your assessment is already in progress.');
      }

      clearStoredAttempt();
      const headers = buildClientHeaders({ 'X-Idempotency-Key': makeClientToken('req') });
      const supersededId = readSupersededAttemptId();
      if (supersededId) headers['X-Supersede-Attempt'] = supersededId;

      const res = await fetch(`${API_URL}/aptitude/start`, { method: 'POST', headers });
      const data = await res.json();
      if (!res.ok) throw new Error(extractError(data));

      clearSupersededAttemptId();

      if (data.status === 'in_progress' && Array.isArray(data.questions) && data.questions.length === 60) {
        applyActivePayload(data);
        return;
      }

      if (data.status === 'generating' && data.attempt_id) {
        attemptIdRef.current = data.attempt_id;
        setAttemptId(data.attempt_id);
        setGenerationProgress(data.progress || null);
        writeStoredAttempt({ attemptId: data.attempt_id });
        setStage('generating');
        return;
      }

      throw new Error('Unexpected response while starting assessment. Please try again.');
    } catch (err) {
      setError(
        err.message === 'Failed to fetch'
          ? 'Cannot connect to backend. Make sure FastAPI is running.'
          : err.message,
      );
      setStage('setup');
    } finally {
      if (lockAcquired) releaseCrossTabStartLock();
      isStartingRef.current = false;
      setIsStarting(false);
    }
  };

  const updateProgressState = useCallback(
    (nextAnswers, nextMarked, nextIndex) => {
      persistLocalDraft(attemptId, deadlineMs, nextAnswers, nextMarked, nextIndex);
      syncServerProgress(attemptId, nextAnswers, nextMarked, nextIndex);
    },
    [attemptId, deadlineMs, persistLocalDraft, syncServerProgress],
  );

  const selectAnswer = (questionId, option) => {
    if (timeLeft <= 0 || isSubmitting || submitLockRef.current) return;
    const nextAnswers = { ...answers, [questionId]: option };
    setAnswers(nextAnswers);
    updateProgressState(nextAnswers, markedForReview, currentIndex);
  };

  const clearAnswer = (questionId) => {
    if (timeLeft <= 0 || isSubmitting || submitLockRef.current || !answers[questionId]) return;
    const nextAnswers = { ...answers };
    delete nextAnswers[questionId];
    setAnswers(nextAnswers);
    updateProgressState(nextAnswers, markedForReview, currentIndex);
  };

  const toggleMarkForReview = (questionId) => {
    if (timeLeft <= 0 || isSubmitting || submitLockRef.current) return;
    const exists = markedForReview.includes(questionId);
    const nextMarked = exists
      ? markedForReview.filter((id) => id !== questionId)
      : [...markedForReview, questionId];
    setMarkedForReview(nextMarked);
    updateProgressState(answers, nextMarked, currentIndex);
  };

  const goToQuestion = (index) => {
    const clamped = Math.max(0, Math.min(questions.length - 1, index));
    setCurrentIndex(clamped);
    updateProgressState(answers, markedForReview, clamped);
  };

  const nextQuestion = () => goToQuestion(currentIndex + 1);
  const prevQuestion = () => goToQuestion(currentIndex - 1);

  const handleRetake = () => {
    if (stage === 'generating' && attemptIdRef.current) {
      writeSupersededAttemptId(attemptIdRef.current);
    }
    clearStoredAttempt();
    submitLockRef.current = false;
    autoExpireFiredRef.current = false;
    isStartingRef.current = false;
    pollFailuresRef.current = 0;
    pollInFlightRef.current = false;
    attemptIdRef.current = null;
    setAttemptId(null);
    setGenerationProgress(null);
    setPollWarning('');
    setPollExhausted(false);
    setQuestions([]);
    setAnswers({});
    setMarkedForReview([]);
    setCurrentIndex(0);
    setDeadlineMs(null);
    setTimeLeft(TOTAL_DURATION_SECONDS);
    setResultData(null);
    setReviewFilter('all');
    setReviewSectionFilter('all');
    setError('');
    setStage('setup');
  };

  const sectionGroups = useMemo(() => {
    return SECTION_META.map((sec) => ({
      ...sec,
      items: questions
        .map((q, idx) => ({ q, idx }))
        .filter(({ q }) => (q.section || q.topic) === sec.name),
    }));
  }, [questions]);

  const currentQ = questions[currentIndex];
  const answeredCount = Object.keys(answers).length;
  const markedSet = useMemo(() => new Set(markedForReview), [markedForReview]);
  const markedCount = markedForReview.length;

  /* ── SETUP ────────────────────────────────────────────────── */
  if (stage === 'setup') {
    return (
      <div className="max-w-[920px] mx-auto space-y-6">
        <PageHeader
          kicker="Aptitude Assessment"
          title="Aptitude Assessment."
          subtitle="Comprehensive campus placement aptitude test modeled on TCS NQT — 60 MCQs across 3 sections in 60 minutes."
        />

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {[
            { label: 'Questions', value: '60', icon: BookOpen },
            { label: 'Duration', value: '60 min', icon: Clock },
            { label: 'Sections', value: '3', icon: BrainCircuit },
            { label: 'Difficulty Mix', value: '18 / 30 / 12', icon: Layers },
          ].map((item) => (
            <div key={item.label} className="vex-card p-4 text-center">
              <item.icon className="w-5 h-5 mx-auto mb-2 text-white/50" strokeWidth={1.5} />
              <p className="text-[20px] font-normal text-white leading-none">{item.value}</p>
              <p className="text-[11px] text-white/40 mt-1">{item.label}</p>
            </div>
          ))}
        </div>

        <div className="vex-card p-6 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-[13px] font-medium text-white">Sections & Difficulty Distribution</p>
            <span className="text-[11px] text-white/40">Per section: 6 Easy · 10 Medium · 4 Hard</span>
          </div>
          {SECTION_META.map(({ name, count, desc }) => (
            <div key={name} className="flex flex-col gap-1">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-medium text-white/80">{name}</span>
                <span className="text-[11px] text-white/40">{count} questions</span>
              </div>
              <p className="text-[12px] text-white/40 pl-1">{desc}</p>
            </div>
          ))}
        </div>

        <AnimatePresence>
          {error && <ErrorBanner title="Couldn't start assessment" message={error} onDismiss={() => setError('')} />}
        </AnimatePresence>

        <button
          onClick={startTest}
          disabled={isStarting}
          className="vex-btn-pill-primary w-full py-3.5 flex items-center justify-center gap-2 disabled:opacity-60"
        >
          {isStarting ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              Starting Assessment…
            </>
          ) : (
            <>
              <Sparkles className="w-4 h-4" strokeWidth={1.5} />
              Start Aptitude Assessment
            </>
          )}
        </button>
      </div>
    );
  }

  /* ── GENERATING (LIVE PROGRESS) ───────────────────────────── */
  if (stage === 'generating') {
    const progress = generationProgress || {
      current_section: 'Numerical Ability',
      questions_generated: 0,
      total_questions: 60,
      percentage: 0,
      status_message: 'Starting assessment generation...',
      sections: {},
    };
    const totalReq = progress.total_questions || 60;
    const generatedCount = progress.questions_generated || 0;
    const pct = Math.max(0, Math.min(100, Number(progress.percentage ?? Math.round((generatedCount / totalReq) * 100))));

    return (
      <div className="max-w-[860px] mx-auto space-y-6">
        <PageHeader
          kicker="Aptitude Assessment"
          title="Preparing Your Assessment."
          subtitle="Generating and validating 60 fresh campus-placement questions across 3 sections."
        />

        <div className="vex-card p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div
                className="w-10 h-10 rounded-xl flex items-center justify-center flex-shrink-0"
                style={{ background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.1)' }}
              >
                <Loader2 className="w-5 h-5 text-white animate-spin" strokeWidth={1.75} />
              </div>
              <div>
                <p className="text-[14px] font-medium text-white" data-testid="generation-status-message">
                  {progress.status_message || 'Generating questions…'}
                </p>
                <p className="text-[12px] text-white/45 mt-0.5">
                  Current section: {progress.current_section || 'Validating full assessment'}
                </p>
              </div>
            </div>
            <div className="text-right">
              <p className="text-[22px] font-normal text-white leading-none" data-testid="generation-total-progress">
                {generatedCount}/{totalReq}
              </p>
              <p className="text-[11px] text-white/40 mt-1">{pct}% validated</p>
            </div>
          </div>

          <div className="h-2 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.06)' }}>
            <Motion.div
              className="h-full rounded-full bg-white"
              initial={{ width: 0 }}
              animate={{ width: `${pct}%` }}
              transition={{ duration: 0.35, ease: 'easeOut' }}
            />
          </div>
        </div>

        {/* Section-wise progress */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {SECTION_META.map((secMeta) => {
            const sec = progress.sections?.[secMeta.name] || {
              generated: 0,
              target: secMeta.count,
              status: 'pending',
              difficulty: { Easy: 0, Medium: 0, Hard: 0 },
            };
            const secPct = sec.target ? Math.round((sec.generated / sec.target) * 100) : 0;
            const statusLabel =
              sec.status === 'completed'
                ? 'Completed'
                : sec.status === 'generating'
                  ? 'In Progress'
                  : 'Pending';

            return (
              <div key={secMeta.name} className="vex-card p-4 space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <p className="text-[13px] font-medium text-white">{secMeta.name}</p>
                  <span
                    className="text-[10px] px-2 py-0.5 rounded-md font-medium"
                    style={{
                      background:
                        sec.status === 'completed'
                          ? 'rgba(255,255,255,0.14)'
                          : sec.status === 'generating'
                            ? 'rgba(255,255,255,0.08)'
                            : 'rgba(255,255,255,0.04)',
                      color: sec.status === 'pending' ? 'rgba(255,255,255,0.45)' : '#FFFFFF',
                    }}
                  >
                    {statusLabel}
                  </span>
                </div>
                <div className="flex items-baseline justify-between text-[12px]">
                  <span className="text-white/50">Validated</span>
                  <span className="text-white font-medium">
                    {sec.generated}/{sec.target}
                  </span>
                </div>
                <div className="h-1.5 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.06)' }}>
                  <Motion.div
                    className="h-full rounded-full bg-white"
                    initial={{ width: 0 }}
                    animate={{ width: `${secPct}%` }}
                    transition={{ duration: 0.35 }}
                  />
                </div>
                <p className="text-[11px] text-white/40">
                  E {sec.difficulty?.Easy ?? 0}/6 · M {sec.difficulty?.Medium ?? 0}/10 · H {sec.difficulty?.Hard ?? 0}/4
                </p>
              </div>
            );
          })}
        </div>

        <AnimatePresence>
          {pollWarning && (
            <ErrorBanner
              title={pollExhausted ? 'Connection interrupted' : 'Reconnecting'}
              message={pollWarning}
              onRetry={
                pollExhausted
                  ? () => {
                      pollFailuresRef.current = 0;
                      setPollWarning('');
                      setPollExhausted(false);
                      setPollRetryNonce((n) => n + 1);
                    }
                  : undefined
              }
            />
          )}
        </AnimatePresence>

        <div
          className="rounded-xl px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-[12px] text-white/50"
          style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.07)' }}
        >
          <span className="flex items-center gap-2">
            <Clock className="w-3.5 h-3.5 text-white/50 flex-shrink-0" strokeWidth={1.5} />
            Your 60-minute assessment timer starts only once all 60 questions are validated. Safe to refresh.
          </span>
          <button
            type="button"
            onClick={handleRetake}
            data-testid="generation-return-setup"
            className="text-[12px] text-white/75 hover:text-white underline transition-colors"
          >
            Return to Setup
          </button>
        </div>
      </div>
    );
  }

  /* ── RESTORING ────────────────────────────────────────────── */
  if (stage === 'loading' || stage === 'restoring') {
    return (
      <div className="max-w-[860px] mx-auto flex items-center justify-center min-h-[60vh]">
        <LoadingState
          message="Restoring Your Assessment…"
          subMessage="Syncing generation status, timer, and saved responses from the server"
        />
      </div>
    );
  }

  /* ── RESULT ───────────────────────────────────────────────── */
  if (stage === 'result' && resultData) {
    const total = resultData.total_questions || 60;
    const score = resultData.score ?? resultData.correct_count ?? 0;
    const incorrect = resultData.incorrect_count ?? 0;
    const unanswered = resultData.unanswered_count ?? 0;
    const accuracy = resultData.accuracy_percentage ?? 0;
    const sectionScores = resultData.section_scores || {};
    const difficultyScores = resultData.difficulty_scores || {};
    const reviewItems = Array.isArray(resultData.review) ? resultData.review : [];

    const filteredReview = reviewItems.filter((item) => {
      if (reviewFilter !== 'all' && item.status !== reviewFilter) return false;
      if (reviewSectionFilter !== 'all' && (item.section || item.topic) !== reviewSectionFilter) return false;
      return true;
    });

    return (
      <div className="max-w-[920px] mx-auto space-y-6">
        <Motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} className="text-center space-y-3 py-6">
          <Motion.div
            initial={{ scale: 0 }}
            animate={{ scale: 1 }}
            transition={{ type: 'spring', stiffness: 200, damping: 18 }}
            className="w-16 h-16 mx-auto rounded-full flex items-center justify-center"
            style={{ background: 'rgba(255,255,255,0.08)' }}
          >
            <Trophy className="w-8 h-8 text-white" strokeWidth={1.5} />
          </Motion.div>
          <h2 className="text-[26px] font-normal text-white tracking-tight">
            {resultData.auto_submitted ? 'Assessment Auto-Submitted' : 'Assessment Complete'}
          </h2>
          <p className="text-[14px] text-white/40">
            Campus Placement Aptitude Assessment · Time Taken: {formatDuration(resultData.time_taken_seconds || 0)}
          </p>
        </Motion.div>

        {/* Score ring + primary stats */}
        <div className="vex-card p-6">
          <div className="flex flex-col md:flex-row items-center gap-8">
            <ScoreRing value={accuracy} max={100} size={124} label={`Accuracy (${accuracy}%)`} />
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 flex-1 w-full">
              <div className="text-center">
                <p className="text-[28px] font-normal text-white leading-none">{score}/{total}</p>
                <p className="text-[11px] text-white/40 mt-1.5">Total Score</p>
              </div>
              <div className="text-center">
                <p className="text-[28px] font-normal text-white leading-none">{score}</p>
                <p className="text-[11px] text-white/40 mt-1.5">Correct</p>
              </div>
              <div className="text-center">
                <p className="text-[28px] font-normal text-white leading-none">{incorrect}</p>
                <p className="text-[11px] text-white/40 mt-1.5">Incorrect</p>
              </div>
              <div className="text-center">
                <p className="text-[28px] font-normal text-white leading-none">{unanswered}</p>
                <p className="text-[11px] text-white/40 mt-1.5">Unanswered</p>
              </div>
            </div>
          </div>
        </div>

        {/* Section-wise & Difficulty-wise Performance */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="vex-card p-5 space-y-4">
            <h3 className="text-[13px] font-medium text-white flex items-center gap-2">
              <BarChart3 className="w-4 h-4 text-white/50" strokeWidth={1.5} />
              Section-wise Performance
            </h3>
            {SECTION_META.map(({ name, count }) => {
              const stats = sectionScores[name] || { correct: 0, total: count, percentage: 0 };
              const pct = stats.total ? (stats.correct / stats.total) * 100 : 0;
              return (
                <div key={name} className="space-y-1.5">
                  <div className="flex items-center justify-between text-[12px]">
                    <span className="text-white/75">{name}</span>
                    <span className="text-white/50">
                      {stats.correct}/{stats.total} ({stats.percentage ?? Math.round(pct)}%)
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.06)' }}>
                    <Motion.div
                      className="h-full rounded-full bg-white"
                      initial={{ width: 0 }}
                      animate={{ width: `${pct}%` }}
                      transition={{ duration: 0.7 }}
                    />
                  </div>
                </div>
              );
            })}
          </div>

          <div className="vex-card p-5 space-y-4">
            <h3 className="text-[13px] font-medium text-white flex items-center gap-2">
              <Layers className="w-4 h-4 text-white/50" strokeWidth={1.5} />
              Difficulty-wise Performance
            </h3>
            {DIFFICULTY_META.map(({ name, expected }) => {
              const stats = difficultyScores[name] || { correct: 0, total: expected, percentage: 0 };
              const pct = stats.total ? (stats.correct / stats.total) * 100 : 0;
              return (
                <div key={name} className="space-y-1.5">
                  <div className="flex items-center justify-between text-[12px]">
                    <span className="text-white/75">{name}</span>
                    <span className="text-white/50">
                      {stats.correct}/{stats.total} ({stats.percentage ?? Math.round(pct)}%)
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.06)' }}>
                    <Motion.div
                      className="h-full rounded-full bg-white"
                      initial={{ width: 0 }}
                      animate={{ width: `${pct}%` }}
                      transition={{ duration: 0.7 }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Review Answers */}
        <details open className="vex-card overflow-hidden">
          <summary className="px-5 py-4 text-[13px] font-medium text-white/80 cursor-pointer hover:text-white transition-colors">
            Review All Answers ({reviewItems.length} questions)
          </summary>
          <div className="px-5 pb-5 pt-3 space-y-4" style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}>
            {/* Review Filters */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5">
                {[
                  { id: 'all', label: `All (${reviewItems.length})` },
                  { id: 'correct', label: `Correct (${score})` },
                  { id: 'incorrect', label: `Incorrect (${incorrect})` },
                  { id: 'unanswered', label: `Unanswered (${unanswered})` },
                ].map((f) => (
                  <button
                    key={f.id}
                    onClick={() => setReviewFilter(f.id)}
                    className="text-[11px] px-2.5 py-1 rounded-lg transition-all"
                    style={{
                      background: reviewFilter === f.id ? 'rgba(255,255,255,0.14)' : 'transparent',
                      color: reviewFilter === f.id ? '#FFFFFF' : 'rgba(255,255,255,0.5)',
                      border: `1px solid ${reviewFilter === f.id ? 'rgba(255,255,255,0.25)' : 'rgba(255,255,255,0.08)'}`,
                    }}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {['all', ...SECTION_META.map((s) => s.name)].map((sec) => (
                  <button
                    key={sec}
                    onClick={() => setReviewSectionFilter(sec)}
                    className="text-[11px] px-2.5 py-1 rounded-lg transition-all"
                    style={{
                      background: reviewSectionFilter === sec ? 'rgba(255,255,255,0.12)' : 'transparent',
                      color: reviewSectionFilter === sec ? '#FFFFFF' : 'rgba(255,255,255,0.45)',
                      border: `1px solid ${reviewSectionFilter === sec ? 'rgba(255,255,255,0.22)' : 'rgba(255,255,255,0.08)'}`,
                    }}
                  >
                    {sec === 'all' ? 'All Sections' : sec}
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-3 max-h-[620px] overflow-y-auto pr-1">
              {filteredReview.map((q) => {
                const userAns = q.selected_answer;
                const isCorrect = q.is_correct;
                const isUnanswered = q.status === 'unanswered';
                return (
                  <div
                    key={q.id}
                    className="rounded-xl p-4 space-y-2.5"
                    style={{ background: 'rgba(255,255,255,0.02)', border: '1px solid rgba(255,255,255,0.07)' }}
                  >
                    <div className="flex items-start gap-2.5">
                      {isCorrect ? (
                        <CheckCircle2 className="w-4 h-4 text-white/85 mt-0.5 flex-shrink-0" strokeWidth={2} />
                      ) : isUnanswered ? (
                        <MinusCircle className="w-4 h-4 text-white/35 mt-0.5 flex-shrink-0" strokeWidth={2} />
                      ) : (
                        <XCircle className="w-4 h-4 text-white/50 mt-0.5 flex-shrink-0" strokeWidth={2} />
                      )}
                      <div className="flex-1 min-w-0 space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-[11px] text-white/40 font-medium">Q{q.id}</span>
                          <span className="text-[10px] px-2 py-0.5 rounded-md text-white/60" style={{ background: 'rgba(255,255,255,0.05)' }}>
                            {q.section}
                          </span>
                          <DifficultyBadge difficulty={q.difficulty} />
                          <span className="text-[11px] text-white/45 ml-auto capitalize">{q.status}</span>
                        </div>
                        <p className="text-[13px] text-white leading-relaxed whitespace-pre-line">{q.question}</p>
                        <div className="space-y-1 text-[12px]">
                          <p className={isCorrect ? 'text-white/80' : 'text-white/50'}>
                            <span className="text-white/35">Your answer: </span>
                            {userAns ? `${userAns}. ${q.options?.[userAns] || ''}` : 'Not answered'}
                          </p>
                          <p className="text-white/85">
                            <span className="text-white/45">Correct answer: </span>
                            {q.correct_answer}. {q.options?.[q.correct_answer] || ''}
                          </p>
                        </div>
                        {q.explanation && (
                          <div
                            className="rounded-lg px-3 py-2 text-[12px] text-white/65 leading-relaxed"
                            style={{ background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.06)' }}
                          >
                            <span className="text-white/45 font-medium">Explanation: </span>
                            {q.explanation}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
              {filteredReview.length === 0 && (
                <p className="text-center text-[13px] text-white/40 py-8">
                  No questions match the selected filters.
                </p>
              )}
            </div>
          </div>
        </details>

        <div className="flex gap-3">
          <button
            onClick={handleRetake}
            className="vex-btn-secondary flex-1 py-3 text-[13px] flex items-center justify-center gap-2"
          >
            <RotateCcw className="w-4 h-4" strokeWidth={1.5} /> Retake Assessment
          </button>
          <button
            onClick={() => navigate('/dashboard/coding')}
            className="vex-btn-primary flex-1 py-3 text-[13px] flex items-center justify-center gap-2"
          >
            Continue <ArrowRight className="w-4 h-4" />
          </button>
        </div>
      </div>
    );
  }

  /* ── TEST ─────────────────────────────────────────────────── */
  const isCurrentMarked = currentQ ? markedSet.has(currentQ.id) : false;

  return (
    <div className="flex flex-col lg:flex-row gap-5" style={{ minHeight: 'calc(100vh - 200px)' }}>
      {/* Sidebar — 60-question section-grouped navigator */}
      <div className="w-full lg:w-72 flex-shrink-0 vex-card p-4 flex flex-col">
        <div className="flex items-center justify-between mb-3">
          <p className="text-[10px] font-medium text-white/35 uppercase tracking-wider">Question Navigator</p>
          <span className="text-[11px] text-white/50">{answeredCount}/{questions.length}</span>
        </div>

        <div className="space-y-4 overflow-y-auto max-h-[430px] pr-1">
          {sectionGroups.map((group) => (
            <div key={group.name} className="space-y-2">
              <div className="flex items-center justify-between">
                <p className="text-[11px] font-medium text-white/70">{group.name}</p>
                <span className="text-[10px] text-white/35">
                  {group.items.filter(({ q }) => answers[q.id] !== undefined).length}/{group.items.length}
                </span>
              </div>
              <div className="grid grid-cols-10 lg:grid-cols-5 gap-1.5">
                {group.items.map(({ q, idx }) => {
                  const isAnswered = answers[q.id] !== undefined;
                  const isCurrent = idx === currentIndex;
                  const isMarked = markedSet.has(q.id);
                  return (
                    <button
                      key={q.id}
                      onClick={() => goToQuestion(idx)}
                      aria-label={`Question ${idx + 1}${isMarked ? ', marked for review' : ''}${isAnswered ? ', answered' : ''}`}
                      className="relative w-full h-8 rounded-md text-[11px] font-medium flex items-center justify-center transition-all"
                      style={{
                        background: isCurrent
                          ? '#FFFFFF'
                          : isAnswered
                            ? 'rgba(255,255,255,0.14)'
                            : 'rgba(255,255,255,0.03)',
                        color: isCurrent ? '#000000' : isAnswered ? '#FFFFFF' : 'rgba(255,255,255,0.45)',
                        border: isCurrent
                          ? '1px solid #FFFFFF'
                          : isMarked
                            ? '1px dashed rgba(255,255,255,0.65)'
                            : isAnswered
                              ? '1px solid rgba(255,255,255,0.22)'
                              : '1px solid rgba(255,255,255,0.08)',
                      }}
                    >
                      {idx + 1}
                      {isMarked && (
                        <span
                          className="absolute top-0.5 right-0.5 w-1.5 h-1.5 rounded-full"
                          style={{ background: isCurrent ? '#000000' : '#FFFFFF' }}
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        {/* Legend & Progress */}
        <div className="mt-4 pt-3 space-y-3" style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}>
          <div className="grid grid-cols-2 gap-1.5 text-[10px] text-white/45">
            <span className="flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-sm bg-white inline-block" /> Current
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-sm inline-block" style={{ background: 'rgba(255,255,255,0.16)', border: '1px solid rgba(255,255,255,0.25)' }} /> Answered
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-sm inline-block" style={{ border: '1px dashed rgba(255,255,255,0.7)' }} /> Review
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-sm inline-block" style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.12)' }} /> Unanswered
            </span>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px]">
              <span className="text-white/40">Answered</span>
              <span className="text-white font-medium">{answeredCount}/{questions.length}</span>
            </div>
            <div className="flex items-center justify-between text-[11px]">
              <span className="text-white/40">Marked for Review</span>
              <span className="text-white font-medium">{markedCount}</span>
            </div>
            <div className="h-1 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.06)' }}>
              <Motion.div
                className="h-full bg-white rounded-full"
                animate={{ width: `${questions.length ? (answeredCount / questions.length) * 100 : 0}%` }}
                transition={{ duration: 0.3 }}
              />
            </div>
          </div>

          <button
            onClick={() => setShowConfirmModal(true)}
            disabled={isSubmitting}
            className="vex-btn-primary w-full py-2.5 text-[12px] flex items-center justify-center gap-1.5"
          >
            <CheckCircle2 className="w-3.5 h-3.5" /> Submit Assessment
          </button>
        </div>
      </div>

      {/* Question Area */}
      <div className="flex-1 flex flex-col min-h-0">
        {error && (
          <div className="mb-4">
            <ErrorBanner
              title="Submission issue"
              message={error}
              onRetry={timeLeft <= 0 ? () => submitAssessment({ autoSubmitted: true }) : undefined}
              onDismiss={() => setError('')}
            />
          </div>
        )}

        <div
          className="flex flex-wrap items-center justify-between gap-3 pb-4 mb-5 flex-shrink-0"
          style={{ borderBottom: '1px solid rgba(255,255,255,0.06)' }}
        >
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-[14px] font-medium text-white">
              Question {currentIndex + 1} of {questions.length}
            </span>
            {currentQ && (
              <>
                <span
                  className="text-[11px] px-2.5 py-1 rounded-lg text-white/75 font-medium"
                  style={{ background: 'rgba(255,255,255,0.06)' }}
                >
                  {currentQ.section || currentQ.topic}
                </span>
                <DifficultyBadge difficulty={currentQ.difficulty} />
              </>
            )}
          </div>
          <div className="flex items-center gap-2">
            {currentQ && (
              <button
                onClick={() => toggleMarkForReview(currentQ.id)}
                className="px-3 py-2 rounded-lg text-[12px] font-medium flex items-center gap-1.5 transition-all"
                style={{
                  background: isCurrentMarked ? 'rgba(255,255,255,0.14)' : 'rgba(255,255,255,0.04)',
                  color: isCurrentMarked ? '#FFFFFF' : 'rgba(255,255,255,0.6)',
                  border: `1px solid ${isCurrentMarked ? 'rgba(255,255,255,0.35)' : 'rgba(255,255,255,0.1)'}`,
                }}
              >
                <Flag className="w-3.5 h-3.5" strokeWidth={1.75} />
                {isCurrentMarked ? 'Marked for Review' : 'Mark for Review'}
              </button>
            )}
            <Timer seconds={timeLeft} />
          </div>
        </div>

        {currentQ && (
          <div className="flex-1 overflow-y-auto">
            <AnimatePresence mode="wait">
              <Motion.div
                key={currentQ.id}
                initial={{ opacity: 0, x: 16 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -16 }}
                transition={{ duration: 0.2 }}
                className="space-y-5"
              >
                <div className="vex-card p-6">
                  <p className="text-[17px] text-white leading-relaxed whitespace-pre-line">{currentQ.question}</p>
                </div>
                <div className="space-y-2.5">
                  {Object.entries(currentQ.options).map(([key, value]) => {
                    const isSelected = answers[currentQ.id] === key;
                    return (
                      <button
                        key={key}
                        onClick={() => selectAnswer(currentQ.id, key)}
                        className="w-full text-left p-4 rounded-xl flex items-center gap-3.5 transition-all"
                        style={{
                          background: isSelected ? 'rgba(255,255,255,0.09)' : 'rgba(255,255,255,0.02)',
                          border: `1px solid ${isSelected ? 'rgba(255,255,255,0.32)' : 'rgba(255,255,255,0.08)'}`,
                        }}
                      >
                        <span
                          className="w-8 h-8 rounded-lg flex items-center justify-center text-[13px] font-medium flex-shrink-0 transition-all"
                          style={{
                            background: isSelected ? '#FFFFFF' : 'rgba(255,255,255,0.06)',
                            color: isSelected ? '#000000' : 'rgba(255,255,255,0.6)',
                          }}
                        >
                          {key}
                        </span>
                        <span className="text-[14px] text-white/85">{value}</span>
                        {isSelected && <CheckCircle2 className="w-5 h-5 text-white ml-auto flex-shrink-0" strokeWidth={2} />}
                      </button>
                    );
                  })}
                </div>
              </Motion.div>
            </AnimatePresence>
          </div>
        )}

        {/* Bottom Navigation */}
        <div
          className="flex flex-wrap items-center justify-between gap-2 pt-4 mt-4 flex-shrink-0"
          style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}
        >
          <div className="flex items-center gap-2">
            <button
              onClick={prevQuestion}
              disabled={currentIndex === 0}
              className="vex-btn-secondary px-4 py-2 text-[13px] disabled:opacity-40 disabled:cursor-not-allowed"
            >
              ← Previous
            </button>
            {currentQ && answers[currentQ.id] && (
              <button
                onClick={() => clearAnswer(currentQ.id)}
                className="px-3 py-2 rounded-lg text-[12px] text-white/50 hover:text-white transition-colors"
                style={{ background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.08)' }}
              >
                Clear Choice
              </button>
            )}
          </div>
          {currentIndex === questions.length - 1 ? (
            <button
              onClick={() => setShowConfirmModal(true)}
              disabled={isSubmitting}
              className="vex-btn-primary px-5 py-2 text-[13px] flex items-center gap-2"
            >
              <CheckCircle2 className="w-4 h-4" /> Submit & Finish
            </button>
          ) : (
            <button onClick={nextQuestion} className="vex-btn-primary px-5 py-2 text-[13px] flex items-center gap-2">
              Next <ChevronRight className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>

      {/* Final Submission Confirmation Modal */}
      <AnimatePresence>
        {showConfirmModal && (
          <Motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
            onClick={(e) => e.target === e.currentTarget && !isSubmitting && setShowConfirmModal(false)}
          >
            <Motion.div
              initial={{ scale: 0.96, y: 12 }}
              animate={{ scale: 1, y: 0 }}
              exit={{ scale: 0.96, y: 12 }}
              className="w-full max-w-[460px] rounded-2xl p-6 space-y-5"
              style={{ background: '#111114', border: '1px solid rgba(255,255,255,0.12)' }}
            >
              <div className="flex items-start gap-3">
                <div
                  className="w-9 h-9 rounded-xl flex items-center justify-center flex-shrink-0"
                  style={{ background: 'rgba(255,255,255,0.06)' }}
                >
                  <AlertTriangle className="w-4 h-4 text-white/80" strokeWidth={1.75} />
                </div>
                <div>
                  <h3 className="text-[16px] font-medium text-white">Confirm Final Submission</h3>
                  <p className="text-[12px] text-white/45 mt-1 leading-relaxed">
                    Once submitted, your answers are locked and graded by the server. You cannot edit responses afterward.
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div className="rounded-xl p-3" style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.07)' }}>
                  <p className="text-[18px] font-normal text-white">{answeredCount}/{questions.length}</p>
                  <p className="text-[11px] text-white/40 mt-0.5">Answered</p>
                </div>
                <div className="rounded-xl p-3" style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.07)' }}>
                  <p className="text-[18px] font-normal text-white">{questions.length - answeredCount}</p>
                  <p className="text-[11px] text-white/40 mt-0.5">Unanswered</p>
                </div>
                <div className="rounded-xl p-3" style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.07)' }}>
                  <p className="text-[18px] font-normal text-white">{markedCount}</p>
                  <p className="text-[11px] text-white/40 mt-0.5">Marked for Review</p>
                </div>
                <div className="rounded-xl p-3" style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.07)' }}>
                  <p className="text-[18px] font-normal font-mono text-white">{formatDuration(timeLeft)}</p>
                  <p className="text-[11px] text-white/40 mt-0.5">Time Remaining</p>
                </div>
              </div>

              <div className="flex items-center gap-3 pt-1">
                <button
                  onClick={() => setShowConfirmModal(false)}
                  disabled={isSubmitting}
                  className="vex-btn-secondary flex-1 py-2.5 text-[13px] disabled:opacity-50"
                >
                  Return to Test
                </button>
                <button
                  onClick={() => submitAssessment({ autoSubmitted: false })}
                  disabled={isSubmitting}
                  className="vex-btn-primary flex-1 py-2.5 text-[13px] flex items-center justify-center gap-2 disabled:opacity-60"
                >
                  {isSubmitting ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" /> Grading…
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="w-4 h-4" /> Confirm & Submit
                    </>
                  )}
                </button>
              </div>
            </Motion.div>
          </Motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};

export default AptitudeTest;

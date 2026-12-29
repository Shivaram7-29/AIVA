import React, { useState, useRef, useEffect, useCallback, lazy, Suspense } from 'react';
import { motion as Motion, AnimatePresence } from 'framer-motion';
import {
  Mic, MicOff, Send, Loader2, Sparkles, CheckCircle2, XCircle, Lightbulb,
  RotateCcw, Award, TrendingUp, TrendingDown, Users, BrainCircuit, Code,
  Volume2, VolumeX, PhoneOff, Video, Maximize2, Minimize2, Clock,
  Eye, EyeOff, Hand, SlidersHorizontal,
} from 'lucide-react';
import { PageHeader, ScoreRing } from './ui';
import { extractError } from '../lib/api';
import {
  ZERO_VISEMES,
  attachTtsAudioAnalyser,
  createMicMonitor,
  fetchTtsAudioBlob,
  formatInterviewTimer,
  normalizeTranscriptKey,
  playBackendTTS,
  requestAudioDevices,
  transcribeAudioBlob,
} from '../lib/interviewAudio';

const Avatar3DScene = lazy(() => import('./Avatar3DScene'));

const API_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';
const TOTAL_QUESTIONS = 8;
const PROFILE_STORAGE_KEY = 'placementai_candidate_profile';

const readCandidateProfile = () => {
  try {
    const stored = window.localStorage.getItem(PROFILE_STORAGE_KEY);
    const profile = stored ? JSON.parse(stored) : {};
    return profile && typeof profile === 'object' && !Array.isArray(profile) ? profile : {};
  } catch {
    return {};
  }
};

const FLOW = Object.freeze({
  AVATAR_LOADING: 'AVATAR_LOADING',
  AVATAR_READY: 'AVATAR_READY',
  INTERVIEWER_INTRODUCTION: 'INTERVIEWER_INTRODUCTION',
  QUESTION_SPEAKING: 'QUESTION_SPEAKING',
  WAITING_FOR_ANSWER: 'WAITING_FOR_ANSWER',
  ANSWER_SUBMITTED: 'ANSWER_SUBMITTED',
  EVALUATING: 'EVALUATING',
  FEEDBACK_DISPLAYED: 'FEEDBACK_DISPLAYED',
  BETTER_ANSWER_SPEAKING: 'BETTER_ANSWER_SPEAKING',
  SHORT_PAUSE: 'SHORT_PAUSE',
  NEXT_QUESTION_GENERATION: 'NEXT_QUESTION_GENERATION',
});

const interviewTypes = [
  { id: 'HR', label: 'HR Round', icon: Users, desc: 'Behavioral & soft skills', tag: 'Round 1' },
  { id: 'Technical', label: 'Technical', icon: BrainCircuit, desc: 'Core CS concepts', tag: 'Round 2' },
  { id: 'Coding', label: 'Coding', icon: Code, desc: 'Problem solving & DSA', tag: 'Round 3' },
];

const interviewers = [
  { id: 'male', label: 'Male', name: 'Arjun Mehta', title: 'Senior Interviewer' },
];


const ScoreBar = ({ score, max = 10 }) => (
  <div className="flex items-center gap-3">
    <div className="flex-1 h-1.5 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.06)' }}>
      <Motion.div
        className="h-full rounded-full bg-white"
        initial={{ width: 0 }}
        animate={{ width: `${(Number(score) / max) * 100}%` }}
        transition={{ duration: 0.7, ease: 'easeOut' }}
      />
    </div>
    <span className="text-[12px] font-medium text-white/70">{score}/{max}</span>
  </div>
);

const useVoiceOutput = () => {
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [voiceEnabled, setVoiceEnabled] = useState(true);
  const [volume, setVolume] = useState(1);
  const [speakerId, setSpeakerId] = useState('');
  const speechIdRef = useRef(0);
  const abortRef = useRef(null);
  const audioRef = useRef(null);
  const analyserRef = useRef(null);
  const voiceEnabledRef = useRef(true);
  const volumeRef = useRef(1);
  const speakerIdRef = useRef('');

  const stop = useCallback(() => {
    speechIdRef.current += 1;
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    if (audioRef.current) {
      try {
        audioRef.current.pause();
        audioRef.current.src = '';
      } catch {
        // Ignore cleanup errors.
      }
      audioRef.current = null;
    }
    analyserRef.current = null;
    if (typeof window !== 'undefined') window.speechSynthesis?.cancel();
    setIsSpeaking(false);
  }, []);

  const speakWithBrowserFallback = useCallback((text, speechId, onComplete, onError) => {
    if (
      !voiceEnabledRef.current ||
      typeof window === 'undefined' ||
      !window.speechSynthesis ||
      typeof SpeechSynthesisUtterance === 'undefined'
    ) {
      if (speechIdRef.current === speechId) {
        setIsSpeaking(false);
        if (voiceEnabledRef.current) {
          onError?.('Browser speech synthesis is unavailable.');
        }
        onComplete?.();
      }
      return;
    }

    const startUtterance = () => {
      if (speechIdRef.current !== speechId) return;
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.rate = 0.88;
      utterance.volume = voiceEnabledRef.current ? volumeRef.current : 0;
      const voices = window.speechSynthesis.getVoices();
      const preferred = voices.find((v) => v.lang.startsWith('en')) || voices[0];
      if (preferred) utterance.voice = preferred;
      utterance.onstart = () => {
        if (speechIdRef.current === speechId) setIsSpeaking(true);
      };
      utterance.onend = () => {
        if (speechIdRef.current !== speechId) return;
        setIsSpeaking(false);
        onComplete?.();
      };
      utterance.onerror = (ev) => {
        if (speechIdRef.current !== speechId) return;
        setIsSpeaking(false);
        if (ev?.error !== 'canceled' && ev?.error !== 'interrupted') {
          onError?.(`Speaker playback failed (${ev?.error || 'speech synthesis error'}).`);
        }
        onComplete?.();
      };
      window.speechSynthesis.speak(utterance);
    };

    // In Chrome, calling cancel() synchronously right before speak() can drop the utterance.
    if (window.speechSynthesis.speaking || window.speechSynthesis.pending) {
      window.speechSynthesis.cancel();
      window.setTimeout(startUtterance, 60);
    } else {
      startUtterance();
    }
  }, []);

  const speak = useCallback(async (text, onComplete, onError, preFetchedBlob = null) => {
    stop();
    const speechId = speechIdRef.current;
    const cleanText = String(text || '').trim();
    if (!cleanText || !voiceEnabledRef.current) {
      onComplete?.();
      return;
    }

    // Create Audio synchronously within the user-gesture call stack to preserve Chrome autoplay permission
    const preCreatedAudio = typeof Audio !== 'undefined' ? new Audio() : null;
    if (preCreatedAudio) {
      preCreatedAudio.muted = !voiceEnabledRef.current;
      preCreatedAudio.volume = voiceEnabledRef.current ? volumeRef.current : 0;
      audioRef.current = preCreatedAudio;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setIsSpeaking(true);

    try {
      const played = await playBackendTTS({
        apiUrl: API_URL,
        text: cleanText,
        volume: volumeRef.current,
        muted: !voiceEnabledRef.current,
        speakerId: speakerIdRef.current,
        signal: controller.signal,
        audioElement: preCreatedAudio,
        preFetchedBlob,
        onAudioElement: (el) => {
          el.muted = !voiceEnabledRef.current;
          el.volume = voiceEnabledRef.current ? volumeRef.current : 0;
          audioRef.current = el;
          analyserRef.current = attachTtsAudioAnalyser(el);
        },
      });
      if (speechIdRef.current !== speechId) return;
      audioRef.current = null;
      abortRef.current = null;
      setIsSpeaking(false);
      if (played) onComplete?.();
    } catch {
      if (controller.signal.aborted || speechIdRef.current !== speechId) return;
      audioRef.current = null;
      abortRef.current = null;
      speakWithBrowserFallback(cleanText, speechId, onComplete, onError);
    }
  }, [speakWithBrowserFallback, stop]);

  const toggleVoice = useCallback(() => {
    setVoiceEnabled((prev) => {
      const next = !prev;
      voiceEnabledRef.current = next;
      if (audioRef.current) {
        audioRef.current.muted = !next;
        audioRef.current.volume = next ? volumeRef.current : 0;
      }
      if (!next && typeof window !== 'undefined') {
        window.speechSynthesis?.cancel();
      }
      return next;
    });
  }, []);

  const updateVolume = useCallback((nextVol) => {
    const clamped = Math.max(0, Math.min(1, Number(nextVol)));
    volumeRef.current = clamped;
    setVolume(clamped);
    if (audioRef.current) {
      audioRef.current.volume = voiceEnabledRef.current ? clamped : 0;
    }
  }, []);

  const updateSpeakerId = useCallback((nextId) => {
    speakerIdRef.current = nextId;
    setSpeakerId(nextId);
  }, []);

  const getAudioVisemes = useCallback(() => {
    if (!voiceEnabledRef.current) return ZERO_VISEMES;
    if (analyserRef.current) {
      return analyserRef.current.sample();
    }
    return ZERO_VISEMES;
  }, []);

  useEffect(() => () => stop(), [stop]);

  return {
    speak,
    stop,
    isSpeaking,
    voiceEnabled,
    toggleVoice,
    volume,
    updateVolume,
    speakerId,
    setSpeakerId: updateSpeakerId,
    getAudioVisemes,
  };
};

const FeedbackCard = ({ feedback }) => {
  if (!feedback) return null;
  return (
    <div className="liquid-glass rounded-xl p-4 space-y-3 overflow-y-auto dark-scroll">
      <p className="text-[11px] font-medium text-white/60 flex items-center gap-1">
        <Sparkles className="w-3 h-3" strokeWidth={2} /> AI evaluation
      </p>
      <div className="flex items-center justify-between">
        <span className="text-[11px] px-2.5 py-1 rounded-lg font-medium text-white/80" style={{ background: 'rgba(255,255,255,0.1)' }}>
          {feedback.verdict}
        </span>
        <span className="text-[13px] font-medium text-white">{feedback.score}/10</span>
      </div>
      <ScoreBar score={feedback.score} />
      <div className="flex items-center gap-2 text-[11px] text-white/60">
        {feedback.acceptable
          ? <CheckCircle2 className="w-3.5 h-3.5 text-white/80" />
          : <XCircle className="w-3.5 h-3.5 text-white/60" />}
        {feedback.acceptable ? 'Answer is acceptable' : 'Answer needs more development'}
      </div>
      {feedback.strengths?.length > 0 && (
        <div>
          <p className="text-[11px] font-medium text-white/60 flex items-center gap-1 mb-1">
            <TrendingUp className="w-3 h-3" strokeWidth={2} /> Good
          </p>
          {feedback.strengths.map((strength, index) => (
            <p key={index} className="text-[11px] text-white/60 flex gap-1.5 mb-0.5">
              <CheckCircle2 className="w-3 h-3 text-white/70 mt-0.5 flex-shrink-0" strokeWidth={2} />{strength}
            </p>
          ))}
        </div>
      )}
      {feedback.weaknesses?.length > 0 && (
        <div>
          <p className="text-[11px] font-medium text-white/60 flex items-center gap-1 mb-1">
            <TrendingDown className="w-3 h-3" strokeWidth={2} /> Improve
          </p>
          {feedback.weaknesses.map((weakness, index) => (
            <p key={index} className="text-[11px] text-white/60 flex gap-1.5 mb-0.5">
              <XCircle className="w-3 h-3 text-white/50 mt-0.5 flex-shrink-0" strokeWidth={2} />{weakness}
            </p>
          ))}
        </div>
      )}
      {feedback.better_answer && (
        <div className="rounded-lg p-3" style={{ background: 'rgba(255,255,255,0.06)' }}>
          <p className="text-[11px] font-medium text-white/70 flex items-center gap-1 mb-1">
            <Lightbulb className="w-3 h-3" strokeWidth={2} /> Better way to answer
          </p>
          <p className="text-[11px] text-white/70 leading-relaxed">{feedback.better_answer}</p>
        </div>
      )}
      {feedback.actionable_feedback && (
        <p className="text-[11px] text-white/50 leading-relaxed">
          <span className="text-white/70 font-medium">Next time: </span>{feedback.actionable_feedback}
        </p>
      )}
    </div>
  );
};

const AIInterview = () => {
  const [stage, setStage] = useState('setup');
  const [flowState, setFlowState] = useState(FLOW.AVATAR_LOADING);
  const [role, setRole] = useState('Software Engineer');
  const [type, setType] = useState('Technical');
  const [interviewer] = useState('male');
  const [currentQuestion, setCurrentQuestion] = useState(null);
  const [questionCount, setQuestionCount] = useState(0);
  const [scores, setScores] = useState([]);
  const [feedbacks, setFeedbacks] = useState([]);
  const [feedback, setFeedback] = useState(null);
  const [userInput, setUserInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [isListening, setIsListening] = useState(false);
  const [isMuted, setIsMuted] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [showTranscript, setShowTranscript] = useState(true);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [errorState, setErrorState] = useState(null);
  const [completed, setCompleted] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [resumeProfile] = useState(readCandidateProfile);

  // Pre-interview Audio Setup state
  const [microphones, setMicrophones] = useState([]);
  const [speakers, setSpeakers] = useState([]);
  const [selectedMicId, setSelectedMicId] = useState('');
  const [sinkIdSupported, setSinkIdSupported] = useState(false);
  const [audioReady, setAudioReady] = useState(false);
  const [audioChecking, setAudioChecking] = useState(false);
  const [audioError, setAudioError] = useState('');
  const [micTestActive, setMicTestActive] = useState(false);
  const [speakerTesting, setSpeakerTesting] = useState(false);

  const fsContainerRef = useRef(null);
  const advancingRef = useRef(false);
  const pauseTimerRef = useRef(null);
  const pendingFeedbackSpeechRef = useRef(null);
  const activeAdvancePendingRef = useRef(null);
  const micMonitorRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const recordedChunksRef = useRef([]);
  const testMonitorRef = useRef(null);
  const lastSubmittedKeyRef = useRef('');
  const submitInFlightRef = useRef(false);
  const captureStartingRef = useRef(false);
  const flowStateRef = useRef(flowState);
  const stageRef = useRef(stage);
  const isMutedRef = useRef(isMuted);

  useEffect(() => {
    flowStateRef.current = flowState;
  }, [flowState]);

  useEffect(() => {
    stageRef.current = stage;
  }, [stage]);

  useEffect(() => {
    isMutedRef.current = isMuted;
  }, [isMuted]);

  const {
    speak,
    stop,
    isSpeaking,
    voiceEnabled,
    toggleVoice,
    volume,
    updateVolume,
    speakerId,
    setSpeakerId,
    getAudioVisemes,
  } = useVoiceOutput();

  const stopRecordingAndCleanup = useCallback((discard = false) => {
    if (mediaRecorderRef.current) {
      const rec = mediaRecorderRef.current;
      mediaRecorderRef.current = null;
      if (discard) rec.onstop = null;
      try {
        if (rec.state !== 'inactive') rec.stop();
      } catch {
        // Ignore recorder stop errors.
      }
    }
    if (micMonitorRef.current) {
      micMonitorRef.current.stop();
      micMonitorRef.current = null;
    }
    setIsListening(false);
    setMicLevel(0);
  }, []);

  const stopMicTest = useCallback(() => {
    if (testMonitorRef.current) {
      testMonitorRef.current.stop();
      testMonitorRef.current = null;
    }
    setMicTestActive(false);
    setMicLevel(0);
  }, []);

  useEffect(() => () => {
    if (pauseTimerRef.current) window.clearTimeout(pauseTimerRef.current);
    stopRecordingAndCleanup(true);
    stopMicTest();
  }, [stopMicTest, stopRecordingAndCleanup]);

  // Interview timer
  useEffect(() => {
    if (stage !== 'interview') return undefined;
    const id = window.setInterval(() => setElapsedSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [stage]);

  const runAudioDeviceCheck = useCallback(async () => {
    setAudioChecking(true);
    setAudioError('');
    const result = await requestAudioDevices();
    setMicrophones(result.microphones);
    setSpeakers(result.speakers);
    setSinkIdSupported(result.sinkIdSupported);
    if (result.microphones.length > 0 && !selectedMicId) {
      setSelectedMicId(result.microphones[0].deviceId);
    }
    if (result.speakers.length > 0 && !speakerId) {
      setSpeakerId(result.speakers[0].deviceId);
    }
    setAudioReady(result.ok);
    setAudioError(result.error);
    setAudioChecking(false);
    return result.ok;
  }, [selectedMicId, setSpeakerId, speakerId]);

  useEffect(() => {
    if (stage === 'setup') {
      runAudioDeviceCheck();
    }
  }, [stage]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggleMicTest = async () => {
    if (micTestActive) {
      stopMicTest();
      return;
    }
    setAudioError('');
    try {
      const monitor = await createMicMonitor({
        deviceId: selectedMicId,
        onLevel: (lvl) => setMicLevel(lvl),
      });
      testMonitorRef.current = monitor;
      setMicTestActive(true);
      setAudioReady(true);
    } catch (err) {
      setAudioReady(false);
      setAudioError(err?.message || 'Could not start microphone test.');
    }
  };

  const runSpeakerTest = () => {
    if (speakerTesting) {
      stop();
      setSpeakerTesting(false);
      return;
    }
    if (!voiceEnabled) {
      setAudioError('Speaker output is currently muted. Unmute speaker output to test.');
      return;
    }
    setAudioError('');
    setSpeakerTesting(true);
    speak(
      'Audio check complete. Your speakers are working.',
      () => setSpeakerTesting(false),
      (errMsg) => {
        setSpeakerTesting(false);
        setAudioError(errMsg || 'Could not play speaker test audio. Check your browser audio permissions.');
      }
    );
  };

  const showError = useCallback((message, title) => {
    setErrorState({ message, title });
    setIsLoading(false);
  }, []);

  const apiError = useCallback((err, fallback) => (
    err.message === 'Failed to fetch' ? fallback : err.message
  ), []);

  const finishInterview = useCallback(() => {
    if (pauseTimerRef.current) window.clearTimeout(pauseTimerRef.current);
    pauseTimerRef.current = null;
    advancingRef.current = false;
    stopRecordingAndCleanup(true);
    stop();
    setCompleted(true);
    setStage('finished');
  }, [stop, stopRecordingAndCleanup]);

  const submitAnswer = useCallback(async (overrideText) => {
    const answer = String(overrideText ?? userInput).trim();
    if (!answer || submitInFlightRef.current || !currentQuestion) return;
    if (flowStateRef.current !== FLOW.WAITING_FOR_ANSWER && overrideText === undefined) return;

    const qNum = Number(currentQuestion.question_number) || questionCount;
    const dedupeKey = normalizeTranscriptKey(qNum, answer);
    if (lastSubmittedKeyRef.current === dedupeKey) return;

    submitInFlightRef.current = true;
    lastSubmittedKeyRef.current = dedupeKey;
    stopRecordingAndCleanup(true);
    stop();
    setErrorState(null);
    advancingRef.current = false;
    setFlowState(FLOW.EVALUATING);
    setIsLoading(true);

    try {
      const history = feedbacks.map((item) => ({
        question: item.question,
        answer: item.answer,
        score: item.score,
      }));
      const payload = {
        role,
        interview_type: type,
        question: currentQuestion.question,
        answer,
        question_number: qNum,
        current_difficulty: currentQuestion.difficulty || 'Easy',
        include_next: qNum < TOTAL_QUESTIONS,
        total_questions: TOTAL_QUESTIONS,
        history,
        candidate_profile: resumeProfile,
      };
      const response = await fetch(`${API_URL}/interview/answer`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(extractError(data));
      if (!data.feedback) throw new Error('The AI did not return an evaluation. Please try again.');

      const nextFeedback = data.feedback;
      const completedRecord = { ...nextFeedback, question: currentQuestion.question, answer };
      setFeedback(nextFeedback);
      setScores((previous) => [...previous, Number(nextFeedback.score) || 0]);
      setFeedbacks((previous) => [...previous, completedRecord]);
      setFlowState(FLOW.FEEDBACK_DISPLAYED);

      const nextQuestionData = data.next_question || null;
      const nextQuestionAudioPromise =
        nextQuestionData?.question && voiceEnabled
          ? fetchTtsAudioBlob({ apiUrl: API_URL, text: nextQuestionData.question }).catch(() => null)
          : null;

      const recordForHistory = {
        ...completedRecord,
        questionNumber: qNum,
      };
      // Speak personalized human coaching (strength, gap, how to improve, better example)
      pendingFeedbackSpeechRef.current = {
        text:
          nextFeedback.spoken_coaching ||
          nextFeedback.spoken_acknowledgement ||
          'Got it, thank you for explaining that.',
        record: recordForHistory,
        feedback: nextFeedback,
        history: [...feedbacks, recordForHistory],
        currentDifficulty: currentQuestion.difficulty || 'Easy',
        prefetchedNextQuestion: nextQuestionData,
        nextQuestionAudioPromise,
      };
    } catch (err) {
      lastSubmittedKeyRef.current = '';
      setFlowState(FLOW.WAITING_FOR_ANSWER);
      showError(apiError(err, 'The evaluation could not be completed. Your answer is still here—please retry.'), 'Could not evaluate answer');
    } finally {
      submitInFlightRef.current = false;
      setIsLoading(false);
    }
  }, [apiError, currentQuestion, feedbacks, questionCount, resumeProfile, role, showError, stop, stopRecordingAndCleanup, type, userInput]);

  const finishRecordingAndTranscribe = useCallback(() => {
    const rec = mediaRecorderRef.current;
    if (!rec || rec.state === 'inactive') return;
    setIsListening(false);
    setMicLevel(0);
    rec.stop();
  }, []);

  const startVoiceCapture = useCallback(async () => {
    if (
      isMutedRef.current ||
      submitInFlightRef.current ||
      mediaRecorderRef.current ||
      captureStartingRef.current ||
      stageRef.current !== 'interview' ||
      flowStateRef.current !== FLOW.WAITING_FOR_ANSWER
    ) {
      return;
    }
    captureStartingRef.current = true;
    try {
      recordedChunksRef.current = [];
      const monitor = await createMicMonitor({
        deviceId: selectedMicId,
        onLevel: (lvl) => setMicLevel(lvl),
        onSilenceEnd: () => {
          if (flowStateRef.current === FLOW.WAITING_FOR_ANSWER && !submitInFlightRef.current) {
            finishRecordingAndTranscribe();
          }
        },
      });
      if (
        isMutedRef.current ||
        stageRef.current !== 'interview' ||
        flowStateRef.current !== FLOW.WAITING_FOR_ANSWER
      ) {
        monitor.stop();
        return;
      }
      micMonitorRef.current = monitor;

      const mimeType = typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : undefined;
      const recorder = mimeType
        ? new MediaRecorder(monitor.stream, { mimeType })
        : new MediaRecorder(monitor.stream);

      recorder.ondataavailable = (event) => {
        if (event.data && event.data.size > 0) {
          recordedChunksRef.current.push(event.data);
        }
      };

      recorder.onstop = async () => {
        const chunks = recordedChunksRef.current;
        recordedChunksRef.current = [];
        if (micMonitorRef.current) {
          micMonitorRef.current.stop();
          micMonitorRef.current = null;
        }
        mediaRecorderRef.current = null;
        setIsListening(false);
        setMicLevel(0);

        if (!chunks.length) return;
        const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
        if (blob.size < 200) {
          showError('No speech was captured. Click the mic or type your answer.', 'No speech detected');
          return;
        }

        setIsTranscribing(true);
        try {
          const text = await transcribeAudioBlob(API_URL, blob);
          if (text) {
            setUserInput(text);
            if (flowStateRef.current === FLOW.WAITING_FOR_ANSWER) {
              await submitAnswer(text);
            }
          } else {
            showError('Could not hear speech clearly. Please speak again or type your answer.', 'No speech detected');
          }
        } catch (err) {
          showError(apiError(err, 'Speech transcription failed. You can type your answer or retry.'), 'Transcription error');
        } finally {
          setIsTranscribing(false);
        }
      };

      mediaRecorderRef.current = recorder;
      recorder.start(250);
      setIsListening(true);
    } catch (err) {
      stopRecordingAndCleanup(true);
      showError(err?.message || 'Microphone capture failed. You can type your answer instead.', 'Microphone error');
    } finally {
      captureStartingRef.current = false;
    }
  }, [apiError, finishRecordingAndTranscribe, selectedMicId, showError, stopRecordingAndCleanup, submitAnswer]);

  // Automatically start listening when it becomes the candidate's turn (and mic is unmuted)
  useEffect(() => {
    if (
      stage === 'interview' &&
      flowState === FLOW.WAITING_FOR_ANSWER &&
      !isMuted &&
      !isLoading &&
      !isTranscribing &&
      !isSpeaking
    ) {
      startVoiceCapture();
    }
  }, [flowState, isLoading, isMuted, isSpeaking, isTranscribing, stage, startVoiceCapture]);

  const generateNextQuestion = useCallback(async ({ question, answer, evaluation, history, questionNumber, currentDifficulty }) => {
    setFlowState(FLOW.NEXT_QUESTION_GENERATION);
    setIsLoading(true);
    setErrorState(null);
    try {
      const response = await fetch(`${API_URL}/interview/next`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          role,
          interview_type: type,
          question_number: questionNumber,
          current_question: question,
          current_answer: answer,
          current_feedback: evaluation,
          current_difficulty: currentDifficulty || 'Easy',
          history: history.map((item) => ({
            question: item.question,
            answer: item.answer,
            score: item.score,
          })),
          candidate_profile: resumeProfile,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(extractError(data));
      if (!data.question) throw new Error('The AI did not return the next question. Please try again.');
      setCurrentQuestion(data);
      setQuestionCount(Number(data.question_number) || questionNumber + 1);
      setUserInput('');
      setFeedback(null);
      advancingRef.current = false;
      setFlowState(FLOW.QUESTION_SPEAKING);
      speak(data.question, () => setFlowState(FLOW.WAITING_FOR_ANSWER));
    } catch (err) {
      advancingRef.current = false;
      setFlowState(FLOW.FEEDBACK_DISPLAYED);
      showError(apiError(err, 'The next question could not be loaded. Your evaluation is preserved.'), 'Could not load next question');
    } finally {
      setIsLoading(false);
    }
  }, [apiError, resumeProfile, role, showError, speak, type]);

  const advanceToNextOrFinish = useCallback((pending, { skipPause = false } = {}) => {
    if (advancingRef.current) return;
    advancingRef.current = true;

    const qNum = Number(pending.record?.questionNumber) || questionCount;
    if (qNum >= TOTAL_QUESTIONS) {
      finishInterview();
      return;
    }

    const proceedToNext = async () => {
      if (stageRef.current !== 'interview') {
        advancingRef.current = false;
        return;
      }
      if (pending.prefetchedNextQuestion?.question) {
        const nextQ = pending.prefetchedNextQuestion;
        const preFetchedBlob = pending.nextQuestionAudioPromise
          ? await pending.nextQuestionAudioPromise
          : null;
        if (stageRef.current !== 'interview') {
          advancingRef.current = false;
          return;
        }
        setCurrentQuestion(nextQ);
        setQuestionCount(Number(nextQ.question_number) || qNum + 1);
        setUserInput('');
        setFeedback(null);
        advancingRef.current = false;
        setFlowState(FLOW.QUESTION_SPEAKING);
        speak(nextQ.question, () => setFlowState(FLOW.WAITING_FOR_ANSWER), undefined, preFetchedBlob);
        return;
      }

      generateNextQuestion({
        question: pending.record.question,
        answer: pending.record.answer,
        evaluation: pending.feedback,
        history: pending.history,
        questionNumber: qNum,
        currentDifficulty: pending.currentDifficulty,
      });
    };

    if (pauseTimerRef.current) {
      window.clearTimeout(pauseTimerRef.current);
      pauseTimerRef.current = null;
    }

    if (skipPause) {
      proceedToNext();
      return;
    }

    // Wait 4 seconds after coaching finishes before moving to the next question
    setFlowState(FLOW.SHORT_PAUSE);
    pauseTimerRef.current = window.setTimeout(() => {
      pauseTimerRef.current = null;
      proceedToNext();
    }, 4000);
  }, [finishInterview, generateNextQuestion, questionCount, speak]);

  useEffect(() => {
    if (flowState !== FLOW.FEEDBACK_DISPLAYED || !pendingFeedbackSpeechRef.current) return;
    const pending = pendingFeedbackSpeechRef.current;
    pendingFeedbackSpeechRef.current = null;
    activeAdvancePendingRef.current = pending;
    setFlowState(FLOW.BETTER_ANSWER_SPEAKING);

    speak(pending.text, () => {
      activeAdvancePendingRef.current = null;
      advanceToNextOrFinish(pending);
    });
  }, [flowState, speak, advanceToNextOrFinish]);

  const pendingIntroRef = useRef('');
  const introStartedRef = useRef(false);
  const introTimerRef = useRef(null);
  const avatarLoadFallbackRef = useRef(null);

  const clearIntroTimers = useCallback(() => {
    if (introTimerRef.current) {
      window.clearTimeout(introTimerRef.current);
      introTimerRef.current = null;
    }
    if (avatarLoadFallbackRef.current) {
      window.clearTimeout(avatarLoadFallbackRef.current);
      avatarLoadFallbackRef.current = null;
    }
  }, []);

  const beginIntroduction = useCallback(() => {
    if (introStartedRef.current || stageRef.current !== 'interview') return;
    introStartedRef.current = true;
    clearIntroTimers();
    const introText = pendingIntroRef.current;
    if (!introText) {
      setFlowState(FLOW.WAITING_FOR_ANSWER);
      return;
    }
    setFlowState(FLOW.INTERVIEWER_INTRODUCTION);
    speak(introText, () => {
      setFlowState(FLOW.WAITING_FOR_ANSWER);
    });
  }, [clearIntroTimers, speak]);

  const handleAvatarReady = useCallback(() => {
    if (stageRef.current !== 'interview' || introStartedRef.current) return;
    if (flowStateRef.current !== FLOW.AVATAR_LOADING) return;
    clearIntroTimers();
    setFlowState(FLOW.AVATAR_READY);
    // Give the candidate ~1.25s to see Arjun seated at the desk before speaking
    introTimerRef.current = window.setTimeout(() => {
      beginIntroduction();
    }, 1250);
  }, [beginIntroduction, clearIntroTimers]);

  const startInterview = async () => {
    if (!audioReady) {
      const ok = await runAudioDeviceCheck();
      if (!ok) return;
    }
    stopMicTest();
    clearIntroTimers();
    introStartedRef.current = false;
    setIsLoading(true);
    setErrorState(null);
    lastSubmittedKeyRef.current = '';
    try {
      const response = await fetch(`${API_URL}/interview/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ role, interview_type: type, candidate_profile: resumeProfile }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(extractError(data));
      if (!data.question) throw new Error('The AI did not return a question. Please try again.');
      setCurrentQuestion(data);
      setQuestionCount(Number(data.question_number) || 1);
      setScores([]);
      setFeedbacks([]);
      setFeedback(null);
      setUserInput('');
      setElapsedSeconds(0);
      setCompleted(false);
      advancingRef.current = false;
      const spokenStart = data.spoken_intro ? `${data.spoken_intro} ${data.question}` : data.question;
      pendingIntroRef.current = spokenStart;
      setFlowState(FLOW.AVATAR_LOADING);
      setStage('interview');
      // Safety fallback in case WebGL/Suspense takes unusually long
      avatarLoadFallbackRef.current = window.setTimeout(() => {
        if (flowStateRef.current === FLOW.AVATAR_LOADING && !introStartedRef.current) {
          handleAvatarReady();
        }
      }, 4500);
    } catch (err) {
      showError(apiError(err, 'Cannot connect to the interview backend. Make sure FastAPI is running.'), 'Could not start interview');
    } finally {
      setIsLoading(false);
    }
  };

  const handleInterruptAI = () => {
    if (!isSpeaking) return;
    stop();
    if (flowState === FLOW.QUESTION_SPEAKING || flowState === FLOW.INTERVIEWER_INTRODUCTION) {
      setFlowState(FLOW.WAITING_FOR_ANSWER);
    } else if (flowState === FLOW.BETTER_ANSWER_SPEAKING && activeAdvancePendingRef.current) {
      const pending = activeAdvancePendingRef.current;
      activeAdvancePendingRef.current = null;
      advanceToNextOrFinish(pending, { skipPause: true });
    }
  };

  const toggleMic = () => {
    if (isSpeaking) {
      handleInterruptAI();
      setIsMuted(false);
      return;
    }
    if (isMuted) {
      setIsMuted(false);
      if (flowState === FLOW.WAITING_FOR_ANSWER && !isLoading && !isTranscribing) {
        startVoiceCapture();
      }
    } else {
      setIsMuted(true);
      stopRecordingAndCleanup(true);
    }
  };

  const endInterview = () => {
    clearIntroTimers();
    introStartedRef.current = false;
    pendingIntroRef.current = '';
    stop();
    stopRecordingAndCleanup(true);
    if (pauseTimerRef.current) window.clearTimeout(pauseTimerRef.current);
    pauseTimerRef.current = null;
    activeAdvancePendingRef.current = null;
    advancingRef.current = false;
    setCompleted(false);
    setStage('finished');
  };

  const resetInterview = () => {
    stop();
    stopRecordingAndCleanup(true);
    if (pauseTimerRef.current) window.clearTimeout(pauseTimerRef.current);
    pauseTimerRef.current = null;
    activeAdvancePendingRef.current = null;
    advancingRef.current = false;
    lastSubmittedKeyRef.current = '';
    setStage('setup');
    setFlowState(FLOW.AVATAR_LOADING);
    setCurrentQuestion(null);
    setQuestionCount(0);
    setScores([]);
    setFeedbacks([]);
    setFeedback(null);
    setUserInput('');
    setElapsedSeconds(0);
    setCompleted(false);
    setErrorState(null);
  };

  const enterFullscreen = () => {
    const element = fsContainerRef.current;
    if (element?.requestFullscreen) element.requestFullscreen();
  };

  const exitFullscreen = () => {
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen();
  };

  useEffect(() => {
    const handler = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener('fullscreenchange', handler);
    return () => document.removeEventListener('fullscreenchange', handler);
  }, []);

  const toggleFullscreen = () => {
    if (isFullscreen) exitFullscreen();
    else enterFullscreen();
  };

  const avgScore = scores.length
    ? (scores.reduce((total, score) => total + score, 0) / scores.length).toFixed(1)
    : '0.0';
  const selectedInterviewer = interviewers.find((item) => item.id === interviewer) || interviewers[0];
  const hasResumeProfile = Object.entries(resumeProfile).some(([key, value]) => (
    key !== 'name' && ((Array.isArray(value) && value.length > 0) || (typeof value === 'string' && value.trim() && value !== 'Not specified'))
  ));

  if (stage === 'setup') {
    return (
      <div className="max-w-[860px] mx-auto space-y-6">
        {errorState && (
          <div className="rounded-xl p-4 flex items-start gap-3" style={{ background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.1)' }}>
            <XCircle className="w-4 h-4 text-white/70 mt-0.5" />
            <div className="flex-1">
              <p className="text-[13px] font-medium text-white">{errorState.title}</p>
              <p className="text-[12px] text-white/50 mt-0.5">{errorState.message}</p>
            </div>
            <button onClick={() => setErrorState(null)} className="text-white/40 hover:text-white"><XCircle className="w-4 h-4" /></button>
          </div>
        )}

        <PageHeader kicker="AI Interview" title="Practice like the real thing." subtitle="A live-style interview where the interviewer controls the conversation." />

        <div className="liquid-glass rounded-2xl overflow-hidden">
          <div className="flex flex-col md:flex-row items-center gap-6 p-7 md:p-8">
            <div className="w-36 h-36 md:w-40 md:h-40 rounded-2xl overflow-hidden flex-shrink-0" style={{ border: '1px solid rgba(255,255,255,0.1)' }}>
              <img src={interviewer === 'female' ? '/interviewer-listening.png' : '/ai-interviewer.png'} alt={`${selectedInterviewer.name} interviewer`} className="w-full h-full object-cover" />
            </div>
            <div className="flex-1 text-center md:text-left">
              <div className="flex gap-2 justify-center md:justify-start flex-wrap">
                <span className="text-[11px] px-3 py-1 rounded-lg text-white/80" style={{ background: 'rgba(255,255,255,0.08)' }}>Voice Input</span>
                <span className="text-[11px] px-3 py-1 rounded-lg text-white/80" style={{ background: 'rgba(255,255,255,0.08)' }}>AI Speaks</span>
                <span className="text-[11px] px-3 py-1 rounded-lg text-white/80" style={{ background: 'rgba(255,255,255,0.08)' }}>Answer Feedback</span>
                <span className="text-[11px] px-3 py-1 rounded-lg text-white/80" style={{ background: hasResumeProfile ? 'rgba(255,255,255,0.12)' : 'rgba(255,255,255,0.04)' }}>{hasResumeProfile ? 'Resume Context Ready' : 'Role-Based Interview'}</span>
              </div>
              <h3 className="text-[20px] font-normal tracking-tight text-white mt-4">{selectedInterviewer.name} — {selectedInterviewer.title}</h3>
              <p className="text-[14px] text-white/50 mt-2 leading-relaxed">The interviewer asks one question, waits for your answer, gives practical feedback, and continues naturally.</p>
            </div>
          </div>
        </div>

        <div>
          <label className="block text-[12px] font-medium text-white/40 mb-1.5">Target Role</label>
          <input type="text" value={role} onChange={(event) => setRole(event.target.value)} placeholder="e.g. Software Engineer..." className="vex-input" />
          <div className="flex flex-wrap gap-1.5 mt-2.5">
            {['Software Engineer', 'Data Scientist', 'ML Engineer', 'Full Stack Developer', 'Backend Developer'].map((suggestion) => (
              <button key={suggestion} onClick={() => setRole(suggestion)} className="text-[12px] px-3 py-1.5 rounded-lg transition-all" style={{ background: role === suggestion ? 'rgba(255,255,255,0.1)' : 'transparent', color: role === suggestion ? '#FFFFFF' : 'rgba(255,255,255,0.5)', border: `1px solid ${role === suggestion ? 'rgba(255,255,255,0.2)' : 'rgba(255,255,255,0.08)'}` }}>
                {suggestion}
              </button>
            ))}
          </div>
        </div>

        <div>
          <label className="block text-[12px] font-medium text-white/40 mb-3">Interview Round</label>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {interviewTypes.map((item) => (
              <button key={item.id} onClick={() => setType(item.id)} className="relative p-5 rounded-xl text-left transition-all" style={{ border: `1px solid ${type === item.id ? 'rgba(255,255,255,0.3)' : 'rgba(255,255,255,0.08)'}`, background: type === item.id ? 'rgba(255,255,255,0.06)' : 'rgba(255,255,255,0.02)' }}>
                <span className="text-[10px] px-2 py-0.5 rounded-full text-white/50 font-medium" style={{ background: 'rgba(255,255,255,0.06)' }}>{item.tag}</span>
                <div className="w-10 h-10 rounded-xl flex items-center justify-center mt-3 mb-2" style={{ background: 'rgba(255,255,255,0.08)' }}><item.icon className="w-5 h-5 text-white/80" strokeWidth={1.5} /></div>
                <p className="text-[14px] font-medium text-white tracking-tight">{item.label}</p>
                <p className="text-[12px] text-white/40 mt-0.5">{item.desc}</p>
                {type === item.id && <CheckCircle2 className="absolute top-3 right-3 w-5 h-5 text-white" strokeWidth={2} />}
              </button>
            ))}
          </div>
        </div>



        {/* Pre-Interview Audio Setup */}
        <div className="vex-card p-5 space-y-4">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="w-4 h-4 text-white/60" strokeWidth={1.6} />
              <h4 className="text-[13px] font-medium text-white uppercase tracking-wider">Audio Setup</h4>
            </div>
            <span
              className={`text-[11px] px-2.5 py-0.5 rounded-full font-medium ${
                audioReady
                  ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                  : 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
              }`}
            >
              {audioChecking ? 'Checking audio…' : audioReady ? 'Audio Ready' : 'Mic Permission Required'}
            </span>
          </div>

          {audioError && (
            <div className="rounded-lg px-3.5 py-2.5 text-[12px] text-amber-300 bg-amber-500/10 border border-amber-500/25 flex items-center justify-between gap-3">
              <span>{audioError}</span>
              <button type="button" onClick={runAudioDeviceCheck} className="vex-btn-secondary px-3 py-1 text-[11px] flex-shrink-0">
                Retry Permission
              </button>
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-2">
              <label className="block text-[11px] text-white/50">Microphone</label>
              <select
                value={selectedMicId}
                onChange={(e) => setSelectedMicId(e.target.value)}
                disabled={!microphones.length}
                className="vex-input w-full text-[12px]"
              >
                {microphones.length === 0 ? (
                  <option value="">No microphone detected</option>
                ) : (
                  microphones.map((m) => (
                    <option key={m.deviceId} value={m.deviceId} style={{ background: '#111114' }}>
                      {m.label}
                    </option>
                  ))
                )}
              </select>
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={toggleMicTest}
                  disabled={!microphones.length}
                  className="vex-btn-secondary px-3 py-1.5 text-[11.5px] flex items-center gap-1.5 disabled:opacity-40"
                >
                  <Mic className="w-3.5 h-3.5" />
                  {micTestActive ? 'Stop Mic Test' : 'Test Microphone'}
                </button>
                <div className="flex-1 h-2 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.08)' }}>
                  <div
                    className="h-full rounded-full transition-all duration-75 bg-emerald-400"
                    style={{ width: `${micTestActive ? micLevel : 0}%` }}
                  />
                </div>
              </div>
            </div>

            <div className="space-y-2">
              <label className="block text-[11px] text-white/50">
                Speaker / Audio Output {!sinkIdSupported ? '(Default browser output)' : ''}
              </label>
              <select
                value={speakerId}
                onChange={(e) => setSpeakerId(e.target.value)}
                disabled={!sinkIdSupported || !speakers.length}
                className="vex-input w-full text-[12px] disabled:opacity-60"
              >
                {speakers.length === 0 ? (
                  <option value="">Default System Speaker</option>
                ) : (
                  speakers.map((s) => (
                    <option key={s.deviceId} value={s.deviceId} style={{ background: '#111114' }}>
                      {s.label}
                    </option>
                  ))
                )}
              </select>
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={runSpeakerTest}
                  className="vex-btn-secondary px-3 py-1.5 text-[11.5px] flex items-center gap-1.5"
                >
                  <Volume2 className="w-3.5 h-3.5" />
                  {speakerTesting ? 'Stop Test' : 'Test Speaker'}
                </button>
                <span className="text-[11px] text-white/40">Plays a short voice check</span>
              </div>
            </div>
          </div>
        </div>

        <button onClick={startInterview} disabled={isLoading || !role.trim() || !audioReady} className="vex-btn-pill-primary w-full py-3.5 flex items-center justify-center gap-2 disabled:opacity-45 disabled:cursor-not-allowed">
          {isLoading ? <><Loader2 className="w-4 h-4 animate-spin" /> Connecting…</> : <><Video className="w-4 h-4" strokeWidth={1.5} /> Join Interview</>}
        </button>
      </div>
    );
  }

  if (stage === 'finished') {
    const strongAreas = feedbacks.flatMap((item) => item.strengths || []).slice(0, 3);
    const improveAreas = feedbacks.flatMap((item) => item.weaknesses || []).slice(0, 3);
    return (
      <div className="max-w-[860px] mx-auto space-y-5">
        <Motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} className="text-center space-y-3 py-6">
          <div className="w-16 h-16 mx-auto rounded-full flex items-center justify-center" style={{ background: 'rgba(255,255,255,0.08)' }}><Award className="w-8 h-8 text-white" strokeWidth={1.5} /></div>
          <h2 className="text-[26px] font-normal text-white tracking-tight">{completed ? 'Interview Complete' : 'Interview Ended'}</h2>
          <p className="text-[14px] text-white/40">{type} Interview · {role}</p>
      </Motion.div>

        <div className="vex-card p-6 space-y-6">
          <div className="flex flex-col md:flex-row items-center gap-8">
            <ScoreRing value={avgScore} max={10} size={120} label="Overall Score" />
            <div className="grid grid-cols-2 gap-4 flex-1 w-full">
              <div className="text-center"><p className="text-[28px] font-normal text-white leading-none">{scores.filter((score) => score >= 7).length}</p><p className="text-[11px] text-white/40 mt-1.5">Good Answers</p></div>
              <div className="text-center"><p className="text-[28px] font-normal text-white leading-none">{scores.filter((score) => score >= 8).length}</p><p className="text-[11px] text-white/40 mt-1.5">Strong Answers</p></div>
              <div className="text-center"><p className="text-[28px] font-normal text-white leading-none">{scores.length}</p><p className="text-[11px] text-white/40 mt-1.5">Questions</p></div>
              <div className="text-center"><p className="text-[28px] font-normal text-white leading-none">{avgScore}</p><p className="text-[11px] text-white/40 mt-1.5">Average</p></div>
            </div>
          </div>
          {(strongAreas.length > 0 || improveAreas.length > 0) && (
            <div className="grid md:grid-cols-2 gap-4 pt-4" style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}>
              <div><p className="text-[11px] uppercase tracking-wider text-white/40 mb-2">Strongest areas</p>{strongAreas.map((item, index) => <p key={index} className="text-[12px] text-white/60 mb-1">• {item}</p>)}</div>
              <div><p className="text-[11px] uppercase tracking-wider text-white/40 mb-2">Recommended preparation</p>{improveAreas.map((item, index) => <p key={index} className="text-[12px] text-white/60 mb-1">• {item}</p>)}</div>
            </div>
          )}
          <div className="space-y-2 pt-4" style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}>
            <p className="text-[12px] font-medium text-white/40 uppercase tracking-wider mb-2">Question by question</p>
            {scores.map((score, index) => <div key={index} className="flex items-center gap-3"><span className="text-[11px] text-white/40 w-6">Q{index + 1}</span><ScoreBar score={score} /></div>)}
          </div>
        </div>

        <details className="vex-card overflow-hidden">
          <summary className="px-5 py-4 text-[13px] font-medium text-white/50 cursor-pointer hover:text-white transition-colors">Review all answers ({feedbacks.length})</summary>
          <div className="px-5 pb-5 space-y-3 max-h-[500px] overflow-y-auto">
            {feedbacks.map((item, index) => (
              <div key={index} className="rounded-xl p-4 space-y-2" style={{ background: 'rgba(255,255,255,0.02)' }}>
                <p className="text-[13px] text-white"><span className="text-white/40 font-medium">Q{index + 1}:</span> {item.question}</p>
                <p className="text-[12px] text-white/50"><span className="text-white/30">Your answer:</span> {item.answer}</p>
                <div className="flex items-center gap-2"><ScoreBar score={item.score} /><span className="text-[11px] text-white/40">{item.verdict}</span></div>
                <FeedbackCard feedback={item} />
              </div>
            ))}
          </div>
        </details>
        <button onClick={resetInterview} className="vex-btn-secondary w-full py-3 text-[13px] flex items-center justify-center gap-2"><RotateCcw className="w-4 h-4" strokeWidth={1.5} /> Restart Interview</button>
      </div>
    );
  }

  const statusLabel = isTranscribing
    ? 'Transcribing…'
    : isMuted && flowState === FLOW.WAITING_FOR_ANSWER
      ? 'Mic muted'
      : isListening
        ? 'Listening'
        : {
            [FLOW.AVATAR_LOADING]: 'Joining room…',
            [FLOW.AVATAR_READY]: 'Interviewer ready',
            [FLOW.INTERVIEWER_INTRODUCTION]: 'AI Speaking',
            [FLOW.QUESTION_SPEAKING]: 'AI Speaking',
            [FLOW.WAITING_FOR_ANSWER]: 'Your turn',
            [FLOW.ANSWER_SUBMITTED]: 'Answer submitted',
            [FLOW.EVALUATING]: 'Processing…',
            [FLOW.FEEDBACK_DISPLAYED]: 'Feedback ready',
            [FLOW.BETTER_ANSWER_SPEAKING]: 'AI Speaking',
            [FLOW.SHORT_PAUSE]: 'Preparing next question…',
            [FLOW.NEXT_QUESTION_GENERATION]: 'Preparing next question',
          }[flowState] || (isSpeaking ? 'AI Speaking' : 'Ready');
  const answerEnabled = flowState === FLOW.WAITING_FOR_ANSWER && !isLoading && !isTranscribing && !isSpeaking;
  const avatarState = isSpeaking
    ? 'speaking'
    : flowState === FLOW.EVALUATING || flowState === FLOW.NEXT_QUESTION_GENERATION || flowState === FLOW.SHORT_PAUSE || isTranscribing
      ? 'thinking'
      : flowState === FLOW.AVATAR_LOADING || flowState === FLOW.AVATAR_READY
        ? 'idle'
        : isListening
          ? 'listening'
          : 'idle';


  return (
    <div className="space-y-3">
      {errorState && (
        <div className="rounded-xl p-4 flex items-start gap-3" style={{ background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.1)' }}>
          <XCircle className="w-4 h-4 text-white/70 mt-0.5" />
          <div className="flex-1"><p className="text-[13px] font-medium text-white">{errorState.title}</p><p className="text-[12px] text-white/50 mt-0.5">{errorState.message}</p></div>
          <button onClick={() => setErrorState(null)} className="text-white/40 hover:text-white"><XCircle className="w-4 h-4" /></button>
        </div>
      )}

      <div ref={fsContainerRef} className="relative w-full rounded-2xl overflow-hidden flex flex-col p-3 gap-3" style={{ minHeight: '85vh', background: '#000000' }}>
        <div className="flex-1 flex flex-col md:flex-row gap-3 min-h-0">
          <div className="flex-1 relative bg-black rounded-xl overflow-hidden min-h-[420px]" style={{ border: '1px solid rgba(255,255,255,0.06)' }}>
             <div className="absolute inset-0 z-0">
               <Suspense
                 fallback={
                   <div className="w-full h-full flex items-center justify-center bg-[#0c0e14] text-[12px] text-white/50">
                     Loading 3D interviewer…
                   </div>
                 }
               >
                 <Avatar3DScene
                   gender="male"
                   isSpeaking={isSpeaking}
                   isListening={isListening}
                   avatarState={avatarState}
                   getAudioVisemes={getAudioVisemes}
                   onAvatarReady={handleAvatarReady}
                 />
               </Suspense>
             </div>

            <div className="absolute top-3 left-3 z-20 flex items-center gap-2">
              <div className="flex items-center gap-2 liquid-glass rounded-full px-3 py-2">
                <span
                  className={`w-2 h-2 rounded-full ${
                    isListening ? 'bg-emerald-400 animate-pulse' : isSpeaking ? 'bg-amber-300 animate-pulse' : 'bg-white'
                  }`}
                />
                <span className="text-[11px] text-white font-medium">{statusLabel}</span>
              </div>
              <div className="flex items-center gap-1.5 liquid-glass rounded-full px-3 py-2 text-[11px] font-mono text-white/80">
                <Clock className="w-3 h-3 text-white/60" />
                <span>{formatInterviewTimer(elapsedSeconds)}</span>
              </div>
              {isSpeaking && (
                <button
                  type="button"
                  onClick={handleInterruptAI}
                  className="flex items-center gap-1.5 liquid-glass rounded-full px-3 py-2 text-[11px] text-white hover:bg-white/20 transition-all"
                  title="Interrupt AI and answer now"
                >
                  <Hand className="w-3 h-3" /> Interrupt
                </button>
              )}
            </div>
            <AnimatePresence>
              {(flowState === FLOW.EVALUATING || flowState === FLOW.NEXT_QUESTION_GENERATION || flowState === FLOW.SHORT_PAUSE || isTranscribing) && (
                <Motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="absolute top-4 left-1/2 -translate-x-1/2 z-30">
                  <div className="flex items-center gap-2 liquid-glass rounded-full px-4 py-2">
                    <Loader2 className="w-3.5 h-3.5 animate-spin text-white" />
                    <span className="text-[11px] text-white font-medium">
                      {isTranscribing ? 'Transcribing your answer…' : 'AI is thinking…'}
                    </span>
                  </div>
                </Motion.div>
              )}
            </AnimatePresence>
            <div className="absolute bottom-0 left-0 right-0 p-6 z-20" style={{ background: 'linear-gradient(to top, rgba(0,0,0,0.95) 0%, rgba(0,0,0,0.7) 50%, transparent 100%)' }}>
              <div className="flex items-center gap-2 mb-2">
                <span className="text-[11px] px-2 py-0.5 rounded-lg text-white font-medium" style={{ background: 'rgba(255,255,255,0.15)' }}>Question {questionCount}/{TOTAL_QUESTIONS}</span>
                {currentQuestion?.topic && <span className="text-[11px] px-2 py-0.5 rounded-lg text-white" style={{ background: 'rgba(255,255,255,0.1)' }}>{currentQuestion.topic}</span>}
                {currentQuestion?.difficulty && <span className="text-[11px] px-2 py-0.5 rounded-lg text-white font-medium" style={{ background: 'rgba(255,255,255,0.08)' }}>{currentQuestion.difficulty}</span>}
              </div>
              <p className="text-white text-[14px] leading-relaxed max-w-2xl">{currentQuestion?.question}</p>
            </div>
            <div className="absolute top-3 right-3 flex items-center gap-2 z-20">
              <div className="hidden sm:flex items-center gap-2 liquid-glass rounded-full px-2.5 py-1.5">
                <button onClick={toggleVoice} className={`transition-all ${voiceEnabled ? 'text-white' : 'text-white/50'}`} title={voiceEnabled ? 'Mute speaker' : 'Unmute speaker'}>
                  {voiceEnabled ? <Volume2 className="w-4 h-4" /> : <VolumeX className="w-4 h-4" />}
                </button>
                <input
                  type="range"
                  aria-label="Speaker volume"
                  min="0"
                  max="1"
                  step="0.05"
                  value={voiceEnabled ? volume : 0}
                  onChange={(e) => updateVolume(e.target.value)}
                  className="w-16 accent-white cursor-pointer"
                />
              </div>
              <button
                type="button"
                onClick={() => setShowTranscript((v) => !v)}
                className="p-2 rounded-full liquid-glass text-white hover:bg-white/20 transition-all"
                title={showTranscript ? 'Hide transcript' : 'Show transcript'}
              >
                {showTranscript ? <Eye className="w-4 h-4" /> : <EyeOff className="w-4 h-4" />}
              </button>
              <button onClick={toggleFullscreen} className="p-2 rounded-full liquid-glass text-white hover:bg-white/20 transition-all" title={isFullscreen ? 'Exit fullscreen' : 'Enter fullscreen'}>{isFullscreen ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}</button>
            </div>
          </div>

          <div className="w-full md:w-80 flex-shrink-0 flex flex-col gap-3">
            <div className="liquid-glass rounded-xl p-4">
              <p className="text-[10px] font-medium text-white/40 uppercase tracking-wider mb-3">Progress · {selectedInterviewer.label} interviewer</p>
              <div className="flex gap-1.5 mb-3">{Array.from({ length: TOTAL_QUESTIONS }, (_, index) => <div key={index} className="flex-1 h-1.5 rounded-full" style={{ background: index < scores.length ? 'rgba(255,255,255,0.6)' : index === scores.length ? '#FFFFFF' : 'rgba(255,255,255,0.1)' }} />)}</div>

              {scores.length > 0 && <div className="flex items-center justify-between text-[11px]"><span className="text-white/40">Average score</span><span className="text-white font-medium">{avgScore}/10</span></div>}
            </div>
            {feedback ? <FeedbackCard feedback={feedback} /> : <div className="liquid-glass rounded-xl p-4 flex-1 min-h-[180px] flex items-center justify-center"><div className="text-center"><Mic className="w-7 h-7 text-white/30 mx-auto mb-2" strokeWidth={1.5} /><p className="text-[11px] text-white/40">{flowState === FLOW.EVALUATING ? 'Reviewing this answer…' : 'Answer the question to see AI feedback here'}</p></div></div>}
          </div>
        </div>

        <div className="flex-shrink-0 pt-2 space-y-2" style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}>
          {isListening && (
            <div className="flex items-center gap-3 px-1">
              <span className="text-[11px] text-emerald-300 font-medium">Listening…</span>
              <div className="flex-1 h-1.5 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.08)' }}>
                <div className="h-full rounded-full bg-emerald-400 transition-all duration-75" style={{ width: `${micLevel}%` }} />
              </div>
              <button
                type="button"
                onClick={finishRecordingAndTranscribe}
                className="text-[11px] px-2.5 py-1 rounded-lg bg-white text-black font-medium hover:bg-white/90"
              >
                Done Speaking
              </button>
            </div>
          )}
          <div className="flex items-center gap-3">
            <button
              onClick={toggleMic}
              disabled={isLoading || isTranscribing}
              title={isSpeaking ? 'Interrupt AI & speak' : isMuted ? 'Unmute microphone' : 'Mute microphone'}
              className={`p-3 rounded-full transition-all ${isListening ? 'bg-white text-black animate-soft-pulse' : 'liquid-glass text-white/80 hover:text-white'} disabled:opacity-40`}
            >
              {isMuted ? <MicOff className="w-5 h-5" /> : <Mic className="w-5 h-5" />}
            </button>
            {showTranscript ? (
              <div className="flex-1 relative">
                <textarea
                  rows={2}
                  value={userInput}
                  onChange={(event) => setUserInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
                      event.preventDefault();
                      submitAnswer();
                    }
                  }}
                  disabled={!answerEnabled}
                  placeholder={isListening ? 'Listening… your answer will be transcribed automatically when you pause.' : isTranscribing ? 'Transcribing your speech…' : 'Speak into your mic or type your answer…'}
                  className="w-full px-4 py-3 rounded-2xl text-white placeholder-white/40 focus:outline-none disabled:opacity-50 resize-none"
                  style={{ background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.1)' }}
                />
              </div>
            ) : (
              <div className="flex-1 px-4 py-3 rounded-2xl text-[12px] text-white/45" style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.06)' }}>
                Transcript hidden · Click the eye icon above to show
              </div>
            )}
            <button onClick={() => submitAnswer()} disabled={!answerEnabled || !userInput.trim()} className="p-3 rounded-full bg-white text-black transition-all disabled:opacity-50 disabled:cursor-not-allowed hover:bg-white/90">
              {isLoading || isTranscribing ? <Loader2 className="w-5 h-5 animate-spin" /> : <Send className="w-5 h-5" />}
            </button>
            <button onClick={endInterview} className="p-3 rounded-full text-white/70 hover:text-white transition-all" style={{ background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.1)' }} title="End interview">
              <PhoneOff className="w-5 h-5" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default AIInterview;
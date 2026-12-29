/* ============================================================================
 * AIVA — Modular Voice Interview Audio Utilities
 * Handles mic/speaker setup, Web Audio VAD, Groq Whisper STT, and edge-tts
 * playback with browser SpeechSynthesis fallback.
 * ========================================================================== */

import { ZERO_VISEMES, sampleVisemesAtTime } from './visemeSync.js';

export { ALL_VISEME_TARGETS, ZERO_VISEMES, sampleVisemesAtTime, wordToVisemeSequence } from './visemeSync.js';

export const formatInterviewTimer = (totalSeconds) => {
  const safe = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
};

export const shouldTriggerEndOfTurn = ({
  hasSpoken,
  speechDurationMs,
  silenceDurationMs,
  minSpeechMs = 350,
  endSilenceMs = 2000,
}) => Boolean(hasSpoken && speechDurationMs >= minSpeechMs && silenceDurationMs >= endSilenceMs);

export const normalizeTranscriptKey = (questionNumber, text) =>
  `${Number(questionNumber) || 0}::${String(text || '').trim().toLowerCase()}`;

export const mapMicrophoneError = (err) => {
  const name = err?.name || '';
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
    return 'Microphone permission was denied. Please allow microphone access in your browser settings and retry.';
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return 'No microphone was detected. Connect a microphone and retry.';
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return 'Your microphone is currently in use by another application.';
  }
  return err?.message || 'Could not access microphone.';
};

export const requestAudioDevices = async () => {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return {
      ok: false,
      microphones: [],
      speakers: [],
      sinkIdSupported: false,
      error: 'Microphone capture is not supported in this browser.',
    };
  }

  let probeStream = null;
  try {
    probeStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const devices = await navigator.mediaDevices.enumerateDevices();
    const microphones = devices
      .filter((d) => d.kind === 'audioinput')
      .map((d, idx) => ({ deviceId: d.deviceId, label: d.label || `Microphone ${idx + 1}` }));
    const speakers = devices
      .filter((d) => d.kind === 'audiooutput')
      .map((d, idx) => ({ deviceId: d.deviceId, label: d.label || `Speaker ${idx + 1}` }));
    const sinkIdSupported =
      typeof HTMLMediaElement !== 'undefined' &&
      typeof HTMLMediaElement.prototype.setSinkId === 'function';

    return {
      ok: microphones.length > 0,
      microphones,
      speakers,
      sinkIdSupported,
      error: microphones.length > 0 ? '' : 'No microphone was found on this device.',
    };
  } catch (err) {
    return {
      ok: false,
      microphones: [],
      speakers: [],
      sinkIdSupported: false,
      error: mapMicrophoneError(err),
    };
  } finally {
    if (probeStream) {
      probeStream.getTracks().forEach((t) => t.stop());
    }
  }
};

export const transcribeAudioBlob = async (apiUrl, blob) => {
  if (!blob || blob.size === 0) {
    throw new Error('No audio was recorded.');
  }
  const ext = blob.type.includes('mp4') ? 'm4a' : blob.type.includes('ogg') ? 'ogg' : 'webm';
  const formData = new FormData();
  formData.append('file', blob, `answer.${ext}`);
  const res = await fetch(`${apiUrl}/interview/voice/transcribe`, {
    method: 'POST',
    body: formData,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || 'Speech transcription failed.');
  }
  return String(data?.text || '').trim();
};

/**
 * Compute normalized Oculus/ARKit viseme weights (0..1) from an FFT byte frequency
 * array (0..255). Pure function for deterministic lip-sync and unit testing.
 */
export const computeVisemeWeightsFromSpectrum = (bins, sampleRate = 48000, fftSize = 256) => {
  if (!bins || !bins.length) return ZERO_VISEMES;
  const binHz = sampleRate / fftSize;
  let lowSum = 0, lowCount = 0, lowMax = 0;
  let midSum = 0, midCount = 0, midMax = 0;
  let highSum = 0, highCount = 0, highMax = 0;

  for (let i = 0; i < bins.length; i += 1) {
    const hz = i * binHz;
    const val = bins[i] / 255;
    if (hz >= 90 && hz < 450) {
      lowSum += val;
      lowCount += 1;
      if (val > lowMax) lowMax = val;
    } else if (hz >= 450 && hz < 1800) {
      midSum += val;
      midCount += 1;
      if (val > midMax) midMax = val;
    } else if (hz >= 1800 && hz <= 5500) {
      highSum += val;
      highCount += 1;
      if (val > highMax) highMax = val;
    }
  }

  const low = lowCount ? Math.max(lowSum / lowCount, lowMax * 0.55) : 0;
  const mid = midCount ? Math.max(midSum / midCount, midMax * 0.55) : 0;
  const high = highCount ? Math.max(highSum / highCount, highMax * 0.55) : 0;
  const energy = Math.min(1, low * 0.45 + mid * 0.4 + high * 0.15);

  // Noise gate: keep mouth cleanly closed during pauses/silence
  if (energy < 0.08) return ZERO_VISEMES;

  // Non-additive, normalized mouth articulation (prevents jawOpen + viseme_aa stacking)
  const scaled = Math.min(1, (energy - 0.08) / 0.65);
  const jawOpen = Math.min(0.36, scaled * 0.34);

  // Select dominant lip shape by spectral balance so shapes blend rather than stack
  const totalBand = low + mid + high + 1e-5;
  const lowRatio = low / totalBand;
  const midRatio = mid / totalBand;
  const highRatio = high / totalBand;

  return {
    energy,
    jawOpen,
    viseme_aa: Math.min(0.32, lowRatio * scaled * 0.55),
    viseme_E: Math.min(0.28, midRatio * scaled * 0.5),
    viseme_O: Math.min(0.24, lowRatio * (1 - highRatio) * scaled * 0.42),
    viseme_PP: scaled < 0.16 ? 0.2 : 0,
    viseme_SS: Math.min(0.3, highRatio * scaled * 0.65),
    mouthFunnel: Math.min(0.18, highRatio * scaled * 0.28),
  };
};

const _elementAnalyserMap = new WeakMap();

export const attachTtsAudioAnalyser = (audioElement) => {
  if (!audioElement || typeof window === 'undefined') return null;
  if (_elementAnalyserMap.has(audioElement)) {
    const existing = _elementAnalyserMap.get(audioElement);
    if (existing?.ctx?.state === 'suspended') {
      existing.ctx.resume().catch(() => {});
    }
    return existing;
  }
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) return null;
  try {
    const ctx = new AudioCtx();
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    const source = ctx.createMediaElementSource(audioElement);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    analyser.smoothingTimeConstant = 0.28;
    source.connect(analyser);
    analyser.connect(ctx.destination);
    const bins = new Uint8Array(analyser.frequencyBinCount);
    const entry = {
      ctx,
      analyser,
      timings: [],
      setTimings: (next) => {
        entry.timings = Array.isArray(next) ? next : [];
      },
      clearTimings: () => {
        entry.timings = [];
      },
      sample: () => {
        if (audioElement.paused || audioElement.ended) return ZERO_VISEMES;
        analyser.getByteFrequencyData(bins);
        const spectral = computeVisemeWeightsFromSpectrum(bins, ctx.sampleRate || 48000, analyser.fftSize);
        if (entry.timings.length > 0) {
          const timed = sampleVisemesAtTime(entry.timings, audioElement.currentTime * 1000, spectral.energy);
          if (timed) return timed;
        }
        return spectral;
      },
    };
    _elementAnalyserMap.set(audioElement, entry);
    return entry;
  } catch {
    return null;
  }
};

const syncWordTimingsForAudio = ({ apiUrl, streamId, audio, signal }) => {
  if (!streamId || !audio) return () => {};
  let cancelled = false;
  const entry = _elementAnalyserMap.get(audio);
  entry?.clearTimings();

  const poll = async () => {
    for (let attempt = 0; attempt < 40 && !cancelled && !signal?.aborted; attempt += 1) {
      try {
        const res = await fetch(`${apiUrl}/interview/voice/tts/timings/${encodeURIComponent(streamId)}`, {
          signal,
        });
        if (!res.ok) break;
        const data = await res.json();
        if (cancelled || signal?.aborted) break;
        const targetEntry = _elementAnalyserMap.get(audio);
        if (Array.isArray(data?.timings) && data.timings.length > 0) {
          targetEntry?.setTimings(data.timings);
        }
        if (data?.done) break;
      } catch {
        break;
      }
      await new Promise((r) => setTimeout(r, 200));
    }
  };

  poll();
  return () => {
    cancelled = true;
    _elementAnalyserMap.get(audio)?.clearTimings();
  };
};

export const fetchTtsAudioBlob = async ({ apiUrl, text, signal }) => {
  const res = await fetch(`${apiUrl}/interview/voice/tts`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
    signal,
  });
  if (!res.ok) {
    throw new Error(`TTS request failed (${res.status})`);
  }
  const blob = await res.blob();
  if (!blob || blob.size === 0) {
    throw new Error('TTS returned empty audio.');
  }
  blob._ttsStreamId = res.headers?.get?.('X-TTS-Stream-Id') || '';
  return blob;
};

const playStreamingTTS = async ({
  apiUrl,
  text,
  audio,
  signal,
}) => {
  const res = await fetch(`${apiUrl}/interview/voice/tts/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
    signal,
  });
  if (!res.ok || !res.body) {
    throw new Error(`Streaming TTS failed (${res.status})`);
  }

  const streamId = res.headers?.get?.('X-TTS-Stream-Id') || '';
  const stopTimings = syncWordTimingsForAudio({ apiUrl, streamId, audio, signal });

  const mediaSource = new MediaSource();
  const objectUrl = URL.createObjectURL(mediaSource);
  audio.src = objectUrl;

  return new Promise((resolve, reject) => {
    let settled = false;
    let playbackStarted = false;
    const reader = res.body.getReader();

    const cleanup = () => {
      stopTimings();
      try {
        reader.cancel().catch(() => {});
      } catch {
        // Ignore reader cancel errors.
      }
      URL.revokeObjectURL(objectUrl);
    };

    const finish = (fn, arg) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn(arg);
    };

    audio.onended = () => finish(resolve, true);
    audio.onerror = () => finish(reject, new Error('Streaming audio playback failed.'));

    if (signal) {
      signal.addEventListener(
        'abort',
        () => {
          audio.pause();
          audio.src = '';
          finish(resolve, false);
        },
        { once: true }
      );
    }

    mediaSource.addEventListener(
      'sourceopen',
      async () => {
        let sourceBuffer;
        try {
          sourceBuffer = mediaSource.addSourceBuffer('audio/mpeg');
        } catch (err) {
          finish(reject, err);
          return;
        }

        const waitForUpdateEnd = () =>
          new Promise((resUpdate) => {
            if (!sourceBuffer.updating) {
              resUpdate();
              return;
            }
            sourceBuffer.addEventListener('updateend', resUpdate, { once: true });
          });

        try {
          while (!settled && !(signal && signal.aborted)) {
            const { value, done } = await reader.read();
            if (done) break;
            if (!value || value.byteLength === 0) continue;
            await waitForUpdateEnd();
            if (settled || (signal && signal.aborted)) break;
            sourceBuffer.appendBuffer(value);
            await waitForUpdateEnd();
            if (!playbackStarted && !settled && !(signal && signal.aborted)) {
              playbackStarted = true;
              const p = audio.play();
              if (p && typeof p.catch === 'function') {
                p.catch((err) => finish(reject, err));
              }
            }
          }
          await waitForUpdateEnd();
          if (mediaSource.readyState === 'open') {
            mediaSource.endOfStream();
          }
          if (!playbackStarted && !settled && !(signal && signal.aborted)) {
            playbackStarted = true;
            await audio.play();
          }
        } catch (err) {
          finish(reject, err);
        }
      },
      { once: true }
    );
  });
};

export const playBackendTTS = async ({
  apiUrl,
  text,
  volume = 1,
  muted = false,
  speakerId = '',
  signal,
  audioElement = null,
  preFetchedBlob = null,
  onAudioElement,
}) => {
  const audio = audioElement || new Audio();
  audio.volume = muted ? 0 : Math.max(0, Math.min(1, volume));
  audio.muted = Boolean(muted);
  if (speakerId && speakerId !== 'default' && typeof audio.setSinkId === 'function') {
    try {
      await audio.setSinkId(speakerId);
    } catch {
      // Fall back to default output device if sinkId cannot be applied.
    }
  }
  onAudioElement?.(audio);

  // Use MediaSource streaming for un-cached live turns so playback begins on first chunk
  const canStreamMse =
    !preFetchedBlob &&
    typeof MediaSource !== 'undefined' &&
    typeof MediaSource.isTypeSupported === 'function' &&
    MediaSource.isTypeSupported('audio/mpeg');

  if (canStreamMse) {
    try {
      return await playStreamingTTS({ apiUrl, text, audio, signal });
    } catch (err) {
      if (signal?.aborted) return false;
      // Fall back to buffered blob playback if MediaSource fails
      console.warn('[TTS] MSE streaming fallback to blob:', err?.message);
    }
  }

  const blob = preFetchedBlob || (await fetchTtsAudioBlob({ apiUrl, text, signal }));
  const stopTimings = syncWordTimingsForAudio({
    apiUrl,
    streamId: blob._ttsStreamId || '',
    audio,
    signal,
  });
  const objectUrl = URL.createObjectURL(blob);
  audio.src = objectUrl;

  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (fn, arg) => {
      if (settled) return;
      settled = true;
      stopTimings();
      URL.revokeObjectURL(objectUrl);
      fn(arg);
    };
    audio.onended = () => finish(resolve, true);
    audio.onerror = () => finish(reject, new Error('Audio playback failed.'));
    if (signal) {
      signal.addEventListener(
        'abort',
        () => {
          audio.pause();
          audio.src = '';
          finish(resolve, false);
        },
        { once: true }
      );
    }
    const playPromise = audio.play();
    if (playPromise && typeof playPromise.catch === 'function') {
      playPromise.catch((err) => finish(reject, err));
    }
  });
};

export const createMicMonitor = async ({
  deviceId = '',
  onLevel,
  onSpeechDetected,
  onSilenceEnd,
  vadThreshold = 0.028,
  endSilenceMs = 2000,
}) => {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      deviceId: deviceId ? { exact: deviceId } : undefined,
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });

  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  const audioCtx = new AudioCtx();
  const source = audioCtx.createMediaStreamSource(stream);
  const analyser = audioCtx.createAnalyser();
  analyser.fftSize = 512;
  source.connect(analyser);

  const dataArray = new Float32Array(analyser.fftSize);
  let rafId = null;
  let stopped = false;
  let hasSpoken = false;
  let speechDurationMs = 0;
  let silenceDurationMs = 0;
  let lastTick = performance.now();
  let silenceTriggered = false;

  const tick = (now) => {
    if (stopped) return;
    const dt = Math.min(250, Math.max(0, now - lastTick));
    lastTick = now;

    analyser.getFloatTimeDomainData(dataArray);
    let sumSq = 0;
    for (let i = 0; i < dataArray.length; i += 1) {
      sumSq += dataArray[i] * dataArray[i];
    }
    const rms = Math.sqrt(sumSq / dataArray.length);
    const levelPct = Math.min(100, Math.round((rms / 0.18) * 100));
    onLevel?.(levelPct);

    if (rms >= vadThreshold) {
      if (!hasSpoken) onSpeechDetected?.();
      hasSpoken = true;
      speechDurationMs += dt;
      silenceDurationMs = 0;
    } else if (hasSpoken) {
      silenceDurationMs += dt;
      if (
        !silenceTriggered &&
        shouldTriggerEndOfTurn({ hasSpoken, speechDurationMs, silenceDurationMs, endSilenceMs })
      ) {
        silenceTriggered = true;
        onSilenceEnd?.();
      }
    }

    rafId = window.requestAnimationFrame(tick);
  };

  rafId = window.requestAnimationFrame(tick);

  return {
    stream,
    resetTurnState: () => {
      hasSpoken = false;
      speechDurationMs = 0;
      silenceDurationMs = 0;
      silenceTriggered = false;
    },
    stop: () => {
      stopped = true;
      if (rafId) window.cancelAnimationFrame(rafId);
      try {
        source.disconnect();
      } catch {
        // Ignore disconnect errors.
      }
      audioCtx.close().catch(() => {});
      stream.getTracks().forEach((t) => t.stop());
    },
  };
};

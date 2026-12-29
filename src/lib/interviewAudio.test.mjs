import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ZERO_VISEMES,
  computeVisemeWeightsFromSpectrum,
  formatInterviewTimer,
  mapMicrophoneError,
  normalizeTranscriptKey,
  sampleVisemesAtTime,
  shouldTriggerEndOfTurn,
  wordToVisemeSequence,
} from './interviewAudio.js';

test('VAD end-of-turn waits for real speech and sustained silence', () => {
  // Never triggers if candidate has not spoken yet
  assert.equal(
    shouldTriggerEndOfTurn({ hasSpoken: false, speechDurationMs: 0, silenceDurationMs: 5000 }),
    false
  );
  // Ignores brief noise bursts
  assert.equal(
    shouldTriggerEndOfTurn({ hasSpoken: true, speechDurationMs: 120, silenceDurationMs: 3000 }),
    false
  );
  // Ignores short thinking pauses (< 2000ms)
  assert.equal(
    shouldTriggerEndOfTurn({ hasSpoken: true, speechDurationMs: 900, silenceDurationMs: 1200 }),
    false
  );
  // Triggers after real speech and 2s+ silence
  assert.equal(
    shouldTriggerEndOfTurn({ hasSpoken: true, speechDurationMs: 900, silenceDurationMs: 2100 }),
    true
  );
});

test('formatInterviewTimer formats MM:SS cleanly', () => {
  assert.equal(formatInterviewTimer(0), '00:00');
  assert.equal(formatInterviewTimer(65), '01:05');
  assert.equal(formatInterviewTimer(600), '10:00');
});

test('normalizeTranscriptKey prevents duplicate submissions of same answer', () => {
  const k1 = normalizeTranscriptKey(2, '  I used a HashMap  ');
  const k2 = normalizeTranscriptKey(2, 'i used a hashmap');
  const k3 = normalizeTranscriptKey(3, 'i used a hashmap');
  assert.equal(k1, k2);
  assert.notEqual(k1, k3);
});

test('mapMicrophoneError returns clear user-facing messages', () => {
  assert.match(mapMicrophoneError({ name: 'NotAllowedError' }), /permission was denied/i);
  assert.match(mapMicrophoneError({ name: 'NotFoundError' }), /No microphone was detected/i);
  assert.match(mapMicrophoneError({ name: 'NotReadableError' }), /in use by another application/i);
});

test('computeVisemeWeightsFromSpectrum returns zero on silence and drives jaw/visemes on speech bands', () => {
  const silent = new Uint8Array(128).fill(0);
  assert.deepEqual(computeVisemeWeightsFromSpectrum(silent), ZERO_VISEMES);

  // Simulate speech energy in 100-1500Hz bins (binHz = 48000/256 = 187.5Hz -> bins 1..8)
  const speech = new Uint8Array(128).fill(0);
  speech[1] = 210; // ~187Hz
  speech[2] = 190; // ~375Hz
  speech[4] = 160; // ~750Hz
  speech[15] = 120; // ~2812Hz sibilant
  const visemes = computeVisemeWeightsFromSpectrum(speech, 48000, 256);
  assert.ok(visemes.energy > 0.2);
  assert.ok(visemes.jawOpen > 0.1 && visemes.jawOpen <= 0.36);
  assert.ok(visemes.viseme_aa > 0.05 && visemes.viseme_aa <= 0.32);
  assert.ok(visemes.viseme_E > 0.05 && visemes.viseme_E <= 0.28);
  assert.ok(visemes.viseme_SS > 0.02 && visemes.viseme_SS <= 0.3);

  // Quiet background noise below noise gate must return ZERO_VISEMES
  const noise = new Uint8Array(128).fill(8);
  assert.deepEqual(computeVisemeWeightsFromSpectrum(noise, 48000, 256), ZERO_VISEMES);
});

test('wordToVisemeSequence maps English phonemes/digraphs to Oculus visemes', () => {
  const seq = wordToVisemeSequence('think');
  assert.equal(seq[0], 'TH');
  assert.ok(seq.includes('I'));
  assert.ok(seq.includes('kk'));

  const bilabial = wordToVisemeSequence('map');
  assert.equal(bilabial[0], 'PP');
  assert.ok(bilabial.includes('aa'));
  assert.equal(bilabial[bilabial.length - 1], 'PP');
});

test('sampleVisemesAtTime synchronizes visemes to active words and closes mouth during pauses/silence', () => {
  const timings = [
    { word: 'hello', startMs: 100, endMs: 500 },
    { word: 'world', startMs: 900, endMs: 1400 },
  ];

  // During "hello" with vocal energy -> active visemes, bounded jawOpen
  const midHello = sampleVisemesAtTime(timings, 300, 0.55);
  assert.ok(midHello.energy === 0.55);
  assert.ok(midHello.jawOpen > 0 && midHello.jawOpen <= 0.32);

  // During pause between words (650ms) -> mouth closes cleanly
  assert.deepEqual(sampleVisemesAtTime(timings, 650, 0.55), ZERO_VISEMES);

  // During silence (energy < 0.03) -> mouth closes cleanly even inside word window
  assert.deepEqual(sampleVisemesAtTime(timings, 300, 0.01), ZERO_VISEMES);

  // After playback ends (2000ms) -> mouth closes cleanly
  assert.deepEqual(sampleVisemesAtTime(timings, 2000, 0.55), ZERO_VISEMES);
});

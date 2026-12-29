/* ============================================================================
 * AIVA — Phoneme-to-Viseme Lip Synchronization Engine
 * Maps edge-tts WordBoundary timings + English graphemes/digraphs to Oculus
 * visemes & ARKit facial blendshapes, gated by live Web Audio energy.
 * ========================================================================== */

export const ALL_VISEME_TARGETS = Object.freeze([
  'jawOpen',
  'mouthFunnel',
  'mouthPucker',
  'mouthPressLeft',
  'mouthPressRight',
  'mouthStretchLeft',
  'mouthStretchRight',
  'mouthLowerDownLeft',
  'mouthLowerDownRight',
  'viseme_sil',
  'viseme_PP',
  'viseme_FF',
  'viseme_TH',
  'viseme_DD',
  'viseme_kk',
  'viseme_CH',
  'viseme_SS',
  'viseme_nn',
  'viseme_RR',
  'viseme_aa',
  'viseme_E',
  'viseme_I',
  'viseme_O',
  'viseme_U',
]);

export const ZERO_VISEMES = Object.freeze({
  energy: 0,
  jawOpen: 0,
  mouthFunnel: 0,
  mouthPucker: 0,
  mouthPressLeft: 0,
  mouthPressRight: 0,
  mouthStretchLeft: 0,
  mouthStretchRight: 0,
  mouthLowerDownLeft: 0,
  mouthLowerDownRight: 0,
  viseme_sil: 0,
  viseme_PP: 0,
  viseme_FF: 0,
  viseme_TH: 0,
  viseme_DD: 0,
  viseme_kk: 0,
  viseme_CH: 0,
  viseme_SS: 0,
  viseme_nn: 0,
  viseme_RR: 0,
  viseme_aa: 0,
  viseme_E: 0,
  viseme_I: 0,
  viseme_O: 0,
  viseme_U: 0,
});

const VISEME_SHAPES = Object.freeze({
  PP: { viseme_PP: 0.78, mouthPressLeft: 0.24, mouthPressRight: 0.24, jawOpen: 0.02 },
  FF: { viseme_FF: 0.72, mouthLowerDownLeft: 0.14, mouthLowerDownRight: 0.14, jawOpen: 0.06 },
  TH: { viseme_TH: 0.64, jawOpen: 0.1 },
  DD: { viseme_DD: 0.56, jawOpen: 0.11 },
  kk: { viseme_kk: 0.56, jawOpen: 0.14 },
  CH: { viseme_CH: 0.62, mouthFunnel: 0.22, jawOpen: 0.1 },
  SS: { viseme_SS: 0.62, mouthStretchLeft: 0.12, mouthStretchRight: 0.12, jawOpen: 0.05 },
  nn: { viseme_nn: 0.54, jawOpen: 0.1 },
  RR: { viseme_RR: 0.54, mouthFunnel: 0.14, jawOpen: 0.11 },
  aa: { viseme_aa: 0.64, jawOpen: 0.28 },
  E: { viseme_E: 0.6, mouthStretchLeft: 0.15, mouthStretchRight: 0.15, jawOpen: 0.18 },
  I: { viseme_I: 0.58, mouthStretchLeft: 0.1, mouthStretchRight: 0.1, jawOpen: 0.12 },
  O: { viseme_O: 0.64, mouthFunnel: 0.24, jawOpen: 0.22 },
  U: { viseme_U: 0.66, mouthPucker: 0.28, mouthFunnel: 0.18, jawOpen: 0.09 },
});

const DIGRAPH_MAP = Object.freeze({
  th: 'TH',
  sh: 'CH',
  ch: 'CH',
  ph: 'FF',
  ng: 'nn',
  qu: 'kk',
  ee: 'I',
  ea: 'I',
  oo: 'U',
  ou: 'O',
  ow: 'O',
  oa: 'O',
  ai: 'E',
  ay: 'E',
  au: 'aa',
  aw: 'aa',
});

const CHAR_MAP = Object.freeze({
  p: 'PP',
  b: 'PP',
  m: 'PP',
  f: 'FF',
  v: 'FF',
  d: 'DD',
  t: 'DD',
  k: 'kk',
  g: 'kk',
  c: 'kk',
  q: 'kk',
  j: 'CH',
  s: 'SS',
  z: 'SS',
  x: 'SS',
  n: 'nn',
  l: 'nn',
  r: 'RR',
  w: 'U',
  u: 'U',
  o: 'O',
  a: 'aa',
  e: 'E',
  i: 'I',
  y: 'I',
  h: 'aa',
});

/**
 * Convert an English word into an ordered list of Oculus viseme codes.
 */
export const wordToVisemeSequence = (word) => {
  const clean = String(word || '')
    .toLowerCase()
    .replace(/[^a-z]/g, '');
  if (!clean) return [];

  const seq = [];
  let i = 0;
  while (i < clean.length) {
    const pair = clean.slice(i, i + 2);
    let vis = null;
    if (DIGRAPH_MAP[pair]) {
      vis = DIGRAPH_MAP[pair];
      i += 2;
    } else {
      const ch = clean[i];
      // Skip silent trailing 'e' on multi-letter words (e.g. "make", "code")
      if (ch === 'e' && i === clean.length - 1 && clean.length > 2) {
        i += 1;
        continue;
      }
      vis = CHAR_MAP[ch] || null;
      i += 1;
    }
    if (vis && seq[seq.length - 1] !== vis) {
      seq.push(vis);
    }
  }
  return seq.length ? seq : ['aa'];
};

/**
 * Sample viseme weights at `currentTimeMs` using WordBoundary timings + live audio energy.
 * Returns ZERO_VISEMES during silence/pauses so the mouth closes cleanly.
 */
export const sampleVisemesAtTime = (wordTimings, currentTimeMs, liveEnergy = 0) => {
  if (!Array.isArray(wordTimings) || wordTimings.length === 0) return null;
  if (liveEnergy < 0.03) return ZERO_VISEMES;

  const tMs = Math.max(0, Number(currentTimeMs) || 0);
  // Find active word (allow 18ms coarticulation lead-in)
  let active = null;
  for (let i = 0; i < wordTimings.length; i += 1) {
    const w = wordTimings[i];
    if (tMs >= w.startMs - 18 && tMs <= w.endMs + 22) {
      active = w;
      break;
    }
  }
  if (!active) return ZERO_VISEMES;

  const seq = active._visemes || (active._visemes = wordToVisemeSequence(active.word));
  const duration = Math.max(40, active.endMs - active.startMs);
  const progress = Math.max(0, Math.min(0.999, (tMs - active.startMs) / duration));

  const floatIdx = progress * seq.length;
  const idx0 = Math.min(seq.length - 1, Math.floor(floatIdx));
  const idx1 = Math.min(seq.length - 1, idx0 + 1);
  const frac = floatIdx - idx0;
  // Smoothstep blend between adjacent phoneme visemes
  const blend = frac * frac * (3 - 2 * frac);

  const shape0 = VISEME_SHAPES[seq[idx0]] || VISEME_SHAPES.aa;
  const shape1 = VISEME_SHAPES[seq[idx1]] || shape0;

  // Envelope tapers gently at word start/end and scales with live vocal loudness
  const edgeFade = Math.min(1, Math.sin(Math.PI * Math.max(0.06, Math.min(0.94, progress))) * 1.25);
  const gain = Math.min(1.0, (0.58 + liveEnergy * 0.65) * edgeFade);

  const out = { ...ZERO_VISEMES, energy: liveEnergy };
  for (const key of ALL_VISEME_TARGETS) {
    const v0 = shape0[key] || 0;
    const v1 = shape1[key] || 0;
    out[key] = Math.min(0.82, (v0 * (1 - blend) + v1 * blend) * gain);
  }
  // Keep jawOpen conservatively bounded so mouth never opens excessively
  out.jawOpen = Math.min(0.32, out.jawOpen);
  return out;
};

// Pure voice-activity / auto-stop logic. No DOM, no Web Audio — unit-testable with `node --test`.
//
// Inputs every ~50 ms: mic band energy (dB), whether playback is inside a vocal section, whether playing.
// Phases: idle → calibrating → listening ⇄ warning → paused → stopped
// Actions (edge-triggered in the returned snapshot): "pause" when the countdown ends, "stop" after stopSec paused.

export const SENSITIVITY_DB = { low: 12, mid: 8, high: 5 };

/** Mean dB of FFT bins whose centre frequency lies in [lo, hi]. freqDataDb is a Float32Array from getFloatFrequencyData. */
export function bandEnergyDb(freqDataDb, sampleRate, fftSize, lo = 85, hi = 3000) {
  const binHz = sampleRate / fftSize;
  const a = Math.max(1, Math.floor(lo / binHz));
  const b = Math.min(freqDataDb.length - 1, Math.ceil(hi / binHz));
  // average in the power domain, then back to dB (a single loud bin should count)
  let p = 0, n = 0;
  for (let i = a; i <= b; i++) {
    const v = freqDataDb[i];
    if (!isFinite(v)) continue;
    p += Math.pow(10, v / 10);
    n++;
  }
  return n ? 10 * Math.log10(p / n) : -120;
}

/** Binary search: is time t inside any [s,e] of sorted sections? */
export function inSections(sections, t) {
  let lo = 0, hi = (sections?.length || 0) - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const [s, e] = sections[mid];
    if (t < s) hi = mid - 1;
    else if (t > e) lo = mid + 1;
    else return true;
  }
  return false;
}

export function createVadState(opts = {}) {
  const o = {
    silenceSec: 10, countdownSec: 5, stopSec: 60, onsetDb: 8, holdMs: 300, releaseMs: 500,
    calibMs: 3000, emaAlpha: 0.05, ...opts,
  };
  return {
    opts: o, phase: "calibrating", baselineDb: null, calib: [], calibMs: 0,
    singing: false, aboveMs: 0, belowMs: 0, silenceMs: 0, warnMs: 0, pausedMs: 0, lastMs: null,
  };
}

export function resetVad(state) {
  const fresh = createVadState(state.opts);
  Object.assign(state, fresh);
  return state;
}

function median(xs) {
  const s = [...xs].sort((a, b) => a - b);
  return s.length ? s[Math.floor(s.length / 2)] : -120;
}

/**
 * Advance the state machine. Mutates `state`; returns a snapshot.
 * @param {{nowMs:number, energyDb:number, inVocalSection:boolean, playing:boolean, enabled?:boolean}} input
 */
export function stepVad(state, { nowMs, energyDb, inVocalSection, playing, enabled = true }) {
  const o = state.opts;
  const dt = state.lastMs == null ? 0 : Math.max(0, Math.min(500, nowMs - state.lastMs));
  state.lastMs = nowMs;
  let action = null;

  if (!enabled) {
    if (state.phase !== "idle") { resetVad(state); state.phase = "idle"; state.lastMs = nowMs; }
    return snap(state, null);
  }
  if (state.phase === "idle") state.phase = "calibrating";
  if (state.phase === "stopped") return snap(state, null);

  // ---- calibration: learn room + speaker-bleed level while the song plays
  if (state.phase === "calibrating") {
    if (playing && isFinite(energyDb)) {
      state.calib.push(energyDb);
      state.calibMs += dt;
      if (state.calibMs >= o.calibMs) {
        state.baselineDb = median(state.calib);
        state.calib = [];
        state.phase = "listening";
      }
    }
    return snap(state, null);
  }

  // ---- singing detection with hysteresis relative to the baseline
  const onThr = state.baselineDb + o.onsetDb;
  const offThr = onThr - 3;
  if (energyDb > onThr) { state.aboveMs += dt; state.belowMs = 0; }
  else if (energyDb < offThr) { state.belowMs += dt; state.aboveMs = 0; }
  else { state.aboveMs = 0; state.belowMs = 0; }
  if (!state.singing && state.aboveMs >= o.holdMs) state.singing = true;
  if (state.singing && state.belowMs >= o.releaseMs) state.singing = false;

  // ---- keep tracking the baseline outside vocal sections (bleed changes with volume)
  if (playing && !inVocalSection && !state.singing && isFinite(energyDb)) {
    // rise slowly, fall faster: a quiet room should quickly lower the bar
    const a = energyDb < state.baselineDb ? o.emaAlpha * 3 : o.emaAlpha;
    state.baselineDb = state.baselineDb * (1 - a) + energyDb * a;
  }

  switch (state.phase) {
    case "listening":
      if (!playing) break;
      if (state.singing) state.silenceMs = 0;
      else if (inVocalSection) state.silenceMs += dt;
      if (state.silenceMs >= o.silenceSec * 1000) { state.phase = "warning"; state.warnMs = 0; }
      break;
    case "warning":
      if (state.singing) { state.phase = "listening"; state.silenceMs = 0; break; }
      if (!playing) { state.phase = "listening"; break; } // user paused manually: cancel countdown
      state.warnMs += dt;
      if (state.warnMs >= o.countdownSec * 1000) {
        state.phase = "paused"; state.pausedMs = 0; action = "pause";
      }
      break;
    case "paused":
      if (playing) { state.phase = "listening"; state.silenceMs = 0; break; } // user resumed
      state.pausedMs += dt;
      if (state.pausedMs >= o.stopSec * 1000) { state.phase = "stopped"; action = "stop"; }
      break;
  }
  return snap(state, action);
}

function snap(state, action) {
  const o = state.opts;
  let remainingSec = null;
  if (state.phase === "warning") remainingSec = Math.max(0, o.countdownSec - state.warnMs / 1000);
  if (state.phase === "paused") remainingSec = Math.max(0, o.stopSec - state.pausedMs / 1000);
  return {
    phase: state.phase, singing: state.singing, baselineDb: state.baselineDb,
    silenceSec: state.silenceMs / 1000, remainingSec, action,
  };
}

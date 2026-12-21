// node --test tests/js
import test from "node:test";
import assert from "node:assert/strict";
import { bandEnergyDb, createVadState, stepVad, inSections } from "../../app/static/js/vad-core.js";

const STEP = 50;

/** Drive the VAD with a scripted mic level. fn(tSec) → {energyDb, vocal, playing} */
function run(state, seconds, fn, t0 = 0) {
  const out = [];
  for (let ms = 0; ms <= seconds * 1000; ms += STEP) {
    const t = t0 + ms / 1000;
    const { energyDb, vocal = true, playing = true } = fn(t);
    out.push({ t, ...stepVad(state, { nowMs: t * 1000, energyDb, inVocalSection: vocal, playing }) });
  }
  return out;
}

test("never triggers during calibration", () => {
  const s = createVadState({ silenceSec: 1, countdownSec: 1 });
  const r = run(s, 2.9, () => ({ energyDb: -60 }));
  assert.ok(r.every((x) => x.phase === "calibrating"));
});

test("speaker bleed at baseline level is not singing; silence → warning → pause", () => {
  const s = createVadState({ silenceSec: 10, countdownSec: 5 });
  const r = run(s, 25, () => ({ energyDb: -45 + (Math.random() - 0.5) * 2 })); // steady bleed ±1 dB
  assert.ok(r.every((x) => !x.singing));
  const warn = r.find((x) => x.phase === "warning");
  assert.ok(warn && warn.t >= 12.9 && warn.t <= 13.2, `warning at ${warn && warn.t}`);
  const pause = r.find((x) => x.action === "pause");
  assert.ok(pause && Math.abs(pause.t - 18) < 0.2, `pause at ${pause && pause.t}`);
  assert.equal(r.filter((x) => x.action === "pause").length, 1);
});

test("sustained +10 dB counts as singing and resets the silence timer", () => {
  const s = createVadState({ silenceSec: 5, countdownSec: 3 });
  // calibrate on bleed, then alternate: 4 s quiet, 1 s singing, repeatedly → never warns
  const r = run(s, 40, (t) => ({ energyDb: t > 3 && (t % 5) > 4 ? -35 : -45 }));
  assert.ok(r.some((x) => x.singing));
  assert.ok(!r.some((x) => x.phase === "warning"));
});

test("short blips (< hold time) are ignored", () => {
  const s = createVadState({ silenceSec: 5, countdownSec: 3 });
  const r = run(s, 12, (t) => ({ energyDb: t > 4 && (t * 1000) % 1000 < 150 ? -30 : -45 }));
  assert.ok(!r.some((x) => x.singing));
  assert.ok(r.some((x) => x.phase === "warning"));
});

test("silence only accrues inside vocal sections", () => {
  const s = createVadState({ silenceSec: 5, countdownSec: 3 });
  const r = run(s, 30, (t) => ({ energyDb: -45, vocal: t < 3 || t > 20 }));
  const warn = r.find((x) => x.phase === "warning");
  assert.ok(warn && warn.t >= 24.9, `warning at ${warn && warn.t}`);
});

test("singing during the countdown cancels it", () => {
  const s = createVadState({ silenceSec: 3, countdownSec: 4 });
  const r = run(s, 12, (t) => ({ energyDb: t > 7.5 && t < 9 ? -30 : -45 }));
  const firstWarn = r.findIndex((x) => x.phase === "warning");
  assert.ok(firstWarn > 0);
  const after = r.slice(firstWarn).find((x) => x.singing);
  assert.ok(after && after.phase === "listening");
  assert.ok(!r.some((x) => x.action === "pause"));
});

test("paused → stop after stopSec, resume returns to listening", () => {
  const s = createVadState({ silenceSec: 2, countdownSec: 1, stopSec: 5 });
  let playing = true;
  const r = [];
  for (let ms = 0; ms <= 20000; ms += STEP) {
    const x = stepVad(s, { nowMs: ms, energyDb: -45, inVocalSection: true, playing });
    if (x.action === "pause") playing = false; // player obeys
    r.push({ t: ms / 1000, ...x });
  }
  const p = r.find((x) => x.action === "pause");
  const st = r.find((x) => x.action === "stop");
  assert.ok(p && st && Math.abs(st.t - p.t - 5) < 0.2, `pause ${p && p.t} stop ${st && st.t}`);
  assert.equal(r.at(-1).phase, "stopped");

  const s2 = createVadState({ silenceSec: 2, countdownSec: 1, stopSec: 5 });
  playing = true;
  let resumedPhase = null;
  for (let ms = 0; ms <= 12000; ms += STEP) {
    const x = stepVad(s2, { nowMs: ms, energyDb: -45, inVocalSection: true, playing });
    if (x.action === "pause") { playing = false; setTimeoutLike(ms + 2000); }
    if (resumeAt !== null && ms >= resumeAt && !playing) { playing = true; resumeAt = null; }
    if (playing && s2.phase === "listening" && ms > 7000) resumedPhase = x.phase;
  }
  assert.equal(resumedPhase, "listening");
});
let resumeAt = null;
function setTimeoutLike(ms) { resumeAt = ms; }

test("manual pause cancels a warning", () => {
  const s = createVadState({ silenceSec: 2, countdownSec: 5 });
  const r = run(s, 10, (t) => ({ energyDb: -45, playing: t < 6 }));
  assert.equal(r.at(-1).phase, "listening");
  assert.ok(!r.some((x) => x.action));
});

test("disabled → idle", () => {
  const s = createVadState();
  const x = stepVad(s, { nowMs: 0, energyDb: -20, inVocalSection: true, playing: true, enabled: false });
  assert.equal(x.phase, "idle");
});

test("bandEnergyDb averages the voice band only", () => {
  const n = 1024, sr = 48000, fft = 2048;
  const d = new Float32Array(n).fill(-100);
  for (let i = 0; i < n; i++) if (i * sr / fft > 5000) d[i] = -10; // loud only above voice band
  assert.ok(bandEnergyDb(d, sr, fft) < -90);
  d[Math.round(1000 / (sr / fft))] = -20;                         // one loud bin at 1 kHz
  assert.ok(bandEnergyDb(d, sr, fft) > -60);
});

test("inSections", () => {
  const secs = [[1, 2], [5, 8], [10, 11]];
  assert.ok(inSections(secs, 1.5) && inSections(secs, 8) && inSections(secs, 10));
  assert.ok(!inSections(secs, 3) && !inSections(secs, 0) && !inSections(secs, 12) && !inSections([], 1));
});

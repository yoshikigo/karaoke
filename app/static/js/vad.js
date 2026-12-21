// Microphone glue around vad-core: getUserMedia → AnalyserNode → stepVad every 50 ms.
import { bandEnergyDb, createVadState, stepVad, resetVad, inSections, SENSITIVITY_DB } from "./vad-core.js";

export class AutoStop {
  /**
   * @param {AudioContext} ctx shared audio context
   * @param {{getTime:()=>number, isPlaying:()=>boolean, sections:()=>number[][], onUpdate:(s)=>void, onAction:(a)=>void}} hooks
   */
  constructor(ctx, hooks, opts = {}) {
    this.ctx = ctx;
    this.hooks = hooks;
    this.opts = opts;
    this.state = createVadState(this._vadOpts(opts));
    this.enabled = false;
    this.status = "off"; // off | starting | on | denied | unsupported
    this.timer = null;
    this.stream = null;
    this.analyser = null;
    this.buf = null;
  }

  _vadOpts(o) {
    return {
      silenceSec: Number(o.silenceSec) || 10,
      countdownSec: Number(o.countdownSec) || 5,
      stopSec: Number(o.stopSec) || 60,
      onsetDb: SENSITIVITY_DB[o.sensitivity] ?? 8,
    };
  }

  configure(opts) {
    this.opts = { ...this.opts, ...opts };
    Object.assign(this.state.opts, this._vadOpts(this.opts));
  }

  async enable() {
    if (this.enabled) return this.status;
    if (!navigator.mediaDevices?.getUserMedia || !window.isSecureContext) {
      this.status = "unsupported";
      this.hooks.onUpdate?.({ phase: "idle", status: this.status });
      return this.status;
    }
    this.status = "starting";
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: false, channelCount: 1 },
      });
    } catch (e) {
      this.status = "denied";
      this.hooks.onUpdate?.({ phase: "idle", status: this.status });
      return this.status;
    }
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.analyser = this.ctx.createAnalyser();
    this.analyser.fftSize = 2048;
    this.analyser.smoothingTimeConstant = 0.5;
    src.connect(this.analyser); // never connected to destination → no feedback
    this.buf = new Float32Array(this.analyser.frequencyBinCount);
    resetVad(this.state);
    this.enabled = true;
    this.status = "on";
    this.timer = setInterval(() => this._tick(), 50);
    return this.status;
  }

  disable() {
    this.enabled = false;
    clearInterval(this.timer);
    this.timer = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.analyser = null;
    this.status = "off";
    stepVad(this.state, { nowMs: performance.now(), energyDb: -120, inVocalSection: false, playing: false, enabled: false });
    this.hooks.onUpdate?.({ phase: "idle", status: this.status });
  }

  /** Call when a new song starts or the user seeks far: recalibrate. */
  recalibrate() { resetVad(this.state); }

  _tick() {
    if (!this.analyser) return;
    this.analyser.getFloatFrequencyData(this.buf);
    const energyDb = bandEnergyDb(this.buf, this.ctx.sampleRate, this.analyser.fftSize);
    const t = this.hooks.getTime();
    const s = stepVad(this.state, {
      nowMs: performance.now(), energyDb, playing: this.hooks.isPlaying(),
      inVocalSection: inSections(this.hooks.sections(), t),
    });
    s.status = this.status;
    s.energyDb = energyDb;
    this.hooks.onUpdate?.(s);
    if (s.action) this.hooks.onAction?.(s.action);
  }
}

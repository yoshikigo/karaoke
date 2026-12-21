// Dual-stem player: instrumental <audio> is the master clock, vocals <audio> follows it.
// Guide-vocal volume is a GainNode; transposition swaps both sources to pre-rendered files.
import { api, waitJob } from "./api.js";

function once(elm, ev) {
  return new Promise((res, rej) => {
    const ok = () => { cleanup(); res(); };
    const bad = () => { cleanup(); rej(new Error(`音檔載入失敗（${ev}）`)); };
    const cleanup = () => { elm.removeEventListener(ev, ok); elm.removeEventListener("error", bad); };
    elm.addEventListener(ev, ok, { once: true });
    elm.addEventListener("error", bad, { once: true });
  });
}

export class Engine extends EventTarget {
  constructor(videoId) {
    super();
    this.vid = videoId;
    this.semitone = 0;
    this.guide = 0;
    this.ctx = null;
    this.instr = new Audio();
    this.voc = new Audio();
    for (const a of [this.instr, this.voc]) a.preload = "auto";
    this.instr.addEventListener("ended", () => this.dispatchEvent(new Event("ended")));
    this.instr.addEventListener("play", () => this.dispatchEvent(new Event("statechange")));
    this.instr.addEventListener("pause", () => this.dispatchEvent(new Event("statechange")));
    this.instr.addEventListener("waiting", () => this.voc.pause());
    this.instr.addEventListener("playing", () => { if (!this.instr.paused) this._playVoc(); });
    this._syncTimer = null;
    this.switching = false;
  }

  /** Must be called from a user gesture on iOS/Safari. */
  async unlock() {
    if (!this.ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      this.ctx = new AC({ latencyHint: "playback" });
      const si = this.ctx.createMediaElementSource(this.instr);
      const sv = this.ctx.createMediaElementSource(this.voc);
      this.gInstr = this.ctx.createGain();
      this.gVoc = this.ctx.createGain();
      this.gVoc.gain.value = this.guide;
      this.voc.volume = 1; // volume is now controlled by the gain node (avoid guide² attenuation)
      si.connect(this.gInstr).connect(this.ctx.destination);
      sv.connect(this.gVoc).connect(this.ctx.destination);
    }
    if (this.ctx.state === "suspended") await this.ctx.resume();
    return this.ctx;
  }

  url(stem, n = this.semitone) { return `/api/songs/${this.vid}/audio/${stem}?semitone=${n}`; }

  async load(semitone = 0) {
    this.semitone = semitone;
    this.instr.src = this.url("no_vocals");
    this.voc.src = this.url("vocals");
    await Promise.all([once(this.instr, "canplay"), once(this.voc, "canplay")]);
    this.dispatchEvent(new Event("loaded"));
  }

  get duration() { return this.instr.duration || 0; }
  get time() { return this.instr.currentTime || 0; }
  get playing() { return !this.instr.paused && !this.instr.ended; }

  async play() {
    await this.unlock();
    await this.instr.play();
    this._playVoc();
    this._startSync();
  }

  _playVoc() {
    this.voc.currentTime = this.instr.currentTime;
    this.voc.playbackRate = 1;
    this.voc.play().catch(() => {});
  }

  pause() {
    this.instr.pause();
    this.voc.pause();
    this._stopSync();
  }

  toggle() { return this.playing ? this.pause() : this.play(); }

  seek(t) {
    t = Math.max(0, Math.min(t, (this.duration || t) - 0.05));
    this.instr.currentTime = t;
    this.voc.currentTime = t;
    this.dispatchEvent(new CustomEvent("seeked", { detail: t }));
  }

  setGuideVolume(v01) {
    this.guide = Math.max(0, Math.min(1, v01));
    if (this.gVoc) this.gVoc.gain.setTargetAtTime(this.guide, this.ctx.currentTime, 0.03);
    else this.voc.volume = this.guide;
  }

  /** Change key. Renders on the server if needed (keeps playing the current key meanwhile). */
  async setSemitone(n, onProgress) {
    n = Math.max(-6, Math.min(6, Math.round(n)));
    if (n === this.semitone || this.switching) return this.semitone;
    this.switching = true;
    try {
      if (n !== 0) {
        const r = await api(`/api/songs/${this.vid}/render`, { method: "POST", body: { semitone: n } });
        if (r.job_id && r.state !== "done") await waitJob(r.job_id, onProgress, { interval: 700 });
      }
      const t = this.time, was = this.playing;
      this.pause();
      this.semitone = n;
      this.instr.src = this.url("no_vocals", n);
      this.voc.src = this.url("vocals", n);
      await Promise.all([once(this.instr, "canplay"), once(this.voc, "canplay")]);
      this.seek(t);
      if (was) await this.play();
      this.dispatchEvent(new Event("keychange"));
      return n;
    } finally {
      this.switching = false;
    }
  }

  _startSync() {
    if (this._syncTimer) return;
    this._syncTimer = setInterval(() => {
      if (!this.playing || this.voc.paused) return;
      const d = this.voc.currentTime - this.instr.currentTime;
      const ad = Math.abs(d);
      if (ad > 0.08) { this.voc.currentTime = this.instr.currentTime; this.voc.playbackRate = 1; }
      else if (ad > 0.02) this.voc.playbackRate = d > 0 ? 0.99 : 1.01;
      else if (this.voc.playbackRate !== 1) this.voc.playbackRate = 1;
    }, 250);
  }

  _stopSync() { clearInterval(this._syncTimer); this._syncTimer = null; }

  destroy() {
    this.pause();
    this.instr.removeAttribute("src");
    this.voc.removeAttribute("src");
    this.ctx?.close();
  }
}

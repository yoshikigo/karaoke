import { attachChords, activeIndex } from "./chords.js";

// Renders previous / current / next lyric lines with per-word wipe and an optional romanization row.

export function findLine(lines, t) {
  // index of the last line whose start <= t, or -1
  let lo = 0, hi = lines.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid].start <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}

export function wordProgress(w, t) {
  if (t <= w.s) return 0;
  if (t >= w.e) return 1;
  return (t - w.s) / Math.max(0.001, w.e - w.s);
}

export class LyricsView {
  constructor(root) {
    this.root = root;
    this.lines = [];
    this.key = null;
    this.curWords = [];
    this.romanOn = true;
    this.chords = null;      // { at, changes, off, fmt } when the guitar chords are shown
    this.curChords = [];
    this.root.replaceChildren();
    this.prevEl = this._row("ln prev");
    this.curEl = this._row("ln cur");
    this.nextEl = this._row("ln next");
  }

  _row(cls) { const d = document.createElement("div"); d.className = cls; this.root.appendChild(d); return d; }

  setLyrics(doc) {
    this.lines = (doc && doc.lines) || [];
    this.key = null;
    if (this.chords) this.chords.at = attachChords(this.lines, this.chords.changes, this.chords.off);
    this.setRoman(doc ? doc.romanize !== false && this.romanOn : this.romanOn);
  }

  /** Show chords above the words; changes are in audio time, off = lyric offset (s), fmt(change) → label. */
  setChords(changes, off, fmt) {
    this.chords = changes ? { at: attachChords(this.lines, changes, off), changes, off, fmt } : null;
    this.root.classList.toggle("withchords", !!changes);
    this.key = null;
  }

  setRoman(on) { this.romanOn = on; this.root.classList.toggle("noroman", !on); }

  idle(text) {
    this.key = "idle:" + text;
    this.prevEl.replaceChildren();
    this.nextEl.replaceChildren();
    const d = document.createElement("div"); d.className = "idle"; d.textContent = text;
    this.curEl.replaceChildren(d);
    this.curWords = [];
  }

  _lineNode(line) {
    const wrap = document.createElement("div");
    wrap.className = "words";
    const spans = [];
    const chordSpans = [];
    const li = this.chords ? this.lines.indexOf(line) : -1;
    const per = li >= 0 ? this.chords.at.lines[li] : [];
    const words = line.words && line.words.length ? line.words : [{ s: line.start, e: line.end, t: line.text, r: line.roman || "" }];
    words.forEach((w, i) => {
      const span = document.createElement("span");
      span.className = "w";
      const r = document.createElement("span"); r.className = "r"; r.textContent = w.r || " ";
      const tt = document.createElement("span"); tt.className = "t"; tt.textContent = w.t;
      if (this.chords) {
        const here = per.filter((x) => x.w === i);
        const c = document.createElement("span"); c.className = "c";
        c.textContent = here.length ? here.map((x) => this.chords.fmt(x.c)).join(" ") : " ";
        if (here.length) chordSpans.push([c, here[here.length - 1].c.t + this.chords.off]);
        span.append(c);
      }
      span.append(r, tt);
      wrap.appendChild(span);
      spans.push([span, w]);
      // keep visible gaps between space-separated words (latin, hangul)
      const nxt = words[i + 1];
      if (nxt && /[A-Za-z0-9À-ɏ가-힯Ѐ-ӿ]$/.test(w.t) && /^[A-Za-z0-9À-ɏ가-힯Ѐ-ӿ]/.test(nxt.t)) {
        const sp = document.createElement("span"); sp.className = "w sp"; wrap.appendChild(sp);
      }
    });
    return { node: wrap, spans, chordSpans };
  }

  _dots(t, nextStart) {
    const d = document.createElement("div");
    d.className = "dots";
    const left = nextStart - t;
    for (let i = 3; i >= 1; i--) {
      const dot = document.createElement("i"); dot.textContent = "●";
      if (left <= i) dot.classList.add("on");
      d.appendChild(dot);
    }
    return d;
  }

  /** t = display time (audio time + offset) */
  update(t) {
    const L = this.lines;
    if (!L.length) { if (this.key !== "empty") this.idle("（這首歌沒有歌詞，可以在編輯頁補上）"); this.key = "empty"; return; }
    const i = findLine(L, t);
    const cur = i >= 0 && t < L[i].end + 0.25 ? L[i] : null;
    let key, prev, main, next, dotsFor = null;
    if (cur) { prev = L[i - 1]; main = cur; next = L[i + 1]; key = `c${i}`; }
    else {
      const up = L[i + 1];
      prev = i >= 0 ? L[i] : null;
      if (!up) { key = "end"; }
      else {
        const gapStart = i >= 0 ? L[i].end : 0;
        if (up.start - gapStart > 4 && up.start - t > 0) { dotsFor = up; next = up; key = `g${i}`; }
        else { main = up; next = L[i + 2]; key = `u${i + 1}`; }
      }
    }
    if (key !== this.key) {
      this.key = key;
      this.prevEl.replaceChildren(prev ? this._lineNode(prev).node : "");
      this.nextEl.replaceChildren(next ? this._lineNode(next).node : "");
      if (main) {
        const { node, spans, chordSpans } = this._lineNode(main);
        this.curEl.replaceChildren(node);
        if (this._lastMain && this._lastMain !== main && this._lastMain.end <= main.start + 0.5) {
          this.curEl.classList.remove("rise"); void this.curEl.offsetWidth; this.curEl.classList.add("rise");
        }
        this._lastMain = main;
        this.curWords = main === cur ? spans : [];
        this.curChords = chordSpans;
      } else {
        this.curEl.replaceChildren();
        this.curWords = [];
        this.curChords = [];
      }
      this._dotsKey = null;
    }
    if (dotsFor) {
      let label = "";
      if (this.chords) {
        const a = activeIndex(this.chords.changes, t - this.chords.off);
        if (a >= 0 && this.chords.changes[a].r !== null) label = this.chords.fmt(this.chords.changes[a]);
      }
      const k = `${Math.ceil(dotsFor.start - t)}|${label}`;
      if (k !== this._dotsKey) {
        this._dotsKey = k;
        const d = this._dots(t, dotsFor.start);
        if (label) { const g = document.createElement("div"); g.className = "gapchord"; g.textContent = label; d.prepend(g, document.createElement("br")); }
        this.curEl.replaceChildren(d);
      }
      return;
    }
    for (const [span, w] of this.curWords) span.style.setProperty("--p", wordProgress(w, t).toFixed(3));
    let now = null;
    for (const [c, ct] of this.curChords) if (ct <= t + 0.05) now = c;
    for (const [c] of this.curChords) c.classList.toggle("now", c === now);
  }
}

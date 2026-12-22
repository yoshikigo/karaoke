// 吉他譜 helpers: chord names, transposition, capo suggestion, attaching chords to lyric words, fingering diagrams.

export const SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
export const FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"];
const LETTER = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };

export const INTERVALS = {
  "": [0, 4, 7], m: [0, 3, 7], 7: [0, 4, 7, 10], m7: [0, 3, 7, 10], maj7: [0, 4, 7, 11], sus4: [0, 5, 7],
  sus2: [0, 2, 7], "7sus4": [0, 5, 7, 10], dim: [0, 3, 6], dim7: [0, 3, 6, 9], m7b5: [0, 3, 6, 10], aug: [0, 4, 8],
  6: [0, 4, 7, 9], m6: [0, 3, 7, 9], add9: [0, 2, 4, 7], 9: [0, 2, 4, 7, 10], m9: [0, 2, 3, 7, 10], mmaj7: [0, 3, 7, 11],
};
const SIMPLE = { 7: "", maj7: "", 6: "", add9: "", 9: "", m7: "m", m6: "m", m9: "m", mmaj7: "m", "7sus4": "sus4",
  sus2: "", dim7: "dim", m7b5: "dim" };
const SHOW_Q = { mmaj7: "m(maj7)" };

const mod = (n) => ((n % 12) + 12) % 12;

/** Flats for keys that are written with flats (F, B♭, E♭, A♭, D♭ major; Dm, Gm, Cm, Fm, B♭m, E♭m). */
export function useFlats(key) {
  if (!key) return false;
  return key.mode === "min" ? [2, 7, 0, 5, 10, 3].includes(key.root) : [5, 10, 3, 8, 1].includes(key.root);
}

export function shiftKey(key, n) { return key ? { root: mod(key.root + n), mode: key.mode } : null; }

export function keyName(key) {
  if (!key) return "";
  return (useFlats(key) ? FLAT : SHARP)[key.root] + (key.mode === "min" ? "m" : "");
}

export function quality(q, simple) { return simple && q in SIMPLE ? SIMPLE[q] : q; }

/** Display name of a chord change transposed by n semitones. */
export function chordName(c, n = 0, { flats = false, simple = false } = {}) {
  if (c.r === null || c.r === undefined) return "N.C.";
  const names = flats ? FLAT : SHARP;
  const q = quality(c.q || "", simple);
  let s = names[mod(c.r + n)] + (SHOW_Q[q] ?? q);
  if (!simple && c.b !== undefined && c.b !== null && c.b !== c.r) s += "/" + names[mod(c.b + n)];
  return s;
}

/** "F#m7", "Bb", "G/B", "N.C." → {r, q, b?}; null when unrecognised. */
export function parseChord(str) {
  const s = String(str || "").trim().replace(/♯/g, "#").replace(/♭/g, "b").replace(/\s+/g, "");
  if (/^(n\.?c\.?|n)$/i.test(s)) return { r: null, q: "" };
  const m = s.match(/^([A-Ga-g])([#b]?)([^/]*)(?:\/([A-Ga-g])([#b]?))?$/);
  if (!m) return null;
  const pc = (l, acc) => mod(LETTER[l.toUpperCase()] + (acc === "#" ? 1 : acc === "b" ? -1 : 0));
  let q = m[3].replace(/^(maj|M)$/, "").replace(/^min/, "m").replace(/^-/, "m").replace(/^M7$/, "maj7")
    .replace(/^m\(maj7\)$/, "mmaj7").replace(/^°7$/, "dim7").replace(/^°$/, "dim").replace(/^ø7?$/, "m7b5")
    .replace(/^\+$/, "aug").replace(/^sus$/, "sus4");
  if (!(q in INTERVALS)) return null;
  const out = { r: pc(m[1], m[2]), q };
  if (m[4]) { const b = pc(m[4], m[5]); if (b !== out.r) out.b = b; }
  return out;
}

// ---------------------------------------------------------------- capo
const EASY = new Set(["0:", "2:", "4:", "7:", "9:", "9:m", "4:m", "2:m", "0:7", "2:7", "4:7", "7:7", "9:7", "11:7",
  "9:m7", "4:m7", "2:m7", "0:maj7", "5:maj7", "2:sus4", "9:sus4", "4:sus4", "2:sus2", "9:sus2", "0:add9"]);

/** Best capo (0–7) for sounding chords in `changes` shifted by n: most open shapes, low capo preferred. */
export function suggestCapo(changes, n = 0, duration = 0, simple = false) {
  const seg = segments(changes, duration).filter((x) => x.c.r !== null);
  const total = seg.reduce((a, x) => a + x.d, 0) || 1;
  let best = { capo: 0, score: -1 };
  for (let capo = 0; capo <= 7; capo++) {
    let ok = 0;
    for (const { c, d } of seg) if (EASY.has(`${mod(c.r + n - capo)}:${quality(c.q || "", simple)}`)) ok += d;
    const score = ok / total - capo * 0.015;
    if (score > best.score + 1e-9) best = { capo, score };
  }
  return best.capo;
}

function segments(changes, duration) {
  return changes.map((c, i) => ({ c, d: Math.max(0, (changes[i + 1] ? changes[i + 1].t : duration || c.t + 2) - c.t) }));
}

/** Index of the change active at audio time t (−1 before the first one). */
export function activeIndex(changes, t) {
  let lo = 0, hi = changes.length - 1, ans = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (changes[m].t <= t) { ans = m; lo = m + 1; } else hi = m - 1; }
  return ans;
}

// ---------------------------------------------------------------- attach to lyrics
/**
 * Place chord changes on lyric words. `off` = seconds added to audio time to get lyric time.
 * Returns { lines: [[{w, c, i, carry}]] per lyric line, gaps: [[{c, i}]] before line k (k = lines.length → outro) }.
 */
export function attachChords(lines, changes, off = 0) {
  const per = lines.map(() => []);
  const gaps = Array.from({ length: lines.length + 1 }, () => []);
  const words = (ln) => (ln.words && ln.words.length ? ln.words : [{ s: ln.start, e: ln.end, t: ln.text }]);
  let li = -1;
  changes.forEach((c, i) => {
    const t = c.t + off;
    while (li + 1 < lines.length && lines[li + 1].start - 0.35 <= t) li++;
    const ln = lines[li];
    if (ln && t < ln.end + 0.6) {
      const ws = words(ln);
      let w = 0;
      for (let k = 0; k < ws.length; k++) if (ws[k].s <= t + 0.15) w = k;
      per[li].push({ w, c, i });
    } else if (c.r !== null) {
      const g = gaps[li + 1];
      const last = g[g.length - 1];
      if (!last || last.c.r !== c.r || last.c.q !== c.q || last.c.b !== c.b) g.push({ c, i });
    }
  });
  lines.forEach((ln, k) => {
    if (per[k].some((x) => x.w === 0)) return;
    const a = activeIndex(changes, ln.start - off + 0.15);
    if (a >= 0 && changes[a].r !== null) per[k].unshift({ w: 0, c: changes[a], i: a, carry: true });
  });
  return { lines: per, gaps };
}

// ---------------------------------------------------------------- fingering diagrams
// strings low E → high E; "x" muted. Open shapes keyed "root:quality".
const OPEN = {
  "0:": "x32010", "0:7": "x32310", "0:maj7": "x32000", "0:add9": "x32030", "2:": "xx0232", "2:m": "xx0231",
  "2:7": "xx0212", "2:m7": "xx0211", "2:maj7": "xx0222", "2:sus4": "xx0233", "2:sus2": "xx0230", "4:": "022100",
  "4:m": "022000", "4:7": "020100", "4:m7": "022030", "4:maj7": "021100", "4:sus4": "022200", "5:maj7": "xx3210",
  "7:": "320003", "7:7": "320001", "7:maj7": "320002", "9:": "x02220", "9:m": "x02210", "9:7": "x02020",
  "9:m7": "x02010", "9:maj7": "x02120", "9:sus4": "x02230", "9:sus2": "x02200", "11:7": "x21202", "4:7sus4": "020200",
  "9:7sus4": "x02030", "9:m6": "x02212", "4:m6": "022020", "2:6": "xx0202", "7:6": "320000",
};
// movable shapes, frets relative to the barre fret; E form = root on the 6th string, A form = 5th string
const E_FORM = { "": [0, 2, 2, 1, 0, 0], m: [0, 2, 2, 0, 0, 0], 7: [0, 2, 0, 1, 0, 0], m7: [0, 2, 0, 0, 0, 0],
  maj7: [0, null, 1, 1, 0, null], sus4: [0, 2, 2, 2, 0, 0], "7sus4": [0, 2, 0, 2, 0, 0], m6: [0, 2, 2, 0, 2, 0] };
const A_FORM = { "": [null, 0, 2, 2, 2, 0], m: [null, 0, 2, 2, 1, 0], 7: [null, 0, 2, 0, 2, 0], m7: [null, 0, 2, 0, 1, 0],
  maj7: [null, 0, 2, 1, 2, 0], sus4: [null, 0, 2, 2, 3, 0], sus2: [null, 0, 2, 2, 0, 0], "7sus4": [null, 0, 2, 0, 3, 0],
  dim: [null, 0, 1, 2, 1, null], m7b5: [null, 0, 1, 0, 1, null], dim7: [null, 0, 1, -1, 1, null],
  aug: [null, 0, 3, 2, 2, null], 6: [null, 0, 2, 2, 2, 2], m6: [null, 0, 2, 2, 1, 2], mmaj7: [null, 0, 2, 1, 1, 0],
  9: [null, 0, -1, 0, 0, 0], add9: [null, 0, 2, 4, 2, 0], m9: [null, 0, -2, 0, 0, 0] };
export const TUNING = [4, 9, 2, 7, 11, 4];

/** Frets per string (null = muted) and the barre fret, for a chord shape {r, q} (already capo-adjusted). */
export function fingering(r, q) {
  const open = OPEN[`${r}:${q}`];
  if (open) return { frets: [...open].map((x) => (x === "x" ? null : Number(x))), barre: 0 };
  const opts = [];
  for (const [form, base] of [[E_FORM, 4], [A_FORM, 9]]) {
    const rel = form[q];
    if (!rel) continue;
    let f = mod(r - base);
    if (f + Math.min(...rel.filter((x) => x !== null)) < 0) f += 12;
    opts.push({ frets: rel.map((x) => (x === null ? null : x + f)), barre: f });
  }
  opts.sort((a, b) => a.barre - b.barre);
  return opts[0] || null;
}

/** Small SVG chord box. */
export function diagramSVG(name, fg) {
  const W = 80, H = 104, x0 = 14, y0 = 26, dx = 10.4, dy = 14, rows = 5;
  const fretted = fg ? fg.frets.filter((x) => x) : [];
  const hi = fretted.length ? Math.max(...fretted) : 0;
  const start = hi <= 4 ? 1 : Math.min(...fretted);
  const esc = (s) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
  let s = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc(name)}">`;
  s += `<text x="${W / 2}" y="13" text-anchor="middle" class="cn">${esc(name)}</text>`;
  if (!fg) return s + `<text x="${W / 2}" y="60" text-anchor="middle" class="cm">—</text></svg>`;
  for (let i = 0; i < 6; i++) s += `<line x1="${x0 + i * dx}" y1="${y0}" x2="${x0 + i * dx}" y2="${y0 + rows * dy}"/>`;
  for (let j = 0; j <= rows; j++) s += `<line x1="${x0}" y1="${y0 + j * dy}" x2="${x0 + 5 * dx}" y2="${y0 + j * dy}"${j === 0 && start === 1 ? ' class="nut"' : ""}/>`;
  if (start > 1) s += `<text x="${x0 - 3}" y="${y0 + dy * 0.7}" text-anchor="end" class="fr">${start}</text>`;
  if (fg.barre >= start && fg.barre > 0) {
    const on = fg.frets.map((f, i) => (f === fg.barre ? i : -1)).filter((i) => i >= 0);
    if (on.length >= 2) {
      const a = Math.min(...on), b = Math.max(...on), y = y0 + (fg.barre - start + 0.5) * dy;
      s += `<rect x="${x0 + a * dx - 4}" y="${y - 4}" width="${(b - a) * dx + 8}" height="8" rx="4" class="dot"/>`;
    }
  }
  fg.frets.forEach((f, i) => {
    const x = x0 + i * dx;
    if (f === null) s += `<text x="${x}" y="${y0 - 4}" text-anchor="middle" class="mk">×</text>`;
    else if (f === 0) s += `<circle cx="${x}" cy="${y0 - 7}" r="3" class="open"/>`;
    else s += `<circle cx="${x}" cy="${y0 + (f - start + 0.5) * dy}" r="4" class="dot"/>`;
  });
  return s + "</svg>";
}

/** Collapse repeats for display: [a b c d a b c d a b c d e] → [{items:[a b c d], times:3}, {items:[e], times:1}]. */
export function compressRepeats(items, same = (a, b) => a === b, maxLen = 8) {
  const out = [];
  let i = 0;
  while (i < items.length) {
    let best = { len: 1, times: 1 };
    for (let len = 1; len <= maxLen && i + len * 2 <= items.length; len++) {
      let times = 1;
      while (i + (times + 1) * len <= items.length &&
             items.slice(i + times * len, i + (times + 1) * len).every((x, k) => same(x, items[i + k]))) times++;
      if (times > 1 && len * times > best.len * best.times) best = { len, times };
    }
    out.push({ items: items.slice(i, i + best.len), times: best.times });
    i += best.len * best.times;
  }
  return out;
}

// ---------------------------------------------------------------- export
const wide = (ch) => /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6]/.test(ch);
export const textWidth = (s) => [...s].reduce((a, ch) => a + (wide(ch) ? 2 : 1), 0);
const needsSpace = (a, b) => /[A-Za-z0-9À-ɏ가-힯Ѐ-ӿ'’]$/.test(a) && /^[A-Za-z0-9À-ɏ가-힯Ѐ-ӿ]/.test(b);
const wordsOf = (ln) => (ln.words && ln.words.length ? ln.words : [{ s: ln.start, e: ln.end, t: ln.text }]);

function gapText(items, fmt) {
  return compressRepeats(items.map((x) => fmt(x.c))).map((g) =>
    (g.times > 1 ? `| ${g.items.join(" ")} | x${g.times}` : g.items.join(" "))).join("  ");
}

/** Plain-text sheet: chord row above each lyric row, aligned for a monospace font (CJK = 2 columns). */
export function sheetText(lines, at, fmt, head = []) {
  const out = [...head, ""];
  const tag = (k) => (k === 0 ? "前奏" : k === lines.length ? "尾奏" : "間奏");
  lines.forEach((ln, k) => {
    if (at.gaps[k].length) out.push(`[${tag(k)}] ${gapText(at.gaps[k], fmt)}`, "");
    const ws = wordsOf(ln);
    let text = "", chordRow = "";
    ws.forEach((w, i) => {
      const labels = at.lines[k].filter((x) => x.w === i).map((x) => fmt(x.c));
      if (labels.length) {
        const col = textWidth(text);
        const cur = textWidth(chordRow);
        if (cur > col) text += " ".repeat(cur - col);          // two chords would collide: spread the lyric
        chordRow += " ".repeat(Math.max(0, textWidth(text) - textWidth(chordRow))) + labels.join(" ") + " ";
      }
      text += w.t + (ws[i + 1] && needsSpace(w.t, ws[i + 1].t) ? " " : "");
    });
    if (chordRow.trim()) out.push(chordRow.trimEnd());
    out.push(text.trimEnd(), "");
  });
  if (at.gaps[lines.length].length) out.push(`[${tag(lines.length)}] ${gapText(at.gaps[lines.length], fmt)}`, "");
  return out.join("\n").replace(/\n{3,}/g, "\n\n").trimEnd() + "\n";
}

/** ChordPro (.cho) for OnSong / SongbookPro / Ultimate Guitar-style apps. */
export function chordPro(lines, at, fmt, meta = {}) {
  const out = [];
  if (meta.title) out.push(`{title: ${meta.title}}`);
  if (meta.artist) out.push(`{artist: ${meta.artist}}`);
  if (meta.key) out.push(`{key: ${meta.key}}`);
  if (meta.capo) out.push(`{capo: ${meta.capo}}`);
  out.push("");
  const gap = (k) => {
    if (!at.gaps[k].length) return;
    out.push(`{comment: ${k === 0 ? "前奏" : k === lines.length ? "尾奏" : "間奏"}}`,
      compressRepeats(at.gaps[k].map((x) => fmt(x.c))).map((g) =>
        g.items.map((c) => `[${c}]`).join(" ") + (g.times > 1 ? ` x${g.times}` : "")).join("  "), "");
  };
  lines.forEach((ln, k) => {
    gap(k);
    const ws = wordsOf(ln);
    out.push(ws.map((w, i) => at.lines[k].filter((x) => x.w === i).map((x) => `[${fmt(x.c)}]`).join("") + w.t +
      (ws[i + 1] && needsSpace(w.t, ws[i + 1].t) ? " " : "")).join(""));
  });
  gap(lines.length);
  return out.join("\n").trimEnd() + "\n";
}

/** Build a downloadable sheet. shift = sounding transposition, capo = capo fret; returns { name, text }. */
export function exportSheet(format, { song = {}, vid = "", lyrics = null, doc, shift = 0, capo = 0, simple = false }) {
  const lines = (lyrics && lyrics.lines) || [];
  const off = ((lyrics && lyrics.offset_ms) || 0) / 1000;
  const n = shift - capo;
  const at = attachChords(lines, doc.changes, off);
  const fmt = (c) => chordName(c, n, { flats: useFlats(shiftKey(doc.key, n)), simple });
  const keyTxt = keyName(shiftKey(doc.key, shift));
  const base = `${(song.title || vid).replace(/[\\/:*?"<>|\x00-\x1f]+/g, " ").trim().slice(0, 70)}（吉他譜 ${keyTxt}${capo ? ` Capo${capo}` : ""}）`;
  if (format === "cho") {
    return { name: `${base}.cho`, text: chordPro(lines, at, fmt, { title: song.title, artist: song.artist, key: keyName(shiftKey(doc.key, n)), capo }) };
  }
  const head = [song.title || vid, song.artist, `Key：${keyTxt}${capo ? `　Capo ${capo}（彈 ${keyName(shiftKey(doc.key, n))} 調指法）` : ""}`].filter(Boolean);
  return { name: `${base}.txt`, text: sheetText(lines, at, fmt, head) };
}

import { api, toast, el, waitJob } from "./api.js";
import { attachChords, chordName, parseChord, suggestCapo, useFlats, shiftKey, keyName, fingering, diagramSVG, quality, compressRepeats, sheetText, chordPro } from "./chords.js";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const vid = params.get("v");
if (!vid || !/^[A-Za-z0-9_-]{11}$/.test(vid)) location.href = "/";

const PREF = "karaoke.sheet";
let prefs = { simple: false, diag: true, font: 1, songs: {} };
try { prefs = { ...prefs, ...JSON.parse(localStorage.getItem(PREF) || "{}") }; } catch (_) { /* storage blocked */ }
const save = () => { try { localStorage.setItem(PREF, JSON.stringify(prefs)); } catch (_) { /* ignore */ } };
const sp = prefs.songs[vid] || (prefs.songs[vid] = {});

let song = null, lyrics = null, doc = null;
let shift = params.has("key") ? Math.max(-6, Math.min(6, parseInt(params.get("key"), 10) || 0)) : sp.shift || 0;
let capo = null;
let editing = false, dirty = false;

const mod = (n) => ((n % 12) + 12) % 12;
const off = () => ((lyrics && lyrics.offset_ms) || 0) / 1000;
const shapeShift = () => shift - capo;
const opts = () => ({ flats: useFlats(shiftKey(doc.key, shapeShift())), simple: prefs.simple && !editing });
const name = (c) => chordName(c, shapeShift(), opts());

// ---------------------------------------------------------------- load
async function load() {
  song = await api(`/api/songs/${vid}`);
  $("title").textContent = song.title || vid;
  document.title = `吉他譜 · ${song.title || vid}`;
  $("singlink").href = `/player?v=${vid}`;
  lyrics = await api(`/api/songs/${vid}/lyrics`).catch(() => null);
  let r = await api(`/api/songs/${vid}/chords`);
  if (!r.chords) {
    $("status").textContent = "正在辨識和弦（約 10–40 秒）…";
    try {
      const j = r.job || await api(`/api/songs/${vid}/chords`, { method: "POST", body: {} });
      if (j.id || j.job_id) await waitJob(j.id || j.job_id, (x) => { $("status").textContent = `正在辨識和弦… ${x.state === "queued" ? "排隊中" : `${x.progress || 0}%`}`; });
    } catch (e) { $("status").textContent = `和弦辨識失敗：${e.message}`; return; }
    r = await api(`/api/songs/${vid}/chords`);
  }
  doc = r.chords;
  $("restore").classList.toggle("hidden", !r.has_auto);
  if (capo === null) capo = sp.capo ?? suggestCapo(doc.changes, shift, doc.duration, prefs.simple);
  render();
}

// ---------------------------------------------------------------- render
function render() {
  if (!doc) return;
  document.documentElement.style.setProperty("--sheet-scale", prefs.font);
  $("tval").textContent = shift > 0 ? `+${shift}` : String(shift);
  $("capo").replaceChildren(...Array.from({ length: 10 }, (_, i) => el("option", { value: i, text: i ? `${i}` : "不夾", selected: i === capo })));
  const best = suggestCapo(doc.changes, shift, doc.duration, prefs.simple);
  $("capobest").textContent = `建議 ${best ? `Capo ${best}` : "不夾"}`;
  $("capobest").classList.toggle("hidden", best === capo);
  $("simple").checked = prefs.simple; $("simple").disabled = editing;
  $("diag").checked = prefs.diag;
  const sounding = shiftKey(doc.key, shift), shape = shiftKey(doc.key, shapeShift());
  const parts = [`原調 ${keyName(doc.key)}`];
  if (shift) parts.push(`移調後 ${keyName(sounding)}`);
  if (capo) parts.push(`Capo ${capo}，用 ${keyName(shape)} 調的指法`);
  parts.push(doc.source === "edited" ? "已手動修改" : "自動辨識");
  $("meta").textContent = [song.artist, ...parts].filter(Boolean).join(" · ");
  $("status").textContent = "";
  renderDiagrams();
  renderSheet();
}

function renderDiagrams() {
  const box = $("diagrams");
  box.classList.toggle("hidden", !prefs.diag);
  if (!prefs.diag) return;
  const seen = new Map();
  for (const c of doc.changes) {
    if (c.r === null) continue;
    const r = mod(c.r + shapeShift()), q = quality(c.q || "", prefs.simple && !editing);
    const k = name(c).split("/")[0];
    if (!seen.has(k)) seen.set(k, fingering(r, q));
  }
  box.innerHTML = [...seen].map(([n, fg]) => `<div class="cd">${diagramSVG(n, fg)}</div>`).join("");
}

function chordEl(x) {
  return el("span", { class: `sc${x.carry ? " carry" : ""}`, "data-i": x.i, "data-carry": x.carry ? "1" : null, text: name(x.c) });
}

function renderSheet() {
  const lines = (lyrics && lyrics.lines) || [];
  const box = $("sheet");
  if (!lines.length) {
    box.replaceChildren(gapRow("和弦", doc.changes.filter((c) => c.r !== null).map((c, i) => ({ c, i }))));
    return;
  }
  const at = attachChords(lines, doc.changes, off());
  const rows = [];
  lines.forEach((ln, k) => {
    if (at.gaps[k].length) rows.push(gapRow(k === 0 ? "前奏" : "間奏", at.gaps[k]));
    if (k > 0 && ln.start - lines[k - 1].end > 6 && !at.gaps[k].length) rows.push(el("div", { class: "sl spacer-row" }));
    rows.push(lineRow(ln, k, at.lines[k]));
  });
  if (at.gaps[lines.length].length) rows.push(gapRow("尾奏", at.gaps[lines.length]));
  box.replaceChildren(...rows);
  spread();
}

function gapRow(tag, items) {
  const row = el("div", { class: "sl gap" }, el("span", { class: "tag", text: tag }));
  if (editing) { row.append(...items.map((x) => el("span", { class: "sw" }, chordEl(x)))); return row; }
  for (const g of compressRepeats(items, (a, b) => name(a.c) === name(b.c))) {
    const chordsEls = g.items.map((x) => el("span", { class: "sw" }, chordEl(x)));
    if (g.times > 1) row.append(el("span", { class: "rep" }, "|", ...chordsEls, "|", el("span", { class: "times", text: `×${g.times}` })));
    else row.append(...chordsEls);
  }
  return row;
}

// chord names hang over the following characters; only push text apart where two names would collide
function spread() {
  for (const row of document.querySelectorAll("#sheet .sl:not(.gap)")) {
    let prev = null;
    for (const lab of row.querySelectorAll(".sch")) {
      const word = lab.parentElement;
      word.style.paddingRight = "";
      if (!lab.textContent.trim()) continue;
      if (prev) {
        const gap = lab.getBoundingClientRect().left - prev.lab.getBoundingClientRect().right;
        if (gap < 8 && prev.lab.offsetTop === lab.offsetTop) prev.word.style.paddingRight = `${8 - gap}px`;
      }
      prev = { lab, word };
    }
  }
}

function lineRow(ln, k, chords) {
  const words = ln.words && ln.words.length ? ln.words : [{ s: ln.start, e: ln.end, t: ln.text }];
  const byWord = new Map();
  for (const x of chords) { if (!byWord.has(x.w)) byWord.set(x.w, []); byWord.get(x.w).push(x); }
  const row = el("div", { class: "sl" });
  words.forEach((w, i) => {
    const cs = byWord.get(i) || [];
    row.append(el("span", { class: "sw", "data-line": k, "data-w": i },
      el("span", { class: "sch" }, ...(cs.length ? cs.map(chordEl) : ["\u00a0"])),
      el("span", { class: "st", text: w.t })));
    const nxt = words[i + 1];
    if (nxt && /[A-Za-z0-9À-ɏ가-힯Ѐ-ӿ'’]$/.test(w.t) && /^[A-Za-z0-9À-ɏ가-힯Ѐ-ӿ]/.test(nxt.t)) row.append(el("span", { class: "sw space" }, "\u00a0"));
  });
  return row;
}

// ---------------------------------------------------------------- controls
function setShift(n) { shift = Math.max(-6, Math.min(6, n)); sp.shift = shift; save(); render(); }
$("tup").addEventListener("click", () => setShift(shift + 1));
$("tdown").addEventListener("click", () => setShift(shift - 1));
$("capo").addEventListener("change", () => { capo = Number($("capo").value); sp.capo = capo; save(); render(); });
$("capobest").addEventListener("click", () => { capo = suggestCapo(doc.changes, shift, doc.duration, prefs.simple); sp.capo = capo; save(); render(); });
$("simple").addEventListener("change", () => { prefs.simple = $("simple").checked; save(); render(); });
$("diag").addEventListener("change", () => { prefs.diag = $("diag").checked; save(); render(); });
$("fplus").addEventListener("click", () => { prefs.font = Math.min(2, +(prefs.font + 0.1).toFixed(1)); save(); render(); });
$("fminus").addEventListener("click", () => { prefs.font = Math.max(0.6, +(prefs.font - 0.1).toFixed(1)); save(); render(); });
$("print").addEventListener("click", () => window.print());
function exportInfo() {
  const lines = (lyrics && lyrics.lines) || [];
  const at = attachChords(lines, doc.changes, off());
  const fmt = (c) => chordName(c, shapeShift(), { flats: useFlats(shiftKey(doc.key, shapeShift())), simple: prefs.simple });
  const keyTxt = keyName(shiftKey(doc.key, shift));
  const base = `${(song.title || vid).replace(/[\\/:*?"<>|\x00-\x1f]+/g, " ").trim().slice(0, 70)}（吉他譜 ${keyTxt}${capo ? ` Capo${capo}` : ""}）`;
  return { lines, at, fmt, keyTxt, base };
}
function download(name, text, type) {
  const url = URL.createObjectURL(new Blob(["\ufeff" + text], { type: `${type};charset=utf-8` }));
  const a = el("a", { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
$("dltxt").addEventListener("click", () => {
  if (!doc) return;
  const x = exportInfo();
  const head = [song.title || vid, song.artist, `Key：${x.keyTxt}${capo ? `　Capo ${capo}（彈 ${keyName(shiftKey(doc.key, shapeShift()))} 調指法）` : ""}`].filter(Boolean);
  download(`${x.base}.txt`, sheetText(x.lines, x.at, x.fmt, head), "text/plain");
});
$("dlcho").addEventListener("click", () => {
  if (!doc) return;
  const x = exportInfo();
  download(`${x.base}.cho`, chordPro(x.lines, x.at, x.fmt, { title: song.title, artist: song.artist,
    key: keyName(shiftKey(doc.key, shapeShift())), capo }), "text/plain");
});
let rt;
window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(spread, 150); });

// ---------------------------------------------------------------- edit
function setDirty(v) { dirty = v; $("save").classList.toggle("hidden", !v); }
$("edit").addEventListener("click", () => {
  editing = !editing;
  $("edit").setAttribute("aria-pressed", String(editing));
  $("edit").classList.toggle("primary", editing);
  document.body.classList.toggle("editing", editing);
  $("edithelp").classList.toggle("hidden", !editing);
  render();
});
window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

function ask(current) {
  for (;;) {
    const s = prompt("和弦（留空 = 刪除）", current);
    if (s === null) return undefined;
    if (!s.trim()) return null;
    const c = parseChord(s);
    if (c) return c;
    alert(`看不懂「${s}」，例如：Am7、F#m、Bb、G/B、Csus4、N.C.`);
    current = s;
  }
}
const toStored = (c) => {
  const n = shapeShift(), out = { r: c.r === null ? null : mod(c.r - n), q: c.q };
  if (c.b !== undefined) out.b = mod(c.b - n);
  return out;
};
function insertAt(t, c) {
  const ch = doc.changes;
  const near = ch.findIndex((x) => Math.abs(x.t - t) < 0.06);
  if (near >= 0) ch[near] = { t: ch[near].t, ...c };
  else { ch.push({ t: Math.round(t * 1000) / 1000, ...c }); ch.sort((a, b) => a.t - b.t); }
}

$("sheet").addEventListener("click", (ev) => {
  if (!editing) return;
  const chord = ev.target.closest(".sc");
  const word = ev.target.closest(".sw[data-line]");
  if (chord && !chord.dataset.carry) {
    const i = Number(chord.dataset.i);
    const c = ask(chord.textContent);
    if (c === undefined) return;
    if (c === null) doc.changes.splice(i, 1);
    else doc.changes[i] = { t: doc.changes[i].t, ...toStored(c) };
  } else if (word) {
    const ln = lyrics.lines[Number(word.dataset.line)];
    const w = (ln.words && ln.words.length ? ln.words : [{ s: ln.start }])[Number(word.dataset.w)];
    const c = ask(chord ? chord.textContent : "");
    if (!c) return;                  // deleting a carried-over chord = nothing to delete
    insertAt(Math.max(0, w.s - off()), toStored(c));
  } else return;
  setDirty(true);
  render();
});

$("save").addEventListener("click", async () => {
  try {
    doc = await api(`/api/songs/${vid}/chords`, { method: "PUT", body: { changes: doc.changes, key: doc.key } });
    setDirty(false); $("restore").classList.remove("hidden"); toast("吉他譜已儲存"); render();
  } catch (e) { toast(e.message, { error: true }); }
});
$("restore").addEventListener("click", async () => {
  if (!confirm("放棄手動修改，回到自動辨識的和弦？")) return;
  try { doc = await api(`/api/songs/${vid}/chords/restore`, { method: "POST" }); setDirty(false); $("restore").classList.add("hidden"); render(); }
  catch (e) { toast(e.message, { error: true }); }
});
$("redetect").addEventListener("click", async () => {
  if (doc && doc.source === "edited" && !confirm("重新辨識會蓋掉你手動修改的和弦，確定？")) return;
  try {
    const r = await api(`/api/songs/${vid}/chords`, { method: "POST", body: { force: true } });
    if (r.job_id) await waitJob(r.job_id, (x) => { $("status").textContent = `正在辨識和弦… ${x.progress || 0}%`; });
    capo = null; delete sp.capo; save(); setDirty(false);
    await load();
    toast("已重新辨識");
  } catch (e) { toast(e.message, { error: true }); }
});

load().catch((e) => { $("status").textContent = e.message; });

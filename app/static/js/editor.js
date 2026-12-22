import { api, toast, el, waitJob, summaryZh, LANG_NAMES, SOURCE_NAMES } from "./api.js";
import { Engine } from "./audio-engine.js";
import { findLine } from "./lyrics-view.js";

const $ = (id) => document.getElementById(id);
const vid = new URLSearchParams(location.search).get("v");
if (!vid || !/^[A-Za-z0-9_-]{11}$/.test(vid)) location.href = "/";

const engine = new Engine(vid);
let doc = null;
let dirty = false;
let env = null;
let stopAt = null;

const fmt = (t) => {
  const m = Math.floor(t / 60), s = t - m * 60;
  return `${m}:${s.toFixed(2).padStart(5, "0")}`;
};
const parseT = (str) => {
  const m = String(str).trim().match(/^(?:(\d+):)?(\d+(?:\.\d+)?)$/);
  return m ? (Number(m[1] || 0) * 60 + Number(m[2])) : NaN;
};
function setDirty(v = true) { dirty = v; $("save").disabled = !v; }
window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

// ---------------------------------------------------------------- load
async function load() {
  const s = await api(`/api/songs/${vid}`);
  $("title").textContent = s.title || vid;
  $("singlink").href = `/player?v=${vid}`;
  $("sheetlink").href = `/chords?v=${vid}`;
  $("b_export").href = `/api/songs/${vid}/lyrics.lrc`;
  $("b_export").setAttribute("download", `${(s.title || vid).replace(/[\\/:*?"<>|]/g, "_")}.lrc`);
  try { doc = await api(`/api/songs/${vid}/lyrics`); }
  catch (e) { doc = { lines: [], offset_ms: 0, romanize: true, language: s.language || "und", source: "manual" }; }
  setMeta();
  render();
  if (doc.align) showReport(doc.align);
  env = await api(`/api/songs/${vid}/envelope`).catch(() => null);
  await engine.load(0);
  engine.setGuideVolume(1);
  drawWave();
}

function setMeta() {
  $("meta").textContent = `${LANG_NAMES[doc.language] || doc.language || ""} · 來源：${SOURCE_NAMES[doc.source] || doc.source || "—"} · ${doc.lines.length} 行`;
  $("romanize").checked = doc.romanize !== false;
  $("lang").value = doc.language in LANG_NAMES ? doc.language : "und";
}

// ---------------------------------------------------------------- table
function render() {
  const tb = $("rows");
  tb.replaceChildren(...doc.lines.map((ln, i) => row(ln, i)));
}

function row(ln, i) {
  const start = el("input", { class: "t", value: fmt(ln.start), inputmode: "decimal", "aria-label": "開始時間" });
  const end = el("input", { class: "t", value: fmt(ln.end), inputmode: "decimal", "aria-label": "結束時間" });
  const txt = el("textarea", { rows: 1, "aria-label": "歌詞" });
  txt.value = ln.text;
  const roman = el("div", { class: "roman", text: ln.roman || "" });
  start.addEventListener("change", () => setTime(i, "start", start));
  end.addEventListener("change", () => setTime(i, "end", end));
  txt.addEventListener("input", () => { delete ln.conf; ln.text = txt.value.replace(/\n/g, " "); ln.words = []; roman.textContent = "（儲存後重算）"; setDirty(); });
  const ops = el("div", { class: "ops" },
    el("button", { class: "btn", title: "播放這一行", text: "▶", onclick: () => playLine(i) }),
    el("button", { class: "btn", title: "把開始時間設成目前播放位置", text: "⏱ 此刻開始", onclick: () => stampStart(i) }),
    el("button", { class: "btn ghost", title: "與下一行合併", text: "合併↓", onclick: () => merge(i) }),
    el("button", { class: "btn ghost", title: "從游標處分成兩行", text: "分割", onclick: () => split(i, txt) }),
    el("button", { class: "btn ghost danger", title: "刪除這一行", text: "✕", onclick: () => removeLine(i) }));
  const conf = typeof ln.conf === "number" ? ln.conf : null;
  return el("tr", { "data-i": i, class: conf == null ? "" : conf < 0.4 ? "conf-low" : conf < 0.7 ? "conf-mid" : "",
    title: conf == null ? null : `校正信心 ${Math.round(conf * 100)}%` },
    el("td", {}, start), el("td", {}, end), el("td", { class: "txt" }, txt, roman), el("td", { class: "ops-c" }, ops));
}

function setTime(i, key, input) {
  const v = parseT(input.value);
  if (isNaN(v) || v < 0) { input.value = fmt(doc.lines[i][key]); toast("時間格式：分:秒.小數，例如 1:23.45", { error: true }); return; }
  doc.lines[i][key] = Math.round(v * 1000) / 1000;
  delete doc.lines[i].conf;
  doc.lines[i].words = [];
  if (key === "start") resort();
  setDirty();
}

function resort() { doc.lines.sort((a, b) => a.start - b.start); render(); }

function stampStart(i) {
  const t = Math.round(engine.time * 1000) / 1000;
  const ln = doc.lines[i];
  const dur = ln.end - ln.start;
  ln.start = t;
  delete ln.conf;
  if (ln.end <= t) ln.end = t + Math.max(1, dur);
  if (i > 0 && doc.lines[i - 1].end > t) doc.lines[i - 1].end = t;
  ln.words = [];
  setDirty();
  resort();
}

function playLine(i) {
  const ln = doc.lines[i];
  stopAt = ln.end;
  engine.seek(Math.max(0, ln.start - 0.3));
  engine.play();
}

function merge(i) {
  const a = doc.lines[i], b = doc.lines[i + 1];
  if (!b) return;
  const cjk = /[\u3040-\u30ff\u3400-\u9fff]$/.test(a.text) && /^[\u3040-\u30ff\u3400-\u9fff]/.test(b.text);
  const sep = cjk ? "" : " ";
  a.text = (a.text + sep + b.text).trim();
  a.end = b.end;
  a.words = [];
  doc.lines.splice(i + 1, 1);
  setDirty(); render();
}

function split(i, txt) {
  const ln = doc.lines[i];
  let pos = txt.selectionStart || Math.floor(ln.text.length / 2);
  if (pos <= 0 || pos >= ln.text.length) pos = Math.floor(ln.text.length / 2);
  const a = ln.text.slice(0, pos).trim(), b = ln.text.slice(pos).trim();
  if (!a || !b) return;
  const cut = ln.start + (ln.end - ln.start) * (a.length / (a.length + b.length));
  doc.lines.splice(i + 1, 0, { id: 0, start: Math.round(cut * 1000) / 1000, end: ln.end, text: b, roman: "", words: [] });
  ln.text = a; ln.end = Math.round(cut * 1000) / 1000; ln.words = [];
  setDirty(); render();
}

function removeLine(i) { doc.lines.splice(i, 1); setDirty(); render(); }

$("addline").addEventListener("click", () => {
  const t = Math.round(engine.time * 1000) / 1000;
  doc.lines.push({ id: 0, start: t, end: t + 3, text: "（新的一行）", roman: "", words: [] });
  setDirty(); resort();
});

$("romanize").addEventListener("change", () => { doc.romanize = $("romanize").checked; setDirty(); });
$("lang").addEventListener("change", () => { doc.language = $("lang").value; setDirty(); });

// ---------------------------------------------------------------- save & tools
$("save").addEventListener("click", save);
async function save() {
  // close end gaps: a line ending after the next starts is clipped
  for (let i = 0; i < doc.lines.length - 1; i++) {
    if (doc.lines[i].end > doc.lines[i + 1].start) doc.lines[i].end = doc.lines[i + 1].start;
    if (doc.lines[i].end <= doc.lines[i].start) doc.lines[i].end = doc.lines[i].start + 0.5;
  }
  try {
    doc = await api(`/api/songs/${vid}/lyrics`, { method: "PUT", body: doc });
    setDirty(false); setMeta(); render(); toast("已儲存");
  } catch (e) { toast(e.message, { error: true }); }
}

async function replaceWith(p, msg) {
  if (dirty && !confirm("目前有未儲存的修改，確定要覆蓋？")) return;
  try { doc = await p; setDirty(false); setMeta(); render(); toast(msg); }
  catch (e) { toast(e.message, { error: true }); }
}

$("b_roman").addEventListener("click", async () => {
  if (dirty) await save();
  replaceWith(api(`/api/songs/${vid}/lyrics/romanize`, { method: "POST", body: {} }), "羅馬拼音已更新");
});
$("b_restore").addEventListener("click", () => replaceWith(api(`/api/songs/${vid}/lyrics/restore`, { method: "POST", body: { from: "prev" } }), "已還原上一版"));
$("b_import").addEventListener("click", () => { $("lrcText").value = ""; $("lrcDlg").showModal(); });
$("lrcDlg").addEventListener("close", () => {
  if ($("lrcDlg").returnValue !== "ok") return;
  replaceWith(api(`/api/songs/${vid}/lyrics/import-lrc`, { method: "POST", body: $("lrcText").value }), "LRC 已匯入");
});
$("b_lrclib").addEventListener("click", () => $("lrclibDlg").showModal());
$("lrclibDlg").addEventListener("close", () => {
  if ($("lrclibDlg").returnValue !== "ok") return;
  replaceWith(api(`/api/songs/${vid}/lrclib`, { method: "POST", body: { track: $("q_track").value.trim(), artist: $("q_artist").value.trim() } }),
    "已套用 LRCLIB 歌詞");
});
$("b_asr").addEventListener("click", async () => {
  if (!confirm("用語音辨識重新產生歌詞？會取代目前歌詞（舊版可還原），約需 1 分鐘。")) return;
  try {
    const r = await api(`/api/songs/${vid}/retranscribe`, { method: "POST", body: {} });
    toast("辨識中…");
    await waitJob(r.job_id, (j) => { $("meta").textContent = `語音辨識中… ${j.progress || 0}% ${j.message || ""}`; }, { interval: 1500 });
    doc = await api(`/api/songs/${vid}/lyrics`);
    setDirty(false); setMeta(); render(); toast("辨識完成");
  } catch (e) { toast(e.message, { error: true }); setMeta(); }
});

// ---------------------------------------------------------------- playback & waveform
$("pp").addEventListener("click", async () => { stopAt = null; await engine.toggle(); });
engine.addEventListener("statechange", () => { $("pp").textContent = engine.playing ? "❚❚" : "▶"; });
$("guide").addEventListener("input", () => engine.setGuideVolume(Number($("guide").value) / 100));

let lastActive = -1;
function tick() {
  const t = engine.time;
  $("clock").textContent = fmt(t);
  if (stopAt != null && t >= stopAt) { engine.pause(); stopAt = null; }
  const i = findLine(doc ? doc.lines : [], t);
  if (i !== lastActive) {
    document.querySelectorAll("tr.active").forEach((r) => r.classList.remove("active"));
    const r = document.querySelector(`tr[data-i="${i}"]`);
    if (r) r.classList.add("active");
    lastActive = i;
  }
  drawHead(t);
  requestAnimationFrame(tick);
}

const cv = $("wave");
let waveImg = null;
function drawWave() {
  const dpr = window.devicePixelRatio || 1;
  cv.width = cv.clientWidth * dpr; cv.height = 48 * dpr;
  const g = cv.getContext("2d");
  g.clearRect(0, 0, cv.width, cv.height);
  const dur = engine.duration || 1;
  // vocal sections
  g.fillStyle = "rgba(255,79,139,.12)";
  for (const [s, e] of (doc && doc.vocal_sections) || []) g.fillRect((s / dur) * cv.width, 0, ((e - s) / dur) * cv.width, cv.height);
  if (env && env.rms && env.rms.length) {
    const n = env.rms.length;
    g.fillStyle = "#6f6790";
    for (let x = 0; x < cv.width; x++) {
      const v = env.rms[Math.floor((x / cv.width) * n)] / 255;
      const h = v * cv.height * 0.9;
      g.fillRect(x, (cv.height - h) / 2, 1, h);
    }
  }
  waveImg = g.getImageData(0, 0, cv.width, cv.height);
}
function drawHead(t) {
  if (!waveImg) return;
  const g = cv.getContext("2d");
  g.putImageData(waveImg, 0, 0);
  const x = (t / (engine.duration || 1)) * cv.width;
  g.fillStyle = "#ffd166";
  g.fillRect(x, 0, 2 * (window.devicePixelRatio || 1), cv.height);
}
cv.addEventListener("click", (e) => {
  const r = cv.getBoundingClientRect();
  engine.seek(((e.clientX - r.left) / r.width) * (engine.duration || 0));
});
window.addEventListener("resize", () => drawWave());

document.addEventListener("keydown", (e) => {
  if (["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
  if (e.key === " ") { e.preventDefault(); stopAt = null; engine.toggle(); }
  if (e.key === "ArrowLeft") engine.seek(engine.time - 2);
  if (e.key === "ArrowRight") engine.seek(engine.time + 2);
  if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); save(); }
});

load().then(() => requestAnimationFrame(tick)).catch((e) => toast(e.message, { error: true }));

// ---------------------------------------------------------------- 字幕校正
function showReport(rep) {
  if (!rep) return;
  $("alignReport").classList.remove("hidden");
  $("alignText").textContent = `🎯 自動校正：${summaryZh(rep)}`;
  $("alignForce").classList.toggle("hidden", rep.applied || !["score_regressed", "nothing_to_do"].includes(rep.reason));
}

async function runAlign(force = false) {
  if (dirty) await save();
  const btn = $("b_align");
  btn.disabled = true;
  try {
    const r = await api(`/api/songs/${vid}/align`, { method: "POST", body: force ? { force: true } : {} });
    await waitJob(r.job_id, (j) => { $("meta").textContent = `自動校正中… ${j.progress || 0}% ${j.message || ""}`; }, { interval: 1200 });
    const rep = await api(`/api/songs/${vid}/align/report`);
    doc = await api(`/api/songs/${vid}/lyrics`);
    setDirty(false); setMeta(); render(); drawWave();
    showReport(rep);
    toast(rep.applied ? "校正完成" : rep.summary, { error: !rep.applied });
  } catch (e) { toast(e.message, { error: true }); setMeta(); }
  finally { btn.disabled = false; }
}
$("b_align").addEventListener("click", () => runAlign(false));
$("alignForce").addEventListener("click", () => runAlign(true));
$("alignUndo").addEventListener("click", () =>
  replaceWith(api(`/api/songs/${vid}/lyrics/restore`, { method: "POST", body: { from: "prev" } }), "已還原校正前的歌詞")
    .then(() => $("alignReport").classList.add("hidden")));

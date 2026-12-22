import { api, toast, fmtTime, sleep, waitJob, summaryZh, downloadVideo, LANG_NAMES, SOURCE_NAMES } from "./api.js";
import { Engine } from "./audio-engine.js";
import { LyricsView } from "./lyrics-view.js";
import { AutoStop } from "./vad.js";
import { chordName, useFlats, shiftKey, attachChords, sheetText, chordPro, keyName } from "./chords.js";
import { openMenu } from "./menu.js";
import { Sheet } from "./sheet.js";
import { reducedMotion } from "./spring.js";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const vid = params.get("v");
const fromQueue = params.get("queue") === "1";
const singer = params.get("singer");

// ---------------------------------------------------------------- preferences (per browser)
const PREF_KEY = "karaoke.player";
const prefs = { silenceSec: 10, countdownSec: 5, stopSec: 60, sensitivity: "mid", roman: true, guide: 0, autostop: false, chords: false };
try { Object.assign(prefs, JSON.parse(localStorage.getItem(PREF_KEY) || "{}")); } catch (_) { /* storage blocked */ }
const savePrefs = () => { try { localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch (_) { /* ignore */ } };

if (!vid || !/^[A-Za-z0-9_-]{11}$/.test(vid)) location.href = "/";

const engine = new Engine(vid);
const view = new LyricsView($("lyrics"));
let lyrics = null;
let offsetMs = 0, savedOffset = 0;
let autostop = null;
let ended = false;

// ---------------------------------------------------------------- load
async function waitReady() {
  for (;;) {
    const s = await api(`/api/songs/${vid}`);
    $("title").textContent = s.title || vid;
    $("sub").textContent = [s.artist, singer ? `🎤 ${singer}` : null, LANG_NAMES[s.language], SOURCE_NAMES[s.lyrics_source]]
      .filter(Boolean).join(" · ");
    document.title = `🎤 ${s.title || vid}`;
    if (s.status === "ready") return s;
    if (s.status === "failed") throw new Error((s.last_job && s.last_job.error) || "這首歌處理失敗");
    const j = s.job;
    $("startmsg").textContent = "還在準備這首歌…";
    $("startsub").textContent = j ? `${j.message || j.state} · ${j.progress || 0}%` : "排隊中";
    await sleep(2000);
  }
}

async function boot() {
  $("bg").style.backgroundImage = `url(/api/songs/${vid}/thumb.jpg)`;
  $("editlink").href = `/edit?v=${vid}`;
  view.idle("載入中…");
  try {
    await waitReady();
    lyrics = await api(`/api/songs/${vid}/lyrics`).catch(() => null);
    offsetMs = savedOffset = (lyrics && lyrics.offset_ms) || 0;
    view.setLyrics(lyrics);
    view.setRoman(prefs.roman);
    $("startmsg").textContent = "準備好了嗎？";
    $("startsub").textContent = "";
    view.idle("按「開始唱」");
    await engine.load(0);
    updateDownload();
    $("startbtn").disabled = false;
    $("startbtn").focus();
    autoAlign();
    if (prefs.chords) loadChords(false);
    updateOffset();
    $("guide").value = Math.round(prefs.guide * 100);
    $("guideval").textContent = Math.round(prefs.guide * 100);
    engine.setGuideVolume(prefs.guide);
  } catch (e) {
    $("startmsg").textContent = "無法播放";
    $("startsub").textContent = e.message;
  }
}

$("startbtn").addEventListener("click", async () => {
  $("startov").classList.add("hidden");
  const ctx = await engine.unlock();
  setupAutostop(ctx);
  if (prefs.autostop) toggleAutostop(true);
  await engine.play();
  api(`/api/songs/${vid}/played`, { method: "POST" }).catch(() => {});
  requestAnimationFrame(frame);
});

// ---------------------------------------------------------------- render loop
let seeking = false;
function frame() {
  const t = engine.time;
  view.update(t + offsetMs / 1000);
  if (!seeking) {
    $("seek").value = engine.duration ? (t / engine.duration) * 100 : 0;
    $("tcur").textContent = fmtTime(t);
  }
  $("tdur").textContent = fmtTime(engine.duration);
  requestAnimationFrame(frame);
}

engine.addEventListener("statechange", () => { $("play").textContent = engine.playing ? "❚❚" : "▶"; });
engine.addEventListener("ended", onEnded);

$("play").addEventListener("click", () => engine.toggle());
$("seek").addEventListener("input", () => { seeking = true; $("tcur").textContent = fmtTime(($("seek").value / 100) * engine.duration); });
$("seek").addEventListener("change", () => { engine.seek(($("seek").value / 100) * engine.duration); seeking = false; });

// ---------------------------------------------------------------- key
function updateDownload() {
  $("download").href = $("dlback").href = `/api/songs/${vid}/download?semitone=${engine.semitone}`;
  $("sheetbtn").href = `/chords?v=${vid}&key=${engine.semitone}`;
}

// 吉他譜 download, in the key you're singing in
function saveText(name, text) {
  const url = URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/plain;charset=utf-8" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
async function downloadSheet(kind) {
  if (!chordDoc) { await loadChords(true); if (!chordDoc) return; }
  const lines = (lyrics && lyrics.lines) || [];
  const n = engine.semitone, key = shiftKey(chordDoc.key, n);
  const fmt = (c) => chordName(c, n, { flats: useFlats(key), simple: sheetSimple() });
  const at = attachChords(lines, chordDoc.changes, offsetMs / 1000);
  const title = $("title").textContent || vid, artist = ($("sub").textContent || "").split(" · ")[0];
  const base = `${title.replace(/[\\/:*?"<>|\x00-\x1f]+/g, " ").trim().slice(0, 70)}（吉他譜 ${keyName(key)}）`;
  if (kind === "cho") saveText(`${base}.cho`, chordPro(lines, at, fmt, { title, artist, key: keyName(key) }));
  else saveText(`${base}.txt`, sheetText(lines, at, fmt, [title, `Key：${keyName(key)}`]));
}
for (const id of ["dlsheet", "dlsheet2"]) {
  $(id).addEventListener("click", () => openMenu($(id), [
    { label: "純文字（TXT）", onClick: () => downloadSheet("txt") },
    { label: "ChordPro（.cho，可匯入吉他譜 App）", onClick: () => downloadSheet("cho") },
  ], { title: "下載吉他譜（目前的 Key）" }));
}
$("dlvideo").addEventListener("click", () => downloadVideo(vid, engine.semitone, $("dlvideo")));
async function changeKey(delta) {
  if (engine.switching) return;
  const target = Math.max(-6, Math.min(6, engine.semitone + delta));
  if (target === engine.semitone) return;
  const v = $("keyval");
  v.replaceChildren(Object.assign(document.createElement("span"), { className: "spin" }));
  $("keyup").disabled = $("keydown").disabled = true;
  try {
    await engine.setSemitone(target, (j) => { v.title = `${j.progress || 0}%`; });
  } catch (e) {
    toast(`轉調失敗：${e.message}`, { error: true });
  } finally {
    v.textContent = engine.semitone > 0 ? `+${engine.semitone}` : String(engine.semitone);
    applyChords();
    updateDownload();
    $("keyup").disabled = $("keydown").disabled = false;
  }
}
$("keyup").addEventListener("click", () => changeKey(+1));
$("keydown").addEventListener("click", () => changeKey(-1));

// ---------------------------------------------------------------- guide vocal
$("guide").addEventListener("input", () => {
  const v = Number($("guide").value) / 100;
  $("guideval").textContent = $("guide").value;
  engine.setGuideVolume(v);
  prefs.guide = v; savePrefs();
});
let lastGuide = 0.5;
function toggleGuide() {
  const cur = Number($("guide").value) / 100;
  const nv = cur > 0 ? 0 : lastGuide || 0.5;
  if (cur > 0) lastGuide = cur;
  $("guide").value = Math.round(nv * 100);
  $("guide").dispatchEvent(new Event("input"));
}

// ---------------------------------------------------------------- lyric offset
function updateOffset() {
  // shown as "lyrics delay": positive = lyrics later
  const d = -offsetMs / 1000;
  $("offval").textContent = (d > 0 ? "+" : "") + d.toFixed(1);
  $("offsave").classList.toggle("hidden", offsetMs === savedOffset);
  applyChords();
}
function nudge(ms) { offsetMs = Math.max(-5000, Math.min(5000, offsetMs + ms)); updateOffset(); }
// "+" = lyrics later (display time = audio time + offset → negative offset delays lyrics)
$("offplus").addEventListener("click", () => nudge(-100));
$("offminus").addEventListener("click", () => nudge(+100));
$("offsave").addEventListener("click", async () => {
  try {
    await api(`/api/songs/${vid}/lyrics/offset`, { method: "PATCH", body: { offset_ms: offsetMs } });
    savedOffset = offsetMs; updateOffset(); toast("歌詞時間已儲存");
  } catch (e) { toast(e.message, { error: true }); }
});

// ---------------------------------------------------------------- 字幕校正
let aligning = false;
const ALIGN_VERSION = 3;

// 字幕要跟導唱一致：songs imported before alignment existed (or aligned by an older version) get the full
// alignment (offset + ASR word anchors + snap) once, in the background, the first time they are opened.
async function autoAlign() {
  if (!lyrics || !lyrics.lines || !lyrics.lines.length) return;
  let rep = null;
  try { rep = await api(`/api/songs/${vid}/align/report`); } catch (_) { /* 404 = never aligned */ }
  if (rep && (rep.v || 1) >= ALIGN_VERSION) return;
  toast("第一次播放：正在把字幕對齊導唱（約 30 秒～1 分鐘，可以先唱）", { ms: 5000 });
  await runAlign({ quiet: true });
}

async function runAlign(opts = {}) {
  if (aligning) return;
  aligning = true;
  const st = $("alignstatus"), btn = $("offauto");
  btn.replaceChildren(Object.assign(document.createElement("span"), { className: "spin" }));
  st.textContent = "校正中…";
  if (!opts.quiet) toast("自動校正中，約 10 秒～1 分鐘，可以繼續唱");
  try {
    const r = await api(`/api/songs/${vid}/align`, { method: "POST", body: opts.stages ? { stages: opts.stages } : {} });
    await waitJob(r.job_id, (j) => { st.textContent = `${j.progress || 0}% ${j.message || ""}`; }, { interval: 1200 });
    const rep = await api(`/api/songs/${vid}/align/report`);
    if (rep.applied) {
      lyrics = await api(`/api/songs/${vid}/lyrics`);
      offsetMs = savedOffset = lyrics.offset_ms || 0;
      updateOffset();
      view.setLyrics(lyrics);
      view.setRoman(prefs.roman);
    }
    if (!opts.quiet || rep.applied) toast(rep.applied ? `已自動校正：${summaryZh(rep)}` : summaryZh(rep), { error: !rep.applied, ms: 6000 });
  } catch (e) {
    if (!opts.quiet) toast(`校正失敗：${e.message}`, { error: true });
  } finally {
    aligning = false;
    btn.textContent = "🎯 自動校正";
    st.textContent = "";
  }
}
$("offauto").addEventListener("click", () => runAlign());

// ---------------------------------------------------------------- 吉他和弦
let chordDoc = null, chordLoading = false;
function sheetSimple() { try { return !!JSON.parse(localStorage.getItem("karaoke.sheet") || "{}").simple; } catch (_) { return false; } }
function applyChords() {
  $("sheetlink").href = `/chords?v=${vid}&key=${engine.semitone}`;
  if (!prefs.chords || !chordDoc) { view.setChords(null); return; }
  const n = engine.semitone, flats = useFlats(shiftKey(chordDoc.key, n)), simple = sheetSimple();
  view.setChords(chordDoc.changes, offsetMs / 1000, (c) => chordName(c, n, { flats, simple }));
}
async function loadChords(announce) {
  if (chordLoading) return;
  chordLoading = true;
  try {
    let r = await api(`/api/songs/${vid}/chords`);
    if (!r.chords) {
      if (announce) toast("正在辨識和弦（約 10–40 秒），好了會自動顯示");
      const j = r.job || await api(`/api/songs/${vid}/chords`, { method: "POST", body: {} });
      const id = j.id || j.job_id;
      if (id) await waitJob(id, null, { interval: 2000 });
      r = await api(`/api/songs/${vid}/chords`);
    }
    chordDoc = r.chords;
  } catch (e) { if (announce) toast(`和弦辨識失敗：${e.message}`, { error: true }); }
  finally { chordLoading = false; }
  applyChords();
}
function toggleChords(on) {
  prefs.chords = on ?? !prefs.chords; savePrefs();
  $("s_chords").checked = prefs.chords;
  if (prefs.chords && !chordDoc) loadChords(true); else applyChords();
}

// ---------------------------------------------------------------- auto-stop
function setupAutostop(ctx) {
  if (autostop) return;
  autostop = new AutoStop(ctx, {
    getTime: () => engine.time + offsetMs / 1000,
    isPlaying: () => engine.playing,
    sections: () => (lyrics && lyrics.vocal_sections) || [],
    onUpdate: onVad,
    onAction: onVadAction,
  }, prefs);
}

async function toggleAutostop(on) {
  if (!autostop) return;
  const want = on ?? !autostop.enabled;
  if (want) {
    const st = await autostop.enable();
    if (st !== "on") {
      prefs.autostop = false; savePrefs();
      toast(st === "denied" ? "麥克風權限被拒絕，自動停止已關閉" : "這個瀏覽器不支援麥克風（需要 HTTPS）", { error: true });
    } else { prefs.autostop = true; savePrefs(); }
  } else {
    autostop.disable();
    prefs.autostop = false; savePrefs();
    hideWarn(); $("pauseov").classList.add("hidden");
  }
  $("autostop").checked = autostop.enabled;
  $("micpill").setAttribute("aria-pressed", String(autostop.enabled));
  if (!autostop.enabled) setPill("off", autostop.status === "denied" ? "🎤 未授權，自動停止已關閉" : "🎤 自動停止：關");
}
$("autostop").addEventListener("change", () => toggleAutostop($("autostop").checked));
$("micpill").addEventListener("click", () => toggleAutostop());

function setPill(cls, text) { const p = $("micpill"); p.className = `pill ${cls}`; p.textContent = text; }

function onVad(s) {
  if (s.status !== "on") return;
  if (s.phase === "calibrating") setPill("warn", "🎤 校正環境音…");
  else if (s.phase === "listening") setPill("on", s.singing ? "🎤 有人在唱 ✓" : `🎤 偵測中${s.silenceSec > 2 ? `（安靜 ${Math.floor(s.silenceSec)} 秒）` : ""}`);
  else if (s.phase === "warning") setPill("warn", "🎤 沒有聲音");
  else if (s.phase === "paused") setPill("warn", "🎤 已暫停");
  if (s.phase === "warning") { $("warnov").classList.remove("hidden"); $("warnnum").textContent = Math.ceil(s.remainingSec); }
  else hideWarn();
  if (s.phase === "paused") {
    $("pauseov").classList.remove("hidden");
    $("pausesub").textContent = `${Math.ceil(s.remainingSec)} 秒內沒繼續就換下一首`;
  } else if (s.phase !== "stopped") $("pauseov").classList.add("hidden");
  $("micdebug").textContent = `麥克風 ${s.energyDb?.toFixed(0)} dB · 基準 ${s.baselineDb == null ? "—" : s.baselineDb.toFixed(0)} dB`;
}
function hideWarn() { $("warnov").classList.add("hidden"); }

function onVadAction(a) {
  if (a === "pause") engine.pause();
  if (a === "stop") { $("pauseov").classList.add("hidden"); goNext(true); }
}
$("warnkeep").addEventListener("click", () => { autostop && autostop.recalibrate(); hideWarn(); });
$("resume").addEventListener("click", () => { $("pauseov").classList.add("hidden"); engine.play(); });
$("pausenext").addEventListener("click", () => goNext(false));

// ---------------------------------------------------------------- end / next
async function onEnded() {
  if (ended) return;
  ended = true;
  hideWarn();
  const q = await api("/api/queue").catch(() => []);
  $("endsub").textContent = q.length ? `下一首：${q[0].title || q[0].video_id}${q[0].singer ? `（🎤 ${q[0].singer}）` : ""}，5 秒後開始` : "點歌清單是空的";
  $("endnext").disabled = !q.length;
  $("endov").classList.remove("hidden");
  if (q.length) setTimeout(() => { if (ended) goNext(false); }, 5000);
}
$("again").addEventListener("click", () => { ended = false; $("endov").classList.add("hidden"); engine.seek(0); engine.play(); });
$("endnext").addEventListener("click", () => goNext(false));
$("next").addEventListener("click", () => goNext(false));

async function goNext(fromAutostop) {
  ended = true;
  const r = await api("/api/queue/pop", { method: "POST" }).catch(() => null);
  if (autostop) autostop.disable();
  if (r && r.video_id) {
    location.href = `/player?v=${r.video_id}&queue=1${r.singer ? `&singer=${encodeURIComponent(r.singer)}` : ""}`;
  } else {
    if (fromAutostop) toast("沒人唱，已停止");
    location.href = "/";
  }
}

// ---------------------------------------------------------------- settings
function loadSettingsUI() {
  $("s_silence").value = prefs.silenceSec;
  $("s_countdown").value = prefs.countdownSec;
  $("s_stop").value = prefs.stopSec;
  $("s_sens").value = prefs.sensitivity;
  $("s_roman").checked = prefs.roman;
  $("s_chords").checked = prefs.chords;
}
function applySettings() {
  prefs.silenceSec = Math.max(3, Number($("s_silence").value) || 10);
  prefs.countdownSec = Math.max(2, Number($("s_countdown").value) || 5);
  prefs.stopSec = Math.max(10, Number($("s_stop").value) || 60);
  prefs.sensitivity = $("s_sens").value;
  prefs.roman = $("s_roman").checked;
  view.setRoman(prefs.roman);
  if ($("s_chords").checked !== prefs.chords) toggleChords($("s_chords").checked);
  autostop && autostop.configure(prefs);
  savePrefs();
}
for (const id of ["s_silence", "s_countdown", "s_stop", "s_sens", "s_roman", "s_chords"]) $(id).addEventListener("change", applySettings);
const narrow = () => matchMedia("(max-width: 699px)").matches;
let settingsOpen = false, leaveT = 0;
const sheet = new Sheet($("settings"), { scrim: $("sscrim"), onClosed: () => { settingsOpen = false; $("gear").setAttribute("aria-expanded", "false"); } });
function setSettings(open) {
  if (open === settingsOpen) return;
  settingsOpen = open;
  const panel = $("settings");
  if (open) loadSettingsUI();
  $("gear").setAttribute("aria-expanded", String(open));
  if (narrow()) {                        // a sheet you can drag down; it leaves the way it came
    panel.classList.remove("pop", "leaving");
    open ? sheet.open() : sheet.close();
  } else {                               // a panel that grows out of the ⋯ button and shrinks back into it
    clearTimeout(leaveT);
    panel.style.transform = "";
    if (open) { panel.classList.remove("hidden", "leaving"); panel.classList.add("pop"); }
    else { panel.classList.add("leaving"); leaveT = setTimeout(() => panel.classList.add("hidden"), reducedMotion() ? 0 : 140); }
  }
  if (open) $("sclose").focus({ preventScroll: true }); else $("gear").focus({ preventScroll: true });
}
$("gear").addEventListener("click", () => setSettings(!settingsOpen));
$("sclose").addEventListener("click", () => setSettings(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && settingsOpen) setSettings(false); });
document.addEventListener("pointerdown", (e) => {
  if (settingsOpen && !narrow() && !$("settings").contains(e.target) && !$("gear").contains(e.target)) setSettings(false);
});

// ---------------------------------------------------------------- keyboard
document.addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName) && e.target.type !== "range") return;
  if (!$("startov").classList.contains("hidden")) { if (e.key === " " || e.key === "Enter") { e.preventDefault(); $("startbtn").click(); } return; }
  const k = e.key;
  if (k === " ") { e.preventDefault(); engine.toggle(); }
  else if (k === "ArrowLeft") engine.seek(engine.time - 5);
  else if (k === "ArrowRight") engine.seek(engine.time + 5);
  else if (k === "ArrowUp") { e.preventDefault(); changeKey(+1); }
  else if (k === "ArrowDown") { e.preventDefault(); changeKey(-1); }
  else if (k === "[") nudge(+100);
  else if (k === "]") nudge(-100);
  else if (k === "m" || k === "M") toggleGuide();
  else if (k === "r" || k === "R") { prefs.roman = !prefs.roman; view.setRoman(prefs.roman); savePrefs(); }
  else if (k === "n" || k === "N") goNext(false);
  else if (k === "c" || k === "C") toggleChords();
  else if (k === "f" || k === "F") { document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen?.(); }
});

engine.addEventListener("seeked", () => { autostop && autostop.enabled && hideWarn(); });

boot();

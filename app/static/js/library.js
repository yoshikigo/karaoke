import { api, toast, el, fmtTime, downloadVideo, LANG_NAMES, SOURCE_NAMES } from "./api.js";

const $ = (id) => document.getElementById(id);
const STAGE = { queued: "排隊中", downloading: "下載中", separating: "分離人聲", lyrics: "取得歌詞",
  romanizing: "羅馬拼音", rendering: "收尾", done: "完成", failed: "失敗" };

let songs = [];
let jobsTimer = null;
let knownActive = new Set();

// ---------------------------------------------------------------- add song
$("addform").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const url = $("url").value.trim();
  if (!url) return;
  try {
    const r = await api("/api/songs", { method: "POST", body: { url } });
    $("url").value = "";
    if (r.cached) { toast("這首歌已經在歌庫裡"); await loadSongs(); highlight(r.video_id); }
    else { toast("已加入處理佇列"); pollJobs(); await loadSongs(); }
  } catch (e) { toast(e.message, { error: true }); }
});

// paste a URL anywhere → fill the box
document.addEventListener("paste", (ev) => {
  if (document.activeElement && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  const t = (ev.clipboardData || window.clipboardData).getData("text");
  if (/youtu\.?be/.test(t)) { $("url").value = t.trim(); $("url").focus(); }
});

// ---------------------------------------------------------------- jobs
async function pollJobs() {
  clearTimeout(jobsTimer);
  try {
    const jobs = await api("/api/jobs?active=1");
    const shown = jobs.filter((j) => j.kind !== "render" || j.priority <= 1);
    renderJobs(shown);
    const ids = new Set(jobs.filter((j) => j.kind === "process").map((j) => j.video_id));
    // a process job finished → refresh library
    for (const v of knownActive) if (!ids.has(v)) { await loadSongs(); break; }
    knownActive = ids;
    // failed jobs are shown via library badges
    jobsTimer = setTimeout(pollJobs, jobs.length ? 2000 : 8000);
  } catch (e) {
    jobsTimer = setTimeout(pollJobs, 8000);
  }
}

function renderJobs(jobs) {
  $("jobsec").classList.toggle("hidden", jobs.length === 0);
  const box = $("jobs");
  box.replaceChildren(...jobs.map((j) => {
    const title = j.title || j.video_id;
    const what = j.kind === "render" ? `轉調 ${j.params.semitone > 0 ? "+" : ""}${j.params.semitone}` :
      j.kind === "video" ? "製作 MP4" : j.kind === "chords" ? "辨識和弦" : j.kind === "retranscribe" ? "重新辨識歌詞" : STAGE[j.state] || j.state;
    const bar = el("div", { class: "bar" }, el("i", { style: { width: `${j.progress || 0}%` } }));
    return el("div", { class: "job" },
      el("div", { class: "row" }, el("strong", { text: title }), el("span", { class: "spacer" }),
        el("span", { class: "small muted", text: `${what} · ${j.progress || 0}%` })),
      el("div", { class: "small muted", text: j.message || "" }), bar);
  }));
}

// ---------------------------------------------------------------- library
async function loadSongs() {
  const q = $("search").value.trim();
  songs = await api(`/api/songs?q=${encodeURIComponent(q)}&sort=${$("sort").value}`);
  renderLib();
}

function renderLib() {
  const lib = $("lib");
  if (!songs.length) {
    lib.replaceChildren(el("div", { class: "empty", style: { gridColumn: "1/-1" } },
      $("search").value ? "找不到符合的歌" : "歌庫是空的 — 在上面貼上一個 YouTube 網址開始吧 🎤"));
    return;
  }
  lib.replaceChildren(...songs.map(card));
}

function card(s) {
  const ready = s.status === "ready";
  const thumb = el("div", { class: "thumb", style: { backgroundImage: `url(/api/songs/${s.video_id}/thumb.jpg)` } },
    s.duration ? el("span", { class: "dur", text: fmtTime(s.duration) }) : null);
  const badges = el("div", { class: "row" },
    s.status !== "ready" ? el("span", { class: `badge ${s.status}`, text: s.status === "failed" ? "處理失敗" : "處理中" }) : null,
    s.language ? el("span", { class: "badge", text: LANG_NAMES[s.language] || s.language }) : null,
    s.lyrics_source ? el("span", { class: `badge ${s.lyrics_source}`, text: SOURCE_NAMES[s.lyrics_source] || s.lyrics_source }) : null,
    s.play_count ? el("span", { class: "badge", text: `唱過 ${s.play_count} 次` }) : null);
  const actions = el("div", { class: "actions" },
    ready ? el("a", { class: "btn primary", href: `/player?v=${s.video_id}`, text: "▶ 唱" }) : null,
    ready ? el("button", { class: "btn", text: "＋點歌", onclick: () => askSinger(s) }) : null,
    ready ? el("a", { class: "btn ghost", href: `/edit?v=${s.video_id}`, text: "歌詞" }) : null,
    ready ? el("a", { class: "btn ghost", href: `/chords?v=${s.video_id}`, text: "🎸 吉他譜" }) : null,
    ready ? el("a", { class: "btn ghost", href: `/api/songs/${s.video_id}/download`, download: true, title: "下載伴唱（原 Key，無人聲）", text: "⬇ 伴唱" }) : null,
    ready ? el("button", { class: "btn ghost", title: "下載伴唱影片（原 Key，含逐字歌詞）", text: "⬇ MP4", onclick: (ev) => downloadVideo(s.video_id, 0, ev.currentTarget) }) : null,
    s.status === "failed" ? el("button", { class: "btn", text: "重試", onclick: () => retry(s) }) : null,
    el("button", { class: "btn ghost danger", text: "刪除", onclick: () => del(s) }));
  return el("article", { class: "card", id: `song-${s.video_id}` }, thumb,
    el("div", { class: "body" },
      el("div", { class: "title", title: s.title || "", text: s.title || s.video_id }),
      s.artist ? el("div", { class: "small muted", text: s.artist }) : null,
      badges, actions));
}

function highlight(vid) {
  const c = document.getElementById(`song-${vid}`);
  if (c) { c.scrollIntoView({ behavior: "smooth", block: "center" }); c.style.outline = "3px solid var(--accent-2)";
    setTimeout(() => (c.style.outline = ""), 2000); }
}

async function retry(s) {
  try { await api(`/api/songs/${s.video_id}/retry`, { method: "POST" }); toast("重新處理中"); pollJobs(); loadSongs(); }
  catch (e) { toast(e.message, { error: true }); }
}

async function del(s) {
  if (!confirm(`刪除「${s.title || s.video_id}」？會一併刪除音檔與歌詞。`)) return;
  try { await api(`/api/songs/${s.video_id}`, { method: "DELETE" }); loadSongs(); loadQueue(); }
  catch (e) { toast(e.message, { error: true }); }
}

let st;
$("search").addEventListener("input", () => { clearTimeout(st); st = setTimeout(loadSongs, 250); });
$("sort").addEventListener("change", loadSongs);

// ---------------------------------------------------------------- queue
const drawer = $("drawer");
$("qbtn").addEventListener("click", () => { drawer.classList.add("open"); loadQueue(); });
$("qclose").addEventListener("click", () => drawer.classList.remove("open"));

let pendingSong = null;
function askSinger(s) {
  pendingSong = s;
  $("singerTitle").textContent = `點歌：${s.title || s.video_id}`;
  $("singer").value = localStorage.getItem("karaoke.singer") || "";
  $("singerDlg").showModal();
}
$("singerDlg").addEventListener("close", async () => {
  if ($("singerDlg").returnValue !== "ok" || !pendingSong) return;
  const singer = $("singer").value.trim();
  try { localStorage.setItem("karaoke.singer", singer); } catch (_) { /* storage may be blocked */ }
  try {
    await api("/api/queue", { method: "POST", body: { video_id: pendingSong.video_id, singer: singer || null } });
    toast("已加入點歌清單");
    loadQueue();
  } catch (e) { toast(e.message, { error: true }); }
});

async function loadQueue() {
  const items = await api("/api/queue");
  $("qcount").textContent = items.length;
  const ol = $("queue");
  if (!items.length) { ol.replaceChildren(el("li", { class: "muted", style: { display: "block" } }, "還沒有人點歌")); return; }
  ol.replaceChildren(...items.map((it, i) => el("li", {},
    el("div", { class: "t", text: `${i + 1}. ${it.title || it.video_id}` }),
    el("div", { class: "ops" },
      el("button", { class: "btn ghost", "aria-label": "上移", text: "↑", disabled: i === 0, onclick: () => move(it.pos, "up") }),
      el("button", { class: "btn ghost", "aria-label": "下移", text: "↓", disabled: i === items.length - 1, onclick: () => move(it.pos, "down") }),
      el("button", { class: "btn ghost danger", "aria-label": "移除", text: "✕", onclick: () => removeQ(it.pos) })),
    el("div", { class: "small muted", text: it.singer ? `🎤 ${it.singer}` : "" }))));
}
async function move(pos, direction) { await api("/api/queue/move", { method: "POST", body: { pos, direction } }); loadQueue(); }
async function removeQ(pos) { await api(`/api/queue/${pos}`, { method: "DELETE" }); loadQueue(); }
$("qclear").addEventListener("click", async () => {
  if (!confirm("清空點歌清單？")) return;
  await api("/api/queue", { method: "DELETE" }); loadQueue();
});
$("qstart").addEventListener("click", async () => {
  const r = await api("/api/queue/pop", { method: "POST" });
  if (!r) { toast("清單是空的"); return; }
  location.href = `/player?v=${r.video_id}&queue=1${r.singer ? `&singer=${encodeURIComponent(r.singer)}` : ""}`;
});

// ---------------------------------------------------------------- boot
loadSongs().catch((e) => toast(e.message, { error: true }));
loadQueue().catch(() => {});
pollJobs();

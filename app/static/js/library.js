import { api, toast, el, fmtTime, downloadVideo, LANG_NAMES } from "./api.js";
import { openMenu } from "./menu.js";
import { spring, project, rubberband, Velocity } from "./spring.js";
import { sheetMenu, backingMenu, downloadSheet } from "./downloads.js";

const $ = (id) => document.getElementById(id);
const STAGE = { queued: "排隊中", downloading: "下載中", separating: "分離人聲與伴奏", lyrics: "找歌詞",
  romanizing: "產生羅馬拼音", rendering: "收尾", done: "完成", failed: "失敗" };

let songs = [];
let failed = [];
let jobs = [];
let sort = "recent";
let jobsTimer = null;
let knownActive = new Set();

// ---------------------------------------------------------------- tabs (narrow layouts)
function showTab(tab) {
  document.body.classList.toggle("tab-queue", tab === "queue");
  const view = document.querySelector(tab === "queue" ? ".qcol" : ".libcol");
  view.classList.remove("enter"); void view.offsetWidth; view.classList.add("enter");
  for (const b of document.querySelectorAll(".tabbar [data-tab]")) {
    if (b.dataset.tab === tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  if (location.hash !== (tab === "queue" ? "#queue" : "")) history.replaceState(null, "", tab === "queue" ? "#queue" : location.pathname);
  scrollTo({ top: 0 });
}
for (const b of document.querySelectorAll(".tabbar [data-tab]")) b.addEventListener("click", () => showTab(b.dataset.tab));
if (location.hash === "#queue") showTab("queue");

// ---------------------------------------------------------------- add song
$("addform").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const url = $("url").value.trim();
  if (!url) return;
  try {
    const r = await api("/api/songs", { method: "POST", body: { url } });
    $("url").value = "";
    if (r.cached) { toast("這首歌已經在歌庫裡"); await loadSongs(); highlight(r.video_id); }
    else { toast("已加入，處理好就能唱"); pollJobs(); await loadSongs(); }
  } catch (e) { toast(e.message, { error: true }); }
});
document.addEventListener("paste", (ev) => {
  if (document.activeElement && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  const t = (ev.clipboardData || window.clipboardData).getData("text");
  if (/youtu\.?be/.test(t)) { showTab("library"); $("url").value = t.trim(); $("url").focus(); }
});

// ---------------------------------------------------------------- processing + failed
async function pollJobs() {
  clearTimeout(jobsTimer);
  try {
    const all = await api("/api/jobs?active=1");
    jobs = all.filter((j) => j.kind === "process" || j.priority <= 2);
    renderJobs();
    const ids = new Set(all.filter((j) => j.kind === "process").map((j) => j.video_id));
    for (const v of knownActive) if (!ids.has(v)) { await loadSongs(); break; }
    knownActive = ids;
    jobsTimer = setTimeout(pollJobs, all.length ? 2000 : 8000);
  } catch (e) { jobsTimer = setTimeout(pollJobs, 8000); }
}

function renderJobs() {
  const rows = jobs.map((j) => {
    const what = j.kind === "render" ? `轉調 ${j.params.semitone > 0 ? "+" : ""}${j.params.semitone}` :
      j.kind === "retranscribe" ? "重新辨識歌詞" : j.kind === "video" ? "製作伴唱影片" : j.kind === "chords" ? "辨識和弦" :
      j.kind === "align" ? "校正字幕" : STAGE[j.state] || j.state;
    return el("div", { class: "job" },
      el("div", { class: "t", text: j.title || j.video_id }),
      el("div", { class: "m", text: `${what} · ${j.progress || 0}%` }),
      el("div", { class: "bar", role: "progressbar", "aria-valuenow": j.progress || 0, "aria-valuemin": 0, "aria-valuemax": 100,
        "aria-label": `${j.title || j.video_id}：${what}` }, el("i", { style: { width: `${j.progress || 0}%` } })));
  });
  for (const s of failed) {
    rows.push(el("div", { class: "job" },
      el("div", { class: "t", text: s.title || s.video_id }),
      el("div", { class: "m bad", text: "⚠︎ 處理失敗" }),
      el("div", { class: "ops" },
        el("button", { class: "btn", text: "重試", onclick: () => retry(s) }),
        el("button", { class: "btn icon plain", "aria-label": `移除「${s.title || s.video_id}」`, text: "✕", onclick: () => del(s) }))));
  }
  $("jobsec").classList.toggle("hidden", rows.length === 0);
  $("jobs").replaceChildren(...rows);
}

// ---------------------------------------------------------------- library
async function loadSongs() {
  const q = $("search").value.trim();
  const all = await api(`/api/songs?q=${encodeURIComponent(q)}&sort=${sort}`);
  songs = all.filter((s) => s.status === "ready");
  failed = q ? [] : all.filter((s) => s.status === "failed");
  renderJobs();
  renderLib();
}

function renderLib() {
  $("libcount").textContent = songs.length ? `所有歌曲（${songs.length}）` : "所有歌曲";
  const lib = $("lib");
  if (!songs.length) {
    lib.replaceChildren(el("div", { class: "empty", style: { gridColumn: "1/-1" } },
      $("search").value ? "找不到符合的歌。" :
        el("div", {}, "還沒有歌。", el("br"), "把 YouTube 網址貼到上面，會自動分離人聲、找歌詞；一首約 1–3 分鐘。")));
    return;
  }
  lib.replaceChildren(...songs.map(row));
}

function row(s) {
  const href = `/player?v=${s.video_id}`;
  const meta = [s.artist, LANG_NAMES[s.language], s.play_count ? `唱過 ${s.play_count} 次` : null].filter(Boolean).join(" · ");
  const more = el("button", { class: "btn icon plain more", "aria-label": `「${s.title || s.video_id}」的更多動作`, "aria-haspopup": "menu", text: "⋯" });
  more.addEventListener("click", () => openMenu(more, [
    { label: "加到已點…", onClick: () => askSinger(s) },
    { label: "編輯歌詞", href: `/edit?v=${s.video_id}` },
    { label: "吉他譜", href: `/chords?v=${s.video_id}` },
    "-",
    { label: "下載伴唱（m4a）", href: `/api/songs/${s.video_id}/download`, download: true },
    { label: "下載伴唱影片（MP4）", onClick: () => downloadVideo(s.video_id, 0, more) },
    { label: "下載吉他譜（TXT）", onClick: () => downloadSheet(s.video_id, "txt", 0) },
    { label: "下載吉他譜（ChordPro）", onClick: () => downloadSheet(s.video_id, "cho", 0) },
    "-",
    { label: "刪除歌曲…", destructive: true, onClick: () => del(s) },
  ], { title: s.title || s.video_id }));
  const art = el("article", { class: "song", id: `song-${s.video_id}` },
    el("button", { class: "swipe-act", tabindex: -1, "aria-hidden": "true", text: "點歌", onclick: () => { closeSwipe(); askSinger(s); } }),
    el("a", { class: "thumb", href, tabindex: -1, "aria-hidden": "true", style: { backgroundImage: `url(/api/songs/${s.video_id}/thumb.jpg)` } },
      s.duration ? el("span", { class: "dur", text: fmtTime(s.duration) }) : null),
    el("div", { class: "info" },
      el("a", { class: "title", href, title: s.title || "", text: s.title || s.video_id }),
      meta ? el("div", { class: "meta", text: meta }) : null),
    el("div", { class: "acts" },
      el("a", { class: "btn primary", href, "aria-label": `唱「${s.title || s.video_id}」`, text: "唱" }),
      el("button", { class: "btn wide-only", text: "點歌", onclick: () => askSinger(s) }),
      el("a", { class: "btn wide-only", href: `/chords?v=${s.video_id}`, title: "開啟吉他譜", text: "🎸 吉他譜" }),
      dlBtn("⬇ 吉他譜", "下載吉他譜", (b) => sheetMenu(b, s.video_id, 0)),
      dlBtn("⬇ 伴唱", "下載伴唱", (b) => backingMenu(b, s.video_id, 0)),
      more));
  for (const a of art.querySelectorAll("a")) a.draggable = false;     // a native link drag would cancel the swipe
  art.addEventListener("pointerdown", (e) => swipeRow(e, art, s));
  return art;
}

// swipe a song to the left to queue it: partial swipe reveals 點歌, a full (or flicked) swipe does it
const ACT_W = 88;
let openRow = null;
function setX(art, x) {
  art.style.setProperty("--sx", `${x}px`);
  art._x = x;
}
function settle(art, to, velocity = 0, done) {
  art._anim && art._anim.stop();
  art._anim = spring({ from: art._x || 0, to, velocity, damping: Math.abs(velocity) > 400 ? 0.85 : 1, response: 0.3,
    onUpdate: (v) => setX(art, v), onComplete: () => { art._anim = null; art.classList.toggle("swiped", to !== 0); done && done(); } });
}
function closeSwipe(except) { if (openRow && openRow !== except) { settle(openRow, 0); openRow = null; } }
document.addEventListener("pointerdown", (e) => { if (openRow && !openRow.contains(e.target)) closeSwipe(); }, true);

function swipeRow(e, art, s) {
  if (e.button > 0 || matchMedia("(min-width: 700px)").matches || e.target.closest(".swipe-act")) return;
  const x0 = e.clientX, y0 = e.clientY, base = art._anim ? art._anim.value : (art._x || 0), vel = new Velocity();
  let mode = null;
  const W = art.offsetWidth;
  const move = (ev) => {
    const dx = ev.clientX - x0, dy = ev.clientY - y0;
    if (!mode) {
      if (Math.hypot(dx, dy) < 10) return;                       // hysteresis before deciding
      mode = Math.abs(dx) > Math.abs(dy) * 1.2 ? "x" : "scroll";
      if (mode === "scroll") return cleanup();
      closeSwipe(art);
      art._anim && art._anim.stop(); art._anim = null;
      art.setPointerCapture(ev.pointerId);
    }
    vel.add(ev.clientX, 0);
    let x = base + dx;
    if (x > 0) x = rubberband(x, W);
    art.classList.toggle("armed", x < -W * 0.55);
    setX(art, x);
  };
  const up = () => {
    cleanup();
    if (mode !== "x") return;
    const v = vel.get().x, landing = art._x + project(v);
    const swallow = (c) => { c.preventDefault(); c.stopPropagation(); };
    art.addEventListener("click", swallow, { capture: true, once: true });
    setTimeout(() => art.removeEventListener("click", swallow, { capture: true }), 0);
    art.classList.remove("armed");
    if (landing < -W * 0.55) {                                    // full swipe: queue it, then spring back home
      settle(art, -W, v, () => { askSinger(s); settle(art, 0); });
      openRow = null;
    } else if (landing < -ACT_W / 2) { settle(art, -ACT_W, v); openRow = art; }
    else { settle(art, 0, v); if (openRow === art) openRow = null; }
  };
  const cleanup = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); removeEventListener("pointercancel", up); };
  addEventListener("pointermove", move); addEventListener("pointerup", up); addEventListener("pointercancel", up);
}

function dlBtn(text, label, open) {
  const b = el("button", { class: "btn wide-only", "aria-label": label, "aria-haspopup": "menu", title: label, text });
  b.addEventListener("click", () => open(b));
  return b;
}

function highlight(vid) {
  showTab("library");
  const c = document.getElementById(`song-${vid}`);
  if (c) { c.scrollIntoView({ behavior: "smooth", block: "center" }); c.style.outline = `3px solid var(--accent)`;
    setTimeout(() => (c.style.outline = ""), 2000); }
}

async function retry(s) {
  try { await api(`/api/songs/${s.video_id}/retry`, { method: "POST" }); toast("重新處理中"); pollJobs(); loadSongs(); }
  catch (e) { toast(e.message, { error: true }); }
}

async function del(s) {
  if (!confirm(`刪除「${s.title || s.video_id}」？音檔、歌詞和吉他譜都會一起刪掉，無法復原。`)) return;
  try { await api(`/api/songs/${s.video_id}`, { method: "DELETE" }); loadSongs(); loadQueue(); }
  catch (e) { toast(e.message, { error: true }); }
}

let st;
$("search").addEventListener("input", () => { clearTimeout(st); st = setTimeout(loadSongs, 250); });
for (const b of $("sort").querySelectorAll("button")) {
  b.addEventListener("click", () => {
    sort = b.dataset.v;
    for (const x of $("sort").querySelectorAll("button")) x.setAttribute("aria-pressed", String(x === b));
    loadSongs();
  });
}

// ---------------------------------------------------------------- 已點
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
    toast(`已點：${pendingSong.title || pendingSong.video_id}`);
    loadQueue();
  } catch (e) { toast(e.message, { error: true }); }
});

async function loadQueue() {
  const items = await api("/api/queue");
  $("qbadge").textContent = items.length;
  $("qbadge").classList.toggle("hidden", !items.length);
  $("qfoot").classList.toggle("hidden", !items.length);
  const first = items[0];
  $("upnext").classList.toggle("hidden", !first);
  if (first) {
    $("upnextTitle").textContent = first.title || first.video_id;
    $("upnextSinger").textContent = first.singer ? `🎤 ${first.singer}` : "";
  }
  const ol = $("queue");
  if (!items.length) {
    ol.replaceChildren(el("li", { class: "nothing" }, "還沒有人點歌。在歌曲的 ⋯ 選「加到已點」，唱完會自動接下一首。"));
    return;
  }
  ol.replaceChildren(...items.map((it, i) => {
    const grip = el("button", { class: "btn icon plain grip", "aria-label": `調整「${it.title || it.video_id}」的順序：拖曳，或用上下鍵`,
      title: "拖曳調整順序（也可以用 ↑ ↓ 鍵）", text: "≡" });
    const li = el("li", { "data-pos": it.pos },
      el("span", { class: "n", text: String(i + 1) }),
      el("div", { class: "t", text: it.title || it.video_id }),
      el("div", { class: "ops" },
        el("button", { class: "btn icon plain", "aria-label": `移除「${it.title || it.video_id}」`, text: "✕", onclick: () => removeQ(it.pos) }),
        grip),
      el("div", { class: "s", text: it.singer ? `🎤 ${it.singer}` : "" }));
    grip.addEventListener("pointerdown", (e) => dragQueue(e, li));
    grip.addEventListener("keydown", async (e) => {
      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
      e.preventDefault();
      await move(it.pos, e.key === "ArrowUp" ? "up" : "down");
      const rows = [...$("queue").children], j = Math.max(0, Math.min(rows.length - 1, i + (e.key === "ArrowUp" ? -1 : 1)));
      rows[j]?.querySelector(".grip")?.focus();
    });
    return li;
  }));
}

// drag to reorder: the row stays under the finger, neighbours spring out of the way, the drop springs home
let queueBusy = false;
function dragQueue(e, li) {
  if (e.button > 0 || queueBusy) return;
  e.preventDefault();
  const ol = $("queue"), rows = [...ol.children], from = rows.indexOf(li);
  const rects = rows.map((r) => r.getBoundingClientRect());
  const startY = e.clientY, vel = new Velocity();
  const offsets = rows.map(() => 0), anims = rows.map(() => null);
  let to = from, dy = 0;
  e.currentTarget.setPointerCapture(e.pointerId);
  li.classList.add("lifted");                                   // instant feedback on press
  const slide = (k, target) => {
    if (offsets[k] === target && !anims[k]) return;
    anims[k] && anims[k].stop();
    const start = anims[k] ? anims[k].value : offsets[k];
    offsets[k] = target;
    anims[k] = spring({ from: start, to: target, response: 0.25, onUpdate: (v) => { rows[k].style.transform = `translate3d(0,${v}px,0)`; },
      onComplete: () => { anims[k] = null; } });
  };
  const move = (ev) => {
    vel.add(0, ev.clientY);
    const top = rects[0].top - rects[from].top, bottom = rects[rects.length - 1].top - rects[from].top;
    let d = ev.clientY - startY;
    if (d < top) d = top - rubberband(top - d, 120); else if (d > bottom) d = bottom + rubberband(d - bottom, 120);
    dy = d;
    li.style.transform = `translate3d(0,${dy}px,0) scale(1.02)`;
    const mid = rects[from].top + rects[from].height / 2 + dy;
    to = Math.max(0, Math.min(rows.length - 1, rects.findLastIndex((r) => mid > r.top) ));
    const h = rects[from].height + (rects[1] ? rects[1].top - rects[0].bottom : 0);
    rows.forEach((r, k) => { if (k !== from) slide(k, k > from && k <= to ? -h : k < from && k >= to ? h : 0); });
  };
  const up = async () => {
    removeEventListener("pointermove", move); removeEventListener("pointerup", up); removeEventListener("pointercancel", up);
    const target = rects[to].top - rects[from].top;
    li.classList.remove("lifted");
    await new Promise((res) => spring({ from: dy, to: target, velocity: vel.get().y, response: 0.28,
      onUpdate: (v) => { li.style.transform = `translate3d(0,${v}px,0)`; }, onComplete: res }));
    if (to !== from) {
      queueBusy = true;
      try {
        let list = await api("/api/queue");
        for (let k = 0; k < Math.abs(to - from); k++) {
          const idx = from + (to < from ? -k : k);              // payloads swap, so the song walks through the slots
          list = await api("/api/queue/move", { method: "POST", body: { pos: list[idx].pos, direction: to < from ? "up" : "down" } });
        }
      }
      catch (err) { toast(err.message, { error: true }); }
      finally { queueBusy = false; }
    }
    anims.forEach((a) => a && a.stop());
    await loadQueue();
  };
  addEventListener("pointermove", move); addEventListener("pointerup", up); addEventListener("pointercancel", up);
}
async function move(pos, direction) { await api("/api/queue/move", { method: "POST", body: { pos, direction } }); await loadQueue(); }
async function removeQ(pos) { await api(`/api/queue/${pos}`, { method: "DELETE" }); loadQueue(); }
$("qclear").addEventListener("click", async () => {
  if (!confirm("清空已點的歌？")) return;
  await api("/api/queue", { method: "DELETE" }); loadQueue();
});
$("qstart").addEventListener("click", async () => {
  const r = await api("/api/queue/pop", { method: "POST" });
  if (!r) { toast("已點是空的"); return; }
  location.href = `/player?v=${r.video_id}&queue=1${r.singer ? `&singer=${encodeURIComponent(r.singer)}` : ""}`;
});

// ---------------------------------------------------------------- boot
loadSongs().catch((e) => toast(e.message, { error: true }));
loadQueue().catch(() => {});
pollJobs();

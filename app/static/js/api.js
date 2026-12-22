// Fetch wrapper: JSON in/out, 401 → login page, error envelope → Error(message)
export class ApiError extends Error {
  constructor(status, code, message, body) { super(message); this.status = status; this.code = code; this.body = body; }
}

export async function api(path, { method = "GET", body, raw = false, headers = {} } = {}) {
  const opts = { method, headers: { ...headers }, credentials: "same-origin" };
  if (body !== undefined) {
    if (typeof body === "string") { opts.body = body; opts.headers["Content-Type"] ||= "text/plain"; }
    else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  }
  const r = await fetch(path, opts);
  if (r.status === 401 && !path.startsWith("/api/login")) {
    location.href = `/login.html?next=${encodeURIComponent(location.pathname + location.search)}`;
    throw new ApiError(401, "unauthorized", "請先登入");
  }
  if (raw) return r;
  if (r.status === 204) return null;
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    const e = data && data.error ? data.error : { code: "http_" + r.status, message: String(data).slice(0, 200) };
    throw new ApiError(r.status, e.code, e.message, data);
  }
  return Object.defineProperty(data ?? {}, "__status", { value: r.status, enumerable: false });
}

export function toast(msg, { error = false, ms = 3500 } = {}) {
  let box = document.getElementById("toast");
  if (!box) { box = document.createElement("div"); box.id = "toast"; document.body.appendChild(box); }
  const t = document.createElement("div");
  t.className = "t" + (error ? " err" : "");
  t.textContent = msg;
  box.appendChild(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 220); }, ms);
}

// scroll edge: hairline under the nav bar only while content is actually underneath it
const edge = () => document.documentElement.classList.toggle("scrolled", scrollY > 2);
addEventListener("scroll", edge, { passive: true }); edge();

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function fmtTime(sec) {
  if (!isFinite(sec) || sec < 0) sec = 0;
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

export const LANG_NAMES = { zh: "中文", ja: "日文", ko: "韓文", en: "英文", yue: "粵語", und: "未知" };
export const SOURCE_NAMES = { lrclib: "LRCLIB", asr: "語音辨識", manual: "手動", lrc: "LRC" };

export function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") Object.assign(e.style, v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) e.append(c.nodeType ? c : String(c));
  return e;
}

export async function waitJob(jobId, onUpdate, { interval = 1000, timeoutMs = 30 * 60 * 1000 } = {}) {
  const t0 = Date.now();
  for (;;) {
    const j = await api(`/api/jobs/${jobId}`);
    onUpdate && onUpdate(j);
    if (j.state === "done") return j;
    if (j.state === "failed") throw new ApiError(500, "job_failed", j.error || "處理失敗");
    if (Date.now() - t0 > timeoutMs) throw new ApiError(504, "timeout", "等待逾時");
    await sleep(interval);
  }
}

// 伴唱 MP4: made on the server the first time (≈1 min), then downloaded; cached until the lyrics change
export async function downloadVideo(vid, semitone, btn) {
  const label = btn.textContent;
  btn.disabled = true;
  try {
    const r = await api(`/api/songs/${vid}/video`, { method: "POST", body: { semitone } });
    if (r.job_id) {
      toast("正在製作 MP4，好了會自動下載", { ms: 5000 });
      await waitJob(r.job_id, (j) => { btn.textContent = j.state === "queued" ? "排隊中" : `${j.progress || 0}%`; });
    }
    const a = el("a", { href: `/api/songs/${vid}/download?format=mp4&semitone=${semitone}`, download: true });
    document.body.append(a); a.click(); a.remove();
  } catch (e) { toast(`MP4 製作失敗：${e.message}`, { error: true }); }
  finally { btn.disabled = false; btn.textContent = label; }
}

// 字幕校正 report → one line of zh-TW (mirrors autoalign.summary_zh)
export function summaryZh(rep) {
  if (!rep) return "";
  const st = rep.stages || [];
  const parts = [];
  if (st.includes("offset") && rep.offset_s != null) parts.push(`位移 ${rep.offset_s >= 0 ? "+" : ""}${rep.offset_s.toFixed(1)} 秒`);
  if (rep.drift && Math.abs(rep.drift - 1) > 1e-4) parts.push(`速度修正 ${((rep.drift - 1) * 100).toFixed(1)}%`);
  if (rep.asr_matched != null) parts.push(`對上 ${Math.round(rep.asr_matched * 100)}% 字${st.includes("asr") ? "" : "（太少，未採用）"}`);
  if (rep.asr_skipped === "asr_unavailable") parts.push("語音辨識連不上，只做時間位移");
  if (rep.snapped_starts) parts.push(`${rep.snapped_starts} 行起點對齊人聲`);
  if (rep.low_conf_lines) parts.push(`${rep.low_conf_lines} 行低信心`);
  if (rep.score_before != null && rep.score_after != null) parts.push(`吻合度 ${Math.round(rep.score_before * 100)}→${Math.round(rep.score_after * 100)}`);
  let out = parts.join("、") || "沒有可調整的地方";
  if (!rep.applied) {
    const why = { score_regressed: "結果比原本差，未套用", no_vocals: "找不到人聲", no_lyrics: "沒有歌詞",
      nothing_to_do: "偵測不到明確的位移", invalid_result: "結果無效，未套用" }[rep.reason] || "未套用";
    out = `${why}（${out}）`;
  }
  return out;
}

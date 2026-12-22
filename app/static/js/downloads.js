// Shared download actions (player, library, sheet page): backing track m4a / MP4, guitar sheet TXT / ChordPro.
import { api, toast, waitJob, downloadVideo } from "./api.js";
import { exportSheet, suggestCapo } from "./chords.js";
import { openMenu } from "./menu.js";

export function saveText(name, text) {
  const url = URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/plain;charset=utf-8" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function sheetPrefs(vid) {
  try { const p = JSON.parse(localStorage.getItem("karaoke.sheet") || "{}"); return { simple: !!p.simple, capo: p.songs?.[vid]?.capo }; }
  catch (_) { return { simple: false }; }
}

/** Chords for a song, recognising them first if needed. */
export async function getChords(vid, onWait) {
  let r = await api(`/api/songs/${vid}/chords`);
  if (r.chords) return r.chords;
  onWait && onWait();
  const j = r.job || await api(`/api/songs/${vid}/chords`, { method: "POST", body: {} });
  const id = j.id || j.job_id;
  if (id) await waitJob(id, null, { interval: 1500 });
  r = await api(`/api/songs/${vid}/chords`);
  if (!r.chords) throw new Error("和弦辨識失敗");
  return r.chords;
}

/** Download the guitar sheet in the given sounding key, with the capo the person chose on the sheet page (or the suggested one). */
export async function downloadSheet(vid, format = "txt", shift = 0) {
  try {
    const [song, lyrics, doc] = await Promise.all([
      api(`/api/songs/${vid}`), api(`/api/songs/${vid}/lyrics`).catch(() => null),
      getChords(vid, () => toast("第一次下載吉他譜：正在辨識和弦（約 10–40 秒）", { ms: 5000 })),
    ]);
    const p = sheetPrefs(vid);
    const capo = p.capo ?? suggestCapo(doc.changes, shift, doc.duration, p.simple);
    const { name, text } = exportSheet(format, { song, vid, lyrics, doc, shift, capo, simple: p.simple });
    saveText(name, text);
  } catch (e) { toast(`吉他譜下載失敗：${e.message}`, { error: true }); }
}

export function sheetMenu(button, vid, shift = 0) {
  openMenu(button, [
    { label: "吉他譜（文字檔 TXT）", onClick: () => downloadSheet(vid, "txt", shift) },
    { label: "吉他譜（ChordPro，給吉他 App）", onClick: () => downloadSheet(vid, "cho", shift) },
    { label: "開啟吉他譜（可列印成 PDF）", href: `/chords?v=${vid}&key=${shift}` },
  ], { title: "下載吉他譜" });
}

export function backingMenu(button, vid, shift = 0) {
  openMenu(button, [
    { label: "伴唱音檔（m4a）", href: `/api/songs/${vid}/download?semitone=${shift}`, download: true },
    { label: "伴唱影片（MP4，含字幕）", onClick: () => downloadVideo(vid, shift, button) },
  ], { title: shift ? `下載伴唱（Key ${shift > 0 ? "+" : ""}${shift}）` : "下載伴唱（原 Key）" });
}

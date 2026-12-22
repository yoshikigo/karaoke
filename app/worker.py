"""Single background worker: serialises all heavy work (download, Demucs on GPU, ASR, rubberband)."""
from __future__ import annotations

import logging
import shutil
import threading
import time
import traceback
from pathlib import Path

from .config import Settings
from .db import DB
from .pipeline import align, lrclib, render, youtube
from .pipeline.asr import ASRClient, cut_clip, parse_response, split_chunks
from .pipeline.store import SongPaths, finalize_doc, new_doc, read_json, write_json

log = logging.getLogger("karaoke.worker")

STAGE_RANGES = {
    "downloading": (5, 25), "separating": (25, 60), "lyrics": (60, 85),
    "romanizing": (85, 90), "rendering": (90, 98), "aligning": (5, 95),
}


class JobFailed(Exception):
    pass


class Worker:
    def __init__(self, settings: Settings, db: DB, asr: ASRClient | None = None):
        self.s = settings
        self.db = db
        self.asr = asr or ASRClient(settings.asr_base_url, settings.asr_model_zh, settings.asr_model_other,
                                    settings.asr_timeout)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.current: str | None = None
        self.last_beat = time.time()

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.db.requeue_running()
        shutil.rmtree(self.s.tmp_dir, ignore_errors=True)
        self.s.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.thread = threading.Thread(target=self._loop, name="karaoke-worker", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.last_beat = time.time()
            job = self.db.next_job()
            if not job:
                self._wake.wait(2.0)
                self._wake.clear()
                continue
            self.run_job(job)

    # ------------------------------------------------------------ job run
    def _set(self, jid: str, state: str | None = None, frac: float | None = None, message: str | None = None):
        f: dict = {}
        if state:
            f["state"] = state
            f["stage"] = state
            if state in STAGE_RANGES:
                f["progress"] = STAGE_RANGES[state][0]
        if frac is not None and state is None:
            st = (self.db.get_job(jid) or {}).get("state")
            if st in STAGE_RANGES:
                lo, hi = STAGE_RANGES[st]
                f["progress"] = int(lo + (hi - lo) * max(0.0, min(1.0, frac)))
        if message is not None:
            f["message"] = message
        self.db.update_job(jid, **f)

    def run_job(self, job: dict) -> None:
        jid = job["id"]
        self.current = jid
        self.db.update_job(jid, started_at=time.time(), error=None)
        try:
            kind = job["kind"]
            if kind == "process":
                self.process(job)
            elif kind == "render":
                self.do_render(job)
            elif kind == "chords":
                self.do_chords(job)
            elif kind == "video":
                self.do_video(job)
            elif kind == "retranscribe":
                self.retranscribe(job)
            elif kind == "align":
                self.do_align(job)
            else:
                raise JobFailed(f"unknown job kind {kind}")
            self.db.update_job(jid, state="done", stage="done", progress=100, finished_at=time.time())
        except Exception as e:  # noqa: BLE001
            msg = str(e) or e.__class__.__name__
            log.error("job %s failed: %s\n%s", jid, msg, traceback.format_exc())
            self.db.update_job(jid, state="failed", stage="failed", error=msg[:1000], finished_at=time.time())
            if job["kind"] == "process":
                self.db.upsert_song(job["video_id"], status="failed")
        finally:
            self.current = None
            shutil.rmtree(self.s.tmp_dir / jid, ignore_errors=True)

    # ------------------------------------------------------------ process
    def process(self, job: dict) -> None:
        jid, vid = job["id"], job["video_id"]
        sp = SongPaths(self.s.data_dir, vid)
        sp.mkdirs()
        tmp = self.s.tmp_dir / jid
        self.db.upsert_song(vid, status="processing")

        # 1) download
        self._set(jid, "downloading", message="下載中")
        info = read_json(sp.info)
        if not sp.source.is_file() or not info:
            info = self.stage_download(jid, vid, sp, tmp)
        self.db.upsert_song(vid, title=info.get("title"), uploader=info.get("uploader") or info.get("channel"),
                            duration=info.get("duration"))

        # 2) separate
        self._set(jid, "separating", message="分離人聲與伴奏")
        if not (sp.has_stems() and sp.asr_mp3.is_file()):
            self.stage_separate(jid, sp)
        env = read_json(sp.envelope)
        if not env:
            env = self.stage_envelope(sp)

        # 3) lyrics
        self._set(jid, "lyrics", message="取得歌詞")
        doc = read_json(sp.lyrics)
        if not doc:
            doc = self.stage_lyrics(jid, vid, sp, info, env, tmp)

        # 4) romanize + finalize
        self._set(jid, "romanizing", message="產生羅馬拼音")
        doc = finalize_doc(doc, self.s.zh_convert, env)
        write_json(sp.lyrics, doc)
        if not doc.get("align"):
            self._set(jid, message="校正字幕與導唱同步")
            aligned = self.import_align(jid, sp, doc, env)
            if aligned is not doc:
                doc = aligned
                write_json(sp.lyrics, doc)
        track, artist = lrclib.guess_track_artist(info)
        self.db.upsert_song(vid, language=doc.get("language"), lyrics_source=doc.get("source"),
                            artist=info.get("artist") or artist, title=info.get("title"))

        # 5) done → prerender common keys in idle time
        self._set(jid, "rendering", message="完成")
        self.db.upsert_song(vid, status="ready")
        if not sp.chords.is_file() and not self.db.find_active_job(vid, "chords"):
            self.db.create_job(vid, "chords", {}, priority=8)
        for n in range(1, max(0, self.s.prerender_semitones) + 1):
            for st in (-n, n):
                if not render.is_rendered(self.s.data_dir, vid, st) and \
                        not self.db.find_active_job(vid, "render", {"semitone": st}):
                    self.db.create_job(vid, "render", {"semitone": st}, priority=9)

    def stage_download(self, jid: str, vid: str, sp: SongPaths, tmp: Path) -> dict:
        cookie = youtube.prepare_cookies(self.s.ytdlp_cookies, tmp)
        info = youtube.fetch_info(vid, self.s.max_duration, cookie)
        audio, thumb = youtube.download_audio(vid, tmp, cookie, progress=lambda f: self._set(jid, frac=f))
        shutil.move(str(audio), sp.source)
        if thumb:
            shutil.move(str(thumb), sp.thumb)
        write_json(sp.info, info)
        return info

    def stage_separate(self, jid: str, sp: SongPaths) -> None:
        from .pipeline.separate import separate

        dev = separate(sp.source, sp.stems, sp.asr_mp3, self.s.demucs_model, self.s.demucs_device,
                       self.s.demucs_segment, progress=lambda f: self._set(jid, frac=f))
        self._set(jid, message=f"分離完成（{dev}）")

    def stage_envelope(self, sp: SongPaths) -> dict:
        from .pipeline.envelope import compute_envelope

        env = compute_envelope(sp.asr_mp3)
        write_json(sp.envelope, env)
        return env

    def stage_lyrics(self, jid: str, vid: str, sp: SongPaths, info: dict, env: dict, tmp: Path,
                     force_asr: bool = False, language: str | None = None) -> dict:
        duration = float(info.get("duration") or 0) or None
        if self.s.lrclib_enabled and not force_asr:
            self._set(jid, message="搜尋 LRCLIB 同步歌詞")
            doc = self.try_lrclib(vid, info, duration)
            if doc:
                write_json(sp.lyrics_lrclib, doc)
                return doc
        doc = self.run_asr(jid, vid, sp, info, env, tmp, language)
        write_json(sp.lyrics_asr, doc)
        return doc

    def try_lrclib(self, vid: str, info: dict, duration: float | None,
                   track: str | None = None, artist: str | None = None) -> dict | None:
        gt, ga = lrclib.guess_track_artist(info)
        try:
            c = lrclib.search(self.s.lrclib_url, track or gt, artist or ga, info.get("title"), duration,
                              self.s.lrclib_duration_tol)
        except Exception as e:  # noqa: BLE001
            log.warning("lrclib failed: %s", e)
            return None
        if not c:
            return None
        lines, _gaps = align.parse_lrc(c["syncedLyrics"], duration)
        if not lines:
            return None
        from .pipeline.romanize import detect_language_from_text

        lang = detect_language_from_text(" ".join(l["text"] for l in lines))
        doc = new_doc(vid, lang, "lrclib", lines)
        doc["lrclib"] = {"id": c.get("id"), "track": c.get("trackName"), "artist": c.get("artistName")}
        return doc

    def run_asr(self, jid: str, vid: str, sp: SongPaths, info: dict, env: dict, tmp: Path,
                language: str | None = None) -> dict:
        segments, words, model, language = self.transcribe_vocals(jid, sp, info, env, tmp, language)
        lines = align.segments_to_lines(segments, words or None)
        doc = new_doc(vid, language, "asr", lines)
        doc["asr"] = {"model": model, "word_timestamps": bool(words)}
        return doc

    def transcribe_vocals(self, jid: str, sp: SongPaths, info: dict, env: dict, tmp: Path,
                          language: str | None = None) -> tuple[list, list, str, str]:
        """Run asr-server over the vocals stem. Writes asr/response.json (+ meta for cache reuse)."""
        tmp.mkdir(parents=True, exist_ok=True)
        model_zh, model_other = self.asr.pick_models()
        secs = env.get("vocal_sections") or []
        if not language:
            self._set(jid, message="偵測語言")
            start = secs[0][0] if secs else 30.0
            # middle of the first long vocal section
            long = next((s for s in secs if s[1] - s[0] > 20), secs[0] if secs else [start, start + 30])
            mid = max(0.0, (long[0] + long[1]) / 2 - 15)
            clip = cut_clip(sp.asr_mp3, tmp / "detect.mp3", mid, 30)
            try:
                language, _ = self.asr.detect_language(clip, model_other)
            except Exception as e:  # noqa: BLE001
                raise JobFailed(f"asr-server 無法連線或回應錯誤：{e}") from e
            if not language:
                from .pipeline.romanize import detect_language_from_text
                language = detect_language_from_text(info.get("title") or "")
        model = model_zh if language in ("zh", "yue") else model_other
        self._set(jid, message=f"語音辨識（{language}, {model}）")
        prompt = " ".join(x for x in (info.get("artist"), info.get("track") or info.get("title")) if x)
        duration = float(info.get("duration") or 0)
        segments, words, raw = [], [], []
        chunks = split_chunks(sp.asr_mp3, tmp, duration)
        for i, (path, off) in enumerate(chunks):
            try:
                res = self.asr.transcribe(path, model, language=language, prompt=prompt, words=True)
            except Exception as e:  # noqa: BLE001
                raise JobFailed(f"asr-server 轉錄失敗：{e}") from e
            res["_offset"] = off
            raw.append(res)
            segs, ws = parse_response(res)
            for s in segs:
                if s["end"] <= 0:  # untimed fallback
                    s["start"], s["end"] = 0.0, (duration - off) if len(chunks) == 1 else 600.0
                s["start"] += off
                s["end"] += off
            for w in ws:
                w["start"] += off
                w["end"] += off
            segments += segs
            words += ws
            self._set(jid, frac=(i + 1) / len(chunks))
        write_json(sp.asr_json, raw if len(raw) > 1 else raw[0])
        st = sp.asr_mp3.stat()
        write_json(sp.asr_meta, {"mp3_size": st.st_size, "mp3_mtime": st.st_mtime, "model": model,
                                 "language": language, "at": time.time()})
        return segments, words, model, language

    def cached_asr(self, sp: SongPaths, language: str | None) -> tuple[list, list, str, str] | None:
        """Reuse asr/response.json if it was produced from the current vocals mp3 (and language)."""
        meta = read_json(sp.asr_meta)
        raw = read_json(sp.asr_json)
        if not raw or not sp.asr_mp3.is_file():
            return None
        st = sp.asr_mp3.stat()
        if meta:
            if meta.get("mp3_size") != st.st_size or abs(meta.get("mp3_mtime", 0) - st.st_mtime) > 1:
                return None
            if language and meta.get("language") and meta["language"] != language:
                return None
        elif sp.asr_json.stat().st_mtime < st.st_mtime:
            return None
        segments, words = [], []
        for res in raw if isinstance(raw, list) else [raw]:
            off = float(res.get("_offset", 0.0))
            segs, ws = parse_response(res)
            for x in segs:
                x["start"] += off
                x["end"] += off
            for w in ws:
                w["start"] += off
                w["end"] += off
            segments += segs
            words += ws
        first = raw[0] if isinstance(raw, list) else raw
        lang = (meta or {}).get("language") or first.get("language")
        return segments, words, (meta or {}).get("model", "?"), lang

    # ------------------------------------------------------------ 字幕校正
    def do_align(self, job: dict) -> None:
        from .pipeline import autoalign

        jid, vid = job["id"], job["video_id"]
        params = job.get("params") or {}
        stages = list(params.get("stages") or autoalign.ALL_STAGES)
        sp = SongPaths(self.s.data_dir, vid)
        doc = read_json(sp.lyrics)
        if not doc:
            raise JobFailed("這首歌還沒有歌詞")
        if not sp.asr_mp3.is_file():
            raise JobFailed("找不到人聲音軌，請先重新處理歌曲")
        self._set(jid, "aligning", message="分析人聲")
        env = read_json(sp.envelope) or self.stage_envelope(sp)
        new, report = self.align_doc(jid, sp, doc, env, stages, bool(params.get("force")), params.get("language"))
        if report["applied"]:
            write_json(sp.lyrics_backup, doc)
            write_json(sp.lyrics, new)
        self._set(jid, message=autoalign.summary_zh(report))

    def align_doc(self, jid: str, sp: SongPaths, doc: dict, env: dict, stages: list[str], force: bool = False,
                  language: str | None = None) -> tuple[dict, dict]:
        """Align lyrics to the vocals stem (字幕 ↔ 導唱). Returns (doc, report); writes align.json only."""
        from .pipeline import autoalign

        coarse = autoalign.coarse_env(env)
        fine = autoalign.load_or_build_fine_env(sp.asr_mp3, sp.envelope_fine)
        self._set(jid, frac=0.15)
        asr = None
        asr_error = None
        lang = language or (doc.get("language") if doc.get("language") not in (None, "und") else None)
        if "asr" in stages:
            segs = words = None
            lang2 = None
            cached = self.cached_asr(sp, lang)
            if cached:
                segs, words, _m, lang2 = cached
                self._set(jid, message="使用已有的語音辨識結果")
            else:
                info = read_json(sp.info, {}) or {}
                try:
                    self._set(jid, message="辨識導唱人聲（校正字幕用）")
                    segs, words, _m, lang2 = self.transcribe_vocals(jid, sp, info, env, self.s.tmp_dir / jid, lang)
                except JobFailed as e:
                    # asr-server down: still do offset + snap
                    log.warning("align: ASR unavailable, continuing without it: %s", e)
                    asr_error = str(e)
            if segs is not None:
                asr = (segs, words)
            lang = lang or lang2
        self._set(jid, frac=0.8)
        self._set(jid, message="對齊字幕與導唱")
        new, report = autoalign.run_alignment(doc, coarse, fine, asr, lang, stages, force)
        if asr_error:
            report["asr_skipped"] = "asr_unavailable"
        write_json(sp.align_report, report)
        if report["applied"]:
            new = finalize_doc(new, self.s.zh_convert, env)
            new["align"] = report
        return (new if report["applied"] else doc), report

    def import_align(self, jid: str, sp: SongPaths, doc: dict, env: dict) -> dict:
        """Right after lyrics are imported: make 字幕 match 導唱 before anyone sings. Never raises."""
        mode = self.s.align_on_import
        if mode == "off" or doc.get("align") or not sp.asr_mp3.is_file():
            return doc
        src = doc.get("source")
        if src in ("lrclib", "lrc", "manual"):
            stages = ["offset", "asr", "snap"] if mode == "full" else ["offset", "snap"]
        elif src == "asr":
            # times already come from the vocals; anchor words (cached ASR, no extra call) + snap starts
            stages = ["asr", "snap"]
        else:
            return doc
        try:
            new, rep = self.align_doc(jid, sp, doc, env, stages)
            return new
        except Exception as e:  # noqa: BLE001
            log.warning("import align failed: %s", e)
            return doc

    # ------------------------------------------------------------ other kinds
    def retranscribe(self, job: dict) -> None:
        jid, vid = job["id"], job["video_id"]
        sp = SongPaths(self.s.data_dir, vid)
        if not sp.asr_mp3.is_file():
            raise JobFailed("找不到人聲音軌，請先重新處理歌曲")
        info = read_json(sp.info, {})
        env = read_json(sp.envelope) or self.stage_envelope(sp)
        self._set(jid, "lyrics", message="重新語音辨識")
        doc = self.stage_lyrics(jid, vid, sp, info, env, self.s.tmp_dir / jid, force_asr=True,
                                language=(job.get("params") or {}).get("language"))
        self._set(jid, "romanizing")
        doc = finalize_doc(doc, self.s.zh_convert, env)
        old = read_json(sp.lyrics)
        if old:
            write_json(sp.lyrics_backup, old)
            doc["offset_ms"] = old.get("offset_ms", 0)
        write_json(sp.lyrics, doc)
        self.db.upsert_song(vid, language=doc["language"], lyrics_source="asr")

    def do_render(self, job: dict) -> None:
        jid, vid = job["id"], job["video_id"]
        n = int((job.get("params") or {}).get("semitone", 0))
        self._set(jid, "rendering", message=f"轉調 {n:+d}")
        render.render(self.s.data_dir, vid, n)

    def do_video(self, job: dict) -> None:
        from .pipeline import video

        jid, vid = job["id"], job["video_id"]
        n = int((job.get("params") or {}).get("semitone", 0))
        self._set(jid, "rendering", message="製作伴唱 MP4")
        self.db.update_job(jid, progress=0)
        render.render(self.s.data_dir, vid, n)
        last = 0

        def prog(f: float) -> None:
            nonlocal last
            if int(f * 99) > last:
                last = int(f * 99)
                self.db.update_job(jid, progress=last)

        video.make_video(self.s.data_dir, vid, n, self.db.get_song(vid) or {}, self.s.tmp_dir / jid, prog)

    def do_chords(self, job: dict) -> None:
        """吉他譜: recognise chords on the backing track. A hand-edited sheet is only replaced when forced."""
        from .pipeline import chords

        jid, vid = job["id"], job["video_id"]
        sp = SongPaths(self.s.data_dir, vid)
        old = read_json(sp.chords)
        if old and old.get("source") == "edited" and not (job.get("params") or {}).get("force"):
            return
        src = sp.stem("no_vocals")
        if not src.is_file():
            raise JobFailed("找不到伴奏音軌，請先重新處理歌曲")
        self._set(jid, "rendering", message="辨識和弦")
        self.db.update_job(jid, progress=10)
        doc = chords.recognize(src)
        doc["at"] = time.time()
        write_json(sp.chords, doc)
        sp.chords_auto.unlink(missing_ok=True)

from __future__ import annotations

import time

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from ..pipeline import align
from ..pipeline.romanize import romanize_doc
from ..pipeline.store import SongPaths, finalize_doc, read_json, write_json
from .common import ApiError, ctx, require_song

router = APIRouter()


def _load(s, vid: str) -> tuple[SongPaths, dict]:
    sp = SongPaths(s.data_dir, vid)
    doc = read_json(sp.lyrics)
    if not doc:
        raise ApiError(404, "not_found", "這首歌還沒有歌詞")
    return sp, doc


def _save(sp: SongPaths, doc: dict, backup: bool = False) -> dict:
    if backup:
        old = read_json(sp.lyrics)
        if old:
            write_json(sp.lyrics_backup, old)
    doc["updated_at"] = time.time()
    write_json(sp.lyrics, doc)
    return doc


@router.get("/api/songs/{vid}/lyrics")
def get_lyrics(vid: str, request: Request):
    s, db, _ = ctx(request)
    require_song(db, vid)
    return _load(s, vid)[1]


@router.get("/api/songs/{vid}/lyrics.lrc", response_class=PlainTextResponse)
def export_lrc(vid: str, request: Request):
    s, db, _ = ctx(request)
    require_song(db, vid)
    return align.lines_to_lrc(_load(s, vid)[1]["lines"])


@router.put("/api/songs/{vid}/lyrics")
def put_lyrics(vid: str, request: Request, body: dict):
    s, db, _ = ctx(request)
    require_song(db, vid)
    sp, old = _load(s, vid)
    if not isinstance(body, dict) or not isinstance(body.get("lines"), list):
        raise ApiError(400, "invalid_lyrics", "lines 必須是陣列")
    if len(body["lines"]) > 2000:
        raise ApiError(413, "too_many_lines", "歌詞行數過多")
    # sanitize incoming lines; rebuild words whose text changed or whose timing is invalid
    lines = []
    for ln in body["lines"]:
        try:
            start, end = float(ln["start"]), float(ln["end"])
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "invalid_lyrics", "每一行都需要 start / end")
        text = str(ln.get("text", ""))[:300].strip()
        if not text:
            continue
        new = {"id": 0, "start": round(start, 3), "end": round(end, 3), "text": text,
               "roman": str(ln.get("roman", ""))[:600], "words": ln.get("words") or []}
        if isinstance(ln.get("conf"), (int, float)) and not isinstance(ln.get("conf"), bool):
            new["conf"] = max(0.0, min(1.0, float(ln["conf"])))
        if not isinstance(new["words"], list) or not align.words_match_text(new):
            align.rebuild_words(new)
        lines.append(new)
    lines.sort(key=lambda l: l["start"])
    doc = dict(old)
    doc["lines"] = lines
    doc["offset_ms"] = int(body.get("offset_ms", old.get("offset_ms", 0)) or 0)
    doc["romanize"] = bool(body.get("romanize", old.get("romanize", True)))
    if body.get("language"):
        doc["language"] = str(body["language"])[:8]
    errs = align.validate_lyrics(doc)
    if errs:
        # words are derived data — rebuild once and re-check before rejecting
        for ln in doc["lines"]:
            align.rebuild_words(ln)
        errs = align.validate_lyrics(doc)
    if errs:
        raise ApiError(400, "invalid_lyrics", "；".join(errs[:5]))
    old_text = [l["text"] for l in old.get("lines", [])]
    if [l["text"] for l in lines] != old_text or [(l["start"], l["end"]) for l in lines] != \
            [(l["start"], l["end"]) for l in old.get("lines", [])]:
        doc["source"] = "manual"
    for i, ln in enumerate(doc["lines"], 1):
        ln["id"] = i
    if body.get("reromanize", True):
        romanize_doc(doc)
    env = read_json(sp.envelope) or {}
    from ..pipeline.envelope import union_sections
    doc["vocal_sections"] = union_sections(env.get("vocal_sections") or [],
                                           [[l["start"], l["end"]] for l in doc["lines"]])
    _save(sp, doc, backup=True)
    db.upsert_song(vid, lyrics_source=doc["source"], language=doc.get("language"))
    return doc


@router.patch("/api/songs/{vid}/lyrics/offset")
def set_offset(vid: str, request: Request, body: dict):
    s, db, _ = ctx(request)
    require_song(db, vid)
    sp, doc = _load(s, vid)
    try:
        off = int(body.get("offset_ms"))
    except (TypeError, ValueError):
        raise ApiError(400, "bad_offset", "offset_ms 必須是整數")
    if not -5000 <= off <= 5000:
        raise ApiError(400, "bad_offset", "offset_ms 必須在 ±5000 之間")
    doc["offset_ms"] = off
    return {"offset_ms": _save(sp, doc)["offset_ms"]}


@router.post("/api/songs/{vid}/lyrics/romanize")
def reromanize(vid: str, request: Request, body: dict | None = None):
    s, db, _ = ctx(request)
    require_song(db, vid)
    sp, doc = _load(s, vid)
    ids = (body or {}).get("lines")
    for ln in doc["lines"]:
        if ids is None or ln["id"] in ids:
            if not align.words_match_text(ln):
                align.rebuild_words(ln)
    romanize_doc(doc, ids)
    return _save(sp, doc)


@router.post("/api/songs/{vid}/lyrics/import-lrc")
async def import_lrc(vid: str, request: Request):
    s, db, _ = ctx(request)
    song = require_song(db, vid)
    raw = (await request.body())[:200_000].decode("utf-8", errors="replace")
    lines, _ = align.parse_lrc(raw, song.get("duration"))
    if not lines:
        raise ApiError(400, "invalid_lrc", "LRC 內容沒有可用的時間標記")
    sp = SongPaths(s.data_dir, vid)
    old = read_json(sp.lyrics) or {}
    from ..pipeline.romanize import detect_language_from_text
    from ..pipeline.store import new_doc
    doc = new_doc(vid, detect_language_from_text(" ".join(l["text"] for l in lines)), "lrc", lines)
    doc["offset_ms"] = old.get("offset_ms", 0)
    doc = finalize_doc(doc, s.zh_convert, read_json(sp.envelope))
    _save(sp, doc, backup=True)
    db.upsert_song(vid, lyrics_source="lrc", language=doc["language"])
    return doc


@router.post("/api/songs/{vid}/lrclib")
def from_lrclib(vid: str, request: Request, body: dict | None = None):
    s, db, w = ctx(request)
    song = require_song(db, vid)
    sp = SongPaths(s.data_dir, vid)
    info = read_json(sp.info, {}) or {"title": song.get("title")}
    body = body or {}
    doc = w.try_lrclib(vid, info, song.get("duration"), body.get("track") or None, body.get("artist") or None)
    if not doc:
        raise ApiError(404, "not_found", "LRCLIB 找不到長度相符的同步歌詞")
    old = read_json(sp.lyrics) or {}
    doc["offset_ms"] = old.get("offset_ms", 0)
    doc = finalize_doc(doc, s.zh_convert, read_json(sp.envelope))
    write_json(sp.lyrics_lrclib, doc)
    _save(sp, doc, backup=True)
    db.upsert_song(vid, lyrics_source="lrclib", language=doc["language"])
    return doc


@router.post("/api/songs/{vid}/lyrics/restore")
def restore(vid: str, request: Request, body: dict | None = None):
    """Restore a previous version: prev | asr | lrclib."""
    s, db, _ = ctx(request)
    require_song(db, vid)
    sp = SongPaths(s.data_dir, vid)
    which = (body or {}).get("from", "prev")
    src = {"prev": sp.lyrics_backup, "asr": sp.lyrics_asr, "lrclib": sp.lyrics_lrclib}.get(which)
    doc = read_json(src) if src else None
    if not doc:
        raise ApiError(404, "not_found", "沒有可還原的版本")
    if which != "prev":
        doc = finalize_doc(doc, s.zh_convert, read_json(sp.envelope))
    _save(sp, doc, backup=True)
    db.upsert_song(vid, lyrics_source=doc.get("source"), language=doc.get("language"))
    return doc


@router.post("/api/songs/{vid}/retranscribe", status_code=202)
def retranscribe(vid: str, request: Request, body: dict | None = None):
    _, db, w = ctx(request)
    require_song(db, vid)
    if db.find_active_job(vid, "process") or db.find_active_job(vid, "retranscribe"):
        raise ApiError(409, "busy", "這首歌還有工作在進行中")
    lang = (body or {}).get("language") or None
    jid = db.create_job(vid, "retranscribe", {"language": lang} if lang else {}, priority=3)
    w.wake()
    return {"job_id": jid}


ALIGN_STAGES = {"offset", "asr", "snap"}


@router.post("/api/songs/{vid}/align", status_code=202)
def align_lyrics(vid: str, request: Request, body: dict | None = None):
    """字幕校正: queue an alignment job (offset / asr / snap)."""
    s, db, w = ctx(request)
    require_song(db, vid)
    body = body or {}
    stages = body.get("stages") or ["offset", "asr", "snap"]
    if not isinstance(stages, list) or not stages or any(x not in ALIGN_STAGES for x in stages):
        raise ApiError(400, "bad_stages", "stages 只能是 offset / asr / snap")
    sp = SongPaths(s.data_dir, vid)
    if not sp.lyrics.is_file():
        raise ApiError(404, "not_found", "這首歌還沒有歌詞")
    if not sp.asr_mp3.is_file():
        raise ApiError(404, "no_vocals", "找不到人聲音軌，請先重新處理歌曲")
    params = {"stages": [x for x in ("offset", "asr", "snap") if x in stages], "force": bool(body.get("force"))}
    if body.get("language"):
        params["language"] = str(body["language"])[:8]
    same = db.find_active_job(vid, "align", params)
    if same:
        return {"job_id": same["id"]}
    if db.find_active_job(vid, "process") or db.find_active_job(vid, "retranscribe") or db.find_active_job(vid, "align"):
        raise ApiError(409, "busy", "這首歌還有工作在進行中")
    jid = db.create_job(vid, "align", params, priority=3)
    w.wake()
    return {"job_id": jid}


@router.get("/api/songs/{vid}/align/report")
def align_report(vid: str, request: Request):
    s, db, _ = ctx(request)
    require_song(db, vid)
    rep = read_json(SongPaths(s.data_dir, vid).align_report)
    if not rep:
        raise ApiError(404, "not_found", "還沒有校正過")
    from ..pipeline.autoalign import summary_zh
    rep["summary"] = summary_zh(rep)
    return rep

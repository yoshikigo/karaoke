"""吉他譜 (chord sheet): recognised chords, manual edits, restore."""
from __future__ import annotations

import time

from fastapi import APIRouter, Request

from ..pipeline import chords
from ..pipeline.store import SongPaths, read_json, write_json
from .common import ApiError, ctx, require_song

router = APIRouter()


@router.get("/api/songs/{vid}/chords")
def get_chords(vid: str, request: Request):
    s, db, _ = ctx(request)
    require_song(db, vid)
    sp = SongPaths(s.data_dir, vid)
    return {"chords": read_json(sp.chords), "job": db.find_active_job(vid, "chords"),
            "has_auto": sp.chords_auto.is_file()}


@router.post("/api/songs/{vid}/chords", status_code=202)
def detect(vid: str, request: Request, body: dict | None = None):
    s, db, w = ctx(request)
    song = require_song(db, vid)
    if song["status"] != "ready":
        raise ApiError(409, "not_ready", "歌曲還在處理中")
    force = bool((body or {}).get("force"))
    j = db.find_active_job(vid, "chords")
    if j:
        if j["priority"] > 2 and j["state"] == "queued":
            db.update_job(j["id"], priority=2)
        return {"job_id": j["id"], "state": j["state"]}
    if SongPaths(s.data_dir, vid).chords.is_file() and not force:
        from fastapi.responses import JSONResponse
        return JSONResponse({"job_id": None, "state": "done"}, status_code=200)
    jid = db.create_job(vid, "chords", {"force": force}, priority=2)
    w.wake()
    return {"job_id": jid, "state": "queued"}


@router.put("/api/songs/{vid}/chords")
def save(vid: str, request: Request, body: dict):
    s, db, _ = ctx(request)
    song = require_song(db, vid)
    sp = SongPaths(s.data_dir, vid)
    old = read_json(sp.chords)
    if not old:
        raise ApiError(404, "not_found", "還沒有和弦")
    try:
        clean = chords.validate(body, song.get("duration") or old.get("duration"))
    except ValueError as e:
        raise ApiError(400, "invalid_chords", str(e)) from e
    if old.get("source") != "edited":
        write_json(sp.chords_auto, old)
    doc = {**old, **clean, "source": "edited", "at": time.time()}
    write_json(sp.chords, doc)
    return doc


@router.post("/api/songs/{vid}/chords/restore")
def restore(vid: str, request: Request):
    s, db, _ = ctx(request)
    require_song(db, vid)
    sp = SongPaths(s.data_dir, vid)
    auto = read_json(sp.chords_auto)
    if not auto:
        raise ApiError(404, "not_found", "沒有自動辨識的版本")
    write_json(sp.chords, auto)
    sp.chords_auto.unlink(missing_ok=True)
    return auto

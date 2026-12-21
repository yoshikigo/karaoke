from __future__ import annotations

import re

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from ..auth import client_ip
from ..pipeline import render, video
from ..pipeline.store import SongPaths, read_json
from ..pipeline.youtube import parse_video_id
from .common import ApiError, check_vid, ctx, require_song

router = APIRouter()


class AddSong(BaseModel):
    url: str


def _song_out(s, song: dict) -> dict:
    out = dict(song)
    try:
        out["rendered_semitones"] = render.rendered_semitones(s.data_dir, song["video_id"])
    except render.BadPath:
        out["rendered_semitones"] = []
    return out


@router.post("/api/songs", status_code=202)
def add_song(body: AddSong, request: Request):
    s, db, w = ctx(request)
    vid = parse_video_id(body.url)
    if not vid:
        raise ApiError(400, "invalid_url", "只接受 YouTube 影片網址（youtube.com / youtu.be）")
    song = db.get_song(vid)
    if song and song["status"] == "ready":
        return JSONResponse({"job_id": None, "video_id": vid, "cached": True}, status_code=200)
    active = db.find_active_job(vid, "process")
    if active:
        return {"job_id": active["id"], "video_id": vid, "cached": False}
    ip = client_ip(request, s.trust_cf_headers)
    if not db.rate_hit("songs", ip, 600, s.max_jobs_per_10min):
        raise ApiError(429, "rate_limited", f"每 10 分鐘最多新增 {s.max_jobs_per_10min} 首，請稍後再試")
    db.upsert_song(vid, status="processing")
    jid = db.create_job(vid, "process", priority=5, requested_by=getattr(request.state, "user", None) or ip)
    w.wake()
    return {"job_id": jid, "video_id": vid, "cached": False}


@router.get("/api/songs")
def list_songs(request: Request, q: str = "", sort: str = "recent"):
    s, db, _ = ctx(request)
    return [_song_out(s, x) for x in db.list_songs(q.strip()[:100], sort)]


@router.get("/api/songs/{vid}")
def get_song(vid: str, request: Request):
    s, db, _ = ctx(request)
    song = require_song(db, vid)
    out = _song_out(s, song)
    out["job"] = db.find_active_job(vid)
    last = db.q("SELECT id,kind,state,error,finished_at FROM jobs WHERE video_id=? ORDER BY created_at DESC LIMIT 1",
                (vid,))
    out["last_job"] = last[0] if last else None
    return out


@router.delete("/api/songs/{vid}", status_code=204)
def delete_song(vid: str, request: Request):
    s, db, w = ctx(request)
    require_song(db, vid)
    j = db.find_active_job(vid)
    if j and w.current == j["id"]:
        raise ApiError(409, "busy", "這首歌正在處理中，請稍後再刪除")
    db.delete_song(vid)
    SongPaths(s.data_dir, vid).remove()
    return Response(status_code=204)


@router.post("/api/songs/{vid}/retry", status_code=202)
def retry(vid: str, request: Request):
    _, db, w = ctx(request)
    require_song(db, vid)
    active = db.find_active_job(vid, "process")
    if active:
        return {"job_id": active["id"]}
    db.upsert_song(vid, status="processing")
    jid = db.create_job(vid, "process", priority=5)
    w.wake()
    return {"job_id": jid}


@router.get("/api/songs/{vid}/audio/{stem}")
def audio(vid: str, stem: str, request: Request, semitone: int = Query(0, ge=-6, le=6)):
    s, db, w = ctx(request)
    check_vid(vid)
    if stem not in render.STEMS:
        raise ApiError(400, "invalid_stem", "stem 必須是 vocals 或 no_vocals")
    try:
        p = render.stem_path(s.data_dir, vid, stem, semitone)
    except render.BadPath as e:
        raise ApiError(400, "bad_path", str(e)) from e
    if p.is_file():
        return FileResponse(p, media_type="audio/mp4",
                            headers={"Cache-Control": "private, max-age=86400"})
    if semitone != 0 and render.stem_path(s.data_dir, vid, stem, 0).is_file():
        j = db.find_active_job(vid, "render", {"semitone": semitone})
        return JSONResponse({"job_id": j["id"] if j else None, "state": j["state"] if j else "missing"},
                            status_code=202)
    raise ApiError(404, "not_found", "音檔不存在")


def _download_name(song: dict, semitone: int, ext: str) -> str:
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]+', " ", song.get("title") or "")
    title = " ".join(title.split())[:70].strip(" .") or song["video_id"]
    return f"{title}（伴唱{f' Key{semitone:+d}' if semitone else ''}）.{ext}"


@router.get("/api/songs/{vid}/download")
def download(vid: str, request: Request, semitone: int = Query(0, ge=-6, le=6),
             format: str = Query("m4a", pattern="^(m4a|mp4)$")):
    """Backing track (no vocals) as an attachment: m4a, or the karaoke mp4 made by POST …/video."""
    s, db, _ = ctx(request)
    song = require_song(db, vid)
    headers = {"Cache-Control": "private, no-cache"}
    if format == "mp4":
        p = video.video_path(s.data_dir, vid, semitone, song)
        if not p.is_file():
            raise ApiError(404, "not_found", "MP4 還沒製作好")
        return FileResponse(p, media_type="video/mp4", filename=_download_name(song, semitone, "mp4"), headers=headers)
    p = render.stem_path(s.data_dir, vid, "no_vocals", semitone)
    if not p.is_file():
        raise ApiError(404, "not_found", "這個 Key 還沒轉好，請先在播放器切到這個 Key" if semitone else "伴唱音檔不存在")
    return FileResponse(p, media_type="audio/mp4", filename=_download_name(song, semitone, "m4a"), headers=headers)


class VideoReq(BaseModel):
    semitone: int = Field(0, ge=-6, le=6)


@router.post("/api/songs/{vid}/video", status_code=202)
def request_video(vid: str, body: VideoReq, request: Request):
    s, db, w = ctx(request)
    song = require_song(db, vid)
    if not render.stem_path(s.data_dir, vid, "no_vocals", 0).is_file():
        raise ApiError(404, "not_found", "伴唱音檔不存在")
    if video.video_path(s.data_dir, vid, body.semitone, song).is_file():
        return JSONResponse({"job_id": None, "state": "done"}, status_code=200)
    params = {"semitone": body.semitone}
    j = db.find_active_job(vid, "video", params)
    if j:
        return {"job_id": j["id"], "state": j["state"]}
    jid = db.create_job(vid, "video", params, priority=3)
    w.wake()
    return {"job_id": jid, "state": "queued"}


@router.post("/api/songs/{vid}/render", status_code=202)
def request_render(vid: str, request: Request, body: dict):
    s, db, w = ctx(request)
    require_song(db, vid)
    try:
        n = int(body.get("semitone"))
    except (TypeError, ValueError):
        raise ApiError(400, "bad_semitone", "semitone 必須是 -6 到 6 的整數")
    if not -6 <= n <= 6:
        raise ApiError(400, "bad_semitone", "semitone 必須是 -6 到 6 的整數")
    if n == 0 or render.is_rendered(s.data_dir, vid, n):
        return JSONResponse({"job_id": None, "state": "done"}, status_code=200)
    j = db.find_active_job(vid, "render", {"semitone": n})
    if j:
        if j["priority"] > 1 and j["state"] == "queued":
            db.update_job(j["id"], priority=1)
        return {"job_id": j["id"], "state": j["state"]}
    jid = db.create_job(vid, "render", {"semitone": n}, priority=1)
    w.wake()
    return {"job_id": jid, "state": "queued"}


@router.get("/api/songs/{vid}/thumb.jpg")
def thumb(vid: str, request: Request):
    s, _, _ = ctx(request)
    check_vid(vid)
    p = SongPaths(s.data_dir, vid).thumb
    if not p.is_file():
        raise ApiError(404, "not_found", "沒有縮圖")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/api/songs/{vid}/envelope")
def envelope(vid: str, request: Request):
    s, _, _ = ctx(request)
    check_vid(vid)
    env = read_json(SongPaths(s.data_dir, vid).envelope)
    if not env:
        raise ApiError(404, "not_found", "尚未產生")
    return {"hop_ms": env.get("hop_ms", 100), "rms": env.get("rms", [])}


@router.post("/api/songs/{vid}/played", status_code=204)
def played(vid: str, request: Request):
    _, db, _ = ctx(request)
    require_song(db, vid)
    db.x("UPDATE songs SET play_count = play_count + 1 WHERE video_id=?", (vid,))
    return Response(status_code=204)

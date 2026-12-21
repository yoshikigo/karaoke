from __future__ import annotations

from fastapi import APIRouter, Request

from .common import ApiError, ctx

router = APIRouter()
FIELDS = ("id", "video_id", "kind", "params", "state", "stage", "progress", "message", "error", "priority",
          "created_at", "started_at", "finished_at")


def _out(db, j: dict) -> dict:
    o = {k: j.get(k) for k in FIELDS}
    song = db.get_song(j["video_id"])
    o["title"] = song.get("title") if song else None
    return o


@router.get("/api/jobs")
def list_jobs(request: Request, active: int = 0):
    _, db, _ = ctx(request)
    return [_out(db, j) for j in db.list_jobs(active=bool(active))]


@router.get("/api/jobs/{jid}")
def get_job(jid: str, request: Request):
    _, db, _ = ctx(request)
    if not jid.isalnum() or len(jid) > 32:
        raise ApiError(400, "invalid_id", "工作 ID 格式錯誤")
    j = db.get_job(jid)
    if not j:
        raise ApiError(404, "not_found", "找不到工作")
    return _out(db, j)

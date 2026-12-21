from __future__ import annotations

from fastapi import HTTPException, Request

from ..config import Settings
from ..db import DB
from ..pipeline.render import VID_RE
from ..worker import Worker


class ApiError(HTTPException):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(status_code=status, detail={"code": code, "message": message})


def ctx(request: Request) -> tuple[Settings, DB, Worker]:
    a = request.app.state
    return a.settings, a.db, a.worker


def check_vid(vid: str) -> str:
    if not VID_RE.match(vid or ""):
        raise ApiError(400, "invalid_id", "影片 ID 格式錯誤")
    return vid


def require_song(db: DB, vid: str) -> dict:
    check_vid(vid)
    song = db.get_song(vid)
    if not song:
        raise ApiError(404, "not_found", "找不到這首歌")
    return song

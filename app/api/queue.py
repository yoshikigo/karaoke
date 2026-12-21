from __future__ import annotations

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from .common import ApiError, ctx, require_song

router = APIRouter()
MAX_QUEUE = 50


class QueueAdd(BaseModel):
    video_id: str
    singer: str | None = None


class QueueMove(BaseModel):
    pos: int
    direction: str


@router.get("/api/queue")
def list_queue(request: Request):
    _, db, _ = ctx(request)
    return db.queue_list()


@router.post("/api/queue", status_code=201)
def add(body: QueueAdd, request: Request):
    _, db, _ = ctx(request)
    require_song(db, body.video_id)
    if db.queue_count() >= MAX_QUEUE:
        raise ApiError(409, "queue_full", f"點歌清單最多 {MAX_QUEUE} 首")
    singer = (body.singer or "").strip()[:40] or None
    return db.queue_add(body.video_id, singer)


@router.delete("/api/queue/{pos}", status_code=204)
def remove(pos: int, request: Request):
    _, db, _ = ctx(request)
    db.queue_remove(pos)
    return Response(status_code=204)


@router.post("/api/queue/move")
def move(body: QueueMove, request: Request):
    _, db, _ = ctx(request)
    if body.direction not in ("up", "down"):
        raise ApiError(400, "bad_direction", "direction 必須是 up 或 down")
    db.queue_move(body.pos, body.direction)
    return db.queue_list()


@router.post("/api/queue/pop")
def pop(request: Request):
    _, db, _ = ctx(request)
    # skip entries whose song was deleted or failed (processing songs are returned; the player waits)
    while True:
        r = db.queue_pop()
        if not r:
            return Response(status_code=204)
        song = db.get_song(r["video_id"])
        if song and song["status"] != "failed":
            return {"video_id": r["video_id"], "singer": r["singer"], "title": song.get("title"),
                    "status": song["status"]}


@router.delete("/api/queue", status_code=204)
def clear(request: Request):
    _, db, _ = ctx(request)
    db.x("DELETE FROM queue")
    return Response(status_code=204)

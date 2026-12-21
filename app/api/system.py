from __future__ import annotations

import os
import time

from fastapi import APIRouter, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ..auth import COOKIE, MAX_AGE, check_password, client_ip, make_session
from ..config import VERSION
from .common import ApiError, ctx

router = APIRouter()
_health_cache: dict = {"t": 0.0, "asr": (False, [])}


@router.get("/api/health")
def health(request: Request):
    s, db, w = ctx(request)
    now = time.time()
    if now - _health_cache["t"] > 60:
        _health_cache["asr"] = w.asr.reachable()
        _health_cache["t"] = now
    reach, models = _health_cache["asr"]
    writable = os.access(s.data_dir, os.W_OK)
    gpu = os.path.exists("/dev/nvidia0") or os.path.exists("/dev/nvidiactl")
    return {"ok": writable, "version": VERSION, "asr": {"reachable": reach, "models": models},
            "gpu": gpu, "data_writable": writable, "queue_len": len(db.list_jobs(active=True)),
            "worker_alive": w.alive() if s.start_worker else None,
            "auth_configured": bool(s.password and s.session_key)}


class Login(BaseModel):
    password: str


@router.post("/api/login", status_code=204)
def login(body: Login, request: Request, response: Response):
    s, db, _ = ctx(request)
    ip = client_ip(request, s.trust_cf_headers)
    if not db.rate_hit("login", ip, 60, 5):
        raise ApiError(429, "rate_limited", "嘗試太多次，請一分鐘後再試")
    if not s.session_key or not check_password(s.password, body.password):
        raise ApiError(401, "bad_password", "密碼錯誤")
    response.set_cookie(COOKIE, make_session(s.session_key), max_age=MAX_AGE, httponly=True,
                        secure=s.cookie_secure, samesite="lax", path="/")
    response.status_code = 204
    return response


@router.post("/api/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/api/config")
def config(request: Request):
    s, _, _ = ctx(request)
    return {"version": VERSION, "max_duration_sec": s.max_duration, "prerender": s.prerender_semitones,
            "semitone_range": [-6, 6],
            "defaults": {"silence_sec": 10, "countdown_sec": 5, "stop_sec": 60, "sensitivity": "mid"}}


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request):
    _, db, w = ctx(request)
    rows = db.q("SELECT kind, state, COUNT(*) AS n FROM jobs GROUP BY kind, state")
    songs = db.q("SELECT status, COUNT(*) AS n FROM songs GROUP BY status")
    out = ["# TYPE karaoke_jobs gauge"]
    out += [f'karaoke_jobs{{kind="{r["kind"]}",state="{r["state"]}"}} {r["n"]}' for r in rows]
    out.append("# TYPE karaoke_songs gauge")
    out += [f'karaoke_songs{{status="{r["status"]}"}} {r["n"]}' for r in songs]
    out.append("# TYPE karaoke_queue_len gauge")
    out.append(f"karaoke_queue_len {db.queue_count()}")
    out.append(f"karaoke_worker_busy {1 if w.current else 0}")
    return "\n".join(out) + "\n"

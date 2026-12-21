"""FastAPI app factory: auth middleware, security headers, static frontend, worker lifecycle."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .auth import COOKIE, AccessVerifier, check_session
from .config import VERSION, Settings, get_settings
from .db import DB
from .worker import Worker

STATIC = Path(__file__).parent / "static"
PUBLIC_PATHS = {"/api/health", "/api/login", "/login.html", "/favicon.svg", "/css/app.css", "/js/login.js",
                "/js/i18n.js"}

log = logging.getLogger("karaoke")


def err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def create_app(settings: Settings | None = None, worker: Worker | None = None) -> FastAPI:
    s = settings or get_settings()
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s.data_dir.mkdir(parents=True, exist_ok=True)
    (s.data_dir / "songs").mkdir(exist_ok=True)
    db = DB(s.db_path)
    w = worker or Worker(s, db)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if s.start_worker:
            w.start()
        yield
        w.stop()

    app = FastAPI(title="Karaoke", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.settings = s
    app.state.db = db
    app.state.worker = w
    app.state.access = AccessVerifier(s.cf_team_domain, s.cf_aud)

    if not s.password or not s.session_key:
        log.warning("KARAOKE_PASSWORD / KARAOKE_SESSION_KEY not set — all API requests will be refused")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        # layer 1: Cloudflare Access (only when configured). /api/health stays open for local healthchecks.
        acc: AccessVerifier = app.state.access
        if acc.enabled and path != "/api/health":
            claims = acc.verify(request.headers.get("cf-access-jwt-assertion"))
            if not claims:
                return err(403, "access_denied", "Cloudflare Access 驗證失敗")
            request.state.user = claims.get("email")
        # layer 2: app password session
        if path not in PUBLIC_PATHS:
            ok = check_session(s.session_key, request.cookies.get(COOKIE))
            if not ok:
                if path.startswith("/api/") or path == "/metrics":
                    return err(401, "unauthorized", "請先登入")
                return RedirectResponse(f"/login.html?next={path}", status_code=303)
        resp: Response = await call_next(request)
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; media-src 'self' blob:; img-src 'self' data:; connect-src 'self'; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'")
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
        if path.startswith("/api/") and "cache-control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-store"
        return resp

    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    @app.exception_handler(StarletteHTTPException)
    async def http_exc(request: Request, exc: StarletteHTTPException):
        d = exc.detail
        if isinstance(d, dict) and "code" in d:
            return err(exc.status_code, d["code"], d.get("message", ""))
        return err(exc.status_code, "http_error", str(d))

    @app.exception_handler(RequestValidationError)
    async def val_exc(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", []))
        return err(422, "validation_error", f"{loc}: {first.get('msg', 'invalid')}")

    from .api import jobs, lyrics, queue, songs, system

    for mod in (system, songs, lyrics, jobs, queue):
        app.include_router(mod.router)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/player", include_in_schema=False)
    def player():
        return FileResponse(STATIC / "player.html")

    @app.get("/edit", include_in_schema=False)
    def edit():
        return FileResponse(STATIC / "edit.html")

    app.mount("/", StaticFiles(directory=STATIC, html=False), name="static")
    return app

# run with: uvicorn --factory app.main:create_app

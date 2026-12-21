"""SQLite storage. One connection guarded by a lock (single uvicorn process)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS songs (
  video_id TEXT PRIMARY KEY, title TEXT, artist TEXT, uploader TEXT, duration REAL,
  language TEXT, lyrics_source TEXT, status TEXT NOT NULL,
  created_at REAL, updated_at REAL, play_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, video_id TEXT NOT NULL, kind TEXT NOT NULL, params TEXT,
  state TEXT NOT NULL, stage TEXT, progress INTEGER DEFAULT 0, message TEXT, error TEXT,
  priority INTEGER DEFAULT 5, created_at REAL, started_at REAL, finished_at REAL, requested_by TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, priority, created_at);
CREATE TABLE IF NOT EXISTS queue (
  pos INTEGER PRIMARY KEY AUTOINCREMENT, video_id TEXT NOT NULL, singer TEXT, added_at REAL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS ratelimit (bucket TEXT, ip TEXT, ts REAL);
"""

ACTIVE_STATES = ("queued", "downloading", "separating", "lyrics", "romanizing", "rendering")
RUNNING_STATES = ACTIVE_STATES[1:]


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        # exFAT-friendly: no WAL (needs shared memory file semantics)
        self.conn.execute("PRAGMA journal_mode=TRUNCATE")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        with self._lock:
            self.conn.executescript(SCHEMA)
            self.set_setting("schema_version", str(SCHEMA_VERSION))

    # ---- low level -------------------------------------------------------
    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args: tuple = ()) -> int:
        """Execute; returns lastrowid for INSERT, affected row count otherwise."""
        with self._lock:
            cur = self.conn.execute(sql, args)
            if sql.lstrip().upper().startswith("INSERT"):
                return cur.lastrowid
            return cur.rowcount

    # ---- settings --------------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default

    def set_setting(self, key: str, value: str) -> None:
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, value))

    # ---- songs -----------------------------------------------------------
    def get_song(self, vid: str) -> dict | None:
        return self.one("SELECT * FROM songs WHERE video_id=?", (vid,))

    def upsert_song(self, vid: str, **fields: Any) -> None:
        now = time.time()
        with self._lock:
            if self.get_song(vid) is None:
                self.x("INSERT INTO songs(video_id,status,created_at,updated_at) VALUES(?,?,?,?)",
                       (vid, fields.pop("status", "processing"), now, now))
            if fields:
                cols = ", ".join(f"{k}=?" for k in fields)
                self.x(f"UPDATE songs SET {cols}, updated_at=? WHERE video_id=?",
                       (*fields.values(), now, vid))

    def list_songs(self, q: str = "", sort: str = "recent") -> list[dict]:
        order = {"recent": "updated_at DESC", "title": "title COLLATE NOCASE",
                 "popular": "play_count DESC, updated_at DESC"}.get(sort, "updated_at DESC")
        if q:
            like = f"%{q}%"
            return self.q(f"SELECT * FROM songs WHERE title LIKE ? OR artist LIKE ? OR uploader LIKE ? ORDER BY {order}",
                          (like, like, like))
        return self.q(f"SELECT * FROM songs ORDER BY {order}")

    def delete_song(self, vid: str) -> None:
        with self._lock:
            self.x("DELETE FROM songs WHERE video_id=?", (vid,))
            self.x("DELETE FROM jobs WHERE video_id=?", (vid,))
            self.x("DELETE FROM queue WHERE video_id=?", (vid,))

    # ---- jobs ------------------------------------------------------------
    def create_job(self, vid: str, kind: str, params: dict | None = None, priority: int = 5,
                   requested_by: str | None = None) -> str:
        jid = uuid.uuid4().hex[:12]
        self.x("INSERT INTO jobs(id,video_id,kind,params,state,stage,progress,priority,created_at,requested_by)"
               " VALUES(?,?,?,?, 'queued','queued',0,?,?,?)",
               (jid, vid, kind, json.dumps(params or {}), priority, time.time(), requested_by))
        return jid

    def get_job(self, jid: str) -> dict | None:
        j = self.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if j:
            j["params"] = json.loads(j["params"] or "{}")
        return j

    def find_active_job(self, vid: str, kind: str | None = None, params: dict | None = None) -> dict | None:
        ph = ",".join("?" * len(ACTIVE_STATES))
        rows = self.q(f"SELECT * FROM jobs WHERE video_id=? AND state IN ({ph}) ORDER BY created_at",
                      (vid, *ACTIVE_STATES))
        for r in rows:
            r["params"] = json.loads(r["params"] or "{}")
            if kind and r["kind"] != kind:
                continue
            if params is not None and r["params"] != params:
                continue
            return r
        return None

    def list_jobs(self, active: bool = False, limit: int = 50) -> list[dict]:
        if active:
            ph = ",".join("?" * len(ACTIVE_STATES))
            rows = self.q(f"SELECT * FROM jobs WHERE state IN ({ph}) ORDER BY priority, created_at", ACTIVE_STATES)
        else:
            rows = self.q("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
        for r in rows:
            r["params"] = json.loads(r["params"] or "{}")
        return rows

    def next_job(self) -> dict | None:
        r = self.one("SELECT id FROM jobs WHERE state='queued' ORDER BY priority, created_at LIMIT 1")
        return self.get_job(r["id"]) if r else None

    def update_job(self, jid: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), jid))

    def requeue_running(self) -> int:
        ph = ",".join("?" * len(RUNNING_STATES))
        return self.x(f"UPDATE jobs SET state='queued', stage='queued', message='requeued after restart'"
                      f" WHERE state IN ({ph})", RUNNING_STATES)

    # ---- queue (點歌) ----------------------------------------------------
    def queue_list(self) -> list[dict]:
        return self.q("SELECT q.pos, q.video_id, q.singer, q.added_at, s.title, s.artist, s.duration, s.status"
                      " FROM queue q LEFT JOIN songs s ON s.video_id=q.video_id ORDER BY q.pos")

    def queue_add(self, vid: str, singer: str | None) -> dict:
        pos = self.x("INSERT INTO queue(video_id,singer,added_at) VALUES(?,?,?)", (vid, singer, time.time()))
        return {"pos": pos, "video_id": vid, "singer": singer}

    def queue_count(self) -> int:
        return self.one("SELECT COUNT(*) AS n FROM queue")["n"]

    def queue_remove(self, pos: int) -> int:
        return self.x("DELETE FROM queue WHERE pos=?", (pos,))

    def queue_move(self, pos: int, direction: str) -> None:
        with self._lock:
            items = self.queue_list()
            idx = next((i for i, it in enumerate(items) if it["pos"] == pos), None)
            if idx is None:
                return
            j = idx - 1 if direction == "up" else idx + 1
            if j < 0 or j >= len(items):
                return
            a, b = items[idx], items[j]
            # swap payloads, keep positions
            self.x("UPDATE queue SET video_id=?, singer=?, added_at=? WHERE pos=?",
                   (b["video_id"], b["singer"], b["added_at"], a["pos"]))
            self.x("UPDATE queue SET video_id=?, singer=?, added_at=? WHERE pos=?",
                   (a["video_id"], a["singer"], a["added_at"], b["pos"]))

    def queue_pop(self) -> dict | None:
        with self._lock:
            r = self.one("SELECT * FROM queue ORDER BY pos LIMIT 1")
            if r:
                self.x("DELETE FROM queue WHERE pos=?", (r["pos"],))
            return r

    # ---- rate limit ------------------------------------------------------
    def rate_hit(self, bucket: str, ip: str, window: float, limit: int) -> bool:
        """Record a hit; return True if allowed."""
        now = time.time()
        with self._lock:
            self.x("DELETE FROM ratelimit WHERE ts < ?", (now - 3600,))
            n = self.one("SELECT COUNT(*) AS n FROM ratelimit WHERE bucket=? AND ip=? AND ts>=?",
                         (bucket, ip, now - window))["n"]
            if n >= limit:
                return False
            self.x("INSERT INTO ratelimit(bucket,ip,ts) VALUES(?,?,?)", (bucket, ip, now))
            return True

"""Runtime settings, read from environment (karaoke.env + Quadlet Environment=)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "1.7.1"


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    v = os.environ.get(name, "").strip()
    try:
        return int(v) if v else default
    except ValueError:
        return default


def _str(name: str, default: str = "") -> str:
    v = os.environ.get(name)
    return v.strip() if v is not None and v.strip() != "" else default


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_str("KARAOKE_DATA", "/data")))
    port: int = field(default_factory=lambda: _int("KARAOKE_PORT", 8120))
    password: str = field(default_factory=lambda: _str("KARAOKE_PASSWORD"))
    session_key: str = field(default_factory=lambda: _str("KARAOKE_SESSION_KEY"))

    asr_base_url: str = field(default_factory=lambda: _str("ASR_BASE_URL", "http://127.0.0.1:8098/v1").rstrip("/"))
    asr_model_zh: str = field(default_factory=lambda: _str("ASR_MODEL_ZH"))
    asr_model_other: str = field(default_factory=lambda: _str("ASR_MODEL_OTHER"))
    asr_timeout: int = field(default_factory=lambda: _int("ASR_TIMEOUT_SEC", 900))

    lrclib_enabled: bool = field(default_factory=lambda: _bool("LRCLIB_ENABLED", True))
    lrclib_url: str = field(default_factory=lambda: _str("LRCLIB_URL", "https://lrclib.net").rstrip("/"))
    lrclib_duration_tol: int = field(default_factory=lambda: _int("LRCLIB_DURATION_TOL", 4))

    max_duration: int = field(default_factory=lambda: _int("MAX_DURATION_SEC", 720))
    max_jobs_per_10min: int = field(default_factory=lambda: _int("MAX_JOBS_PER_10MIN", 3))

    demucs_model: str = field(default_factory=lambda: _str("DEMUCS_MODEL", "htdemucs"))
    demucs_segment: int = field(default_factory=lambda: _int("DEMUCS_SEGMENT", 7))
    demucs_device: str = field(default_factory=lambda: _str("DEMUCS_DEVICE", "auto"))

    # full = offset + ASR word anchors + snap when lyrics are imported; quick = no ASR; off
    align_on_import: str = field(default_factory=lambda: _str("ALIGN_ON_IMPORT", "full").lower())
    prerender_semitones: int = field(default_factory=lambda: _int("PRERENDER_SEMITONES", 2))
    zh_convert: str = field(default_factory=lambda: _str("ZH_CONVERT", "s2twp"))

    cf_team_domain: str = field(default_factory=lambda: _str("CF_ACCESS_TEAM_DOMAIN"))
    cf_aud: str = field(default_factory=lambda: _str("CF_ACCESS_AUD"))
    trust_cf_headers: bool = field(default_factory=lambda: _bool("TRUST_CF_HEADERS", True))
    cookie_secure: bool = field(default_factory=lambda: _bool("COOKIE_SECURE", True))

    ytdlp_cookies: str = field(default_factory=lambda: _str("YTDLP_COOKIES", "/data/cookies.txt"))
    start_worker: bool = field(default_factory=lambda: _bool("KARAOKE_START_WORKER", True))

    @property
    def songs_dir(self) -> Path:
        return self.data_dir / "songs"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "karaoke.db"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> Settings:
    """Re-read env (used by tests)."""
    global _settings
    _settings = Settings()
    return _settings

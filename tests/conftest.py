import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setenv("KARAOKE_DATA", str(d))
    monkeypatch.setenv("KARAOKE_PASSWORD", "secret-pw")
    monkeypatch.setenv("KARAOKE_SESSION_KEY", "k" * 64)
    monkeypatch.setenv("KARAOKE_START_WORKER", "0")
    monkeypatch.setenv("COOKIE_SECURE", "0")
    monkeypatch.setenv("LRCLIB_ENABLED", "0")
    for k in ("CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD"):
        monkeypatch.delenv(k, raising=False)
    from app.config import reset_settings
    reset_settings()
    return d


@pytest.fixture()
def app(data_dir):
    from app.main import create_app
    return create_app()


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def authed(client):
    r = client.post("/api/login", json={"password": "secret-pw"})
    assert r.status_code == 204
    return client


def make_tone(path: Path, seconds: float = 4.0, freq: int = 440, stereo: bool = True):
    import subprocess
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                    "-ac", "2" if stereo else "1", "-c:a", "libmp3lame" if path.suffix == ".mp3" else "aac", str(path)], check=True)
    return path

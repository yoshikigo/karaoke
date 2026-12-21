"""YouTube URL validation (SSRF guard) and yt-dlp download."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}
PATH_FORMS = ("shorts", "embed", "live", "v")


def parse_video_id(url: str) -> str | None:
    """Return the 11-char video id for a YouTube URL, else None. Only YouTube hosts are accepted."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if len(url) > 500:
        return None
    if VIDEO_ID_RE.match(url):
        return url  # bare id
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    try:
        p = urlparse(url)
    except ValueError:
        return None
    if p.scheme.lower() not in ("http", "https"):
        return None
    host = (p.hostname or "").lower()
    if host not in HOSTS or p.port not in (None, 80, 443) or p.username or p.password:
        return None
    parts = [x for x in p.path.split("/") if x]
    vid = None
    if host.endswith("youtu.be"):
        vid = parts[0] if parts else None
    elif parts and parts[0] == "watch":
        vid = (parse_qs(p.query).get("v") or [None])[0]
    elif len(parts) >= 2 and parts[0] in PATH_FORMS:
        vid = parts[1]
    if vid and VIDEO_ID_RE.match(vid):
        return vid
    return None


def watch_url(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


class TooLong(Exception):
    pass


class NotAllowed(Exception):
    pass


def _base_opts(cookiefile: Path | None) -> dict:
    o = {"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 30, "retries": 3}
    if cookiefile:
        o["cookiefile"] = str(cookiefile)
    return o


def prepare_cookies(cookies: str, job_tmp: Path) -> Path | None:
    src = Path(cookies) if cookies else None
    if src and src.is_file():
        job_tmp.mkdir(parents=True, exist_ok=True)
        dst = job_tmp / "cookies.txt"  # yt-dlp rewrites cookie files; never hand it the original
        shutil.copyfile(src, dst)
        return dst
    return None


INFO_KEYS = ("id", "title", "uploader", "channel", "duration", "track", "artist", "album",
             "language", "categories", "thumbnail", "is_live", "release_year")


def fetch_info(vid: str, max_duration: int, cookiefile: Path | None = None) -> dict:
    import yt_dlp  # imported lazily so tests don't need it

    with yt_dlp.YoutubeDL({**_base_opts(cookiefile), "skip_download": True}) as ydl:
        info = ydl.extract_info(watch_url(vid), download=False)
    info = {k: info.get(k) for k in INFO_KEYS}
    if info.get("is_live"):
        raise NotAllowed("直播影片無法處理")
    dur = info.get("duration")
    if not dur:
        raise NotAllowed("無法取得影片長度")
    if dur > max_duration:
        raise TooLong(f"影片長度 {int(dur)} 秒超過上限 {max_duration} 秒")
    return info


def download_audio(vid: str, job_tmp: Path, cookiefile: Path | None,
                   progress: Callable[[float], None] | None = None) -> tuple[Path, Path | None]:
    """Download bestaudio → source.m4a and thumbnail → thumb.jpg in job_tmp."""
    import yt_dlp

    job_tmp.mkdir(parents=True, exist_ok=True)

    def hook(d):
        if progress and d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if tot:
                progress(min(1.0, d.get("downloaded_bytes", 0) / tot))

    opts = {
        **_base_opts(cookiefile),
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": str(job_tmp / "source.%(ext)s"),
        "writethumbnail": True,
        "progress_hooks": [hook],
        "overwrites": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([watch_url(vid)])

    audio = None
    thumb = None
    for f in job_tmp.iterdir():
        if not f.name.startswith("source."):
            continue
        if f.suffix.lower() in (".jpg", ".jpeg", ".webp", ".png"):
            thumb = f
        elif f.suffix.lower() not in (".part", ".ytdl", ".txt"):
            audio = f
    if audio is None:
        raise RuntimeError("yt-dlp 沒有產生音訊檔")
    out = job_tmp / "source.m4a"
    if audio.suffix.lower() != ".m4a":
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(audio), "-vn",
                        "-c:a", "aac", "-b:a", "256k", str(out)], check=True)
        audio.unlink(missing_ok=True)
    thumb_out = None
    if thumb is not None:
        thumb_out = job_tmp / "thumb.jpg"
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(thumb),
                            "-vf", "scale='min(1280,iw)':-2", str(thumb_out)])
        if r.returncode != 0:
            thumb_out = None
        if thumb != thumb_out:
            thumb.unlink(missing_ok=True)
    return out, thumb_out

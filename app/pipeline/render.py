"""Key transposition (pitch shift without tempo change) via ffmpeg's rubberband filter, cached per semitone."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

STEMS = ("vocals", "no_vocals")
VID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
MIN_ST, MAX_ST = -6, 6


class BadPath(ValueError):
    pass


def stem_path(data_dir: Path, vid: str, stem: str, semitone: int) -> Path:
    if not VID_RE.match(vid or ""):
        raise BadPath("invalid video id")
    if stem not in STEMS:
        raise BadPath("invalid stem")
    if not isinstance(semitone, int) or not MIN_ST <= semitone <= MAX_ST:
        raise BadPath("invalid semitone")
    root = os.path.realpath(data_dir / "songs")
    p = os.path.realpath(os.path.join(root, vid, "stems", f"{stem}_{semitone}.m4a"))
    if not p.startswith(root + os.sep):
        raise BadPath("path escapes data dir")
    return Path(p)


def pitch_ratio(semitone: int) -> float:
    return 2.0 ** (semitone / 12.0)


def rubberband_cmd(src: Path, dst: Path, semitone: int) -> list[str]:
    af = f"rubberband=pitch={pitch_ratio(semitone):.6f}:tempo=1:pitchq=quality:transients=crisp:formant=preserved"
    return ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-af", af, "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "-f", "mp4", str(dst)]


def probe_duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                         check=True, capture_output=True).stdout
    return float(json.loads(out)["format"]["duration"])


def is_rendered(data_dir: Path, vid: str, semitone: int) -> bool:
    return all(stem_path(data_dir, vid, s, semitone).is_file() for s in STEMS)


def rendered_semitones(data_dir: Path, vid: str) -> list[int]:
    return [n for n in range(MIN_ST, MAX_ST + 1) if is_rendered(data_dir, vid, n)]


def render(data_dir: Path, vid: str, semitone: int, tolerance: float = 0.1) -> None:
    """Render both stems in parallel (rubberband is single-threaded per stream)."""
    if semitone == 0:
        return
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=len(STEMS)) as ex:
        for f in [ex.submit(_render_stem, data_dir, vid, s, semitone, tolerance) for s in STEMS]:
            f.result()


def _render_stem(data_dir: Path, vid: str, stem: str, semitone: int, tolerance: float) -> None:
    dst = stem_path(data_dir, vid, stem, semitone)
    if dst.is_file():
        return
    src = stem_path(data_dir, vid, stem, 0)
    if not src.is_file():
        raise FileNotFoundError(f"missing original stem {src.name}")
    part = dst.with_name(dst.name + ".part")
    p = subprocess.run(rubberband_cmd(src, part, semitone), capture_output=True)
    if p.returncode != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"rubberband failed: {p.stderr.decode(errors='ignore')[-400:]}")
    d0, d1 = probe_duration(src), probe_duration(part)
    if abs(d0 - d1) > tolerance:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"transposed length mismatch ({d0:.3f}s vs {d1:.3f}s)")
    part.replace(dst)

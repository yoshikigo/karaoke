"""Vocal activity sections from the vocals stem (used to gate the auto-stop VAD)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

HOP = 0.1  # seconds per frame


def decode_mono(path: Path, sr: int = 16000) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(sr),
                          "-f", "f32le", "pipe:1"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def rms_frames(x: np.ndarray, sr: int = 16000, hop: float = HOP) -> np.ndarray:
    n = int(sr * hop)
    if len(x) < n:
        return np.zeros(0, dtype=np.float32)
    frames = x[: len(x) // n * n].reshape(-1, n)
    return np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1)).astype(np.float32)


def to_db(rms: np.ndarray) -> np.ndarray:
    return 20 * np.log10(np.maximum(rms, 1e-6))


def sections_from_db(db: np.ndarray, hop: float = HOP, min_gap: float = 0.8, min_island: float = 0.5,
                     pad: float = 0.2) -> list[list[float]]:
    if len(db) == 0:
        return []
    floor = float(np.percentile(db, 10))
    thr = max(floor + 12.0, -40.0)
    active = db > thr
    # runs
    runs: list[list[int]] = []
    start = None
    for i, a in enumerate(active):
        if a and start is None:
            start = i
        elif not a and start is not None:
            runs.append([start, i])
            start = None
    if start is not None:
        runs.append([start, len(active)])
    # close small gaps
    closed: list[list[int]] = []
    for r in runs:
        if closed and (r[0] - closed[-1][1]) * hop < min_gap:
            closed[-1][1] = r[1]
        else:
            closed.append(r)
    total = len(db) * hop
    out = []
    for a, b in closed:
        if (b - a) * hop < min_island:
            continue
        out.append([round(max(0.0, a * hop - pad), 2), round(min(total, b * hop + pad), 2)])
    return out


def union_sections(a: list[list[float]], b: list[list[float]], merge_gap: float = 0.3) -> list[list[float]]:
    allv = sorted([list(x) for x in a] + [list(x) for x in b])
    out: list[list[float]] = []
    for s, e in allv:
        if out and s <= out[-1][1] + merge_gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [[round(s, 2), round(e, 2)] for s, e in out]


def compute_envelope(vocals_path: Path) -> dict:
    x = decode_mono(vocals_path)
    rms = rms_frames(x)
    db = to_db(rms)
    secs = sections_from_db(db)
    # quantise for the editor waveform strip: -60..0 dB → 0..255
    q = np.clip((db + 60) / 60 * 255, 0, 255).astype(np.uint8).tolist()
    return {"hop_ms": int(HOP * 1000), "rms": q, "vocal_sections": secs}

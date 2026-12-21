"""Vocal / instrumental separation with Demucs (htdemucs, two stems). GPU with CPU fallback on OOM."""
from __future__ import annotations

import gc
import logging
import subprocess
import threading
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger("karaoke.separate")
GPU_LOCK = threading.Lock()
SR = 44100


def decode_stereo(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "2", "-ar", str(SR),
                          "-f", "f32le", "pipe:1"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy()  # (2, n)


def encode(wav: np.ndarray, out: Path, bitrate: str = "192k", mono16k: bool = False) -> None:
    """wav (2, n) float32 → AAC m4a (or 16 kHz mono mp3 for ASR)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    inter = np.ascontiguousarray(np.clip(wav, -1, 1).T.astype(np.float32))
    if mono16k:
        args = ["-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"]
    else:
        args = ["-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart", "-f", "mp4"]
    p = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2",
                        "-i", "pipe:0", *args, str(tmp)], input=inter.tobytes(), capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg encode failed: {p.stderr.decode(errors='ignore')[-500:]}")
    tmp.replace(out)


def _run(model, wav, device: str, segment: int):
    import torch
    from demucs.apply import apply_model

    t = torch.from_numpy(wav)
    ref = t.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    t = (t - mean) / std
    seg = min(float(segment), float(getattr(model, "segment", segment)))
    with torch.no_grad():
        out = apply_model(model, t[None], device=device, shifts=1, split=True, segment=seg,
                          overlap=0.25, progress=False)[0]
    out = out * std + mean
    vi = model.sources.index("vocals")
    return out[vi].cpu().numpy()


def separate(source: Path, stems_dir: Path, asr_mp3: Path, model_name: str = "htdemucs",
             device_pref: str = "auto", segment: int = 7, progress: Callable[[float], None] | None = None) -> str:
    """Writes stems/vocals_0.m4a, stems/no_vocals_0.m4a and the 16 kHz vocals mp3. Returns device used."""
    import torch
    from demucs.pretrained import get_model

    wav = decode_stereo(source)
    if progress:
        progress(0.1)
    device = device_pref
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    with GPU_LOCK:
        model = get_model(model_name)
        model.eval()
        try:
            try:
                vocals = _run(model, wav, device, segment)
            except torch.cuda.OutOfMemoryError:
                log.warning("CUDA OOM during separation, falling back to CPU")
                gc.collect()
                torch.cuda.empty_cache()
                device = "cpu"
                torch.set_num_threads(8)
                vocals = _run(model, wav, "cpu", segment)
        finally:
            del model
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
    if progress:
        progress(0.8)
    no_vocals = wav - vocals
    encode(no_vocals, stems_dir / "no_vocals_0.m4a")
    encode(vocals, stems_dir / "vocals_0.m4a")
    encode(vocals, asr_mp3, mono16k=True)
    if progress:
        progress(1.0)
    return device

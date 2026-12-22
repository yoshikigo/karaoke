"""Chord recognition for the guitar sheet (吉他譜): beat-synchronous chroma of the backing track + bass chroma,
chord templates and Viterbi smoothing. No pretrained model, CPU only, ~10–30 s per song."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

ALGO = "chroma-hmm-1"
SR, HOP = 22050, 512
QUALITIES = {                     # intervals, template weights, log prior (7ths need clear evidence)
    "":     ((0, 4, 7), (1.0, 1.0, 1.0), 0.0),
    "m":    ((0, 3, 7), (1.0, 1.0, 1.0), 0.0),
    "7":    ((0, 4, 7, 10), (1.0, 1.0, 0.8, 0.7), -0.3),
    "m7":   ((0, 3, 7, 10), (1.0, 1.0, 0.8, 0.7), -0.3),
    "maj7": ((0, 4, 7, 11), (1.0, 1.0, 0.8, 0.7), -0.4),
}
KK_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KK_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def decode_mono(path: Path, sr: int = SR) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(sr),
                          "-f", "f32le", "pipe:1"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def labels() -> list[tuple[int, str]]:
    return [(r, q) for r in range(12) for q in QUALITIES]


def templates() -> tuple[np.ndarray, np.ndarray]:
    T, prior = [], []
    for r, q in labels():
        ivs, w, p = QUALITIES[q]
        t = np.zeros(12)
        for i, x in zip(ivs, w):
            t[(r + i) % 12] = x
        T.append(t / np.linalg.norm(t))
        prior.append(p)
    return np.array(T), np.array(prior)


def features(y: np.ndarray, sr: int = SR) -> dict:
    """Beat times plus per-beat chroma, bass chroma and loudness."""
    import librosa

    dur = len(y) / sr
    harm = librosa.effects.harmonic(y, margin=2.0)
    chroma = librosa.feature.chroma_cqt(y=harm, sr=sr, hop_length=HOP, n_octaves=6, fmin=librosa.note_to_hz("C2"))
    bass_cqt = np.abs(librosa.cqt(harm, sr=sr, hop_length=HOP, fmin=librosa.note_to_hz("E1"),
                                  n_bins=36, bins_per_octave=12))
    bass = np.zeros((12, bass_cqt.shape[1]))
    for i in range(36):                       # E1 = pitch class 4
        bass[(4 + i) % 12] += bass_cqt[i]
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    _tempo, beats = librosa.beat.beat_track(y=y, sr=sr, hop_length=HOP, trim=False)
    beats = np.asarray(beats, dtype=int)
    n = chroma.shape[1]
    if len(beats) < 8 or np.median(np.diff(beats)) * HOP / sr > 1.5:   # no usable beat → 0.5 s grid
        beats = np.arange(0, n, max(1, int(0.5 * sr / HOP)))
    bounds = np.unique(np.concatenate([[0], beats[beats < n], [n]]))
    sync = lambda m, agg: np.stack([agg(m[:, a:b], axis=1) for a, b in zip(bounds[:-1], bounds[1:]) if b > a], 1)
    pairs = [(a, b) for a, b in zip(bounds[:-1], bounds[1:]) if b > a]
    times = np.array([a for a, _ in pairs] + [pairs[-1][1]]) * HOP / sr
    times[-1] = dur
    return {"times": times, "chroma": sync(chroma, np.median), "bass": sync(bass, np.mean),
            "rms": np.array([rms[a:b].mean() for a, b in pairs]), "duration": dur}


def decode(f: dict, stay: float = 0.75, kappa: float = 14.0, bass_w: float = 0.35) -> list[dict]:
    """Viterbi over chord labels per beat. Returns change points [{t, r, q}] (r None = no chord)."""
    T, prior = templates()
    labs = labels()
    C = f["chroma"] / (np.linalg.norm(f["chroma"], axis=0, keepdims=True) + 1e-9)
    B = f["bass"] / (f["bass"].max(axis=0, keepdims=True) + 1e-9)
    score = T @ C                                                    # (K, beats) cosine
    roots = np.array([r for r, _ in labs])
    score = score + bass_w * B[roots] + prior[:, None] / kappa
    em = kappa * score
    K, n = em.shape
    ls, lm = np.log(stay), np.log((1 - stay) / (K - 1))
    dp, back = em[:, 0].copy(), np.zeros((K, n), dtype=int)
    for i in range(1, n):
        best = int(dp.argmax())
        move = dp[best] + lm
        keep = dp + ls
        back[:, i] = np.where(keep >= move, np.arange(K), best)
        dp = np.maximum(keep, move) + em[:, i]
    path = [int(dp.argmax())]
    for i in range(n - 1, 0, -1):
        path.append(back[path[-1], i])
    path.reverse()
    loud = 20 * np.log10(f["rms"] + 1e-9)
    quiet = loud < np.percentile(loud, 95) - 30
    out: list[dict] = []
    for i, k in enumerate(path):
        r, q = (None, "") if quiet[i] else labs[k]
        if not out or (out[-1]["r"], out[-1]["q"]) != (r, q):
            out.append({"t": round(float(f["times"][i]), 3), "r": r, "q": q})
    return out


def estimate_key(f: dict) -> dict:
    w = f["rms"] / (f["rms"].max() + 1e-9)
    prof = (f["chroma"] * w).sum(axis=1)
    best = max(((np.corrcoef(np.roll(kk, r), prof)[0, 1], r, mode)
                for r in range(12) for kk, mode in ((KK_MAJ, "maj"), (KK_MIN, "min"))), key=lambda x: x[0])
    return {"root": best[1], "mode": best[2]}


def recognize(audio: Path) -> dict:
    f = features(decode_mono(audio))
    return {"v": 1, "algo": ALGO, "source": "auto", "duration": round(f["duration"], 3),
            "key": estimate_key(f), "changes": decode(f)}


# ---------------------------------------------------------------- manual edits
NOTE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
EDIT_QUALITIES = {"", "m", "7", "m7", "maj7", "sus4", "sus2", "7sus4", "dim", "dim7", "m7b5", "aug", "6", "m6",
                  "add9", "9", "m9", "mmaj7"}


def validate(doc: dict, duration: float | None = None) -> dict:
    ch = doc.get("changes")
    if not isinstance(ch, list) or len(ch) > 5000:
        raise ValueError("changes 必須是陣列")
    out, last = [], -1.0
    for c in ch:
        t, r, q, b = c.get("t"), c.get("r"), c.get("q") or "", c.get("b")
        if not isinstance(t, (int, float)) or t < 0 or (duration and t > duration + 1) or t < last:
            raise ValueError("和弦時間必須遞增且在歌曲長度內")
        if r is not None and (not isinstance(r, int) or not 0 <= r < 12):
            raise ValueError("和弦根音錯誤")
        if q not in EDIT_QUALITIES:
            raise ValueError(f"不支援的和弦種類：{q}")
        if b is not None and (r is None or not isinstance(b, int) or not 0 <= b < 12):
            raise ValueError("低音錯誤")
        item = {"t": round(float(t), 3), "r": r, "q": q if r is not None else ""}
        if b is not None and b != r:
            item["b"] = b
        out.append(item)
        last = t
    key = doc.get("key") or {}
    if not (isinstance(key.get("root"), int) and 0 <= key["root"] < 12 and key.get("mode") in ("maj", "min")):
        raise ValueError("key 錯誤")
    return {"changes": out, "key": {"root": key["root"], "mode": key["mode"]}}

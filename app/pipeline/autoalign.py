"""字幕校正 — automatic lyric ↔ vocal alignment (numpy only).

Stages (each optional, each degrades gracefully):
  A  offset : global offset (+ linear drift) by cross-correlating lyric activity with the vocals RMS envelope
  B  asr    : align lyric text to ASR text on pronunciation keys, transfer ASR timings to lyric words
  C  snap   : snap line starts to nearest vocal onset, trim line ends that run into silence
A no-ground-truth quality score (line-span ∩ vocal activity, onset hits) is computed before/after;
results that score worse are not applied unless forced.
"""
from __future__ import annotations

import copy
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import align, lyricmatch

HOP_FINE = 0.02
MIN_WORD = align.MIN_WORD


# ====================================================================== envelopes
@dataclass
class Envelope:
    db: np.ndarray
    hop: float
    thr: float

    @property
    def duration(self) -> float:
        return len(self.db) * self.hop

    def active(self) -> np.ndarray:
        return self.db > self.thr


def _thr(db: np.ndarray) -> float:
    return max(float(np.percentile(db, 10)) + 12.0, -40.0) if len(db) else -40.0


def env_from_db(db: np.ndarray, hop: float) -> Envelope:
    db = np.asarray(db, dtype=np.float32)
    return Envelope(db, hop, _thr(db))


def coarse_env(env_json: dict | None) -> Envelope | None:
    if not env_json or not env_json.get("rms"):
        return None
    q = np.asarray(env_json["rms"], dtype=np.float32)
    return env_from_db(q / 255.0 * 60.0 - 60.0, env_json.get("hop_ms", 100) / 1000.0)


def load_or_build_fine_env(mp3: Path, cache: Path) -> Envelope | None:
    import json

    from .envelope import decode_mono, rms_frames, to_db

    try:
        if cache.is_file() and cache.stat().st_mtime >= mp3.stat().st_mtime:
            d = json.loads(cache.read_text())
            q = np.asarray(d["rms"], dtype=np.float32)
            return env_from_db(q / 255.0 * 60.0 - 60.0, d["hop_ms"] / 1000.0)
    except (OSError, ValueError, KeyError):
        pass
    if not mp3.is_file():
        return None
    db = to_db(rms_frames(decode_mono(mp3), hop=HOP_FINE))
    q = np.clip((db + 60) / 60 * 255, 0, 255).astype(np.uint8)
    try:
        tmp = cache.with_name(cache.name + ".tmp")
        tmp.write_text(json.dumps({"hop_ms": int(HOP_FINE * 1000), "rms": q.tolist()}, separators=(",", ":")))
        tmp.replace(cache)
    except OSError:
        pass
    return env_from_db(q.astype(np.float32) / 255.0 * 60.0 - 60.0, HOP_FINE)


# ====================================================================== doc helpers
def _shift_line(ln: dict, f) -> None:
    ln["start"] = round(max(0.0, f(ln["start"])), 3)
    ln["end"] = round(max(0.0, f(ln["end"])), 3)
    for w in ln.get("words") or []:
        w["s"] = round(max(0.0, f(w["s"])), 3)
        w["e"] = round(max(0.0, f(w["e"])), 3)
    if ln["end"] <= ln["start"]:
        ln["end"] = round(ln["start"] + 0.5, 3)
    fit_words(ln)


def bake_offset(doc: dict) -> float:
    """Make times absolute: lyric time T was displayed at audio time T - offset."""
    off = (doc.get("offset_ms") or 0) / 1000.0
    if off:
        for ln in doc["lines"]:
            _shift_line(ln, lambda t: t - off)
    doc["offset_ms"] = 0
    return off


def apply_time_map(doc: dict, a: float, b: float) -> None:
    for ln in doc["lines"]:
        _shift_line(ln, lambda t: a * t + b)


def fit_words(ln: dict) -> None:
    """Ensure words exist, match the text, are monotonic and lie inside [start, end]."""
    if not ln.get("words") or not align.words_match_text(ln):
        align.rebuild_words(ln)
        return
    ws = ln["words"]
    s, e = float(ln["start"]), float(ln["end"])
    n = len(ws)
    if e - s < 0.02 * n:
        align.rebuild_words(ln)
        return
    lo, hi = ws[0]["s"], ws[-1]["e"]
    if lo < s - 1e-3 or hi > e + 1e-3:
        if hi - lo <= 1e-6:
            align.rebuild_words(ln)
            return
        k = (e - s) / (hi - lo)
        for w in ws:
            w["s"] = s + (w["s"] - lo) * k
            w["e"] = s + (w["e"] - lo) * k
    step = min(0.02, (e - s) / n)
    prev = s - step
    for i, w in enumerate(ws):
        w["s"] = min(max(w["s"], prev + (step if i else 0.0), s), e - step * (n - i))
        prev = w["s"]
    for i, w in enumerate(ws):
        nxt = ws[i + 1]["s"] if i + 1 < n else e
        w["e"] = min(max(w["e"], w["s"] + step), nxt if i + 1 < n else e)
        w["e"] = max(w["e"], w["s"])
        w["s"], w["e"] = round(w["s"], 3), round(w["e"], 3)


def enforce_order(doc: dict) -> None:
    L = doc["lines"]
    for i in range(1, len(L)):
        if L[i]["start"] < L[i - 1]["start"]:
            L[i]["start"] = L[i - 1]["end"]
            if L[i]["end"] <= L[i]["start"]:
                L[i]["end"] = L[i]["start"] + max(0.5, MIN_WORD * len(L[i].get("words") or [1]))
        if L[i - 1]["end"] > L[i]["start"]:
            L[i - 1]["end"] = max(L[i]["start"], L[i - 1]["start"] + 0.05)
            if L[i - 1]["end"] > L[i]["start"]:  # degenerate: push the later line
                L[i]["start"] = L[i - 1]["end"]
                L[i]["end"] = max(L[i]["end"], L[i]["start"] + 0.3)
    for ln in L:
        ln["start"], ln["end"] = round(ln["start"], 3), round(ln["end"], 3)
        fit_words(ln)


# ====================================================================== stage A
@dataclass
class OffsetResult:
    offset_s: float
    conf: float
    peak: float
    z: float
    drift: float = 1.0
    intercept: float = 0.0
    accepted: bool = False


def lyric_activity(lines: list[dict], hop: float, n: int, t_lo: float = 0.0, t_hi: float = 1e9) -> np.ndarray:
    L = np.zeros(n, dtype=np.float32)
    for ln in lines:
        s, e = float(ln["start"]), float(ln["end"])
        if s < t_lo or s >= t_hi:
            continue
        syl = sum(align._weight(t) for t in align.tokenize(ln.get("text", ""))) or 1.0
        sung = min(max(0.30 * syl + 0.4, 0.6), max(e - s, 0.3))
        a, b = int(s / hop), int((s + sung) / hop) + 1
        L[max(0, a):max(0, min(n, b))] = 1.0
    return L


def _vocal_activity(env: Envelope) -> np.ndarray:
    return np.clip((env.db - env.thr) / 12.0, 0.0, 1.0).astype(np.float32)


def _xcorr(L: np.ndarray, V: np.ndarray, lags: np.ndarray) -> np.ndarray:
    Lc = L - L.mean()
    Vc = V - V.mean()
    nL, nV = float(np.linalg.norm(Lc)), float(np.linalg.norm(Vc))
    if nL == 0 or nV == 0:
        return np.zeros(len(lags), dtype=np.float32)
    n = len(L)
    r = np.empty(len(lags), dtype=np.float32)
    for k, lag in enumerate(lags):
        if lag >= 0:
            r[k] = float(np.dot(Lc[: n - lag], Vc[lag:n])) if lag < n else 0.0
        else:
            r[k] = float(np.dot(Lc[-lag:n], Vc[: n + lag])) if -lag < n else 0.0
    return r / (nL * nV)


def _search(lines, env: Envelope, search: float, t_lo=0.0, t_hi=1e9) -> OffsetResult:
    n = len(env.db)
    L = lyric_activity(lines, env.hop, n, t_lo, t_hi)
    if L.sum() * env.hop < 5.0:
        return OffsetResult(0.0, 0.0, 0.0, 0.0)
    V = _vocal_activity(env)
    K = int(round(search / env.hop))
    lags = np.arange(-K, K + 1)
    r = _xcorr(L, V, lags)
    best = int(np.argmax(r))
    peak = float(r[best])
    # main lobe = contiguous lags around the peak above half-way between median and peak. Dense vocals give a
    # broad lobe (several s), so "second best" must be measured outside the lobe, not just > 1 s away.
    med = float(np.median(r))
    cut = peak - 0.5 * (peak - med)
    lo = best
    while lo > 0 and r[lo - 1] >= cut:
        lo -= 1
    hi = best
    while hi < len(r) - 1 and r[hi + 1] >= cut:
        hi += 1
    outside = np.ones(len(r), dtype=bool)
    outside[lo:hi + 1] = False
    second = float(r[outside].max()) if outside.any() else med
    sd = float(r.std()) or 1e-6
    z = (peak - float(r.mean())) / sd
    margin = (peak - second) / max(peak, 1e-6)
    conf = float(np.clip(margin / 0.3, 0, 1) * np.clip((peak - 0.15) / 0.2, 0, 1))
    if min(best, len(r) - 1 - best) * env.hop < 0.5:
        conf = 0.0          # peak on the search edge: the true offset is outside the range
    res = OffsetResult(float(lags[best] * env.hop), conf, peak, z)
    res.accepted = conf >= 0.35 and peak >= 0.2
    return res


def _window_offsets(lines, env: Envelope, search: float, win: float = 90.0, step: float = 45.0):
    if not lines:
        return []
    t0 = float(lines[0]["start"])
    t1 = max(float(l["end"]) for l in lines)
    out = []
    t = t0
    while t < t1:
        r = _search(lines, env, search, t, t + win)
        sung = sum(min(l["end"] - l["start"], 4) for l in lines if t <= l["start"] < t + win)
        if r.accepted and r.conf >= 0.5 and sung >= 15:
            centre = np.mean([l["start"] for l in lines if t <= l["start"] < t + win])
            out.append((float(centre), r.offset_s, r.conf))
        t += step
    return out


def search_range(env: Envelope) -> float:
    """MV cuts often add 10–30 s of intro compared to the album timing LRCLIB has."""
    return float(min(60.0, max(15.0, 0.3 * env.duration)))


def refine_with_onsets(lines: list[dict], onsets: np.ndarray, center: float, width: float = 2.0,
                       step: float = 0.02) -> tuple[float, float]:
    """Fine-tune the offset so line starts land on phrase onsets. Returns (offset, gain) where gain is the
    improvement of the soft hit score over `center` (0 when nothing better)."""
    if len(onsets) < 3 or not lines:
        return center, 0.0
    st = np.array([float(l["start"]) for l in lines])
    on = np.sort(onsets)

    def score(off):
        t = st + off
        idx = np.clip(np.searchsorted(on, t), 1, len(on) - 1)
        d = np.minimum(np.abs(on[idx] - t), np.abs(on[idx - 1] - t))
        return float(np.mean(np.exp(-(d / 0.2) ** 2)))

    cands = np.arange(center - width, center + width + 1e-9, step)
    vals = np.array([score(c) for c in cands])
    k = int(np.argmax(vals))
    base = score(center)
    return (float(cands[k]), float(vals[k] - base)) if vals[k] > base + 0.05 else (center, 0.0)


def estimate_offset(lines: list[dict], env: Envelope, search: float | None = None,
                    fine: Envelope | None = None) -> OffsetResult:
    """Global offset; if windows disagree linearly (tempo/cut drift) fit offset(t) = (a-1)·t + b."""
    if search is None:
        search = search_range(env)
    res = _search(lines, env, search)
    wins = _window_offsets(lines, env, search)
    if len(wins) >= 3:
        x = np.array([w[0] for w in wins])
        y = np.array([w[1] for w in wins])
        wt = np.array([w[2] for w in wins])
        m, c = np.polyfit(x, y, 1, w=wt)
        resid = np.abs(y - (m * x + c))
        # drop the worst outlier once (e.g. a repeated-chorus window locking onto the wrong repeat)
        if resid.max() > 0.6 and len(wins) >= 4:
            keep = resid < resid.max()
            m, c = np.polyfit(x[keep], y[keep], 1, w=wt[keep])
            x, y, resid = x[keep], y[keep], np.abs(y[keep] - (m * x[keep] + c))
        span = x.max() - x.min()
        if resid.max() <= 0.6 and abs(m * span) > 0.4 and abs(m) <= 0.03:
            res.drift = float(1.0 + m)
            res.intercept = float(c)
            mapped = [{"start": res.drift * float(l["start"]) + res.intercept} for l in lines]
            d, gain = refine_with_onsets(mapped, detect_onsets(fine or env), 0.0, width=1.0)
            if gain > 0:
                res.intercept += d
            res.offset_s = float(m * x.mean() + res.intercept)
            res.conf = float(max(res.conf, min(1.0, wt.mean())))
            res.accepted = True
            return res
        if not res.accepted and resid.max() <= 0.3 and span >= 0.4 * (x.max() + 1e-6):
            # windows agree on a constant offset even though the global peak was ambiguous
            res.offset_s = float(np.median(y))
            res.conf = float(min(1.0, wt.mean()))
            res.accepted = True
    if not res.accepted:
        return res
    if fine is not None and fine.hop < env.hop:
        n = len(fine.db)
        L = lyric_activity(lines, fine.hop, n)
        V = _vocal_activity(fine)
        c = int(round(res.offset_s / fine.hop))
        w = int(round(max(0.3, env.hop * 3) / fine.hop))
        lags = np.arange(c - w, c + w + 1)
        r = _xcorr(L, V, lags)
        res.offset_s = float(lags[int(np.argmax(r))] * fine.hop)
    # broad correlation lobes (dense vocals) leave ±1–2 s of uncertainty: pull line starts onto phrase onsets
    off2, gain = refine_with_onsets(lines, detect_onsets(fine or env), res.offset_s)
    if gain > 0:
        res.offset_s = off2
    res.intercept = res.offset_s
    return res


# ====================================================================== stage B
@dataclass
class ATok:
    tok: lyricmatch.Tok
    ts: float
    te: float
    q: float


def _lang_for_match(lang: str | None) -> str:
    return {"yue": "zh", "zh": "zh", "ja": "ja", "ko": "ko"}.get(lang or "", "latin")


def asr_tokens(segments: list[dict], words: list[dict], lang: str) -> tuple[list[ATok], bool]:
    out: list[ATok] = []
    word_level = bool(words)
    if word_level:
        src = [(w.get("word") or "", float(w["start"]), float(w["end"]), 1.0) for w in words]
    else:
        src = [(s.get("text") or "", float(s["start"]), float(s["end"]), 0.5)
               for s in segments if not align.is_hallucination(s.get("text") or "")]
    for text, s, e, q in src:
        toks = lyricmatch.norm_tokens(text, lang)
        if not toks:
            continue
        e = max(e, s + 0.02)
        n = len(toks)
        for k, t in enumerate(toks):
            out.append(ATok(t, s + (e - s) * k / n, s + (e - s) * (k + 1) / n, q))
    return out, word_level


def _lis_indices(vals: list[float]) -> list[int]:
    """Indices of a longest non-decreasing subsequence."""
    import bisect

    tails: list[float] = []
    tails_idx: list[int] = []
    prev = [-1] * len(vals)
    for i, v in enumerate(vals):
        k = bisect.bisect_right(tails, v)
        if k == len(tails):
            tails.append(v)
            tails_idx.append(i)
        else:
            tails[k] = v
            tails_idx[k] = i
        prev[i] = tails_idx[k - 1] if k > 0 else -1
    out = []
    i = tails_idx[-1] if tails_idx else -1
    while i >= 0:
        out.append(i)
        i = prev[i]
    return out[::-1]


@dataclass
class AnchorResult:
    anchors: dict          # (li, wi) -> (s, e, q)
    matched_ratio: float
    word_level: bool
    n_tokens: int


def anchor_lyrics(doc: dict, atoks: list[ATok], lang: str, word_level: bool,
                  prior_confident: bool) -> AnchorResult:
    lyr: list[tuple[int, int, lyricmatch.Tok]] = []
    for li, ln in enumerate(doc["lines"]):
        for t in lyricmatch.norm_tokens(ln["text"], lang):
            lyr.append((li, t.unit, t))
    if not lyr or not atoks:
        return AnchorResult({}, 0.0, word_level, len(lyr))
    pairs = lyricmatch.nw_align([x[2] for x in lyr], [a.tok for a in atoks])
    # candidate anchors per token
    cand = []
    for i, j in pairs:
        li, wi, _ = lyr[i]
        ln = doc["lines"][li]
        ts = atoks[j].ts
        # distance from the line's current span (line-level times are all LRC gives us)
        d = (ts - ln["end"]) if ts > ln["end"] else (ts - ln["start"]) if ts < ln["start"] else 0.0
        cand.append((i, li, wi, ts, atoks[j].te, atoks[j].q, d))
    if not cand:
        return AnchorResult({}, 0.0, word_level, len(lyr))
    deltas = np.abs([c[6] for c in cand])
    lim = max(6.0, 3.0 * float(np.median(deltas))) if prior_confident else 20.0
    cand = [c for c in cand if abs(c[6]) <= lim]
    keep = _lis_indices([c[3] for c in cand])
    cand = [cand[k] for k in keep]
    anchors: dict = {}
    for _, li, wi, ts, te, q, _d in cand:
        if (li, wi) in anchors:
            s, e, qq = anchors[(li, wi)]
            anchors[(li, wi)] = (min(s, ts), max(e, te), max(qq, q))
        else:
            anchors[(li, wi)] = (ts, te, q)
    return AnchorResult(anchors, len(cand) / len(lyr), word_level, len(lyr))


def _warp_fn(doc: dict, anchors: dict):
    xs, ys = [], []
    for (li, wi), (s, _e, _q) in sorted(anchors.items()):
        words = doc["lines"][li]["words"]
        xs.append(words[wi]["s"] if wi < len(words) else doc["lines"][li]["start"])
        ys.append(s)
    if not xs:
        return lambda t: t
    order = np.argsort(xs, kind="stable")
    xs = np.asarray(xs)[order]
    ys = np.maximum.accumulate(np.asarray(ys)[order])
    keep = np.concatenate(([True], np.diff(xs) > 1e-6))
    xs, ys = xs[keep], ys[keep]

    def f(t: float) -> float:
        if t <= xs[0]:
            return float(t + (ys[0] - xs[0]))
        if t >= xs[-1]:
            return float(t + (ys[-1] - xs[-1]))
        return float(np.interp(t, xs, ys))
    return f


def apply_anchors(doc: dict, anchors: dict) -> None:
    warp = _warp_fn(doc, anchors)
    # line-level shift for lines without anchors: interpolate the start shift of anchored neighbour lines
    anchored_lines = sorted({li for (li, _w) in anchors})
    ref = []
    for li in anchored_lines:
        ln = doc["lines"][li]
        wi0 = min(wi for (l2, wi) in anchors if l2 == li)
        orig_w = ln["words"][wi0]["s"] if wi0 < len(ln["words"]) else ln["start"]
        ref.append((orig_w, anchors[(li, wi0)][0] - orig_w))
    ref.sort()
    rx = np.array([r[0] for r in ref]) if ref else None
    ry = np.array([r[1] for r in ref]) if ref else None

    def line_shift(t: float) -> float:
        if rx is None:
            return 0.0
        return float(np.interp(t, rx, ry))

    for li, ln in enumerate(doc["lines"]):
        words = ln["words"]
        n = len(words)
        weights = [align._weight(w["t"]) for w in words]
        A = sorted(wi for (l2, wi) in anchors if l2 == li and wi < n)
        orig = [(w["s"], w["e"]) for w in words]
        if not A:
            d = line_shift(ln["start"])
            _shift_line(ln, lambda t: t + d)
            ln["conf"] = 0.15
            continue
        for wi in A:
            s, e, _q = anchors[(li, wi)]
            words[wi]["s"], words[wi]["e"] = s, max(e, s + MIN_WORD)
        for x, y in zip(A, A[1:]):
            if words[x]["e"] > words[y]["s"]:
                words[x]["e"] = max(words[x]["s"] + 0.02, words[y]["s"])
            k = y - x - 1
            if k <= 0:
                continue
            lo, hi = words[x]["e"], words[y]["s"]
            if hi - lo < MIN_WORD * k:
                lo = max(words[x]["s"] + 0.02, hi - MIN_WORD * k)
                words[x]["e"] = lo
            filled = align.distribute_words(lo, max(hi, lo + 0.02 * k), [w["t"] for w in words[x + 1:y]])
            for w, f in zip(words[x + 1:y], filled):
                w["s"], w["e"] = f["s"], f["e"]
        a0, a1 = A[0], A[-1]
        # typical sung word length in this line, from the anchored words (fallback 0.4 s)
        spans = [anchors[(li, wi)][1] - anchors[(li, wi)][0] for wi in A]
        per = float(np.clip(np.median(spans), 0.15, 0.8)) if spans else 0.4
        if a0 > 0:
            dur = max(min(sum(e - s for s, e in orig[:a0]), per * sum(weights[:a0]) * 1.2), MIN_WORD * a0)
            end = words[a0]["s"]
            start = max(end - dur, warp(orig[0][0]) if warp(orig[0][0]) < end - MIN_WORD * a0 else end - dur, 0.0)
            filled = align.distribute_words(start, end, [w["t"] for w in words[:a0]])
            for w, f in zip(words[:a0], filled):
                w["s"], w["e"] = f["s"], f["e"]
        if a1 < n - 1:
            k = n - 1 - a1
            dur = max(min(sum(e - s for s, e in orig[a1 + 1:]), per * sum(weights[a1 + 1:]) * 1.2), MIN_WORD * k)
            start = words[a1]["e"]
            filled = align.distribute_words(start, start + dur, [w["t"] for w in words[a1 + 1:]])
            for w, f in zip(words[a1 + 1:], filled):
                w["s"], w["e"] = f["s"], f["e"]
        for w in words:
            w["s"], w["e"] = round(w["s"], 3), round(w["e"], 3)
        ln["start"], ln["end"] = words[0]["s"], words[-1]["e"]
        tot = sum(weights) or 1.0
        qs = [anchors[(li, wi)][2] for wi in A]
        ln["conf"] = round(sum(weights[wi] for wi in A) / tot * float(np.mean(qs)), 3)
    enforce_order(doc)


# ====================================================================== stage C
def detect_onsets(env: Envelope, pre_silence: float = 0.25) -> np.ndarray:
    """Phrase onsets: a ≥6 dB rise that comes after a dip (breath / gap) clearly below the new level.
    Works on real Demucs vocals where reverb keeps gaps above the activity threshold: the test is relative
    (≥8 dB below on average, ≥12 dB at the deepest point) rather than "silent".
    Word onsets inside a phrase don't have such a dip and are ignored."""
    db = env.db
    if len(db) < 10:
        return np.zeros(0)
    k = max(1, int(round(0.06 / env.hop)))
    ds = np.convolve(db, np.ones(k) / k, mode="same") if k > 1 else db.astype(np.float32)
    r = max(1, int(round(0.06 / env.hop)))       # rise measured over ~60 ms (one frame at 100 ms hop)
    rise = np.zeros_like(ds)
    rise[r:] = ds[r:] - ds[:-r]
    pre = max(2, int(round(pre_silence / env.hop)))
    win = max(1, int(round(0.1 / env.hop)))
    ahead = max(1, int(round(0.04 / env.hop)))
    out: list[float] = []
    for i in range(pre + r, len(ds) - ahead):
        if rise[i] < 6.0:
            continue
        level = float(ds[min(len(ds) - 1, i + ahead)])
        if level <= env.thr:
            continue
        lo, hi = max(0, i - win), min(len(ds), i + win + 1)
        if rise[i] < rise[lo:hi].max():
            continue
        before = ds[i - r - pre + 1:i - r + 1]
        if before.mean() > level - 8.0 or before.min() > level - 12.0:
            continue
        t = max(0.0, (i - r / 2.0) * env.hop)
        if out and t - out[-1] < pre_silence:
            continue
        out.append(t)
    return np.asarray(out)


def snap_and_trim(doc: dict, env: Envelope, onsets: np.ndarray, win: float = 0.4,
                  skip_conf: float | None = None) -> tuple[int, int]:
    snapped = trimmed = 0
    act = env.active()
    L = doc["lines"]
    for i, ln in enumerate(L):
        words = ln["words"]
        if not words:
            continue
        lo = L[i - 1]["end"] if i > 0 else 0.0
        if len(onsets) and not (skip_conf is not None and (ln.get("conf") or 0) >= skip_conf):
            s = ln["start"]
            cand = onsets[(onsets >= max(lo, s - win)) & (onsets <= s + win)]
            if len(cand):
                c = float(cand[np.argmin(np.abs(cand - s))])
                hi_lim = words[1]["s"] - MIN_WORD if len(words) > 1 else ln["end"] - MIN_WORD
                c = min(c, hi_lim)
                if abs(c - s) > 0.01 and c >= lo:
                    words[0]["s"] = round(c, 3)
                    if words[0]["e"] <= c + 0.02:
                        words[0]["e"] = round(c + MIN_WORD, 3)
                    ln["start"] = words[0]["s"]
                    snapped += 1
        # trim end that runs into silence
        e = ln["end"]
        k = min(len(act) - 1, int(e / env.hop))
        min_len = max(0.3, MIN_WORD * len(words))
        floor_k = int((ln["start"] + min_len) / env.hop)
        j = k
        while j > floor_k and j >= 0 and not act[j]:
            j -= 1
        if (k - j) * env.hop >= 0.3:
            new_e = max((j + 1) * env.hop + 0.15, ln["start"] + min_len)
            if new_e < e:
                # words were spread over the too-long span: compress them into the sung part
                k = (new_e - ln["start"]) / max(e - ln["start"], 1e-6)
                for w in words:
                    w["s"] = round(ln["start"] + (w["s"] - ln["start"]) * k, 3)
                    w["e"] = round(ln["start"] + (w["e"] - ln["start"]) * k, 3)
                ln["end"] = round(new_e, 3)
                trimmed += 1
        fit_words(ln)
    return snapped, trimmed


# ====================================================================== quality
def quality_score(doc: dict, env: Envelope, onsets: np.ndarray | None = None) -> dict:
    act = env.active()
    n = len(act)
    sung = hit = 0.0
    tot = 0.0
    lines = doc["lines"]
    if onsets is None:
        onsets = detect_onsets(env)
    tol = 0.3 if env.hop <= 0.05 else 0.4
    for ln in lines:
        ws = ln.get("words") or []
        s = ws[0]["s"] if ws else ln["start"]
        e = ws[-1]["e"] if ws else ln["end"]
        a, b = int(s / env.hop), int(np.ceil(e / env.hop))
        a, b = max(0, min(n, a)), max(0, min(n, b))
        tot += max(b - a, 1)
        sung += float(act[a:b].sum())
        if len(onsets) and float(np.min(np.abs(onsets - ln["start"]))) <= tol:
            hit += 1
    overlap = sung / tot if tot else 0.0
    onset_hit = hit / len(lines) if lines else 0.0
    return {"overlap": round(overlap, 3), "onset_hit": round(onset_hit, 3),
            "score": round(0.7 * overlap + 0.3 * onset_hit, 3)}


# ====================================================================== orchestration
ALL_STAGES = ("offset", "asr", "snap")
ALIGN_VERSION = 3   # bump when the algorithm improves: the player re-runs the quick align for older reports


def run_alignment(doc: dict, coarse: Envelope | None, fine: Envelope | None,
                  asr: tuple[list, list] | None, lang: str | None,
                  stages=ALL_STAGES, force: bool = False) -> tuple[dict, dict]:
    """Returns (doc_to_save, report). If not applied, the returned doc is the untouched input."""
    original = doc
    doc = copy.deepcopy(doc)
    report: dict = {"v": ALIGN_VERSION, "at": time.time(), "stages": [], "applied": False, "offset_s": None, "offset_conf": None,
                    "drift": 1.0, "asr_matched": None, "asr_anchors": None, "asr_word_level": None,
                    "snapped_starts": 0, "trimmed_ends": 0, "score_before": None, "score_after": None,
                    "low_conf_lines": 0, "reason": None, "baked_offset_s": 0.0}
    for ln in doc["lines"]:
        ln.pop("conf", None)
        fit_words(ln)
    env_q = fine or coarse
    if env_q is None or not env_q.active().any() or not doc["lines"]:
        report["reason"] = "no_vocals" if doc["lines"] else "no_lyrics"
        return original, report
    report["baked_offset_s"] = round(bake_offset(doc), 3)
    onsets = detect_onsets(fine) if fine is not None else detect_onsets(coarse)
    before = quality_score(doc, env_q, onsets)
    report["score_before"] = before["score"]
    mlang = _lang_for_match(lang)
    off_res = None

    if "offset" in stages:
        off_res = estimate_offset(doc["lines"], coarse or fine, fine=fine if coarse else None)
        report["offset_conf"] = round(off_res.conf, 3)
        if off_res.accepted:
            report["stages"].append("offset")
            report["offset_s"] = round(off_res.offset_s, 3)
            report["drift"] = round(off_res.drift, 4)
            if abs(off_res.offset_s) > 0.01 or off_res.drift != 1.0:
                trial = copy.deepcopy(doc)
                apply_time_map(trial, off_res.drift, off_res.intercept)
                gain = quality_score(trial, env_q, onsets)["score"] - before["score"]
                report["offset_gain"] = round(gain, 3)
                # a big jump must visibly improve the fit on its own, otherwise it is a chance peak
                need = 0.03 if abs(off_res.offset_s) > 3.0 or off_res.drift != 1.0 else -0.02
                if gain >= need or force:
                    doc = trial
                else:
                    off_res.accepted = False
                    report["stages"].remove("offset")
                    report["offset_rejected"] = "no_gain"
        else:
            report["offset_s"] = round(off_res.offset_s, 3)

    word_level_b = False
    if "asr" in stages and asr is not None:
        segs, words = asr
        atoks, word_level_b = asr_tokens(segs or [], words or [], mlang)
        prior_ok = bool(off_res and off_res.accepted) or "offset" not in stages
        ar = anchor_lyrics(doc, atoks, mlang, word_level_b, prior_ok)
        report["asr_matched"] = round(ar.matched_ratio, 3)
        report["asr_anchors"] = len(ar.anchors)
        report["asr_word_level"] = word_level_b
        need = 0.35 if word_level_b else 0.5
        if ar.matched_ratio >= need:
            apply_anchors(doc, ar.anchors)
            report["stages"].append("asr")
        else:
            report["asr_skipped"] = "low_match"

    offset_uncertain = ("offset" in stages and not (off_res and off_res.accepted)
                        and "asr" not in report["stages"])
    if offset_uncertain and "snap" in stages:
        # snapping / trimming lyrics that are seconds off would just squash lines into the wrong places
        report["snap_skipped"] = "offset_uncertain"
    elif "snap" in stages and (fine is not None or coarse is not None):
        senv = fine or coarse
        sn, tr = snap_and_trim(doc, senv, onsets, win=0.4 if senv.hop <= 0.05 else 0.3,
                               skip_conf=0.9 if word_level_b and "asr" in report["stages"] else None)
        report["snapped_starts"], report["trimmed_ends"] = sn, tr
        report["stages"].append("snap")

    enforce_order(doc)
    after = quality_score(doc, env_q, onsets)
    report["score_after"] = after["score"]
    report["detail"] = {"before": before, "after": after}
    default_conf = 0.5
    for ln in doc["lines"]:
        if "conf" not in ln:
            ln["conf"] = default_conf
    report["low_conf_lines"] = sum(1 for ln in doc["lines"] if ln["conf"] < 0.4)
    if not report["stages"] or (after["score"] < before["score"] - 0.02 and not force):
        report["reason"] = "nothing_to_do" if not report["stages"] else "score_regressed"
        return original, report
    report["applied"] = True
    doc["align"] = report
    errs = align.validate_lyrics(doc)
    if errs:
        for ln in doc["lines"]:
            align.rebuild_words(ln)
        if align.validate_lyrics(doc):
            report["applied"] = False
            report["reason"] = "invalid_result"
            return original, report
    return doc, report


def summary_zh(rep: dict) -> str:
    parts = []
    if rep.get("offset_s") is not None and "offset" in rep.get("stages", []):
        parts.append(f"位移 {rep['offset_s']:+.1f} 秒")
    if rep.get("drift") and abs(rep["drift"] - 1.0) > 1e-4:
        parts.append(f"速度修正 {(rep['drift'] - 1) * 100:+.1f}%")
    if rep.get("asr_matched") is not None:
        parts.append(f"對上 {round(rep['asr_matched'] * 100)}% 字" + ("" if "asr" in rep.get("stages", []) else "（太少，未採用）"))
    if rep.get("asr_skipped") == "asr_unavailable":
        parts.append("語音辨識連不上，只做時間位移")
    if rep.get("snapped_starts"):
        parts.append(f"{rep['snapped_starts']} 行起點對齊人聲")
    if rep.get("low_conf_lines"):
        parts.append(f"{rep['low_conf_lines']} 行低信心")
    if rep.get("score_before") is not None and rep.get("score_after") is not None:
        parts.append(f"吻合度 {round(rep['score_before'] * 100)}→{round(rep['score_after'] * 100)}")
    s = "、".join(parts) or "沒有可調整的地方"
    if not rep.get("applied"):
        reason = {"score_regressed": "結果比原本差，未套用", "no_vocals": "找不到人聲", "no_lyrics": "沒有歌詞",
                  "nothing_to_do": "偵測不到明確的位移", "invalid_result": "結果無效，未套用"}.get(rep.get("reason"), "未套用")
        s = f"{reason}（{s}）"
    return s

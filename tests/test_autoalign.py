import copy

import numpy as np
import pytest

from app.pipeline import align
from app.pipeline import autoalign as A

TEXTS = ["你是我的眼", "帶我領略四季的變換", "你是我的眼", "帶我穿越擁擠的人潮",
         "你是我的眼", "帶我閱讀浩瀚的書海", "因為你是我的眼", "讓我看見這世界就在我眼前"]


def truth_doc(seed=1, reps=3):
    rng = np.random.default_rng(seed)
    lines, t = [], 8.0
    for i, tx in enumerate(TEXTS * reps):
        d = 0.42 * len(tx) + rng.uniform(0, 0.3)
        lines.append(align.make_line(i + 1, t, t + d, tx))
        t += d + rng.uniform(1.0, 5.0)
        if i % 8 == 7:
            t += 12
    return {"lines": lines, "offset_ms": 0, "language": "zh"}


def make_env(doc, hop, shift=0.0, scale=1.0, seed=2, extra=20.0):
    rng = np.random.default_rng(seed)
    dur = doc["lines"][-1]["end"] * scale + shift + extra
    n = int(dur / hop)
    db = np.full(n, -55.0) + rng.normal(0, 2, n)
    for ln in doc["lines"]:
        for w in ln["words"]:
            a = int((w["s"] * scale + shift) / hop)
            b = int((w["s"] * scale + shift + (w["e"] - w["s"]) * 0.85) / hop) + 1
            a, b = max(0, a), max(0, b)
            db[a:b] = -15 + rng.normal(0, 2, b - a)
    return A.env_from_db(db, hop)


def lrc_like(doc, shift):
    """LRCLIB style: line ends = next line start, words evenly spread, all shifted."""
    d = copy.deepcopy(doc)
    L = d["lines"]
    for i, ln in enumerate(L):
        ln["start"] = round(ln["start"] + shift, 3)
    for i, ln in enumerate(L):
        ln["end"] = L[i + 1]["start"] if i + 1 < len(L) else round(ln["end"] + shift, 3)
        align.rebuild_words(ln)
    return d


def starts(doc):
    return np.array([l["start"] for l in doc["lines"]])


@pytest.fixture(scope="module")
def truth():
    return truth_doc()


def test_offset_recovered_coarse(truth):
    env = make_env(truth, 0.1)
    r = A.estimate_offset(lrc_like(truth, -2.3)["lines"], env)
    assert r.accepted and abs(r.offset_s - 2.3) <= 0.15 and r.conf >= 0.5


def test_offset_negative_refined_with_fine(truth):
    lrc = lrc_like(truth, +4.37)
    r = A.estimate_offset(lrc["lines"], make_env(truth, 0.1), fine=make_env(truth, 0.02))
    assert r.accepted and abs(r.offset_s + 4.37) <= 0.05


def test_offset_rejects_pure_noise(truth):
    rng = np.random.default_rng(0)
    env = A.env_from_db(np.full(2000, -55.0) + rng.normal(0, 3, 2000), 0.1)
    lrc = lrc_like(truth, 0)
    r = A.estimate_offset(lrc["lines"], env)
    assert not r.accepted
    new, rep = A.run_alignment(lrc, env, None, None, "zh", ["offset"])
    assert not rep["applied"] and new is lrc


def test_offset_search_range(truth):
    env = make_env(truth, 0.1)
    assert abs(A.estimate_offset(lrc_like(truth, -14.0)["lines"], env).offset_s - 14.0) < 0.2
    # MV intros can be long: the range scales with the song (here ~50 s)
    assert abs(A.estimate_offset(lrc_like(truth, -40.0)["lines"], env).offset_s - 40.0) < 0.3
    r = A.estimate_offset(lrc_like(truth, -90.0)["lines"], env)
    assert not (r.accepted and abs(r.offset_s - 90) < 1)          # out of range, no crash


def test_drift_detected():
    t = truth_doc(seed=5, reps=6)
    c, f = make_env(t, 0.1, 0.5, 1.015), make_env(t, 0.02, 0.5, 1.015)
    r = A.estimate_offset(t["lines"], c, fine=f)
    assert r.accepted and abs(r.drift - 1.015) < 0.004
    new, rep = A.run_alignment(t, c, f, None, "zh", ["offset", "snap"])
    assert rep["applied"]
    err = np.abs(starts(new) - (starts(t) * 1.015 + 0.5))
    assert err.max() < 0.3


def test_bake_offset():
    d = {"lines": [align.make_line(1, 0.5, 2.0, "你好"), align.make_line(2, 3.0, 4.0, "世界")], "offset_ms": 800}
    A.bake_offset(d)
    assert d["offset_ms"] == 0 and d["lines"][0]["start"] == 0.0 and d["lines"][1]["start"] == pytest.approx(2.2)
    d2 = {"lines": [align.make_line(1, 1.0, 2.0, "a")], "offset_ms": -800}
    A.bake_offset(d2)
    assert d2["lines"][0]["start"] == pytest.approx(1.8)


def asr_words(truth, rng, drop=0.07, sub=0.1, skip_line=None, junk_at=None):
    words = []
    for li, ln in enumerate(truth["lines"]):
        if li == skip_line:
            continue
        for w in ln["words"]:
            if rng.random() < drop:
                continue
            t = w["t"]
            if rng.random() < sub:
                t = {"眼": "演", "帶": "代", "四": "是", "我": "窩", "的": "得"}.get(t, t)
            words.append({"start": w["s"] + rng.normal(0, 0.02), "end": w["e"], "word": t})
        if li == junk_at:
            words += [{"start": ln["end"] + 0.1 * k, "end": ln["end"] + 0.1 * k + 0.08, "word": "訂閱"[k % 2]} for k in range(10)]
    return sorted(words, key=lambda x: x["start"])


def test_anchor_word_level(truth):
    rng = np.random.default_rng(4)
    lrc = lrc_like(truth, -2.3)
    words = asr_words(truth, rng, skip_line=5, junk_at=10)
    new, rep = A.run_alignment(lrc, make_env(truth, 0.1), make_env(truth, 0.02), ([], words), "zh")
    assert rep["applied"] and "asr" in rep["stages"] and rep["asr_word_level"]
    assert align.validate_lyrics(new) == []
    errs = []
    for li, (a, b) in enumerate(zip(new["lines"], truth["lines"])):
        if li == 5:
            assert abs(a["start"] - b["start"]) < 0.6           # interpolated from neighbours
            assert a["conf"] < 0.4
            continue
        errs += [abs(x["s"] - y["s"]) for x, y in zip(a["words"], b["words"])]
    assert np.percentile(errs, 90) < 0.08 and max(errs) < 0.5
    assert all(align.words_match_text(l) for l in new["lines"])


def test_anchor_segment_level(truth):
    lrc = lrc_like(truth, -2.3)
    segs = [{"start": l["start"] + 0.05, "end": l["end"], "text": l["text"]} for l in truth["lines"]]
    new, rep = A.run_alignment(lrc, make_env(truth, 0.1), make_env(truth, 0.02), (segs, []), "zh")
    assert rep["applied"] and rep["asr_word_level"] is False and "asr" in rep["stages"]
    assert np.abs(starts(new) - starts(truth)).max() < 0.3
    assert max(l["conf"] for l in new["lines"]) <= 0.71


def test_anchor_prior_keeps_chorus_in_place():
    # lines 0..7 (verse+chorus) missing from ASR; chorus text repeats later — must not jump 40 s ahead
    t = truth_doc()
    rng = np.random.default_rng(9)
    words = [w for w in asr_words(t, rng, drop=0, sub=0) if w["start"] > t["lines"][8]["start"] - 0.1]
    new, rep = A.run_alignment(lrc_like(t, 0.0), make_env(t, 0.1), make_env(t, 0.02), ([], words), "zh")
    err = np.abs(starts(new)[:8] - starts(t)[:8])
    assert err.max() < 1.0


def test_anchor_ratio_too_low_skips(truth):
    words = [{"start": i * 0.5, "end": i * 0.5 + 0.4, "word": "啦"} for i in range(200)]
    new, rep = A.run_alignment(lrc_like(truth, 0), make_env(truth, 0.1), make_env(truth, 0.02), ([], words), "zh")
    assert "asr" not in rep["stages"] and rep["asr_matched"] < 0.35


def test_onsets_and_snap(truth):
    fine = make_env(truth, 0.02)
    on = A.detect_onsets(fine)
    st = starts(truth)
    near = [np.min(np.abs(on - s)) for s in st]
    assert np.percentile(near, 90) < 0.06                         # phrase onsets found
    d = copy.deepcopy(truth)
    rng = np.random.default_rng(3)
    for ln in d["lines"]:
        delta = rng.choice([-0.25, 0.25])
        ln["start"] += delta
        ln["end"] += delta
        align.rebuild_words(ln)
    new, rep = A.run_alignment(d, None, fine, None, "zh", ["snap"])
    assert rep["applied"]
    assert np.abs(starts(new) - st).max() < 0.05
    far = copy.deepcopy(truth)
    for ln in far["lines"]:
        ln["start"] += 0.8
        ln["end"] += 0.8
        align.rebuild_words(ln)
    s1, _ = A.snap_and_trim(far, fine, on)
    assert s1 <= 2                                                # 0.8 s away: outside the window


def test_trim_end_into_silence(truth):
    fine = make_env(truth, 0.02)
    d = copy.deepcopy(truth)
    d["lines"][0]["end"] += 1.5
    align.rebuild_words(d["lines"][0])
    _, trimmed = A.snap_and_trim(d, fine, np.zeros(0))
    ln = d["lines"][0]
    assert trimmed >= 1 and ln["end"] < truth["lines"][0]["end"] + 0.4
    assert ln["end"] >= ln["words"][-1]["s"] + 0.05


def test_quality_score_monotone(truth):
    env = make_env(truth, 0.02)
    good = A.quality_score(truth, env)["score"]
    bad = A.quality_score(lrc_like(truth, -3.0), env)["score"]
    assert good > bad + 0.2


def test_run_alignment_refuses_regression(truth, monkeypatch):
    env = make_env(truth, 0.1)
    orig = A.estimate_offset

    def wrong(*a, **k):
        r = orig(*a, **k)
        r.offset_s = r.intercept = 6.0
        r.accepted, r.conf = True, 1.0
        return r

    monkeypatch.setattr(A, "estimate_offset", wrong)
    doc = copy.deepcopy(truth)
    new, rep = A.run_alignment(doc, env, None, None, "zh", ["offset"])
    assert not rep["applied"] and rep["reason"] in ("score_regressed", "nothing_to_do") and new is doc
    new, rep = A.run_alignment(doc, env, None, None, "zh", ["offset"], force=True)
    assert rep["applied"] and new["lines"][0]["start"] == pytest.approx(truth["lines"][0]["start"] + 6.0, abs=0.01)


def test_baked_user_offset_is_respected(truth):
    lrc = lrc_like(truth, -2.3)
    lrc["offset_ms"] = -2300          # user already nudged it right by hand
    new, rep = A.run_alignment(lrc, make_env(truth, 0.1), make_env(truth, 0.02), None, "zh", ["offset", "snap"])
    assert new["offset_ms"] == 0 if rep["applied"] else True
    if rep["applied"]:
        assert np.abs(starts(new) - starts(truth)).max() < 0.1


def test_summary_zh():
    s = A.summary_zh({"applied": True, "stages": ["offset", "asr", "snap"], "offset_s": 2.31, "drift": 1.0,
                      "asr_matched": 0.87, "snapped_starts": 3, "low_conf_lines": 2, "score_before": 0.4,
                      "score_after": 0.9})
    assert "位移 +2.3 秒" in s and "87%" in s and "40→90" in s
    assert "未套用" in A.summary_zh({"applied": False, "reason": "score_regressed", "stages": ["offset"]})


def test_real_song_mv_intro_20s():
    """Daughtry - It's Not Over: YouTube MV has ~18.7 s more intro than the LRCLIB timing (user report)."""
    from data_daughtry import lrclib_doc, vocal_env
    d, e, f = lrclib_doc(), vocal_env(), vocal_env(0.02)
    r = A.estimate_offset(d["lines"], e, fine=f)
    assert r.accepted and 18.2 <= r.offset_s <= 19.2
    new, rep = A.run_alignment(d, e, f, None, "en", ["offset", "snap"])
    assert rep["applied"] and "offset" in rep["stages"]
    assert rep["score_after"] > rep["score_before"]
    # the gaps between sections must now line up: 4th line before the long break → vocal gap at 76 s
    assert abs(new["lines"][13]["start"] - (52.22 + 18.7)) < 0.8


def test_no_snap_when_offset_uncertain(truth, monkeypatch):
    """Quick align must not squash lines when it can't find the offset (what happened on the real song)."""
    env = make_env(truth, 0.1)
    lrc = lrc_like(truth, -5.0)
    monkeypatch.setattr(A, "estimate_offset", lambda *a, **k: A.OffsetResult(0.0, 0.1, 0.1, 0.0))
    new, rep = A.run_alignment(lrc, env, make_env(truth, 0.02), None, "zh", ["offset", "snap"])
    assert rep.get("snap_skipped") == "offset_uncertain" and not rep["applied"] and new is lrc

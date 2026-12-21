import random
import time

from app.pipeline.lyricmatch import Tok, fuzzy_key, norm_tokens, nw_align


def keys(text, lang):
    return [t.key for t in norm_tokens(text, lang)]


def test_norm_zh_keys_and_fuzzy():
    assert keys("你是我的眼", "zh") == ["ni", "shi", "wo", "de", "yan"]
    assert keys("你是我的眼", "zh") == keys("妳是我的演", "zh")[:4] + ["yan"]
    assert fuzzy_key("shi", "zh") == "si" and fuzzy_key("ning", "zh") == "lin"
    # Traditional and Simplified map to the same keys
    assert keys("變換", "zh") == keys("变换", "zh")


def test_norm_units_map_to_display_words():
    toks = norm_tokens("我愛你 baby！", "zh")
    assert [(t.key, t.unit) for t in toks] == [("wo", 0), ("ai", 1), ("ni", 2), ("baby", 3)]


def test_norm_ja_kana_reading():
    a = keys("夜に駆ける", "ja")
    b = keys("よるにかける", "ja")
    assert a == b == ["よ", "る", "に", "か", "け", "る"]
    assert keys("ちょっと", "ja") == ["ちょっ", "と"]       # small kana attach to previous


def test_norm_ko_and_latin():
    assert keys("사랑해", "ko") == ["사", "랑", "해"]
    assert keys("Don't stop, believin'", "latin") == ["dont", "stop", "believin"]


def T(k):
    return Tok(k, k[:4], 0)


def test_nw_exact():
    a = [T(x) for x in "abcdef"]
    assert nw_align(a, a) == [(i, i) for i in range(6)]


def test_nw_edits():
    rnd = random.Random(3)
    lyr = [f"w{rnd.randrange(60)}" for _ in range(300)]
    asr, truth = [], {}
    for i, w in enumerate(lyr):
        r = rnd.random()
        if r < 0.05:
            continue                        # deletion
        if r < 0.10:
            asr.append(f"x{rnd.randrange(999)}")  # insertion before
        truth[i] = len(asr)
        asr.append(w)
    pairs = nw_align([T(x) for x in lyr], [T(x) for x in asr])
    assert len(pairs) >= 0.85 * len(lyr)
    correct = sum(1 for i, j in pairs if truth.get(i) == j)
    assert correct >= 0.95 * len(pairs)
    assert all(a[0] < b[0] and a[1] < b[1] for a, b in zip(pairs, pairs[1:]))


def test_nw_repeated_chorus_monotonic():
    lyr = list("ABCBD")
    pairs = nw_align([T(x) for x in lyr], [T(x) for x in "ABCBD"])
    assert pairs == [(i, i) for i in range(5)]
    # chorus 1 missing in ASR: the remaining B must go to the second B of the lyrics or be dropped, never cross
    pairs = nw_align([T(x) for x in lyr], [T(x) for x in "ACBD"])
    assert all(a[0] < b[0] and a[1] < b[1] for a, b in zip(pairs, pairs[1:]))


def test_nw_hallucinated_block():
    lyr = [f"w{i}" for i in range(100)]
    asr = lyr[:50] + [f"junk{i}" for i in range(40)] + lyr[50:]
    pairs = nw_align([T(x) for x in lyr], [T(x) for x in asr])
    assert not any(50 <= j < 90 for _, j in pairs)
    assert len(pairs) >= 95


def test_nw_fuzzy_scores():
    a = [Tok("tonight", "toni", 0)]
    b = [Tok("tonite", "toni", 0)]
    assert nw_align(a, b) == [(0, 0)]
    assert nw_align(a, [Tok("hello", "hell", 0)]) == []


def test_nw_perf():
    rnd = random.Random(1)
    a = [T(f"k{rnd.randrange(400)}") for _ in range(2500)]
    b = a[:1200] + [T(f"z{i}") for i in range(300)] + a[1200:]
    t = time.time()
    pairs = nw_align(a, b)
    assert time.time() - t < 6.0
    assert len(pairs) > 2300

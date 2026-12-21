import pytest

from app.pipeline import align


def test_tokenize():
    assert align.tokenize("你好！world don't") == ["你", "好！", "world", "don't"]
    assert align.tokenize("Привет мир") == ["Привет", "мир"]


def test_distribution_spans_line():
    ws = align.distribute_words(10.0, 14.0, align.tokenize("你是我的眼"))
    assert ws[0]["s"] == 10.0 and ws[-1]["e"] == 14.0
    assert all(abs((w["e"] - w["s"]) - 0.8) < 1e-6 for w in ws)
    for a, b in zip(ws, ws[1:]):
        assert a["e"] == pytest.approx(b["s"], abs=1e-3)


def test_distribution_min_length_and_weights():
    ws = align.distribute_words(0, 1.0, ["a", "extraordinarily", "b"])
    assert all(w["e"] - w["s"] >= align.MIN_WORD - 1e-6 for w in ws)
    assert ws[1]["e"] - ws[1]["s"] > ws[0]["e"] - ws[0]["s"]
    tiny = align.distribute_words(0, 0.1, ["a", "b", "c", "d"])
    assert tiny[-1]["e"] == 0.1


def test_parse_lrc_basic_and_meta():
    lrc = "[ti:Song]\n[ar:Artist]\n[offset:500]\n[00:01.00]第一句\n[00:03.50][00:20.00]重複句\n[00:05.00]\n[00:08.00]第三句\n"
    lines, gaps = align.parse_lrc(lrc, duration=30)
    texts = [l["text"] for l in lines]
    assert texts == ["第一句", "重複句", "第三句", "重複句"]
    assert lines[0]["start"] == pytest.approx(0.5)  # offset 500ms → earlier
    assert lines[1]["end"] == pytest.approx(4.5)     # ends where the empty line begins
    assert gaps and gaps[0][0] == pytest.approx(4.5)
    assert lines[-1]["end"] <= lines[-1]["start"] + align.MAX_LINE


def test_parse_enhanced_lrc_word_tags():
    lines, _ = align.parse_lrc("[00:10.00]<00:10.00>Hello <00:11.00>world <00:12.50>\n[00:14.00]next", 20)
    w = lines[0]["words"]
    assert [x["t"] for x in w] == ["Hello", "world"]
    assert w[0]["s"] == pytest.approx(10.0) and w[1]["s"] == pytest.approx(11.0)


def test_segments_cleanup():
    segs = [
        {"start": 0, "end": 2, "text": "第一句"},
        {"start": 2.1, "end": 2.4, "text": "短"},
        {"start": 3, "end": 5, "text": "重複"}, {"start": 5, "end": 7, "text": "重複"}, {"start": 7, "end": 9, "text": "重複"},
        {"start": 10, "end": 12, "text": "謝謝觀看"},
        {"start": 13, "end": 23, "text": "這是一個非常非常長的句子，" * 3 + "最後"},
    ]
    lines = align.segments_to_lines(segs)
    texts = [l["text"] for l in lines]
    assert texts[0] == "第一句短"
    assert texts.count("重複") == 2
    assert not any("謝謝" in t for t in texts)
    assert all(len(t) <= 40 for t in texts)
    for l in lines:
        assert l["words"][0]["s"] == pytest.approx(l["start"]) and l["words"][-1]["e"] == pytest.approx(l["end"])


def test_words_from_asr_maps_multi_char_words():
    asr = [{"start": 1.0, "end": 1.4, "word": "你"}, {"start": 1.4, "end": 2.2, "word": "是我"}, {"start": 2.2, "end": 3.0, "word": "的眼"}]
    lines = align.segments_to_lines([{"start": 1.0, "end": 3.0, "text": "你是我的眼"}], asr)
    w = lines[0]["words"]
    assert [x["t"] for x in w] == list("你是我的眼")
    assert w[1]["s"] == pytest.approx(1.4) and w[2]["s"] == pytest.approx(1.8)


def test_validate():
    good = {"lines": [align.make_line(1, 0, 2, "a b"), align.make_line(2, 2, 4, "c")], "offset_ms": 0}
    assert align.validate_lyrics(good) == []
    bad = {"lines": [align.make_line(1, 3, 2, "x")], "offset_ms": 9999}
    errs = align.validate_lyrics(bad)
    assert any("start" in e for e in errs) and any("offset" in e for e in errs)
    unsorted = {"lines": [align.make_line(1, 5, 6, "a"), align.make_line(2, 1, 2, "b")]}
    assert align.validate_lyrics(unsorted)


def test_lrc_roundtrip():
    lines, _ = align.parse_lrc("[01:02.50]一\n[01:05.00]二\n")
    out = align.lines_to_lrc(lines)
    assert "[01:02.50]一" in out

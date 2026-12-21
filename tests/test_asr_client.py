from pathlib import Path

from app.pipeline.asr import ASRClient, norm_lang, parse_response
from mock_asr import make_transport


def client(mode="words", **kw):
    t, calls = make_transport(mode, **kw)
    return ASRClient("http://asr.test/v1", transport=t), calls


def test_pick_models_auto():
    c, _ = client()
    assert c.pick_models() == ("breeze-asr-25", "large-v3")


def test_pick_models_single():
    c, _ = client(models=("whisper-large-v3",))
    assert c.pick_models() == ("whisper-large-v3", "whisper-large-v3")


def test_pick_models_configured():
    t, _ = make_transport()
    c = ASRClient("http://asr.test/v1", model_zh="custom-zh", transport=t)
    assert c.pick_models()[0] == "custom-zh"


def test_transcribe_with_words(tmp_path):
    f = tmp_path / "a.mp3"; f.write_bytes(b"ID3fake")
    c, calls = client("words")
    res = c.transcribe(f, "breeze-asr-25", language="zh", prompt="x")
    segs, words = parse_response(res)
    assert len(segs) == 3 and len(words) == 4
    assert b"timestamp_granularities" in calls[-1].content


def test_transcribe_retries_without_words(tmp_path):
    f = tmp_path / "a.mp3"; f.write_bytes(b"ID3fake")
    c, calls = client("reject_words")
    res = c.transcribe(f, "large-v3")
    assert res["segments"] and len(calls) == 2
    assert b"timestamp_granularities" not in calls[-1].content


def test_detect_language_fallback_to_text(tmp_path):
    f = tmp_path / "a.mp3"; f.write_bytes(b"ID3fake")
    c, _ = client("nolang")
    lang, text = c.detect_language(f, "large-v3")
    assert lang == "zh" and text


def test_text_content_type(tmp_path):
    f = tmp_path / "a.mp3"; f.write_bytes(b"ID3fake")
    c, _ = client("text")
    assert c.transcribe(f, "m")["language"] == "zh"


def test_norm_lang():
    assert norm_lang("Chinese") == "zh" and norm_lang("ja") == "ja" and norm_lang("zh-TW") == "zh" and norm_lang(None) is None


def test_unreachable():
    c = ASRClient("http://127.0.0.1:9/v1")
    ok, models = c.reachable()
    assert not ok and models == []

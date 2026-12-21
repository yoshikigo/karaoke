from app.pipeline.align import make_line
from app.pipeline.romanize import detect_language_from_text, detect_script, romanize_line, zh_normalize


def rom(text, lang=None):
    ln = make_line(1, 0, 3, text)
    romanize_line(ln, lang)
    return ln


def test_zh_traditional_pinyin():
    ln = rom("你是我的眼", "zh")
    assert ln["roman"] == "nǐ shì wǒ de yǎn"
    assert [w["r"] for w in ln["words"]] == ["nǐ", "shì", "wǒ", "de", "yǎn"]


def test_zh_polyphone_context():
    # 長大 → zhǎng dà (context), not cháng
    assert rom("長大", "zh")["roman"] == "zhǎng dà"


def test_zh_with_latin_passthrough():
    ln = rom("我愛你 baby", "zh")
    assert ln["roman"] == "wǒ ài nǐ baby"
    assert ln["words"][-1]["r"] == ""


def test_japanese_hepburn():
    r = rom("夜に駆ける", "ja")["roman"].replace(" ", "")
    assert r.startswith("yoruni") and "kake" in r


def test_japanese_kanji_only_line_uses_song_language():
    assert detect_script("世界", "ja") == "ja"
    assert detect_script("世界", "zh") == "zh"


def test_korean():
    assert rom("사랑해", "ko")["roman"] == "saranghae"


def test_cyrillic_unidecode():
    assert rom("Привет мир")["roman"] == "Privet mir"


def test_english_has_no_roman():
    ln = rom("Never gonna give you up", "en")
    assert ln["roman"] == "" and all(w["r"] == "" for w in ln["words"])


def test_opencc_s2twp():
    assert zh_normalize("软件很好用") == "軟體很好用"
    assert zh_normalize("你是我的眼") == "你是我的眼"
    assert zh_normalize("hello") == "hello"
    assert zh_normalize("软件", "none") == "软件"


def test_detect_language():
    assert detect_language_from_text("夜に駆ける 沈むように") == "ja"
    assert detect_language_from_text("사랑해요 너를") == "ko"
    assert detect_language_from_text("你是我的眼") == "zh"
    assert detect_language_from_text("hello world") == "en"
    assert detect_language_from_text("") == "en"

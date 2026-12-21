"""Text side of lyric alignment: phonetic tokenisation and global sequence alignment (no I/O, numpy only).

Lyric text (accurate, from LRCLIB / user) is matched against ASR text (timed, error-prone) so ASR timings
can be transferred onto the lyric words. Matching is done on *pronunciation keys* so homophone errors
(very common when Whisper hears singing) still match:
  zh  → one token per Han char, key = toneless pinyin (with fuzzy collapse zh/z, n/l, ing/in …)
  ja  → one token per kana of the reading (pykakasi), so kanji choice doesn't matter
  ko  → one token per Hangul syllable
  latin & others → one token per word, lowercased
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from .align import tokenize
from .romanize import HAN, HANGUL, KANA

_WORDCHARS = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True)
class Tok:
    key: str      # exact pronunciation key
    fz: str       # fuzzy key
    unit: int     # index of the display word (align.tokenize(text)) this token belongs to


# ------------------------------------------------------------------ key helpers
@lru_cache(maxsize=1)
def _t2s():
    import opencc
    return opencc.OpenCC("t2s")


@lru_cache(maxsize=1)
def _kks():
    import pykakasi
    return pykakasi.kakasi()


_ZH_FUZZY = [(r"^zh", "z"), (r"^ch", "c"), (r"^sh", "s"), (r"^n(?=[aeiouv])", "l"), (r"^r", "l"), (r"^f", "h"),
             (r"ing$", "in"), (r"eng$", "en"), (r"ang$", "an"), ("ü", "u"), ("v", "u")]


def fuzzy_key(key: str, lang: str) -> str:
    if lang == "zh":
        k = key
        for pat, rep in _ZH_FUZZY:
            k = re.sub(pat, rep, k)
        return k
    if lang == "ja":
        # drop dakuten/handakuten and map small kana to large
        k = unicodedata.normalize("NFD", key)
        k = k.replace("゙", "").replace("゚", "")
        return unicodedata.normalize("NFC", k).translate(_SMALL)
    if lang == "latin":
        return key[:4]
    return key


_SMALL = str.maketrans("ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ", "あいうえおつやゆよわアイウエオツヤユヨワ")


def _zh_keys(chars: str) -> list[str]:
    from pypinyin import Style, lazy_pinyin
    try:
        s = _t2s().convert(chars)
        if len(s) != len(chars):
            s = chars
    except Exception:  # noqa: BLE001
        s = chars
    keys = lazy_pinyin(s, style=Style.NORMAL, errors=lambda x: list(x))
    return keys if len(keys) == len(chars) else [c for c in chars]


def _hira(s: str) -> str:
    # katakana → hiragana
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def _latin_key(word: str) -> str | None:
    w = "".join(_WORDCHARS.findall(word.lower()))
    return w or None


def norm_tokens(text: str, lang: str) -> list[Tok]:
    """Tokens with pronunciation keys, each tied to a display-word index of align.tokenize(text)."""
    units = tokenize(text)
    out: list[Tok] = []
    if lang == "ja" and (KANA.search(text) or HAN.search(text)):
        # character offset in the concatenated units → unit index
        owner = [ui for ui, u in enumerate(units) for _ in u]
        flat = "".join(units)
        pos = 0
        for item in _kks().convert(flat):
            orig = item.get("orig", "")
            if not orig:
                continue
            a = flat.find(orig, pos)
            if a < 0:
                continue
            b = a + len(orig)
            pos = b
            span_units = sorted(set(owner[a:b]))
            if KANA.search(orig) or HAN.search(orig):
                kana = [c for c in _hira(item.get("hira") or orig) if not c.isspace()]
                # attach small kana / long vowel mark to the previous kana
                merged: list[str] = []
                for c in kana:
                    if merged and (c in "ぁぃぅぇぉっゃゅょゎー" or unicodedata.category(c) == "Mn"):
                        merged[-1] += c
                    else:
                        merged.append(c)
                n, m = len(merged), len(span_units)
                for k, kc in enumerate(merged):
                    ui = span_units[min(m - 1, k * m // max(1, n))]
                    out.append(Tok(kc, fuzzy_key(kc, "ja"), ui))
            else:
                for ui in span_units:
                    key = _latin_key(units[ui])
                    if key and not any(t.unit == ui for t in out):
                        out.append(Tok(key, fuzzy_key(key, "latin"), ui))
        return out
    han_units = [(ui, u) for ui, u in enumerate(units) if HAN.match(u[0])]
    zh_keys = dict(zip([ui for ui, _ in han_units], _zh_keys("".join(u[0] for _, u in han_units)))) if han_units else {}
    for ui, u in enumerate(units):
        if ui in zh_keys:
            k = zh_keys[ui]
            out.append(Tok(k, fuzzy_key(k, "zh"), ui))
        elif HANGUL.search(u):
            for c in u:
                if HANGUL.match(c):
                    out.append(Tok(c, c, ui))
        elif KANA.match(u[0]):
            k = _hira(u[0])
            out.append(Tok(k, fuzzy_key(k, "ja"), ui))
        else:
            key = _latin_key(u)
            if key:
                out.append(Tok(key, fuzzy_key(key, "latin"), ui))
    return out


# ------------------------------------------------------------------ alignment
EXACT, FUZZY, MISMATCH = 2.0, 1.2, -1.0


def sim_matrix(a: list[Tok], b: list[Tok]) -> np.ndarray:
    vocab: dict[str, int] = {}
    def ids(xs):
        return np.array([vocab.setdefault(x, len(vocab)) for x in xs], dtype=np.int64)
    ka, kb = ids([t.key for t in a]), ids([t.key for t in b])
    fa, fb = ids(["\x00" + t.fz for t in a]), ids(["\x00" + t.fz for t in b])
    S = np.where(ka[:, None] == kb[None, :], EXACT,
                 np.where(fa[:, None] == fb[None, :], FUZZY, MISMATCH)).astype(np.float32)
    return S


def nw_align(a: list[Tok], b: list[Tok], gap_a: float = 0.8, gap_b: float = 0.5) -> list[tuple[int, int]]:
    """Global Needleman–Wunsch with linear gaps. Returns matched pairs (i, j) with positive similarity,
    strictly increasing in both i and j. gap_a: lyric token left unmatched, gap_b: extra ASR token."""
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return []
    S = sim_matrix(a, b)
    H = np.empty((n + 1, m + 1), dtype=np.float32)
    H[0, :] = -gap_b * np.arange(m + 1, dtype=np.float32)
    H[:, 0] = -gap_a * np.arange(n + 1, dtype=np.float32)
    idx = gap_b * np.arange(m + 1, dtype=np.float32)
    for i in range(1, n + 1):
        prev = H[i - 1]
        d = np.maximum(prev[:-1] + S[i - 1], prev[1:] - gap_a)        # diag or up
        row = np.concatenate(([H[i, 0]], d))
        # left moves: H[i,j] = max_k<=j row[k] - gap_b*(j-k)
        H[i] = np.maximum.accumulate(row + idx) - idx
    # traceback
    pairs = []
    i, j = n, m
    tol = 1e-3
    while i > 0 and j > 0:
        h = H[i, j]
        if abs(h - (H[i - 1, j - 1] + S[i - 1, j - 1])) < tol:
            if S[i - 1, j - 1] > 0:
                pairs.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif abs(h - (H[i - 1, j] - gap_a)) < tol:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return pairs

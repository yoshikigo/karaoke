"""Lyric timing helpers: tokenisation, word-timing distribution, LRC parsing, ASR segment cleanup."""
from __future__ import annotations

import re

MIN_WORD = 0.08  # seconds
MAX_LINE = 12.0

_CJK = r"぀-ヿ㐀-䶿一-鿿豈-﫿ㇰ-ㇿｦ-ﾟ"
CJK_CHAR = re.compile(f"[{_CJK}]")
# one CJK char, or a run of latin/digits/hangul/apostrophes, or a single other non-space char
PUNCT = set("，。、！？；：,.!?;:…~～—「」『』（）()[]【】\"“”‘·")
_P = re.escape("".join(sorted(PUNCT)))
# one CJK char | a run of any other letters/digits (latin, hangul, cyrillic, thai…) | one punctuation char
TOKEN_RE = re.compile(f"[{_CJK}]|[^\\s{_CJK}{_P}]+|[{_P}]")


def tokenize(text: str) -> list[str]:
    """Split a lyric line into display tokens: per CJK character, per word otherwise.
    Punctuation is attached to the previous token so the wipe doesn't stall on it."""
    out: list[str] = []
    for m in TOKEN_RE.finditer(text):
        t = m.group(0)
        if out and len(t) == 1 and t in PUNCT:
            out[-1] += t
        else:
            out.append(t)
    return out


def _weight(tok: str) -> float:
    core = "".join(c for c in tok if c not in PUNCT) or tok
    if CJK_CHAR.search(core):
        return 1.0
    return max(1.0, len(core) / 3.0)  # ~3 latin letters ≈ one syllable/char


def distribute_words(start: float, end: float, tokens: list[str]) -> list[dict]:
    """Assign [s,e) to each token proportionally to its weight inside [start,end)."""
    if not tokens:
        return []
    span = max(end - start, 0.0)
    n = len(tokens)
    weights = [_weight(t) for t in tokens]
    total = sum(weights)
    durs = [span * w / total for w in weights]
    # enforce min duration, then renormalise to the span
    if span >= MIN_WORD * n:
        short = [d < MIN_WORD for d in durs]
        if any(short):
            fixed = MIN_WORD * sum(short)
            rest = sum(d for d, s in zip(durs, short) if not s)
            scale = (span - fixed) / rest if rest > 0 else 0
            durs = [MIN_WORD if s else d * scale for d, s in zip(durs, short)]
    else:
        durs = [span / n] * n
    words, t = [], start
    for tok, d in zip(tokens, durs):
        words.append({"s": round(t, 3), "e": round(t + d, 3), "t": tok, "r": ""})
        t += d
    words[-1]["e"] = round(end, 3)
    return words


def make_line(lid: int, start: float, end: float, text: str, words: list[dict] | None = None) -> dict:
    text = text.strip()
    if words is None:
        words = distribute_words(start, end, tokenize(text))
    return {"id": lid, "start": round(start, 3), "end": round(end, 3), "text": text, "roman": "", "words": words}


# ---------------------------------------------------------------- LRC
_TS = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")
_WORD_TS = re.compile(r"<(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)>")
_META = re.compile(r"^\[(ar|ti|al|by|offset|length|re|ve|au):(.*)\]\s*$", re.I)


def _ts(m: str, s: str) -> float:
    return int(m) * 60 + float(s.replace(":", "."))


def parse_lrc(text: str, duration: float | None = None) -> tuple[list[dict], list[tuple[float, float]]]:
    """Parse (enhanced) LRC → (lines, gaps). Empty LRC lines become gap markers."""
    offset = 0.0
    entries: list[tuple[float, str]] = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        meta = _META.match(raw)
        if meta:
            if meta.group(1).lower() == "offset":
                try:
                    offset = float(meta.group(2).strip()) / 1000.0
                except ValueError:
                    pass
            continue
        stamps = list(_TS.finditer(raw))
        if not stamps:
            continue
        body = raw[stamps[-1].end():] if stamps else raw
        # body may still contain leading timestamps when the line starts with several
        body = _TS.sub("", body).strip()
        for m in stamps:
            entries.append((_ts(m.group(1), m.group(2)) - offset, body))
    entries.sort(key=lambda e: e[0])
    lines: list[dict] = []
    gaps: list[tuple[float, float]] = []
    for i, (t, body) in enumerate(entries):
        nxt = entries[i + 1][0] if i + 1 < len(entries) else (duration or t + 5.0)
        end = min(nxt, t + MAX_LINE)
        if end <= t:
            end = t + 0.5
        plain = _WORD_TS.sub("", body).strip()
        if not plain:
            gaps.append((t, nxt))
            continue
        words = None
        wts = list(_WORD_TS.finditer(body))
        if wts:
            words = []
            # segments between word tags
            pieces = _WORD_TS.split(body)
            # pieces: [pre, m, s, text, m, s, text, ...]
            cur = t
            pre = pieces[0].strip()
            seq: list[tuple[float, str]] = []
            if pre:
                seq.append((t, pre))
            for k in range(1, len(pieces), 3):
                cur = _ts(pieces[k], pieces[k + 1])
                seg = pieces[k + 2]
                if seg.strip():
                    seq.append((cur - offset, seg.strip()))
            for j, (ws, wt) in enumerate(seq):
                we = seq[j + 1][0] if j + 1 < len(seq) else end
                words.extend(distribute_words(ws, max(we, ws + 0.05), tokenize(wt)))
        lines.append(make_line(len(lines) + 1, t, end, plain, words))
    return lines, gaps


def lines_to_lrc(lines: list[dict]) -> str:
    out = []
    for ln in lines:
        m, s = divmod(ln["start"], 60)
        out.append(f"[{int(m):02d}:{s:05.2f}]{ln['text']}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- ASR cleanup
HALLUCINATIONS = [
    r"謝謝(大家)?(收看|觀看|聆聽)", r"请不吝点赞", r"請不吝點贊", r"訂閱", r"订阅", r"字幕(由|提供|製作|制作)",
    r"(?i)thank(s| you) for watching", r"(?i)please subscribe", r"(?i)subtitles? by", r"ご視聴ありがとう",
    r"구독", r"Amara\.org",
]
_HALL = [re.compile(p) for p in HALLUCINATIONS]


def is_hallucination(text: str) -> bool:
    return any(p.search(text) for p in _HALL)


def _max_len(text: str) -> int:
    return 40 if CJK_CHAR.search(text) else 60


def _split_text(text: str) -> tuple[str, str] | None:
    mid = len(text) // 2
    cands = [i for i, c in enumerate(text) if c in "，,。.!！?？;；、 "]
    if not cands:
        return text[:mid], text[mid:]
    i = min(cands, key=lambda k: abs(k - mid))
    a, b = text[: i + 1].strip(), text[i + 1:].strip()
    if not a or not b:
        return text[:mid], text[mid:]
    return a, b


def segments_to_lines(segments: list[dict], words: list[dict] | None = None) -> list[dict]:
    """ASR segments [{start,end,text}] (+ optional flat word list [{start,end,word}]) → lyric lines."""
    segs = []
    for s in segments:
        txt = (s.get("text") or "").strip()
        if not txt or is_hallucination(txt):
            continue
        segs.append({"start": float(s["start"]), "end": float(s["end"]), "text": txt})
    # drop 3+ identical consecutive lines (typical loop hallucination); keep the first two
    cleaned: list[dict] = []
    for s in segs:
        if len(cleaned) >= 2 and cleaned[-1]["text"] == s["text"] == cleaned[-2]["text"]:
            continue
        cleaned.append(s)
    # merge very short segments into the previous one
    merged: list[dict] = []
    for s in cleaned:
        if merged and (s["end"] - s["start"] < 0.6) and s["start"] - merged[-1]["end"] < 1.0:
            sep = "" if CJK_CHAR.search(s["text"]) else " "
            merged[-1]["text"] += sep + s["text"]
            merged[-1]["end"] = s["end"]
        else:
            merged.append(dict(s))
    # split overly long lines proportionally in time
    final: list[dict] = []
    stack = list(reversed(merged))
    while stack:
        s = stack.pop()
        if len(s["text"]) > _max_len(s["text"]) and s["end"] - s["start"] > 1.0:
            a, b = _split_text(s["text"])
            cut = s["start"] + (s["end"] - s["start"]) * len(a) / max(1, len(a) + len(b))
            stack.append({"start": cut, "end": s["end"], "text": b})
            stack.append({"start": s["start"], "end": cut, "text": a})
        else:
            final.append(s)
    lines = []
    for s in final:
        lw = None
        if words:
            inside = [w for w in words if w["start"] >= s["start"] - 0.05 and w["end"] <= s["end"] + 0.05]
            if inside:
                lw = words_from_asr(inside, s["text"], s["start"], s["end"])
        lines.append(make_line(len(lines) + 1, s["start"], min(s["end"], s["start"] + MAX_LINE * 2), s["text"], lw))
    return lines


def words_from_asr(asr_words: list[dict], text: str, start: float, end: float) -> list[dict] | None:
    """Map ASR word timings onto our display tokens. ASR 'words' for CJK are often multi-char; spread evenly."""
    toks = tokenize(text)
    if not toks:
        return None
    # expand each ASR word to per-char timings, then walk tokens consuming chars
    chars: list[tuple[str, float, float]] = []
    for w in asr_words:
        wt = (w.get("word") or "").strip()
        if not wt:
            continue
        ws, we = float(w["start"]), float(w["end"])
        n = len(wt)
        for i, c in enumerate(wt):
            chars.append((c, ws + (we - ws) * i / n, ws + (we - ws) * (i + 1) / n))
    if not chars:
        return None
    out = []
    ci = 0
    for tok in toks:
        core = [c for c in tok if not c.isspace()]
        s_t = e_t = None
        for c in core:
            # find next matching char (tolerate mismatches by advancing at most 3)
            j = ci
            while j < len(chars) and j - ci < 3 and chars[j][0].lower() != c.lower():
                j += 1
            if j < len(chars) and chars[j][0].lower() == c.lower():
                ci = j
            if ci < len(chars):
                s_t = chars[ci][1] if s_t is None else s_t
                e_t = chars[ci][2]
                ci += 1
        if s_t is None:
            return None  # can't map; caller falls back to distribution
        out.append({"s": round(s_t, 3), "e": round(max(e_t, s_t + 0.03), 3), "t": tok, "r": ""})
    # monotonic + clamp
    prev = start
    for w in out:
        w["s"] = round(max(w["s"], prev, start), 3)
        w["e"] = round(min(max(w["e"], w["s"] + 0.03), end), 3)
        prev = w["s"]
    return out


def validate_lyrics(doc: dict) -> list[str]:
    errs: list[str] = []
    lines = doc.get("lines")
    if not isinstance(lines, list):
        return ["lines must be a list"]
    prev = -1.0
    for i, ln in enumerate(lines):
        try:
            s, e = float(ln["start"]), float(ln["end"])
        except (KeyError, TypeError, ValueError):
            errs.append(f"line {i + 1}: start/end missing")
            continue
        if not isinstance(ln.get("text"), str):
            errs.append(f"line {i + 1}: text missing")
        if s >= e:
            errs.append(f"line {i + 1}: start must be < end")
        if s < prev:
            errs.append(f"line {i + 1}: lines must be sorted by start")
        prev = s
        wp = s - 0.001
        for w in ln.get("words") or []:
            try:
                ws, we = float(w["s"]), float(w["e"])
            except (KeyError, TypeError, ValueError):
                errs.append(f"line {i + 1}: bad word")
                break
            if ws < s - 0.01 or we > e + 0.01 or ws < wp - 0.001 or we < ws:
                errs.append(f"line {i + 1}: word timings out of range")
                break
            wp = ws
    off = doc.get("offset_ms", 0)
    if not isinstance(off, (int, float)) or not -5000 <= off <= 5000:
        errs.append("offset_ms must be within ±5000")
    return errs


def words_match_text(line: dict) -> bool:
    return "".join(w["t"] for w in line.get("words") or []).replace(" ", "") == line["text"].replace(" ", "")


def rebuild_words(line: dict) -> dict:
    line["words"] = distribute_words(float(line["start"]), float(line["end"]), tokenize(line["text"]))
    return line

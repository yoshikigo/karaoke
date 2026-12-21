"""LRCLIB (lrclib.net) synced-lyrics lookup."""
from __future__ import annotations

import re

import httpx

from ..config import VERSION

NOISE = [
    r"official\s*(music\s*)?(video|mv|audio|lyric(s)?\s*video)", r"\bmv\b", r"\bm/v\b", r"lyric(s)?\s*video",
    r"\blyrics?\b", r"\bhd\b", r"\b4k\b", r"\bhq\b", r"官方\s*(完整版)?\s*(mv|MV|音樂錄影帶|版)?", r"完整版", r"歌詞版",
    r"動態歌詞", r"高音質", r"中字", r"字幕", r"[\(\[【（]\s*live\b", r"\bvisualizer\b", r"\baudio\b",
]
_NOISE = [re.compile(p, re.I) for p in NOISE]
_BRACKETS = re.compile(r"[\(\[【（][^\)\]】）]*[\)\]】）]")


def clean_title(title: str) -> str:
    t = title or ""
    # keep content of 「」『』 (often the song name) but strip other bracketed noise
    t = _BRACKETS.sub(lambda m: " " if any(p.search(m.group(0)) for p in _NOISE) else m.group(0), t)
    for p in _NOISE:
        t = p.sub(" ", t)
    t = re.sub(r"\s*[|｜]\s*.*$", "", t)  # "Song | Channel name" tails
    return re.sub(r"\s{2,}", " ", t).strip(" -–—_·")


def guess_track_artist(info: dict) -> tuple[str | None, str | None]:
    track, artist = info.get("track"), info.get("artist")
    if track:
        return track, (artist.split(",")[0].strip() if artist else None)
    title = clean_title(info.get("title") or "")
    m = re.match(r"^(.+?)\s*[「『【\[](.+?)[」』】\]]", title)
    if m:
        return m.group(2).strip(), m.group(1).strip()
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", title)
    if m:
        return clean_title(m.group(2)), m.group(1).strip()
    uploader = (info.get("uploader") or info.get("channel") or "")
    uploader = re.sub(r"\s*-\s*Topic$|VEVO$|Official$|官方頻道$", "", uploader, flags=re.I).strip() or None
    return title or None, uploader


_CJKRUN = re.compile(r"[぀-ヿ㐀-鿿가-힯][぀-ヿ㐀-鿿가-힯\s·・]*")


def _cjk_part(s: str | None) -> str | None:
    if not s:
        return None
    m = _CJKRUN.search(s)
    return m.group(0).strip() if m else None


def pick_candidate(cands: list[dict], duration: float | None, tol: float) -> dict | None:
    synced = [c for c in cands if c.get("syncedLyrics") and not c.get("instrumental")]
    if duration:
        synced = [c for c in synced if c.get("duration") and abs(float(c["duration"]) - duration) <= tol]
        synced.sort(key=lambda c: abs(float(c["duration"]) - duration))
    return synced[0] if synced else None


def search(base: str, track: str | None, artist: str | None, raw_title: str | None,
           duration: float | None, tol: float, client: httpx.Client | None = None) -> dict | None:
    own = client is None
    client = client or httpx.Client(timeout=20, headers={
        "User-Agent": f"karaoke-homelab/{VERSION} (+https://karaoke.yoshikigo.top)"})
    try:
        queries = []
        if track:
            p = {"track_name": track}
            if artist:
                p["artist_name"] = artist
            queries.append(p)
        if track and artist:
            queries.append({"q": f"{artist} {track}"})
        # bilingual titles like "晴天 Sunny Day" / artists like "周杰倫 Jay Chou": try the CJK part alone
        ct, ca = _cjk_part(track), _cjk_part(artist)
        if ct and ct != track:
            p = {"track_name": ct}
            if ca or artist:
                p["artist_name"] = ca or artist
            queries.append(p)
        if raw_title:
            queries.append({"q": clean_title(raw_title)})
        seen = set()
        for params in queries:
            key = tuple(sorted(params.items()))
            if key in seen or not any(params.values()):
                continue
            seen.add(key)
            try:
                r = client.get(f"{base}/api/search", params=params)
            except httpx.HTTPError:
                continue
            if r.status_code != 200:
                continue
            c = pick_candidate(r.json() or [], duration, tol)
            if c:
                return c
        return None
    finally:
        if own:
            client.close()

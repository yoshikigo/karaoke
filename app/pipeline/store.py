"""Per-song file layout and lyrics document I/O."""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from .align import rebuild_words, validate_lyrics, words_match_text
from .envelope import union_sections
from .render import VID_RE
from .romanize import romanize_doc, zh_normalize


class SongPaths:
    def __init__(self, data_dir: Path, vid: str):
        if not VID_RE.match(vid or ""):
            raise ValueError("invalid video id")
        self.vid = vid
        self.root = Path(data_dir) / "songs" / vid
        self.info = self.root / "info.json"
        self.thumb = self.root / "thumb.jpg"
        self.source = self.root / "source.m4a"
        self.stems = self.root / "stems"
        self.asr_dir = self.root / "asr"
        self.asr_mp3 = self.asr_dir / "vocals_16k.mp3"
        self.asr_json = self.asr_dir / "response.json"
        self.lyrics = self.root / "lyrics.json"
        self.lyrics_asr = self.root / "lyrics.asr.json"
        self.lyrics_lrclib = self.root / "lyrics.lrclib.json"
        self.lyrics_backup = self.root / "lyrics.prev.json"
        self.envelope = self.root / "envelope.json"
        self.envelope_fine = self.root / "envelope_fine.json"
        self.align_report = self.root / "align.json"
        self.chords = self.root / "chords.json"
        self.chords_auto = self.root / "chords.auto.json"
        self.asr_meta = self.asr_dir / "response.meta.json"

    def stem(self, name: str, semitone: int = 0) -> Path:
        return self.stems / f"{name}_{semitone}.m4a"

    def has_stems(self) -> bool:
        return self.stem("vocals").is_file() and self.stem("no_vocals").is_file()

    def mkdirs(self) -> None:
        self.stems.mkdir(parents=True, exist_ok=True)
        self.asr_dir.mkdir(parents=True, exist_ok=True)

    def remove(self) -> None:
        if self.root.exists():
            shutil.rmtree(self.root)


def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def write_json(p: Path, obj) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)


def new_doc(vid: str, language: str | None, source: str, lines: list[dict]) -> dict:
    return {"version": 1, "video_id": vid, "language": language or "und", "source": source,
            "romanize": True, "offset_ms": 0, "lines": lines, "vocal_sections": [], "updated_at": time.time()}


def finalize_doc(doc: dict, zh_convert: str = "s2twp", envelope: dict | None = None) -> dict:
    """Normalise zh text, renumber, ensure words match text, romanise, compute vocal_sections."""
    lines = sorted(doc.get("lines", []), key=lambda l: float(l["start"]))
    for i, ln in enumerate(lines, 1):
        ln["id"] = i
        if doc.get("language") in ("zh", "yue", "und") or doc.get("language") is None:
            new = zh_normalize(ln["text"], zh_convert)
            if new != ln["text"]:
                # same length conversion keeps word timings when char counts match
                old_words = ln.get("words") or []
                ln["text"] = new
                if old_words and len(new.replace(" ", "")) == sum(len(w["t"]) for w in old_words):
                    pos = 0
                    flat = new.replace(" ", "")
                    for w in old_words:
                        w["t"] = flat[pos:pos + len(w["t"])]
                        pos += len(w["t"])
        if not ln.get("words") or not words_match_text(ln):
            rebuild_words(ln)
    doc["lines"] = lines
    romanize_doc(doc)
    line_spans = [[ln["start"], ln["end"]] for ln in lines]
    env_secs = (envelope or {}).get("vocal_sections") or []
    doc["vocal_sections"] = union_sections(env_secs, line_spans)
    doc["updated_at"] = time.time()
    return doc


__all__ = ["SongPaths", "read_json", "write_json", "new_doc", "finalize_doc", "validate_lyrics"]

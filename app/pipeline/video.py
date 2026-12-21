"""Karaoke MP4: backing track + blurred thumbnail + burned-in lyrics with a per-word wipe (libass)."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Callable

from . import render
from .store import SongPaths, read_json

VIDEO_VERSION = 1            # bump when the look changes, so cached files are rebuilt
W, H, FPS = 1920, 1080, 30
MAX_W = 1740                 # usable text width
LEAD = 4.0                   # a line is shown at most this long before it is sung
FONTS = {"ja": "Noto Sans CJK JP", "ko": "Noto Sans CJK KR"}
SUNG, UNSUNG, NEXT, ROMAN = "&H008B4FFF", "&H00F8EEF1", "&H40F8EEF1", "&H00E6C8CF"   # &HAABBGGRR


def signature(doc: dict | None, song: dict) -> str:
    d = doc or {}
    key = [VIDEO_VERSION, d.get("lines"), d.get("offset_ms"), d.get("romanize"), d.get("language"),
           song.get("title"), song.get("artist")]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:10]


def video_path(data_dir: Path, vid: str, semitone: int, song: dict) -> Path:
    """Path of the MP4 for the *current* lyrics; editing the lyrics changes the name."""
    render.stem_path(data_dir, vid, "no_vocals", semitone)   # validates vid / semitone
    sp = SongPaths(data_dir, vid)
    return sp.root / "video" / f"{semitone}_{signature(read_json(sp.lyrics), song)}.mp4"


# ---------------------------------------------------------------- ASS
def _clean(t: str) -> str:
    return " ".join((t or "").replace("\\", "＼").replace("{", "（").replace("}", "）").split())


def _ts(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _em(t: str) -> float:
    """Rough text width in em (wide CJK glyphs 1, everything else 0.58)."""
    return sum(1.0 if ord(c) >= 0x1100 else 0.3 if c == " " else 0.58 for c in t)


def _tokens(line: dict) -> list[tuple[float, float, str, str]]:
    """(start, end, text with its leading space, roman) per word."""
    text, pos, out = line["text"], 0, []
    for w in line.get("words") or [{"s": line["start"], "e": line["end"], "t": line["text"], "r": line.get("roman")}]:
        i = text.find(w["t"], pos)
        gap = " " if i > 0 and out and text[pos:i].isspace() else ""
        if i >= 0:
            pos = i + len(w["t"])
        out.append((w["s"], w["e"], gap + _clean(w["t"]), _clean(w.get("r") or "")))
    return out


def _layout(parts: list[str], size: int, min_size: int) -> tuple[int, int | None]:
    """Font size, and the index of the part that starts a second row (None = one row)."""
    total = sum(map(_em, parts))
    if total * size <= MAX_W or len(parts) < 2:
        return min(size, int(MAX_W / max(total, 1))), None
    if total * min_size <= MAX_W:
        return int(MAX_W / total), None
    run, best = 0.0, (total, 1)
    for i, p in enumerate(parts[:-1], 1):
        run += _em(p)
        best = min(best, (max(run, total - run), i))
    return min(min_size, int(MAX_W / best[0])), best[1]


def _wipe(words: list[tuple[float, float, str]], shown: float, size: int, brk: int | None) -> str:
    """Karaoke tags; times are taken from absolute centiseconds so rounding never accumulates."""
    out, cur, base = [f"{{\\fs{size}}}"], 0, round(shown * 100)
    for i, (s, e, t) in enumerate(words):
        a, b = max(cur, round(s * 100) - base), max(cur, round(e * 100) - base)
        if i == brk:
            out.append("\\N")
            t = t.lstrip()
        if a > cur:
            out.append(f"{{\\k{a - cur}}}")
        b = max(a, b)
        out.append(f"{{\\kf{b - a}}}{t}")
        cur = b
    return "".join(out)


def build_ass(doc: dict | None, song: dict, duration: float) -> str:
    doc = doc or {}
    off = float(doc.get("offset_ms") or 0) / 1000       # display time = audio time + offset
    font = FONTS.get(doc.get("language"), "Noto Sans CJK TC")
    ev: list[str] = []

    def add(a: float, b: float, style: str, text: str) -> None:
        a, b = max(0.0, a), min(duration, b)
        if b - a >= 0.02 and text:
            ev.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},{style},,0,0,0,,{text}")

    lines = []
    for ln in doc.get("lines") or []:
        toks = [(s - off, e - off, t, r) for s, e, t, r in _tokens(ln)]
        if toks and ln["end"] - off > 0 and ln["start"] - off < duration:
            lines.append((ln["start"] - off, ln["end"] - off, toks))

    spans, prev_end = [], 0.0
    for i, (s, e, _) in enumerate(lines):
        end = e + 0.25
        if i + 1 < len(lines):
            end = min(end, max(lines[i + 1][0], s))
        spans.append((max(prev_end, s - LEAD, 0.0), end))
        prev_end = max(prev_end, end)

    title_end = min(spans[0][0] if spans else duration, 8.0) if spans else duration
    if title_end > 1.5:
        title = _clean(song.get("title") or "")
        add(0, title_end, "Title", f"{{\\fad(300,300)\\fs{_layout([title], 84, 40)[0]}}}{title}")
        add(0, title_end, "Artist", f"{{\\fad(300,300)}}{_clean(song.get('artist') or '')}")

    for i, ((s, _e, toks), (a, b)) in enumerate(zip(lines, spans)):
        size, brk = _layout([t for *_x, t, _r in toks], 112, 76)
        add(a, b, "Main", _wipe([(x, y, t) for x, y, t, _r in toks], a, size, brk))
        if doc.get("romanize", True) and any(r for *_x, r in toks):
            rom = [(x, y, (" " if k and r else "") + r) for k, (x, y, _t, r) in enumerate(toks)]
            rs, rb = _layout([t for *_x, t in rom], 46, 36)
            add(a, b, "Roman", _wipe(rom, a, rs, rb))
        if i + 1 < len(lines):
            parts = [t for *_x, t, _r in lines[i + 1][2]]
            add(a, b, "Next", f"{{\\fs{_layout([''.join(parts)], 64, 36)[0]}}}{''.join(parts)}")
        gap_from = spans[i - 1][1] if i else 0.0
        if s - gap_from > 4:                             # count-in after an instrumental break
            for n in (3, 2, 1):
                add(s - n, s - n + 1, "Dots", "●" * n)

    def style(name: str, size: int, c1: str, c2: str, bold: int, outline: int, align: int, mv: int) -> str:
        return (f"Style: {name},{font},{size},{c1},{c2},&H00140C0D,&H80000000,{bold},0,0,0,100,100,0,0,1,"
                f"{outline},2,{align},60,60,{mv},1")

    return "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        style("Main", 112, SUNG, UNSUNG, -1, 5, 8, 470),      # grows down from the middle
        style("Roman", 46, SUNG, ROMAN, 0, 3, 2, H - 460),    # grows up from the same spot
        style("Next", 64, NEXT, NEXT, -1, 4, 2, 110),
        style("Dots", 60, "&H0066D1FF", "&H0066D1FF", -1, 3, 2, H - 320),
        style("Title", 84, UNSUNG, UNSUNG, -1, 5, 2, 560),
        style("Artist", 52, ROMAN, ROMAN, 0, 3, 8, 560),
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text", *ev, ""])


# ---------------------------------------------------------------- ffmpeg
def ffmpeg_cmd(thumb: Path | None, audio: Path, ass_name: str, dst: Path, duration: float) -> list[str]:
    if thumb:
        src = ["-i", str(thumb)]
        # blur once, then repeat that single frame
        bg = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:2,"
              f"eq=brightness=-0.1:saturation=1.1,colorlevels=romax=0.42:gomax=0.42:bomax=0.42,format=yuv420p,"
              f"loop=loop=-1:size=1:start=0,setpts=N/{FPS}/TB,fps={FPS}")
    else:
        src = ["-f", "lavfi", "-i", f"color=c=0x16141f:s={W}x{H}:r={FPS}"]
        bg = "format=yuv420p"
    return ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-progress", "pipe:1", *src, "-i", str(audio),
            "-filter_complex", f"[0:v]{bg},ass={ass_name},setsar=1[v]", "-map", "[v]", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "copy", "-t", f"{duration:.3f}", "-movflags", "+faststart", "-f", "mp4", str(dst)]


def make_video(data_dir: Path, vid: str, semitone: int, song: dict, tmp: Path,
               progress: Callable[[float], None] | None = None) -> Path:
    sp = SongPaths(data_dir, vid)
    audio = render.stem_path(data_dir, vid, "no_vocals", semitone)
    dst = video_path(data_dir, vid, semitone, song)
    if dst.is_file():
        return dst
    duration = render.probe_duration(audio)
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "lyrics.ass").write_text(build_ass(read_json(sp.lyrics), song, duration), encoding="utf-8")
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    cmd = ffmpeg_cmd(sp.thumb.resolve() if sp.thumb.is_file() else None, audio, "lyrics.ass", part.resolve(), duration)
    with open(tmp / "ffmpeg.log", "wb") as errf:
        p = subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=errf, text=True)   # cwd: no path escaping
        for row in p.stdout:
            k, _, v = row.strip().partition("=")
            if progress and k == "out_time_us" and v.isdigit():
                progress(min(1.0, int(v) / 1e6 / duration))
        code = p.wait()
    if code != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError("MP4 製作失敗：" + (tmp / "ffmpeg.log").read_text(errors="ignore")[-400:])
    for old in dst.parent.glob(f"{semitone}_*"):          # older lyrics of the same key
        if old != part:
            old.unlink(missing_ok=True)
    part.replace(dst)
    return dst

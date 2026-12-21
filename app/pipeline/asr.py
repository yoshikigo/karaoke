"""Client for the local OpenAI-compatible asr-server (Breeze-ASR-25 / Whisper large-v3)."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import httpx

from .romanize import detect_language_from_text

ZH_RE = re.compile(r"breeze", re.I)
OTHER_RE = re.compile(r"large-?v3|whisper|large", re.I)
LANG_ALIASES = {"chinese": "zh", "mandarin": "zh", "cantonese": "yue", "japanese": "ja", "korean": "ko",
                "english": "en", "taiwanese": "zh", "zh-tw": "zh", "zh-cn": "zh"}


def norm_lang(code: str | None) -> str | None:
    if not code:
        return None
    c = code.strip().lower()
    c = LANG_ALIASES.get(c, c)
    return c.split("-")[0][:3] or None


class ASRClient:
    def __init__(self, base_url: str, model_zh: str = "", model_other: str = "", timeout: int = 900,
                 transport: httpx.BaseTransport | None = None):
        self.base = base_url.rstrip("/")
        self.model_zh_cfg = model_zh
        self.model_other_cfg = model_other
        self.timeout = timeout
        self.transport = transport
        self._models: list[str] | None = None

    def _client(self, timeout: float | None = None) -> httpx.Client:
        return httpx.Client(timeout=timeout or self.timeout, transport=self.transport)

    # ---------------------------------------------------------- discovery
    def models(self, refresh: bool = False) -> list[str]:
        if self._models is None or refresh:
            with self._client(10) as c:
                r = c.get(f"{self.base}/models")
                r.raise_for_status()
                data = r.json()
            items = data.get("data", data if isinstance(data, list) else [])
            self._models = [m["id"] if isinstance(m, dict) else str(m) for m in items]
        return self._models

    def reachable(self) -> tuple[bool, list[str]]:
        try:
            return True, self.models(refresh=True)
        except Exception:
            return False, []

    def pick_models(self) -> tuple[str, str]:
        try:
            ms = self.models()
        except Exception:
            ms = []
        zh = self.model_zh_cfg or next((m for m in ms if ZH_RE.search(m)), None)
        other = self.model_other_cfg or next((m for m in ms if OTHER_RE.search(m) and not ZH_RE.search(m)), None)
        fallback = ms[0] if ms else "whisper-1"
        zh = zh or other or fallback
        other = other or zh or fallback
        return zh, other

    # ---------------------------------------------------------- calls
    def transcribe(self, audio: Path, model: str, language: str | None = None, prompt: str | None = None,
                   words: bool = True) -> dict:
        data: dict = {"model": model, "response_format": "verbose_json"}
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt[:200]
        if words:
            data["timestamp_granularities[]"] = ["word", "segment"]
        with self._client() as c, open(audio, "rb") as f:
            r = c.post(f"{self.base}/audio/transcriptions",
                       files={"file": (audio.name, f, "audio/mpeg")}, data=data)
            if r.status_code in (400, 422) and words:
                # server may reject timestamp_granularities — retry without
                f.seek(0)
                data.pop("timestamp_granularities[]", None)
                r = c.post(f"{self.base}/audio/transcriptions",
                           files={"file": (audio.name, f, "audio/mpeg")}, data=data)
            r.raise_for_status()
            ct = r.headers.get("content-type", "")
            if "json" in ct:
                return r.json()
            try:
                return json.loads(r.text)
            except ValueError:
                return {"text": r.text}

    def detect_language(self, clip: Path, model_other: str) -> tuple[str | None, str]:
        res = self.transcribe(clip, model_other, words=False)
        text = res.get("text", "") or ""
        lang = norm_lang(res.get("language"))
        if not lang and text.strip():
            lang = detect_language_from_text(text)
        return lang, text


def parse_response(res: dict) -> tuple[list[dict], list[dict]]:
    """→ (segments [{start,end,text}], words [{start,end,word}]) from an OpenAI-style verbose_json."""
    segments = []
    for s in res.get("segments") or []:
        try:
            segments.append({"start": float(s["start"]), "end": float(s["end"]), "text": s.get("text", "")})
        except (KeyError, TypeError, ValueError):
            continue
    words = []
    raw_words = list(res.get("words") or [])
    if not raw_words:
        for s in res.get("segments") or []:
            raw_words.extend(s.get("words") or [])
    for w in raw_words:
        try:
            words.append({"start": float(w["start"]), "end": float(w["end"]),
                          "word": w.get("word") or w.get("text") or ""})
        except (KeyError, TypeError, ValueError):
            continue
    if not segments and res.get("text"):
        # no timing at all: caller must provide duration-based fallback
        segments = [{"start": 0.0, "end": float(res.get("duration") or 0.0), "text": res["text"]}]
    return segments, words


def cut_clip(src: Path, dst: Path, start: float, dur: float = 30.0) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(0.0, start):.2f}", "-t", f"{dur:.2f}",
                    "-i", str(src), "-ac", "1", "-ar", "16000", "-b:a", "64k", str(dst)], check=True)
    return dst


def split_chunks(src: Path, out_dir: Path, total: float, chunk: float = 600.0) -> list[tuple[Path, float]]:
    """Split long audio into chunks for the asr-server; returns [(path, offset)]."""
    if total <= chunk + 30:
        return [(src, 0.0)]
    out = []
    t, i = 0.0, 0
    while t < total:
        p = out_dir / f"chunk_{i:02d}.mp3"
        cut_clip(src, p, t, chunk)
        out.append((p, t))
        t += chunk
        i += 1
    return out

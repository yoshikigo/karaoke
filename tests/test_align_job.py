import subprocess

import pytest

from app.config import reset_settings
from app.db import DB
from app.pipeline import align
from app.pipeline.asr import ASRClient
from app.pipeline.store import SongPaths, new_doc, read_json, write_json
from app.worker import Worker
from conftest import make_tone
from mock_asr import make_transport

VID = "abcdefghijk"


def vocals_mp3(path, spans, dur=12.0):
    """Mono 16 kHz mp3: 300 Hz tone inside spans, silence elsewhere."""
    path.parent.mkdir(parents=True, exist_ok=True)
    expr = "+".join(f"between(t\\,{a}\\,{b})" for a, b in spans)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc=0.5*sin(2*PI*300*t)*({expr}):s=16000:d={dur}", "-c:a", "libmp3lame", str(path)],
                   check=True)


def seed_song(s, db, shift=3.0):
    db.upsert_song(VID, status="ready", title="測試", duration=12.0, language="zh")
    sp = SongPaths(s.data_dir, VID)
    sp.mkdirs()
    vocals_mp3(sp.asr_mp3, [(1.0, 3.0), (3.5, 7.0)])
    from app.pipeline.envelope import compute_envelope
    write_json(sp.envelope, compute_envelope(sp.asr_mp3))
    make_tone(sp.stem("vocals"), 12)
    make_tone(sp.stem("no_vocals"), 12)
    make_tone(sp.source, 12)
    lines = [align.make_line(1, 1.0 + shift, 3.0 + shift, "你是我的眼"),
             align.make_line(2, 3.5 + shift, 7.0 + shift, "帶我領略四季的變換")]
    write_json(sp.lyrics, new_doc(VID, "zh", "lrclib", lines))
    return sp


@pytest.fixture()
def worker(data_dir):
    s = reset_settings()
    db = DB(s.db_path)
    calls = []
    t, _ = make_transport("words", calls=calls)
    w = Worker(s, db, ASRClient("http://asr.test/v1", transport=t))
    w.calls = calls
    return w


def test_align_job_end_to_end(worker):
    sp = seed_song(worker.s, worker.db)
    jid = worker.db.create_job(VID, "align", {"stages": ["offset", "asr", "snap"]})
    worker.run_job(worker.db.get_job(jid))
    j = worker.db.get_job(jid)
    assert j["state"] == "done", j
    doc = read_json(sp.lyrics)
    assert doc["align"]["applied"] and doc["offset_ms"] == 0
    assert abs(doc["lines"][0]["start"] - 1.0) < 0.3 and abs(doc["lines"][1]["start"] - 3.5) < 0.4
    assert read_json(sp.lyrics_backup)["lines"][0]["start"] == pytest.approx(4.0)
    assert sp.asr_meta.is_file() and sp.envelope_fine.is_file() and sp.align_report.is_file()
    assert "位移" in j["message"] or "對上" in j["message"]
    n_trans = sum(1 for c in worker.calls if c.url.path.endswith("/audio/transcriptions"))
    # second run reuses cached ASR
    jid2 = worker.db.create_job(VID, "align", {"stages": ["asr", "snap"], "force": True})
    worker.run_job(worker.db.get_job(jid2))
    assert worker.db.get_job(jid2)["state"] == "done"
    assert sum(1 for c in worker.calls if c.url.path.endswith("/audio/transcriptions")) == n_trans


def test_align_segment_only(data_dir):
    s = reset_settings()
    db = DB(s.db_path)
    t, _ = make_transport("reject_words")
    w = Worker(s, db, ASRClient("http://asr.test/v1", transport=t))
    sp = seed_song(s, db)
    jid = db.create_job(VID, "align", {"stages": ["asr"]})
    w.run_job(db.get_job(jid))
    rep = read_json(sp.align_report)
    assert db.get_job(jid)["state"] == "done" and rep["asr_word_level"] is False


def test_align_without_lyrics_fails(worker):
    worker.db.upsert_song(VID, status="ready")
    jid = worker.db.create_job(VID, "align", {})
    worker.run_job(worker.db.get_job(jid))
    assert worker.db.get_job(jid)["state"] == "failed"


def test_process_import_aligns_lrclib(worker, monkeypatch):
    sp = seed_song(worker.s, worker.db, shift=0)
    write_json(sp.info, {"title": "測試", "duration": 12.0})
    sp.lyrics.unlink()
    lines = [align.make_line(1, 4.0, 5.9, "你是我的眼"), align.make_line(2, 6.5, 10.0, "帶我領略四季的變換")]
    monkeypatch.setattr(worker, "try_lrclib", lambda *a, **k: new_doc(VID, "zh", "lrclib", lines))
    worker.s.lrclib_enabled = True
    worker.s.prerender_semitones = 0
    jid = worker.db.create_job(VID, "process")
    worker.run_job(worker.db.get_job(jid))
    assert worker.db.get_job(jid)["state"] == "done"
    rep = read_json(sp.align_report)
    assert rep is not None and rep["v"] >= 3
    # full import alignment: the mock ASR words were used to line 字幕 up with 導唱
    assert "asr" in rep["stages"] and rep["applied"]
    doc = read_json(sp.lyrics)
    assert abs(doc["lines"][0]["start"] - 1.0) < 0.3
    assert any(c.url.path.endswith("/audio/transcriptions") for c in worker.calls)


def test_process_import_align_quick_mode(worker, monkeypatch):
    sp = seed_song(worker.s, worker.db, shift=0)
    write_json(sp.info, {"title": "測試", "duration": 12.0})
    sp.lyrics.unlink()
    lines = [align.make_line(1, 4.0, 5.9, "你是我的眼"), align.make_line(2, 6.5, 10.0, "帶我領略四季的變換")]
    monkeypatch.setattr(worker, "try_lrclib", lambda *a, **k: new_doc(VID, "zh", "lrclib", lines))
    worker.s.lrclib_enabled = True
    worker.s.prerender_semitones = 0
    worker.s.align_on_import = "quick"
    jid = worker.db.create_job(VID, "process")
    worker.run_job(worker.db.get_job(jid))
    rep = read_json(sp.align_report)
    assert "asr" not in rep["stages"]
    assert not any(c.url.path.endswith("/audio/transcriptions") for c in worker.calls)


def test_process_survives_quick_align_crash(worker, monkeypatch):
    from app.pipeline import autoalign
    sp = seed_song(worker.s, worker.db, shift=0)
    write_json(sp.info, {"title": "測試", "duration": 12.0})
    sp.lyrics.unlink()
    monkeypatch.setattr(worker, "try_lrclib", lambda *a, **k: new_doc(VID, "zh", "lrclib", [align.make_line(1, 1, 3, "你好")]))
    monkeypatch.setattr(autoalign, "run_alignment", lambda *a, **k: 1 / 0)
    worker.s.lrclib_enabled = True
    worker.s.prerender_semitones = 0
    jid = worker.db.create_job(VID, "process")
    worker.run_job(worker.db.get_job(jid))
    assert worker.db.get_job(jid)["state"] == "done"


# ------------------------------------------------------------------ API
def test_align_endpoints(authed, app):
    s, db = app.state.settings, app.state.db
    db.upsert_song(VID, status="ready", title="x", duration=12)
    assert authed.post(f"/api/songs/{VID}/align", json={}).status_code == 404
    sp = SongPaths(s.data_dir, VID)
    write_json(sp.lyrics, new_doc(VID, "zh", "lrclib", [align.make_line(1, 1, 3, "你好")]))
    r = authed.post(f"/api/songs/{VID}/align", json={})
    assert r.status_code == 404 and r.json()["error"]["code"] == "no_vocals"
    vocals_mp3(sp.asr_mp3, [(1, 3)])
    assert authed.post(f"/api/songs/{VID}/align", json={"stages": ["magic"]}).status_code == 400
    r1 = authed.post(f"/api/songs/{VID}/align", json={})
    assert r1.status_code == 202
    r2 = authed.post(f"/api/songs/{VID}/align", json={"stages": ["asr", "snap", "offset"]})
    assert r2.json()["job_id"] == r1.json()["job_id"]
    assert authed.post(f"/api/songs/{VID}/align", json={"stages": ["snap"]}).status_code == 409
    assert authed.get(f"/api/songs/{VID}/align/report").status_code == 404
    write_json(sp.align_report, {"applied": True, "stages": ["snap"], "snapped_starts": 2})
    rep = authed.get(f"/api/songs/{VID}/align/report").json()
    assert rep["summary"].startswith("2 行")


def test_put_lyrics_keeps_conf(authed, app):
    s, db = app.state.settings, app.state.db
    db.upsert_song(VID, status="ready", title="x", duration=12)
    sp = SongPaths(s.data_dir, VID)
    sp.mkdirs()
    doc = new_doc(VID, "zh", "lrclib", [align.make_line(1, 1, 3, "你好"), align.make_line(2, 3, 5, "世界")])
    doc["lines"][0]["conf"] = 0.3
    doc["lines"][1]["conf"] = "high"
    write_json(sp.lyrics, doc)
    out = authed.put(f"/api/songs/{VID}/lyrics", json=doc).json()
    assert out["lines"][0]["conf"] == 0.3 and "conf" not in out["lines"][1]


def test_align_continues_when_asr_down(data_dir):
    s = reset_settings()
    db = DB(s.db_path)
    w = Worker(s, db, ASRClient("http://127.0.0.1:9/v1", timeout=2))
    sp = seed_song(s, db, shift=2.0)
    jid = db.create_job(VID, "align", {"stages": ["offset", "asr", "snap"]})
    w.run_job(db.get_job(jid))
    assert db.get_job(jid)["state"] == "done"
    rep = read_json(sp.align_report)
    assert rep["asr_skipped"] == "asr_unavailable" and "asr" not in rep["stages"]

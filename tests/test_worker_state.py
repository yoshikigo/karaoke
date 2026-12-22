import pytest

from app.config import reset_settings
from app.db import DB
from app.pipeline.asr import ASRClient
from app.pipeline.store import SongPaths, read_json, write_json
from app.worker import Worker
from conftest import make_tone
from mock_asr import make_transport

VID = "abcdefghijk"


class FakeWorker(Worker):
    """Real orchestration; download/separation replaced by synthetic audio."""
    fail_at = None
    calls: list

    def stage_download(self, jid, vid, sp, tmp):
        self.calls.append("download")
        if self.fail_at == "download":
            raise RuntimeError("boom")
        make_tone(sp.source, 12)
        info = {"title": "測試歌", "duration": 12.0, "uploader": "Tester"}
        write_json(sp.info, info)
        return info

    def stage_separate(self, jid, sp):
        self.calls.append("separate")
        make_tone(sp.stem("vocals"), 12)
        make_tone(sp.stem("no_vocals"), 12, 220)
        make_tone(sp.asr_mp3, 12, stereo=False)


@pytest.fixture()
def worker(data_dir):
    s = reset_settings()
    s.prerender_semitones = 1
    db = DB(s.db_path)
    t, _ = make_transport("words")
    w = FakeWorker(s, db, ASRClient("http://asr.test/v1", transport=t))
    w.calls = []
    return w


def run_all(w):
    while True:
        j = w.db.next_job()
        if not j:
            break
        w.run_job(j)


def test_process_end_to_end(worker):
    db = worker.db
    jid = db.create_job(VID, "process")
    db.upsert_song(VID, status="processing")
    worker.run_job(db.next_job())
    j = db.get_job(jid)
    assert j["state"] == "done" and j["progress"] == 100, j
    song = db.get_song(VID)
    assert song["status"] == "ready" and song["lyrics_source"] == "asr" and song["language"] == "zh"
    doc = read_json(SongPaths(worker.s.data_dir, VID).lyrics)
    texts = [l["text"] for l in doc["lines"]]
    assert texts == ["你是我的眼", "帶我領略四季的變換"]   # hallucination dropped
    assert doc["lines"][0]["roman"].startswith("nǐ shì")
    assert doc["vocal_sections"]
    # prerender jobs queued (±1) at low priority
    renders = [x for x in db.list_jobs(active=True) if x["kind"] == "render"]
    assert sorted(x["params"]["semitone"] for x in renders) == [-1, 1]
    chords_jobs = [x for x in db.list_jobs(active=True) if x["kind"] == "chords"]
    assert len(chords_jobs) == 1 and chords_jobs[0]["priority"] < min(x["priority"] for x in renders)
    assert all(x["priority"] == 9 for x in renders)
    run_all(worker)
    from app.pipeline.render import rendered_semitones
    assert rendered_semitones(worker.s.data_dir, VID) == [-1, 0, 1]


def test_skip_existing_outputs_on_retry(worker):
    db = worker.db
    db.create_job(VID, "process")
    worker.run_job(db.next_job())
    worker.calls.clear()
    db.create_job(VID, "process")
    worker.run_job(db.next_job())
    assert worker.calls == []   # download & separation skipped


def test_failure_marks_song(worker):
    worker.fail_at = "download"
    jid = worker.db.create_job(VID, "process")
    worker.run_job(worker.db.next_job())
    assert worker.db.get_job(jid)["state"] == "failed"
    assert "boom" in worker.db.get_job(jid)["error"]
    assert worker.db.get_song(VID)["status"] == "failed"


def test_requeue_and_priority(worker):
    db = worker.db
    a = db.create_job(VID, "render", {"semitone": 2}, priority=9)
    b = db.create_job(VID, "process", priority=5)
    c = db.create_job(VID, "render", {"semitone": -1}, priority=1)
    db.update_job(b, state="separating")
    assert db.requeue_running() == 1
    assert [db.next_job()["id"]] == [c]
    db.update_job(c, state="done")
    assert db.next_job()["id"] == b
    db.update_job(b, state="done")
    assert db.next_job()["id"] == a


def test_retranscribe_keeps_offset_and_backup(worker):
    db = worker.db
    db.create_job(VID, "process")
    worker.run_job(db.next_job())
    sp = SongPaths(worker.s.data_dir, VID)
    doc = read_json(sp.lyrics); doc["offset_ms"] = 300; write_json(sp.lyrics, doc)
    jid = db.create_job(VID, "retranscribe", {"language": "zh"})
    worker.run_job(db.get_job(jid))
    assert db.get_job(jid)["state"] == "done"
    assert read_json(sp.lyrics)["offset_ms"] == 300
    assert read_json(sp.lyrics_backup)["offset_ms"] == 300

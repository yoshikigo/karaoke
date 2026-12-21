import json
import re
import subprocess

import pytest

from app.pipeline import video
from app.pipeline.align import make_line
from app.pipeline.store import SongPaths, new_doc, read_json, write_json
from test_api import VID, seed

SONG = {"title": "測試", "artist": "歌手"}


def doc_of(*lines, **kw):
    return {**new_doc(VID, "zh", "lrc", [make_line(i, *l) for i, l in enumerate(lines, 1)]), **kw}


def events(ass, style):
    rows = [l.split(",", 9) for l in ass.splitlines() if l.startswith("Dialogue:")]
    sec = lambda t: sum(float(x) * m for x, m in zip(t.split(":"), (3600, 60, 1)))
    return [(sec(r[1]), sec(r[2]), r[9]) for r in rows if r[3] == style]


def test_wipe_times_match_words_and_offset():
    d = doc_of((10, 12, "你好嗎"), (12, 14, "再見"), offset_ms=500)      # display = audio + 0.5
    m = events(video.build_ass(d, SONG, 60), "Main")
    a, b, text = m[0]
    assert (a, b) == (5.5, 11.5) and m[1][0] == 11.5
    lead = int(re.search(r"\\k(\d+)", text).group(1))
    assert a + lead / 100 == pytest.approx(9.5)                          # first word starts when sung
    assert sum(map(int, re.findall(r"\\kf(\d+)", text))) == 200


def test_spaces_escape_and_long_lines():
    d = doc_of((1, 3, "Hello, {big} wo\\rld"), (3, 9, "很長的歌詞" * 8))
    m = events(video.build_ass(d, SONG, 60), "Main")
    plain = re.sub(r"\{\\[^}]*\}", "", m[0][2])
    assert plain == "Hello, （big） wo＼rld"
    assert m[1][2].count("\\N") == 1


def test_no_lyrics_still_builds():
    assert events(video.build_ass(None, SONG, 30), "Title")[0][:2] == (0, 30)


def test_video_job_end_to_end(authed, app):
    sp, w, db = seed(app), app.state.worker, app.state.db
    url = f"/api/songs/{VID}/download?format=mp4&semitone=-2"
    assert authed.get(url).status_code == 404
    r = authed.post(f"/api/songs/{VID}/video", json={"semitone": -2})
    assert r.status_code == 202
    assert authed.post(f"/api/songs/{VID}/video", json={"semitone": -2}).json()["job_id"] == r.json()["job_id"]
    w.run_job(db.next_job())                                             # also renders the missing key
    assert db.get_job(r.json()["job_id"])["state"] == "done", db.get_job(r.json()["job_id"])
    got = authed.get(url)
    assert got.status_code == 200 and got.headers["content-type"] == "video/mp4"
    assert ".mp4" in got.headers["content-disposition"]
    f = next((sp.root / "video").iterdir())
    st = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,duration",
                                    "-of", "json", str(f)], capture_output=True, check=True).stdout)["streams"]
    assert {s["codec_name"] for s in st} == {"h264", "aac"}
    assert all(abs(float(s["duration"]) - 3) < 0.15 for s in st)
    assert authed.post(f"/api/songs/{VID}/video", json={"semitone": -2}).json()["state"] == "done"
    # editing lyrics invalidates it, and rebuilding replaces the old file
    d = read_json(sp.lyrics); d["offset_ms"] = 300; write_json(sp.lyrics, d)
    assert authed.get(url).status_code == 404
    authed.post(f"/api/songs/{VID}/video", json={"semitone": -2}); w.run_job(db.next_job())
    assert len(list((sp.root / "video").iterdir())) == 1 and authed.get(url).status_code == 200


def test_video_bad_requests(authed, app):
    assert authed.post(f"/api/songs/{VID}/video", json={}).status_code == 404
    seed(app)
    assert authed.post(f"/api/songs/{VID}/video", json={"semitone": 9}).status_code == 422
    assert authed.get(f"/api/songs/{VID}/download?format=exe").status_code == 422

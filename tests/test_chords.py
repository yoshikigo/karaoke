import sys
from pathlib import Path

import numpy as np
import pytest

from app.pipeline import chords
from app.pipeline.store import SongPaths, read_json
from test_api import VID, seed

sys.path.insert(0, str(Path(__file__).parent))
SR = chords.SR


def band(prog, bpm=100, beats_per=4, seed=0):
    """Pad + arpeggio + bass + clicks, with ground truth [(t, r, q)]."""
    rng = np.random.default_rng(seed)
    Q = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10)}
    spb = 60 / bpm
    b, seg = int(spb * SR), int(spb * SR) * beats_per

    def tone(m, n, decay):
        t = np.arange(n) / SR
        f = 440 * 2 ** ((m - 57) / 12)
        return sum(0.6 ** k * np.sin(2 * np.pi * f * (k + 1) * t) for k in range(6)) * np.exp(-decay * t)

    out, truth = [], []
    for i, (r, q) in enumerate(prog):
        truth.append((i * seg / SR, r, q))
        y = np.zeros(seg)
        notes = [48 + r + x for x in Q[q]]
        for m in notes:
            y += 0.25 * tone(m, seg, 0.6)
        for k in range(beats_per):
            y[k * b:(k + 1) * b] += 0.5 * tone(36 + r, b, 3)
            y[k * b:k * b + 800] += 0.3 * rng.standard_normal(800) * np.exp(-np.arange(800) / 150)
        out.append(y)
    y = np.concatenate(out)
    return (y / np.abs(y).max() * 0.8).astype(np.float32), truth


def majmin_acc(changes, truth, dur):
    ok = n = 0
    for t in np.arange(0.5, dur - 0.5, 0.1):
        a = [c for c in changes if c["t"] <= t][-1]
        g = [x for x in truth if x[0] <= t][-1]
        mm = lambda q: q.startswith("m") and not q.startswith("maj")
        ok += a["r"] == g[1] and mm(a["q"]) == mm(g[2])
        n += 1
    return ok / n


@pytest.mark.parametrize("bpm,seed", [(96, 0), (128, 1)])
def test_recognises_progression_and_key(bpm, seed):
    prog = [(0, ""), (7, ""), (9, "m"), (5, ""), (2, "m"), (4, "m"), (5, ""), (7, "7")] * 3
    y, truth = band(prog, bpm, 4, seed)
    f = chords.features(y)
    ch = chords.decode(f)
    assert majmin_acc(ch, truth, f["duration"]) > 0.9
    assert chords.estimate_key(f) == {"root": 0, "mode": "maj"}
    assert sum(c["q"] in ("7", "m7", "maj7") for c in ch) <= 4       # no 7th flood on triads
    assert len(ch) < len(truth) * 1.5


def test_silence_is_no_chord():
    prog = [(9, "m"), (5, ""), (0, ""), (7, "")] * 3
    y, _ = band(prog, 100, 4, 3)
    y = np.concatenate([np.zeros(SR * 4, np.float32), y, np.zeros(SR * 4, np.float32)])
    ch = chords.decode(chords.features(y))
    assert ch[0]["r"] is None and ch[-1]["r"] is None
    assert chords.estimate_key(chords.features(y))["root"] in (9, 0)


def test_validate():
    key = {"root": 7, "mode": "maj"}
    ok = chords.validate({"changes": [{"t": 0, "r": None}, {"t": 1.23456, "r": 7, "q": "", "b": 11},
                                      {"t": 2, "r": 2, "q": "7sus4", "b": 2}], "key": key}, 10)
    assert ok["changes"] == [{"t": 0, "r": None, "q": ""}, {"t": 1.235, "r": 7, "q": "", "b": 11},
                             {"t": 2.0, "r": 2, "q": "7sus4"}]
    for bad in ([{"t": 2, "r": 0}, {"t": 1, "r": 0}], [{"t": 0, "r": 12}], [{"t": 0, "r": 0, "q": "x"}],
                [{"t": 99, "r": 0}], [{"t": 0, "r": None, "b": 3}]):
        with pytest.raises(ValueError):
            chords.validate({"changes": bad, "key": key}, 10)
    with pytest.raises(ValueError):
        chords.validate({"changes": [], "key": {"root": 1, "mode": "dorian"}})


def test_chords_api_and_job(authed, app, monkeypatch):
    sp = seed(app)
    w, db = app.state.worker, app.state.db
    calls = []

    def fake(path):
        calls.append(path)
        return {"v": 1, "algo": "t", "source": "auto", "duration": 3.0, "key": {"root": 0, "mode": "maj"},
                "changes": [{"t": 0, "r": 0, "q": ""}, {"t": 1.5, "r": 7, "q": ""}]}
    monkeypatch.setattr(chords, "recognize", fake)
    url = f"/api/songs/{VID}/chords"
    assert authed.get(url).json() == {"chords": None, "job": None, "has_auto": False}
    r = authed.post(url, json={})
    assert r.status_code == 202 and authed.post(url, json={}).json()["job_id"] == r.json()["job_id"]
    assert authed.get(url).json()["job"]["id"] == r.json()["job_id"]
    w.run_job(db.next_job())
    assert calls == [sp.stem("no_vocals")]
    got = authed.get(url).json()
    assert got["chords"]["changes"][1]["r"] == 7 and got["job"] is None
    assert authed.post(url, json={}).status_code == 200                       # already there
    # manual edit keeps an auto backup; detection does not overwrite edits unless forced
    edited = authed.put(url, json={"changes": [{"t": 0, "r": 9, "q": "m"}], "key": {"root": 9, "mode": "min"}})
    assert edited.status_code == 200 and edited.json()["source"] == "edited"
    assert authed.put(url, json={"changes": [{"t": 0, "r": 9, "q": "zz"}], "key": {"root": 9, "mode": "min"}}).status_code == 400
    assert authed.get(url).json()["has_auto"] is True
    db.create_job(VID, "chords", {}, priority=8); w.run_job(db.next_job())
    assert read_json(sp.chords)["source"] == "edited"
    r = authed.post(f"{url}/restore")
    assert r.status_code == 200 and r.json()["source"] == "auto" and not sp.chords_auto.exists()
    authed.post(url, json={"force": True}); w.run_job(db.next_job())
    assert len(calls) == 2
    assert authed.get("/chords").status_code == 200


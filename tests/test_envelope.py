import numpy as np

from app.pipeline.envelope import compute_envelope, sections_from_db, union_sections
from conftest import make_tone


def db_track(pattern):
    """pattern: list of (seconds, dB)"""
    out = []
    for sec, v in pattern:
        out += [v] * int(sec * 10)
    return np.array(out, dtype=np.float32)


def test_sections_basic_gap_close_and_island_drop():
    db = db_track([(5, -70), (10, -20), (0.5, -70), (10, -20), (5, -70), (0.3, -20), (5, -70)])
    secs = sections_from_db(db)
    assert len(secs) == 1                       # 0.5 s gap closed, 0.3 s island dropped
    s, e = secs[0]
    assert abs(s - 4.8) < 0.11 and abs(e - 25.7) < 0.11   # padded by 0.2 s


def test_sections_two_verses():
    db = db_track([(3, -70), (8, -18), (6, -70), (8, -18), (3, -70)])
    assert len(sections_from_db(db)) == 2


def test_silence_only():
    assert sections_from_db(db_track([(10, -80)])) == []


def test_union():
    assert union_sections([[0, 2], [5, 6]], [[1.5, 3], [6.1, 7]]) == [[0, 3], [5, 7]]


def test_compute_envelope_on_audio(tmp_path):
    p = tmp_path / "v.mp3"
    # 1s silence + 3s tone + 2s silence via ffmpeg concat of lavfi sources
    import subprocess
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1",
                    "-f", "lavfi", "-i", "sine=frequency=300:duration=3:sample_rate=16000",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=2",
                    "-filter_complex", "[0][1][2]concat=n=3:v=0:a=1", str(p)], check=True)
    env = compute_envelope(p)
    assert env["hop_ms"] == 100 and len(env["rms"]) >= 55
    (s, e), = env["vocal_sections"]
    assert 0.6 <= s <= 1.1 and 3.9 <= e <= 4.4

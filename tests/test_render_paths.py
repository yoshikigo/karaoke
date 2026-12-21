import shutil

import pytest

from app.pipeline import render
from conftest import make_tone

VID = "abcdefghijk"


def test_stem_path_ok(tmp_path):
    p = render.stem_path(tmp_path, VID, "vocals", -2)
    assert p.name == "vocals_-2.m4a" and str(p).startswith(str(tmp_path.resolve()))


@pytest.mark.parametrize("vid,stem,n", [
    ("../../etc/pa", "vocals", 0), (VID, "../x", 0), (VID, "vocals", 7), (VID, "vocals", "1"), ("short", "vocals", 0),
])
def test_stem_path_rejects(tmp_path, vid, stem, n):
    with pytest.raises(render.BadPath):
        render.stem_path(tmp_path, vid, stem, n)


def test_cmd():
    cmd = render.rubberband_cmd("a.m4a", "b.m4a", 12)
    af = cmd[cmd.index("-af") + 1]
    assert "pitch=2.000000" in af and "tempo=1" in af


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")
def test_render_real(tmp_path):
    for s in render.STEMS:
        make_tone(tmp_path / "songs" / VID / "stems" / f"{s}_0.m4a", 3)
    render.render(tmp_path, VID, -2)
    assert render.is_rendered(tmp_path, VID, -2)
    assert render.rendered_semitones(tmp_path, VID) == [-2, 0]
    d0 = render.probe_duration(render.stem_path(tmp_path, VID, "vocals", 0))
    d1 = render.probe_duration(render.stem_path(tmp_path, VID, "vocals", -2))
    assert abs(d0 - d1) < 0.1
    assert not list((tmp_path / "songs" / VID / "stems").glob("*.part"))

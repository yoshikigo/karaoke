import httpx
import pytest

from app.pipeline import lrclib


@pytest.mark.parametrize("info,track,artist", [
    ({"title": "周杰倫 Jay Chou【晴天 Sunny Day】Official MV"}, "晴天 Sunny Day", "周杰倫 Jay Chou"),
    ({"title": "YOASOBI「夜に駆ける」Official Music Video"}, "夜に駆ける", "YOASOBI"),
    ({"title": "Oasis - Live Forever (Official HD Remastered Video)"}, "Live Forever", "Oasis"),
    ({"title": "五月天 - 突然好想你 (Live)"}, "突然好想你", "五月天"),
    ({"title": "x", "track": "Song", "artist": "A, B"}, "Song", "A"),
    ({"title": "孤勇者", "uploader": "陳奕迅 - Topic"}, "孤勇者", "陳奕迅"),
])
def test_guess(info, track, artist):
    assert lrclib.guess_track_artist(info) == (track, artist)


def test_pick_candidate_by_duration():
    c = [{"id": 1, "duration": 200, "syncedLyrics": "[00:01.00]a"},
         {"id": 2, "duration": 241, "syncedLyrics": "[00:01.00]b"},
         {"id": 3, "duration": 240, "syncedLyrics": None},
         {"id": 4, "duration": 239.5, "syncedLyrics": "[00:01.00]c", "instrumental": True}]
    assert lrclib.pick_candidate(c, 240, 4)["id"] == 2
    assert lrclib.pick_candidate(c, 100, 4) is None


def test_search_uses_cjk_fallback():
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        if req.url.params.get("track_name") == "晴天":
            return httpx.Response(200, json=[{"id": 9, "duration": 269, "syncedLyrics": "[00:29.00]故事的小黃花"}])
        return httpx.Response(200, json=[])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    got = lrclib.search("https://lrclib.test", "晴天 Sunny Day", "周杰倫 Jay Chou", "x", 270, 4, client=client)
    assert got["id"] == 9
    assert any(p.get("track_name") == "晴天" and p.get("artist_name") == "周杰倫" for p in seen)

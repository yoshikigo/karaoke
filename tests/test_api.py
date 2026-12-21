from app.pipeline.align import make_line
from app.pipeline.store import SongPaths, new_doc, write_json
from conftest import make_tone

VID = "abcdefghijk"


def seed(app, status="ready"):
    s, db = app.state.settings, app.state.db
    db.upsert_song(VID, status=status, title="測試", duration=10.0)
    sp = SongPaths(s.data_dir, VID)
    sp.mkdirs()
    make_tone(sp.stem("vocals"), 3)
    make_tone(sp.stem("no_vocals"), 3)
    doc = new_doc(VID, "zh", "asr", [make_line(1, 0.5, 2.0, "你好"), make_line(2, 2.0, 3.0, "世界")])
    write_json(sp.lyrics, doc)
    return sp


def test_auth_required(client):
    assert client.get("/api/songs").status_code == 401
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login.html")
    assert client.get("/login.html").status_code == 200
    assert client.get("/api/health").json()["auth_configured"] is True


def test_login_rate_limit(client):
    codes = [client.post("/api/login", json={"password": "x"}).status_code for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_security_headers(authed):
    h = authed.get("/api/songs").headers
    assert "default-src 'self'" in h["content-security-policy"]
    assert h["x-frame-options"] == "DENY"
    assert "microphone=(self)" in h["permissions-policy"]


def test_add_song_flow(authed, app):
    r = authed.post("/api/songs", json={"url": f"https://youtu.be/{VID}"})
    assert r.status_code == 202 and r.json()["job_id"]
    again = authed.post("/api/songs", json={"url": f"https://www.youtube.com/watch?v={VID}"})
    assert again.json()["job_id"] == r.json()["job_id"]       # de-duplicated
    assert authed.post("/api/songs", json={"url": "https://vimeo.com/123"}).status_code == 400
    jobs = authed.get("/api/jobs?active=1").json()
    assert jobs[0]["video_id"] == VID


def test_add_song_rate_limit(authed):
    ids = ["aaaaaaaaaa1", "aaaaaaaaaa2", "aaaaaaaaaa3", "aaaaaaaaaa4"]
    codes = [authed.post("/api/songs", json={"url": f"https://youtu.be/{i}"}).status_code for i in ids]
    assert codes == [202, 202, 202, 429]


def test_cached_song(authed, app):
    seed(app)
    r = authed.post("/api/songs", json={"url": f"https://youtu.be/{VID}"})
    assert r.status_code == 200 and r.json()["cached"] is True


def test_audio_and_range(authed, app):
    seed(app)
    r = authed.get(f"/api/songs/{VID}/audio/no_vocals?semitone=0", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    r = authed.get(f"/api/songs/{VID}/audio/vocals?semitone=-2")
    assert r.status_code == 202
    r = authed.post(f"/api/songs/{VID}/render", json={"semitone": -2})
    assert r.status_code == 202 and r.json()["job_id"]
    assert authed.get(f"/api/songs/{VID}/audio/vocals?semitone=-2").json()["job_id"] == r.json()["job_id"]
    assert authed.get(f"/api/songs/{VID}/audio/drums").status_code == 400
    assert authed.post(f"/api/songs/{VID}/render", json={"semitone": 9}).status_code == 400


def test_download_backing_track(authed, app):
    from urllib.parse import unquote
    sp = seed(app)
    app.state.db.upsert_song(VID, title='A/B: "鮮花"\r\n')
    url = f"/api/songs/{VID}/download"
    r = authed.get(url)
    cd = unquote(r.headers["content-disposition"])
    assert r.status_code == 200 and r.content == sp.stem("no_vocals").read_bytes()
    assert cd.startswith("attachment") and cd.endswith("A B 鮮花（伴唱）.m4a")
    assert authed.get(url + "?semitone=-2").status_code == 404      # not rendered yet
    sp.stem("no_vocals", -2).write_bytes(b"transposed")
    r = authed.get(url + "?semitone=-2")
    assert r.content == b"transposed" and "（伴唱 Key-2）.m4a" in unquote(r.headers["content-disposition"])
    assert authed.get(url + "?semitone=7").status_code in (400, 422)
    assert authed.get("/api/songs/zzzzzzzzzzz/download").status_code == 404


def test_download_requires_login(client):
    assert client.get(f"/api/songs/{VID}/download").status_code == 401


def test_lyrics_put_validation_and_manual(authed, app):
    seed(app)
    doc = authed.get(f"/api/songs/{VID}/lyrics").json()
    doc["lines"][0]["text"] = "你好嗎"
    doc["lines"][0]["words"] = []
    r = authed.put(f"/api/songs/{VID}/lyrics", json=doc)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["source"] == "manual"
    assert [w["t"] for w in out["lines"][0]["words"]] == ["你", "好", "嗎"]
    assert out["lines"][0]["roman"] == "nǐ hǎo ma"
    bad = dict(out); bad["lines"] = [{"start": 3, "end": 1, "text": "x"}]
    assert authed.put(f"/api/songs/{VID}/lyrics", json=bad).status_code == 400
    bad2 = dict(out); bad2["offset_ms"] = 99999
    assert authed.put(f"/api/songs/{VID}/lyrics", json=bad2).status_code == 400
    # backup exists → restore
    r = authed.post(f"/api/songs/{VID}/lyrics/restore", json={"from": "prev"})
    assert r.status_code == 200 and r.json()["lines"][0]["text"] == "你好"


def test_offset_patch(authed, app):
    seed(app)
    assert authed.patch(f"/api/songs/{VID}/lyrics/offset", json={"offset_ms": -400}).json() == {"offset_ms": -400}
    assert authed.get(f"/api/songs/{VID}/lyrics").json()["offset_ms"] == -400
    assert authed.patch(f"/api/songs/{VID}/lyrics/offset", json={"offset_ms": 6000}).status_code == 400


def test_import_lrc_and_export(authed, app):
    seed(app)
    r = authed.post(f"/api/songs/{VID}/lyrics/import-lrc", content="[00:01.00]软件\n[00:02.00]第二句\n",
                    headers={"Content-Type": "text/plain"})
    assert r.status_code == 200
    assert r.json()["lines"][0]["text"] == "軟體" and r.json()["source"] == "lrc"
    assert "[00:01.00]軟體" in authed.get(f"/api/songs/{VID}/lyrics.lrc").text
    assert authed.post(f"/api/songs/{VID}/lyrics/import-lrc", content="no timestamps").status_code == 400


def test_queue(authed, app):
    seed(app)
    a = authed.post("/api/queue", json={"video_id": VID, "singer": "小明"}).json()
    b = authed.post("/api/queue", json={"video_id": VID, "singer": "小華"}).json()
    authed.post("/api/queue/move", json={"pos": b["pos"], "direction": "up"})
    q = authed.get("/api/queue").json()
    assert [x["singer"] for x in q] == ["小華", "小明"]
    assert authed.post("/api/queue/pop").json()["singer"] == "小華"
    authed.delete(f"/api/queue/{q[1]['pos']}")
    assert authed.post("/api/queue/pop").status_code == 204
    assert authed.post("/api/queue", json={"video_id": "zzzzzzzzzzz"}).status_code == 404


def test_delete_song(authed, app):
    sp = seed(app)
    assert authed.delete(f"/api/songs/{VID}").status_code == 204
    assert not sp.root.exists()
    assert authed.get(f"/api/songs/{VID}").status_code == 404


def test_metrics(authed, app):
    seed(app)
    assert "karaoke_songs" in authed.get("/metrics").text


def test_static_pages(authed):
    for p in ("/", "/player", "/edit", "/js/player.js", "/css/app.css"):
        assert authed.get(p).status_code == 200, p


def test_assets_have_versioned_urls(authed):
    import re
    from app.main import ASSET_PREFIX
    for p in ("/", "/player", "/edit", "/login.html"):
        r = authed.get(p)
        assert r.headers["cache-control"] == "no-cache", p
        urls = re.findall(r'(?:src|href)="([^"]+\.(?:js|css|svg))"', r.text)
        assert len(urls) == 3 and all(u.startswith(ASSET_PREFIX + "/") for u in urls), p
        for u in urls:
            a = authed.get(u)
            assert a.status_code == 200 and "immutable" in a.headers["cache-control"], u
    assert authed.get("/js/library.js").headers["cache-control"] == "no-cache"


def test_versioned_assets_keep_auth(client):
    from app.main import ASSET_PREFIX
    assert client.get(ASSET_PREFIX + "/js/login.js").status_code == 200
    r = client.get(ASSET_PREFIX + "/js/player.js", follow_redirects=False)
    assert r.status_code == 303 and "immutable" not in r.headers.get("cache-control", "")

import pytest

from app.pipeline.youtube import parse_video_id

ID = "dQw4w9WgXcQ"


@pytest.mark.parametrize("url", [
    f"https://www.youtube.com/watch?v={ID}",
    f"https://youtube.com/watch?v={ID}&list=PL123&index=2",
    f"http://m.youtube.com/watch?feature=share&v={ID}",
    f"https://music.youtube.com/watch?v={ID}",
    f"https://youtu.be/{ID}",
    f"https://youtu.be/{ID}?si=abc&t=30",
    f"youtu.be/{ID}",
    f"https://www.youtube.com/shorts/{ID}",
    f"https://www.youtube.com/embed/{ID}",
    f"https://www.youtube.com/live/{ID}",
    f"  https://youtu.be/{ID}  ",
    ID,
])
def test_accept(url):
    assert parse_video_id(url) == ID


@pytest.mark.parametrize("url", [
    "", "javascript:alert(1)", "http://127.0.0.1:8098/v1/models", f"https://evil.com/watch?v={ID}",
    f"https://youtube.com.evil.com/watch?v={ID}", f"https://www.youtube.com/watch?v={ID[:10]}",
    "https://www.youtube.com/playlist?list=PL123", f"https://user:pw@youtube.com/watch?v={ID}",
    f"https://youtube.com:8443/watch?v={ID}", f"file:///etc/passwd?v={ID}", f"https://youtu.be/../{ID}x",
    "https://www.youtube.com/watch?v=../../etc", None, "x" * 600,
])
def test_reject(url):
    assert parse_video_id(url) is None

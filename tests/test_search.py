from slamdeck.downloader import format_duration, format_views, looks_like_url


def test_looks_like_url():
    assert looks_like_url("https://www.youtube.com/watch?v=abc")
    assert looks_like_url("  youtu.be/abc ")
    assert looks_like_url("www.youtube.com/watch?v=abc")
    assert not looks_like_url("airhorn sound effect")
    assert not looks_like_url("bruh")


def test_format_duration():
    assert format_duration(5) == "0:05"
    assert format_duration(125) == "2:05"
    assert format_duration(36001) == "10:00:01"
    assert format_duration(None) == "?"


def test_format_views():
    assert format_views(4031022) == "4M views"
    assert format_views(131926) == "131.9K views"
    assert format_views(999) == "999 views"
    assert format_views(None) == ""


def test_thumbnail_url():
    from slamdeck.downloader import thumbnail_url

    assert thumbnail_url("abc123") == "https://i.ytimg.com/vi/abc123/mqdefault.jpg"


def test_thumbnails_off_by_default():
    from slamdeck.config import Settings

    assert Settings().show_thumbnails is False
    assert Settings.from_dict({}).show_thumbnails is False


def test_needs_sign_in():
    from slamdeck.downloader import needs_sign_in

    assert needs_sign_in("ERROR: [youtube] abc: Sign in to confirm your age. This video may be "
                         "inappropriate for some users. Use --cookies-from-browser")
    assert needs_sign_in("Sign in to confirm you’re not a bot")
    assert not needs_sign_in("Video unavailable")


def test_download_uses_browser_sign_in(tmp_path, monkeypatch):
    import yt_dlp

    from slamdeck.downloader import download_audio

    seen = {}

    class FakeYDL:
        def __init__(self, opts):
            seen.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            return {"title": "T", "requested_downloads": [{"filepath": str(tmp_path / "t.m4a")}]}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    download_audio("https://youtu.be/x", tmp_path, cookies_browser="firefox")
    assert seen["cookiesfrombrowser"] == ("firefox",)
    seen.clear()
    download_audio("https://youtu.be/x", tmp_path)
    assert "cookiesfrombrowser" not in seen


def test_install_deno_unpacks_the_binary(tmp_path, monkeypatch):
    import io
    import urllib.request
    import zipfile

    from slamdeck import jsruntime

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(jsruntime.EXE, b"fake deno")
    data = buf.getvalue()

    class Resp(io.BytesIO):
        headers = {"Content-Length": str(len(data))}

    monkeypatch.setenv("SLAMDECK_HOME", str(tmp_path))
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: Resp(data))
    seen = []
    path = jsruntime.install_deno(seen.append)
    assert open(path, "rb").read() == b"fake deno"
    assert seen[-1] == 1.0
    assert jsruntime.find_deno() == path
    assert not list((tmp_path / "tools").glob("*.part"))


def test_signed_in_download_gets_deno_first(tmp_path, monkeypatch):
    import yt_dlp

    from slamdeck import jsruntime
    from slamdeck.downloader import download_audio

    seen = {}

    class FakeYDL:
        def __init__(self, opts):
            seen.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            return {"title": "T", "requested_downloads": [{"filepath": str(tmp_path / "t.m4a")}]}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(jsruntime, "find_deno", lambda: None)
    monkeypatch.setattr(jsruntime, "install_deno", lambda *a: "/x/deno")
    download_audio("https://youtu.be/x", tmp_path, cookies_browser="firefox")
    assert seen["js_runtimes"] == {"deno": {"path": "/x/deno"}}
    seen.clear()
    download_audio("https://youtu.be/x", tmp_path)  # not signed in: no Deno needed
    assert "js_runtimes" not in seen

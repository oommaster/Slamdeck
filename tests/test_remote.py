import json
import urllib.error
import urllib.request

import pytest

from slamdeck.remote import RemoteServer, new_token


@pytest.fixture
def server():
    calls = []
    srv = RemoteServer(lambda action, arg: calls.append((action, arg)))
    srv.set_snapshot(["Main"], [{"id": "abc", "name": "<b>Horn</b>", "page": "Main",
                                 "emoji": "", "color": ""}])
    srv.start(0, "secret123", host="127.0.0.1")
    srv.calls = calls
    yield srv
    srv.stop()


def req(srv, path, method="GET", key="secret123"):
    url = f"http://127.0.0.1:{srv.port}{path}" + (f"?key={key}" if key is not None else "")
    r = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_requires_key(server):
    assert req(server, "/", key=None)[0] == 403
    assert req(server, "/api/stop", "POST", key="wrong")[0] == 403
    assert server.calls == []


def test_page_and_sounds(server):
    status, body = req(server, "/")
    assert status == 200 and b"Slamdeck" in body
    status, body = req(server, "/api/sounds")
    assert json.loads(body)["sounds"][0]["name"] == "<b>Horn</b>"  # page uses textContent


def test_actions(server):
    assert req(server, "/api/play/abc", "POST")[0] == 200
    assert req(server, "/api/play/nope", "POST")[0] == 404
    assert req(server, "/api/stop", "POST")[0] == 200
    assert req(server, "/api/random/Main", "POST")[0] == 200
    assert req(server, "/api/play/abc")[0] == 200  # GET works too (Stream Deck)
    assert req(server, "/api/explode", "POST")[0] == 404
    assert server.calls == [("play", "abc"), ("stop", ""), ("random", "Main"), ("play", "abc")]


def test_new_token_is_random():
    assert len(new_token()) >= 16 and new_token() != new_token()


def test_page_blocks_double_tap_zoom():
    from slamdeck.remote import PAGE

    assert "touch-action:manipulation" in PAGE and "maximum-scale=1" in PAGE


def test_icon_needs_no_key(server):
    status, body = req(server, "/favicon.ico", key=None)
    assert status == 200 and body[:8] == b"\x89PNG\r\n\x1a\n"
    assert req(server, "/icon.png", key=None)[0] == 200


def test_keepawake_video_needs_no_key(server):
    status, body = req(server, "/keepawake.mp4", key=None)
    assert status == 200 and body[4:8] == b"ftyp"
    from slamdeck.remote import PAGE

    assert "wakeLock" in PAGE and "/keepawake.mp4" in PAGE

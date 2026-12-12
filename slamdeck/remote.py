"""Phone remote: a small web page on your network with a button for every sound.

Off by default. Every request needs the secret key that's in the link (and QR code)
shown in Options, so other people on the network can't use it. The same address also
works for Stream Deck "API request"/"website" actions, e.g.
http://<pc>:8765/api/play/<sound id>?key=<key>.
"""

from __future__ import annotations

import hmac
import json
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ACTIONS = {"play", "stop", "fade", "random"}


def new_token() -> str:
    return secrets.token_urlsafe(12)


def local_ip() -> str:
    """This computer's address on the local network (no traffic is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class RemoteServer:
    """Runs in background threads. on_action(action, arg) is called from those threads."""

    def __init__(self, on_action) -> None:
        self.on_action = on_action
        self.token = ""
        self._snapshot = {"pages": [], "sounds": []}
        self._lock = threading.Lock()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1] if self._httpd else 0

    def set_snapshot(self, pages: list[str], sounds: list[dict]) -> None:
        """What the page shows: [{id, name, page, emoji, color}, ...]."""
        with self._lock:
            self._snapshot = {"pages": list(pages), "sounds": list(sounds)}

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._snapshot)

    def start(self, port: int, token: str, host: str = "0.0.0.0") -> None:
        self.stop()
        self.token = token
        server = self

        class Handler(_Handler):
            remote = server

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def url(self) -> str:
        return f"http://{local_ip()}:{self.port}/?key={self.token}"


class _Handler(BaseHTTPRequestHandler):
    remote: RemoteServer
    server_version = "Slamdeck"

    def log_message(self, *args) -> None:  # keep the terminal quiet
        pass

    def _authorized(self, query: dict) -> bool:
        given = (query.get("key") or [""])[0] or self.headers.get("X-Slamdeck-Key", "")
        token = self.remote.token
        return bool(token) and hmac.compare_digest(given.encode(), token.encode())

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def _route(self) -> None:
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if url.path in ("/favicon.ico", "/icon.png"):  # public: it's only the app icon
            from slamdeck import ASSETS

            size = 64 if url.path == "/favicon.ico" else 256
            try:
                self._send(200, (ASSETS / f"icon-{size}.png").read_bytes(), "image/png")
            except OSError:
                self._send(404, b"", "text/plain")
            return
        if url.path == "/keepawake.mp4":  # public: a silent black clip that stops the phone sleeping
            from slamdeck import ASSETS

            try:
                self._send(200, (ASSETS / "keepawake.mp4").read_bytes(), "video/mp4")
            except OSError:
                self._send(404, b"", "text/plain")
            return
        if not self._authorized(query):
            self._send(403, b"Forbidden: open the link from Slamdeck's Options.", "text/plain")
            return
        parts = [p for p in url.path.split("/") if p]
        if not parts:
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        elif parts == ["api", "sounds"]:
            self._json(200, self.remote.snapshot())
        elif len(parts) in (2, 3) and parts[0] == "api" and parts[1] in ACTIONS:
            arg = parts[2] if len(parts) == 3 else ""
            if parts[1] == "play":
                known = {s["id"] for s in self.remote.snapshot()["sounds"]}
                if arg not in known:
                    self._json(404, {"ok": False, "error": "no such sound"})
                    return
            self.remote.on_action(parts[1], arg)
            self._json(200, {"ok": True})
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        self._route()

    def do_POST(self) -> None:  # noqa: N802
        self._route()


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<title>Slamdeck</title>
<link rel="icon" href="/favicon.ico"><link rel="apple-touch-icon" href="/icon.png">
<style>
 html,body{touch-action:manipulation}
 body{margin:0;font-family:system-ui,sans-serif;background:#16181d;color:#eee;
  -webkit-user-select:none;user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
 button{touch-action:manipulation}
 header{position:sticky;top:0;background:#16181d;padding:8px;display:flex;gap:6px;flex-wrap:wrap}
 header button{flex:1;min-width:70px;padding:12px;border:0;border-radius:8px;font-size:15px;color:#fff}
 #stop{background:#c62828}#fade{background:#ef6c00}#random{background:#6a1b9a}
 nav{display:flex;gap:6px;overflow-x:auto;padding:0 8px 8px}
 nav button{padding:8px 12px;border-radius:16px;border:1px solid #444;background:#22252c;color:#ddd;white-space:nowrap}
 nav button.on{background:#1565c0;border-color:#1565c0;color:#fff}
 main{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:8px;padding:8px}
 main button{min-height:72px;border:0;border-radius:10px;background:#2a2e37;color:#fff;font-size:15px;padding:6px;word-break:break-word}
 main button:active{filter:brightness(1.4)}
 #msg{padding:8px;color:#e57373}
</style></head><body>
<header><button id="stop">Stop</button><button id="fade">Fade</button><button id="random">Random</button></header>
<nav id="pages"></nav><div id="msg"></div><main id="grid"></main>
<script>
const key = new URLSearchParams(location.search).get("key") || "";
let data = {pages: [], sounds: []}, page = null;
function api(path) {
  return fetch(path + "?key=" + encodeURIComponent(key), {method: "POST"})
    .then(r => { if (!r.ok) throw new Error(r.status); return r; })
    .catch(e => { document.getElementById("msg").textContent = "Slamdeck didn't answer (" + e.message + ")"; });
}
function textColor(hex) {
  const n = parseInt(hex.slice(1), 16), r = n >> 16, g = (n >> 8) & 255, b = n & 255;
  return 0.299 * r + 0.587 * g + 0.114 * b > 150 ? "#000" : "#fff";
}
function render() {
  const nav = document.getElementById("pages"), grid = document.getElementById("grid");
  nav.replaceChildren(); grid.replaceChildren();
  for (const p of data.pages) {
    const b = document.createElement("button");
    b.textContent = p; b.className = p === page ? "on" : "";
    b.onclick = () => { page = p; render(); };
    nav.appendChild(b);
  }
  for (const s of data.sounds.filter(s => s.page === page)) {
    const b = document.createElement("button");
    b.textContent = (s.emoji ? s.emoji + " " : "") + s.name;
    if (/^#[0-9a-fA-F]{6}$/.test(s.color || "")) { b.style.background = s.color; b.style.color = textColor(s.color); }
    b.onclick = () => api("/api/play/" + encodeURIComponent(s.id));
    grid.appendChild(b);
  }
}
function load() {
  fetch("/api/sounds?key=" + encodeURIComponent(key)).then(r => r.json()).then(d => {
    data = d; if (!data.pages.includes(page)) page = data.pages[0] || null;
    document.getElementById("msg").textContent = ""; render();
  }).catch(() => { document.getElementById("msg").textContent = "Can't reach Slamdeck."; });
}
document.getElementById("stop").onclick = () => api("/api/stop");
document.getElementById("fade").onclick = () => api("/api/fade");
document.getElementById("random").onclick = () => api("/api/random/" + encodeURIComponent(page || ""));
// No zooming when tapping quickly or pinching (iOS ignores user-scalable=no).
let lastTouch = 0;
document.addEventListener("touchend", e => {
  const now = Date.now();
  if (now - lastTouch < 350) { e.preventDefault(); if (e.target.click) e.target.click(); }
  lastTouch = now;
}, {passive: false});
document.addEventListener("gesturestart", e => e.preventDefault());
document.addEventListener("dblclick", e => e.preventDefault());
// Keep the phone's screen on while this page is open. The Wake Lock API only works over
// HTTPS, so on plain http it falls back to a tiny silent video playing on a loop.
let wakeLock = null, keepVideo = null;
function keepAwake() {
  if (document.visibilityState !== "visible") return;
  if (navigator.wakeLock) {
    if (!wakeLock) navigator.wakeLock.request("screen").then(l => {
      wakeLock = l; l.addEventListener("release", () => { wakeLock = null; });
    }).catch(() => {});
    return;
  }
  if (!keepVideo) {
    keepVideo = document.createElement("video");
    keepVideo.src = "/keepawake.mp4"; keepVideo.muted = true; keepVideo.loop = true;
    keepVideo.setAttribute("playsinline", ""); keepVideo.setAttribute("muted", "");
    keepVideo.style.cssText = "position:fixed;left:0;bottom:0;width:1px;height:1px;opacity:0.01;pointer-events:none";
    document.body.appendChild(keepVideo);
  }
  if (keepVideo.paused) keepVideo.play().catch(() => {});
}
document.addEventListener("click", keepAwake, true);
document.addEventListener("touchend", keepAwake, true);
document.addEventListener("visibilitychange", keepAwake);
keepAwake();
load(); setInterval(load, 15000);
</script></body></html>
"""

"""Download audio from YouTube (or anything else yt-dlp supports) in a background thread."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from slamdeck.media import ffmpeg_exe
from slamdeck.tasks import run_worker


class _Cancelled(Exception):
    pass


# Browsers whose YouTube sign-in yt-dlp can borrow (keys are yt-dlp's names).
COOKIE_BROWSERS = {
    "firefox": "Firefox",
    "chrome": "Chrome",
    "edge": "Edge",
    "brave": "Brave",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "chromium": "Chromium",
}
if sys.platform == "darwin":
    COOKIE_BROWSERS["safari"] = "Safari"


def needs_sign_in(msg: str) -> bool:
    """True if YouTube refused because the video is age-restricted (or it wants
    proof you aren't a bot): both are fixed by downloading while signed in."""
    msg = msg.lower()
    return any(k in msg for k in (
        "confirm your age", "age-restricted", "inappropriate for some users",
        "confirm you're not a bot", "confirm you’re not a bot",
    ))


def ytdlp_js_options(deno: str | None) -> dict:
    """yt-dlp options for solving YouTube's JavaScript challenges with Deno. The solver
    scripts come from the yt-dlp-ejs package, or GitHub if that one doesn't match."""
    if not deno:
        return {}
    return {"js_runtimes": {"deno": {"path": deno}}, "remote_components": ["ejs:github"]}


def download_audio(url: str, dest: Path, progress=None, should_cancel=None,
                   cookies_browser: str = "", status=None) -> tuple[Path, str]:
    """Download the best audio stream of `url` into `dest`. Returns (file path, title).
    `cookies_browser` (a COOKIE_BROWSERS key) downloads using that browser's sign-in;
    that needs Deno, which is fetched first if it's missing. `status` gets messages."""
    from yt_dlp import YoutubeDL

    from slamdeck import jsruntime

    deno = jsruntime.find_deno()
    if cookies_browser and not deno:
        if status:
            status("Getting the YouTube sign-in helper (Deno, about 40 MB, only once)…")
        try:
            deno = jsruntime.install_deno(progress, should_cancel)
        except jsruntime.Cancelled:
            raise _Cancelled() from None
        except Exception as exc:
            raise RuntimeError(f"Couldn't download Deno, which signed-in downloads need: {exc}")
        if status:
            status("Downloading…")

    dest.mkdir(parents=True, exist_ok=True)

    def hook(d):
        if should_cancel and should_cancel():
            raise _Cancelled()
        if progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            progress(done / total if total else -1.0)

    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(dest / "%(title).80B [%(id)s].%(ext)s"),
        "restrictfilenames": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [hook],
        "ffmpeg_location": ffmpeg_exe(),
    }
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    opts.update(ytdlp_js_options(deno))
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if info.get("_type") == "playlist":
            entries = [e for e in info.get("entries") or [] if e]
            if not entries:
                raise RuntimeError("Nothing to download at that link")
            info = entries[0]
        downloads = info.get("requested_downloads") or []
        path = Path(downloads[0]["filepath"]) if downloads else Path(ydl.prepare_filename(info))
    return path, info.get("title") or path.stem


class DownloadWorker(QObject):
    progress = Signal(float)  # 0..1, or -1 when the size is unknown
    status = Signal(str)
    finished = Signal(str, str)  # file path, title
    failed = Signal(str)

    def __init__(self, url: str, dest: Path, cookies_browser: str = ""):
        super().__init__()
        self.url = url
        self.dest = dest
        self.cookies_browser = cookies_browser
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            path, title = download_audio(
                self.url, self.dest, self.progress.emit, lambda: self._cancel,
                self.cookies_browser, self.status.emit,
            )
        except _Cancelled:
            self.failed.emit("Cancelled")
        except Exception as exc:
            msg = str(exc)
            self.failed.emit(msg.replace("ERROR: ", "", 1) or type(exc).__name__)
        else:
            self.finished.emit(str(path), title)


def start_download(url: str, dest: Path, parent: QObject,
                   cookies_browser: str = "") -> tuple[QThread, DownloadWorker]:
    worker = DownloadWorker(url, dest, cookies_browser)
    return run_worker(worker, parent), worker


# ---- search -------------------------------------------------------------------

LONG_VIDEO_SECONDS = 20 * 60  # ask before downloading anything longer


def looks_like_url(text: str) -> bool:
    text = text.strip().lower()
    return text.startswith(("http://", "https://", "www.", "youtube.com/", "youtu.be/", "m.youtube.com/"))


def format_duration(seconds) -> str:
    if not seconds:
        return "live" if seconds == 0 else "?"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_views(n) -> str:
    if not n:
        return ""
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + suffix + " views"
    return f"{n} views"


def search_videos(query: str, limit: int = 20) -> list[dict]:
    """Search YouTube. Returns dicts with url, title, channel, duration (s or None), views, live."""
    from yt_dlp import YoutubeDL

    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True}
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    results = []
    for e in info.get("entries") or []:
        if not e or not e.get("id"):
            continue
        results.append({
            "id": e["id"],
            "thumbnail": thumbnail_url(e["id"]),
            "url": e.get("url") or f"https://www.youtube.com/watch?v={e['id']}",
            "title": e.get("title") or e["id"],
            "channel": e.get("channel") or e.get("uploader") or "",
            "duration": e.get("duration"),
            "views": e.get("view_count"),
            "live": e.get("live_status") in ("is_live", "is_upcoming"),
        })
    return results


class SearchWorker(QObject):
    finished = Signal(int, list)  # request number, results
    failed = Signal(int, str)

    def __init__(self, request: int, query: str):
        super().__init__()
        self.request = request
        self.query = query

    def run(self) -> None:
        try:
            results = search_videos(self.query)
        except Exception as exc:
            self.failed.emit(self.request, str(exc).replace("ERROR: ", "", 1) or type(exc).__name__)
        else:
            self.finished.emit(self.request, results)


def start_search(request: int, query: str, parent: QObject) -> tuple[QThread, SearchWorker]:
    worker = SearchWorker(request, query)
    return run_worker(worker, parent), worker


# ---- thumbnails -----------------------------------------------------------------

def thumbnail_url(video_id: str) -> str:
    """A 320x180 thumbnail; this address works for every YouTube video."""
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def fetch_bytes(url: str, timeout: float = 10, limit: int = 2_000_000) -> bytes:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(limit)


class ThumbnailWorker(QObject):
    """Downloads a batch of thumbnails in parallel; emits each one as it arrives."""

    thumb = Signal(int, int, object)  # request number, row, image bytes
    finished = Signal()
    failed = Signal(str)

    def __init__(self, request: int, urls: list[tuple[int, str]]):
        super().__init__()
        self.request = request
        self.urls = urls  # (row, url)
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(fetch_bytes, url): row for row, url in self.urls}
            for fut in as_completed(futures):
                if self._cancel:
                    for f in futures:
                        f.cancel()
                    break
                try:
                    data = fut.result()
                except Exception:
                    continue  # a missing thumbnail just stays blank
                self.thumb.emit(self.request, futures[fut], data)
        self.finished.emit()


def start_thumbnails(request: int, urls: list[tuple[int, str]], parent: QObject) -> ThumbnailWorker:
    worker = ThumbnailWorker(request, urls)
    run_worker(worker, parent)
    return worker

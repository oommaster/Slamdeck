"""Download audio from YouTube (or anything else yt-dlp supports) in a background thread."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from slamdeck.media import ffmpeg_exe


class _Cancelled(Exception):
    pass


def download_audio(url: str, dest: Path, progress=None, should_cancel=None) -> tuple[Path, str]:
    """Download the best audio stream of `url` into `dest`. Returns (file path, title)."""
    from yt_dlp import YoutubeDL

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
    finished = Signal(str, str)  # file path, title
    failed = Signal(str)

    def __init__(self, url: str, dest: Path):
        super().__init__()
        self.url = url
        self.dest = dest
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            path, title = download_audio(
                self.url, self.dest, self.progress.emit, lambda: self._cancel
            )
        except _Cancelled:
            self.failed.emit("Cancelled")
        except Exception as exc:
            msg = str(exc)
            self.failed.emit(msg.replace("ERROR: ", "", 1) or type(exc).__name__)
        else:
            self.finished.emit(str(path), title)


def start_download(url: str, dest: Path, parent: QObject) -> tuple[QThread, DownloadWorker]:
    thread = QThread(parent)
    worker = DownloadWorker(url, dest)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.start()
    return thread, worker

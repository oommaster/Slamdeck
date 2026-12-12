"""Deno, the JavaScript runtime yt-dlp needs to unlock YouTube's audio when signed in.

Signed-in downloads use YouTube's web players, whose stream links are scrambled by
JavaScript that yt-dlp runs in Deno. Deno is about 40 MB, so it isn't bundled: it is
downloaded once, the first time it's needed, into the data folder.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

from slamdeck.config import data_dir

RELEASE_URL = "https://github.com/denoland/deno/releases/latest/download/{asset}"
EXE = "deno.exe" if sys.platform == "win32" else "deno"


class Cancelled(Exception):
    pass


def tools_dir() -> Path:
    return data_dir() / "tools"


def find_deno() -> str | None:
    """Our own copy, else one on PATH."""
    ours = tools_dir() / EXE
    if ours.is_file():
        return str(ours)
    return shutil.which("deno")


def asset_name() -> str:
    machine = platform.machine().lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    if sys.platform == "win32":
        target = "pc-windows-msvc"
    elif sys.platform == "darwin":
        target = "apple-darwin"
    else:
        target = "unknown-linux-gnu"
    return f"deno-{arch}-{target}.zip"


def install_deno(progress=None, should_cancel=None) -> str:
    """Download Deno into tools/ and return its path. progress gets 0..1 (or -1)."""
    folder = tools_dir()
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / "deno.zip.part"
    req = urllib.request.Request(RELEASE_URL.format(asset=asset_name()),
                                 headers={"User-Agent": "Slamdeck"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp, open(archive, "wb") as f:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while chunk := resp.read(256 * 1024):
                if should_cancel and should_cancel():
                    raise Cancelled()
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done / total if total else -1.0)
        with zipfile.ZipFile(archive) as z:
            member = next(n for n in z.namelist() if Path(n).name == EXE)
            tmp = folder / (EXE + ".part")
            with z.open(member) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst)
        if sys.platform != "win32":
            tmp.chmod(0o755)
        os.replace(tmp, folder / EXE)
    finally:
        archive.unlink(missing_ok=True)
    return str(folder / EXE)

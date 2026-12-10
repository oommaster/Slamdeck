"""Linux AppImage: add Slamdeck to (or remove it from) the desktop's app menu.

Writes a standard .desktop file and an icon under ~/.local/share, the same entry name
install.sh uses, so there's only ever one "Slamdeck" in the menu.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ENTRY_NAME = "slamdeck.desktop"
ICON_NAME = "slamdeck"
ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
  <rect x="8" y="8" width="240" height="240" rx="48" fill="#1565c0"/>
  <path d="M60 104h36l48-40v128l-48-40H60z" fill="#fff"/>
  <path d="M168 92c18 18 18 54 0 72M188 72c30 30 30 82 0 112" fill="none" stroke="#fff" stroke-width="14" stroke-linecap="round"/>
</svg>
"""


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def entry_path() -> Path:
    return _data_home() / "applications" / ENTRY_NAME


def icon_path() -> Path:
    return _data_home() / "icons" / "hicolor" / "scalable" / "apps" / f"{ICON_NAME}.svg"


def appimage() -> str:
    return os.environ.get("APPIMAGE", "") if sys.platform == "linux" else ""


def _quote(path: str) -> str:
    """Quote a path for a .desktop Exec line."""
    escaped = path.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    return f'"{escaped}"'


def entry_text(exe: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Slamdeck\n"
        "Comment=Soundboard with YouTube downloads and global hotkeys\n"
        f"Exec={_quote(exe)}\n"
        f"Icon={ICON_NAME}\n"
        "Categories=AudioVideo;Audio;\n"
        "Terminal=false\n"
        "X-Slamdeck-AppImage=true\n"
    )


def installed_exec() -> str | None:
    """The program the current menu entry starts, or None if there's no entry."""
    try:
        text = entry_path().read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("Exec="):
            return line[5:].strip()
    return ""


def is_added(exe: str | None = None) -> bool:
    exe = exe or appimage()
    return bool(exe) and installed_exec() == _quote(exe)


def add(exe: str | None = None) -> None:
    exe = exe or appimage()
    if not exe:
        raise RuntimeError("Only the AppImage version can add itself to the menu.")
    entry, icon = entry_path(), icon_path()
    entry.parent.mkdir(parents=True, exist_ok=True)
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_text(ICON_SVG, encoding="utf-8")
    tmp = entry.with_suffix(".tmp")
    tmp.write_text(entry_text(exe), encoding="utf-8")
    tmp.chmod(0o755)
    os.replace(tmp, entry)


def remove() -> None:
    entry_path().unlink(missing_ok=True)
    icon_path().unlink(missing_ok=True)


def refresh_if_moved(exe: str | None = None) -> bool:
    """If our AppImage entry points at an old location, point it here. True if changed."""
    exe = exe or appimage()
    if not exe:
        return False
    try:
        text = entry_path().read_text(encoding="utf-8")
    except OSError:
        return False
    if "X-Slamdeck-AppImage=true" in text and not is_added(exe):
        add(exe)
        return True
    return False

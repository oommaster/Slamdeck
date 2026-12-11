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


def icon_svg() -> str:
    from slamdeck import ASSETS

    return (ASSETS / "slamdeck.svg").read_text(encoding="utf-8")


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
    icon.write_text(icon_svg(), encoding="utf-8")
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


def refresh_icon() -> bool:
    """Keep an existing menu entry's icon current (it changes with updates).

    Also moves entries made by older install.sh versions, which used a generic icon,
    to Slamdeck's own. True if anything changed.
    """
    try:
        text = entry_path().read_text(encoding="utf-8")
    except OSError:
        return False
    changed = False
    if "Icon=audio-x-generic" in text:
        tmp = entry_path().with_suffix(".tmp")
        tmp.write_text(text.replace("Icon=audio-x-generic", f"Icon={ICON_NAME}"), encoding="utf-8")
        os.replace(tmp, entry_path())
        changed = True
    if f"Icon={ICON_NAME}" in text or changed:
        svg = icon_svg()
        icon = icon_path()
        try:
            current = icon.read_text(encoding="utf-8")
        except OSError:
            current = None
        if current != svg:
            icon.parent.mkdir(parents=True, exist_ok=True)
            icon.write_text(svg, encoding="utf-8")
            changed = True
    return changed

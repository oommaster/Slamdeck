"""Share sound boards: export pages to one .slamdeck file (a zip) and import them.

A .slamdeck file holds board.json (the pages and sound settings) plus the audio files
in sounds/. Files from other people are untrusted: only the expected members are read,
file names are reduced to a bare name, sizes are capped, and values are checked.
"""

from __future__ import annotations

import json
import math
import uuid
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from slamdeck import effects
from slamdeck.config import Library, Sound

BOARD_EXT = ".slamdeck"
FORMAT = "slamdeck-board"
MAX_FILE_BYTES = 200 * 1024 * 1024
MAX_SOUNDS = 2000


@dataclass
class ImportResult:
    added: int = 0
    pages: list[str] | None = None
    hotkeys_cleared: int = 0
    skipped: int = 0


def unique_path(folder: Path, name: str) -> Path:
    """folder/name, or folder/'stem (2).ext' etc. if that's taken."""
    name = Path(name).name or "sound"
    dest = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while dest.exists():
        dest = folder / f"{stem} ({n}){suffix}"
        n += 1
    return dest


def export_board(library: Library, path: Path, pages: list[str] | None = None) -> int:
    """Write the given pages (default: all) to `path`. Returns how many sounds."""
    pages = [p for p in (pages or library.pages) if p in library.pages]
    sounds = [s for s in library.sounds if s.page in pages]
    manifest = {"format": FORMAT, "version": 1, "pages": pages,
                "sounds": [asdict(s) for s in sounds]}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        written = set()
        for s in sounds:
            if s.file not in written and library.sound_path(s).exists():
                z.write(library.sound_path(s), arcname=f"sounds/{s.file}")
                written.add(s.file)
        z.writestr("board.json", json.dumps(manifest, indent=2))
    return len(sounds)


def _num(value, default: float, lo: float, hi: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(v) else min(max(v, lo), hi)


def _sanitize(d: dict) -> Sound | None:
    if not isinstance(d, dict) or not isinstance(d.get("file"), str):
        return None
    s = Sound.from_dict(d)
    s.id = uuid.uuid4().hex
    s.name = str(s.name)[:200] or "Sound"
    s.file = Path(s.file).name
    s.page = str(s.page)[:100] if s.page else ""
    s.start = _num(s.start, 0.0, 0.0, 1e7)
    s.end = None if s.end is None else _num(s.end, 0.0, 0.0, 1e7)
    s.volume = _num(s.volume, 1.0, 0.0, 50.0)
    s.fade_in = _num(s.fade_in, 0.0, 0.0, 60.0)
    s.fade_out = _num(s.fade_out, 0.0, 0.0, 60.0)
    s.loop = bool(s.loop)
    s.rapid = bool(s.rapid)
    s.hotkey = s.hotkey if isinstance(s.hotkey, str) else ""
    s.color = s.color if isinstance(s.color, str) and len(s.color) <= 9 else ""
    s.emoji = str(s.emoji)[:8] if s.emoji else ""
    s.effects = effects.clean(s.effects if isinstance(s.effects, dict) else {})
    return s


def import_board(library: Library, path: Path) -> ImportResult:
    """Add the pages and sounds of a .slamdeck file to the library (not saved yet)."""
    result = ImportResult(pages=[])
    with zipfile.ZipFile(path) as z:
        try:
            manifest = json.loads(z.read("board.json"))
        except KeyError as exc:
            raise ValueError("This isn't a Slamdeck board (no board.json).") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise ValueError("This isn't a Slamdeck board.")
        members = {i.filename: i for i in z.infolist()}
        library.sounds_dir.mkdir(parents=True, exist_ok=True)
        copied: dict[str, str] = {}  # file in the zip -> file name in the library
        for raw in (manifest.get("sounds") or [])[:MAX_SOUNDS]:
            s = _sanitize(raw)
            info = members.get(f"sounds/{s.file}") if s else None
            if s is None or info is None or info.file_size > MAX_FILE_BYTES:
                result.skipped += 1
                continue
            if s.file not in copied:
                dest = unique_path(library.sounds_dir, s.file)
                with z.open(info) as src, open(dest, "wb") as out:
                    remaining = MAX_FILE_BYTES
                    while chunk := src.read(1 << 20):
                        remaining -= len(chunk)
                        if remaining < 0:
                            break
                        out.write(chunk)
                if remaining < 0:
                    dest.unlink(missing_ok=True)
                    result.skipped += 1
                    continue
                copied[s.file] = dest.name
            s.file = copied[s.file]
            if s.hotkey and library.find_hotkey_owner(s.hotkey):
                s.hotkey = ""
                result.hotkeys_cleared += 1
            if not s.page:
                s.page = library.pages[0]
            if s.page not in library.pages:
                library.pages.append(s.page)
            if s.page not in result.pages:
                result.pages.append(s.page)
            library.sounds.append(s)
            result.added += 1
    library.fix_pages()
    return result

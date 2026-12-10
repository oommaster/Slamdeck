"""Automatic backups of the library, and a trash folder for deleted sounds.

- Once a day (at startup) library.json is copied to backups/; the newest `keep` copies
  are kept.
- Deleted sounds' audio files go to trash/ instead of being erased, and are removed for
  good after TRASH_DAYS. Restoring a backup brings back any of its files still there.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from slamdeck.config import Library

TRASH_DAYS = 30
DAY = 24 * 3600


@dataclass
class BackupInfo:
    path: Path
    when: datetime
    sounds: int
    pages: int


def backups_dir(lib: Library) -> Path:
    return lib.root / "backups"


def trash_dir(lib: Library) -> Path:
    return lib.root / "trash"


def list_backups(lib: Library) -> list[BackupInfo]:
    """Newest first."""
    out = []
    folder = backups_dir(lib)
    if not folder.exists():
        return out
    for p in sorted(folder.glob("library-*.json"), reverse=True):
        try:
            when = datetime.strptime(p.stem.removeprefix("library-"), "%Y%m%d-%H%M%S")
            raw = json.loads(p.read_text(encoding="utf-8"))
            out.append(BackupInfo(p, when, len(raw.get("sounds", [])), len(raw.get("pages", []))))
        except (ValueError, OSError):
            continue
    return out


def backup_now(lib: Library, keep: int = 14, now: float | None = None) -> Path | None:
    """Copy library.json into backups/ and prune old copies. None if there's nothing yet."""
    if not lib.path.exists():
        return None
    now = time.time() if now is None else now
    folder = backups_dir(lib)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"library-{datetime.fromtimestamp(now):%Y%m%d-%H%M%S}.json"
    shutil.copy2(lib.path, dest)
    for old in list_backups(lib)[max(keep, 1):]:
        old.path.unlink(missing_ok=True)
    return dest


def daily_backup(lib: Library, keep: int = 14, now: float | None = None) -> Path | None:
    """backup_now() unless the newest backup is less than a day old."""
    now = time.time() if now is None else now
    existing = list_backups(lib)
    if existing and now - existing[0].when.timestamp() < DAY:
        return None
    return backup_now(lib, keep, now)


def move_to_trash(lib: Library, file_name: str) -> None:
    src = lib.sounds_dir / file_name
    if not src.exists():
        return
    folder = trash_dir(lib)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / file_name
    if dest.exists():
        dest.unlink()
    shutil.move(str(src), dest)
    os.utime(dest)  # the trash clock starts now


def purge_trash(lib: Library, days: int = TRASH_DAYS, now: float | None = None) -> int:
    now = time.time() if now is None else now
    folder = trash_dir(lib)
    removed = 0
    if folder.exists():
        for p in folder.iterdir():
            if p.is_file() and now - p.stat().st_mtime > days * DAY:
                p.unlink()
                removed += 1
    return removed


def restore_backup(lib: Library, backup: Path) -> tuple[Library, int]:
    """Make `backup` the current library (the current one is backed up first).

    Returns the restored library and how many of its audio files are missing (not in
    sounds/ and no longer in the trash).
    """
    backup_now(lib, keep=1000)  # so the restore itself can be undone
    shutil.copy2(backup, lib.path)
    restored = Library.load(lib.root)
    missing = 0
    for s in restored.sounds:
        target = restored.sounds_dir / s.file
        if target.exists():
            continue
        trashed = trash_dir(lib) / s.file
        if trashed.exists():
            restored.sounds_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(trashed), target)
        else:
            missing += 1
    return restored, missing

"""Persistent settings and the sound library, stored as JSON in the user's data folder."""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

# What happens when a sound is triggered while it is already playing.
PLAY_MODES = {
    "overlap": "Overlap - start another copy on top",
    "restart": "Restart - play again from the beginning",
    "toggle": "Toggle - stop it instead",
}


# What to do at startup when a new version of Slamdeck is available.
UPDATE_MODES = {
    "ask": "Ask me before updating",
    "auto": "Update automatically",
    "off": "Don't check for updates",
}


DEFAULT_PAGE = "Main"

# App-wide hotkeys stored in Settings: binding id -> (settings field, label).
APP_HOTKEYS = {
    "__stop_all__": ("stop_all_hotkey", "Stop all"),
    "__fade_all__": ("fade_all_hotkey", "Fade out all"),
    "__next_page__": ("next_page_hotkey", "Next page"),
    "__prev_page__": ("prev_page_hotkey", "Previous page"),
    "__random__": ("random_hotkey", "Random sound (this page)"),
    "__queue__": ("queue_hotkey", "Play / stop the queue"),
}
THEMES = {"system": "Follow the system", "dark": "Dark", "light": "Light"}
TILE_SIZES = {"small": "Small", "medium": "Medium", "large": "Large"}
RECENT_LIMIT = 30


def data_dir() -> Path:
    """Folder holding library.json and the downloaded/imported audio files."""
    override = os.environ.get("SLAMDECK_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "Slamdeck"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Slamdeck"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "slamdeck"


@dataclass
class Sound:
    name: str
    file: str  # file name inside the sounds folder
    start: float = 0.0  # trim start, seconds
    end: float | None = None  # trim end, seconds (None = end of file)
    volume: float = 1.0
    hotkey: str = ""  # combo string, see hotkeys.py, "" = unbound
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    page: str = DEFAULT_PAGE
    color: str = ""  # tile colour, "#rrggbb" or "" for the default
    emoji: str = ""  # shown before the name on the tile
    loop: bool = False  # repeat until stopped; triggering it again stops it
    rapid: bool = False  # replay quickly while its hotkey is held down
    fade_in: float = 0.0  # seconds
    fade_out: float = 0.0  # seconds
    effects: dict = field(default_factory=dict)  # see effects.py
    favorite: bool = False
    cooldown: float = 0.0  # seconds before it can be triggered again (0 = no limit)
    midi: str = ""  # MIDI trigger, e.g. "note:60" or "cc:21" (see midi.py)

    @classmethod
    def from_dict(cls, d: dict) -> "Sound":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


SETTINGS_REV = 1


@dataclass
class Settings:
    play_mode: str = "overlap"
    master_volume: float = 1.0
    max_voices: int = 32
    output_device: str | None = None  # None = system default
    monitor_device: str | None = None  # optional second output (e.g. your headphones)
    monitor_volume: float = 1.0  # headphones: "Also play on" / Linux virtual mic "hear sounds"
    windows_audio: str = "wasapi"  # Windows audio system: "wasapi" (less delay) or "mme"
    stop_all_hotkey: str = ""
    update_mode: str = "ask"  # at startup: "ask", "auto" (install and restart) or "off"
    update_ytdlp: bool = True  # upgrade yt-dlp in the background once a day
    last_ytdlp_update: float = 0.0  # unix time
    audio_buffer: str = "normal"  # small / normal / large, see audio.BUFFER_SIZES
    virtual_mic: bool = False  # Linux: create "Slamdeck-Microphone"
    virtual_mic_source: str | None = "default"  # real mic mixed in: name, "default" or None
    virtual_mic_hear: bool = True  # also play the sounds on your headphones
    show_thumbnails: bool = False  # video thumbnails in YouTube search results
    cookies_browser: str = ""  # browser whose YouTube sign-in yt-dlp uses ("" = none)
    fade_all_hotkey: str = ""
    fade_seconds: float = 1.0  # how long "Fade out all" takes
    next_page_hotkey: str = ""
    prev_page_hotkey: str = ""
    ptt_enabled: bool = False  # hold a push-to-talk key while sounds play
    ptt_key: str = ""  # combo string, e.g. "v" or "ctrl+kp_0"
    ptt_release_delay: float = 0.3  # seconds to keep holding after the last sound ends
    close_to_tray: bool = False  # closing the window keeps Slamdeck running in the tray
    mic_passthrough_device: str | None = None  # input device mixed into the output, None = off
    random_hotkey: str = ""
    queue_hotkey: str = ""
    normalize: bool = False  # even out loud and quiet sounds
    theme: str = "system"
    tile_size: str = "medium"
    remote_enabled: bool = False  # phone remote web page
    remote_port: int = 8765
    remote_token: str = ""  # secret in the remote's link; made when first enabled
    midi_enabled: bool = False
    midi_port: str | None = None  # None = listen to every MIDI input
    backup_keep: int = 14  # daily library backups to keep
    deps_dont_ask: bool = False  # stop offering to install optional tools (Linux) / VB-CABLE (Windows)
    cable_configured: bool = False  # Windows: settings were pointed at VB-CABLE once it appeared
    settings_rev: int = 0  # bumped when a saved default needs migrating (see from_dict)
    menu_asked: bool = False  # AppImage: we've offered to add it to the app menu

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        d = dict(d)
        if "update_mode" not in d and d.get("check_updates") is False:  # older setting
            d["update_mode"] = "off"
        if d.get("settings_rev", 0) < 1:
            # Close-to-tray used to be on by default; saved files from then hold that
            # default rather than a choice, so start them with it off like new installs.
            d["close_to_tray"] = False
        d["settings_rev"] = SETTINGS_REV
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in d.items() if k in known})
        if s.play_mode not in PLAY_MODES:
            s.play_mode = "overlap"
        if s.update_mode not in UPDATE_MODES:
            s.update_mode = "ask"
        if s.theme not in THEMES:
            s.theme = "system"
        if s.tile_size not in TILE_SIZES:
            s.tile_size = "medium"
        return s


@dataclass
class Library:
    settings: Settings = field(default_factory=Settings)
    sounds: list[Sound] = field(default_factory=list)
    root: Path = field(default_factory=data_dir)
    pages: list[str] = field(default_factory=lambda: [DEFAULT_PAGE])
    recent: list[str] = field(default_factory=list)  # sound ids, most recent first

    @property
    def sounds_dir(self) -> Path:
        return self.root / "sounds"

    @property
    def path(self) -> Path:
        return self.root / "library.json"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"  # decoded sounds, see media.decode_cached

    def sound_path(self, sound: Sound) -> Path:
        return self.sounds_dir / sound.file

    def get(self, sound_id: str) -> Sound | None:
        return next((s for s in self.sounds if s.id == sound_id), None)

    def find_hotkey_owner(self, combo: str, ignore_id: str | None = None) -> str | None:
        """Name of whatever already uses this combo, or None."""
        if not combo:
            return None
        for bid, (attr, label) in APP_HOTKEYS.items():
            if getattr(self.settings, attr) == combo and ignore_id != bid:
                return label
        for s in self.sounds:
            if s.hotkey == combo and s.id != ignore_id:
                return s.name
        return None

    @classmethod
    def load(cls, root: Path | None = None) -> "Library":
        lib = cls(root=root or data_dir())
        raw = lib._read_saved()
        if raw is not None:
            lib.settings = Settings.from_dict(raw.get("settings", {}))
            lib.sounds = [Sound.from_dict(d) for d in raw.get("sounds", [])]
            lib.pages = [p for p in raw.get("pages", []) if isinstance(p, str)]
            lib.recent = [r for r in raw.get("recent", []) if isinstance(r, str)]
        lib.fix_pages()
        return lib

    @property
    def backup_path(self) -> Path:
        return self.root / "library.json.bak"

    def _read_saved(self) -> dict | None:
        """The saved library, falling back to library.json.bak and then the newest
        daily backup if the main file is empty or damaged (e.g. the PC lost power
        mid-save). A damaged file is renamed aside, so nothing is lost for good."""
        if not self.path.exists() and not self.backup_path.exists():
            return None
        daily = sorted((self.root / "backups").glob("library-*.json"), reverse=True)
        for path in (self.path, self.backup_path, *daily):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(raw, dict):
                break
        else:
            raw = None
        if raw is None or path != self.path:
            if self.path.exists():
                bad = self.path.with_name(f"library.json.damaged-{int(time.time())}")
                try:
                    os.replace(self.path, bad)
                except OSError:
                    pass
                print(f"Slamdeck: {self.path} was unreadable; moved it to {bad.name}",
                      file=sys.stderr)
        return raw

    def fix_pages(self) -> None:
        """At least one page, no duplicates, and every sound on an existing page."""
        pages = []
        for p in self.pages:
            if p and p not in pages:
                pages.append(p)
        for s in self.sounds:
            if not s.page:
                s.page = pages[0] if pages else DEFAULT_PAGE
            if s.page not in pages:
                pages.append(s.page)
        self.pages = pages or [DEFAULT_PAGE]

    def add_recent(self, sound_id: str) -> None:
        if sound_id in self.recent:
            self.recent.remove(sound_id)
        self.recent.insert(0, sound_id)
        del self.recent[RECENT_LIMIT:]

    def recent_sounds(self) -> list[Sound]:
        by_id = {s.id: s for s in self.sounds}
        return [by_id[r] for r in self.recent if r in by_id]

    def favorite_sounds(self) -> list[Sound]:
        return [s for s in self.sounds if s.favorite]

    def page_sounds(self, page: str) -> list[Sound]:
        return [s for s in self.sounds if s.page == page]

    def rename_page(self, old: str, new: str) -> None:
        if not new or new in self.pages or old not in self.pages:
            raise ValueError("That page name is empty or already used.")
        self.pages[self.pages.index(old)] = new
        for s in self.sounds:
            if s.page == old:
                s.page = new

    def delete_page(self, page: str) -> list[Sound]:
        """Remove a page; returns its sounds (the caller deletes or moves them)."""
        if len(self.pages) <= 1:
            raise ValueError("The last page can't be deleted.")
        self.pages.remove(page)
        return [s for s in self.sounds if s.page == page]

    def reorder_page(self, page: str, ids: list[str]) -> None:
        """Put the sounds of `page` in the order of `ids`, leaving other pages alone."""
        rank = {sid: i for i, sid in enumerate(ids)}
        on_page = sorted((s for s in self.sounds if s.page == page),
                         key=lambda s: rank.get(s.id, len(rank)))
        it = iter(on_page)
        self.sounds = [next(it) if s.page == page else s for s in self.sounds]

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "settings": asdict(self.settings),
            "pages": self.pages,
            "recent": self.recent,
            "sounds": [asdict(s) for s in self.sounds],
        }
        text = json.dumps(data, indent=2)
        for path in (self.path, self.backup_path):
            _write_atomic(path, text)


def _write_atomic(path: Path, text: str) -> None:
    """Write via a temp file flushed to disk, so a crash or power cut leaves
    either the old file or the new one, never an empty one."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

"""Persistent settings and the sound library, stored as JSON in the user's data folder."""

from __future__ import annotations

import json
import os
import sys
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

    @classmethod
    def from_dict(cls, d: dict) -> "Sound":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class Settings:
    play_mode: str = "overlap"
    master_volume: float = 1.0
    max_voices: int = 32
    output_device: str | None = None  # None = system default
    monitor_device: str | None = None  # optional second output (e.g. your headphones)
    stop_all_hotkey: str = ""
    update_mode: str = "ask"  # at startup: "ask", "auto" (install and restart) or "off"
    update_ytdlp: bool = True  # upgrade yt-dlp in the background once a day
    last_ytdlp_update: float = 0.0  # unix time
    audio_buffer: str = "normal"  # small / normal / large, see audio.BUFFER_SIZES
    virtual_mic: bool = False  # Linux: create "Slamdeck-Microphone"
    virtual_mic_source: str | None = "default"  # real mic mixed in: name, "default" or None
    virtual_mic_hear: bool = True  # also play the sounds on your headphones
    show_thumbnails: bool = False  # video thumbnails in YouTube search results

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        d = dict(d)
        if "update_mode" not in d and d.get("check_updates") is False:  # older setting
            d["update_mode"] = "off"
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in d.items() if k in known})
        if s.play_mode not in PLAY_MODES:
            s.play_mode = "overlap"
        if s.update_mode not in UPDATE_MODES:
            s.update_mode = "ask"
        return s


@dataclass
class Library:
    settings: Settings = field(default_factory=Settings)
    sounds: list[Sound] = field(default_factory=list)
    root: Path = field(default_factory=data_dir)

    @property
    def sounds_dir(self) -> Path:
        return self.root / "sounds"

    @property
    def path(self) -> Path:
        return self.root / "library.json"

    def sound_path(self, sound: Sound) -> Path:
        return self.sounds_dir / sound.file

    def get(self, sound_id: str) -> Sound | None:
        return next((s for s in self.sounds if s.id == sound_id), None)

    def find_hotkey_owner(self, combo: str, ignore_id: str | None = None) -> str | None:
        """Name of whatever already uses this combo, or None."""
        if not combo:
            return None
        if self.settings.stop_all_hotkey == combo and ignore_id != "__stop_all__":
            return "Stop all"
        for s in self.sounds:
            if s.hotkey == combo and s.id != ignore_id:
                return s.name
        return None

    @classmethod
    def load(cls, root: Path | None = None) -> "Library":
        lib = cls(root=root or data_dir())
        if lib.path.exists():
            raw = json.loads(lib.path.read_text(encoding="utf-8"))
            lib.settings = Settings.from_dict(raw.get("settings", {}))
            lib.sounds = [Sound.from_dict(d) for d in raw.get("sounds", [])]
        return lib

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "settings": asdict(self.settings),
            "sounds": [asdict(s) for s in self.sounds],
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

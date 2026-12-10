"""Main window: a grid of sound tiles plus the toolbar."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog, QInputDialog, QListView, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QToolBar,
)

from slamdeck.audio import AudioEngine
from slamdeck.config import Library, Sound
from slamdeck.hotkeys import HotkeyManager, display_combo
from slamdeck.media import decode, trim
from slamdeck.ui.dialogs import SettingsDialog, SoundDialog
from slamdeck.ui.youtube import YouTubeDialog

STOP_ALL_ID = "__stop_all__"
AUDIO_FILTER = "Audio/video (*.mp3 *.wav *.ogg *.opus *.flac *.m4a *.aac *.webm *.mp4 *.mkv);;All files (*)"


class MainWindow(QMainWindow):
    def __init__(self, library: Library, engine: AudioEngine, hotkeys: HotkeyManager):
        super().__init__()
        self.setWindowTitle("Slamdeck")
        self.resize(900, 600)
        self.library = library
        self.engine = engine
        self.hotkeys = hotkeys
        self._full: dict[str, object] = {}  # sound id -> full decoded clip
        self._clips: dict[str, object] = {}  # sound id -> trimmed clip, ready to play

        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setGridSize(QSize(170, 80))
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.setSpacing(6)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.itemClicked.connect(lambda item: self.trigger(item.data(Qt.UserRole)))
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.setCentralWidget(self.grid)

        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)
        for text, slot, shortcut in (
            ("Search YouTube", self.add_from_youtube, "Ctrl+Y"),
            ("Import file", self.import_file, "Ctrl+O"),
            ("Stop all", self.engine.stop, "Esc"),
            ("Options", self.open_options, "Ctrl+,"),
        ):
            act = QAction(text, self)
            act.setShortcut(QKeySequence(shortcut))
            act.triggered.connect(lambda _=False, f=slot: f())
            tb.addAction(act)

        hotkeys.triggered.connect(self._on_hotkey)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._highlight_playing)
        self._timer.start(100)
        self._playing_shown: set[str] = set()

        self._load_all()
        self.refresh()
        self.apply_settings()
        if hotkeys.error:
            self.statusBar().showMessage(f"Global hotkeys unavailable: {hotkeys.error}")

    # ---- library / audio -------------------------------------------------
    def _load_all(self) -> None:
        failed = []
        for s in self.library.sounds:
            try:
                self._cache(s)
            except Exception as exc:
                failed.append(f"{s.name}: {exc}")
        if failed:
            QMessageBox.warning(self, "Some sounds could not be loaded", "\n".join(failed))

    def _cache(self, sound: Sound, reload: bool = False) -> None:
        if reload or sound.id not in self._full:
            self._full[sound.id] = decode(self.library.sound_path(sound))
        self._clips[sound.id] = trim(self._full[sound.id], sound.start, sound.end)

    def trigger(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        clip = self._clips.get(sound_id)
        if sound is None or clip is None:
            return
        self.engine.play(sound_id, clip, sound.volume, self.library.settings.play_mode)

    def _on_hotkey(self, binding_id: str) -> None:
        if binding_id == STOP_ALL_ID:
            self.engine.stop()
        else:
            self.trigger(binding_id)

    def apply_settings(self) -> None:
        s = self.library.settings
        devices = [s.output_device]
        if s.monitor_device:
            devices.append(s.monitor_device)
        self.engine.configure(devices, s.max_voices, s.master_volume)
        if self.engine.errors:
            self.statusBar().showMessage(" | ".join(self.engine.errors))
        self.update_bindings()

    def update_bindings(self) -> None:
        bindings = {s.id: s.hotkey for s in self.library.sounds}
        bindings[STOP_ALL_ID] = self.library.settings.stop_all_hotkey
        self.hotkeys.set_bindings(bindings)

    def save(self) -> None:
        self.library.save()
        self.update_bindings()

    # ---- grid ---------------------------------------------------------------
    def refresh(self) -> None:
        self.grid.clear()
        for s in self.library.sounds:
            text = s.name if not s.hotkey else f"{s.name}\n[{display_combo(s.hotkey)}]"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, s.id)
            item.setTextAlignment(Qt.AlignCenter)
            item.setSizeHint(QSize(160, 70))
            item.setToolTip(s.name)
            self.grid.addItem(item)
        self._playing_shown = set()

    def _highlight_playing(self) -> None:
        playing = self.engine.playing_keys()
        if playing == self._playing_shown:
            return
        self._playing_shown = playing
        for i in range(self.grid.count()):
            item = self.grid.item(i)
            on = item.data(Qt.UserRole) in playing
            item.setBackground(QBrush(QColor("#2e7d32")) if on else QBrush())

    def _context_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        menu = QMenu(self)
        if item is not None:
            sid = item.data(Qt.UserRole)
            menu.addAction("Play", lambda: self.trigger(sid))
            menu.addAction("Stop", lambda: self.engine.stop(sid))
            menu.addSeparator()
            menu.addAction("Edit (trim, hotkey, volume)…", lambda: self.edit_sound(sid))
            menu.addAction("Rename…", lambda: self.rename_sound(sid))
            menu.addAction("Delete", lambda: self.delete_sound(sid))
        else:
            menu.addAction("Search YouTube…", self.add_from_youtube)
            menu.addAction("Import file…", self.import_file)
        menu.exec(self.grid.mapToGlobal(pos))

    # ---- actions ------------------------------------------------------------
    def _add(self, file: Path, name: str) -> None:
        sound = Sound(name=name, file=file.name)
        try:
            self._full[sound.id] = decode(file)
        except Exception as exc:
            QMessageBox.critical(self, "Could not read audio", str(exc))
            return
        self.library.sounds.append(sound)
        self._cache(sound)
        self.save()
        self.refresh()
        self.edit_sound(sound.id)

    def add_from_youtube(self) -> None:
        dlg = YouTubeDialog(self.library, self)
        if dlg.exec() and dlg.result_path:
            self._add(Path(dlg.result_path), dlg.result_title)

    def import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import sound", "", AUDIO_FILTER)
        if not path:
            return
        src = Path(path)
        self.library.sounds_dir.mkdir(parents=True, exist_ok=True)
        dest = self.library.sounds_dir / src.name
        n = 1
        while dest.exists():
            dest = self.library.sounds_dir / f"{src.stem} ({n}){src.suffix}"
            n += 1
        shutil.copy2(src, dest)
        self._add(dest, src.stem)

    def edit_sound(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        if sound is None or sound_id not in self._full:
            return
        dlg = SoundDialog(sound, self._full[sound_id], self.library, self.engine, self.hotkeys, self)
        if dlg.exec():
            self._cache(sound)
            self.save()
            self.refresh()

    def rename_sound(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        if sound is None:
            return
        name, ok = QInputDialog.getText(self, "Rename", "Name:", text=sound.name)
        if ok and name.strip():
            sound.name = name.strip()
            self.save()
            self.refresh()

    def delete_sound(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        if sound is None:
            return
        if QMessageBox.question(self, "Delete", f"Delete '{sound.name}'?") != QMessageBox.Yes:
            return
        self.engine.stop(sound_id)
        self.library.sounds.remove(sound)
        self._full.pop(sound_id, None)
        self._clips.pop(sound_id, None)
        # Remove the audio file unless another entry still uses it.
        if not any(s.file == sound.file for s in self.library.sounds):
            self.library.sound_path(sound).unlink(missing_ok=True)
        self.save()
        self.refresh()

    def open_options(self) -> None:
        dlg = SettingsDialog(self.library.settings, self.library, self.hotkeys, self)
        if dlg.exec():
            self.library.save()
            self.apply_settings()

    def closeEvent(self, event) -> None:
        self.hotkeys.stop()
        self.engine.close()
        super().closeEvent(event)

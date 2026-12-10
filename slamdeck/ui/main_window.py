"""Main window: a grid of sound tiles plus the toolbar."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QInputDialog, QListView, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QPushButton, QToolBar,
)

from slamdeck import updater, virtualmic
from slamdeck.tasks import run_in_thread

from slamdeck.audio import AudioEngine
from slamdeck.config import Library, Sound
from slamdeck.hotkeys import HotkeyManager, display_combo
from slamdeck.media import decode, prepare_clip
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

        self._update_info: updater.UpdateInfo | None = None
        self._check_reason = "manual"  # why the running check started: ask / auto / manual
        self._updating = False
        self.update_btn = QPushButton()
        self.update_btn.setStyleSheet("font-weight: bold;")
        self.update_btn.clicked.connect(self.install_update)
        self.update_btn.hide()
        self.statusBar().addPermanentWidget(self.update_btn)

        self.vmic = virtualmic.VirtualMic()
        self._route_attempts = 0
        self._load_all()
        self.refresh()
        self.apply_settings()
        if hotkeys.error:
            self.statusBar().showMessage(f"Global hotkeys unavailable: {hotkeys.error}")
        QTimer.singleShot(1500, self._startup_updates)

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
        self._clips[sound.id] = prepare_clip(self._full[sound.id], sound.start, sound.end)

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
        messages = []
        use_vmic = False
        if virtualmic.available():
            if s.virtual_mic:
                try:
                    self.vmic.setup(s.virtual_mic_source, s.virtual_mic_hear)
                    use_vmic = True
                except virtualmic.VirtualMicError as exc:
                    messages.append(f"Virtual mic failed: {exc}")
            else:
                self.vmic.teardown()  # also clears leftovers from a crash

        # Open our stream straight into the virtual mic's sound sink (or back to normal).
        virtualmic.set_stream_target(virtualmic.FX_SINK if use_vmic else None)
        if use_vmic:
            devices = [None]  # one stream, on the default device, which the target redirects
        else:
            devices = [s.output_device]
            if s.monitor_device:
                devices.append(s.monitor_device)
        self.engine.configure(devices, s.max_voices, s.master_volume, s.audio_buffer)
        messages += self.engine.errors
        if use_vmic:
            self._route_attempts = 0
            self._route_to_vmic()
        self.statusBar().showMessage(" | ".join(messages))
        self.update_bindings()

    def _route_to_vmic(self) -> None:
        """Move our output stream into the virtual mic; it can take a moment to appear."""
        try:
            moved = self.vmic.route_own_streams()
        except virtualmic.VirtualMicError as exc:
            self.statusBar().showMessage(f"Virtual mic: {exc}")
            return
        if moved:
            self.statusBar().showMessage(f"Virtual mic on: pick “{virtualmic.MIC_LABEL}” in Discord.", 8000)
        elif self._route_attempts < 10:
            self._route_attempts += 1
            QTimer.singleShot(200, self._route_to_vmic)
        else:
            self.statusBar().showMessage("Virtual mic: couldn't find Slamdeck's audio stream to route.")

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
        dlg = SettingsDialog(self.library.settings, self.library, self.hotkeys, self,
                             on_check_updates=self.check_for_updates)
        if dlg.exec():
            self.library.save()
            self.apply_settings()

    # ---- updates --------------------------------------------------------------
    # Results come back through bound methods of this window so they run on the UI thread.
    def _startup_updates(self) -> None:
        s = self.library.settings
        if s.update_mode in ("ask", "auto") and updater.is_git_checkout():
            self._check_reason = s.update_mode
            self._start_check()
        if s.update_ytdlp and time.time() - s.last_ytdlp_update > 24 * 3600:
            worker = run_in_thread(updater.update_ytdlp, self)
            worker.finished.connect(self._on_ytdlp_updated)
            worker.failed.connect(self._on_ytdlp_failed)

    def check_for_updates(self) -> None:
        """'Check now' in Options: always reports the result."""
        self._check_reason = "manual"
        self._start_check()

    def _start_check(self) -> None:
        worker = run_in_thread(updater.check, self)
        worker.finished.connect(self._on_update_info)
        worker.failed.connect(self._on_check_failed)

    def _on_update_info(self, info: updater.UpdateInfo) -> None:
        self._update_info = info
        if info.behind:
            self.update_btn.setText(f"Update available ({info.behind} new)")
            self.update_btn.show()
            if self._check_reason == "auto":
                self.install_update(ask=False)
            else:  # "ask" at startup, or "Check now"
                self.install_update()
        else:
            self.update_btn.hide()
            if self._check_reason == "manual":
                QMessageBox.information(self, "Updates", "Slamdeck is up to date.")

    def _on_check_failed(self, msg: str) -> None:
        if self._check_reason == "manual":
            QMessageBox.warning(self, "Couldn't check for updates", msg)
        else:
            self.statusBar().showMessage(f"Update check failed: {msg}", 10000)

    def install_update(self, ask: bool = True) -> None:
        info = self._update_info
        if info is None or not info.behind or self._updating:
            return
        if not ask:
            self.statusBar().showMessage("Installing an update; Slamdeck will restart…")
            self._run_update(info)
            return
        changes = "\n".join(f"• {c}" for c in info.commits[:15])
        if len(info.commits) > 15:
            changes += f"\n… and {len(info.commits) - 15} more"
        answer = QMessageBox.question(
            self, "Update Slamdeck",
            f"A new version is available. What's new:\n\n{changes}\n\n"
            "Install it now? Slamdeck will restart.",
        )
        if answer != QMessageBox.Yes:
            return
        self._run_update(info)

    def _run_update(self, info: updater.UpdateInfo) -> None:
        self._updating = True
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Updating…")
        deps = info.deps_changed
        worker = run_in_thread(lambda: updater.apply(install_deps=deps), self)
        worker.finished.connect(self._on_update_applied)
        worker.failed.connect(self._on_update_failed)

    def _on_update_applied(self, _result) -> None:
        self.library.save()
        updater.restart()
        self.close()
        QApplication.quit()

    def _on_update_failed(self, msg: str) -> None:
        self._updating = False
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Update failed - retry")
        if self._check_reason == "auto":
            self.statusBar().showMessage(f"Automatic update failed: {msg}", 15000)
        else:
            QMessageBox.warning(self, "Update failed", msg)

    def _on_ytdlp_updated(self, versions) -> None:
        old, new = versions
        self.library.settings.last_ytdlp_update = time.time()
        self.library.save()
        if old != new:
            self.statusBar().showMessage(f"YouTube downloader updated ({old} → {new}).", 10000)

    def _on_ytdlp_failed(self, msg: str) -> None:
        self.statusBar().showMessage(f"Couldn't update the YouTube downloader: {msg}", 10000)

    def closeEvent(self, event) -> None:
        self.hotkeys.stop()
        self.engine.close()
        if self.vmic.active:
            self.vmic.teardown()
        super().closeEvent(event)

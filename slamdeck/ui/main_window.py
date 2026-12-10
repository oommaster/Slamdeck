"""Main window: pages of sound tiles, the toolbar, and the tray icon."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QFileDialog, QHBoxLayout, QInputDialog, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QPushButton, QStyle, QSystemTrayIcon, QTabBar,
    QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from slamdeck import updater, virtualmic
from slamdeck.audio import AudioEngine
from slamdeck.boardio import BOARD_EXT, export_board, import_board, unique_path
from slamdeck.config import APP_HOTKEYS, Library, Sound
from slamdeck.hotkeys import HotkeyManager, PushToTalk
from slamdeck.media import decode, prepare_clip
from slamdeck.tasks import run_in_thread
from slamdeck.ui.dialogs import SettingsDialog, SoundDialog
from slamdeck.ui.grid import TILE_COLORS, SoundGrid
from slamdeck.ui.record import RecordDialog
from slamdeck.ui.youtube import YouTubeDialog

AUDIO_FILTER = ("Audio/video (*.mp3 *.wav *.ogg *.opus *.flac *.m4a *.aac *.webm *.mp4 *.mkv);;"
                "All files (*)")
BOARD_FILTER = f"Slamdeck board (*{BOARD_EXT})"


class MainWindow(QMainWindow):
    def __init__(self, library: Library, engine: AudioEngine, hotkeys: HotkeyManager):
        super().__init__()
        self.setWindowTitle("Slamdeck")
        self.resize(940, 620)
        self.library = library
        self.engine = engine
        self.hotkeys = hotkeys
        self.ptt = PushToTalk(hotkeys)
        self._full: dict[str, object] = {}  # sound id -> full decoded clip
        self._clips: dict[str, object] = {}  # sound id -> prepared clip, ready to play
        self._page = library.pages[0]
        self._quitting = False
        self._told_about_tray = False

        # Page tabs and search box above the grid.
        self.tabs = QTabBar()
        self.tabs.setMovable(True)
        self.tabs.setExpanding(False)
        self.tabs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabMoved.connect(self._on_tab_moved)
        self.tabs.customContextMenuRequested.connect(self._tab_menu)
        self.tabs.tabBarDoubleClicked.connect(lambda i: self.rename_page(i))
        add_page = QToolButton()
        add_page.setText("+")
        add_page.setToolTip("New page")
        add_page.clicked.connect(lambda: self.new_page())
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search all sounds…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(lambda _t: self.refresh())

        self.grid = SoundGrid()
        self.grid.itemClicked.connect(lambda item: self.trigger(item.data(Qt.UserRole)))
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.grid.filesDropped.connect(self.import_paths)
        self.grid.linkDropped.connect(self.add_from_youtube)
        self.grid.reordered.connect(self._on_reordered)

        top = QHBoxLayout()
        top.addWidget(self.tabs)
        top.addWidget(add_page)
        top.addStretch(1)
        top.addWidget(self.search)
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.addLayout(top)
        lay.addWidget(self.grid, 1)
        self.setCentralWidget(central)

        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)
        for text, slot, shortcut in (
            ("Search YouTube", self.add_from_youtube, "Ctrl+Y"),
            ("Import file", self.import_file, "Ctrl+O"),
            ("Record", self.record, "Ctrl+R"),
            ("Stop all", self.engine.stop, "Esc"),
            ("Fade out", self.fade_all, "Shift+Esc"),
        ):
            act = QAction(text, self)
            act.setShortcut(QKeySequence(shortcut))
            act.triggered.connect(lambda _=False, f=slot: f())
            tb.addAction(act)
        board_btn = QToolButton()
        board_btn.setText("Board")
        board_btn.setPopupMode(QToolButton.InstantPopup)
        board_menu = QMenu(board_btn)
        board_menu.addAction("Import board…", lambda: self.import_board_file())
        board_menu.addAction("Export this page…", lambda: self.export_board_file([self._page]))
        board_menu.addAction("Export all pages…", lambda: self.export_board_file(None))
        board_btn.setMenu(board_menu)
        tb.addWidget(board_btn)
        options = QAction("Options", self)
        options.setShortcut(QKeySequence("Ctrl+,"))
        options.triggered.connect(self.open_options)
        tb.addAction(options)
        find = QAction(self)
        find.setShortcut(QKeySequence("Ctrl+F"))
        find.triggered.connect(lambda: self.search.setFocus())
        self.addAction(find)

        hotkeys.triggered.connect(self._on_hotkey)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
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

        self._setup_tray()
        self.vmic = virtualmic.VirtualMic()
        self._route_attempts = 0
        self._load_all()
        self._fill_tabs()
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
        full = self._full[sound.id]
        try:
            clip = prepare_clip(full, sound.start, sound.end, sound.fade_in, sound.fade_out,
                                sound.effects)
        except Exception as exc:  # effects failed: still play it, without them
            clip = prepare_clip(full, sound.start, sound.end, sound.fade_in, sound.fade_out)
            self.statusBar().showMessage(f"Effects failed for {sound.name}: {exc}", 10000)
        self._clips[sound.id] = clip

    def trigger(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        clip = self._clips.get(sound_id)
        if sound is None or clip is None:
            return
        self.engine.play(sound_id, clip, sound.volume, self.library.settings.play_mode,
                         loop=sound.loop)

    def fade_all(self) -> None:
        self.engine.fade_out(self.library.settings.fade_seconds)

    def _on_hotkey(self, binding_id: str) -> None:
        if binding_id == "__stop_all__":
            self.engine.stop()
        elif binding_id == "__fade_all__":
            self.fade_all()
        elif binding_id == "__next_page__":
            self.switch_page(+1)
        elif binding_id == "__prev_page__":
            self.switch_page(-1)
        else:
            self.trigger(binding_id)

    def _tick(self) -> None:
        playing = self.engine.playing_keys()
        if playing != self._playing_shown:
            self._playing_shown = playing
            self.grid.show_playing(playing)
        self.ptt.update(bool(playing), time.monotonic())
        if self.ptt.error:
            self.statusBar().showMessage(f"Push-to-talk: {self.ptt.error}", 10000)
            self.ptt.error = None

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
        mic = None if use_vmic else s.mic_passthrough_device
        self.engine.configure(devices, s.max_voices, s.master_volume, s.audio_buffer, mic)
        messages += self.engine.errors
        self.ptt.configure(s.ptt_key if s.ptt_enabled else "", s.ptt_release_delay)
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
        for bid, (attr, _label) in APP_HOTKEYS.items():
            bindings[bid] = getattr(self.library.settings, attr)
        self.hotkeys.set_bindings(bindings)

    def save(self) -> None:
        self.library.save()
        self.update_bindings()

    # ---- pages ----------------------------------------------------------------
    def _fill_tabs(self) -> None:
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        for p in self.library.pages:
            self.tabs.addTab(p)
        if self._page not in self.library.pages:
            self._page = self.library.pages[0]
        self.tabs.setCurrentIndex(self.library.pages.index(self._page))
        self.tabs.blockSignals(False)

    def _on_tab_changed(self, index: int) -> None:
        if 0 <= index < len(self.library.pages):
            self._page = self.library.pages[index]
            if self.search.text():
                self.search.clear()  # also refreshes
            else:
                self.refresh()

    def _on_tab_moved(self, src: int, dst: int) -> None:
        pages = self.library.pages
        pages.insert(dst, pages.pop(src))
        self.library.save()

    def switch_page(self, step: int) -> None:
        n = len(self.library.pages)
        self.tabs.setCurrentIndex((self.library.pages.index(self._page) + step) % n)

    def _tab_menu(self, pos) -> None:
        index = self.tabs.tabAt(pos)
        menu = QMenu(self)
        if index >= 0:
            menu.addAction("Rename…", lambda: self.rename_page(index))
            menu.addAction("Delete…", lambda: self.delete_page(index))
            menu.addAction("Export this page…",
                           lambda: self.export_board_file([self.library.pages[index]]))
            menu.addSeparator()
        menu.addAction("New page…", lambda: self.new_page())
        menu.exec(self.tabs.mapToGlobal(pos))

    def _ask_page_name(self, title: str, text: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, "Page name:", text=text)
        name = name.strip()[:40]
        if not ok or not name:
            return None
        if name in self.library.pages and name != text:
            QMessageBox.warning(self, title, f"There's already a page called '{name}'.")
            return None
        return name

    def new_page(self) -> str | None:
        name = self._ask_page_name("New page")
        if name:
            self.library.pages.append(name)
            self._page = name
            self.library.save()
            self._fill_tabs()
            self.refresh()
        return name

    def rename_page(self, index: int) -> None:
        if not 0 <= index < len(self.library.pages):
            return
        old = self.library.pages[index]
        new = self._ask_page_name("Rename page", old)
        if new and new != old:
            self.library.rename_page(old, new)
            if self._page == old:
                self._page = new
            self.library.save()
            self._fill_tabs()
            self.refresh()

    def delete_page(self, index: int) -> None:
        pages = self.library.pages
        if len(pages) <= 1:
            QMessageBox.information(self, "Delete page", "The last page can't be deleted.")
            return
        page = pages[index]
        sounds = self.library.page_sounds(page)
        other = pages[1] if index == 0 else pages[0]
        if sounds:
            box = QMessageBox(self)
            box.setWindowTitle("Delete page")
            box.setText(f"'{page}' has {len(sounds)} sound(s). What should happen to them?")
            move = box.addButton(f"Move them to '{other}'", QMessageBox.AcceptRole)
            delete = box.addButton("Delete them", QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is move:
                for s in sounds:
                    s.page = other
            elif box.clickedButton() is delete:
                for s in sounds:
                    self._remove_sound(s)
            else:
                return
        elif QMessageBox.question(self, "Delete page", f"Delete the page '{page}'?") != QMessageBox.Yes:
            return
        self.library.delete_page(page)
        if self._page == page:
            self._page = other
        self.save()
        self._fill_tabs()
        self.refresh()

    # ---- grid ---------------------------------------------------------------
    def refresh(self) -> None:
        query = self.search.text().strip().lower()
        if query:
            sounds = [s for s in self.library.sounds if query in s.name.lower()]
            self.grid.fill(sounds, show_page=len(self.library.pages) > 1)
            self.grid.set_reorderable(False)  # order is the page's, not the search's
        else:
            self.grid.fill(self.library.page_sounds(self._page))
            self.grid.set_reorderable(True)
        self._playing_shown = set()

    def _on_reordered(self, ids: list) -> None:
        if not self.search.text():
            self.library.reorder_page(self._page, ids)
            self.library.save()

    def _context_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        menu = QMenu(self)
        if item is None:
            menu.addAction("Search YouTube…", lambda: self.add_from_youtube())
            menu.addAction("Import file…", lambda: self.import_file())
            menu.addAction("Record…", lambda: self.record())
            menu.exec(self.grid.mapToGlobal(pos))
            return
        sid = item.data(Qt.UserRole)
        sound = self.library.get(sid)
        if sound is None:
            return
        menu.addAction("Play", lambda: self.trigger(sid))
        menu.addAction("Stop", lambda: self.engine.stop(sid))
        menu.addAction("Fade out", lambda: self.engine.fade_out(self.library.settings.fade_seconds, sid))
        menu.addSeparator()
        menu.addAction("Edit (trim, effects, hotkey)…", lambda: self.edit_sound(sid))
        menu.addAction("Rename…", lambda: self.rename_sound(sid))
        loop = menu.addAction("Loop")
        loop.setCheckable(True)
        loop.setChecked(sound.loop)
        loop.toggled.connect(lambda on: self._set_loop(sid, on))
        menu.addAction("Emoji…", lambda: self.set_emoji(sid))
        colors = menu.addMenu("Colour")
        for name, hexcode in TILE_COLORS.items():
            colors.addAction(name, lambda h=hexcode: self.set_color(sid, h))
        colors.addSeparator()
        colors.addAction("Custom…", lambda: self.set_color(sid, None))
        colors.addAction("No colour", lambda: self.set_color(sid, ""))
        move = menu.addMenu("Move to page")
        for p in self.library.pages:
            if p != sound.page:
                move.addAction(p, lambda p=p: self.move_sound(sid, p))
        move.addSeparator()
        move.addAction("New page…", lambda: self.move_sound(sid, None))
        menu.addSeparator()
        menu.addAction("Delete", lambda: self.delete_sound(sid))
        menu.exec(self.grid.mapToGlobal(pos))

    def _set_loop(self, sound_id: str, on: bool) -> None:
        sound = self.library.get(sound_id)
        if sound:
            sound.loop = on
            if not on:
                self.engine.stop(sound_id)
            self.save()
            self.refresh()

    def set_emoji(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        if sound is None:
            return
        text, ok = QInputDialog.getText(
            self, "Emoji", "Emoji or symbol shown on the tile (empty for none):\n"
            "Tip: Win + . on Windows, Ctrl + . or your emoji picker on Linux.", text=sound.emoji)
        if ok:
            sound.emoji = text.strip()[:8]
            self.save()
            self.refresh()

    def set_color(self, sound_id: str, color: str | None) -> None:
        sound = self.library.get(sound_id)
        if sound is None:
            return
        if color is None:
            picked = QColorDialog.getColor(QColor(sound.color or "#1565c0"), self, "Tile colour")
            if not picked.isValid():
                return
            color = picked.name()
        sound.color = color
        self.save()
        self.refresh()

    def move_sound(self, sound_id: str, page: str | None) -> None:
        sound = self.library.get(sound_id)
        if sound is None:
            return
        if page is None:
            page = self._ask_page_name("New page")
            if not page:
                return
            self.library.pages.append(page)
            self._fill_tabs()
        sound.page = page
        # Put it at the end of its new page.
        self.library.sounds.remove(sound)
        self.library.sounds.append(sound)
        self.save()
        self.refresh()

    # ---- adding sounds ----------------------------------------------------------
    def _add(self, file: Path, name: str, edit: bool = True) -> Sound | None:
        sound = Sound(name=name, file=file.name, page=self._page)
        try:
            self._full[sound.id] = decode(file)
        except Exception as exc:
            QMessageBox.critical(self, "Could not read audio", f"{file.name}: {exc}")
            return None
        self.library.sounds.append(sound)
        self._cache(sound)
        self.save()
        self.refresh()
        if edit:
            self.edit_sound(sound.id)
        return sound

    def add_from_youtube(self, link: str = "") -> None:
        dlg = YouTubeDialog(self.library, self, initial_query=link)
        if dlg.exec() and dlg.result_path:
            self._add(Path(dlg.result_path), dlg.result_title)

    def import_file(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import sounds", "", f"{AUDIO_FILTER};;{BOARD_FILTER}")
        if paths:
            self.import_paths(paths)

    def import_paths(self, paths: list) -> None:
        """Add audio files (copied into the library) or import .slamdeck boards."""
        audio = [Path(p) for p in paths if not str(p).endswith(BOARD_EXT)]
        for p in paths:
            if str(p).endswith(BOARD_EXT):
                self.import_board_file(Path(p))
        self.library.sounds_dir.mkdir(parents=True, exist_ok=True)
        for src in audio:
            if not src.is_file():
                continue
            dest = unique_path(self.library.sounds_dir, src.name)
            shutil.copy2(src, dest)
            if self._add(dest, src.stem, edit=len(audio) == 1) is None:
                dest.unlink(missing_ok=True)

    def record(self) -> None:
        dlg = RecordDialog(self.library, self)
        if dlg.exec() and dlg.result_path:
            self._add(dlg.result_path, dlg.result_name)

    # ---- boards -------------------------------------------------------------------
    def export_board_file(self, pages: list[str] | None) -> None:
        default = (pages[0] if pages and len(pages) == 1 else "Slamdeck board") + BOARD_EXT
        path, _ = QFileDialog.getSaveFileName(self, "Export board", default, BOARD_FILTER)
        if not path:
            return
        if not path.endswith(BOARD_EXT):
            path += BOARD_EXT
        try:
            count = export_board(self.library, Path(path), pages)
        except Exception as exc:
            QMessageBox.critical(self, "Export failed", str(exc))
            return
        self.statusBar().showMessage(f"Exported {count} sound(s) to {path}", 10000)

    def import_board_file(self, path: Path | None = None) -> None:
        if path is None:
            chosen, _ = QFileDialog.getOpenFileName(self, "Import board", "", BOARD_FILTER)
            if not chosen:
                return
            path = Path(chosen)
        before = {s.id for s in self.library.sounds}
        try:
            result = import_board(self.library, path)
        except Exception as exc:
            QMessageBox.critical(self, "Import failed", str(exc))
            return
        for s in [s for s in self.library.sounds if s.id not in before]:
            try:
                self._cache(s)
            except Exception:
                pass  # shows up as a tile that doesn't play; the file may be bad
        self.save()
        self._fill_tabs()
        self.refresh()
        msg = f"Imported {result.added} sound(s) into: {', '.join(result.pages or [])}."
        if result.hotkeys_cleared:
            msg += f"\n{result.hotkeys_cleared} hotkey(s) were already in use, so they were cleared."
        if result.skipped:
            msg += f"\n{result.skipped} sound(s) in the file were missing or invalid and were skipped."
        QMessageBox.information(self, "Board imported", msg)

    # ---- editing ------------------------------------------------------------------
    def edit_sound(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        if sound is None or sound_id not in self._full:
            return
        dlg = SoundDialog(sound, self._full[sound_id], self.library, self.engine, self.hotkeys, self)
        if dlg.exec():
            self.engine.stop(sound_id)  # a running loop would keep the old version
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

    def _remove_sound(self, sound: Sound) -> None:
        self.engine.stop(sound.id)
        self.library.sounds.remove(sound)
        self._full.pop(sound.id, None)
        self._clips.pop(sound.id, None)
        # Remove the audio file unless another entry still uses it.
        if not any(s.file == sound.file for s in self.library.sounds):
            self.library.sound_path(sound).unlink(missing_ok=True)

    def delete_sound(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        if sound is None:
            return
        if QMessageBox.question(self, "Delete", f"Delete '{sound.name}'?") != QMessageBox.Yes:
            return
        self._remove_sound(sound)
        self.save()
        self.refresh()

    def open_options(self) -> None:
        dlg = SettingsDialog(self.library.settings, self.library, self.hotkeys, self,
                             on_check_updates=self.check_for_updates)
        if dlg.exec():
            self.library.save()
            self.apply_settings()

    # ---- tray -----------------------------------------------------------------------
    def _setup_tray(self) -> None:
        icon = self.style().standardIcon(QStyle.SP_MediaVolume)
        self.setWindowIcon(icon)
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Slamdeck")
        menu = QMenu(self)
        menu.addAction("Show Slamdeck", lambda: self._show_window())
        menu.addAction("Stop all", lambda: self.engine.stop())
        menu.addAction("Fade out", lambda: self.fade_all())
        menu.addSeparator()
        menu.addAction("Quit", lambda: self.quit_app())
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self) -> None:
        self._quitting = True
        self.close()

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
        self.quit_app()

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
        if (self.tray is not None and self.library.settings.close_to_tray
                and not self._quitting):
            event.ignore()
            self.hide()
            if not self._told_about_tray:
                self._told_about_tray = True
                self.tray.showMessage("Slamdeck is still running",
                                      "Hotkeys keep working. Quit from this tray icon.",
                                      QSystemTrayIcon.Information, 4000)
            return
        self.ptt.release()
        self.hotkeys.stop()
        self.engine.close()
        if self.vmic.active:
            self.vmic.teardown()
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(event)
        QApplication.quit()

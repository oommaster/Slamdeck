"""Main window: pages of sound tiles, the toolbar, and the tray icon."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QColorDialog, QDockWidget, QFileDialog,
    QHBoxLayout, QInputDialog, QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox,
    QPushButton, QSystemTrayIcon, QTabBar, QToolBar, QToolButton, QVBoxLayout,
    QWidget,
)

from slamdeck import audio, backup, updater, virtualmic
from slamdeck.midi import MidiListener
from slamdeck.playback import Cooldowns, SoundQueue, pick_random
from slamdeck.remote import RemoteServer, local_ip, new_token
from slamdeck.ui.theme import apply_theme
from slamdeck.ui.tts_dialog import TTSDialog
from slamdeck.audio import AudioEngine
from slamdeck.boardio import BOARD_EXT, export_board, import_board, unique_path
from slamdeck.config import APP_HOTKEYS, Library, Sound
from slamdeck.hotkeys import HotkeyManager, PushToTalk
from slamdeck.media import decode, decode_cached, prepare_clip, prune_cache
from slamdeck.tasks import run_in_thread
from slamdeck.ui.dialogs import SettingsDialog, SoundDialog
from slamdeck.ui.grid import TILE_COLORS, SoundGrid
from slamdeck.ui.record import RecordDialog
from slamdeck.ui.widgets import VolumeControl
from slamdeck.ui.youtube import YouTubeDialog

RAPID_INTERVAL_MS = 65  # "Repeat fast": time between replays while the hotkey is held
# Linux/X11 sends a key held down as release+press pairs: wait this long after a release
# before deciding the key really was let go.
RAPID_RELEASE_MS = 90

AUDIO_FILTER = ("Audio/video (*.mp3 *.wav *.ogg *.opus *.flac *.m4a *.aac *.webm *.mp4 *.mkv);;"
                "All files (*)")
BOARD_FILTER = f"Slamdeck board (*{BOARD_EXT})"


class MainWindow(QMainWindow):
    # Phone-remote requests arrive on server threads; this signal hands them to the UI thread.
    remoteAction = Signal(str, str)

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
        self._view = "page"  # page / favorites / recent
        self._last_random: str | None = None
        self.queue = SoundQueue()
        self.cooldowns = Cooldowns()
        self._normalized = library.settings.normalize
        self._save_timer = QTimer(self)  # recent-list saves are batched
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(3000)
        self._save_timer.timeout.connect(self.library.save)
        self.remote = RemoteServer(self.remoteAction.emit)
        self.remoteAction.connect(self._on_remote)
        self.midi = MidiListener(self)
        self.midi.triggered.connect(self._on_midi)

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

        self.view_buttons = QButtonGroup(self)
        self.view_buttons.setExclusive(False)
        views = QHBoxLayout()
        views.setSpacing(2)
        for key, text, tip in (("favorites", "★", "Favourites"), ("recent", "🕘", "Recently played")):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setProperty("view", key)
            self.view_buttons.addButton(b)
            views.addWidget(b)
        self.view_buttons.buttonToggled.connect(self._on_view_toggled)

        top = QHBoxLayout()
        top.addWidget(self.tabs)
        top.addWidget(add_page)
        top.addStretch(1)
        top.addLayout(views)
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
            ("Text to speech", self.text_to_speech, "Ctrl+T"),
            ("Random", lambda: self.play_random(), "Ctrl+Space"),
            ("Stop all", self.stop_all, "Esc"),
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
        board_menu.addSeparator()
        board_menu.addAction("Restore a backup…", lambda: self.restore_backup())
        board_btn.setMenu(board_menu)
        tb.addWidget(board_btn)
        self._setup_queue()
        queue_act = self.queue_dock.toggleViewAction()
        queue_act.setText("Queue")
        tb.addAction(queue_act)
        options = QAction("Options", self)
        options.setShortcut(QKeySequence("Ctrl+,"))
        options.triggered.connect(self.open_options)
        tb.addAction(options)
        self._setup_quick_volume(tb)
        find = QAction(self)
        find.setShortcut(QKeySequence("Ctrl+F"))
        find.triggered.connect(lambda: self.search.setFocus())
        self.addAction(find)

        hotkeys.triggered.connect(self._on_hotkey)
        hotkeys.released.connect(self._on_hotkey_released)
        self._rapid: dict[str, tuple[QTimer, QTimer]] = {}  # sound id -> (repeat, release)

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
        self._run_backups()
        self._load_all()
        self._fill_tabs()
        self.refresh()
        self.apply_settings()
        if hotkeys.error:
            self.statusBar().showMessage(f"Global hotkeys unavailable: {hotkeys.error}")
        QTimer.singleShot(1500, self._startup_updates)
        QTimer.singleShot(800, self._first_run_offers)
        QTimer.singleShot(3000, self._preload_modules)

    # ---- library / audio -------------------------------------------------
    def _load_all(self) -> None:
        """Decode and prepare every sound, several at once (each may start ffmpeg)."""
        import os
        from concurrent.futures import ThreadPoolExecutor

        cache_dir = self.library.cache_dir
        level = self.library.settings.normalize

        def load(sound: Sound):
            try:
                full, key = decode_cached(self.library.sound_path(sound), cache_dir)
                clip, fx_error = self._build_clip(sound, full, level)
                return full, key, clip, fx_error, None
            except Exception as exc:
                return None, None, None, None, exc

        sounds = list(self.library.sounds)
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            results = list(pool.map(load, sounds))
        failed, keys = [], set()
        for sound, (full, key, clip, fx_error, exc) in zip(sounds, results):
            if exc is not None:
                failed.append(f"{sound.name}: {exc}")
                continue
            self._full[sound.id], self._clips[sound.id] = full, clip
            keys.add(key)
            if fx_error:
                self.statusBar().showMessage(f"Effects failed for {sound.name}: {fx_error}", 10000)
        prune_cache(cache_dir, keys)
        if failed:
            QMessageBox.warning(self, "Some sounds could not be loaded", "\n".join(failed))

    @staticmethod
    def _build_clip(sound: Sound, full, level: bool):
        """(clip, effects error or None). Safe to run off the UI thread."""
        try:
            return prepare_clip(full, sound.start, sound.end, sound.fade_in, sound.fade_out,
                                sound.effects, level), None
        except Exception as exc:  # effects failed: still play it, without them
            return prepare_clip(full, sound.start, sound.end, sound.fade_in, sound.fade_out,
                                level=level), exc

    def _cache(self, sound: Sound, reload: bool = False) -> None:
        if reload or sound.id not in self._full:
            self._full[sound.id], _ = decode_cached(self.library.sound_path(sound),
                                                    self.library.cache_dir)
        clip, fx_error = self._build_clip(sound, self._full[sound.id],
                                          self.library.settings.normalize)
        if fx_error:
            self.statusBar().showMessage(f"Effects failed for {sound.name}: {fx_error}", 10000)
        self._clips[sound.id] = clip

    def trigger(self, sound_id: str) -> bool:
        """Play a sound (honouring its cooldown). True if it started or stopped."""
        sound = self.library.get(sound_id)
        clip = self._clips.get(sound_id)
        if sound is None or clip is None:
            return False
        stopping_loop = sound.loop and sound_id in self.engine.playing_keys()
        if not stopping_loop and not self.cooldowns.allow(sound_id, sound.cooldown, time.monotonic()):
            left = self.cooldowns.remaining(sound_id, sound.cooldown, time.monotonic())
            self.statusBar().showMessage(f"{sound.name} is cooling down ({left:.0f} s)", 2000)
            return False
        self.engine.play(sound_id, clip, sound.volume, self.library.settings.play_mode,
                         loop=sound.loop)
        if not stopping_loop:
            self.library.add_recent(sound_id)
            self._save_timer.start()
            if self._view == "recent":
                QTimer.singleShot(0, self.refresh)
        return True

    def play_random(self, page: str | None = None) -> None:
        """A random sound from `page` (default: the sounds being shown)."""
        if page:
            ids = [s.id for s in self.library.page_sounds(page)]
        else:
            ids = self.grid.ids()
        sid = pick_random(ids, self._last_random)
        if sid:
            self._last_random = sid
            self.trigger(sid)

    def stop_all(self) -> None:
        self.queue.stop()
        self.engine.stop()

    def fade_all(self) -> None:
        self.queue.stop()
        self.engine.fade_out(self.library.settings.fade_seconds)

    def _on_hotkey(self, binding_id: str) -> None:
        if binding_id == "__stop_all__":
            self.stop_all()
        elif binding_id == "__fade_all__":
            self.fade_all()
        elif binding_id == "__next_page__":
            self.switch_page(+1)
        elif binding_id == "__prev_page__":
            self.switch_page(-1)
        elif binding_id == "__random__":
            self.play_random(self._page)
        elif binding_id == "__queue__":
            self.toggle_queue()
        else:
            sound = self.library.get(binding_id)
            if sound is not None and sound.rapid and not sound.loop:
                self._start_rapid(binding_id)
            else:
                self.trigger(binding_id)

    # ---- "Repeat fast": replay while the hotkey is held ------------------------------
    def _start_rapid(self, sound_id: str) -> None:
        if sound_id in self._rapid:  # still held (a release+press from key repeat)
            self._rapid[sound_id][1].stop()
            return
        if not self.trigger(sound_id):
            return
        repeat, release = QTimer(self), QTimer(self)
        repeat.setInterval(RAPID_INTERVAL_MS)
        repeat.timeout.connect(lambda: self._rapid_tick(sound_id))
        release.setSingleShot(True)
        release.setInterval(RAPID_RELEASE_MS)
        release.timeout.connect(lambda: self._stop_rapid(sound_id))
        self._rapid[sound_id] = (repeat, release)
        repeat.start()

    def _rapid_tick(self, sound_id: str) -> None:
        sound = self.library.get(sound_id)
        clip = self._clips.get(sound_id)
        if sound is None or clip is None:
            self._stop_rapid(sound_id)
            return
        self.engine.play(sound_id, clip, sound.volume, "restart")

    def _on_hotkey_released(self, binding_id: str) -> None:
        if binding_id in self._rapid:
            self._rapid[binding_id][1].start()

    def _stop_rapid(self, sound_id: str) -> None:
        timers = self._rapid.pop(sound_id, None)
        if timers:
            for t in timers:
                t.stop()
                t.deleteLater()

    def _tick(self) -> None:
        playing = self.engine.playing_keys()
        if playing != self._playing_shown:
            self._playing_shown = playing
            self.grid.show_playing(playing)
        nxt = self.queue.tick(playing)
        while nxt is not None and not self._play_queued(nxt):
            nxt = self.queue.skipped()
        self._show_queue()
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
                    self.vmic.setup(s.virtual_mic_source, s.virtual_mic_hear, s.monitor_volume)
                    use_vmic = True
                except virtualmic.VirtualMicError as exc:
                    messages.append(f"Virtual mic failed: {exc}")
            else:
                self.vmic.teardown()  # also clears leftovers from a crash

        audio.set_windows_api(s.windows_audio)
        # Open our stream straight into the virtual mic's sound sink (or back to normal).
        virtualmic.set_stream_target(virtualmic.FX_SINK if use_vmic else None)
        if use_vmic:
            devices = [None]  # one stream, on the default device, which the target redirects
        else:
            devices = [s.output_device]
            if s.monitor_device:
                devices.append(s.monitor_device)
        mic = None if use_vmic else s.mic_passthrough_device
        self.engine.configure(devices, s.max_voices, s.master_volume, s.audio_buffer, mic,
                              monitor=s.monitor_volume)
        if use_vmic:
            try:
                self.vmic.set_hear_volume(s.monitor_volume)
            except virtualmic.VirtualMicError as exc:
                messages.append(f"Headphone volume: {exc}")
        messages += self.engine.errors
        self._use_vmic = use_vmic
        self._sync_quick_volume()
        self.ptt.configure(s.ptt_key if s.ptt_enabled else "", s.ptt_release_delay)
        apply_theme(QApplication.instance(), s.theme)
        self.grid.set_tile_size(s.tile_size)
        if s.normalize != self._normalized:
            self._normalized = s.normalize
            for sound in self.library.sounds:
                if sound.id in self._full:
                    self._cache(sound)
        messages += self._apply_remote()
        if s.midi_enabled:
            self.midi.start(s.midi_port)
            if self.midi.error:
                messages.append(self.midi.error)
        else:
            self.midi.stop()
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
        self._update_remote_snapshot()

    # ---- phone remote and MIDI ----------------------------------------------------
    def _apply_remote(self) -> list[str]:
        s = self.library.settings
        if not s.remote_enabled:
            self.remote.stop()
            return []
        if not s.remote_token:
            s.remote_token = new_token()
            self.library.save()
        if self.remote.running and self.remote.port == s.remote_port and self.remote.token == s.remote_token:
            return []
        try:
            self.remote.start(s.remote_port, s.remote_token)
        except OSError as exc:
            return [f"Phone remote couldn't use port {s.remote_port}: {exc.strerror or exc}"]
        self._update_remote_snapshot()
        return []

    def _update_remote_snapshot(self) -> None:
        self.remote.set_snapshot(self.library.pages, [
            {"id": x.id, "name": x.name, "page": x.page, "emoji": x.emoji, "color": x.color}
            for x in self.library.sounds])

    def _on_remote(self, action: str, arg: str) -> None:
        if action == "play":
            self.trigger(arg)
        elif action == "stop":
            self.stop_all()
        elif action == "fade":
            self.fade_all()
        elif action == "random":
            self.play_random(arg if arg in self.library.pages else self._page)

    def _on_midi(self, binding: str) -> None:
        for sound in self.library.sounds:
            if sound.midi == binding:
                self.trigger(sound.id)

    def remote_link(self, sound_id: str) -> str:
        s = self.library.settings
        return f"http://{local_ip()}:{s.remote_port}/api/play/{sound_id}?key={s.remote_token}"

    # ---- queue ------------------------------------------------------------------
    def _setup_queue(self) -> None:
        self.queue_dock = QDockWidget("Queue", self)
        self.queue_dock.setObjectName("queue")
        self.queue_list = QListWidget()
        self.queue_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue_play = QPushButton("▶ Play")
        remove = QPushButton("Remove")
        clear = QPushButton("Clear")
        self.queue_play.clicked.connect(lambda: self.toggle_queue())
        remove.clicked.connect(lambda: self._queue_remove())
        clear.clicked.connect(lambda: self._queue_clear())
        row = QHBoxLayout()
        for b in (self.queue_play, remove, clear):
            row.addWidget(b)
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.queue_list, 1)
        lay.addLayout(row)
        self.queue_dock.setWidget(box)
        self.addDockWidget(Qt.RightDockWidgetArea, self.queue_dock)
        self.queue_dock.hide()
        self._queue_shown: tuple = ()

    def _show_queue(self) -> None:
        name = lambda sid: (self.library.get(sid).name if self.library.get(sid) else "?")  # noqa: E731
        state = (self.queue.running, self.queue.current, tuple(self.queue.items))
        if state == self._queue_shown:
            return
        self._queue_shown = state
        self.queue_list.clear()
        if self.queue.running and self.queue.current:
            self.queue_list.addItem(f"▶ {name(self.queue.current)}")
            self.queue_list.item(0).setFlags(Qt.ItemIsEnabled)
        for sid in self.queue.items:
            self.queue_list.addItem(name(sid))
        self.queue_play.setText("■ Stop" if self.queue.running else "▶ Play")

    def add_to_queue(self, sound_id: str) -> None:
        self.queue.add(sound_id)
        self.queue_dock.show()
        self._show_queue()

    def _play_queued(self, sound_id: str) -> bool:
        sound = self.library.get(sound_id)
        if sound is None or sound_id not in self._clips:
            return False
        self.engine.stop(sound_id)  # so a loop/toggle sound starts rather than stops
        clip = self._clips[sound_id]
        self.engine.play(sound_id, clip, sound.volume, "restart", loop=False)
        self.library.add_recent(sound_id)
        self._save_timer.start()
        return True

    def toggle_queue(self) -> None:
        if self.queue.running:
            if self.queue.current:
                self.engine.stop(self.queue.current)
            self.queue.stop()
        else:
            nxt = self.queue.start()
            while nxt is not None and not self._play_queued(nxt):
                nxt = self.queue.skipped()
        self._show_queue()

    def _queue_remove(self) -> None:
        offset = 1 if self.queue.running and self.queue.current else 0
        for row in sorted((self.queue_list.row(i) for i in self.queue_list.selectedItems()),
                          reverse=True):
            if row >= offset:
                self.queue.remove(row - offset)
        self._show_queue()

    def _queue_clear(self) -> None:
        self.queue.clear()
        self._show_queue()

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
    def _on_view_toggled(self, button, on: bool) -> None:
        if on:
            for other in self.view_buttons.buttons():
                if other is not button:
                    other.blockSignals(True)
                    other.setChecked(False)
                    other.blockSignals(False)
            self._view = button.property("view")
        elif not any(b.isChecked() for b in self.view_buttons.buttons()):
            self._view = "page"
        self.refresh()

    def refresh(self) -> None:
        query = self.search.text().strip().lower()
        if self._view == "favorites":
            sounds = self.library.favorite_sounds()
        elif self._view == "recent":
            sounds = self.library.recent_sounds()
        else:
            sounds = self.library.sounds if query else None
        if sounds is not None:
            if query:
                sounds = [s for s in sounds if query in s.name.lower()]
            self.grid.fill(sounds, show_page=len(self.library.pages) > 1)
            self.grid.set_reorderable(False)  # order is the page's, not the search's
        else:
            self.grid.fill(self.library.page_sounds(self._page))
            self.grid.set_reorderable(True)
        self._playing_shown = set()

    def _on_reordered(self, ids: list) -> None:
        if not self.search.text() and self._view == "page":
            self.library.reorder_page(self._page, ids)
            self.library.save()

    def _context_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        menu = QMenu(self)
        if item is None:
            menu.addAction("Search YouTube…", lambda: self.add_from_youtube())
            menu.addAction("Import file…", lambda: self.import_file())
            menu.addAction("Record…", lambda: self.record())
            menu.addAction("Text to speech…", lambda: self.text_to_speech())
            menu.exec(self.grid.mapToGlobal(pos))
            return
        sid = item.data(Qt.UserRole)
        sound = self.library.get(sid)
        if sound is None:
            return
        menu.addAction("Play", lambda: self.trigger(sid))
        menu.addAction("Stop", lambda: self.engine.stop(sid))
        menu.addAction("Fade out", lambda: self.engine.fade_out(self.library.settings.fade_seconds, sid))
        menu.addAction("Add to queue", lambda: self.add_to_queue(sid))
        menu.addSeparator()
        fav = menu.addAction("Favourite")
        fav.setCheckable(True)
        fav.setChecked(sound.favorite)
        fav.toggled.connect(lambda on: self._set_favorite(sid, on))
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
        if self.library.settings.remote_enabled:
            menu.addAction("Copy remote / Stream Deck link",
                           lambda: QApplication.clipboard().setText(self.remote_link(sid)))
        menu.addSeparator()
        menu.addAction("Delete", lambda: self.delete_sound(sid))
        menu.exec(self.grid.mapToGlobal(pos))

    def _set_favorite(self, sound_id: str, on: bool) -> None:
        sound = self.library.get(sound_id)
        if sound:
            sound.favorite = on
            self.save()
            self.refresh()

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

    def text_to_speech(self) -> None:
        dlg = TTSDialog(self.library, self.engine, self)
        if dlg.exec() and dlg.result_path:
            self._add(dlg.result_path, dlg.result_name, edit=False)

    # ---- backups --------------------------------------------------------------------
    def _run_backups(self) -> None:
        try:
            backup.daily_backup(self.library, self.library.settings.backup_keep)
            backup.purge_trash(self.library)
        except OSError as exc:
            self.statusBar().showMessage(f"Backup failed: {exc}", 10000)

    def restore_backup(self) -> None:
        infos = backup.list_backups(self.library)
        if not infos:
            QMessageBox.information(self, "Restore a backup", "There are no backups yet "
                                    "(one is made each day Slamdeck starts).")
            return
        labels = [f"{i.when:%Y-%m-%d %H:%M}: {i.sounds} sounds, {i.pages} pages" for i in infos]
        choice, ok = QInputDialog.getItem(self, "Restore a backup",
                                          "Replace your sound list with this backup?\n"
                                          "(Your current list is backed up first.)",
                                          labels, 0, False)
        if not ok:
            return
        info = infos[labels.index(choice)]
        self.queue.stop()
        self.queue.clear()
        self.engine.stop()
        try:
            restored, missing = backup.restore_backup(self.library, info.path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Restore failed", str(exc))
            return
        # Keep today's settings; take the sounds, pages and history from the backup.
        self.library.sounds = restored.sounds
        self.library.pages = restored.pages
        self.library.recent = restored.recent
        self.library.fix_pages()
        self.library.save()
        self._full.clear()
        self._clips.clear()
        self._load_all()
        self._page = self.library.pages[0]
        self._fill_tabs()
        self.save()
        self.refresh()
        if missing:
            QMessageBox.warning(self, "Restored", f"{missing} sound file(s) from that backup "
                                "no longer exist and won't play.")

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
        dlg = SoundDialog(sound, self._full[sound_id], self.library, self.engine, self.hotkeys,
                          self, midi=self.midi)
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
            try:
                backup.move_to_trash(self.library, sound.file)
            except OSError:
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
        else:  # undo the live volume preview
            s = self.library.settings
            self.preview_volume(s.master_volume, s.monitor_volume)

    # ---- tray -----------------------------------------------------------------------
    def _setup_tray(self) -> None:
        from slamdeck.ui.theme import app_icon

        icon = app_icon()
        self.setWindowIcon(icon)
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Slamdeck")
        menu = QMenu(self)
        menu.addAction("Show Slamdeck", lambda: self._show_window())
        menu.addAction("Stop all", lambda: self.stop_all())
        menu.addAction("Fade out", lambda: self.fade_all())
        menu.addAction("Random sound", lambda: self.play_random(self._page))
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

    # ---- volume ------------------------------------------------------------------
    def _setup_quick_volume(self, tb: QToolBar) -> None:
        """Master and headphone volume at the right end of the toolbar."""
        from PySide6.QtWidgets import QLabel, QSizePolicy

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        s = self.library.settings
        self.quick_master = VolumeControl(s.master_volume)
        self.quick_monitor = VolumeControl(s.monitor_volume)
        self._use_vmic = False
        for label, ctl, tip, slot in (
            ("Volume", self.quick_master, "Master volume: what everyone hears.",
             self.set_master_volume),
            ("Headphones", self.quick_monitor, "How loud the sounds are for you only "
             "(“Also play on” or the virtual mic's “Hear the sounds”).", self.set_monitor_volume),
        ):
            ctl.slider.setFixedWidth(110)
            ctl.box.setMinimumWidth(70)
            ctl.setToolTip(tip)
            ctl.slider.setToolTip(tip)
            ctl.changed.connect(slot)
            text = QLabel(f" {label} ")
            text.setToolTip(tip)
            tb.addWidget(text)
            tb.addWidget(ctl)
        # pactl is a process start per call: apply the Linux headphone volume after a pause.
        self._hear_timer = QTimer(self)
        self._hear_timer.setSingleShot(True)
        self._hear_timer.setInterval(120)
        self._hear_timer.timeout.connect(self._apply_hear_volume)

    def preview_volume(self, master: float, monitor: float) -> None:
        """Hear volumes right away without saving them (Options while it's open)."""
        self.engine.set_master(master)
        self.engine.set_monitor(monitor)
        self._pending_hear = monitor
        self._hear_timer.start()

    def set_master_volume(self, gain: float) -> None:
        self.library.settings.master_volume = gain
        self.preview_volume(gain, self.library.settings.monitor_volume)
        self._save_timer.start()

    def set_monitor_volume(self, gain: float) -> None:
        self.library.settings.monitor_volume = gain
        self.preview_volume(self.library.settings.master_volume, gain)
        self._save_timer.start()

    def _apply_hear_volume(self) -> None:
        if not self._use_vmic:
            return
        try:
            self.vmic.set_hear_volume(self._pending_hear)
        except virtualmic.VirtualMicError as exc:
            self.statusBar().showMessage(f"Headphone volume: {exc}", 5000)

    def _sync_quick_volume(self) -> None:
        s = self.library.settings
        self.quick_master.set_gain(s.master_volume)
        self.quick_monitor.set_gain(s.monitor_volume)
        has_headphones = bool(self.vmic.hear_module) if self._use_vmic else bool(s.monitor_device)
        self.quick_monitor.setEnabled(has_headphones)
        self.quick_monitor.slider.setToolTip(
            "How loud the sounds are for you only." if has_headphones else
            "Set “Also play on” in Options → Playback to hear sounds on a second device.")

    def _preload_modules(self) -> None:
        """Import what Options and the other windows need, in the background.

        In the Windows build each first import loads files that the virus scanner
        checks, which made the first Options window slow to open.
        """
        import importlib

        def work() -> None:
            for name in ("mido", "rtmidi", "segno", "slamdeck.wincable", "slamdeck.ui.deps_dialog",
                         "slamdeck.desktop", "slamdeck.sysdeps", "yt_dlp"):
                try:
                    importlib.import_module(name)
                except Exception:
                    pass
            from slamdeck import midi

            midi.input_ports()  # starts the MIDI backend once

        run_in_thread(work, self)

    def _first_run_offers(self) -> None:
        import sys

        if sys.platform == "linux":
            from slamdeck import desktop

            try:
                desktop.refresh_icon()
            except OSError:
                pass
        self._offer_app_menu()
        self._offer_system_tools()
        self._setup_vbcable()

    def _setup_vbcable(self) -> None:
        """Windows: use VB-CABLE once it's installed, or offer to install it."""
        import sys

        from slamdeck import audio, wincable

        if sys.platform != "win32":
            return
        s = self.library.settings
        outputs = audio.output_devices()
        if wincable.installed():
            if wincable.auto_configure(s, outputs, audio.input_devices(),
                                       audio.default_device_name("output"),
                                       audio.default_device_name("input")):
                self.library.save()
                if s.output_device and s.output_device.startswith(wincable.CABLE_OUTPUT_PREFIX):
                    self.apply_settings()
                    QMessageBox.information(
                        self, "VB-CABLE is ready",
                        "Slamdeck now plays into VB-CABLE, and you still hear the sounds on "
                        f"{s.monitor_device or 'your speakers'}."
                        + (f" Your mic ({s.mic_passthrough_device}) is mixed in too."
                           if s.mic_passthrough_device else "")
                        + "\n\nIn Discord or your game, choose “CABLE Output” as the input "
                        "device. You can change this in Options → Playback and Microphone.")
            return
        if s.deps_dont_ask or not self.isVisible():
            return
        from slamdeck.ui.deps_dialog import CableDialog

        dlg = CableDialog(self)
        dlg.exec()
        if dlg.dont_ask.isChecked():
            s.deps_dont_ask = True
            self.library.save()

    def _offer_app_menu(self) -> None:
        """AppImage: offer once to add Slamdeck to the app menu; follow the file if moved."""
        from slamdeck import desktop

        if not desktop.appimage():
            return
        s = self.library.settings
        try:
            desktop.refresh_if_moved()
            if s.menu_asked or desktop.is_added() or not self.isVisible():
                return
            s.menu_asked = True
            self.library.save()
            answer = QMessageBox.question(
                self, "Add to app menu",
                "Add Slamdeck to your app menu, so you can start it like any other app?\n\n"
                "(You can change this later in Options → General.)")
            if answer == QMessageBox.Yes:
                desktop.add()
                self.statusBar().showMessage("Added Slamdeck to the app menu.", 8000)
        except (OSError, RuntimeError) as exc:
            self.statusBar().showMessage(f"Couldn't add Slamdeck to the menu: {exc}", 10000)

    def _offer_system_tools(self) -> None:
        """Linux: offer to install the tools optional features need (once, unless asked)."""
        from slamdeck import sysdeps
        from slamdeck.ui.deps_dialog import DepsDialog

        if self.library.settings.deps_dont_ask or not self.isVisible():
            return
        gone = sysdeps.missing()
        if not gone:
            return
        dlg = DepsDialog(gone, self)
        dlg.exec()
        if dlg.dont_ask.isChecked():
            self.library.settings.deps_dont_ask = True
            self.library.save()
        if dlg.installed:
            self.apply_settings()

    # ---- updates --------------------------------------------------------------
    # Results come back through bound methods of this window so they run on the UI thread.
    def _startup_updates(self) -> None:
        s = self.library.settings
        if s.update_mode in ("ask", "auto") and updater.can_update():
            self._check_reason = s.update_mode
            self._start_check()
        if (s.update_ytdlp and not updater.FROZEN  # frozen builds ship yt-dlp with each release
                and time.time() - s.last_ytdlp_update > 24 * 3600):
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
        worker = run_in_thread(lambda: updater.apply(install_deps=deps, info=info), self)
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
        self.remote.stop()
        self.midi.stop()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self.library.save()
        self.hotkeys.stop()
        self.engine.close()
        if self.vmic.active:
            self.vmic.teardown()
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(event)
        QApplication.quit()

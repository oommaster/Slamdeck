"""Dialogs: edit a sound (trim, effects, volume, hotkey...) and the options menu."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QRadioButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from slamdeck import effects as fx
from slamdeck import virtualmic
from slamdeck.audio import AudioEngine, input_devices, output_devices
from slamdeck.config import (
    APP_HOTKEYS, PLAY_MODES, THEMES, TILE_SIZES, UPDATE_MODES, Library, Settings, Sound,
)
from slamdeck.hotkeys import HotkeyManager
from slamdeck.media import clamp_range, duration, prepare_clip
from slamdeck.updater import current_version
from slamdeck.ui.widgets import HotkeyEdit, VolumeControl, WaveformWidget

PREVIEW_KEY = "__preview__"


def _qr_pixmap(text: str) -> QPixmap:
    """A QR code for `text` (empty if the segno package is missing)."""
    try:
        import io

        import segno
    except ImportError:
        return QPixmap()
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="png", scale=4, border=2)
    return QPixmap.fromImage(QImage.fromData(buf.getvalue(), "PNG"))


class SoundDialog(QDialog):
    """Rename, trim, set volume and bind a hotkey for one sound."""

    def __init__(self, sound: Sound, data, library: Library, engine: AudioEngine,
                 hotkeys: HotkeyManager, parent=None, midi=None):
        super().__init__(parent)
        self.setWindowTitle(f"Edit sound - {sound.name}")
        self.resize(900, 560)
        self.sound = sound
        self.data = data
        self.library = library
        self.engine = engine
        total = duration(data)
        start, end = clamp_range(data, sound.start, sound.end)

        self.name_edit = QLineEdit(sound.name)
        self.wave = WaveformWidget()
        self.wave.set_data(data)
        self.wave.set_range(start, end)

        self.start_spin = QDoubleSpinBox()
        self.end_spin = QDoubleSpinBox()
        for spin in (self.start_spin, self.end_spin):
            spin.setDecimals(3)
            spin.setSingleStep(0.05)
            spin.setRange(0.0, total)
            spin.setSuffix(" s")
        self.start_spin.setValue(start)
        self.end_spin.setValue(end)
        self.length_label = QLabel()

        self.preview_btn = QPushButton("▶ Preview")
        self.reset_btn = QPushButton("Reset trim")
        self.volume = VolumeControl(sound.volume)
        self.hotkey = HotkeyEdit(hotkeys, sound.hotkey)
        self.loop = QCheckBox("Loop until stopped (trigger it again to stop)")
        self.loop.setChecked(sound.loop)
        self.rapid = QCheckBox("Repeat fast while the hotkey is held")
        self.rapid.setChecked(sound.rapid)
        self.rapid.setToolTip("Holding the hotkey restarts the sound over and over, "
                              "about 15 times a second, until you let go.")
        self.fade_in = self._seconds_spin(sound.fade_in)
        self.fade_out = self._seconds_spin(sound.fade_out)
        fades = QHBoxLayout()
        fades.addWidget(QLabel("In"))
        fades.addWidget(self.fade_in)
        fades.addWidget(QLabel("Out"))
        fades.addWidget(self.fade_out)
        fades.addStretch(1)
        self.cooldown = QDoubleSpinBox()
        self.cooldown.setRange(0.0, 3600.0)
        self.cooldown.setSingleStep(1.0)
        self.cooldown.setSuffix(" s")
        self.cooldown.setSpecialValueText("None")
        self.cooldown.setValue(sound.cooldown)
        self.cooldown.setToolTip("Ignore repeat triggers for this long (stops spamming)")
        self.midi = midi
        self.midi_binding = sound.midi
        self.midi_label = QLabel()
        self.midi_learn = QPushButton("Learn")
        midi_clear = QPushButton("Clear")
        midi_row = QHBoxLayout()
        midi_row.addWidget(self.midi_label, 1)
        midi_row.addWidget(self.midi_learn)
        midi_row.addWidget(midi_clear)
        self.midi_learn.clicked.connect(self._learn_midi)
        midi_clear.clicked.connect(lambda: self._set_midi(""))
        if midi is not None:
            midi.learned.connect(self._on_midi_learned)
        if midi is None or not midi.listening:
            self.midi_learn.setEnabled(False)
            self.midi_learn.setToolTip("Turn on MIDI in Options → Remote & MIDI first")
        self._set_midi(sound.midi)

        trim_row = QHBoxLayout()
        trim_row.addWidget(QLabel("Start"))
        trim_row.addWidget(self.start_spin)
        trim_row.addWidget(QLabel("End"))
        trim_row.addWidget(self.end_spin)
        trim_row.addWidget(self.length_label, 1)
        trim_row.addWidget(self.reset_btn)
        trim_row.addWidget(self.preview_btn)


        form = QFormLayout()
        form.addRow("Name", self.name_edit)
        form.addRow("Volume", self.volume)
        form.addRow("Hotkey", self.hotkey)
        form.addRow("Fade", fades)
        form.addRow("Cooldown", self.cooldown)
        form.addRow("MIDI trigger", midi_row)
        form.addRow("", self.loop)
        form.addRow("", self.rapid)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Drag the green (start) and red (end) markers to trim. "
                             "Click or drag the bottom strip to move the playhead."))
        lay.addWidget(self.wave, 1)
        lay.addLayout(trim_row)
        bottom = QHBoxLayout()
        bottom.addLayout(form, 3)
        bottom.addWidget(self._effects_box(sound.effects), 2)
        lay.addLayout(bottom)
        lay.addWidget(buttons)

        self.wave.rangeChanged.connect(self._from_wave)
        self.start_spin.valueChanged.connect(self._from_spins)
        self.end_spin.valueChanged.connect(self._from_spins)
        self.reset_btn.clicked.connect(lambda: self._set_range(0.0, total))
        self.preview_btn.clicked.connect(self._toggle_preview)
        self.wave.seeked.connect(self._on_seek)
        self._preview_from = self._preview_to = 0.0
        self._preview_scale = 1.0

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(30)
        self._update_labels()

    def _set_midi(self, binding: str) -> None:
        from slamdeck.midi import display_binding

        self.midi_binding = binding
        self.midi_label.setText(display_binding(binding) or "(none)")
        self.midi_learn.setText("Learn")

    def _learn_midi(self) -> None:
        if self.midi_learn.text() == "Cancel":
            self.midi.cancel_learn()
            self._set_midi(self.midi_binding)
            return
        self.midi.learn()
        self.midi_label.setText("Press a pad or key on your MIDI device…")
        self.midi_learn.setText("Cancel")

    def _on_midi_learned(self, binding: str) -> None:
        if self.midi_learn.text() == "Cancel":
            self._set_midi(binding)

    @staticmethod
    def _seconds_spin(value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 30.0)
        spin.setDecimals(2)
        spin.setSingleStep(0.1)
        spin.setSuffix(" s")
        spin.setValue(value)
        return spin

    def _effects_box(self, current: dict) -> QGroupBox:
        box = QGroupBox("Effects")
        form = QFormLayout(box)
        self.fx_inputs: dict[str, object] = {}
        current = fx.clean(current)
        for spec in fx.SPECS:
            if spec.maximum == 1 and spec.step == 1:  # on/off effect
                w = QCheckBox()
                w.setChecked(bool(current.get(spec.key, spec.default)))
            else:
                w = QDoubleSpinBox()
                w.setRange(spec.minimum, spec.maximum)
                w.setSingleStep(spec.step)
                w.setDecimals(1 if spec.step < 1 else 0)
                w.setSuffix(spec.suffix)
                w.setValue(current.get(spec.key, spec.default))
            w.setToolTip(spec.tip)
            self.fx_inputs[spec.key] = w
            form.addRow(spec.label, w)
        reset = QPushButton("Reset effects")
        reset.clicked.connect(self._reset_effects)
        form.addRow(reset)
        form.addRow(QLabel("<small>Preview to hear them. Over 100% volume adds clipping too.</small>"))
        return box

    def _reset_effects(self) -> None:
        for spec in fx.SPECS:
            w = self.fx_inputs[spec.key]
            if isinstance(w, QCheckBox):
                w.setChecked(bool(spec.default))
            else:
                w.setValue(spec.default)

    def effect_values(self) -> dict:
        values = {}
        for key, w in self.fx_inputs.items():
            values[key] = (1.0 if w.isChecked() else 0.0) if isinstance(w, QCheckBox) else w.value()
        return fx.clean(values)

    def _set_range(self, start: float, end: float) -> None:
        for spin, v in ((self.start_spin, start), (self.end_spin, end)):
            spin.blockSignals(True)
            spin.setValue(v)
            spin.blockSignals(False)
        self.wave.set_range(start, end)
        self._update_labels()

    def _from_wave(self, start: float, end: float) -> None:
        self._set_range(start, end)

    def _from_spins(self) -> None:
        start, end = self.start_spin.value(), self.end_spin.value()
        if start > end:  # keep them ordered: move the one not being edited
            if self.sender() is self.start_spin:
                end = start
            else:
                start = end
        self._set_range(start, end)

    def _update_labels(self) -> None:
        self.length_label.setText(f"Length {self.end_spin.value() - self.start_spin.value():.2f} s")

    def _toggle_preview(self) -> None:
        if PREVIEW_KEY in self.engine.playing_keys():
            self.engine.stop(PREVIEW_KEY)
            return
        self._play_preview()

    def _play_preview(self) -> None:
        start, end = self.wave.play_from(), self.end_spin.value()
        fade_in = self.fade_in.value() if start == self.start_spin.value() else 0.0
        try:
            clip = prepare_clip(self.data, start, end, fade_in, self.fade_out.value(),
                                self.effect_values(), self.library.settings.normalize)
        except Exception as exc:
            QMessageBox.warning(self, "Effects failed", str(exc))
            return
        # Map playback position back onto the waveform when effects change the length.
        self._preview_from, self._preview_to = start, end
        self._preview_scale = (end - start) / max(duration(clip), 1e-6)
        self.engine.play(PREVIEW_KEY, clip, self.volume.gain(), "restart")

    def _on_seek(self, _seconds: float) -> None:
        if PREVIEW_KEY in self.engine.playing_keys():
            self._play_preview()  # jump there while previewing

    def _tick(self) -> None:
        pos = self.engine.position(PREVIEW_KEY)
        if pos is not None:  # absolute time in the file, unaffected by moving the handles
            pos *= self._preview_scale
            if self.effect_values().get("reverse"):
                pos = self._preview_to - pos
            else:
                pos = self._preview_from + pos
        self.wave.set_playhead(pos)
        self.preview_btn.setText("■ Stop" if pos is not None else "▶ Preview")

    def _save(self) -> None:
        combo = self.hotkey.combo
        owner = self.library.find_hotkey_owner(combo, ignore_id=self.sound.id)
        if owner:
            QMessageBox.warning(self, "Hotkey in use", f"That hotkey is already used by '{owner}'.")
            return
        s = self.sound
        s.name = self.name_edit.text().strip() or s.name
        s.start = round(self.start_spin.value(), 3)
        end = round(self.end_spin.value(), 3)
        s.end = None if end >= duration(self.data) - 0.001 else end
        s.volume = self.volume.gain()
        s.hotkey = combo
        s.loop = self.loop.isChecked()
        s.rapid = self.rapid.isChecked()
        s.fade_in = round(self.fade_in.value(), 2)
        s.fade_out = round(self.fade_out.value(), 2)
        s.effects = self.effect_values()
        s.cooldown = round(self.cooldown.value(), 2)
        s.midi = self.midi_binding
        self.accept()

    def done(self, result: int) -> None:
        self._timer.stop()
        self.engine.stop(PREVIEW_KEY)
        if self.midi is not None:
            self.midi.cancel_learn()
            try:
                self.midi.learned.disconnect(self._on_midi_learned)
            except (RuntimeError, TypeError):
                pass
        super().done(result)


class SettingsDialog(QDialog):
    """The Options menu."""

    def __init__(self, settings: Settings, library: Library, hotkeys: HotkeyManager, parent=None,
                 on_check_updates=None):
        super().__init__(parent)
        self.setWindowTitle("Options")
        self.settings = settings
        self.library = library

        mode_box = QGroupBox("When a sound that is already playing is triggered again")
        mode_lay = QVBoxLayout(mode_box)
        self.mode_group = QButtonGroup(self)
        for key, label in PLAY_MODES.items():
            rb = QRadioButton(label)
            rb.setProperty("mode", key)
            rb.setChecked(key == settings.play_mode)
            self.mode_group.addButton(rb)
            mode_lay.addWidget(rb)

        self.max_voices = QSpinBox()
        self.max_voices.setRange(1, 256)
        self.max_voices.setValue(settings.max_voices)
        self.master = VolumeControl(settings.master_volume)
        self.monitor_volume = VolumeControl(settings.monitor_volume)
        if hasattr(parent, "preview_volume"):  # hear changes while dragging
            def preview(_gain: float) -> None:
                parent.preview_volume(self.master.gain(), self.monitor_volume.gain())

            self.master.changed.connect(preview)
            self.monitor_volume.changed.connect(preview)
        self.monitor_volume.box.setToolTip("How loud the sounds are on your headphones (“Also play "
                                       "on”, or the virtual mic's “Hear the sounds”). Doesn't "
                                       "change what others hear.")

        self.buffer = QComboBox()
        for key, label in (("small", "Small - lowest delay"), ("normal", "Normal"),
                           ("large", "Large - use if you hear crackling")):
            self.buffer.addItem(label, key)
        self.buffer.setCurrentIndex(max(self.buffer.findData(settings.audio_buffer), 0))

        devices = output_devices()
        self.output = self._device_combo(devices, settings.output_device, "System default")
        self.monitor = self._device_combo(devices, settings.monitor_device, "None")
        self.hotkeys = hotkeys

        form = QFormLayout()
        form.addRow("Max sounds at once", self.max_voices)
        form.addRow("Master volume", self.master)
        form.addRow("Audio buffer", self.buffer)
        self.windows_audio = QComboBox()
        self.windows_audio.addItem("WASAPI - less delay", "wasapi")
        self.windows_audio.addItem("MME - most compatible", "mme")
        self.windows_audio.setCurrentIndex(max(self.windows_audio.findData(settings.windows_audio), 0))
        self.windows_audio.setToolTip("Which Windows audio system plays the sounds. Try MME if "
                                      "a device won't open or sounds are distorted.")
        if sys.platform == "win32":
            form.addRow("Windows audio", self.windows_audio)
        form.addRow("Output device", self.output)
        form.addRow("Also play on", self.monitor)
        form.addRow("Headphone volume", self.monitor_volume)
        self.normalize = QCheckBox("Even out loud and quiet sounds (normalise)")
        self.normalize.setChecked(settings.normalize)
        self.normalize.setToolTip("Levels every sound to a similar loudness before its own "
                                  "volume is applied.")
        form.addRow("", self.normalize)
        dropouts = getattr(getattr(parent, "engine", None), "underruns", 0)
        if dropouts:
            note = QLabel(f"{dropouts} audio dropouts since the last change. If you hear "
                          "crackling, choose a larger audio buffer.")
            note.setWordWrap(True)
            note.setStyleSheet("color: #e57373;")
            form.addRow(note)

        playback = QWidget()
        play_lay = QVBoxLayout(playback)
        play_lay.addWidget(mode_box)
        play_lay.addLayout(form)
        play_lay.addStretch(1)

        tabs = QTabWidget()
        tabs.addTab(playback, "Playback")
        tabs.addTab(self._hotkeys_tab(settings), "Hotkeys")
        tabs.addTab(self._mic_tab(settings), "Microphone")
        tabs.addTab(self._remote_tab(settings), "Remote && MIDI")
        tabs.addTab(self._youtube_tab(settings), "General")
        tabs.addTab(self._update_tab(settings, on_check_updates), "Updates")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)
        self._sync_enabled()

    @staticmethod
    def _hint(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: gray;")
        return label

    def _hotkeys_tab(self, settings: Settings) -> QWidget:
        tab = QWidget()
        form = QFormLayout(tab)
        self.app_hotkeys: dict[str, HotkeyEdit] = {}
        for bid, (attr, label) in APP_HOTKEYS.items():
            edit = HotkeyEdit(self.hotkeys, getattr(settings, attr))
            self.app_hotkeys[bid] = edit
            form.addRow(label, edit)
        self.fade_seconds = QDoubleSpinBox()
        self.fade_seconds.setRange(0.1, 30.0)
        self.fade_seconds.setSingleStep(0.5)
        self.fade_seconds.setSuffix(" s")
        self.fade_seconds.setValue(settings.fade_seconds)
        form.addRow("Fade-out length", self.fade_seconds)
        form.addRow(self._hint("These work anywhere, like sound hotkeys. Each sound's own "
                               "hotkey is set in its Edit window."))
        return tab

    def _install_cable(self) -> None:
        from slamdeck.ui.deps_dialog import CableDialog

        CableDialog(self, show_dont_ask=False).exec()

    def _mic_tab(self, settings: Settings) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        self.vmic = QCheckBox(f"Create a virtual microphone (“{virtualmic.MIC_LABEL}”)")
        self.vmic_source = QComboBox()
        self.vmic_hear = QCheckBox("Hear the sounds on my headphones too")
        self.vmic.setChecked(settings.virtual_mic)
        self.vmic_hear.setChecked(settings.virtual_mic_hear)

        if not virtualmic.available():
            self.vmic.setChecked(False)
            self.vmic.setEnabled(False)
            if sys.platform == "win32":
                lay.addWidget(self._hint(
                    "To get your sounds into Discord or a game, Slamdeck uses the free virtual "
                    "cable VB-CABLE. Once it's installed: on the Playback tab, Output device is "
                    "“CABLE Input” and Also play on is your headphones; below, pick your mic "
                    "under “Mix my mic into the output”. In Discord choose “CABLE Output” as "
                    "your input device. (Slamdeck sets this up by itself the first time it "
                    "finds the cable.)"))
                from slamdeck import wincable

                if not wincable.installed():
                    btn = QPushButton("Download and install VB-CABLE…")
                    btn.clicked.connect(self._install_cable)
                    lay.addWidget(btn)
            else:
                lay.addWidget(self._hint("Needs pactl (PipeWire or PulseAudio): "
                                         "sudo apt install pulseaudio-utils"))
        else:
            self.vmic_source.addItem("Don't mix in my mic", None)
            self.vmic_source.addItem("Default mic", "default")
            try:
                for name, desc in virtualmic.list_microphones():
                    self.vmic_source.addItem(desc, name)
            except virtualmic.VirtualMicError as exc:
                lay.addWidget(self._hint(str(exc)))
            current = settings.virtual_mic_source
            idx = self.vmic_source.findData(current)
            if idx < 0 and current:
                self.vmic_source.addItem(f"{current} (missing)", current)
                idx = self.vmic_source.count() - 1
            self.vmic_source.setCurrentIndex(max(idx, 0))

        if sys.platform != "win32":  # the virtual mic is Linux-only: don't show it greyed out
            form = QFormLayout()
            form.addRow("Mix in my mic", self.vmic_source)
            lay.addWidget(self.vmic)
            lay.addLayout(form)
            lay.addWidget(self.vmic_hear)
        else:
            for w in (self.vmic, self.vmic_source, self.vmic_hear):
                w.setParent(tab)
                w.hide()
        if virtualmic.available():
            lay.addWidget(self._hint(
                f"Your sounds and your real mic are combined into “{virtualmic.MIC_LABEL}”. "
                "Choose it as the input device in Discord or your game. You hear the sounds "
                "but not your own voice.<br><br>Turn off noise suppression in Discord "
                "(Krisp), or it may filter out the sounds. While this is on, the Output "
                "device settings on the Playback tab are not used."))
        # Mix a mic into the output in Slamdeck itself (any OS; Windows needs this).
        self.passthrough = self._device_combo(input_devices(), settings.mic_passthrough_device,
                                              "Off")
        pass_form = QFormLayout()
        pass_form.addRow("Mix my mic into the output", self.passthrough)
        lay.addLayout(pass_form)
        lay.addWidget(self._hint("Sends your mic to the Output device along with the sounds "
                                 "(not to “Also play on”, so you don't hear yourself)."
                                 + ("" if sys.platform == "win32"
                                    else " Not needed with the virtual microphone above.")))

        ptt_box = QGroupBox("Push-to-talk")
        ptt_lay = QFormLayout(ptt_box)
        self.ptt_enabled = QCheckBox("Hold my push-to-talk key while a sound plays")
        self.ptt_enabled.setChecked(settings.ptt_enabled)
        self.ptt_key = HotkeyEdit(self.hotkeys, settings.ptt_key)
        self.ptt_delay = QDoubleSpinBox()
        self.ptt_delay.setRange(0.0, 5.0)
        self.ptt_delay.setSingleStep(0.1)
        self.ptt_delay.setSuffix(" s")
        self.ptt_delay.setValue(settings.ptt_release_delay)
        ptt_lay.addRow(self.ptt_enabled)
        ptt_lay.addRow("Push-to-talk key", self.ptt_key)
        ptt_lay.addRow("Keep holding after", self.ptt_delay)
        ptt_lay.addRow(self._hint("Use the same key as Discord's push-to-talk so the sounds "
                                  "get through while you aren't holding it."))
        lay.addWidget(ptt_box)
        lay.addStretch(1)
        self.vmic.toggled.connect(self._sync_enabled)
        return tab

    def _youtube_tab(self, settings: Settings) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        self.show_thumbnails = QCheckBox("Show video thumbnails in search results")
        self.show_thumbnails.setChecked(settings.show_thumbnails)
        lay.addWidget(self.show_thumbnails)
        lay.addWidget(self._hint("Thumbnails are downloaded from YouTube with each search. "
                                 "You can also switch them on and off in the search window."))
        from slamdeck.downloader import COOKIE_BROWSERS

        sign_in = QFormLayout()
        self.cookies_browser = QComboBox()
        self.cookies_browser.addItem("Don't sign in", "")
        for key, name in COOKIE_BROWSERS.items():
            self.cookies_browser.addItem(name, key)
        self.cookies_browser.setCurrentIndex(
            max(self.cookies_browser.findData(settings.cookies_browser), 0))
        sign_in.addRow("Use YouTube sign-in from", self.cookies_browser)
        lay.addLayout(sign_in)
        lay.addWidget(self._hint("Needed for age-restricted videos: sign in to YouTube in that "
                                 "browser with an adult account. Firefox works best on Windows."))
        look = QFormLayout()
        self.theme = QComboBox()
        for key, label in THEMES.items():
            self.theme.addItem(label, key)
        self.theme.setCurrentIndex(max(self.theme.findData(settings.theme), 0))
        self.tile_size = QComboBox()
        for key, label in TILE_SIZES.items():
            self.tile_size.addItem(label, key)
        self.tile_size.setCurrentIndex(max(self.tile_size.findData(settings.tile_size), 0))
        self.backup_keep = QSpinBox()
        self.backup_keep.setRange(1, 365)
        self.backup_keep.setValue(settings.backup_keep)
        self.backup_keep.setSuffix(" days")
        look.addRow("Theme", self.theme)
        look.addRow("Tile size", self.tile_size)
        look.addRow("Keep daily backups for", self.backup_keep)
        lay.addLayout(look)
        lay.addWidget(self._hint("Backups of your sound list are made once a day. Deleted "
                                 "sounds stay in the trash for 30 days. Restore from "
                                 "Board → Restore a backup."))
        self.close_to_tray = QCheckBox("Closing the window keeps Slamdeck running in the tray")
        self.close_to_tray.setChecked(settings.close_to_tray)
        lay.addWidget(self.close_to_tray)
        lay.addWidget(self._hint("Hotkeys keep working while it's in the tray. Quit from the "
                                 "tray icon's menu. (Some Linux desktops have no tray; then "
                                 "closing quits.)"))
        if sys.platform == "linux":
            from slamdeck import desktop

            tools = QPushButton("Check optional system tools…")
            tools.clicked.connect(self._check_tools)
            row = QHBoxLayout()
            row.addWidget(tools)
            if desktop.appimage():
                self.menu_btn = QPushButton()
                self.menu_btn.clicked.connect(self._toggle_app_menu)
                self._show_menu_state()
                row.addWidget(self.menu_btn)
            row.addStretch(1)
            lay.addLayout(row)
        lay.addStretch(1)
        return tab

    def _show_menu_state(self) -> None:
        from slamdeck import desktop

        self.menu_btn.setText("Remove from app menu" if desktop.is_added() else "Add to app menu")

    def _toggle_app_menu(self) -> None:
        from slamdeck import desktop

        try:
            if desktop.is_added():
                desktop.remove()
            else:
                desktop.add()
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "App menu", str(exc))
        self._show_menu_state()

    def _check_tools(self) -> None:
        from slamdeck import sysdeps
        from slamdeck.ui.deps_dialog import DepsDialog

        gone = sysdeps.missing()
        if not gone:
            QMessageBox.information(self, "System tools", "Everything is installed.")
            return
        DepsDialog(gone, self).exec()

    def _remote_tab(self, settings: Settings) -> QWidget:
        from slamdeck import midi
        from slamdeck.remote import local_ip, new_token

        tab = QWidget()
        lay = QVBoxLayout(tab)
        box = QGroupBox("Phone remote")
        form = QFormLayout(box)
        self.remote_enabled = QCheckBox("Control Slamdeck from a phone or Stream Deck on my network")
        self.remote_enabled.setChecked(settings.remote_enabled)
        self.remote_port = QSpinBox()
        self.remote_port.setRange(1024, 65535)
        self.remote_port.setValue(settings.remote_port)
        self._token = settings.remote_token or new_token()
        self.remote_link = QLabel()
        self.remote_link.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.remote_link.setWordWrap(True)
        self.remote_qr = QLabel()
        new_key = QPushButton("New key (old links stop working)")
        form.addRow(self.remote_enabled)
        form.addRow("Port", self.remote_port)
        form.addRow("Link", self.remote_link)
        form.addRow("", self.remote_qr)
        form.addRow("", new_key)
        form.addRow(self._hint("Scan the code with your phone (same Wi-Fi). Anyone with the "
                               "link can play sounds, so keep it private. Stream Deck: use "
                               "an “API request” or “website” action with "
                               "…/api/play/&lt;sound&gt;, /api/stop, /api/fade or /api/random "
                               "plus ?key=…; sound links are in each tile's right-click menu."))
        if sys.platform == "win32":
            form.addRow(self._hint("Phone can't connect? Set your Wi-Fi or Ethernet to "
                                   "Private (Settings → Network & Internet → your "
                                   "connection). Windows Firewall blocks it on Public."))

        def refresh_link() -> None:
            url = f"http://{local_ip()}:{self.remote_port.value()}/?key={self._token}"
            on = self.remote_enabled.isChecked()
            self.remote_link.setText(url if on else "(off)")
            self.remote_qr.setPixmap(_qr_pixmap(url) if on else QPixmap())

        def regenerate() -> None:
            self._token = new_token()
            refresh_link()

        self.remote_enabled.toggled.connect(lambda _on: refresh_link())
        self.remote_port.valueChanged.connect(lambda _v: refresh_link())
        new_key.clicked.connect(regenerate)
        refresh_link()
        lay.addWidget(box)

        mbox = QGroupBox("MIDI")
        mform = QFormLayout(mbox)
        ok, why = midi.available()
        self.midi_enabled = QCheckBox("Trigger sounds from a MIDI controller")
        self.midi_enabled.setChecked(settings.midi_enabled and ok)
        self.midi_enabled.setEnabled(ok)
        self.midi_port = QComboBox()
        self.midi_port.addItem("All MIDI inputs", None)
        for name in midi.input_ports():
            self.midi_port.addItem(name, name)
        idx = self.midi_port.findData(settings.midi_port)
        if idx < 0 and settings.midi_port:
            self.midi_port.addItem(f"{settings.midi_port} (not connected)", settings.midi_port)
            idx = self.midi_port.count() - 1
        self.midi_port.setCurrentIndex(max(idx, 0))
        mform.addRow(self.midi_enabled)
        mform.addRow("Device", self.midi_port)
        mform.addRow(self._hint(why if not ok else
                                "Assign pads in each sound's Edit window (MIDI trigger → "
                                "Learn). Stream Deck can also send hotkeys or MIDI."))
        lay.addWidget(mbox)
        lay.addStretch(1)
        return tab

    def _update_tab(self, settings: Settings, on_check_updates) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        self.update_mode = QComboBox()
        for key, label in UPDATE_MODES.items():
            self.update_mode.addItem(label, key)
        self.update_mode.setCurrentIndex(max(self.update_mode.findData(settings.update_mode), 0))
        mode_row = QFormLayout()
        mode_row.addRow("When Slamdeck starts", self.update_mode)
        self.update_ytdlp = QCheckBox("Keep the YouTube downloader (yt-dlp) up to date")
        self.update_ytdlp.setToolTip("YouTube changes often; old yt-dlp versions stop working.")
        self.update_ytdlp.setChecked(settings.update_ytdlp)
        version_row = QHBoxLayout()
        version_row.addWidget(QLabel(f"Version {current_version()}"), 1)
        if on_check_updates is not None:
            check_btn = QPushButton("Check now")
            check_btn.clicked.connect(on_check_updates)
            version_row.addWidget(check_btn)
        lay.addLayout(mode_row)
        lay.addWidget(self.update_ytdlp)
        lay.addLayout(version_row)
        lay.addStretch(1)
        return tab

    def _sync_enabled(self) -> None:
        on = self.vmic.isChecked()
        self.vmic_source.setEnabled(on)
        self.vmic_hear.setEnabled(on)
        self.output.setEnabled(not on)
        self.monitor.setEnabled(not on)
        self.passthrough.setEnabled(not on)

    @staticmethod
    def _device_combo(devices: list[str], current: str | None, none_label: str) -> QComboBox:
        from slamdeck.audio import match_name

        box = QComboBox()
        box.addItem(none_label, None)
        for name in devices:
            box.addItem(name, name)
        current = match_name(current, devices) or current  # same device, other audio system
        if current and current not in devices:
            box.addItem(f"{current} (missing)", current)
        idx = box.findData(current)
        box.setCurrentIndex(max(idx, 0))
        return box

    def _save(self) -> None:
        # App hotkeys: no clashes with sounds or with each other.
        chosen: dict[str, str] = {}
        for bid, edit in self.app_hotkeys.items():
            combo, label = edit.combo, APP_HOTKEYS[bid][1]
            if not combo:
                continue
            owner = next((l for c, l in chosen.items() if c == combo), None)
            if owner is None:
                owner = next((x.name for x in self.library.sounds if x.hotkey == combo), None)
            if owner:
                QMessageBox.warning(self, "Hotkey in use",
                                    f"The {label} hotkey is already used by '{owner}'.")
                return
            chosen[combo] = label
        ptt = self.ptt_key.combo
        if self.ptt_enabled.isChecked() and ptt and self.library.find_hotkey_owner(ptt):
            QMessageBox.warning(self, "Hotkey in use", "The push-to-talk key is also a Slamdeck "
                                "hotkey; pick a different one.")
            return
        s = self.settings
        for bid, edit in self.app_hotkeys.items():
            setattr(s, APP_HOTKEYS[bid][0], edit.combo)
        s.fade_seconds = self.fade_seconds.value()
        s.ptt_enabled = self.ptt_enabled.isChecked()
        s.ptt_key = ptt
        s.ptt_release_delay = self.ptt_delay.value()
        s.mic_passthrough_device = self.passthrough.currentData()
        s.close_to_tray = self.close_to_tray.isChecked()
        s.normalize = self.normalize.isChecked()
        s.theme = self.theme.currentData()
        s.tile_size = self.tile_size.currentData()
        s.backup_keep = self.backup_keep.value()
        s.remote_enabled = self.remote_enabled.isChecked()
        s.remote_port = self.remote_port.value()
        s.remote_token = self._token
        s.midi_enabled = self.midi_enabled.isChecked()
        s.midi_port = self.midi_port.currentData()
        checked = self.mode_group.checkedButton()
        s.play_mode = checked.property("mode") if checked else "overlap"
        s.max_voices = self.max_voices.value()
        s.master_volume = self.master.gain()
        s.monitor_volume = self.monitor_volume.gain()
        s.output_device = self.output.currentData()
        s.monitor_device = self.monitor.currentData()
        s.audio_buffer = self.buffer.currentData()
        s.windows_audio = self.windows_audio.currentData()
        s.virtual_mic = self.vmic.isChecked()
        if virtualmic.available():
            s.virtual_mic_source = self.vmic_source.currentData()
        s.virtual_mic_hear = self.vmic_hear.isChecked()
        s.update_mode = self.update_mode.currentData()
        s.show_thumbnails = self.show_thumbnails.isChecked()
        s.cookies_browser = self.cookies_browser.currentData()
        s.update_ytdlp = self.update_ytdlp.isChecked()
        self.accept()

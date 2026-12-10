"""Dialogs: edit a sound (name, trim, volume, hotkey) and the options menu."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QRadioButton, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from slamdeck import virtualmic
from slamdeck.audio import AudioEngine, output_devices
from slamdeck.config import PLAY_MODES, UPDATE_MODES, Library, Settings, Sound
from slamdeck.hotkeys import HotkeyManager
from slamdeck.media import clamp_range, duration, prepare_clip
from slamdeck.updater import current_version
from slamdeck.ui.widgets import HotkeyEdit, WaveformWidget

PREVIEW_KEY = "__preview__"
MAX_VOLUME_PERCENT = 1000  # volume sliders can boost up to 10x (loud sounds will distort)


def _volume_slider(value: float) -> QSlider:
    s = QSlider(Qt.Horizontal)
    s.setRange(0, MAX_VOLUME_PERCENT)
    s.setTickPosition(QSlider.TicksBelow)
    s.setTickInterval(100)
    s.setPageStep(10)
    s.setValue(int(round(value * 100)))
    return s


class SoundDialog(QDialog):
    """Rename, trim, set volume and bind a hotkey for one sound."""

    def __init__(self, sound: Sound, data, library: Library, engine: AudioEngine,
                 hotkeys: HotkeyManager, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Edit sound - {sound.name}")
        self.resize(720, 380)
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
        self.volume = _volume_slider(sound.volume)
        self.volume_label = QLabel()
        self.hotkey = HotkeyEdit(hotkeys, sound.hotkey)

        trim_row = QHBoxLayout()
        trim_row.addWidget(QLabel("Start"))
        trim_row.addWidget(self.start_spin)
        trim_row.addWidget(QLabel("End"))
        trim_row.addWidget(self.end_spin)
        trim_row.addWidget(self.length_label, 1)
        trim_row.addWidget(self.reset_btn)
        trim_row.addWidget(self.preview_btn)

        vol_row = QHBoxLayout()
        vol_row.addWidget(self.volume, 1)
        vol_row.addWidget(self.volume_label)

        form = QFormLayout()
        form.addRow("Name", self.name_edit)
        form.addRow("Volume", vol_row)
        form.addRow("Hotkey", self.hotkey)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Drag the green (start) and red (end) markers to trim."))
        lay.addWidget(self.wave, 1)
        lay.addLayout(trim_row)
        lay.addLayout(form)
        lay.addWidget(buttons)

        self.wave.rangeChanged.connect(self._from_wave)
        self.start_spin.valueChanged.connect(self._from_spins)
        self.end_spin.valueChanged.connect(self._from_spins)
        self.reset_btn.clicked.connect(lambda: self._set_range(0.0, total))
        self.preview_btn.clicked.connect(self._toggle_preview)
        self.volume.valueChanged.connect(self._update_labels)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(30)
        self._update_labels()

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
        self.volume_label.setText(f"{self.volume.value()}%")

    def _toggle_preview(self) -> None:
        if PREVIEW_KEY in self.engine.playing_keys():
            self.engine.stop(PREVIEW_KEY)
            return
        clip = prepare_clip(self.data, self.start_spin.value(), self.end_spin.value())
        self.engine.play(PREVIEW_KEY, clip, self.volume.value() / 100, "restart")

    def _tick(self) -> None:
        pos = self.engine.position(PREVIEW_KEY)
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
        s.volume = self.volume.value() / 100
        s.hotkey = combo
        self.accept()

    def done(self, result: int) -> None:
        self._timer.stop()
        self.engine.stop(PREVIEW_KEY)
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
        self.master = _volume_slider(settings.master_volume)
        self.master_label = QLabel(f"{self.master.value()}%")
        self.master.valueChanged.connect(lambda v: self.master_label.setText(f"{v}%"))
        master_row = QHBoxLayout()
        master_row.addWidget(self.master, 1)
        master_row.addWidget(self.master_label)

        self.buffer = QComboBox()
        for key, label in (("small", "Small - lowest delay"), ("normal", "Normal"),
                           ("large", "Large - use if you hear crackling")):
            self.buffer.addItem(label, key)
        self.buffer.setCurrentIndex(max(self.buffer.findData(settings.audio_buffer), 0))

        devices = output_devices()
        self.output = self._device_combo(devices, settings.output_device, "System default")
        self.monitor = self._device_combo(devices, settings.monitor_device, "None")
        self.stop_all = HotkeyEdit(hotkeys, settings.stop_all_hotkey)

        form = QFormLayout()
        form.addRow("Max sounds at once", self.max_voices)
        form.addRow("Master volume", master_row)
        form.addRow("Audio buffer", self.buffer)
        form.addRow("Output device", self.output)
        form.addRow("Also play on", self.monitor)
        form.addRow("Stop-all hotkey", self.stop_all)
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
        tabs.addTab(self._mic_tab(settings), "Microphone")
        tabs.addTab(self._youtube_tab(settings), "YouTube")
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
                    "On Windows, install a virtual cable (e.g. VB-Audio Cable). Set Output "
                    "device to “CABLE Input” and Also play on to your headphones, then pick "
                    "“CABLE Output” as your mic in Discord.<br><br>To mix your real mic in: "
                    "Sound settings → More sound settings → Recording → your mic → Properties → "
                    "Listen → tick “Listen to this device” and choose “CABLE Input”."))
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

        form = QFormLayout()
        form.addRow("Mix in my mic", self.vmic_source)
        lay.addWidget(self.vmic)
        lay.addLayout(form)
        lay.addWidget(self.vmic_hear)
        if virtualmic.available():
            lay.addWidget(self._hint(
                f"Your sounds and your real mic are combined into “{virtualmic.MIC_LABEL}”. "
                "Choose it as the input device in Discord or your game. You hear the sounds "
                "but not your own voice.<br><br>Turn off noise suppression in Discord "
                "(Krisp), or it may filter out the sounds. While this is on, the Output "
                "device settings on the Playback tab are not used."))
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

    @staticmethod
    def _device_combo(devices: list[str], current: str | None, none_label: str) -> QComboBox:
        box = QComboBox()
        box.addItem(none_label, None)
        for name in devices:
            box.addItem(name, name)
        if current and current not in devices:
            box.addItem(f"{current} (missing)", current)
        idx = box.findData(current)
        box.setCurrentIndex(max(idx, 0))
        return box

    def _save(self) -> None:
        combo = self.stop_all.combo
        owner = self.library.find_hotkey_owner(combo, ignore_id="__stop_all__")
        if owner:
            QMessageBox.warning(self, "Hotkey in use", f"That hotkey is already used by '{owner}'.")
            return
        s = self.settings
        checked = self.mode_group.checkedButton()
        s.play_mode = checked.property("mode") if checked else "overlap"
        s.max_voices = self.max_voices.value()
        s.master_volume = self.master.value() / 100
        s.output_device = self.output.currentData()
        s.monitor_device = self.monitor.currentData()
        s.stop_all_hotkey = combo
        s.audio_buffer = self.buffer.currentData()
        s.virtual_mic = self.vmic.isChecked()
        if virtualmic.available():
            s.virtual_mic_source = self.vmic_source.currentData()
        s.virtual_mic_hear = self.vmic_hear.isChecked()
        s.update_mode = self.update_mode.currentData()
        s.show_thumbnails = self.show_thumbnails.isChecked()
        s.update_ytdlp = self.update_ytdlp.isChecked()
        self.accept()

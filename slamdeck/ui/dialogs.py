"""Dialogs: edit a sound (name, trim, volume, hotkey), download from YouTube, options."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QRadioButton, QSlider, QSpinBox, QVBoxLayout,
)

from slamdeck.audio import AudioEngine, output_devices
from slamdeck.config import PLAY_MODES, Library, Settings, Sound
from slamdeck.downloader import start_download
from slamdeck.hotkeys import HotkeyManager
from slamdeck.media import clamp_range, duration, trim
from slamdeck.ui.widgets import HotkeyEdit, WaveformWidget

PREVIEW_KEY = "__preview__"


def _volume_slider(value: float) -> QSlider:
    s = QSlider(Qt.Horizontal)
    s.setRange(0, 200)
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
        clip = trim(self.data, self.start_spin.value(), self.end_spin.value())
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


class DownloadDialog(QDialog):
    """Paste a YouTube link and download its audio."""

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add from YouTube")
        self.resize(520, 140)
        self.library = library
        self.result_path: str | None = None
        self.result_title: str = ""
        self._thread = None
        self._worker = None

        self.url = QLineEdit()
        self.url.setPlaceholderText("https://www.youtube.com/watch?v=…")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.hide()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.go_btn = QPushButton("Download")
        self.go_btn.setDefault(True)
        self.cancel_btn = QPushButton("Cancel")

        row = QHBoxLayout()
        row.addWidget(self.status, 1)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.go_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Video link:"))
        lay.addWidget(self.url)
        lay.addWidget(self.progress)
        lay.addLayout(row)

        self.go_btn.clicked.connect(self._start)
        self.cancel_btn.clicked.connect(self.reject)

    def _start(self) -> None:
        url = self.url.text().strip()
        if not url:
            return
        self.go_btn.setEnabled(False)
        self.url.setEnabled(False)
        self.progress.show()
        self.progress.setValue(0)
        self.status.setText("Downloading…")
        # Parent the thread to the main window so a cancelled download that is still
        # finishing up doesn't get destroyed along with this dialog.
        owner = self.parent() or self
        self._thread, self._worker = start_download(url, self.library.sounds_dir, owner)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)

    def _on_progress(self, frac: float) -> None:
        if frac < 0:
            self.progress.setRange(0, 0)  # busy indicator
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(frac * 1000))

    def _on_done(self, path: str, title: str) -> None:
        self.result_path, self.result_title = path, title
        self.accept()

    def _on_failed(self, msg: str) -> None:
        self.progress.hide()
        self.status.setText(f"Failed: {msg}")
        self.go_btn.setEnabled(True)
        self.url.setEnabled(True)

    def reject(self) -> None:
        if self._worker is not None and self._thread is not None and self._thread.isRunning():
            self._worker.cancel()
            self._thread.wait(5000)
        super().reject()


class SettingsDialog(QDialog):
    """The Options menu."""

    def __init__(self, settings: Settings, library: Library, hotkeys: HotkeyManager, parent=None):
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

        devices = output_devices()
        self.output = self._device_combo(devices, settings.output_device, "System default")
        self.monitor = self._device_combo(devices, settings.monitor_device, "None")
        self.stop_all = HotkeyEdit(hotkeys, settings.stop_all_hotkey)

        form = QFormLayout()
        form.addRow("Max sounds at once", self.max_voices)
        form.addRow("Master volume", master_row)
        form.addRow("Output device", self.output)
        form.addRow("Also play on", self.monitor)
        form.addRow("Stop-all hotkey", self.stop_all)
        hint = QLabel("Tip: send the output to a virtual mic / loopback device and pick your "
                      "headphones under 'Also play on' to hear what you play.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(mode_box)
        lay.addLayout(form)
        lay.addWidget(hint)
        lay.addWidget(buttons)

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
        self.accept()

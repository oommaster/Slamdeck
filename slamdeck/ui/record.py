"""Record a new clip from a microphone or the desktop audio."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QVBoxLayout,
)

from slamdeck.boardio import unique_path
from slamdeck.config import Library
from slamdeck.recorder import MAX_SECONDS, Recorder, list_sources, write_wav


class RecordDialog(QDialog):
    """On success, result_path is the saved WAV and result_name its name."""

    def __init__(self, library: Library, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Record a sound")
        self.resize(480, 200)
        self.library = library
        self.recorder = Recorder()
        self.result_path: Path | None = None
        self.result_name = ""

        self.source = QComboBox()
        try:
            sources = list_sources()
        except Exception as exc:
            sources = []
            QMessageBox.warning(self, "No recording sources", str(exc))
        for src in sources:
            self.source.addItem(src.label, src)
        self.name = QLineEdit(time.strftime("Recording %H-%M-%S"))
        self.level = QProgressBar()
        self.level.setRange(0, 100)
        self.level.setTextVisible(False)
        self.clock = QLabel("0:00")
        self.record_btn = QPushButton("● Record")
        self.cancel_btn = QPushButton("Cancel")

        form = QFormLayout()
        form.addRow("Record from", self.source)
        form.addRow("Name", self.name)
        meter = QHBoxLayout()
        meter.addWidget(self.level, 1)
        meter.addWidget(self.clock)
        form.addRow("Level", meter)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.record_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        hint = QLabel("<small>“Desktop audio” records whatever your computer is playing. "
                      "On Windows, enable “Stereo Mix” in Sound settings to record it.</small>")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addLayout(buttons)

        self.record_btn.clicked.connect(self._toggle)
        self.cancel_btn.clicked.connect(self.reject)
        self.record_btn.setEnabled(self.source.count() > 0)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def _toggle(self) -> None:
        if self.recorder.recording:
            self._finish()
            return
        src = self.source.currentData()
        try:
            self.recorder.start(src)
        except Exception as exc:
            QMessageBox.warning(self, "Can't record", str(exc))
            return
        self.source.setEnabled(False)
        self.record_btn.setText("■ Stop and save")
        self._timer.start(50)

    def _tick(self) -> None:
        t = self.recorder.elapsed
        self.clock.setText(f"{int(t) // 60}:{int(t) % 60:02d}")
        self.level.setValue(int(min(self.recorder.peak, 1.0) * 100))
        if self.recorder.error:
            self._timer.stop()
            self.recorder.stop()
            QMessageBox.warning(self, "Recording failed", self.recorder.error)
            self.reject()
        elif t >= MAX_SECONDS:
            self._finish()

    def _finish(self) -> None:
        self._timer.stop()
        data = self.recorder.stop()
        if len(data) == 0:
            QMessageBox.warning(self, "Nothing recorded", "No audio came in from that source.")
            self.reject()
            return
        self.library.sounds_dir.mkdir(parents=True, exist_ok=True)
        name = self.name.text().strip() or "Recording"
        safe = "".join(c if c.isalnum() or c in " -_()" else "_" for c in name)
        path = unique_path(self.library.sounds_dir, f"{safe}.wav")
        write_wav(path, data)
        self.result_path, self.result_name = path, name
        self.accept()

    def done(self, result: int) -> None:
        self._timer.stop()
        if self.recorder.recording:
            self.recorder.stop()
        super().done(result)

"""Type text, pick a voice, and turn it into a sound."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QSlider, QVBoxLayout,
)

from slamdeck import tts
from slamdeck.audio import AudioEngine
from slamdeck.boardio import unique_path
from slamdeck.config import Library
from slamdeck.media import decode, fade_edges

PREVIEW_KEY = "__tts_preview__"


class TTSDialog(QDialog):
    """On success, result_path is the saved WAV and result_name its name."""

    def __init__(self, library: Library, engine: AudioEngine, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Text to speech")
        self.resize(520, 340)
        self.library = library
        self.engine = engine
        self.result_path: Path | None = None
        self.result_name = ""

        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Type what it should say…")
        self.voice = QComboBox()
        self.rate = QSlider(Qt.Horizontal)
        self.rate.setRange(-10, 10)
        self.rate.setTickPosition(QSlider.TicksBelow)
        self.rate.setTickInterval(5)
        self.name = QLineEdit()
        self.name.setPlaceholderText("(uses the start of the text)")
        self.preview_btn = QPushButton("▶ Preview")
        self.add_btn = QPushButton("Add sound")
        cancel = QPushButton("Cancel")

        form = QFormLayout()
        form.addRow("Voice", self.voice)
        form.addRow("Speed", self.rate)
        form.addRow("Name", self.name)
        buttons = QHBoxLayout()
        buttons.addWidget(self.preview_btn)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.add_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text, 1)
        lay.addLayout(form)
        lay.addWidget(QLabel("<small>Pitch, echo and other effects can be added afterwards "
                             "in the sound's Edit window.</small>"))
        lay.addLayout(buttons)

        self.preview_btn.clicked.connect(self._preview)
        self.add_btn.clicked.connect(self._add)
        cancel.clicked.connect(self.reject)

        if tts.backend() is None:
            for w in (self.preview_btn, self.add_btn, self.voice):
                w.setEnabled(False)
            lay.insertWidget(0, QLabel(f"<b>Text to speech isn't available.</b> {tts.install_hint()}"))
        else:
            for vid, label in tts.voices():
                self.voice.addItem(label, vid)

    def _speak(self, out: Path) -> bool:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            tts.synthesize(self.text.toPlainText(), self.voice.currentData() or "",
                           self.rate.value(), out)
            return True
        except Exception as exc:
            QMessageBox.warning(self, "Text to speech", str(exc))
            return False
        finally:
            QApplication.restoreOverrideCursor()

    def _preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "preview.wav"
            if self._speak(out):
                self.engine.play(PREVIEW_KEY, fade_edges(decode(out)), 1.0, "restart")

    def _add(self) -> None:
        text = self.text.toPlainText().strip()
        name = self.name.text().strip() or (text[:30] + ("…" if len(text) > 30 else ""))
        self.library.sounds_dir.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in name)[:40] or "speech"
        out = unique_path(self.library.sounds_dir, f"{safe} {time.strftime('%H%M%S')}.wav")
        if self._speak(out):
            self.result_path, self.result_name = out, name or "Speech"
            self.accept()

    def done(self, result: int) -> None:
        self.engine.stop(PREVIEW_KEY)
        super().done(result)

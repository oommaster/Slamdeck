"""Reusable widgets: the waveform trimmer and the hotkey recorder."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QSpinBox, QWidget

from slamdeck.hotkeys import HotkeyManager, display_combo
from slamdeck.media import duration, peaks
from slamdeck.volume import (
    MAX_VOLUME_PERCENT, SLIDER_STEPS, percent_to_slider, slider_to_percent,
)


class WaveformWidget(QWidget):
    """Shows a clip's waveform with draggable start/end handles and a playhead.

    Drag a handle to move it; click elsewhere to move the closer handle there. The strip
    along the bottom is a seek bar: click or drag it to place the playhead, which is
    where Preview starts. Times are absolute (seconds into the file), so moving the trim
    handles doesn't move the playhead.
    """

    rangeChanged = Signal(float, float)
    seeked = Signal(float)  # the playhead was placed here by the user
    SEEK_BAR = 16  # height of the seek strip, px

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(130)
        self.setMouseTracking(True)
        self._data = np.zeros((0, 2), dtype=np.float32)
        self._peaks = np.zeros(0)
        self._total = 0.0
        self.start = 0.0
        self.end = 0.0
        self.playhead: float | None = None  # while previewing
        self.cursor: float | None = None  # placed by the user; None = the start handle
        self._drag: str | None = None

    def set_data(self, data: np.ndarray) -> None:
        self._data = data
        self._total = duration(data)
        self._peaks = np.zeros(0)
        self.update()

    def set_range(self, start: float, end: float) -> None:
        self.start, self.end = start, end
        self.update()

    def set_playhead(self, seconds: float | None) -> None:
        if seconds != self.playhead:
            self.playhead = seconds
            self.update()

    def play_from(self) -> float:
        """Where Preview should start: the playhead if it's inside the trim, else start."""
        if self.cursor is not None and self.start <= self.cursor < self.end:
            return self.cursor
        return self.start

    # geometry helpers
    def _x(self, t: float) -> float:
        return 0.0 if self._total <= 0 else t / self._total * self.width()

    def _t(self, x: float) -> float:
        return min(max(x / max(self.width(), 1) * self._total, 0.0), self._total)

    def resizeEvent(self, event):
        self._peaks = np.zeros(0)
        super().resizeEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        w, h = self.width(), self.height()
        wave_h = h - self.SEEK_BAR
        p.fillRect(self.rect(), QColor("#1e1f24"))
        if len(self._peaks) != w and self._total > 0:
            self._peaks = peaks(self._data, w)
        mid = wave_h / 2
        x0, x1 = self._x(self.start), self._x(self.end)
        for x, v in enumerate(self._peaks):
            inside = x0 <= x <= x1
            p.setPen(QColor("#4fc3f7") if inside else QColor("#4a5560"))
            half = max(v * (wave_h / 2 - 4), 0.5)
            p.drawLine(x, int(mid - half), x, int(mid + half))
        # dim the trimmed-away parts
        shade = QColor(0, 0, 0, 120)
        p.fillRect(QRectF(0, 0, x0, wave_h), shade)
        p.fillRect(QRectF(x1, 0, w - x1, wave_h), shade)
        for x, color in ((x0, "#66bb6a"), (x1, "#ef5350")):
            p.setPen(QPen(QColor(color), 2))
            p.drawLine(int(x), 0, int(x), wave_h)
            p.fillRect(QRectF(x - 5, 0, 10, 10), QColor(color))
        # seek strip and playhead
        p.fillRect(QRectF(0, wave_h, w, self.SEEK_BAR), QColor("#2b2d33"))
        if self._drag == "cursor" or self.playhead is None:
            t, color = (self.cursor if self.cursor is not None else self.start), "#ffd54f"
        else:
            t, color = self.playhead, "#ffffff"
        px = int(self._x(t))
        p.setPen(QPen(QColor(color), 1))
        p.drawLine(px, 0, px, h)
        p.setBrush(QColor(color))
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF([QPointF(px - 6, h), QPointF(px + 6, h), QPointF(px, wave_h + 2)]))
        p.end()

    def _nearest(self, x: float) -> str:
        return "start" if abs(x - self._x(self.start)) <= abs(x - self._x(self.end)) else "end"

    def _in_seek_bar(self, y: float) -> bool:
        return y >= self.height() - self.SEEK_BAR

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or self._total <= 0:
            return
        x, y = e.position().x(), e.position().y()
        self._drag = "cursor" if self._in_seek_bar(y) else self._nearest(x)
        self._move(x)

    def mouseMoveEvent(self, e):
        x, y = e.position().x(), e.position().y()
        if self._drag:
            self._move(x)
        elif self._in_seek_bar(y):
            self.setCursor(Qt.PointingHandCursor)
        else:
            near = min(abs(x - self._x(self.start)), abs(x - self._x(self.end)))
            self.setCursor(Qt.SizeHorCursor if near < 6 else Qt.ArrowCursor)

    def mouseReleaseEvent(self, _e):
        was = self._drag
        self._drag = None
        if was == "cursor" and self.cursor is not None:
            self.seeked.emit(self.cursor)
        self.update()

    def _move(self, x: float) -> None:
        t = self._t(x)
        if self._drag == "cursor":
            self.cursor = t
            self.update()
            return
        if self._drag == "start":
            self.start = min(t, self.end)
        else:
            self.end = max(t, self.start)
        self.update()
        self.rangeChanged.emit(self.start, self.end)


class HotkeyEdit(QWidget):
    """Shows a combo with Record and Clear buttons. Recording uses the global listener."""

    changed = Signal(str)

    def __init__(self, hotkeys: HotkeyManager, combo: str = "", parent=None):
        super().__init__(parent)
        self._hotkeys = hotkeys
        self.combo = combo
        self._recording = False
        self.label = QLabel()
        self.label.setMinimumWidth(140)
        self.label.setStyleSheet("padding: 4px; border: 1px solid #555; border-radius: 4px;")
        self.record_btn = QPushButton("Record")
        self.clear_btn = QPushButton("Clear")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.label, 1)
        lay.addWidget(self.record_btn)
        lay.addWidget(self.clear_btn)
        self.record_btn.clicked.connect(self._toggle_record)
        self.clear_btn.clicked.connect(lambda: self.set_combo(""))
        hotkeys.captured.connect(self._on_captured)
        hotkeys.capture_progress.connect(self._on_progress)
        self._refresh()

    def set_combo(self, combo: str) -> None:
        self.combo = combo
        self._refresh()
        self.changed.emit(combo)

    def _refresh(self) -> None:
        self.label.setText(display_combo(self.combo) or "(none)")

    def _toggle_record(self) -> None:
        if self._recording:
            self._stop_recording()
            self._refresh()
            return
        if self._hotkeys.error:
            self.label.setText("Global hotkeys unavailable")
            return
        self._recording = True
        self.record_btn.setText("Cancel")
        self.label.setText("Press a key or combo…")
        self._hotkeys.begin_capture()

    def _stop_recording(self) -> None:
        self._recording = False
        self.record_btn.setText("Record")
        self._hotkeys.cancel_capture()

    def _on_progress(self, combo: str) -> None:
        if self._recording:
            self.label.setText(display_combo(combo) + " …")

    def _on_captured(self, combo: str) -> None:
        if self._recording:
            self._stop_recording()
            self.set_combo(combo)

    def hideEvent(self, e):
        if self._recording:
            self._stop_recording()
        super().hideEvent(e)


class VolumeControl(QWidget):
    """A volume slider plus a box to type an exact percentage (up to MAX_VOLUME_PERCENT).

    Over 100% boosts the sound; loud sounds then clip, which distorts them.
    """

    changed = Signal(float)  # gain, 1.0 = 100%

    def __init__(self, gain: float = 1.0, parent=None):
        super().__init__(parent)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, SLIDER_STEPS)
        self.slider.setTickPosition(QSlider.TicksBelow)
        self.slider.setTickInterval(250)  # ticks at 100% and 1000%
        self.slider.setPageStep(25)
        self.slider.setToolTip("Middle = 100%. The right half boosts (and distorts) the sound.")
        self.box = QSpinBox()
        self.box.setRange(0, MAX_VOLUME_PERCENT)
        self.box.setSuffix("%")
        self.box.setSingleStep(10)
        self.box.setKeyboardTracking(False)  # apply typed values on Enter / leaving the box
        self.box.setMinimumWidth(80)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.box)
        self.slider.valueChanged.connect(self._from_slider)
        self.box.valueChanged.connect(self._from_box)
        self.set_gain(gain)

    def gain(self) -> float:
        return self.box.value() / 100

    def set_gain(self, gain: float) -> None:
        percent = int(round(min(max(gain, 0.0), MAX_VOLUME_PERCENT / 100) * 100))
        self.box.blockSignals(True)
        self.slider.blockSignals(True)
        self.box.setValue(percent)
        self.slider.setValue(percent_to_slider(percent))
        self.box.blockSignals(False)
        self.slider.blockSignals(False)

    def _from_slider(self, pos: int) -> None:
        self.box.blockSignals(True)
        self.box.setValue(slider_to_percent(pos))
        self.box.blockSignals(False)
        self.changed.emit(self.gain())

    def _from_box(self, percent: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(percent_to_slider(percent))
        self.slider.blockSignals(False)
        self.changed.emit(self.gain())

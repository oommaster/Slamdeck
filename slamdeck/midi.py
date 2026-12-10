"""MIDI controllers (pads, keyboards, Stream Deck MIDI plugins) as sound triggers.

A binding is "note:<n>" (a key or pad pressed) or "cc:<n>" (a button sending a control
change). The channel is ignored, so a pad works whatever channel it's set to.
Needs the optional packages mido and python-rtmidi.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def available() -> tuple[bool, str]:
    try:
        import mido

        mido.get_input_names()
        return True, ""
    except ImportError:
        return False, "MIDI needs two extra packages: pip install mido python-rtmidi"
    except Exception as exc:
        return False, f"MIDI unavailable: {exc}"


def message_binding(msg) -> str | None:
    """The binding a MIDI message triggers, or None (releases, clock, etc.)."""
    kind = getattr(msg, "type", "")
    if kind == "note_on" and getattr(msg, "velocity", 0) > 0:
        return f"note:{msg.note}"
    if kind == "control_change" and getattr(msg, "value", 0) > 0:
        return f"cc:{msg.control}"
    return None


def display_binding(binding: str) -> str:
    if not binding:
        return ""
    kind, _, num = binding.partition(":")
    if not num.isdigit():
        return binding
    n = int(num)
    if kind == "note":
        return f"Note {NOTE_NAMES[n % 12]}{n // 12 - 1} ({n})"
    if kind == "cc":
        return f"CC {n}"
    return binding


def input_ports() -> list[str]:
    try:
        import mido

        return list(dict.fromkeys(mido.get_input_names()))
    except Exception:
        return []


class MidiListener(QObject):
    """Emits triggered(binding) for every press; learned(binding) once after learn()."""

    triggered = Signal(str)
    learned = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ports = []
        self._learning = False
        self._lock = threading.Lock()
        self.error: str | None = None

    def start(self, port: str | None) -> None:
        """Listen on one input, or on every input when port is None."""
        self.stop()
        self.error = None
        ok, why = available()
        if not ok:
            self.error = why
            return
        import mido

        names = [port] if port else input_ports()
        for name in names:
            try:
                self._ports.append(mido.open_input(name, callback=self.handle))
            except Exception as exc:
                self.error = f"Couldn't open MIDI input '{name}': {exc}"
        if not names:
            self.error = "No MIDI devices found."

    def stop(self) -> None:
        for p in self._ports:
            try:
                p.close()
            except Exception:
                pass
        self._ports = []

    @property
    def listening(self) -> int:
        return len(self._ports)

    def learn(self) -> None:
        with self._lock:
            self._learning = True

    def cancel_learn(self) -> None:
        with self._lock:
            self._learning = False

    def handle(self, msg) -> None:
        """Called on mido's thread; Qt queues the signals to the UI thread."""
        binding = message_binding(msg)
        if binding is None:
            return
        with self._lock:
            learning, self._learning = self._learning, False
        if learning:
            self.learned.emit(binding)
        else:
            self.triggered.emit(binding)

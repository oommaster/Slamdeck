"""Record new clips from a microphone or from what the computer is playing.

Linux (PipeWire/PulseAudio): `parec` records any source, including the "monitor" of an
output device, which is how desktop audio is captured. Elsewhere, sounddevice records
an input device (on Windows, desktop audio needs "Stereo Mix" or a virtual cable).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from slamdeck.media import CHANNELS, SAMPLE_RATE

MAX_SECONDS = 600  # stop by itself after 10 minutes


@dataclass(frozen=True)
class Source:
    id: str  # parec source name, or sounddevice device name
    label: str
    backend: str  # "parec" or "sounddevice"


def list_sources() -> list[Source]:
    """Microphones first, then desktop-audio sources where available."""
    out: list[Source] = []
    if sys.platform.startswith("linux") and shutil.which("parec") and shutil.which("pactl"):
        from slamdeck import virtualmic

        try:
            out += [Source("@DEFAULT_SOURCE@", "Default microphone", "parec")]
            out += [Source(n, f"Mic: {d}", "parec") for n, d in virtualmic.list_microphones()]
            out += [Source(n, f"Desktop audio: {d.removeprefix('Monitor of ')}", "parec")
                    for n, d in virtualmic.list_monitors()]
            return out
        except Exception:
            out = []
    from slamdeck.audio import input_devices

    return [Source(name, name, "sounddevice") for name in input_devices()]


def write_wav(path: Path, data: np.ndarray) -> None:
    """Save float32 stereo as a 16-bit WAV."""
    pcm = (np.clip(data, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(data.shape[1] if data.ndim == 2 else 1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())


class Recorder:
    """Start with start(source); stop() returns the audio as float32 (frames, 2)."""

    def __init__(self) -> None:
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._proc = None
        self._stream = None
        self._thread = None
        self._started = 0.0
        self._stopping = False
        self.peak = 0.0  # loudness of the latest audio, 0..1, for a level meter
        self.error: str | None = None

    @property
    def recording(self) -> bool:
        return self._proc is not None or self._stream is not None

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._started if self.recording else 0.0

    def _add(self, data: np.ndarray) -> None:
        if data.ndim == 1:
            data = data.reshape(-1, CHANNELS)
        if data.shape[1] == 1:
            data = np.repeat(data, CHANNELS, axis=1)
        with self._lock:
            self._chunks.append(np.array(data[:, :CHANNELS], dtype=np.float32))
        self.peak = float(np.abs(data).max()) if len(data) else 0.0

    def start(self, source: Source) -> None:
        self._chunks = []
        self.error = None
        self._stopping = False
        self._started = time.monotonic()
        if source.backend == "parec":
            cmd = ["parec", f"--device={source.id}", "--format=float32le",
                   f"--rate={SAMPLE_RATE}", f"--channels={CHANNELS}", "--latency-msec=50"]
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self._thread = threading.Thread(target=self._read_parec, daemon=True)
            self._thread.start()
        else:
            import sounddevice as sd

            from slamdeck.audio import _extra, resolve_device

            index = resolve_device(sd, source.id, "input")
            channels = min(int(sd.query_devices(index)["max_input_channels"]), CHANNELS)
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=channels, dtype="float32", device=index,
                callback=lambda indata, *_: self._add(indata.copy()),
                extra_settings=_extra(sd),
            )
            self._stream.start()

    def _read_parec(self) -> None:
        proc = self._proc
        frame_bytes = 4 * CHANNELS
        leftover = b""
        while True:
            block = proc.stdout.read(4800 * frame_bytes // 10)
            if not block:
                break
            block = leftover + block
            usable = len(block) - len(block) % frame_bytes
            leftover = block[usable:]
            self._add(np.frombuffer(block[:usable], dtype=np.float32))
            if self.elapsed > MAX_SECONDS:
                break
        if not self._stopping and proc.poll() not in (None, 0):
            self.error = proc.stderr.read().decode(errors="replace").strip() or "parec failed"

    def stop(self) -> np.ndarray:
        self._stopping = True
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            if self._thread is not None:
                self._thread.join(timeout=3)
            self._proc = self._thread = None
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        with self._lock:
            chunks, self._chunks = self._chunks, []
        self.peak = 0.0
        if not chunks:
            return np.zeros((0, CHANNELS), dtype=np.float32)
        return np.concatenate(chunks)

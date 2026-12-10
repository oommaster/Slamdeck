"""Real-time mixing and playback.

`Mixer` is pure numpy and holds the voices (sounds currently playing); it decides what
happens when a sound is triggered again (overlap / restart / toggle). `AudioEngine` owns one
mixer + output stream per device, so a sound can go to a virtual mic and your headphones
at the same time.
"""

from __future__ import annotations

import threading

import numpy as np

from slamdeck.media import CHANNELS, SAMPLE_RATE


class Voice:
    __slots__ = ("key", "data", "pos", "gain")

    def __init__(self, key: str, data: np.ndarray, gain: float):
        self.key = key
        self.data = data
        self.pos = 0
        self.gain = gain


class Mixer:
    def __init__(self, max_voices: int = 32):
        self.max_voices = max_voices
        self.master = 1.0
        self._voices: list[Voice] = []
        self._lock = threading.Lock()

    def play(self, key: str, data: np.ndarray, gain: float = 1.0, mode: str = "overlap") -> bool:
        """Trigger a sound. Returns True if it started, False if toggle mode stopped it."""
        with self._lock:
            playing = [v for v in self._voices if v.key == key]
            if mode == "toggle" and playing:
                self._voices = [v for v in self._voices if v.key != key]
                return False
            if mode in ("restart", "toggle"):
                self._voices = [v for v in self._voices if v.key != key]
            if len(data) == 0:
                return False
            self._voices.append(Voice(key, data, gain))
            # Drop the oldest voices if over the limit.
            if len(self._voices) > self.max_voices:
                self._voices = self._voices[-self.max_voices:]
            return True

    def stop(self, key: str | None = None) -> None:
        with self._lock:
            self._voices = [] if key is None else [v for v in self._voices if v.key != key]

    def is_playing(self, key: str) -> bool:
        with self._lock:
            return any(v.key == key for v in self._voices)

    def playing_keys(self) -> set[str]:
        with self._lock:
            return {v.key for v in self._voices}

    def position(self, key: str) -> float | None:
        """Seconds into the newest voice for `key`, or None if not playing."""
        with self._lock:
            for v in reversed(self._voices):
                if v.key == key:
                    return v.pos / SAMPLE_RATE
        return None

    def render(self, frames: int) -> np.ndarray:
        out = np.zeros((frames, CHANNELS), dtype=np.float32)
        with self._lock:
            alive = []
            for v in self._voices:
                chunk = v.data[v.pos: v.pos + frames]
                n = len(chunk)
                out[:n] += chunk * v.gain
                v.pos += n
                if v.pos < len(v.data):
                    alive.append(v)
            self._voices = alive
            master = self.master
        out *= master
        np.clip(out, -1.0, 1.0, out=out)
        return out


def output_devices() -> list[str]:
    """Names of the available output devices."""
    try:
        import sounddevice as sd

        return [d["name"] for d in sd.query_devices() if d["max_output_channels"] > 0]
    except Exception:
        return []


# Audio buffer presets: (frames per callback, target latency in seconds). Bigger buffers
# add delay but give Python more slack, which stops crackling from buffer underruns.
BUFFER_SIZES = {
    "small": (512, 0.03),
    "normal": (1024, 0.06),
    "large": (2048, 0.12),
}


class AudioEngine:
    def __init__(self) -> None:
        self._outputs: list[tuple[Mixer, object]] = []
        self.errors: list[str] = []
        self.underruns = 0  # times the sound card ran out of audio (heard as crackles)

    def configure(self, devices: list[str | None], max_voices: int, master: float,
                  buffer: str = "normal") -> None:
        """(Re)open one stream per device. None means the system default device."""
        self.close()
        self.errors = []
        self.underruns = 0
        blocksize, latency = BUFFER_SIZES.get(buffer, BUFFER_SIZES["normal"])
        try:
            import sounddevice as sd
        except Exception as exc:
            self.errors.append(f"Audio unavailable: {exc}")
            return
        seen = set()
        for dev in devices:
            if dev in seen:
                continue
            seen.add(dev)
            mixer = Mixer(max_voices)
            mixer.master = master

            def callback(outdata, frames, _time, status, mixer=mixer):
                if status.output_underflow:
                    self.underruns += 1
                outdata[:] = mixer.render(frames)

            try:
                stream = sd.OutputStream(
                    samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="float32",
                    device=dev, callback=callback, blocksize=blocksize, latency=latency,
                )
                stream.start()
            except Exception as exc:
                self.errors.append(f"Could not open '{dev or 'default'}': {exc}")
                continue
            self._outputs.append((mixer, stream))

    def close(self) -> None:
        for _, stream in self._outputs:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        self._outputs = []

    @property
    def mixers(self) -> list[Mixer]:
        return [m for m, _ in self._outputs]

    def set_master(self, value: float) -> None:
        for m in self.mixers:
            m.master = value

    def play(self, key: str, data: np.ndarray, gain: float, mode: str) -> None:
        for m in self.mixers:
            m.play(key, data, gain, mode)

    def stop(self, key: str | None = None) -> None:
        for m in self.mixers:
            m.stop(key)

    def playing_keys(self) -> set[str]:
        keys: set[str] = set()
        for m in self.mixers:
            keys |= m.playing_keys()
        return keys

    def position(self, key: str) -> float | None:
        mixers = self.mixers
        return mixers[0].position(key) if mixers else None

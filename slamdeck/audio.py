"""Real-time mixing and playback.

`Mixer` is pure numpy and holds the voices (sounds currently playing); it decides what
happens when a sound is triggered again (overlap / restart / toggle). `AudioEngine` owns one
mixer + output stream per device, so a sound can go to a virtual mic and your headphones
at the same time.
"""

from __future__ import annotations

import sys
import threading

import numpy as np

from slamdeck.media import CHANNELS, SAMPLE_RATE


class Voice:
    __slots__ = ("key", "data", "pos", "gain", "loop", "fade_left", "fade_len")

    def __init__(self, key: str, data: np.ndarray, gain: float, loop: bool = False):
        self.key = key
        self.data = data
        self.pos = 0
        self.gain = gain
        self.loop = loop
        self.fade_left: int | None = None  # frames left in a fade-out, None = not fading
        self.fade_len = 0

    def take(self, frames: int) -> np.ndarray:
        """The next `frames` frames (fewer at the end of a non-looping sound)."""
        n = len(self.data)
        if not self.loop:
            chunk = self.data[self.pos: self.pos + frames]
            self.pos += len(chunk)
            return chunk
        idx = (self.pos + np.arange(frames)) % n
        self.pos = (self.pos + frames) % n
        return self.data[idx]

    @property
    def finished(self) -> bool:
        if self.fade_left is not None and self.fade_left <= 0:
            return True
        return not self.loop and self.pos >= len(self.data)


class MicBuffer:
    """Thread-safe FIFO carrying live mic audio from the input stream to the output.

    Input and output run on separate clocks, so the buffer keeps about `target` frames:
    it waits until that much is queued before playing, and drops old audio if it grows
    too far ahead (which would otherwise add ever more delay).
    """

    def __init__(self, target: int = 2048, gain: float = 1.0):
        self.target = target
        self.gain = gain
        self._buf = np.zeros((0, CHANNELS), dtype=np.float32)
        self._primed = False
        self._lock = threading.Lock()

    def write(self, data: np.ndarray) -> None:
        data = np.asarray(data, dtype=np.float32)
        if data.ndim == 1:
            data = data[:, None]
        if data.shape[1] == 1:
            data = np.repeat(data, CHANNELS, axis=1)
        data = data[:, :CHANNELS]
        with self._lock:
            self._buf = np.concatenate([self._buf, data])
            if len(self._buf) > self.target * 4:
                self._buf = self._buf[-self.target:]

    def read(self, frames: int) -> np.ndarray:
        out = np.zeros((frames, CHANNELS), dtype=np.float32)
        with self._lock:
            if not self._primed:
                if len(self._buf) < self.target:
                    return out
                self._primed = True
            n = min(frames, len(self._buf))
            out[:n] = self._buf[:n]
            self._buf = self._buf[n:]
            if n < frames:
                self._primed = False  # ran dry: build the cushion up again
        return out * self.gain if self.gain != 1.0 else out

    @property
    def queued(self) -> int:
        with self._lock:
            return len(self._buf)


class Mixer:
    def __init__(self, max_voices: int = 32):
        self.max_voices = max_voices
        self.master = 1.0
        self.level = 1.0  # this output's own volume on top of master (headphones)
        self.mic: MicBuffer | None = None  # live mic mixed in (not affected by master)
        self._voices: list[Voice] = []
        self._lock = threading.Lock()

    def play(self, key: str, data: np.ndarray, gain: float = 1.0, mode: str = "overlap",
             loop: bool = False) -> bool:
        """Trigger a sound. Returns True if it started, False if it was stopped instead.

        Looping sounds always toggle: triggering one that is playing stops it.
        """
        with self._lock:
            playing = [v for v in self._voices if v.key == key]
            if (mode == "toggle" or loop) and playing:
                self._voices = [v for v in self._voices if v.key != key]
                return False
            if mode in ("restart", "toggle"):
                self._voices = [v for v in self._voices if v.key != key]
            if len(data) == 0:
                return False
            self._voices.append(Voice(key, data, gain, loop))
            # Drop the oldest voices if over the limit.
            if len(self._voices) > self.max_voices:
                self._voices = self._voices[-self.max_voices:]
            return True

    def stop(self, key: str | None = None) -> None:
        with self._lock:
            self._voices = [] if key is None else [v for v in self._voices if v.key != key]

    def fade_out(self, seconds: float, key: str | None = None) -> None:
        """Fade sounds (all, or one) to silence over `seconds`, then stop them."""
        frames = max(int(seconds * SAMPLE_RATE), 1)
        with self._lock:
            for v in self._voices:
                if key is None or v.key == key:
                    if v.fade_left is None or v.fade_left > frames:
                        v.fade_left = v.fade_len = frames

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
                chunk = v.take(frames)
                n = len(chunk)
                if v.fade_left is not None:
                    left = v.fade_left - np.arange(n, dtype=np.float32)
                    ramp = np.clip(left / v.fade_len, 0.0, 1.0)
                    out[:n] += chunk * (v.gain * ramp)[:, None]
                    v.fade_left -= n
                else:
                    out[:n] += chunk * v.gain
                if not v.finished:
                    alive.append(v)
            self._voices = alive
            master, level = self.master, self.level
        out *= master
        if self.mic is not None:
            out += self.mic.read(frames)
        np.clip(out, -1.0, 1.0, out=out)
        # Headphone volume last, after clipping: a sound boosted to 5000% is clipped to
        # full scale like everyone else hears it, and 1% then really is 1% of that.
        if level != 1.0:
            out *= level
        return out


# Windows audio system: "wasapi" (less delay) or "mme" (oldest, most compatible).
_windows_api = "wasapi"
_API_NAMES = {"wasapi": "Windows WASAPI", "mme": "MME"}


def set_windows_api(name: str) -> None:
    global _windows_api
    _windows_api = name if name in _API_NAMES else "wasapi"


def _hostapi(sd, api: str | None = None):
    """Index of the host API to use: on Windows the chosen one, elsewhere the default."""
    if sys.platform == "win32":
        wanted = _API_NAMES[api or _windows_api]
        try:
            for i, h in enumerate(sd.query_hostapis()):
                if h["name"] == wanted:
                    return i
        except Exception:
            pass
    try:
        return sd.default.hostapi
    except Exception:
        return None


def _devices(sd, kind: str, hostapi="chosen") -> list[tuple[int, str]]:
    """(index, name) of devices of one kind, on one host API.

    Windows lists every device once per host API (MME, DirectSound, WASAPI...), and
    opening by name then fails as ambiguous; sticking to one host API avoids that.
    """
    if hostapi == "chosen":
        hostapi = _hostapi(sd)
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d[f"max_{kind}_channels"] > 0 and (hostapi is None or d["hostapi"] == hostapi):
            out.append((i, d["name"]))
    return out


def match_name(saved: str | None, names: list[str]) -> str | None:
    """The device in `names` that `saved` refers to.

    Exact match first. Otherwise one name may be a cut-off version of the other: MME
    shortens names to 31 characters ("CABLE Input (VB-Audio Virtual C") while WASAPI
    gives them in full, so settings saved under one still work under the other.
    """
    if not saved:
        return None
    if saved in names:
        return saved
    close = [n for n in names if n.startswith(saved) or saved.startswith(n)]
    return close[0] if len(close) == 1 else None


def resolve_device(sd, name: str | None, kind: str, hostapi="chosen"):
    """A device index for `name` (None = the system default)."""
    if hostapi == "chosen":
        hostapi = _hostapi(sd)
    devices = _devices(sd, kind, hostapi)
    if name is None:
        try:
            if hostapi is not None and hostapi != sd.default.hostapi:
                index = sd.query_hostapis(hostapi)[f"default_{kind}_device"]
                return index if index >= 0 else None
        except Exception:
            pass
        return None
    found = match_name(name, [n for _, n in devices])
    for index, dev_name in devices:
        if dev_name == found:
            return index
    raise ValueError(f"'{name}' is not connected")


def output_devices() -> list[str]:
    """Names of the available output devices."""
    try:
        import sounddevice as sd

        return [name for _, name in _devices(sd, "output")]
    except Exception:
        return []


def input_devices() -> list[str]:
    """Names of the available input devices (microphones)."""
    try:
        import sounddevice as sd

        return [name for _, name in _devices(sd, "input")]
    except Exception:
        return []


def default_device_name(kind: str) -> str | None:
    """Name of the system default output or input device ("output" / "input")."""
    try:
        import sounddevice as sd

        index = resolve_device(sd, None, kind)
        return sd.query_devices(index if index is not None else None, kind=kind)["name"]
    except Exception:
        return None


def _apis_to_try(sd) -> list:
    """The chosen host API, then MME as a fallback if WASAPI won't open a device."""
    first = _hostapi(sd)
    apis = [first]
    if sys.platform == "win32" and _windows_api != "mme":
        mme = _hostapi(sd, "mme")
        if mme != first:
            apis.append(mme)
    return apis


def _open_stream(sd, cls, name: str | None, kind: str, **kwargs):
    """Open and start a stream on `name`, trying each host API in turn."""
    error = None
    for hostapi in _apis_to_try(sd):
        try:
            stream = cls(device=resolve_device(sd, name, kind, hostapi),
                         extra_settings=_extra(sd, hostapi), **kwargs)
            stream.start()
            return stream
        except Exception as exc:
            error = error or exc
    raise error


def _extra(sd, hostapi="chosen"):
    """On Windows WASAPI, let the system convert sample rates (else 48 kHz may fail)."""
    if hostapi == "chosen":
        hostapi = _hostapi(sd)
    try:
        if hostapi is not None and sd.query_hostapis(hostapi)["name"] == "Windows WASAPI":
            return sd.WasapiSettings(auto_convert=True)
    except Exception:
        pass
    return None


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
        self._monitors: list[Mixer] = []  # mixers playing on your headphones
        self._config_key = None  # what the open streams were opened with
        self._mic_stream = None
        self.errors: list[str] = []
        self.underruns = 0  # times the sound card ran out of audio (heard as crackles)

    def configure(self, devices: list[str | None], max_voices: int, master: float,
                  buffer: str = "normal", mic_device: str | None = None,
                  monitor: float = 1.0) -> None:
        """(Re)open one stream per device. None means the system default device.

        mic_device: a microphone mixed live into the first device only (so a monitor
        device plays just the sounds and you don't hear yourself).
        monitor: extra volume for the devices after the first (your headphones).
        """
        key = (tuple(devices), max_voices, buffer, mic_device, _windows_api)
        if key == self._config_key and self._outputs:
            # Same devices: just change the volumes. Reopening the streams makes a blip.
            self.set_master(master)
            self.set_monitor(monitor)
            return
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
        for i, dev in enumerate(devices):
            if dev in seen:
                continue
            seen.add(dev)
            is_monitor = i > 0  # by its place in `devices`, not by which ones opened
            mixer = Mixer(max_voices)
            mixer.master = master
            mixer.level = monitor if is_monitor else 1.0

            def callback(outdata, frames, _time, status, mixer=mixer):
                if status.output_underflow:
                    self.underruns += 1
                outdata[:] = mixer.render(frames)

            try:
                stream = _open_stream(
                    sd, sd.OutputStream, dev, "output", samplerate=SAMPLE_RATE,
                    channels=CHANNELS, dtype="float32", callback=callback,
                    blocksize=blocksize, latency=latency,
                )
            except Exception as exc:
                self.errors.append(f"Could not open '{dev or 'default'}': {exc}")
                continue
            self._outputs.append((mixer, stream))
            if is_monitor:
                self._monitors.append(mixer)
        if mic_device and self._outputs and not self._monitors_only():
            self._open_mic(sd, mic_device, blocksize, latency)
        # Retry next time if anything failed to open.
        self._config_key = None if self.errors else key

    def _open_mic(self, sd, name: str, blocksize: int, latency: float) -> None:
        buf = MicBuffer(target=blocksize * 2)

        def callback(indata, _frames, _time, _status):
            buf.write(indata)

        stream, error = None, None
        for hostapi in _apis_to_try(sd):
            try:
                index = resolve_device(sd, name, "input", hostapi)
                channels = min(int(sd.query_devices(index)["max_input_channels"]), CHANNELS)
                stream = sd.InputStream(
                    samplerate=SAMPLE_RATE, channels=channels, dtype="float32", device=index,
                    callback=callback, blocksize=blocksize, latency=latency,
                    extra_settings=_extra(sd, hostapi),
                )
                stream.start()
                break
            except Exception as exc:
                stream, error = None, error or exc
        if stream is None:
            self.errors.append(f"Could not open mic '{name}': {error}")
            return
        self._mic_stream = stream
        self._outputs[0][0].mic = buf

    def close(self) -> None:
        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
                self._mic_stream.close()
            except Exception:
                pass
            self._mic_stream = None
        for _, stream in self._outputs:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        self._outputs = []
        self._monitors = []
        self._config_key = None

    def _monitors_only(self) -> bool:
        """True if the main output failed to open and only headphones are left."""
        return bool(self._outputs) and self._outputs[0][0] in self._monitors

    @property
    def mixers(self) -> list[Mixer]:
        return [m for m, _ in self._outputs]

    def set_master(self, value: float) -> None:
        for m in self.mixers:
            m.master = value

    def set_monitor(self, value: float) -> None:
        """Volume of the extra outputs (headphones), on top of master."""
        for m in self._monitors:
            m.level = value

    def play(self, key: str, data: np.ndarray, gain: float, mode: str,
             loop: bool = False) -> None:
        for m in self.mixers:
            m.play(key, data, gain, mode, loop)

    def stop(self, key: str | None = None) -> None:
        for m in self.mixers:
            m.stop(key)

    def fade_out(self, seconds: float, key: str | None = None) -> None:
        for m in self.mixers:
            m.fade_out(seconds, key)

    def playing_keys(self) -> set[str]:
        keys: set[str] = set()
        for m in self.mixers:
            keys |= m.playing_keys()
        return keys

    def position(self, key: str) -> float | None:
        mixers = self.mixers
        return mixers[0].position(key) if mixers else None

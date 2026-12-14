"""Virtual microphone on Linux (PipeWire or PulseAudio), built with `pactl`.

    Slamdeck ──► [Slamdeck-Sounds] ──┬──────────────► your headphones (optional)
                   (null sink)       │
                                     └─► [Slamdeck-Mix] ──► "Slamdeck-Microphone"
    your mic ───────────────────────────►  (null sink)       (pick this in Discord)

Sounds and your mic both reach the virtual microphone, but only the sounds come back to
your headphones, so you don't hear yourself. Everything is removed when Slamdeck closes.

Slamdeck's own stream is opened straight into Slamdeck-Sounds by setting PIPEWIRE_NODE
(PipeWire's ALSA plugin) and PULSE_SINK (libpulse) before the stream opens: moving it
afterwards is unreliable, because a PortAudio/ALSA stream on PipeWire carries its process
id only on its client, and a manual move is remembered by the session manager for every
stream with the same application name.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

FX_SINK = "slamdeck_fx"
MIX_SINK = "slamdeck_mix"
MIC_SOURCE = "slamdeck_mic"
MIC_LABEL = "Slamdeck-Microphone"

_TARGET_VARS = ("PIPEWIRE_NODE", "PULSE_SINK")
_ORIGINAL_ENV = {k: os.environ.get(k) for k in _TARGET_VARS}


class VirtualMicError(Exception):
    pass


def available() -> bool:
    return sys.platform.startswith("linux") and shutil.which("pactl") is not None


def _pactl(*args: str) -> str:
    env = dict(os.environ, LC_ALL="C")  # parse English output regardless of locale
    try:
        proc = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=10, env=env)
    except FileNotFoundError as exc:
        raise VirtualMicError("pactl not found: install pulseaudio-utils (or libpulse)") from exc
    except subprocess.TimeoutExpired as exc:
        raise VirtualMicError(f"pactl {args[0]} timed out") from exc
    if proc.returncode != 0:
        raise VirtualMicError(f"pactl {' '.join(args[:2])}: {proc.stderr.strip() or 'failed'}")
    return proc.stdout


# ---- parsing (pure functions, tested) ------------------------------------------

def parse_sources(text: str) -> list[tuple[str, str]]:
    """(name, description) of real input devices from `pactl list sources`.

    Monitors of outputs and Slamdeck's own devices are left out.
    """
    result = []
    for block in re.split(r"^Source #\d+", text, flags=re.M)[1:]:
        name = re.search(r"^\s*Name:\s*(.+)$", block, re.M)
        desc = re.search(r"^\s*Description:\s*(.+)$", block, re.M)
        monitor = re.search(r"^\s*Monitor of Sink:\s*(.+)$", block, re.M)
        if not name:
            continue
        name_s = name.group(1).strip()
        if monitor and monitor.group(1).strip() != "n/a":
            continue
        if name_s.endswith(".monitor") or name_s.startswith("slamdeck_"):
            continue
        result.append((name_s, desc.group(1).strip() if desc else name_s))
    return result


def parse_monitor_sources(text: str) -> list[tuple[str, str]]:
    """(name, description) of the "what's playing" monitor of each output device."""
    result = []
    for block in re.split(r"^Source #\d+", text, flags=re.M)[1:]:
        name = re.search(r"^\s*Name:\s*(.+)$", block, re.M)
        desc = re.search(r"^\s*Description:\s*(.+)$", block, re.M)
        monitor = re.search(r"^\s*Monitor of Sink:\s*(.+)$", block, re.M)
        if not name:
            continue
        name_s = name.group(1).strip()
        is_monitor = (monitor and monitor.group(1).strip() != "n/a") or name_s.endswith(".monitor")
        if is_monitor and not name_s.startswith("slamdeck_"):
            result.append((name_s, desc.group(1).strip() if desc else name_s))
    return result


def list_monitors() -> list[tuple[str, str]]:
    return parse_monitor_sources(_pactl("list", "sources"))


def _blocks(text: str, header: str) -> list[tuple[int, str]]:
    return [(int(m.group(1)), m.group(2)) for m in
            re.finditer(rf"^{header} #(\d+)(.*?)(?=^{header} #|\Z)", text, re.M | re.S)]


def _has_pid(block: str, pid: int) -> bool:
    return re.search(rf'(application\.process\.id|pipewire\.sec\.pid) = "{pid}"', block) is not None


def parse_clients_for_pid(text: str, pid: int) -> set[int]:
    """Ids of the clients (`pactl list clients`) that belong to process `pid`."""
    return {cid for cid, block in _blocks(text, "Client") if _has_pid(block, pid)}


def parse_sink_inputs_for_pid(text: str, pid: int, clients: set[int] = frozenset()) -> list[tuple[int, int | None]]:
    """(id, sink index) of the playback streams (sink inputs) that belong to process `pid`.

    A stream matches on its own process id or on its client's: under PipeWire, streams
    from PortAudio/ALSA have the process id only on the client.
    """
    result = []
    for sid, block in _blocks(text, "Sink Input"):
        client = re.search(r"^\s*Client:\s*(\d+)", block, re.M)
        if _has_pid(block, pid) or (client and int(client.group(1)) in clients):
            sink = re.search(r"^\s*Sink:\s*(\d+)", block, re.M)
            result.append((sid, int(sink.group(1)) if sink else None))
    return result


def parse_sink_index(text: str, name: str) -> int | None:
    """Index of sink `name` in `pactl list short sinks`."""
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1] == name:
            return int(parts[0])
    return None


def parse_sink_input_for_module(text: str, module: int) -> int | None:
    """Id of the sink input (`pactl list sink-inputs`) owned by loaded module `module`."""
    for sid, block in _blocks(text, "Sink Input"):
        owner = re.search(r"^\s*Owner Module:\s*(\d+)", block, re.M)
        if owner and int(owner.group(1)) == module:
            return sid
    return None


def parse_own_modules(text: str) -> list[int]:
    """Ids of loaded modules created by Slamdeck, from `pactl list short modules`."""
    ids = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and "slamdeck_" in parts[2]:
            ids.append(int(parts[0]))
    return ids


# ---- system ------------------------------------------------------------------

def list_microphones() -> list[tuple[str, str]]:
    return parse_sources(_pactl("list", "sources"))


def default_source() -> str:
    return _pactl("get-default-source").strip()


def default_sink() -> str:
    return _pactl("get-default-sink").strip()


def set_stream_target(sink: str | None) -> None:
    """Make audio streams this process opens from now on start in `sink` (None: the default).

    Call before opening the stream.
    """
    for key in _TARGET_VARS:
        value = sink if sink else _ORIGINAL_ENV[key]
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


class VirtualMic:
    def __init__(self) -> None:
        self.modules: list[int] = []
        self.hear_module: int | None = None  # the loopback to your headphones
        self._built_with = None  # setup()'s arguments, to skip rebuilding the same thing

    @property
    def active(self) -> bool:
        return bool(self.modules)

    def _load(self, *args: str) -> None:
        self.modules.append(int(_pactl("load-module", *args).strip()))

    def setup(self, mic: str | None, hear_sounds: bool, hear_volume: float | None = None) -> None:
        """Build the devices. mic: source name, "default", or None for no mic.

        Does nothing if they're already built the same way: rebuilding cuts the sound
        and the new headphone loopback starts at 100%, which is heard as a loud blip.
        """
        wanted = (mic, hear_sounds)
        if self.active and self._built_with == wanted:
            return
        self.teardown()
        # Resolve defaults before adding devices, in case the system switches to them.
        if mic == "default":
            mic = default_source()
            if mic.startswith("slamdeck_"):
                # Our mic left over as the default: use a real one instead.
                mics = list_microphones()
                mic = mics[0][0] if mics else None
        if mic and mic.startswith("slamdeck_"):
            mic = None  # never feed the virtual mic into itself
        headphones = default_sink() if hear_sounds else None
        if headphones and headphones.startswith("slamdeck_"):
            headphones = None
        try:
            self._load("module-null-sink", f"sink_name={FX_SINK}",
                       "sink_properties=device.description=Slamdeck-Sounds")
            self._load("module-null-sink", f"sink_name={MIX_SINK}",
                       "sink_properties=device.description=Slamdeck-Mix")
            self._load("module-remap-source", f"master={MIX_SINK}.monitor",
                       f"source_name={MIC_SOURCE}",
                       f"source_properties=device.description={MIC_LABEL}")
            self._load("module-loopback", f"source={FX_SINK}.monitor", f"sink={MIX_SINK}",
                       "latency_msec=20")
            if mic:
                self._load("module-loopback", f"source={mic}", f"sink={MIX_SINK}",
                           "latency_msec=20")
            if headphones:
                self._load("module-loopback", f"source={FX_SINK}.monitor", f"sink={headphones}",
                           "latency_msec=30")
                self.hear_module = self.modules[-1]
                if hear_volume is not None:
                    try:  # right away, before it plays much at 100%
                        self.set_hear_volume(hear_volume)
                    except VirtualMicError:
                        pass  # the caller sets it again
        except VirtualMicError:
            self.teardown()
            raise
        self._built_with = wanted

    def set_hear_volume(self, gain: float) -> None:
        """Volume of the sounds on your headphones (1.0 = 100%)."""
        if self.hear_module is None:
            return
        sid = parse_sink_input_for_module(_pactl("list", "sink-inputs"), self.hear_module)
        if sid is not None:
            _pactl("set-sink-input-volume", str(sid), f"{round(gain * 100)}%")

    def route_own_streams(self) -> int:
        """Make sure this process's playback streams play into Slamdeck-Sounds.

        They normally start there (see set_stream_target); any that don't are moved.
        Returns how many streams were found.
        """
        pid = os.getpid()
        clients = parse_clients_for_pid(_pactl("list", "clients"), pid)
        streams = parse_sink_inputs_for_pid(_pactl("list", "sink-inputs"), pid, clients)
        fx = parse_sink_index(_pactl("list", "short", "sinks"), FX_SINK)
        for sid, sink in streams:
            if fx is None or sink != fx:
                _pactl("move-sink-input", str(sid), FX_SINK)
        return len(streams)

    def teardown(self) -> None:
        """Remove our devices, including leftovers from a previous crash."""
        try:
            ids = set(self.modules) | set(parse_own_modules(_pactl("list", "short", "modules")))
        except VirtualMicError:
            ids = set(self.modules)
        # Unload loopbacks before the sinks they connect to.
        for mod in sorted(ids, reverse=True):
            try:
                _pactl("unload-module", str(mod))
            except VirtualMicError:
                pass
        self.modules = []
        self.hear_module = None
        self._built_with = None

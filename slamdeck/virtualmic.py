"""Virtual microphone on Linux (PipeWire or PulseAudio), built with `pactl`.

    Slamdeck ──► [Slamdeck-Sounds] ──┬──────────────► your headphones (optional)
                   (null sink)       │
                                     └─► [Slamdeck-Mix] ──► "Slamdeck-Microphone"
    your mic ───────────────────────────►  (null sink)       (pick this in Discord)

Sounds and your mic both reach the virtual microphone, but only the sounds come back to
your headphones, so you don't hear yourself. Everything is removed when Slamdeck closes.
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


def parse_sink_inputs_for_pid(text: str, pid: int) -> list[int]:
    """Ids of the playback streams (sink inputs) that belong to process `pid`."""
    ids = []
    for m in re.finditer(r"^Sink Input #(\d+)(.*?)(?=^Sink Input #|\Z)", text, re.M | re.S):
        if re.search(rf'application\.process\.id = "{pid}"', m.group(2)):
            ids.append(int(m.group(1)))
    return ids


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


class VirtualMic:
    def __init__(self) -> None:
        self.modules: list[int] = []

    @property
    def active(self) -> bool:
        return bool(self.modules)

    def _load(self, *args: str) -> None:
        self.modules.append(int(_pactl("load-module", *args).strip()))

    def setup(self, mic: str | None, hear_sounds: bool) -> None:
        """Build the devices. mic: source name, "default", or None for no mic."""
        self.teardown()
        # Resolve defaults before adding devices, in case the system switches to them.
        if mic == "default":
            mic = default_source()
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
        except VirtualMicError:
            self.teardown()
            raise

    def route_own_streams(self) -> int:
        """Move this process's playback streams into the Slamdeck-Sounds sink."""
        ids = parse_sink_inputs_for_pid(_pactl("list", "sink-inputs"), os.getpid())
        for i in ids:
            _pactl("move-sink-input", str(i), FX_SINK)
        return len(ids)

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

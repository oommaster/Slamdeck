"""Per-sound audio effects, rendered once when a sound is loaded or edited.

Most effects are ffmpeg audio filters run on the trimmed clip; distortion is done in
numpy afterwards. A sound's effects are a dict such as {"pitch": 5, "echo": 40}; keys
left out (or at their default) are off.
"""

from __future__ import annotations

import math
import subprocess
import sys
from dataclasses import dataclass

import numpy as np

from slamdeck.media import CHANNELS, SAMPLE_RATE, ffmpeg_exe


@dataclass(frozen=True)
class EffectSpec:
    key: str
    label: str
    minimum: float
    maximum: float
    default: float
    step: float
    suffix: str
    tip: str


SPECS = [
    EffectSpec("pitch", "Pitch", -12, 12, 0, 0.5, " semitones", "Higher or lower, same speed"),
    EffectSpec("speed", "Speed", 50, 200, 100, 5, "%", "Faster or slower, same pitch"),
    EffectSpec("bass", "Bass boost", 0, 30, 0, 1, " dB", "Boost the low end"),
    EffectSpec("distortion", "Distortion", 0, 100, 0, 5, "%", "Overdrive / fuzz"),
    EffectSpec("bitcrush", "Bitcrush", 0, 100, 0, 5, "%", "Lo-fi, crunchy digital sound"),
    EffectSpec("echo", "Echo", 0, 100, 0, 5, "%", "Repeats that fade away"),
    EffectSpec("reverb", "Reverb", 0, 100, 0, 5, "%", "Room / hall sound"),
    EffectSpec("reverse", "Reverse", 0, 1, 0, 1, "", "Play backwards"),
]
SPEC_BY_KEY = {s.key: s for s in SPECS}
TAIL_SECONDS = 2.0  # room for echo/reverb to ring out


def clean(effects: dict | None) -> dict:
    """Only known keys, clamped to range, without the ones at their default (= off)."""
    out = {}
    for key, value in (effects or {}).items():
        spec = SPEC_BY_KEY.get(key)
        if spec is None:
            continue
        try:
            v = float(value)
        except (TypeError, ValueError):
            continue
        v = min(max(v, spec.minimum), spec.maximum)
        if v != spec.default:
            out[key] = v
    return out


def _atempo_chain(factor: float) -> list[str]:
    """atempo only accepts 0.5-2.0 per filter in older ffmpeg: chain several."""
    parts = []
    while factor > 2.0:
        parts.append("atempo=2.0")
        factor /= 2.0
    while factor < 0.5:
        parts.append("atempo=0.5")
        factor /= 0.5
    if abs(factor - 1.0) > 1e-6:
        parts.append(f"atempo={factor:.6f}")
    return parts


def build_filter(effects: dict | None) -> str | None:
    """The ffmpeg -af filter chain for these effects, or None if ffmpeg isn't needed."""
    fx = clean(effects)
    chain: list[str] = []
    if fx.get("reverse"):
        chain.append("areverse")
    ratio = 2 ** (fx.get("pitch", 0) / 12)
    speed = fx.get("speed", 100) / 100
    if abs(ratio - 1) > 1e-6:
        # Resampling changes pitch and speed together; atempo then fixes the speed.
        chain += [f"asetrate={SAMPLE_RATE * ratio:.3f}", f"aresample={SAMPLE_RATE}"]
    chain += _atempo_chain(speed / ratio)
    if "bass" in fx:
        chain.append(f"bass=g={fx['bass']:g}:f=110:w=0.6")
    if "bitcrush" in fx:
        amount = fx["bitcrush"] / 100
        bits = max(16 - amount * 14, 2)  # 100% -> 2 bits
        samples = 1 + round(amount * 15)  # also lower the sample rate for grit
        chain.append(f"acrusher=bits={bits:.2f}:samples={samples}:mode=lin:aa=0")
    if "echo" in fx or "reverb" in fx:
        chain.append(f"apad=pad_dur={TAIL_SECONDS}")
    if "echo" in fx:
        decay = 0.15 + fx["echo"] / 100 * 0.55
        chain.append(f"aecho=0.8:0.9:280|560|840:{decay:.3f}|{decay**2:.3f}|{decay**3:.3f}")
    if "reverb" in fx:
        wet = fx["reverb"] / 100
        delays = [23, 37, 53, 71, 97, 131]
        decays = [0.6 * wet * (0.85 ** i) for i in range(len(delays))]
        chain.append("aecho=0.8:0.8:" + "|".join(map(str, delays)) + ":"
                     + "|".join(f"{d:.3f}" for d in decays))
    return ",".join(chain) or None


def distort(clip: np.ndarray, amount: float) -> np.ndarray:
    """Soft-clipping overdrive; amount 0-100."""
    drive = 1 + amount / 100 * 29
    return (np.tanh(clip * drive) / math.tanh(drive)).astype(np.float32)


def trim_silence_tail(clip: np.ndarray, threshold: float = 1e-4) -> np.ndarray:
    loud = np.nonzero(np.abs(clip).max(axis=1) > threshold)[0]
    return clip[: loud[-1] + 1] if len(loud) else clip[:0]


def apply(clip: np.ndarray, effects: dict | None) -> np.ndarray:
    """The clip with its effects applied (the same array if there are none)."""
    fx = clean(effects)
    if not fx or len(clip) == 0:
        return clip
    out = clip
    chain = build_filter(fx)
    if chain:
        out = _run_ffmpeg(out, chain)
        if "echo" in fx or "reverb" in fx:
            out = trim_silence_tail(out)
    if "distortion" in fx:
        out = distort(out, fx["distortion"])
    return out


def _run_ffmpeg(clip: np.ndarray, chain: str) -> np.ndarray:
    raw = ["-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS)]
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", *raw, "-i", "pipe:0",
           "-af", chain, *raw, "pipe:1"]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.run(cmd, input=np.ascontiguousarray(clip, dtype=np.float32).tobytes(),
                          capture_output=True, creationflags=flags)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode(errors="replace").strip() or "ffmpeg effects failed")
    data = np.frombuffer(proc.stdout, dtype=np.float32)
    return data[: len(data) - len(data) % CHANNELS].reshape(-1, CHANNELS).copy()

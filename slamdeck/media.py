"""Decoding audio with ffmpeg and simple sample-level helpers (trimming, waveform peaks)."""

from __future__ import annotations

import functools
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

SAMPLE_RATE = 48000
CHANNELS = 2


@functools.cache
def ffmpeg_exe() -> str:
    """ffmpeg from PATH, else the copy bundled with imageio-ffmpeg."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on install
        raise RuntimeError(
            "ffmpeg not found. Install ffmpeg or `pip install imageio-ffmpeg`."
        ) from exc


def decode(path: str | Path) -> np.ndarray:
    """Decode any audio/video file to float32 stereo at SAMPLE_RATE, shape (frames, 2)."""
    cmd = [
        ffmpeg_exe(), "-v", "error", "-nostdin", "-i", str(path),
        "-vn", "-f", "f32le", "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE), "-",
    ]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.run(cmd, capture_output=True, creationflags=flags)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode(errors="replace").strip() or "ffmpeg failed")
    data = np.frombuffer(proc.stdout, dtype=np.float32)
    usable = len(data) - len(data) % CHANNELS
    return data[:usable].reshape(-1, CHANNELS).copy()


def cache_key(path: Path) -> str:
    """Changes whenever the file is replaced or edited."""
    st = path.stat()
    return hashlib.sha1(f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:20]


def decode_cached(path: str | Path, cache_dir: Path) -> tuple[np.ndarray, str]:
    """decode(), but kept on disk (16-bit) so the next start doesn't run ffmpeg again.

    Returns (data, cache key). Starting ffmpeg once per sound is what made startup
    slow, especially on Windows, where each process start is costly and scanned.
    """
    path = Path(path)
    key = cache_key(path)
    file = cache_dir / f"{key}.npy"
    try:
        stored = np.load(file)
        if stored.dtype == np.int16 and stored.ndim == 2 and stored.shape[1] == CHANNELS:
            return stored.astype(np.float32) / 32767, key
    except (OSError, ValueError, EOFError):
        pass
    stored = (np.clip(decode(path), -1.0, 1.0) * 32767).round().astype(np.int16)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = file.with_name(f"{key}.{os.getpid()}.tmp")
        with open(tmp, "wb") as fh:
            np.save(fh, stored)
        os.replace(tmp, file)
    except OSError:
        pass
    return stored.astype(np.float32) / 32767, key


def prune_cache(cache_dir: Path, keep: set[str]) -> int:
    """Delete cached sounds whose key isn't in `keep`. Returns how many were removed."""
    removed = 0
    for f in cache_dir.glob("*"):
        if f.stem not in keep:
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def duration(data: np.ndarray) -> float:
    return len(data) / SAMPLE_RATE


def clamp_range(data: np.ndarray, start: float, end: float | None) -> tuple[float, float]:
    """Clamp a trim range to the clip, so that 0 <= start <= end <= duration."""
    total = duration(data)
    end = total if end is None else min(max(end, 0.0), total)
    start = min(max(start, 0.0), end)
    return start, end


def trim(data: np.ndarray, start: float, end: float | None) -> np.ndarray:
    """Slice of the clip between start and end seconds (a view, not a copy)."""
    start, end = clamp_range(data, start, end)
    return data[int(round(start * SAMPLE_RATE)): int(round(end * SAMPLE_RATE))]


def fade_edges(clip: np.ndarray, ms: float = 4.0) -> np.ndarray:
    """Copy of the clip with a very short fade in and out, so cut points don't click."""
    out = np.array(clip, dtype=np.float32, copy=True)
    n = min(int(SAMPLE_RATE * ms / 1000), len(out) // 2)
    if n > 0:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)[:, None]
        out[:n] *= ramp
        out[-n:] *= ramp[::-1]
    return out


def apply_fades(clip: np.ndarray, fade_in: float, fade_out: float) -> np.ndarray:
    """Linear fade in/out over the given seconds (in place on a copy)."""
    out = np.array(clip, dtype=np.float32, copy=True)
    n = len(out)
    fi = min(int(max(fade_in, 0) * SAMPLE_RATE), n)
    fo = min(int(max(fade_out, 0) * SAMPLE_RATE), n)
    if fi > 0:
        out[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    if fo > 0:
        out[n - fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
    return out


def normalize(clip: np.ndarray, target_rms: float = 0.1, max_gain: float = 8.0) -> np.ndarray:
    """Scale the clip so its average loudness is about target_rms (-20 dBFS).

    Quiet clips are boosted (at most max_gain, and never past full scale on their
    peaks); loud clips are turned down.
    """
    if len(clip) == 0:
        return clip
    rms = float(np.sqrt(np.mean(np.square(clip, dtype=np.float64))))
    peak = float(np.abs(clip).max())
    if rms < 1e-6 or peak < 1e-6:
        return clip
    gain = min(target_rms / rms, 0.99 / peak, max_gain)
    return (clip * gain).astype(np.float32)


def prepare_clip(data: np.ndarray, start: float, end: float | None, fade_in: float = 0.0,
                 fade_out: float = 0.0, effects: dict | None = None,
                 level: bool = False) -> np.ndarray:
    """The clip that actually gets played: trimmed, effects applied, levelled, faded."""
    from slamdeck import effects as fx

    clip = fx.apply(trim(data, start, end), effects)
    if level:
        clip = normalize(clip)
    if fade_in > 0 or fade_out > 0:
        clip = apply_fades(clip, fade_in, fade_out)
    return fade_edges(clip)


def peaks(data: np.ndarray, buckets: int) -> np.ndarray:
    """Max absolute amplitude per bucket, for drawing a waveform. Shape (buckets,)."""
    if buckets <= 0 or len(data) == 0:
        return np.zeros(max(buckets, 0), dtype=np.float32)
    mono = np.abs(data).max(axis=1)
    edges = np.linspace(0, len(mono), buckets + 1).astype(int)
    out = np.zeros(buckets, dtype=np.float32)
    for i in range(buckets):
        a, b = edges[i], max(edges[i + 1], edges[i] + 1)
        seg = mono[a:b]
        out[i] = seg.max() if len(seg) else 0.0
    return out

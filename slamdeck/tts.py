"""Text-to-speech, offline: espeak-ng on Linux, the built-in voices (SAPI) on Windows.

The text is passed through stdin or environment variables, never on a command line
that a shell would interpret.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
MAX_CHARS = 2000

# espeak-ng voice variants that sound clearly different (voice+variant).
ESPEAK_VARIANTS = [
    ("en-us", "English (US)"), ("en", "English (UK)"), ("en-us+m3", "English, deep"),
    ("en-us+f3", "English, female"), ("en-us+f5", "English, female 2"),
    ("en-us+croak", "English, croaky"), ("en-us+whisper", "English, whisper"),
    ("en-us+klatt", "English, retro robot"), ("en-us+Storm", "English, Storm"),
    ("en-us+kid", "English, kid"), ("en-us+old", "English, old"),
]

_PS_VOICES = (
    "Add-Type -AssemblyName System.Speech; "
    "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | "
    "ForEach-Object { $_.VoiceInfo.Name }"
)
_PS_SPEAK = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "if ($env:SLAMDECK_TTS_VOICE) { $s.SelectVoice($env:SLAMDECK_TTS_VOICE) }; "
    "$s.Rate = [int]$env:SLAMDECK_TTS_RATE; "
    "$s.SetOutputToWaveFile($env:SLAMDECK_TTS_OUT); "
    "$s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"
)


class TTSError(Exception):
    pass


def _espeak() -> str | None:
    return shutil.which("espeak-ng") or shutil.which("espeak")


def backend() -> str | None:
    if sys.platform == "win32" and shutil.which("powershell"):
        return "sapi"
    if _espeak():
        return "espeak"
    return None


def install_hint() -> str:
    if sys.platform == "win32":
        return "Windows PowerShell wasn't found."
    return "Install espeak-ng: sudo apt install espeak-ng (or pacman -S espeak-ng)."


def parse_espeak_languages(text: str) -> list[tuple[str, str]]:
    """(code, name) from `espeak-ng --voices` output."""
    out = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4:
            out.append((parts[1], parts[3].replace("_", " ")))
    return out


def voices() -> list[tuple[str, str]]:
    """(voice id, label), the most useful first."""
    b = backend()
    if b == "sapi":
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", _PS_VOICES],
                              capture_output=True, text=True, timeout=30,
                              creationflags=_NO_WINDOW)
        return [(v, v) for v in proc.stdout.splitlines() if v.strip()]
    if b == "espeak":
        result = list(ESPEAK_VARIANTS)
        try:
            proc = subprocess.run([_espeak(), "--voices"], capture_output=True, text=True,
                                  timeout=15)
            have = {v for v, _ in result}
            result += [(code, f"{name} ({code})")
                       for code, name in parse_espeak_languages(proc.stdout) if code not in have]
        except (OSError, subprocess.SubprocessError):
            pass
        return result
    return []


def espeak_command(exe: str, voice: str, rate: int, out: Path) -> list[str]:
    """rate: -10 (slow) .. 10 (fast); 0 = normal (175 words per minute)."""
    wpm = int(175 * (1.6 ** (rate / 10)))
    return [exe, "-v", voice or "en-us", "-s", str(wpm), "-w", str(out), "--stdin"]


def synthesize(text: str, voice: str, rate: int, out: Path) -> Path:
    """Speak `text` into the WAV file `out`."""
    text = text.strip()[:MAX_CHARS]
    if not text:
        raise TTSError("Type something to say first.")
    rate = max(-10, min(10, int(rate)))
    b = backend()
    if b == "sapi":
        env = dict(os.environ, SLAMDECK_TTS_VOICE=voice or "", SLAMDECK_TTS_RATE=str(rate),
                   SLAMDECK_TTS_OUT=str(out))
        cmd = ["powershell", "-NoProfile", "-Command", _PS_SPEAK]
        proc = subprocess.run(cmd, input=text, capture_output=True, text=True, env=env,
                              timeout=120, creationflags=_NO_WINDOW)
    elif b == "espeak":
        proc = subprocess.run(espeak_command(_espeak(), voice, rate, out), input=text,
                              capture_output=True, text=True, timeout=120)
    else:
        raise TTSError(install_hint())
    if proc.returncode != 0 or not out.exists() or out.stat().st_size <= 44:
        raise TTSError(proc.stderr.strip() or "Text-to-speech produced no audio.")
    return out

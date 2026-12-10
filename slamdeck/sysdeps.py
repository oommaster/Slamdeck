"""System tools Slamdeck uses but can't bundle (Linux), and how to install them.

The app starts fine without them; each one only enables a feature. At startup the
window lists what's missing and offers to install it (pkexec asks for the password).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Component:
    key: str
    label: str
    purpose: str
    commands: tuple[str, ...]  # any one of these on PATH means it's installed
    packages: dict  # package manager -> package names


COMPONENTS = (
    Component("pactl", "PulseAudio tools", "the virtual microphone and desktop-audio recording",
              ("pactl",), {"apt": ["pulseaudio-utils"], "pacman": ["libpulse"],
                           "dnf": ["pulseaudio-utils"], "zypper": ["pulseaudio-utils"]}),
    Component("espeak", "eSpeak NG", "text to speech", ("espeak-ng", "espeak"),
              {"apt": ["espeak-ng"], "pacman": ["espeak-ng"], "dnf": ["espeak-ng"],
               "zypper": ["espeak-ng"]}),
)

INSTALL = {
    "apt": ["apt-get", "install", "-y"],
    "pacman": ["pacman", "-S", "--needed", "--noconfirm"],
    "dnf": ["dnf", "install", "-y"],
    "zypper": ["zypper", "--non-interactive", "install"],
}
_DETECT = {"apt": "apt-get", "pacman": "pacman", "dnf": "dnf", "zypper": "zypper"}


def package_manager(which=shutil.which) -> str | None:
    for pm, exe in _DETECT.items():
        if which(exe):
            return pm
    return None


def missing(which=shutil.which, platform: str | None = None) -> list[Component]:
    if (platform or sys.platform) != "linux":
        return []
    return [c for c in COMPONENTS if not any(which(cmd) for cmd in c.commands)]


def install_command(components: list[Component], pm: str | None) -> list[str] | None:
    """The command (without sudo/pkexec) that installs them, or None if unknown."""
    if pm not in INSTALL:
        return None
    pkgs = [p for c in components for p in c.packages.get(pm, [])]
    return [*INSTALL[pm], *dict.fromkeys(pkgs)] if pkgs else None


def shell_text(cmd: list[str]) -> str:
    return "sudo " + " ".join(cmd)


def can_install_graphically(which=shutil.which) -> bool:
    return which("pkexec") is not None


def install(cmd: list[str]) -> None:
    """Run the install with pkexec (a password prompt). Raises RuntimeError on failure."""
    try:
        proc = subprocess.run(["pkexec", *cmd], capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(str(exc)) from exc
    if proc.returncode == 126:
        raise RuntimeError("Cancelled.")
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"Install failed (code {proc.returncode}).")

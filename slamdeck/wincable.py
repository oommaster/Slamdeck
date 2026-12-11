"""VB-CABLE on Windows: download VB-Audio's installer for the user, then use the cable.

VB-CABLE (www.vb-cable.com, by VB-Audio) is donationware. Its licence doesn't allow
building it into another installer, so Slamdeck downloads the official package from
vb-audio.com and opens VB-Audio's own setup program (it asks for admin rights and
shows its own Install button). Once the PC has restarted, the cable appears and
`auto_configure` points Slamdeck at it.
"""

from __future__ import annotations

import platform
import re
import tempfile
import urllib.request
import zipfile
from pathlib import Path

PAGE = "https://vb-audio.com/Cable/"
DOWNLOAD_BASE = "https://download.vb-audio.com/Download_CABLE/"
FALLBACK_PACK = "VBCABLE_Driver_Pack46.zip"
CABLE_OUTPUT_PREFIX = "CABLE Input"  # Windows truncates the rest of the name on MME
CABLE_INPUT_PREFIX = "CABLE Output"
_UA = {"User-Agent": "Slamdeck"}
_MAPPERS = ("Microsoft Sound Mapper", "Primary Sound")  # MME/DirectSound aliases


class CableError(Exception):
    pass


def find_cable(names: list[str], prefix: str = CABLE_OUTPUT_PREFIX) -> str | None:
    """The device name in `names` that is VB-CABLE's (by prefix), or None."""
    return next((n for n in names if n.startswith(prefix)), None)


def installed(output_names: list[str] | None = None) -> bool:
    """True if a VB-CABLE output shows up (on any of Windows' audio systems)."""
    if output_names is None:
        output_names = _all_output_names()
    return find_cable(output_names) is not None or any("VB-Audio Virtual" in n
                                                       for n in output_names)


def _all_output_names() -> list[str]:
    try:
        import sounddevice as sd

        return [d["name"] for d in sd.query_devices() if d["max_output_channels"] > 0]
    except Exception:
        return []


def latest_pack(page_html: str) -> str:
    """Newest VBCABLE_Driver_PackNN.zip linked from the page (falls back to a known one)."""
    packs = re.findall(r"VBCABLE_Driver_Pack(\d+)\.zip", page_html)
    if not packs:
        return FALLBACK_PACK
    return f"VBCABLE_Driver_Pack{max(packs, key=int)}.zip"


def setup_name(machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    return "VBCABLE_Setup_x64.exe" if machine in ("amd64", "x86_64", "arm64", "aarch64") \
        else "VBCABLE_Setup.exe"


def download(dest_dir: Path | None = None) -> Path:
    """Download and unpack the package; returns the folder it's in."""
    try:
        with urllib.request.urlopen(urllib.request.Request(PAGE, headers=_UA), timeout=20) as r:
            pack = latest_pack(r.read().decode("utf-8", "replace"))
    except Exception:
        pack = FALLBACK_PACK
    folder = dest_dir or Path(tempfile.mkdtemp(prefix="slamdeck-vbcable-"))
    zip_path = folder / pack
    try:
        req = urllib.request.Request(DOWNLOAD_BASE + pack, headers=_UA)
        with urllib.request.urlopen(req, timeout=120) as resp, open(zip_path, "wb") as out:
            while chunk := resp.read(1 << 16):
                out.write(chunk)
    except Exception as exc:
        raise CableError(f"Couldn't download VB-CABLE from vb-audio.com ({exc}).") from exc
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(folder / "pack")
    except (zipfile.BadZipFile, OSError) as exc:
        raise CableError(f"The VB-CABLE download looks broken ({exc}).") from exc
    return folder / "pack"


def run_setup(folder: Path) -> None:
    """Open VB-Audio's setup as administrator (Windows shows the UAC prompt)."""
    import ctypes

    exe = folder / setup_name()
    if not exe.is_file():
        raise CableError(f"{exe.name} wasn't in the VB-CABLE package.")
    code = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(exe), None, str(folder), 1)
    if code == 5:  # SE_ERR_ACCESSDENIED: the user said no to the admin prompt
        raise CableError("Cancelled.")
    if code <= 32:
        raise CableError(f"Couldn't start the VB-CABLE setup (error {code}).")


def auto_configure(settings, outputs: list[str], inputs: list[str],
                   default_output: str | None, default_input: str | None) -> bool:
    """Once VB-CABLE shows up, play into it, hear it on the usual output and mix the mic in.

    Only if the user hasn't picked an output device themselves, and only once.
    Returns True if settings changed.
    """
    cable = find_cable(outputs)
    if not cable or settings.cable_configured:
        return False
    settings.cable_configured = True
    if settings.output_device is not None:
        return True  # they set things up already: leave it
    settings.output_device = cable
    # Installing the cable can make it the system default: then hear it on another device.
    if not default_output or default_output.startswith(CABLE_OUTPUT_PREFIX):
        default_output = next((n for n in outputs if not n.startswith(CABLE_OUTPUT_PREFIX)
                               and not n.startswith(_MAPPERS)), None)
    if default_output:
        settings.monitor_device = default_output
    if (settings.mic_passthrough_device is None and default_input
            and not default_input.startswith(CABLE_INPUT_PREFIX) and default_input in inputs):
        settings.mic_passthrough_device = default_input
    return True

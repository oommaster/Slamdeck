"""Application entry point."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication


def _frozen_linux_fixups() -> None:
    """Packaged Linux build (AppImage) only.

    - PyInstaller points LD_LIBRARY_PATH at its bundled libraries. System tools we start
      (pactl, espeak-ng, parec, pkexec...) must not load those, so children get the
      original value back. (This process already has its libraries loaded.)
    - sounddevice looks PortAudio up with ctypes.util.find_library, which doesn't search
      the bundle; point it at the bundled copy when the system has none.
    """
    import ctypes.util
    import glob
    import os

    bundle = getattr(sys, "_MEIPASS", "")
    orig = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig is not None:
        os.environ["LD_LIBRARY_PATH"] = orig
    else:  # drop just the bundle's entries, keep anything the user set
        kept = [p for p in os.environ.get("LD_LIBRARY_PATH", "").split(os.pathsep)
                if p and not (bundle and p.startswith(bundle))]
        if kept:
            os.environ["LD_LIBRARY_PATH"] = os.pathsep.join(kept)
        else:
            os.environ.pop("LD_LIBRARY_PATH", None)

    bundled = sorted(glob.glob(os.path.join(bundle, "**", "libportaudio.so*"), recursive=True)) if bundle else []
    if bundled:
        find = ctypes.util.find_library

        def find_library(name):
            return find(name) or (bundled[0] if name == "portaudio" else None)

        ctypes.util.find_library = find_library


def run(argv: list[str]) -> int:
    if getattr(sys, "frozen", False) and sys.platform == "linux":
        _frozen_linux_fixups()
    from slamdeck.audio import AudioEngine
    from slamdeck.config import Library
    from slamdeck.hotkeys import HotkeyManager
    from slamdeck.ui.main_window import MainWindow

    if sys.platform == "win32":  # group the taskbar button under our own icon, not Python's
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("oommaster.Slamdeck")
        except Exception:
            pass
    app = QApplication(argv)
    app.setApplicationName("Slamdeck")
    app.setDesktopFileName("slamdeck")  # Wayland: match the menu entry (and its icon)
    from slamdeck.ui.theme import app_icon

    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)  # the window may live on in the tray

    library = Library.load()
    engine = AudioEngine()
    hotkeys = HotkeyManager()
    hotkeys.start()

    window = MainWindow(library, engine, hotkeys)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(run(sys.argv))

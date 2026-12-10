"""Application entry point."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication


def run(argv: list[str]) -> int:
    from slamdeck.audio import AudioEngine
    from slamdeck.config import Library
    from slamdeck.hotkeys import HotkeyManager
    from slamdeck.ui.main_window import MainWindow

    app = QApplication(argv)
    app.setApplicationName("Slamdeck")

    library = Library.load()
    engine = AudioEngine()
    hotkeys = HotkeyManager()
    hotkeys.start()

    window = MainWindow(library, engine, hotkeys)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(run(sys.argv))

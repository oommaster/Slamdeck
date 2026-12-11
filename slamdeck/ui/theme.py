"""Light / dark / system look."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

_original: tuple[str, QPalette] | None = None


def _dark_palette() -> QPalette:
    p = QPalette()
    base, window, text = QColor("#1e1f24"), QColor("#2b2d33"), QColor("#e6e6e6")
    roles = {
        QPalette.Window: window, QPalette.WindowText: text, QPalette.Base: base,
        QPalette.AlternateBase: QColor("#26282e"), QPalette.ToolTipBase: window,
        QPalette.ToolTipText: text, QPalette.Text: text, QPalette.Button: window,
        QPalette.ButtonText: text, QPalette.BrightText: QColor("#ff5252"),
        QPalette.Highlight: QColor("#1565c0"), QPalette.HighlightedText: QColor("#ffffff"),
        QPalette.Link: QColor("#64b5f6"), QPalette.PlaceholderText: QColor("#8a8f98"),
    }
    for role, color in roles.items():
        p.setColor(role, color)
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor("#777b84"))
    return p


def apply_theme(app: QApplication, theme: str) -> None:
    global _original
    if _original is None:
        _original = (app.style().name(), app.palette())
    if theme == "system":
        app.setStyle(QStyleFactory.create(_original[0]) or _original[0])
        app.setPalette(_original[1])
        return
    app.setStyle("Fusion")
    app.setPalette(_dark_palette() if theme == "dark" else app.style().standardPalette())


def app_icon():
    """Slamdeck's icon, in every size we ship (window, taskbar, tray)."""
    from PySide6.QtGui import QIcon

    from slamdeck import ASSETS

    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addFile(str(ASSETS / f"icon-{size}.png"))
    return icon

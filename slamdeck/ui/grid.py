"""The grid of sound tiles: drag tiles to reorder, drop files or links to add sounds."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem

from slamdeck.config import Sound
from slamdeck.hotkeys import display_combo

PLAYING_COLOR = QColor("#2e7d32")
TILE_COLORS = {  # name -> hex, offered in the tile menu
    "Red": "#c62828", "Orange": "#ef6c00", "Yellow": "#f9a825", "Green": "#2e7d32",
    "Teal": "#00838f", "Blue": "#1565c0", "Purple": "#6a1b9a", "Pink": "#ad1457",
    "Grey": "#546e7a",
}


def _text_color(bg: QColor) -> QColor:
    luminance = 0.299 * bg.red() + 0.587 * bg.green() + 0.114 * bg.blue()
    return QColor("#000000") if luminance > 150 else QColor("#ffffff")


TILE_PIXELS = {"small": (130, 60), "medium": (170, 80), "large": (220, 110)}


def tile_text(s: Sound, show_page: bool = False) -> str:
    title = f"{s.emoji} {s.name}".strip() if s.emoji else s.name
    lines = [("★ " if s.favorite else "") + ("🔁 " if s.loop else "") + title]
    extra = []
    if s.hotkey:
        extra.append(f"[{display_combo(s.hotkey)}]")
    if show_page:
        extra.append(f"({s.page})")
    if extra:
        lines.append(" ".join(extra))
    return "\n".join(lines)


class SoundGrid(QListWidget):
    filesDropped = Signal(list)  # local file paths
    linkDropped = Signal(str)  # a web link (YouTube etc.)
    reordered = Signal(list)  # sound ids in their new order

    def __init__(self, parent=None):
        super().__init__(parent)
        # List mode flowing left-to-right with wrapping looks like a grid and, unlike
        # icon mode, reorders items properly when they're dragged.
        self.setViewMode(QListView.ListMode)
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.Adjust)
        self._tile = TILE_PIXELS["medium"]
        self.setGridSize(QSize(*self._tile))
        self.setUniformItemSizes(True)
        self.setWordWrap(True)
        self.setSpacing(4)
        self.setMovement(QListView.Snap)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.set_reorderable(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self._colors: dict[str, str] = {}

    def set_tile_size(self, size: str) -> None:
        self._tile = TILE_PIXELS.get(size, TILE_PIXELS["medium"])
        self.setGridSize(QSize(*self._tile))
        for i in range(self.count()):
            self.item(i).setSizeHint(QSize(self._tile[0] - 8, self._tile[1] - 8))

    def set_reorderable(self, on: bool) -> None:
        self.setDragDropMode(QAbstractItemView.InternalMove if on else QAbstractItemView.DropOnly)

    def fill(self, sounds: list[Sound], show_page: bool = False) -> None:
        self.clear()
        self._colors = {}
        for s in sounds:
            item = QListWidgetItem(tile_text(s, show_page))
            item.setData(Qt.UserRole, s.id)
            item.setTextAlignment(Qt.AlignCenter)
            item.setSizeHint(QSize(self._tile[0] - 8, self._tile[1] - 8))
            item.setToolTip(f"{s.name}\nPage: {s.page}")
            item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)  # drop between, not onto
            self._colors[s.id] = s.color
            self.addItem(item)
        self.show_playing(set())

    def show_playing(self, playing: set[str]) -> None:
        for i in range(self.count()):
            item = self.item(i)
            sid = item.data(Qt.UserRole)
            if sid in playing:
                bg = PLAYING_COLOR
            elif self._colors.get(sid):
                bg = QColor(self._colors[sid])
            else:
                item.setBackground(QBrush())
                item.setForeground(QBrush())
                continue
            item.setBackground(QBrush(bg))
            item.setForeground(QBrush(_text_color(bg)))

    def ids(self) -> list[str]:
        return [self.item(i).data(Qt.UserRole) for i in range(self.count())]

    # ---- drag and drop --------------------------------------------------------
    @staticmethod
    def _external(event) -> bool:
        md = event.mimeData()
        return md.hasUrls() or (md.hasText() and "://" in md.text())

    def dragEnterEvent(self, event):
        if event.source() is self:
            super().dragEnterEvent(event)
        elif self._external(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.source() is self:
            super().dragMoveEvent(event)
        elif self._external(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        if event.source() is self:
            super().dropEvent(event)
            self.reordered.emit(self.ids())
            return
        md = event.mimeData()
        files, links = [], []
        for url in md.urls():
            if url.isLocalFile():
                files.append(url.toLocalFile())
            elif url.scheme() in ("http", "https"):
                links.append(url.toString())
        if not files and not links and md.hasText():
            text = md.text().strip()
            if text.startswith(("http://", "https://")):
                links.append(text.split()[0])
        event.setDropAction(Qt.CopyAction)
        event.accept()
        if files:
            self.filesDropped.emit(files)
        elif links:
            self.linkDropped.emit(links[0])

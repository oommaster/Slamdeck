"""Search YouTube (or paste a link) and download a result's audio."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
    QMessageBox, QProgressBar, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from slamdeck.config import Library
from slamdeck.downloader import (
    COOKIE_BROWSERS, LONG_VIDEO_SECONDS, needs_sign_in, format_duration, format_views, looks_like_url, start_download,
    start_search, start_thumbnails,
)

THUMB_SIZE = QSize(96, 54)  # 16:9
_thumb_cache: dict[str, QIcon] = {}  # video id -> icon, kept while Slamdeck runs


class YouTubeDialog(QDialog):
    def __init__(self, library: Library, parent=None, initial_query: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Search YouTube")
        self.resize(820, 520)
        self.library = library
        self.result_path: str | None = None
        self.result_title = ""
        self._request = 0  # newest search; older replies are ignored
        self._dl_thread = None
        self._dl_worker = None
        # Threads belong to the main window so closing this dialog mid-task is safe.
        self._owner = parent or self
        self._thumb_worker = None

        self.query = QLineEdit()
        self.query.setPlaceholderText("Search YouTube, or paste a video link")
        self.query.setClearButtonEnabled(True)
        self.search_btn = QPushButton("Search")
        self.thumbs_box = QCheckBox("Thumbnails")
        self.thumbs_box.setChecked(library.settings.show_thumbnails)

        self.results = QTreeWidget()
        self.results.setHeaderLabels(["Title", "Channel", "Length", "Views"])
        self.results.setRootIsDecorated(False)
        self.results.setAlternatingRowColors(True)
        self.results.setSelectionMode(QAbstractItemView.SingleSelection)
        self.results.setContextMenuPolicy(Qt.CustomContextMenu)
        self._plain_icon_size = self.results.iconSize()
        header = self.results.header()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)

        self.status = QLabel("Type something and press Enter.")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setMaximumWidth(220)
        self.progress.hide()
        self.close_btn = QPushButton("Close")
        self.download_btn = QPushButton("Download")
        self.download_btn.setEnabled(False)

        top = QHBoxLayout()
        top.addWidget(self.query, 1)
        top.addWidget(self.search_btn)
        top.addWidget(self.thumbs_box)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.progress)
        bottom.addWidget(self.close_btn)
        bottom.addWidget(self.download_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.results, 1)
        lay.addLayout(bottom)

        self.query.returnPressed.connect(self._go)
        self.search_btn.clicked.connect(self._go)
        self.results.itemSelectionChanged.connect(self._update_buttons)
        self.results.itemDoubleClicked.connect(lambda item, _col: self._download_item(item))
        self.results.customContextMenuRequested.connect(self._context_menu)
        self.download_btn.clicked.connect(self._download_selected)
        self.close_btn.clicked.connect(self.reject)
        self.thumbs_box.toggled.connect(self._toggle_thumbnails)

        # Enter in the search box searches; it must not trigger a default button.
        for btn in (self.search_btn, self.close_btn, self.download_btn):
            btn.setAutoDefault(False)
        if initial_query:  # e.g. a link dropped on the main window
            self.query.setText(initial_query)
            QTimer.singleShot(0, self._go)

    # ---- search -------------------------------------------------------------
    def _go(self) -> None:
        text = self.query.text().strip()
        if not text or self._downloading():
            return
        if looks_like_url(text):
            self._download(text, title=None, length=None)
            return
        self._request += 1
        self.results.clear()
        self.status.setText(f"Searching for “{text}”…")
        self.search_btn.setEnabled(False)
        _, worker = start_search(self._request, text, self._owner)
        worker.finished.connect(self._on_results)
        worker.failed.connect(self._on_search_failed)

    def _on_results(self, request: int, results: list) -> None:
        if request != self._request:
            return
        self.search_btn.setEnabled(True)
        self._stop_thumbnails()
        self.results.clear()
        for r in results:
            item = QTreeWidgetItem([
                r["title"], r["channel"],
                "live" if r["live"] else format_duration(r["duration"]),
                format_views(r["views"]),
            ])
            item.setData(0, Qt.UserRole, r)
            item.setToolTip(0, r["title"])
            item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            item.setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
            if r["live"]:
                item.setDisabled(True)
                item.setToolTip(0, "Live streams can't be downloaded")
            self.results.addTopLevelItem(item)
        self.status.setText(f"{len(results)} results. Double-click one to download it."
                            if results else "No results.")
        self._load_thumbnails()
        if results:
            self.results.setFocus()
            self.results.setCurrentItem(self.results.topLevelItem(0))

    # ---- thumbnails -----------------------------------------------------------
    def _toggle_thumbnails(self, on: bool) -> None:
        self.library.settings.show_thumbnails = on
        self.library.save()
        if on:
            self._load_thumbnails()
        else:
            self._stop_thumbnails()
            for i in range(self.results.topLevelItemCount()):
                self.results.topLevelItem(i).setIcon(0, QIcon())
            self.results.setIconSize(self._plain_icon_size)

    def _load_thumbnails(self) -> None:
        if not self.library.settings.show_thumbnails:
            return
        self.results.setIconSize(THUMB_SIZE)
        missing = []
        for i in range(self.results.topLevelItemCount()):
            item = self.results.topLevelItem(i)
            r = item.data(0, Qt.UserRole)
            icon = _thumb_cache.get(r.get("id", ""))
            if icon is not None:
                item.setIcon(0, icon)
            elif r.get("thumbnail"):
                missing.append((i, r["thumbnail"]))
        if missing:
            self._thumb_worker = start_thumbnails(self._request, missing, self._owner)
            self._thumb_worker.thumb.connect(self._on_thumbnail)

    def _stop_thumbnails(self) -> None:
        if self._thumb_worker is not None:
            self._thumb_worker.cancel()
            self._thumb_worker = None

    def _on_thumbnail(self, request: int, row: int, data) -> None:
        if request != self._request or not self.library.settings.show_thumbnails:
            return
        item = self.results.topLevelItem(row)
        pix = QPixmap()
        if item is None or not pix.loadFromData(data):
            return
        pix = pix.scaled(THUMB_SIZE, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        icon = QIcon(pix)
        _thumb_cache[item.data(0, Qt.UserRole).get("id", "")] = icon
        item.setIcon(0, icon)

    def done(self, result: int) -> None:
        self._stop_thumbnails()
        super().done(result)

    def _on_search_failed(self, request: int, msg: str) -> None:
        if request != self._request:
            return
        self.search_btn.setEnabled(True)
        self.status.setText(f"Search failed: {msg}")

    def _context_menu(self, pos) -> None:
        item = self.results.itemAt(pos)
        if item is None:
            return
        r = item.data(0, Qt.UserRole)
        menu = QMenu(self)
        dl = menu.addAction("Download", lambda: self._download_item(item))
        dl.setEnabled(not r["live"] and not self._downloading())
        menu.addAction("Open in browser", lambda: QDesktopServices.openUrl(QUrl(r["url"])))
        menu.addAction("Copy link", lambda: self._copy(r["url"]))
        menu.exec(self.results.viewport().mapToGlobal(pos))

    @staticmethod
    def _copy(text: str) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(text)

    # ---- download -----------------------------------------------------------
    def _downloading(self) -> bool:
        return self._dl_thread is not None and self._dl_thread.isRunning()

    def _update_buttons(self) -> None:
        item = self.results.currentItem()
        ok = item is not None and not item.isDisabled() and not self._downloading()
        self.download_btn.setEnabled(ok)

    def _download_selected(self) -> None:
        item = self.results.currentItem()
        if item is not None:
            self._download_item(item)

    def _download_item(self, item: QTreeWidgetItem) -> None:
        r = item.data(0, Qt.UserRole)
        if r["live"]:
            return
        self._download(r["url"], r["title"], r["duration"])

    def _download(self, url: str, title: str | None, length) -> None:
        if self._downloading():
            return
        if length and length > LONG_VIDEO_SECONDS:
            answer = QMessageBox.question(
                self, "Long video",
                f"“{title}” is {format_duration(length)} long. Long videos take a while to "
                "download and use a lot of memory.\n\nDownload it anyway?",
            )
            if answer != QMessageBox.Yes:
                return
        self._start_download(url, title)

    def _start_download(self, url: str, title: str | None) -> None:
        self._last = (url, title)
        self._set_busy(True, f"Downloading {title or url}…")
        self._dl_thread, self._dl_worker = start_download(
            url, self.library.sounds_dir, self._owner, self.library.settings.cookies_browser)
        self._dl_worker.progress.connect(self._on_progress)
        self._dl_worker.status.connect(self.status.setText)
        self._dl_worker.finished.connect(self._on_done)
        self._dl_worker.failed.connect(self._on_failed)

    def _set_busy(self, busy: bool, text: str) -> None:
        self.status.setText(text)
        self.progress.setVisible(busy)
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.query.setEnabled(not busy)
        self.search_btn.setEnabled(not busy)
        self.results.setEnabled(not busy)
        self.close_btn.setText("Cancel" if busy else "Close")
        self.download_btn.setEnabled(False)
        if not busy:
            self._update_buttons()

    def _on_progress(self, frac: float) -> None:
        if frac < 0:
            self.progress.setRange(0, 0)  # size unknown: busy indicator
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(frac * 1000))

    def _on_done(self, path: str, title: str) -> None:
        self.result_path, self.result_title = path, title
        self.accept()

    def _on_failed(self, msg: str) -> None:
        self._dl_thread = None
        if needs_sign_in(msg):
            self._set_busy(False, "Download failed: YouTube wants you signed in for this video.")
            browser = ask_sign_in_browser(self, self.library.settings.cookies_browser, msg)
            if browser:
                self.library.settings.cookies_browser = browser
                self.library.save()
                self._start_download(*self._last)
            return
        self._set_busy(False, f"Download failed: {msg}")

    def reject(self) -> None:
        if self._downloading():
            # First press cancels the download; the dialog stays open.
            self._dl_worker.cancel()
            self.status.setText("Cancelling…")
            return
        super().reject()


def ask_sign_in_browser(parent, current: str, error: str) -> str | None:
    """Ask which browser's YouTube sign-in to download with. None = cancelled."""
    age = "bot" not in error.lower()
    dlg = QDialog(parent)
    dlg.setWindowTitle("Sign-in needed")
    lay = QVBoxLayout(dlg)
    if age:
        why = ("This video is age-restricted. YouTube only lets signed-in adults "
               "watch it, so Slamdeck can only download it while signed in.")
    else:
        why = "YouTube wants proof you aren't a bot, so Slamdeck needs to download while signed in."
    text = (f"{why}\n\nSlamdeck can use your YouTube sign-in from a web browser on this PC. "
            "Sign in to YouTube in that browser first"
            + (" with an account that's 18 or older." if age else "."))
    if current:
        text += (f"\n\nDownloading with {COOKIE_BROWSERS.get(current, current)}'s sign-in "
                 "didn't work. Check that you're signed in to YouTube there, or pick "
                 "another browser.\n\n(Error: " + error.strip()[:300] + ")")
    label = QLabel(text)
    label.setWordWrap(True)
    lay.addWidget(label)
    hint = QLabel("Firefox works best. On Windows, Slamdeck often can't read the sign-in "
                  "from Chrome, Edge and Brave; close the browser fully and try again.")
    hint.setWordWrap(True)
    hint.setStyleSheet("color: gray;")
    lay.addWidget(hint)
    form = QFormLayout()
    box = QComboBox()
    for key, name in COOKIE_BROWSERS.items():
        box.addItem(name, key)
    box.setCurrentIndex(max(box.findData(current or "firefox"), 0))
    form.addRow("Use the sign-in from", box)
    lay.addLayout(form)
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
    buttons.addButton("Try again", QDialogButtonBox.AcceptRole)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    lay.addWidget(buttons)
    dlg.resize(460, dlg.sizeHint().height())
    return box.currentData() if dlg.exec() else None

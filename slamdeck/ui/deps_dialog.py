"""Offers to install what optional features need: system tools (Linux), VB-CABLE (Windows)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QVBoxLayout,
)

from slamdeck import sysdeps
from slamdeck.tasks import run_in_thread


class DepsDialog(QDialog):
    """dont_ask is True if the user ticked "Don't ask again"."""

    def __init__(self, missing: list[sysdeps.Component], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Optional system tools")
        self.missing = missing
        self.installed = False
        pm = sysdeps.package_manager()
        self.cmd = sysdeps.install_command(missing, pm)

        lay = QVBoxLayout(self)
        items = "".join(f"<li><b>{c.label}</b>: for {c.purpose}</li>" for c in missing)
        intro = QLabel(f"Slamdeck works without these, but they turn on extra features:<ul>{items}</ul>")
        intro.setTextFormat(Qt.RichText)
        intro.setWordWrap(True)
        lay.addWidget(intro)

        buttons = QHBoxLayout()
        self.install_btn = QPushButton("Install")
        later = QPushButton("Not now")
        if self.cmd:
            lay.addWidget(QLabel("Install them with this command:"))
            row = QHBoxLayout()
            line = QLineEdit(sysdeps.shell_text(self.cmd))
            line.setReadOnly(True)
            copy = QPushButton("Copy")
            copy.clicked.connect(lambda: QApplication.clipboard().setText(line.text()))
            row.addWidget(line, 1)
            row.addWidget(copy)
            lay.addLayout(row)
            if sysdeps.can_install_graphically():
                self.install_btn.setToolTip("Asks for your password, then installs them")
            else:
                self.install_btn.setEnabled(False)
                self.install_btn.setToolTip("pkexec isn't available: run the command in a terminal")
        else:
            self.install_btn.setEnabled(False)
            names = ", ".join(c.label for c in missing)
            lay.addWidget(QLabel(f"Install {names} with your system's package manager."))
        self.dont_ask = QCheckBox("Don't ask again")
        lay.addWidget(self.dont_ask)
        buttons.addStretch(1)
        buttons.addWidget(later)
        buttons.addWidget(self.install_btn)
        lay.addLayout(buttons)

        later.clicked.connect(self.reject)
        self.install_btn.clicked.connect(self._install)

    def _install(self) -> None:
        self.install_btn.setEnabled(False)
        self.install_btn.setText("Installing…")
        worker = run_in_thread(lambda: sysdeps.install(self.cmd), self)
        worker.finished.connect(self._done)
        worker.failed.connect(self._failed)

    def _done(self, _result) -> None:
        self.installed = True
        still = sysdeps.missing()
        if still:
            QMessageBox.warning(self, "Install", "Some tools still weren't found: "
                                + ", ".join(c.label for c in still))
        else:
            QMessageBox.information(self, "Install", "Installed. The new features are ready.")
        self.accept()

    def _failed(self, msg: str) -> None:
        self.install_btn.setEnabled(True)
        self.install_btn.setText("Install")
        if msg != "Cancelled.":
            QMessageBox.warning(self, "Install failed", msg)


class CableDialog(QDialog):
    """Windows: offers to download VB-CABLE and open VB-Audio's installer.

    dont_ask is a "Don't ask again" checkbox; started is True once the setup was opened.
    """

    def __init__(self, parent=None, show_dont_ask: bool = True):
        super().__init__(parent)
        from slamdeck import wincable

        self._wincable = wincable
        self.started = False
        self.setWindowTitle("Virtual cable")
        lay = QVBoxLayout(self)
        intro = QLabel(
            "To play sounds into Discord or a game, Slamdeck needs a virtual cable. "
            "It can download <b>VB-CABLE</b> from vb-audio.com and open its installer for you."
            "<br><br>Windows will ask for permission, then click <b>Install Driver</b> in "
            "VB-Audio's window. Restart your PC afterwards: Slamdeck then sets itself up "
            "to use the cable, and you pick <b>CABLE Output</b> as your mic in Discord."
            "<br><br>VB-CABLE is made by VB-Audio (<a href='https://vb-cable.com'>"
            "vb-cable.com</a>). It's donationware: free to use, and donations are welcome.")
        intro.setTextFormat(Qt.RichText)
        intro.setOpenExternalLinks(True)
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.dont_ask = QCheckBox("Don't ask again")
        self.dont_ask.setVisible(show_dont_ask)
        lay.addWidget(self.dont_ask)
        buttons = QHBoxLayout()
        later = QPushButton("Not now")
        self.install_btn = QPushButton("Download and install")
        self.install_btn.setDefault(True)
        buttons.addStretch(1)
        buttons.addWidget(later)
        buttons.addWidget(self.install_btn)
        lay.addLayout(buttons)
        later.clicked.connect(self.reject)
        self.install_btn.clicked.connect(self._install)

    def _install(self) -> None:
        self.install_btn.setEnabled(False)
        self.install_btn.setText("Downloading…")
        worker = run_in_thread(self._wincable.download, self)
        worker.finished.connect(self._downloaded)
        worker.failed.connect(self._failed)

    def _downloaded(self, folder) -> None:
        try:
            self._wincable.run_setup(folder)
        except self._wincable.CableError as exc:
            self._failed(str(exc))
            return
        self.started = True
        QMessageBox.information(
            self, "VB-CABLE",
            "Finish VB-Audio's installer, then restart your PC.\n\n"
            "Next time Slamdeck starts it plays through the cable, and you still hear the "
            "sounds yourself. In Discord, choose “CABLE Output” as your input device.")
        self.accept()

    def _failed(self, msg: str) -> None:
        self.install_btn.setEnabled(True)
        self.install_btn.setText("Download and install")
        if msg != "Cancelled.":
            QMessageBox.warning(self, "VB-CABLE", msg)

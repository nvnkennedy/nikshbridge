"""A quiet note when a newer NikShBridge is out (item 36; the picture "M5 + M6", OKed 18.12.).

At the start, at most once a day, PyPI is asked in the background. A newer version: a note in the status bar - "NikShBridge x.y.z is
out", What's new (the release page), Update... (what Help > Check for updates does) and x, which hides it until the next version. Nothing
newer, no network, or NikShBridge not on PyPI yet: nothing is shown. Settings > Startup turns it off; inside a host it never asks (the
host updates its tools)."""
from __future__ import annotations

import time

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from . import qtutil, settings

ONCE_IN_S = 24 * 3600


class VersionNote(QWidget):
    """The note; it sits in the status bar, hidden until there is something to say."""

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self.setObjectName("versionNote")
        self.shown_for = None            # the version the note says is out
        self.asking = False
        self._jobs = set()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 6, 0)
        row.setSpacing(6)
        self._said = QLabel("")
        self._said.setObjectName("versionNoteText")
        row.addWidget(self._said)
        for words, slot, tip in (("What's new", self._whats_new, "The release page of the newer version"),
                                 ("Update…", self._update, "As Help › Check for updates"),
                                 ("✕", self.hide_until_next, "Hide this until the next version")):
            button = QToolButton(self)
            button.setText(words)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.clicked.connect(slot)
            row.addWidget(button)
        self.hide()

    def text(self) -> str:
        return self._said.text()

    def start(self) -> None:
        """Ask PyPI in the background, if it is wanted and due."""
        if getattr(self._window, "embedded", False) or not settings.get("update_note"):
            return
        if time.time() - float(settings.get("update_note_asked_at") or 0) < ONCE_IN_S:
            return
        settings.save({"update_note_asked_at": time.time()})
        from .. import update
        self.asking = True
        qtutil.run_job(self._jobs, lambda: update.latest_or_why(), on_done=self._heard, on_fail=lambda _why: self._done())

    def _done(self) -> None:
        self.asking = False

    def _heard(self, result) -> None:
        from .. import update
        self._done()
        latest, _why = result if isinstance(result, tuple) else (result, "")
        if not latest or not update.is_newer(latest) or latest == (settings.get("update_note_hidden_for") or ""):
            return
        self.shown_for = latest
        self._said.setText(f"NikShBridge {latest} is out")
        self.show()

    def hide_until_next(self) -> None:
        if self.shown_for:
            settings.save({"update_note_hidden_for": self.shown_for})
        self.shown_for = None
        self.hide()

    def _whats_new(self) -> None:
        from .. import update
        QDesktopServices.openUrl(QUrl(update.RELEASES_URL))

    def _update(self) -> None:
        check = getattr(self._window, "check_updates", None)
        if callable(check):
            check()

    def close_jobs(self) -> None:
        qtutil.close_jobs(self._jobs)

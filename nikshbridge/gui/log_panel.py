"""Colored, capped log view with levels (debug/info/success/warning/error), a
level filter, and Clear / Save controls."""

from __future__ import annotations

import time
import webbrowser

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QFont, QTextCursor, QTextCharFormat, QColor
from PySide6.QtWidgets import (QGroupBox, QVBoxLayout, QHBoxLayout, QPushButton,
                               QPlainTextEdit, QCheckBox, QComboBox, QLabel)

from . import theme
from .latest import LatestButton, TextFollower
from .wholefile import writing

DOCS_URL = "https://pypi.org/project/nikshbridge/"

# severity rank used by the level filter
_RANK = {"DEBUG": 0, "INFO": 1, "SUCCESS": 1, "OK": 1,
         "WARN": 2, "WARNING": 2, "stderr": 2, "ERROR": 3}
# the filter choices -> minimum rank shown
_FILTERS = [("All", 0), ("Info and up", 1), ("Warnings and up", 2), ("Errors only", 3)]
_TIME_COLOR = "#7a828c"         # the dim timestamp
_RECOLOR_MS = 150               # theme changes this close together re-draw once


class LogPanel(QGroupBox):
    appended = Signal(str)          # every line, for an embedding application

    def __init__(self, parent=None):
        # no title of its own: the dock it sits in is called Log already
        super().__init__("", parent)
        self.setObjectName("logPanel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(QFont("Cascadia Mono", 9))
        self.view.setMaximumBlockCount(50000)
        self.view.setUndoRedoEnabled(False)  # a read-only log: no undo copy of every line

        self._entries = []          # (rank, level, text) for re-rendering on filter
        self._min_rank = 0
        try:
            self._colors = theme.log_colors(theme.current_name())
        except Exception:
            self._colors = theme.LOG_COLORS
        self._fmts = None           # char formats for _colors, made when first needed
        # A theme change re-draws the whole log; stepping through the Settings
        # theme list (or clicking the light / dark switch repeatedly) does it once.
        self._recolor = QTimer(self)
        self._recolor.setSingleShot(True)
        self._recolor.setInterval(_RECOLOR_MS)
        self._recolor.timeout.connect(self._render_all)

        row = QHBoxLayout()
        row.addWidget(QLabel("Show:"))
        self.level_filter = QComboBox()
        for label, _rank in _FILTERS:
            self.level_filter.addItem(label, _rank)
        at = self.level_filter.findData(_RANK["INFO"])
        if at >= 0:                              # (every adb command is in there, too: shown on request)
            self.level_filter.setCurrentIndex(at)
            self._min_rank = _RANK["INFO"]
        self.level_filter.setToolTip("Filter the log by severity.")
        self.level_filter.currentIndexChanged.connect(self._on_filter)
        row.addWidget(self.level_filter)
        self.silent = QCheckBox("Silent")
        self.silent.setToolTip("No error or warning cards while the log shows: it has them all")
        row.addWidget(self.silent)
        row.addStretch(1)
        self.latest = LatestButton(ghost=True)
        self.follower = TextFollower(self.view, self.latest)
        row.addWidget(self.latest)
        clear = QPushButton("Clear"); clear.setProperty("role", "ghost")
        clear.clicked.connect(self.clear)
        save = QPushButton("Save log…"); save.setProperty("role", "ghost")
        save.clicked.connect(self._save)
        docs = QPushButton("Help / Docs"); docs.setProperty("role", "ghost")
        docs.clicked.connect(lambda: webbrowser.open(DOCS_URL))
        row.addWidget(clear); row.addWidget(save); row.addWidget(docs)

        lay.addWidget(self.view, 1)
        lay.addLayout(row)

    # ---- levels ----
    @staticmethod
    def _detect(text: str):
        """Return (rank, level) for a message — from an explicit [LEVEL] tag or a
        leading LEVEL word, defaulting to INFO."""
        if text.lstrip().startswith(("$ ", "-> ")):     # a command the program runs, not a message
            return _RANK["DEBUG"], "DEBUG"
        up = text.upper()
        for key in ("ERROR", "WARNING", "WARN", "SUCCESS", "OK", "DEBUG", "INFO"):
            if f"[{key}]" in up or up.lstrip().startswith(key):
                return _RANK.get(key, 1), key
        if "stderr" in text:
            return 2, "stderr"
        return 1, "INFO"

    def append(self, text: str):
        rank, level = self._detect(text)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self._entries.append((rank, level, text, ts))
        if len(self._entries) > 50000:
            del self._entries[:10000]
        if rank >= self._min_rank:
            self._render(level, text, ts)
        self.appended.emit(text)

    def set_theme(self, name: str):
        """Re-colour the log for a new app theme (light needs darker hues). New
        lines take the colours at once; the lines already shown are re-drawn
        shortly after, once however many changes come in a row."""
        self._colors = theme.log_colors(name)
        self._fmts = None
        self._recolor.start()

    def _formats(self) -> dict:
        """One char format per level (and the dim timestamp under None)."""
        if self._fmts is None:
            self._fmts = {}
            for level, color in list(self._colors.items()) + [(None, _TIME_COLOR)]:
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(color))
                self._fmts[level] = fmt
        return self._fmts

    @staticmethod
    def _insert(cur, formats, level: str, text: str, ts: str = ""):
        fmt = formats.get(level) or formats["INFO"]
        tfmt = formats[None]
        lines = text.splitlines() or [""]
        pad = " " * (len(ts) + 1) if ts else ""
        for i, line in enumerate(lines):
            if i:
                cur.insertText("\n")
                if pad:
                    cur.insertText(pad, tfmt)        # align continuation lines
            elif ts:
                cur.insertText(ts + " ", tfmt)       # timestamp prefix (first line)
            cur.insertText(line, fmt)
        cur.insertText("\n")

    def _coloured_items(self):
        """What the view shows, as log_export's ``(runs, line break)``: each
        entry the filter lets through, its timestamp dimmed, its lines in its
        level's colour."""
        when = (_TIME_COLOR, None, False)
        for rank, level, text, ts in list(self._entries):
            if rank < self._min_rank:
                continue
            look = (self._colors.get(level) or self._colors.get("INFO"), None, False)
            pad = " " * (len(ts) + 1) if ts else ""
            for i, line in enumerate(text.splitlines() or [""]):
                head = [(ts + " ", when)] if (ts and not i) else ([(pad, None)] if pad else [])
                yield head + [(line, look)], "\n"

    def _render(self, level: str, text: str, ts: str = ""):
        # follow new lines only while following (at the bottom) - the view is
        # not yanked away from something the user scrolled up to read; the
        # lines are counted for the Latest button meanwhile
        with self.follower.appending():
            cur = QTextCursor(self.view.document()); cur.movePosition(QTextCursor.End)
            self._insert(cur, self._formats(), level, text, ts)
        self.follower.added(len(text.splitlines()) or 1)

    def _render_all(self, recount: bool = False):
        """Re-draw every entry the filter lets through, in one pass: one edit
        block, with the view not repainting until it is done. Line by line (a
        layout and a scroll each) a full log took 10 s, on every theme change."""
        self._recolor.stop()
        view, bar = self.view, self.view.verticalScrollBar()
        position = bar.value()
        formats = self._formats()
        # (following: it ends at the newest line; else a re-colour keeps what
        # the user was reading)
        with self.follower.held(recount):
            view.setUpdatesEnabled(False)
            try:
                view.clear()
                cur = QTextCursor(view.document())
                cur.beginEditBlock()
                try:
                    for rank, level, text, ts in self._entries:
                        if rank >= self._min_rank:
                            self._insert(cur, formats, level, text, ts)
                finally:
                    cur.endEditBlock()
            finally:
                view.setUpdatesEnabled(True)
            if not self.follower.following:
                bar.setValue(min(position, bar.maximum()))

    def _on_filter(self):
        self._min_rank = self.level_filter.currentData() or 0
        self._render_all(recount=True)       # (other lines shown: counted afresh)

    def clear(self):
        self._entries = []
        with self.follower.held():
            self.view.clear()

    def _save(self):
        from . import log_export
        path, fmt = log_export.ask_save_path(self, "Save log", "session")
        if path:
            self.save_to(path, fmt)

    def save_to(self, path: str, fmt: str = None) -> None:
        """The log as the view shows it (what the filter lets through, with
        the timestamps): plain text, or with its colours (log_export; *fmt*
        None: the one *path*'s extension names)."""
        from . import log_export
        if fmt is None:
            fmt = log_export.format_for_path(path)
        if path:
            try:
                if fmt in ("txt", "log"):
                    with writing(path, "w", encoding="utf-8") as fh:
                        fh.write(self.view.toPlainText())
                else:
                    palette = self.view.palette()
                    page = log_export.Page(palette.text().color().name(),
                                           palette.base().color().name(),
                                           self.view.font().family(),
                                           int(self.view.font().pointSizeF() or 9))
                    log_export.export(path, fmt, self._coloured_items(), page)
            except OSError as exc:
                self.append(f"[ERROR] Could not save the log to {path}: {exc}")
                return
            self.append(f"[OK] Log saved to {path}")
            from . import toast
            toast.saved_toast(self, path, "Log")

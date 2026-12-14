"""The first start: which parts to show, and whether to take over the sessions of ADB Central and Shell Central."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from .. import kinds, old_tools
from . import settings
from .start_page import _PAGE_MARGIN, CARD_WIDTH, NameLabel, _Tile

_CHOICES = (("all", "plus", "blue", "Everything", "Console, ADB, SSH and Serial", ("adb", "ssh")),
            ("adb", "phone", "green", "Console + ADB", "Phones and head units: terminal, screen, files, apps", ("adb",)),
            ("ssh", "server", "teal", "Console + SSH and Serial", "Linux, QNX, servers and COM ports", ("ssh",)))


class FirstStart(QWidget):
    """``chosen`` comes once the parts are saved and what was asked for is taken over."""

    chosen = Signal(str)                        # what was taken over, in words ("" = nothing)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.setObjectName("startPage")
        self._store = store
        self.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll)
        page = QWidget()
        page.setObjectName("startPart")
        scroll.setWidget(page)
        centre = QVBoxLayout(page)
        centre.setContentsMargins(*(_PAGE_MARGIN,) * 4)
        centre.addStretch(1)
        across = QHBoxLayout()
        across.addStretch(1)
        self.card = QFrame()
        self.card.setObjectName("startCard")
        self.card.setMaximumWidth(CARD_WIDTH)
        self.card.setMinimumWidth(320)
        across.addWidget(self.card, 100)
        across.addStretch(1)
        centre.addLayout(across)
        centre.addStretch(1)

        column = QVBoxLayout(self.card)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(10)
        for words, name in (("Welcome to NikShBridge", "startName"), ("Choose the parts you need. Settings › Parts changes it at any time.", "startAsk")):
            if name == "startName":
                column.addWidget(NameLabel(words), 0, Qt.AlignHCenter)
                continue
            label = QLabel(words)
            label.setObjectName(name)
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)
            column.addWidget(label)
        self.tiles = {}
        for key, glyph, tone, title, line, parts in _CHOICES:
            tile = _Tile(glyph, tone, title, line)
            tile.clicked.connect(lambda _=False, p=parts: self._choose(p))
            absent = [f"pip install {p.extra}" for p in kinds.PARTS if p.key in parts and kinds.missing(p)]
            if absent:
                tile.setToolTip("Not installed yet: " + ", ".join(absent))
            self.tiles[key] = tile
            column.addWidget(tile)
        self._tools = old_tools.found()
        self.take = QCheckBox("Take over my saved sessions, quick commands and settings")
        self.passwords = QCheckBox("and the passwords saved with them")
        if self._tools:
            head = QLabel(f"Coming from {' and '.join(self._tools)}?")
            head.setObjectName("startCaption")
            column.addWidget(head)
            self.take.setChecked(True)
            column.addWidget(self.take)
            if old_tools.SHELL in self._tools:
                row = QHBoxLayout()
                row.addSpacing(26)
                row.addWidget(self.passwords)
                row.addStretch(1)
                column.addLayout(row)
                self.passwords.setToolTip("They are read from this PC's password store and kept there for NikShBridge as well")
                self.take.toggled.connect(self.passwords.setEnabled)
            said = QLabel(f"{' and '.join(self._tools)} stay{'s' if len(self._tools) == 1 else ''} as {'it is' if len(self._tools) == 1 else 'they are'}.")
            said.setObjectName("mutedHint")
            column.addWidget(said)

    def sizeHint(self):  # noqa: N802 - Qt API
        return QSize(CARD_WIDTH + 2 * _PAGE_MARGIN, 480)

    def _choose(self, parts):
        words = ""
        if self._tools and self.take.isChecked():
            try:
                words = str(old_tools.take(self._store, settings, self._tools, self.passwords.isChecked()))
            except Exception as exc:            # whatever it is, it must not keep anyone from starting
                words = f"Nothing was taken over: {exc}"
        settings.save({"parts": list(parts)})
        self.chosen.emit(words)

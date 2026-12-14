"""The window's status bar: its message ends with "…" where the chips at the
right leave too little room, and the whole text is its tooltip then."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QStatusBar, QStyle, QStyleOption, QStylePainter


class StatusBar(QStatusBar):
    _MARGIN = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self.messageChanged.connect(lambda _text: self._sync_tip())

    def text_room(self) -> QRect:
        """Where the message goes: up to the first thing at the right."""
        right = self.width()
        for child in self.children():
            if child.isWidgetType() and not child.isHidden() and child.width() > 0:
                right = min(right, child.x())
        return QRect(self._MARGIN, 0, max(0, right - 2 * self._MARGIN), self.height())

    def shown_text(self) -> str:
        """The message as it is drawn."""
        return self.fontMetrics().elidedText(self.currentMessage(), Qt.ElideRight,
                                             self.text_room().width())

    def _sync_tip(self) -> None:
        text = self.currentMessage()
        self.setToolTip("" if self.shown_text() == text else text)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._sync_tip()

    def paintEvent(self, event):  # noqa: N802 - Qt API
        """As QStatusBar paints it, but for the message (Qt cuts it off)."""
        painter = QStylePainter(self)
        option = QStyleOption()
        option.initFrom(self)
        painter.drawPrimitive(QStyle.PE_PanelStatusBar, option)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.text_room(), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
                         self.shown_text())

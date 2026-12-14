"""The red bar over a screen that is recorded.

It says for the whole recording that it runs, how long and into which file,
and stops it: the Record button's label alone was easy to miss.  It has a row
of its own above the picture (MirrorPanel's layout), as scrcpy's window lies
over the page and hides what is under it.  It only shows and asks: the panel
says what is true (MirrorPanel._sync_record_bar).
"""

from __future__ import annotations

import os
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy

from .qtutil import elided


def clock(seconds) -> str:
    """A running time: 0:42, 12:05, 1:02:03."""
    seconds = max(0, int(seconds))
    hours, minutes, seconds = seconds // 3600, seconds // 60 % 60, seconds % 60
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class _MiddleElided(QLabel):
    """A file's name, cut in its middle when there is no room: its end, with
    the time or the part's number, tells two recordings apart."""

    def minimumSizeHint(self):  # noqa: N802 (Qt's name)
        return QSize(1, super().minimumSizeHint().height())

    def paintEvent(self, _event):  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        rect = self.contentsRect()
        text = elided(self.fontMetrics(), self.text(), Qt.ElideMiddle, rect.width())
        self.style().drawItemText(painter, rect, int(Qt.AlignLeft | Qt.AlignVCenter),
                                  self.palette(), self.isEnabled(), text, QPalette.WindowText)
        painter.end()


class RecordBar(QFrame):
    """Dot, "Recording", the time, the file, "Stop and save"."""

    stop_requested = Signal()

    STOP, STOP_SHORT = "Stop and save", "Stop"
    _TICK_MS = 250  # the time is never a whole second behind
    _LEAST_NAME = 70  # px: a file name in less says nothing

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("recordBar")
        self._since = time.monotonic()
        self._saving = False
        self.dot = QLabel()
        self.dot.setObjectName("recordDot")
        self.dot.setFixedSize(12, 12)
        self.title = QLabel()
        self.title.setObjectName("recordTitle")
        self.time = QLabel()
        self.time.setObjectName("recordTime")
        self.file = _MiddleElided()
        self.file.setObjectName("recordFile")
        self.file.setTextFormat(Qt.PlainText)
        self.file.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.btn_stop = QPushButton(self.STOP)
        self.btn_stop.setObjectName("recordStop")
        self.btn_stop.setProperty("role", "danger")
        self.btn_stop.setFocusPolicy(Qt.NoFocus)  # the keyboard stays with the screen
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setAccessibleName("Stop and save the recording")
        self.btn_stop.setToolTip("Stop the recording and save it to your PC")
        self.btn_stop.clicked.connect(lambda _checked=False: self.stop_requested.emit())
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 4, 8, 4)
        row.setSpacing(10)
        for widget in (self.dot, self.title, self.time, self.file, self.btn_stop):
            row.addWidget(widget)
        row.addStretch(1)
        self._timer = QTimer(self)
        self._timer.setInterval(self._TICK_MS)
        self._timer.timeout.connect(self._tick)

    # ---- what it says ----
    def show_recording(self, path, seconds=0.0, part=1) -> None:
        """A recording into *path* that has run for *seconds*."""
        self._since = time.monotonic() - float(seconds)
        self._saving = False
        self._say("Recording" if part < 2 else f"Recording, part {part}", path)
        self._tick()
        self._timer.start()

    def show_saving(self, path) -> None:
        self._saving = True
        self._timer.stop()
        self._say("Saving the recording…", path)

    def end(self) -> None:
        self._timer.stop()
        self.hide()

    def _say(self, title, path) -> None:
        path = str(path or "")
        self.title.setText(title)
        self.file.setText(os.path.basename(path))
        self.file.setToolTip(path)
        self._fit()

    def _tick(self) -> None:
        text = clock(time.monotonic() - self._since)
        if text != self.time.text():
            longer = len(text) != len(self.time.text())
            self.time.setText(text)
            if longer:
                self._fit()

    # ---- its room ----
    def _stop_width(self, text) -> int:
        """The button's width with *text*, whichever it has."""
        metrics, button = self.btn_stop.fontMetrics(), self.btn_stop
        return (button.sizeHint().width() - metrics.horizontalAdvance(button.text())
                + metrics.horizontalAdvance(text))

    def _needs(self, *widgets, stop="") -> int:
        """The width *widgets* need side by side (and the button, with its
        label *stop*)."""
        margins, gap = self.layout().contentsMargins(), self.layout().spacing()
        widths = [w.sizeHint().width() for w in widgets]
        if stop:
            widths.append(self._stop_width(stop))
        return sum(widths) + gap * len(widths) + margins.left() + margins.right()

    def _fit(self) -> None:
        """Show what the width has room for.  The last to go are the dot, the
        time and the button, whose label gets shorter first."""
        for widget in (self.title, self.time, self.file, self.btn_stop):
            widget.ensurePolished()
        # one width for every time of as many digits, so nothing moves
        digits = "".join("8" if c.isdigit() else c for c in self.time.text())
        self.time.setMinimumWidth(self.time.fontMetrics().horizontalAdvance(digits) + 2)
        room, saving = self.width(), self._saving
        named = bool(self.file.text())
        if saving:
            title, name = True, named and room >= (
                self._needs(self.dot, self.title) + self.layout().spacing() + self._LEAST_NAME)
        else:
            parts = (self.dot, self.title, self.time)
            whole = self._needs(*parts, stop=self.STOP)
            name = named and room >= whole + self.layout().spacing() + self._LEAST_NAME
            title = room >= self._needs(*parts, stop=self.STOP_SHORT)
            self.btn_stop.setText(self.STOP if room >= whole else self.STOP_SHORT)
        self.title.setVisible(title)
        self.file.setVisible(name)
        self.time.setVisible(not saving)
        self.btn_stop.setVisible(not saving)

    def resizeEvent(self, event):  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        self._fit()

    def showEvent(self, event):  # noqa: N802 (Qt's name)
        super().showEvent(event)
        self._fit()

    def minimumSizeHint(self):  # noqa: N802 (Qt's name)
        """The dot, the time and the short button: the bar never widens its page."""
        return QSize(self._needs(self.dot, self.time, stop=self.STOP_SHORT),
                     self.sizeHint().height())

    def sizeHint(self):  # noqa: N802 (Qt's name)
        """One height, with the button or without it: the picture under the
        bar does not change its size when the saving begins."""
        margins = self.layout().contentsMargins()
        for widget in (self, self.title, self.time, self.btn_stop):
            widget.ensurePolished()
        height = max(self.btn_stop.sizeHint().height(), self.title.sizeHint().height())
        return QSize(self._needs(self.dot, self.title, self.time, stop=self.STOP),
                     height + margins.top() + margins.bottom()
                     + self.height() - self.contentsRect().height())  # (its edges)

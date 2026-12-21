"""Following the newest line, and the "↓ Latest" button.

Every log and output view (the app's Log, a session's Logs, the SSH, serial
and local terminals) follows the newest line while it is at the bottom.
Scrolled up, it stays where the user is while lines keep coming in; the button
is enabled then and counts the lines that came meanwhile. A click, scrolling
back to the bottom, or Ctrl+End follows again. While following, the button is
there but disabled - it says which of the two the view is doing.
"""
from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QPushButton

LABEL = "↓ Latest"
TIP_FOLLOWING = "Showing the newest line"
TIP_PAUSED = "Scrolled up: new lines keep coming - click for the newest"


def label(new: int) -> str:
    """The button's text: with how many lines came since the view stopped."""
    return f"{LABEL} (+{new})" if new > 0 else LABEL


class LatestButton(QPushButton):
    """Disabled while its view follows the newest line; enabled, with the
    lines that came meanwhile, while it does not. *ghost*: the look of the
    buttons beside it in a log's row (else a page row's)."""

    def __init__(self, parent=None, ghost: bool = False):
        super().__init__(LABEL, parent)
        if ghost:
            self.setProperty("role", "ghost")
            self.setObjectName("latestGhost")       # (its greyed look: theme.py)
        else:
            # (a page row's look; text only, so not one of its icon buttons)
            self.setObjectName("latestButton")
            self.setFixedHeight(28)
        # (text only: a Compact row or a narrow one keeps it whole)
        self.setProperty("keepText", True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.show_state(True, 0)

    def show_state(self, following: bool, new: int = 0) -> None:
        self.setEnabled(not following)
        self.setText(LABEL if following else label(new))
        self.setToolTip(TIP_FOLLOWING if following else TIP_PAUSED)

    def follow_terminal(self, term) -> None:
        """Show *term*'s state (vt100.Vt100Terminal); a click goes to its newest line."""
        term.following_changed.connect(self.show_state)
        self.clicked.connect(lambda: (term.scroll_to_bottom(), term.setFocus()))
        self.show_state(*term.following_state())


class TextFollower(QObject):
    """Following the newest line of a QPlainTextEdit: on while its scroll bar
    is at the bottom, off once the user scrolls up. The view's owner says how
    many lines it added (:meth:`added`); they are counted while it is off.
    *button* (a LatestButton) shows the state and goes to the newest line."""

    changed = Signal(bool, int)          # following, lines added since it stopped

    def __init__(self, view, button: "LatestButton | None" = None):
        super().__init__(view)
        self.view = view
        self.following = True
        self.new = 0
        self._holding = 0
        bar = view.verticalScrollBar()
        bar.valueChanged.connect(self._moved)
        bar.rangeChanged.connect(self._grown)
        # Ctrl+End: the newest line, also where the view takes no keyboard
        # navigation of its own (a read-only log). A shortcut, not an event
        # filter: that was called for every event of a focused log, a dozen
        # for each line added
        shortcut = QShortcut(QKeySequence("Ctrl+End"), view)
        shortcut.setContext(Qt.WidgetShortcut)
        shortcut.activated.connect(self.to_latest)
        if button is not None:
            self.changed.connect(button.show_state)
            button.clicked.connect(self.to_latest)
            button.show_state(True, 0)

    @contextmanager
    def held(self, recount: bool = True):
        """The view re-drawn by its owner (cleared and filled again): its
        scroll bar's moves meanwhile are not the user's. Following, it ends at
        the newest line; else the owner puts back what was in view - and if
        that is the bottom (fewer lines than before, or none), it follows.
        *recount*: the count starts again (other lines shown: the ones it
        counted may not be there now); not for the same lines in new colours."""
        self._holding += 1
        try:
            yield
        finally:
            self._holding -= 1
        if self._holding:
            return
        bar = self.view.verticalScrollBar()
        if self.following or bar.value() >= bar.maximum():
            self.to_latest()
        elif recount and self.new:
            self.new = 0
            self.changed.emit(False, 0)

    @contextmanager
    def appending(self):
        """New lines added at the end by the owner. Following, the view ends at
        the newest one. Scrolled up, the lines in view stay in view, also when
        the view drops its oldest lines to stay within its limit (that moved
        the scroll bar, which was taken for the user's scroll, and the lines
        drifted up under the user)."""
        bar = self.view.verticalScrollBar()
        anchor, into = None, 0
        if not self.following:
            anchor = self.view.cursorForPosition(QPoint(0, 0))
            into = bar.value() - anchor.block().firstLineNumber()
        self._holding += 1
        try:
            yield
        finally:
            self._holding -= 1
        if self._holding:
            return
        if self.following:
            self.to_latest()
        elif anchor is not None:
            # (the cursor moved with its line when lines above it were dropped)
            bar.setValue(anchor.block().firstLineNumber() + into)

    def added(self, lines: int) -> None:
        """*lines* new lines were added at the end of the view."""
        if lines > 0 and not self.following:
            self.new += lines
            self.changed.emit(False, self.new)

    def to_latest(self) -> None:
        """Show the newest line, and follow from here. (The scroll bar only:
        moving the text cursor there took away what the user had selected.)"""
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._set(True)

    def _moved(self, value: int) -> None:
        if self._holding:
            return
        self._set(value >= self.view.verticalScrollBar().maximum())

    def _grown(self, _low: int, high: int) -> None:
        if self._holding:
            return
        bar = self.view.verticalScrollBar()
        if self.following:
            bar.setValue(high)           # (a line added, or the view made narrower)
        elif bar.value() >= high:
            self._set(True)              # what was below is gone (cleared)

    def _set(self, following: bool) -> None:
        if following == self.following and (not following or not self.new):
            return
        self.following = following
        if following:
            self.new = 0
        self.changed.emit(following, self.new)

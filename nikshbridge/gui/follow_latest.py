"""A log or an output view follows its newest line, and says when it does not.

At the bottom, a view follows: new lines scroll it along.  Scrolled up, it
stays where the user reads while lines keep coming, and :class:`LatestButton`
in the view's button row says so ("↓ Latest (+N)", enabled); a click on it,
Ctrl+End, or scrolling back to the bottom follows again.  While the view
follows, the button is disabled.  The same look as the other tools of this
family (agreed texts).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QPushButton

LABEL = "↓ Latest"
TIP_FOLLOWING = "Showing the newest line"
TIP_PAUSED = "Scrolled up: new lines keep coming - click for the newest"


class LatestButton(QPushButton):
    """The "↓ Latest" button of *view* (a QAbstractScrollArea).

    While the view is at its bottom it follows: when its text grows, it is
    scrolled to the new bottom (so a view follows even where its owner did
    not scroll it).  While paused, the lines its document gets are counted
    on the button (an owner whose view has no document says them with
    :meth:`lines_added`).  *shortcut*: Ctrl+End jumps too (a terminal that
    scrolls on Ctrl+End by itself does without)."""

    following_changed = Signal(bool)

    def __init__(self, view, parent=None, *, slack: int = 4, shortcut: bool = True):
        super().__init__(LABEL, parent)
        self.setObjectName("latestButton")
        self.setProperty("role", "ghost")
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("Latest")
        self._view = self._bar = self._shortcut = self._doc = None
        self._slack = int(slack)
        self._with_shortcut = bool(shortcut)
        self._new = 0
        self._following = True
        self.clicked.connect(self.jump)
        if view is not None:
            self.set_view(view)
        self._show()

    def set_view(self, view) -> None:
        """The view this button follows (a toolbar made before its view)."""
        self._view = view
        self._bar = view.verticalScrollBar()
        self._bar.valueChanged.connect(lambda _value: self._check())
        self._bar.rangeChanged.connect(self._on_range)
        document = getattr(view, "document", None)
        if callable(document):
            self._doc = document()
            self._doc.contentsChange.connect(self._on_change)
        if self._with_shortcut:
            self._shortcut = QShortcut(QKeySequence("Ctrl+End"), view, activated=self.jump,
                                       context=Qt.WidgetWithChildrenShortcut)
        self._check()

    def is_following(self) -> bool:
        return self._following

    def new_lines(self) -> int:
        """Lines added since following paused."""
        return self._new

    def _at_bottom(self) -> bool:
        bar = self._bar
        return bar is None or bar.value() >= bar.maximum() - self._slack

    def lines_added(self, count: int = 1) -> None:
        """*count* lines came in; while paused they are counted on the button."""
        if not self._following and count > 0:
            self._new += int(count)
            self._show()

    def _on_change(self, position: int, _removed: int, added: int) -> None:
        """The view's text changed: new lines while paused are counted."""
        if self._following or added <= 0 or self._doc is None:
            return
        cursor = QTextCursor(self._doc)
        end = min(position + added, max(0, self._doc.characterCount() - 1))
        cursor.setPosition(min(position, end))
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        self.lines_added(cursor.selectedText().count("\u2029"))

    def jump(self) -> None:
        """To the newest line, following again."""
        self._new = 0
        if self._bar is not None:
            self._bar.setValue(self._bar.maximum())
        self._check()

    def _on_range(self, _minimum: int, maximum: int) -> None:
        if self._following:
            self._bar.setValue(maximum)  # (the text grew: stay at its end)
        self._check()

    def _check(self) -> None:
        following = self._at_bottom()
        if following:
            self._new = 0
        if following != self._following:
            self._following = following
            self.following_changed.emit(following)
        self._show()

    def _show(self) -> None:
        self.setEnabled(not self._following)
        paused_text = f"{LABEL} (+{self._new:,})" if self._new else LABEL
        self.setText(LABEL if self._following else paused_text)
        self.setToolTip(TIP_FOLLOWING if self._following else TIP_PAUSED)


class TerminalLatest(QPushButton):
    """"↓ Latest" for a terminal that draws its own scrollback (gui/vt100.Vt100Terminal), in the place of "Follow output": it
    follows the terminal's ``following_changed``, counts the lines that went into the scrollback while it was scrolled up
    (``lines_scrolled``), and a click goes back to the newest line.  The terminal's own Ctrl+End does the same."""

    def __init__(self, term=None, parent=None):
        super().__init__(LABEL, parent)
        self.setObjectName("latestButton")
        self.setProperty("role", "ghost")
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("Latest")
        self._term, self._new, self._following = None, 0, True
        self.clicked.connect(self.jump)
        if term is not None:
            self.set_view(term)
        self._show()

    def set_view(self, term) -> None:
        self._term = term
        term.following_changed.connect(self._on_following)
        term.lines_scrolled.connect(self.lines_added)
        self._on_following(bool(term._following))

    def is_following(self) -> bool:
        return self._following

    def _on_following(self, following: bool) -> None:
        self._following = bool(following)
        if self._following:
            self._new = 0
        self._show()

    def lines_added(self, count: int = 1) -> None:
        if not self._following and count > 0:
            self._new += int(count)
            self._show()

    def jump(self) -> None:
        self._new = 0
        if self._term is not None:
            self._term.scroll_to_bottom()
            self._term.setFocus()
        self._show()

    def _show(self) -> None:
        self.setEnabled(not self._following)
        paused_text = f"{LABEL} (+{self._new:,})" if self._new else LABEL
        self.setText(LABEL if self._following else paused_text)
        self.setToolTip(TIP_FOLLOWING if self._following else TIP_PAUSED)

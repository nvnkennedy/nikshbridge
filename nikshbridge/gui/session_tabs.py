"""The window's one tab row and the session tabs it holds.

Left to right: New session over the open session's strip, the session tabs (each with its kind's icon
and a state dot; the open tab has a stripe in its kind's colour), and on the right Quick connect and the work area button.

:class:`SessionTabs` keeps the open sessions' pages. It answers to the parts of
the QTabWidget API the window and the embedding API use (count, widget,
indexOf, addTab, insertTab, removeTab, currentWidget, currentIndex,
setCurrentIndex, tabText, tabBar, …, and currentChanged / tabCloseRequested),
but its tab bar lives in the tab row, apart from the pages, with New and Quick
connect. (The split view and the pinned sessions' grid are tabs too: see
split_view.py and pinned_grid.py.)
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QSizePolicy, QStackedLayout,
                               QTabBar, QToolButton, QWidget)

from . import glyphs, qtutil

ROW_HEIGHT = 32
COMPACT_ROW_HEIGHT = 28
STRIP_WIDTH, STRIP_COMPACT = 124, 40     # a session's strip (page_bar), with none open
NEW_TEXT = "New session"
NEW_LEAST = 40                           # the place of New session as a "+" alone
_NEW_GAP = 5                             # left and right of the button


class SessionTabBar(QTabBar):
    """The session tabs: the open one gets a stripe in its kind's colour."""

    def __init__(self, tone_of, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionTabs")
        self._tone_of = tone_of          # index -> colour tone of that tab
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setElideMode(Qt.ElideNone)
        self.setUsesScrollButtons(True)
        self.setIconSize(QSize(16, 16))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        super().paintEvent(event)
        index = self.currentIndex()
        if index < 0:
            return
        rect = self.tabRect(index)
        if not rect.isValid() or not rect.intersects(self.rect()):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(glyphs.tone_color(self._tone_of(index))))
        painter.drawRoundedRect(QRectF(rect.left() + 5, rect.top(), rect.width() - 12, 3),
                                1.2, 1.2)
        painter.end()

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt API
        if event.button() == Qt.MiddleButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.tabCloseRequested.emit(index)
                return
        super().mouseReleaseEvent(event)


class SessionTabs(QWidget):
    """The open sessions' pages, with the QTabWidget calls the window uses (see
    the module's notes). The tab bar is :meth:`tabBar`; place it yourself."""

    currentChanged = Signal(int)
    tabCloseRequested = Signal(int)
    countChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionStack")
        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._pages = []                 # in the tab bar's order
        self._away = {}                  # page -> the page of this row showing it (send_to)
        self._tones = {}                 # page -> colour tone of its tab
        self._bar = SessionTabBar(self._tone_at)
        self._bar.setVisible(False)      # no tabs yet
        self._bar.currentChanged.connect(self._on_bar_current)
        self._bar.tabCloseRequested.connect(self.tabCloseRequested)
        self._bar.tabMoved.connect(self._on_moved)

    # ---- QTabWidget's calls ----
    def tabBar(self):  # noqa: N802 - Qt API
        return self._bar

    def count(self):
        return len(self._pages)

    def widget(self, index):
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def indexOf(self, page):  # noqa: N802 - Qt API
        for i, other in enumerate(self._pages):
            if other is page:
                return i
        return -1

    def addTab(self, page, *args):  # noqa: N802 - Qt API
        return self.insertTab(len(self._pages), page, *args)

    def insertTab(self, index, page, *args):  # noqa: N802 - Qt API
        """insertTab(index, page, text) or insertTab(index, page, icon, text)."""
        icon, text = (args[0], args[1]) if len(args) == 2 else (QIcon(), args[0])
        index = max(0, min(index, len(self._pages)))
        known = self.indexOf(page)
        if known >= 0:                   # (QTabWidget moves a page added twice)
            self.removeTab(known)
            index = min(index, len(self._pages))
        self._pages.insert(index, page)
        self._stack.addWidget(page)
        at = self._bar.insertTab(index, icon, text)
        if self._bar.currentIndex() == at and self.currentWidget() is not page:
            self._on_bar_current(at)     # the first tab: current at once
        if self._bar.parentWidget() is not None:     # (never as a window of its own)
            self._bar.setVisible(True)
        self.countChanged.emit(len(self._pages))
        return at

    def removeTab(self, index):  # noqa: N802 - Qt API
        if not 0 <= index < len(self._pages):
            return
        page = self._pages.pop(index)
        self._tones.pop(page, None)
        self._away.pop(page, None)
        self._bar.removeTab(index)
        self._stack.removeWidget(page)
        page.hide()
        if not self._pages:
            self._bar.setVisible(False)  # (New session stays)
            self.currentChanged.emit(-1)
        self.countChanged.emit(len(self._pages))

    def currentIndex(self):  # noqa: N802 - Qt API
        return self._bar.currentIndex() if self._pages else -1

    def currentWidget(self):  # noqa: N802 - Qt API
        return self.widget(self.currentIndex())

    def setCurrentIndex(self, index):  # noqa: N802 - Qt API
        if not 0 <= index < len(self._pages):
            return
        page = self._pages[index]
        holder = self._away.get(page)
        if holder is not None:           # (shown there: that tab, its part in use)
            holder.bring_forward(page)
            index = self.indexOf(holder)
        self._bar.setCurrentIndex(index)

    def setCurrentWidget(self, page):  # noqa: N802 - Qt API
        self.setCurrentIndex(self.indexOf(page))

    def tabText(self, index):  # noqa: N802 - Qt API
        return self._bar.tabText(index)

    def setTabText(self, index, text):  # noqa: N802 - Qt API
        self._bar.setTabText(index, text)

    def tabIcon(self, index):  # noqa: N802 - Qt API
        return self._bar.tabIcon(index)

    def setTabIcon(self, index, icon):  # noqa: N802 - Qt API
        self._bar.setTabIcon(index, icon)

    def tabToolTip(self, index):  # noqa: N802 - Qt API
        return self._bar.tabToolTip(index)

    def setTabToolTip(self, index, text):  # noqa: N802 - Qt API
        self._bar.setTabToolTip(index, text)

    def setTabsClosable(self, on):  # noqa: N802 - Qt API
        self._bar.setTabsClosable(on)

    def setMovable(self, on):  # noqa: N802 - Qt API
        self._bar.setMovable(on)

    def setElideMode(self, mode):  # noqa: N802 - Qt API
        self._bar.setElideMode(mode)

    def setUsesScrollButtons(self, on):  # noqa: N802 - Qt API
        self._bar.setUsesScrollButtons(on)

    # ---- a page shown inside another one (the Pinned tab) ----
    def send_to(self, page, holder):
        """*page* is shown by *holder*, another page of this row, which places
        it itself: the page keeps its place, its tab is hidden, and making it
        current brings *holder* to the front (``holder.bring_forward(page)``)."""
        index = self.indexOf(page)
        if index < 0 or page in self._away:
            return
        if self.currentWidget() is page:
            self.setCurrentWidget(holder)
        self._away[page] = holder
        self._stack.removeWidget(page)
        self._bar.setTabVisible(index, False)

    def bring_back(self, page):
        """*page* has its tab again, in its place, and is shown by it."""
        if self._away.pop(page, None) is None:
            return
        page.hide()                      # (the open page is the one that shows)
        self._stack.addWidget(page)
        self._bar.setTabVisible(self.indexOf(page), True)

    # ---- the stripe's colour ----
    def set_tone(self, page, tone):
        """The colour tone of *page*'s tab (its stripe while it is open)."""
        self._tones[page] = tone
        self._bar.update()

    def _tone_at(self, index):
        return self._tones.get(self.widget(index), "accent")

    # ---- keeping the pages in step with the bar ----
    def _on_bar_current(self, index):
        page = self.widget(index)
        holder = self._away.get(page)
        if holder is not None:           # a hidden tab: never in front itself
            self._bar.setCurrentIndex(self.indexOf(holder))
            return
        if page is not None and self._stack.currentWidget() is not page:
            self._stack.setCurrentWidget(page)
        if page is not None:
            self.currentChanged.emit(index)

    def _on_moved(self, source, target):
        self._pages.insert(target, self._pages.pop(source))


class TabRow(QWidget):
    """The row under the menu bar (see the module's notes). Its parts are
    attributes: ``bar``, ``new_button``, ``tools`` (the
    right-hand group: ``quick``, ``work_button``)."""

    def __init__(self, bar: QTabBar, parent=None):
        super().__init__(parent)
        self.setObjectName("tabRow")
        self._own_look = True
        self._named = None                   # what New session shows (see _fit_new)
        self.setAttribute(Qt.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 4, 0)
        row.setSpacing(2)
        # the place over the open session's strip: New session is always there, and the
        # tabs begin after it, where the session's page does
        self._compact = False
        self._inset = STRIP_WIDTH
        self.place = QWidget()
        self.place.setObjectName("newPlace")
        holder = QHBoxLayout(self.place)
        holder.setContentsMargins(_NEW_GAP, 0, _NEW_GAP, 0)
        self.new_button = QToolButton()
        self.new_button.setObjectName("newButton")       # (hosts find it by this name)
        self.new_button.setText(NEW_TEXT)
        self.new_button.setAccessibleName(NEW_TEXT)
        self.new_button.setIcon(glyphs.icon("plus", "on-danger"))
        self.new_button.setIconSize(QSize(13, 13))
        self.new_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.new_button.setPopupMode(QToolButton.InstantPopup)
        self.new_button.setToolTip("New session: SSH, serial, a shell of this PC, …")
        self.new_button.setFocusPolicy(Qt.TabFocus)
        self.new_button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        holder.addWidget(self.new_button, 1, Qt.AlignVCenter)
        row.addWidget(self.place)
        self.bar = bar
        row.addWidget(bar, 0, Qt.AlignBottom)
        row.addStretch(1)

        self.tools = QWidget()
        self.tools.setObjectName("tabRowTools")
        tools = QHBoxLayout(self.tools)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(4)
        self.quick = QLineEdit()
        self.quick.setObjectName("quickConnect")
        self.quick.setPlaceholderText("Device, user@host, COM5")
        self.quick.setAccessibleName("Quick connect")
        self.quick.setToolTip("Quick connect: user@host[:port], a saved session's name or a "
                              "COM port such as COM3 — Enter connects. Typing also filters "
                              "the Sessions panel.")
        self.quick.setClearButtonEnabled(True)
        self.quick.addAction(glyphs.icon("search", "dim"), QLineEdit.LeadingPosition)
        tools.addWidget(self.quick)
        self.work_button = self._icon_button("expand", "blue",
                                             "Work area (F11): only the tabs and the page")
        self.work_button.setObjectName("rowIcon")
        self.work_button.setCheckable(True)
        tools.addWidget(self.work_button)
        row.addWidget(self.tools, 0, Qt.AlignVCenter)
        self.set_compact(False)

    # Quick connect takes the room the tabs and buttons leave, up to QUICK_WIDTH; in
    # less than QUICK_LEAST there is no typing an address: it goes (New is there)
    QUICK_WIDTH, QUICK_LEAST = 250, 110

    def _needed(self) -> int:
        """The width the row cannot do without (Quick connect not counted)."""
        layout = self.layout()
        margins = layout.contentsMargins()
        parts = [self.bar.minimumSizeHint().width(), NEW_LEAST, self.work_button.width()]
        return sum(parts) + margins.right() + 3 * layout.spacing()

    def set_inset(self, width: int) -> None:
        """The room of New session, left of the first tab: the width of the open
        session's strip under it (0: no session is open; it stays as it was)."""
        width = width or self._inset
        if width != self._inset:
            self._inset = width
            self._fit_quick()

    def _fit_inset(self) -> int:
        """How much more than its least New session's place gets: as far as the tabs
        leave room (every tab shows, and Quick connect, before it has its name)."""
        full = (self._needed() - self.bar.minimumSizeHint().width()
                + self.bar.sizeHint().width() + self.QUICK_LEAST
                + self.tools.layout().spacing())
        more = max(0, min(self._inset - NEW_LEAST, self.width() - full))
        if self.place.width() != NEW_LEAST + more or self._named is None:
            self.place.setFixedWidth(NEW_LEAST + more)
        self._fit_new(NEW_LEAST + more - 2 * _NEW_GAP)
        return more

    def set_own_look(self, own: bool) -> None:
        """*own*: our stylesheet is on (the button is filled: a white "+"), else the
        host's look draws it."""
        self.new_button.setIcon(glyphs.icon("plus", "on-danger" if own else "accent"))
        self._own_look, self._named = own, None
        self._fit_quick()

    def _fit_new(self, width: int) -> None:
        """The button with its name, or the "+" alone where the name does not fit
        whole in *width*."""
        button = self.new_button
        button.ensurePolished()
        name = button.fontMetrics().horizontalAdvance(NEW_TEXT) + button.iconSize().width() + (14 if self._own_look else 22)
        named = "name" if width >= name else "plus"
        if named == self._named:
            return
        self._named = named
        button.setToolButtonStyle(Qt.ToolButtonIconOnly if named == "plus"
                                  else Qt.ToolButtonTextBesideIcon)
        button.setProperty("named", named)
        button.style().unpolish(button)
        button.style().polish(button)

    def changeEvent(self, event):  # noqa: N802 - Qt API
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.FontChange) and hasattr(self, "tools"):
            self._named = None               # (another font: measured again, once Qt is through with every widget: the button
            qtutil.single_shot(0, self, self._fit_quick)     # gets a style of its own there, which must not happen in between)

    def _fit_quick(self) -> None:
        room = self.width() - self._fit_inset() - self._needed() - self.tools.layout().spacing()
        # what the tabs need to show all of them comes first, down to the least width
        tabs = max(0, self.bar.sizeHint().width() - self.bar.minimumSizeHint().width())
        width = min(self.QUICK_WIDTH, room, max(self.QUICK_LEAST, room - tabs))
        self.quick.setVisible(width >= self.QUICK_LEAST)
        if width >= self.QUICK_LEAST:
            self.quick.setFixedWidth(width)

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        return QSize(self._needed(), self.minimumHeight())

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._fit_quick()

    def event(self, event):
        # a tab more or less, or another name on one, changes the room
        if event.type() == QEvent.LayoutRequest:
            self._fit_quick()
        return super().event(event)

    @staticmethod
    def _icon_button(glyph, tone, tip):
        button = QToolButton()
        button.setIcon(glyphs.icon(glyph, tone))
        button.setIconSize(QSize(16, 16))
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.TabFocus)
        button.setAutoRaise(True)
        return button

    def set_compact(self, compact: bool) -> None:
        height = COMPACT_ROW_HEIGHT if compact else ROW_HEIGHT
        if compact != self._compact:             # (an open session says its own)
            self._compact = compact
            self._inset = STRIP_COMPACT if compact else STRIP_WIDTH
        self.setFixedHeight(height)
        self._fit_quick()
        self.quick.setFixedHeight(22 if compact else 24)
        self.work_button.setFixedSize(24 if compact else 28, 22 if compact else 26)
        self.new_button.setFixedHeight(22 if compact else 26)
        for widget in (self, self.bar):
            widget.setProperty("compact", "true" if compact else "false")
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.bar.setFixedHeight(height - 3)

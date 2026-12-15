"""Split view: pages of different sessions side by side, in a tab of their own.

A *pane* is one page of an open session: an SSH session's Terminal, an SFTP
page or its Logs, a serial or local terminal's Terminal. The Split tab shows
any of them side by side, e.g. two hosts' terminals, or one host's Terminal
beside another host's SFTP. Each pane has one slim header: the session's icon,
``<name> · <page>``, the page's own buttons as icons (the row they sit in over
the page is hidden while the page is in the pane), More (Quick commands,
Reconnect, the session's tab) and ✕, which sends the page back to its tab.

A page lives in one place. While it is in the Split tab its session shows a
placeholder in its place, with a button to go there, and the session stays
what it was: listed, the current session while its pane has the keyboard,
closed by its own tab. Closing the Split tab gives every page back to its
session, in its place; closing a session takes its pages back and the split
rearranges (fewer than two panes left: the tab closes and the last page goes
home). A split moves the sessions' own widgets: it never opens a second shell
or connection.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QAbstractButton, QApplication, QBoxLayout, QComboBox, QFrame,
                               QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
                               QSizePolicy, QSplitter, QTabWidget, QToolButton, QVBoxLayout,
                               QWidget)

from . import glyphs
from .page_bar import page_name, page_look

TITLE = "Split"
# a page's own row of buttons, over it: hidden while the page is in a pane,
# its buttons are then in the pane's header
_ROW_NAMES = ("pageRow", "pageToolbar")
_NO_ARROW = "QToolButton::menu-indicator { image: none; width: 0px; }"
_DANGER = ("QToolButton {{ background: {0}; border: 1px solid {0}; border-radius: 6px;"
           " padding: 0; }} QToolButton:hover {{ border-color: #ffffff; }}")


# --------------------------------------------------------------------------- #
# a session's pages
# --------------------------------------------------------------------------- #
def _single_page(session):
    """The only page of a session without a list of pages (a serial or local
    terminal): its Terminal page (its row of buttons and the terminal)."""
    page = getattr(session, "term_page", None)
    return page if page is not None else getattr(session, "term", None)


def page_names(session) -> list:
    """The names of *session*'s pages, in their order ("Terminal", "File
    transfer", "Files 2", "Logs"; a serial or local terminal: "Terminal")."""
    inner = getattr(session, "inner", None)
    if isinstance(inner, QTabWidget):
        return [inner.tabText(i) for i in range(inner.count())]
    return ["Terminal"] if _single_page(session) is not None else []


def page_of(session, name):
    """*session*'s page called *name* (also while it is in a split), or None."""
    name = page_name(name)
    loan = _loans(session).get(name)
    if loan is not None:
        return loan.page
    inner = getattr(session, "inner", None)
    if isinstance(inner, QTabWidget):
        for index in range(inner.count()):
            if inner.tabText(index) == name:
                return inner.widget(index)
        return None
    return _single_page(session) if name == "Terminal" else None


def ready(session, name) -> bool:
    """Whether page *name* of *session* can go into a split now: it is there,
    the session is open, and the page is not waiting for the connection (an
    Files page says "Connecting…" until its session has connected)."""
    name = page_name(name)
    try:
        if getattr(session, "_closed", False):
            return False
        page = page_of(session, name)
    except RuntimeError:                 # (the session is gone)
        return False
    if page is None:
        return False
    return page_look(name)[0] != "folder" or hasattr(page, "close_browser")


def session_name(window, session) -> str:
    """The name a session goes by: its tab's title."""
    try:
        index = window.tabs.indexOf(session)
        if index >= 0 and window.tabs.tabText(index).strip():
            return window.tabs.tabText(index).strip()
        if getattr(session, "session_kind", None) == "local":
            return getattr(session, "shell_name", "") or "Terminal"
        return str((getattr(session, "session", None) or {}).get("name") or "session")
    except RuntimeError:
        return "session"


# --------------------------------------------------------------------------- #
# lending a page to a split (and taking it back)
# --------------------------------------------------------------------------- #
class _Loan:
    __slots__ = ("holder", "page", "placeholder")

    def __init__(self, holder, page, placeholder):
        self.holder, self.page, self.placeholder = holder, page, placeholder


def _loans(session) -> dict:
    """name -> _Loan: *session*'s pages that are in a split now."""
    loans = getattr(session, "_split_loans", None)
    if loans is None:
        loans = {}
        session._split_loans = loans
    return loans


def lent_to(session, name):
    """The Split tab showing *session*'s page *name*, or None."""
    loan = _loans(session).get(name)
    return loan.holder if loan is not None else None


def loan_of(session, widget):
    """``(name, split tab)`` when *widget* is one of *session*'s pages in a
    split, or the placeholder standing in for it; else None."""
    for name, loan in _loans(session).items():
        if widget is not None and (widget is loan.page or widget is loan.placeholder):
            return name, loan.holder
    return None


def real_page(session, widget):
    """*widget*, or the page it stands in for while that page is in a split."""
    for loan in _loans(session).values():
        if widget is loan.placeholder:
            return loan.page
    return widget


def where_shown(session):
    """``(split tab, name)`` when the page *session* shows now is in a split
    (its open page's placeholder is showing), else None."""
    inner = getattr(session, "inner", None)
    if isinstance(inner, QTabWidget):
        found = loan_of(session, inner.currentWidget())
        return (found[1], found[0]) if found is not None else None
    holder = lent_to(session, "Terminal")
    return (holder, "Terminal") if holder is not None else None


def _find(layout, widget):
    """``(layout, index)`` of *widget* in *layout* or a layout inside it."""
    if layout is None:
        return None
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.widget() is widget:
            return layout, index
        found = _find(item.layout(), widget)
        if found is not None:
            return found
    return None


def _swap(old, new):
    """*new* takes *old*'s place in its parent's layout."""
    parent = old.parentWidget()
    found = _find(parent.layout() if parent is not None else None, old)
    if found is not None and isinstance(found[0], QBoxLayout):
        layout, index = found
        layout.insertWidget(index, new, layout.stretch(index))
        layout.removeWidget(old)
    else:
        new.setParent(parent)
        new.setGeometry(old.geometry())
    old.hide()
    new.show()


def lend(session, name, holder):
    """Give *session*'s page *name* to *holder* (a Split tab): the page is
    returned for it to show, and a placeholder takes its place in the session
    until it comes back (:func:`take_back`). A page in another split leaves
    that one first. None when the page is not :func:`ready`."""
    if not ready(session, name):
        return None
    loans = _loans(session)
    loan = loans.get(name)
    if loan is not None:
        if loan.holder is holder:
            return loan.page
        loan.holder.release_page(session, name)
    page = page_of(session, name)
    placeholder = LentPage(name, lambda *_a, s=session, n=name: reveal(s, n))
    inner = getattr(session, "inner", None)
    if isinstance(inner, QTabWidget) and inner.indexOf(page) >= 0:
        # the placeholder goes in first and, for the open page, opens: the page
        # bar keeps its buttons, and no other page is shown on the way
        index = inner.indexOf(page)
        inner.insertTab(index, placeholder, inner.tabIcon(index), inner.tabText(index))
        if inner.currentIndex() == index + 1:
            inner.setCurrentIndex(index)
        inner.removeTab(index + 1)
    else:
        _swap(page, placeholder)
    loans[name] = _Loan(holder, page, placeholder)
    _tell_cell(session)
    return page


def _tell_cell(session):
    """A page went to a split or came back: the session's cell in the Pinned
    tab (pinned_grid.py), if it is there, shows what it shows now."""
    cell = getattr(session, "_pinned_cell", None)
    if cell is not None:
        cell.sync_pages()


def take_back(session, name):
    """*session*'s page *name* comes back from its split, to its place (open
    if its placeholder was). Returns the page, or None if it was not lent."""
    loan = _loans(session).pop(name, None)
    if loan is None:
        return None
    page, placeholder = loan.page, loan.placeholder
    inner = getattr(session, "inner", None)
    if isinstance(inner, QTabWidget):
        index = inner.indexOf(placeholder)
        if index >= 0:
            inner.insertTab(index, page, inner.tabIcon(index), inner.tabText(index))
            if inner.currentIndex() == index + 1:
                inner.setCurrentIndex(index)
            inner.removeTab(index + 1)
        else:
            inner.addTab(page, name)
    else:
        _swap(placeholder, page)
    placeholder.setParent(None)
    placeholder.deleteLater()
    _tell_cell(session)
    return page


def give_back(session, page):
    """*page* (one of *session*'s) leaves the split it is in, if it is in one:
    before its session closes or replaces it."""
    found = loan_of(session, page)
    if found is None:
        return
    name, holder = found
    try:
        holder.release_page(session, name)
    except RuntimeError:                 # (the Split tab is gone already)
        take_back(session, name)


def release_session(session):
    """*session* is closing: every split holding some of its pages lets go of
    them at once and rearranges (or closes); every page is home after."""
    holders = []
    for loan in list(_loans(session).values()):
        if loan.holder not in holders:
            holders.append(loan.holder)
    for holder in holders:
        try:
            holder.release_session(session)
        except RuntimeError:
            pass
    for name in list(_loans(session)):
        take_back(session, name)


def reveal(session, name):
    """Show the Split tab holding *session*'s page *name*, that pane focused."""
    holder = lent_to(session, name)
    if holder is not None:
        holder.reveal(session, name)


def _focus_widget():
    """The widget with the keyboard focus (a function of its own: tests set it)."""
    return QApplication.focusWidget()


def focus_terminal(session) -> None:
    """The keyboard to *session*'s terminal after something that happened by
    itself (it connected again, or gave up). Beside other sessions, in the Split
    or the Pinned tab, only when it is the one worked in: the user may be typing
    into the one next to it."""
    term = session.term
    holder = term.parentWidget()
    while holder is not None and not (getattr(holder, "is_split_tab", False)
                                      or getattr(holder, "is_pinned_tab", False)):
        holder = holder.parentWidget()
    if holder is None or holder.current_session() is session:
        term.setFocus()


def own_row(page):
    """The row of buttons over *page* (its first child named so), or None."""
    for child in page.children():
        if isinstance(child, QWidget) and child.objectName() in _ROW_NAMES:
            return child
    return None


# --------------------------------------------------------------------------- #
# what a session shows in the place of a lent page
# --------------------------------------------------------------------------- #
class LentPage(QWidget):
    """A page's stand-in among its session's pages while the page is in the
    Split tab: says so, with a button to go there."""

    def __init__(self, name: str, go, parent=None):
        super().__init__(parent)
        self.setObjectName("lentPage")
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 24, 24, 24)
        column.setSpacing(10)
        column.addStretch(1)
        art = QLabel()
        art.setPixmap(glyphs.icon("split", "blue").pixmap(40, 40))
        art.setAlignment(Qt.AlignCenter)
        column.addWidget(art)
        title = QLabel("Shown in the Split tab")
        title.setObjectName("tileTitle")
        title.setAlignment(Qt.AlignCenter)
        column.addWidget(title)
        hint = QLabel(f"{name} is in a pane of the Split tab. Closing that tab, or ✕ on "
                      "its pane, brings it back here.")
        hint.setObjectName("mutedHint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setWordWrap(True)
        column.addWidget(hint)
        self.button = QPushButton("Go to the Split tab")
        self.button.setProperty("role", "ok")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.clicked.connect(go)
        line = QHBoxLayout()
        line.addStretch(1)
        line.addWidget(self.button)
        line.addStretch(1)
        column.addLayout(line)
        column.addStretch(2)


# --------------------------------------------------------------------------- #
# a pane's header
# --------------------------------------------------------------------------- #
def _icon_button(glyph, tone, tip, parent=None) -> QToolButton:
    button = QToolButton(parent)
    button.setObjectName("rowIcon")
    button.setIcon(glyphs.icon(glyph, tone))
    button.setIconSize(QSize(16, 16))
    button.setFixedSize(24, 22)
    button.setToolButtonStyle(Qt.ToolButtonIconOnly)
    button.setAutoRaise(True)
    button.setFocusPolicy(Qt.NoFocus)
    button.setToolTip(tip)
    button.setAccessibleName(tip.split(":")[0])
    return button


def _menu_button(glyph, tone, tip, fill, parent=None) -> QToolButton:
    """An icon whose menu is filled by *fill(menu)* each time it opens."""
    button = _icon_button(glyph, tone, tip, parent)
    button.setStyleSheet(_NO_ARROW)
    menu = QMenu(button)

    def refill():
        menu.clear()
        for child in menu.children():    # the submenus of the last time
            if isinstance(child, QMenu):
                child.setParent(None)
                child.deleteLater()
        fill(menu)

    menu.aboutToShow.connect(refill)
    button.setMenu(menu)
    button.setPopupMode(QToolButton.InstantPopup)
    return button


def _divider() -> QFrame:
    line = QFrame()
    line.setObjectName("rowSep")
    line.setFixedSize(1, 14)
    return line


def _parts(layout):
    """The buttons, combo boxes, separators and labels of a row, in order."""
    if layout is None:
        return
    for index in range(layout.count()):
        item = layout.itemAt(index)
        widget = item.widget()
        if widget is None:
            yield from _parts(item.layout())
        elif isinstance(widget, (QAbstractButton, QComboBox, QLabel)) \
                or widget.objectName() == "rowSep":
            yield widget
        else:
            yield from _parts(widget.layout())


def _label(button) -> str:
    text = button.property("label") or button.text() or button.toolTip() or ""
    return str(text).replace(" ▾", "").strip()


class _Title(QLabel):
    """A pane's title, cut short with … when the header is narrow (a QLabel's
    whole text would set the pane's minimum width)."""

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        return QSize(16, super().minimumSizeHint().height())

    def sizeHint(self):  # noqa: N802 - Qt API
        return QSize(min(super().sizeHint().width(), 360), super().sizeHint().height())

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, rect.width())
        self.style().drawItemText(painter, rect, int(Qt.AlignLeft | Qt.AlignVCenter),
                                  self.palette(), self.isEnabled(), text,
                                  self.foregroundRole())
        painter.end()


class _PageActions(QWidget):
    """The page's own row of buttons as icons, for its pane's header. Each one
    stands in for the page's button: a click clicks it, and it shows, hides,
    enables and takes its tooltip with it. Buttons without an icon (Quick
    commands) and choices (a local terminal's shell) go in the pane's More."""

    _SYNC = (QEvent.ShowToParent, QEvent.HideToParent, QEvent.EnabledChange,
             QEvent.ToolTipChange)

    def __init__(self, row, parent=None):
        super().__init__(parent)
        self.setObjectName("paneActions")
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(1)
        self.pairs = []                  # (the page's button, its icon here)
        self.quick = []                  # buttons without an icon
        self.choices = []                # combo boxes
        gap = False
        for part in _parts(row.layout() if row is not None else None):
            if isinstance(part, QComboBox):
                self.choices.append(part)
                continue
            if not isinstance(part, QAbstractButton):
                gap = gap or bool(self.pairs)        # a separator, or a group's label
                continue
            if part.icon().isNull():
                self.quick.append(part)
                continue
            if gap:
                line.addWidget(_divider(), 0, Qt.AlignVCenter)
                gap = False
            button = _icon_button("more", "dim", _label(part), self)
            button.setIcon(part.icon())
            if part.property("role") == "danger":     # Ctrl-C: red, as in its row
                from . import theme
                button.setStyleSheet(_DANGER.format(
                    theme.THEMES[theme.current_name()]["danger"]))
            button.clicked.connect(lambda _=False, b=part: b.click())
            line.addWidget(button, 0, Qt.AlignVCenter)
            self.pairs.append((part, button))
            part.installEventFilter(self)
        self.sync()

    def sync(self) -> None:
        for original, button in self.pairs:
            try:
                button.setVisible(not original.isHidden())
                button.setEnabled(original.isEnabled())
                button.setToolTip(original.toolTip() or _label(original))
            except RuntimeError:         # the page's button is gone (closing)
                button.hide()

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if event.type() in self._SYNC:
            self.sync()
        return False

    def unhook(self) -> None:
        for original, _button in self.pairs:
            try:
                original.removeEventFilter(self)
            except RuntimeError:
                pass

    def fill_more(self, menu) -> None:
        """Quick commands and choices, at the top of the pane's More."""
        quick = [b for b in self.quick if not b.isHidden()]
        if quick:
            menu.addAction("Quick commands").setEnabled(False)
            for button in quick:
                menu.addAction(_label(button), button.click).setToolTip(button.toolTip())
            menu.addSeparator()
        for combo in self.choices:
            if combo.isHidden() or combo.count() < 2:
                continue
            title = combo.accessibleName() or combo.toolTip().split(":")[0] or "Choose"
            sub = menu.addMenu(title)
            for index in range(combo.count()):
                act = sub.addAction(combo.itemText(index))
                act.setCheckable(True)
                act.setChecked(index == combo.currentIndex())
                act.triggered.connect(lambda _=False, c=combo, i=index: (
                    c.setCurrentIndex(i), c.activated.emit(i)))
            menu.addSeparator()


class _Pane(QFrame):
    """One pane of the Split tab: a slim header over one session's page."""

    def __init__(self, split, session, name, page):
        super().__init__()
        self.setObjectName("tileCell")
        self.setAttribute(Qt.WA_StyledBackground, True)
        # a File browser has a large preferred size: the split must still start
        # even, and the user decides where the room goes
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.split, self.session, self.name, self.page = split, session, name, page
        column = QVBoxLayout(self)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        head = QWidget()
        head.setObjectName("tileHead")
        head.setAttribute(Qt.WA_StyledBackground, True)
        self.header = head
        line = QHBoxLayout(head)
        line.setContentsMargins(6, 1, 2, 1)
        line.setSpacing(2)
        self.header_row = line
        self.mark = QToolButton()
        self.mark.setObjectName("tileIcon")
        self.mark.setAutoRaise(True)
        self.mark.setFocusPolicy(Qt.NoFocus)
        self.mark.setIconSize(QSize(16, 16))
        self.title = _Title()
        self.title.setObjectName("tileTitle")
        self.title.installEventFilter(self)
        line.addWidget(self.mark)
        line.addWidget(self.title, 1)
        # the page's own row goes; its buttons are here instead
        self.row = own_row(page)
        self._row_hidden = self.row.isHidden() if self.row is not None else True
        if self.row is not None:
            self.row.hide()
        self.actions = _PageActions(self.row, head)
        line.addWidget(self.actions)
        # the page's buttons | the pane's own: Add a pane (in one header), More, ✕
        self.divider = _divider()
        line.addSpacing(3)
        line.addWidget(self.divider, 0, Qt.AlignVCenter)
        # (in the header by now: shown before, it was a window of its own)
        self.divider.setVisible(bool(self.actions.pairs))
        line.addSpacing(3)
        self.more = _menu_button("more", "dim", "More for this pane", self._fill_more, head)
        line.addWidget(self.more)
        self.close_button = QToolButton(head)
        self.close_button.setObjectName("innerTabClose")
        self.close_button.setIcon(glyphs.close_icon())
        self.close_button.setAutoRaise(True)
        self.close_button.setFixedSize(20, 20)
        self.close_button.setFocusPolicy(Qt.NoFocus)
        self.close_button.setToolTip("Back to its tab: this page leaves the split")
        self.close_button.setAccessibleName("Back to its tab")
        self.close_button.clicked.connect(lambda: split.release_page(session, name))
        line.addWidget(self.close_button)
        column.addWidget(head)
        column.addWidget(page, 1)
        page.show()                      # (a page out of its tab was hidden)
        self.refresh()

    def refresh(self) -> None:
        window = self.split.window_
        self.mark.setIcon(window._page_icon(self.session, ring="ribbon"))
        self.title.setText(f"{session_name(window, self.session)} · {self.name}")

    def _tip(self) -> str:
        status = getattr(self.session, "status", None)
        text = status.text() if isinstance(status, QLabel) else ""
        return "\n".join(x for x in (self.title.text(), text) if x)

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if watched is self.title and event.type() == QEvent.ToolTip:
            self.title.setToolTip(self._tip())       # the session's state, as it is now
        return super().eventFilter(watched, event)

    def _fill_more(self, menu) -> None:
        self.actions.fill_more(menu)
        session, name, split = self.session, self.name, self.split
        reconnect = getattr(session, "_manual_reconnect", None)
        if callable(reconnect):
            menu.addAction(glyphs.icon("refresh", "green"), "Reconnect", reconnect)
        menu.addAction(glyphs.icon("arrow-right", "blue"),
                       f"Show {session_name(split.window_, session)}'s tab",
                       lambda: split.show_session(session))
        menu.addSeparator()
        menu.addAction(glyphs.close_icon(), "Back to its tab",
                       lambda: split.release_page(session, name))

    def unhook(self) -> None:
        """Before the page goes home: its own row of buttons comes back."""
        self.actions.unhook()
        try:
            if self.row is not None and not self._row_hidden:
                self.row.show()
        except RuntimeError:
            pass


class _Chooser(QFrame):
    """Beside the only pane of a split being made: every page of the open
    sessions that can go beside it, one click each."""

    def __init__(self, split):
        super().__init__()
        self.split = split
        self.setObjectName("tileCell")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        column = QVBoxLayout(self)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        head = QWidget()
        head.setObjectName("tileHead")
        head.setAttribute(Qt.WA_StyledBackground, True)
        line = QHBoxLayout(head)
        line.setContentsMargins(6, 3, 2, 3)
        mark = QToolButton()
        mark.setObjectName("tileIcon")
        mark.setIcon(glyphs.icon("plus", "blue"))
        mark.setIconSize(QSize(16, 16))
        mark.setFocusPolicy(Qt.NoFocus)
        title = QLabel("Add a pane")
        title.setObjectName("tileTitle")
        line.addWidget(mark)
        line.addWidget(title, 1)
        column.addWidget(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        column.addWidget(self.scroll, 1)
        self.buttons = []
        self._shown = None
        self.refresh()

    def refresh(self) -> None:
        offer = self.split.available()
        key = [(id(s), n, ready(s, n), session_name(self.split.window_, s))
               for s, names in offer for n in names]
        if key == self._shown:
            return
        self._shown = key
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(6)
        hint = QLabel("Choose the page to show beside it: any open session's Terminal, "
                      "Files or Logs. (Right-click a session's tab › Add to split does "
                      "the same.)" if offer else
                      "Nothing else is open to put beside it. Open another session (New "
                      "or the Sessions panel): its pages show here.")
        hint.setObjectName("mutedHint")
        hint.setWordWrap(True)
        column.addWidget(hint)
        self.buttons = []
        for session, names in offer:
            label = QLabel(session_name(self.split.window_, session))
            label.setObjectName("rowLabel")
            column.addSpacing(4)
            column.addWidget(label)
            for name in names:
                glyph, tone = page_look(name)
                button = QPushButton(glyphs.icon(glyph, tone), name if ready(session, name)
                                     else f"{name} (connecting…)")
                button.setProperty("role", "ghost")
                button.setCursor(Qt.PointingHandCursor)
                button.setEnabled(ready(session, name))
                button.clicked.connect(lambda _=False, s=session, n=name: self.split.add(s, n))
                button.setMinimumWidth(260)
                column.addWidget(button, 0, Qt.AlignLeft)
                self.buttons.append(button)
        column.addStretch(1)
        self.scroll.setWidget(body)      # (the old list is deleted)


# --------------------------------------------------------------------------- #
# the Split tab
# --------------------------------------------------------------------------- #
def arrange(widgets) -> QSplitter:
    """The splitters for *widgets* in reading order, in rows of ⌈√n⌉ (2 side
    by side, 3 and 4 in two rows of two, 5 to 9 in rows of three), every pane
    and row the same size to start with."""
    count = len(widgets)
    columns = max(1, math.ceil(math.sqrt(count)))
    rows = []
    for start in range(0, count, columns):
        row = QSplitter(Qt.Horizontal)
        row.setObjectName("splitRow")
        row.setChildrenCollapsible(False)
        row.setHandleWidth(6)
        for widget in widgets[start:start + columns]:
            row.addWidget(widget)
        row.setSizes([1_000_000] * row.count())
        rows.append(row)
    if len(rows) == 1:
        root = rows[0]
    else:
        root = QSplitter(Qt.Vertical)
        root.setChildrenCollapsible(False)
        root.setHandleWidth(6)
        for row in rows:
            root.addWidget(row)
        root.setSizes([1_000_000] * root.count())
    root.setObjectName("splitPanes")
    return root


def discard(layout, old) -> None:
    """The arrangement *old* (see :func:`arrange`) is replaced: away from
    *layout*, and gone. It keeps its parent until then: Qt shows what a layout
    was given when the loop runs next, and one replaced before that, without a
    parent, came up as a window of its own and took the keyboard."""
    layout.removeWidget(old)
    old.hide()
    old.deleteLater()


class SplitTab(QWidget):
    """A tab of its own holding pages of open sessions side by side (see the
    module's notes). *window* is the MainWindow whose tabs it is among."""

    is_split_tab = True

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.setObjectName("splitTab")
        self.window_ = window
        self._entries = []               # (session, name) per pane, in reading order
        self._panes = {}                 # (session, name) -> _Pane
        self._root = None
        self._chooser = None
        self._complete = False           # it has had two panes
        self._closing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(0)
        self._layout = layout
        self.add_button = _menu_button("split", "blue", "Add a pane: a page of any open "
                                       "session", self._fill_add_menu, self)
        self.add_button.hide()

    # ---- what it holds ----
    def entries(self):
        return list(self._entries)

    def sessions(self):
        found = []
        for session, _name in self._entries:
            if session not in found:
                found.append(session)
        return found

    def pane(self, session, name):
        name = page_name(name)
        return self._panes.get((session, name))

    def holds(self, session, name) -> bool:
        name = page_name(name)
        return (session, name) in self._panes

    def available(self):
        """``[(session, [names])]``: the open sessions' pages not in this
        split, in the order of their tabs."""
        found = []
        for session in self.window_._all_sessions():
            names = [name for name in page_names(session) if not self.holds(session, name)]
            if names:
                found.append((session, names))
        return found

    def title(self) -> str:
        names = [session_name(self.window_, s) for s in self.sessions()]
        if not names:
            return TITLE
        more = f" +{len(names) - 3}" if len(names) > 3 else ""
        return f"{TITLE}: {', '.join(names[:3])}{more}"

    def tooltip(self) -> str:
        names = [session_name(self.window_, s) for s in self.sessions()]
        listed = (f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 1
                  else "".join(names))
        return (f"Split view of {listed}. Closing this tab gives every page back to its "
                "session's tab.")

    def current_session(self):
        """The session whose pane has the keyboard, else the first pane's."""
        focus = _focus_widget()
        while focus is not None:
            if isinstance(focus, _Pane) and focus.split is self:
                return focus.session
            focus = focus.parentWidget()
        return self._entries[0][0] if self._entries else None

    # ---- showing pages ----
    def add(self, session, name) -> bool:
        """Show *session*'s page *name* in a pane of its own (the last)."""
        name = page_name(name)
        if self._closing:
            return False
        if self.holds(session, name):
            return True
        if not self._take(session, name):
            return False
        self._rebuild()
        return True

    def set_entries(self, entries) -> bool:
        """Show the pages *entries* (``(session, name)``, reading order). False
        (and nothing held) when none could be shown."""
        for session, name in entries:
            if not self.holds(session, name):
                self._take(session, name)
        if not self._entries:
            return False
        self._rebuild()
        return True

    def _take(self, session, name) -> bool:
        page = lend(session, name, self)
        if page is None:
            return False
        self._panes[(session, name)] = _Pane(self, session, name, page)
        self._entries.append((session, name))
        return True

    def release_page(self, session, name) -> None:
        """*session*'s page *name* goes back to its tab (its pane's ✕, another
        split takes it, the page closes): the split rearranges, or closes."""
        name = page_name(name)
        if (session, name) in self._panes:
            self._drop((session, name))
            self._after_drop()

    def release_session(self, session) -> None:
        """*session* is closing: the panes of its pages go at once."""
        mine = [entry for entry in self._entries if entry[0] is session]
        if mine:
            for entry in mine:
                self._drop(entry)
            self._after_drop()

    def _drop(self, entry) -> None:
        session, name = entry
        self._park_add_button()
        pane = self._panes.pop(entry, None)
        if entry in self._entries:
            self._entries.remove(entry)
        if pane is not None:
            pane.unhook()
        try:
            take_back(session, name)     # the page leaves the pane for its session
        except RuntimeError:
            pass                         # (the session is gone already)
        if pane is not None:
            pane.setParent(None)
            pane.deleteLater()

    def _after_drop(self) -> None:
        if len(self._entries) >= 2 or (self._entries and not self._complete):
            self._rebuild()
        else:
            self.dissolve()

    def give_back_all(self) -> None:
        """Every page goes back to its session's tab (the tab is closing)."""
        self._closing = True
        for entry in list(self._entries) + list(self._panes):
            if entry in self._panes or entry in self._entries:
                self._drop(entry)
        self._set_root(None)
        self._chooser = None
        self.add_button.hide()

    def dissolve(self) -> None:
        """Back to tabs: every page goes home and this tab closes (showing the
        session of the page that went home last, if this tab was in front)."""
        if self._closing:
            return
        home = next((s for s, _n in reversed(self._entries)
                     if not getattr(s, "_closed", False)), None)
        self.give_back_all()
        self.window_._close_split_tab(self, home)

    # ---- the layout ----
    def _rebuild(self) -> None:
        self._park_add_button()
        panes = [self._panes[entry] for entry in self._entries]
        widgets = list(panes)
        if len(panes) < 2:
            if self._chooser is None:
                self._chooser = _Chooser(self)
            else:
                self._chooser.refresh()
            widgets.append(self._chooser)
        elif self._chooser is not None:
            chooser, self._chooser = self._chooser, None
            chooser.setParent(None)
            chooser.deleteLater()
        self._set_root(arrange(widgets))  # (moves the panes out of the old one)
        for widget in widgets:
            widget.show()
        if len(panes) >= 2:
            self._complete = True
            # Add a pane, at the end of the top right pane's header
            top_right = panes[min(len(panes), math.ceil(math.sqrt(len(panes)))) - 1]
            top_right.header_row.insertWidget(top_right.header_row.count() - 2,
                                              self.add_button)
            self.add_button.show()
        self.refresh()

    def _set_root(self, root) -> None:
        old, self._root = self._root, root
        if root is not None:
            self._layout.addWidget(root, 1)
        if old is not None:
            discard(self._layout, old)

    def _park_add_button(self) -> None:
        self.add_button.hide()
        self.add_button.setParent(self)

    def refresh(self) -> None:
        """The panes' icons (the sessions' state) and titles, the tab's title,
        and what the chooser offers."""
        for pane in self._panes.values():
            try:
                pane.refresh()
            except RuntimeError:
                pass
        if self._chooser is not None:
            self._chooser.refresh()
        tabs = self.window_.tabs
        index = tabs.indexOf(self)
        if index >= 0:
            tabs.setTabText(index, self.title())
            tabs.setTabToolTip(index, self.tooltip())

    def _fill_add_menu(self, menu) -> None:
        offer = self.available()
        if not offer:
            menu.addAction("Nothing else is open").setEnabled(False)
        for session, names in offer:
            menu.addAction(session_name(self.window_, session)).setEnabled(False)
            for name in names:
                glyph, tone = page_look(name)
                ok = ready(session, name)
                act = menu.addAction(glyphs.icon(glyph, tone),
                                     name if ok else f"{name} (connecting…)",
                                     lambda s=session, n=name: self.add(s, n))
                act.setEnabled(ok)

    # ---- on screen ----
    def reveal(self, session=None, name=None) -> None:
        """Bring this tab to the front, the pane of *session*'s *name* given
        the keyboard (its terminal, if it has one)."""
        name = page_name(name) if name else name
        tabs = self.window_.tabs
        if tabs.indexOf(self) >= 0:
            tabs.setCurrentWidget(self)
        pane = self._panes.get((session, name))
        if pane is None:
            return
        term = getattr(session, "term", None)
        if term is not None and (term is pane.page or pane.page.isAncestorOf(term)):
            term.setFocus()
        else:
            pane.page.setFocus()

    def show_session(self, session) -> None:
        """The session's own tab (with its other pages)."""
        tabs = self.window_.tabs
        if tabs.indexOf(session) >= 0:
            tabs.setCurrentWidget(session)

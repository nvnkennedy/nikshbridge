"""The Pinned tab: whole sessions side by side in a grid, up to four.

Two pinned sessions stand side by side, three and four in two rows (see
split_view.arrange, which lays both tabs out). A *cell* is one session: its
state dot, name and address over it, with Maximise (the cell fills the grid,
and back) and Unpin; then its pages as small icons, and on the right the open
page's own buttons as icons and More. The cell in use has a blue border.

How it differs from the Split tab (split_view.py): a split shows single *pages*
and lends them, a placeholder standing in for each; the grid shows whole
*sessions*. A session in the grid keeps its place among the window's tabs, its
tab hidden (SessionTabs.send_to / bring_back), so its title, its order and
every way to close it stay what they are. Its widget is moved, never made
again: no second shell or connection, no output lost. The two work together: a
page lives in one place, so a pinned session's page that is put in the Split
tab leaves its stand-in in the cell until it comes back.

Which sessions are pinned, and whether there is room for the grid, is the
window's business (MainWindow.toggle_pin, _sync_pins).
"""

from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QSizePolicy, QTabWidget,
                               QToolButton, QVBoxLayout, QWidget)

from . import glyphs, side_by_side, split_view, theme
from .page_bar import page_look

MOST = 4                                # sessions the grid holds
_EDGE = 2                               # the active cell's border, and every cell's margin
_STATES = {"ok": "connected", "busy": "connecting", "down": "not connected"}


def address(session) -> str:
    """Where *session* (a page widget) is: ``root@10.0.0.5`` (the port when it
    is not 22), ``COM5 · 115200``, ``ttyUSB0 · user@host``, ``this PC``."""
    if getattr(session, "session_kind", None) == "local":
        return "this PC"
    s = getattr(session, "session", None) or {}
    host, user, port = s.get("host") or "", s.get("user") or "", s.get("port") or 22
    where = f"{user}@{host}" if user else host
    if str(port) != "22" and host:
        where += f":{port}"
    if s.get("type") != "serial":
        return where
    device = s.get("device") or ""
    if s.get("via_ssh"):
        device = device[5:] if device.startswith("/dev/") else device
        return " · ".join(x for x in (device, where) if x)
    return " · ".join(x for x in (device, str(s.get("baud") or "")) if x)


class _Dot(QWidget):
    """A session's state as a coloured dot (in words: its tooltip)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(14, 14)
        self.state = None

    def set_state(self, state) -> None:
        self.state = state
        self.setAccessibleName(_STATES.get(state, "open"))
        self.update()

    def paintEvent(self, _event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(glyphs.STATE_COLORS.get(self.state)
                                or glyphs.STATE_COLORS["ok"]))
        painter.drawEllipse(QRectF(2, 2, 10, 10))
        painter.end()


class PinnedCell(QFrame):
    """One session of the grid (see the module's notes)."""

    def __init__(self, grid, session):
        super().__init__()
        self.setObjectName("tileCell")
        self.setAttribute(Qt.WA_StyledBackground, True)
        # a page with a large preferred size must not decide the grid's shares
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.grid, self.session = grid, session
        self.active = False
        self._page = None                # the page whose row of buttons is in the cell
        self._row = None                 # that row (hidden over the page meanwhile)
        self.actions = None
        self.page_buttons = []
        self._gone = False
        column = QVBoxLayout(self)
        column.setContentsMargins(_EDGE, _EDGE, _EDGE, _EDGE)
        column.setSpacing(0)

        head = self.header = QWidget()
        head.setObjectName("tileHead")
        head.setAttribute(Qt.WA_StyledBackground, True)
        line = QHBoxLayout(head)
        line.setContentsMargins(7, 2, 4, 2)
        line.setSpacing(6)
        self.dot = _Dot()
        self.name = split_view._Title()
        self.name.setObjectName("tileTitle")
        self.address = split_view._Title()
        self.address.setObjectName("cellAddress")
        self.max_button = split_view._icon_button("expand", "blue", "Maximise", head)
        self.max_button.clicked.connect(lambda: grid.toggle_maximised(session))
        self.pin_button = split_view._icon_button(
            "pin", "amber", "Unpin: back to a tab of its own", head)
        self.pin_button.clicked.connect(lambda: grid.window_.toggle_pin(session))
        line.addWidget(self.dot)
        line.addWidget(self.name)
        line.addWidget(self.address)
        line.addStretch(1)
        line.addWidget(self.max_button)
        line.addWidget(self.pin_button)
        column.addWidget(head)

        pages = self.pages = QWidget()
        pages.setObjectName("cellPages")
        pages.setAttribute(Qt.WA_StyledBackground, True)
        self._line = QHBoxLayout(pages)
        self._line.setContentsMargins(7, 3, 4, 3)
        self._line.setSpacing(3)
        self._line.addStretch(1)
        self.more = split_view._menu_button("more", "dim", "More for this session",
                                            self._fill_more, pages)
        self._line.addWidget(self.more)
        column.addWidget(pages)
        for button in (self.max_button, self.pin_button, self.more):
            button.setFocusPolicy(Qt.TabFocus)      # (a click leaves the terminal's keyboard)

        bar = getattr(session, "page_bar", None)
        if bar is not None:
            bar.hide()                   # its pages and More are in the cell
        column.addWidget(session, 1)
        session.show()
        inner = self._inner()
        if inner is not None:
            inner.currentChanged.connect(self.sync_pages)
            changed = getattr(inner, "pages_changed", None)
            if changed is not None:
                changed.connect(self.sync_pages)
        self.sync_pages()
        self.refresh()

    # ---- the session's pages ----
    def _inner(self):
        inner = getattr(self.session, "inner", None)
        return inner if isinstance(inner, QTabWidget) else None

    def shown_page(self):
        """The page the cell shows (its stand-in while it is in the Split tab)."""
        inner = self._inner()
        if inner is not None:
            return inner.currentWidget()
        loan = split_view._loans(self.session).get("Terminal")
        return loan.placeholder if loan is not None else split_view._single_page(self.session)

    def sync_pages(self, *_args) -> None:
        """The icons of the session's pages, and the open page's own buttons:
        after a page opened, came, went, or was put in (back from) a split."""
        if self._gone:
            return
        inner = self._inner()
        names = split_view.page_names(self.session)
        current = inner.currentIndex() if inner is not None else 0
        if [b.property("label") for b in self.page_buttons] != names:
            for button in self.page_buttons:
                self._line.removeWidget(button)
                button.hide()            # (gone now, deleted when the loop runs)
                button.deleteLater()
            self.page_buttons = []
            for index, name in enumerate(names):
                button = self._page_button(index, name)
                self._line.insertWidget(index, button)
                self.page_buttons.append(button)
            self.set_compact(self.grid.compact)
        for index, button in enumerate(self.page_buttons):
            button.setChecked(index == current)
        page = self.shown_page()
        if page is not self._page:
            self._drop_row()
            self._page = page
            self._row = split_view.own_row(page) if page is not None else None
            if self._row is not None:
                self._row.hide()
                self.actions = split_view._PageActions(self._row, self.pages)
                self._line.insertWidget(self._line.count() - 1, self.actions)

    def _page_button(self, index, name) -> QToolButton:
        glyph, tone = page_look(name)
        button = split_view._icon_button(glyph, tone, name, self.pages)
        button.setObjectName("cellPage")
        button.setProperty("label", name)
        button.setIconSize(QSize(18, 18))
        button.setCheckable(True)
        button.setFocusPolicy(Qt.TabFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _=False, i=index: self._open(i))
        menu = getattr(self.session, "_page_menu", None)
        if callable(menu):               # New file transfer page, Close this one
            button.setContextMenuPolicy(Qt.CustomContextMenu)
            button.customContextMenuRequested.connect(
                lambda pos, b=button, i=index: menu(i, b.mapToGlobal(pos)))
        return button

    def _open(self, index) -> None:
        inner = self._inner()
        if inner is not None:
            inner.setCurrentIndex(index)
        self.sync_pages()                # (a click on the open one keeps its mark)
        self.grid.use(self.session)

    def _drop_row(self) -> None:
        """The open page's own row of buttons is over the page again."""
        actions, self.actions = self.actions, None
        row, self._row = self._row, None
        if actions is not None:
            actions.unhook()
            self._line.removeWidget(actions)
            actions.hide()
            actions.deleteLater()
        if row is not None:
            try:
                row.show()
            except RuntimeError:         # (the page is gone: a reconnect's new one)
                pass

    # ---- what it says ----
    def refresh(self) -> None:
        window = self.grid.window_
        name = split_view.session_name(window, self.session)
        where = address(self.session)
        self.name.setText(name)
        self.setAccessibleName(name)     # (whose Maximise, Unpin and pages these are)
        self.address.setText("" if where == name else where)
        state = window._states.get(self.session, "ok")
        self.dot.set_state(state)
        tip = "\n".join(x for x in (name, self._status() or _STATES.get(state, "")) if x)
        for widget in (self.dot, self.name, self.address):
            widget.setToolTip(tip)

    def _status(self) -> str:
        status = getattr(self.session, "status", None)
        return status.text() if isinstance(status, QLabel) else ""

    def set_active(self, active) -> None:
        if active != self.active:
            self.active = active
            self.update()

    def set_maximised(self, on) -> None:
        self.max_button.setIcon(glyphs.icon("shrink" if on else "expand", "blue"))
        tip = "Back to the grid" if on else "Maximise: this session fills the grid"
        self.max_button.setToolTip(tip)
        self.max_button.setAccessibleName(tip.split(":")[0])

    def set_compact(self, compact) -> None:
        size = QSize(26, 22) if compact else QSize(31, 28)
        for button in self.page_buttons:
            button.setFixedSize(size)

    def _fill_more(self, menu) -> None:
        if self.actions is not None:
            self.actions.fill_more(menu)
        self.grid.window_.fill_page_menu(menu, self.session)

    def unhook(self) -> None:
        """Before the session goes back to its tab: it looks as it did there."""
        self._gone = True
        try:
            inner = self._inner()
            if inner is not None:
                inner.currentChanged.disconnect(self.sync_pages)
                changed = getattr(inner, "pages_changed", None)
                if changed is not None:
                    changed.disconnect(self.sync_pages)
        except (RuntimeError, TypeError):
            pass
        self._drop_row()
        bar = getattr(self.session, "page_bar", None)
        try:
            if bar is not None:
                bar.show()
        except RuntimeError:
            pass

    # ---- Qt ----
    def paintEvent(self, event):  # noqa: N802 - Qt API
        super().paintEvent(event)
        if not self.active:
            return
        # drawn here, not by the stylesheet: it shows in a host's own look too
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(theme.THEMES[theme.current_name()]["accent"]), _EDGE))
        painter.setBrush(Qt.NoBrush)
        half = _EDGE / 2.0
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half), 6, 6)
        painter.end()

    def mousePressEvent(self, event):  # noqa: N802 - Qt API
        super().mousePressEvent(event)
        self.grid.use(self.session)      # its header, or the room beside a button

    def mouseDoubleClickEvent(self, event):  # noqa: N802 - Qt API
        if self.header.geometry().contains(event.position().toPoint()):
            self.grid.toggle_maximised(self.session)
            return
        super().mouseDoubleClickEvent(event)


class PinnedGrid(QWidget):
    """The tab that holds the pinned sessions (see the module's notes).
    *window* is the MainWindow whose tabs it is among."""

    is_pinned_tab = True

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.setObjectName("pinnedTab")
        self.window_ = window
        self.compact = False
        self._cells = {}                 # session -> PinnedCell, in reading order
        self._active = None
        self._maximised = None
        self._root = None
        self._quiet = 1                  # > 0: focus changes are not the user's
        self._shown = False              # (as now: it does not show yet)
        self._moved = QTimer(self)       # a line was dragged: kept once it rests
        self._moved.setSingleShot(True)
        self._moved.setInterval(400)
        self._moved.timeout.connect(self._keep_sizes)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._layout.setSpacing(0)

    # ---- what it holds ----
    def sessions(self) -> list:
        return list(self._cells)

    def cell(self, session):
        return self._cells.get(session)

    def title(self) -> str:
        return f"Pinned ({len(self._cells)})"

    def tooltip(self) -> str:
        names = [split_view.session_name(self.window_, s) for s in self._cells]
        return (f"Pinned sessions, side by side: {', '.join(names)}. Closing this tab unpins "
                "them: each goes back to a tab of its own.")

    def current_session(self):
        """The session of the cell in use: the one with the keyboard, or that
        had it last."""
        self.follow_focus()
        return self._active

    def maximised(self):
        """The session that fills the grid, or None."""
        return self._maximised

    # ---- sessions coming and going ----
    def show_sessions(self, sessions) -> None:
        """Show exactly *sessions*, in this order: the others go back to their
        tabs, the ones not here yet come from theirs."""
        sessions = list(sessions)
        before = list(self._cells)
        if sessions == before:
            return
        with self._busy():
            added = [s for s in sessions if s not in self._cells]
            for session in before:
                if session not in sessions:
                    self._send_home(session)
            for session in added:
                self._take(session)
            self._cells = {s: self._cells[s] for s in sessions}
            if self._active not in self._cells:
                # the cell after the one that went, else the last one
                at = before.index(self._active) if self._active in before else 0
                self._active = next((s for s in before[at:] + before[::-1] + sessions
                                     if s in self._cells), None)
            if self._maximised not in self._cells or added:
                self._maximised = None   # (a session just pinned is to be seen)
            self._rebuild()

    def _take(self, session) -> None:
        self.window_.tabs.send_to(session, self)
        cell = self._cells[session] = PinnedCell(self, session)
        session._pinned_cell = cell      # (split_view tells it when a page goes or comes)

    def _send_home(self, session) -> None:
        cell = self._cells.pop(session)
        cell.unhook()
        try:
            session._pinned_cell = None
            self.window_.tabs.bring_back(session)
        except RuntimeError:             # (the session is gone already)
            pass
        cell.hide()                      # (gone now, deleted when the loop runs)
        cell.deleteLater()

    def _rebuild(self) -> None:
        cells = list(self._cells.values())
        old, self._root = self._root, None
        if cells:
            self._root = split_view.arrange(cells)      # (moves them out of the old one)
            self._divide(side_by_side.sizes(len(cells)) if self.window_._remembers_pins else [])
            for line in self._lines():
                line.splitterMoved.connect(lambda *_: self._moved.start())
            self._layout.addWidget(self._root, 1)
            self._root.show()            # (now: Qt would do it later, and the terminals
            #                              take the keyboard as they show)
        if old is not None:
            split_view.discard(self._layout, old)
        self._place()
        self.refresh()

    # ---- the lines between them ----
    def _lines(self) -> list:
        """The splitters: the outer one, then each row of it."""
        root = self._root
        if root is None:
            return []
        return [root] if root.orientation() == Qt.Horizontal else [root, *(root.widget(i) for i in range(root.count()))]

    def _divide(self, sizes) -> None:
        for line, shares in zip(self._lines(), sizes):
            if len(shares) == line.count():
                line.setSizes([share * 1000 for share in shares])      # (they count as shares: far more than there is room for)

    def _keep_sizes(self) -> None:
        lines = [line.sizes() for line in self._lines()]
        if self.window_._remembers_pins and self._maximised is None and lines and all(size > 0 for line in lines for size in line):
            side_by_side.keep_sizes(len(self._cells), lines)

    def even_out(self) -> None:
        """Every session the same size."""
        for line in self._lines():
            line.setSizes([1_000_000] * line.count())
        self._keep_sizes()

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        # (only where nothing in the cell wanted it: a terminal and a device's screen keep their Esc)
        if event.key() == Qt.Key_Escape and self._maximised is not None:
            self.toggle_maximised(self._maximised)
            event.accept()
            return
        super().keyPressEvent(event)

    def _place(self) -> None:
        """Which cells show (all, or the maximised one), and which is in use."""
        root, full = self._root, self._maximised
        if root is None:
            return
        for session, cell in self._cells.items():
            cell.setVisible(full is None or session is full)
            cell.set_maximised(session is full)
            cell.set_active(session is self._active)
        if root.orientation() == Qt.Vertical:
            for index in range(root.count()):
                row = root.widget(index)
                row.setVisible(any(not row.widget(i).isHidden() for i in range(row.count())))

    # ---- the cell in use ----
    @contextmanager
    def _busy(self):
        """While cells move or show, the focus they grab is not the user's."""
        self._quiet += 1
        try:
            yield
        finally:
            self._quiet -= 1

    def follow_focus(self) -> None:
        """The cell with the keyboard is the one in use."""
        if self._quiet:
            return
        widget = split_view._focus_widget()
        while widget is not None and widget is not self:
            if isinstance(widget, PinnedCell) and widget.grid is self:
                self._set_active(widget.session)
                return
            widget = widget.parentWidget()

    def _set_active(self, session) -> None:
        if session is self._active or session not in self._cells:
            return
        self._active = session
        for other, cell in self._cells.items():
            cell.set_active(other is session)

    def bring_forward(self, session) -> None:
        """*session*'s cell is the one in use; while another fills the grid,
        this one does instead."""
        if session not in self._cells:
            return
        self._set_active(session)
        if self._maximised is not None and self._maximised is not session:
            self._maximised = session
            with self._busy():
                self._place()
        self.window_._announce_if_changed()

    def use(self, session) -> None:
        """The user chose *session*'s cell: in use, with the keyboard."""
        self.bring_forward(session)
        self.focus_session(session)

    def focus_session(self, session) -> None:
        """The keyboard to the page *session* shows (its terminal, on that one)."""
        cell = self._cells.get(session)
        page = cell.shown_page() if cell is not None else None
        if page is None:
            return
        term = getattr(session, "term", None)
        if term is not None and (term is page or page.isAncestorOf(term)):
            term.setFocus()
        else:
            page.setFocus()

    def reveal(self, session) -> None:
        """This tab in front, *session*'s cell in use with the keyboard."""
        self.window_.tabs.setCurrentWidget(session)      # (hidden there: this tab)
        self.use(session)

    def toggle_maximised(self, session) -> None:
        """*session*'s cell fills the grid, or every cell is back."""
        if session not in self._cells:
            return
        self._maximised = None if self._maximised is session else session
        with self._busy():
            self._set_active(session)
            self._place()
            self.focus_session(session)
        self.window_._announce_if_changed()

    # ---- look ----
    def refresh(self) -> None:
        """Names, addresses and state dots, and the tab's title."""
        for cell in self._cells.values():
            try:
                cell.refresh()
            except RuntimeError:
                pass
        tabs = self.window_.tabs
        index = tabs.indexOf(self)
        if index >= 0:
            tabs.setTabText(index, self.title())
            tabs.setTabToolTip(index, self.tooltip())

    def set_compact(self, compact: bool) -> None:
        """View › Layout: the pages' icons in the cells, smaller in Compact."""
        self.compact = bool(compact)
        for cell in self._cells.values():
            cell.set_compact(self.compact)

    # ---- Qt ----
    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._shown:
            return
        # Qt shows the cells first, and a serial or local terminal takes the
        # keyboard as it shows: it goes to the cell in use
        focus = self.window().focusWidget()
        cell = self._cells.get(self._active)
        if focus is not None and cell is not None and self.isAncestorOf(focus) \
                and not cell.isAncestorOf(focus):
            self.focus_session(self._active)
        self._shown = True
        self._quiet -= 1

    def hideEvent(self, event):  # noqa: N802 - Qt API
        if self._shown:
            self._shown = False
            self._quiet += 1
        super().hideEvent(event)

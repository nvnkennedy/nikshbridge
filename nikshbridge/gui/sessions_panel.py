"""The Sessions panel: the sessions that are open now and the saved ones.

A session is its kind's icon, its name and, in grey below it, its host or port
(in the Compact layout on the right, in one line). Three groups, each with a header that folds it: *Open now* (a click
brings that tab to the front), *Pinned* and *Saved* (a double-click or Enter
connects; the pin at a row's right moves it up or back). While nothing is saved, a
dashed card under the list saves the first one.

The panel is beside the page, with the SessionsHandle between the two: a slim
button as tall as the page that hides and shows it (see
MainWindow.toggle_sidebar). The list is a QListWidget, ``session_list``: a saved session's row holds its name under
Qt.UserRole, as the old sessions list's rows did.
"""

from __future__ import annotations

import sys
import time

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QSizePolicy,
                               QStyle, QStyledItemDelegate, QToolButton, QVBoxLayout,
                               QWidget)

from . import glyphs, qtutil, shapes, theme

ROLE_KIND = Qt.UserRole + 1     # "group", "open" or "saved"
ROLE_PAGE = Qt.UserRole + 2     # an open row's page widget
ROLE_HOST = Qt.UserRole + 3     # the grey text on the right
ROLE_GROUP = Qt.UserRole + 4    # a row's group ("open" / "saved"); a header's own
ROLE_COUNT = Qt.UserRole + 5    # a header's count
ROLE_PINNED = Qt.UserRole + 6   # a saved session's pin
ROLE_SHELL = Qt.UserRole + 7    # a shell's row: its label (localshell.available_shells)
ROLE_ADMIN = Qt.UserRole + 8    # ... and whether it also opens as administrator
ROLE_FOLDER = Qt.UserRole + 9   # a saved session's folder, and a folder row's own name (M2)
FOLDER_INDENT = 14              # a session in a folder sits this much to the right

STANDARD_WIDTH = 210
COMPACT_WIDTH = 190
HANDLE_WIDTH = 22


class _SessionList(QListWidget):
    """The list of the Sessions panel. Its drags (a saved session onto a folder, M2) are its own: an event filter on its viewport,
    kept by the panel, was called by a viewport whose panel was half gone (a window deleted in a later test: a crash, 19.12.)."""

    def __init__(self, panel):
        super().__init__()
        self._panel = panel

    def dragEnterEvent(self, event):  # noqa: N802 - Qt API
        if not self._panel._drag_event(event):
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):  # noqa: N802 - Qt API
        if not self._panel._drag_event(event):
            super().dragMoveEvent(event)

    def dragLeaveEvent(self, event):  # noqa: N802 - Qt API
        self._panel._drag_event(event)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):  # noqa: N802 - Qt API
        if not self._panel._drag_event(event):
            super().dropEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        # (a Mac's item views do not open a row on Return or Enter - there Return edits: GitHub's Mac, 19.12., Enter on a row opened
        #  nothing; do as Qt does elsewhere: the row is activated and the key goes on to the parent)
        if sys.platform == "darwin" and event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentIndex().isValid() \
                and self.state() != QAbstractItemView.EditingState:
            self.activated.emit(self.currentIndex())
            event.ignore()
            return
        super().keyPressEvent(event)


class _RowDelegate(QStyledItemDelegate):
    """Paints the rows: group headers, and a session as icon, name and (in
    grey, below or on the right) its host or port."""

    def __init__(self, panel):
        super().__init__(panel)
        self._panel = panel

    def sizeHint(self, option, index):  # noqa: N802 - Qt API
        if self._panel.compact:
            return QSize(option.rect.width(), 22)
        line = self._panel.session_list.fontMetrics().lineSpacing()
        two = index.data(ROLE_KIND) not in ("group", "folder") and bool(index.data(ROLE_HOST))
        return QSize(option.rect.width(), max(24, line + 8) if not two else 2 * line + 7)

    def paint(self, painter, option, index):
        palette = theme.THEMES.get(theme.current_name(), theme.THEMES["dark"])
        rect = option.rect
        kind = index.data(ROLE_KIND)
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        if kind == "group":
            folded = bool(index.data(Qt.CheckStateRole) == Qt.Unchecked)
            icon = glyphs.icon("chevron-right" if folded else "chevron-down", "dim")
            icon.paint(painter, QRect(rect.left() + 6, rect.top() + (rect.height() - 11) // 2,
                                      11, 11))
            font = QFont(option.font)
            font.setBold(True)
            font.setPointSizeF(max(6.0, option.font.pointSizeF() - 0.6))
            painter.setFont(font)
            painter.setPen(QColor(palette["dim"]))
            text_rect = rect.adjusted(22, 0, -8, 0)
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, index.data(Qt.DisplayRole))
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignRight,
                             str(index.data(ROLE_COUNT) or ""))
            painter.restore()
            return
        if kind == "folder":
            folded = bool(index.data(Qt.CheckStateRole) == Qt.Unchecked)
            if option.state & QStyle.State_MouseOver:
                painter.fillRect(rect, QColor(palette["panel"]))
            if index.data(ROLE_FOLDER) == self._panel.drop_folder:              # (a session dragged over it)
                painter.fillRect(rect, QColor(palette["mark"]))
            left = rect.left() + 6 + FOLDER_INDENT
            glyphs.icon("chevron-right" if folded else "chevron-down", "dim").paint(
                painter, QRect(left - FOLDER_INDENT // 2 - 2, rect.top() + (rect.height() - 11) // 2, 11, 11))
            glyphs.icon("folder", "amber").paint(painter, QRect(left + 10, rect.top() + (rect.height() - 15) // 2, 15, 15))
            painter.setFont(option.font)
            painter.setPen(QColor(palette["text"]))
            text_rect = rect.adjusted(left - rect.left() + 32, 0, -8, 0)
            count = str(index.data(ROLE_COUNT) or "")
            room = text_rect.width() - option.fontMetrics.horizontalAdvance(count) - 8
            painter.drawText(QRect(text_rect.left(), rect.top(), max(10, room), rect.height()), Qt.AlignVCenter | Qt.AlignLeft,
                             option.fontMetrics.elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideRight, max(10, room)))
            painter.setPen(QColor(palette["dim"]))
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignRight, count)
            painter.restore()
            return
        if index.data(ROLE_FOLDER) and kind == "saved":
            rect = rect.adjusted(FOLDER_INDENT, 0, 0, 0)
        selected = bool(option.state & QStyle.State_Selected)
        if kind == "open" and self._panel._front is not None:
            selected = index.data(ROLE_PAGE) is self._panel._front
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected or hovered:
            painter.fillRect(rect, QColor(palette["mark"] if selected else palette["panel"]))
        if selected:
            painter.fillRect(QRect(rect.left(), rect.top(), 3, rect.height()),
                             QColor(theme.accent_text(theme.current_name())))
        icon = index.data(Qt.DecorationRole)
        if icon is not None:
            icon.paint(painter, QRect(rect.left() + 16, rect.top() + (rect.height() - 15) // 2,
                                      15, 15), Qt.AlignCenter, QIcon.Selected if selected else QIcon.Normal)
        left = rect.left() + 38
        host = index.data(ROLE_HOST) or ""
        metrics = option.fontMetrics
        small = QFont(option.font)
        small.setPointSizeF(max(6.0, option.font.pointSizeF() - 0.6))
        from PySide6.QtGui import QFontMetrics
        small_metrics = QFontMetrics(small)
        text = index.data(Qt.DisplayRole) or ""
        room = rect.right() - 8 - left
        if kind == "saved":
            pinned = bool(index.data(ROLE_PINNED))
            spot = self.pin_rect(rect)
            over = hovered and self._panel.pin_hovered(spot)
            if pinned or hovered:            # (it can also be set from the row's menu)
                painter.setOpacity(1.0 if pinned or over else 0.6)
                glyphs.icon("pin", "blue" if pinned or over else "dim").paint(painter, spot)
                painter.setOpacity(1.0)
            room = spot.left() - 6 - left
        if kind == "shell" and index.data(ROLE_ADMIN):
            spot = self.pin_rect(rect)
            over = hovered and self._panel.pin_hovered(spot)
            glyphs.icon("shield", "amber" if over else "blue").paint(painter, spot.adjusted(-2, -2, 2, 2))
            room = spot.left() - 8 - left
        if host and not self._panel.compact:
            half = rect.height() // 2
            painter.setPen(QPen(QColor(palette["text"])))
            painter.setFont(option.font)
            painter.drawText(QRect(left, rect.top() + 2, room, half - 1),
                             Qt.AlignVCenter | Qt.AlignLeft,
                             metrics.elidedText(text, Qt.ElideRight, room))
            painter.setFont(small)
            painter.setPen(QColor(palette["dim"]))
            painter.drawText(QRect(left, rect.top() + half, room, half - 2),
                             Qt.AlignVCenter | Qt.AlignLeft,
                             small_metrics.elidedText(host, Qt.ElideMiddle, room))
            painter.restore()
            return
        # the name first: the host gets what is left (at least a little)
        host_width = 0
        if host:
            host_width = min(small_metrics.horizontalAdvance(host),
                             max(36, room - metrics.horizontalAdvance(text) - 8))
        name_room = room - (host_width + 8 if host else 0)
        name = metrics.elidedText(text, Qt.ElideRight, max(10, name_room))
        painter.setPen(QPen(QColor(palette["text"])))
        painter.setFont(option.font)
        painter.drawText(QRect(left, rect.top(), max(10, name_room), rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, name)
        if host:
            painter.setFont(small)
            painter.setPen(QColor(palette["dim"]))
            host = small_metrics.elidedText(host, Qt.ElideLeft, host_width)
            painter.drawText(QRect(rect.right() - 8 - host_width, rect.top(), host_width,
                                   rect.height()), Qt.AlignVCenter | Qt.AlignRight, host)
        painter.restore()

    def pin_rect(self, rect) -> QRect:
        """Where a saved session's pin is in its row *rect*."""
        return QRect(rect.right() - 8 - 14, rect.top() + (rect.height() - 14) // 2, 14, 14)

    def editorEvent(self, event, model, option, index):  # noqa: N802 - Qt API
        """A click on the pin pins or unpins and opens nothing."""
        self._panel.on_pin = False
        if (index.data(ROLE_KIND) == "saved"
                and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
                                     QEvent.MouseButtonDblClick)
                and event.button() == Qt.LeftButton
                and self.pin_rect(option.rect).adjusted(-5, -8, 8, 8).contains(
                    event.position().toPoint())):
            self._panel.on_pin = True            # (the list says "clicked" for it as well, right after)
            if event.type() == QEvent.MouseButtonRelease:
                self._panel.pin_clicked.emit(index.data(Qt.UserRole), not index.data(ROLE_PINNED))
            return True
        if (index.data(ROLE_KIND) == "shell" and event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton):
            admin = bool(index.data(ROLE_ADMIN)) and self.pin_rect(option.rect).adjusted(-7, -8, 8, 8).contains(event.position().toPoint())
            self._panel.shell_asked(index.data(ROLE_SHELL), admin)
            return True
        return super().editorEvent(event, model, option, index)


class EmptyCard(QFrame):
    """The dashed card while nothing is saved, with the button that changes it."""

    save_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("sessionsEmpty")
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 12, 10, 12)
        column.setSpacing(4)
        mark = QLabel()
        mark.setObjectName("sessionsEmptyIcon")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedHeight(22)
        self._mark = mark
        column.addWidget(mark)
        self.title = QLabel("No sessions yet")
        self.title.setObjectName("sessionsEmptyTitle")
        font = self.title.font()
        font.setBold(True)                   # (a host's own look; else the stylesheet's)
        self.title.setFont(font)
        self.text = QLabel("Save a host or a COM port once, then open it here with a double-click.")
        self.text.setObjectName("sessionsEmptyText")
        for label in (self.title, self.text):
            label.setAlignment(Qt.AlignHCenter)
            label.setWordWrap(True)
            column.addWidget(label)
        column.addSpacing(6)
        self.button = QPushButton("Save your first session")
        self.button.setProperty("role", "ok")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setToolTip("Name it and save it; nothing connects yet")
        self.button.clicked.connect(self.save_clicked)
        column.addWidget(self.button)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        c = shapes.colors(self)
        painter = QPainter(self)
        shapes.box(painter, self.rect(), c["sel"], c["accent_text"], radius=10, width=2,
                   dashed=True)
        at = self._mark.geometry()
        glyphs.icon("plus", "accent").paint(
            painter, QRect(at.center().x() - 10, at.center().y() - 10, 21, 21))
        painter.end()


class SessionsHandle(QToolButton):
    """The slim button beside the Sessions panel, as tall as the page: a click
    anywhere on it hides or shows the panel and leaves the keyboard where it is;
    Tab reaches it too."""

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionsHandle")
        self._key = key
        self.setFixedWidth(HANDLE_WIDTH)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.setIconSize(QSize(20, 20))
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.set_open(True)

    def set_open(self, shown: bool) -> None:
        self.setIcon(glyphs.icon("chevron-left" if shown else "chevron-right", "text"))
        words = "Hide sessions" if shown else "Show sessions"
        self.setAccessibleName(words)
        self.setToolTip(f"{words} ({self._key})")


class SessionsPanel(QFrame):
    """See the module's notes. Signals: ``open_page(page)`` (an open session's
    row was clicked), ``pin_clicked(name, pinned)``, ``save_first`` (the dashed
    card's button), ``escape``."""

    open_page = Signal(object)
    open_found = Signal(str, object)         # "device" or "recent", and what its row stands for
    pin_clicked = Signal(str, bool)
    folder_toggled = Signal(str, bool)       # a folder and whether it is closed now (M2)
    moved_to_folder = Signal(list, str)      # saved sessions dragged onto a folder ("" = No folder)
    drop_folder = None                       # the folder a dragged session is over
    open_shell = Signal(str, bool)       # a shell of this PC: its label, as administrator
    save_first = Signal()
    escape = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionsPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.compact = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        self.head = QWidget()
        self.head.setObjectName("sessionsHead")
        self.head.setAttribute(Qt.WA_StyledBackground, True)
        head = QHBoxLayout(self.head)
        head.setContentsMargins(6, 0, 4, 0)
        head.setSpacing(4)
        mark = QToolButton()
        mark.setObjectName("sessionsMark")
        mark.setIcon(glyphs.icon("bookmark", "blue"))
        mark.setIconSize(QSize(15, 15))
        mark.setAutoRaise(True)
        mark.setFocusPolicy(Qt.NoFocus)
        title = QLabel("Sessions")
        title.setObjectName("sessionsTitle")
        head.addWidget(mark)
        head.addWidget(title)
        head.addStretch(1)
        column.addWidget(self.head)

        self.session_list = _SessionList(self)
        self.session_list.setObjectName("sessionTree")
        self.session_list.setItemDelegate(_RowDelegate(self))
        self.session_list.setMouseTracking(True)
        self.session_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.session_list.itemClicked.connect(self._on_clicked)
        # (M2) a saved session can be dragged onto a folder; the list itself never moves a row (see _SessionList)
        self.session_list.setDragEnabled(True)
        self.session_list.viewport().setAcceptDrops(True)
        self.session_list.setDropIndicatorShown(False)
        column.addWidget(self.session_list, 1)
        self.empty = EmptyCard()
        self.empty.save_clicked.connect(self.save_first)
        self._below = QWidget()              # (the card's room in the panel)
        self._below.setObjectName("sessionsBelow")
        room = QVBoxLayout(self._below)
        room.setContentsMargins(9, 10, 9, 10)
        room.addWidget(self.empty)
        column.addWidget(self._below)
        self._rest = column.count()
        column.addStretch(0)
        self._column = column
        self._groups = {}
        self.set_compact(False)

    # ---- the rows ----
    def fill(self, open_rows, saved_rows, keep=None, nothing_saved=None, devices=(), recent=(), folders_folded=()):
        """Rebuild the list. *open_rows*: [(page, name, icon, host)]; *saved_rows*:
        [(name, icon, host, pinned[, folder])], without those that are open; *folders_folded*: the folders that are closed. *keep*: the saved session to
        select again. *nothing_saved*: show the card that says how to save one. *devices* (connected, with no session open) and
        *recent*: [(what it stands for, name, icon, host, tooltip)], each opened by one click."""
        folded = {key: item.data(Qt.CheckStateRole) == Qt.Unchecked
                  for key, item in self._groups.items()}
        lst = self.session_list
        lst.clear()
        self._groups = {}
        if self.shells:
            self._add_group("shells", "This PC", "", folded.get("shells", False))
            for label, admin in self.shells:
                item = QListWidgetItem(glyphs.icon("terminal", "blue"), label)
                item.setData(ROLE_KIND, "shell")
                item.setData(ROLE_GROUP, "shells")
                item.setData(ROLE_SHELL, label)
                item.setData(ROLE_ADMIN, admin and self.shell_enabled(label, True))
                if not self.shell_enabled(label, False):
                    item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip(f"Click: {label} in a tab" + (
                    ". The shield: as administrator, in a window of its own" if admin else ""))
                lst.addItem(item)
        if open_rows:
            self._add_group("open", "Open now", len(open_rows), folded.get("open", False))
            for page, name, icon, host in open_rows:
                item = QListWidgetItem(icon, name)
                item.setData(ROLE_KIND, "open")
                item.setData(ROLE_GROUP, "open")
                item.setData(ROLE_PAGE, page)
                item.setData(ROLE_HOST, host)
                item.setToolTip(f"{name} — open now: click to bring its tab to the front")
                lst.addItem(item)
        self._add_found("device", "Connected", devices, folded)
        pinned = [row for row in saved_rows if row[3]]
        others = [row for row in saved_rows if not row[3]]
        for key, text, rows in (("pinned", "Pinned", pinned),
                                ("saved", "Other saved" if pinned else "Saved", others)):
            if rows:
                self._add_group(key, text, len(rows), folded.get(key, False))
                if key == "pinned":
                    self._add_saved(key, rows, keep)
                    continue
                # (M2) the folders first, each with its sessions, then the sessions in no folder
                def folder_of(row):
                    return (row[4] if len(row) > 4 else "") or ""
                for name in sorted({folder_of(r) for r in rows} - {""}, key=str.casefold):
                    inside = [r for r in rows if folder_of(r) == name]
                    self._add_folder(name, len(inside), name in set(folders_folded))
                    self._add_saved(key, inside, keep, folder=name)
                self._add_saved(key, [r for r in rows if not folder_of(r)], keep)
        self._add_found("recent", "Recent", recent, folded)
        for i in range(lst.count()):                 # (only a saved session can be dragged: onto a folder)
            item = lst.item(i)
            if item.data(ROLE_KIND) != "saved":
                item.setFlags(item.flags() & ~Qt.ItemIsDragEnabled)
        self._below.setVisible(not saved_rows if nothing_saved is None else nothing_saved)
        any_row = bool(self.shells or open_rows or saved_rows or devices or recent)
        lst.setVisible(any_row)
        self._column.setStretch(self._rest, 0 if any_row else 1)
        self.apply_filter(self._filter)

    def _add_found(self, key, text, rows, folded):
        if rows:
            self._add_group(key, text, len(rows), folded.get(key, False))
        for what, name, icon, host, tip in rows:
            item = QListWidgetItem(icon, name)
            item.setData(ROLE_KIND, key)
            item.setData(ROLE_GROUP, key)
            item.setData(ROLE_PAGE, what)
            item.setData(ROLE_HOST, host)
            item.setToolTip(tip)
            self.session_list.addItem(item)

    shells = ()                          # [(label, opens as administrator too)]
    _shell_last = ("", False, 0.0)

    TWIN_S = 2.0                         # the same row asked for again within this: one session

    @staticmethod
    def shell_enabled(label: str, admin: bool = False) -> bool:
        """Whether a shell may be opened (the window sets its own: by its actions)."""
        return True

    def shell_asked(self, label: str, admin: bool) -> None:
        """One click opens it; a double-click is one click here, and so is the
        same row asked for again within 2 s (Enter held down or pressed again:
        one session). Each ask moves the 2 s on."""
        if not self.shell_enabled(label, admin):
            return                       # (its action is off: a host holds it)
        now = time.monotonic()
        last, self._shell_last = self._shell_last, (label, admin, now)
        # (with or without the shield: a double-click on it is one ask, as administrator)
        if last[0] != label or now - last[2] >= max(self.TWIN_S, QApplication.doubleClickInterval() / 1000.0):
            self.open_shell.emit(label, admin)

    def opened(self, label: str) -> None:
        """The shell asked for is open now: its 2 s count from here (opening can
        hold the window for a while; an Enter pressed meanwhile comes after it)."""
        last = self._shell_last
        if last[0] == label:
            self._shell_last = (label, last[1], time.monotonic())

    _front = None

    def mark_front(self, page) -> None:
        """The open session *page* is the one in front: its row is marked."""
        self._front = page
        item = self.session_list.currentItem()
        if item is not None and item.data(ROLE_KIND) != "saved":
            self.session_list.setCurrentItem(None)       # (one mark, not two)
        self.session_list.viewport().update()

    def _add_saved(self, group, rows, keep, folder=None):
        lst = self.session_list
        for name, icon, host, pinned, *_folder in rows:
            item = QListWidgetItem(icon, name)
            item.setData(Qt.UserRole, name)
            item.setData(ROLE_KIND, "saved")
            item.setData(ROLE_GROUP, group)
            if folder:
                item.setData(ROLE_FOLDER, folder)
            item.setData(ROLE_PINNED, pinned)
            item.setData(ROLE_HOST, host)
            item.setToolTip(f"{name}  ({host}) — double-click or Enter to connect"
                            if host else f"{name} — double-click or Enter to connect")
            lst.addItem(item)
            if keep is not None and name == keep:
                lst.setCurrentItem(item)

    def pin_hovered(self, spot) -> bool:
        """Whether the mouse is on the pin at *spot* of the list."""
        view = self.session_list.viewport()
        return spot.adjusted(-3, -3, 3, 3).contains(view.mapFromGlobal(QCursor.pos()))

    def _drop_target(self, pos):
        """Where a saved session dropped at *pos* goes: a folder's name, "" for No folder, None for nowhere."""
        item = self.session_list.itemAt(pos)
        if item is None:
            return None
        kind = item.data(ROLE_KIND)
        if kind == "folder":
            return item.data(ROLE_FOLDER)
        if kind == "saved" and item.data(ROLE_GROUP) == "saved":
            return item.data(ROLE_FOLDER) or ""
        if kind == "group" and item.data(ROLE_GROUP) == "saved":
            return ""
        return None

    def _dragged(self, event):
        """The saved session being dragged in *event* (None: something else, from somewhere else)."""
        if event.source() is not self.session_list and event.source() is not None:
            return None
        item = self.session_list.currentItem()
        return item if item is not None and item.data(ROLE_KIND) == "saved" else None

    def _drag_event(self, event) -> bool:
        """A drag over the list (from the list's own drag handlers): True when it is a saved session's, handled here."""
        kind = event.type()
        if kind == QEvent.DragLeave:
            self._mark_drop(None)
            return False
        item = self._dragged(event)
        if item is None:
            return False                         # (not ours: as before, the window's own drops)
        target = self._drop_target(event.position().toPoint())
        here = target is not None and target != (item.data(ROLE_FOLDER) or "")
        if kind == QEvent.Drop:
            self._mark_drop(None)
            event.setDropAction(Qt.IgnoreAction)              # (the list moves no row by itself)
            event.accept()
            if here:
                name = item.data(Qt.UserRole)
                qtutil.single_shot(0, self, lambda: self.moved_to_folder.emit([name], target))
            return True
        self._mark_drop(target if here and target else None)
        if kind == QEvent.DragEnter or here:
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()
        return True

    def _mark_drop(self, folder) -> None:
        if folder != self.drop_folder:
            self.drop_folder = folder
            self.session_list.viewport().update()

    def _add_folder(self, name, count, folded):
        item = QListWidgetItem(name)
        item.setData(ROLE_KIND, "folder")
        item.setData(ROLE_GROUP, "saved")
        item.setData(ROLE_FOLDER, name)
        item.setData(ROLE_COUNT, count)
        item.setData(Qt.CheckStateRole, Qt.Unchecked if folded else Qt.Checked)
        item.setFlags(Qt.ItemIsEnabled)
        item.setToolTip("Click to open or close the folder. Drag a saved session onto it to move it here")
        self.session_list.addItem(item)

    def _add_group(self, key, text, count, folded):
        item = QListWidgetItem(text)
        item.setData(ROLE_KIND, "group")
        item.setData(ROLE_GROUP, key)
        item.setData(ROLE_COUNT, count)
        item.setData(Qt.CheckStateRole, Qt.Unchecked if folded else Qt.Checked)
        item.setFlags(Qt.ItemIsEnabled)
        item.setToolTip("Click to fold or unfold")
        self.session_list.addItem(item)
        self._groups[key] = item

    _filter = ""

    def apply_filter(self, text):
        """Show the rows whose name or host contains *text* (and whose group is
        not folded)."""
        self._filter = (text or "").lower()
        needle = self._filter
        lst = self.session_list
        items = [lst.item(i) for i in range(lst.count())]

        def found(item):
            return not needle or needle in f"{item.text()} {item.data(ROLE_HOST) or ''}".lower()
        closed = {item.data(ROLE_FOLDER) for item in items
                  if item.data(ROLE_KIND) == "folder" and item.data(Qt.CheckStateRole) == Qt.Unchecked}
        with_finds = {item.data(ROLE_FOLDER) for item in items if item.data(ROLE_KIND) == "saved" and item.data(ROLE_FOLDER) and found(item)}
        for item in items:
            kind = item.data(ROLE_KIND)
            if kind == "group":
                item.setHidden(False)
                continue
            group = self._groups.get(item.data(ROLE_GROUP))
            folded = group is not None and group.data(Qt.CheckStateRole) == Qt.Unchecked
            if kind == "folder":                 # (a search shows a folder only with what it found in it)
                item.setHidden(folded or (bool(needle) and item.data(ROLE_FOLDER) not in with_finds))
                continue
            # (a search finds inside a closed folder too)
            inside_closed = kind == "saved" and item.data(ROLE_FOLDER) in closed and not needle
            item.setHidden(folded or inside_closed or not found(item))

    def saved_items(self):
        """The saved sessions' rows, in order."""
        lst = self.session_list
        return [lst.item(i) for i in range(lst.count())
                if lst.item(i).data(ROLE_KIND) == "saved"]

    on_pin = False                       # the click under way is on a row's pin

    def _on_clicked(self, item):
        kind = item.data(ROLE_KIND)
        if self.on_pin:
            self.on_pin = False
            return
        if kind == "group":
            folded = item.data(Qt.CheckStateRole) == Qt.Unchecked
            item.setData(Qt.CheckStateRole, Qt.Checked if folded else Qt.Unchecked)
            self.apply_filter(self._filter)
        elif kind == "folder":
            folded = item.data(Qt.CheckStateRole) == Qt.Unchecked
            item.setData(Qt.CheckStateRole, Qt.Checked if folded else Qt.Unchecked)
            self.apply_filter(self._filter)
            self.folder_toggled.emit(item.data(ROLE_FOLDER), not folded)
        elif kind == "open":
            self.open_page.emit(item.data(ROLE_PAGE))
        elif kind == "saved" and item.data(ROLE_PINNED):
            name = item.data(Qt.UserRole)        # one click; the second of a double-click finds it open
            qtutil.single_shot(0, self, lambda: self.open_found.emit("pinned", name))
        elif kind in ("device", "recent"):
            what = item.data(ROLE_PAGE)          # (later: the list is rebuilt, and the click still runs in it)
            qtutil.single_shot(0, self, lambda: self.open_found.emit(kind, what))

    # ---- look ----
    def set_compact(self, compact: bool) -> None:
        self.compact = bool(compact)
        self.setFixedWidth(COMPACT_WIDTH if compact else STANDARD_WIDTH)
        self.head.setFixedHeight(28 if compact else 32)
        self.session_list.doItemsLayout()
        side = 3 if compact else 9
        self._below.layout().setContentsMargins(side, 10, side, 10)
        self._fit_empty()

    def _fit_empty(self) -> None:
        """The dashed card as high as its words need in the panel's width."""
        room = self._below.layout().contentsMargins()
        width = self.minimumWidth() - room.left() - room.right()
        for label in (self.empty.title, self.empty.text):
            label.ensurePolished()           # the stylesheet's font
        self.empty.setFixedHeight(max(1, self.empty.heightForWidth(width)))

    def changeEvent(self, event):  # noqa: N802 - Qt API
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.FontChange) and hasattr(self, "_below"):
            self._fit_empty()

    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        self._fit_empty()

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        if event.key() == Qt.Key_Escape:
            self.escape.emit()
            event.accept()
            return
        super().keyPressEvent(event)

"""The strip down the left edge of a session's tab: its pages and its actions.

Each session tab shows its pages (an SSH session's Terminal, Files, Logs and any
more Files pages; a serial or local terminal's Terminal) in this strip instead of
a row of tabs across the top. The two kinds of button in it look different:

* *Pages*: flat rows, the open one filled with a blue bar at its left;
* *Actions*, under a line: round, outlined buttons. Split and More open a menu;
  Pin shows once something can pin the session (:meth:`PageBar.set_pin_state`),
  Reconnect for a session that has it (:meth:`PageBar.set_reconnect_state`).

For a session with several pages it mirrors the session's QTabWidget, which
stays the pages' container and the source of truth (the current page, their
order, names and icons); that widget's own tab bar is hidden. A session with
one page gives the page's name, glyph and tone instead.

Standard layout: an icon with its name beside it, under the headings. Compact
(View › Layout): icons only, names in tooltips, no headings, the same shapes; a tab
too narrow for the names beside its pages shows them so too (StripPage).
In little height the headings go first, then the actions stand side by side as
icons, and last the pages scroll: the strip never sets the window's minimum
height.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter
from PySide6.QtWidgets import (QBoxLayout, QFrame, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from . import glyphs, qtutil, shapes, theme
from .flowlayout import ToolbarFlowLayout

STANDARD_WIDTH = 124        # (wider only for a host's larger text)
COMPACT_WIDTH = 40
_PAD = 6                    # around the strip's buttons
_PAD_ICONS = 4              # beside them while they are icons alone
_GAP = 6                    # between its parts
_PAGE_GAP = 2               # between two pages
ROW_HEIGHT = 40             # a page's own row of buttons, over the page (one line of them)
COMPACT_ROW_HEIGHT = 32


# ---- a page's own row of buttons ----
def _row_margins(compact: bool):
    button = 24 if compact else 28
    pad = ((COMPACT_ROW_HEIGHT if compact else ROW_HEIGHT) - button) // 2
    return 8, pad, 8, pad


def page_row():
    """(row, layout): the row of buttons over a page.

    When the row does not fit (a split view's pane) its buttons show their
    icons alone, the label in the tooltip; only if those do not fit either do
    whole groups (between separators) wrap onto more lines, as even as they
    can be (flowlayout.ToolbarFlowLayout). Items after ``addStretch()`` (the
    page's status) stay at the right end of their line."""
    row = QWidget()
    row.setObjectName("pageRow")
    row.setAttribute(Qt.WA_StyledBackground, True)
    # it wraps rather than set the window's minimum width (an explicit minimum
    # wins over the layout's, which is its widest item: a long status)
    row.setMinimumWidth(80)
    layout = ToolbarFlowLayout(row, hspacing=5, vspacing=4)
    layout.setContentsMargins(*_row_margins(False))
    return row, layout


def row_button(text, glyph=None, tone="dim", tip=None, role=None, keep_text=False):
    """A button for a page's row: its icon and text in the Standard layout,
    the icon alone in Compact (unless *keep_text*)."""
    button = QPushButton(text)
    button.setObjectName("rowButton")
    button.setProperty("label", text)
    button.setProperty("keepText", bool(keep_text or not glyph))
    if role:
        button.setProperty("role", role)
    if glyph:
        button.setIcon(glyphs.icon(glyph, tone))
    button.setToolTip(tip or text)
    button.setFocusPolicy(Qt.NoFocus)
    button.setCursor(Qt.PointingHandCursor)
    button.setFixedHeight(28)
    return button


def quick_button(text, tip):
    """A Quick command's button (it always shows its text)."""
    button = QPushButton(text)
    button.setObjectName("quickCmd")
    button.setProperty("keepText", True)
    button.setToolTip(tip)
    button.setFocusPolicy(Qt.NoFocus)
    button.setCursor(Qt.PointingHandCursor)
    button.setFixedHeight(28)
    return button


def row_label(text):
    label = QLabel(text)
    label.setObjectName("rowLabel")
    return label


def row_separator():
    """A line between two groups of a row's buttons (a group wraps whole)."""
    line = QFrame()
    line.setObjectName("rowSep")
    line.setProperty("toolbarBreak", True)
    line.setFixedSize(1, 18)
    return line


def set_row_compact(row, compact: bool) -> None:
    """Compact: a slimmer row, its buttons' icons alone (text in the tooltip)."""
    layout = row.layout()
    if isinstance(layout, ToolbarFlowLayout):
        layout.show_labels()      # the labels it took away first: they are set here
        layout.setContentsMargins(*_row_margins(compact))
    for button in row.findChildren(QPushButton):
        if button.objectName() in ("rowButton", "quickCmd", "latestButton"):
            button.setFixedHeight(24 if compact else 28)
        if button.property("keepText") or button.property("label") is None:
            continue
        button.setText("" if compact else button.property("label"))
    row.setProperty("compact", "true" if compact else "false")
    row.style().unpolish(row)
    row.style().polish(row)

# A session's file page (local | remote, push and pull); hosts may also say
# "SFTP" or "File transfer", and "SFTP 2" for another one.
FILES_PAGE = "Files"
_OTHER_NAMES = ("SFTP", "File transfer", "Transfer")


def page_name(name: str) -> str:
    """*name* as the pages are called: "SFTP" is "Files", "SFTP 2" is "Files 2";
    any other name as it is (a device's log page is "Logcat", an SSH session's "Logs")."""
    for other in _OTHER_NAMES:
        if name == other or (name or "").startswith(other + " "):
            return FILES_PAGE + name[len(other):]
    return name


# the log page of one kind of session by the other's name: a device's "Logcat" is what "Logs" asks for
LOG_PAGES = {"Logs": "Logcat", "Logcat": "Logs"}


# a page's glyph and colour tone, by its name ("Files 2" is one too)
PAGE_LOOKS = {"Terminal": ("terminal", "teal"), FILES_PAGE: ("folder", "blue"),
              "Logs": ("logs", "amber"), "Logcat": ("logs", "amber"), "Remote": ("monitor", "purple"),
              "Apps": ("apps", "orange"), "Phone": ("call", "green")}


def strip_name(name: str) -> str:
    """The page's name as the strip shows it."""
    return page_name(name)


def page_look(name: str):
    """(glyph, tone) of the page called *name*."""
    name = page_name(name)
    for key, look in PAGE_LOOKS.items():
        if name == key or name.startswith(key + " "):
            return look
    return ("file", "dim")


class PageTabs(QTabWidget):
    """A session's pages: a QTabWidget whose own tab bar is hidden (its page
    bar shows the pages), and which says when a page comes or goes."""

    pages_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionPages")
        self.setDocumentMode(True)
        self.tabBar().hide()

    def tabInserted(self, index):  # noqa: N802 - Qt API
        super().tabInserted(index)
        self.pages_changed.emit()

    def tabRemoved(self, index):  # noqa: N802 - Qt API
        super().tabRemoved(index)
        self.pages_changed.emit()


class _StripButton(QToolButton):
    """What a page's and an action's button have in common: an icon and a name
    beside it (the icon alone while *icon_only*), painted by the two kinds below,
    with a ring while it has the keyboard; Space and Enter press it."""

    _before, _icon, _gap, _after = 11, 17, 9, 8      # along the button, in px

    def __init__(self, label: str, glyph: str, tone: str, parent=None):
        super().__init__(parent)
        self.setProperty("label", label)
        self.setText(label)
        self.setIcon(glyphs.icon(glyph, tone))
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.icon_only = False

    marks = False                        # checked, it lies on the colour "mark"

    def needed_width(self) -> int:
        """How wide it is with its whole name."""
        self.ensurePolished()
        name = QFontMetrics(shapes.semibold(self.font())).horizontalAdvance(self.text())
        return self._before + self._icon + self._gap + name + self._after

    def set_shape(self, width: int, height: int, icon_only: bool) -> None:
        self.icon_only = icon_only
        self.setToolButtonStyle(Qt.ToolButtonIconOnly if icon_only
                                else Qt.ToolButtonTextBesideIcon)
        self.setFixedSize(width, height)
        self.update()

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.isAutoRepeat():
            self.click()
            return
        super().keyPressEvent(event)

    def _paint_words(self, painter, c, font, color):
        """The icon and the name (cut with … only if a name is wider than the strip)."""
        side = self._icon
        top = (self.height() - side + 1) // 2
        left = (self.width() - side) // 2 if self.icon_only else self._before
        self.icon().paint(painter, QRect(left, top, side, side), Qt.AlignCenter,
                          QIcon.Disabled if not self.isEnabled() else QIcon.Selected if self.marks and self.isChecked() else QIcon.Normal)
        if self.icon_only:
            return
        left += side + self._gap
        room = self.width() - left - self._after + 2
        metrics = QFontMetrics(font)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRect(left, 0, room, self.height()), Qt.AlignVCenter | Qt.AlignLeft,
                         metrics.elidedText(self.text(), Qt.ElideRight, room))


class PageButton(_StripButton):
    """One page in the strip: a flat row; the open one filled, with a blue bar
    at its left edge."""

    marks = True

    context_menu = Signal(object)        # global QPoint

    def __init__(self, index: int, label: str, glyph: str, tone: str, parent=None):
        super().__init__(label, glyph, tone, parent)
        self.setObjectName("pageButton")
        self.index = index
        self.setText(strip_name(label))
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCheckable(True)
        self.setAutoExclusive(False)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pos: self.context_menu.emit(self.mapToGlobal(pos)))

    def paintEvent(self, event):  # noqa: N802 - Qt API
        c = shapes.colors(self)
        painter = QPainter(self)
        on = self.isChecked()
        if on or self.underMouse():
            shapes.box(painter, self.rect(), c["mark"] if on else c["raised"], radius=6)
        if on:
            painter.fillRect(QRect(0, 4, 3, self.height() - 8),
                             QColor(glyphs.tone_color("blue")))
        if self.hasFocus():
            shapes.box(painter, self.rect(), edge=c["accent_text"], radius=6, width=1.6)
        self._paint_words(painter, c, shapes.semibold(self.font()) if on else self.font(),
                          c["text"])
        painter.end()


class ActionButton(_StripButton):
    """One action in the strip: a round, outlined button (*menu*: with a ▾, it
    opens a menu); filled in the colour of what is chosen while it is checked."""

    _mark = 12                           # what the ▾ takes after the name

    def __init__(self, label, glyph, tone, tip, menu=False, parent=None):
        super().__init__(label, glyph, tone, parent)
        self.setObjectName("pageAction")
        self.setToolTip(tip)
        self.setAccessibleName(label)
        self.setAccessibleDescription(tip)
        self.menu_mark = menu

    def needed_width(self) -> int:
        return super().needed_width() + (self._mark if self.menu_mark else 0)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        c = shapes.colors(self)
        painter = QPainter(self)
        usable = self.isEnabled()
        fill = (c["sel"] if self.isChecked() or self.isDown()
                else c["hover"] if usable and self.underMouse() else c["raised"])
        edge = c["accent_text"] if usable and (self.hasFocus() or self.underMouse()) \
            else shapes.outline(c)
        shapes.box(painter, self.rect(), fill, edge, radius=self.height() / 2,
                   width=1.8 if self.hasFocus() else 1.0)
        color = c["text"] if usable else theme.disabled_text(c)
        self._paint_words(painter, c, self.font(), color)
        if self.menu_mark and not self.icon_only:
            name = QFontMetrics(self.font()).horizontalAdvance(self.text())
            shapes.menu_mark(painter, self._before + self._icon + self._gap + name + 10,
                             self.height() / 2 + 1, color)
        painter.end()


class StripPage(QWidget):
    """A session's tab: its strip (``page_bar``) beside its pages. In less width
    than the pages and the strip with its names need, the strip shows its icons
    alone: the tab's least width is the pages' and the icons'."""

    page_bar = None

    def _rest(self) -> int:
        """The least width of what is beside the strip."""
        return self.layout().totalMinimumSize().width() - self.page_bar.minimumWidth()

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        hint = super().minimumSizeHint()
        if self.page_bar is not None:
            hint.setWidth(self._rest() + COMPACT_WIDTH)
        return hint

    def event(self, event):
        done = super().event(event)
        if self.page_bar is not None and event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            self.page_bar.fit_width(self.width() - self._rest())
        return done


class _Rule(QWidget):
    """The line between the pages and the actions."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(1)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.fillRect(self.rect().adjusted(4, 0, -4, 0),
                         QColor(shapes.outline(shapes.colors(self))))
        painter.end()


class PageBar(QFrame):
    """The strip of one session tab (see the module's notes).

    *tabs*: the session's QTabWidget, mirrored (:meth:`refresh` re-reads it;
    the bar follows its current page by itself). Or *page*: ``(name, glyph,
    tone)`` of a session's only page."""

    resized = Signal(int)                     # its width
    page_context_menu = Signal(int, object)  # tab index, global QPoint
    page_middle_clicked = Signal(int)
    split_clicked = Signal(object)            # global QPoint beside the button
    more_clicked = Signal(object)             # the same
    pin_clicked = Signal()                    # asked for; set_pin_state says what it is
    reconnect_clicked = Signal()

    def __init__(self, tabs=None, page=None, parent=None):
        super().__init__(parent)
        self.setObjectName("pageBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self._tabs = tabs
        self._page = page
        self._compact = False                # View › Layout
        self._narrow = False                 # its tab has no room for the names
        self._wide = STANDARD_WIDTH          # its width with the names
        self._buttons = []
        self._pending = False
        self._fitting = False
        column = QVBoxLayout(self)
        column.setContentsMargins(_PAD, _PAD, _PAD, _PAD)
        column.setSpacing(_GAP)
        self.pages_caption = self._caption("Pages")
        column.addWidget(self.pages_caption)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("pageBarScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)   # (the wheel, the keys)
        holder = QWidget()
        holder.setObjectName("pageBarList")
        self._list = QVBoxLayout(holder)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(_PAGE_GAP)
        self._list.addStretch(1)
        self._scroll.setWidget(holder)
        holder.setAutoFillBackground(False)
        self._scroll.viewport().setAutoFillBackground(False)
        column.addWidget(self._scroll)

        self.rule = _Rule()
        column.addWidget(self.rule)
        self.actions_caption = self._caption("Actions")
        column.addWidget(self.actions_caption)

        self.split_button = ActionButton("Split", "split", "blue",
                                         "Split: open sessions side by side", menu=True)
        self.split_button.clicked.connect(
            lambda: self.split_clicked.emit(self._beside(self.split_button)))
        self.pin_button = ActionButton("Pin", "pin", "amber", "")
        self.pin_button.setCheckable(True)
        self.pin_button.clicked.connect(self._on_pin)
        self.reconnect_button = ActionButton("Reconnect", "refresh", "green",
                                             "Close this session's connection and open it again")
        self.reconnect_button.clicked.connect(self.reconnect_clicked)
        self.more_button = ActionButton("More", "more", "text", "More for this tab", menu=True)
        self.more_button.clicked.connect(
            lambda: self.more_clicked.emit(self._beside(self.more_button)))
        self._actions = QWidget()
        self._actions.setObjectName("pageBarList")
        self._action_box = QBoxLayout(QBoxLayout.TopToBottom, self._actions)
        self._action_box.setContentsMargins(0, 0, 0, 0)
        for button in self.action_buttons():
            self._action_box.addWidget(button)
        column.addWidget(self._actions)
        column.addStretch(1)

        self._pin = (False, False)           # offered, pinned
        self._reconnect = False              # there is something to reconnect
        self._name = ""
        self.set_pin_state(False, False)
        if tabs is not None:
            tabs.currentChanged.connect(self._sync_current)
            changed = getattr(tabs, "pages_changed", None)
            if changed is not None:
                changed.connect(self.refresh)
        self.refresh()

    # ---- what it shows ----
    def set_session(self, name: str) -> None:
        """The session's name (its tab's title), for who cannot see the tab."""
        self._name = name or ""
        self.setAccessibleName(f"{self._name}: pages and actions" if self._name
                               else "Pages and actions")

    def session_name(self) -> str:
        return self._name

    def set_pin_state(self, available: bool, pinned: bool) -> None:
        """Pin is there while something can pin this session (*available*); it
        reads Unpin, filled, while the session is pinned."""
        self._pin = (bool(available), bool(pinned))
        button = self.pin_button
        button.setText("Unpin" if pinned else "Pin")
        button.setProperty("label", button.text())
        button.setAccessibleName(button.text())
        button.setToolTip("Take this session out of the pinned ones" if pinned
                          else "Pin this session: keep it in view beside the others")
        button.setChecked(bool(pinned))
        self._restyle()

    def pin_state(self):
        """(available, pinned), as last set."""
        return self._pin

    def set_reconnect_state(self, available: bool, enabled: bool) -> None:
        """Reconnect is there for a session that has it, and can be pressed
        while no connect is under way."""
        self._reconnect = bool(available)
        self.reconnect_button.setEnabled(bool(enabled))
        self._restyle()

    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        self.setProperty("compact", "true" if self._compact else "false")
        self._restyle()

    def is_compact(self) -> bool:
        return self._compact

    def fit_width(self, room: int) -> None:
        """Its names show while it can be as wide as they need in *room* px."""
        narrow = room < self._wide
        if narrow != self._narrow:
            self._narrow = narrow
            self._restyle()

    def icons_only(self) -> bool:
        return self._compact or self._narrow

    def buttons(self):
        """The page buttons, in the pages' order."""
        return list(self._buttons)

    def action_buttons(self):
        """Split, Pin, Reconnect and More (some may be hidden)."""
        return [self.split_button, self.pin_button, self.reconnect_button, self.more_button]

    def button_for(self, index: int):
        for button in self._buttons:
            if button.index == index:
                return button
        return None

    def _on_pin(self):
        self.pin_button.setChecked(self._pin[1])     # (who pins says when it is)
        self.pin_clicked.emit()

    @staticmethod
    def _beside(button):
        return button.mapToGlobal(QPoint(button.width(), 0))

    # ---- keeping up with the pages ----
    def schedule_refresh(self) -> None:
        if not self._pending:
            self._pending = True
            qtutil.single_shot(0, self, self.refresh)    # (not once it is deleted)

    def refresh(self) -> None:
        self._pending = False
        for button in self._buttons:
            self._list.removeWidget(button)
            button.hide()                # (gone now, deleted when the loop runs)
            button.deleteLater()
        self._buttons = []
        if self._tabs is not None:
            pages = [(i, self._tabs.tabText(i)) for i in range(self._tabs.count())
                     if self._tabs.isTabVisible(i)]
        elif self._page is not None:
            pages = [(0, self._page[0])]
        else:
            pages = []
        for at, (index, text) in enumerate(pages):
            if self._tabs is None:
                glyph, tone = self._page[1], self._page[2]
            else:
                glyph, tone = page_look(text)
            button = PageButton(index, text, glyph, tone)
            button.clicked.connect(lambda _=False, i=index: self._open(i))
            button.context_menu.connect(lambda pos, i=index: self.page_context_menu.emit(i, pos))
            button.installEventFilter(self)
            self._list.insertWidget(at, button)
            self._buttons.append(button)
        self._restyle()
        self._sync_current(self._tabs.currentIndex() if self._tabs is not None else 0)

    def _open(self, index: int) -> None:
        if self._tabs is not None and self._tabs.currentIndex() != index:
            self._tabs.setCurrentIndex(index)
        else:
            self._sync_current(index)

    def _sync_current(self, index: int) -> None:
        for button in self._buttons:
            on = button.index == index
            if button.isChecked() != on:
                button.setChecked(on)
        current = self.button_for(index)
        if current is not None:
            self._scroll.ensureWidgetVisible(current, 0, 4)

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if isinstance(watched, PageButton):
            if (event.type() == QEvent.MouseButtonRelease
                    and event.button() == Qt.MiddleButton):
                self.page_middle_clicked.emit(watched.index)
                return True
            if event.type() == QEvent.FocusIn:
                self._scroll.ensureWidgetVisible(watched, 0, 4)
        return super().eventFilter(watched, event)

    # ---- look ----
    @staticmethod
    def _caption(text):
        label = QLabel(text)
        label.setObjectName("pageBarCaption")
        label.setContentsMargins(5, 0, 0, 0)
        font = label.font()
        font.setBold(True)               # (a host's own look; else the stylesheet's)
        label.setFont(font)
        return label

    def _restyle(self) -> None:
        """The strip's width (wider for a host's larger text), then its heights."""
        if not hasattr(self, "_reconnect"):
            return                       # (still being built)
        self._wide = max(STANDARD_WIDTH, 2 * _PAD + 1 + max(
            b.needed_width() for b in self._buttons + self.action_buttons()))
        icons = self.icons_only()
        pad = _PAD_ICONS if icons else _PAD
        self.layout().setContentsMargins(pad, _PAD, pad, _PAD)
        self.setFixedWidth(COMPACT_WIDTH if icons else self._wide)
        # (an explicit minimum wins over the layout's: the strip never holds the
        # window open, it takes the arrangement that fits; see _fit)
        self.setMinimumHeight(self._height_of(self._arrangements()[-1], pages=1))
        self._fit()

    def _arrangements(self):
        """What the strip can look like, the roomiest first: (captions, a page's
        height, an action's height, between actions, how they stand: "column",
        "row" (icons side by side) or "few" (Split and More only; the others
        are in More too))."""
        if self.icons_only():
            return ((False, 32, 30, 6, "column"), (False, 30, 28, 3, "column"),
                    (False, 30, 28, 3, "few"))
        tall = max(34, self.fontMetrics().height() + 14)
        return ((True, tall, tall - 2, 6, "column"), (False, tall - 4, tall - 5, 4, "column"),
                (False, tall - 4, 26, 2, "row"))

    def _offered(self, how="column"):
        """The actions there are, as the arrangement *how* shows them."""
        offered = [self.split_button]
        if how != "few":
            offered += [self.pin_button] if self._pin[0] else []
            offered += [self.reconnect_button] if self._reconnect else []
        return offered + [self.more_button]

    def _height_of(self, arrangement, pages=None) -> int:
        captions, page, action, between, how = arrangement
        pages = max(1, len(self._buttons)) if pages is None else pages
        count = len(self._offered(how))
        parts = [pages * page + (pages - 1) * _PAGE_GAP, 1,
                 action if how == "row" else count * action + (count - 1) * between]
        if captions:
            parts += [self._caption_height()] * 2
        return sum(parts) + (len(parts) - 1) * _GAP + 2 * _PAD

    def _caption_height(self) -> int:
        self.pages_caption.ensurePolished()
        return self.pages_caption.fontMetrics().height() + 4

    def _fit(self) -> None:
        """The roomiest arrangement that fits the strip's height; in less than
        the last one needs, its pages scroll."""
        if self._fitting:
            return
        self._fitting = True
        try:
            height = self.height()
            choices = self._arrangements()
            chosen = next((a for a in choices if self._height_of(a) <= height), choices[-1])
            captions, page, action, between, how = chosen
            icons = self.icons_only()        # (the width beside the strip's edge line)
            inner = self.contentsRect().width() - 2 * (_PAD_ICONS if icons else _PAD)
            for caption in (self.pages_caption, self.actions_caption):
                caption.setFixedHeight(self._caption_height())
                caption.setVisible(captions)
            for button in self._buttons:
                button.set_shape(inner, page, icons)
            count = max(1, len(self._buttons))
            all_pages = count * page + (count - 1) * _PAGE_GAP
            self._scroll.setFixedHeight(
                max(page, min(all_pages, all_pages - (self._height_of(chosen) - height))))
            offered = self._offered(how)
            row = how == "row"
            self._action_box.setDirection(QBoxLayout.LeftToRight if row
                                          else QBoxLayout.TopToBottom)
            self._action_box.setSpacing(between)
            self._action_box.setAlignment(Qt.AlignLeft if row else Qt.AlignHCenter)
            for button in self.action_buttons():
                button.setVisible(button in offered)
                if row:
                    button.set_shape(action, action, True)
                else:
                    button.set_shape(action if icons else inner, action, icons)
        finally:
            self._fitting = False

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._fit()
        if event.size().width() != event.oldSize().width():
            self.resized.emit(event.size().width())

    def showEvent(self, event):  # noqa: N802 - Qt API
        self._restyle()                  # (its fonts are known once it shows)
        super().showEvent(event)

    def changeEvent(self, event):  # noqa: N802 - Qt API
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.FontChange, QEvent.PaletteChange):
            qtutil.single_shot(0, self, self._restyle)   # (once its buttons have it too)

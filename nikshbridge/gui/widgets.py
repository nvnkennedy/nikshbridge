"""Small shared widgets."""

from __future__ import annotations

from typing import List, Tuple

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QComboBox, QLabel, QLayout, QLineEdit, QPushButton,
                               QToolButton, QWidget)


class HostCombo(QComboBox):
    """An editable host field with a drop-down of saved machines.

    It deliberately quacks like a ``QLineEdit`` — ``text()`` / ``setText()`` /
    ``setPlaceholderText()`` — so it drops straight into the existing session
    forms with no other changes. Each visible item is the bare host (so
    ``text()`` is always clean); the friendly name, if any, is the tooltip.

    IMPORTANT: populating the drop-down must NEVER change the typed/edited text.
    (Adding the first item to an empty editable combo otherwise auto-selects it,
    which silently pre-filled the SSH Host field with a stale host.)
    """

    def __init__(self, parent=None, *, with_saved: bool = True):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self._by_host: dict[str, dict] = {}
        self._extra: list = []           # extra hosts (e.g. past-session hosts)
        if with_saved:
            self.reload()
        self.setCurrentIndex(-1)
        self.setEditText("")

    def reload(self):
        """(Re)load the saved-machine list from settings, keeping current text and
        any extra hosts. Called on popup too, so 'Manage machines' edits show up
        immediately in every open dropdown."""
        from . import settings as _s
        cur = self.currentText()
        self.blockSignals(True)
        self.clear()
        self._by_host = {}
        seen = set()
        for m in _s.machines():
            host = m["host"]
            self._by_host[host] = m
            self.addItem(host); seen.add(host)
            if m["name"]:
                self.setItemData(self.count() - 1, f'{m["name"]} — {host}',
                                 Qt.ToolTipRole)
        for h in self._extra:            # re-apply previously-added extra hosts
            if h and h not in seen:
                self.addItem(h); seen.add(h)
        self.setCurrentIndex(-1)         # don't let item 0 hijack the editor…
        self.setEditText(cur)            # …keep whatever was typed
        self.blockSignals(False)

    def add_extra(self, hosts):
        """Append extra hosts (e.g. from previously-saved sessions) to the drop-down
        WITHOUT altering the current text."""
        cur = self.currentText()
        existing = {self.itemText(i) for i in range(self.count())}
        self.blockSignals(True)
        for h in hosts:
            h = (h or "").strip()
            if h and h not in existing:
                self.addItem(h); existing.add(h)
                if h not in self._extra:
                    self._extra.append(h)
        self.setCurrentIndex(-1)
        self.setEditText(cur)
        self.blockSignals(False)

    def showPopup(self):
        # refresh from settings first so machines added via 'Manage machines…'
        # appear right away, without reopening the dialog.
        try:
            self.reload()
        except Exception:
            pass
        super().showPopup()

    def machine_for(self, host):
        """The saved-machine record for *host*, or None."""
        return self._by_host.get((host or "").strip())

    # --- QLineEdit-ish API so this is a drop-in replacement -----------------
    def text(self) -> str:
        return self.currentText().strip()

    def setText(self, value):
        self.setEditText(value or "")

    def setPlaceholderText(self, value):
        le = self.lineEdit()
        if le is not None:
            le.setPlaceholderText(value or "")


# --------------------------------------------------------------------------- #
# The file browser's buttons and headings (themed in theme.py)
# --------------------------------------------------------------------------- #
def flat_button(text, glyph=None, tone="dim", tip="", name="quickLink") -> QPushButton:
    """A compact flat button with a glyph (see glyphs.py). A click never takes
    the keyboard focus to it, so the list's shortcuts keep working after it."""
    from . import glyphs
    button = QPushButton(text)
    button.setObjectName(name)
    button.setFlat(True)                 # no box in a host's own look either
    if glyph:
        button.setIcon(glyphs.icon(glyph, tone))
    if tip:
        button.setToolTip(tip)
    button.setFocusPolicy(Qt.TabFocus)
    return button


def pane_title(text, glyph, tone) -> QToolButton:
    """A pane heading with its glyph: "This PC", or the remote host. A tool
    button so the glyph follows theme switches like every other icon; it takes
    no clicks."""
    from . import glyphs
    title = QToolButton()
    title.setObjectName("paneTitle")
    title.setText(text)
    title.setIcon(glyphs.icon(glyph, tone))
    title.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    title.setFocusPolicy(Qt.NoFocus)
    return title


# a pane operation's glyph and its colour
OP_ICONS = {
    "New folder": ("folder-plus", "amber"),
    "New file": ("file-plus", "blue"),
    "Open": ("external", "blue"),
    "Edit": ("edit", "purple"),
    "Copy": ("copy", "blue"),
    "Paste": ("paste", "blue"),
    "Rename": ("rename", "teal"),
    "Download…": ("download", "green"),
    "Upload…": ("arrow-up", "blue"),
    "Delete": ("trash", "on-danger"),
}


def _op_buttons(actions, delete_slot=None, delete_tip=""):
    """The buttons of a pane's file operations: *actions* ``(text, slot,
    tip)`` as flat buttons with their glyphs, a red Delete last."""
    from . import glyphs
    buttons = []
    for text, slot, tip in actions:
        button = QPushButton(text)
        button.setObjectName("paneOp")
        button.setProperty("role", "ghost")
        button.setFlat(True)             # no box in a host's own look either
        button.setFocusPolicy(Qt.TabFocus)
        glyph, tone = OP_ICONS.get(text, ("file", "dim"))
        button.setIcon(glyphs.icon(glyph, tone))
        if tip:
            button.setToolTip(tip)
        button.clicked.connect(slot)
        buttons.append(button)
    if delete_slot is not None:
        delete = QPushButton("Delete")
        delete.setObjectName("paneOp")
        delete.setProperty("role", "danger")
        delete.setFocusPolicy(Qt.TabFocus)
        delete.setIcon(glyphs.icon(*OP_ICONS["Delete"]))
        if delete_tip:
            delete.setToolTip(delete_tip)
        delete.clicked.connect(delete_slot)
        buttons.append(delete)
    return buttons


def ops_row(actions, delete_slot=None, delete_tip=""):
    """A pane's row of file operations: *actions* ``(text, slot, tip)`` as flat
    buttons with their glyphs, a red Delete after them — at the right end while
    they all fit on one line. The row wraps onto a second line rather than
    make the pane wider. Returns ``(widget, buttons)``; the buttons are in
    order, Delete last."""
    from .flowlayout import ToolbarFlowLayout
    holder = QWidget()
    holder.setObjectName("paneOps")
    row = ToolbarFlowLayout(holder, hspacing=2, vspacing=4)
    buttons = _op_buttons(actions, delete_slot, delete_tip)
    plain = buttons[:-1] if delete_slot is not None else buttons
    for button in plain:
        row.addWidget(button)
    row.addStretch(1)
    if delete_slot is not None:
        row.addWidget(buttons[-1])
    return holder, buttons


# --------------------------------------------------------------------------- #
# A pane's header row: folders, title and count, path, Up, Refresh, the file
# operations as icons (1.0.1; before, the folder shortcuts had a toolbar row of
# their own above the panes and the operations a row under each list)
# --------------------------------------------------------------------------- #
class PathEdit(QLineEdit):
    """A pane's path field: it takes the spare width of its header row but
    asks for little, so the row's buttons stay beside it."""

    def sizeHint(self):  # noqa: N802 - Qt API
        hint = super().sizeHint()
        return QSize(min(hint.width(), 72), hint.height())


class PaneCount(QLabel):
    """A pane's count beside its title ("2 folders, 120 files", or what the
    pane is busy with). On a row short of width it ends in "…"; the tooltip
    has all of it."""

    MIN_WIDTH = 48

    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setObjectName("mutedHint")
        self.setTextFormat(Qt.PlainText)

    def setText(self, text):  # noqa: N802 - Qt API
        super().setText(text)
        self.setToolTip(text)

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self.MIN_WIDTH), hint.height())

    def shown_text(self) -> str:
        """What the label shows at its width."""
        text, width = self.text(), self.contentsRect().width()
        metrics = self.fontMetrics()
        if metrics.horizontalAdvance(text) <= width:
            return text
        return metrics.elidedText(text, Qt.ElideRight, width)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        shown = self.shown_text()
        if shown == self.text():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        self.style().drawItemText(painter, self.contentsRect(), int(self.alignment()),
                                  self.palette(), self.isEnabled(), shown,
                                  self.foregroundRole())
        painter.end()


class PaneRow(QLayout):
    """A pane's header: its widgets in groups. While they fit they share one
    row and the path field takes the spare width; a narrower pane takes the
    path field's width first (down to :attr:`PATH_MIN`), then the count's
    (it ends in "…"). Narrower still, whole groups go onto more rows, and a
    group too wide for a row of its own is split evenly: no row is left with
    a lone icon. Where it wraps depends only on the minimum widths, so a
    longer count never makes the list under it jump."""

    GAP, ICON_GAP, EXTRA_GAP, GROUP_GAP, LINE_GAP = 4, 2, 6, 8, 4
    PATH_MIN = 100
    ICONS = ("icon", "extra")  # icon buttons; "extra" ones start a little apart

    class _Entry:
        __slots__ = ("item", "group", "role")

        def __init__(self, item, group, role):
            self.item, self.group, self.role = item, group, role

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries = []
        self._adding = (0, "")
        # what the entries measure and the heights for widths, until the
        # layout is invalidated (a resize lays a row out a dozen times, and
        # asking every widget for its size each time took 40 ms)
        self._sizes = {}
        self._heights = {}
        self.setContentsMargins(0, 0, 0, 0)

    def add(self, widget, group: int, role: str = "") -> None:
        """Add *widget* to *group* (groups wrap as a whole). *role*: "icon" or
        "extra" (icon buttons, set close together), "path" (takes the spare
        width) or "count" (shortens after the path)."""
        self._adding = (group, role)
        self.addWidget(widget)

    def insert(self, index: int, widget, group: int, role: str = "") -> None:
        """:meth:`add` at *index*."""
        self.add(widget, group, role)
        self._entries.insert(index, self._entries.pop())
        self.invalidate()

    # ---- QLayout plumbing ----
    def addItem(self, item):  # noqa: N802 - Qt API
        self._entries.append(self._Entry(item, *self._adding))
        self._adding = (self._adding[0], "")
        self.invalidate()

    def invalidate(self):
        self._sizes = {}
        self._heights = {}
        super().invalidate()

    def count(self):
        return len(self._entries)

    def itemAt(self, index):  # noqa: N802 - Qt API
        return self._entries[index].item if 0 <= index < len(self._entries) else None

    def takeAt(self, index):  # noqa: N802 - Qt API
        if not 0 <= index < len(self._entries):
            return None
        self._sizes, self._heights = {}, {}
        return self._entries.pop(index).item

    def expandingDirections(self):  # noqa: N802 - Qt API
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):  # noqa: N802 - Qt API
        return True

    def heightForWidth(self, width):  # noqa: N802 - Qt API
        height = self._heights.get(width)
        if height is None:
            height = self._heights[width] = self._place(QRect(0, 0, width, 0), apply=False)
        return height

    def setGeometry(self, rect):  # noqa: N802 - Qt API
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def sizeHint(self):  # noqa: N802 - Qt API
        # as little as a flow layout asks for: the row never makes the page
        # ask for more width; heightForWidth says how tall it is
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802 - Qt API
        shown = self._shown()
        width = max((self._widths(e)[0] for e in shown), default=0)
        m = self.contentsMargins()
        return QSize(width + m.left() + m.right(),
                     self._height(shown) + m.top() + m.bottom())

    # ---- the arrangement ----
    def _shown(self):
        return [e for e in self._entries if not e.item.isEmpty()]

    def _measure(self, entry) -> Tuple[int, int, int]:
        """``(minimum width, wanted width, height)`` of *entry*."""
        sizes = self._sizes.get(id(entry))
        if sizes is None:
            hint = entry.item.sizeHint()
            least = want = hint.width()
            if entry.role == "path":
                least = want = self.PATH_MIN     # and then whatever is spare
            elif entry.role == "count":
                least = min(want, entry.item.minimumSize().width())
            sizes = self._sizes[id(entry)] = (least, want, hint.height())
        return sizes

    def _height(self, entries) -> int:
        return max((self._measure(e)[2] for e in entries), default=0)

    def _widths(self, entry) -> Tuple[int, int]:
        """``(minimum, wanted)`` width of *entry*."""
        return self._measure(entry)[:2]

    def _gap(self, before, entry) -> int:
        if before.group != entry.group:
            return self.GROUP_GAP
        if before.role in self.ICONS and entry.role in self.ICONS:
            apart = entry.role == "extra" and before.role != "extra"
            return self.ICON_GAP + (self.EXTRA_GAP if apart else 0)
        return self.GAP

    def _gaps(self, entries) -> int:
        return sum(self._gap(a, b) for a, b in zip(entries, entries[1:]))

    def _span(self, entries) -> int:
        """The least width *entries* take on one row."""
        return sum(self._widths(e)[0] for e in entries) + self._gaps(entries)

    def _rows(self, entries, width: int):
        """*entries* on as few rows of *width* as they fit, whole groups kept
        together; a group too wide for a row is split as evenly as it goes."""
        groups = []
        for entry in entries:
            if groups and groups[-1][-1].group == entry.group:
                groups[-1].append(entry)
            else:
                groups.append([entry])
        rows, row = [], []
        for group in groups:
            if row and self._span(row + group) <= width:
                row += group
                continue
            if row:
                rows.append(row)
                row = []
            if self._span(group) <= width:
                row = list(group)
            else:
                rows.extend(self._split(group, width))
        if row:
            rows.append(row)
        return rows

    def _split(self, group, width: int):
        """*group* cut into the fewest rows that fit *width*, the widest of
        them as narrow as it can be (eight icons: four and four)."""
        n = len(group)
        for count in range(2, n + 1):
            memo = {}

            def best(start, rows, memo=memo):
                key = (start, rows)
                if key not in memo:
                    memo[key] = None
                    if rows == 1:
                        span = self._span(group[start:])
                        if span <= width:
                            memo[key] = (span, (n,))
                    else:
                        for end in range(start + 1, n - rows + 2):
                            span = self._span(group[start:end])
                            if span > width:
                                break
                            rest = best(end, rows - 1)
                            if rest is not None and (memo[key] is None
                                                     or max(span, rest[0]) < memo[key][0]):
                                memo[key] = (max(span, rest[0]), (end,) + rest[1])
                return memo[key]

            found = best(0, count)
            if found is not None:
                cuts, start, out = found[1], 0, []
                for end in cuts:
                    out.append(group[start:end])
                    start = end
                return out
        return [[entry] for entry in group]

    def _fill(self, row, width: int) -> List[int]:
        """The widths of *row*'s entries on a row *width* wide: the count gets
        what it wants first, then the path takes the rest."""
        widths = [self._widths(e)[0] for e in row]
        spare = width - sum(widths) - self._gaps(row)
        order = [i for i, e in enumerate(row) if e.role == "count"] + \
            [i for i, e in enumerate(row) if e.role == "path"]
        for i in order:
            if spare <= 0:
                break
            if row[i].role == "count":
                more = min(spare, self._widths(row[i])[1] - widths[i])
            else:
                more = spare
            widths[i] += more
            spare -= more
        if spare < 0:  # narrower than one entry: the path, then the count, give way
            for i in reversed(order):
                less = min(-spare, widths[i])
                widths[i] -= less
                spare += less
        return widths

    def _place(self, rect, apply: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        shown = self._shown()
        if not shown:
            return m.top() + m.bottom()
        rows = self._rows(shown, max(1, area.width()))
        y = area.y()
        for number, row in enumerate(rows):
            height = self._height(row)
            if apply:
                x, before = area.x(), None
                for entry, width in zip(row, self._fill(row, max(1, area.width()))):
                    if before is not None:
                        x += self._gap(before, entry)
                    tall = min(height, self._measure(entry)[2])
                    entry.item.setGeometry(QRect(x, y + (height - tall) // 2, width, tall))
                    x += width
                    before = entry
            y += height + (self.LINE_GAP if number < len(rows) - 1 else 0)
        return y - rect.y() + m.bottom()


# the side of an icon button in a pane's header row (a 16 px icon)
ICON_BUTTON = 24


def icon_only(button):
    """*button* as a square icon of a pane's header row: its label becomes
    its accessible name and leads its tooltip ("Rename — Rename the selected
    item (F2)")."""
    name = button.text()
    tip = button.toolTip()
    button.setAccessibleName(name)
    button.setProperty("op", name)
    button.setText("")
    if tip and not tip.startswith(name):
        tip = f"{name} — {tip}"
    button.setToolTip(tip or name)
    button.setIconSize(QSize(16, 16))
    button.setFixedSize(ICON_BUTTON, ICON_BUTTON)
    # the theme's padding is a labelled button's: an icon alone needs less
    button.setStyleSheet("padding: 2px;")
    return button


def pane_ops(actions, delete_slot=None, delete_tip=""):
    """A pane's file operations as icon buttons for its header row: *actions*
    ``(text, slot, tip)``, a red Delete last. Each button's name is its
    ``"op"`` property, accessible name and the start of its tooltip."""
    return [icon_only(button) for button in _op_buttons(actions, delete_slot, delete_tip)]


def folders_button(name, tone, places, slot, tip="Open {}"):
    """A pane's folder shortcuts: a bookmark whose menu opens them. *places*
    are ``(label, glyph, where)``; ``slot(where)`` opens one; *tip*
    (``"Open {}"``) is each item's tooltip. Returns ``(button, actions)``."""
    from PySide6.QtWidgets import QMenu
    from . import glyphs
    button = QToolButton()
    button.setObjectName("iconButton")
    button.setIcon(glyphs.icon("bookmark", tone))
    button.setPopupMode(QToolButton.InstantPopup)
    button.setFocusPolicy(Qt.TabFocus)       # a click keeps the list's focus
    button.setAccessibleName(name)
    button.setToolTip(f"{name}: " + ", ".join(label for label, _g, _w in places))
    menu = QMenu(button)
    menu.setToolTipsVisible(True)
    actions = []
    for label, glyph, where in places:
        action = menu.addAction(glyphs.icon(glyph, tone), label)
        action.setToolTip(tip.format(where))
        action.triggered.connect(lambda _=False, w=where: slot(w))
        actions.append(action)
    button.setMenu(menu)
    button.setFixedSize(ICON_BUTTON, ICON_BUTTON)
    return button, actions

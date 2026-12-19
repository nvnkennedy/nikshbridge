"""The start page: what the window shows while no session is open.

In the middle of it a card: the program's name, a tile for each kind of session
(nikshbridge.kinds), the pinned sessions, and the shortcuts as keys, read from the
window's actions (MainWindow.shortcut_hints). The name, the headings and the
shortcuts as one block are centred on it.
File › Start page opens the page as a tab of its own while sessions are open.

The card is as wide as there is room, up to CARD_WIDTH. Its text is never cut:
every label wraps, each tile is as tall as its text needs, and the tiles stand in
one column once their titles no longer fit in two, word by word.

The page fits the room it is given, without a scroll bar while it can shrink (an
embedding host may give it a short or narrow slot): the richest of these layouts
that fits is shown, chosen again on every resize —

* ``keys``: the card with its pinned sessions and shortcuts;
* ``pins``: the card without the shortcuts;
* ``card``: the card without both;
* ``compact``: the name over the four tiles, each its icon and title (the line
  under the title becomes the tile's tooltip), four across where they fit, else
  two by two, else one column;
* ``tiles``: the tiles alone, laid out the same way.

Only a page too small even for the tiles scrolls.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
                               QPushButton, QScrollArea, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from .. import kinds
from . import glyphs, qtutil, shapes, theme

CARD_WIDTH = 660            # the card at its widest
CARD_WIDE = 880             # the compact card at its widest (four tiles across)
_PAGE_MARGIN = 24           # around the card
_PAGE_MARGIN_SMALL = 12     # around a compact card
_CARD_MARGINS = (20, 18, 20, 18)
_CARD_MARGINS_SMALL = (16, 14, 16, 14)
_TILE_MARGINS = (12, 10, 10, 10)
_TILE_GAP = 10              # between a tile's icon and its words, and between tiles
_TILE_MIN_WIDTH = 170       # a tile with its line of text: narrower, the line is a column
_KEY_GAP = 28               # between the two columns of shortcuts
_TILE_MIN_HEIGHT = 70
_TILE_MIN_HEIGHT_BRIEF = 60  # a tile with its title only: the icon and its margins

# the richest first; each with what it shows: (shortcuts, name, lines, pinned sessions)
_PARTS = {"keys": (True, True, True, True), "pins": (False, True, True, True), "card": (False, True, True, False),
          "compact": (False, True, False, False), "tiles": (False, False, False, False)}
_PINS_MOST = 6              # pinned sessions on the card; all of them are in the Sessions panel
LAYOUTS = tuple(_PARTS)


class _Key(QLabel):
    """A shortcut as a key of the keyboard: its name in a box with a firmer
    lower edge."""

    def __init__(self, keys):
        super().__init__(keys)
        self.setObjectName("startKey")
        self.setAlignment(Qt.AlignCenter)
        self.setContentsMargins(8, 2, 8, 4)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        font = self.font()
        font.setBold(True)
        self.setFont(font)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        c = shapes.colors(self)
        painter = QPainter(self)
        shapes.box(painter, self.rect(), c["accent_text"], radius=5)
        shapes.box(painter, self.rect().adjusted(1, 1, -1, -2), c["sel"], radius=4)
        painter.end()
        super().paintEvent(event)


class _Pin(QPushButton):
    """A pinned session: the icon of its kind, its name; where it is, is its tooltip and, with room, its second line."""

    def __init__(self, session, where, parent=None):
        super().__init__(parent)
        self.setObjectName("startPin")
        self._name, self._where = session.get("name") or "", where
        self.setIcon(glyphs.kind_icon(glyphs.kind_of(session), emoji=session.get("icon")))
        self.setIconSize(QSize(20, 20))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"Open {self._name} ({where})")
        self.setAccessibleName(f"Open {self._name}")
        self.setMinimumWidth(60)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumHeight(2 * self.fontMetrics().height() + 16)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        room = max(20, self.width() - 52)
        fit = self.fontMetrics().elidedText
        self.setText(f"{fit(self._name, Qt.ElideRight, room)}\n{fit(self._where, Qt.ElideMiddle, room)}")


class _Tile(QPushButton):
    """A Quick start tile: an icon in a tinted square, a title, a line under it
    (in a brief tile, the title only: the line is its tooltip).

    Its size is its layout's, height for width included: a QPushButton's own
    size hint knows nothing of the labels on it, and its fixed height cut off
    a description that wrapped to a second or third line."""

    def __init__(self, glyph, tone, title, text, parent=None):
        super().__init__(parent)
        self.setObjectName("startTile")
        self.setProperty("tone", tone)
        self.setCursor(Qt.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._min_height = _TILE_MIN_HEIGHT
        self.setMinimumHeight(self._min_height)
        self.setAccessibleName(title)
        self.setAccessibleDescription(text)
        self.setToolTip(text)
        row = QHBoxLayout(self)
        row.setContentsMargins(*_TILE_MARGINS)
        row.setSpacing(_TILE_GAP)
        badge = QToolButton()
        badge.setObjectName("startTileIcon")
        badge.setProperty("tone", tone)
        badge.setIcon(glyphs.icon(glyph, tone))
        badge.setIconSize(QSize(20, 20))
        badge.setFixedSize(40, 40)
        badge.setFocusPolicy(Qt.NoFocus)
        badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._badge = badge
        row.addWidget(badge, 0, Qt.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        head = QLabel(title)
        head.setObjectName("startTileTitle")
        font = head.font()
        font.setBold(True)                   # (a host's own look; else the stylesheet's)
        head.setFont(font)
        line = QLabel(text)
        line.setObjectName("startTileText")
        for label in (head, line):
            label.setWordWrap(True)          # wraps rather than being cut
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.title_label, self.text_label = head, line
        # together in the middle of a tile its row made taller
        words.addStretch(1)
        words.addWidget(head)
        words.addWidget(line)
        words.addStretch(1)
        row.addLayout(words, 1)

    def set_brief(self, brief: bool) -> None:
        """The title only (the line under it is the tooltip still), or both."""
        self.text_label.setHidden(brief)
        self._min_height = _TILE_MIN_HEIGHT_BRIEF if brief else _TILE_MIN_HEIGHT
        self.setMinimumHeight(self._min_height)
        self.updateGeometry()

    def sizeHint(self):  # noqa: N802 - Qt API
        return self.layout().totalSizeHint().expandedTo(QSize(0, self._min_height))

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        return self.layout().totalMinimumSize()

    def one_line_width(self) -> int:
        """How wide the tile must be for its title to fit on one line."""
        self.title_label.ensurePolished()           # the stylesheet's font
        left, _, right, _ = _TILE_MARGINS
        title = self.title_label.fontMetrics().horizontalAdvance(self.title_label.text())
        return (left + self._badge.width() + _TILE_GAP + title + right
                + 2 * self.title_label.margin() + 2)   # + the tile's border

    def wrapped_width(self) -> int:
        """How wide the tile must be for its title to wrap word by word."""
        self.title_label.ensurePolished()
        metrics = self.title_label.fontMetrics()
        left, _, right, _ = _TILE_MARGINS
        word = max(metrics.horizontalAdvance(w) for w in self.title_label.text().split())
        return (left + self._badge.width() + _TILE_GAP + word + right
                + 2 * self.title_label.margin() + 2)


class _Card(QFrame):
    """The card: as wide as the page lets it be, up to its maximum width (a
    stretch on either side of it centres it), and tells the page its width."""

    def __init__(self, on_width):
        super().__init__()
        self._on_width = on_width

    def sizeHint(self):  # noqa: N802 - Qt API
        hint = super().sizeHint()
        return QSize(max(hint.width(), self.maximumWidth()), hint.height())

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._on_width(event.size().width())


def _part(top=0):
    """A part of the card that shows or hides as one, with the space above it."""
    widget = QWidget()
    widget.setObjectName("startPart")        # (the card's background shows through)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, top, 0, 0)
    layout.setSpacing(0)
    return widget, layout


class NameLabel(QLabel):
    """The program's name with its icon, in the theme in force, before it: in the middle as one."""

    SIDE, _GAP = 34, 10

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("startName")
        self.setAlignment(Qt.AlignCenter)
        self.setContentsMargins(self.SIDE + self._GAP, 0, 0, 0)
        self.setMinimumHeight(self.SIDE)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        super().paintEvent(event)
        painter = QPainter(self)
        theme.app_icon(theme.current_name()).paint(painter, QRect(0, (self.height() - self.SIDE) // 2, self.SIDE, self.SIDE))
        painter.end()


class StartPage(QWidget):
    """See the module's notes. *window*: the MainWindow it drives."""

    _WIDTHS = 12

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.setObjectName("startPage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._win = window
        self.layout_name = ""                 # which of LAYOUTS shows (see _fit_page)
        self._fitting = False
        self._widths = []                     # the card's, in this turn (see _card_resized)
        self._in_turns = self._refitted = False
        self._ready = False                   # built (events can come before)
        self._sizes = {}                      # (layout, page width) -> need (see _need)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("startScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # a page too small even for the tiles scrolls; it never cuts the card
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll = scroll
        outer.addWidget(scroll, 1)
        page = QWidget()
        page.setObjectName("startBack")
        scroll.setWidget(page)
        # the card in the middle both ways: equal stretches above and below,
        # left and right
        centre = QVBoxLayout(page)
        centre.setContentsMargins(_PAGE_MARGIN, _PAGE_MARGIN, _PAGE_MARGIN, _PAGE_MARGIN)
        self._centre = centre
        self._page_margin = _PAGE_MARGIN
        centre.addStretch(1)
        # a scroll bar takes its width from the right of the page: as much
        # again on the left keeps the card in the middle of what shows
        scroll.verticalScrollBar().rangeChanged.connect(lambda *_: self._balance_scroll_bar())

        self.card = _Card(self._card_resized)
        self.card.setObjectName("startCard")
        self.card.setMaximumWidth(CARD_WIDTH)
        card = QVBoxLayout(self.card)
        card.setContentsMargins(*_CARD_MARGINS)
        card.setSpacing(0)

        # the name (hidden in the "tiles" layout)
        self.header, head = _part()
        name = NameLabel("NikShBridge")
        font = name.font()
        font.setBold(True)                   # (a host's own look; else the stylesheet's)
        font.setPointSizeF(14)
        name.setFont(font)
        head.addWidget(name, 0, Qt.AlignHCenter)
        ask = QLabel("What do you want to open?")
        ask.setObjectName("startAsk")
        ask.setAlignment(Qt.AlignCenter)
        ask.setWordWrap(True)
        head.addWidget(ask)
        head.addSpacing(_TILE_GAP)
        card.addWidget(self.header)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(_TILE_GAP)
        self._grid = grid
        self._columns = 0
        self.tiles = {}
        self._make_tiles()
        card.addLayout(grid)

        # the pinned sessions: a click opens one
        self.pins, pins = _part(top=14)
        caption = QLabel("Pinned")
        caption.setObjectName("startCaption")
        caption.setAlignment(Qt.AlignCenter)
        font = caption.font()
        font.setBold(True)
        caption.setFont(font)
        pins.addWidget(caption)
        pins.addSpacing(6)
        self._pin_grid = QGridLayout()
        self._pin_grid.setContentsMargins(0, 0, 0, 0)
        self._pin_grid.setSpacing(8)
        pins.addLayout(self._pin_grid)
        self._pinned = []
        self._pin_buttons = []
        card.addWidget(self.pins)

        # the shortcuts, as keys
        self.keys, keys = _part(top=14)
        caption = QLabel("Shortcuts")
        caption.setObjectName("startCaption")
        caption.setAlignment(Qt.AlignCenter)
        font = caption.font()
        font.setBold(True)
        caption.setFont(font)
        keys.addWidget(caption)
        keys.addSpacing(6)
        # one block as wide as its words, in the middle (see _fit_keys)
        block = self._key_block = QWidget()
        block.setObjectName("startPart")
        self._key_grid = QGridLayout(block)
        self._key_grid.setContentsMargins(0, 0, 0, 0)
        self._key_grid.setHorizontalSpacing(_KEY_GAP)
        self._key_grid.setVerticalSpacing(7)
        middle = QHBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.addStretch(1)
        middle.addWidget(block)
        middle.addStretch(1)
        keys.addLayout(middle)
        self._hints = []
        self._key_cells = []
        card.addWidget(self.keys)

        across = QHBoxLayout()
        across.addStretch(1)
        across.addWidget(self.card)          # its size hint is its widest
        across.addStretch(1)
        centre.addLayout(across)
        centre.addStretch(1)
        self._use_layout("keys")
        self._ready = True
        self.refresh()

    def _follow_actions(self, win):
        """Each tile is enabled as its action is: a host locks them by the action."""
        acts = getattr(win, "_act_kinds", {}) or {}
        self._tile_actions = {key: [acts[key]] for key in self.tiles if acts.get(key) is not None}
        joined = getattr(self, "_joined_actions", set())
        for actions in self._tile_actions.values():
            for action in actions:
                if action not in joined:
                    action.changed.connect(self._sync_tiles)
                    joined.add(action)
        self._joined_actions = joined
        self._sync_tiles()

    def _sync_tiles(self):
        for key, actions in getattr(self, "_tile_actions", {}).items():
            tile = self.tiles.get(key)
            if tile is not None and actions:
                tile.setEnabled(any(a.isEnabled() for a in actions))

    def shown_keys(self) -> list:
        """The shortcuts listed: [(keys, what they do)]."""
        return list(self._hints)

    def _fill_pins(self):
        """The pinned sessions as the window has them, three in a row."""
        pinned = self._win.pinned_sessions()[:_PINS_MOST]
        looks = [(s.get("name"), s.get("type"), s.get("icon"), where) for s, where in pinned]
        if looks == self._pinned:
            return
        self._pinned = looks
        for button in self._pin_buttons:
            button.hide()
            button.deleteLater()
        self._pin_buttons = []
        for at, (session, where) in enumerate(pinned):
            button = _Pin(session, where)
            button.clicked.connect(lambda _=False, n=session["name"]: self._win.open_session_named(n))
            self._pin_grid.addWidget(button, at // 3, at % 3)
            button.show()                    # (counted in the card's height from now on, not from the next event)
            self._pin_buttons.append(button)
        for column in range(3):
            self._pin_grid.setColumnStretch(column, 1 if column < len(pinned) else 0)
        self.pins.setHidden(not (_PARTS[self.layout_name or "keys"][3] and pinned))

    def _fill_keys(self):
        """The shortcuts as the window has them."""
        hints = self._win.shortcut_hints()
        if hints == self._hints:
            return
        self._hints = hints
        grid = self._key_grid
        self._key_cells = []
        while grid.count():
            old = grid.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for i, (keys, text) in enumerate(hints):
            cell = QWidget()
            cell.setObjectName("startPart")
            line = QHBoxLayout(cell)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            key = _Key(keys)
            line.addWidget(key, 0, Qt.AlignVCenter)
            words = QLabel(text)
            words.setObjectName("startKeyText")
            words.setWordWrap(True)
            line.addWidget(words, 1)
            grid.addWidget(cell, i // 2, i % 2)
            self._key_cells.append((cell, key, words))

    def _fit_keys(self, room):
        """The shortcuts' two columns as wide as their longest line; where that is
        more than *room*, their words wrap, the one with more to give first."""
        wide, least = [0, 0], [0, 0]
        for i, (_cell, key, words) in enumerate(self._key_cells):
            for label in (key, words):
                label.ensurePolished()           # the stylesheet's font
            before = key.sizeHint().width() + 8 + 1
            advance = words.fontMetrics().horizontalAdvance
            wide[i % 2] = max(wide[i % 2], before + advance(words.text()))
            least[i % 2] = max(least[i % 2], before + max(map(advance, words.text().split())))
        over = sum(wide) + _KEY_GAP - room
        for at in sorted((0, 1), key=lambda n: least[n] - wide[n]):
            less = max(0, min(over, wide[at] - least[at]))
            wide[at] -= less
            over -= less                     # (still some: too narrow for the shortcuts)
        for i, (cell, key, words) in enumerate(self._key_cells):
            cell.setFixedWidth(max(1, wide[i % 2]))
            # its height is that of its words where they wrap; the layouts around it ask too late for that
            own = max(1, wide[i % 2] - key.sizeHint().width() - 8)
            cell.setMinimumHeight(max(key.sizeHint().height(), words.heightForWidth(own)))
        self._key_block.setFixedWidth(max(1, sum(wide) + _KEY_GAP))

    # ---- which layout fits ------------------------------------------------
    def _use_layout(self, name):
        """Show the parts of layout *name* (see LAYOUTS), with its margins."""
        if name == self.layout_name:
            return
        self.layout_name = name
        keys, header, lines, pins = _PARTS[name]
        self.header.setHidden(not header)
        self.pins.setHidden(not (pins and self._pinned))
        self.keys.setHidden(not keys)
        for tile in self.tiles.values():
            tile.set_brief(not lines)
        self.card.setMaximumWidth(CARD_WIDTH if lines else CARD_WIDE)
        self.card.layout().setContentsMargins(*(_CARD_MARGINS if lines else _CARD_MARGINS_SMALL))
        self._page_margin = _PAGE_MARGIN if lines else _PAGE_MARGIN_SMALL
        self._balance_scroll_bar()
        self._columns = 0                    # placed again for this layout
        self.card.layout().invalidate()

    def _card_width(self, page_width):
        """How wide the card is on a page *page_width* wide (no scroll bar)."""
        return max(0, min(self.card.maximumWidth(),
                          page_width - 2 * self._page_margin))

    def _needs(self, page_width):
        """The page height the card needs at *page_width*, in the current
        layout (its tiles placed for that width); None where it cannot be that
        narrow without cutting a title."""
        width = self._card_width(page_width)
        self._fit_tiles(width)
        # every layout in the card measured anew: what was hidden or shown, a
        # label's new text, a theme's new font (the tiles' own rows, the hints')
        for part in (self.header, self.pins, self.keys):
            part.updateGeometry()
        for inner in self.card.findChildren(QLayout):
            inner.invalidate()
        layout = self.card.layout()
        layout.invalidate()
        if width < layout.totalMinimumSize().width():
            return None
        # (the card's frame is in its contents margins: counted in these)
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() \
            else layout.totalSizeHint().height()
        return height + 2 * self._page_margin

    def _need(self, name, page_width):
        """_needs for layout *name*, remembered per width: the sizes change only
        with the text or the theme (see _forget_sizes), and measuring another
        layout shows and hides parts of the card."""
        key = (name, page_width)
        if key not in self._sizes:
            if len(self._sizes) > 512:
                self._sizes.clear()
            self._use_layout(name)
            self._sizes[key] = self._needs(page_width)
        return self._sizes[key]

    def _forget_sizes(self):
        self._sizes.clear()

    def _fit_page(self):
        """The richest layout whose card fits the page without a scroll bar;
        where none does, the tiles alone (and the page scrolls)."""
        if not getattr(self, "_ready", False) or self._fitting:
            return
        self._fitting = True
        try:
            width, height = self.width(), self.height()
            chosen = LAYOUTS[-1]
            for name in LAYOUTS:
                need = self._need(name, width)
                if need is not None and need <= height:
                    chosen = name
                    break
            self._use_layout(chosen)
            self._fit_tiles(self._card_width(width))
        finally:
            self._fitting = False

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        self._refitted = False
        self._fit_page()
        super().resizeEvent(event)

    def showEvent(self, event):  # noqa: N802 - Qt API
        self._forget_sizes()             # (a theme may have changed meanwhile)
        self._fit_page()
        super().showEvent(event)

    def changeEvent(self, event):  # noqa: N802 - Qt API
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.FontChange):
            # a theme's fonts: other sizes, once its children have them too
            # (forgotten again then: a refresh may have measured in between)
            self._forget_sizes()
            self._refitted = False
            qtutil.single_shot(0, self, self._refit)

    def _refit(self):
        self._forget_sizes()
        self._fit_page()

    # ---- the tiles ----------------------------------------------------------
    def _make_tiles(self):
        """One for each kind that is offered."""
        win = self._win
        for tile in self.tiles.values():
            tile.hide()
            tile.deleteLater()
        self.tiles.clear()
        for kind in kinds.shown():
            tile = _Tile(kind.glyph, kind.tone, kind.name, kind.line)
            tile.clicked.connect(lambda _=False, k=kind.key: win.new_session(prefer_type=k) if k != "local" else win.open_local_terminal())
            self.tiles[kind.key] = tile
        self._columns = 0
        self._place_tiles(2)
        for tile in self.tiles.values():
            if tile.parentWidget() is not None:      # (else it is a window of its own for a moment; the page shows it with itself)
                tile.show()
        self._follow_actions(win)

    def _shown_tiles(self) -> tuple:
        return tuple(self.tiles.values())

    def _place_tiles(self, columns):
        """The tiles in *columns* columns, in their order."""
        if columns == self._columns:
            return
        self._columns = columns
        grid = self._grid
        for tile in self.tiles.values():
            grid.removeWidget(tile)
        for i, tile in enumerate(self.tiles.values()):
            grid.addWidget(tile, i // columns, i % columns)
        for column in range(4):
            grid.setColumnStretch(column, 1 if column < columns else 0)

    def _card_resized(self, card_width):
        """The layouts gave the card a width. Its shortcuts are fitted to it, and
        their width decides the card's again. That comes to rest after a few
        widths, or goes on with two in turn until the stack is full: after
        _WIDTHS of them only a narrower one counts, and what the page has room
        for is looked at once the layouts are done."""
        if self._fitting:                # (while a layout is chosen: widths between)
            return
        if not self._widths:
            qtutil.single_shot(0, self, self._widths_settled)
        if len(self._widths) >= self._WIDTHS and card_width >= min(self._widths):
            self._in_turns = True
            return
        self._widths.append(card_width)
        self._fit_tiles(card_width)

    def _widths_settled(self):
        in_turns, self._widths, self._in_turns = self._in_turns, [], False
        if in_turns and not self._refitted:
            self._refitted = True        # once for a change of the page
            self._refit()

    def _fit_tiles(self, card_width):
        """The card with its lines of text: two columns while the titles fit in
        half the card, word by word, else one. Without them: four across or two
        by two with the titles on one line, else two by two with the titles
        wrapped, else one column. Never a title cut."""
        margins = self.card.layout().contentsMargins()
        inner = card_width - margins.left() - margins.right() - 2 * self.card.frameWidth()
        tiles = self.tiles.values()
        wrapped = max(tile.wrapped_width() for tile in tiles)
        if self.layout_name not in _PARTS or _PARTS[self.layout_name][2]:
            options = ((2, max(wrapped, _TILE_MIN_WIDTH)),)
        else:
            line = max(tile.one_line_width() for tile in tiles)
            options = ((4, line), (2, line), (2, wrapped))
        columns = next((n for n, each in options if inner >= n * each + (n - 1) * _TILE_GAP),
                       1)
        self._place_tiles(columns)
        self._fit_keys(inner)

    def _balance_scroll_bar(self):
        """Half the scroll bar's width moved from the right margin to the left
        (the page as wide as before): the card's middle is the middle of the
        page and the bar together."""
        bar = self._scroll.verticalScrollBar()
        width = bar.sizeHint().width() if bar.maximum() > bar.minimum() else 0
        m = self._page_margin
        left, right = m + (width + 1) // 2, max(0, m - width // 2)
        margins = self._centre.contentsMargins()
        if (margins.left(), margins.top(), margins.right()) != (left, m, right):
            self._centre.setContentsMargins(left, m, right, m)

    def refresh(self):
        """Bring the kinds, the pinned sessions and the shortcuts up to date, and the layout with them."""
        shown = {k.key for k in kinds.shown()}
        if shown != set(self.tiles):
            self._make_tiles()
        self._fill_pins()
        self._fill_keys()
        self._forget_sizes()             # (another theme: other sizes)
        if self.isVisible():
            self._fit_page()

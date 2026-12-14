"""Device display screens side by side, as controllable tiles.

:class:`DisplayWall` is the (IVI) Displays tab: every display of one device.
Multi-display devices (an Android Automotive head unit's centre stack,
instrument cluster and passenger screen) get one screen tile per display. Each
tile is a full MirrorPanel locked to its display: embedded screen, typing,
screenshot and recording, plus a row of basic controls (Back, Home, Recents,
volume, power, screenshot) aimed at that display. Off Windows, where scrcpy's
window cannot be embedded, a tile shows its display with ADB screencap frames.

The tile (:class:`DisplayTile`) and the wall's machinery (:class:`TileWall`:
Start all, Stop all, one tile filling the wall, a grid that scrolls) are
shared with the Screens tab (screens_page), whose tiles belong to any
connected device.

Every display starts stopped, and only the user starts one: its own Start (or
Separate window), or Start all. Showing or hiding the tab, a rescan and a
newly found display never start a screen, so a display the user stopped stays
stopped. Start all starts the displays one after another, so the device never
has to start several scrcpy servers at once; it is the user's request, so it
carries on while the tab is hidden, and only Stop all ends it early. A display
the user starts (and maybe stops) by hand meanwhile is left to them. A display
that fails while it can't be seen is not retried (see
MirrorPanel._retries_on_hold). The tiles share one video budget: the wall as a
whole asks the device for about what one full Device Control screen does.

One screen per display: a display whose screen runs in another page (Device
Control, another Displays tab, the Screens tab) is not started a second time;
its tile says where the screen runs, with a button to go there (see
screen_registry).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QFrame, QGridLayout, QLabel, QPushButton, QScrollArea, QToolButton,
                               QVBoxLayout, QWidget)
from PySide6.QtGui import QShortcut

from . import icons
from . import screen_limit
from . import screen_registry
from .display_controls import DisplayControls
from .flowlayout import ToolbarFlowLayout
from .mirror_panel import (
    MirrorPanel,
    delete_when_released,
    display_label,
)


def best_columns(count, width, height, aspect, header=0.0) -> int:
    """How many columns show *count* screens of shape *aspect* (width / height)
    largest in a *width* x *height* area, each tile losing *header* px of
    height to its title and toolbar."""
    count = max(1, int(count))
    aspect = aspect if aspect and aspect > 0 else 16.0 / 9.0
    best, best_width = 1, -1.0
    for cols in range(1, count + 1):
        rows = math.ceil(count / cols)
        cell_w = width / cols
        cell_h = max(1.0, height / rows - header)
        shown = min(cell_w, cell_h * aspect)
        if shown > best_width + 0.5:
            best, best_width = cols, shown
    return best


def tiles_state(count, active, elsewhere=0, queued=0, waiting=0) -> str:
    """What a wall's *count* tiles are doing, for its summary: "all
    stopped", "1 running, 1 showing elsewhere, 2 more to start"…
    *waiting*: those that start once fewer screens run (screen_limit)."""
    many = count > 1
    if not active and not elsewhere:
        state = "all stopped" if many else "stopped"
    elif active >= count:
        state = "all running" if many else "running"
    elif elsewhere >= count:
        state = "all showing elsewhere" if many else "showing elsewhere"
    else:
        bits = [f"{active} running" if active else "",
                f"{elsewhere} showing elsewhere" if elsewhere else ""]
        state = ", ".join(bit for bit in bits if bit)
    if queued:
        state += f", {queued} more to start"
    if waiting:
        state += f", {waiting} waiting (at most {screen_limit.limit()} screens at once)"
    return state


def glyph(name, tone, size, icon=None) -> QToolButton:
    """An icon that only shows (no clicks), drawn in the theme's colours at
    paint time, so it follows a theme switch (a QLabel's pixmap does not)."""
    shown = QToolButton()
    shown.setObjectName("iconButton")
    shown.setIcon(icon if icon is not None else icons.icon(name, tone))
    shown.setIconSize(QSize(size, size))
    shown.setFocusPolicy(Qt.NoFocus)
    shown.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    return shown


class _ElsewhereNotice(QFrame):
    """In place of a tile's screen while another page runs it: where it runs,
    and a button that goes there."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("screenElsewhere")
        self.setMinimumHeight(120)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 16, 16, 16)
        v.setSpacing(10)
        v.addStretch(1)
        self.glyph = glyph("displays", "dim", 40)
        v.addWidget(self.glyph, 0, Qt.AlignHCenter)
        self.text = QLabel()
        self.text.setObjectName("pageTitle")
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setWordWrap(True)
        v.addWidget(self.text)
        self.hint = QLabel("A display's screen shows in one place at a time.")
        self.hint.setObjectName("mutedHint")
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)
        self.btn_go = QPushButton("Go there")
        self.btn_go.setIcon(icons.icon("external", "accent"))
        self.btn_go.setIconSize(QSize(16, 16))
        self.btn_go.setCursor(Qt.PointingHandCursor)
        self.btn_go.setToolTip("Show the page where this screen runs")
        v.addWidget(self.btn_go, 0, Qt.AlignHCenter)
        v.addStretch(1)


class DisplayTile(QFrame):
    """One display of a device: a MirrorPanel locked to that display, the
    display's key row and a Maximize button.

    The (IVI) Displays tab puts the keys in the title row, over the panel's
    own toolbar. A subclass lays the same parts out its own way
    (:meth:`_build_layout`, :meth:`_make_controls`): the Screens tab's tile
    belongs to any device. *title* names the tile (default: the display).
    """

    def __init__(self, handler, session, display, automotive, dispatcher, on_focus, parent=None,
                 *, title=None):
        super().__init__(parent)
        self.setObjectName("iviPreviewTile")
        self.handler = handler
        self.session = session
        self.display = dict(display)
        self.display_id = int(display.get("id", 0) or 0)
        self._title = title
        self._closed = False

        self.title = QLabel(self.title_text())
        self.title.setObjectName("iviPreviewTitle")
        # Maximize: this display alone fills the wall (TileWall._set_focus);
        # Restore, or Esc, returns to the grid.
        self.btn_focus = QPushButton()
        self.btn_focus.setProperty("role", "ghost")
        self.btn_focus.setCheckable(True)
        self.btn_focus.setIcon(icons.icon("maximize", "accent"))
        self.btn_focus.toggled.connect(lambda on: on_focus(self if on else None))
        self.sync_max_button()

        self.panel = MirrorPanel(
            handler, session, automotive=automotive, prefer_embed=True, dispatcher=dispatcher
        )
        self.panel.set_fixed_display(display)
        if not MirrorPanel.embeds_scrcpy():
            # Only Windows can show scrcpy's window inside the tile. Elsewhere
            # each started display opened a scrcpy window of its own outside
            # NikShBridge, so the tile draws its display from ADB screencap frames
            # (and records it on the device). Its Separate window still opens
            # scrcpy, when asked for.
            self.panel.set_screen_backend("screencap")
        # The panel's own dispatcher when the wall has none: presses are still
        # queued in order, off the UI thread.
        self.controls = self._make_controls()
        self.controls.log.connect(self.panel.log)
        # Shown instead of the screen while another page runs it.
        self.elsewhere = _ElsewhereNotice(self)
        self.elsewhere.hide()
        self.elsewhere.btn_go.clicked.connect(lambda _checked=False: self.go_to_screen())
        self.panel.screen_elsewhere.connect(lambda _holder: self.sync_elsewhere())
        self._build_layout()

    def _make_controls(self):
        """The display's key row (with a Screenshot of this display)."""
        return DisplayControls(
            self.handler,
            self.display_id,
            self.panel._dispatcher,
            on_screenshot=lambda: self.panel._take_screenshot(),
        )

    def _build_layout(self) -> None:
        """Title row (title, keys, Maximize) over the panel."""
        v = QVBoxLayout(self)
        v.setContentsMargins(1, 1, 1, 1)
        v.setSpacing(0)
        head_w = QWidget()
        head_w.setMinimumWidth(1)  # a narrow tile wraps its header, never widens the tab
        head = ToolbarFlowLayout(head_w, hspacing=8, vspacing=4)
        head.setContentsMargins(12, 8, 8, 0)
        head.addWidget(self.title)
        head.addStretch()
        head.addWidget(self.controls)
        head.addWidget(self.btn_focus)
        v.addWidget(head_w)
        v.addWidget(self.panel, 1)
        v.addWidget(self.elsewhere, 1)

    @property
    def btn_max(self):
        """The tile's Maximize / Restore button (the same widget as btn_focus)."""
        return self.btn_focus

    def title_text(self) -> str:
        return self._title or display_label(self.display)

    def set_title(self, title) -> None:
        """Name the tile *title* (None: after its display)."""
        self._title = title
        self.title.setText(self.title_text())

    def sync_max_button(self, on=None) -> None:
        """Label the button for what a click does next, checked while maximized."""
        button = self.btn_focus
        if on is None:
            on = button.isChecked()
        on = bool(on)
        if button.isChecked() != on:
            button.blockSignals(True)
            button.setChecked(on)
            button.blockSignals(False)
        button.setText("Restore" if on else "Maximize")
        button.setToolTip(
            "Restore: show every display again (Esc)" if on
            else "Maximize: show only this display, filling the tab"
        )

    def aspect(self) -> float:
        """The display's width / height: the real video once shown, else its size."""
        return self.panel.display_aspect()

    def header_height(self) -> int:
        """Height above (and below) this tile's video: its title row plus the
        panel's own toolbar. 0 until the tile has been laid out at least once.
        Without the bar of a recording: the wall's columns stay as they are
        when one tile records."""
        if self.panel.isHidden():
            return 0  # (another page runs its screen: nothing to measure)
        chrome = self.panel.chrome_height()
        if chrome <= 0 or self.panel.height() <= 0:
            return 0
        return max(0, self.height() - self.panel.height()) + max(
            0, chrome - self.panel.record_bar_height())

    def minimum_width(self) -> int:
        """The narrowest this tile shows whole at: its title, its keys and
        Maximize (each on a row of its own at worst), and the idle screen's
        text and buttons (three tiles side by side in a 718 px area cut their
        titles mid-word and their keys off)."""
        head = self.title.parentWidget()
        margins = head.layout().contentsMargins() if head is not None and head.layout() else None
        side = (margins.left() + margins.right()) if margins is not None else 20
        parts = [self.title.sizeHint().width(), self.btn_focus.sizeHint().width()]
        if self.controls is not None:
            parts.append(self.controls.sizeHint().width())
        idle = getattr(self.panel, "empty_state", None)
        screen = idle._content_size()[0] + 2 * idle._MARGIN if idle is not None else 0
        frame = self.width() - self.contentsRect().width() if self.width() else 2
        return max(max(parts) + side, screen, self.panel.minimumSizeHint().width()) + frame

    def update_display(self, display) -> None:
        """Take a fresh entry for this display from a rescan."""
        display = dict(display)
        if display == self.display:
            return
        self.display = display
        self.title.setText(self.title_text())
        # A display that changed resolution must reshape its panel too, or the
        # tile keeps the old aspect and idle frame.
        self.panel.set_fixed_display(display)

    # ---- one screen per display ----
    def screen_key(self):
        """``(device, display id)`` of this tile's screen (see screen_registry)."""
        return screen_registry.screen_key(self.handler, self.display_id)

    def runs_elsewhere(self):
        """The panel of another page that runs this display's screen, else None."""
        if self._closed:
            return None
        try:
            return screen_registry.registry().holder(self.screen_key(), exclude=self.panel)
        except RuntimeError:  # the panel is being destroyed
            return None

    def sync_elsewhere(self) -> None:
        """Show where the screen runs instead of the screen, while another
        page runs it (and this tile does not)."""
        if self._closed:
            return
        try:
            holder = None if self.panel.is_active() else self.runs_elsewhere()
            if holder is not None:
                self.panel.forget_pause()  # (the screen was started there meanwhile)
                place = screen_registry.place_name(holder, self)
                self.elsewhere.text.setText(f"Showing in {place}")
            self.elsewhere.setVisible(holder is not None)
            self.panel.setVisible(holder is None)
        except RuntimeError:  # being destroyed
            pass

    def go_to_screen(self) -> bool:
        """Bring the page that runs this display's screen into view."""
        holder = self.runs_elsewhere()
        return screen_registry.reveal(holder) if holder is not None else False

    def start_screen(self) -> bool:
        """Start this display's screen; False when it runs in another page
        (the tile says where) or already runs here."""
        if self._closed or self.panel.is_active():
            return False
        if self.runs_elsewhere() is not None:
            self.sync_elsewhere()
            return False
        self.panel.start()
        return True

    def close_tile(self) -> None:
        """Close the screen; the tile no longer follows the registry."""
        if self._closed:
            return
        self._closed = True
        self.panel.close_panel()


# (6.x name of the tile)
_DisplayTile = DisplayTile


class TileWall(QWidget):
    """Screen tiles in a grid that scrolls: Start all, Stop all, one tile
    filling the wall, and the column count that shows the screens largest
    (or a fixed number of tiles per row).

    A subclass makes the tiles (connecting each with :meth:`_wire_tile`),
    keeps them in ``self._tiles`` in order, puts ``self.scroll`` in its
    layout and words its summary in :meth:`_sync_buttons`.
    """

    log = Signal(str)

    START_GAP_MS = 500  # after one screen is up, before starting the next
    # Move on if a screen never comes up. A panel gives its own scrcpy launch
    # _STARTUP_TIMEOUT before it kills and retries it, so derive the wait from
    # that (plus a beat to report): a shorter wall timeout would start the next
    # display while the previous one is still pushing its server to the device,
    # which is exactly the contention this sequencing exists to avoid.
    START_TIMEOUT_MS = int(MirrorPanel._STARTUP_TIMEOUT * 1000) + 2000
    TILE_HEADER = 96  # fallback for a tile's title row + screen toolbar
    # (Every tile's scrcpy runs with scrcpy's own video defaults, as a screen
    # started by hand does: no bit rate is shared out between them.)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tiles = []
        self._retiring = []  # removed tiles, kept alive until their panels are done
        self._queue = []  # the tiles Start all has still to start
        self._waiting = None  # the tile Start all waits on to come up
        self._held = False  # the queue waits until fewer screens run (screen_limit)
        self._focused = None
        self._closing = False
        self._columns = 0
        self._placed = []
        self._fixed_columns = 0  # tiles per row; 0: as many as show them largest

        self.body = QWidget()
        self.body.setObjectName("displayWallBody")
        self.grid = QGridLayout(self.body)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        # 7.1.1: the tiles scroll when the tab is shorter (or narrower) than
        # they need.  Laid out directly, their two rows were the minimum height
        # of NikShBridge's whole window as soon as a head unit's tab was open
        # (about 720 px: taller than a 768 px screen leaves).
        self.scroll = QScrollArea()
        self.scroll.setObjectName("displayWallScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidget(self.body)

        self.empty = QLabel("")
        self.empty.setObjectName("emptyState")
        self.empty.setAlignment(Qt.AlignCenter)
        self.grid.addWidget(self.empty, 0, 0)

        self._next_timer = QTimer(self)
        self._next_timer.setSingleShot(True)
        self._next_timer.timeout.connect(self._start_next)
        # Checked from the event loop, once the panel has settled: a scrcpy
        # panel is briefly idle between a failed attempt and its retry.
        self._idle_check = QTimer(self)
        self._idle_check.setSingleShot(True)
        self._idle_check.timeout.connect(self._advance_past_idle_tile)
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._relayout)
        # Esc restores the grid while one display is maximized and the keyboard
        # focus is inside this tab (a screen that has the keyboard keeps Esc as
        # a device key: it takes ShortcutOverride). Maximizing moves the focus
        # here when it was elsewhere, so Esc works straight away.
        self._esc_restore = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc_restore.setContext(Qt.WidgetWithChildrenShortcut)
        self._esc_restore.setEnabled(False)
        self._esc_restore.activated.connect(self.restore_grid)
        # A screen started or stopped in another page: the tiles say where
        # their screens run, and Start all / Stop all follow.
        screen_registry.registry().changed.connect(self._on_screens_changed)
        screen_limit.room().changed.connect(self._on_room)
        screen_registry.registry().device_gone.connect(self._on_device_gone)

    # ---- tiles ----
    def _wire_tile(self, tile) -> None:
        """Follow a new tile's screen: Start all's chain, the buttons, the layout."""
        tile.panel.log.connect(self.log)
        tile.panel.screen_ready.connect(lambda t=tile: self._on_tile_ready(t))
        tile.panel.display_shape_changed.connect(self._schedule_layout)
        # a session that ends on its own also changes Start all / Stop all,
        # and a screen that ended or failed must not hold up the next one
        tile.panel.video_active_changed.connect(
            lambda on, t=tile: self._on_tile_active_changed(t, on)
        )
        tile.panel.screen_failed.connect(lambda _message: self._idle_check.start(0))
        tile.panel.pause_changed.connect(lambda _on: self._sync_buttons())

    def _remove_tile(self, tile) -> None:
        """Take a tile off the wall and close its screen.

        The tile itself is only hidden: the scrcpy window is closed on a parked
        worker thread while it is still a Win32 child of the panel's embed
        container, so destroying the widget here would pull that HWND out from
        under a live scrcpy. The tile is deleted once its panel is done with
        it (mirror_panel.delete_when_released): its screen has closed, also
        the scrcpy of a recording it made itself, and a recording still being
        stopped and pulled is saved.
        """
        if tile is self._focused:
            self._focused = None  # the others show again (the caller relayouts)
            self._esc_restore.setEnabled(False)
        if tile in self._queue:
            self._queue.remove(tile)
        if tile is self._waiting:
            # Start all was waiting on this display: go on after the usual gap
            self._waiting = None
            self._next_timer.start(self.START_GAP_MS)
        self.grid.removeWidget(tile)
        tile.hide()
        self._retiring.append(tile)
        close = getattr(tile, "close_tile", None)
        if callable(close):
            close()
        delete_when_released(tile, lambda t=tile: self._tile_retired(t))

    def _tile_retired(self, tile) -> None:
        """Its panel is done with it: the hidden tile is destroyed now (by
        delete_when_released, which calls this first)."""
        if tile in self._retiring:
            self._retiring.remove(tile)
        tile.setParent(None)

    def _sync_buttons(self) -> None:
        """Word the summary and enable Start all / Stop all (the subclass's)."""

    def _on_screens_changed(self) -> None:
        if self._closing:
            return
        try:
            for tile in self._tiles:
                tile.sync_elsewhere()
            self._sync_buttons()
        except RuntimeError:  # being destroyed
            pass

    def _startable(self, tile) -> bool:
        """Start all may start *tile*: stopped, and not running in another page."""
        return not tile.panel.is_active() and tile.runs_elsewhere() is None

    def _start_tile(self, tile) -> None:
        if tile.runs_elsewhere() is not None:
            tile.sync_elsewhere()
            return
        tile.panel.start()

    # ---- starting and stopping ----
    def showEvent(self, event):
        # Showing the tab never starts a display: only Start and Start all do.
        super().showEvent(event)
        self._set_tiles_paused(False)
        self._schedule_layout()
        if self._held:  # (in sight, they may take the place of a screen that is not)
            screen_limit.room().ask()

    def hideEvent(self, event):
        # Hiding the tab stops nothing either. Running displays keep running
        # (slower upkeep), and a Start all the user pressed carries on.
        super().hideEvent(event)
        self._set_tiles_paused(True)

    def _set_tiles_paused(self, paused) -> None:
        """Another tab is showing (or this one is again): slow down — or restore
        — each tile's re-fit and process polling. The screens keep running, so
        coming back to the tab is immediate."""
        for tile in self._tiles:
            try:
                tile.panel.set_polling_paused(paused)
            except RuntimeError:  # the tile is being destroyed
                pass

    def start_all(self) -> None:
        """Start all (the user's click): start every display that isn't
        showing yet, one after another. Nothing else starts a display.  With
        as many screens running as may (screen_limit), the rest wait until
        one of them stops, or Stop all."""
        if self._closing:
            return
        self._queue = [tile for tile in self._tiles if self._startable(tile)]
        if self._waiting is None:
            self._start_next(clicked=True)
        self._sync_buttons()

    def _on_room(self) -> None:
        """A screen ended somewhere, or more may run or be paused: the tiles
        that waited for that go on."""
        if not self._closing and self._held and self._waiting is None:
            self._start_next()

    def waiting_tiles(self) -> list:
        """The tiles that start by themselves once there is room: the rest of
        a Start all, and screens that were paused for others."""
        held = self._queue if self._held else []
        return [tile for tile in self._tiles if tile in held or tile.panel.is_paused()]

    def _state_text(self, count, active, elsewhere) -> str:
        queued = 0 if self._held else len(self._queue)
        return tiles_state(count, active, elsewhere, queued, len(self.waiting_tiles()))

    def _start_next(self, clicked=False) -> None:
        """Start the next tile of Start all.  Only the click itself, or a wall
        in sight, pauses other screens for it: two hidden walls that wait
        would otherwise take the places from each other."""
        self._next_timer.stop()
        self._waiting = None
        was_held, self._held = self._held, False
        while self._queue and not self._closing:
            tile = self._queue.pop(0)
            if tile not in self._tiles or not self._startable(tile):
                continue
            # (never a screen of this wall: hidden, Start all would pause the
            # displays it has just started to start the next ones)
            if not screen_limit.make_room(tile.panel, spare=[t.panel for t in self._tiles],
                                          may_pause=clicked or self.isVisible()):
                self._queue.insert(0, tile)
                self._held = True
                if not was_held:
                    count = len(self._queue)
                    self.log.emit(
                        f"[INFO] {count} screen{'s wait' if count != 1 else ' waits'} to start: at "
                        f"most {screen_limit.limit()} run at once (Settings › Screen)")
                break
            self._waiting = tile
            self._start_tile(tile)
            self._next_timer.start(self.START_TIMEOUT_MS)
            self._idle_check.start(0)  # a start that was refused at once
            self._sync_buttons()
            return
        self._sync_buttons()

    def _on_tile_ready(self, tile) -> None:
        self._sync_buttons()
        if tile is self._waiting:
            self._waiting = None
            self._next_timer.start(self.START_GAP_MS)

    def _on_tile_active_changed(self, tile, active) -> None:
        if active and tile is not self._waiting and tile in self._queue:
            # Started by hand while Start all waits on another display: it has
            # nothing left to do for this one, so a Stop the user presses on it
            # later is never undone by the chain.
            self._queue.remove(tile)
        self._sync_buttons()
        if not active and tile is self._waiting and not self._closing:
            self._idle_check.start(0)

    def _advance_past_idle_tile(self) -> None:
        """The screen the start chain waits for ended or failed (a screencap
        error is final within a second): start the next display after the
        usual gap instead of waiting START_TIMEOUT_MS for it."""
        tile = self._waiting
        if tile is None or self._closing:
            return
        try:
            idle = not tile.panel.is_active()
        except RuntimeError:
            idle = True
        if idle:
            self._waiting = None
            self._next_timer.start(self.START_GAP_MS)

    def stop_all(self) -> None:
        """Stop all: stop every display and drop what is left of Start all."""
        self._queue = []
        self._held = False
        self._waiting = None
        self._next_timer.stop()
        for tile in self._tiles:
            if tile.panel.is_active() or tile.panel.is_paused():
                tile.panel.stop()
        self._sync_buttons()

    def _on_device_gone(self, device) -> None:
        """A device went away: its tiles leave what is left of Start all
        (their screens end by themselves, see MirrorPanel)."""
        if self._closing:
            return
        self._queue = [tile for tile in self._queue
                       if screen_registry.device_key(tile.handler) != device]
        self._held = self._held and bool(self._queue)
        self._sync_buttons()

    def device_gone(self) -> None:
        """The device went away: what is left of Start all is dropped and the
        embedded screens end at once (MirrorPanel.device_gone)."""
        self._queue = []
        self._held = False
        self._waiting = None
        self._next_timer.stop()
        for tile in self._tiles:
            tile.panel.device_gone()
        self._sync_buttons()

    # ---- layout ----
    def fixed_columns(self) -> int:
        """Tiles per row: 0 while the wall picks the count itself."""
        return self._fixed_columns

    def set_fixed_columns(self, columns) -> None:
        """Show *columns* tiles per row (1 or more), or 0 (Auto): as many as
        show the screens largest."""
        columns = max(0, int(columns or 0))
        if columns == self._fixed_columns:
            return
        self._fixed_columns = columns
        self._columns = 0
        self._relayout()

    def maximized_tile(self):
        """The tile shown alone (Maximize), or None while the grid shows."""
        return self._focused

    def maximize_tile(self, tile) -> None:
        """Show *tile* alone, filling the wall; None restores the grid."""
        self._set_focus(tile)

    def restore_grid(self) -> None:
        self._set_focus(None)

    def _set_focus(self, tile) -> None:
        self._focused = tile if tile in self._tiles else None
        for other in self._tiles:
            other.sync_max_button(other is self._focused)
        self._esc_restore.setEnabled(self._focused is not None)
        self._columns = 0
        self._relayout()
        if self._focused is not None:
            self._focus_for_esc(self._focused)
        # re-fit embedded screens to their new tile size at once, rather than
        # on their next poll
        for shown in [self._focused] if self._focused is not None else list(self._tiles):
            QTimer.singleShot(0, shown.panel._fit)

    def _focus_for_esc(self, tile) -> None:
        """Keyboard focus outside this tab moves to the tile's Restore button
        (focus already inside, e.g. on a screen typing to the device, stays)."""
        from PySide6.QtWidgets import QApplication

        if self._closing or not self.isVisible():
            return
        focus = QApplication.focusWidget()
        if focus is not None and (focus is self or self.isAncestorOf(focus)):
            return
        tile.btn_focus.setFocus(Qt.OtherFocusReason)

    def _tile_header(self) -> int:
        """Height a tile loses to its title row and screen toolbar. Measured
        from a laid-out tile (the toolbar wraps, so it is not a fixed number);
        TILE_HEADER stands in until the first layout has happened."""
        for tile in self._tiles:
            header = tile.header_height()
            if header > 0:
                return header
        return self.TILE_HEADER

    def _schedule_layout(self, *_args) -> None:
        if not self._closing:
            self._layout_timer.start(50)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_layout()

    def _relayout(self) -> None:
        """Place the shown tiles in the column count that shows them largest
        (or the tiles per row asked for)."""
        if self._closing:
            return
        shown = [self._focused] if self._focused is not None else list(self._tiles)
        for tile in self._tiles:
            tile.setVisible(tile in shown)
        if not shown:
            return
        least = max(tile.minimum_width() for tile in shown)
        for tile in self._tiles:
            if tile.minimumWidth() != least:
                tile.setMinimumWidth(least)  # (the wall scrolls sideways below it)
        if self._fixed_columns and self._focused is None:
            cols = min(self._fixed_columns, len(shown))  # (asked for: may scroll sideways)
        else:
            aspect = sum(tile.aspect() for tile in shown) / len(shown)
            room = self.scroll.viewport()  # what shows; the body may be taller
            cols = best_columns(
                len(shown), room.width(), room.height(), aspect, self._tile_header()
            )
            gap = self.grid.horizontalSpacing()
            cols = max(1, min(cols, (room.width() + gap) // (least + gap)))
        order = [id(tile) for tile in shown]
        if cols == self._columns and order == self._placed:
            return
        self._columns, self._placed = cols, order
        for tile in self._tiles:
            self.grid.removeWidget(tile)
        for column in range(self.grid.columnCount()):
            self.grid.setColumnStretch(column, 0)
        for row in range(self.grid.rowCount()):
            self.grid.setRowStretch(row, 0)
        for index, tile in enumerate(shown):
            self.grid.addWidget(tile, index // cols, index % cols)
        for column in range(cols):
            self.grid.setColumnStretch(column, 1)
        for row in range(math.ceil(len(shown) / cols)):
            self.grid.setRowStretch(row, 1)

    # ---- teardown ----
    def close_panel(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            screen_registry.registry().changed.disconnect(self._on_screens_changed)
            screen_limit.room().changed.disconnect(self._on_room)
            screen_registry.registry().device_gone.disconnect(self._on_device_gone)
        except (RuntimeError, TypeError):
            pass
        self._esc_restore.setEnabled(False)
        self._next_timer.stop()
        self._idle_check.stop()
        self._layout_timer.stop()
        self._queue = []
        self._waiting = None
        for tile in self._tiles:
            try:
                tile.close_tile()
            except Exception:
                pass

    def shutdown_threads(self):
        """Workers that must finish before the ADB handler is disconnected."""
        threads = []
        # A removed tile is still closing its own screen: its stop worker counts.
        for tile in self._tiles + self._retiring:
            try:
                threads.extend(tile.panel.shutdown_threads())
            except RuntimeError:
                pass
        return threads


class DisplayWall(TileWall):
    """The (IVI) Displays tab: every display of the device at once."""

    rescan_requested = Signal()

    def __init__(self, handler, session, automotive=False, dispatcher=None, parent=None,
                 sdk=None):
        """*sdk* is the device's Android API level when it is known (see
        :meth:`set_sdk`)."""
        super().__init__(parent)
        self.handler = handler
        self.session = session
        self.automotive = bool(automotive)
        self._sdk = sdk
        self._dispatcher = dispatcher

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        bar_w = QWidget()
        bar_w.setObjectName("pageToolbar")
        bar_w.setAttribute(Qt.WA_StyledBackground, True)
        bar = ToolbarFlowLayout(bar_w, hspacing=8, vspacing=6)
        bar.setContentsMargins(12, 8, 12, 8)
        self.summary = QLabel("Looking for displays…")
        self.summary.setObjectName("iviPreviewTitle")
        self.summary.setToolTip(
            "Every display starts stopped: start one with its own Start, or all "
            "of them with Start all"
        )
        bar.addWidget(self.summary)
        bar.addStretch()
        self.btn_start_all = QPushButton("Start all")
        self.btn_start_all.setProperty("role", "ok")
        self.btn_start_all.setIcon(icons.icon("play", "on-accent"))
        self.btn_start_all.setToolTip("Start every stopped display, one after another")
        self.btn_start_all.clicked.connect(lambda _checked=False: self.start_all())
        self.btn_stop_all = QPushButton("Stop all")
        self.btn_stop_all.setProperty("role", "danger")
        self.btn_stop_all.setIcon(icons.icon("stop", "on-danger"))
        self.btn_stop_all.setToolTip("Stop every display's screen")
        self.btn_stop_all.clicked.connect(lambda _checked=False: self.stop_all())
        self.btn_rescan = QPushButton("Rescan")
        self.btn_rescan.setProperty("role", "ghost")
        self.btn_rescan.setIcon(icons.icon("refresh", "accent"))
        self.btn_rescan.setToolTip("Look for displays again (after a display was added or removed)")
        self.btn_rescan.clicked.connect(lambda _checked=False: self.rescan_requested.emit())
        for button in (self.btn_start_all, self.btn_stop_all, self.btn_rescan):
            bar.addWidget(button)
        lay.addWidget(bar_w)
        lay.addWidget(self.scroll, 1)

        self.empty.setText("Looking for this device's displays…")
        self._sync_buttons()

    # ---- displays ----
    def set_displays(self, displays) -> None:
        """Show these displays. A new display arrives stopped, and a display
        that is still there keeps its state: a scan never starts a screen."""
        if self._closing:
            return
        wanted = [dict(d) for d in (displays or []) if isinstance(d, dict) and "id" in d]
        wanted.sort(key=lambda d: int(d.get("id", 0) or 0))
        if not wanted and self._tiles:
            # ``list_displays`` legitimately answers with nothing (a head unit
            # that is slow to reply, or an adb hiccup during a Rescan). Dropping
            # every tile for that would kill three live screens, so keep them.
            count = len(self._tiles)
            self.summary.setText(
                f"{count} display{'s' if count != 1 else ''} — the last scan found none"
            )
            self.log.emit(
                "[WARNING] displays: that scan found none; keeping the displays already shown"
            )
            return
        new_ids = [int(d["id"]) for d in wanted]
        for tile in list(self._tiles):
            if tile.display_id not in new_ids:
                self._remove_tile(tile)
        existing = {tile.display_id: tile for tile in self._tiles}
        tiles = []
        for display in wanted:
            tile = existing.get(int(display["id"]))
            if tile is None:
                tile = DisplayTile(
                    self.handler,
                    self.session,
                    display,
                    self.automotive,
                    self._dispatcher,
                    self._set_focus,
                    self.body,
                )
                self._wire_tile(tile)
                tile.sync_elsewhere()
            else:
                tile.update_display(display)
            tiles.append(tile)
        self._tiles = tiles
        self._sync_key_displays()
        self._set_tiles_paused(not self.isVisible())
        count = len(tiles)
        if not count:
            self.summary.setText("No displays found")
            self.empty.setText("No displays found — press Rescan to look again.")
        self.empty.setVisible(not count)
        self._sync_buttons()  # (it words the summary while there are tiles)
        self._columns = 0
        self._relayout()

    def set_automotive(self, automotive) -> None:
        self.automotive = bool(automotive)
        for tile in self._tiles:
            tile.panel.set_automotive_default(self.automotive)

    def set_sdk(self, sdk) -> None:
        """The device's Android API level, once its profile has it."""
        self._sdk = sdk
        self._sync_key_displays()

    def _sync_key_displays(self) -> None:
        """Tell every tile's key row and screen how many displays there are:
        display 0's keys name it only among several (DisplayControls.set_device,
        MirrorPanel.set_device)."""
        for tile in self._tiles:
            tile.controls.set_device(len(self._tiles), self._sdk)
            tile.panel.set_device(len(self._tiles), self._sdk)

    def _sync_buttons(self) -> None:
        """Start all / Stop all follow what the tiles are actually doing, so
        neither stays enabled when it has nothing left to do, and the summary
        says how many displays run: a wall that is all stopped is idle, not
        broken."""
        if self._closing:
            return
        tiles = self._tiles
        count = len(tiles)
        active = sum(1 for tile in tiles if tile.panel.is_active())
        elsewhere = sum(
            1 for tile in tiles if not tile.panel.is_active() and tile.runs_elsewhere() is not None
        )
        self.btn_start_all.setEnabled(active + elsewhere < count)
        self.btn_stop_all.setEnabled(active > 0 or bool(self.waiting_tiles()))
        if not count:
            return  # "Looking for displays…" or "No displays found" stays
        state = self._state_text(count, active, elsewhere)
        self.summary.setText(f"{count} display{'s' if count != 1 else ''} — {state}")

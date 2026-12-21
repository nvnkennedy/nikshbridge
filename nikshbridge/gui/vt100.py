"""True VT100/ANSI terminal widget, so full-screen apps (htop, vim, top, less,
nano) render correctly. A character grid is painted with colors, reverse video,
a block cursor, mouse selection and a draggable scrollback.

The screen model (escape parsing, alternate screen, scrollback) lives in
:mod:`shellcentral.gui.termscreen` and has no Qt in it; this module is the widget:
painting, keyboard / mouse / clipboard, and the timer that drains the reader.
"""

from __future__ import annotations

import os
import re
import threading
import time
import weakref
from collections import deque

import shiboken6
from PySide6.QtCore import QEvent, QObject, QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QMenu,
                               QMessageBox, QScrollBar, QToolTip, QWidget)

from .. import paths
from .wholefile import writing
from . import settings
from . import qtutil
from .qtutil import SignalGate
from .termscreen import TermScreen, rows_text, shows
from .vtstream import TermStream

# 16-color ANSI palette (xterm-ish), on a dark background. The terminal is ALWAYS
# dark (black bg, light text) regardless of app theme, as in most terminals; a
# white terminal looked bad.
_PALETTE = {
    "black": "#1c1c1c", "red": "#e25c52", "green": "#5fd38a",
    "brown": "#d4b86a", "yellow": "#d4b86a", "blue": "#4f9bea",
    "magenta": "#c678dd", "cyan": "#56c5d0", "white": "#cfd8e3",
    "default": "#cfd8e3",
}
_BRIGHT = {
    "black": "#5c6370", "red": "#ff7a6e", "green": "#7ee2a4",
    "brown": "#ffd479", "yellow": "#ffd479", "blue": "#6fb3ff",
    "magenta": "#d79bf0", "cyan": "#74dbe6", "white": "#ffffff",
    "default": "#ffffff",
}
_BG_DEFAULT = "#0e0e10"         # the one look with ADB Central: its console's
# the 8 colours in SGR order (30-37 / 90-97), for a coloured save
_SGR_NAMES = ("black", "red", "green", "brown", "blue", "magenta", "cyan", "white")
_EIGHT = [_PALETTE[n] for n in _SGR_NAMES]
_EIGHT_BRIGHT = [_BRIGHT[n] for n in _SGR_NAMES]
_SELECTION_BG = "#264f78"

# Keyword highlighting: colour these words in OTHERWISE-plain
# output. We only ever recolour cells the server left at the default colour, so
# real ANSI colours are never overridden. Conservative word lists to avoid noise.
_HIGHLIGHTS = [
    (re.compile(r"\b(error|errors|fail|failed|failure|fatal|denied|refused|"
                r"unable|exception|panic|critical|segfault|traceback|timeout|"
                r"timed out)\b", re.I), "red"),
    (re.compile(r"\b(warning|warn|deprecated|caution)\b", re.I), "brown"),
    (re.compile(r"\b(success|successful|succeeded|passed|connected|enabled|"
                r"completed|online|active|listening|started|running|ready)\b",
                re.I), "green"),
]

# what the right-click menu can send, for keyboards and remote desktops that keep a key for themselves
SEND_KEYS = (("Ctrl+C  (stop)", b"\x03"), ("Ctrl+D  (end of input)", b"\x04"), ("Ctrl+Z  (pause)", b"\x1a"), ("Ctrl+\\  (quit)", b"\x1c"),
             ("Ctrl+L  (redraw)", b"\x0c"), ("Esc", b"\x1b"), ("Tab", b"\t"), ("Up", b"\x1b[A"), ("Down", b"\x1b[B"),
             ("Home", b"\x1b[H"), ("End", b"\x1b[F"), ("Page Up", b"\x1b[5~"), ("Page Down", b"\x1b[6~"), ("F10", b"\x1b[21~"), ("F12", b"\x1b[24~"))

# The disk capture of a session never holds more than this (a week-long
# `slog2info -w` must not fill the disk). It is written in parts and the oldest
# part is dropped when a new one starts, so it always has the LATEST output —
# it used to stop at the limit, and Save then missed everything after it.
_CAPTURE_LIMIT = 256 * 1024 * 1024
# Copy all copies a history up to this size at once; above it, it asks
_COPY_ALL_MAX = 20 * 1024 * 1024
_CAPTURE_PARTS = 4
# capture files untouched this long are a crashed session's: swept at the next
# start. A live terminal touches its parts far more often than that.
_CAPTURE_MAX_AGE = 86400
_CAPTURE_TOUCH_MS = 3600 * 1000
# the capture names ("term-<pid>-<id>") of this process's terminals that are
# open: the sweep leaves their parts alone, and removes what closed ones left
_LIVE_CAPTURES: set = set()

# Monospaced families to fall back on, in order: for glyphs the chosen font
# lacks, and in its place when it is not monospaced at all.
_MONO_FALLBACK = ("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New")
# Characters a proportional font draws at very different widths and a terminal
# font at one: if they do not all advance alike, the font cannot sit on the
# cell grid. ("M" * 64 against 64 "M"s, the check this replaces, held for a
# proportional font too: the text then came out narrower than the grid, and the
# cursor stood far to the right of where the typing was.)
_WIDTH_PROBE = "iIl.:|1MWm@#_ 0"


def _monospaced(fm: QFontMetrics) -> bool:
    return len({fm.horizontalAdvance(c) for c in _WIDTH_PROBE}) == 1


def _terminal_font(families, size: int) -> QFont:
    font = QFont(families[0], size)
    # crisp rendering: monospace hint, antialiasing, and a fallback chain for
    # glyphs the first family does not have
    font.setStyleHint(QFont.Monospace, QFont.PreferAntialias)
    try:
        font.setFamilies(list(families))
    except Exception:
        pass
    font.setFixedPitch(True)
    font.setHintingPreference(QFont.PreferFullHinting)
    # Qt 6 lays text out in fractional pixels: Cascadia Mono 11 pt advances
    # 8.78 px at 96 dpi. A whole number of pixels per cell keeps every run of
    # text on the cell grid (and drawn in one call): the difference goes in as
    # letter spacing.
    advance = QFontMetricsF(font).horizontalAdvance("M")
    whole = max(1, round(advance))
    if abs(whole - advance) > 0.001:
        font.setLetterSpacing(QFont.AbsoluteSpacing, whole - advance)
    return font


def terminal_font(family: str, size: int) -> QFont:
    """The font a terminal draws with for the *family* chosen in Settings: that
    one if it is monospaced, else (a proportional font, or one this machine
    does not have) the first monospaced fallback. Text in a proportional font
    cannot keep to the cell grid the cursor and the program's cursor moves use."""
    family = (family or "").strip() or _MONO_FALLBACK[0]
    font = _terminal_font([family] + [f for f in _MONO_FALLBACK if f != family], size)
    if not _monospaced(QFontMetrics(font)):
        font = _terminal_font(list(_MONO_FALLBACK), size)
    return font


_MODIFIER_KEYS = (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta,
                  Qt.Key_AltGr, Qt.Key_CapsLock, Qt.Key_NumLock, Qt.Key_ScrollLock)
# xterm key encodings: cursor keys end in a letter, the editing keypad and
# F5..F12 are "CSI n ~", F1..F4 are SS3 letters.
_CURSOR_KEYS = {Qt.Key_Up: "A", Qt.Key_Down: "B", Qt.Key_Right: "C", Qt.Key_Left: "D",
                Qt.Key_Home: "H", Qt.Key_End: "F"}
_TILDE_KEYS = {Qt.Key_Insert: 2, Qt.Key_Delete: 3, Qt.Key_PageUp: 5,
               Qt.Key_PageDown: 6, Qt.Key_F5: 15, Qt.Key_F6: 17, Qt.Key_F7: 18,
               Qt.Key_F8: 19, Qt.Key_F9: 20, Qt.Key_F10: 21, Qt.Key_F11: 23,
               Qt.Key_F12: 24}
_F1_F4 = {Qt.Key_F1: "P", Qt.Key_F2: "Q", Qt.Key_F3: "R", Qt.Key_F4: "S"}
# Ctrl + these punctuation keys produce the remaining C0 control codes
_CTRL_PUNCT = {Qt.Key_Space: 0, Qt.Key_At: 0, Qt.Key_2: 0, Qt.Key_BracketLeft: 27,
               Qt.Key_Backslash: 28, Qt.Key_BracketRight: 29,
               Qt.Key_AsciiCircum: 30, Qt.Key_6: 30, Qt.Key_Underscore: 31,
               Qt.Key_Minus: 31, Qt.Key_Slash: 31}


MIN_FONT_SIZE, MAX_FONT_SIZE = 7, 28     # what Settings take


class _Pump(QObject):
    """Drains the readers of EVERY terminal in the process from one timer.

    Each terminal used to have its own timer and its own 12 ms budget, so four
    flooding tabs in split view took ~50 ms of every 33 ms frame and the window
    stopped responding. Here one budget per tick is shared: terminals are fed a
    slice at a time, round-robin (starting with a different one each tick, so
    none is starved), until their backlogs are empty or the budget is spent."""

    # ms between ticks; with a backlog the next one comes as soon as what the window has to do in between is done
    _PACE, _HURRY = 33, 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self._terms: list = []           # weak references: a deleted tab drops out
        self._views: list = []           # (weak) others that follow the text size
        self._turn = self._undrawn = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        # a zoom is written to the settings once the wheel has stopped
        self._size = None
        self._save_size = QTimer(self)
        self._save_size.setSingleShot(True)
        self._save_size.setInterval(600)
        self._save_size.timeout.connect(self._store_size)
        settings.add_listener(_on_settings_changed)

    # ---- one text size for every terminal
    def set_size(self, size: int) -> None:
        for term in self._live():
            term.set_font_size(size)
        self._views = [ref for ref in self._views
                       if ref() is not None and shiboken6.isValid(ref())]
        for ref in self._views:
            ref().set_font_size(size)

    def follow(self, view) -> None:
        self._views.append(weakref.ref(view))

    def zoom(self, size: int) -> None:
        """The user changed the size in a terminal: all take it, and it is kept
        (Settings › Terminal font size)."""
        self._size = max(MIN_FONT_SIZE, min(int(size), MAX_FONT_SIZE))
        self.set_size(self._size)
        self._save_size.start()

    def _store_size(self) -> None:
        size, self._size = self._size, None
        if size is not None:
            settings.save({"term_font_size": size})

    def add(self, term) -> None:
        self._terms.append(weakref.ref(term))
        if not self._timer.isActive():
            self._timer.start(self._PACE)

    def remove(self, term) -> None:
        self._terms = [ref for ref in self._terms if ref() not in (None, term)]
        if not self._terms:
            self._timer.stop()

    def _live(self) -> list:
        live = []
        for ref in self._terms:
            term = ref()
            if term is not None and shiboken6.isValid(term):
                live.append(term)
        if len(live) != len(self._terms):
            self._terms = [weakref.ref(term) for term in live]
        return live

    def _tick(self) -> None:
        terms = self._live()
        if not terms:
            self._timer.stop()
            return
        self._turn = (self._turn + 1) % len(terms)
        terms = terms[self._turn:] + terms[:self._turn]
        deadline = time.perf_counter() + Vt100Terminal._TICK_BUDGET
        busy, out_of_time = terms, False
        while busy and not out_of_time:
            more = []
            for term in busy:
                try:
                    if term._feed_slice():
                        more.append(term)
                except Exception:        # one broken tab must not stall the rest
                    pass
                if time.perf_counter() > deadline:
                    out_of_time = True
                    break
            busy = more
        pace = self._HURRY if out_of_time else self._PACE
        if self._timer.interval() != pace:
            self._timer.setInterval(pace)
        # in a flood every third screenful is drawn: more than that nobody sees, and drawing takes as long as reading
        self._undrawn = (self._undrawn + 1) % 3 if out_of_time else 0
        if self._undrawn:
            return
        for term in terms:
            try:
                term._after_feed()
            except Exception:            # e.g. deleted while we were feeding
                pass


_PUMP = None


def _on_settings_changed(keys) -> None:
    """The size was set in Settings, or by a host program."""
    if "term_font_size" not in keys or _PUMP is None or not shiboken6.isValid(_PUMP):
        return
    if QThread.currentThread() == _PUMP.thread():
        _PUMP.set_size(settings.term_font_size())


def _pump() -> _Pump:
    global _PUMP
    if _PUMP is None or not shiboken6.isValid(_PUMP):
        # owned by the application, so it lives exactly as long as the event loop
        _PUMP = _Pump(QApplication.instance())
    return _PUMP


def follow_text_size(view) -> None:
    """*view*'s ``set_font_size(size)`` is called with every change of the
    terminals' one text size (a zoom in any of them, Settings, a host)."""
    _pump().follow(view)


# what this terminal does itself, as the start page names the keys
RECONNECT_KEYS = "Shift+R"       # at a closed session (see keyPressEvent)
TEXT_SIZE_KEYS = "Ctrl+Wheel"    # see zoom_by_wheel


def zoom_by_wheel(event, size: int) -> bool:
    """Ctrl+wheel over text of *size*: every terminal zooms. False: the event
    is no zoom."""
    dy = event.angleDelta().y()
    if not dy or not event.modifiers() & Qt.ControlModifier:
        return False
    _pump().zoom(size + (1 if dy > 0 else -1))
    return True


def zoom_by_key(event, size: int) -> bool:
    """Ctrl+Plus, Ctrl+Minus and Ctrl+0 (the default size) in text of *size*:
    every terminal zooms. False: the event is no zoom."""
    key, mods = event.key(), event.modifiers()
    if not mods & Qt.ControlModifier or mods & Qt.AltModifier:    # (AltGr is Ctrl+Alt)
        return False
    shift = bool(mods & Qt.ShiftModifier)
    # Ctrl+Plus is Ctrl+Shift+= on some keyboards
    if key == Qt.Key_Plus or (key == Qt.Key_Equal and not shift):
        _pump().zoom(size + 1)
    elif key == Qt.Key_Minus and not shift:
        _pump().zoom(size - 1)
    elif key == Qt.Key_0 and not shift:
        _pump().zoom(settings.DEFAULTS["term_font_size"])
    else:
        return False
    return True


class Vt100Terminal(QWidget):
    """Renders a terminal screen; forwards keystrokes via ``send_fn(bytes)``.
    Emits ``resized(cols, rows)`` so the caller can resize the remote PTY."""

    resized = Signal(int, int)
    # following the newest line (or scrolled up), and the lines that came since it stopped: for the Latest button (see latest.py;
    # one signal for it, as Shell Central 1.6.0 has it)
    following_changed = Signal(bool, int)
    _saved = Signal(str, str)           # path, error ("" = ok); from the save worker
    _copied = Signal(str, str, str)     # text, error ("" = ok), "all"/"tail"; Copy all

    # seconds of escape-sequence parsing allowed per timer tick, for ALL the
    # terminals together (see _Pump): the backlogs are fed in slices until this
    # is used up, so a flood can never hold the GUI thread for more than a
    # frame. The budget is checked between slices, so a slice is small: a flood
    # of short lines costs ~13 us a line, i.e. ~7 ms for 2 KB of them.
    _TICK_BUDGET = 0.012
    _SLICE = 2048

    def __init__(self, send_fn, cols=120, rows=34, parent=None):
        super().__init__(parent)
        self._send = send_fn
        from .prompt_line import PromptLine
        self._prompt_line = PromptLine(lambda: self.screen)
        self.on_interrupt = None        # optional hook called on Ctrl-C (flush)
        # optional filter(data, feed) for the program's output (not our own
        # notices): it calls feed(bytes) with what is shown (see tab_completion)
        self.feed_filter = None
        self.on_reconnect = None        # optional hook for Shift+R when disconnected
        self.save_base = None           # callable: the name a saved copy is offered under
        self.reconnect_armed = False    # when True, Shift+R / Ctrl+R reconnect
        self.cols, self.rows = cols, rows
        try:
            scrollback = int(settings.get("term_scrollback") or 10000)
        except (TypeError, ValueError):
            scrollback = 10000
        # In-widget scrollback is memory-bound (a cell grid costs ~16 KB/line), so
        # it's capped — the session is also teed to disk (see _open_capture) for
        # "Save all output".
        scrollback = max(2000, min(scrollback, 50000))
        self.screen = TermScreen(cols, rows, history=scrollback, reply=self._reply)
        self.stream = TermStream(self.screen)
        self._new_lines = 0             # lines scrolled in while not following
        self._told = (True, 0)          # what following_changed said last
        self._following = True          # auto-stick to the bottom (live tail)
        self._cap_fh = None             # disk tee of everything printed
        self._cap_path = None           # the part being written
        self._cap_parts: list = []      # every part kept, oldest first
        self._cap_stale: list = []      # dropped parts Windows would not delete yet
        self._cap_trimmed = False       # True once the oldest output was dropped
        self._cap_bytes = 0             # bytes in the part being written
        self._cap_timer = None          # keeps the parts' mtimes fresh
        self._open_capture()

        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.IBeamCursor)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_InputMethodEnabled, True)
        self._composing = ""            # what an input method (Japanese, Chinese, a dead key) has not finished yet
        self._font_family = settings.get("term_font") or "Cascadia Mono"
        self._font_size = settings.term_font_size()
        highlight = settings.get("highlight_keywords")
        self._highlight = True if highlight is None else bool(highlight)
        self._bg = QColor(_BG_DEFAULT)
        self._sel_bg = QColor(_SELECTION_BG)
        self._colors: dict = {}         # (name, bright) -> QColor
        self._styles: dict = {}         # (cell style, highlight) -> (fg, bg|None, font key)
        self._fonts: dict = {}          # (italic, underline, strike) -> QFont
        self._hl_cache: dict = {}       # row text -> per-column colours | None
        self._apply_font()

        # drain the reader buffer + repaint at ~30fps — from the one timer all
        # terminals share, so they share one time budget too
        self._pull = None
        self._dropped = None
        # what comes after the current source: notices (bytes), the next
        # source ((pull, dropped)) and calls — see notice() / set_source() /
        # after_output()
        self._queued: deque = deque()
        _pump().add(self)

        # resize is DEBOUNCED. Maximise / split / dragging a divider fires a STORM
        # of resize events; applying each one (screen resize + a remote SIGWINCH)
        # mangled the buffer and left the prompt missing until you pressed Enter.
        # We coalesce them into ONE clean resize once the size settles.
        self._pending_size = None
        self._resize_timer = QTimer(self); self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._apply_resize)

        # a real, draggable vertical scrollbar so you can scroll the WHOLE session.
        # The screen always stays at the live bottom; _view_offset = how many lines
        # we're scrolled UP from it, and we paint a window into the scrollback +
        # the live buffer (see _visible_rows).
        self._view_offset = 0           # 0 = live tail; >0 = scrolled back
        self._prev_pushed = 0           # scrollback lines ever pushed, last tick
        # the cursor as last painted: (x, y, hidden). A move along its row (Left
        # arrow, a shell putting it back after completing a word, CR) or a show /
        # hide changes no text, and used to repaint nothing: the cursor stayed
        # drawn where it had been.
        self._last_cursor = (0, 0, False)
        # the cursor blinks while the terminal has the keyboard, at the system's
        # caret rate (none if the system says so); typing or output shows it
        # solid again at once
        self._blink_on = True
        self._blink = QTimer(self)
        self._blink.timeout.connect(self._toggle_blink)
        self._sb_w = 13
        self._sb = QScrollBar(Qt.Vertical, self)
        self._sb.setStyleSheet(
            "QScrollBar:vertical{background:#0c0c0c;width:13px;margin:0;}"
            "QScrollBar::handle:vertical{background:#3a3f47;border-radius:6px;"
            "min-height:28px;}"
            "QScrollBar::handle:vertical:hover{background:#525a66;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{"
            "background:transparent;}")
        self._sb.valueChanged.connect(self._on_scrollbar)

        # mouse selection: (anchor, point), each (row id, column). A row id counts
        # from the first line of the session, so it stays valid while output
        # scrolls (see _row_base).
        self._sel = None
        self._selecting = False
        self._anchor = (0, 0)
        self._saved.connect(self._on_saved)
        # the save runs on a thread that can finish after this widget is deleted
        self._saved_gate = SignalGate(self._saved)
        self._copied.connect(self._on_copied)
        self._copied_gate = SignalGate(self._copied)
        self.copied_lines = None         # what the last Copy all put on the clipboard

    # ---- wiring -----------------------------------------------------------
    def set_source(self, pull_fn, dropped_fn=None):
        """Provide a callable(maxn) -> bytes that the timer drains each tick, and
        optionally one returning how many bytes the reader had to discard since
        it was last asked (so the gap is shown instead of silently skipped).

        What a previous source still holds — the end of a connection that just
        closed — is shown first: it takes over once that one is empty."""
        if self._pull is not None and pull_fn is not None:
            self._queued.append((pull_fn, dropped_fn))
            self._tick()
        else:
            self._take_source(pull_fn, dropped_fn)
            self._queued.clear()

    def _take_source(self, pull_fn, dropped_fn):
        """What *pull_fn* gives comes from another shell than before: a full-screen program the last one left behind, its modes and half a
        sequence go."""
        self._take_aside()
        if self._had_source:
            self.stream.reset()
            self.screen.new_program()
        self._had_source = self._had_source or pull_fn is not None
        self._pull, self._dropped = pull_fn, dropped_fn

    _had_source = False

    def _take_aside(self):
        """Output that came too fast to be drawn, or was not drawn any more after Ctrl+C: Save output and Copy all have it."""
        take = getattr(getattr(self._dropped, "__self__", None), "take_aside", None)
        if take is not None:
            data = take()
            if data:
                self._capture(data)

    def notice(self, data, line: bool = False):
        """Show a message of our own (connection lost, the shell ended …) AFTER
        the output the reader has received but the screen not shown yet. Fed
        directly, it landed above the last lines of the session — or, with a
        reconnect replacing the reader, they were never shown at all.
        ``line``: *data* is a line of its own; it starts a new line only where
        the cursor is not at the start of one (two in a row, no empty line)."""
        data = data if isinstance(data, bytes) else data.encode("utf-8")
        if line:
            self.after_output(
                lambda: self.feed(data if self._at_line_start() else b"\r\n" + data))
            return
        if self._pull is None and not self._queued:
            # a size still settling applies now: what is written at the old width
            # loses the ends of its lines when the terminal gets narrower
            if self._resize_timer.isActive():
                self._resize_timer.stop()
                self._apply_resize()
            self.feed(data)
            return
        self._queued.append(data)
        self._tick()

    def _at_line_start(self) -> bool:
        try:
            return self.screen.cursor.x == 0
        except Exception:
            return False

    def after_output(self, fn):
        """Run ``fn()`` (on the GUI thread) once the output received so far,
        and the notices before it, are shown — in order with them."""
        if self._pull is None and not self._queued:
            fn()
            return
        self._queued.append(fn)
        self._tick()

    def _reply(self, text: str):
        """The screen answering a query from the program (cursor position …)."""
        if self._send:
            try:
                self._send(text.encode("utf-8"))
            except Exception:
                pass

    # ---- font ---------------------------------------------------------------
    def _apply_font(self):
        # NB: store as _font, not `font` — `self.font` would shadow QWidget.font().
        self._font = terminal_font(self._font_family, self._font_size)
        fm = QFontMetrics(self._font)
        self.cw = max(1, fm.horizontalAdvance("M"))
        self.ch = fm.height()
        self._ascent = fm.ascent()
        # A whole run of text is drawn in one call only if the font advances cw
        # pixels for every character; otherwise the run would drift off the cell
        # grid (and away from the cursor), so it is drawn one cell at a time.
        self._batch = (_monospaced(fm)
                       and fm.horizontalAdvance("M" * 64) == 64 * self.cw)
        self._fonts.clear()

    def _font_for(self, key):
        font = self._fonts.get(key)
        if font is None:
            font = QFont(self._font)
            italic, underline, strike = key
            font.setItalic(italic); font.setUnderline(underline)
            font.setStrikeOut(strike)
            self._fonts[key] = font
        return font

    def set_font_size(self, size: int):
        """Draw this terminal at *size*: re-measure the cell and re-fit the grid.
        (The user's zoom is :meth:`_Pump.zoom`: it reaches every terminal.)"""
        size = max(6, min(int(size), 40))
        if size == self._font_size:
            return
        self._font_size = size
        self._apply_font()
        self._request_resize()
        self.update()

    # ---- full-session capture to disk (bounded; never grows RAM) ----
    def _open_capture(self):
        try:
            capdir = paths.state_path("captures")
            os.makedirs(capdir, exist_ok=True)
            # best-effort sweep of stale captures so they don't pile up. Never
            # a live terminal's of this process: a part of a live session is not
            # written any more once the next one starts, and a long session's
            # older parts were deleted under it (Save then left them out
            # unsaid). What a closed terminal of this process left (a Save was
            # reading it, and Windows does not delete an open file) goes now;
            # another process's after a day (its terminals keep theirs fresh).
            now = time.time()
            ours = f"term-{os.getpid()}-"
            live = tuple(name + "." for name in _LIVE_CAPTURES)
            for f in os.listdir(capdir):
                p = os.path.join(capdir, f)
                try:
                    if not f.startswith("term-") or (live and f.startswith(live)):
                        continue
                    if (f.startswith(ours)
                            or now - os.path.getmtime(p) > _CAPTURE_MAX_AGE):
                        os.remove(p)
                except Exception:
                    pass
            name = f"term-{os.getpid()}-{id(self)}"
            self._cap_base = os.path.join(capdir, name)
            _LIVE_CAPTURES.add(name)
            self._cap_serial = 0
            self._next_capture_part()
            self._cap_timer = QTimer(self)
            self._cap_timer.timeout.connect(self._keep_capture_fresh)
            self._cap_timer.start(_CAPTURE_TOUCH_MS)
        except Exception:
            self._cap_fh = None

    def _keep_capture_fresh(self):
        """Touch the parts kept, so another NikShBridge process's sweep (by age)
        leaves them alone however long the session runs or sits quiet."""
        for path in self._cap_parts:
            try:
                os.utime(path, None)
            except OSError:
                pass

    def _next_capture_part(self):
        """Start a new part of the capture; drop the oldest beyond the limit."""
        path = f"{self._cap_base}.{self._cap_serial}.log"
        self._cap_serial += 1
        self._cap_fh = open(path, "wb")
        self._cap_path = path
        self._cap_parts.append(path)
        self._cap_bytes = 0
        while len(self._cap_parts) > _CAPTURE_PARTS:
            self._cap_stale.append(self._cap_parts.pop(0))
            self._cap_trimmed = (self.keeps or _CAPTURE_LIMIT) // (1024 * 1024) or 1
        self._remove_stale_parts()

    def _remove_stale_parts(self):
        # a save may still be reading one (Windows will not delete an open
        # file): it is tried again at the next part and at cleanup
        for path in list(self._cap_stale):
            try:
                if os.path.exists(path):
                    os.remove(path)
                self._cap_stale.remove(path)
            except OSError:
                pass

    keeps = None                         # bytes kept for Save output; None: _CAPTURE_LIMIT

    def _capture(self, data: bytes):
        fh = self._cap_fh
        if fh is None:
            return
        try:
            if self._cap_bytes and (self._cap_bytes + len(data)
                                    > (self.keeps or _CAPTURE_LIMIT) // _CAPTURE_PARTS):
                fh.close()
                self._cap_fh = None
                self._next_capture_part()
                fh = self._cap_fh
            fh.write(data)
            self._cap_bytes += len(data)
        except Exception:
            pass

    # ---- feeding ------------------------------------------------------------
    def user_sent(self, data: bytes) -> None:
        """What the user typed goes to the shell (see prompt_line)."""
        if self._prompt_line is not None:
            self._prompt_line.user_sent(data)

    def _feed(self, data: bytes):
        if self._prompt_line is None:
            self._show_bytes(data)
        else:
            self._prompt_line.feed(data, self._show_bytes)

    def _show_bytes(self, data: bytes):
        # if we're tailing, keep the view pinned to the live bottom
        if self._following:
            self._view_offset = 0
        try:
            self.stream.feed(data)
        except Exception:
            pass
        self._capture(data)

    def feed(self, data):
        self._feed(data if isinstance(data, bytes) else data.encode())
        self._refresh()

    def feed_output(self, data: bytes) -> None:
        """The program's output as the pump feeds it: through ``feed_filter``
        (the Tab list's), then onto the screen."""
        if self.feed_filter is not None:
            self.feed_filter(data, self._feed)
        else:
            self._feed(data)
        self._refresh()

    def _feed_slice(self) -> bool:
        """Feed one slice of the reader's backlog (called by the pump). True if
        there is probably more. Once the source is empty, what was queued
        after it follows: notices, then the next source."""
        while True:
            data = b""
            pull = self._pull
            if pull is not None:
                self._take_aside()
                try:
                    data = pull(self._SLICE)
                except Exception:        # the reader is gone
                    data = b""
            if data:
                if self.feed_filter is not None:
                    self.feed_filter(data, self._feed)
                else:
                    self._feed(data)
                return len(data) >= self._SLICE
            if not self._queued:
                return False
            item = self._queued.popleft()
            if type(item) is bytes:
                self._feed(item)
            elif type(item) is tuple:
                self._take_source(*item)
            else:                        # after_output()
                try:
                    item()
                except Exception:
                    pass

    def _after_feed(self):
        """End of a pump tick: show a gap the reader reported, then repaint."""
        if self._pull is not None and self._dropped is not None:
            try:
                lost = self._dropped()
            except Exception:
                lost = 0
            if lost:
                self._feed(("\r\n\x1b[33m[… %d KB of output skipped: it arrived "
                            "faster than a terminal can show; Save output has it …]\x1b[0m\r\n"
                            % max(1, lost // 1024)).encode("utf-8"))
        self._refresh()

    def _tick(self):
        """Drain this terminal on its own (the pump does all of them at once)."""
        deadline = time.perf_counter() + self._TICK_BUDGET
        while self._feed_slice() and time.perf_counter() < deadline:
            pass
        self._after_feed()

    def _refresh(self):
        """Repaint what changed since the last call (and nothing if nothing did)."""
        screen = self.screen
        history = screen.history
        # while scrolled up, keep the view anchored to its content as new lines
        # scroll off the top (so the page doesn't drift under you). Counting lines
        # ever pushed, not the list's length, keeps this right once the scrollback
        # is full and old lines are being trimmed.
        pushed = history.pushed
        if not self._following and pushed > self._prev_pushed:
            self._view_offset = min(len(history.top),
                                    self._view_offset + (pushed - self._prev_pushed))
            self._new_lines += pushed - self._prev_pushed
        scrolled = pushed != self._prev_pushed
        self._prev_pushed = pushed
        self._update_scrollbar()
        self._tell_following()          # (the lines that came while scrolled up: Latest counts them)
        dirty = screen.dirty
        cur = screen.cursor
        cursor = (cur.x, cur.y, bool(cur.hidden))
        last = self._last_cursor
        if not dirty and cursor == last and not scrolled:
            return
        self._restart_blink()            # solid while the screen changes
        if (scrolled or self._view_offset or self._sel is not None
                or len(dirty) > self.rows // 2):
            self.update()
        else:
            # typing / a status line: repaint only the rows that changed, and
            # the rows the cursor left and is on now
            width = self.width() - self._sb_w
            for y in set(dirty) | {cursor[1], last[1]}:
                self.update(QRect(0, y * self.ch, width, self.ch))
        dirty.clear()
        self._last_cursor = cursor

    # ---- cursor blink ----
    @staticmethod
    def _blink_interval() -> int:
        """Half the system's caret flash cycle in ms; 0: the caret does not blink."""
        flash = QApplication.cursorFlashTime()
        return flash // 2 if flash > 0 else 0

    def _cursor_cell(self) -> QRect:
        cur = self.screen.cursor
        return QRect(min(cur.x, self.cols - 1) * self.cw, cur.y * self.ch,
                     self.cw, self.ch)

    def _restart_blink(self):
        """Show the cursor now and blink it from here (while focused)."""
        if not self._blink_on:
            self._blink_on = True
            self.update(self._cursor_cell())
        interval = self._blink_interval()
        if interval and self.hasFocus() and self.isVisible():
            self._blink.start(interval)
        else:
            self._blink.stop()

    def _toggle_blink(self):
        if not (self.hasFocus() and self.isVisible()):
            self._blink.stop()
            self._blink_on = True
        else:
            self._blink_on = not self._blink_on
        self.update(self._cursor_cell())

    # ---- scrollback ----
    def _update_scrollbar(self):
        """Keep the scrollbar's range/value in sync with the scrollback. 0 = top
        (oldest), maximum = bottom (live)."""
        sb = self._sb
        total = len(self.screen.history.top)
        if (sb.maximum() != total or sb.pageStep() != max(1, self.rows)
                or sb.value() != total - self._view_offset):
            sb.blockSignals(True)
            sb.setRange(0, total)
            sb.setPageStep(max(1, self.rows))
            sb.setSingleStep(1)
            sb.setValue(total - self._view_offset)
            sb.blockSignals(False)

    def _on_scrollbar(self, value):
        total = len(self.screen.history.top)
        self._view_offset = max(0, total - value)
        self._following = (self._view_offset == 0)
        self.update()

    def scroll_to_bottom(self):
        """Return the view to the live tail (after the user scrolled up)."""
        self._view_offset = 0
        self._following = True
        self._update_scrollbar()
        self.update()

    @property
    def _following(self) -> bool:
        """The view stays at the latest output as it comes; else it stays where it is (scrolled back, or Follow output off)."""
        return self._follows

    @_following.setter
    def _following(self, on) -> None:
        self._follows = bool(on)
        self._tell_following()

    def following_state(self):
        """(following the newest line, lines scrolled in since it stopped)."""
        return self._following, (0 if self._following else self._new_lines)

    def _tell_following(self):
        if self._following:
            self._new_lines = 0
        state = self.following_state()
        if state != self._told:
            self._told = state
            self.following_changed.emit(*state)

    def follow_output(self, on: bool) -> None:
        """Follow output, a row's toggle. On: the view goes to the end and stays at the latest output as it comes. Off: it stays where
        it is while a command runs, to read back. Scrolling back turns it off too; scrolling to the end, or typing, on again."""
        if on:
            self.scroll_to_bottom()
        elif self._following:
            # (in a flood the pump draws every third tick only: what came since is counted here first, or the view would be moved
            # back by it as well, at the next refresh)
            self._refresh()
            self._following = False
            self.update()

    def _scroll_lines(self, delta):
        """Scroll by `delta` lines (+ = up/older, - = down/newer)."""
        total = len(self.screen.history.top)
        self._view_offset = max(0, min(total, self._view_offset + delta))
        self._following = (self._view_offset == 0)
        self._update_scrollbar()
        self.update()

    # ---- input methods ----
    def inputMethodEvent(self, event):  # noqa: N802 - Qt API
        self._composing = event.preeditString()
        text = event.commitString()
        if text and self._send:
            if not self._following:
                self.scroll_to_bottom()
            self.clear_selection()
            self.user_sent(text.encode("utf-8"))
            self._send(text.encode("utf-8"))
        self.update()
        event.accept()

    def _answer_input_method(self, event) -> None:
        """Windows (an input method) asks where the cursor is, as a terminal takes the keyboard. Answered here, in the event: as a value
        handed back by inputMethodQuery(), a question left without an answer ended the whole program."""
        cursor = self.screen.cursor
        answers = ((Qt.ImEnabled, True), (Qt.ImHints, int((Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase).value)), (Qt.ImFont, self._font),
                   (Qt.ImCursorRectangle, QRect(cursor.x * self.cw, (cursor.y + self._view_offset) * self.ch, self.cw, self.ch)))
        for query, value in answers:
            if event.queries() & query:
                event.setValue(query, value)
        event.accept()

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if not dy:
            return
        steps = dy // 120 or (1 if dy > 0 else -1)
        if zoom_by_wheel(event, self._font_size):
            return
        if self.screen.in_alt_screen and self._following and self._send:
            # a full-screen program (less, vi): it scrolls, by its arrow keys, as every terminal does it
            key = (b"\x1bO" if self.screen.application_cursor_keys else b"\x1b[") + (b"A" if steps > 0 else b"B")
            self._send(key * (3 * abs(steps)))
        else:
            self._scroll_lines(steps * 3)        # 3 lines per wheel notch

    def showEvent(self, event):
        # When the widget is re-shown (tab switch, or split<->tabs reparenting),
        # nothing has marked us dirty, so force a re-render.
        super().showEvent(event)
        self._restart_blink()
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._keys_here = set()                  # (a key held down from elsewhere does not repeat in here)
        self._blink_on = True
        self._restart_blink()
        self.update()                            # solid cursor

    def keyReleaseEvent(self, event):  # noqa: N802 - Qt API
        if not event.isAutoRepeat():
            self.__dict__.setdefault("_keys_here", set()).discard(event.key())
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._blink.stop()
        self._blink_on = True
        self.update()                            # hollow cursor

    def hideEvent(self, event):
        super().hideEvent(event)
        self._blink.stop()
        self._blink_on = True

    # ---- sizing ----
    def resizeEvent(self, event):
        # keep the scrollbar pinned to the right edge and paint to its left
        self._sb.setGeometry(self.width() - self._sb_w, 0, self._sb_w, self.height())
        self._request_resize()
        super().resizeEvent(event)

    def _request_resize(self):
        cols = max(20, (self.width() - self._sb_w) // self.cw)
        rows = max(5, self.height() // self.ch)
        if (cols, rows) != (self.cols, self.rows):
            # defer the real resize until the drag / maximise settles. Paint keeps
            # using the current grid for the ~90 ms gap (harmless), then we apply
            # ONE clean resize — no SIGWINCH storm, no lost prompt.
            self._pending_size = (cols, rows)
            self._resize_timer.start(90)
        elif self._pending_size is not None:     # back to the size it has: nothing to do
            self._pending_size = None
            self._resize_timer.stop()

    def _apply_resize(self):
        size = self._pending_size
        self._pending_size = None
        if not size or size == (self.cols, self.rows):
            return
        cols, rows = size
        self.cols, self.rows = cols, rows
        self._sel = None                # row ids shift when lines move to scrollback
        try:
            self.screen.resize_keeping_cursor(rows, cols)
        except Exception:
            pass
        # pin to the live tail so the prompt / cursor stay on-screen after a
        # resize, instead of leaving a blank gap where the prompt used to be
        if self._following:
            self._view_offset = 0
        else:
            self._view_offset = min(self._view_offset, len(self.screen.history.top))
            # taller, the lines it was scrolled up to came back out of the
            # scrollback: at the newest line, it follows again
            self._following = self._view_offset == 0
        self._prev_pushed = self.screen.history.pushed
        # tell the remote PTY its new size ONCE (a single SIGWINCH); bash/zsh
        # redraw the current prompt line on it, so it reappears on its own
        self.resized.emit(cols, rows)
        self._update_scrollbar()
        self._tell_following()
        self.update()

    # ---- colours ----
    def _color(self, name, bright=False):
        key = (name, bright)
        color = self._colors.get(key)
        if color is None:
            table = _BRIGHT if bright else _PALETTE
            if name in table:
                color = QColor(table[name])
            elif (isinstance(name, str) and name[:6] in ("bright", "bfight")
                    and name[6:] in _BRIGHT):
                # SGR 90-97 / 100-107 (PSReadLine's colours, many `ls` colours):
                # pyte names them "bright…" (one "bfight…") — they came out in
                # the default colour
                color = QColor(_BRIGHT[name[6:]])
            elif isinstance(name, str) and len(name) == 6:   # 256 / true colour hex
                color = QColor("#" + name)
                if not color.isValid():
                    color = QColor(_PALETTE["default"])
            else:
                color = QColor(_PALETTE["default"])
            self._colors[key] = color
        return color

    def _style(self, attrs, highlight):
        """(fg, bg or None, font key) for a cell's attributes — cached, because a
        screen has a handful of distinct styles but thousands of cells."""
        key = (attrs, highlight)
        style = self._styles.get(key)
        if style is None:
            fg_name, bg_name, bold, italics, underscore, strike, reverse = attrs
            fg = self._color(fg_name, bold)
            # keyword highlight: ONLY when the server left this cell at the
            # default colour (never override real ANSI colours or reverse)
            if highlight and not reverse and fg_name == "default":
                fg = self._color(highlight)
            bg = None if bg_name == "default" else self._color(bg_name)
            if reverse:
                fg, bg = (bg or self._bg), fg
            if len(self._styles) > 4096:
                self._styles.clear()
            style = self._styles[key] = (fg, bg, (bool(italics), bool(underscore),
                                                  bool(strike)))
        return style

    enter_copies = False                 # Enter with text selected copies it instead of running the line
    prompt = None                        # a pattern with three groups: the prompt of a shell that sends it without colours

    def _row_highlights(self, text):
        """Per-column keyword colour for a row's text (None where no keyword)."""
        cached = self._hl_cache.get(text, False)
        if cached is not False:
            return cached
        hl = None
        prompt = self.prompt.match(text) if self.prompt is not None else None
        if prompt is not None:           # (its groups: an exit status that is not 0, who and where)
            hl = [None] * len(text)
            for group, color in ((1, "red"), (2, "green"), (3, "blue")):
                if prompt.group(group):
                    hl[prompt.start(group):prompt.end(group)] = [color] * (prompt.end(group) - prompt.start(group))
        elif text.strip():
            for rx, color in _HIGHLIGHTS:
                for m in rx.finditer(text):
                    if hl is None:
                        hl = [None] * len(text)
                    for i in range(m.start(), m.end()):
                        hl[i] = color
        if len(self._hl_cache) > 4000:
            self._hl_cache.clear()
        self._hl_cache[text] = hl
        return hl

    # ---- rendering ----
    def _row_base(self) -> int:
        """Row id of the first line still in the scrollback list (= the number of
        lines trimmed away so far)."""
        history = self.screen.history
        return history.pushed - len(history.top)

    def _visible_rows(self):
        """The `rows` line-objects to paint: the live buffer when at the bottom,
        otherwise a window into the scrollback + the live buffer for the current
        scroll offset (None = blank row past the end)."""
        screen = self.screen
        first = len(screen.history.top) - self._view_offset
        return [screen.row(first + y) for y in range(self.rows)]

    def paintEvent(self, event):
        p = QPainter(self)
        rect = event.rect()
        p.fillRect(rect, self._bg)
        cw, ch, cols = self.cw, self.ch, self.cols
        first = max(0, rect.top() // ch)
        last = min(self.rows - 1, rect.bottom() // ch)
        screen = self.screen
        top_index = len(screen.history.top) - self._view_offset
        sel = self._selection_rows()
        for y in range(first, last + 1):
            line = screen.row(top_index + y)
            if line is None:
                continue
            sel_cols = None
            if sel is not None:
                (r0, c0), (r1, c1) = sel
                r = top_index + y
                if r0 <= r <= r1:
                    sel_cols = (c0 if r == r0 else 0, c1 if r == r1 else cols - 1)
            if not line and sel_cols is None:
                continue                 # an untouched (blank) line: bg is painted
            self._paint_row(p, y * ch, line, sel_cols)
        # block cursor — only at the live tail (hidden while scrolled back)
        if self._view_offset <= 0 and not screen.cursor.hidden:
            cx, cy = min(screen.cursor.x, cols - 1), screen.cursor.y
            if cy < self.rows:
                cur = QColor(self._color("green")); cur.setAlpha(150)
                box = QRect(cx * cw, cy * ch, cw, ch)
                if not self.hasFocus():  # hollow when another widget has the keys
                    p.setPen(cur); p.drawRect(box.adjusted(0, 0, -1, -1))
                elif self._blink_on:     # solid, blinking
                    p.fillRect(box, cur)
                if self._composing:
                    room = self.width() - self._sb_w - box.left()
                    width = min(room, QFontMetrics(self._font).horizontalAdvance(self._composing) + 2)
                    box.setWidth(max(cw, width))
                    p.fillRect(box, self._bg)
                    p.setPen(self._color("default"))
                    p.setFont(self._font_for((False, True, False)))
                    p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, self._composing)
        p.end()

    def _paint_row(self, p, py, line, sel_cols):
        """Paint one row as RUNS of same-styled cells: one fillRect + one drawText
        per run instead of one per cell (a 200x50 screen is 10,000 cells but
        typically a few hundred runs)."""
        cw, ch = self.cw, self.ch
        cells = self.screen.cells(line)          # a screen line or a scrollback Row
        cols = min(self.cols, len(cells))
        hl = None
        if self._highlight:
            hl = self._row_highlights("".join(c.data or " " for c in cells))
        batch = self._batch
        x = 0
        while x < cols:
            cell = cells[x]
            attrs = cell[1:8]            # fg, bg, bold, italics, underscore, strike, reverse
            mark = hl[x] if hl is not None and x < len(hl) else None
            selected = sel_cols is not None and sel_cols[0] <= x <= sel_cols[1]
            data = cell.data
            start = x
            x += 1
            # extend the run while style, highlight and selection state all match;
            # only plain ASCII is batched (a wide / combining char needs its own
            # cell position)
            if batch and len(data) == 1 and data < "\x7f":
                while x < cols:
                    nxt = cells[x]
                    nd = nxt.data
                    if (nxt[1:8] != attrs or len(nd) != 1 or nd >= "\x7f"
                            or (hl[x] if hl is not None and x < len(hl) else None) != mark
                            or (sel_cols is not None
                                and (sel_cols[0] <= x <= sel_cols[1]) != selected)):
                        break
                    x += 1
                text = "".join(c.data for c in cells[start:x])
            else:
                text = data
            fg, bg, font_key = self._style(attrs, mark)
            if selected:
                bg = self._sel_bg
            px = start * cw
            if bg is not None:
                p.fillRect(px, py, (x - start) * cw, ch, bg)
            if text and not text.isspace():
                p.setFont(self._font_for(font_key))
                p.setPen(fg)
                p.drawText(px, py + self._ascent, text)

    # ---- focus / keyboard ----
    def focusNextPrevChild(self, nxt):
        # never let Tab/Backtab move focus away — the shell needs Tab for completion
        return False

    def event(self, event):
        # Qt offers a key to the window's shortcuts BEFORE the focused widget. A
        # terminal must get first refusal, or Ctrl+W (delete word) closes the tab,
        # Ctrl+Q (resume output) quits the app, Ctrl+S / Ctrl+T / Ctrl+N open
        # dialogs, and Backspace / Delete trigger another pane's file browser.
        # Accepting ShortcutOverride claims the key for keyPressEvent.
        if event.type() == QEvent.ShortcutOverride and self._claims(event):
            event.accept()
            return True
        if event.type() == QEvent.InputMethodQuery:
            self._answer_input_method(event)
            return True
        return super().event(event)

    @staticmethod
    def _claims(event) -> bool:
        """Everything goes to the shell except Ctrl+Shift+<key>, which is the
        application's own namespace (copy, paste, new session, close tab), the
        split terminals commonly use."""
        if event.key() in _MODIFIER_KEYS:
            return False
        mods = event.modifiers()
        if event.key() == Qt.Key_F4 and mods & Qt.AltModifier:
            return False                 # Alt+F4 stays the window's
        if event.key() == Qt.Key_F11 and not mods:
            return False                 # the work area: the key is the way back, too
        if mods == Qt.ControlModifier and Qt.Key_1 <= event.key() <= Qt.Key_4:
            return False                 # a pinned session, or a tab
        return not (mods & Qt.ControlModifier and mods & Qt.ShiftModifier)

    def keyPressEvent(self, event):
        key, mods = event.key(), event.modifiers()
        if key in _MODIFIER_KEYS:
            return                       # a bare Ctrl/Shift must not scroll or send
        # (second reader, 19.12.) Enter held down on a row of the Sessions list opens a session and the keyboard comes here: the
        # repeats of a key pressed before this terminal had the keyboard are not typed (into a serial port they stop U-Boot's countdown)
        here = self.__dict__.setdefault("_keys_here", set())
        if event.isAutoRepeat() and key not in here:
            return
        here.add(key)
        ctrl = bool(mods & Qt.ControlModifier)
        shift = bool(mods & Qt.ShiftModifier)
        if key == Qt.Key_F4 and mods & Qt.AltModifier:
            event.ignore()               # let the window close
            return
        if zoom_by_key(event, self._font_size):
            return
        if ctrl and shift:
            if key == Qt.Key_C:
                self.copy_selection()
            elif key == Qt.Key_V:
                self.paste_clipboard()
            else:
                event.ignore()           # the window's Ctrl+Shift shortcuts
            return
        if shift and key in (Qt.Key_PageUp, Qt.Key_PageDown):
            self._scroll_lines(self.rows - 1 if key == Qt.Key_PageUp
                               else -(self.rows - 1))
            return
        if shift and key == Qt.Key_Insert:
            self.paste_clipboard(); return
        if ctrl and key == Qt.Key_Insert:
            self.copy_selection(); return
        if ctrl and key == Qt.Key_C and self._sel is not None:
            # with text selected, Ctrl+C copies it (what a Windows user expects);
            # with nothing selected it is the interrupt, as always
            self.copy_selection(); self.clear_selection(); return
        if self.enter_copies and key in (Qt.Key_Return, Qt.Key_Enter) and self._sel is not None and not mods & ~Qt.KeypadModifier:
            self.copy_selection(); self.clear_selection(); return        # (as Windows' own console does)
        # Shift+R (or Ctrl+R) reconnects when the session is down; while it is
        # up they are the shell's (a capital R, reverse-search) as usual.
        if self.reconnect_armed and (ctrl or shift) and key == Qt.Key_R and self.on_reconnect:
            try:
                self.on_reconnect()
            except Exception:
                pass
            return
        if not self._send:
            return
        data = self._encode_key(key, mods, event.text())
        if not data:
            return
        if not self._following:          # typing snaps back to the live tail
            self.scroll_to_bottom()
        self.clear_selection()
        self._restart_blink()            # the cursor stays solid while typing
        try:
            self._send(data)
        except Exception:
            pass
        if data == b"\x03" and self.on_interrupt:
            try:
                self.on_interrupt()      # drop buffered flood -> stop fast
            except Exception:
                pass

    def _encode_key(self, key, mods, text) -> bytes:
        """The bytes an xterm sends for this key."""
        ctrl = bool(mods & Qt.ControlModifier)
        shift = bool(mods & Qt.ShiftModifier)
        alt = bool(mods & Qt.AltModifier)
        # AltGr arrives as Ctrl+Alt with the composed character as text
        # (AltGr+Q = "@" on a German layout): that is typing, not a control key.
        if ctrl and alt and text and text.isprintable():
            return text.encode("utf-8")
        # xterm modifier parameter: 1 + Shift(1) + Alt(2) + Ctrl(4)
        mod = 1 + (1 if shift else 0) + (2 if alt else 0) + (4 if ctrl else 0)
        if key in _CURSOR_KEYS:
            letter = _CURSOR_KEYS[key]
            if mod > 1:
                return f"\x1b[1;{mod}{letter}".encode()
            # full-screen programs switch the cursor keys to "application" mode
            intro = "\x1bO" if self.screen.application_cursor_keys else "\x1b["
            return (intro + letter).encode()
        if key in _TILDE_KEYS:
            n = _TILDE_KEYS[key]
            return (f"\x1b[{n};{mod}~" if mod > 1 else f"\x1b[{n}~").encode()
        if key in _F1_F4:
            letter = _F1_F4[key]
            return (f"\x1b[1;{mod}{letter}" if mod > 1 else f"\x1bO{letter}").encode()
        if key == Qt.Key_Backtab or (key == Qt.Key_Tab and shift):
            return b"\x1b[Z"
        if key == Qt.Key_Tab:
            data = b"\t"
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            data = b"\r"
        elif key == Qt.Key_Backspace:
            data = b"\x08" if ctrl else b"\x7f"
        elif key == Qt.Key_Escape:
            data = b"\x1b"
        elif ctrl and Qt.Key_A <= key <= Qt.Key_Z:
            data = bytes([key - Qt.Key_A + 1])
        elif ctrl and key in _CTRL_PUNCT:
            data = bytes([_CTRL_PUNCT[key]])
        else:
            data = text.encode("utf-8") if text else b""
        if alt and data:
            data = b"\x1b" + data        # Alt+key = ESC prefix (readline's Meta)
        return data

    # ---- mouse selection ----
    def _cell_at(self, pos):
        col = max(0, min(self.cols - 1, pos.x() // self.cw))
        y = max(0, min(self.rows - 1, pos.y() // self.ch))
        index = len(self.screen.history.top) - self._view_offset + y
        return (self._row_base() + index, col)

    def _selection_rows(self):
        """The selection as ((row index, col), (row index, col)), ordered, in
        indices into the current scrollback+screen — or None."""
        if self._sel is None:
            return None
        a, b = self._sel
        if a > b:
            a, b = b, a
        base = self._row_base()
        if b[0] < base:
            return None                  # it scrolled out of the scrollback
        return (max(0, a[0] - base), a[1] if a[0] >= base else 0), (b[0] - base, b[1])

    def selected_text(self) -> str:
        sel = self._selection_rows()
        return self.screen.text_range(*sel) if sel is not None else ""

    def clear_selection(self):
        if self._sel is not None:
            self._sel = None
            self.update()

    def mousePressEvent(self, event):
        self.setFocus()
        if event.button() == Qt.LeftButton:
            cell = self._cell_at(event.position().toPoint())
            self._selecting = True
            self._anchor = cell
            self.clear_selection()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        # (mouse tracking is off, so moves only arrive while a button is held;
        # _selecting says it was the left one)
        if self._selecting:
            # dragging past the top / bottom edge scrolls through the scrollback
            if event.position().toPoint().y() < 0:
                self._scroll_lines(1)
            elif event.position().toPoint().y() > self.height():
                self._scroll_lines(-1)
            cell = self._cell_at(event.position().toPoint())
            if cell != self._anchor or self._sel is not None:
                self._sel = (self._anchor, cell)
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._selecting = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """Select the word under the pointer."""
        if event.button() != Qt.LeftButton:
            return
        row_id, col = self._cell_at(event.position().toPoint())
        text = self.screen.row_text(row_id - self._row_base())
        if not text or col >= len(text) or text[col].isspace():
            return
        left = right = col
        while left > 0 and not text[left - 1].isspace():
            left -= 1
        while right + 1 < len(text) and not text[right + 1].isspace():
            right += 1
        self._sel = ((row_id, left), (row_id, right))
        self._selecting = False
        self.update()

    # ---- clipboard ----
    def copy_selection(self):
        """Copy the selection; with nothing selected, the visible screen."""
        text = self.selected_text()
        if not text:
            first = len(self.screen.history.top) - self._view_offset
            text = "\n".join(self.screen.row_text(first + y).rstrip()
                             for y in range(self.rows)).rstrip("\n")
        QApplication.clipboard().setText(text)
        if self.enter_copies:
            self.clear_selection()       # (Enter is the line's again)

    def paste_clipboard(self):
        self.paste_text(QApplication.clipboard().text())

    def paste_text(self, text: str, confirm: bool = True):
        if not text or not self._send:
            return
        # a clipboard line break is CRLF or LF; a terminal sends CR for Enter
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        bracketed = self.screen.bracketed_paste
        if "\n" in text.rstrip("\n") and not bracketed and confirm:
            # without bracketed paste the shell runs each line as it arrives
            if not self._confirm_multiline(text):
                return
        if self.enter_copies:
            self.clear_selection()
        payload = text.replace("\n", "\r")
        if bracketed:
            # the program asked for pasted text to be marked, so it is inserted
            # as text rather than run; ESC is stripped so the paste cannot close
            # the bracket itself
            payload = "\x1b[200~" + payload.replace("\x1b", "") + "\x1b[201~"
        try:
            self._send(payload.encode("utf-8"))
        except Exception:
            pass

    def _confirm_multiline(self, text: str) -> bool:
        if not settings.get("confirm_multiline_paste"):
            return True
        lines = text.rstrip("\n").count("\n") + 1
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Paste several lines?")
        box.setText(f"The clipboard holds {lines} lines. Each one will be sent "
                    f"to the shell and run as it arrives.")
        preview = text if len(text) <= 600 else text[:600] + "\n…"
        box.setDetailedText(preview)
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.button(QMessageBox.Yes).setText("Paste")
        box.button(QMessageBox.No).setText("Cancel")
        box.setDefaultButton(QMessageBox.No)
        again = QCheckBox("Don't ask again")
        box.setCheckBox(again)
        ok = box.exec() == QMessageBox.Yes
        if ok and again.isChecked():
            settings.save({"confirm_multiline_paste": False})
        return ok

    def contextMenuEvent(self, event):
        from . import theme
        m = QMenu(self)
        m.addAction(theme.emoji_icon("📋"), "Copy", self.copy_selection)
        m.addAction(theme.emoji_icon("📋"), "Copy all", self.copy_all)
        m.addAction(theme.emoji_icon("📥"), "Paste", self.paste_clipboard)
        m.addSeparator()
        keys = m.addMenu("Send key")
        for text, data in SEND_KEYS:
            keys.addAction(text, lambda d=data: self._send(d) if self._send else None)
        keys.setEnabled(self._send is not None)
        m.addAction(theme.emoji_icon("⤓"), "Scroll to bottom (live)", self.scroll_to_bottom)
        m.addAction(theme.emoji_icon("🧹"), "Clear screen", self.clear)
        m.addSeparator()
        m.addAction(theme.emoji_icon("💾"), "Save all output…", self.save_output)
        m.exec(event.globalPos())

    # ---- save ----
    def save_output(self, fmt: str = None):
        """Save the whole session from the disk capture, each line as the
        terminal showed it (results.terminal_text), in the format picked: plain
        text, or with its colours (Coloured HTML, ANSI, RTF, zipped HTML; see
        log_export). *fmt*: the type the dialog offers first (None: the
        setting's). The copy runs on a worker thread: a long session is
        hundreds of MB."""
        from . import log_export
        base = (self.save_base() if callable(self.save_base) else None) or "terminal"
        path, fmt = log_export.ask_save_path(self, "Save all terminal output", base, fmt)
        if not path:
            return
        self.save_output_to(path, fmt)

    def save_output_to(self, path: str, fmt: str = None) -> threading.Thread:
        """Write the session to *path* on a worker thread, in *fmt* (one of
        log_export.FORMATS; None: the one *path*'s extension names, plain text
        for any other); ``_saved`` reports."""
        if fmt is None:
            from .log_export import format_for_path
            fmt = format_for_path(path)
        sources, rows, trimmed = self._capture_snapshot()
        worker = threading.Thread(
            target=self._save_worker,
            args=(sources, path, rows, trimmed, fmt, self._export_look()), daemon=True)
        worker.start()
        qtutil.finish_before_the_end(worker)
        return worker

    def copy_all(self):
        """Copy the whole session to the clipboard, as Save output's plain text
        has it (the part kept on disk too, not only the scrollback): built on a
        worker thread, then put on the clipboard and confirmed ("Copied all N
        lines"). A history over _COPY_ALL_MAX asks first: everything, its
        last _COPY_ALL_MAX (from a line's start), a zipped HTML file instead,
        or nothing. Returns the worker (None: nothing copied)."""
        sources, rows, trimmed = self._capture_snapshot()
        size = _capture_size(sources)
        skip = 0
        if size > _COPY_ALL_MAX:
            choice = self._ask_big_copy(size, _lines_about(sources, size))
            if choice == "zip":
                self.save_output("zip")
                return None
            if choice == "tail":
                skip = size - _COPY_ALL_MAX
            elif choice != "all":
                return None
        worker = threading.Thread(target=self._copy_worker,
                                  args=(sources, rows, trimmed, skip), daemon=True)
        worker.start()
        return worker

    def _ask_big_copy(self, size: int, lines: int):
        """"all", "tail", "zip" or None (Cancel, the default)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Copy all")
        box.setText(f"This terminal's history is {_size_text(size)} "
                    f"({lines:,} lines, about).")
        box.setInformativeText("A clipboard that big is slow to paste anywhere.")
        everything = box.addButton("Copy everything", QMessageBox.ActionRole)
        tail = box.addButton(f"Copy the last {_COPY_ALL_MAX // (1024 * 1024)} MB",
                             QMessageBox.ActionRole)
        zipped = box.addButton("Save as zipped HTML…", QMessageBox.ActionRole)
        cancel = box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return {everything: "all", tail: "tail", zipped: "zip"}.get(box.clickedButton())

    def _capture_snapshot(self):
        """What a save or a copy reads, taken on the GUI thread: the capture's
        parts (flushed), the rows on screen (the fallback without a capture)
        and whether the oldest output was dropped. Only a cheap snapshot here
        (the scrollback rows never change, so they are shared; the screen's
        rows are copied); the text is built on the worker — building it here
        took 1.7 s of the GUI thread for 50k lines, every time."""
        fh = self._cap_fh
        if fh is not None:
            try:
                fh.flush()
            except Exception:
                pass
        return list(self._cap_parts), self.screen.snapshot(), self._cap_trimmed

    def _export_look(self):
        """How the terminal looks, for a coloured save: colours, font, and
        whether keyword colouring is on (read on the GUI thread)."""
        return {"font": self._font_family, "size": self._font_size,
                "highlight": bool(settings.get("highlight_keywords"))}

    # the parts are opened, read as one stream and closed by these three
    def _open_parts(self, sources):
        """Every part is opened first, so one that is gone (dropped since the
        snapshot, or deleted) is known before anything is written, and on
        Windows the others cannot be deleted while they are read. Output that
        is missing is said so in the file: it used to be left out unsaid."""
        if isinstance(sources, str):
            sources = [sources]
        parts = []
        for source in sources or ():
            try:
                parts.append(open(source, "rb"))
            except OSError:
                parts.append(None)
        first = next((i for i, src in enumerate(parts) if src is not None), len(parts))
        return list(sources or ()), parts, first

    @staticmethod
    def _capture_events(parts, first, trimmed, skip=0):
        """``("notice", text)`` and ``("raw", bytes of one line)`` in order. The
        parts are one stream: a line (or a UTF-8 character) cut where a new
        part began is joined up again. *skip*: bytes of the stream left out
        at its start, up to the start of a line (no notice then)."""
        if (trimmed or first > 0) and not skip:
            keeps = _CAPTURE_LIMIT // (1024 * 1024) if trimmed in (True, False) else trimmed
            yield ("notice", f"[… earlier output is not included: a session keeps "
                             f"its last {keeps} MB …]\n")
        carry = b""
        for index, src in enumerate(parts):
            if src is None:
                if index > first:        # a gap in what was written
                    if carry:
                        yield ("raw", carry)
                        carry = b""
                    yield ("notice", "[… some output is not included here: part of "
                                     "the session's capture file was deleted …]\n")
                continue
            if skip:
                size = os.fstat(src.fileno()).st_size
                if skip >= size:
                    skip -= size
                    continue
                src.seek(skip - 1)
                if src.read(1) != b"\n":
                    src.readline()       # the line the start falls in: left out
                skip = 0
            for raw in src:              # line by line: constant memory
                if carry:
                    raw, carry = carry + raw, b""
                if raw.endswith(b"\n"):
                    yield ("raw", raw)
                else:
                    carry = raw
        if carry:
            yield ("raw", carry)

    def _close_parts(self, sources, parts):
        for src in parts:
            if src is not None:
                src.close()
        # a part dropped (or the terminal closed) while this save read it
        # could not be removed on Windows: now it can. Parts never come back
        # into _cap_parts, so one that is not there now is stale for good.
        for source in sources:
            if source not in self._cap_parts:
                try:
                    os.remove(source)
                except OSError:
                    pass

    def _write_plain(self, out, parts, first, trimmed, fallback, skip=0) -> None:
        """The session as plain text into *out*, each line as the screen
        showed it: a shell's redraw of the typed line (Tab completion) used
        to leave a Tab and the overwritten text behind."""
        from ..results import terminal_text
        wrote = False
        for kind, value in self._capture_events(parts, first, trimmed, skip):
            if kind == "notice":
                out.write(value)
                continue
            text = terminal_text(value.decode("utf-8", "replace"))
            if text:
                out.write(text if text.endswith("\n") else text + "\n")
                wrote = wrote or bool(text.strip())
        if not wrote:                    # no capture: what is on screen
            if not isinstance(fallback, str):
                fallback = rows_text(fallback)
            out.write(fallback)

    def _coloured_items(self, parts, first, trimmed, fallback, look):
        """The session as log_export's ``(runs, line break)``, with the colours
        it was written in (and the keyword colouring the terminal adds)."""
        from ..results import Sgr, styled_line
        sgr = Sgr(_EIGHT, _EIGHT_BRIGHT, _PALETTE["default"], _BG_DEFAULT,
                  _BRIGHT["default"])
        tint = _tint_keywords if look.get("highlight") else (lambda runs: runs)
        wrote = False
        for kind, value in self._capture_events(parts, first, trimmed):
            if kind == "notice":
                yield [(value.rstrip("\n"), None)], "\n"
                continue
            text = value.decode("utf-8", "replace")
            lines = text.split("\n")
            if text.endswith("\n"):
                lines.pop()
            for line in lines:
                runs = tint(styled_line(line, sgr))
                wrote = wrote or any(t.strip() for t, _style in runs)
                yield runs, "\n"
        if not wrote:                    # no capture: what is on screen
            if isinstance(fallback, str):
                for line in fallback.split("\n"):
                    yield [(line, None)], "\n"
            else:
                for row in fallback:
                    yield tint(_row_runs(row)), "\n"

    def _save_worker(self, sources, path, fallback, trimmed=False, fmt="txt", look=None):
        """*sources*: the capture's parts in order (or one path, or None);
        *fallback*: what to write without a capture — text, or rows; *trimmed*:
        the oldest output was dropped already (the size limit); *fmt*: one of
        log_export.FORMATS; *look*: _export_look()."""
        sources, parts, first = self._open_parts(sources)
        try:
            if fmt in ("txt", "log"):
                with writing(path, "w", encoding="utf-8", newline="\n") as out:
                    self._write_plain(out, parts, first, trimmed, fallback)
            else:
                from . import log_export
                look = look or {}
                log_export.export(path, fmt,
                                  self._coloured_items(parts, first, trimmed, fallback, look),
                                  _export_page(look))
            self._saved_gate.emit(path, "")
        except Exception as exc:
            self._saved_gate.emit(path, f"{type(exc).__name__}: {exc}")
        finally:
            self._close_parts(sources, parts)

    def _copy_worker(self, sources, fallback, trimmed, skip=0):
        import io
        sources, parts, first = self._open_parts(sources)
        what = "tail" if skip else "all"
        try:
            out = io.StringIO()
            self._write_plain(out, parts, first, trimmed, fallback, skip)
            self._copied_gate.emit(out.getvalue(), "", what)
        except Exception as exc:
            self._copied_gate.emit("", f"{type(exc).__name__}: {exc}", what)
        finally:
            self._close_parts(sources, parts)

    def _on_copied(self, text, error, what="all"):
        from .qtutil import owner_window
        if error:
            QMessageBox.warning(self, "Copy all", f"Could not copy the output:\n\n{error}")
            return
        QApplication.clipboard().setText(text)
        lines = text.count("\n") + (0 if not text or text.endswith("\n") else 1)
        message = (f"Copied the last {lines:,} lines, the end of the history"
                   if what == "tail" else f"Copied all {lines:,} lines")
        window = owner_window(self)
        notify = getattr(window, "notify", None)
        if callable(notify):
            notify(message, "ok", log=False)
        else:
            QToolTip.showText(self.mapToGlobal(self.rect().center()), message, self)
        self.copied_lines = lines

    def _on_saved(self, path, error):
        if error:
            QMessageBox.warning(self, "Save output",
                                f"Could not save to {path}:\n\n{error}")
        else:
            # the "Output saved" card (Open, Show in folder, Copy path); outside
            # NikShBridge's window a tooltip — never text fed into the terminal,
            # which would be drawn over a full-screen program
            from . import toast
            if toast.saved_toast(self, path, "Output") is None:
                QToolTip.showText(self.mapToGlobal(self.rect().center()),
                                  f"Output saved to {path}", self)

    # ---- misc ----
    def for_new_shell(self, *, drop_from=None):
        """A new console starts by wiping the screen: what the shell before it left there goes into the scrollback first, from the screen
        that shell had, not from that of a program it ran. *drop_from*: the rows from this one on are left out (the new shell prints
        them again at the top of its screen)."""
        self.stream.reset()
        self.screen.new_program()
        self.clear(drop_from=drop_from)

    def clear(self, *, drop_from=None):
        """Clear the visible screen only — the scrollback and the on-disk capture
        are kept, so you can still scroll up or 'Save all output'. *drop_from*: only
        the rows above this one go into the scrollback."""
        screen = self.screen
        try:
            if not screen.in_alt_screen:
                # move what is on screen into the scrollback instead of losing it, up to the last row that shows something:
                # rows a clear or an erase went over hold blank cells, and a screen height of them went in (a bench test, 21.12.)
                rows = screen.lines if drop_from is None else max(0, min(int(drop_from), screen.lines))
                last = max((y for y in range(rows) if shows(screen.buffer.get(y))),
                           default=-1)
                for y in range(last + 1):
                    screen._push_history(screen.buffer[y])
                screen.keep_history()    # (a resize does not bring it back)
            screen.buffer.clear()
            screen.cursor_position()
            screen.dirty.update(range(screen.lines))
        except Exception:
            pass
        self._sel = None
        self._view_offset = 0
        self._following = True
        self._prev_pushed = screen.history.pushed
        self._update_scrollbar()
        self.update()

    def cleanup(self):
        """Close + delete the disk capture (call when the session closes)."""
        self._saved_gate.close()
        self._copied_gate.close()
        try:
            self._resize_timer.stop()
            self._blink.stop()
            if self._cap_timer is not None:
                self._cap_timer.stop()
            _pump().remove(self)
        except Exception:
            pass
        self._pull = None
        self._dropped = None
        self._queued.clear()
        try:
            if self._cap_fh is not None:
                self._cap_fh.close()
        except Exception:
            pass
        self._cap_fh = None
        self._cap_stale.extend(self._cap_parts)
        self._cap_parts = []
        self._remove_stale_parts()
        base = getattr(self, "_cap_base", None)
        if base:
            _LIVE_CAPTURES.discard(os.path.basename(base))

    # the names the main window's menus call
    _copy = copy_selection
    _paste = paste_clipboard
    _save_output = save_output
    _to_bottom_update = scroll_to_bottom


# ---- a coloured save: the terminal's look as log_export's runs ----------------
def _export_page(look: dict):
    from .log_export import Page
    ansi_fg = {colour: 30 + i for i, colour in enumerate(_EIGHT)}
    ansi_fg.update({colour: 90 + i for i, colour in enumerate(_EIGHT_BRIGHT)})
    ansi_bg = {colour: 40 + i for i, colour in enumerate(_EIGHT)}
    ansi_bg.update({colour: 100 + i for i, colour in enumerate(_EIGHT_BRIGHT)})
    return Page(_PALETTE["default"], _BG_DEFAULT, look.get("font") or "Cascadia Mono",
                look.get("size") or 11, ansi_fg, ansi_bg)


def _tint_keywords(runs):
    """The terminal's keyword colouring on the pieces in its default look
    (never over the server's own colours), as it draws them."""
    out = []
    for text, style in runs:
        if style is not None:
            out.append((text, style))
            continue
        spans = []
        for regex, colour in _HIGHLIGHTS:
            spans.extend((m.start(), m.end(), _PALETTE[colour]) for m in regex.finditer(text))
        if not spans:
            out.append((text, None))
            continue
        spans.sort()
        pos = 0
        for begin, end, colour in spans:
            if begin < pos:
                continue                 # overlapping matches: the first wins
            if begin > pos:
                out.append((text[pos:begin], None))
            out.append((text[begin:end], (colour, None, False)))
            pos = end
        if pos < len(text):
            out.append((text[pos:], None))
    return out


def _cell_colour(name, bright=False):
    if not name or name == "default":
        return None
    table = _BRIGHT if bright else _PALETTE
    if name in table:
        return table[name]
    if isinstance(name, str) and name[:6] in ("bright", "bfight") and name[6:] in _BRIGHT:
        return _BRIGHT[name[6:]]
    if isinstance(name, str) and len(name) == 6:
        return "#" + name.lower()
    return None


def _row_runs(row):
    """A screen row's (or scrollback Row's) cells as ``(text, style)`` runs,
    trailing blanks dropped."""
    if type(row) is not tuple and not isinstance(row, tuple):
        cells = [row[x] for x in range(max(row) + 1)] if row else []
    else:
        cells = list(row)
    while cells and cells[-1].data in (" ", "") and cells[-1].bg in (None, "default"):
        cells.pop()
    runs = []
    for cell in cells:
        fg, bg = _cell_colour(cell.fg), _cell_colour(cell.bg)
        if getattr(cell, "reverse", False):
            fg, bg = (bg or _BG_DEFAULT), (fg or _PALETTE["default"])
        style = None if (fg is None and bg is None and not cell.bold) else (fg, bg, bool(cell.bold))
        if runs and runs[-1][1] == style:
            runs[-1] = (runs[-1][0] + cell.data, style)
        else:
            runs.append((cell.data, style))
    return runs


# ---- Copy all: how big the history is --------------------------------------
def _capture_size(sources) -> int:
    total = 0
    for source in sources or ():
        try:
            total += os.path.getsize(source)
        except OSError:
            pass
    return total


def _lines_about(sources, size: int, sample: int = 1024 * 1024) -> int:
    """About how many lines *size* bytes of the capture hold: counted in its
    last *sample* bytes (cheap on the GUI thread), scaled up."""
    for source in reversed(list(sources or ())):
        try:
            with open(source, "rb") as fh:
                fh.seek(max(0, os.path.getsize(source) - sample))
                chunk = fh.read(sample)
        except OSError:
            continue
        if chunk:
            return max(1, int(size * chunk.count(b"\n") / len(chunk)))
    return 0


def _size_text(size: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:,} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GB"

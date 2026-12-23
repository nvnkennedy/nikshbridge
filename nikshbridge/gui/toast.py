"""Toasts: cards in the bottom-right corner of the main window for news that
needs no answer. They replace modal boxes: with several sessions open, a modal
box per event stacked dialogs the user had to click away one by one.

Three kinds of card, one look (a round badge by level, a bold title over a
muted line, compact buttons, a × at the top right):

* the **activity** card — one per window. A new message replaces the one on
  it instead of stacking (connected, transfer done…). It can carry a detail
  line, a progress bar with its percent and a Cancel button: an SFTP transfer
  shows its progress there, and its outcome replaces it in place.
* the **"<What> saved"** card — the file's name on one line (its full path in
  the tooltip), "in <folder> · <size>", Open, Show in folder and Copy path,
  and a thin line along its bottom counting down to when it goes.
* the **error** card — the same card in red, with Show log and Copy. Errors
  arriving while it is up update it and count ("Error (3)").

Every card goes by itself and waits while the pointer is on it; no card ever
takes the keyboard focus (typing must stay in the terminal). Code anywhere in
the window reaches the cards with :func:`saved_toast`, :func:`activity_toast`,
:func:`activity_progress` and :func:`error_toast`, or through
``MainWindow.notify`` (:meth:`ToastHost.show`).
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import threading
import time

from PySide6.QtCore import (QAbstractAnimation, QEvent, QObject, QPoint, QPointF, QRect, QRectF,
                            QSize, Qt, Signal, QTimer, QUrl, QVariantAnimation)
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

# kind -> (badge glyph, badge tone, seconds on screen); the tone also colours
# a card's countdown line
KINDS = {
    "info":  ("info", "accent", 4.0),
    "ok":    ("check", "green", 4.0),
    "warn":  ("alert", "amber", 8.0),
    "error": ("alert", "red", 12.0),
}
_ALIASES = {"warning": "warn", "success": "ok", "danger": "error"}

# Geometry, in logical pixels.
_SIDE = 14                 # gap between the cards and the window's right edge
_BOTTOM = 14               # ...and above its bottom edge (and the status bar)
_GAP = 8                   # between two cards
_BADGE = 28                # the round level icon, and the ×
_RADIUS = 10               # the cards' corner radius
_COUNTDOWN_PX = 3          # the countdown line along a saved card's bottom edge
_ACTIVITY_TEXT = (200, 460)   # an activity card's text column: least, most
_NOTE_TEXT = (250, 520)       # a saved card's text column
_ERROR_WIDTH = (420, 680)     # the error card's width on a roomy window
_PROGRESS_MIN = 240        # an activity card's text column with a progress bar
# A card shows all its text (a bench test, 21.12.: "toast popup are truncated"): only what would not fit the window's height at
# all is shortened (the log and Copy have it).
_ROOM_ACTIVITY = 40        # pixels of the window's height an activity card's text may not use
_ROOM_ERROR = 120          # ...an error card's (its title and buttons)
_MAX_SAVED = 4             # saved cards on screen; the oldest makes room
_SAVED_S = 7.0             # a saved card goes after this (paused while pointed at)
_PROGRESS_IDLE_S = 30.0    # a progress under 100% stays up this long without news
_WARNING_HOLD_S = 2.5      # a fresh warning is not replaced by info / OK before this
_QWIDGETSIZE_MAX = (1 << 24) - 1
_ZWSP = "​"
_BREAK_AFTER = "\\/_.-:=&?,;|+"
_BREAK_RUN = 12            # characters between forced break points in a long run


def _kind(kind) -> str:
    kind = _ALIASES.get(kind, kind)
    return kind if kind in KINDS else "info"


def _alive(obj) -> bool:
    """True while *obj*'s C++ object exists (None counts as gone)."""
    if obj is None:
        return False
    try:
        import shiboken6
        return shiboken6.isValid(obj)
    except Exception:            # pragma: no cover - shiboken6 ships with PySide6
        return True


# --------------------------------------------------------------------------- #
# Opening a saved file (module functions, so tests can stand in for them)
# --------------------------------------------------------------------------- #
def _reaped(proc) -> None:
    """Wait for an opener on a daemon thread, so it leaves no zombie behind."""
    threading.Thread(target=proc.wait, name="toast-opener", daemon=True).start()


def open_path(path: str) -> None:
    """Open *path* in the app this PC has for it."""
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def reveal_path(path: str) -> None:
    """Show *path* selected in the file manager (Explorer, Finder), or open
    its folder where there is no way to select it."""
    path = os.path.normpath(path)
    try:
        if sys.platform == "win32":
            # explorer wants the comma glued to /select and the path quoted
            _reaped(subprocess.Popen('explorer /select,"%s"' % path))
            return
        if sys.platform == "darwin":
            _reaped(subprocess.Popen(["open", "-R", path]))
            return
    except OSError:
        pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path) or "."))


# --------------------------------------------------------------------------- #
# Text that fits a card
# --------------------------------------------------------------------------- #
def _may_break(before: str, after: str) -> bool:
    """False where a break would change how the text looks: before a
    combining mark, next to a zero-width (non-)joiner, after a virama."""
    import unicodedata
    if after in "\u200c\u200d" or before in "\u200c\u200d":
        return False
    if unicodedata.category(after) in ("Mn", "Mc", "Me"):
        return False
    return unicodedata.combining(before) != 9


def _breakable(text: str, metrics, width: int) -> str:
    """*text* with invisible break points inside every word wider than
    *width*: a word-wrapped QLabel breaks only between words, and a long path
    was cut off at the card's edge. Words that fit are left as they are."""
    if width <= 0 or not text:
        return text

    def split(match):
        word = match.group(0)
        if metrics.horizontalAdvance(word) <= width:
            return word
        pieces, last = [], 0
        for index in range(1, len(word)):
            if (word[index - 1] in _BREAK_AFTER or index - last >= _BREAK_RUN) \
                    and _may_break(word[index - 1], word[index]):
                pieces.append(word[last:index])
                last = index
        pieces.append(word[last:])
        return _ZWSP.join(pieces)

    return re.sub(r"\S+", split, text)


def _shortened(text: str, metrics, width: int, max_lines: int, note: str) -> str:
    """*text* cut to at most *max_lines* wrapped lines at *width*: the part
    that fits, "…", and *note* on a line of its own (unchanged if it fits)."""
    flags = int(Qt.AlignLeft | Qt.TextWordWrap)
    width = max(1, int(width))

    def height(candidate):
        return metrics.boundingRect(QRect(0, 0, width, 1 << 24), flags, candidate).height()

    limit = height("\n".join(["X"] * max(1, int(max_lines))))
    if height(text) <= limit:
        return text

    def cut(count):
        return text[:count].rstrip(" \t\r\n" + _ZWSP) + "…\n" + note

    low, high = 0, len(text)
    while low < high:                    # the longest start that still fits
        middle = (low + high + 1) // 2
        if height(cut(middle)) <= limit:
            low = middle
        else:
            high = middle - 1
    return cut(low)


def _label_extra(label) -> int:
    """Pixels a QLabel adds beside its text (margins, indent)."""
    margins = label.contentsMargins()
    return (margins.left() + margins.right() + 2 * max(0, label.margin())
            + max(0, label.indent()))


def _one_line_width(label, limit: int) -> int:
    """The narrowest width at which *label* takes no more lines than it would
    with unlimited room, or *limit* when it has to wrap anyway. (QLabel's own
    hint for wrapped text picks a narrow column: a short sentence came out on
    three lines.)"""
    limit = max(1, int(limit))
    unlimited = label.heightForWidth(1 << 16)
    if label.heightForWidth(limit) > unlimited:
        return limit
    low, high = 1, limit
    while low < high:
        middle = (low + high) // 2
        if label.heightForWidth(middle) > unlimited:
            low = middle + 1
        else:
            high = middle
    flags = int(Qt.AlignLeft | Qt.TextWordWrap)
    widest = label.fontMetrics().boundingRect(QRect(0, 0, 1, 1 << 24), flags,
                                              label.text()).width()
    return max(low, min(limit, widest + _label_extra(label)))


def _invalidate(layout) -> None:
    """Drop the cached sizes of *layout* and every layout nested in it."""
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None:
            continue
        nested = item.layout()
        if nested is not None:
            _invalidate(nested)
        else:
            item.invalidate()
    layout.invalidate()


def _row_chrome(layout, skip) -> int:
    """The width of a card's row less its text column *skip*."""
    margins = layout.contentsMargins()
    total, shown = margins.left() + margins.right(), 0
    owner = layout.parentWidget()
    if owner is not None:
        frame = owner.contentsMargins()
        total += frame.left() + frame.right()
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None or item.isEmpty():
            continue
        shown += 1
        if item.layout() is not skip and item.widget() is not skip:
            total += item.sizeHint().width()
    return total + max(0, layout.spacing()) * max(0, shown - 1)


def _font_scale(widget) -> float:
    try:
        return max(1.0, widget.logicalDpiX() / 96.0)
    except Exception:
        return 1.0


def _fit(card, width: int, min_height: int = 0) -> None:
    """Size *card* to *width* and the height its wrapped text needs."""
    layout = card.layout()
    card.ensurePolished()
    card.setMinimumSize(0, 0)
    card.setMaximumSize(_QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX)
    _invalidate(layout)
    width = max(int(width), card.minimumSizeHint().width())
    height = (layout.totalHeightForWidth(width) if layout.hasHeightForWidth()
              else layout.totalSizeHint().height())
    height = max(height, card.minimumSizeHint().height(), int(min_height))
    card.setFixedSize(QSize(width, height))


# --------------------------------------------------------------------------- #
# The parts of a card
# --------------------------------------------------------------------------- #
# glyph -> strokes on a 24 x 24 grid: ("line", points) or ("dot", x, y, radius)
_MARKS = {
    "check": (("line", ((19.5, 7), (10, 16.5), (5, 11.5))),),
    "info": (("dot", 12, 6.8, 1.7), ("line", ((12, 11), (12, 18)))),
    "alert": (("line", ((12, 5.5), (12, 13.5))), ("dot", 12, 18, 1.7)),
}


def _palette():
    from . import theme
    name = theme.current_name()
    return name, theme.THEMES.get(name, theme.THEMES["dark"])


def _tone(tone: str) -> str:
    from . import glyphs
    return glyphs.tone_color(tone)


def _mix(a: str, b: str, amount: float) -> str:
    from . import theme
    return theme._mix(a, b, amount)


def _disabled(c: dict) -> str:
    from . import theme
    return theme.disabled_text(c)


class _Badge(QWidget):
    """The round icon at a card's left, in the colour of its level."""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.setFixedSize(_BADGE, _BADGE)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.level = "info"
        self.set_level(kind)

    def set_level(self, kind: str) -> None:
        self.level = _kind(kind)
        self.update()

    def paintEvent(self, _event):  # noqa: N802 - Qt API
        glyph, tone, _seconds = KINDS.get(self.level, KINDS["info"])
        colour = QColor(_tone(tone))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        wash = QColor(colour)
        wash.setAlphaF(0.2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(wash)
        painter.drawEllipse(QRectF(0.5, 0.5, _BADGE - 1.0, _BADGE - 1.0))
        scale, left = 16 / 24.0, (_BADGE - 16) / 2.0
        pen = QPen(colour)
        pen.setWidthF(max(1.6, 2.6 * scale))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        for stroke in _MARKS.get(glyph, ()):
            if stroke[0] == "line":
                points = [QPointF(left + x * scale, left + y * scale) for x, y in stroke[1]]
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                for a, b in zip(points, points[1:]):
                    painter.drawLine(a, b)
            else:
                _dot, x, y, radius = stroke
                painter.setPen(Qt.NoPen)
                painter.setBrush(colour)
                painter.drawEllipse(QPointF(left + x * scale, left + y * scale),
                                    radius * scale * 1.2, radius * scale * 1.2)
        painter.end()


def _button(text: str, slot, primary: bool = False) -> QPushButton:
    """A compact card button that never takes the keyboard focus."""
    button = QPushButton(text)
    button.setObjectName("toastButton")
    button.setFocusPolicy(Qt.NoFocus)
    button.setCursor(Qt.PointingHandCursor)
    if primary:
        button.setProperty("role", "primary")
    button.clicked.connect(slot)
    return button


def _close_button(slot) -> QToolButton:
    from . import glyphs
    close = QToolButton()
    close.setObjectName("toastClose")
    close.setIcon(glyphs.close_icon())
    close.setIconSize(QSize(12, 12))
    close.setFixedSize(_BADGE - 4, _BADGE - 4)
    close.setToolTip("Dismiss")
    close.setFocusPolicy(Qt.NoFocus)
    close.setAutoRaise(True)
    close.clicked.connect(slot)
    return close


def _label(name: str, wrap: bool = True) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    label.setFocusPolicy(Qt.NoFocus)
    return label


# The native windows over a page (a device's screen: mirror_panel's _VideoHost). A card is painted on the window under them, so
# where one lies over a card the card was not seen (since every other part of the window stays one surface: app.py's
# keep_widgets_in_one_window). Such a window leaves a hole where a card is: the card shows through it.
SCREENS: list = []


def make_room_on(screen) -> None:
    """*screen*, a native window over a page, leaves a hole wherever a card lies over it. A screen that places itself (and sets
    its own mask: the part of it that shows) has ``place_mask()``: it is asked to place itself again, and takes the holes in
    with :func:`masked`."""
    SCREENS.append(screen)


def _holes(screen, cards) -> QRegion:
    """Where *cards* lie over *screen*, in its own coordinates, now."""
    holes, area = QRegion(), screen.rect()
    if not screen.isVisible():
        return holes
    for card in cards:                   # (the cards _arrange shows: one about to appear is not visible yet)
        if _alive(card):
            place = QRect(screen.mapFromGlobal(card.mapToGlobal(QPoint(0, 0))), card.size())
            if place.intersects(area):
                holes = holes.united(QRegion(place))
    return holes


def masked(screen, shown) -> QRegion:
    """*shown* (the part of *screen* that shows, a QRegion) less the holes for the cards over it. The screen placed itself every
    half second and its mask wiped the holes: the cards over it were cut. The holes are where the cards are as the screen is
    placed (kept from before, a screen placed elsewhere cut the old ones: the independent review)."""
    holes = _holes(screen, getattr(screen, "_card_list", ()))
    return QRegion(shown).subtracted(holes) if not holes.isEmpty() else QRegion(shown)


class _Card(QFrame):
    """One toast: a child of the main window (so it moves and hides with it,
    in an embedding application's window too), drawn as a raised card. With a
    countdown it goes by itself, waiting while the pointer is on it; a saved
    card draws the time left as a thin line along its bottom edge."""

    def __init__(self, host, name: str, kind: str):
        super().__init__(host.window)
        self.host = host
        self.kind = _kind(kind)
        self.message = ""
        self.label = None                # its main text (title or message)
        self.countdown = None            # QVariantAnimation 1.0 -> 0.0
        self.show_line = False
        self.setObjectName(name)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()

    def restyle(self) -> None:
        """Colours of the theme in force (it may have changed since)."""
        _name, c = _palette()
        accent = _tone("accent")
        if self.objectName() == "errorToast":
            red = _tone("red")
            background = _mix(c["raised"], red, 0.12)
            edge = _mix(c["raised"], red, 0.6)
        else:
            background = c["raised"]
            edge = _mix(c["border"], c["text"], 0.18)
        from . import theme
        on_accent = theme.ON_ACCENT
        self.setStyleSheet(theme.sized(f"""
            QFrame#{self.objectName()} {{ background: {background};
                border: 1px solid {edge}; border-radius: {_RADIUS}px; }}
            QLabel {{ background: transparent; border: none; color: {c['text']}; }}
            QLabel#toastTitle {{ font-weight: 600; font-size: 10.5pt; }}
            QLabel#toastBody {{ font-size: 10.5pt; }}
            QLabel#toastDetail, QLabel#toastPercent {{ color: {c['dim']}; font-size: 9.5pt; }}
            QPushButton#toastButton {{ background: {c['panel']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 6px; padding: 3px 10px; }}
            QPushButton#toastButton:hover {{ background: {c['sel']}; }}
            QPushButton#toastButton:disabled {{ color: {_disabled(c)}; }}
            QPushButton#toastButton[role="primary"] {{ background: {accent};
                color: {on_accent}; border-color: {accent}; font-weight: 600; }}
            QToolButton#toastClose {{ background: transparent; border: none;
                border-radius: 6px; padding: 0; }}
            QToolButton#toastClose:hover {{ background: {c['sel']}; }}
            QProgressBar#toastProgress {{ background: {_mix(c['raised'], c['border'], 0.7)};
                border: none; border-radius: 2px; }}
            QProgressBar#toastProgress::chunk {{ background: {accent}; border-radius: 2px; }}
        """))

    # ---- the countdown ----
    def start_countdown(self, seconds: float) -> None:
        """Go after *seconds* (the countdown starts over)."""
        if self.countdown is None:
            self.countdown = QVariantAnimation(self)
            self.countdown.setStartValue(1.0)
            self.countdown.setEndValue(0.0)
            self.countdown.valueChanged.connect(self._tick)
            self.countdown.finished.connect(lambda: self.host._expired(self))
        self.countdown.stop()
        self.countdown.setDuration(max(1, int(seconds * 1000)))
        self.countdown.start()
        if self.underMouse():
            self.countdown.pause()

    def stop_countdown(self) -> None:
        if self.countdown is not None:
            self.countdown.stop()

    def _tick(self, _value) -> None:
        if self.show_line:
            band = _COUNTDOWN_PX + 2
            self.update(0, self.height() - band, self.width(), band)

    def enterEvent(self, event):  # noqa: N802 - Qt API
        if self.countdown is not None and \
                self.countdown.state() == QAbstractAnimation.Running:
            self.countdown.pause()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802 - Qt API
        if self.countdown is not None and \
                self.countdown.state() == QAbstractAnimation.Paused:
            self.countdown.resume()
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        super().paintEvent(event)
        countdown = self.countdown
        if not self.show_line or countdown is None \
                or countdown.state() == QAbstractAnimation.Stopped:
            return
        left = countdown.currentValue()
        if left is None:
            return
        inner = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(inner, _RADIUS - 1, _RADIUS - 1)
        line = QRectF(inner.left(), inner.bottom() - _COUNTDOWN_PX,
                      inner.width() * max(0.0, min(1.0, float(left))), _COUNTDOWN_PX)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setClipPath(clip)
        painter.fillRect(line, QColor(_tone(KINDS[self.kind][1])))
        painter.end()


# --------------------------------------------------------------------------- #
# The window's toasts
# --------------------------------------------------------------------------- #
class ToastHost(QObject):
    """Owns the toasts of one window; create it once (``MainWindow._toasts``).

    *show_log*: what the cards' "Show log" button does (none without it).

    A host program hears of everything the cards say: ``told`` (a message:
    ``toast``: its key, ``kind``, ``text``, ``detail``, ``path``) and ``moved`` (a work under
    way: ``progress``: its key, ``text``, ``detail``, ``percent``, ``state``, ``can_cancel``). With
    ``silent`` on, no card shows and the host does it all."""

    told = Signal(dict)
    moved = Signal(dict)
    _MOVED_EVERY = 0.2               # s between two ``moved`` of one work

    def __init__(self, window, show_log=None):
        super().__init__(window)
        self._silent = False
        # the window's Silent (ADB Central's "no error popups while the log shows"): an error or a warning goes to the log only;
        # a card with something to do (a progress with Cancel, a saved file's Open) still shows
        self.quiet_errors = False
        self._works = {}                 # owner (or message) -> what ``moved`` said last
        self._said = 0                   # for the ids
        self.window = window
        self.show_log = show_log
        self._activity = None            # the activity card, made on first use
        self._error = None               # the error card, made on first use
        self._saved = []                 # the saved cards on screen, oldest first
        self._order = []                 # every card, the one shown last at the end
        window.installEventFilter(self)  # keep them in the corner on resize

    # ---- what is up ----
    @property
    def toasts(self) -> list:
        """The cards on screen, the one shown (or updated) last at the end."""
        self._order = [t for t in self._order if _alive(t)]
        return [t for t in self._order if not t.isHidden()]

    # ---- for a host program ----
    @property
    def silent(self) -> bool:
        return self._silent

    @silent.setter
    def silent(self, on: bool) -> None:
        self._silent = bool(on)
        if self._silent:
            for card in list(self.toasts):
                self.dismiss(card, by_user=False)

    def _next_id(self, letter: str) -> str:
        self._said += 1
        return f"{letter}{self._said}"

    def _tell(self, kind: str, text: str, detail: str = "", path=None) -> None:
        self.told.emit({"toast": self._next_id("t"), "kind": _kind(kind), "text": text,
                        "detail": detail or "", "path": path})

    def _tell_progress(self, key, text, detail, percent, on_cancel) -> None:
        """``moved`` for the work *key*: its first words at once, then at most one
        in _MOVED_EVERY s (end_progress always tells the last)."""
        work, now = self._works.get(key), time.monotonic()
        fresh = work is None
        if fresh:
            work = self._works[key] = {"id": self._next_id("p"), "at": 0.0}
        work.update(text=text, detail=detail or "", on_cancel=on_cancel,
                    percent=None if percent is not None and percent < 0 else percent)
        if fresh or now - work["at"] >= self._MOVED_EVERY:
            work["at"] = now
            self._emit_work(work, "running")

    def _emit_work(self, work, state: str) -> None:
        self.moved.emit({"progress": work["id"], "text": work["text"],
                         "detail": work["detail"],
                         "percent": work["percent"], "state": state,
                         "can_cancel": state == "running" and work["on_cancel"] is not None})

    def cancel(self, work_id: str) -> bool:
        """Cancel the work with that ``moved`` key, as its Cancel button would."""
        for work in list(self._works.values()):
            if work["id"] == work_id and work["on_cancel"] is not None:
                on_cancel, work["on_cancel"] = work["on_cancel"], None
                on_cancel()
                return True
        return False

    def _raise(self, card) -> None:
        if card in self._order:
            self._order.remove(card)
        self._order.append(card)

    # ---- MainWindow.notify ----
    def show(self, text: str, kind: str = "info"):
        """A message for the user: an error in the error card, anything else
        in the activity card (a warning with Show log), the lines after the
        first as its detail."""
        if not text:
            return None
        kind = _kind(kind)
        if self.quiet_errors and kind in ("error", "warn"):
            head, _, detail = text.partition("\n")
            self._tell(kind, head, detail)       # (a host still hears it; the log has it)
            return self
        if kind == "error":
            return self.error(text)
        warn = kind == "warn" and self.show_log is not None
        text, _, detail = text.partition("\n")
        return self.activity(text, level=kind, detail=detail,
                             action_text="Show log" if warn else "",
                             action=self.show_log if warn else None)

    # ---- the activity card ----
    def _build_activity(self):
        card = _Card(self, "activityToast", "info")
        row = QHBoxLayout(card)
        row.setContentsMargins(10, 8, 6, 8)
        row.setSpacing(10)
        card.mark = _Badge("info")
        row.addWidget(card.mark, 0, Qt.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        card.text = _label("toastTitle")
        card.detail = _label("toastDetail")
        column.addWidget(card.text)
        column.addWidget(card.detail)
        progress = QHBoxLayout()
        progress.setSpacing(8)
        card.bar = QProgressBar()
        card.bar.setObjectName("toastProgress")
        card.bar.setRange(0, 100)
        card.bar.setTextVisible(False)
        card.bar.setFixedHeight(4)
        card.bar.setMinimumWidth(40)
        card.bar.setFocusPolicy(Qt.NoFocus)
        card.percent = _label("toastPercent", wrap=False)
        card.percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        progress.addWidget(card.bar, 1, Qt.AlignVCenter)
        progress.addWidget(card.percent)
        column.addLayout(progress)
        row.addLayout(column, 1)
        card.column, card.progress_row = column, progress
        card.action = _button("", lambda: card.on_action and card.on_action())

        def cancel():
            card.cancel.setEnabled(False)        # once: the caller says what follows
            target, card.cancel_target = card.cancel_target, None
            target = target if target is not None else card.on_cancel
            if target is not None:
                target()

        def pressed():
            # what is on the card now: another work's update before the release
            # must not make this Cancel stop that one
            card.cancel_target = card.on_cancel

        card.cancel = _button("Cancel", cancel)
        card.cancel.pressed.connect(pressed)
        for button in (card.action, card.cancel):
            row.addWidget(button, 0, Qt.AlignVCenter)
        card.close_button = _close_button(lambda: self.dismiss(card))
        row.addWidget(card.close_button, 0, Qt.AlignTop)
        card.label = card.text
        card.detail.hide()
        card.action.hide()
        card.cancel.hide()
        self._show_progress_row(card, False)
        card.level, card.shown_at, card.updated_at = None, 0.0, float("-inf")
        card.layout_key, card.kwargs, card.dismissed = None, {}, None
        card.detail_text, card.on_action, card.on_cancel = "", None, None
        card.owner, card.pending = None, None
        card.working = set()             # owners whose progress is under way
        card.muted = set()               # ... and those a × put out of sight
        card.cancel_target = None        # Cancel acts on what showed when pressed
        card.hold = QTimer(card)
        card.hold.setSingleShot(True)

        def show_pending():
            pending, card.pending = card.pending, None
            if pending is not None and _alive(self.window):
                self._show_activity(**pending)

        card.hold.timeout.connect(show_pending)
        self._activity = card
        return card

    @staticmethod
    def _show_progress_row(card, shown: bool) -> None:
        card.bar.setVisible(shown)
        card.percent.setVisible(shown)
        # a hidden nested layout still keeps its margins' room: they go with it
        card.progress_row.setContentsMargins(0, 5 if shown else 0, 0, 1 if shown else 0)

    @staticmethod
    def _percent(progress):
        if progress is None or isinstance(progress, bool):
            return None
        try:
            # (-1: the work goes on, nobody knows how far it is)
            return max(-1, min(100, int(round(float(progress)))))
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _timeout(level: str, duration_ms, percent) -> float:
        if duration_ms:
            return int(duration_ms) / 1000.0
        if percent is not None and percent < 100:
            return _PROGRESS_IDLE_S      # the work goes on: up while it reports
        return KINDS[_kind(level)][2]

    def activity(self, message: str, *, level: str = "info", detail: str = "",
                 progress=None, on_cancel=None, action_text: str = "", action=None,
                 duration_ms=None, owner=None):
        """Show *message* on the window's activity card (replacing what it said).

        *level*: ``info``, ``ok``, ``warn`` (the badge). *detail*: a muted line
        under it. *progress* (0-100): a thin bar with the percent — called
        again with the same message, only the bar moves (as with
        :meth:`progress`); under 100 the card stays while updates come, -1 is
        a work nobody knows the size of.
        *on_cancel*: a Cancel button that calls it once. *action_text* and
        *action*: a button of the caller's. *owner*: who shows the progress
        (see :meth:`end_progress`). Dismissed (×) while it shows a progress,
        that work's progress stays out of sight until it is over; messages
        without a progress (its outcome) show as usual. A
        warning younger than ``_WARNING_HOLD_S`` is not replaced by an info /
        OK message: that one follows once the hold is over."""
        if not message or not _alive(self.window):
            return None
        percent = self._percent(progress)
        if percent is None:
            self._tell(level, message, detail)
        else:
            self._tell_progress(owner if owner is not None else message, message, detail,
                                percent, on_cancel)
        if self._silent:
            return self              # (None: there is no window)
        return self._show_activity(message, level=level, detail=detail, progress=progress,
                                   on_cancel=on_cancel, action_text=action_text,
                                   action=action, duration_ms=duration_ms, owner=owner)

    def _show_activity(self, message: str, *, level: str = "info", detail: str = "",
                       progress=None, on_cancel=None, action_text: str = "", action=None,
                       duration_ms=None, owner=None):
        """:meth:`activity`'s card."""
        level = _kind(level)
        card = self._activity if _alive(self._activity) else self._build_activity()
        now = time.monotonic()
        visible = not card.isHidden()
        detail = detail or ""
        percent = self._percent(progress)
        kwargs = dict(message=message, level=level, detail=detail, progress=percent,
                      on_cancel=on_cancel, action_text=action_text, action=action,
                      duration_ms=duration_ms, owner=owner)
        if (visible and level != "warn" and card.level == "warn"
                and now - card.shown_at < _WARNING_HOLD_S):
            card.pending = kwargs        # the warning stays a moment longer
            if not card.hold.isActive():
                card.hold.start(max(1, int((_WARNING_HOLD_S - (now - card.shown_at)) * 1000)))
            return card
        if percent is not None and owner is not None:
            card.working.add(owner)
            if owner in card.muted:
                return card              # put out of sight with a ×: until it is over
            if (visible and card.owner is not None and card.owner is not owner
                    and card.owner in card.working and not card.bar.isHidden()):
                return None              # another work's progress shows: this one waits
        card.hold.stop()
        card.pending = None
        if percent is not None and card.dismissed is not None:
            gone_owner, gone_message = card.dismissed
            if (owner is not None and gone_owner is owner) or \
                    (not visible and gone_message == message):
                # dismissed during this work: its progress stays out of sight
                # (what the card shows meanwhile, an outcome, stays) until the
                # work is over (end_progress)
                return card
            card.dismissed = None        # another work's progress shows
        card.kwargs = kwargs
        card.on_action, card.on_cancel, card.owner = action, on_cancel, owner
        has_action = bool(action_text and action is not None)
        key = (message, level, detail, action_text, has_action, percent is not None,
               on_cancel is not None)
        unchanged = visible and card.layout_key == key
        if not unchanged:
            card.kind = level
            card.mark.set_level(level)
            card.message, card.detail_text = message, detail
            card.detail.setVisible(bool(detail))
            self._show_progress_row(card, percent is not None)
            card.action.setText(action_text)
            card.action.setVisible(has_action)
            card.cancel.setVisible(on_cancel is not None)
            card.cancel.setEnabled(True)
            card.restyle()
            burst = visible and now - card.updated_at < 1.0
            self._fit_activity(card, keep=card.size() if burst else None)
        card.layout_key = key
        if percent is not None:
            self._set_percent(card, percent)
        if card.level != level or not visible or (level == "warn" and not unchanged):
            card.shown_at = now
        card.level = level
        card.updated_at = now
        self._present(card)
        card.start_countdown(self._timeout(level, duration_ms, percent))
        return card

    @staticmethod
    def _set_percent(card, percent: int) -> None:
        if card.bar.maximum() != (0 if percent < 0 else 100):
            card.bar.setRange(0, 0 if percent < 0 else 100)
        if percent >= 0 and card.bar.value() != percent:
            card.bar.setValue(percent)
        card.percent.setText(f"{percent}%" if percent >= 0 else "")

    def progress(self, percent, *, detail=None, owner=None):
        """Move the activity card's bar to *percent* (and its detail line to
        *detail* when given) without laying it out again. None when the card
        shows no progress (none yet, replaced, dismissed) or another *owner*'s."""
        card = self._activity
        percent = self._percent(percent)
        for key, work in self._works.items():
            if percent is not None and (owner is None or key is owner):
                self._tell_progress(key, work["text"],
                                    work["detail"] if detail is None else detail,
                                    percent, work["on_cancel"])
        if not _alive(card) or percent is None or self._silent:
            return None
        pending = card.pending
        if pending is not None and pending.get("progress") is not None:
            if owner is None or pending.get("owner") is owner:
                pending["progress"] = percent    # shown with it after the hold
                if detail is not None:
                    pending["detail"] = detail
                return card
            return None
        if owner is not None and card.owner is not owner:
            return None
        if card.isHidden() or card.bar.isHidden():
            return None
        if detail is not None and detail != card.detail_text:
            return self._show_activity(**dict(card.kwargs, progress=percent, detail=detail))
        card.kwargs["progress"] = percent
        self._set_percent(card, percent)
        card.start_countdown(self._timeout(card.level, card.kwargs.get("duration_ms"),
                                           percent))
        return card

    def end_progress(self, owner, state: str = "done") -> None:
        """*owner*'s work is over (*state*: ``done``, ``failed`` or ``cancelled``):
        its progress (if the activity card still shows it, or holds it for later)
        goes."""
        work = self._works.pop(owner, None)
        if work is not None:
            self._emit_work(work, state)
        card = self._activity
        if not _alive(card):
            return
        if card.pending is not None and card.pending.get("owner") is owner:
            card.pending = None
            card.hold.stop()
        if card.dismissed is not None and card.dismissed[0] is owner:
            card.dismissed = None
        card.working.discard(owner)
        card.muted.discard(owner)
        if card.owner is owner:
            card.owner = None
            if not card.isHidden() and not card.bar.isHidden():
                self._hide(card)

    def _fit_activity(self, card, keep=None) -> None:
        """The activity card as wide as its message on one line, up to the
        widest allowed (less on a narrow window); longer text wraps."""
        card.ensurePolished()
        _invalidate(card.layout())
        label, detail = card.text, card.detail
        scale = _font_scale(label)
        chrome = _row_chrome(card.layout(), card.column)
        limit = self._limit(chrome, _ACTIVITY_TEXT, scale)
        metrics = label.fontMetrics()
        room = limit - _label_extra(label)
        lines = max(1, (self.window.height() - _ROOM_ACTIVITY) // max(1, metrics.lineSpacing()))
        label.setText(_shortened(_breakable(card.message, metrics, room), metrics, room,
                                 lines, "(shortened — the log has all of it)"))
        label.setMinimumWidth(0)
        label.setMaximumWidth(_QWIDGETSIZE_MAX)
        width = _one_line_width(label, limit)
        if not detail.isHidden():
            dm = detail.fontMetrics()
            droom = limit - _label_extra(detail)
            used = label.heightForWidth(min(limit, room + _label_extra(label))) // max(1, dm.lineSpacing())
            dlines = max(1, (self.window.height() - _ROOM_ACTIVITY) // max(1, dm.lineSpacing()) - used)
            detail.setText(_shortened(_breakable(card.detail_text, dm, droom), dm, droom,
                                      dlines, "(shortened — the log has all of it)"))
            detail.setMinimumWidth(0)
            detail.setMaximumWidth(_QWIDGETSIZE_MAX)
            width = max(width, _one_line_width(detail, limit))
        if not card.bar.isHidden():
            card.percent.setFixedWidth(card.percent.fontMetrics().horizontalAdvance("100%")
                                       + _label_extra(card.percent) + 2)
            width = max(width, min(limit, round(_PROGRESS_MIN * scale)))
        min_height = 0
        if keep is not None:             # a burst of updates: it only grows
            width = max(width, min(limit, keep.width() - chrome))
            min_height = keep.height()
        label.setFixedWidth(width)
        if not detail.isHidden():
            detail.setFixedWidth(width)
        _fit(card, chrome + width, min_height)

    def _limit(self, chrome: int, span, scale: float) -> int:
        """The widest a card's text column may be: the window's room less the
        side gaps, between *span*'s least and most."""
        most = round(span[1] * scale)
        # (never wider than the window: a card past its edge was cut there - the least width came first before)
        return max(40, min(most, self.window.width() - 2 * _SIDE - chrome))

    # ---- the saved card ----
    def saved(self, path: str, what: str = "file"):
        """The "<What> saved" card for the file at *path*: a green check, its
        name on one line (shortened in the middle when long, the full path in
        the tooltip), "in <folder> · <size>", and Open, Show in folder and
        Copy path. It goes after a while, a thin line counting down, and
        waits while the pointer is on it."""
        if not path or not _alive(self.window):
            return None
        what = (what or "file").strip()
        self._tell("ok", f"{what[:1].upper()}{what[1:]} saved", os.path.basename(path), path)
        if self._silent:
            return self
        card = _Card(self, "savedToast", "ok")
        card.show_line = True
        card.path = path
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 12, 8, 12 + _COUNTDOWN_PX)
        row.setSpacing(12)
        card.mark = _Badge("ok")
        row.addWidget(card.mark, 0, Qt.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        card.title = _label("toastTitle")
        card.title.setText(f"{what[:1].upper()}{what[1:]} saved")
        name = os.path.basename(path.rstrip("\\/")) or path
        card.body = _label("toastBody")         # (wrapped: a long name was cut in the middle)
        card.body.setText(name)
        card.body.setToolTip(f"<nobr>{html.escape(path)}</nobr>")   # never markup
        card.detail = _label("toastDetail")
        card.detail.setText(_saved_detail(path))
        for label in (card.title, card.body, card.detail):
            column.addWidget(label)
        card.buttons = QHBoxLayout()
        card.buttons.setContentsMargins(0, 8, 0, 0)
        card.buttons.setSpacing(6)
        card.buttons.addWidget(_button("Open", self._then_close(card, lambda: open_path(path)),
                                       primary=True))
        card.buttons.addWidget(_button("Show in folder",
                                       self._then_close(card, lambda: reveal_path(path))))
        card.buttons.addWidget(_button("Copy path", lambda: self.copy(path, "the path")))
        card.buttons.addStretch(1)
        column.addLayout(card.buttons)
        row.addLayout(column, 1)
        card.close_button = _close_button(lambda: self.dismiss(card))
        row.addWidget(card.close_button, 0, Qt.AlignTop)
        card.column = column
        card.label = card.title
        card.message = card.title.text()
        card.restyle()
        self._fit_saved(card, name)
        self._saved.append(card)
        while len(self._saved) > _MAX_SAVED:         # the oldest makes room
            self.dismiss(self._saved[0])
        self._present(card)
        card.start_countdown(_SAVED_S)
        return card

    def _fit_saved(self, card, name: str) -> None:
        card.ensurePolished()
        _invalidate(card.layout())
        scale = _font_scale(card.title)
        chrome = _row_chrome(card.layout(), card.column)
        floor = max(card.buttons.sizeHint().width(), round(_NOTE_TEXT[0] * scale))
        limit = max(self._limit(chrome, _NOTE_TEXT, scale), min(floor, round(_NOTE_TEXT[1] * scale)))
        width = min(limit, floor)
        for label in (card.title, card.detail):
            label.setMinimumWidth(0)
            label.setMaximumWidth(_QWIDGETSIZE_MAX)
            label.setText(_breakable(label.text().replace(_ZWSP, ""), label.fontMetrics(),
                                     limit - _label_extra(label)))
            width = max(width, _one_line_width(label, limit))
        body = card.body
        body.setMinimumWidth(0)
        body.setMaximumWidth(_QWIDGETSIZE_MAX)
        body.setText(_breakable(name, body.fontMetrics(), limit - _label_extra(body)))
        width = max(width, _one_line_width(body, limit))
        for label in (card.title, card.body, card.detail):
            label.setFixedWidth(width)
        _fit(card, chrome + width)

    def _then_close(self, card, action):
        def run():
            try:
                action()
            finally:
                if _alive(card):
                    self.dismiss(card)
        return run

    # ---- the error card ----
    def error(self, message: str, *, title: str = "Error", action_text: str = "Show log",
              action=None, duration_ms=None):
        """The error card at the bottom of the window: the message (shortened
        on screen when very long: Copy has all of it), Show log and Copy.
        Errors arriving while it is up update it and count."""
        if not message or not _alive(self.window):
            return None
        self._tell("error", message)
        if self._silent:
            return self
        card = self._error if _alive(self._error) else self._build_error()
        appearing = card.isHidden()
        card.count = 1 if appearing else card.count + 1
        card.title.setText(title if card.count == 1 else f"{title} ({card.count})")
        card.message = message
        card.on_action = action if action is not None else self.show_log
        card.action.setText(action_text)
        card.action.setVisible(bool(action_text and card.on_action is not None))
        card.restyle()
        card.ensurePolished()
        for label in (card.title, card.text):
            label.setMinimumWidth(0)
            label.setMaximumWidth(_QWIDGETSIZE_MAX)
        _invalidate(card.layout())
        scale = _font_scale(card.text)
        chrome = _row_chrome(card.layout(), card.column)
        room = self.window.width()
        width = min(round(_ERROR_WIDTH[1] * scale), max(round(_ERROR_WIDTH[0] * scale), room - 160))
        least = chrome + card.buttons.sizeHint().width()
        width = min(width, max(room - 2 * _SIDE, least))
        column = max(width - chrome, card.buttons.sizeHint().width())
        text_width = column - _label_extra(card.text)
        card.title.setFixedWidth(column)
        card.text.setFixedWidth(column)
        metrics = card.text.fontMetrics()
        lines = max(1, (self.window.height() - _ROOM_ERROR) // max(1, metrics.lineSpacing()))
        card.text.setText(_shortened(_breakable(message, metrics, text_width), metrics,
                                     text_width, lines,
                                     "(shortened — Copy or Show log has all of it)"))
        _fit(card, chrome + column)
        self._present(card)
        card.start_countdown(int(duration_ms) / 1000.0 if duration_ms else KINDS["error"][2])
        return card

    def _build_error(self):
        card = _Card(self, "errorToast", "error")
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 12, 8, 12)
        row.setSpacing(12)
        card.mark = _Badge("error")
        row.addWidget(card.mark, 0, Qt.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        card.title = _label("toastTitle", wrap=False)
        card.text = _label("toastBody")
        # selectable with the mouse, but never the keyboard's: the terminal keeps it
        card.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.text.setFocusPolicy(Qt.NoFocus)
        column.addWidget(card.title)
        column.addWidget(card.text)
        card.buttons = QHBoxLayout()
        card.buttons.setContentsMargins(0, 6, 0, 0)
        card.buttons.setSpacing(6)
        card.action = _button("", lambda: card.on_action and card.on_action(), primary=True)
        card.buttons.addWidget(card.action)
        # no keyboard focus, so Ctrl+C would reach the terminal: a Copy button
        card.copy = _button("Copy", lambda: self.copy(card.message, "the error message"))
        card.copy.setToolTip("Copy the error message")
        card.buttons.addWidget(card.copy)
        card.buttons.addStretch(1)
        column.addLayout(card.buttons)
        row.addLayout(column, 1)
        card.close_button = _close_button(lambda: self.dismiss(card))
        row.addWidget(card.close_button, 0, Qt.AlignTop)
        card.column = column
        card.label = card.text
        card.count = 0
        card.on_action = None
        self._error = card
        return card

    # ---- the clipboard ----
    def copy(self, text: str, what: str = "") -> None:
        """Put *text* on the clipboard and say so on the activity card."""
        text = text or ""
        QApplication.clipboard().setText(text)
        if not text:
            self.activity("Nothing to copy", level="warn")
            return
        if what:
            message = f"Copied {what}"
        else:
            lines = text.count("\n") + 1
            message = "Copied 1 line" if lines == 1 else f"Copied {lines} lines"
        self.activity(message, level="ok")

    # ---- showing and going ----
    def _present(self, card) -> None:
        self._raise(card)
        self._arrange(showing=card)
        card.show()
        card.raise_()

    def _hide(self, card) -> None:
        card.stop_countdown()
        card.hide()
        self._arrange()

    def _expired(self, card) -> None:
        if _alive(card):
            self.dismiss(card, by_user=False)

    def dismiss(self, toast, by_user: bool = True) -> None:
        """Take *toast* away (its × or its time is up)."""
        if not _alive(toast):
            return
        if toast is self._activity:
            if by_user and not toast.bar.isHidden():
                # this work's updates (its owner's) stay out of sight, and every
                # other work under way now too, each until it is over
                toast.dismissed = (toast.owner, toast.message)
                toast.muted |= set(toast.working)
            toast.hold.stop()
            toast.pending = None
            self._hide(toast)
        elif toast is self._error:
            self._hide(toast)
        else:
            if toast in self._saved:
                self._saved.remove(toast)
            if toast in self._order:
                self._order.remove(toast)
            toast.stop_countdown()
            toast.hide()
            toast.deleteLater()
            self._arrange()

    def clear(self) -> None:
        for toast in list(self.toasts):
            self.dismiss(toast)

    def _arrange(self, showing=None) -> None:
        """The error card centred at the bottom; a column at the bottom right:
        the saved cards, oldest lowest, the activity card on top. The column
        starts above the error card where the two would overlap, so no card
        covers another's text or buttons."""
        window = self.window
        if not _alive(window):
            return

        def shown(card):
            return _alive(card) and (card is showing or not card.isHidden())

        width, bottom = window.width(), window.height() - _BOTTOM
        try:
            bar = window.statusBar()
            if bar is not None and bar.isVisible():
                bottom -= bar.height()
        except Exception:
            pass
        error = self._error
        error_rect = None
        if shown(error):
            x = max(0, (width - error.width()) // 2)
            y = max(0, bottom - error.height())
            error.move(x, y)
            error_rect = QRect(x, y, error.width(), error.height())
        column = [card for card in self._saved if shown(card)]
        if shown(self._activity):
            column.append(self._activity)
        for card in column:
            x = max(0, width - _SIDE - card.width())
            y = bottom - card.height()
            if error_rect is not None and QRect(x, y, card.width(), card.height() + _GAP) \
                    .intersects(error_rect):
                y = min(y, error_rect.top() - _GAP - card.height())
            y = max(0, y)
            card.move(x, y)
            card.raise_()
            bottom = y - _GAP
        self._make_room([card for card in (error, *column) if shown(card)])

    def _make_room(self, cards) -> None:
        """Each native window over the page (a device's screen) leaves a hole where a card lies over it, and none without one."""
        SCREENS[:] = [screen for screen in SCREENS if _alive(screen)]
        for screen in SCREENS:
            try:
                area = screen.rect()
                screen._card_list = list(cards)
                holes = _holes(screen, cards)
                place_mask = getattr(screen, "place_mask", None)
                if callable(place_mask):
                    place_mask()                 # (the screen's own mask, with the holes in it)
                elif not holes.isEmpty():
                    screen.setMask(QRegion(area).subtracted(holes))
                elif not screen.mask().isEmpty():
                    screen.clearMask()
            except RuntimeError:             # (being deleted)
                continue

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if obj is self.window and event.type() == QEvent.Resize:
            self._arrange()
        return False


def _saved_detail(path: str) -> str:
    """ "in Desktop · 213.9 KB · 219,000 bytes": the folder's own name and the
    file's size with its exact bytes (just the folder when the size cannot be
    read)."""
    from .transfer_log import size_and_bytes
    folder = os.path.dirname(os.path.abspath(path))
    shown = os.path.basename(folder.rstrip("\\/")) or folder
    try:
        size = size_and_bytes(os.path.getsize(path))
    except (OSError, ValueError):
        size = ""
    return f"in {shown} · {size}" if size else f"in {shown}"


# --------------------------------------------------------------------------- #
# For any widget in the window
# --------------------------------------------------------------------------- #
def host_of(widget):
    """The :class:`ToastHost` of the NikShBridge window *widget* is in (also
    when that window is embedded in another application's), or None."""
    current = widget
    while current is not None:
        if not _alive(current):
            return None
        host = getattr(current, "_toasts", None)
        if isinstance(host, ToastHost):
            return host
        current = current.parentWidget()
    return None


def saved_toast(widget, path: str, what: str = "file"):
    """The "<What> saved" card for *path* in *widget*'s window (None outside one)."""
    host = host_of(widget)
    return host.saved(path, what) if host is not None else None


def activity_toast(widget, message: str, **options):
    """:meth:`ToastHost.activity` in *widget*'s window (None outside one)."""
    host = host_of(widget)
    return host.activity(message, **options) if host is not None else None


def activity_progress(widget, percent, *, detail=None, owner=None):
    """:meth:`ToastHost.progress` in *widget*'s window."""
    host = host_of(widget)
    return host.progress(percent, detail=detail, owner=owner) if host is not None else None


def end_progress(widget, owner, state: str = "done") -> None:
    """:meth:`ToastHost.end_progress` in *widget*'s window."""
    host = host_of(widget)
    if host is not None:
        host.end_progress(owner, state)


def error_toast(widget, message: str, **options):
    """:meth:`ToastHost.error` in *widget*'s window (None outside one)."""
    host = host_of(widget)
    return host.error(message, **options) if host is not None else None

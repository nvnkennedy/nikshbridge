"""How the ADB kind looks in the window: its icon and its pages' icons, and the stylesheet of ADB Central's pages.

Importing this module puts the kind into the window's tables (``glyphs.KINDS``, ``page_bar.PAGE_LOOKS``). Both looks have the same
colours; ADB Central's pages name their parts their own way, so each of them gets ADB Central's stylesheet, below the window's."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QPalette

from ...gui import glyphs, page_bar, qtutil, tidings
from ...gui import theme as window_theme
from . import busy, notices, theme

_line = glyphs._line
glyphs._GLYPHS.update({
    "device": (("rect", 7, 2.5, 10, 19, 2), _line((11, 18.5), (13, 18.5))),
    "remote": (("rect", 2.5, 4, 19, 13, 2), _line((8.5, 20.5), (15.5, 20.5)),
               ("fill", ((10, 7.5), (15.5, 10.5), (10, 13.5)))),
    "apps": (("rect", 3.5, 3.5, 7, 7, 1.5), ("rect", 13.5, 3.5, 7, 7, 1.5),
             ("rect", 3.5, 13.5, 7, 7, 1.5), ("rect", 13.5, 13.5, 7, 7, 1.5)),
    "call": (("fill", ((5, 3.5), (8.5, 3.5), (10.5, 8.5), (8, 10.5), (9.5, 13), (11, 14.5), (13.5, 16), (15.5, 13.5), (20.5, 15.5),
                       (20.5, 19), (18.5, 20.5), (13, 19), (8, 15.5), (5, 11), (3.5, 5.5))),),
    "displays": (("rect", 2.5, 5, 12, 9, 1.5), ("rect", 16.5, 5, 5, 9, 1.2), _line((8.5, 14), (8.5, 18.5)),
                 _line((5, 18.5), (19, 18.5)), _line((19, 14), (19, 18.5))),
})
KIND = "adb"
glyphs.KINDS.setdefault(KIND, ("device", "green"))
glyphs.KINDS.setdefault("screens", ("displays", "teal"))        # (the Screens tab)
page_bar.PAGE_LOOKS.update({"Remote": ("remote", "purple"), "Apps": ("apps", "orange"), "Phone": ("call", "green"),
                            "Displays": ("displays", "pink")})


# ---- what these pages tell a host program (their toasts, the progress of a copy, recordings) ----
def _pass_on(event, **facts):
    for key in ("toast", "progress"):            # (the window counts its own, too)
        if facts.get(key):
            facts[key] = f"adb-{facts[key]}"
    tidings.tell(event, facts)


def _press(key, action):
    call = notices.action(key, action)
    if call is not None:
        QTimer.singleShot(0, call)               # (after the answer: it may open a dialog)
    return call is not None


def _left_out(host):
    """Whether a host shows the toasts of *host*'s window itself."""
    if getattr(host, "_toasts_left_out", False):
        return True
    try:
        toasts = getattr(qtutil.owner_window(host), "_toasts", None)
    except (AttributeError, RuntimeError):
        return False
    return bool(getattr(toasts, "silent", False))


busy.on_event(_pass_on)
tidings.presses("adb", _press)
notices.left_out = _left_out


class _Dress(QObject):
    """Keeps one widget in ADB Central's stylesheet for the theme in force. The window sets its own stylesheet on a change of theme,
    and every widget below hears of it."""

    def __init__(self, widget):
        super().__init__(widget)
        self._name = None
        self.follow()
        widget.installEventFilter(self)

    def follow(self) -> None:
        name = window_theme.current_name()
        if name == self._name:
            return
        self._name = name
        widget, colours = self.parent(), theme.THEMES[name]
        palette = widget.palette()
        for role, key in ((QPalette.PlaceholderText, "placeholder"), (QPalette.Link, "accent_text"),
                          (QPalette.LinkVisited, "accent_text")):
            palette.setColor(role, QColor(colours[key]))
        widget.setPalette(palette)
        widget.setStyleSheet(window_theme.sized(theme.stylesheet(name)))       # (a host program may ask for larger text)

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if event.type() in (QEvent.StyleChange, QEvent.PaletteChange) and window_theme.current_name() != self._name:
            qtutil.single_shot(0, self, self.follow)     # (not in the middle of Qt's own walk over the widgets)
        return False


def dress(widget):
    """*widget*, and what is or comes inside it, in the look of ADB Central's pages, following the window's theme."""
    if getattr(widget, "_dress", None) is None:
        widget.setAttribute(Qt.WA_StyledBackground, True)
        widget._dress = _Dress(widget)
    return widget


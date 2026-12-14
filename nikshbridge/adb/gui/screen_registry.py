"""One screen per device display: where each running screen is shown.

Device Control, the (IVI) Displays tab and the Screens tab can all show a
device display's screen (scrcpy embedded in the page, a separate scrcpy window,
or ADB screencap frames).  Two of them on the same display would make the
device run a second scrcpy server for the same picture.  So each running
screen is registered here under ``(device, display id)``: a start elsewhere
does not launch another one, it says where the screen runs and offers to go
there.  Stopping the screen, closing its page or the device going away frees
the display.

A holder is the :class:`~nikshbridge.adb.gui.mirror_panel.MirrorPanel` that runs the
screen.  It counts only while it still runs one (its ``holds_screen()``): a
panel that stopped or closed without saying so never blocks a start.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QStackedWidget, QTabWidget

from .fileutil import _alive


def device_key(handler):
    """What a device is known by here: its adb serial, with the adb server in
    front for a device of another PC's server (whose serials may repeat this
    PC's).  None when the handler has no serial yet."""
    serial = str(getattr(handler, "serial", None) or "").strip()
    if not serial:
        return None
    config = getattr(handler, "config", None)
    server = str(getattr(config, "adb_server_host", None) or "").strip()
    if server:
        port = getattr(config, "adb_server_port", None) or 5037
        return f"{server}:{port}/{serial}"
    return serial


def screen_key(handler, display_id):
    """``(device, display id)`` of a screen; display 0 is the default display
    (a start that names no display).  None for a device without a serial."""
    device = device_key(handler)
    if device is None:
        return None
    try:
        display = int(display_id or 0)
    except (TypeError, ValueError):
        display = 0
    return (device, display)


class ScreenRegistry(QObject):
    """The running screens, by ``(device, display id)``."""

    # A screen started or stopped somewhere: pages that show where a screen
    # runs look again.
    changed = Signal()
    # A device (its device_key) rebooted or was unplugged: every panel that
    # shows one of its screens ends it, also those that hold no display here
    # (a camera view, a paused screen).
    device_gone = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._holders = {}

    @staticmethod
    def _live(owner) -> bool:
        if owner is None or not _alive(owner):
            return False
        holds = getattr(owner, "holds_screen", None)
        if not callable(holds):
            return True
        try:
            return bool(holds())
        except RuntimeError:  # deleted meanwhile
            return False

    def holder(self, key, exclude=None):
        """The panel that runs *key*'s screen, unless it is *exclude*; None
        when no other panel runs it."""
        if key is None:
            return None
        owner = self._holders.get(key)
        if owner is None:
            return None
        if not self._live(owner):
            del self._holders[key]
            return None
        return None if owner is exclude else owner

    def hold(self, key, owner) -> bool:
        """*owner* runs *key*'s screen from now on (any other display it held
        is freed).  False, and nothing changes, when another panel runs it."""
        if key is None or owner is None:
            return False
        if self.holder(key, exclude=owner) is not None:
            return False
        changed = False
        for other_key, other in list(self._holders.items()):
            if other is owner and other_key != key:
                del self._holders[other_key]
                changed = True
        if self._holders.get(key) is not owner:
            self._holders[key] = owner
            changed = True
        if changed:
            self.changed.emit()
        return True

    def release(self, owner) -> None:
        """*owner* runs no screen any more."""
        keys = [key for key, other in self._holders.items() if other is owner]
        for key in keys:
            del self._holders[key]
        if keys:
            self.changed.emit()

    def release_device(self, device) -> None:
        """The device went away: every display of it is free."""
        keys = [key for key in self._holders if key[0] == device]
        for key in keys:
            del self._holders[key]
        if keys:
            self.changed.emit()

    def held(self) -> dict:
        """``{(device, display id): panel}`` of the screens that run now."""
        for key in list(self._holders):
            self.holder(key)  # (drops a holder that stopped without saying so)
        return dict(self._holders)


_REGISTRY = None


def registry() -> ScreenRegistry:
    """The registry every page of this process shares."""
    global _REGISTRY
    if _REGISTRY is None or not _alive(_REGISTRY):
        _REGISTRY = ScreenRegistry()
    return _REGISTRY


def _tab_pages(widget) -> list:
    """``(tab widget, page)`` for every tab page *widget* is in, innermost
    first: a device page in its device tab, the device tab in the window."""
    pages = []
    current = widget
    while current is not None:
        parent = current.parentWidget()
        if isinstance(parent, QStackedWidget) and isinstance(parent.parentWidget(), QTabWidget):
            pages.append((parent.parentWidget(), current))
        current = parent
    return pages


def _session_in_grid(pages, widget):
    """The session *widget* is in when its tab is the Pinned one (sessions side
    by side: session_grid.py), else None.  *pages*: its :func:`_tab_pages`."""
    page = pages[-1][1] if pages else None
    return page.session_of(widget) if getattr(page, "is_session_grid", False) else None


def _tab_text(tabs, page) -> str:
    return tabs.tabText(tabs.indexOf(page)).replace("&", "").strip()


def place_name(owner, viewer=None) -> str:
    """Where *owner* shows its screen, for a sentence: "the vivo V2318 tab"
    (its tab in the window); "the Device Control page" when *viewer* (the
    page that asks) is in that same tab; else "another window"."""
    try:
        pages = _tab_pages(owner)
        seen_from = _tab_pages(viewer) if viewer is not None else []
        session, viewed = _session_in_grid(pages, owner), _session_in_grid(seen_from, viewer)
    except RuntimeError:
        pages, seen_from, session, viewed = [], [], None, None
    if session is not None and session is not viewed:
        return f"{owner.window().page_title(session)}, side by side in the Pinned tab"
    if len(pages) > 1 and seen_from and seen_from[-1] == pages[-1]:
        text = _tab_text(*pages[-2])
        if text:
            return f"the {text} page"
    if pages:
        text = _tab_text(*pages[-1])
        if text:
            return f"the {text} tab"
    return "another window"


def reveal(owner) -> bool:
    """Bring *owner*'s screen into view: its tab, the page it is on, and its
    window to the front.  False when it is gone."""
    if owner is None or not _alive(owner):
        return False
    pages, window = _tab_pages(owner), owner.window()
    for tabs, page in reversed(pages):  # the window's tab first
        tabs.setCurrentWidget(page)
    session = _session_in_grid(pages, owner)
    if session is not None:
        window.show_page(session)  # (its cell, if another one is maximized)
    if window is not None:
        if window.isMinimized():
            window.showNormal()
        window.raise_()
        window.activateWindow()
    return True

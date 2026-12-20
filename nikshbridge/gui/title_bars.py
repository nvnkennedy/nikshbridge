"""Windows: the title bars of NikShBridge's own windows (dialogs, the desktop
app's window) are dark with the Black theme and light with the White one. A
light title bar over a black dialog stood out. Only in a process of Shell
Central's own (the desktop app, a host's child process): in a host's process
the windows are the host's to decide."""
from __future__ import annotations

import os

_DARK_MODE = (20, 19)        # DWMWA_USE_IMMERSIVE_DARK_MODE (19 before Windows 10 20H1)


def follow(app) -> None:
    """From now on each window of ours that gets the keyboard takes the theme's
    title bar (a dialog gets it as it comes up)."""
    if os.name != "nt" or app is None or getattr(follow, "_on", None) is app:
        return
    follow._on = app
    app.focusWindowChanged.connect(_window_in_front)


def _window_in_front(window) -> None:
    if window is None:
        return
    try:
        if window.parent() is not None:  # (a window inside another: no title bar)
            return
        handle = int(window.winId())
    except RuntimeError:                 # (being deleted)
        return
    from . import theme
    set_dark(handle, not theme.is_light(theme.current_name()))


def set_dark(handle: int, dark: bool) -> bool:
    """The title bar of top-level window *handle*: dark or light. A title bar that changes is drawn anew at once
    (:func:`_redraw_title`); one that already is so is left alone (no flicker at each focus change)."""
    if os.name != "nt" or not handle:
        return False
    if is_dark(handle) is dark:
        return True
    for attribute in _DARK_MODE:
        if _dwm_set(handle, attribute, 1 if dark else 0):
            _redraw_title(handle)
            return True
    return False


def is_dark(handle: int):
    """Whether the title bar of *handle* is dark now; None where it cannot be read."""
    if os.name != "nt" or not handle:
        return None
    for attribute in _DARK_MODE:
        value = _dwm_get(handle, attribute)
        if value is not None:
            return bool(value)
    return None


def _dwm_set(handle: int, attribute: int, value: int) -> bool:
    import ctypes
    from ctypes import wintypes
    number = ctypes.c_int(value)
    return ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(wintypes.HWND(handle), attribute, ctypes.byref(number),
                                                         ctypes.sizeof(number)) == 0


def _dwm_get(handle: int, attribute: int):
    import ctypes
    from ctypes import wintypes
    number = ctypes.c_int(0)
    if ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(wintypes.HWND(handle), attribute, ctypes.byref(number),
                                                     ctypes.sizeof(number)) == 0:
        return number.value
    return None


def _redraw_title(handle: int) -> None:
    """Draw the title bar of *handle* anew now. Windows does so by itself only when the window is activated again: until
    then the title's text kept the old colours, unreadable on the new background (the user, 20.12.: "the text in the header
    is not seen in dark mode randomly and unless brought up into view")."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    hwnd = wintypes.HWND(handle)
    # the frame anew (no move, no size, no Z order, no activation)
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    # and its caption in the state it is in: WM_NCACTIVATE the other way, then back
    active = bool(user32.GetActiveWindow() == handle)
    user32.SendMessageW(hwnd, 0x0086, int(not active), 0)
    user32.SendMessageW(hwnd, 0x0086, int(active), 0)

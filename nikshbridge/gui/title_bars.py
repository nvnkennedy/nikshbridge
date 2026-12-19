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
    """The title bar of top-level window *handle*: dark or light."""
    if os.name != "nt" or not handle:
        return False
    import ctypes
    from ctypes import wintypes
    dwm = ctypes.WinDLL("dwmapi")
    value = ctypes.c_int(1 if dark else 0)
    for attribute in _DARK_MODE:
        if dwm.DwmSetWindowAttribute(wintypes.HWND(handle), attribute, ctypes.byref(value),
                                     ctypes.sizeof(value)) == 0:
            return True
    return False

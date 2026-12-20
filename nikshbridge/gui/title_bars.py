"""Windows: the title bars of NikShBridge's own windows (dialogs, the desktop
app's window) are dark with the Black theme and light with the White one. A
light title bar over a black dialog stood out. Only in a process of NikShBridge's
own (the desktop app, a host's child process): in a host's process the windows
are the host's to decide."""
from __future__ import annotations

import os

_DARK_MODE = (20, 19)        # DWMWA_USE_IMMERSIVE_DARK_MODE (19 before Windows 10 20H1)


def follow(app) -> None:
    """From now on Qt makes each window of ours with the theme's title bar, before it is on screen (it was set when a window got
    the keyboard: after it was on screen, and one that never got it kept Windows' own); a theme switch changes those open
    (:func:`theme_changed`); and a window that comes on screen has its title drawn once more (:func:`_watch_shown`)."""
    if os.name != "nt" or app is None or getattr(follow, "_on", None) is app:
        return
    follow._on = app
    _ask_qt(app)
    app.focusWindowChanged.connect(_window_in_front)
    _watch_shown()


def theme_changed(name=None) -> None:
    """The theme changed (to *name*; None: the one in force): every window of ours takes its title bar now, and those on screen
    are drawn anew (they waited for each to be activated again)."""
    app = getattr(follow, "_on", None)
    if os.name != "nt" or app is None:
        return
    dark = _dark(name)
    _ask_qt(app, dark)
    from PySide6.QtCore import QTimer
    for window in app.topLevelWindows():
        try:
            if window.isVisible() and window.parent() is None:
                handle = int(window.winId())
                set_dark(handle, dark)
                QTimer.singleShot(0, lambda h=handle: _redraw_title(h))
        except RuntimeError:
            pass


def _dark(name=None) -> bool:
    from . import theme
    return not theme.is_light(name or theme.current_name())


def _ask_qt(app, dark=None) -> None:
    """Qt's own colour scheme as the theme's: Qt makes each new window's title bar so, and changes those open (Windows'
    dark or light mode for the rest of the process too: its standard dialogs)."""
    try:
        from PySide6.QtCore import Qt
        dark = _dark() if dark is None else dark
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    except (AttributeError, RuntimeError):   # (a Qt before 6.8: the focus still sets it)
        pass


_hook = None


def _watch_shown() -> None:
    """A window of this process that comes on screen has its title drawn once more, as it is. A dark one that came up behind
    another program had its title's text in the colours of a light one, unreadable, until it was activated (the user, 20.12.:
    "not seen in dark mode randomly and unless brought up into view")."""
    global _hook
    if _hook is not None:
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    kind = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG,
                              wintypes.DWORD, wintypes.DWORD)
    function = kind(_shown)
    hook = user32.SetWinEventHook
    hook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, kind, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    hook.restype = wintypes.HANDLE
    # EVENT_OBJECT_SHOW, of this process only, delivered by this thread's message loop (WINEVENT_OUTOFCONTEXT)
    handle = hook(0x8002, 0x8002, None, function, os.getpid(), 0, 0)
    _hook = (handle, function)               # (the function is kept: Windows calls it)


def _shown(_hook, _event, window, what, child, _thread, _time) -> None:
    if not window or what != 0 or child != 0:           # (the window itself, not a part of it)
        return
    handle = int(window) if not isinstance(window, int) else window
    if not _has_title(handle):
        return
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, lambda: _redraw_title(handle) if _has_title(handle) else None)


def _has_title(handle: int) -> bool:
    """A top-level window of ours, still there, with a title bar (not a menu, a tooltip, a frameless window)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    hwnd = wintypes.HWND(handle)
    if not user32.IsWindow(hwnd) or (user32.GetAncestor(hwnd, 2) or 0) != handle:      # GA_ROOT
        return False
    return user32.GetWindowLongW(hwnd, -16) & 0x00C00000 == 0x00C00000         # GWL_STYLE, WS_CAPTION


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
    # and its caption in the state it is in: WM_NCACTIVATE the other way, then back (in front: the window in the foreground)
    user32.GetForegroundWindow.restype = wintypes.HWND
    active = bool((user32.GetForegroundWindow() or 0) == handle)
    user32.SendMessageW(hwnd, 0x0086, int(not active), 0)
    user32.SendMessageW(hwnd, 0x0086, int(active), 0)

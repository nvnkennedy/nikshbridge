"""Embedded scrcpy mirror — the scrcpy window lives INSIDE a tab instead of a
separate floating window.

On Windows this launches scrcpy borderless, finds its window by a unique title,
and reparents it (Win32 ``SetParent``) into a Qt container that follows resizes.
If embedding can't work (non-Windows, scrcpy not found, or — common over Remote
Desktop — no GPU/decoder for scrcpy), it cleanly falls back to an external
window and says so, so you're never stuck."""

from __future__ import annotations

import atexit
import itertools
import logging
import os
import re
import threading
import time

from PySide6.QtCore import (Qt, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, QThread,
                            Signal, QTimer)
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QKeySequence, QPainter, QPen, QRegion
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QComboBox,
                               QCheckBox, QInputDialog, QMessageBox, QFileDialog, QToolButton,
                               QMenu, QDialog, QGridLayout, QProgressBar, QScrollBar, QStatusBar)
from PySide6.QtGui import QAction

from ..config import ScrcpyOptions
from ..exceptions import ADBNotFoundError
from ..results import OperationResult
from ..scrcpy import AUDIO_FAILURES, scrcpy_failure
from . import busy
from . import scrcpy_watch
from . import picture_watch
from . import screen_limit
from . import screen_registry
from . import settings as settings_mod
from . import window_ties
from .device_commands import DeviceCommandDispatcher, command_error, input_display
from .fileutil import download_dir, saved_dialog
from .flowlayout import ToolbarFlowLayout
from .icons import icon as _icon
from .qtutil import FunctionThread, close_jobs, elided, park_thread, run_job, thread_running
from .record_bar import RecordBar
from .session_drawer import COVER_CHANGED
from .session_grid import frame_cell_of

_log = logging.getLogger(__name__)

_IS_WIN = os.name == "nt"


# --------------------------------------------------------------------------- #
# Win32 window reparenting helpers (best-effort, guarded)
# --------------------------------------------------------------------------- #
def _win_api():
    import ctypes
    from ctypes import wintypes

    u = ctypes.windll.user32
    u.FindWindowW.restype = wintypes.HWND
    u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u.SetParent.restype = wintypes.HWND
    u.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
    u.GetParent.restype = wintypes.HWND
    u.GetParent.argtypes = [wintypes.HWND]
    u.MoveWindow.argtypes = [
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.BOOL,
    ]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    # declare argtypes explicitly: without them ctypes defaults the HWND arg to
    # a 32-bit int and truncates a 64-bit handle on win64
    u.GetWindowRect.restype = wintypes.BOOL
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    # style + focus plumbing for a REAL child-window embed
    long_ptr = ctypes.c_ssize_t
    get_l = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
    set_l = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
    get_l.restype = long_ptr
    get_l.argtypes = [wintypes.HWND, ctypes.c_int]
    set_l.restype = long_ptr
    set_l.argtypes = [wintypes.HWND, ctypes.c_int, long_ptr]
    u.SetWindowPos.restype = wintypes.BOOL
    u.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    u.SetFocus.restype = wintypes.HWND
    u.SetFocus.argtypes = [wintypes.HWND]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.AttachThreadInput.restype = wintypes.BOOL
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    u.GetAncestor.restype = wintypes.HWND
    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p]
    u.GetFocus.restype = wintypes.HWND
    u.GetFocus.argtypes = []
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetForegroundWindow.argtypes = []
    u.IsChild.restype = wintypes.BOOL
    u.IsChild.argtypes = [wintypes.HWND, wintypes.HWND]
    u.IsWindow.restype = wintypes.BOOL
    u.IsWindow.argtypes = [wintypes.HWND]
    u.IsWindowVisible.restype = wintypes.BOOL
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.EnableWindow.restype = wintypes.BOOL
    u.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    u.IsWindowEnabled.restype = wintypes.BOOL
    u.IsWindowEnabled.argtypes = [wintypes.HWND]
    u.GetClientRect.restype = wintypes.BOOL
    u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.SendMessageTimeoutW.restype = wintypes.LPARAM
    u.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    return ctypes, u


_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_WS_EX_NOPARENTNOTIFY = 0x00000004
_WM_PARENTNOTIFY = 0x0210
# WM_PARENTNOTIFY's LOWORD(wParam) for a mouse button pressed over a child
# window: WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN and
# WM_POINTERDOWN (pen / touch).
_PARENTNOTIFY_BUTTON_DOWN = frozenset((0x0201, 0x0204, 0x0207, 0x020B, 0x0246))
_WS_CHILD = 0x40000000
_WS_POPUP = 0x80000000
_WS_CAPTION = 0x00C00000
_WS_THICKFRAME = 0x00040000
_WS_CLIPCHILDREN = 0x02000000
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_GA_PARENT = 1
_GA_ROOT = 2
_WM_NULL = 0x0000
_SMTO_ABORTIFHUNG = 0x0002
# How long the UI thread asks scrcpy's window to answer (see _answering), and
# how long a window that did not is then left alone before it is asked again.
_ANSWER_TIMEOUT_MS = 150
_SILENT_RETRY_S = 1.0
# The stop worker's question (_post_close) may take longer: it is off the UI.
_CLOSE_ANSWER_TIMEOUT_MS = 1000
_silent_until = {}  # window handle -> time.monotonic() it may be asked again


def _answering(hwnd, timeout_ms=_ANSWER_TIMEOUT_MS) -> bool:
    """Whether a message sent to *hwnd* now would be handled promptly.

    Moving, sizing, restyling or re-parenting scrcpy's window, and moving the
    keyboard focus to or from it, send it a message and wait for the answer.
    A scrcpy whose window thread hangs (a device disconnecting, a stuck
    decoder or GPU driver) never answers, and NikShBridge used to wait with it.
    SWP_ASYNCWINDOWPOS does not help: the embedded window shares its input
    queue with ours, so Windows handles even that call synchronously.

    So the window is asked first, with a WM_NULL that waits at most
    *timeout_ms* (Windows answers at once for a thread it already considers
    hung).  A window that did not answer is not asked again for
    _SILENT_RETRY_S: a hung scrcpy costs a caller one short wait a second at
    most.  A window of the calling thread, or one that is gone, counts as
    answering, since nothing would wait on it.
    """
    if not _IS_WIN or not hwnd:
        return True
    try:
        ctypes, u = _win_api()
        hwnd = int(hwnd)
        if not u.IsWindow(hwnd):
            return True
        if int(u.GetWindowThreadProcessId(hwnd, None) or 0) == threading.get_native_id():
            return True
        now = time.monotonic()
        if _silent_until.get(hwnd, 0.0) > now:
            return False
        result = ctypes.c_size_t()
        if u.SendMessageTimeoutW(
            hwnd, _WM_NULL, 0, 0, _SMTO_ABORTIFHUNG, int(timeout_ms), ctypes.byref(result)
        ):
            _silent_until.pop(hwnd, None)
            return True
        if len(_silent_until) > 64:  # handles of windows long gone
            _silent_until.clear()
        _silent_until[hwnd] = now + _SILENT_RETRY_S
        return False
    except Exception:
        return True


def _set_restype(fn, restype) -> None:
    """Declare a pointer-sized return (ctypes defaults to a 32-bit C int)."""
    try:
        fn.restype = restype
    except (AttributeError, TypeError):  # plain Python test doubles
        pass


def _reparent(child_hwnd, parent_hwnd, w, h):
    """Adopt the scrcpy/SDL window as a real Win32 child (WS_CHILD) — the same
    approach every embedder (VLC, mpv, Chromium plugin host) uses.

    A window is only a first-class part of the parent's focus/activation chain
    when it carries the WS_CHILD style; a bare SetParent leaves it a top-level
    popup that Windows activates separately, so a real click into it fights the
    parent for activation. Converting to WS_CHILD is what lets a mouse click
    route keyboard focus to it normally.

    A click on the child sends WM_PARENTNOTIFY to the container, so the child
    must not carry WS_EX_NOPARENTNOTIFY. That notification hands Win32 keyboard
    focus to the SDL child (scrcpy then injects keys itself); only if Windows
    refuses does the container keep the keyboard and forward keys over ADB.

    Order matters. Win32 documents that WS_CHILD must be set (and WS_POPUP
    cleared) *before* ``SetParent`` when adopting a top-level window, and
    ``GetParent`` of a WS_POPUP window returns its *owner* — none — rather than
    the window it was just attached to. Checking ``GetParent`` straight after
    ``SetParent`` therefore always "failed" for scrcpy's borderless popup and
    pushed every embed out into a separate window. The attachment is verified
    with ``GetAncestor(GA_PARENT)``, which reports the real parent for any style.
    """
    import ctypes

    _ctypes, u = _win_api()
    getter = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
    setter = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
    _set_restype(u.GetAncestor, ctypes.c_void_p)
    style = getter(child_hwnd, _GWL_STYLE)
    style = (style | _WS_CHILD) & ~(_WS_POPUP | _WS_CAPTION | _WS_THICKFRAME)
    setter(child_hwnd, _GWL_STYLE, style)
    u.SetParent(child_hwnd, parent_hwnd)
    if int(u.GetAncestor(child_hwnd, _GA_PARENT) or 0) != int(parent_hwnd):
        raise OSError("Windows rejected the scrcpy child-window attachment")
    if getter(child_hwnd, _GWL_STYLE) & _WS_CHILD == 0:
        raise OSError("Windows did not apply the embedded-window style")
    # A click on the video reaches the container only as WM_PARENTNOTIFY.
    ex_style = getter(child_hwnd, _GWL_EXSTYLE)
    if ex_style & _WS_EX_NOPARENTNOTIFY:
        setter(child_hwnd, _GWL_EXSTYLE, ex_style & ~_WS_EX_NOPARENTNOTIFY)
    if not u.SetWindowPos(
        child_hwnd,
        None,
        0,
        0,
        max(1, w),
        max(1, h),
        _SWP_NOZORDER | _SWP_FRAMECHANGED,
    ):
        raise OSError("Windows could not size the embedded scrcpy window")
    u.ShowWindow(child_hwnd, 5)  # SW_SHOW


def _focus_window(hwnd) -> bool:
    """Give keyboard focus to a native (cross-process) scrcpy window.

    Brings the owner window forward, then — because SetFocus only acts within
    the caller thread's input queue — attaches to the scrcpy window's input
    thread before focusing it. Do not synthesize Alt here: Qt treats it as a
    menu activation and may route the next key to Help/Documentation."""
    if not hwnd or not _answering(hwnd):
        return False  # (focusing a window that does not answer waits with it)
    try:
        ctypes, u = _win_api()
        k = ctypes.windll.kernel32
        # 1) the toolbar/device click already makes NikShBridge foreground. Restore
        #    its owner without sending Alt, which activates Qt's menu bar.
        top = u.GetAncestor(hwnd, 2) if hasattr(u, "GetAncestor") else 0  # GA_ROOT
        if top:
            u.SetForegroundWindow(top)
        # 2) attach to the scrcpy thread's input queue, then focus its window
        target_tid = u.GetWindowThreadProcessId(hwnd, None)
        my_tid = k.GetCurrentThreadId()
        attached = False
        with window_ties.joining():
            if target_tid and target_tid != my_tid:
                attached = bool(u.AttachThreadInput(my_tid, target_tid, True))
            u.SetFocus(hwnd)
            focused = int(u.GetFocus() or 0) == int(hwnd)
            if attached:
                u.AttachThreadInput(my_tid, target_tid, False)
        return focused
    except Exception:
        return False


def _claim_native_focus(hwnd) -> bool:
    """Give Win32 keyboard focus to one of this thread's own windows.

    A click on the embedded scrcpy video can leave the keyboard with SDL's child
    window (another process, whose input queue the parent/child link attaches
    to ours).  Qt's ``setFocus`` alone does not move Win32 focus back, so do it
    explicitly for the container HWND.  Nothing is done while the focus is
    with a window that does not answer (see :func:`_answering`).
    """
    if not _IS_WIN or not hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        current = int(u.GetFocus() or 0)
        if current != int(hwnd):
            if not _answering(current):
                return False
            u.SetFocus(hwnd)
        return int(u.GetFocus() or 0) == int(hwnd)
    except Exception:
        return False


def _focus_embedded_child(child_hwnd, parent_hwnd) -> bool:
    """Give Win32 keyboard focus to scrcpy's embedded SDL child window.

    With the focus there Windows delivers keys to scrcpy itself, which injects
    them over its control socket: fast, with correct key repeat and release,
    and no adb process per key.  The child belongs to another process, so this
    attaches to its input thread (as :func:`_focus_window` does, but with no
    foreground change and no Alt nudge), checks ``GetFocus`` while attached,
    and after detaching confirms this thread's keyboard input still reaches
    the child.  Returns False when Windows refuses; the caller then keeps the
    keyboard in the container and uses the ADB route.

    When the container's own HWND holds the focus, it is parked on the
    top-level window first: Qt reads focus moving from a native widget
    straight to its foreign child as the whole application losing activation,
    after which clicks no longer focus NikShBridge's widgets.

    A child (or a window holding the focus) that does not answer is left
    alone, as a refusal: moving the focus would wait with it.
    """
    if not _IS_WIN or not child_hwnd or not parent_hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        child, parent = int(child_hwnd), int(parent_hwnd)
        if not u.IsChild(parent, child):
            return False  # a stale handle, or no longer embedded here
        current = int(u.GetFocus() or 0)
        if current == child:
            return True
        if not (_answering(child) and _answering(current)):
            return False
        target_tid = int(u.GetWindowThreadProcessId(child, None) or 0)
        if not target_tid:
            return False
        if current == parent:
            root = int(u.GetAncestor(parent, _GA_ROOT) or 0)
            if root and root != parent:
                u.SetFocus(root)
        my_tid = int(threading.get_native_id())
        attached = False
        with window_ties.joining():
            if target_tid != my_tid:
                attached = bool(u.AttachThreadInput(my_tid, target_tid, True))
            try:
                u.SetFocus(child)
                focused = int(u.GetFocus() or 0) == child
            finally:
                if attached:
                    u.AttachThreadInput(my_tid, target_tid, False)
        return focused and int(u.GetFocus() or 0) == child
    except Exception:
        return False


def _focus_owner_answering() -> bool:
    """False while the Win32 keyboard focus is with a window that does not
    answer (a stuck scrcpy that had the keyboard).  Any focus change then
    waits for that window, Qt's own ``setFocus`` on a native widget too."""
    if not _IS_WIN:
        return True
    try:
        _ctypes, u = _win_api()
        return _answering(int(u.GetFocus() or 0))
    except Exception:
        return True


def _release_child_focus(child_hwnd, target_hwnd, *, if_lost=False) -> bool:
    """Move Win32 keyboard focus from the embedded SDL child to *target_hwnd*.

    Acts only while the child still holds the focus, so it never takes the
    keyboard from any other window.  With *if_lost* it also acts when no
    window has the focus (the child was just destroyed): keys typed into a
    focus-less active window arrive as system keys and open Qt menus.
    A child that does not answer keeps the focus (taking it would wait with
    it; see :func:`_answering`).  Returns whether the focus was moved.
    """
    if not _IS_WIN or not child_hwnd or not target_hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        current = int(u.GetFocus() or 0)
        if current != int(child_hwnd) and not (if_lost and current == 0):
            return False
        if current and not _answering(current):
            return False
        u.SetFocus(int(target_hwnd))
        return int(u.GetFocus() or 0) == int(target_hwnd)
    except Exception:
        return False


def _is_child_button_down(event_type, message) -> bool:
    """True for a WM_PARENTNOTIFY reporting a mouse button pressed over a child
    window — for the embed container, a click on the scrcpy video."""
    if not _IS_WIN:
        return False
    try:
        kind = event_type.data() if hasattr(event_type, "data") else bytes(event_type)
        if kind != b"windows_generic_MSG":
            return False
        address = int(message)
        if not address:
            return False
        from ctypes import wintypes

        msg = wintypes.MSG.from_address(address)
        return (
            msg.message == _WM_PARENTNOTIFY
            and (int(msg.wParam or 0) & 0xFFFF) in _PARENTNOTIFY_BUTTON_DOWN
        )
    except Exception:
        return False


def _let_mouse_through(hwnd, through: bool) -> bool:
    """Make the scrcpy window *hwnd* let the mouse through to the window it
    lies in (*through*), or take it again.  Windows gives a disabled child
    window no mouse input: the hit test passes it by, as WindowFromPoint does,
    and the wheel, the clicks and the cursor go to its parent, NikShBridge's
    own window.  Its keyboard input is left alone (a key let go reaches it as
    before).  No hook, nothing injected."""
    if not _IS_WIN or not hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        if not u.IsWindow(int(hwnd)) or not _answering(hwnd):
            return False  # (EnableWindow waits for the window to take WM_ENABLE)
        u.EnableWindow(int(hwnd), not through)
        return bool(u.IsWindowEnabled(int(hwnd))) != bool(through)
    except Exception:
        return False


def _switched_off(hwnd) -> bool:
    """Whether the window *hwnd* is there and takes no mouse (it lets it
    through, see :func:`_let_mouse_through`).  Asks Windows, not the window."""
    if not _IS_WIN or not hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        return bool(u.IsWindow(int(hwnd))) and not u.IsWindowEnabled(int(hwnd))
    except Exception:
        return False


def _switch_on_later(hwnd, tries=40) -> None:
    """Switch *hwnd* on again once it answers (it leaves this panel, so no
    look of the panel's does it): asked four times a second, for ten seconds."""
    if tries > 0 and _switched_off(hwnd) and not _let_mouse_through(hwnd, False):
        QTimer.singleShot(250, lambda: _switch_on_later(hwnd, tries - 1))


def _key_is_down(*codes) -> bool:
    """Whether one of the keys or mouse buttons *codes* is held down now, as
    the hardware has it: what the message queue says can be old, when the
    release went to another window."""
    return any(_win_api()[1].GetAsyncKeyState(code) & 0x8000 for code in codes)


# Ctrl, Alt, Shift and Windows, left and right: (the key as the hardware has
# it, the key a message names, its scan code, whether it is an "extended" one).
_MODIFIERS = ((0xA2, 0x11, 0x1D, 0), (0xA3, 0x11, 0x1D, 1), (0xA4, 0x12, 0x38, 0), (0xA5, 0x12, 0x38, 1),
              (0xA0, 0x10, 0x2A, 0), (0xA1, 0x10, 0x36, 0), (0x5B, 0x5B, 0x5B, 1), (0x5C, 0x5C, 0x5C, 1))


def _held_modifiers() -> frozenset:
    """The modifier keys held down now (see :func:`_key_is_down`)."""
    if not _IS_WIN or QGuiApplication.platformName() != "windows":
        return frozenset()
    return frozenset(key for key, *_rest in _MODIFIERS if _key_is_down(key))


def _let_go_of_keys(hwnd) -> None:
    """Tell the scrcpy window *hwnd* that every modifier not held any more is
    up.  A window forgets its keys when it loses the keyboard; scrcpy's does
    not notice that inside another program's, and a key let go elsewhere
    (Alt+Tab) stayed down for it.  With Alt "held", each letter is one of
    scrcpy's shortcuts: z pauses the picture for good, o turns the device's
    screen off; with Ctrl "held", typing and clicks do something else.  One
    that is up already ignores it.  Posted: nothing waits for scrcpy."""
    if not _IS_WIN or not hwnd:
        return
    try:
        _ctypes, u = _win_api()
        if not u.IsWindow(int(hwnd)):
            return
        held = _held_modifiers()
        for key, named, scan, extended in _MODIFIERS:
            if key not in held:
                # WM_KEYUP: was down, goes up
                u.PostMessageW(int(hwnd), 0x0101, named, _key_up(scan, extended))
    except Exception:
        pass


def _key_up(scan: int, extended: int) -> int:
    """A WM_KEYUP's lParam, as the signed number LPARAM is."""
    value = 1 | scan << 16 | extended << 24 | 3 << 30
    return value - (1 << 32)


def _a_button_is_down() -> bool:
    if _IS_WIN and QGuiApplication.platformName() == "windows":
        return _key_is_down(1, 2, 4)  # VK_LBUTTON, VK_RBUTTON, VK_MBUTTON
    return QGuiApplication.mouseButtons() != Qt.NoButton


def _ctrl_is_down() -> bool:
    return bool(QGuiApplication.queryKeyboardModifiers() & Qt.ControlModifier) and (
        not _IS_WIN or QGuiApplication.platformName() != "windows" or _key_is_down(0x11))


def _in_front(hwnd) -> bool:
    """Whether the window *hwnd* lies in is the one in front (with a host
    program, the host's window)."""
    if not _IS_WIN or not hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        return int(u.GetAncestor(int(hwnd), 2) or 0) == int(u.GetForegroundWindow() or 0)  # GA_ROOT
    except Exception:
        return False


def _picture_rect(area_w, area_h, aspect, zoom, pan_x=0.5, pan_y=0.5):
    """``(x, y, w, h)`` of the picture itself in its place: zoomed as
    _zoomed_rect has it, fitted (letter-boxed, centred) at 1.0."""
    if zoom > 1.0 or not aspect or area_w < 1 or area_h < 1:
        return _zoomed_rect(area_w, area_h, aspect, zoom, pan_x, pan_y)
    w = min(float(area_w), area_h * aspect)
    h = w / aspect
    return (area_w - w) / 2.0, (area_h - h) / 2.0, w, h


def _pan_keeping(point, fraction, size, area):
    """The pan (0 to 1) that keeps *fraction* of a picture *size* long under
    *point* of a place *area* long (0.5 where the picture fits)."""
    if size <= area:
        return 0.5
    return max(0.0, min(1.0, (fraction * size - point) / float(size - area)))


# Going over every window on the PC is the dear part of looking for one by its
# title: after a pass that found none, the same title waits this long for the
# next pass (its exact lookup goes on at every call).
_WINDOW_PASS_S = 1.0
_window_passes = {}  # title -> time.monotonic() of the last pass that found none


def _find_window(title):
    """Find a scrcpy window by title, accepting harmless SDL title suffixes.

    ``FindWindowW`` is ideal for the normal exact title path.  Some SDL builds
    append a renderer/device suffix, though, which made a perfectly healthy
    separate window look "missing" to our startup watchdog and get killed.
    Fall back to an EnumWindows scan only when the exact lookup did not find
    anything, and even there take an exactly-titled window over a merely
    matching one: the titles carry a per-launch nonce, so a substring hit that
    is not exact is the least trustworthy answer of the two.
    """
    if not title:
        # FindWindowW(None, None) returns an arbitrary top-level window.
        return None
    ctypes, u = _win_api()
    hwnd = u.FindWindowW(None, title)
    if hwnd:
        return hwnd
    try:
        from ctypes import wintypes

        expected = str(title or "").casefold()
        if not expected:
            return None
        now = time.monotonic()
        if now - _window_passes.get(title, -_WINDOW_PASS_S) < _WINDOW_PASS_S:
            return None
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.restype = wintypes.BOOL
        u.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        exact, similar = [], []

        @callback_type
        def visit(candidate, _lparam):
            length = u.GetWindowTextLengthW(candidate)
            if length:
                text = ctypes.create_unicode_buffer(length + 1)
                u.GetWindowTextW(candidate, text, length + 1)
                title_text = text.value.casefold()
                if title_text == expected:
                    exact.append(candidate)
                    return False  # nothing can beat an exact title
                if expected in title_text:
                    similar.append(candidate)
            return True

        u.EnumWindows(visit, 0)
        found = exact or similar
        if found:
            _window_passes.pop(title, None)
            return found[0]
        if len(_window_passes) > 64:  # titles of screens long gone
            _window_passes.clear()
        _window_passes[title] = now
        return None
    except Exception:
        return None


def _is_child_window(hwnd) -> bool:
    """Whether *hwnd* is a window inside another one (an embedded screen)."""
    if not _IS_WIN or not hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        getter = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        return bool(u.IsWindow(int(hwnd)) and getter(int(hwnd), _GWL_STYLE) & _WS_CHILD)
    except Exception:
        return False


def _window_ready(hwnd) -> bool:
    """True once SDL has shown scrcpy's window.

    SDL creates the window hidden at a small placeholder size and only shows it
    (resized to the video) once the renderer has its first frame — about half a
    second after the handle first appears on a warm start, several seconds on a
    cold adb start. Re-parenting the hidden placeholder made scrcpy exit ~2 s
    later, which showed up as "didn't start — retrying" on the first click.
    """
    if not hwnd:
        return False
    try:
        _ctypes, u = _win_api()
        return bool(u.IsWindowVisible(hwnd))
    except Exception:
        return False


def _window_aspect(hwnd):
    """Width / height of a window's client area, or None."""
    if not hwnd:
        return None
    try:
        ctypes, u = _win_api()
        from ctypes import wintypes

        rect = wintypes.RECT()
        if not u.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        width, height = rect.right - rect.left, rect.bottom - rect.top
        return width / height if width >= 64 and height >= 64 else None
    except Exception:
        return None


def _post_close(title, hwnd=None) -> bool:
    """Ask a scrcpy window to close politely — WM_CLOSE.

    An embedded SDL window is no longer a top-level window, so it cannot always
    be rediscovered by title.  Prefer the retained child handle in that case.
    scrcpy treats WM_CLOSE like Ctrl+C and flushes the MP4 index before exit.

    ``scrcpy._post_close_to_pid`` cannot replace this: EnumWindows only visits
    top-level windows, so it never finds an embedded (WS_CHILD) scrcpy window.
    Callers run this on a worker thread; every Win32 call here is a synchronous
    message to scrcpy's thread, and a hung scrcpy must not freeze the UI.  A
    window that does not answer is not touched either (False): the stop would
    wait for as long as it hangs, so the caller ends the process instead.
    """
    if not _IS_WIN:
        return False
    from ctypes import wintypes

    _ctypes, u = _win_api()
    hwnd = hwnd or _find_window(title)
    if not hwnd or not _answering(hwnd, _CLOSE_ANSWER_TIMEOUT_MS):
        return False
    # If the window is currently reparented as a child (WS_CHILD), detach it back to
    # the desktop so Win32 DefWindowProc and SDL2 deliver WM_CLOSE to the event pump
    try:
        getter = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
        setter = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
        style = getter(hwnd, _GWL_STYLE)
        if style & _WS_CHILD:
            # SetParent keeps the child's coordinates, so a window detached
            # at (0, 0) flashed at the desktop origin until scrcpy handled
            # WM_CLOSE.  Move it off-screen first.
            u.SetWindowPos(
                hwnd, None, -32000, -32000, 0, 0,
                _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE,
            )
            u.SetParent(hwnd, None)
            style = (style | _WS_POPUP) & ~_WS_CHILD
            setter(hwnd, _GWL_STYLE, style)
    except Exception:
        pass
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.PostMessageW.restype = wintypes.BOOL
    return bool(u.PostMessageW(hwnd, 0x0010, 0, 0))  # WM_CLOSE


_window_nonce = itertools.count(1)


def _next_window_nonce() -> str:
    """A strictly increasing tag that makes each scrcpy window title unique.

    Windows' monotonic clock is coarser than a quick Stop/Start, so a timestamp
    alone can repeat; a counter cannot, and the pid keeps it unique between
    NikShBridge processes.
    """
    return f"{next(_window_nonce):x}"


def _bitrate_to_bps(value) -> str:
    """Normalise a bitrate like '16M' / '8m' / '16000000' to a bits-per-second
    integer string — what device-side ``screenrecord --bit-rate`` expects (older
    builds reject the 'M' suffix)."""
    s = str(value).strip().lower()
    try:
        if s.endswith("m"):
            return str(int(float(s[:-1]) * 1_000_000))
        if s.endswith("k"):
            return str(int(float(s[:-1]) * 1_000))
        return str(int(float(s)))
    except Exception:
        return "16000000"


_LOG_TAILS = {}  # log path -> ((size, mtime), the last bytes read)
_LOG_TAILS_KEPT = 32


def _read_log_tail(session, limit: int = 65536) -> str:
    """The last *limit* bytes of a scrcpy session log.

    The readiness poll runs every 500 ms on the UI thread; re-reading a log
    that grows for the whole session there is wasted work.  Once the screen
    is up the log hardly grows, and opening the file is the slow part (a
    virus scanner looks at every open: a seventh of a second of a frozen
    window at times), so a log whose size and time are as at the last read
    is not opened again.
    """
    path = getattr(session, "log_path", None)
    if not path:
        try:
            return session.read_log() or ""
        except Exception:
            return ""
    try:
        st = os.stat(path)
        stamp = (st.st_size, st.st_mtime_ns)
        cached = _LOG_TAILS.get(path)
        if cached is not None and cached[0] == stamp and (
                len(cached[1]) >= limit or len(cached[1]) >= st.st_size):
            return cached[1][-limit:].decode("utf-8", errors="replace")
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - limit))
            data = fh.read()
    except OSError:
        return ""
    if path not in _LOG_TAILS and len(_LOG_TAILS) >= _LOG_TAILS_KEPT:
        _LOG_TAILS.pop(next(iter(_LOG_TAILS)))
    _LOG_TAILS[path] = (stamp, data)
    return data.decode("utf-8", errors="replace")


def _log_stamp(session):
    """Size and time of *session*'s log, or None without one: the same as
    before means there is nothing new to read in it."""
    return _file_stamp(getattr(session, "log_path", None))


def _video_size_in_log(text):
    """``(width, height)`` from scrcpy's newest "Texture" line, or None.  With
    hardware decoding that line reads ``Texture (D3D11VA): 4096x672``."""
    found = re.findall(r"Texture[^:\n]*:\s*(\d+)x(\d+)", text or "")
    return (int(found[-1][0]), int(found[-1][1])) if found else None


# Logs of ended scrcpy sessions.  Windows refuses to delete a log that a
# stopping scrcpy still holds open, so entries wait for a later purge.
_STALE_SCRCPY_LOGS = []


def _purge_scrcpy_logs() -> None:
    for path in list(_STALE_SCRCPY_LOGS):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            continue
        _STALE_SCRCPY_LOGS.remove(path)


atexit.register(_purge_scrcpy_logs)

# scrcpy logs of starts that went wrong, kept for a report: the session logs
# above are deleted when their screen ends.  The newest few are kept.
KEPT_SCRCPY_LOGS = 10


def keep_scrcpy_log(session, why: str) -> str | None:
    """Copy *session*'s scrcpy log to ``~/.adbcentral/logs`` (the newest
    :data:`KEPT_SCRCPY_LOGS` stay) and return the copy's path, or None."""
    from ..config import user_path

    source = getattr(session, "log_path", None)
    if not source or not os.path.isfile(source):
        return None
    folder = user_path("logs")
    try:
        os.makedirs(folder, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = os.path.join(folder, f"scrcpy-{why}-{stamp}-{os.getpid()}.log")
        with open(source, "rb") as src, open(dest, "wb") as out:
            out.write(src.read())
        kept = sorted(
            (os.path.join(folder, name) for name in os.listdir(folder)
             if name.startswith("scrcpy-") and name.endswith(".log")),
            key=os.path.getmtime, reverse=True)
        for old in kept[KEPT_SCRCPY_LOGS:]:
            try:
                os.remove(old)
            except OSError:
                pass
        return dest
    except OSError:
        return None


def _picked_display(display_id):
    """``--display-id`` only for a display other than the default one (0)."""
    try:
        return int(display_id) or None
    except (TypeError, ValueError):
        return None


def _parse_display_size(size):
    """``(width, height)`` from ``"1920x720"`` or a pair, else None."""
    if isinstance(size, (tuple, list)) and len(size) == 2:
        width, height = size
    else:
        match = re.search(r"(\d+)\s*[x×]\s*(\d+)", str(size or ""))
        if not match:
            return None
        width, height = match.groups()
    try:
        width, height = int(width), int(height)
    except (TypeError, ValueError):
        return None
    return (width, height) if width > 0 and height > 0 else None


def _mp4_is_finalised(path) -> bool:
    """True when an MP4 has its ``moov`` index, i.e. the recorder closed it.

    A recorder that is killed leaves only ``ftyp``/``mdat``, which players
    reject. Only box headers are read, so this is cheap on a long recording.
    """
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            end = fh.tell()
            pos = 0
            while pos + 8 <= end:
                fh.seek(pos)
                header = fh.read(16)
                size = int.from_bytes(header[:4], "big")
                if header[4:8] == b"moov":
                    return True
                if size == 1 and len(header) >= 16:
                    size = int.from_bytes(header[8:16], "big")
                elif size == 0:  # the box runs to the end of the file
                    return False
                if size < 8:
                    return False
                pos += size
    except OSError:
        pass
    return False


def _mp4_is_cut_short(path) -> bool:
    """True when the file began as an MP4 and has no index: its recorder was
    killed, and a player may not open it."""
    try:
        with open(path, "rb") as fh:
            begins = fh.read(8)[4:] == b"ftyp"
    except OSError:
        return False
    return begins and not _mp4_is_finalised(path)


def _file_stamp(path):
    """``(size, modified)`` of the file at *path*, or None when there is none.

    Taken of the file a recording is about to overwrite: until it changes,
    what is at that path is the old file, not the recording.
    """
    try:
        info = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    return info.st_size, info.st_mtime_ns


# Zoom factors over the fitted picture that the + and - buttons step through.
ZOOM_STEPS = (1.0, 1.25, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0)
# A GPU surface larger than this is refused, or crawls.
_MAX_ZOOMED_EDGE = 8192
# From a picture this large the screen stands for seconds while scrcpy's
# window grows to it (measured 19.12.2026 on a busy PC: 3x = 3246 px 2-3 s,
# 4x = 4328 px 7-9 s, 6x and 8x 13 s and more): zoom stops below it.
_ZOOM_STAND_EDGE = 4096


def _largest_zoom(area_w, area_h, aspect) -> float:
    """The largest of :data:`ZOOM_STEPS` whose picture, in a place of
    *area_w* x *area_h* with the video's *aspect* (width / height), stays
    within :data:`_ZOOM_STAND_EDGE`; 1.0 at least."""
    if not aspect or area_w < 1 or area_h < 1:
        return ZOOM_STEPS[-1]
    fit_w = min(float(area_w), area_h * aspect)
    edge = max(fit_w, fit_w / aspect)
    return max([1.0] + [z for z in ZOOM_STEPS if edge * z <= _ZOOM_STAND_EDGE])


def _zoomed_rect(area_w, area_h, aspect, zoom, pan_x=0.5, pan_y=0.5):
    """``(x, y, w, h)`` of the picture, inside an area of *area_w* x *area_h*.

    Zoomed, the picture has the video's own shape (*aspect*, width / height)
    and is larger than the area, which clips it: *pan_x* and *pan_y* (0 to 1)
    say which part shows, and a side that still fits is centred.  At 1.0 it is
    the whole area, as the renderer letter-boxes the video itself."""
    if zoom <= 1.0 or not aspect or area_w < 1 or area_h < 1:
        return 0, 0, area_w, area_h
    fit_w = min(float(area_w), area_h * aspect)
    fit_h = fit_w / aspect
    width, height = fit_w * zoom, fit_h * zoom
    shrink = min(1.0, _MAX_ZOOMED_EDGE / max(width, height))
    w, h = int(round(width * shrink)), int(round(height * shrink))
    x = (area_w - w) // 2 if w <= area_w else -int(round(pan_x * (w - area_w)))
    y = (area_h - h) // 2 if h <= area_h else -int(round(pan_y * (h - area_h)))
    return x, y, w, h


def _pan_bars(full_w, full_h, thickness, aspect, zoom):
    """``(horizontal, vertical)``: the scroll bars a zoomed picture needs in a
    place of *full_w* x *full_h*, which the bars take room from (*thickness*:
    the horizontal bar's height and the vertical bar's width).

    Decided from the whole place, never from what is left beside a bar shown
    already: that answer changed as the bar came and went, and with a tall
    picture filling a wide place the bars flickered for ever."""
    if zoom <= 1.0 or not aspect:
        return False, False
    h_thick, v_thick = thickness
    h_bar = v_bar = False
    for _ in range(2):  # a bar's room can call for the other one, once
        width = full_w - (v_thick if v_bar else 0)
        height = full_h - (h_thick if h_bar else 0)
        _x, _y, w, h = _zoomed_rect(width, height, aspect, zoom)
        h_bar = h_bar or w > width
        v_bar = v_bar or h > height
    return h_bar, v_bar


# (the old _StayOpenMenu checkable-menu hack was replaced by the real options
# popover panel — see MirrorPanel._build_options_menu)


# Attributes the Options popover creates when it is first built (see
# MirrorPanel._ensure_options_menu), and the popover control of each option.
_LAZY_OPTION_ATTRS = frozenset(
    {
        "_opts_panel", "_opts_headings", "cmb_renderer", "cmb_screencap_fps",
        "act_audio", "act_soft", "act_embed",
        "act_kb_sdk", "act_kb_uhid", "_kb_group", "act_cam_back", "act_cam_front",
        "_cam_group", "btn_ivi", "act_mirror_all", "btn_toggle_max",
    }
)
_OPTION_CONTROLS = {
    "audio": "act_audio",
    "soft": "act_soft",
    "embed": "act_embed",
    "kb_uhid": "act_kb_uhid",
    "cam_front": "act_cam_front",
}
# Settings → Screen renderer values ("scrcpy" is the default)
SCREEN_BACKENDS = tuple(getattr(settings_mod, "SCREEN_BACKENDS", ("scrcpy", "screencap")))


def display_label(display) -> str:
    """``Display 2  ·  Cluster  ·  1920x720`` for a display from ``list_displays``."""
    display = display or {}
    bits = [f"Display {display.get('id', 0)}"]
    name = str(display.get("name") or "").strip()
    if name:
        bits.append(name)
    if display.get("size"):
        bits.append(str(display["size"]))
    return "  ·  ".join(bits)


# Edit shortcuts sent to the device as Android keycodes.
_DEVICE_EDIT_SHORTCUTS = (
    (QKeySequence.SelectAll, 29),  # KEYCODE_A
    (QKeySequence.Copy, 278),  # KEYCODE_COPY
    (QKeySequence.Cut, 277),  # KEYCODE_CUT
)
# Keys sent to the device as Android keycodes; printable text goes as text.
_DEVICE_KEYCODES = {
    Qt.Key_Return: 66,
    Qt.Key_Enter: 66,
    Qt.Key_Backspace: 67,
    Qt.Key_Tab: 61,
    Qt.Key_Escape: 111,
    Qt.Key_Delete: 112,
    Qt.Key_Up: 19,
    Qt.Key_Down: 20,
    Qt.Key_Left: 21,
    Qt.Key_Right: 22,
    Qt.Key_Home: 122,
    Qt.Key_End: 123,
    Qt.Key_PageUp: 92,
    Qt.Key_PageDown: 93,
}


def _map_device_key(key, text):
    """``(kind, payload)`` for a Qt key: ``("key", android_keycode)``,
    ``("text", text)`` for printable text, or ``(None, None)``."""
    if key in _DEVICE_KEYCODES:
        return "key", _DEVICE_KEYCODES[key]
    if text and text.isprintable():
        return "text", text
    return None, None


def device_paste_message(text: str) -> str:
    """The log line for a paste that went to the DEVICE.

    The text lands on the device, not in this window, so without a word
    here a paste that worked and one that did nothing look identical.
    """
    if not text:
        return "[WARNING] Nothing on the clipboard to paste"
    count = len(text)
    plural = "" if count == 1 else "s"
    return f"[OK] Pasted {count} character{plural} to the device"


def _forward_device_key(event, send, *, with_repeat=False, notify=None) -> bool:
    """Send one Qt key press to the device; False when it is not a device key.

    Paste arrives as one text batch, edit shortcuts become Android keycodes
    and everything else goes through :func:`_map_device_key`.  With
    *with_repeat*, ``send`` also receives ``auto_repeat=`` so the key batcher
    can drop keyboard auto-repeat the device cannot keep up with.

    *notify* is called with the pasted text (``""`` for an empty clipboard)
    so the caller can report it — the text appears on the device, where the
    user is not looking.
    """
    extra = {"auto_repeat": bool(event.isAutoRepeat())} if with_repeat else {}
    if event.matches(QKeySequence.Paste):
        from PySide6.QtWidgets import QApplication

        text = QApplication.clipboard().text()
        if text:
            send("text", text, **extra)
        if notify is not None:
            notify(text)
        return True
    for sequence, code in _DEVICE_EDIT_SHORTCUTS:
        if event.matches(sequence):
            send("key", code, **extra)
            return True
    kind, payload = _map_device_key(event.key(), event.text())
    if kind is None:
        return False
    send(kind, payload, **extra)
    return True


def _forward_device_key_release(event, release) -> bool:
    """Report a device key's release as ``release(keycode)``; False when the
    event is not a device key.

    Qt on Windows pairs each auto-repeat press with an auto-repeat release;
    only the final, real release is reported.
    """
    code = None
    for sequence, shortcut_code in _DEVICE_EDIT_SHORTCUTS:
        if event.matches(sequence):
            code = shortcut_code
            break
    if code is None:
        kind, payload = _map_device_key(event.key(), "")
        if kind != "key":
            return False
        code = payload
    if not event.isAutoRepeat():
        release(code)
    return True


def _swallow_shortcut_override(event) -> bool:
    """Keep device keystrokes (notably Ctrl+W) out of application shortcuts."""
    if event.type() == QEvent.ShortcutOverride:
        event.accept()
        return True
    return False


def _hint_width(widget) -> int:
    """A widget's layout width, whether or not it is shown right now."""
    return max(widget.sizeHint().width(), widget.minimumWidth())


class _ElidingCombo(QComboBox):
    """The display picker: at most MAX_WIDTH px in the toolbar, its label
    elided ("Display 0 · Built-in Scr…") instead of clipped, while the open
    list and the tooltip still show every name in full."""

    MAX_WIDTH = 170
    LABEL_INSET = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.setMaximumWidth(self.MAX_WIDTH)
        self.currentIndexChanged.connect(self._sync_tooltip)

    def _sync_tooltip(self, *_args):
        hint = (
            "Which display to control. Multi-display head units expose cluster, "
            "centre console, etc."
        )
        text = self.currentText()
        self.setToolTip(f"{text}\n\n{hint}" if text else hint)

    def paintEvent(self, _event):
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox, QStylePainter

        painter = QStylePainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        option.currentText = self.label_text(option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)

    def label_text(self, option=None) -> str:
        """The current name as painted: elided only when it doesn't fit."""
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox

        if option is None:
            option = QStyleOptionComboBox()
            self.initStyleOption(option)
        field = self.style().subControlRect(
            QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self
        )
        # the style insets the label by 1 px on each side of the edit field
        available = max(0, field.width() - self.LABEL_INSET)
        metrics = self.fontMetrics()
        text = option.currentText
        # Whole when its advance fits - the width QComboBox sizes itself by.
        # elidedText measures in fractions of a pixel, and where glyph widths
        # aren't whole pixels (Linux fonts) a name exactly that wide lost its
        # last letters to a fraction.
        if metrics.horizontalAdvance(text) <= available:
            return text
        return elided(metrics, text, Qt.ElideRight, available)

    def showPopup(self):
        widest = max(
            (self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())),
            default=0,
        )
        self.view().setMinimumWidth(widest + 48)
        super().showPopup()


class _IdleGlyph(QWidget):
    """The idle screen's large device icon on a soft accent disc. Colours are
    resolved at paint time, so live theme switches apply."""

    def __init__(self, parent=None, size=76):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.icon_name = "smartphone"
        self._icon = _icon(self.icon_name, "accent")

    def set_icon(self, name):
        self.icon_name = name
        self._icon = _icon(name, "accent")
        self.update()

    def paintEvent(self, _event):
        from . import theme

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.tint("accent")))
        painter.drawEllipse(QRectF(self.rect()))
        inset = self.width() // 4
        self._icon.paint(painter, self.rect().adjusted(inset, inset, -inset, -inset))
        painter.end()


class _IdleContent(QWidget):
    """Layout-only holder (a QWidget subclass never paints the page fill)."""


class _IdleScreen(QWidget):
    """What the video area shows while no screen session runs: a device-shaped
    outline holding a short explanation and the two start actions.

    The outline follows the selected display: a portrait phone for a portrait
    (or unknown) non-automotive screen, otherwise a plain rounded display bezel
    at the display's real aspect ratio — a head unit, cluster or wide screen
    never looks like a phone. Unknown automotive displays are drawn 16:9.

    Everything is painted from theme tokens at paint time. MirrorPanel wires
    ``btn_start`` / ``btn_window`` to the same actions as its toolbar and shows
    or hides this widget from ``_sync_video_surface``.
    """

    _MARGIN = 24
    PHONE_ASPECT = 9.0 / 19.5
    PHONE_ASPECT_RANGE = (9.0 / 22.0, 3.0 / 4.0)
    DISPLAY_ASPECT = 16.0 / 9.0
    DISPLAY_ASPECT_RANGE = (1.0, 32.0 / 9.0)
    _UNSET = object()

    def __init__(self, parent=None, landscape=False, automotive=None, size=None):
        super().__init__(parent)
        self.setObjectName("idleScreen")
        self._automotive = bool(landscape if automotive is None else automotive)
        self._size = _parse_display_size(size)
        self._display_shape = False
        self._aspect = self.PHONE_ASPECT
        self._embed = True
        self._content = _IdleContent(self)
        lay = QVBoxLayout(self._content)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.glyph = _IdleGlyph()
        lay.addWidget(self.glyph, 0, Qt.AlignHCenter)
        lay.addSpacing(16)
        self.title = QLabel("Screen is off")
        self.title.setObjectName("pageTitle")
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        lay.addSpacing(6)
        self.hint = QLabel()
        self.hint.setObjectName("mutedHint")
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        lay.addSpacing(20)
        self.btn_start = QPushButton("Start screen")
        self.btn_start.setProperty("role", "ok")
        self.btn_start.setIcon(_icon("play", "on-accent"))
        self.btn_start.setToolTip("Show the device screen (the same as the toolbar's Start)")
        self.btn_window = QPushButton("Open in separate window")
        self.btn_window.setIcon(_icon("external", "accent"))
        self.btn_window.setToolTip("Show the device screen in a dedicated native scrcpy window")
        for index, button in enumerate((self.btn_start, self.btn_window)):
            if index:
                lay.addSpacing(8)
            button.setIconSize(QSize(16, 16))
            button.setMinimumHeight(36)
            button.setCursor(Qt.PointingHandCursor)
            lay.addWidget(button)
        self._update_shape()

    @property
    def landscape(self) -> bool:
        """True when drawn as a display bezel rather than a phone."""
        return self._display_shape

    @property
    def automotive(self) -> bool:
        return self._automotive

    @property
    def aspect(self) -> float:
        """The outline's intended width / height (content may stretch it)."""
        return self._aspect

    def set_mode(self, embed: bool) -> None:
        """Describe where the primary Start action will show the screen."""
        self._embed = bool(embed)
        self._sync_hint()
        self._place()

    def set_device(self, automotive=_UNSET, size=_UNSET) -> None:
        """Update the device kind and/or the selected display's size ("WxH",
        a (width, height) pair, or None when unknown)."""
        if automotive is not self._UNSET:
            self._automotive = bool(automotive)
        if size is not self._UNSET:
            self._size = _parse_display_size(size)
        self._update_shape()

    def set_landscape(self, landscape: bool) -> None:
        """Compatibility: a wide head-unit frame (True) or the default (False)."""
        self.set_device(automotive=bool(landscape))

    def _update_shape(self) -> None:
        size = self._size
        wide = size is not None and size[0] >= size[1]
        self._display_shape = self._automotive or wide
        if self._display_shape:
            ratio = size[0] / size[1] if size else self.DISPLAY_ASPECT
            low, high = self.DISPLAY_ASPECT_RANGE
            icon = "car" if self._automotive else "monitor"
        else:
            ratio = size[0] / size[1] if size else self.PHONE_ASPECT
            low, high = self.PHONE_ASPECT_RANGE
            icon = "smartphone"
        self._aspect = min(high, max(low, ratio))
        if self.glyph.icon_name != icon:
            self.glyph.set_icon(icon)
        self._sync_hint()
        self._place()

    def _sync_hint(self) -> None:
        if self._automotive:
            target, own = "the head unit display", "The head unit display"
        else:
            target, own = "the device", "The device screen"
        self.hint.setText(
            f"Mirror {target} here and control it with your mouse and keyboard."
            if self._embed
            else f"{own} opens in its own scrcpy window."
        )

    def _content_size(self):
        lay = self._content.layout()
        width = max(
            230, self.btn_start.sizeHint().width(), self.btn_window.sizeHint().width()
        )
        if lay.hasHeightForWidth():
            height = lay.totalHeightForWidth(width)
        else:
            height = lay.totalSizeHint().height()
        return width, height

    def frame_rect(self) -> QRectF:
        """The device outline: centred, sized to the area, never smaller than
        its content (the aspect ratio gives way first on a very short area)."""
        area_w, area_h = float(self.width()), float(self.height())
        avail_w = max(0.0, area_w - 2 * self._MARGIN)
        avail_h = max(0.0, area_h - 2 * self._MARGIN)
        content_w, content_h = self._content_size()
        aspect = self._aspect
        if self._display_shape:
            frame_w = min(avail_w, 760.0, 640.0 * aspect)
            frame_h = frame_w / aspect
            if frame_h > avail_h:
                frame_h = avail_h
                frame_w = min(avail_w, frame_h * aspect)
            frame_w = max(frame_w, content_w + 96.0)
            frame_h = max(frame_h, content_h + 64.0)
        else:
            frame_h = min(avail_h, 640.0)
            frame_w = frame_h * aspect
            if frame_w > avail_w:
                frame_w = avail_w
                frame_h = frame_w / aspect
            frame_w = max(frame_w, content_w + 44.0)
            frame_h = max(frame_h, content_h + 96.0)
        frame_w = min(frame_w, max(0.0, area_w - 8))
        frame_h = min(frame_h, max(0.0, area_h - 8))
        return QRectF((area_w - frame_w) / 2.0, (area_h - frame_h) / 2.0, frame_w, frame_h)

    def _fit(self) -> None:
        """On a short area (a head unit's display tile) leave out the glyph,
        then the explanation, then the second button, until the rest fits:
        squeezed together they overlapped and the last button was cut off."""
        squeezed = getattr(self, "_squeezed", [])
        for widget in squeezed:
            widget.setVisible(True)
        squeezed = []
        # the outline's least margin, its bezel (the last button lay on it), the content's
        room = self.height() - 8 - 2 * 10 - 16
        for widget in (self.glyph, self.hint, self.btn_window):
            if self._content_size()[1] <= room:
                break
            widget.setVisible(False)
            squeezed.append(widget)
        self._squeezed = squeezed

    def _place(self) -> None:
        self._fit()
        frame = self.frame_rect()
        width, height = self._content_size()
        width = int(max(0, min(width, frame.width() - 16)))
        height = int(max(0, min(height, frame.height() - 16)))
        centre = frame.center()
        self._content.setGeometry(
            int(centre.x() - width / 2.0), int(centre.y() - height / 2.0), width, height
        )
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def showEvent(self, event):
        super().showEvent(event)
        self._place()

    def paintEvent(self, _event):
        from . import theme

        frame = self.frame_rect()
        if frame.width() < 48 or frame.height() < 48:
            return
        c = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if self._display_shape:
            # a plain display bezel: no notch, home bar or side keys
            radius, bezel = 16.0, 10.0
        else:
            radius, bezel = 34.0, 9.0
            # volume rocker and power key peek out of the right edge
            p.setBrush(QColor(c["line"]))
            right = frame.right() - 1.0
            key_top = frame.top() + frame.height() * 0.18
            p.drawRoundedRect(QRectF(right, key_top, 3.5, 54), 1.5, 1.5)
            p.drawRoundedRect(QRectF(right, key_top + 66, 3.5, 34), 1.5, 1.5)
        p.setPen(QPen(QColor(c["line"]), 1.5))
        p.setBrush(QColor(c["chrome"]))
        p.drawRoundedRect(frame, radius, radius)
        screen = frame.adjusted(bezel, bezel, -bezel, -bezel)
        p.setPen(QPen(QColor(c["border"]), 1.0))
        p.setBrush(QColor(c["win"]))
        inner = max(4.0, radius - bezel)
        p.drawRoundedRect(screen, inner, inner)
        if not self._display_shape:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["border"]))
            p.drawEllipse(QPointF(frame.center().x(), screen.top() + 16), 4.0, 4.0)
            bar_w = min(96.0, screen.width() * 0.34)
            p.drawRoundedRect(
                QRectF(frame.center().x() - bar_w / 2.0, screen.bottom() - 14, bar_w, 4), 2, 2
            )
        p.end()


# what the screen's zoom and pan with the mouse look at (MirrorPanel._on_view_event)
_VIEW_EVENTS = frozenset((QEvent.Wheel, QEvent.MouseButtonPress, QEvent.MouseMove,
                          QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick))


class _VideoHost(QWidget):
    """The one native window of an embedded screen: what scrcpy is adopted into.

    It is a child of the top-level window, placed over the panel's container
    by the panel, and not part of the page it appears on.  Anywhere in the
    page it would make Qt give a native window to every widget above it too,
    and a page change would then hide and show those one at a time, each
    painted on its own, with what was there before showing in between.  Here
    the whole page is one surface that changes in one step, and only this one
    window comes and goes.  Moving and hiding it are calls on NikShBridge's own
    thread: scrcpy, which may be busy or stuck, is not asked anything.

    Clicks on the scrcpy video go straight to that foreign window and never
    reach Qt, so this watches for WM_PARENTNOTIFY (sent by Windows to the
    parent on a button press over a child) and reports it through
    *on_child_click*; the panel then takes the keyboard.
    """

    def __init__(self, parent, on_child_click=None, on_view=None):
        super().__init__(parent)
        self._on_child_click = on_child_click
        # the panel's zoom and pan with the mouse (MirrorPanel._on_view_event):
        # the wheel and the drags that reach this window, around a zoomed
        # picture, and over it while Ctrl lets the mouse through scrcpy's
        self._on_view = on_view
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setFocusPolicy(Qt.NoFocus)
        from ...gui import toast
        toast.make_room_on(self)         # (a card over the screen shows through a hole: it is painted under this window)
        # what shows around a zoomed picture that does not fill one side
        self.setAutoFillBackground(True)
        black = self.palette()
        black.setColor(self.backgroundRole(), Qt.black)
        self.setPalette(black)
        self.hide()

    def event(self, event):  # noqa: A003 (Qt's name)
        if (self._on_view is not None and event.type() in _VIEW_EVENTS
                and self._on_view(self, event)):
            return True
        return super().event(event)

    def nativeEvent(self, event_type, message):
        if self._on_child_click is not None and _is_child_button_down(event_type, message):
            try:
                self._on_child_click()  # only schedules work; never blocks here
            except Exception:
                pass
        return super().nativeEvent(event_type, message)


class _LayoutWatcher(QObject):
    """Reports when a widget the screen sits in may have moved or covered it."""

    _KINDS = frozenset((QEvent.Move, QEvent.Resize, QEvent.ParentChange, COVER_CHANGED))

    def __init__(self, on_change, parent=None):
        super().__init__(parent)
        self._on_change = on_change

    def eventFilter(self, _obj, event):
        if event.type() in self._KINDS:
            self._on_change()
        return False


class _EmbedContainer(QWidget):
    """The screen's place in the page: the idle screen, the screencap frames
    and the keyboard when it is not with scrcpy.  scrcpy's own window lies over
    it, in a :class:`_VideoHost`.

    After a click on the video the panel first gives Win32 keyboard focus to
    scrcpy's own SDL child window, so scrcpy reads the keys itself (see
    ``MirrorPanel._focus_embedded``).  When Windows refuses, the keyboard stays
    here and keys are forwarded to the device over adb through *send_key*.
    scrcpy always keeps video and mouse: Windows routes the mouse by cursor
    position, whatever holds the focus.

    With *on_key_release*, *send_key* also receives ``auto_repeat=`` and the
    real release of each device key is reported as ``on_key_release(keycode)``."""

    def __init__(self, send_key, parent=None, on_key_release=None, on_paste=None):
        super().__init__(parent)
        self._send_key = send_key
        self._on_key_release = on_key_release
        self._on_paste = on_paste
        # () -> whether a screen shows that takes every key; without one the
        # window's shortcuts work here too (Shift+R: reconnect)
        self.takes_keys = None
        self.setFocusPolicy(Qt.StrongFocus)

    def focusNextPrevChild(self, next_child):
        # Tab is a device key while the screen has the keyboard; focus moves
        # on only from the idle screen's own buttons.
        if self.hasFocus():
            return False
        return super().focusNextPrevChild(next_child)

    def mousePressEvent(self, event):
        """Use the device keyboard only after an explicit mirror click.

        The native scrcpy child normally receives its own clicks.  This covers
        the letter-box area around it and non-native/fallback cases without
        ever taking focus merely because the Device Control page was shown.
        """
        self.setFocus(Qt.MouseFocusReason)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        repeat_aware = self._on_key_release is not None
        if not _forward_device_key(event, self._send_key, with_repeat=repeat_aware,
                                   notify=self._on_paste):
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self._on_key_release is None or not _forward_device_key_release(
            event, self._on_key_release
        ):
            super().keyReleaseEvent(event)

    def event(self, event):
        if (self.takes_keys is None or self.takes_keys()) and _swallow_shortcut_override(event):
            return True
        return super().event(event)


_SKIPPED = object()  # a queued keyboard command discarded before it ran


class _KeyCommand:
    """One device-keyboard command: a batch of text, or one keycode ``count`` times."""

    __slots__ = ("kind", "code", "count", "text", "repeat", "started", "cancelled", "mark")

    def __init__(self, kind, payload, repeat=False):
        self.kind = kind
        self.code = payload if kind == "key" else None
        self.text = payload if kind == "text" else ""
        self.count = 1
        self.repeat = bool(repeat)  # made by keyboard auto-repeat alone
        self.started = False
        self.cancelled = False
        self.mark = None  # dispatcher.submitted just after this was queued


class _KeyBatcher(QObject):
    """Deliver device-keyboard input over ADB quickly and never stale.

    This is the fallback route, used when keys reach NikShBridge rather than
    scrcpy's own window.  Every ``adb shell input`` call starts a JVM on the
    device and takes a few hundred milliseconds, so:

    * printable characters typed within a short window become one
      ``input text`` call, and more text joins it while it waits;
    * consecutive presses of one key become one ``input keyevent K K K``;
    * keyboard auto-repeat is dropped while an earlier command for that key
      (or, for characters, any text) is still queued or running, so a held
      Backspace deletes at the speed the device answers;
    * releasing a key discards its queued repeats that have not started;
    * at most ``MAX_PENDING`` commands wait to start.

    Any key flushes pending text first, and work is merged only into a command
    that nothing else has been queued behind (``dispatcher.submitted``), so
    text, keys, taps and control actions keep their order in the dispatcher's
    single FIFO queue.  Called on the UI thread; commands run on the
    dispatcher's thread.

    *display_id* (a number, or a callable returning one) sends the input to
    that display with ``input -d``: without it Android delivers keys to
    whichever display it considers focused, which on a multi-display head
    unit is often not the screen the user is typing on.  None is the plain
    command; the owner decides whether display 0 is named
    (``device_commands.input_display``).
    """

    note = Signal(str)
    _TEXT_BATCH_MS = 60
    MAX_PENDING = 32
    MAX_KEYS_PER_CALL = 16

    def __init__(self, handler, dispatcher, parent=None, display_id=None):
        super().__init__(parent)
        self.handler = handler
        self.dispatcher = dispatcher
        self._display_id = display_id
        self._text = ""
        self._closed = False
        self._lock = threading.Lock()
        self._commands = []  # queued or running, oldest first
        self._warned_full = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.flush)

    def push(self, kind, payload, auto_repeat=False):
        """Queue one press: ``("text", str)`` or ``("key", android_keycode)``."""
        if self._closed:
            return
        if kind == "text":
            if auto_repeat and (self._text or self._busy("text")):
                return
            if not self._text:
                # A fixed deadline from the first character keeps it
                # responsive even during continuous typing.
                self._timer.start(self._TEXT_BATCH_MS)
            self._text += payload
            return
        self.flush()
        if auto_repeat:
            if self._busy("key", payload):
                return
        elif self._merge_key(payload):
            return
        self._enqueue(_KeyCommand("key", payload, repeat=auto_repeat))

    def release(self, code):
        """A key was released: discard its queued repeats that have not started."""
        with self._lock:
            for command in self._commands:
                if (
                    command.kind == "key"
                    and command.code == code
                    and command.repeat
                    and not command.started
                ):
                    command.cancelled = True

    def flush(self):
        self._timer.stop()
        text, self._text = self._text, ""
        if not text or self._closed:
            return
        with self._lock:
            last = self._mergeable()
            if last is not None and last.kind == "text":
                last.text += text
                return
        self._enqueue(_KeyCommand("text", text))

    def stop(self):
        """Drop pending text and queued commands; later results are ignored."""
        self._closed = True
        self._timer.stop()
        self._text = ""
        with self._lock:
            for command in self._commands:
                if not command.started:
                    command.cancelled = True

    @property
    def pending(self) -> int:
        """Commands queued or running."""
        with self._lock:
            return len(self._commands)

    def display_id(self):
        """The display keys are sent with now (None: the plain command)."""
        value = self._display_id() if callable(self._display_id) else self._display_id
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _busy(self, kind, code=None) -> bool:
        with self._lock:
            return any(
                c.kind == kind and (code is None or c.code == code) and not c.cancelled
                for c in self._commands
            )

    def _mergeable(self):
        """The newest command if it has not started and nothing was queued
        behind it; the caller holds the lock."""
        if not self._commands:
            return None
        last = self._commands[-1]
        if last.started or last.cancelled or last.mark is None:
            return None
        if last.mark != getattr(self.dispatcher, "submitted", None):
            return None
        return last

    def _merge_key(self, code) -> bool:
        with self._lock:
            last = self._mergeable()
            if (
                last is None
                or last.kind != "key"
                or last.code != code
                or last.count >= self.MAX_KEYS_PER_CALL
            ):
                return False
            last.count += 1
            last.repeat = False  # it now carries a real press
            return True

    def _enqueue(self, command):
        with self._lock:
            waiting = sum(1 for c in self._commands if not (c.started or c.cancelled))
            accepted = waiting < self.MAX_PENDING
            if accepted:
                self._commands.append(command)
        if not accepted:
            if not self._warned_full:
                self._warned_full = True
                self.note.emit(
                    "[WARNING] device keyboard: the device is not keeping up, "
                    "so some keys were dropped"
                )
            return
        handler = self.handler
        display = self.display_id()
        extra = {} if display is None else {"display_id": display}
        if command.kind == "text":
            rejected = "text was rejected by the device"
        else:
            rejected = f"keyevent {command.code} was rejected by the device"

        def run():
            with self._lock:
                if command.cancelled or self._closed:
                    return _SKIPPED
                command.started = True
                kind, code, count, text = command.kind, command.code, command.count, command.text
            if kind == "text":
                return handler.input_text(text, safe=True, **extra)
            if count == 1:
                return handler.keyevent(code, safe=True, **extra)
            return handler.keyevents([code] * count, safe=True, **extra)

        def finish():
            with self._lock:
                if command in self._commands:
                    self._commands.remove(command)
                idle = not self._commands
            if idle:
                self._warned_full = False

        def on_done(result):
            finish()
            if result is _SKIPPED or self._closed:
                return
            error = command_error(result, rejected)
            if error:
                self.note.emit(f"[WARNING] device keyboard: {error}")

        def on_fail(message):
            finish()
            if not self._closed:
                self.note.emit(f"[WARNING] device keyboard: {message}")

        self.dispatcher.submit(run, on_done=on_done, on_fail=on_fail, priority=0)
        command.mark = getattr(self.dispatcher, "submitted", None)


class _ScrcpyCloseThread(QThread):
    """Close a scrcpy session off the UI thread: WM_CLOSE first, then stop().

    WM_CLOSE gives scrcpy a real close path, far more reliable than Ctrl+Break
    from a GUI process, and lets it flush a recording's MP4 index before it
    exits.  Where there is no window to close (off Windows, or one that can no
    longer be found or does not answer), ``stop()`` asks scrcpy to quit and
    waits the same CLOSE_TIMEOUT before it ends the process.  ``done`` reports
    whether the process ended cleanly.
    """

    done = Signal(bool)
    CLOSE_TIMEOUT = 5.0
    HUNG_S = scrcpy_watch.HUNG_S

    def __init__(self, session, window_title: str | None = None, window_handle=None):
        super().__init__()
        self.session = session
        self.window_title = window_title
        self.window_handle = window_handle
        # End the process without asking it first: its device has gone, and
        # its window may hang on that (MirrorPanel.device_gone).
        self.at_once = False

    def _close_window(self) -> bool:
        """Ask the window to close; False when there is none to ask.  One
        inside NikShBridge that does not answer holds the mouse and the
        keyboard until its process ends, so it gets the watch's few seconds
        to answer again (scrcpy_watch), not a whole CLOSE_TIMEOUT."""
        if _post_close(self.window_title, self.window_handle):
            return True
        if not _is_child_window(self.window_handle):
            return False
        # (on a PC so slow that its silence proves nothing, the normal wait follows)
        give_up = time.monotonic() + 2 * self.HUNG_S
        if scrcpy_watch.hangs(
                self.window_handle, limit=self.HUNG_S,
                wanted=lambda: self.session.running and time.monotonic() < give_up):
            self.at_once = True
            return False
        return _post_close(self.window_title, self.window_handle)

    def run(self):
        try:
            if self.session is not None and self.at_once:
                self.session.stop(timeout=0)
                self.done.emit(not self.session.running)
                return
            if self.session is not None:
                if self._close_window():
                    try:
                        self.session.wait(timeout=self.CLOSE_TIMEOUT)
                        self.done.emit(True)
                        return
                    except Exception:
                        pass
                # stop()'s own default is five seconds: a recording that needs
                # longer to write its MP4 index was killed before it finished.
                self.session.stop(timeout=0 if self.at_once else self.CLOSE_TIMEOUT)
                self.done.emit(not self.session.running and not self.at_once)
                return
        except Exception:
            pass
        self.done.emit(False)


class _RecWaitThread(_ScrcpyCloseThread):
    """Finish a recording session; scrcpy needs time to write the MP4 index."""

    CLOSE_TIMEOUT = 15.0
    HUNG_S = scrcpy_watch.HUNG_RECORDING_S


class _MirrorStopThread(_ScrcpyCloseThread):
    """Stop an interactive viewer; closing an SDL window is normally immediate."""

    CLOSE_TIMEOUT = 5.0


class _ScrcpyInstallThread(QThread):
    """Run ``toolsdl.install_missing_scrcpy`` off the UI thread (see
    MirrorPanel._install_scrcpy_then_start)."""

    progress = Signal(int)
    done = Signal(object)
    fail = Signal(str)

    def __init__(self, install):
        super().__init__()
        self._install = install

    def run(self):
        try:
            path = self._install(on_progress=self.progress.emit)
        except Exception as exc:
            self.fail.emit(str(exc))
        else:
            self.done.emit(path)


class _MirrorLaunchThread(QThread):
    done = Signal(object)
    fail = Signal(str)

    def __init__(self, handler, opts, log_path):
        super().__init__()
        self.handler = handler
        self.opts = opts
        self.log_path = log_path
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            # Launch scrcpy straight away.  It already owns the startup
            # handshake with ADB, and a separate ``adb get-state`` round-trip
            # delays every launch (and is particularly slow while the server is
            # starting).  Early failures still go through the retry ladder.
            res = self.handler.mirror(self.opts, log_path=self.log_path, safe=True)
            if isinstance(res, OperationResult) and not res.success:
                self.fail.emit(str(res.error))
                return
            sess = res.value if isinstance(res, OperationResult) else res
            if not self._cancelled:
                self.done.emit(sess)
                return
            if sess is not None:
                # The owning tab may already be gone. Clean up here instead
                # of relying on a Qt slot on a deleted widget.
                sess.stop()
            # Still report the end (the panel's cancelled branch takes it; PyQt
            # delivers nothing to a panel that is already deleted): a removed
            # display tile is destroyed only once its panel hears that the
            # launch is over (DisplayWall._remove_tile).
            self.fail.emit("screen start cancelled")
        except Exception as exc:
            self.fail.emit(str(exc))


class _RecordThread(QThread):
    """Record the screen on the DEVICE itself (``adb shell screenrecord``) and
    pull the file: Record with the ADB screencap renderer, where no scrcpy
    runs. (screenrecord caps at ~3 min and has no audio.)"""

    done = Signal(list)  # the saved part file(s)
    fail = Signal(str)
    part = Signal(int)  # a new part started (Android's 3-min cap)

    def __init__(self, handler, path, stop_event, bit_rate=None, size=None, display_id=None):
        super().__init__()
        self.handler = handler
        self.path = path
        self.stop_event = stop_event
        self.bit_rate = bit_rate
        self.size = size
        self.display_id = display_id

    def run(self):
        # A single device-side screenrecord is capped at ~3 min by Android. Rather
        # than just stopping mid-capture, the engine records back-to-back parts
        # until the user stops — each a valid, sharp clip (explicit high bitrate
        # + native size) — and pulls each one while the next records, so the
        # pulls leave no gaps.
        parts = []
        if self.stop_event.is_set():  # stopped before it started
            self.done.emit(parts)
            return

        def saved(path):
            parts.append(path)
            if not self.stop_event.is_set():
                self.part.emit(len(parts) + 1)  # the 3-min cap: the next part runs

        try:
            self.handler.screen_record_continuous(
                self.path,
                part_seconds=180,
                size=self.size,
                bit_rate=self.bit_rate,
                display_id=self.display_id,
                stop_event=self.stop_event,
                on_part=saved,
                safe=False,
            )
            self.done.emit(parts)
        except Exception as exc:
            if parts:
                self.done.emit(parts)  # keep whatever was captured
            else:
                self.fail.emit(f"{type(exc).__name__}: {exc}")


class MirrorPanel(QWidget):
    # The Screen settings popover's width (see _build_options_menu).
    _OPTIONS_WIDTH = 380
    log = Signal(str)
    # Display discovery results, for views that show the list (display manager).
    displays_changed = Signal(object)
    # True while a screen session shows video here, False when it goes idle.
    video_active_changed = Signal(bool)
    displays_failed = Signal(str)
    # The shape of the shown screen changed (another display, or the real video).
    display_shape_changed = Signal()
    # The current screen session shows video (its window is up).
    screen_ready = Signal()
    # A screen start failed for good (after scrcpy's retries, or a screencap
    # stream that ended with an error): nothing more will come of it.
    screen_failed = Signal(str)
    # A screen session finished stopping: nothing holds its window any more, so
    # the embed container may safely be destroyed (see DisplayWall._remove_tile).
    screen_stopped = Signal()
    # Maximize view was turned on (True) or off: the owner gives the screen the
    # whole tab (Device Control hides its controls panel) or restores it.
    max_view_changed = Signal(bool)
    # The toolbar's one-row width changed (Start/Stop swapped, the frame-rate
    # chip appeared…): an owner that sizes the screen card to it re-plans.
    toolbar_changed = Signal()
    # "All displays" was chosen: the device tab shows every display at once.
    all_displays_requested = Signal()
    # A start was not made because another page runs this display's screen
    # (the panel that runs it; see screen_registry).
    screen_elsewhere = Signal(object)
    # A start was not made because as many screens run as may (screen_limit);
    # the text says so, and where the setting is.
    screen_refused = Signal(str)
    # The screen was paused to make room for another (True), or that is over.
    pause_changed = Signal(bool)
    # How often the running session is re-fitted to the container and its
    # process polled, and the slower rate used while the panel is off screen
    # (nothing is visible to correct there, but the session stays live).
    POLL_MS = 500
    IDLE_POLL_MS = 2000
    # The screencap renderer's default frame-rate cap (it rarely reaches more
    # than 3 fps on a 1080x2400 phone; the cap keeps a small display modest).
    SCREENCAP_FPS = 5

    def __init__(
        self,
        handler,
        session,
        automotive=False,
        prefer_embed=True,
        parent=None,
        dispatcher=None,
    ):
        super().__init__(parent)
        self.handler = handler
        self.session_dict = session
        self.automotive = automotive
        self._scrcpy = None
        self._stopping_mirror = False
        self._mirror_stop_thread = None
        self._embed_timer = None
        self._fit_timer = None
        # the native window scrcpy lies in, and what keeps it over the screen
        self._video_host = None
        self._layout_watcher = _LayoutWatcher(self._place_soon, self)
        self._watched_parents = []
        self._host_sync_timer = QTimer(self)
        self._host_sync_timer.setSingleShot(True)
        self._host_sync_timer.setInterval(0)
        self._host_sync_timer.timeout.connect(self._sync_video_host)
        self._place_timer = QTimer(self)
        self._place_timer.setSingleShot(True)
        self._place_timer.setInterval(0)
        self._place_timer.timeout.connect(self._fit)
        # zoom and pan with the mouse: Ctrl + wheel zooms at the pointer,
        # Ctrl + drag (or a middle-button drag around the picture) moves it.
        # While Ctrl is held over scrcpy's picture its window lets the mouse
        # through to ours (see _let_mouse_through), looked at every 40 ms
        self._view_through = False  # scrcpy's window lets the mouse through
        self._view_drag = None  # (where the drag began, the pan then)
        self._view_wheel_rest = 0  # wheel units short of a step (touchpads)
        self._still_timer = QTimer(self)
        self._still_timer.setInterval(self._STILL_LOOK_MS)
        self._still_timer.timeout.connect(self._look_for_standstill)
        self._still, self._still_jobs, self._still_restarts = None, [], []
        self._still_paused = self._still_given_up = False
        self._view_timer = QTimer(self)
        self._view_timer.setInterval(self._VIEW_MS)
        self._view_timer.timeout.connect(self._check_view_mode)
        self._drag_timer = QTimer(self)  # one picture move per frame while dragging
        self._drag_timer.setSingleShot(True)
        self._drag_timer.setInterval(16)
        self._drag_timer.timeout.connect(self._apply_pan)
        # a start waiting for scrcpy to be downloaded (_install_scrcpy_then_start)
        self._install_thread = None
        self._install_spec = None
        self._install_tried = False
        self._embed_tries = 0
        self._win_first_seen = 0.0
        self._child_hwnd = None
        self._embed_parent_hwnd = None  # the container HWND scrcpy was adopted into
        self._separate_hwnd = None
        self._win_title = None
        self._mon = None
        self._embed_on = False
        self._retry_count = 0
        self._became_ready = False
        self._video_reported = True  # (until a session starts: _on_mirror_launched)
        # screen recording: scrcpy's own --record (the screen restarted with
        # it), or screenrecord on the device with the ADB screencap renderer
        self._recording = False
        self._record_finalizing = False
        self._rec_path = None
        busy.watch(self)
        self._rec_overwrites = None  # _file_stamp of a file already at _rec_path
        self._rec_error = ""  # why the last recording failed, for the exit's report
        self._rec_abandoned = False  # the exit was told not to wait for its save
        self._rec_began = None  # when the recording really ran (time.monotonic())
        self._rec_display_id = None
        self._rec_part = 1  # of a recording on the device: the file it is at
        self._rec_told = None  # what a host was told of it (recording_started)
        self._rec_why = ""  # what ended it: "stopped", "closed", "device-gone"
        self._rec_thread = None
        self._rec_stop = None
        self._rec_mode = None  # "integrated" (the screen's scrcpy) | "device" (screenrecord)
        self._rec_integrated_starting = False
        self._rec_wait = None
        self._shot = None
        self._shot_path = None
        self._closing = False  # guards deferred callbacks (retry timers)
        # The (device, display id) whose screen this panel runs, in the
        # registry every page shares: one screen per display (screen_registry),
        # and the one a refused start found running elsewhere.
        self._screen_key = None
        self._elsewhere_key = None
        # How many screens run at once (screen_limit): this panel's place
        # among them while it has a screen, a start the event loop is about
        # to make, what a paused screen starts again with, when the page was
        # last seen, and whether the user turned the sound on at this screen.
        self._place = None
        self._counted = False
        self._pausable = False
        self._start_due = False
        self._paused_spec = None
        self._seen_at = 0.0
        self._sound_asked = False
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(self._RESUME_DELAY_MS)
        self._resume_timer.timeout.connect(self._resume_screen)
        screen_limit.add(self)
        screen_limit.room().changed.connect(self._resume_soon)
        screen_registry.registry().device_gone.connect(self._on_device_gone)
        self._watched = None  # the embedded scrcpy's entry with scrcpy_watch
        self._how_ended = ""  # see ended_how()
        self._shape_stamp = None  # the log's size and time when its shape was read
        self._displays = []  # cached [{id,size,name}] from the last list
        self._displays_loaded = False
        # What decides whether keys for display 0 name it (set_device): the
        # number of displays when this panel cannot count them itself, and
        # the device's Android API level.
        self._device_displays = None
        self._sdk = None
        self._quiet_scan = False
        self._fixed_display = False  # a tile locked to one display (all-displays tab)
        self._video_aspect = None  # real width / height of the embedded video, once seen
        self._dt = None
        self._launch_thread = None
        self._launch_pending = False
        self._cancel_launch = False
        self._queued_start = None
        self._launch_spec = {}
        self._log_path = None
        self._scrcpy_error = ""  # the last failed start's output, shown on demand
        self._max_hidden = []
        self._rec_status_text = None  # the recording's own status line, while shown
        self._retry_pending = False
        self._retry_generation = 0
        self._retry_error = ""  # the failure a scheduled retry follows
        self._owns_dispatcher = dispatcher is None
        self._dispatcher = dispatcher or DeviceCommandDispatcher()
        self._rec_restore_spec = None
        self._rec_restore_after_finish = False
        self._launch_opts = None  # the options of the current screen session
        self._default_display_size = None
        self._poll_interval = self.POLL_MS  # slowed while the panel is off screen
        self._polling_held = False  # the page asked for that (set_polling_paused)
        self._out_of_sight = False  # this panel was hidden

        self._named = ()  # the screen buttons that show their names (see name_screen_actions)
        # Screen options. The popover that edits them is built on first use
        # (see _ensure_options_menu): a wall of display tiles never opens one,
        # and each popover is a few hundred KB of widgets. Until then these
        # values are the options; afterwards the popover's controls keep them.
        # scrcpy runs with its own defaults; an option here adds something
        # only when the user ticks it.
        self._opt = {
            "audio": bool(settings_mod.get("scrcpy_audio", True)),
            # --render-driver=software, only when ticked (never by itself)
            "soft": False,
            "embed": bool(prefer_embed),
            "kb_uhid": False,
            "cam_front": False,
        }
        self._options_built = False
        # "scrcpy" | "screencap" for this panel only; None follows Settings
        self._backend_override = None
        self._screencap = None  # the ScreencapView while that renderer shows the screen
        self._screencap_threads = []  # capture workers of stopped views, still finishing
        self._screencap_fps = self.SCREENCAP_FPS
        self._zoom = 1.0  # over the fitted picture
        self._pan = [0.5, 0.5]  # which part of a zoomed picture shows (0 to 1)
        self._syncing_zoom = False
        self._no_picture_asked = False  # the "no picture yet" question, once a start
        self._no_picture_retried = False  # the one restart of a screen that stayed black
        self._next_step_box = None  # the "scrcpy is not starting" question, while open
        self._next_step_running = False  # whether that question is about a live scrcpy
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # One toolbar row: the display picker, Start/Stop and the renderer's
        # frame rate on the left; icon-only screen actions and view toggles on
        # the right. It wraps only when the panel is too narrow for one row
        # (Device Control sizes the screen card so it rarely is: every row
        # here costs the device picture height).
        bar_w = QWidget()
        bar_w.setObjectName("pageToolbar")
        bar_w.setAttribute(Qt.WA_StyledBackground, True)
        bar = ToolbarFlowLayout(bar_w, hspacing=6, vspacing=4)
        bar.setContentsMargins(10, 6, 10, 6)
        self._toolbar_widget = bar_w

        # ---- Primary screen controls ----
        self.cmb_display = _ElidingCombo()
        self.cmb_display.addItem("default display", None)
        self.cmb_display.setMinimumWidth(120)
        self.cmb_display._sync_tooltip()
        self.cmb_display.activated.connect(self._on_display_combo_changed)

        self.btn_mirror = QPushButton()
        self.btn_mirror.setProperty("role", "ok")
        self.btn_mirror.setIcon(_icon("play", "on-accent"))
        self.btn_mirror.setIconSize(QSize(16, 16))
        # This primary action deliberately follows the view mode selected in
        # Options.  The nearby pop-out control is the unambiguous way to force
        # a native window, so the two paths can never be mistaken for each
        # other.
        self.btn_mirror.clicked.connect(lambda _checked=False: self.start())

        self.btn_popout = self._icon_button(
            "external",
            "Separate window",
            "Separate window: show the device screen in a dedicated native scrcpy window",
            tone="accent",
        )
        self.btn_popout.clicked.connect(self._popout_mirror)

        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setProperty("role", "danger")
        self.btn_stop.setIcon(_icon("stop", "on-danger"))
        self.btn_stop.setIconSize(QSize(16, 16))
        self.btn_stop.setToolTip("Stop showing the device screen")
        self.btn_stop.clicked.connect(self.stop)
        self.btn_stop.setEnabled(False)
        self.btn_stop.setVisible(False)

        # The renderer's measured frame rate ("screencap · 4.5 fps"), shown in
        # the toolbar while screencap frames run — never over the picture.
        self.lbl_renderer = QLabel("")
        self.lbl_renderer.setObjectName("deviceChip")
        self.lbl_renderer.setToolTip(
            "ADB screencap renderer: device frames shown per second. Choose scrcpy "
            "in Options or Settings for smooth video."
        )
        self.lbl_renderer.setVisible(False)

        self.btn_shot = self._icon_button(
            "camera", "Screenshot", "Capture a PNG screenshot of the device screen"
        )
        # QPushButton.clicked carries a ``checked`` boolean. Passing it to
        # _take_screenshot made the default display become ``False`` (hence
        # filenames like screenshot-dispFalse-...), instead of no display ID.
        self.btn_shot.clicked.connect(lambda _checked=False: self._take_screenshot())

        self.btn_record = self._icon_button(
            "record",
            "Record…",
            "Record the device screen to a video file. Click again to stop & save.",
            tone="red",
        )
        self.btn_record.setEnabled(True)
        self.btn_record.clicked.connect(self._toggle_record)

        self.btn_opts = self._icon_button("settings", "Options", None)
        self.btn_opts.setPopupMode(QToolButton.InstantPopup)
        self.btn_opts.setToolTip(
            "Screen options: renderer, audio, rendering, embedding, keyboard and camera."
        )
        # An empty menu until the button is first used: the press (or the
        # menu's aboutToShow, for a programmatic popup) fills it.
        self.btn_opts.setMenu(QMenu(self.btn_opts))
        self.btn_opts.menu().aboutToShow.connect(self._ensure_options_menu)
        self.btn_opts.installEventFilter(self)
        self._sync_start_mode(self._opt["embed"])

        # Audio needs to be as discoverable as recording, not buried inside a
        # large settings popover.  scrcpy sets its audio up when it starts, so
        # a running screen is started again with the new choice, in place.
        self.btn_audio = self._icon_button("volume-up", "Audio on", None, tone="accent")
        self.btn_audio.setCheckable(True)
        self.btn_audio.toggled.connect(self._on_audio_enabled_changed)
        self._sync_audio_button()

        self.act_max = QAction("Maximize view", self)
        self.act_max.setCheckable(True)
        self.act_max.toggled.connect(self._toggle_max)

        # Max view is used frequently with a portrait/IVI screen, so keep it
        # beside the primary controls as well as in Screen options. The owner
        # (Device Control) hides its controls panel so the screen fills the
        # tab; the main window's docks are hidden too (_toggle_max).
        self.btn_max = self._icon_button("maximize", "Maximize view", None)
        self.btn_max.setCheckable(True)
        self.btn_max.toggled.connect(self.act_max.setChecked)
        self.act_max.toggled.connect(self._sync_max_buttons)
        # Esc restores the view. Enabled only while maximized, and only while the
        # keyboard focus is inside this panel: in split view another pane (the
        # Terminal clearing its line) keeps its own Esc. The screen itself keeps
        # Esc as a device key while it has the keyboard (it accepts
        # ShortcutOverride). Maximizing moves focus here when it was elsewhere
        # (_focus_for_esc), so Esc works straight after the click.
        from PySide6.QtGui import QShortcut

        self._esc_restore = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc_restore.setContext(Qt.WidgetWithChildrenShortcut)
        self._esc_restore.setEnabled(False)
        self._esc_restore.activated.connect(lambda: self.act_max.setChecked(False))

        # Zoom: the picture is made larger than its place and clipped by it,
        # so the renderer really draws more pixels and touches still land right.
        self.btn_zoom_out = self._icon_button("zoom-out", "Zoom out", "Zoom out (Ctrl + wheel over the screen)")
        self.btn_zoom_out.clicked.connect(lambda _checked=False: self._zoom_step(-1))
        self._zoom_in_tip = (
            "Zoom in (Ctrl + wheel over the screen zooms where the pointer is). "
            "Move around with the scroll bars, or hold Ctrl and drag the picture. "
            "Clicks and touches still reach the right place on the device."
        )
        self.btn_zoom_in = self._icon_button("zoom-in", "Zoom in", self._zoom_in_tip)
        self.btn_zoom_in.clicked.connect(lambda _checked=False: self._zoom_step(1))
        self.btn_zoom = QToolButton()
        self.btn_zoom.setText("Fit")
        self.btn_zoom.setToolTip("Zoom level. Over the screen: Ctrl + wheel zooms, Ctrl + drag moves the picture")
        self.btn_zoom.setMinimumWidth(52)
        self.btn_zoom.setPopupMode(QToolButton.InstantPopup)
        zoom_menu = QMenu(self.btn_zoom)
        zoom_menu.addAction("Fit to the window", lambda: self._zoom_to(1.0))
        zoom_menu.addAction("Fill the window", lambda: self._zoom_to(self._fill_zoom()))
        zoom_menu.addAction("Actual pixels (1:1)", lambda: self._zoom_to(self._actual_pixels_zoom()))
        zoom_menu.addSeparator()
        for factor in (2.0, 3.0, 4.0):
            zoom_menu.addAction(f"{int(factor * 100)}%", lambda f=factor: self._zoom_to(f))
        self.btn_zoom.setMenu(zoom_menu)

        for w in (self.cmb_display, self.btn_mirror, self.btn_stop, self.lbl_renderer):
            bar.addWidget(w)
        bar.addStretch()  # the rest (and add_toolbar_widget) sits on the right
        for w in (
            self.btn_zoom_out,
            self.btn_zoom,
            self.btn_zoom_in,
            self.btn_popout,
            self.btn_audio,
            self.btn_opts,
            self.btn_shot,
            self.btn_record,
            self.btn_max,
        ):
            bar.addWidget(w)
        self._toolbar = bar
        self._sync_max_buttons(False)
        # any change of the toolbar's items (a label, a shown/hidden button)
        # re-checks the width it needs on one row (_note_toolbar_width)
        bar_w.installEventFilter(self)
        lay.addWidget(bar_w)

        self.status = QLabel("")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setWordWrap(True)
        self.status.setContentsMargins(12, 6, 12, 6)
        self.status.setVisible(False)
        # A locked tile reports a failed start here instead of in a dialog, with
        # a link that opens scrcpy's log (see _show_scrcpy_log).
        self.status.linkActivated.connect(self._on_status_link)
        lay.addWidget(self.status)

        # While the screen is recorded: directly above the picture, in a row
        # of its own (scrcpy's window hides whatever lies under it).
        self._rec_bar = RecordBar()
        self._rec_bar.hide()
        self._rec_bar.stop_requested.connect(self._toggle_record)
        lay.addWidget(self._rec_bar)

        self._key_batcher = None
        # A click on the embedded video arrives as WM_PARENTNOTIFY while SDL is
        # still handling it; take the keyboard a moment later (see
        # _on_embedded_child_click).
        self._click_focus_timer = QTimer(self)
        self._click_focus_timer.setSingleShot(True)
        self._click_focus_timer.timeout.connect(self._focus_after_child_click)
        self._click_focus_recheck = False
        # True while scrcpy's own SDL window holds the keyboard (the native
        # route, see _focus_embedded); False while keys reach the container.
        self._native_keyboard = False
        # scrcpy's window, when it kept the keyboard because it did not answer
        # (see _release_native_keyboard and _take_back_keyboard)
        self._keyboard_left_with = None
        self._keyboard_route = None  # the route last reported in the log
        self._native_kb_timer = QTimer(self)
        self._native_kb_timer.setSingleShot(True)
        self._native_kb_timer.timeout.connect(self._reassert_native_keyboard)
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_app_focus_changed)
            app.applicationStateChanged.connect(self._on_app_state_changed)

        # the screen's place in the page; it also takes the keyboard and
        # forwards it to the device when scrcpy can't (see _EmbedContainer)
        self.container = _EmbedContainer(
            self._send_key,
            on_key_release=self._release_key,
            on_paste=lambda text: self.log.emit(device_paste_message(text)),
        )
        self.container.takes_keys = lambda: bool(self._child_hwnd or self._screencap)
        self.container.setMinimumHeight(self._PICTURE_MIN_H)
        self.container.installEventFilter(self)  # click margins -> focus mirror
        # Idle state shown over the video area: a device-shaped frame with the
        # same Start / Separate window actions as the toolbar. The area turns
        # into the black video surface only while a screen session is active.
        self.empty_state = _IdleScreen(self.container, automotive=automotive)
        # the idle frame follows the selected display's real shape
        self.cmb_display.currentIndexChanged.connect(self._sync_idle_shape)
        self.empty_state.btn_start.clicked.connect(lambda _checked=False: self.start())
        self.empty_state.btn_window.clicked.connect(
            lambda _checked=False: self._popout_mirror()
        )
        self._video_active = None
        # The scroll bars move a zoomed picture; they are outside the picture,
        # whose clicks and wheel belong to the device.
        self._pan_v = QScrollBar(Qt.Vertical)
        self._pan_h = QScrollBar(Qt.Horizontal)
        for bar_widget, axis in ((self._pan_h, 0), (self._pan_v, 1)):
            bar_widget.setRange(0, 1000)
            bar_widget.hide()
            bar_widget.valueChanged.connect(lambda value, a=axis: self._on_pan(a, value))
        area = QGridLayout()
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(0)
        area.addWidget(self.container, 0, 0)
        area.addWidget(self._pan_v, 0, 1)
        area.addWidget(self._pan_h, 1, 0)
        area.setRowStretch(0, 1)
        area.setColumnStretch(0, 1)
        lay.addLayout(area, 1)
        self._sync_zoom_controls()
        self._sync_start_mode(self._opt["embed"])
        self._sync_renderer_controls()
        self._sync_video_surface(False)

    def showEvent(self, event):
        super().showEvent(event)
        # Settings → Screen renderer may have changed while this was hidden
        self._sync_start_mode()
        self._refresh_buttons()
        if not event.spontaneous():  # (not the window coming back from the taskbar)
            self._out_of_sight = False
            self._seen_at = time.monotonic()
            self._sync_polling()
            self._sync_place()
            self._host_sync_timer.start()
            self._resume_soon()

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():
            self._out_of_sight = True
            self._seen_at = time.monotonic()
            self._sync_polling()
            self._sync_place()  # (out of sight, it may be paused for another)
            self._resume_timer.stop()
            self._release_native_keyboard()
            self._host_sync_timer.start()

    # ----- the native window scrcpy lies in -----
    def _host_hwnd(self) -> int:
        """The window scrcpy is, or will be, a child of."""
        host = self._video_host
        return int(host.winId()) if host is not None else int(self.window().winId())

    def _ensure_video_host(self):
        """This panel's :class:`_VideoHost`, on the window the panel is in."""
        window = self.window()
        host = self._video_host
        if host is None:
            host = _VideoHost(window, on_child_click=self._on_embedded_child_click,
                              on_view=self._on_view_event)
            self._video_host = host
            host.place_mask = self._place_video_host  # (a card over it: placed again, with the card's hole)
            self.destroyed.connect(host.deleteLater)  # (never before scrcpy has gone)
            self._paint_under_host(window)
        elif host.parentWidget() is not window:
            host.setParent(window)
        self._watch_parents()
        return host

    @staticmethod
    def _paint_under_host(window) -> None:
        """Let the window's painting reach the area under scrcpy's window.

        The GPU shows that window on a surface of its own, so painting under
        it changes nothing on screen, and the moment it goes, what lies under
        it is already the new page.  Clipped out, that area kept whatever was
        painted there last: the page before, for a moment, after every change.
        """
        if not _IS_WIN:
            return
        try:
            _ctypes, u = _win_api()
            hwnd = int(window.winId())
            getter = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            setter = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
            style = getter(hwnd, _GWL_STYLE)
            if style & _WS_CLIPCHILDREN:
                setter(hwnd, _GWL_STYLE, style & ~_WS_CLIPCHILDREN)
        except Exception:
            pass

    def _watch_parents(self) -> None:
        """Follow the widgets around the screen: one of them can move it
        without the screen's own position in its parent changing."""
        chain = []
        widget = self.container
        while widget is not None:
            chain.append(widget)
            if widget.isWindow():
                break
            widget = widget.parentWidget()
        if chain == self._watched_parents:
            return
        for widget in self._watched_parents:
            try:
                widget.removeEventFilter(self._layout_watcher)
            except RuntimeError:
                pass
        for widget in chain:
            widget.installEventFilter(self._layout_watcher)
        self._watched_parents = chain

    def _place_soon(self) -> None:
        if self._video_host is not None and self._child_hwnd:
            self._place_timer.start()

    def shown_part(self) -> QRect:
        """The part of the container that shows, in its own coordinates: all
        of it, unless a page that scrolls (the IVI Displays tab) has moved
        some of it out of sight, or the session tree lies over it (scrcpy's
        window would hide the tree: see SessionDrawer.free_part)."""
        rect = QRect(QPoint(0, 0), self.container.size())
        widget = self.container.parentWidget()
        while widget is not None and not widget.isWindow():
            free = getattr(widget, "free_part", None)
            room = free() if free is not None else QRect(QPoint(0, 0), widget.size())
            rect = rect.intersected(
                QRect(self.container.mapFrom(widget, room.topLeft()), room.size()))
            widget = widget.parentWidget()
        return rect

    def _place_video_host(self) -> None:
        """Lay the host exactly over the container, cut to the part of the
        container that shows: scrcpy's window is not part of the page, so a
        page that scrolls would otherwise leave it drawn over the page's
        toolbar or beyond it (7.1.1)."""
        host = self._video_host
        if host is None:
            return
        self._watch_parents()
        area = QRect(self.container.mapTo(self.window(), QPoint(0, 0)), self.container.size())
        if host.geometry() != area:
            host.setGeometry(area)
        shown = self.shown_part()
        if shown.isEmpty():
            if not host.isHidden():
                host.hide()  # scrolled out of sight
            return
        from ...gui import toast
        # (with the holes for the cards over it: placed every half second, the mask wiped them and the cards were cut)
        region = toast.masked(host, QRegion(shown))
        if region == QRegion(QRect(QPoint(0, 0), self.container.size())):
            if not host.mask().isEmpty():
                host.clearMask()
        elif host.mask() != region:
            host.setMask(region)
        if host.isHidden() and bool(self._child_hwnd) and self.isVisible():
            host.show()  # scrolled back into sight
            self._view_timer.start()

    def _sync_video_host(self) -> None:
        """Show or hide scrcpy's window, once the page around it has painted.

        Nothing on screen has changed until the new page is flushed, and the
        window goes (or comes) right after that: the old page stays whole
        until the new one is ready, and no frame shows part of each.
        """
        host = self._video_host
        if host is None or self._closing:
            return
        wanted = bool(self._child_hwnd) and self.isVisible() and not self.shown_part().isEmpty()
        if wanted == (not host.isHidden()):
            if wanted:
                self._place_video_host()
            return
        from PySide6.QtCore import QCoreApplication

        window = self.window()
        QCoreApplication.sendPostedEvents(window, QEvent.UpdateRequest)
        if wanted:
            self._place_video_host()
            host.show()
            self._view_timer.start()  # (it stops while the picture is out of sight)
            self._place_timer.start()  # (and its size, once the page has settled)
        else:
            host.hide()
            QCoreApplication.sendPostedEvents(window, QEvent.UpdateRequest)

    def __getattr__(self, name):
        # The options popover's controls exist once it is built; asking for
        # one (tests, older callers) builds it.
        if name in _LAZY_OPTION_ATTRS and not self.__dict__.get("_options_built", True):
            self._ensure_options_menu()
            if name in self.__dict__:
                return self.__dict__[name]
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def eventFilter(self, obj, event):
        if obj is self.__dict__.get("_toolbar_widget"):
            if event.type() == QEvent.LayoutRequest:
                self._note_toolbar_width()
            return super().eventFilter(obj, event)
        if obj is self.__dict__.get("btn_opts"):
            if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress):
                self._ensure_options_menu()  # before QToolButton sizes the popup
            return super().eventFilter(obj, event)
        if obj is self.__dict__.get("container") and event.type() == QEvent.Resize:
            self.empty_state.setGeometry(self.container.rect())
            self._place_screencap()
            self._sync_zoom_controls()
            self._place_soon()  # the picture follows at once, not at the next poll
        if (obj is self.container or obj is self._screencap) and event.type() in _VIEW_EVENTS \
                and self._on_view_event(obj, event):
            return True
        # A click on the container's margins targets the mirror.  Importantly,
        # changing tabs or interacting with the Device Controls never does:
        # that previously put keystrokes into an unrelated NikShBridge field.
        if obj is self.container and event.type() == QEvent.MouseButtonPress and self._child_hwnd:
            self._focus_embedded(Qt.MouseFocusReason)
        return super().eventFilter(obj, event)

    # A click on the video notifies us before SDL has processed it; SDL may
    # then focus its own window, so the keyboard is claimed after this delay
    # and confirmed once more a little later.
    _CLICK_FOCUS_DELAY_MS = 30
    _CLICK_FOCUS_RECHECK_MS = 250

    def _on_embedded_child_click(self):
        """WM_PARENTNOTIFY: the user pressed a mouse button on the scrcpy video.

        Runs inside native message handling, so it only schedules the focus
        change. Mouse input keeps going to scrcpy (Windows routes it by cursor
        position); only the keyboard is redirected to the container.
        """
        if self._closing or not self._child_hwnd:
            return
        frame_cell_of(self)  # (side by side with others: the keyboard is this one's)
        self._click_focus_recheck = True
        self._click_focus_timer.start(self._CLICK_FOCUS_DELAY_MS)

    def _focus_after_child_click(self):
        if self._closing or not self._child_hwnd:
            return
        if not self._click_focus_recheck and not self.container.hasFocus():
            return  # the user moved on to another control meanwhile
        self._focus_embedded(Qt.MouseFocusReason)
        if self._click_focus_recheck:
            self._click_focus_recheck = False
            self._click_focus_timer.start(self._CLICK_FOCUS_RECHECK_MS)

    def _focus_embedded(self, reason=Qt.OtherFocusReason):
        """Give the embedded screen the keyboard after an explicit user action.

        Native first: Win32 focus goes to scrcpy's SDL child window, so scrcpy
        reads the keys itself (fast, correct key repeat, no adb per key).  Qt
        focus still moves to the container, so choosing any other NikShBridge
        widget is noticed (_on_app_focus_changed) and takes the keyboard back.
        When Windows refuses, Win32 focus goes to the window and the container,
        which has Qt's focus, forwards keys over ADB (_KeyBatcher).  While the keyboard
        is with a scrcpy that does not answer, nothing moves (every focus
        change would wait for scrcpy).
        Returns whether the container took focus.
        """
        if not self.container.isVisible():
            return False
        if self._screencap is not None:
            self._screencap.setFocus(reason)  # it reads the keys itself
            return True
        if self._child_hwnd and not _focus_owner_answering():
            return False
        self.container.setFocus(reason)
        if self._child_hwnd:
            native = False
            try:
                native = _focus_embedded_child(self._child_hwnd, self._host_hwnd())
            except Exception:
                native = False
            self._native_keyboard = native
            if not native:
                try:
                    _claim_native_focus(int(self.window().winId()))
                except Exception:
                    pass
            self._report_keyboard_route(native)
        return True

    def _report_keyboard_route(self, native):
        """Log which keyboard route is in use, once per change."""
        route = "native" if native else "adb"
        if route == self._keyboard_route:
            return
        self._keyboard_route = route
        if native:
            self.log.emit(
                "[INFO] keyboard: keys go straight to scrcpy's window "
                "(fast, with normal key repeat)."
            )
        else:
            self.log.emit(
                "[INFO] keyboard: Windows did not let scrcpy's window take the "
                "keyboard; keys are sent over adb instead (slower)."
            )

    def _on_app_focus_changed(self, old, new):
        """Keep the native keyboard route in step with Qt's focus widget."""
        if self._closing or not self._native_keyboard:
            return
        try:
            container = self.container
        except RuntimeError:
            return
        if new is container:
            if old is None:
                # NikShBridge is active again; Windows focuses the top-level
                # window on activation, so hand the keyboard back to scrcpy.
                self._native_kb_timer.start(self._CLICK_FOCUS_DELAY_MS)
            return
        if new is None:
            return  # deactivated, or focus cleared: no widget wants the keys
        self._release_native_keyboard(new)

    def _on_app_state_changed(self, state):
        if state == Qt.ApplicationActive and self._native_keyboard and not self._closing:
            self._native_kb_timer.start(self._CLICK_FOCUS_DELAY_MS)

    def _reassert_native_keyboard(self):
        """Return the keyboard to scrcpy's window after NikShBridge is activated
        again, if the user had given it there and no other widget took it."""
        if self._closing or not self._native_keyboard or not self._child_hwnd:
            return
        if self._view_through:  # (no window takes the keyboard while it is switched off)
            self._view_had_keyboard = True
            return
        try:
            if not self.container.hasFocus() or not self.isActiveWindow():
                return
            native = _focus_embedded_child(self._child_hwnd, self._host_hwnd())
            if not native:
                self._native_keyboard = False
                _claim_native_focus(int(self.window().winId()))
            self._report_keyboard_route(native)
        except Exception:
            pass

    def _release_native_keyboard(self, target=None, *, if_lost=False):
        """Take the keyboard back from scrcpy's SDL window.

        Win32 focus moves to *target*'s native window (by default this panel's
        top-level window), but only while the SDL child still holds it.  A
        scrcpy that does not answer keeps it for now (taking it would wait
        with scrcpy): :meth:`_take_back_keyboard` finishes the job once it
        answers again, or has gone.
        """
        was, self._native_keyboard = self._native_keyboard, False
        self._native_kb_timer.stop()
        if was:
            _let_go_of_keys(self._child_hwnd)
        if not was or not self._child_hwnd:
            return
        if not _answering(self._child_hwnd):
            self._keyboard_left_with = self._child_hwnd
            return
        try:
            widget = target if target is not None else self.window()
            # effectiveWinId() is empty until the widget itself is created;
            # its top-level window then owns Qt's keyboard input.
            hwnd = widget.effectiveWinId() or widget.window().winId()
            _release_child_focus(
                self._child_hwnd,
                int(hwnd),
                if_lost=bool(if_lost and self.isActiveWindow()),
            )
        except Exception:
            pass

    def _take_back_keyboard(self) -> None:
        """Finish a keyboard release that waited for scrcpy to answer (see
        :meth:`_release_native_keyboard`): once it answers again, or once it
        has gone, when the focus it had is otherwise lost."""
        child = self._keyboard_left_with
        if child is None:
            return
        if self._native_keyboard:
            self._keyboard_left_with = None  # the keyboard was given back to it
            return
        if not _answering(child):
            return
        self._keyboard_left_with = None
        try:
            window = int(self.effectiveWinId() or 0)  # (never creates one)
            if window:
                _release_child_focus(child, window, if_lost=self.isActiveWindow())
        except Exception:
            pass

    def _disconnect_focus_tracking(self):
        from PySide6.QtWidgets import QApplication

        self._native_kb_timer.stop()
        app = QApplication.instance()
        if app is None:
            return
        for signal, slot in (
            (app.focusChanged, self._on_app_focus_changed),
            (app.applicationStateChanged, self._on_app_state_changed),
        ):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def _restore_mirror_focus(self, *, direct: bool = False):
        """Return focus after a toolbar action without activating Qt's menus.

        Embedded typing is delivered by the screen container through ADB. A
        native scrcpy window uses a Win32 handoff. Either route is changed only
        by a direct device, Record, or Stop click.  ``direct`` is reserved for a
        live toolbar click (such as Record): on Windows, that is the only time
        we can reliably transfer keyboard focus across processes.  Do not use
        it from a timer.
        """
        if self._screencap is not None:
            if direct and self._screencap.isVisible():
                self._screencap.setFocus(Qt.OtherFocusReason)
            return
        if self._scrcpy is None or not self._scrcpy.running:
            return
        if self._embed_on:
            if direct:
                self._focus_embedded()
            return
        if direct:
            self._focus_separate_window(focus_keyboard=True)
        else:
            self._focus_separate_window()

    def yield_keyboard(self):
        """Release embedded-screen keyboard capture when another page is chosen."""
        try:
            # A click-focus still pending must not pull the keyboard back.
            self._click_focus_timer.stop()
            self._click_focus_recheck = False
            # scrcpy's own window may hold the keyboard: give it back to Qt.
            self._release_native_keyboard()
            # Calling clearFocus is harmless when another widget already owns
            # focus, and it prevents the native embedded container retaining a
            # stale Qt focus owner in a split layout.
            self.container.clearFocus()
            if self._screencap is not None:
                self._screencap.clearFocus()
        except Exception:
            pass

    def _icon_button(self, name, text, tip, tone="text"):
        """A compact toolbar button showing a theme-following vector icon. The
        label stays its text (tooltip + accessibility), so the toolbar fits on
        one row."""
        button = QToolButton()
        button.setObjectName("iconButton")
        button.setIcon(_icon(name, tone))
        button.setIconSize(QSize(18, 18))
        button.setText(text)
        button.setAccessibleName(text)
        button.setToolButtonStyle(Qt.ToolButtonIconOnly)
        button.setToolTip(tip or text)
        return button

    def _sync_video_surface(self, active: bool) -> None:
        """Black video surface while a session runs; empty state when idle."""
        empty = getattr(self, "empty_state", None)
        if empty is None:
            return
        empty.setVisible(not active)
        if self._video_active is active:
            return
        self._video_active = active
        # the idle area shows the card surface; only live video sits on black
        self.container.setStyleSheet("background:#000;" if active else "")
        self.video_active_changed.emit(bool(active))

    def name_screen_actions(self) -> None:
        """Remote Control's toolbar: Screenshot, Record and Maximize with their
        names where the row has room for them (a display's tile keeps the
        icons).  They are no part of the width the toolbar asks for."""
        self._named = (self.btn_shot, self.btn_record, self.btn_max)
        for button in self._named:
            button.setObjectName("screenAction")
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            self._toolbar.set_label_first_to_go(button)
        self.btn_stop.setText("Stop screen")
        # (on one row at 1366 px, beside one column of controls)
        self.btn_zoom.setMinimumWidth(44)
        for button in (self.btn_zoom_out, self.btn_zoom_in):
            button.setProperty("flush", "true")
            button.setMinimumSize(24, 28)
        self._toolbar.setSpacing(4)
        self._toolbar.setContentsMargins(8, 6, 8, 6)
        self._sync_start_mode()
        self._sync_max_buttons(self.act_max.isChecked())
        self._refresh_buttons()

    def add_toolbar_widget(self, widget) -> None:
        """Append a caller-owned control to the screen toolbar."""
        self._toolbar.addWidget(widget)

    def ensure_embedded(self) -> None:
        """Keep the embedded scrcpy window attached and placed after Device
        Control moves between parents (split view).

        The host stays on the window through such a move, so this is usually
        just a re-fit; re-adopting on a changed handle is a cheap safety net.
        """
        if self._closing or not self._child_hwnd or not _IS_WIN:
            return
        if self._scrcpy is None or not self._scrcpy.running:
            return
        try:
            host = self._ensure_video_host()
            self._place_video_host()
            parent = int(host.winId())
            _ctypes, u = _win_api()
            attached = int(u.GetParent(self._child_hwnd) or 0)
            if parent != self._embed_parent_hwnd or attached != parent:
                if not _answering(self._child_hwnd):
                    # Re-parenting waits for scrcpy's window to answer: try
                    # again in a moment rather than hang with a stuck scrcpy.
                    QTimer.singleShot(int(_SILENT_RETRY_S * 1000), self.ensure_embedded)
                    return
                _reparent(self._child_hwnd, parent, host.width(), host.height())
                self._embed_parent_hwnd = parent
        except Exception as exc:
            self.log.emit(f"[WARNING] could not re-attach the embedded screen: {exc}")
            return
        self._fit()
        self._host_sync_timer.start()

    def keep_window_open(self) -> bool:
        """Let a separate scrcpy window outlive this panel: NikShBridge is exiting
        with Settings → Startup "Close ADB and scrcpy when NikShBridge closes" off.

        The panel forgets the session, so closing it leaves the window alone.
        A screen shown inside the tab cannot outlive the tab, and a recording
        is still finished by the normal close, so only a plain separate window
        is kept.  True when one was."""
        session = self._scrcpy
        if session is None or not session.running:
            return False
        if self._embed_on or self._child_hwnd or self._recording:
            return False
        self._release_viewer()
        self._scrcpy = None
        # The window still uses the device connection: the closing tab must
        # not drop it (DeviceTab.close_session reads this).
        self._window_kept = True
        return True

    def _integrated_recording_blocks(
        self,
        message="Stop the current recording before changing displays.",
        *,
        restore_selection=False,
    ) -> bool:
        """True (with a status hint) while scrcpy itself records: changing the
        view would restart that one process and end the recording."""
        if not (self._recording and self._rec_mode == "integrated"):
            return False
        if restore_selection:
            self._sync_display_selection(self._screen_display())
        self.status.show()
        self.status.setText(message)
        return True

    def _recording_save_blocks(self) -> bool:
        """True (with a status hint) while a recording is being saved that a
        screen start waits for."""
        if not self._record_finalizing:
            return False
        self.status.show()
        self.status.setText("Wait for the recording to finish saving before restarting the screen.")
        return True

    def _send_key(self, kind, payload, auto_repeat=False):
        """Forward one key press to the device over ADB, in order, through the
        shared device command dispatcher (the fallback keyboard route)."""
        if self._closing:
            return
        if self._key_batcher is None:
            self._key_batcher = _KeyBatcher(
                self.handler, self._dispatcher, self, display_id=self.key_display_id
            )
            self._key_batcher.note.connect(self.log)
        self._key_batcher.push(kind, payload, auto_repeat)

    def input_display_id(self):
        """The logical display this panel's input goes to (None = default):
        the display of the running screen, else the picker's choice."""
        spec = self._launch_spec or {}
        if self.is_active() and "display_id" in spec:
            value = spec.get("display_id")
        else:
            value = self.cmb_display.currentData()
        try:
            return int(value) or None
        except (TypeError, ValueError):
            return None

    def set_device(self, displays=None, sdk=None) -> None:
        """How many displays the device has, and its Android API level (None:
        not known).  *displays* None: as many as this panel lists itself; a
        tile locked to one display is told by the displays tab."""
        self._device_displays = None if displays is None else int(displays)
        self._sdk = sdk
        self._sync_view_device()

    def _display_count(self) -> int:
        if self._device_displays is not None:
            return self._device_displays
        return len(self._displays)

    def _sync_view_device(self) -> None:
        """A screencap view sends its own keys: it names display 0 by the
        same rule as :meth:`key_display_id`."""
        view = self._screencap
        if view is not None:
            view.set_device(self._display_count(), self._sdk)

    def key_display_id(self):
        """The display this panel's keys and typed text are sent with, or
        None for the plain command.  Display 0 is named too on a device with
        several displays: Android sends a key without one to the display in
        focus (``device_commands.input_display``)."""
        return input_display(self.input_display_id(), self._display_count(), self._sdk)

    def _release_key(self, code):
        """A device key was released: drop its queued, unstarted repeats."""
        if self._key_batcher is not None:
            self._key_batcher.release(code)

    def _kb_mode(self):
        """The scrcpy --keyboard mode from the options popover: None = scrcpy's
        own default (SDK — identical to running scrcpy by hand), 'uhid' only
        when explicitly chosen."""
        return "uhid" if self._opt["kb_uhid"] else None

    def _set_option(self, key, value) -> None:
        """Change one screen option, and its popover control when that exists."""
        self._opt[key] = value
        widget = self.__dict__.get(_OPTION_CONTROLS.get(key, ""))
        if widget is None:
            return
        if isinstance(widget, QComboBox):
            index = widget.findData(value)
            if index >= 0 and index != widget.currentIndex():
                widget.setCurrentIndex(index)
        elif widget.isChecked() != bool(value):
            widget.setChecked(bool(value))

    def _ensure_options_menu(self) -> None:
        """Fill the Options button's popover the first time it is needed."""
        if self.__dict__.get("_options_built", True):
            return
        self._options_built = True
        self._build_options_menu(self.btn_opts.menu())
        self._sync_all_displays_button()
        self._sync_max_buttons(self.act_max.isChecked())
        self._sync_renderer_controls()

    def _track_option(self, key, widget) -> None:
        """Keep ``self._opt[key]`` in step with a popover control."""
        if isinstance(widget, QComboBox):
            widget.currentIndexChanged.connect(
                lambda _i, k=key, w=widget: self._opt.__setitem__(k, w.currentData())
            )
        else:
            widget.toggled.connect(lambda on, k=key: self._opt.__setitem__(k, bool(on)))

    def _build_options_menu(self, menu=None, automotive=None, prefer_embed=None):
        """The Options POPOVER: a real, themed panel (via QWidgetAction) with
        grouped checkboxes, radio groups and per-option hints — replacing the
        old checkable menu whose tiny tick marks and stay-open hack read as
        broken. Toggling anything keeps the popover open; click outside (or the
        Done button) to dismiss. Controls start from (and keep) ``self._opt``."""
        from PySide6.QtWidgets import QWidgetAction, QRadioButton, QButtonGroup

        if not isinstance(menu, QMenu):
            menu = QMenu(self.btn_opts)
        opt = self._opt
        panel = QWidget(menu)
        # A width of its own: the menu takes it.  With only a minimum, the
        # menu was sized from the hints' unwrapped length (680 px) and the
        # panel kept 330 px of it, pinned to the right: half the popover empty.
        panel.setFixedWidth(self._OPTIONS_WIDTH)
        # The raised surface, headings and indented hints are #screenOptions
        # rules in theme.stylesheet(), so they follow live theme switches.
        panel.setObjectName("screenOptions")
        self._opts_panel = panel
        self._opts_headings = []  # [(QLabel, is_title)]
        v = QVBoxLayout(panel)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(6)

        def section(text):
            lab = QLabel(text)
            lab.setObjectName("screenOptionsSection")
            lab.setContentsMargins(0, 8, 0, 0)
            self._opts_headings.append((lab, False))
            v.addWidget(lab)

        def hint(text):
            # indented to line up with the text of the checkbox/radio above
            lab = QLabel(text)
            lab.setWordWrap(True)
            lab.setObjectName("mutedHint")
            v.addWidget(lab)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Screen settings")
        title.setObjectName("screenOptionsTitle")
        self._opts_headings.append((title, True))
        head.addWidget(title)
        head.addStretch(1)
        close = QToolButton()
        close.setAutoRaise(True)
        close.setIcon(_icon("x", "dim"))
        close.setToolTip("Close")
        close.clicked.connect(menu.close)
        head.addWidget(close)
        v.addLayout(head)

        section("Picture")
        shown_with = QHBoxLayout()
        shown_with.setContentsMargins(0, 0, 0, 0)
        shown_with.addWidget(QLabel("Show the screen with"))
        self.cmb_renderer = QComboBox()
        self.cmb_renderer.addItem("Same as Settings", None)
        self.cmb_renderer.addItem("scrcpy (smooth video)", "scrcpy")
        self.cmb_renderer.addItem("Screenshots", "screencap")
        self.cmb_renderer.setCurrentIndex(max(0, self.cmb_renderer.findData(self._backend_override)))
        self.cmb_renderer.currentIndexChanged.connect(
            lambda _i: self.set_screen_backend(self.cmb_renderer.currentData())
        )
        shown_with.addWidget(self.cmb_renderer, 1)
        v.addLayout(shown_with)
        self.cmb_screencap_fps = QComboBox()
        for fps in (1, 2, 5, 10):
            self.cmb_screencap_fps.addItem(f"Up to {fps} screenshots a second", fps)
        self.cmb_screencap_fps.setCurrentIndex(
            max(0, self.cmb_screencap_fps.findData(self._screencap_fps))
        )
        self.cmb_screencap_fps.currentIndexChanged.connect(
            lambda _i: self._set_screencap_fps(self.cmb_screencap_fps.currentData())
        )
        v.addWidget(self.cmb_screencap_fps)
        hint("Screenshots work where scrcpy can't start, at a few frames a second.")
        self.act_embed = QCheckBox("Show inside this tab")
        self.act_embed.setChecked(opt["embed"])
        self._track_option("embed", self.act_embed)
        self.act_embed.toggled.connect(self._sync_start_mode)
        v.addWidget(self.act_embed)
        hint("Otherwise the screen opens in a window of its own.")
        self.act_soft = QCheckBox("Software rendering")
        self.act_soft.setChecked(opt["soft"])
        self._track_option("soft", self.act_soft)
        v.addWidget(self.act_soft)
        hint("Only if the picture stays black (a PC without usable graphics).")

        section("Sound")
        self.act_audio = QCheckBox("Play the device's sound on this PC")
        self.act_audio.setChecked(opt["audio"])
        self._track_option("audio", self.act_audio)
        self.act_audio.toggled.connect(self._on_audio_enabled_changed)
        self.act_audio.setToolTip(
            "A head unit plays its car audio here (scrcpy --audio-source=playback "
            "--audio-dup --require-audio); other devices as scrcpy forwards them.")
        v.addWidget(self.act_audio)
        hint("Android 11 and later. A running screen restarts to apply it.")

        section("Keyboard and camera")
        self.act_kb_sdk = QRadioButton("Standard typing")
        self.act_kb_uhid = QRadioButton("Hardware keyboard (UHID)")
        self._kb_group = QButtonGroup(panel)
        self._kb_group.setExclusive(True)
        self._kb_group.addButton(self.act_kb_sdk)
        self._kb_group.addButton(self.act_kb_uhid)
        (self.act_kb_uhid if opt["kb_uhid"] else self.act_kb_sdk).setChecked(True)
        self._track_option("kb_uhid", self.act_kb_uhid)
        kb_row = QHBoxLayout()
        kb_row.setSpacing(14)
        kb_row.addWidget(self.act_kb_sdk)
        kb_row.addWidget(self.act_kb_uhid)
        kb_row.addStretch(1)
        v.addLayout(kb_row)
        hint("Use the hardware keyboard only if typing is ignored; many head units don't "
             "support it.")
        cam_row = QHBoxLayout()
        cam_row.setSpacing(14)
        cam_row.addWidget(QLabel("Device camera uses"))
        self.act_cam_back = QRadioButton("Back")
        self.act_cam_front = QRadioButton("Front")
        self._cam_group = QButtonGroup(panel)
        self._cam_group.setExclusive(True)
        self._cam_group.addButton(self.act_cam_back)
        self._cam_group.addButton(self.act_cam_front)
        (self.act_cam_front if opt["cam_front"] else self.act_cam_back).setChecked(True)
        self._track_option("cam_front", self.act_cam_front)
        cam_row.addWidget(self.act_cam_back)
        cam_row.addWidget(self.act_cam_front)
        cam_row.addStretch(1)
        v.addLayout(cam_row)
        hint("scrcpy 2.2 and Android 12 and later.")

        section("Tools")
        extra_grid = QGridLayout()
        extra_grid.setSpacing(6)

        def tool(text, glyph, tone, tip, action):
            button = QPushButton(text)
            button.setIcon(_icon(glyph, tone))
            button.setToolTip(tip)
            button.clicked.connect(lambda: (menu.close(), action()))
            return button

        btn_cam = tool("Device camera", "camera", "teal",
                       "Show the device's front or back camera (scrcpy)", self._mirror_camera)
        extra_grid.addWidget(btn_cam, 0, 0)
        self.act_mirror_all = tool("Manage displays…", "displays", "blue",
                                   "See the device's displays, each with its own screen "
                                   "and recording", self._show_display_manager)
        self.act_mirror_all.setEnabled(True)
        extra_grid.addWidget(self.act_mirror_all, 0, 1)
        btn_scan = tool("Rescan displays", "refresh", "green",
                        "Look for the device's displays again", self.refresh_displays)
        extra_grid.addWidget(btn_scan, 1, 0)
        btn_text = tool("Type or paste text…", "keyboard", "amber",
                        "Send a block of text, several lines too, to the device", self._type_text)
        extra_grid.addWidget(btn_text, 1, 1)
        self.btn_toggle_max = tool("Maximize view", "maximize", "accent", self._MAX_TIP,
                                   lambda: self.act_max.toggle())
        extra_grid.addWidget(self.btn_toggle_max, 2, 0)
        self.btn_ivi = tool("All displays", "monitor", "purple",
                            "Open the displays tab: every display side by side, stopped "
                            "until you start it (or Start all)", self.open_ivi_view)
        self.btn_ivi.setVisible(self._all_displays_offered())
        extra_grid.addWidget(self.btn_ivi, 2, 1)  # last: hidden unless IVI
        v.addLayout(extra_grid)

        done_row = QHBoxLayout()
        done_row.setContentsMargins(0, 10, 0, 0)
        done_row.addStretch(1)
        done = QPushButton("Done")
        done.setProperty("role", "ok")
        done.clicked.connect(menu.close)
        done_row.addWidget(done)
        v.addLayout(done_row)

        # Taller than a short screen's work area (1366 x 768: 730 px at 125 %,
        # 576 to show it in): the settings scroll and Done stays in reach.
        from PySide6.QtWidgets import QApplication, QFrame, QScrollArea

        holder = QScrollArea(menu)
        holder.setObjectName("screenOptionsScroll")
        holder.setFrameShape(QFrame.NoFrame)
        holder.setWidgetResizable(True)
        holder.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder.setWidget(panel)

        def fit():
            handle = self.window().windowHandle()
            screen = handle.screen() if handle is not None else QApplication.primaryScreen()
            room = screen.availableGeometry().height() - 16
            need = panel.sizeHint().height()
            bar = holder.verticalScrollBar().sizeHint().width() if need > room else 0
            holder.setFixedSize(panel.width() + bar, min(need, room))

        fit()
        menu.aboutToShow.connect(fit)
        wa = QWidgetAction(menu)
        wa.setDefaultWidget(holder)
        menu.addAction(wa)
        return menu

    def refresh_theme(self) -> None:
        """Hook for MainWindow._apply_theme after a live theme switch.

        The options popover is styled by the application stylesheet
        (#screenOptions), which the switch already replaced; the buttons are
        re-synced (their state may follow a changed renderer setting).
        """
        if not self._closing:
            self._refresh_buttons()

    def _audio_enabled(self) -> bool:
        return bool(self._opt["audio"])

    def _sync_audio_button(self) -> None:
        enabled = self._audio_enabled()
        button = getattr(self, "btn_audio", None)
        if button is None:
            return
        button.blockSignals(True)
        button.setChecked(enabled)
        button.blockSignals(False)
        button.setText("Audio on" if enabled else "Audio off")
        button.setIcon(_icon("volume-up", "accent") if enabled else _icon("mute", "dim"))
        button.setToolTip(
            "Device audio is forwarded to this PC; click to turn it off "
            "(a running screen restarts without it)"
            if enabled else
            "Audio forwarding is off; click to turn it on (a running screen restarts with it)"
        )

    def _sync_start_mode(self, embed=None) -> None:
        """Describe the selected launch target directly on the primary action."""
        button = getattr(self, "btn_mirror", None)
        if button is None:
            return
        if embed is None:
            embed = self._opt["embed"]
        screencap = self.screen_backend() == "screencap"
        if screencap:
            # screencap frames are always drawn inside the tab
            button.setText("Start in this tab")
            button.setToolTip(
                "Start the selected display with ADB screencap frames (the slower "
                "fallback renderer; choose the renderer in Options or Settings)"
            )
        elif embed:
            button.setText("Start in this tab")
            button.setToolTip("Start the selected display embedded in Remote Control")
        else:
            button.setText("Start separate window")
            button.setToolTip("Start the selected display in a native scrcpy window")
        if self._named and (embed or screencap):
            button.setText("Start screen")  # (as on the idle screen; Stop screen ends it)
        empty = getattr(self, "empty_state", None)
        if empty is not None:
            empty.set_mode(bool(embed) or screencap)
        # "Start separate window" is wider (and a hidden button's new label
        # posts no layout request): let Device Control re-plan
        self._note_toolbar_width()

    # ----- screen renderer: scrcpy video or ADB screencap frames -----
    def screen_backend(self) -> str:
        """``"scrcpy"`` or ``"screencap"``: this panel's own choice (Options →
        Renderer) or else Settings → Screen renderer."""
        choice = self._backend_override
        if choice not in SCREEN_BACKENDS:
            choice = settings_mod.get("screen_backend", "scrcpy")
        return choice if choice in SCREEN_BACKENDS else "scrcpy"

    def set_screen_backend(self, backend) -> None:
        """Use *backend* for this panel (None follows Settings). A running
        screen switches over at once."""
        backend = backend if backend in SCREEN_BACKENDS else None
        self._backend_override = backend
        combo = self.__dict__.get("cmb_renderer")
        if combo is not None and combo.currentData() != backend:
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(backend)))
            combo.blockSignals(False)
        self._sync_start_mode()
        self._refresh_buttons()
        self._restart_for_backend()

    def default_backend_changed(self, old_backend) -> None:
        """Settings → Screen renderer was changed and saved (it was
        *old_backend*). Refresh this panel's buttons and tooltips; a panel
        that follows the Settings default also moves a running screen over to
        the new renderer (one with its own Options → Renderer choice keeps it).
        """
        if self._closing:
            return
        self._sync_start_mode()
        self._refresh_buttons()
        if self._backend_override in SCREEN_BACKENDS:
            return
        old = old_backend if old_backend in SCREEN_BACKENDS else "scrcpy"
        if old != self.screen_backend():
            self._restart_for_backend()

    @classmethod
    def apply_default_backend(cls, root, old_backend) -> None:
        """:meth:`default_backend_changed` for every screen panel under *root*
        (the main window after its Settings dialog was accepted)."""
        for panel in root.findChildren(cls):
            try:
                panel.default_backend_changed(old_backend)
            except RuntimeError:  # a panel being destroyed
                pass

    @classmethod
    def apply_audio_setting(cls, root, enabled: bool) -> None:
        """Settings › ADB › Audio was changed and saved: every screen panel
        under *root* takes it, as its speaker button would (a running screen
        is started again with it, in place)."""
        for panel in root.findChildren(cls):
            try:
                if not panel._closing and panel._audio_enabled() != bool(enabled):
                    panel._on_audio_enabled_changed(bool(enabled))
                    panel._sound_asked = False  # (asked for everywhere, not at this screen)
                    panel._sync_place()
            except RuntimeError:  # a panel being destroyed
                pass

    def _running_backend(self):
        """The renderer of the screen running now, or None."""
        if self._screencap is not None:
            return "screencap"
        if self._scrcpy is not None or self._launch_pending or self._retry_pending:
            return "scrcpy"
        return None

    def _restart_for_backend(self) -> None:
        """Restart a running screen whose renderer is no longer the one a start
        would pick. A camera view, a scrcpy recording or an explicit separate
        window stay with scrcpy, so they are left alone."""
        running = self._running_backend()
        if self._closing or running is None or self._stopping_mirror:
            return
        if self._queued_start is not None or not self._screen_wanted():
            # A start that waits (a display picked, or a separate window asked
            # for, while scrcpy launches) picks its renderer when it begins;
            # restarted from the launch under way, its display was lost.  A
            # launch that Stop cancelled is no screen to bring back.
            return
        spec = dict(self._launch_spec or {})
        if self._recording and self._rec_mode == "integrated":
            return
        wanted = (
            "screencap"
            if self._uses_screencap(spec.get("embed"), spec.get("camera"), spec.get("record"))
            else "scrcpy"
        )
        if wanted == running:
            return
        self.log.emit(f"[INFO] screen renderer: switching this screen to {wanted}")
        self.start(display_id=spec.get("display_id", "__use_combo__"), embed=spec.get("embed"))

    def _set_screencap_fps(self, fps) -> None:
        try:
            fps = max(1, int(fps))
        except (TypeError, ValueError):
            return
        if fps == self._screencap_fps:
            return
        self._screencap_fps = fps
        view = self._screencap
        if view is not None and not self._closing:
            view.max_fps = fps
            view.start()  # the device-side loop takes the new pace

    def _sync_renderer_controls(self) -> None:
        """Describe what Record does with the current renderer. With screencap
        frames it records on the device (screenrecord), which needs no scrcpy."""
        screencap = self.screen_backend() == "screencap"
        button = self.__dict__.get("btn_record")
        if button is not None:
            rec_starting = self._rec_integrated_starting
            button.setEnabled(not self._record_finalizing and not rec_starting)
            if self._recording or self._record_finalizing:
                button.setToolTip("Stop the recording and save it to your PC.")
            elif screencap:
                button.setToolTip(
                    "Record this display on the device (Android's screenrecord) and "
                    "save the MP4 to your PC. Click again to stop & save. Works without "
                    "scrcpy; virtual displays and secure screens can't be recorded."
                )
            else:
                button.setToolTip(
                    "Record the device screen to a video file. Click again to stop & save."
                )
        fps = self.__dict__.get("cmb_screencap_fps")
        if fps is not None:
            fps.setEnabled(screencap)
            fps.setVisible(screencap)  # only screenshots have a frame rate to choose

    def _uses_screencap(self, embed, camera, record) -> bool:
        """A start draws screencap frames, unless it needs scrcpy itself: the
        camera, a recording, or an explicit separate window."""
        if camera or record or embed is False:
            return False
        return self.screen_backend() == "screencap"

    def _selected_display_entry(self, display_id) -> dict:
        wanted = 0 if display_id is None else int(display_id)
        for display in self._displays or []:
            try:
                if int(display.get("id", -1)) == wanted:
                    return dict(display)
            except (TypeError, ValueError):
                continue
        entry = {"id": wanted}
        if wanted == 0 and self._default_display_size:
            entry["size"] = "{}x{}".format(*self._default_display_size)
        return entry

    def _start_screencap(self, display_id, requested) -> None:
        """Show *display_id* with ADB screencap frames inside the container."""
        from .screencap_view import ScreencapView

        self._stop_screencap()
        view = ScreencapView(
            self.handler,
            self._selected_display_entry(display_id),
            dispatcher=self._dispatcher,
            max_fps=self._screencap_fps,
            key_sink=self._send_key,
            key_release=self._release_key,
            parent=self.container,
        )
        view.setGeometry(self.container.rect())
        view.installEventFilter(self)  # Ctrl + wheel and Ctrl + drag: zoom and pan
        view.log.connect(self.log)
        view.first_frame.connect(self._on_screencap_ready)
        view.frame_shape_changed.connect(self._on_screencap_shape)
        view.ended.connect(self._on_screencap_ended)
        view.stats_changed.connect(self._sync_renderer_chip)
        self._screencap = view
        self._sync_view_device()
        self._launch_spec = dict(requested)
        self._retry_count = 0
        self._became_ready = False
        self.status.show()
        self.status.setText("Starting ADB screencap…")
        self._refresh_buttons()
        view.show()
        view.start()
        if self.container.hasFocus():
            view.setFocus(Qt.OtherFocusReason)  # keep typing where the user was
        self.log.emit(
            f"[INFO] screen renderer: ADB screencap for display {view.display_id} "
            f"(up to {self._screencap_fps} fps; slower than scrcpy, needs only adb)"
        )

    def _on_screencap_ready(self) -> None:
        if self._closing or self._screencap is None:
            return
        self._became_ready = True
        self.status.setText("")
        self.status.hide()
        self.screen_ready.emit()

    def _on_screencap_shape(self) -> None:
        view = self._screencap
        aspect = view.aspect() if view is not None else None
        if aspect and abs(aspect - (self._video_aspect or 0.0)) > 0.01:
            self._video_aspect = aspect
            self.display_shape_changed.emit()
            self._apply_zoom()

    def _on_screencap_ended(self, message, failed) -> None:
        if self._closing:
            return
        self._stop_screencap()
        self._refresh_buttons()
        self.status.show()
        if failed:
            self.log.emit(f"[ERROR] screencap: {message}")
            self.status.setText(
                f"Screen capture stopped: {message}. <a href='#screencap-retry'>Retry</a>"
            )
            self.screen_failed.emit(str(message))
        else:
            self.status.setText("Screen capture ended. <a href='#screencap-retry'>Retry</a>")

    def _sync_renderer_chip(self) -> None:
        """Show the screencap frame rate in the toolbar (hidden without one)."""
        chip = self.__dict__.get("lbl_renderer")
        if chip is None or self._closing:
            return
        view = self._screencap
        text = view.renderer_text() if view is not None else ""
        chip.setText(text)
        # one width for every rate, so "9.8 fps" -> "10.2 fps" moves nothing
        chip.setMinimumWidth(self._renderer_chip_width())
        chip.setVisible(bool(text))
        self._note_toolbar_width()

    # the widest frame-rate text the chip is sized for (the cap is 10 fps)
    RENDERER_CHIP_SAMPLE = "screencap · 99.9 fps"

    def _renderer_chip_width(self) -> int:
        """The chip's width with its widest text, measured on a hidden twin
        styled like it (so neither the chip's own text nor a layout changes)."""
        probe = self.__dict__.get("_chip_probe")
        if probe is None:
            probe = QLabel(self.RENDERER_CHIP_SAMPLE, self)
            probe.setObjectName(self.lbl_renderer.objectName())
            probe.hide()
            self._chip_probe = probe
        probe.ensurePolished()  # the chip style's own (smaller) font and padding
        return probe.sizeHint().width()

    def _note_toolbar_width(self) -> None:
        """Emit toolbar_changed when the one-row toolbar width changed (only
        then: an owner re-plans its layout on it)."""
        if self.__dict__.get("_toolbar") is None or self._closing:
            return
        width = self.toolbar_width()
        if width != self.__dict__.get("_toolbar_width_seen"):
            self._toolbar_width_seen = width
            self.toolbar_changed.emit()

    def _stop_screencap(self) -> bool:
        """Stop and remove the screencap view; True when one was running."""
        view, self._screencap = self._screencap, None
        if view is not None:
            self._reset_zoom()
        if view is None:
            return False
        self._sync_renderer_chip()
        for signal in (view.first_frame, view.frame_shape_changed, view.ended, view.stats_changed):
            try:
                signal.disconnect()
            except (TypeError, RuntimeError):
                pass
        view.close_view()
        # its capture worker may still be finishing a display lookup: keep it
        # listed for shutdown_threads until it has
        self._screencap_threads = [
            thread for thread in self._screencap_threads if thread_running(thread)
        ] + view.running_threads()
        view.hide()
        view.setParent(None)
        view.deleteLater()
        return True

    def screencap_view(self):
        """The ScreencapView showing the screen now, or None."""
        return self._screencap

    # ----- zoom -----
    def _zoom_limit(self) -> float:
        """The largest zoom for this screen in this place (:func:`_largest_zoom`)."""
        area = self.container.rect()
        return _largest_zoom(area.width(), area.height(), self._video_aspect)

    def _zoom_step(self, direction) -> None:
        if direction > 0:
            self._zoom_to(next((z for z in ZOOM_STEPS if z > self._zoom + 0.001), ZOOM_STEPS[-1]))
        else:
            self._zoom_to(next((z for z in reversed(ZOOM_STEPS) if z < self._zoom - 0.001), 1.0))

    def _zoom_to(self, zoom) -> None:
        zoom = max(1.0, min(float(zoom or 1.0), ZOOM_STEPS[-1], max(self._zoom, self._zoom_limit())))
        if abs(zoom - self._zoom) < 0.001:
            return
        self._zoom = zoom
        self._apply_zoom()

    def _apply_zoom(self) -> None:
        self._fit()
        self._place_screencap()
        self._sync_zoom_controls()

    def _on_pan(self, axis, value) -> None:
        if self._syncing_zoom:
            return
        bar = self._pan_v if axis else self._pan_h
        self._pan[axis] = value / max(1, bar.maximum())
        self._fit()
        self._place_screencap()

    def _video_pixels(self):
        """``(width, height)`` of the video, or None: scrcpy's own report when
        it gives one, else the display's size."""
        found = _video_size_in_log(_read_log_tail(self._scrcpy, 4096)) if (
            self._scrcpy is not None) else None
        if found:
            return found
        spec = self._launch_spec or {}
        return _parse_display_size(self._selected_display_entry(spec.get("display_id")).get("size"))

    def _actual_pixels_zoom(self) -> float:
        """The zoom at which one device pixel is one pixel on this PC's screen."""
        size = self._video_pixels()
        area_w = self.container.width() * self.devicePixelRatioF()
        area_h = self.container.height() * self.devicePixelRatioF()
        if not size or area_w < 1 or area_h < 1:
            return 1.0
        return max(1.0, size[0] / area_w, size[1] / area_h)

    def _fill_zoom(self) -> float:
        """The zoom at which the picture covers its whole place: a very wide
        display then uses the full height, and scrolls sideways."""
        aspect, width, height = self._video_aspect, self.container.width(), self.container.height()
        if not aspect or width < 1 or height < 1:
            return 1.0
        fit_w = min(float(width), height * aspect)
        return max(1.0, width / fit_w, height / (fit_w / aspect))

    def _place_screencap(self) -> None:
        view = self._screencap
        if view is None:
            return
        area = self.container.rect()
        view.setGeometry(*_zoomed_rect(area.width(), area.height(), self._video_aspect,
                                       self._zoom, *self._pan))

    def _sync_zoom_controls(self) -> None:
        """The zoom buttons and scroll bars, for the picture as it is now."""
        if "_pan_h" not in self.__dict__:
            return  # (still being built)
        showing = bool(self._child_hwnd or self._screencap is not None)
        zoomed = showing and self._zoom > 1.0
        self.btn_zoom.setText(f"{int(round(self._zoom * 100))}%" if self._zoom > 1.0 else "Fit")
        self.btn_zoom.setEnabled(showing)
        self.btn_zoom_out.setEnabled(zoomed)
        limit = self._zoom_limit()
        capped = limit < ZOOM_STEPS[-1] and self._zoom >= limit - 0.001
        self.btn_zoom_in.setEnabled(showing and self._zoom < min(limit, ZOOM_STEPS[-1]) - 0.001)
        self.btn_zoom_in.setToolTip(
            f"Largest zoom for this screen: {limit:g}×. A bigger picture stands for seconds on "
            "this PC." if capped else self._zoom_in_tip)
        area = self.container.rect()
        _x, _y, w, h = _zoomed_rect(area.width(), area.height(), self._video_aspect,
                                    self._zoom, *self._pan)
        # the whole place: the container and the room of the bars shown now
        h_thick = self._pan_h.sizeHint().height()
        v_thick = self._pan_v.sizeHint().width()
        full_w = area.width() + (0 if self._pan_v.isHidden() else v_thick)
        full_h = area.height() + (0 if self._pan_h.isHidden() else h_thick)
        wanted = _pan_bars(full_w, full_h, (h_thick, v_thick), self._video_aspect,
                           self._zoom) if zoomed else (False, False)
        self._syncing_zoom = True
        try:
            for bar, axis, shown, whole in (
                (self._pan_h, 0, area.width(), w),
                (self._pan_v, 1, area.height(), h),
            ):
                needed = wanted[axis]
                if needed:
                    page = max(1, min(1000, 1000 * shown // max(1, whole)))
                    bar.setPageStep(page)
                    bar.setMaximum(1000 - page)
                    bar.setValue(int(round(self._pan[axis] * bar.maximum())))
                bar.setVisible(needed)
        finally:
            self._syncing_zoom = False

    # ----- zoom and pan with the mouse -----
    _VIEW_MS = 40
    _VIEW_AWAY_MS = 200  # while the pointer is not over this picture

    def _check_view_mode(self) -> None:
        """While Ctrl is held with the pointer over the picture (and this
        window is the one in front), scrcpy's window lets the mouse through
        to ours, so the wheel zooms and a drag moves the picture; let go of
        Ctrl and the mouse is the device's again."""
        host, child = self._video_host, self._child_hwnd
        if not child or host is None or not host.isVisible():
            self._end_view_drag()
            self._set_view_through(False)
            if not self._view_through:
                self._view_timer.stop()  # (it starts with the picture: _sync_video_host)
            return
        self._let_go_of_keys_left_behind(int(host.winId()))
        if self._view_drag is not None:
            if _a_button_is_down():
                return  # (until the drag ends)
            self._end_view_drag()  # (the release went to another window)
        over = host.rect().contains(host.mapFromGlobal(QCursor.pos()))
        pace = self._VIEW_MS if over or self._view_through else self._VIEW_AWAY_MS
        if self._view_timer.interval() != pace:
            self._view_timer.setInterval(pace)
        self._set_view_through(over and _ctrl_is_down() and _in_front(int(host.winId())))

    def _let_go_of_keys_left_behind(self, host) -> None:
        """Whenever a modifier was let go, or the window went behind another
        or came back: scrcpy may not have been told (see _let_go_of_keys)."""
        before, self._keys_seen = self.__dict__.get("_keys_seen"), (_in_front(host), _held_modifiers())
        if before is not None and (before[0] != self._keys_seen[0] or before[1] - self._keys_seen[1]):
            _let_go_of_keys(self._child_hwnd)

    # ----- a picture that stands still (see picture_watch) -----
    _STILL_LOOK_MS = 5000
    _STILL_RESTARTS = 2  # in _STILL_WITHIN_S: after that it is only said
    _STILL_WITHIN_S = 600.0

    def _look_for_standstill(self) -> None:
        """Every few seconds while the embedded picture shows: one look, on a
        thread of its own (the window's picture, and now and then the device)."""
        session, child = self._scrcpy, self._child_hwnd
        if (session is None or not child or self._closing or self._still_jobs
                or self._video_host is None or not self._video_host.isVisible()
                or self._zoom > 1.0 or self._view_through
                or self._recording or self._record_finalizing
                or not hasattr(self.handler, "_run")):
            return
        if self._still is None or self._still[0] is not session:
            display = (self._launch_spec or {}).get("display_id")
            handler = self.handler
            self._still = (session, picture_watch.Watch(
                lambda: picture_watch.picture_of(child),
                lambda: picture_watch.screen_of(handler, display)))
        watch = self._still[1]

        def look():
            said = [line.strip() for line in (session.read_log() or "").splitlines() if line.strip()]
            paused = next((not line.endswith("unpaused") for line in reversed(said)
                           if "Display screen " in line), False)
            return paused, (not paused and watch.look()), said[-1] if said else ""

        run_job(self._still_jobs, look,
                lambda found: self._after_standstill_look(session, watch, *found))

    def _after_standstill_look(self, session, watch, paused, still, said) -> None:
        if session is not self._scrcpy or self._closing:
            return
        if paused != self._still_paused:
            self._still_paused = paused
            if paused:
                self.log.emit("[WARNING] the picture is paused: Alt+Z is scrcpy's key for it, "
                              "Alt+Shift+Z goes on")
        if not still:
            return
        since = time.strftime("%H:%M:%S", time.localtime(watch.since))
        facts = (f"the picture has stood still since {since} although the device's screen changed "
                 f"{watch.changes} times. scrcpy {getattr(session, 'scrcpy_version', None) or ''} runs "
                 f"and its window {'answers' if _answering(self._child_hwnd) else 'does not answer'}; "
                 f"it said last: {said[:160]!r}")
        kept = keep_scrcpy_log(session, "still")
        if kept:
            facts += f" (its log: {kept})"
        now = time.monotonic()
        self._still_restarts = [t for t in self._still_restarts if now - t < self._STILL_WITHIN_S]
        if len(self._still_restarts) >= self._STILL_RESTARTS or self._launch_spec is None:
            watch.changes = 0
            if not self._still_given_up:
                self._still_given_up = True
                self.log.emit(f"[WARNING] {facts}. It was started again {self._STILL_RESTARTS} times "
                              "already, so it is left as it is: press Stop screen and Start")
            return
        self._still_restarts.append(now)
        self.log.emit(f"[WARNING] {facts}. The screen starts again by itself")
        spec = dict(self._launch_spec)
        spec.pop("_retry", None)
        self.start(**spec)

    def _set_view_through(self, on: bool) -> None:
        on, child = bool(on), self._child_hwnd
        # The window itself counts, not what was asked of it: one that stays
        # switched off takes no click and no key until the screen starts again.
        if on == self._view_through and (on or not _switched_off(child)):
            return
        if on:
            if not _let_mouse_through(child, True):
                return
            self._view_had_keyboard = self._native_keyboard
        elif (not _let_mouse_through(child, False) and child
                and (_switched_off(child) or not _answering(child))):
            self._view_through = True
            return  # (it does not answer: tried again at the next look)
        elif self.__dict__.pop("_view_had_keyboard", False) and self._native_keyboard:
            # (a switched-off window may have lost the keyboard, or could not take it)
            self._native_kb_timer.start(self._CLICK_FOCUS_DELAY_MS)
        self._view_through = on
        host = self._video_host
        if host is not None:
            if on and self._zoom > 1.0:
                host.setCursor(Qt.OpenHandCursor)
            else:
                host.unsetCursor()

    def _end_view_drag(self) -> None:
        """A drag is over without its release having come here."""
        if self._view_drag is not None:
            self._view_drag = None
            self._apply_pan()

    def _end_view_gestures(self) -> None:
        """scrcpy's window takes the mouse again (the screen stops, or leaves
        for a window of its own)."""
        self._view_timer.stop()
        self._still_timer.stop()
        self._still = None
        self._drag_timer.stop()
        self._view_drag = None
        self._set_view_through(False)
        if self._view_through:
            _switch_on_later(self._child_hwnd)
        self._view_through = False

    def _on_view_event(self, widget, event) -> bool:
        """The wheel and the mouse over the screen's place (*widget*: the
        native window scrcpy lies in, the container, or the screencap view):
        Ctrl + wheel zooms at the pointer; Ctrl + drag moves a zoomed picture
        (a middle-button drag too, around scrcpy's picture, where scrcpy does
        not take it for Home); the wheel alone moves it where scrcpy's
        picture is not (the margins around a zoomed picture).  True when used."""
        kind = event.type()
        ctrl = bool(event.modifiers() & Qt.ControlModifier)
        if kind == QEvent.Wheel:
            return self._view_wheel(widget, event, ctrl)
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            if self._zoom <= 1.0 or self._view_drag is not None:
                return self._view_drag is not None
            middle = event.button() == Qt.MiddleButton and widget is self._video_host
            if not ((ctrl or self._view_through) and event.button() == Qt.LeftButton) and not middle:
                return False
            self._view_drag = (event.globalPosition().toPoint(), list(self._pan))
            widget.setCursor(Qt.ClosedHandCursor)
            return True
        if kind == QEvent.MouseMove:
            if self._view_drag is None:
                return False
            start, pan = self._view_drag
            moved = event.globalPosition().toPoint() - start
            area = self.container.rect()
            _x, _y, w, h = _zoomed_rect(area.width(), area.height(), self._video_aspect, self._zoom, *pan)
            self._pan = [
                max(0.0, min(1.0, pan[0] - moved.x() / float(w - area.width()))) if w > area.width() else pan[0],
                max(0.0, min(1.0, pan[1] - moved.y() / float(h - area.height()))) if h > area.height() else pan[1],
            ]
            if not self._drag_timer.isActive():
                self._drag_timer.start()
            return True
        if kind == QEvent.MouseButtonRelease:
            if self._view_drag is None:
                return False
            self._view_drag = None
            self._apply_pan()
            if self._view_through and self._zoom > 1.0 and widget is self._video_host:
                widget.setCursor(Qt.OpenHandCursor)
            else:
                widget.unsetCursor()
            return True
        return False

    def _view_wheel(self, widget, event, ctrl: bool) -> bool:
        showing = bool(self._child_hwnd or self._screencap is not None)
        if not showing:
            return False
        delta = event.angleDelta()
        if ctrl:
            self._view_wheel_rest += delta.y() or delta.x()
            steps = int(self._view_wheel_rest / 120)
            if not steps:
                return True  # (a touchpad's small steps add up)
            self._view_wheel_rest -= steps * 120
            zoom = self._zoom
            for _ in range(abs(steps)):
                if steps > 0:
                    zoom = next((z for z in ZOOM_STEPS if z > zoom + 0.001), ZOOM_STEPS[-1])
                else:
                    zoom = next((z for z in reversed(ZOOM_STEPS) if z < zoom - 0.001), 1.0)
            where = self.container.mapFromGlobal(event.globalPosition().toPoint())
            self._zoom_at(zoom, where)
            return True
        if self._zoom <= 1.0 or widget is self._screencap:
            return False  # (the screencap view's wheel scrolls the device)
        # around a zoomed picture: the wheel moves it (Shift: sideways)
        area = self.container.rect()
        _x, _y, w, h = _zoomed_rect(area.width(), area.height(), self._video_aspect, self._zoom, *self._pan)
        sideways = bool(event.modifiers() & Qt.ShiftModifier) or (delta.x() and not delta.y())
        units = -(delta.y() or delta.x()) / 120.0 * 60  # 60 px a wheel step
        axis, size, room = (0, w, area.width()) if sideways else (1, h, area.height())
        if size > room:
            self._pan[axis] = max(0.0, min(1.0, self._pan[axis] + units / float(size - room)))
            self._apply_pan()
        return True

    def _zoom_at(self, zoom, point) -> None:
        """Zoom to *zoom*, keeping the part of the picture under *point* (in
        the container) where it is."""
        zoom = max(1.0, min(float(zoom or 1.0), ZOOM_STEPS[-1], max(self._zoom, self._zoom_limit())))
        if abs(zoom - self._zoom) < 0.001:
            return
        area = self.container.rect()
        aspect = self._video_aspect
        x, y, w, h = _picture_rect(area.width(), area.height(), aspect, self._zoom, *self._pan)
        fx = max(0.0, min(1.0, (point.x() - x) / w)) if w else 0.5
        fy = max(0.0, min(1.0, (point.y() - y) / h)) if h else 0.5
        _nx, _ny, nw, nh = _zoomed_rect(area.width(), area.height(), aspect, zoom)
        self._pan = [_pan_keeping(point.x(), fx, nw, area.width()),
                     _pan_keeping(point.y(), fy, nh, area.height())]
        self._zoom = zoom
        self._apply_zoom()
        host = self._video_host
        if host is not None and self._view_through:
            if zoom > 1.0:
                host.setCursor(Qt.OpenHandCursor)
            else:
                host.unsetCursor()

    def _apply_pan(self) -> None:
        self._fit()
        self._place_screencap()
        self._sync_zoom_controls()

    def _on_audio_enabled_changed(self, enabled: bool) -> None:
        self._opt["audio"] = bool(enabled)
        self._sound_asked = bool(enabled)
        for control in (self.__dict__.get("act_audio"), self.__dict__.get("btn_audio")):
            if control is not None and control.isChecked() != bool(enabled):
                control.blockSignals(True)
                control.setChecked(bool(enabled))
                control.blockSignals(False)
        self._sync_audio_button()
        self._save_audio_options()
        self._restart_for_audio()
        self._sync_place()

    def _save_audio_options(self, *_args) -> None:
        """Persist the audio choice without touching unrelated workspace settings."""
        self._audio_refused = None  # another choice: worth another try
        try:
            settings_mod.update({"scrcpy_audio": self._audio_enabled()})
        except Exception:
            pass

    def _apply_audio_options(self, opts: ScrcpyOptions, *, allow_audio=True) -> ScrcpyOptions:
        """The audio of one scrcpy session, as scrcpy is started by hand:

        * on, for a head unit (``self.automotive``): car playback, exactly
          :data:`~nikshbridge.adb.config.AUTOMOTIVE_AUDIO_ARGS`
          (``--audio-source=playback --audio-dup --require-audio``);
        * on, for any other device: scrcpy's own default, no audio option;
        * off: ``--no-audio`` (the speaker button, a view with no sound of its
          own such as a display tile or the camera, or a device that refused
          audio at this panel's last start, until the choice changes)."""
        off = (not allow_audio or not self._audio_enabled() or getattr(opts, "no_audio", False)
               or bool(self.__dict__.get("_audio_refused")))
        opts.no_audio = off
        if not off and getattr(self, "automotive", False):
            opts.use_automotive_audio()
        return opts

    def _start_allows_audio(self, spec) -> bool:
        """Whether a start of *spec* forwards sound at all: a display tile
        (several play at once) and the device camera never do."""
        return not (spec or {}).get("camera") and not self._fixed_display

    def _restart_for_audio(self) -> None:
        """A running scrcpy screen takes a changed audio choice at once: it is
        started again, in place, with the same display and window.  A start
        still to come (one that waits, a retry) builds its options when it
        runs, so it needs nothing; a recording keeps its sound until Stop
        recording, whose restart takes the new choice."""
        if self._closing or self._screencap is not None or not self._screen_wanted():
            return
        if self._queued_start is not None or self._install_spec is not None or self._retry_pending:
            return
        spec = dict(self._launch_spec or {})
        spec.pop("_retry", None)
        running = self._launch_opts
        if running is None:
            return
        wanted = self._apply_audio_options(
            ScrcpyOptions(), allow_audio=self._start_allows_audio(spec)).audio_args()
        if wanted == running.audio_args():
            return
        if self._recording or self._record_finalizing:
            self.log.emit("[INFO] audio: the recording keeps its sound; the change applies "
                          "when the recording stops")
            return
        self.log.emit("[INFO] audio changed: starting the screen again with it")
        self.start(**spec)

    _MAX_TIP = "Maximize view: give the device screen the whole window"
    _RESTORE_TIP = "Restore view: bring back the controls, tabs and side panels (Esc)"

    def _sync_max_buttons(self, on: bool) -> None:
        """Keep the toolbar button, the options-panel entry, the action and the
        Esc shortcut in step with Maximize view."""
        on = bool(on)
        text = full = "Restore view" if on else "Maximize view"
        tip = self._RESTORE_TIP if on else self._MAX_TIP
        self.act_max.setText(text)
        self.act_max.setToolTip(tip)
        button = self.__dict__.get("btn_max")
        if button is not None:
            if button in self._named:
                text = text.replace(" view", "")  # (short: it shows beside the others)
            button.blockSignals(True)
            button.setChecked(on)
            button.blockSignals(False)
            button.setText(text)
            button.setAccessibleName(full)
            button.setToolTip(tip)
        entry = self.__dict__.get("btn_toggle_max")
        if entry is not None:
            entry.setText(full)  # (its icon says it)
            entry.setToolTip(tip)
        shortcut = self.__dict__.get("_esc_restore")
        if shortcut is not None:
            shortcut.setEnabled(on)

    def set_automotive_default(self, automotive: bool) -> None:
        """The device is a head unit (or not), as found once its profile is
        read: the idle frame's shape, and the screen's audio (car playback on
        a head unit).  A screen started before that was known, with audio on,
        is started again with the head unit's audio."""
        self.automotive = bool(automotive)
        self._sync_idle_shape()
        self._sync_all_displays_button()
        self._restart_for_audio()

    def _type_text(self):
        """Type text into the device's focused field via adb (`input text`).
        Reliable for entering a URL etc. when the mirror's keyboard won't type."""
        text, ok = QInputDialog.getText(
            self,
            "Type into the device",
            "Text to send to the focused field on the device\n"
            "(tap the field in the mirror FIRST so it has the cursor):",
        )
        if not ok or not text:
            return
        count = len(text)
        self.log.emit(f"[INFO] Sending {count} character{'' if count == 1 else 's'} to the device…")

        def done(result):
            if self._closing:
                return
            if command_error(result, "rejected") is None:
                self.log.emit("[OK] text sent")
            else:
                self.log.emit(
                    "[WARNING] the device didn't accept injected text — "
                    "make sure a text field is focused (tap it in the mirror first)"
                )

        def failed(message):
            if not self._closing:
                self.log.emit(f"[ERROR] type: {message}")

        handler = self.handler
        self._dispatcher.submit(
            lambda: handler.input_text(text, safe=True),
            on_done=done,
            on_fail=failed,
            priority=0,
        )

    def _refresh_buttons(self):
        """Keep the screen start/stop controls mutually exclusive and clear."""
        viewing = self._scrcpy is not None
        active = (
            viewing
            or self._screencap is not None
            or self._launch_pending
            or self._stopping_mirror
            or self._retry_pending
            or self._install_spec is not None
        )
        self._sync_screen_claim(active)
        self._sync_place()
        paused = self.is_paused()  # (Stop ends that; the idle picture has Start)
        self.btn_mirror.setVisible(not active and not paused)
        self.btn_mirror.setEnabled(not active)
        if hasattr(self, "btn_popout"):
            # Keep this affordance visible throughout the session.  It either
            # starts a real native window, switches from an embedded mirror, or
            # brings the existing native window back to the foreground.
            self.btn_popout.setVisible(True)
            self.btn_popout.setEnabled(not self._launch_pending)
        if self.__dict__.get("act_mirror_all") is not None:
            self.act_mirror_all.setEnabled(True)
        self.btn_stop.setVisible(active or paused)
        # While a session closes, Stop only has something to do if a start
        # waits behind it (see stop()).
        self.btn_stop.setEnabled(
            paused
            or (active and (not self._stopping_mirror or self._queued_start is not None))
        )
        # Screenshot remains available while a mirror is running; it is disabled
        # only during its own short capture worker to prevent duplicate writes.
        self.btn_shot.setEnabled(self._shot is None)
        rec_starting = self._rec_integrated_starting
        self.btn_record.setEnabled(not self._record_finalizing and not rec_starting)
        if rec_starting:
            self.btn_record.setText("Starting recording…")
        elif self._record_finalizing:
            self.btn_record.setText("Saving recording…")
        else:
            idle = "Record" if self._named else "Record…"
            self.btn_record.setText("Stop recording" if self._recording else idle)
        # Idle, Record is a glyph; while recording its state is spelled out.
        recording_state = self._recording or self._record_finalizing or rec_starting
        if self._named:  # (its label stays; while recording, as long as Start's)
            self._toolbar.set_label_first_to_go(self.btn_record, not recording_state)
        else:
            self.btn_record.setToolButtonStyle(
                Qt.ToolButtonTextBesideIcon if recording_state else Qt.ToolButtonIconOnly
            )
        self._sync_renderer_controls()
        self._sync_video_surface(active)
        self._sync_zoom_controls()
        self._sync_record_bar()
        self._note_toolbar_width()

    def _popout_mirror(self):
        """Launch scrcpy in a dedicated, native full-size floating window."""
        if self._integrated_recording_blocks(
            "Stop the current recording before moving the screen window."
        ):
            return
        # A button click while the initial launch is still underway should not
        # be lost.  Cancel that launch and start the requested native window as
        # soon as its worker returns, rather than racing two scrcpy instances.
        if self._launch_pending:
            self._queued_start = {"embed": False}
            self._cancel_launch = True
            self.status.show()
            self.status.setText("Switching to a separate scrcpy window…")
            self._refresh_buttons()
            return
        # When a native window is already open this is a useful, stable
        # "bring it back" command — never restart a healthy external scrcpy.
        if self._scrcpy is not None and self._scrcpy.running and not self._embed_on:
            self._focus_separate_window()
            return
        # ScrcpySession.stop() waits for its process to exit.  Explicitly pass
        # False here as well: a separate window must never inherit the saved
        # “show inside this tab” preference.
        if self._scrcpy is not None:
            self.stop()
            self._start_due = True  # (the same screen: it keeps its place)
        # a separate window is always scrcpy: the screencap view gives way
        self._stop_screencap()
        self.start(embed=False)

    def _focus_separate_window(self, *, focus_keyboard: bool = False):
        """Restore and foreground the existing native scrcpy window."""
        if not _IS_WIN:
            self.status.setText("The separate scrcpy window is already running.")
            return
        try:
            hwnd = self._separate_hwnd or _find_window(self._win_title)
            if not hwnd:
                self.status.setText("The separate scrcpy window is still starting…")
                return
            self._separate_hwnd = hwnd
            _ctypes, user32 = _win_api()
            if not _answering(hwnd):
                # Restoring a minimized window waits for scrcpy to handle it,
                # for as long as it hangs: ask without waiting (it comes back
                # once scrcpy answers again) and leave the focus where it is.
                user32.ShowWindowAsync(hwnd, 9)
                self.status.setText("The separate scrcpy window is not responding.")
                return
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE, if minimized
            if focus_keyboard:
                # Called directly from a user click, while Windows still lets
                # this process hand keyboard input to the native scrcpy window.
                # The helper uses AttachThreadInput for the cross-process focus
                # transfer; it must never be scheduled through QTimer because
                # its Alt nudge would activate a Qt menu after the event ends.
                _focus_window(hwnd)
            else:
                user32.SetForegroundWindow(hwnd)
            self.status.setText("Separate scrcpy window is active.")
        except Exception:
            self.status.setText("The separate scrcpy window is already running.")

    # ----- mirror the device CAMERA (scrcpy 2.2+, Android 12+) -----
    def _mirror_camera(self):
        """Open the device's CAMERA as the video source instead of the screen —
        a live camera view (front or back, chosen under Options). Needs
        scrcpy 2.2+ on the host and Android 12+ on the device."""
        facing = "front" if self._opt["cam_front"] else "back"
        self.log.emit(f"[INFO] Opening the device {facing} camera (scrcpy)…")
        self.start(camera=facing)

    def is_maximized(self) -> bool:
        """True while Maximize view is on."""
        return bool(self.act_max.isChecked())

    def _toggle_max(self, on=None):
        """Maximize view: the device screen gets the whole window.

        The owner does the in-tab part when told through max_view_changed
        (Device Control hides its controls panel); the rest of the window goes
        here (_hide_docks).  A phone is taller than it is wide, so only height
        makes its picture larger, and the menu, toolbar, tab rows and status
        bar were what held it back: hiding the side panels alone left the same
        small picture with wider black bars.
        """
        if on is None:
            on = self.act_max.isChecked()
        on = bool(on)
        if on:
            self._hide_docks()
        else:
            self._show_docks()
            self._max_hidden = []
        self._sync_max_buttons(on)
        self.max_view_changed.emit(on)
        if on:
            self._focus_for_esc()
        QTimer.singleShot(200, self._fit)  # re-fit the embed to the new size

    def _focus_for_esc(self) -> None:
        """Maximize was chosen with the keyboard focus outside this panel (a
        toolbar click leaves it where it was): move it to the Maximize button,
        so Esc restores the view right away. Focus already inside the panel —
        the screen typing to the device — is left alone."""
        from PySide6.QtWidgets import QApplication

        if self._closing or not self.isVisible():
            return
        focus = QApplication.focusWidget()
        if focus is not None and (focus is self or self.isAncestorOf(focus)):
            return
        self.btn_max.setFocus(Qt.OtherFocusReason)

    def _window_chrome(self, win) -> list:
        """What surrounds the screen in *win*: the docks, the menu, tool and
        status bars, and the tab rows this panel sits under."""
        from PySide6.QtWidgets import QDockWidget, QTabWidget, QToolBar

        chrome = list(win.findChildren(QDockWidget))
        chrome += [bar for bar in win.findChildren(QToolBar) if bar.parentWidget() is win]
        chrome += [win.menuWidget(), win.findChild(QStatusBar, "", Qt.FindDirectChildrenOnly),
                   getattr(win, "_sessions_handle", None), getattr(win, "_tab_row", None)]
        parent = self.parentWidget()
        while parent is not None and parent is not win:
            if isinstance(parent, QTabWidget):
                chrome += [parent.tabBar(), parent.cornerWidget(Qt.TopRightCorner),
                           parent.cornerWidget(Qt.TopLeftCorner)]
            parent = parent.parentWidget()
        return [widget for widget in chrome if widget is not None]

    def _hide_docks(self):
        from PySide6.QtWidgets import QMainWindow

        win = self.window()
        if not isinstance(win, QMainWindow):
            return
        # only hide what is showing, and restore exactly that —
        # blanket-showing everything un-hid docks the user had closed.
        # Merge with what is already recorded: resuming max view twice
        # (tab switch + split view) must not forget what the first call hid.
        for widget in self._window_chrome(win):
            if widget.isVisible():
                if widget not in self._max_hidden:
                    self._max_hidden.append(widget)
                widget.setVisible(False)

    def _show_docks(self):
        for d in getattr(self, "_max_hidden", []):
            try:
                d.setVisible(True)
            except RuntimeError:
                pass

    def _suspend_max(self):
        """Give the docks back while another tab shows. The tab's own maximized
        layout is kept, so coming back finds it unchanged."""
        self._show_docks()

    def _resume_max(self):
        """Re-hide docks when switching back to the mirror tab if max view is active."""
        if hasattr(self, "act_max") and self.act_max.isChecked():
            self._hide_docks()

    # ----- display list -----
    def open_ivi_view(self) -> None:
        """Ask the device tab to show every display at once (the displays tab)."""
        self.all_displays_requested.emit()

    def _all_displays_offered(self) -> bool:
        return not self._fixed_display and (self.automotive or len(self._displays) > 1)

    def _sync_all_displays_button(self) -> None:
        button = self.__dict__.get("btn_ivi")
        if button is not None:
            button.setVisible(self._all_displays_offered())

    def refresh_displays(self, quiet: bool = False):
        """List the device's displays in the background.

        A *quiet* scan (the automatic one on connect) asks Android over adb only
        — it never starts scrcpy, so it can't delay the first screen — and stays
        silent unless it finds several displays.
        """
        if thread_running(self._dt):
            if not quiet:
                self.log.emit("[INFO] Display scan is already running.")
            return
        if self.handler is None:
            return
        self._quiet_scan = bool(quiet)
        if not quiet:
            self.log.emit("[INFO] Listing displays…")
        handler = self.handler
        method = "adb" if quiet else "auto"

        def scan():
            try:
                return handler.list_displays(method=method, safe=True)
            except TypeError:  # a handler without the *method* option
                return handler.list_displays(safe=True)

        self._dt = FunctionThread(scan)
        self._dt.done.connect(self._on_displays_result)
        self._dt.fail.connect(self._on_displays_failed)
        self._dt.start()

    def _on_displays_result(self, result):
        if self._closing:
            return
        if isinstance(result, OperationResult):
            if not result.success:
                self._on_displays_failed(str(result.error or "display discovery failed"))
                return
            result = result.value
        self._got_displays(result, quiet=self._quiet_scan)

    def _on_displays_failed(self, message):
        if self._closing:
            return
        if not self._quiet_scan:
            self.log.emit("[ERROR] displays: " + message)
        self.displays_failed.emit(message)

    def set_displays(self, displays, quiet=True):
        """Use a display list another probe already fetched, instead of
        scanning again (the device tab's connect probe lists them)."""
        self._got_displays(displays, quiet=quiet)

    def _got_displays(self, displays, quiet=False):
        if self._fixed_display:
            return
        self._displays = sorted(
            (dict(d) for d in (displays or []) if isinstance(d, dict) and "id" in d),
            key=lambda d: int(d.get("id", 0) or 0),
        )
        self._displays_loaded = True
        self._sync_view_device()
        keep = self.cmb_display.currentData()  # preserve the user's choice
        self.cmb_display.blockSignals(True)
        try:
            self.cmb_display.clear()
            # Display 0 is the default display: listed once, started without an id.
            if not any(int(d["id"]) == 0 for d in self._displays):
                self.cmb_display.addItem("default display", None)
            for d in self._displays:
                display_id = int(d["id"])
                self.cmb_display.addItem(display_label(d), None if display_id == 0 else display_id)
            idx = self.cmb_display.findData(keep)
            self.cmb_display.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.cmb_display.blockSignals(False)
        if self.__dict__.get("act_mirror_all") is not None:
            self.act_mirror_all.setEnabled(True)
        self._sync_all_displays_button()
        self._sync_idle_shape()
        if not quiet or len(self._displays) > 1:
            self.log.emit(f"[OK] {len(self._displays)} display(s) found")
        self.displays_changed.emit(list(self._displays))

    def _on_display_combo_changed(self, idx: int):
        if idx >= 0:
            self._switch_display(self.cmb_display.itemData(idx))

    def _switch_display(self, disp_id):
        """Apply a display chosen in the picker to the selection and the mirror."""
        if self._integrated_recording_blocks(restore_selection=True):
            return
        if self._screen_wanted() and self._recording_save_blocks():
            # (start() would refuse: the picker stays with what is on screen)
            self._sync_display_selection(self._screen_display())
            return
        self._sync_display_selection(disp_id)
        if self._screen_wanted():
            # start() stops the running viewer and launches the new display,
            # or takes the place of the start that is under way.
            self.start(display_id=disp_id)

    def _show_display_manager(self):
        """Open an interactive dialog showing all detected displays, allowing the user
        to select, mirror, record, or screenshot each display individually."""
        from PySide6.QtWidgets import QDialog, QTableWidget, QTableWidgetItem, QHeaderView

        dlg = QDialog(self)
        dlg.setWindowTitle("Device displays")
        dlg.setMinimumWidth(620)
        vl = QVBoxLayout(dlg)
        vl.setContentsMargins(18, 16, 18, 16)
        vl.setSpacing(10)

        title = QLabel("Device displays")
        title.setObjectName("iviPreviewTitle")
        vl.addWidget(title)

        info = QLabel(
            "Select any display to mirror, record, or screenshot independently. "
            "Multi-display IVI units expose center console, cluster, passenger screen, etc."
        )
        info.setWordWrap(True)
        info.setObjectName("mutedHint")
        vl.addWidget(info)

        lbl_status = QLabel("")
        lbl_status.setObjectName("mutedHint")
        vl.addWidget(lbl_status)

        table = QTableWidget()
        table.setColumnCount(4)
        table.setHorizontalHeaderLabels(["Display ID", "Resolution", "Status", "Actions"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        table.verticalHeader().setVisible(False)
        vl.addWidget(table)

        def populate():
            current_disp = self.cmb_display.currentData()
            displays_list = self._displays if self._displays else [{"id": 0, "size": "primary"}]
            table.setRowCount(len(displays_list))

            for row, d in enumerate(displays_list):
                disp_id = d.get("id", row)
                size = d.get("size", "") or "default"
                name = f"Display {disp_id}" + (" (Primary)" if disp_id == 0 else "")
                table.setItem(row, 0, QTableWidgetItem(name))
                table.setItem(row, 1, QTableWidgetItem(str(size)))

                is_active = (current_disp == disp_id) or (current_disp is None and disp_id == 0)
                status_text = "Active" if is_active else "Available"
                table.setItem(row, 2, QTableWidgetItem(status_text))

                act_w = QWidget()
                hl = QHBoxLayout(act_w)
                hl.setContentsMargins(4, 2, 4, 2)
                hl.setSpacing(6)

                btn_m = QPushButton("▶ Start")
                btn_m.setProperty("role", "ghost")
                btn_m.setToolTip(f"Mirror Display {disp_id}")
                btn_m.clicked.connect(lambda _=False, did=disp_id: (dlg.accept(), self._select_and_mirror(did)))
                hl.addWidget(btn_m)

                btn_r = QPushButton("Record")
                btn_r.setProperty("role", "ghost")
                btn_r.setToolTip(f"Record Display {disp_id}")
                btn_r.clicked.connect(lambda _=False, did=disp_id: (dlg.accept(), self._select_and_record(did)))
                hl.addWidget(btn_r)

                btn_s = QPushButton("Screenshot")
                btn_s.setProperty("role", "ghost")
                btn_s.setToolTip(f"Screenshot Display {disp_id}")
                btn_s.clicked.connect(lambda _=False, did=disp_id: (dlg.accept(), self._take_screenshot(display_id=did)))
                hl.addWidget(btn_s)

                table.setCellWidget(row, 3, act_w)

        populate()

        btn_row = QHBoxLayout()
        btn_refresh = QPushButton("⟳ Refresh displays")

        def on_displays(_displays=None):
            populate()
            lbl_status.setText(f"Found {len(self._displays)} display(s)")
            btn_refresh.setEnabled(True)

        def on_failed(err):
            lbl_status.setText(f"Display query error: {err}")
            btn_refresh.setEnabled(True)

        # Listen on the panel, not on one scan worker, and only while the dialog
        # is open: repeated refreshes can never stack up duplicate handlers.
        self.displays_changed.connect(on_displays)
        self.displays_failed.connect(on_failed)

        def on_refresh_clicked():
            btn_refresh.setEnabled(False)
            lbl_status.setText("Querying device displays…")
            self.refresh_displays()

        btn_refresh.clicked.connect(on_refresh_clicked)
        btn_row.addWidget(btn_refresh)
        btn_row.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_close)
        vl.addLayout(btn_row)

        if not self._displays:
            on_refresh_clicked()

        try:
            dlg.exec()
        finally:
            for signal, slot in (
                (self.displays_changed, on_displays),
                (self.displays_failed, on_failed),
            ):
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            dlg.deleteLater()

    def _sync_display_selection(self, disp_id):
        c_idx = self.cmb_display.findData(disp_id)
        if c_idx < 0 and disp_id in (0, None):
            # Display 0 is listed as the default display (no id), and vice versa.
            c_idx = self.cmb_display.findData(None if disp_id == 0 else 0)
        if c_idx >= 0 and c_idx != self.cmb_display.currentIndex():
            self._video_aspect = None  # another display: its real shape is unknown yet
            self._shape_stamp = None
        if c_idx >= 0:
            self.cmb_display.blockSignals(True)
            self.cmb_display.setCurrentIndex(c_idx)
            self.cmb_display.blockSignals(False)
        self._sync_idle_shape()  # the combo's signals were blocked above

    def set_default_display_size(self, size) -> None:
        """Size ("WxH") of the default display when known without a display
        scan (e.g. from ``wm size``); it shapes the idle screen."""
        self._default_display_size = _parse_display_size(size)
        self._sync_idle_shape()

    def _selected_display_size(self):
        """The (width, height) of the display chosen in the combo, if known."""
        display_id = self.cmb_display.currentData()
        chosen = None
        for display in self._displays or []:
            wanted = "0" if display_id is None else str(display_id)
            if str(display.get("id")) == wanted:
                chosen = display
                break
        size = _parse_display_size(chosen.get("size")) if chosen else None
        if size is None and display_id in (None, 0):
            size = self._default_display_size
        return size

    def _sync_idle_shape(self, *_args) -> None:
        """Shape the idle "Screen is off" frame like the selected display."""
        empty = getattr(self, "empty_state", None)
        if empty is None:
            return
        empty.set_device(automotive=self.automotive, size=self._selected_display_size())
        self.display_shape_changed.emit()

    def display_aspect(self) -> float:
        """Width / height of the screen shown here: the real video once it has
        been embedded, else the selected display's known (or typical) shape."""
        if self._video_aspect:
            return float(self._video_aspect)
        empty = getattr(self, "empty_state", None)
        return float(empty.aspect) if empty is not None else 16.0 / 9.0

    def chrome_height(self, width=None) -> int:
        """Height taken above the video area (toolbar, status line, the bar of
        a recording): as laid out now, or — given a panel *width* — what it would be at that width (the
        toolbar wraps onto more rows when the panel is narrower than
        :meth:`toolbar_width`)."""
        container = getattr(self, "container", None)
        if width is None:
            if container is None or self.height() <= 0:
                return 0
            return max(0, self.height() - container.height())
        bar = self._toolbar_widget.heightForWidth(max(1, int(width)))
        if bar <= 0:
            bar = self._toolbar_widget.sizeHint().height()
        status = 0
        if not self.status.isHidden():
            status = self.status.heightForWidth(max(1, int(width)))
            if status <= 0:
                status = self.status.sizeHint().height()
        return bar + status + self.record_bar_height()

    def record_bar_height(self) -> int:
        """The height of the bar over a screen that is recorded (0: none shows)."""
        bar = self.__dict__.get("_rec_bar")
        return bar.sizeHint().height() if bar is not None and not bar.isHidden() else 0

    def toolbar_width(self, names: bool = False) -> int:
        """Width the screen toolbar needs to fit on ONE row (its shown items,
        the gaps between them and the margins); *names*: with Screenshot,
        Record and Maximize spelled out (see :meth:`name_screen_actions`).

        Record counts at its idle, icon-only width: its "Stop recording" label
        is transient, and re-planning Device Control around it would reflow
        the controls panel whenever a recording starts or ends (at worst the
        toolbar wraps for the duration instead)."""
        bar = self._toolbar
        self._toolbar_widget.ensurePolished()  # hidden buttons measure styled too
        gap = bar._hspace
        # Idle, Start shows; while a screen runs, Stop and (screencap) the frame
        # rate. One slot takes the wider of the two states, so starting or
        # stopping a screen never re-plans (and reflows) Device Control. The
        # frame rate is reserved while that renderer is selected, at its widest
        # text, so neither its appearance nor its changing rate does either.
        slotted = (self.btn_mirror, self.btn_stop, self.lbl_renderer, self.btn_record)
        # every button at its width with its label, whether or not the toolbar
        # shows its icon alone now: planned from what shows, the card shrank
        # with each label the toolbar put away (and stayed so)
        full = getattr(bar, "full_width", None)

        def width(widget):
            if widget in self._named and not names:  # (shown only in room to spare)
                return bar.icon_width(widget)
            return full(widget) if callable(full) else _hint_width(widget)

        widths = []
        for index in range(bar.count()):
            item = bar.itemAt(index)
            if item is None or item.widget() in slotted:
                continue
            if item.isEmpty() and item.spacerItem() is None:
                continue
            widths.append(width(item.widget()) if item.widget() is not None
                          else item.sizeHint().width())
        running = width(self.btn_stop)
        if not self.lbl_renderer.isHidden() or self.screen_backend() == "screencap":
            running += gap + self._renderer_chip_width()
        if not (self.btn_mirror.isHidden() and self.btn_stop.isHidden()):
            widths.append(max(width(self.btn_mirror), running))
        if not self.btn_record.isHidden():
            widths.append(width(self.btn_shot))
        if not widths:
            return 0
        margins = bar.contentsMargins()
        return sum(widths) + gap * (len(widths) - 1) + margins.left() + margins.right()

    def set_polling_paused(self, paused: bool) -> None:
        """Slow this panel's upkeep timers while it is off screen.

        A screen the user cannot see still needs no re-fitting twice a second,
        and a wall of them polls the process list that often each. The scrcpy
        session itself is untouched, so showing the tab again is immediate.
        """
        self._polling_held = bool(paused)
        self._sync_polling()

    def _sync_polling(self) -> None:
        """The upkeep's pace: slow while the page asks for it, or while this
        panel is hidden (its tab, or another display maximized)."""
        slow = self._polling_held or self._out_of_sight
        self._poll_interval = self.IDLE_POLL_MS if slow else self.POLL_MS
        # (a screencap view pauses itself when it is hidden: see ScreencapView)
        for name in ("_fit_timer", "_mon"):
            timer = getattr(self, name, None)
            if timer is not None and timer.isActive():
                timer.setInterval(self._poll_interval)

    @staticmethod
    def embeds_scrcpy() -> bool:
        """Whether scrcpy's window can be shown inside a panel. Only on Windows:
        elsewhere every scrcpy start opens a window of its own."""
        return _IS_WIN

    def is_active(self) -> bool:
        """True while a screen session is starting, running, stopping or retrying."""
        return bool(
            self._scrcpy is not None
            or self._screencap is not None
            or self._launch_pending
            or self._stopping_mirror
            or self._retry_pending
            or self._install_spec is not None
        )

    def holds_screen(self) -> bool:
        """True while this panel runs (or starts) a screen that no other page
        may start too (see screen_registry); a closing panel holds none."""
        return not self._closing and self.is_active()

    def screen_key(self):
        """``(device, display id)`` of the screen this panel runs, else None."""
        return self._screen_key if self.holds_screen() else None

    def _sync_screen_claim(self, active) -> None:
        """Register the display of the screen that runs (or starts) here, and
        free it once the screen has ended: any page may start it then."""
        if active and not self._closing and self._screen_key is not None:
            screen_registry.registry().hold(self._screen_key, self)
        else:  # (stopped, closing, or the device's camera: no display)
            screen_registry.registry().release(self)

    def _show_screen_elsewhere(self, screen, holder) -> None:
        """A start found its display's screen running in another page: say
        where, with a link there, instead of starting a second scrcpy."""
        self._elsewhere_key = screen
        place = screen_registry.place_name(holder, self)
        self.status.show()
        self.status.setText(
            f"This screen is showing in {place}. <a href='#screen-elsewhere'>Go there</a>"
        )
        self.log.emit(f"[INFO] Display {screen[1]} is showing in {place}; it was not started again.")
        if self._screen_wanted():
            # (the picker goes back to the display that shows here)
            self._sync_display_selection(self._screen_display())
        self.screen_elsewhere.emit(holder)

    # ----- how many screens run at once (screen_limit) -----
    # A page that only flashes by (switching through tabs) brings no paused
    # screen back.
    _RESUME_DELAY_MS = 150

    def wants_screen(self) -> bool:
        """True while this panel takes a place among the screens that may run
        at once: one that runs or is on its way, also between the end of one
        scrcpy and the start that follows it."""
        return not self._closing and (self._start_due or self._screen_wanted())

    def screen_place(self):
        """The order number of this panel's screen (of its last one, while
        none runs; a failed start keeps it for its retries)."""
        return self._place

    def last_seen(self) -> float:
        """When the screen was last in sight (time.monotonic())."""
        return time.monotonic() if self.isVisible() else self._seen_at

    def can_pause(self) -> bool:
        """Whether this screen may be paused to make room for another: it runs
        inside a page that is out of sight, records nothing, and plays no
        sound the user turned on at this very screen."""
        if (self._closing or self.isVisible() or self._recording or self._record_finalizing
                or self._rec_integrated_starting or self._launch_pending or self._retry_pending
                or self._queued_start is not None):
            return False
        if self._sound_asked and self._audio_enabled() and not self._fixed_display:
            return False
        return bool(self._child_hwnd) or self._screencap is not None

    def pause_screen(self) -> None:
        """Stop this screen to make room for another; it starts again by
        itself when its page shows and there is a place (_resume_screen)."""
        spec = dict(self._launch_spec or {})
        spec.pop("_retry", None)
        self.stop()
        self._how_ended = "paused"
        self._set_paused(spec)
        self.status.show()
        self.status.setText(
            "Paused while other screens run. It starts again when this page shows.")
        self.log.emit(
            f"[INFO] screen of display {spec.get('display_id') or 0} paused: it is out of sight "
            f"and at most {screen_limit.limit()} screens run at once (Settings › ADB)")

    def is_paused(self) -> bool:
        """True for a screen that was paused to make room for another."""
        return self._paused_spec is not None

    def forget_pause(self) -> None:
        """A paused screen does not start again by itself any more."""
        self._resume_timer.stop()
        self._set_paused(None)

    def _set_paused(self, spec) -> None:
        changed = (spec is None) != (self._paused_spec is None)
        self._paused_spec = spec
        if changed and not self._closing:
            self._refresh_buttons()
            self.pause_changed.emit(spec is not None)

    def _resume_soon(self) -> None:
        if self._paused_spec is not None and not self._closing and self.isVisible():
            self._resume_timer.start()

    def _resume_screen(self) -> None:
        if self._paused_spec is None or self._closing or not self.isVisible():
            return
        self.start(**dict(self._paused_spec), _resume=True)

    def _refuse_start(self, requested, resume) -> None:
        """As many screens run as may, and too few of them can be paused.  A
        paused screen that the user starts stays paused, with what was asked
        for now: it starts once there is room, or Stop ends that."""
        record = requested.get("record")
        paused = self.is_paused()
        if paused and not record:
            self._paused_spec = dict(requested)
        count = len(screen_limit.running(exclude=self))
        run = f"{count} screens run" if count != 1 else "1 screen runs"
        if paused and not record:
            text = f"Paused: {run}, the most at once. It starts again when one of them stops."
        else:
            text = (f"Not started: {run}, the most at once. Stop one, or raise "
                    "Settings › ADB › Screens at once.")
        if record:
            self._clear_cancelled_record_start()
        self._refresh_buttons()
        self.status.show()
        self.status.setText(text)
        if not resume:
            self.log.emit(f"[WARNING] screen: {text}")
            self.screen_refused.emit(text)

    def _sync_place(self) -> None:
        """Tell those that wait for a place when this panel's screen has ended,
        or can be paused for one in sight (its launch or recording is over,
        its page went out of sight, its sound went off)."""
        counted = self.wants_screen()
        pausable = counted and self.can_pause()
        if (self._counted and not counted) or (pausable and not self._pausable):
            screen_limit.room().ask()
        self._counted, self._pausable = counted, pausable

    # ----- what runs here, for a program that asks (read only) -----
    def screen_pid(self):
        """The process of the scrcpy that runs here, else None."""
        session = self._scrcpy
        try:
            return int(session.pid) if session is not None and session.running else None
        except (AttributeError, TypeError, ValueError):
            return None

    def screen_window(self):
        """The handle of scrcpy's window (embedded or its own) once it is
        known, else None."""
        return self._child_hwnd or self._separate_hwnd

    def is_embedded(self) -> bool:
        """True while scrcpy's window lies inside this page."""
        return bool(self._child_hwnd)

    def ended_how(self) -> str:
        """How the last screen here ended: "stopped" (Stop), "paused" (for
        another screen), "ended" (scrcpy ended by itself), "hung" (it stopped
        answering and was closed), "device-gone", "failed" (it could not
        start); "" while one runs or before the first."""
        return self._how_ended

    def show_screen_elsewhere(self) -> bool:
        """Bring the page that runs the screen a start was refused for into
        view (the status line's Go there). False when it runs nowhere now."""
        holder = screen_registry.registry().holder(self._elsewhere_key, exclude=self)
        if holder is None:
            self.status.setText("That screen has stopped there: it can start here now.")
            return False
        return screen_registry.reveal(holder)

    def still_closing(self) -> bool:
        """After :meth:`close_panel`: True while this panel is still needed.

        scrcpy's window may still be inside it (a session is starting or
        closing; also the session of a recording scrcpy made itself, which
        :meth:`is_active` does not count), or a recording is still being
        stopped and saved.  Destroying the panel earlier destroys that window
        with it, which waits for as long as scrcpy does not answer, and
        leaves a session that had only just started with nobody to stop it.
        """
        return bool(
            self.is_active()
            or (self._record_finalizing and self._rec_mode == "integrated")
            or self.recording_threads()
        )

    def recording_threads(self) -> list:
        """The workers that still stop and save this panel's recording (none
        once the exit was told not to wait for it: see finish_recordings)."""
        if self._rec_abandoned:
            return []
        return [t for t in (self._rec_thread, self._rec_wait) if thread_running(t)]

    def busy_now(self) -> list:
        """The recording that runs or is still being saved (see :mod:`.busy`);
        what the exit waits for (finish_recordings)."""
        if self._recording:
            how = "recording"
        elif self.recording_threads():
            how = "being saved:"
        else:
            return []
        path = self._rec_path or ""
        return [(path, "recording", getattr(self.handler, "serial", ""),
                 f"{how} {os.path.basename(path)}")]

    def _screen_wanted(self) -> bool:
        """True while a screen shows or one is on its way: launching, about
        to be retried, waiting for the previous session to close, or coming
        back once the recording scrcpy made itself is saved.  Unlike
        :meth:`is_active`, not while a screen the user stopped is still
        closing, or its launch still being cancelled: nothing comes after it.
        """
        if self._scrcpy is not None or self._screencap is not None or self._retry_pending:
            return True
        if self._install_spec is not None:
            return True
        if self._launch_pending:
            return not self._cancel_launch or self._queued_start is not None
        if self._stopping_mirror:
            return self._queued_start is not None
        return bool(
            self._record_finalizing
            and self._rec_mode == "integrated"
            and self._rec_restore_after_finish
            and self._rec_restore_spec
        )

    def _screen_display(self):
        """The display of the screen that shows, or of the one on its way (a
        start that waits says where it goes; one that names no display takes
        the picker's)."""
        queued = self._queued_start
        if queued is not None:
            return queued.get("display_id", self.cmb_display.currentData())
        return (self._launch_spec or {}).get("display_id")

    def set_fixed_display(self, display) -> None:
        """Lock this panel to one display — a tile in the all-displays tab.

        The display picker, options, audio and max-view controls are hidden:
        several sessions can't all play sound, and the tab owns the layout.

        Re-applying a display that changed (a head unit that resized a screen)
        drops the remembered video shape, so the idle frame and the tab's tile
        layout follow the new size instead of the old one.
        """
        display = dict(display or {})
        display_id = int(display.get("id", 0) or 0)
        if self._displays[:1] != [display]:
            self._video_aspect = None
            self._shape_stamp = None  # (a running screen's log tells it again)
        self._fixed_display = True
        self.container.setMinimumHeight(self._least_picture())
        self._displays = [display]
        self._displays_loaded = True
        self.cmb_display.blockSignals(True)
        try:
            self.cmb_display.clear()
            self.cmb_display.addItem(display_label(display), None if display_id == 0 else display_id)
            self.cmb_display.setCurrentIndex(0)
        finally:
            self.cmb_display.blockSignals(False)
        for widget in (self.cmb_display, self.btn_audio, self.btn_opts, self.btn_max):
            widget.hide()
        if self._screencap is not None:
            self._screencap.display.update(display)  # a new size maps touches anew
        self._sync_all_displays_button()
        self._sync_idle_shape()

    def _select_and_mirror(self, disp_id):
        if self._integrated_recording_blocks():
            return
        if self._screen_wanted() and self._recording_save_blocks():
            return  # (start() would refuse: the screen and the picker stay)
        self._sync_display_selection(disp_id)
        if self._scrcpy is not None:
            self.stop()
            self._start_due = True  # (the same screen: it keeps its place)
        # The display chooser must honour the selected view mode just like the
        # main Start button.  Explicit top-level menu actions still pass an
        # embed value when they need to override it.
        self.start(display_id=disp_id)

    def _select_and_record(self, disp_id):
        # Recorded by scrcpy, the screen shows the display it records, and
        # _begin_record moves the picker there once a file is chosen.  A
        # screenrecord beside a screencap view leaves that view where it is.
        if not self._screen_wanted():
            self._sync_display_selection(disp_id)
        self._begin_record(display_id=disp_id)

    # ----- screen recording -----
    # Record restarts the screen with scrcpy's own --record (video and sound
    # in one MP4, as scrcpy records): one scrcpy, one encoder on the device.
    # Stop recording closes that scrcpy, so it finishes the MP4, and starts
    # the screen again without --record.  With the ADB screencap renderer no
    # scrcpy runs: the device records itself (screenrecord) and the file is
    # pulled.
    def _set_record_status(self, text, *, show=False) -> None:
        """Put a recording progress line on the status row. It is remembered,
        so the finished (or failed) recording can take exactly that line away
        again instead of leaving "Saving the MP4…" under a live screen."""
        self._rec_status_text = text
        self.status.setText(text)
        if show:
            self.status.show()

    def _clear_record_status(self) -> None:
        """Remove the recording's own progress line, if it is still the one shown."""
        text = self.__dict__.get("_rec_status_text")
        self._rec_status_text = None
        if text and self.status.text() == text:
            self.status.setText("")
            self.status.hide()

    # The picture's least height.  The bar of a recording takes its row from
    # it: a page that just fits its window, or a host's area, still does.
    _PICTURE_MIN_H = 160
    _TILE_PICTURE_MIN_H = 200  # a page of tiles scrolls

    def _least_picture(self) -> int:
        least = self._TILE_PICTURE_MIN_H if self._fixed_display else self._PICTURE_MIN_H
        return least - self.record_bar_height()

    def _sync_record_bar(self) -> None:
        """The red bar above the picture: from the moment the recording really
        runs until its file is saved."""
        bar = self.__dict__.get("_rec_bar")
        if bar is None:
            return
        height, saving = self.record_bar_height(), self._record_finalizing
        running = self._recording and self._rec_began is not None
        state = "saving" if saving else (self._rec_part if running else None)
        if state == self.__dict__.get("_rec_bar_state"):
            return
        self._rec_bar_state = state
        if saving:
            bar.show_saving(self._rec_path)
        elif running:
            bar.show_recording(self._rec_path, time.monotonic() - self._rec_began, self._rec_part)
        else:
            bar.end()
        if state is not None:
            bar.show()
            if self._rec_status_text and self.status.text() == self._rec_status_text:
                self.status.hide()  # (the same once more)
        now = self.record_bar_height()
        self.container.setMinimumHeight(self._least_picture())
        if now != height:
            self.toolbar_changed.emit()  # (the picture's room changed: the owner plans again)

    def _record_runs(self) -> None:
        """The recording really runs now: show it, and tell a host."""
        if self._rec_began is None and self._recording:
            self._rec_began = time.monotonic()
            self._tell_record_started()
            self._sync_record_bar()

    def _tell_record_started(self) -> None:
        if self._rec_told is None:
            self._rec_told = {"serial": str(getattr(self.handler, "serial", None) or ""),
                              "display": int(self._rec_display_id or 0),
                              "file": self._rec_path or ""}
            busy.tell("recording_started", **self._rec_told)

    def _tell_record_stopped(self, files, error="", why="") -> None:
        """``recording_stopped``, once for every ``recording_started``: the
        *files* there are, and whether they can be played."""
        if self._rec_told is None:
            if not files:
                return  # it never ran
            self._tell_record_started()
        told, self._rec_told = self._rec_told, None
        if files and not error and not all(_mp4_is_finalised(path) for path in files):
            error = "the file was not finished: a player may not open it"
        busy.tell("recording_stopped", **{**told, "file": files[0] if files else told["file"]},
                  files=list(files), saved=bool(files) and not error,
                  reason=self._rec_why or why or ("failed" if error else "ended"), error=error)

    def abandon_recording(self) -> None:
        """The exit does not wait any longer for this recording's save."""
        self._rec_abandoned = True
        self._tell_record_stopped([], "the save was not waited for", "closed")

    def _toggle_record(self):
        if self._record_finalizing:
            self._set_record_status("Saving the previous recording to your PC…")
            return
        if self._recording:
            self._stop_record()
        else:
            self._begin_record()

    def _begin_record(self, display_id="__use_combo__"):
        if self._record_finalizing:
            return
        if self._recording:
            self.status.show()
            self.status.setText("A recording is already running. Stop it before starting another.")
            self.log.emit("[WARNING] ignored duplicate Record request; one recording is already active")
            return
        if display_id == "__use_combo__":
            disp_id = self.cmb_display.currentData()
        else:
            disp_id = display_id
        disp_lbl = f"Display {disp_id}" if disp_id is not None else "Device Screen"
        tag = f"disp{disp_id}-" if disp_id is not None else ""
        default = os.path.join(download_dir(), time.strftime(f"recording-{tag}%Y%m%d-%H%M%S.mp4"))
        path, _sel = QFileDialog.getSaveFileName(
            self, f"Record {disp_lbl} to…", default, "MP4 video (*.mp4)"
        )
        if not path:
            return
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        self._rec_path = path
        self._rec_overwrites = _file_stamp(path)
        self._rec_error, self._rec_abandoned = "", False
        self._rec_display_id = disp_id
        self._rec_began, self._rec_part, self._rec_told, self._rec_why = None, 1, None, ""
        self._recording = True
        self._record_finalizing = False
        busy.changed()
        if self._records_on_device():
            self._record_device(path, display_id=disp_id)
            self._refresh_buttons()
            # Clicking Record moves Windows focus to the toolbar button. Return
            # it synchronously, while this user event may still transfer focus
            # to a separate scrcpy process. A deferred QTimer callback is too
            # late for Windows' foreground-input policy.
            self._restore_mirror_focus(direct=True)
            return
        self._start_integrated_record(path, disp_id)

    def _records_on_device(self) -> bool:
        """True when Record leaves scrcpy out: the ADB screencap renderer shows
        the screen, or, with no screen at all, is the renderer chosen."""
        if self._screencap is not None:
            return True
        if self._screen_wanted():
            return False  # a scrcpy screen (or one on its way) records itself
        return self.screen_backend() == "screencap"

    def _start_integrated_record(self, path, display_id) -> None:
        """Start the screen again, the same way (display, window, camera),
        with scrcpy recording it (``--record``).  A start that already waits
        (a display picked while scrcpy launches) is the one that records.
        The screen comes back without --record when the recording stops."""
        if self._queued_start is not None:
            spec = dict(self._queued_start)
        elif self._install_spec is not None:  # (scrcpy is being installed for it)
            spec = dict(self._install_spec)
        elif self._screen_wanted():
            spec = dict(self._launch_spec or {})
        else:
            spec = {}
        spec.pop("_retry", None)
        # (no --record-format: the file's .mp4 says it, as scrcpy reads it)
        spec.update({"display_id": display_id, "record": path, "record_format": None})
        self._rec_mode = "integrated"
        self._rec_integrated_starting = True
        self._rec_restore_spec = {
            key: value for key, value in spec.items() if key not in ("record", "record_format")
        }
        self._cancel_retry()  # (a retry of the plain screen would take this start's place)
        # the one scrcpy shows the display it records: the picker follows
        self._sync_display_selection(display_id)
        disp_str = f" Display {display_id}" if display_id is not None else ""
        self.log.emit(f"[INFO] recording{disp_str}: the screen starts again with scrcpy "
                      f"recording it (--record) → {path}")
        self._refresh_buttons()
        self.start(**spec)
        if self._rec_mode != "integrated":
            return  # (no place for another screen: _refuse_start said so)
        self._set_record_status(f"Starting the recording{disp_str}…", show=True)
        self._refresh_buttons()

    # screenrecord's rate (Android's own default differs between releases)
    _SCREENRECORD_BIT_RATE = "16M"

    def _record_device(self, path, display_id=None):
        """Record on the device (``screenrecord``) and pull it, for the ADB
        screencap renderer, auto-continuing past Android's ~3-min cap."""
        import threading

        self._rec_mode = "device"
        disp_id = display_id if display_id is not None else getattr(self, "_rec_display_id", None)
        if disp_id is None:
            disp_id = self.cmb_display.currentData()
        br = self._SCREENRECORD_BIT_RATE
        disp_str = f" Display {disp_id}" if disp_id is not None else ""
        unique = str(self._selected_display_entry(disp_id).get("unique_id") or "")
        if unique.startswith("virtual:"):
            # screenrecord --display-id takes a physical display id only
            self._record_failed(
                f"Display {disp_id} is a virtual display, and Android's screenrecord "
                "records only physical displays. Show it with the scrcpy renderer "
                "and record while that screen runs."
            )
            return
        self._rec_stop = threading.Event()
        self._rec_thread = _RecordThread(
            self.handler,
            path,
            self._rec_stop,
            bit_rate=_bitrate_to_bps(br),
            display_id=disp_id,
        )
        park_thread(self._rec_thread)  # outlives the panel while the final pull runs
        self._rec_thread.done.connect(self._record_finished)
        self._rec_thread.fail.connect(self._record_failed)
        self._rec_thread.part.connect(self._record_part)
        self._rec_thread.start()
        self._set_record_status(f"● Recording{disp_str} the device screen → {path}")
        self._record_runs()
        self.log.emit(
            f"[OK] recording{disp_str} at {br} (device-side; auto-continues past "
            f"the ~3-min Android cap) → {path}"
        )

    def _stop_record(self, *, restore_view=True, why="stopped"):
        if not self._recording:
            return
        self._rec_why = why
        self._recording = False
        self._record_finalizing = True
        self._rec_restore_after_finish = bool(restore_view)
        self._refresh_buttons()
        self.log.emit("[INFO] Recording stopped — saving the finished MP4 to your PC in the background…")
        self._set_record_status("Recording stopped. Saving the MP4 to your PC…")
        if self._rec_mode == "integrated":
            self._rec_integrated_starting = False
            self._queued_start = None  # never open a second, normal mirror
            window_handle = self._release_viewer()
            session, self._scrcpy = self._scrcpy, None
            if session is None:
                if self._launch_pending:
                    self._cancel_launch = True
                    self._queued_start = None
                    self._record_finalizing = False
                    self._rec_integrated_starting = False
                    self._rec_mode = None
                    self._set_record_status("Recording start cancelled.")
                    self._refresh_buttons()
                    return
                self._record_failed("the recording session was no longer running")
                return
            # _RecWaitThread posts WM_CLOSE and waits for scrcpy to write the
            # MP4 index; unlike process termination, this preserves the file.
            self._rec_wait = _RecWaitThread(
                session,
                window_title=self._win_title,
                window_handle=window_handle,
            )
            park_thread(self._rec_wait)  # a closing tab must not cut the MP4 short
            self._rec_wait.done.connect(self._on_integrated_record_done)
            self._rec_wait.start()
            return
        if self._rec_stop is not None:
            self._rec_stop.set()  # tell screenrecord to stop & pull
        # Stop is another direct toolbar action, so preserve native scrcpy
        # keyboard input before the asynchronous final pull completes.
        self._restore_mirror_focus(direct=True)

    def _on_integrated_record_done(self, clean):
        # a scrcpy that did not answer kept the keyboard until it was ended
        self._take_back_keyboard()
        restore = self._rec_restore_spec if self._rec_restore_after_finish else None
        self._start_due = bool(restore) and not self._closing  # (it keeps its place)
        self._rec_restore_spec = None
        self._rec_wait = None
        self._record_finalizing = False
        self._rec_mode = None
        if not clean:
            self.log.emit(
                "[WARNING] scrcpy reported an unclean close; verifying the saved MP4"
            )
        self._record_finished([self._rec_path])
        self._rec_restore_after_finish = False
        _purge_scrcpy_logs()
        if restore and not self._closing:
            QTimer.singleShot(0, lambda spec=dict(restore): self.start(**spec))

    def _record_part(self, n):
        self._rec_part = int(n)
        self._sync_record_bar()
        self._set_record_status(
            f"● Recording — part {n} (Android caps each clip at "
            f"~3 min; the previous part was saved)…"
        )
        self.log.emit(f"[INFO] 3-min cap reached — continuing in part {n}")

    def _reset_record_state(self):
        self._recording = False
        self._record_finalizing = False
        self._rec_integrated_starting = False
        self._rec_mode = None
        self._rec_began = None
        self._rec_stop = None
        thread, self._rec_thread = self._rec_thread, None
        park_thread(thread)
        self._refresh_buttons()

    def _tile_notice(self, text) -> bool:
        """Report *text* on this panel's own status line instead of in a dialog.

        A locked tile is one of several screens on the displays tab; a modal
        dialog each would stack up in front of the running start chain. Returns
        whether the notice was handled here.
        """
        if not self._fixed_display:
            return False
        self.status.show()
        self.status.setText(text)
        return True

    def _recording_written(self, path) -> bool:
        """True when *path* holds video data of this recording.

        A file that was already there (the user chose to overwrite it) is not
        the recording until it has changed: its old size was once taken for a
        recorder that works, and the old file reported as the saved recording.
        """
        stamp = _file_stamp(path)
        if stamp is None or stamp[0] <= 0:
            return False
        return not (path == self._rec_path and stamp == self._rec_overwrites)

    def _record_finished(self, parts):
        self._reset_record_state()
        # The save is done: "Recording stopped. Saving the MP4…" must not stay
        # under a live screen. The result is reported by the saved dialog (or,
        # on a display tile, as its own status line below).
        self._clear_record_status()
        parts = [p for p in (parts or []) if p and self._recording_written(p)]
        self._tell_record_stopped(parts, "" if parts else "the recording saved no data")
        if not parts:
            bad = self._rec_path or ""
            old_kept = (
                self._rec_overwrites is not None and _file_stamp(bad) == self._rec_overwrites
            )
            if old_kept:
                self.log.emit(
                    f"[ERROR] the recording saved no data; the file already at {bad} "
                    "has not been changed"
                )
            else:
                self.log.emit(f"[ERROR] recording file is empty → {bad}")
            if self._closing:
                return
            if self._tile_notice("The recording saved no data — this display may block it."):
                return
            QMessageBox.warning(
                self,
                "Recording",
                f"The recording didn't save any data:\n{bad}\n\n"
                + ("The file that was already there has not been changed.\n\n" if old_kept else "")
                + "Some head units block screenrecord (secure "
                "surface). Try a screenshot instead.",
            )
            return
        short = [p for p in parts if _mp4_is_cut_short(p)]
        if short:
            names = ", ".join(os.path.basename(p) for p in short)
            self.log.emit("[WARNING] the recording was cut short, a player may not open it → "
                          + ", ".join(short))
            if not self._closing and not self._tile_notice(
                    f"The recording was cut short → {names}"):
                QMessageBox.warning(
                    self, "Recording",
                    "The recording was cut short: the recorder ended before it could finish "
                    "the file. What was written is kept, but a player may not open it:\n\n"
                    + "\n".join(parts))
            return
        if len(parts) == 1:
            self.log.emit(f"[OK] recording saved → {parts[0]}")
            if not self._closing and not self._tile_notice(
                f"Recording saved → {os.path.basename(parts[0])}"
            ):
                saved_dialog(self, parts[0], "recording")
        else:
            names = ", ".join(os.path.basename(p) for p in parts)
            self.log.emit(
                f"[OK] long recording saved in {len(parts)} parts (Android's 3-min cap): {names}"
            )
            if not self._closing and not self._tile_notice(
                f"Recording saved in {len(parts)} parts → {names}"
            ):
                saved_dialog(self, parts[0], f"recording ({len(parts)} parts)")
        if not self._closing:
            QTimer.singleShot(0, self._restore_mirror_focus)

    def _record_failed(self, msg):
        self._reset_record_state()
        self._clear_record_status()
        self._rec_error = str(msg)
        self._tell_record_stopped([], str(msg), "failed")
        self.log.emit(f"[ERROR] recording: {msg}")
        if self._closing:
            return
        if not self._tile_notice(f"Recording failed: {msg}"):
            QMessageBox.warning(self, "Recording", f"Recording failed:\n{msg}")
        QTimer.singleShot(0, self._restore_mirror_focus)

    # ----- screenshot -----
    def _take_screenshot(self, display_id=None):
        # The IVI wall and display manager call this directly, bypassing the
        # disabled toolbar button; one capture at a time.
        if thread_running(self._shot):
            self.log.emit("[INFO] A screenshot is already being captured.")
            return
        if display_id is None:
            display_id = self.cmb_display.currentData()
        disp_tag = f"-disp{display_id}" if display_id is not None else ""
        default = os.path.join(download_dir(), time.strftime(f"screenshot{disp_tag}-%Y%m%d-%H%M%S.png"))
        path, _sel = QFileDialog.getSaveFileName(
            self, "Save a screenshot to…", default, "PNG image (*.png)"
        )
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        self.btn_shot.setEnabled(False)
        # At once, with the display and its size (the card's second line); the
        # saved line says how long each step took (ADBHandler.screenshot)
        index = self.cmb_display.findData(display_id)
        where = self.cmb_display.itemText(index) if index >= 0 else ""
        if not where or where == "default display":
            where = f"Display {display_id}" if display_id is not None else ""
        self.log.emit("[INFO] Taking the picture…" + (f"\n{where}" if where else ""))
        handler = self.handler
        self._shot_path = path
        self._shot = FunctionThread(
            lambda: handler.screenshot(path, display_id=display_id, safe=True)
        )
        park_thread(self._shot)  # ``done`` arrives before run() returns
        self._shot.done.connect(self._on_shot_result)
        self._shot.fail.connect(self._shot_fail)
        self._shot.start()

    def _on_shot_result(self, result):
        error = command_error(result, "the device returned no screenshot")
        if error:
            self._shot_fail(error)
        else:
            self._shot_done(self._shot_path)

    def _shot_done(self, path):
        self._shot = None
        self.btn_shot.setEnabled(True)
        self.log.emit(f"[OK] screenshot saved → {path}")
        if not self._closing:
            saved_dialog(self, path, "screenshot")

    def _shot_fail(self, msg):
        self._shot = None
        self.btn_shot.setEnabled(True)
        self.log.emit(f"[ERROR] screenshot: {msg}")
        if self._closing or self._tile_notice(f"Couldn't capture a screenshot: {msg}"):
            return
        QMessageBox.warning(self, "Screenshot", f"Couldn't capture a screenshot.\n\n{msg}")

    # ----- start / stop -----
    def start(
        self,
        display_id="__use_combo__",
        embed=None,
        record=None,
        record_format=None,
        camera=None,
        _retry=False,
        _resume=False,
    ):
        if self._closing:  # tab closed during a retry delay
            return
        # A start that replaces this panel's own screen keeps its place.
        has_place = self._start_due or _retry or self._screen_wanted()
        self._start_due = False
        if _retry and self._retries_on_hold():
            # Out of sight since the attempt that failed (its tab was hidden
            # meanwhile): report that failure rather than retry unseen.
            self._give_up_scrcpy_start(self._retry_error, self._retry_count, hidden=True)
            return
        if not _retry:
            self._cancel_retry()
            self._retry_count = 0  # a fresh manual start
            self._no_picture_retried = False
        if display_id == "__use_combo__":
            display_id = self.cmb_display.currentData()
        # The camera is its own video source — it has no display id and scrcpy
        # disables control for it, so a plain separate window is the safe choice.
        if camera:
            display_id = None
            embed = False
        # One screen per display: another page that runs this display's
        # screen keeps it, and this start says where (no second scrcpy).
        screen = None if camera else screen_registry.screen_key(self.handler, display_id)
        holder = screen_registry.registry().holder(screen, exclude=self)
        if holder is not None:
            self.forget_pause()
            self._refresh_buttons()  # (gives back a place it may have kept)
            self._show_screen_elsewhere(screen, holder)
            return
        # The caller's own choice (None = "use the Options setting"). It is what
        # a queued or retried start repeats: the resolved option must not come
        # back as an explicit "separate window" request.
        embed_request = None if embed is None else bool(embed)
        # Settings → Screen renderer (or this panel's Options) may pick ADB
        # screencap frames instead of scrcpy for an in-tab screen.
        use_screencap = self._uses_screencap(embed_request, camera, record)
        if embed is None:
            embed = self._opt["embed"]
        elif embed:
            self._set_option("embed", True)

        requested = {
            "display_id": display_id,
            "embed": embed_request,
            "record": record,
            "record_format": record_format,
            "camera": camera,
        }
        if self._recording_save_blocks():
            return
        # scrcpy itself records, or is about to: the start that carries the
        # recording may still be queued below, where any other start would
        # take its place and leave Record on "Starting recording…" for good.
        if record is None and self._integrated_recording_blocks(
            "Stop the current recording before changing the screen mode."
        ):
            return
        if not has_place and not screen_limit.make_room(self):
            self._refuse_start(requested, _resume)
            return
        self.forget_pause()
        self._how_ended = ""
        if not has_place or self._place is None:
            self._place = screen_limit.next_place()
        # Starting is a replace operation. Queue exactly one requested launch,
        # cancel an in-flight launch, and wait for the previous process to close
        # before creating another. This removes the overlapping scrcpy processes
        # behind duplicate windows and duplicate recordings.
        if self._launch_pending:
            if not _retry:
                self._queued_start = requested
                self._cancel_launch = True
                self.status.show()
                self.status.setText("Switching screen mode…")
                self._refresh_buttons()
            return
        if self._stopping_mirror:
            # A retry must replay as a retry (_on_scrcpy_stop_done): replayed
            # as a fresh start it reset the retry count, so a scrcpy that the
            # startup watchdog kept killing was retried forever and its error
            # never shown.
            self._queued_start = dict(requested, _retry=True) if _retry else requested
            self.status.show()
            self.status.setText("Stopping the current display before restarting…")
            self._refresh_buttons()
            return
        if self._scrcpy is not None:
            self._queued_start = requested
            self.stop()
            return
        # This start goes ahead: the display is this panel's (registered as
        # soon as the panel is active, see _refresh_buttons) until it stops.
        self._screen_key = screen
        self._elsewhere_key = None
        if use_screencap:
            self._start_screencap(display_id, requested)
            return
        self._stop_screencap()  # a scrcpy start replaces the screencap view
        if self._scrcpy_needs_installing():
            self._install_scrcpy_then_start(requested)
            return

        # scrcpy as it is started by hand: its own video, renderer and audio
        # defaults.  Added only: the display the user picked (not the default
        # one), the device camera, a recording, what the user ticked (Settings:
        # stay awake, screen off; Options: software rendering, UHID keyboard),
        # the audio (see _apply_audio_options) and, below, the window flags
        # that find and place scrcpy's window.
        st = settings_mod.load()
        opts = ScrcpyOptions(
            stay_awake=bool(st.get("scrcpy_stay_awake", False)),
            turn_screen_off=bool(st.get("scrcpy_turn_screen_off", False)),
            record=record,
            record_format=record_format,
            display_id=_picked_display(display_id),
            video_source=("camera" if camera else None),
            camera_facing=(camera or None),
            render_driver=("software" if self._opt["soft"] else None),
            keyboard_mode=self._kb_mode(),
        )
        self._apply_audio_options(opts, allow_audio=self._start_allows_audio(requested))
        self._launch_opts = opts
        self._no_picture_asked = False
        self._dismiss_next_step()
        if camera:
            self.status.setText(f"Camera ({camera}) — live view")
        if opts.keyboard_mode == "uhid":
            self.log.emit(
                "[WARNING] keyboard = UHID (explicitly selected). Most "
                "IVI/head-unit kernels have NO uhid support — if typing "
                "does nothing, switch Options → Keyboard mode back to "
                "Standard (SDK), which is what plain scrcpy uses."
            )

        do_embed = embed and _IS_WIN
        if do_embed:
            # A per-launch nonce (as the recorder's title carries) makes the
            # title unique: a quick Stop/Start — or a new tile that reuses a
            # freed panel address — can never adopt the previous, dying window.
            opts.window_title = (
                f"nikshbridge-embed-{os.getpid()}-{id(self):x}-{_next_window_nonce()}"
            )
            opts.window_borderless = True
            if not record:
                self._lighten(opts)
            # Launch it OFF-SCREEN, not at (0,0). scrcpy renders its first frame
            # into this hidden window; we then adopt it into the container once it
            # has settled. That's what stops the mirror from flashing up as a
            # separate top-level window for a moment before it embeds.
            opts.window_x, opts.window_y = -32000, -32000
            # Embedded, scrcpy's SDL window never gets SDL keyboard focus (SDL
            # derives it from GetForegroundWindow, which is always our
            # top-level window), and SDL drops text events without it. The
            # default SDK keyboard sends digits and punctuation as text, so
            # send every key as a key event. UHID/AOA only use key events, and
            # scrcpy refuses the flag without an SDK keyboard (--keyboard=uhid,
            # or --no-control, which disables the keyboard).
            if opts.keyboard_mode in (None, "sdk") and not camera and not opts.no_control:
                extra = list(opts.extra_args or [])
                if not {"--raw-key-events", "--prefer-text"} & set(extra):
                    extra.append("--raw-key-events")
                opts.extra_args = extra
        else:
            # A readable, app-owned title gives a native window an independent
            # identity and lets the watchdog find it reliably.  It is distinct
            # from the embedded off-screen title above.
            name = (self.session_dict or {}).get("name") or "Android device"
            serial = getattr(self.handler, "serial", None) or "device"
            opts.window_title = f"NikShBridge — {name} — {serial} — Screen [{id(self):x}]"
        # the EXACT window title we can later find to confirm scrcpy really put a
        # window up (readiness) and, when embedding, to reparent it
        self._win_title = opts.window_title

        import tempfile

        self._retire_log()
        self._log_path = os.path.join(
            tempfile.gettempdir(),
            f"nikshbridge-scrcpy-{os.getpid()}-{id(self):x}-{time.monotonic_ns()}.log",
        )
        self._embed_on = do_embed
        self._separate_hwnd = None
        self._launch_spec = requested
        self._launch_pending = True
        self._cancel_launch = False
        self.status.setText("Launching scrcpy…")
        self._launch_thread = _MirrorLaunchThread(self.handler, opts, self._log_path)
        # Parked: the previous worker may still be returning when a queued start
        # replaces this reference.  Bound methods (not lambdas) are disconnected
        # by Qt if the panel is deleted before the result arrives.
        park_thread(self._launch_thread)
        self._launch_thread.done.connect(self._on_mirror_launched)
        self._launch_thread.fail.connect(self._on_mirror_launch_failed)
        self._launch_thread.start()
        self._refresh_buttons()

    def _lighten(self, opts) -> None:
        """Settings › ADB › Lighter video: the third and later embedded
        screens ask the device for a smaller picture, fewer times a second."""
        if not settings_mod.get("lighter_screens", True):
            return
        if screen_limit.started_before(self) < screen_limit.LIGHTER_FROM - 1:
            return
        size = _parse_display_size(self._selected_display_entry(opts.display_id).get("size"))
        if size is not None:
            opts.max_size = screen_limit.lighter_max_size(*size)
        elif (self._video_aspect and _picked_display((self._launch_spec or {}).get("display_id"))
                == opts.display_id):
            opts.max_size = screen_limit.lighter_max_size(self._video_aspect, 1.0, whole=False)
        opts.max_fps = screen_limit.LIGHTER_MAX_FPS
        if screen_limit.say_lighter_once():
            self.log.emit(
                "[INFO] from the third screen on, screens start with lighter video "
                f"(less resolution, never below {screen_limit.LIGHTER_SHORT_EDGE} lines, and "
                f"{opts.max_fps} frames a second); Settings › ADB turns that off")

    def _scrcpy_needs_installing(self) -> bool:
        """True when no scrcpy can be found and NikShBridge can download one.

        A path set on purpose that names no scrcpy (NIKSHBRIDGE_SCRCPY) is not
        replaced by a download: its error says what to correct."""
        if self._install_tried:
            return False  # already tried for this start: report what is wrong
        try:
            from .. import toolsdl
            from ..tools import find_scrcpy

            config = getattr(self.handler, "config", None)
            try:
                find_scrcpy(getattr(config, "scrcpy_path", None))
            except ADBNotFoundError as exc:
                return (
                    not getattr(exc, "configured", None)
                    and toolsdl.auto_fetch_enabled()
                    and toolsdl.scrcpy_download_supported()
                )
        except Exception:
            pass
        return False

    def _install_scrcpy_then_start(self, requested) -> None:
        """Download scrcpy, then start the screen that was asked for.

        The launch check normally installs scrcpy on its own, but it does so
        once, and only the log says when that failed (GitHub unreachable or
        rate-limiting) or the first Start came first.  Start used to end in
        "could not find scrcpy" until the tools were downloaded by hand."""
        from .. import toolsdl

        self._install_spec = requested
        self.status.show()
        self.status.setText("Installing scrcpy (only needed once)…")
        self.log.emit("[INFO] scrcpy isn't installed yet — installing it now…")
        self._refresh_buttons()
        if thread_running(self._install_thread):
            return  # the download under way serves this start too
        thread = _ScrcpyInstallThread(toolsdl.install_missing_scrcpy)
        self._install_thread = thread
        park_thread(thread)
        thread.progress.connect(self._on_scrcpy_install_progress)
        thread.done.connect(self._on_scrcpy_installed)
        thread.fail.connect(self._on_scrcpy_install_failed)
        thread.start()

    def _on_scrcpy_install_progress(self, percent) -> None:
        if self._install_spec is not None and not self._closing:
            self.status.setText(f"Installing scrcpy (only needed once)… {int(percent)}%")

    def _on_scrcpy_installed(self, path) -> None:
        spec, self._install_spec = self._install_spec, None
        if self._closing:
            return
        self.log.emit(f"[OK] scrcpy installed: {path}")
        if spec is None:  # Stop was pressed meanwhile
            self._refresh_buttons()
            return
        self.status.setText("")
        self.status.hide()
        self._install_tried = True
        try:
            self.start(**spec)
        finally:
            self._install_tried = False

    def _on_scrcpy_install_failed(self, message) -> None:
        spec, self._install_spec = self._install_spec, None
        if self._closing:
            return
        self._refresh_buttons()
        if spec is None:
            return
        text = (
            "scrcpy could not be installed. Check the internet connection and press "
            "Start again, or use Tools → Download and reinstall ADB and scrcpy."
        )
        self.status.show()
        self.status.setText(text)
        self.log.emit(f"[ERROR] {text} ({message})")
        self.screen_failed.emit(str(message))

    def _retire_log(self):
        """Queue the previous session's scrcpy log for deletion."""
        if self._log_path:
            _STALE_SCRCPY_LOGS.append(self._log_path)
            self._log_path = None
        _purge_scrcpy_logs()

    def _clear_cancelled_record_start(self):
        """Reset an integrated recording whose scrcpy launch was cancelled.

        A queued start may still carry the recording (Record pressed while a
        mirror was launching), so only a cancel with no such start waiting
        ends it.
        Without this the Record button stayed disabled on "Starting recording…".
        """
        if not self._rec_integrated_starting or (self._queued_start or {}).get("record"):
            return
        self._recording = False
        self._record_finalizing = False
        self._rec_integrated_starting = False
        self._rec_mode = None
        self._rec_restore_spec = None
        self.log.emit("[INFO] Recording start cancelled.")

    def _on_mirror_launched(self, sess, do_embed=None):
        if do_embed is None:
            do_embed = self._embed_on  # set by start() for this launch
        self._launch_pending = False
        if sess is None:
            self._on_mirror_launch_failed("No scrcpy session created")
            return
        if self._cancel_launch:
            self._cancel_launch = False
            self._clear_cancelled_record_start()
            self.status.setText("Closing the cancelled screen start…")
            self._stop_scrcpy_async(sess, self._win_title)
            self._refresh_buttons()
            return
        self._scrcpy = sess
        if self._rec_mode == "integrated" and self._recording:
            self._rec_integrated_starting = False
        self._start_t = time.time()
        self._became_ready = False  # set once it renders / embeds
        self._video_reported = False
        self._shape_stamp = None
        self._refresh_buttons()
        # watch for the scrcpy window being closed so the buttons reset
        self._mon = QTimer(self)
        self._mon.timeout.connect(self._check_alive)
        self._mon.start(self._poll_interval)
        if do_embed:
            self.status.setText("Starting mirror… embedding the scrcpy window.")
            self._embed_tries = 0
            self._win_first_seen = 0.0
            self._embed_timer = QTimer(self)
            self._embed_timer.timeout.connect(self._try_embed)
            self._embed_timer.start(200)
            self.log.emit("[OK] scrcpy launching (embedded)…")
        else:
            self.status.setText(
                "Mirroring in a separate window — click it and "
                "type / use the mouse directly (native scrcpy)."
            )
            self.log.emit(
                "[OK] scrcpy launched in a separate window — keyboard "
                "and mouse work DIRECTLY in that window, exactly like "
                "plain scrcpy"
            )
        if self._rec_mode == "integrated" and self._recording:
            disp = getattr(self, "_rec_display_id", None)
            disp_str = f" Display {disp}" if disp is not None else ""
            self._set_record_status(f"● Recording{disp_str} → {self._rec_path}")

    def _on_mirror_launch_failed(self, error):
        queued = getattr(self, "_queued_start", None)
        # (a closing panel cancelled its launch: never retry or report it)
        cancelled = self._cancel_launch or self._closing
        was_record_launch = bool((self._launch_spec or {}).get("record"))
        self._launch_pending = False
        self._cancel_launch = False
        if cancelled:
            self._clear_cancelled_record_start()
            self.status.setText("Screen start cancelled.")
            self._refresh_buttons()
            # The launch is over and left no window behind: an owner waiting
            # to destroy this panel (a removed display tile) can do so now.
            self.screen_stopped.emit()
            if queued:
                self._start_queued_after_cancel()
            return
        if was_record_launch and self._rec_mode == "integrated":
            self._record_failed(f"scrcpy recording could not start: {error}")
            return
        self._refresh_buttons()
        self._retry_or_show_scrcpy_failure(error)

    # markers that prove scrcpy actually brought up VIDEO (so a later exit is a
    # normal close, NOT a failed start). Deliberately NOT "Device:" / "New
    # display" — scrcpy prints those the instant it CONNECTS, before it opens a
    # decoder, so a connect-then-die failure used to look "started" and was left
    # alone (the "fake started" bug). Nor "Renderer:": scrcpy makes its renderer
    # before the first frame.  Only these lines mean a frame actually flowed.
    _HEALTHY = (
        "Texture",
        "Recording started",
        "Frame: ",
        "v4l2",
        "audio player",
    )
    # scrcpy has reached the device and is waiting for it to send a picture.
    # Such a start is not hung: a display that shows nothing new can take a
    # long time, and native scrcpy would simply wait.
    _CONNECTED = ("[server] INFO: Device:", "Renderer:")
    # Scrcpy itself is spawned immediately.  A first device-side server push
    # (especially after Android reboot) can legitimately take more than six
    # seconds, so do not kill a healthy launch before it can create its window.
    _STARTUP_TIMEOUT = 25.0
    _STARTUP_GRACE = 5.0  # a mirror that dies this fast = failed start
    _EMBED_SETTLE = 0.6  # let the window render its 1st frame before we adopt it

    def _scrcpy_window_up(self) -> bool:
        """True once scrcpy has actually put its window up — the readiness
        signal for BOTH embed and separate-window modes.  scrcpy's log says it
        too (see _HEALTHY, read while it runs); the window is the first sign,
        and the log is what covers a build whose window title can't be matched."""
        if self._child_hwnd is not None:
            return True
        if not _IS_WIN:
            # no cheap window probe off Windows — fall back to a time grace
            return (time.time() - getattr(self, "_start_t", 0)) > self._STARTUP_TIMEOUT
        title = getattr(self, "_win_title", None)
        if not title:
            return False
        try:
            hwnd = _find_window(title)
            if hwnd and not self._embed_on:
                self._separate_hwnd = hwnd
            # SDL's hidden placeholder window is not a started mirror yet.
            return _window_ready(hwnd)
        except Exception:
            return False

    def _report_video_size(self) -> None:
        """Say once what the device is really encoding: a screen that looks
        soft on a large display shows here whether scrcpy reduced its video
        (after the device's encoder refused the full size)."""
        found = _video_size_in_log(_read_log_tail(self._scrcpy, 4096))
        if not found:
            return
        self._video_reported = True
        self._no_picture_retried = False  # a picture came: a later start may retry again
        self.log.emit(f"[INFO] screen video: {found[0]}x{found[1]}")

    def _follow_video_shape(self) -> None:
        """Take the video's shape from scrcpy's newest "Texture" line.  The
        shape was learnt once, when the window was embedded: a device turned
        since then sends its picture the other way round, and zoom, Fill and
        the scroll bars went on with the old shape."""
        if self._scrcpy is None:
            return
        stamp = _log_stamp(self._scrcpy)
        if stamp is not None and stamp == self._shape_stamp:
            return  # (scrcpy has said nothing since)
        self._shape_stamp = stamp
        found = _video_size_in_log(_read_log_tail(self._scrcpy, 4096))
        if not found or not found[1]:
            return
        aspect = found[0] / found[1]
        if abs(aspect - (self._video_aspect or 0.0)) <= 0.01:
            return
        self._video_aspect = aspect
        self.display_shape_changed.emit()
        self._apply_zoom()

    # An embedded screen whose scrcpy reached the device but drew no picture
    # in this long is restarted once (see _no_picture_after_embed).
    _NO_PICTURE_S = 8.0

    def _picture_overdue(self) -> bool:
        """True when scrcpy's window is embedded and scrcpy reached the device,
        yet it named no picture size ("Texture") for _NO_PICTURE_S: a screen
        that stays black.  Its whole log is read once more first, so a size
        line pushed out of the short tail by later lines is found."""
        session = self._scrcpy
        if (session is None or not self._embed_on or not self._child_hwnd
                or self._rec_mode == "integrated" or self._no_picture_asked
                or time.time() - getattr(self, "_start_t", 0) < self._NO_PICTURE_S
                or not session.running):
            return False
        text = _read_log_tail(session)
        if "[server] INFO: Device:" not in text:
            return False  # (no readable log: nothing to go by)
        if _video_size_in_log(text):
            self._report_video_size()
            self._video_reported = True
            return False
        return True

    def _no_picture_after_embed(self) -> None:
        """The embedded screen stayed black (see _picture_overdue): keep
        scrcpy's log for a report and start it again, once.  A screen that
        still shows nothing after that is left running, said once."""
        self._no_picture_asked = True
        kept = keep_scrcpy_log(self._scrcpy, "no-picture")
        where = f" scrcpy's log: {kept}" if kept else ""
        if self.__dict__.get("_no_picture_retried"):
            self.log.emit(
                f"[WARNING] still no picture from the device after a restart; the screen "
                f"keeps waiting (Stop, then Start, to try again).{where}")
            return
        self._no_picture_retried = True
        self.log.emit(
            f"[WARNING] scrcpy is connected but drew no picture in {int(self._NO_PICTURE_S)} s; "
            f"starting it again once.{where}")
        session, self._scrcpy = self._scrcpy, None
        window_handle = self._release_viewer()
        self._stop_scrcpy_async(session, self._win_title, window_handle)
        self.status.show()
        self.status.setText("No picture yet — starting the screen again…")
        self._schedule_retry(300, self._retry_start)
        self._refresh_buttons()

    _HUNG_TEXT = "scrcpy stopped answering and was closed. Start shows the screen again."

    def _watch_child(self) -> None:
        """Have the embedded scrcpy ended when it stops answering: until then
        the mouse and the keyboard of the whole window wait for it."""
        scrcpy_watch.unwatch(self._watched)
        self._watched = scrcpy_watch.watch(
            self._scrcpy, self._child_hwnd, keep_log=lambda s: keep_scrcpy_log(s, "hung"),
            limit=scrcpy_watch.HUNG_RECORDING_S if self._rec_mode == "integrated" else None)

    def _unwatch_child(self) -> None:
        watched, self._watched = self._watched, None
        scrcpy_watch.unwatch(watched)

    def _on_scrcpy_hung(self, watched) -> None:
        """The embedded scrcpy stopped answering and scrcpy_watch has ended
        it.  Nothing starts again by itself: what hung it may still be there."""
        self._scrcpy = None
        self._release_viewer()
        self._how_ended = "hung"
        self._retry_count = 0
        text = self._HUNG_TEXT
        if self._recording and self._rec_mode == "integrated":
            text = f"{text} {self._recording_cut_short()}"
        self._refresh_buttons()
        self.status.show()
        self.status.setText(text)
        self.log.emit(f"[WARNING] {text}"
                      + (f" scrcpy's log: {watched.kept_log}" if watched.kept_log else ""))
        self.screen_stopped.emit()

    def _recording_cut_short(self) -> str:
        """The scrcpy that recorded is gone without finishing the file: leave
        the recording state and say what there is of it."""
        path = self._rec_path or ""
        self._rec_restore_spec = None
        self._rec_restore_after_finish = False
        self._reset_record_state()
        self._clear_record_status()
        written = self._recording_written(path)
        if not written:
            text = "The recording saved no data."
        elif _mp4_is_finalised(path):
            self._tell_record_stopped([path], why="hung")
            return f"The recording is saved: {path}"
        else:
            text = (f"The recording was cut short: what was written is kept in {path}, but "
                    "a player may not open it, as scrcpy could not finish the file.")
        self._rec_error = text
        self._tell_record_stopped([path] if written else [], text, "hung")
        return text

    def _on_device_gone(self, device) -> None:
        if not self._closing and screen_registry.device_key(self.handler) == device:
            self.device_gone()

    def device_gone(self) -> bool:
        """The device went away (a reboot, unplugged): end the scrcpy embedded
        here at once, on a worker.  Left to notice by itself it may hang
        first, and the window with it.  A recording is closed the way Stop
        recording does it, so that its file is finished; a separate scrcpy
        window, which holds nothing up, is left to itself.  True when a screen
        ended here."""
        if self._closing:
            return False
        text = "The device went away, and its screen was closed. Start shows it again."
        if self._paused_spec is not None:
            self.forget_pause()
            self.status.setText(text)
        coming = self._retry_pending or self._launch_pending or self._queued_start is not None
        if not coming and not (self._embed_on and self._scrcpy is not None):
            return False
        if self._recording and self._rec_mode == "integrated" and self._scrcpy is not None:
            self._stop_record(restore_view=False, why="device-gone")
            self._how_ended = "device-gone"
            return True
        if coming:
            self.stop()
        else:
            session, self._scrcpy = self._scrcpy, None
            window_handle = self._release_viewer()
            self._stop_scrcpy_async(session, self._win_title, window_handle, at_once=True)
            self._refresh_buttons()
        self._how_ended = "device-gone"
        self.status.show()
        self.status.setText(text)
        self.log.emit("[INFO] the device went away: its embedded screen was closed")
        return True

    def _check_alive(self):
        """Poll the scrcpy process. Readiness = its window is up (works for embed
        AND separate window). A launch that never shows a window within
        _STARTUP_TIMEOUT is hung/failed → killed and auto-retried. On exit, a
        never-ready start is a failure (retry, then show the real log); a
        ready→exit is a normal close."""
        if self._scrcpy is None:
            return
        watched = self._watched
        if watched is not None and watched.hung:
            if watched.ended:
                self._on_scrcpy_hung(watched)
            return
        self._take_back_keyboard()  # (only when scrcpy kept it, not answering)
        # readiness = the window is up (fast, while running) OR a video marker is
        # in the log (a fallback that lands at exit, when the buffered log flushes
        # — covers scrcpy builds whose window title we can't match).  Neither
        # probe runs once the session is ready, and only the log tail is read.
        # Focus is deliberately left alone here: moving it from a timer would
        # steal typing from wherever the user is working meanwhile.
        if not self._became_ready and (
            self._scrcpy_window_up()
            or any(m in _read_log_tail(self._scrcpy) for m in self._HEALTHY)
        ):
            self._became_ready = True
            self._dismiss_next_step()
            self.screen_ready.emit()
        if (self._rec_began is None and self._recording and self._rec_mode == "integrated"
                and (self._became_ready or self._recording_written(self._rec_path))):
            self._record_runs()  # (scrcpy records from the picture it shows first)
        if not self._video_reported:
            self._report_video_size()
            if self._picture_overdue():
                self._no_picture_after_embed()
                return
        if self._became_ready and self._child_hwnd:
            self._follow_video_shape()

        running = self._scrcpy.running
        ran_s = time.time() - getattr(self, "_start_t", 0)
        # startup watchdog: alive but no window yet = it hung (the first-launch
        # server-push race can leave scrcpy waiting forever) — kill it so the
        # retry path runs instead of the user staring at nothing.  Connected to
        # the device it is not hung, only waiting for a picture: it is left
        # running, and the user decides what happens next.
        waiting_for_picture = (
            running and not self._became_ready and ran_s > self._STARTUP_TIMEOUT
            and self._rec_mode != "integrated"
            and any(m in _read_log_tail(self._scrcpy, 4096) for m in self._CONNECTED)
        )
        if waiting_for_picture:
            if not self._no_picture_asked:
                self._no_picture_asked = True
                self.log.emit(
                    f"[WARNING] scrcpy is connected but no picture has arrived after "
                    f"{int(self._STARTUP_TIMEOUT)}s; it keeps waiting."
                )
                self.status.show()
                self.status.setText("scrcpy is connected and waiting for the first picture…")
                self._offer_next_step(self._scrcpy.read_log() or "", still_running=True)
            return
        if running and not self._became_ready and ran_s > self._STARTUP_TIMEOUT:
            if self._rec_mode == "integrated":
                action = "failing the recording start"
            elif self._retry_count >= self._RETRIES or self._retries_on_hold():
                action = "giving up"  # (_retry_or_show_scrcpy_failure says why)
            else:
                action = "retrying"
            kept = keep_scrcpy_log(self._scrcpy, "no-window")
            self.log.emit(
                f"[WARNING] scrcpy didn't show a window within "
                f"{int(self._STARTUP_TIMEOUT)}s — {action}."
                + (f" scrcpy's log: {kept}" if kept else "")
            )
            session, self._scrcpy = self._scrcpy, None
            err = (session.read_log() or "").strip()
            window_handle = self._release_viewer()
            self._stop_scrcpy_async(session, self._win_title, window_handle)
            if self._rec_mode == "integrated" and self._recording:
                self._record_failed(err or "scrcpy timed out before recording became ready")
            else:
                self._retry_or_show_scrcpy_failure(err or "scrcpy startup timed out")
            self._refresh_buttons()
            return
        if running:
            return
        if watched is not None and watched.hung:
            # scrcpy_watch ended it since the look at the top of this method
            if watched.ended:
                self._on_scrcpy_hung(watched)
            return

        err = (self._scrcpy.read_log() or "").strip()
        # A mirror that DIED within a few seconds of starting is a failed start,
        # even if it briefly showed a window — this is the "embedded, then ended
        # 2s later, then works on the 2nd try" case. An EMBEDDED borderless
        # window can only be closed via our Stop button (which sets _scrcpy=None
        # and never reaches here), so any quick unexpected exit is a crash to
        # retry. (A separate window the user can close whenever, so we respect
        # its ready state.)
        early_death = ran_s < self._STARTUP_GRACE
        ready = self._became_ready and not (self._embed_on and early_death)
        was_integrated_recording = self._rec_mode == "integrated" and self._recording
        ended, self._scrcpy = self._scrcpy, None
        self._release_viewer()
        self._refresh_buttons()
        self.status.show()

        if was_integrated_recording:
            if ready and self._rec_path and os.path.isfile(self._rec_path):
                self._record_finished([self._rec_path])
            else:
                detail = err or "scrcpy ended before the recording became ready"
                self._record_failed(detail)
            return

        if ready:
            self._retry_count = 0
            self._how_ended = "ended"
            self.status.setText("Screen ended. Click “▶ Start” to view it again.")
            # A screen that ended by itself (Stop never comes here): what scrcpy
            # said up to then is kept for a report, as its session log is
            # deleted when the next screen starts.
            kept = keep_scrcpy_log(ended, "ended")
            self.log.emit("[OK] mirror ended" + (f" (scrcpy's log: {kept})" if kept else ""))
            return

        self._retry_or_show_scrcpy_failure(err)

    # A failed start is tried once more with the very same command line (the
    # first start after adb's server came up can lose a race with it); then
    # scrcpy's own error is shown.  Nothing is changed for a retry.
    _RETRIES = 1

    def _retry_or_show_scrcpy_failure(self, error):
        """Recover immediate launch errors and early process exits uniformly:
        the same start once more, then scrcpy's error and what to do next.

        One exception: a device that gives no audio of the kind asked for
        (with --require-audio, a head unit's car playback, scrcpy ends): the
        screen starts again without audio, said once, and not counted."""
        tail = " ".join(str(error or "").splitlines()[-2:])[:200] or "no output from scrcpy"
        opts = self._launch_opts  # the options of the start that failed
        if opts is not None and not opts.no_audio and not self.__dict__.get("_audio_refused"):
            failure = scrcpy_failure(str(error or ""))
            if failure["kind"] in AUDIO_FAILURES:
                self._audio_refused = failure["error"] or "audio failed"
                self.log.emit(
                    f"[WARNING] scrcpy: no audio from this device ({self._audio_refused}); "
                    "starting the screen without audio")
                self.status.setText("Starting the screen without audio…")
                self._schedule_retry(300, self._retry_start)
                return
        tries = getattr(self, "_retry_count", 0)
        self._retry_error = error  # what a retry that is put on hold reports
        if tries < self._RETRIES and self._retries_on_hold():
            self._give_up_scrcpy_start(error, tries + 1, hidden=True)
            return
        if tries < self._RETRIES:
            self._retry_count = tries + 1
            self.log.emit(f"[WARNING] scrcpy didn't start ({tail}); trying once more…")
            self.status.setText("scrcpy is waiting for ADB — trying once more…")
            self._schedule_retry(900, self._retry_start)
            return
        self._give_up_scrcpy_start(error, tries + 1)

    def _retries_on_hold(self) -> bool:
        """True for a display tile the user can't see: its tab is hidden, or
        another display is maximized. Nothing restarts a display behind the
        user's back, so such a tile reports a failed start at once instead of
        retrying it; its Start (or Start all) tries again."""
        return bool(self._fixed_display) and not self.isVisible()

    def _give_up_scrcpy_start(self, error, attempts, hidden=False):
        """The last word on a failed scrcpy start: say so, emit screen_failed
        and offer scrcpy's log. *hidden*: retries were left out because the
        display could not be seen (_retries_on_hold)."""
        tail = " ".join(str(error or "").splitlines()[-2:])[:200] or "no output from scrcpy"
        attempts = max(1, int(attempts or 1))
        self._retry_count = 0
        self._how_ended = "failed"
        self.status.setText("Mirror couldn't start — see the log below.")
        self.log.emit(
            f"[ERROR] scrcpy could not start after {attempts} "
            f"attempt{'s' if attempts != 1 else ''}"
            + (" (not retried while this display is out of sight: press Start to try again)"
               if hidden else "")
            + ". Last output: " + tail
        )
        self._refresh_buttons()
        self.screen_failed.emit(tail)
        self._offer_next_step(
            str(error or "")
            or "(scrcpy exited immediately with no output. "
            "It likely couldn't reach the device, or couldn't "
            "open a video encoder for this display.)"
        )

    def _offer_next_step(self, err, *, still_running=False) -> None:
        """scrcpy is not showing the screen: ask what to do.  Nothing switches
        to ADB screencap or a separate window unless the user picks it here.

        A locked tile says so on its status line with links, since several
        failing displays would otherwise stack dialogs in front of a running
        start chain.  Elsewhere the dialog opens from the event loop, and
        without blocking: it goes by itself once the picture arrives."""
        if self._closing:
            return
        self._scrcpy_error = str(err or "")
        if self._fixed_display:
            self._tile_notice(
                ("This display is connected, but no picture has arrived yet. "
                 if still_running else "This display's screen couldn't start. ")
                + "<a href='#scrcpy-retry'>Try again</a> · "
                "<a href='#use-screencap'>Switch to ADB screencap</a> · "
                "<a href='#scrcpy-log'>Show log</a>"
            )
            return
        self._next_step_running = still_running
        # (a bound method: Qt drops the call if this panel is destroyed first)
        QTimer.singleShot(0, self._open_next_step)

    def _open_next_step(self) -> None:
        still_running = self._next_step_running
        if self._closing or (still_running and (self._became_ready or self._scrcpy is None)):
            return
        self._dismiss_next_step()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("scrcpy is not starting")
        if still_running:
            box.setText("scrcpy has connected, but the device has not sent a picture yet.")
            box.setInformativeText(
                "A display that shows nothing new can take a while. You can keep "
                "waiting, or show this display another way."
            )
            leave = "Keep waiting"
        else:
            tail = " ".join(self._scrcpy_error.splitlines()[-2:])[:300]
            box.setText("scrcpy could not start the screen on this display.")
            box.setInformativeText(tail)
            leave = "Close"
        again = box.addButton("Restart scrcpy" if still_running else "Try again",
                              QMessageBox.AcceptRole)
        screencap = box.addButton("Switch to ADB screencap", QMessageBox.ActionRole)
        separate = box.addButton("Open in a separate window", QMessageBox.ActionRole)
        log = box.addButton("Show log", QMessageBox.ActionRole)
        box.addButton(leave, QMessageBox.RejectRole)

        def chosen(button):
            if self._closing:
                return
            if button is again:
                self._start_again()
            elif button is screencap:
                self._switch_to_screencap()
            elif button is separate:
                self._popout_mirror()
            elif button is log:
                self._show_scrcpy_log(self._scrcpy_error)

        box.buttonClicked.connect(chosen)
        self._next_step_box = box
        box.open()

    def _dismiss_next_step(self) -> None:
        box, self._next_step_box = self._next_step_box, None
        if box is not None:
            try:
                box.done(0)
                box.deleteLater()
            except RuntimeError:
                pass

    def _start_again(self) -> None:
        """Start the same screen again, as the user's Options now say."""
        spec = dict(self._launch_spec or {})
        spec.pop("_retry", None)
        self.start(**spec)

    def _switch_to_screencap(self) -> None:
        """The user chose it: this panel shows its display with ADB screencap
        frames (Options → Renderer takes it back)."""
        spec = dict(self._launch_spec or {})
        self.log.emit("[INFO] switching this screen to ADB screencap, as you chose")
        self.set_screen_backend("screencap")
        self.start(display_id=spec.get("display_id", "__use_combo__"))

    def _show_scrcpy_log(self, err):
        """Offer scrcpy's full output so a failure (esp. over RDP / on an IVI)
        is diagnosable instead of a one-line 'failed'.

        A locked tile only says so on its status line, with a link to the log:
        several failing displays would otherwise stack modal dialogs in front
        of the tab's still-running start chain.  Everywhere else the dialog is
        opened from the event loop rather than here, because this is reached
        from the ``_check_alive`` timer slot and a modal ``exec_()`` inside a
        timer slot re-enters it.
        """
        if self._closing:
            return
        self._scrcpy_error = str(err or "")
        if self._fixed_display:
            self._tile_notice(
                "This display's screen couldn't start. "
                "<a href='#scrcpy-log'>Show log</a>"
            )
            return
        QTimer.singleShot(0, lambda text=self._scrcpy_error: self._open_scrcpy_log(text))

    def _on_status_link(self, href):
        """The status line's links: "Show log" (a locked tile's failure notice)
        and "Retry" (a screencap stream that stopped)."""
        if href == "#screencap-retry" and not self._closing:
            spec = dict(self._launch_spec or {})
            QTimer.singleShot(
                0, lambda: self.start(display_id=spec.get("display_id", "__use_combo__"))
            )
            return
        if href == "#scrcpy-log" and not self._closing:
            QTimer.singleShot(0, lambda: self._open_scrcpy_log(self._scrcpy_error))
        if href == "#scrcpy-retry" and not self._closing:
            QTimer.singleShot(0, self._start_again)
        if href == "#use-screencap" and not self._closing:
            QTimer.singleShot(0, self._switch_to_screencap)
        if href == "#screen-elsewhere" and not self._closing:
            self.show_screen_elsewhere()

    def _open_scrcpy_log(self, err):
        """The modal log window itself. Never call this from a timer slot that
        Qt is still dispatching — go through :meth:`_show_scrcpy_log`."""
        from PySide6.QtWidgets import QPlainTextEdit, QDialogButtonBox
        from PySide6.QtGui import QFont

        if self._closing:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("scrcpy couldn't start")
        dlg.resize(720, 460)
        v = QVBoxLayout(dlg)
        low = err.lower()
        is_remote = bool(
            getattr(self.handler, "config", None) and self.handler.config.adb_server_host
        )
        from ..scrcpy import TUNNEL_PORT, TUNNEL_PORT_LAST

        if is_remote:
            hint = (
                "Mirroring a device on a REMOTE adb server is the hard case: "
                "scrcpy has to stream video over the network, through a tunnel "
                f"ports (TCP {TUNNEL_PORT}-{TUNNEL_PORT_LAST}) on the remote PC.\n\n"
                "To make it work, on the REMOTE PC "
                f"({self.handler.config.adb_server_host}):\n"
                f"  1. Allow TCP {TUNNEL_PORT}-{TUNNEL_PORT_LAST} AND 5037 "
                "through its firewall.\n"
                "  2. Make sure its adb server was started shared "
                "(NikShBridge → Remote → “Start shared server on THIS PC”, or "
                "`nikshbridge adb serve`).\n\n"
                "MOST RELIABLE: run NikShBridge ON that PC (e.g. via RDP) and "
                "connect to the device locally (USB/Network) — then there's no "
                "network video tunnel at all. Mirroring a remote device's screen "
                "across the network is inherently fragile."
            )
        elif (
            "start-server" in low
            or "server connection" in low
            or "no host" in low
            or "could not start adb" in low
        ):
            hint = (
                "scrcpy couldn't reach the adb server. Try the Devices ▾ menu "
                "→ “Restart ADB server”, then mirror again. The exact command "
                "and server address are at the top of the log below."
            )
        else:
            hint = (
                "scrcpy's own words are below, with the exact command at the top. "
                "Try a separate window (Options → untick “Show screen inside this "
                "tab”) or another display; on a PC with no usable graphics (some "
                "Remote Desktop sessions), Options → Software rendering."
            )
        lab = QLabel(hint)
        lab.setWordWrap(True)
        v.addWidget(lab)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setFont(QFont("Consolas", 10))
        view.setPlainText(err or "(scrcpy produced no output)")
        v.addWidget(view, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        bb.accepted.connect(dlg.accept)
        v.addWidget(bb)
        dlg.exec()
        dlg.deleteLater()

    def _try_embed(self):
        self._embed_tries += 1
        if self._scrcpy is None or not self._scrcpy.running:
            self._stop_embed_timer()
            self.status.setText(
                "scrcpy exited before it could be embedded. "
                "Try “Open in window”. Over Remote "
                "Desktop, scrcpy may need a local GPU."
            )
            # The monitor owns process-exit classification and retry. Clearing
            # the session here used to strand a failed off-screen launch and
            # bypass the recovery path entirely.
            return
        # wait until the container has a real size before adopting the window,
        # otherwise the first resize snaps scrcpy to a tiny rectangle
        if self.container.width() < 80 or self.container.height() < 80:
            return
        try:
            hwnd = _find_window(self._win_title)
        except Exception:
            hwnd = None
        if hwnd:
            # Never adopt SDL's hidden placeholder: scrcpy only shows its window
            # once the renderer has a first frame, and re-parenting before that
            # made it exit ~2 s later (the "embedded then ended, works on the
            # 2nd try" bug — every cold adb start). After it is shown, wait a
            # short beat so the first frame is on screen, then adopt it.
            if not _window_ready(hwnd):
                return
            now = time.time()
            if self._win_first_seen == 0.0:
                self._win_first_seen = now
                return
            if now - self._win_first_seen < self._EMBED_SETTLE:
                return
            if not _answering(hwnd):
                # Adopting the window waits for scrcpy to answer: a busy or
                # stuck scrcpy is adopted on a later tick instead.
                return
            self._stop_embed_timer()
            aspect = _window_aspect(hwnd)
            if aspect and abs(aspect - (self._video_aspect or 0.0)) > 0.01:
                # scrcpy sized its window to the video: the real (rotated) shape
                self._video_aspect = aspect
                self.display_shape_changed.emit()
            try:
                host = self._ensure_video_host()
                self._place_video_host()
                parent_hwnd = int(host.winId())
                _reparent(hwnd, parent_hwnd, host.width(), host.height())
            except Exception as exc:
                # Embedding failed after an off-screen launch.  Pass the handle
                # explicitly (a half-attached child is no longer found by title)
                # and treat the session as a separate window from now on, so
                # _fit never moves a top-level window around.
                rescued = self._rescue_offscreen(hwnd)
                self._embed_on = False
                self._separate_hwnd = hwnd
                self._refresh_buttons()
                # never leave "embedding the scrcpy window…" on screen
                self.status.show()
                self.status.setText(
                    "Couldn't embed scrcpy — it's running in its own window instead."
                    if rescued
                    else "Couldn't embed scrcpy; use ■ Stop display, then ↗ Open separate window."
                )
                self.log.emit(
                    f"[WARNING] could not embed scrcpy: {exc} — "
                    + (
                        "showing it in its own window instead."
                        if rescued
                        else "it could not be moved on screen; use ■ Stop display, "
                        "then ↗ Open separate window."
                    )
                )
                return
            self._child_hwnd = hwnd
            self._embed_parent_hwnd = parent_hwnd
            self._watch_child()
            self._host_sync_timer.start()  # (not while another page shows)
            self._view_timer.start()
            self._still_paused = False
            self._still_timer.start()
            self.status.setText("")
            self.status.hide()
            self._refresh_buttons()
            self.log.emit(
                "[OK] scrcpy embedded — click the device screen, then type: "
                "your keys are sent to the device."
            )
            # scrcpy/SDL resizes its own window to the video frame after the
            # first frame — keep forcing it to fill the container for a few
            # seconds so it doesn't shrink back to a tiny window.
            self._fit_timer = QTimer(self)
            self._fit_timer.timeout.connect(self._fit)
            self._fit_timer.start(self._poll_interval)  # keeps it filling the whole session
            self._fit()
            return
        # A display can take long to send its first picture, and scrcpy shows
        # no window before that: keep looking for as long as it runs, more
        # slowly once the start is overdue.  The watchdog asks the user.
        if self._embed_tries > int((self._STARTUP_TIMEOUT + 2.0) / 0.2) and self._embed_timer:
            self._embed_timer.setInterval(1000)

    def _rescue_offscreen(self, hwnd=None):
        """We launch scrcpy off-screen so it can render its first frame before we
        embed it (no flash). If embedding then fails, the window would be stranded
        at (-32000,-32000) — invisible. Detach it, give it a normal frame and move
        it on-screen so it's usable as a plain scrcpy window."""
        if not _IS_WIN:
            return False
        try:
            hwnd = hwnd or self._child_hwnd or _find_window(self._win_title)
        except Exception:
            hwnd = None
        if not hwnd or not _answering(hwnd):
            return False  # (moving a window that does not answer waits with it)
        try:
            _ctypes, u = _win_api()
            u.SetParent(hwnd, None)  # back to a real top-level window
            if u.GetParent(hwnd):
                raise OSError("Windows kept scrcpy attached to the embed container")
            getter = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            setter = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
            style = getter(hwnd, _GWL_STYLE)
            # give it a title bar + resize frame (it was launched borderless) so
            # the user can move/resize/close it like any window
            style = (style | _WS_POPUP | _WS_CAPTION | _WS_THICKFRAME) & ~_WS_CHILD
            setter(hwnd, _GWL_STYLE, style)
            w = max(720, self.container.width() or 0)
            h = max(520, self.container.height() or 0)
            if not u.SetWindowPos(
                hwnd, None, 120, 90, w, h, _SWP_NOZORDER | _SWP_FRAMECHANGED
            ):
                raise OSError("Windows could not move scrcpy back on screen")
            u.ShowWindow(hwnd, 5)  # SW_SHOW
            try:
                u.SetForegroundWindow(hwnd)
            except Exception:
                pass
            rescued = True
        except Exception:
            rescued = False
        if rescued:
            # it's a normal separate window now: forget the embed handle and clear
            # the embed flag so a later close is a plain close (not a failed-embed
            # retry that would relaunch off-screen and loop)
            self._end_view_gestures()
            self._unwatch_child()
            self._child_hwnd = None
            self._embed_parent_hwnd = None
            self._separate_hwnd = hwnd
            self._embed_on = False
            self._refresh_buttons()
        return rescued

    def _fit(self):
        """Force the embedded scrcpy window to fill the container (scrcpy/SDL
        keeps resizing itself to the video frame, so we keep correcting it).
        Skips the call when the window ALREADY fills the container — the old
        unconditional MoveWindow every 500 ms made SDL re-handle a resize twice
        a second forever, a steady source of embedded-mirror stutter.

        Only the resize itself waits on scrcpy (reading the sizes does not), so
        a window that does not answer is left as it is and re-fitted on a later
        call once it answers again: a stuck scrcpy never freezes the UI here.
        """
        if not self._child_hwnd or self._out_of_sight:
            return  # (hidden: fitted when it shows again, see _sync_video_host)
        try:
            import ctypes
            from ctypes import wintypes

            self._place_video_host()
            _c, u = _win_api()
            target_rect = wintypes.RECT()
            host = self._video_host
            c_hwnd = int(host.winId()) if host is not None else None
            if c_hwnd and u.GetClientRect(c_hwnd, ctypes.byref(target_rect)):
                w = max(1, target_rect.right - target_rect.left)
                h = max(1, target_rect.bottom - target_rect.top)
            else:
                dpr = float(getattr(self, "devicePixelRatioF", lambda: 1.0)() or 1.0)
                w = max(1, int(round(self.container.width() * dpr)))
                h = max(1, int(round(self.container.height() * dpr)))

            x, y, w, h = _zoomed_rect(w, h, self._video_aspect, self._zoom, *self._pan)
            rect, origin = wintypes.RECT(), wintypes.RECT()
            if u.GetWindowRect(self._child_hwnd, ctypes.byref(rect)):
                curr_w = rect.right - rect.left
                curr_h = rect.bottom - rect.top
                placed = True
                if c_hwnd and u.GetWindowRect(c_hwnd, ctypes.byref(origin)):
                    placed = (abs(rect.left - origin.left - x) <= 1
                              and abs(rect.top - origin.top - y) <= 1)
                if placed and abs(curr_w - w) <= 1 and abs(curr_h - h) <= 1:
                    return  # already the right size, in the right place
            if not _answering(self._child_hwnd):
                return
            u.MoveWindow(self._child_hwnd, x, y, w, h, True)
        except Exception:
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_soon()

    def _stop_embed_timer(self):
        # Each launch creates fresh timers parented to the panel; delete them
        # so they don't accumulate for the life of the tab.
        for name in ("_embed_timer", "_fit_timer"):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
                timer.deleteLater()
                setattr(self, name, None)

    def _release_viewer(self):
        """Stop the embed/fit/monitor timers and forget the scrcpy window handles.

        Returns the handle to close: the embedded child or the separate window.
        """
        self._stop_embed_timer()
        self._unwatch_child()
        if self._mon is not None:
            self._mon.stop()
            self._mon.deleteLater()
            self._mon = None
        # scrcpy's window is closing (or already gone): give the keyboard back
        # to Qt while the child handle is still known.  One that does not
        # answer keeps it until it has been stopped (_on_scrcpy_stop_done).
        self._release_native_keyboard(if_lost=True)
        self._take_back_keyboard()
        self._keyboard_route = None
        self._host_sync_timer.stop()
        self._place_timer.stop()
        self._end_view_gestures()
        if self._video_host is not None:
            self._video_host.hide()  # (kept: scrcpy's window is still in it)
        handle = self._child_hwnd or self._separate_hwnd
        self._child_hwnd = None
        self._embed_parent_hwnd = None
        self._separate_hwnd = None
        self._dismiss_next_step()
        self._reset_zoom()
        return handle

    def _reset_zoom(self) -> None:
        self._zoom, self._pan = 1.0, [0.5, 0.5]
        self._sync_zoom_controls()

    def _retry_start(self, **overrides):
        """Retry the same requested screen mode, with optional safe overrides."""
        spec = dict(getattr(self, "_launch_spec", {}) or {})
        spec.update(overrides)
        spec["_retry"] = True
        self.start(**spec)

    def _schedule_retry(self, delay_ms, callback):
        """Schedule one cancellable retry without leaving a ghost start behind."""
        self._retry_generation += 1
        generation = self._retry_generation
        self._retry_pending = True
        self._refresh_buttons()

        def fire():
            if self._closing or generation != self._retry_generation:
                return
            self._retry_pending = False
            self._refresh_buttons()
            callback()

        QTimer.singleShot(delay_ms, fire)

    def _cancel_retry(self):
        self._retry_generation += 1
        self._retry_pending = False

    def _start_queued_after_cancel(self):
        spec = getattr(self, "_queued_start", None)
        self._queued_start = None
        self._start_due = bool(spec) and not self._closing
        if spec and not self._closing:
            QTimer.singleShot(0, lambda start_spec=spec: self.start(**start_spec))

    def _display_stopped_notice(self):
        """Report that stopping the viewer never asks the recorder to finish."""
        self.status.show()
        if self._recording and self._rec_mode == "integrated":
            return  # (the screen starts again, recording it: its own line follows)
        if self._recording:
            self._set_record_status(
                "Display stopped. Recording continues — click “■ Stop recording” to save."
            )
            self.log.emit("[INFO] display stopped; the recording continues")
        elif self._record_finalizing:
            self._set_record_status("Display stopped. Saving the finished recording to your PC…")
        else:
            self.status.setText(
                "Stopped. Choose Start screen or a viewing mode to continue."
            )

    def _stop_scrcpy_async(self, session, window_title=None, window_handle=None, at_once=False):
        """Release the viewer immediately; let its process exit in the
        background (*at_once*: end it there without asking it first)."""
        self._stopping_mirror = True
        worker = _MirrorStopThread(session, window_title, window_handle)
        worker.at_once = bool(at_once)
        self._mirror_stop_thread = worker
        park_thread(worker)  # also deletes it once finished
        worker.done.connect(self._on_scrcpy_stop_done)
        worker.start()

    def _on_scrcpy_stop_done(self, clean):
        self._stopping_mirror = False
        self._mirror_stop_thread = None
        # a scrcpy that did not answer kept the keyboard until it was ended
        self._take_back_keyboard()
        _purge_scrcpy_logs()
        if not clean:
            self.log.emit("[WARNING] scrcpy did not stop cleanly; its process was ended.")
        next_start = self._queued_start
        self._queued_start = None
        self._start_due = bool(next_start) and not self._closing
        self._refresh_buttons()
        # The window is gone: an owner that was waiting to destroy this panel's
        # container (a removed display tile) can do so now.
        self.screen_stopped.emit()
        if next_start and not self._closing:
            QTimer.singleShot(0, lambda spec=next_start: self.start(**spec))

    def stop(self):
        # the Stop button stops the scrcpy viewer; a device-side recording runs
        # independently.
        if self.is_active() or self.is_paused():
            self._how_ended = "stopped"
        self.forget_pause()
        self._start_due = False
        if self._install_spec is not None:
            # (the download itself goes on: the next Start will want it)
            self._install_spec = None
            self.status.setText("")
            self.status.hide()
            self._refresh_buttons()
            return
        if self._retry_pending:
            self._cancel_retry()
            self._refresh_buttons()
            self._display_stopped_notice()
            return
        if self._launch_pending:
            self._queued_start = None
            self._cancel_launch = True
            # (a recording that start was to carry goes with it, now: what is
            # asked for next is not held up by a recording nobody wants)
            self._clear_cancelled_record_start()
            self._refresh_buttons()
            self.status.show()
            self.status.setText("Cancelling screen start…")
            return
        if self._stopping_mirror and self._queued_start is not None:
            # A start waits for the previous session to finish closing (a
            # retry after the startup watchdog, or Start pressed meanwhile).
            # Stop (or the displays tab's Stop all) cancels it too, or the
            # screen would come back by itself once the old one is gone.
            self._queued_start = None
            self._clear_cancelled_record_start()
        if (
            self._rec_mode == "integrated"
            and self._recording
            and not self._rec_integrated_starting
        ):
            self._stop_record(restore_view=False)
            return
        window_handle = self._release_viewer()
        stopped_screencap = self._stop_screencap()
        if self._scrcpy is not None:
            session, self._scrcpy = self._scrcpy, None
            try:
                self._stop_scrcpy_async(session, self._win_title, window_handle)
            except Exception:
                pass
        self._refresh_buttons()
        self._display_stopped_notice()
        if stopped_screencap:
            self.screen_stopped.emit()  # nothing is left to wait for

    def _finalize_rec_async(self):
        """Request recording finalization without freezing a closing tab."""
        if not self._recording:
            return
        if self._rec_mode == "integrated":
            # scrcpy itself is recording: close it through the parked, clean
            # stop path (WM_CLOSE / Ctrl+Break, then a long wait).  The plain
            # viewer stop (5 s, then kill) truncated the MP4 when a tab was
            # closed mid-recording.
            self._stop_record(restore_view=False, why="closed")
            return
        self._recording, self._rec_why = False, "closed"
        if self._rec_stop is not None:
            self._rec_stop.set()

    def close_panel(self):
        if self._closing:
            return
        self._closing = True
        # (a closing panel holds no display: another page may start it now)
        screen_registry.registry().release(self)
        self._cancel_retry()
        self._queued_start = None
        # The launch thread deletes itself when it finishes, so its wrapper may
        # be stale here; an unguarded isRunning() would abort the whole close.
        launch_thread = getattr(self, "_launch_thread", None)
        if thread_running(launch_thread):
            launch_thread.cancel()
            self._cancel_launch = True
        if self._key_batcher is not None:
            self._key_batcher.stop()
        self._disconnect_focus_tracking()
        # Max view hid the main window's docks; a closed tab must give them back.
        self._suspend_max()
        self._max_hidden = []
        self._esc_restore.setEnabled(False)
        self._finalize_rec_async()
        close_jobs(self._still_jobs)
        # keep still-running worker threads alive past this widget's destruction
        park_thread(self._shot)

        # the screencap stream's adb process ends here, whatever stop() decides
        self._stop_screencap()
        self.stop()
        if self._owns_dispatcher:
            self._dispatcher.stop()
        for thread in self.shutdown_threads():
            park_thread(thread)
        self._retire_log()

    def shutdown_threads(self):
        """Return workers that must finish before the ADB handler is disconnected."""
        names = (
            "_dt",
            "_rec_wait",
            "_rec_thread",
            "_launch_thread",
            "_mirror_stop_thread",
        )
        threads = []
        for name in names:
            thread = getattr(self, name, None)
            if thread_running(thread) and thread not in threads:
                threads.append(thread)
        view = self._screencap
        for thread in (view.running_threads() if view is not None else []) + list(
            self._screencap_threads
        ):
            if thread_running(thread) and thread not in threads:
                threads.append(thread)
        if self._owns_dispatcher and self._dispatcher.isRunning():
            threads.append(self._dispatcher)
        return threads


# How often a closed tab that is kept for its screens is looked at again.
_RELEASE_POLL_MS = 250


def delete_when_released(widget, released=None) -> None:
    """Delete *widget* (a closed tab, or a display tile taken off its wall)
    once its screen panels are done with it.

    A stop worker leaves a scrcpy that does not answer attached to its
    panel's container until the process has been ended.  Destroying the
    container before that destroys scrcpy's window with it, which waits for
    the hung window: closing such a tab froze the whole of NikShBridge for as
    long as the stop took.  So the widget is only hidden until every panel
    in it reports :meth:`MirrorPanel.still_closing` false.  A recording that
    is still being saved keeps its panel as well: the panel reports the
    result, and the exit can find the recording to wait for it (see
    :func:`finish_recordings`).

    *released* is called once, just before the delete: an owner that lists
    what it keeps (DisplayWall) takes the widget off its list.
    """
    panels = widget.findChildren(MirrorPanel)

    def kept() -> bool:
        return any(panel.still_closing() for panel in widget.findChildren(MirrorPanel))

    for panel in panels:
        try:
            panel.close_panel()  # (closed already, unless the tab's own close failed)
        except Exception:
            pass
    if not kept():
        if released is not None:
            released()
        widget.deleteLater()
        return
    widget.hide()
    timer = QTimer(widget)

    def look_again():
        if not timer.isActive() or kept():
            return  # (released already, or still needed)
        timer.stop()
        if released is not None:
            released()
        widget.deleteLater()

    timer.timeout.connect(look_again)
    timer.start(_RELEASE_POLL_MS)
    for panel in panels:
        # a screen that has closed says so: no need to wait for the next look
        panel.screen_stopped.connect(look_again)


class _SavingDialog(QDialog):
    """On the way out: the recordings that are still being saved.

    :func:`finish_recordings` closes it once they are saved.  Only its button
    gives up the wait: Esc, or closing the dialog, must not throw a recording
    away.
    """

    def __init__(self, saves, parent=None):
        super().__init__(parent)
        self.saves = saves  # [(panel, path)], kept up to date by the caller
        self.skipped = False
        self.setWindowTitle("NikShBridge — saving the recording")
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlags(
            self.windowFlags() & ~Qt.WindowContextHelpButtonHint & ~Qt.WindowCloseButtonHint
        )
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        lay.addWidget(self.label)
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        lay.addWidget(bar)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_skip = QPushButton("Close without saving")
        self.btn_skip.setProperty("role", "danger")
        self.btn_skip.setAutoDefault(False)
        self.btn_skip.setToolTip("Close NikShBridge now; a recording that is not saved yet is lost")
        self.btn_skip.clicked.connect(self._skip)
        row.addWidget(self.btn_skip)
        lay.addLayout(row)
        self.setFocusPolicy(Qt.StrongFocus)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        # (not on the button: a stray Space must not throw the recording away)
        self.setFocus(Qt.OtherFocusReason)

    def refresh(self) -> None:
        """Name what is being saved, and how much of each file has arrived."""
        count = len(self.saves)
        lines = [
            "Saving the screen recording to your PC…"
            if count == 1
            else f"Saving {count} screen recordings to your PC…"
        ]
        for panel, path in self.saves:
            stamp = _file_stamp(path) if panel._recording_written(path) else None
            megabytes = stamp[0] // (1024 * 1024) if stamp else 0
            lines.append(f"{path}  ({megabytes} MB so far)" if megabytes else path)
        lines.append("")
        lines.append("NikShBridge closes as soon as it is saved.")
        self.label.setText("\n".join(lines))

    def _skip(self):
        self.skipped = True
        super().reject()

    def reject(self):
        """Esc and a close request: the wait goes on (see the class note)."""


def _recordings_being_saved(root) -> list:
    """``[(panel, path)]`` for the screen panels under *root* whose recording
    is still being stopped and saved (the panels of a closed tab that
    :func:`delete_when_released` keeps included)."""
    found = []
    for panel in root.findChildren(MirrorPanel):
        try:
            if panel.recording_threads():
                found.append((panel, panel._rec_path or ""))
        except RuntimeError:  # a panel being destroyed
            continue
    return found


_SAVE_POLL_MS = 100


def finish_recordings(window) -> bool:
    """Before NikShBridge exits: wait until every recording is saved.

    Closing the window used to go straight on to the exit.  The adb server
    was then stopped under the pull of a device recording, and the engine's
    exit clean-up removed the unfinished file (and the clip on the device);
    a scrcpy still writing its MP4 index got the exit's five seconds instead
    of the fifteen to twenty its own worker allows.  So this runs while the
    window, the device connections and the adb server are still there: a
    dialog names the files being saved until their workers have finished,
    each within its own limits (scrcpy's close timeout; a pull that makes no
    progress fails after the engine's stall limit).  Its button gives up the
    wait.  Returns False when it was used; a recording that turned out not
    to be saved is reported before the app goes.
    """
    for panel in window.findChildren(MirrorPanel):
        try:
            if panel._recording or panel.recording_threads():
                # (closed already, unless its tab's own close failed: a
                # recording nobody told to stop would be waited for without end)
                panel.close_panel()
        except Exception:
            pass
    saves = _recordings_being_saved(window)
    if not saves:
        return True
    if window.isMinimized():
        # a minimized window hides its dialogs with it: show what it waits for
        window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
    from .looks import dress

    dialog = dress(_SavingDialog(saves, window))
    timer = QTimer(dialog)

    def look():
        running = _recordings_being_saved(window)
        # (a recorder that had only just started is stopped by its own worker)
        saves.extend(save for save in running if save not in saves)
        if running:
            dialog.refresh()
        else:
            dialog.accept()

    timer.timeout.connect(look)
    timer.start(_SAVE_POLL_MS)
    started = time.monotonic()
    dialog.exec()
    timer.stop()
    dialog.deleteLater()
    if dialog.skipped:
        for panel, _path in saves:
            panel.abandon_recording()  # (not waited for again by a second close)
        _log.warning("closed without waiting for %d recording(s) to be saved", len(saves))
        return False
    lost = [(panel, path) for panel, path in saves if not panel._recording_written(path)]
    _log.info(
        "waited %.1f s for %d recording(s) on exit; %d not saved",
        time.monotonic() - started, len(saves), len(lost),
    )
    if lost:
        QMessageBox.warning(
            window,
            "Recording",
            "The screen recording was not saved:\n\n"
            + "\n".join(
                f"{path}" + (f"\n({panel._rec_error})" if panel._rec_error else "")
                for panel, path in lost
            ),
        )
    return True

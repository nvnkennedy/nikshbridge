"""NikShBridge as a guest of another application — whatever its UI toolkit.

    shellcentral-gui --embed <window handle> --control stdio

``--embed`` puts the whole NikShBridge GUI inside a native window of the host (an
HWND on Windows) and keeps it filling that window. ``--control stdio`` makes it
take commands and send events as JSON lines on stdin / stdout, so the host can
drive it from any language. The protocol is in EMBEDDING.md;
:mod:`shellcentral.embed_client` is a ready-made client for Python hosts.

Two processes sharing one window can freeze each other: a window change in here
(focus, activation) can need the host's UI thread to answer, while the host's UI
thread waits for an answer from here. So:

* every request is answered straight away; whatever touches the UI happens
  after the answer has gone (results that come later — ``run``,
  ``confirm_close`` — are answered when ready, by the same id);
* nothing here ever waits on the host; and the embedded window does not notify
  its parent of clicks (WS_EX_NOPARENTNOTIFY), which would be a synchronous
  call into the host's thread.

``--hosting owned`` goes further: NikShBridge's window is no child of the host's but
a window of its own, kept exactly over the given one and right above the host's
top-level window (:class:`OwnedWindow`). The two threads then share no input
queue, so a hang on either side leaves the other working.
"""

from __future__ import annotations

import base64
import hashlib
import inspect
import json
import math
import os
import queue
import re
import sys
import threading
import time
import traceback
import weakref

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from .. import __version__
from ..embed_client import keyboard_inside, move_keyboard
from . import embed as embed_mod
from . import labels as labels_mod
from . import qtutil
from . import theme as theme_mod
from .embed import INHERIT_THEME, EmbeddedSession, NikShBridgeWidget
from .main_window import unsaved_editor_count
from .options import PARTS

PROTOCOL = 1
_FOLLOW_MS = 50                 # how often the host's window size is checked
_BACKLOG = 5000                 # unsent messages before log events are dropped
_LATER = object()               # a command that answers by itself, later
_CHROME = tuple(p for p in PARTS if p != "home")
_QUIT_WAIT = 6.0                # s for remote ports to be released at the end
_MAX_WAIT = 60.0                # the most a host may ask for that
_MAX_RUN = 86400.0              # the longest timeout a `run` may have
_MAX_RECONNECT = 3600.0         # the longest delay and window of a `reconnect`
_MAX_PIXELS = 1_000_000         # beyond any screen: set_geometry's bound
_TWIN_SECONDS = 2.0             # the same open request again within this: the same session
_clock = time.monotonic
_MINIMUM_MS = 50                # a changed minimum size is told once the layout rests
# what this version has on top of protocol 1's first one (in `ready` and `ping`)
FEATURES = ("hosting", "frameless", "start_hints", "save_session", "saved_sessions",
            "rename_session", "ui", "min_size", "menus", "waiting_for_user",
            "confirm_close_detail", "closing", "crash_log", "focus_keep", "release_port",
            "toasts", "devices", "pages", "screens", "busy", "open_focus", "open_twin",
            "session_labels", "adb_pause", "session_title", "busy_commands", "busy_event",
            "reconnect", "device_commands", "hold_ssh", "reserve_ports", "watch_only", "asleep_hosts")
_BUSY_MS = 500                  # how often what runs in the sessions is compared
_PROGRESS = re.compile(r" \(\d+(\.\d+)? %\)$")   # a copy's progress: no session_busy of its own
_RUN_SHOWN = 60                 # the most of a `run`'s command a busy line shows
_END_LIMIT = 15.0               # s the way out may take on top of the host's wait
_SAVE_LIMIT = 600.0             # s a recording may take to be saved on top of that
_saving = threading.Event()      # ... while one is
_EXIT_STUCK = 70                # the exit code when it took longer
# what a host may still ask once NikShBridge has shut down; the rest is refused (it
# used to be answered ok, then silently dropped)
_AFTER_END = frozenset(("ping", "shutdown", "sessions", "current_session",
                        "saved_session_names", "saved_sessions", "current_theme",
                        "action_names", "window"))


class ProtocolError(Exception):
    """A request that cannot be served (answered with ``ok: false``)."""


class Refused(ProtocolError):
    """A session not opened (or a port not opened again) while the host holds it: ``hold_ssh``, ``reserve_ports``, ``watch_only``.
    The message is why, in the host's own words."""


def _refuse(session: dict) -> None:
    """Raise :class:`Refused` when the holds do not let *session* (a description) open now."""
    from .holds import HOLDS
    why = HOLDS.refusal(session)
    if why:
        raise Refused(f"not opened: {why}")


def _reason(value, name="reason") -> str:
    if not isinstance(value, str):
        raise ProtocolError(f"{name} must be a string, not {_shown(value)}")
    return value.strip()


def _shown(value) -> str:
    text = json.dumps(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _flag(name: str, value) -> bool:
    """A real JSON true / false. bool() turned "false" into True:
    "ignore_host_key": "false" would have accepted any host key."""
    if not isinstance(value, bool):
        raise ProtocolError(f"{name} must be true or false, not {_shown(value)}")
    return value


_WHOLE_TEXT = re.compile(r"\s*[+-]?\d+\s*\Z")
_NUMBER_TEXT = re.compile(r"\s*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s*\Z")


def _numeric(value, whole: bool = False):
    """*value* as a finite number, or None. A JSON number, or a string holding
    one: 2.0 took ``"port": "22"``, ``"baudrate": "115200"`` and ``"timeout":
    "30"`` (as Python and paramiko do), and hosts send them. Never ``true``,
    NaN or an infinity, nor "inf" / "nan" spelled out; *whole*: no fraction
    (22.0 is 22, 22.5 is refused)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        if not (_WHOLE_TEXT if whole else _NUMBER_TEXT).match(value):
            return None
        value = int(value) if whole else float(value)
    if isinstance(value, float):
        if not math.isfinite(value) or (whole and not value.is_integer()):
            return None
        return int(value) if whole else value
    return value if isinstance(value, int) else None


def _number(name: str, value, low: float, high: float, whole: bool = False):
    """A finite number from *low* to *high* (see :func:`_numeric`). JSON also
    brings Infinity, NaN and 1e999: a wait of Infinity overflowed the join and
    the process never ended."""
    number = _numeric(value, whole)
    if number is None or not low <= number <= high:
        kind = "a whole number" if whole else "a number"
        raise ProtocolError(f"{name} must be {kind} from {low:g} to {high:g}, "
                            f"not {_shown(value)}")
    return number


def _wait(value) -> float:
    """shutdown's ``wait``: seconds from 0 to 60, a longer one counting as 60 and
    a negative one as 0 (2.0 took any number). Refusing a long one made
    embed_client's close() kill the process after its timeout: remote COM ports
    stayed taken. Only what is no number at all is refused."""
    if value is None:
        return _QUIT_WAIT
    if isinstance(value, float) and math.isinf(value):
        number = value                   # 1e999: "a long time", i.e. the most
    else:
        number = _numeric(value)
    if number is None:
        raise ProtocolError(f"wait must be a number of seconds from 0 to "
                            f"{_MAX_WAIT:g} (more counts as {_MAX_WAIT:g}), "
                            f"not {_shown(value)}")
    return float(min(max(number, 0.0), _MAX_WAIT))


_OPEN_FLAGS = ("legacy_algorithms", "ignore_host_key")
_OPEN_PORTS = ("server_port", "port", "jump_port")
_OPEN_TEXT = ("serial", "server_host", "first_page", "host", "device", "username", "password", "domain", "key_file", "name",
              "jump_host", "jump_username", "jump_password", "jump_domain",
              "console", "link", "project", "hu")
# optional arguments for which null means "the default", as it did in 2.0
_OPEN_DEFAULTED = _OPEN_FLAGS + _OPEN_PORTS + ("server_port", "baudrate", "quick_commands")


def _open_args(options: dict) -> dict:
    """The arguments of an open request, checked by type (the opener checks the
    names) and in the form the opener takes: a whole number given as a string
    becomes that number, and null for an optional flag, port, baud rate or
    ``quick_commands`` leaves the default (2.0 took both)."""
    clean = {}
    for key, value in options.items():
        if value is None and key in _OPEN_DEFAULTED:
            continue
        if key in _OPEN_FLAGS:
            value = _flag(key, value)
        elif key in _OPEN_PORTS:
            value = _number(key, value, 1, 65535, whole=True)
        elif key == "baudrate":
            value = _number(key, value, 1, 100_000_000, whole=True)
        elif key == "quick_commands":
            if not isinstance(value, list) or not all(isinstance(c, str) for c in value):
                raise ProtocolError("quick_commands must be a list of strings")
        elif key in _OPEN_TEXT and value is not None and not isinstance(value, str):
            # (hosts log what is refused: a password given as a number stays out)
            raise ProtocolError(f"{key} must be a string" + (
                "" if "password" in key else f", not {_shown(value)}"))
        clean[key] = value
    return clean


# `device` on an ADB session (ADB Central's device calls for hosts): what each
# action needs, and what it may have besides
_DEVICE_ACTIONS = {
    "tap": (("x", "y"), ("display",)),
    "swipe": (("x1", "y1", "x2", "y2"), ("ms", "display")),
    "key": (("code",), ("long", "display")),
    "text": (("text",), ("display",)),
    "push": (("local", "remote"), ()),
    "pull": (("remote", "local"), ()),
    "install": (("apk",), ("replace", "downgrade", "grant")),
    "reboot": ((), ("mode",)),
    "screenshot": (("path",), ("display",)),
}
_REBOOT_MODES = ("recovery", "bootloader", "fastboot", "sideload")
_SWIPE_MS = 600_000             # the longest swipe (a finger held down): ten minutes
_KEYCODE = re.compile(r"KEYCODE_[A-Z0-9_]+\Z")


def _device_args(action, args: dict) -> dict:
    """The arguments of a `device` request, checked: the action is one there is, it
    has what it needs and nothing else, and each is of its kind (null for one it
    may have is its default)."""
    if not isinstance(action, str) or action not in _DEVICE_ACTIONS:
        raise ProtocolError(f"action must be one of {', '.join(_DEVICE_ACTIONS)}, not {_shown(action)}")
    needed, optional = _DEVICE_ACTIONS[action]
    other = sorted(set(args) - set(needed) - set(optional))
    if other:
        raise ProtocolError(f"device {action} takes no {', '.join(other)}")
    missing = [name for name in needed if args.get(name) is None]
    if missing:
        raise ProtocolError(f"device {action} needs {', '.join(missing)}")
    clean = {}
    for name, value in args.items():
        if value is None:
            continue
        if name in ("x", "y", "x1", "y1", "x2", "y2"):
            value = _number(name, value, 0, _MAX_PIXELS, whole=True)
        elif name == "ms":
            value = _number(name, value, 0, _SWIPE_MS, whole=True)
        elif name == "display":
            value = _number(name, value, 0, 2 ** 31, whole=True)
        elif name in ("long", "replace", "downgrade", "grant"):
            value = _flag(name, value)
        elif name == "code":
            value = _key_code(value)
        elif name == "mode":
            if value not in _REBOOT_MODES:
                raise ProtocolError(f"mode must be one of {', '.join(_REBOOT_MODES)} (or null: "
                                    f"the system), not {_shown(value)}")
        elif name in ("text", "remote"):
            if not isinstance(value, str) or not value:
                raise ProtocolError(f"{name} must be a string that is not empty, not {_shown(value)}")
        else:
            value = _local_path(name, value, action)
        clean[name] = value
    return clean


def _key_code(value):
    """A key for `device key`: a key code (66), a name the engine knows ("home",
    "back" ...) or Android's own (KEYCODE_ENTER)."""
    from ..adb.core import ADBHandler
    if isinstance(value, str) and (value in ADBHandler.KEYS or _KEYCODE.match(value)):
        return value
    number = _numeric(value, whole=True)
    if number is None or not 0 <= number <= 9999:
        raise ProtocolError(f"code must be a key code (a whole number), a name "
                            f"({', '.join(ADBHandler.KEYS)}) or KEYCODE_..., not {_shown(value)}")
    return number


def _local_path(name: str, value, action: str) -> str:
    """A file or folder on this PC for `device`: a full path (a relative one would
    be read from NikShBridge's own working folder, which the host does not know).
    What is copied or installed is there; the folder a pull goes to is."""
    if not isinstance(value, str) or not os.path.isabs(value):
        raise ProtocolError(f"{name} must be a full path on this PC, not {_shown(value)}")
    if action == "push" and not os.path.exists(value):
        raise ProtocolError(f"{name}: no file or folder {value}")
    if action == "install" and not os.path.isfile(value):
        raise ProtocolError(f"{name}: no file {value}")
    if action == "pull" and not os.path.isdir(value) and not os.path.isdir(os.path.dirname(value)):
        raise ProtocolError(f"{name}: no folder {os.path.dirname(value)} to put it in")
    return value


def _on_device(handler, action: str, args: dict, cancel=None) -> dict:
    """*action* on the device of *handler* (a worker thread's work), with checked
    *args*: what the answer says besides ``ok``. Raises what the engine raises,
    and ADBError when the device did not take a tap, a swipe, a key or text. A
    copy and an install count as work that runs (the `busy` command) while they do."""
    from ..adb.exceptions import ADBError
    display = args.get("display")
    if action in ("push", "pull", "install"):
        from ..adb.gui import busy
        source = args["apk"] if action == "install" else args["local" if action == "push" else "remote"]
        name = os.path.basename(source.rstrip("/\\")) or source

        def copy():
            if action == "install":
                return {"output": handler.install(
                    args["apk"], replace=args.get("replace", True), downgrade=args.get("downgrade", False),
                    grant_perms=args.get("grant", False), cancel=cancel, safe=False)}
            a, b = (args["local"], args["remote"]) if action == "push" else (args["remote"], args["local"])
            done = getattr(handler, action)(a, b, cancel=cancel, safe=False)
            return {"source": done.source, "dest": done.dest, "size_bytes": done.size_bytes,
                    "files": done.files, "duration": done.duration}
        kind = "install" if action == "install" else "transfer"
        return busy.while_running(kind, handler.serial, f"{action} {name}", copy)()
    if action == "screenshot":
        return {"path": handler.screenshot(args["path"], display_id=display, safe=False)}
    if action == "tap":
        took = handler.tap(args["x"], args["y"], display_id=display, safe=False)
    elif action == "swipe":
        more = {"ms": args["ms"]} if "ms" in args else {}
        took = handler.swipe(args["x1"], args["y1"], args["x2"], args["y2"], display_id=display,
                             safe=False, **more)
    elif action == "key":
        took = handler.keyevent(args["code"], longpress=args.get("long", False), display_id=display,
                                safe=False)
    else:
        took = handler.input_text(args["text"], display_id=display, safe=False)
    if not took:
        raise ADBError(f"{action}: the device did not take it")
    return {}


# --------------------------------------------------------------------------- #
# The native side: living inside someone else's window
# --------------------------------------------------------------------------- #
class _NoNative:
    """Platforms without the Win32 calls: Qt still reparents, the host sizes us."""
    follows = False

    def alive(self, handle):
        return True

    def client_size(self, handle):
        return None

    def keyboard_inside(self, own):
        return True

    def take_keyboard(self, own, host):
        pass

    def in_front(self, own, host):
        return False                     # (cannot tell: the keyboard stays where it is)

    def root(self, handle):
        return 0

    def raise_above(self, handle):
        pass

    def watch_foreground(self, callback):
        pass

    def foreground(self):
        return 0

    def is_above(self, upper, lower):
        return False

    def quiet_parent(self, own):
        pass

    def become_child(self, own):
        pass


class _Win32:
    follows = True
    _NO_MOVE_ORDER = 0x0004 | 0x0010 | 0x0200    # SWP_NOZORDER | NOACTIVATE | NOOWNERZORDER

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._ct = ctypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetClientRect.restype = wintypes.BOOL
        get = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        put = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        get.argtypes = [wintypes.HWND, ctypes.c_int]
        get.restype = ctypes.c_ssize_t
        put.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        put.restype = ctypes.c_ssize_t
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self._u, self._get, self._put = user32, get, put
        self._k = kernel32
        self._rect = wintypes.RECT
        self._point = wintypes.POINT
        self._dword = wintypes.DWORD
        handle, flag, whole = wintypes.HWND, wintypes.BOOL, ctypes.c_int
        for name, args, result in (
                ("GetAncestor", [handle, wintypes.UINT], handle),
                ("GetWindow", [handle, wintypes.UINT], handle),
                ("IsWindowVisible", [handle], flag),
                ("IsWindowEnabled", [handle], flag),
                ("EnableWindow", [handle, flag], flag),
                ("IsIconic", [handle], flag),
                ("GetWindowRect", [handle, ctypes.POINTER(wintypes.RECT)], flag),
                ("ClientToScreen", [handle, ctypes.POINTER(wintypes.POINT)], flag),
                ("SetWindowPos", [handle, handle, whole, whole, whole, whole,
                                  wintypes.UINT], flag),
                ("SetWindowRgn", [handle, ctypes.c_void_p, flag], whole),
                ("GetForegroundWindow", [], handle),
                ("SetForegroundWindow", [handle], flag),
                ("PostMessageW", [handle, wintypes.UINT, wintypes.WPARAM,
                                  wintypes.LPARAM], flag),
                ("SendNotifyMessageW", [handle, wintypes.UINT, wintypes.WPARAM,
                                        wintypes.LPARAM], flag),
                ("UnhookWinEvent", [ctypes.c_void_p], flag)):
            function = getattr(user32, name)
            function.argtypes, function.restype = args, result
        self._gdi = ctypes.WinDLL("gdi32")
        self._gdi.CreateRectRgn.argtypes = [whole] * 4
        self._gdi.CreateRectRgn.restype = ctypes.c_void_p
        self._hook = None                # (handles, the callback: kept alive)

    def alive(self, handle):
        return bool(self._u.IsWindow(handle))

    def client_size(self, handle):
        rect = self._rect()
        if not self._u.GetClientRect(handle, self._ct.byref(rect)):
            return None
        return rect.right - rect.left, rect.bottom - rect.top

    def keyboard_inside(self, own):
        return keyboard_inside(own)

    def take_keyboard(self, own, host):
        """From a thread of its own: SetFocus waits for the window that loses the
        keyboard, the host's, and this window's thread must never do that. The
        keyboard goes to the focus window of the foreground thread's input state,
        and SetFocus only works on windows that share the caller's: Windows
        joins the two for a cross-process parent and child, but not reliably (a
        click left the keys with the host), so that is asked for too."""
        move_keyboard(own, host)

    def in_front(self, own, host):
        """Whether the program in front is the host (or this one) and *own* is
        shown: a hidden window given the keyboard swallows what the user types."""
        front = self._u.GetForegroundWindow()
        if not front or not self.shown(own):
            return False
        return front in (self.root(own), own) or bool(host) and front == self.root(host)

    def become_child(self, own):
        """The style of a child window before it gets its parent, as Windows asks
        for: reparented as a pop-up (Qt changes the style after), it became the
        active window, and the host's field the user typed in lost the keyboard."""
        GWL_STYLE, WS_POPUP, WS_CHILD = -16, 0x80000000, 0x40000000
        self._put(own, GWL_STYLE, self._get(own, GWL_STYLE) & ~WS_POPUP | WS_CHILD)

    def quiet_parent(self, own):
        GWL_EXSTYLE, WS_EX_NOPARENTNOTIFY = -20, 0x00000004
        self._put(own, GWL_EXSTYLE, self._get(own, GWL_EXSTYLE) | WS_EX_NOPARENTNOTIFY)


    # ---- a window of its own over the host's (OwnedWindow) ----
    def root(self, handle):
        """The top-level window *handle* is in."""
        return self._u.GetAncestor(handle, 2) or 0           # GA_ROOT

    def owner(self, own):
        return self._u.GetWindow(own, 4) or 0                # GW_OWNER

    def raise_above(self, handle):
        """*handle* (a window of ours) to the top of the windows that are not
        topmost, without taking the keyboard or the front."""
        flags = 0x0001 | 0x0002 | 0x0010                     # NOSIZE | NOMOVE | NOACTIVATE
        self._u.SetWindowPos(handle, None, 0, 0, 0, 0, flags)    # (None: HWND_TOP)

    def is_above(self, upper, lower):
        """Whether top-level window *upper* is above *lower* in the z-order."""
        above, steps = lower, 0
        while above and steps < 2000:
            above = self._u.GetWindow(above, 3)              # GW_HWNDPREV
            if above == upper:
                return True
            steps += 1
        return False

    def watch_foreground(self, callback):
        """*callback(window)* each time a window of another program comes to the
        front (a message to this thread; that program is asked nothing)."""
        from ctypes import wintypes
        ct = self._ct
        kind = ct.WINFUNCTYPE(None, ct.c_void_p, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                              wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

        def heard(_hook, _event, window, what, _child, _thread, _time):
            if window and what == 0:                         # OBJID_WINDOW
                callback(int(window))
        function = kind(heard)
        hook = self._u.SetWinEventHook
        hook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, kind, wintypes.DWORD,
                         wintypes.DWORD, wintypes.DWORD]
        hook.restype = ct.c_void_p
        # EVENT_SYSTEM_FOREGROUND, all processes but this one (OUTOFCONTEXT | SKIPOWNPROCESS)
        self._foreground_hook = (hook(0x0003, 0x0003, None, function, 0, 0, 0x0002), function)

    def process(self, handle):
        pid = self._dword()
        self._u.GetWindowThreadProcessId(handle, self._ct.byref(pid))
        return pid.value

    def keep_above(self, own, root):
        """*own* right above *root* in the stack of windows, where a window that
        *root* owns would be: the host's dialogs and menus stay above both, other
        programs' windows above or below both. Nothing here waits for the host."""
        STAY = 0x0001 | 0x0002 | 0x0010 | 0x0200   # NOSIZE, NOMOVE, NOACTIVATE, NOOWNERZORDER
        above = self._u.GetWindow(root, 3)                   # GW_HWNDPREV
        while above and above != own and not self._u.IsWindowVisible(above):
            above = self._u.GetWindow(above, 3)
        TOPMOST = 0x00000008
        topmost = bool(self._get(root, -20) & TOPMOST)
        if topmost != bool(self._get(own, -20) & TOPMOST):   # HWND_TOPMOST, HWND_NOTOPMOST
            self._u.SetWindowPos(own, -1 if topmost else -2, 0, 0, 0, 0, STAY)
        elif above == own:
            return
        if above and self.foreground() == own \
                and self.process(above) not in (self.process(root), self.process(own)):
            # clicked where it stuck out from under another program's window: the
            # host comes up with it (asked for, not waited for: ASYNCWINDOWPOS)
            self._u.SetWindowPos(root, own, 0, 0, 0, 0, STAY | 0x4000)
            return
        self._u.SetWindowPos(own, self._u.GetWindow(root, 3), 0, 0, 0, 0, STAY)

    def part_input(self, own, other):
        """Keep the two threads' input queues apart. Windows joins them when a
        window gets an owner (or a parent) in another thread; a hang in one
        thread then stops the input of both."""
        theirs = self._u.GetWindowThreadProcessId(other, None)
        mine = self._k.GetCurrentThreadId()
        if theirs and theirs != mine:
            self._u.AttachThreadInput(mine, theirs, False)

    def shown(self, handle):
        """*handle* and everything it is in are visible, its window not minimized."""
        return bool(self._u.IsWindowVisible(handle)) and not self._u.IsIconic(self.root(handle))

    def client_rect(self, handle):
        """Its client area on the screen: ``(left, top, right, bottom)`` or None."""
        size, corner = self.client_size(handle), self._point(0, 0)
        if size is None or not self._u.ClientToScreen(handle, self._ct.byref(corner)):
            return None
        return corner.x, corner.y, corner.x + size[0], corner.y + size[1]

    def visible_rect(self, handle):
        """The part of its client area that the windows it is in leave visible."""
        area = self.client_rect(handle)
        root = self.root(handle)
        while area is not None and handle and handle != root:
            handle = self._u.GetAncestor(handle, 1)          # GA_PARENT
            around = self.client_rect(handle) if handle else None
            if around is None:
                return area
            area = (max(area[0], around[0]), max(area[1], around[1]),
                    min(area[2], around[2]), min(area[3], around[3]))
        return area

    def window_rect(self, own):
        rect = self._rect()
        if not self._u.GetWindowRect(own, self._ct.byref(rect)):
            return None
        return rect.left, rect.top, rect.right, rect.bottom

    def place(self, own, left, top, width, height):
        self._u.SetWindowPos(own, None, left, top, width, height, self._NO_MOVE_ORDER)

    def clip(self, own, rect):
        """Show only *rect* (its own coordinates) of the window; None: all of it."""
        region = self._gdi.CreateRectRgn(*rect) if rect is not None else None
        self._u.SetWindowRgn(own, region, True)              # (the system's from here on)

    def enabled(self, handle):
        return bool(self._u.IsWindowEnabled(handle))

    def enable(self, own, on):
        self._u.EnableWindow(own, on)

    def foreground(self):
        return self._u.GetForegroundWindow() or 0

    def bring_forward(self, own):
        self._u.SetForegroundWindow(own)

    def draw_title_active(self, root, active):
        """The host's title bar as that of the window being worked in, while the
        keyboard is in ours over it. Never waits for the host."""
        self._u.SendNotifyMessageW(root, 0x0086, 1 if active else 0, 0)   # WM_NCACTIVATE

    def ask_to_close(self, root):
        self._u.PostMessageW(root, 0x0112, 0xF060, 0)        # WM_SYSCOMMAND, SC_CLOSE

    def watch(self, handle, callback):
        """Call *callback* when a window of *handle*'s thread moved, showed, hid,
        or was minimized or restored (as a message to this thread; the host is
        not involved)."""
        from ctypes import wintypes
        ct = self._ct
        kind = ct.WINFUNCTYPE(None, ct.c_void_p, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                              wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

        def heard(_hook, _event, window, what, _child, _thread, _time):
            if window and what == 0:                         # OBJID_WINDOW (not the mouse)
                callback()
        function = kind(heard)
        hook = self._u.SetWinEventHook
        hook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, kind, wintypes.DWORD,
                         wintypes.DWORD, wintypes.DWORD]
        hook.restype = ct.c_void_p
        process = wintypes.DWORD()
        thread = self._u.GetWindowThreadProcessId(handle, ct.byref(process))
        handles = [hook(first, last, None, function, process, thread, 0)
                   for first, last in ((0x0003, 0x0003),     # in front
                                       (0x0016, 0x0017),     # minimize start, end
                                       (0x8002, 0x8004),     # show, hide, reorder
                                       (0x800B, 0x800B))]    # location change
        self._hook = (handles, function)

    def unwatch(self):
        """Also from inside the callback (the host's window has gone): the function
        stays, as Windows is still in it then."""
        if self._hook is not None:
            handles, function = self._hook
            self._hook = ([], function)
            for found in handles:
                if found:
                    self._u.UnhookWinEvent(found)


def _native():
    return _Win32() if os.name == "nt" else _NoNative()


def match_dpi_awareness(handle: int, qt_args: list) -> list:
    """Qt arguments that make this process as DPI-aware as the host's window.

    Windows translates coordinates between windows of different DPI awareness,
    and a child that does not match its parent ends up the wrong size (an
    unaware host — Tk, an old WinForms app — saw NikShBridge 25 % too big at 125 %
    scaling). Matching it puts both sides in the same coordinates; NikShBridge then
    renders exactly as the host does."""
    if os.name != "nt" or os.environ.get("QT_QPA_PLATFORM") or \
            any(a.startswith("-platform") for a in qt_args):
        return list(qt_args)            # someone chose the platform already
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32")
        user32.GetWindowDpiAwarenessContext.argtypes = [wintypes.HWND]
        user32.GetWindowDpiAwarenessContext.restype = ctypes.c_void_p
        user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
        context = user32.GetWindowDpiAwarenessContext(handle)
        awareness = user32.GetAwarenessFromDpiAwarenessContext(context) if context else -1
    except (OSError, AttributeError):   # before Windows 10 1607: Qt's default
        return list(qt_args)
    if awareness not in (0, 1, 2):      # unaware, system aware, per monitor
        return list(qt_args)
    return list(qt_args) + ["-platform", f"windows:dpiawareness={awareness}"]


class NativeParent(QObject):
    """Puts a top-level widget inside a native window of another process, keeps
    it filling that window (or where the host puts it), and gets it the keyboard
    when it is clicked."""

    gone = Signal()              # the host's window no longer exists
    hosting = "child"

    def __init__(self, widget: QWidget, handle: int):
        super().__init__(widget)
        self.widget = widget
        self.handle = handle
        self._native = _native()
        self.follow = self._native.follows
        self._manual = None          # (x, y, w, h) the host asked for, in pixels
        self._placed = None          # the geometry last applied
        self._gone = False
        self._foreign = QWindow.fromWinId(handle)
        widget.setWindowFlags(Qt.FramelessWindowHint)
        # appearing, it leaves the keyboard where the user has it
        widget.setAttribute(Qt.WA_ShowWithoutActivating, True)
        own = int(widget.winId())    # create the native window, then re-home it
        self._native.become_child(own)
        self._native.quiet_parent(own)
        widget.windowHandle().setParent(self._foreign)
        widget.windowHandle().installEventFilter(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._tick()
        widget.show()
        self._timer.start(_FOLLOW_MS)
        # a click on the host put our dialogs behind its window
        self._native.watch_foreground(self._host_in_front)

    def _open_dialogs(self):
        """Our visible dialogs (not our window in the host)."""
        found = []
        for widget in QApplication.topLevelWidgets():
            try:
                if (widget is not self.widget and widget.isVisible()
                        and (widget.windowFlags() & Qt.WindowType_Mask) == Qt.Dialog):
                    found.append(int(widget.winId()))
            except RuntimeError:         # (a window being deleted)
                continue
        return found

    def _keep_dialogs_above(self):
        """A click on the host's window while it was already the one in front
        moves it up with no event of its own: while the host (or we) is in front,
        an open dialog of ours that it covers goes above it again."""
        dialogs = self._open_dialogs()
        if not dialogs:
            return
        host_root = self._native.root(self.handle)
        front = self._native.foreground()
        if not host_root or (self._native.root(front) != host_root and front not in dialogs):
            return
        for dialog in dialogs:
            if self._native.is_above(host_root, dialog):
                self._native.raise_above(dialog)

    def _host_in_front(self, front):
        """The host's window came to the front: our open dialogs go above it again
        (without the keyboard), as a dialog of the host's own would stay. Owning
        them from the host's window did not keep them there, and makes the host
        wait for this program when it comes to the front."""
        if self._gone or not front:
            return
        host_root = self._native.root(self.handle)
        if not host_root or self._native.root(front) != host_root:
            return
        for dialog in self._open_dialogs():
            self._native.raise_above(dialog)

    @property
    def own(self) -> int:
        return int(self.widget.winId())

    def _scale(self):
        return self.widget.devicePixelRatioF() or 1.0

    def _tick(self):
        if self._gone:
            return
        if not self._native.alive(self.handle):
            self._gone = True
            self._timer.stop()
            self.gone.emit()
            return
        self._keep_dialogs_above()
        if self._manual is not None:
            x, y, width, height = self._manual
        elif self.follow:
            size = self._native.client_size(self.handle)
            if size is None:
                return
            x, y, (width, height) = 0, 0, size
        else:
            return
        dpr = self._scale()
        want = (round(x / dpr), round(y / dpr), max(1, round(width / dpr)),
                max(1, round(height / dpr)))
        # only when the target moved: re-applying whenever Qt's idea differs
        # would fight the system for ever if it ever adjusted the result
        if want != self._placed:
            self._placed = want
            self.widget.setGeometry(*want)

    def set_geometry(self, x, y, width, height):
        """Stop filling the host's window; sit at this rectangle (pixels, relative
        to the host window's client area) until fill_parent()."""
        self._manual = (int(x), int(y), int(width), int(height))
        self._tick()

    def fill_parent(self):
        self._manual = None
        self.follow = self._native.follows
        self._tick()

    def take_keyboard(self):
        self._native.take_keyboard(self.own, self.handle)

    def may_take_keyboard(self):
        return self._native.in_front(self.own, self.handle)

    def eventFilter(self, obj, event):
        # A click in a child window does not move the keyboard to it by itself.
        if event.type() == QEvent.MouseButtonPress and \
                not self._native.keyboard_inside(self.own):
            self.take_keyboard()
        return False

    def set_visible(self, visible):
        self.widget.setVisible(visible)

    def put_away(self):
        """Out of sight for the end. Not hidden: Windows would hand the keyboard
        to the host's window then, and wait until the host took it, which one
        that waits for this process to end never does."""
        self._timer.stop()
        self.widget.move(-self.widget.width() - 10, 0)


class OwnedWindow(QObject):
    """``--hosting owned``: a frameless window of NikShBridge's own, kept exactly over
    the host's window *handle* and right above its top-level window.

    To the user it is the same as a child window: it moves, resizes, hides and
    minimizes with the host, has no taskbar button, and is cut off where the
    host's windows around it end. Underneath, nothing is shared, so either
    program can hang while the other goes on. It behaves as a window the host's
    owns but is not one to Windows, on purpose: an owner's thread waits for the
    windows it owns whenever it comes to the front, so a click on the host froze
    it for as long as NikShBridge hung (measured), and Windows joins the two input
    queues as for a child. Nothing here sends the host a message it would wait
    for either.

    The host's window is followed by its system events (moves while it is
    dragged), with a timer behind them for what has no event of its own."""

    gone = Signal()              # the host's window no longer exists
    hosting = "owned"
    _TRIES = 5                   # placing again what came out elsewhere, per place

    def __init__(self, widget: QWidget, handle: int):
        super().__init__(widget)
        self.widget = widget
        self.handle = handle
        self._native = _native()
        self.follow = True
        self._manual = None          # (x, y, w, h) the host asked for, in pixels
        self._wanted = True          # set_visible()
        self._root = 0
        self._placed, self._tries = None, 0
        self._clip = None
        self._disabled = False       # by us, as the host's window is
        self._gone = self._busy = False
        widget.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
        widget.setAttribute(Qt.WA_ShowWithoutActivating, True)
        size = self._native.client_size(handle) or (1, 1)
        scale = widget.devicePixelRatioF() or 1.0
        widget.resize(max(1, round(size[0] / scale)), max(1, round(size[1] / scale)))
        self._own = int(widget.winId())
        widget.installEventFilter(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._tick()
        self._native.watch(handle, self._tick)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self._timer.start(_FOLLOW_MS)

    @property
    def own(self) -> int:
        return self._own

    def _tick(self):
        if self._gone or self._busy:     # (placing it runs events of its own)
            return
        self._busy = True
        try:
            self._follow_host()
        finally:
            self._busy = False

    def _follow_host(self):
        native, own = self._native, self._own
        if not native.alive(self.handle) or not native.alive(own):
            self.stop()
            self.gone.emit()
            return
        self._root = native.root(self.handle)
        area = self._area()
        shown = self._wanted and area is not None and native.shown(self.handle)
        if shown:
            self._place(*area)
        if shown != self.widget.isVisible():
            self.widget.setVisible(shown)
            if shown:
                self._placed = None      # (Qt may have sized it, showing it)
                self._place(*area)
        if shown:
            native.keep_above(own, self._root)
        self._follow_enabled()

    def _area(self):
        """``(the rectangle to fill, the part of it that may show)`` on the screen;
        None when nothing of it would show."""
        slot, seen = self._native.client_rect(self.handle), self._native.visible_rect(self.handle)
        if slot is None or seen is None:
            return None
        left, top, right, bottom = slot
        if self._manual is not None:
            x, y, width, height = self._manual
            left, top = left + x, top + y
            right, bottom = left + width, top + height
            seen = (max(seen[0], left), max(seen[1], top),
                    min(seen[2], right), min(seen[3], bottom))
        if seen[0] >= seen[2] or seen[1] >= seen[3]:
            return None
        return (left, top, right, bottom), seen

    def _place(self, rect, seen):
        """Over *rect*, never smaller than the layout's minimum (as a child
        window is), showing the part *seen* of it."""
        left, top, right, bottom = rect
        least = self.widget.minimumSize().expandedTo(self.widget.minimumSizeHint())
        scale = self.widget.devicePixelRatioF() or 1.0
        width = max(right - left, math.ceil(round(least.width() * scale, 6)))
        height = max(bottom - top, math.ceil(round(least.height() * scale, 6)))
        want = (left, top, left + width, top + height)
        if want != self._placed:
            self._placed, self._tries = want, 0
        # moving to a screen with another scale, Windows and Qt resize it once
        # more: put it back, but do not fight for ever
        if self._native.window_rect(self._own) != want and self._tries < self._TRIES:
            self._tries += 1
            self._native.place(self._own, left, top, width, height)
        clip = None if seen == want else (seen[0] - left, seen[1] - top,
                                          seen[2] - left, seen[3] - top)
        if clip != self._clip:
            self._clip = clip
            self._native.clip(self._own, clip)

    def _follow_enabled(self):
        """A dialog of the host's that blocks its window blocks this one too: a
        click here would otherwise bring this window in front of the dialog.
        (While a dialog of our own is up, Qt does the blocking.)"""
        off = not self._native.enabled(self._root)
        if off == self._disabled or QApplication.activeModalWidget() is not None:
            return
        self._disabled = off
        self._native.enable(self._own, not off)

    # ---- as NativeParent ----
    def set_geometry(self, x, y, width, height):
        self._manual = (int(x), int(y), int(width), int(height))
        self._tick()

    def fill_parent(self):
        self._manual = None
        self._tick()

    def set_visible(self, visible):
        self._wanted = bool(visible)
        self._tick()

    def take_keyboard(self):
        """Only while the host is the program in front (the system sees to it, if
        the host allowed it: see EMBEDDING.md, `focus`)."""
        self._native.bring_forward(self._own)
        self.widget.activateWindow()

    def may_take_keyboard(self):
        return (self._wanted and self._native.shown(self.handle)
                and self._native.in_front(self._own, self.handle))

    def stop(self):
        """Follow the host no more, also for an event that is on its way already."""
        self._gone = True
        self._timer.stop()
        self._native.unwatch()

    def close_the_host(self) -> bool:
        """Alt+F4 with the keyboard in here means the window the user sees: the
        host's. False when it was no key (our window is not the one in front)."""
        if self._gone or self._native.foreground() != self._own:
            return False
        self._native.ask_to_close(self._root)
        return True

    def eventFilter(self, obj, event):
        if event.type() == QEvent.WindowActivate:
            self._native.draw_title_active(self._root, True)
        elif event.type() == QEvent.WindowDeactivate:
            QTimer.singleShot(0, self._title_follows)
        return False

    def _title_follows(self):
        """The keyboard left: for the host (which draws its own title bar), a
        dialog of ours, or another program."""
        if not self._gone and self._native.foreground() != self._root \
                and QApplication.activeWindow() is None:
            self._native.draw_title_active(self._root, False)


class FramelessWindow(QObject):
    """``--frameless``: a window without frame or taskbar button that the host
    places, shows and, if it likes, makes a window that its own one owns. It is
    hidden until the host shows it."""

    gone = Signal()              # its native window was destroyed under it
    hosting = "frameless"
    handle = None
    follow = False
    _manual = None

    def __init__(self, widget: QWidget):
        super().__init__(widget)
        self.widget = widget
        self._native = _native()
        widget.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
        widget.setAttribute(Qt.WA_ShowWithoutActivating, True)
        widget.resize(1200, 780)
        self._own = int(widget.winId())
        self._owner = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        if self._native.follows:
            self._timer.start(_FOLLOW_MS)

    def _tick(self):
        if not self._native.alive(self._own):    # (a window goes with its owner)
            self._timer.stop()
            self.gone.emit()
            return
        owner = self._native.owner(self._own)
        if owner != self._owner:         # the host took it: the input stays apart
            self._owner = owner
            if owner:
                self._native.part_input(self._own, owner)

    def set_geometry(self, x, y, width, height):
        """Device pixels on the screen."""
        if self._native.follows:
            self._native.place(self._own, int(x), int(y), max(1, int(width)),
                               max(1, int(height)))
        else:
            scale = self.widget.devicePixelRatioF() or 1.0
            self.widget.setGeometry(*(round(v / scale) for v in (x, y, width, height)))

    def set_visible(self, visible):
        self.widget.setVisible(visible)

    def take_keyboard(self):
        self.widget.activateWindow()

    def may_take_keyboard(self):
        return self._native.in_front(self._own, self._owner)


# --------------------------------------------------------------------------- #
# The control channel: JSON lines on stdin / stdout
# --------------------------------------------------------------------------- #
def _std_stream(fd, mode):
    """A binary stream on the inherited stdin / stdout. A windowed exe starts
    with sys.stdin / sys.stdout set to None even when its parent passed pipes,
    so fall back to the OS handles."""
    try:
        os.fstat(fd)
        return os.fdopen(os.dup(fd), mode)
    except OSError:
        if os.name != "nt":
            raise
    import ctypes
    import msvcrt
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    handle = kernel32.GetStdHandle(-10 if fd == 0 else -11)
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise OSError(f"no standard {'input' if fd == 0 else 'output'} to talk on")
    flags = (os.O_RDONLY if fd == 0 else os.O_WRONLY) | getattr(os, "O_BINARY", 0)
    return os.fdopen(msvcrt.open_osfhandle(handle, flags), mode)


def claim_stdio():
    """The protocol's streams. Standard output is then pointed at standard error
    (or nowhere), so a stray print() — ours or a library's — can never corrupt
    the channel."""
    proto_in = _std_stream(0, "rb")
    proto_out = _std_stream(1, "wb")
    try:
        os.dup2(sys.stderr.fileno(), 1)
    except Exception:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, 1)
            os.close(devnull)
        except OSError:
            pass
    sys.stdout = sys.stderr if sys.stderr is not None else open(os.devnull, "w")
    return proto_in, proto_out


def end_process(widget: NikShBridgeWidget, wait: float = _QUIT_WAIT) -> None:
    """Close every session, give remote ports *wait* seconds to be released, and
    quit. Quitting then adds no wait of its own: it used to block another 6 s
    after the host's own wait, with the window unpainted."""
    native, ties = getattr(widget, "native", None), getattr(widget, "ties", None)
    if ties is not None:
        ties.close()                 # (the way out takes its time, and is no hang)
    try:
        if isinstance(native, NativeParent):
            native.put_away()        # (hiding it could wait for the host)
        else:
            if isinstance(native, OwnedWindow):
                native.stop()        # (it would show the window again)
            widget.hide()            # not a frozen, unpainted window while it waits
    except RuntimeError:
        pass
    window = getattr(widget, "_win", None)
    widget.shutdown(wait=wait)
    if window is not None and "nikshbridge.adb.gui.session" in sys.modules:
        from ..adb.gui.session import finish
        _saving.set()
        try:
            finish(window)           # recordings on their way to this PC, and adb's server if the settings say so
        except RuntimeError:         # (the host has deleted the window)
            pass
        finally:
            _saving.clear()
    _saving.set()
    try:
        qtutil.wait_for_work()
    finally:
        _saving.clear()
    embed_mod._quit_wait_done()
    if isinstance(native, NativeParent):
        QApplication.exit(0)         # (quit() closes every window first: see put_away)
    else:
        QApplication.quit()


def _end_for_sure(after: float, unless=lambda: False) -> None:
    """End this process in *after* seconds, if it has not ended by then (or *unless*
    says that something else sees to it): nothing a stuck thread or a host that
    does not answer does leaves it behind."""
    def end():
        limit = time.monotonic() + _SAVE_LIMIT
        while _saving.is_set() and time.monotonic() < limit:     # (a recording on its way to this PC, which has limits of its own)
            time.sleep(0.5)
        unless() or qtutil.end_now(_EXIT_STUCK)
    timer = threading.Timer(after, end)
    timer.daemon = True
    timer.start()


def _plain(text: str) -> str:
    """An action's text without the marks of a menu: "&File", "Edit…"."""
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&").rstrip("….").strip()


def _how(focus, twin) -> tuple:
    """An open request's own flags: the keyboard to the new session (default), and
    a second session even while the same request's first still connects."""
    return _flag("focus", focus), _flag("twin", twin)


def _request_key(opener, args, kwargs) -> tuple:
    """What makes two open requests the same one: the opener and its arguments
    (a password only as its hash: another password is another request)."""
    def frozen(name, value):
        if "password" in name and isinstance(value, str):
            return hashlib.sha256(value.encode("utf-8")).hexdigest()
        return tuple(value) if isinstance(value, list) else value
    return (getattr(opener, "__name__", repr(opener)), tuple(frozen("", a) for a in args),
            tuple(sorted((k, frozen(k, v)) for k, v in kwargs.items())))


class _Opening:
    """The id announced for the next session that opens while this is the
    innermost request running: an open request's own id, or None (a fresh id)."""
    __slots__ = ("sid",)

    def __init__(self, sid):
        self.sid = sid


class _Queued:
    """UI work queued for an answered request, and what answers for it if
    NikShBridge ends first (``on_skip``, or None when nothing is owed)."""
    __slots__ = ("on_skip",)

    def __init__(self, on_skip):
        self.on_skip = on_skip


class ControlBridge(QObject):
    """Serves one host over a pair of byte streams (one JSON object per line)."""

    ends_process = False         # run_hosted: this bridge's end is the process's
    _line = Signal(bytes)        # from the reader thread
    host_gone = Signal()         # the host closed its end (or went away)

    def __init__(self, widget: NikShBridgeWidget, out, native: NativeParent = None):
        super().__init__()
        self.widget = widget
        self.native = native
        self._out = out
        # Written by a thread of its own: a host that stops reading must not
        # freeze this process's UI on a full pipe. Log lines are dropped first.
        self._outbox: queue.Queue = queue.Queue()
        self._writer = threading.Thread(target=self._write_loop, name="nikshbridge-out",
                                        daemon=True)
        self._writer.start()
        self._broken = False
        self._finished = False
        self._said_closing = False
        self._waiting = False        # a dialog waits for the user (last told)
        self._menus = None           # the menus as last told, once the host asked
        self._watched: dict = {}     # id -> the actions whose changes are followed
        self._menus_timer = QTimer(self)
        self._menus_timer.setSingleShot(True)
        self._menus_timer.setInterval(_MINIMUM_MS)
        self._menus_timer.timeout.connect(self._tell_menus)
        widget.installEventFilter(self)
        self._minimum = None         # the minimum size last told
        self._minimum_timer = QTimer(self)
        self._minimum_timer.setSingleShot(True)
        self._minimum_timer.setInterval(_MINIMUM_MS)
        self._minimum_timer.timeout.connect(self._tell_minimum)
        self._ids = {}               # EmbeddedSession -> id
        self._by_id = {}             # id -> EmbeddedSession
        self._count = 0
        # The requests running now, innermost last. Not one "pending id" slot: an
        # open that asks a question ("Serial port in use") runs the next requests
        # in the question's event loop, and those took or cleared that slot — the
        # session came out under another id, or its id never heard a word.
        self._frames: list = []
        self._queued: list = []      # _Queued: work of answered requests not run yet
        self._recent: dict = {}      # an open request's key -> (its id, when)
        self._running: dict = {}     # token -> (id, command) not answered yet
        self._runs: dict = {}        # token -> (session id, command) of a `run` under way
        self._device_asks: dict = {}  # token -> session id of a `device` under way
        self._busy_told: dict = {}   # session id -> what runs there, as last told
        # (weakly: the window must not keep this bridge alive)
        def runs_in(page, runs=weakref.WeakMethod(self._runs_in)):
            method = runs()
            return method(page) if method is not None else []
        widget.main_window.command_sources.append(runs_in)
        self._busy_timer = QTimer(self)
        self._busy_timer.setInterval(_BUSY_MS)
        self._busy_timer.timeout.connect(self._tell_busy)
        self._busy_timer.start()
        self._jobs: set = set()
        self._line.connect(self._on_line)
        widget.session_opened.connect(self._on_session_opened)
        widget.current_session_changed.connect(
            lambda s: self.send_event("current_session_changed", session=self._ids.get(s)))
        widget.log_message.connect(lambda text: self.send_event("log", text=text))
        widget.sessions_panel_shown.connect(lambda shown: self.send_event("sidebar", shown=shown))
        widget.toast.connect(lambda told: self.send_event("toast", **told))
        widget.progress.connect(lambda work: self.send_event("progress", **work))
        widget.told.connect(lambda event, facts: self.send_event(event, **self._by_ids(facts)))
        widget.theme_changed.connect(lambda name: self.send_event("theme_changed", theme=name))
        widget.settings_changed.connect(
            lambda keys: self.send_event("settings_changed", keys=list(keys)))

    # ---- wire ----
    def start(self, stream) -> None:
        """Read requests on a thread of their own until the host hangs up."""
        def pump():
            try:
                for raw in iter(stream.readline, b""):
                    if raw.strip():
                        self._line.emit(raw)
            except (OSError, ValueError):
                pass
            # the host has gone: this process ends, also when its window's
            # thread is stuck and never hears of it. (Once finish() runs, its own
            # limit counts: the host may have asked for a longer wait)
            if self.ends_process:
                _end_for_sure(_QUIT_WAIT + _END_LIMIT, unless=lambda: self._finished)
            self.host_gone.emit()
        threading.Thread(target=pump, name="nikshbridge-control", daemon=True).start()

    def write(self, message: dict) -> None:
        if self._broken:
            return
        if message.get("event") == "log" and self._outbox.qsize() > _BACKLOG:
            return                       # the host is not keeping up: lose chatter only
        self._outbox.put((json.dumps(message, ensure_ascii=False, default=str)
                          + "\n").encode("utf-8"))

    def _write_loop(self) -> None:
        while True:
            data = self._outbox.get()
            try:
                if data is None:
                    return
                if self._broken:
                    continue
                try:
                    self._out.write(data)
                    self._out.flush()
                except (OSError, ValueError):
                    self._broken = True
                    self.host_gone.emit()    # nobody is listening any more
            finally:
                self._outbox.task_done()

    def flush(self, timeout: float = 3.0) -> None:
        """Deliver what is queued (the last answers, ``exited``) before the end."""
        self._outbox.put(None)
        self._writer.join(timeout)

    def send_event(self, event_name: str, /, **fields) -> None:
        self.write({"event": event_name, **fields})

    def reply(self, rid, result=None, error: BaseException = None) -> None:
        if error is None:
            self.write({"id": rid, "ok": True, "result": result})
        else:
            message = str(error) if isinstance(error, ProtocolError) \
                else f"{type(error).__name__}: {error}"
            self.write({"id": rid, "ok": False, "error": message,
                        "type": type(error).__name__})

    # ---- dispatch ----
    def _on_line(self, raw: bytes) -> None:
        try:
            request = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            # RecursionError: nested a few thousand levels deep, which escaped
            # this handler and left the request without an answer
            self.reply(None, error=ProtocolError(f"not a JSON object: {exc}"))
            return
        if not isinstance(request, dict):
            self.reply(None, error=ProtocolError("a request is a JSON object"))
            return
        rid, name = request.get("id"), request.get("cmd")
        args = request.get("args") or {}
        handler = getattr(self, f"cmd_{name}", None) if isinstance(name, str) \
            and name.isidentifier() else None
        if handler is None:
            self.reply(rid, error=ProtocolError(f"unknown command {name!r}"))
            return
        if not isinstance(args, dict):
            self.reply(rid, error=ProtocolError("args must be a JSON object"))
            return
        if self.ended and name not in _AFTER_END:
            self.reply(rid, error=ProtocolError(f"{name}: NikShBridge has shut down"))
            return
        try:
            inspect.signature(handler).bind(rid, **args)
        except TypeError as exc:
            self.reply(rid, error=ProtocolError(f"{name}: {exc}"))
            return
        try:
            result = handler(rid, **args)
        except Exception as exc:          # noqa: BLE001 - reported to the host
            self.reply(rid, error=exc)
            return
        if result is not _LATER:
            self.reply(rid, result)

    @property
    def ended(self) -> bool:
        """Shut down: by a request, the host going away, or our window closing."""
        return self._finished or self.widget.is_shut_down

    def _later(self, fn, *args, on_skip=None) -> None:
        """UI work, after the answer has gone (see the module docstring). If
        NikShBridge has shut down by then, ``on_skip`` answers for it instead: when
        the work comes up, or when :meth:`finish` runs first (a timer still
        waiting when the application quits never fires)."""
        entry = _Queued(on_skip)
        self._queued.append(entry)

        def run():
            if not self._take(entry):
                return                   # finish() has answered for it already
            if self.ended:
                if on_skip is not None:
                    on_skip()
                return
            frame = _Opening(None)       # a session this opens gets an id of its own
            self._frames.append(frame)
            try:
                fn(*args)
            except Exception as exc:      # noqa: BLE001
                self.send_event("error", text=f"{type(exc).__name__}: {exc}")
            finally:
                self._drop(frame)
        QTimer.singleShot(0, run)

    def _drop(self, frame) -> None:
        for i in range(len(self._frames) - 1, -1, -1):
            if self._frames[i] is frame:
                del self._frames[i]
                return

    def _take(self, entry) -> bool:
        """Remove *entry* from the work still queued; False if it was not there."""
        for i, queued in enumerate(self._queued):
            if queued is entry:
                del self._queued[i]
                return True
        return False

    def _answer_for_the_rest(self) -> None:
        """The end has come before the work queued for answered requests: say
        what became of each now (an open's id gets session_failed and
        session_closed, confirm_close an answer), and answer every ``run``
        still under way. Once the application quits, queued timers never fire,
        and a parked job's result is dropped: those ids never heard back."""
        queued, self._queued = self._queued, []
        for entry in queued:
            if entry.on_skip is not None:
                try:
                    entry.on_skip()
                except Exception as exc:  # noqa: BLE001 - the rest still answer
                    self.send_event("error", text=f"{type(exc).__name__}: {exc}")
        running, self._running = self._running, {}
        for rid, cmd in running.values():
            self.reply(rid, error=ProtocolError(
                f"{cmd}: NikShBridge has shut down before it ended"))

    # ---- sessions ----
    def _new_id(self) -> str:
        self._count += 1
        return f"s{self._count}"

    def _by_ids(self, facts: dict) -> dict:
        if "devices" in facts:
            return dict(facts, devices=[self._device(row) for row in facts["devices"]])
        return dict(facts, session=self._ids.get(facts["session"])) if "session" in facts else facts

    def _device(self, row: dict) -> dict:
        return dict(row, sessions=[sid for sid in map(self._ids.get, row["sessions"]) if sid])

    def _session(self, sid) -> EmbeddedSession:
        session = self._by_id.get(sid)
        if session is None:
            raise ProtocolError(f"no open session {sid!r}")
        return session

    def _row(self, session, rows=None):
        """*session*'s row of MainWindow.session_rows, or None."""
        if rows is None:
            rows = self.widget.main_window.session_rows()
        return next((r for r in rows if r["page"] is session.widget), None)

    def _describe(self, sid, session):
        """A session for the host. ``title`` is its tab's own name: "name (2)" for
        a second session of one name, which ``name`` and ``address`` cannot tell
        apart."""
        described = getattr(session.widget, "session", None) or {}
        row = self._row(session)
        more = ({"title": row["name"], "address": row["address"], "busy": row["busy"]}
                if row else {"title": session.name})
        # what it connects to, for a host's own questions (its close dialog, a port it frees, a reconnect): no secret
        more.update({key: described[key] for key in ("host", "port", "user", "device", "baud", "via_ssh", "server_host")
                     if described.get(key) not in (None, "")})
        facts = dict({"session": sid, "name": session.name, "kind": session.kind,
                      "state": session.state}, **labels_mod.of(described), **more)
        return dict(facts, serial=session.serial) if session.kind == "adb" else facts

    def _runs_in(self, page) -> list:
        """The host's `run`s under way in the session of *page* (for its busy lines)."""
        found = []
        for sid, command in list(self._runs.values()):
            session = self._by_id.get(sid)
            if session is not None and session.widget is page:
                command = str(command).strip()
                first = (command.splitlines() or [""])[0]
                if len(first) > _RUN_SHOWN or first != command:
                    first = first[:_RUN_SHOWN].rstrip() + "…"
                found.append(f"run: {first}")
        return found

    def _tell_busy(self) -> None:
        """``session_busy`` for each session where what runs has changed since
        it was last told (``session_opened`` tells the first): a copy or a
        command started or ended. A copy's progress alone tells nothing. Once
        NikShBridge has shut down, the check stops for good."""
        if self.ended:
            self._busy_timer.stop()
            return
        if not self._by_id:
            return
        try:
            rows = self.widget.main_window.session_rows()
        except Exception:                # (a window on its way out)
            return
        for sid, session in list(self._by_id.items()):
            row = self._row(session, rows)
            if row is None:
                continue
            steady = [_PROGRESS.sub("", line) for line in row["busy"]]
            if self._busy_told.get(sid) != steady:
                self._busy_told[sid] = steady
                self.send_event("session_busy", session=sid, busy=row["busy"])

    def _on_session_opened(self, session: EmbeddedSession) -> None:
        # The innermost running request decides: an open request's own page is
        # announced while it is innermost (its question, if any, comes before the
        # page exists); anything opened by other requests run inside that
        # question's event loop is innermost there itself.
        frame = self._frames[-1] if self._frames else None
        if frame is not None and frame.sid is not None:
            sid, frame.sid = frame.sid, None
        else:
            sid = self._new_id()
        self._ids[session], self._by_id[sid] = sid, session
        session.connected.connect(lambda: self.send_event("session_connected", session=sid))
        session.disconnected.connect(
            lambda message: self.send_event("session_disconnected", session=sid, message=message))
        session.failed.connect(
            lambda message: self.send_event("session_failed", session=sid, message=message))
        session.closed.connect(lambda: self._on_session_closed(sid, session))
        described = self._describe(sid, session)
        self._busy_told[sid] = [_PROGRESS.sub("", line) for line in described.get("busy", [])]
        self.send_event("session_opened", **described)

    def _on_session_closed(self, sid, session) -> None:
        self._forget(sid)
        self._ids.pop(session, None)
        self._by_id.pop(sid, None)
        self._busy_told.pop(sid, None)
        # a `device` still under way there is answered now (a reboot's own answer
        # was dropped with the page's work)
        for token in [t for t, known in self._device_asks.items() if known == sid]:
            del self._device_asks[token]
            entry = self._running.pop(token, None)
            if entry is not None:
                self.reply(entry[0], error=ProtocolError(f"{entry[1]}: the session closed before it ended"))
        self.send_event("session_closed", session=sid)

    def _open(self, opener, *args, how=(True, False), **kwargs) -> dict:
        """Answer with the new session's id now; open it right after. The same
        request again while its session still connects is that session, unless
        *how* (focus, twin) asks for a twin."""
        inspect.signature(opener).bind(*args, **kwargs)   # bad arguments: now
        focus, twin_wanted = how
        key = _request_key(opener, args, kwargs)
        twin = None if twin_wanted else self._twin(key)
        if twin is not None:
            self._recent[key] = (twin, _clock())          # (a key held down: it slides)
            return {"session": twin}
        sid = self._new_id()
        self._recent[key] = (sid, _clock())

        def run():
            frame = _Opening(sid)        # what this opens is announced as sid
            self._frames.append(frame)
            reason = "not opened (the user chose not to take over the port)"
            try:
                opener(*args, **kwargs)
            except Exception as exc:      # noqa: BLE001 - reported as an event
                reason = f"{type(exc).__name__}: {exc}"
            finally:
                self._drop(frame)
            if frame.sid is not None:    # nothing was opened under it
                self._unopened(sid, reason)
            elif focus and sid in self._by_id:
                self._keyboard_to(self._by_id[sid])
        self._later(run, on_skip=lambda: self._unopened(sid, "NikShBridge has shut down"))
        return {"session": sid}

    def _twin(self, key):
        """The id of the same open request made less than two seconds ago whose
        session is still connecting or not opened yet (a key held down, a button
        pressed twice), or None."""
        now = _clock()
        for old in [k for k, (_sid, when) in self._recent.items()
                    if now - when >= _TWIN_SECONDS]:
            del self._recent[old]
        entry = self._recent.get(key)
        if entry is None:
            return None
        session = self._by_id.get(entry[0])
        return entry[0] if session is None or session.state == "connecting" else None

    def _forget(self, sid) -> None:
        for key in [k for k, (known, _when) in self._recent.items() if known == sid]:
            del self._recent[key]

    def _keyboard_to(self, session) -> None:
        """A session a request opened gets the keyboard, as with activate: a host's
        button kept it, and Enter pressed it again. Only while the host's window
        is the one in front and ours is shown."""
        native = self.native
        if native is not None:
            if not native.may_take_keyboard():
                return
            native.take_keyboard()
        session.activate()

    def _unopened(self, sid, reason) -> None:
        """An id that was answered but ended up with no session: the host hears
        the end of it, as for any other session."""
        self._forget(sid)
        self.send_event("session_failed", session=sid, message=reason)
        self.send_event("session_closed", session=sid)

    # ---- commands: opening ----
    def cmd_connect_ssh(self, rid, host, focus=True, twin=False, **options):
        options = _open_args(dict(options, host=host))
        _refuse({"type": "ssh", "host": host})
        return self._open(self.widget.connect_ssh, options.pop("host"),
                          how=_how(focus, twin), **options)

    def cmd_open_serial(self, rid, device, focus=True, twin=False, **options):
        options = _open_args(dict(options, device=device))
        _refuse({"type": "serial", "device": device})
        return self._open(self.widget.open_serial, options.pop("device"),
                          how=_how(focus, twin), **options)

    def cmd_open_serial_over_ssh(self, rid, device, host, focus=True, twin=False, **options):
        options = _open_args(dict(options, device=device, host=host))
        _refuse({"type": "serial", "device": device, "via_ssh": True, "host": host})
        return self._open(self.widget.open_serial_over_ssh, options.pop("device"),
                          options.pop("host"), how=_how(focus, twin), **options)

    def cmd_open_device(self, rid, serial="", focus=True, twin=False, **options):
        options = _open_args(dict(options, serial=serial))
        _refuse({"type": "adb", "serial": serial})
        return self._open(self.widget.open_device, options.pop("serial") or "",
                          how=_how(focus, twin), **options)

    def cmd_open_saved(self, rid, name, focus=True, twin=False, console=None, link=None, project=None, hu=None):
        if name not in self.widget.saved_session_names():
            raise ProtocolError(f"no saved session named {name!r}")
        parts = _open_args({key: value for key, value in dict(console=console, link=link, project=project, hu=hu).items()
                            if value is not None})
        # Settings › "A saved session that is open": go to it. The answer is
        # that session's own id; it comes to the front, and nothing new opens.
        sid = self._open_session_to_go_to(name)
        if sid is not None:
            self._later(lambda: self.widget.open_saved(name, **parts))
            return {"session": sid}
        _refuse(self.widget.main_window.store.get(name) or {})
        return self._open(self.widget.open_saved, name, how=_how(focus, twin), **parts)

    def _open_session_to_go_to(self, name):
        page = self.widget.main_window.open_page_to_go_to(name)
        session = self.widget._sessions.get(page) if page is not None else None
        return self._ids.get(session) if session is not None else None

    def cmd_open_local_terminal(self, rid, focus=True, twin=False):
        _refuse({"type": "local"})
        return self._open(self.widget.open_local_terminal, how=_how(focus, twin))

    def cmd_open_home(self, rid):
        self._later(self.widget.open_home)
        return {}

    def cmd_new_session_dialog(self, rid):
        self._later(self.widget.new_session_dialog)
        return {}

    def cmd_show_settings(self, rid):
        self._later(self.widget.show_settings)
        return {}

    # ---- commands: sessions ----
    def cmd_sessions(self, rid):
        return [self._describe(sid, s) for sid, s in self._by_id.items()]

    def cmd_current_session(self, rid):
        return {"session": self._ids.get(self.widget.current_session())}

    def cmd_saved_session_names(self, rid):
        return self.widget.saved_session_names()

    def cmd_saved_sessions(self, rid):
        return self.widget.saved_sessions()

    def cmd_save_session(self, rid, kind, name, overwrite=False, **options):
        """The options of the open request of that kind, checked as there."""
        if kind not in embed_mod.SAVED_KINDS:
            raise ProtocolError(f"kind must be one of {', '.join(embed_mod.SAVED_KINDS)}, "
                                f"not {_shown(kind)}")
        if not isinstance(name, str):
            raise ProtocolError(f"name must be a string, not {_shown(name)}")
        options = _open_args(options)
        overwrite = _flag("overwrite", overwrite)
        try:
            return {"name": self.widget.save_session(kind, name, overwrite=overwrite,
                                                     **options)}
        except (TypeError, ValueError) as exc:   # an option that kind has not, a name in use
            raise ProtocolError(f"save_session: {exc}".replace(
                f"_{kind}_description()", kind)) from exc

    def cmd_devices(self, rid, follow=True):
        """The answer has the devices as known now; followed from now on, each change comes as an event."""
        if _flag("follow", follow) and self.widget._followed is None:
            self._later(self._follow_devices)
        return [self._device(row) for row in self.widget.devices()]

    def _follow_devices(self) -> None:
        try:
            self.widget.follow_devices()
        except RuntimeError as exc:
            self.send_event("error", text=f"devices: {exc}")

    def cmd_pages(self, rid, session):
        target = self._session(session)
        return {"pages": target.pages(), "page": target.current_page()}

    def cmd_show_page(self, rid, session, page):
        target = self._session(session)
        if target.page_named(page) is None:
            raise ProtocolError(f"no page {_shown(page)}; there is {', '.join(target.pages()) or 'none'}")
        self._later(target.show_page, page)
        return {}

    def cmd_screen(self, rid, session, action, display=None):
        target = self._session(session)
        if target.kind != "adb":
            raise ProtocolError(f"session {session!r} is no device")
        if action not in ("start", "stop"):
            raise ProtocolError(f'action must be "start" or "stop", not {_shown(action)}')
        if display is not None:
            display = _number("display", display, 0, 2 ** 31, whole=True)
        if getattr(target.widget, "mirror_tab", None) is None:
            raise ProtocolError("the device has not connected yet")
        self._later(*((target.start_screen, display) if action == "start" else (target.stop_screen,)))
        return {}

    def cmd_screens(self, rid):
        return [self._by_ids(facts) for facts in self.widget.screens()]

    def cmd_busy(self, rid):
        return self.widget.busy()

    def cmd_send(self, rid, session, text=None, data_base64=None):
        if (text is None) == (data_base64 is None):
            raise ProtocolError("send needs exactly one of text or data_base64")
        data = text if text is not None else base64.b64decode(data_base64)
        self._session(session).send(data)
        return {}

    def cmd_send_line(self, rid, session, text):
        self._session(session).send_line(text)
        return {}

    def cmd_screen_text(self, rid, session):
        return {"text": self._session(session).screen_text()}

    def cmd_activate(self, rid, session):
        target = self._session(session)

        def run():
            self._take_keyboard()
            target.activate()
        self._later(run)
        return {}

    def cmd_rename_session(self, rid, session, name):
        target = self._session(session)
        if not isinstance(name, str) or not name.strip():
            raise ProtocolError(f"name must be a string that is not empty, not {_shown(name)}")

        def run():
            target.rename(name)
            self.send_event("session_renamed", session=session, name=target.name)
        self._later(run)
        return {}

    def cmd_release_port(self, rid, session, note=""):
        """Answered once the port is free for another program."""
        if not isinstance(note, str):
            raise ProtocolError(f"note must be a string, not {_shown(note)}")
        target = self._session(session)
        token = object()
        self._running[token] = (rid, "release_port")

        def done():
            if self._running.pop(token, None) is not None:
                self.reply(rid, {})
        try:
            target.release_port(note, done)
        except (TypeError, RuntimeError) as exc:
            self._running.pop(token, None)
            raise ProtocolError(str(exc)) from exc
        return _LATER

    def cmd_reopen_port(self, rid, session):
        from .holds import HOLDS
        target = self._session(session)
        why = HOLDS.port_reason((getattr(target.widget, "session", None) or {}).get("device"))
        if why and target.kind == "serial" and not getattr(target.widget, "via_ssh", False):
            raise Refused(f"not opened again: the port is reserved: {why}")
        try:
            target.reopen_port()
        except (TypeError, RuntimeError) as exc:
            raise ProtocolError(str(exc)) from exc
        return {}

    def cmd_close_session(self, rid, session):
        self._later(self._session(session).close)
        return {}

    def cmd_reconnect(self, rid, session=None, hosts=None, delay=0.0, window=90.0):
        """The SSH sessions of a target connect again for a while: the host powered it
        off and on, and it boots for longer than a lost connection is tried by itself.
        The one *session*, or each open SSH session of *hosts* (as ``session_opened``
        tells its ``host``), starts after *delay* s and goes on trying for *window* s; one
        already reconnecting goes on at least that long. Answered with how many: a session
        the user has closed, and serial and ADB sessions, are left alone."""
        if (session is None) == (hosts is None):
            raise ProtocolError("reconnect: give either session or hosts")
        delay = _number("delay", delay, 0, _MAX_RECONNECT)
        window = _number("window", window, 1, _MAX_RECONNECT)
        if session is not None:
            targets = [self._session(session)]
        else:
            if not isinstance(hosts, list) or not all(isinstance(h, str) and h.strip() for h in hosts):
                raise ProtocolError(f"hosts must be a list of host names, not {_shown(hosts)}")
            wanted = {h.strip().lower() for h in hosts}
            targets = [s for s in self._by_id.values()
                       if str((getattr(s.widget, "session", None) or {}).get("host") or "").strip().lower() in wanted]
        pages = [s.widget for s in targets
                 if s.kind == "ssh" and hasattr(s.widget, "reconnect_for")
                 and not getattr(s.widget, "_user_closed", False) and not getattr(s.widget, "_closed", False)]

        def run():
            for page in pages:
                page.reconnect_for(window, delay)
        self._later(run)
        return {"count": len(pages)}

    def cmd_run(self, rid, session, command, timeout=60.0):
        """Run a command over the session's connection (its own channel: the
        terminal is not touched) and answer with its output when it ends; on an
        ADB session ``adb shell <command>`` on its device, an adb call of its own.
        ``timeout`` 0 is no limit, as in the library (and 2.0); null is 60 s."""
        timeout = 60.0 if timeout is None else _number("timeout", timeout, 0, _MAX_RUN)
        target = self._session(session)
        handler = target.handler
        if getattr(target, "kind", "") == "adb":     # (a stand-in of a session may have no kind: SSH, as before)
            work = self._device_run(session, target, command, timeout)
        elif handler is None or not hasattr(type(handler), "run"):
            raise ProtocolError(f"session {session!r} has no SSH connection to run on")
        else:
            def work():
                return handler.run(command, timeout=float(timeout))
        token = object()
        self._running[token] = (rid, "run")   # answered by finish() if it comes first
        self._runs[token] = (session, command)
        self._tell_busy()

        def ended():
            if self._runs.pop(token, None) is not None:
                self._tell_busy()

        def done(result):
            ended()
            if self._running.pop(token, None) is None:
                return
            if not getattr(result, "success", True):
                self.reply(rid, error=result.error or ProtocolError("the command failed"))
                return
            value = getattr(result, "value", result)
            self.reply(rid, {"exit_code": value.exit_code, "stdout": value.stdout,
                             "stderr": value.stderr, "duration": value.duration})

        def fail(text):
            ended()
            if self._running.pop(token, None) is not None:
                self.reply(rid, error=ProtocolError(text))
        qtutil.run_job(self._jobs, work, on_done=done, on_fail=fail)
        return _LATER

    @staticmethod
    def _device_run(session, target, command, timeout):
        """`run`'s work on a device: ``adb shell <command>``, never typed into its
        terminal, ended when its session closes. A timeout of 0 is a day there,
        the longest a `run` may have (adb's own default would end it sooner)."""
        if not isinstance(command, str) or not command.strip():
            # (an empty one would be adb's interactive shell, waiting for input)
            raise ProtocolError(f"command must be a string that is not empty, not {_shown(command)}")
        handler, page = target.handler, target.widget
        if handler is None:
            raise ProtocolError(f"session {session!r}: the device has not connected yet")

        def work():
            return handler.shell(command, timeout=float(timeout or _MAX_RUN),
                                 cancel=lambda: getattr(page, "_session_closed", False), safe=True)
        return work

    def cmd_device(self, rid, session, action, **args):
        """Work the device of an ADB session, as ADB Central let a host: tap, swipe,
        key, text, push, pull, install, reboot, screenshot (see :data:`_DEVICE_ACTIONS`).
        Checked now, done on a worker thread, answered with ``{"ok": true, ...}``
        when it ends. A reboot is the session's own (it comes back after); it and an
        install happen only when asked for by name."""
        target = self._session(session)
        if target.kind != "adb":
            raise ProtocolError(f"session {session!r} is no device")
        args = _device_args(action, args)
        handler, page = target.handler, target.widget
        if handler is None:
            raise ProtocolError(f"session {session!r}: the device has not connected yet")
        token = object()
        self._running[token] = (rid, f"device {action}")     # answered by finish() if it comes first
        self._device_asks[token] = session

        def done(result):
            self._device_asks.pop(token, None)
            if self._running.pop(token, None) is None:
                return                   # answered already: by finish(), or as its session closed
            if isinstance(result, BaseException):
                self.reply(rid, error=result)
            else:
                self.reply(rid, {"ok": True, **result})

        if action == "reboot":
            from ..adb.exceptions import ADBError

            def start():
                try:
                    went = page.reboot_for_host(args.get("mode"),
                                                lambda error: done(ADBError(f"reboot: {error}") if error else {}))
                except Exception as exc:  # noqa: BLE001 - (its page went meanwhile): still answered
                    done(exc)
                    return
                if not went:
                    done(ProtocolError("reboot: the device is not connected, or restarts already"))
            self._later(start, on_skip=lambda: done(ProtocolError(
                "device reboot: NikShBridge has shut down before it ended")))
            return _LATER

        def work():
            try:
                # (the review: a copy or an install went on after its session closed, the host told it failed)
                return _on_device(handler, action, args, cancel=lambda: bool(getattr(page, "_session_closed", False)))
            except Exception as exc:      # noqa: BLE001 - the host hears it, with its type
                return exc
        qtutil.run_job(self._jobs, work, on_done=done, on_fail=lambda text: done(ProtocolError(text)))
        return _LATER

    # ---- commands: settings, for a host that shows them on a page of its own ----
    def cmd_settings_schema(self, rid):
        return self.widget.settings_schema()

    def cmd_settings(self, rid):
        return self.widget.settings()

    def cmd_apply_settings(self, rid, changes, persist=True):
        if not isinstance(changes, dict):
            raise ProtocolError("changes must be an object: {key: value}")
        return self.widget.apply_settings(changes, persist=_flag("persist", persist))

    def cmd_run_settings_action(self, rid, key):
        """Answered when the action ends (a login takes seconds): on a worker
        thread, as `run`, so the window stays responsive."""
        token = object()
        self._running[token] = (rid, "run_settings_action")

        def done(result):
            if self._running.pop(token, None) is not None:
                self.reply(rid, result)

        def fail(text):
            if self._running.pop(token, None) is not None:
                self.reply(rid, error=ProtocolError(text))
        qtutil.run_job(self._jobs, lambda: self.widget.run_settings_action(key),
                       on_done=done, on_fail=fail)
        return _LATER

    # ---- commands: the window ----
    def cmd_ui(self, rid):
        return self.widget.ui()

    def watch_minimum(self) -> None:
        """Send ``min_size`` whenever the smallest size NikShBridge fits in
        changes, from what it is now on (``ui`` tells that one)."""
        self._minimum = self.widget._minimum_report()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in _MINIMUM_EVENTS:
            if self._minimum is not None and not self._minimum_timer.isActive():
                self._minimum_timer.start()
        elif kind in (QEvent.WindowBlocked, QEvent.WindowUnblocked):
            # a modal dialog opened over the window, or the last one closed.
            # Told from the event loop (the dialog's own, by then): while this
            # event runs, Qt does not say yet which dialog it is
            QTimer.singleShot(0, self._tell_waiting)
        return False

    def _tell_waiting(self) -> None:
        dialog = QApplication.activeModalWidget()
        if (dialog is not None) == self._waiting:
            return
        self._waiting = dialog is not None
        fields = {}
        if dialog is not None:
            fields["title"] = dialog.windowTitle()
            fields["text"] = dialog.text() if isinstance(dialog, QMessageBox) else ""
        self.send_event("waiting_for_user", waiting=self._waiting, **fields)

    def _tell_minimum(self) -> None:
        if self.ended:
            return
        minimum = self.widget._minimum_report()
        if minimum != self._minimum:
            self._minimum = minimum
            self.send_event("min_size", **minimum)

    def cmd_current_theme(self, rid):
        return self.widget.current_theme()

    def cmd_set_theme(self, rid, name):
        if name != INHERIT_THEME and theme_mod.resolve_name(name, None) is None:
            raise ProtocolError(f"unknown theme {name!r}; one of "
                                f"{theme_mod.THEME_NAMES} or {INHERIT_THEME!r}")
        self._later(self.widget.set_theme, name)
        return {}

    def cmd_set_chrome(self, rid, **parts):
        unknown = sorted(set(parts) - set(_CHROME))
        if unknown:
            raise ProtocolError(f"unknown part(s) {unknown}; choose from {list(_CHROME)}")
        # null leaves a part as it is (the Python API's None)
        parts = {k: _flag(k, v) for k, v in parts.items() if v is not None}
        self._later(lambda: self.widget.set_chrome(**parts))
        return {}

    def cmd_cancel_progress(self, rid, progress):
        if not self.widget.cancel_progress(progress):
            raise ProtocolError(f"there is no progress {_shown(progress)} to cancel")
        return {}

    def cmd_press_toast(self, rid, toast, action):
        if not self.widget.press_toast(toast, action):
            raise ProtocolError(f"the message {_shown(toast)} has no {_shown(action)} (any more)")
        return {}

    def cmd_action_names(self, rid):
        return self.widget.action_names()

    # the menus for a host that shows them in its own. An action's name is its
    # public one (action_names), else its place: "menu:Session/Copy".
    def cmd_menus(self, rid):
        self._menus = self._read_menus()
        return self._menus

    def _menu_actions(self) -> dict:
        """``{name: QAction}`` for everything in the menus."""
        found: dict = {}
        public = {id(action): name
                  for name, action in self.widget.main_window.named_actions.items()}

        def walk(menu, place):
            for action in menu.actions():
                if action.isSeparator():
                    continue
                here = f"{place}/{_plain(action.text())}"
                menu = qtutil.menu_of(action)
                if menu is not None:
                    walk(menu, here)
                else:
                    found[public.get(id(action), here)] = action
        for menu in self.widget.menus():
            walk(menu, "menu:" + _plain(menu.title()))
        return found

    def _read_menus(self) -> list:
        names = {id(action): name for name, action in self._menu_actions().items()}

        def items(menu):
            rows = []
            for action in menu.actions():
                self._watch(action)
                if action.isSeparator():
                    rows.append({"separator": True})
                elif qtutil.menu_of(action) is not None:
                    rows.append({"text": _plain(action.text()),
                                 "visible": action.isVisible(), "items": items(qtutil.menu_of(action))})
                else:
                    rows.append({
                        "name": names.get(id(action)), "text": _plain(action.text()),
                        "enabled": action.isEnabled(), "checkable": action.isCheckable(),
                        "checked": action.isChecked(), "visible": action.isVisible(),
                        "shortcut": action.shortcut().toString(), "tip": action.statusTip()})
            return rows
        out = []
        for menu in self.widget.menus():
            self._watch(menu.menuAction())
            out.append({"text": _plain(menu.title()),
                        "visible": menu.menuAction().isVisible(), "items": items(menu)})
        return out

    def _watch(self, action) -> None:
        if id(action) not in self._watched:
            self._watched[id(action)] = action
            action.changed.connect(self._menus_timer.start)

    def _tell_menus(self) -> None:
        """Only to a host that asked for the menus, and only a real change."""
        if self._menus is None or self.ended:
            return
        menus = self._read_menus()
        if menus != self._menus:
            self._menus = menus
            self.send_event("actions_changed")

    def cmd_trigger_action(self, rid, name):
        if isinstance(name, str) and name.startswith("menu:"):
            action = self._menu_actions().get(name)
            if action is None:
                raise ProtocolError(f"nothing at {name!r} in the menus")
        else:
            action = self.widget.action(name)
        self._later(action.trigger)
        return {}

    def cmd_focus(self, rid, keep=False):
        """``keep``: whatever had the keyboard in here last gets it back, instead
        of the terminal in front."""
        keep = _flag("keep", keep)

        def run():
            self._take_keyboard()
            if not keep:
                self.widget.setFocus()
        self._later(run)
        return {}

    def _take_keyboard(self):
        if self.native is not None:
            self.native.take_keyboard()
        else:
            self.widget.activateWindow()

    def cmd_set_geometry(self, rid, x, y, width, height):
        if self.native is None:
            raise ProtocolError("only when started with --embed or --frameless")
        x, y = (_number(n, v, -_MAX_PIXELS, _MAX_PIXELS) for n, v in (("x", x), ("y", y)))
        width, height = (_number(n, v, 0, _MAX_PIXELS)
                         for n, v in (("width", width), ("height", height)))
        self._later(self.native.set_geometry, x, y, width, height)
        return {}

    def cmd_fill_parent(self, rid):
        self._need_embedding()
        self._later(self.native.fill_parent)
        return {}

    def _need_embedding(self):
        if self.native is None or self.native.handle is None:
            raise ProtocolError("only when started with --embed")

    def cmd_set_visible(self, rid, visible):
        place = self.native if self.native is not None else self.widget
        show = place.set_visible if self.native is not None else place.setVisible
        self._later(show, _flag("visible", visible))
        return {}

    def cmd_window(self, rid):
        """Where NikShBridge is, as it sees it (for a host chasing a layout problem)."""
        g = self.widget.geometry()
        info = {"window": int(self.widget.winId()),
                "embedded_in": self.native.handle if self.native else None,
                "hosting": self.native.hosting if self.native else None,
                "geometry": [g.x(), g.y(), g.width(), g.height()],
                "device_pixel_ratio": self.widget.devicePixelRatioF(),
                "follows_parent": bool(self.native and self.native.follow
                                       and self.native._manual is None)}
        if self.native is not None and self.native.handle is not None:
            info["parent_client_size"] = self.native._native.client_size(self.native.handle)
        return info

    def cmd_ping(self, rid):
        return {"version": __version__, "protocol": PROTOCOL, "pid": os.getpid(),
                "features": list(FEATURES)}

    def cmd_confirm_close(self, rid, ask=True, detail=False):
        """``true`` / ``false``, or with ``detail`` what closing would end as well.
        ``ask`` false: the user is not asked (a host with its own question, or
        one that closes anyway: ``shutdown``)."""
        ask, detail = _flag("ask", ask), _flag("detail", detail)

        def shut_down():
            self.reply(rid, error=ProtocolError("confirm_close: NikShBridge has shut down"))

        def run():
            try:
                sessions = self.cmd_sessions(rid)
                editors = unsaved_editor_count()
                clear = not sessions and not editors
                fine = bool(self.widget.confirm_close()) if ask else clear
            except Exception as exc:      # noqa: BLE001 - the host waits for an answer
                self.reply(rid, error=exc)
                return
            if self.ended:               # while the question was up
                shut_down()
                return
            self.reply(rid, {"ok": fine, "asked": ask and not clear, "sessions": sessions,
                             "unsaved_editors": editors} if detail else fine)
        self._later(run, on_skip=shut_down)
        return _LATER

    # ---- commands: what the host holds for a while (holds.py) ----
    def _held_pages(self, wanted) -> list:
        """The ids of the open sessions whose page *wanted(page)* picks."""
        found = []
        for session, sid in list(self._ids.items()):
            page = getattr(session, "widget", None)
            try:
                if page is not None and session.state != "closed" and wanted(page):
                    found.append(sid)
            except RuntimeError:
                continue
        return found

    def cmd_hold_ssh(self, rid, reason):
        """SSH waits while the host flashes a unit: no input to an SSH session (or its files, or a serial port over SSH), a lost
        connection is not tried again, no new SSH session opens (``Refused``). ``reason`` "" ends it: the sessions that lost their
        connection meanwhile connect again. ``{"held", "sessions"}``: the SSH sessions that wait."""
        from .holds import HOLDS
        reason = _reason(reason)
        HOLDS.set_ssh(reason)
        waiting = self._held_pages(lambda page: bool(HOLDS.ssh_waits(getattr(page, "session", None) or {}))) if reason else []
        return {"held": bool(reason), "sessions": waiting}

    def cmd_reserve_ports(self, rid, ports):
        """The serial ports of this PC the host uses for a while (``{"COM12": "why", ...}``; the whole set, ``{}`` none). A session
        that has one open lets it go (as ``release_port``) and does not open it again until it is no longer reserved, then it
        does (as ``reopen_port``); a new session on one is ``Refused``. Answered once the ports let go are free:
        ``{"reserved": [ports], "let_go": [session ids]}``."""
        from .holds import HOLDS
        if not isinstance(ports, dict) or not all(isinstance(k, str) and k.strip() and isinstance(v, str)
                                                  for k, v in ports.items()):
            raise ProtocolError(f"ports must be an object of port names and reasons, not {_shown(ports)}")
        HOLDS.set_ports(ports)
        pages = {sid: getattr(self._by_id[sid], "widget", None) for sid in
                 self._held_pages(lambda page: getattr(page, "session_kind", "") == "serial"
                                  and not getattr(page, "via_ssh", False))}
        for page in pages.values():
            if getattr(page, "_held_for_reservation", False) and not HOLDS.port_reason(page.session.get("device")):
                page.let_port_go_back()
        let_go = {sid: page for sid, page in pages.items()
                  if HOLDS.port_reason(page.session.get("device")) and not page._released}
        token = object()
        self._running[token] = (rid, "reserve_ports")
        left = {"n": len(let_go)}

        def freed(_=None):
            left["n"] -= 1
            if left["n"] <= 0 and self._running.pop(token, None) is not None:
                self.reply(rid, {"reserved": sorted(HOLDS.ports), "let_go": sorted(let_go)})
        if not let_go:
            left["n"] = 1
            freed()
        for page in let_go.values():
            page.hold_port(HOLDS.port_reason(page.session.get("device")), freed)
        return _LATER

    def cmd_watch_only(self, rid, reason):
        """While a test runs: every terminal shows its output and takes no input, the user closes no session, no new one opens
        (``Refused``). ``reason`` "" ends it. ``{"watch_only"}``."""
        from .holds import HOLDS
        reason = _reason(reason)
        HOLDS.set_watch(reason)
        return {"watch_only": bool(reason)}

    def cmd_asleep(self, rid, hosts, reason=""):
        """The host knows these targets are off: an SSH session to one that loses its connection waits quietly (no tries, no
        cards, one line: *reason*); Shift+R is still one reconnect, and ``reconnect`` brings them back. ``hosts`` [] ends it.
        ``{"asleep": [hosts]}``."""
        from .holds import HOLDS
        if not isinstance(hosts, list) or not all(isinstance(h, str) and h.strip() for h in hosts):
            raise ProtocolError(f"hosts must be a list of host names, not {_shown(hosts)}")
        reason = _reason(reason) or "the target is off: it reconnects when it is up"
        HOLDS.set_asleep(hosts, reason)
        return {"asleep": sorted(HOLDS.asleep)}

    def cmd_pause(self, rid, reason="", timeout_s=600):
        """The ADB part lets go of adb and scrcpy until ``resume`` (a flash, an update of their files); SSH and serial sessions go on.
        Answered once it is so: ``{"paused", "reason", "timeout_s", "server", "running"}``; an error says why it could not ("refused:
        a recording runs on …"), and then everything goes on as before. A pause nobody ends ends by itself after *timeout_s*."""
        if not isinstance(reason, str):
            raise ProtocolError(f"reason must be a string, not {_shown(reason)}")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
            raise ProtocolError(f"timeout_s must be a number of seconds, not {_shown(timeout_s)}")
        pauser = self._pauser()

        def run():
            pauser.pause(reason, timeout_s, lambda answer: self.reply(rid, answer),
                         lambda why: self.reply(rid, error=ProtocolError(why)))
        self._later(run, on_skip=lambda: self.reply(rid, error=ProtocolError("pause: NikShBridge has shut down")))
        return _LATER

    def cmd_resume(self, rid):
        """End a ``pause``: the adb server starts, the ADB sessions and the device list come back. ``{"paused": false, "server",
        "error"}``; fine without a pause."""
        pauser = self._pauser()

        def run():
            pauser.resume(lambda answer: self.reply(rid, answer), why="the host asked")
        self._later(run, on_skip=lambda: self.reply(rid, error=ProtocolError("resume: NikShBridge has shut down")))
        return _LATER

    def _pauser(self):
        from .. import kinds
        if "adb" not in kinds.parts_on():
            raise ProtocolError("the ADB part is switched off (the setting \"parts\")")
        pauser = self.widget.main_window.adb_pause()
        if not getattr(pauser, "_heard_by_host", False):
            pauser._heard_by_host = True
            pauser.told.connect(lambda event, facts: self.send_event(event, **facts))
        return pauser

    def cmd_shutdown(self, rid, wait=_QUIT_WAIT):
        self._later(self.finish, _wait(wait))
        return {}

    # ---- the end ----
    def finish(self, wait: float = _QUIT_WAIT) -> None:
        """Close everything, say so, and end the process — once, whoever asks
        first: the host's shutdown, its hang-up (noticed by the reader and the
        writer both), its window going away, or our own window being closed.
        Every request answered before is accounted for first (the writer
        delivers that while the sessions close, and is flushed at the end)."""
        if self._finished:
            return
        if self.ends_process:            # (first: from _finished on, it is the limit)
            _end_for_sure(wait + _END_LIMIT)
        self._finished = True
        self._busy_timer.stop()
        self.say_closing()
        self._answer_for_the_rest()
        qtutil.close_jobs(self._jobs)
        end_process(self.widget, wait)

    def say_closing(self) -> None:
        """Once, before the sessions close: what follows (session_closed …) is
        the end, not the user closing tabs."""
        if not self._said_closing:
            self._said_closing = True
            self.send_event("closing")

    def _say_exited(self) -> None:
        self.say_closing()               # (the system ends the program: nobody asked us)
        self.send_event("exited")


# what can change how much room the window needs (the last: Qt 6.6 and later)
_MINIMUM_EVENTS = tuple(getattr(QEvent, name) for name in (
    "LayoutRequest", "Resize", "Show", "DevicePixelRatioChange") if hasattr(QEvent, name))


class _HostedWidget(NikShBridgeWidget):
    """NikShBridge's whole window when it is a process of its own for a host.

    Closing it asks about open sessions first, like the desktop app: as a window
    of its own (``--control`` without ``--embed``), and embedded, where a close
    message to it ended every session without a word. Agreed to, closing it ends
    the process (``on_close``): embedded, a WM_CLOSE sent to it used to shut the
    sessions down and leave the process running, empty, answering requests it
    then dropped."""
    in_native_parent = False
    native = None                        # the NativeParent / OwnedWindow
    on_closing = None                    # says so, before anything closes
    on_close = None                      # ends the process (ControlBridge.finish)

    def closeEvent(self, event):
        if isinstance(self.native, OwnedWindow) and not self.is_shut_down \
                and event.spontaneous() and self.native.close_the_host():
            event.ignore()
            return
        if not self.is_shut_down and not self.confirm_close():
            event.ignore()
            return
        if self.on_closing is not None:
            self.on_closing()
        super().closeEvent(event)        # shuts the sessions down
        if self.on_close is not None:
            QTimer.singleShot(0, self.on_close)


def _install_error_hook(bridge_ref: list) -> None:
    """Our own process: an uncaught error is logged (crash.log) and reported to the
    host as an ``error`` event; it never ends the process."""
    from .app import _crash_log

    def report(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        _crash_log(text)
        bridge = bridge_ref[0] if bridge_ref else None
        if bridge is not None:
            bridge.send_event("error", text=text.rstrip())
    sys.excepthook = report
    if hasattr(threading, "excepthook"):
        threading.excepthook = lambda a: report(a.exc_type, a.exc_value, a.exc_traceback)


def run_hosted(args) -> int:
    """``shellcentral-gui --embed … / --control …``: NikShBridge for another application."""
    if args.embed and not _native().alive(args.embed):
        sys.stderr.write(f"nikshbridge-gui: no window with handle {args.embed} "
                         f"to embed into\n") if sys.stderr else None
        return 2
    if args.hosting == "owned" and os.name != "nt":
        sys.stderr.write("nikshbridge-gui: --hosting owned is for Windows; use child\n") \
            if sys.stderr else None
        return 2
    proto_in = proto_out = None
    if args.control == "stdio":
        proto_in, proto_out = claim_stdio()
    qt_args = match_dpi_awareness(args.embed, args.qt_args) if args.embed else args.qt_args
    from .app import keep_widgets_in_one_window
    if QApplication.instance() is None:
        keep_widgets_in_one_window()    # (before the QApplication: an embedded screen is not covered)
    app = QApplication.instance() or QApplication([sys.argv[0]] + list(qt_args))
    from . import gc_guard, theme
    gc_guard.install()                   # (no Qt object destroyed on a worker)
    theme.apply_app_style(app)           # this process is NikShBridge's own
    from . import title_bars
    title_bars.follow(app)               # (dark with the Black theme)
    from .app import load_device_tabs_later, record_native_crashes, start_adb_early
    args.crash_log = record_native_crashes()
    start_adb_early()                    # (the ADB part: its server's USB scan runs while the window is made)
    widget, bridge = build_hosted(args, app, proto_out)
    load_device_tabs_later()
    if bridge is not None:
        bridge.ends_process = True
        bridge.start(proto_in)
    code = app.exec()
    if bridge is not None:
        bridge.flush()
    if args.embed and args.hosting != "owned":
        # without the teardown, which destroys the window: the host's thread would
        # be waited for (see NativeParent.put_away). The system takes it down.
        qtutil.exit_process(code)
    # as the desktop app ends (app.main): the host reads this exit code. The
    # widget's quit hook (embed._shutdown_all) gave the workers their time.
    return qtutil.end_after_event_loop(code, 0)


def _keep_free(widget, handle: int, hosting: str):
    """Neither program waits for the other where Windows ties their windows together (nikshbridge.adb.gui.window_ties), also for a scrcpy
    inside this one. None where nothing is watched."""
    from .. import kinds
    if "adb" not in kinds.parts_on():
        return None                      # (part of ADB, which may not be installed)
    from ..adb.gui import embedding, window_ties
    embedding.inside(handle, hosting)
    ties = widget._screen_ties = window_ties.start(widget) or False     # (a device's page would start them else)
    return ties or None


def build_hosted(args, app, out=None):
    """Everything run_hosted sets up between the QApplication and its event loop:
    ``(widget, bridge)``, the bridge (``None`` without *out*) having sent
    ``ready``. Its reader is not started."""
    app.setApplicationName("NikShBridge")
    # Hosted, only an explicit end quits: the host's shutdown or hang-up, its
    # window going away, or our own window closed. Qt's "last window closed" rule
    # quit (closing every session) after set_visible(false) as soon as any of our
    # dialogs closed — a question, Settings, confirm_close.
    app.setQuitOnLastWindowClosed(False)
    try:
        icon = theme_mod.app_icon(theme_mod.resolve_name(args.theme, None)
                                  or theme_mod.current_name())
        if icon is not None and not icon.isNull():
            app.setWindowIcon(icon)  # our own dialogs; the host's window keeps its icon
    except Exception:
        pass
    bridge_ref: list = []
    _install_error_hook(bridge_ref)

    # the host's font, for this run: before the window is built, so it never
    # shows in another. Dialogs take the application's.
    theme_mod.set_host_font(args.font_family, args.font_size)
    if theme_mod.host_font_set():
        app.setFont(theme_mod.ui_font())
    hidden = set(args.hide or ())
    widget = _HostedWidget(**{part: part not in hidden for part in PARTS},
                           theme=args.theme, layout=args.layout)
    native = None
    if args.embed:
        widget.in_native_parent = True
        native = (OwnedWindow if args.hosting == "owned" else NativeParent)(
            widget, args.embed)
        widget.native = native
        widget.ties = _keep_free(widget, args.embed, native.hosting)
    elif args.frameless:
        native = widget.native = FramelessWindow(widget)
        widget.in_native_parent = True   # (a window the host places and shows)
    else:
        widget.setWindowTitle("NikShBridge")
        widget.resize(1200, 780)
        widget.show()

    bridge = None
    if out is not None:
        bridge = ControlBridge(widget, out, native)
        bridge_ref.append(bridge)
        bridge.host_gone.connect(bridge.finish)
        app.aboutToQuit.connect(bridge._say_exited)
        widget.on_closing = bridge.say_closing
        widget.on_close = bridge.finish
    else:
        ended = []

        def end(wait=_QUIT_WAIT):
            if not ended:
                ended.append(True)
                end_process(widget, wait)
        widget.on_close = end
    if native is not None:
        def parent_closed():
            if bridge is not None and not bridge.ended:
                bridge.send_event("parent_closed")
            widget.on_close()
        native.gone.connect(parent_closed)
    if bridge is not None:
        bridge.send_event("ready", protocol=PROTOCOL, version=__version__, pid=os.getpid(),
                          window=int(widget.winId()),
                          embedded_in=args.embed or None,
                          hosting=native.hosting if native is not None else None,
                          features=list(FEATURES),
                          crash_log=getattr(args, "crash_log", None))
        bridge.watch_minimum()
    return widget, bridge

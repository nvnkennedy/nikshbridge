"""The hidden ties between the windows of NikShBridge, its host and a scrcpy.

Windows takes the windows a window owns along when that window is minimised,
maximised, restored or raised, and waits for the thread of each.  Two kinds
of owned windows tie one program to another that way, so that one that hangs
freezes the other for as long as it does (measured, 12.12.2026):

* the hidden ``IME`` window every thread with a window has.  Once the keyboard
  was in a window inside another program's, Windows makes that program's
  top-level window its owner: NikShBridge's belongs to the host then, and a
  scrcpy's to the host, or to NikShBridge on its own.  Nobody needs that: it
  is taken back at every look (Windows does it again when the keyboard moves
  in again).  The input method itself goes on working.
* NikShBridge's dialogs and menus, which belong to the host's window so that
  they stay in front of it (``embedding.own_by``).  They are let go only while
  NikShBridge does not answer, and given back after, shown or hidden as the
  host's window is by then.

A third tie is left alone unless asked for (:func:`parting`): the input queue
the threads share.  While the keyboard is in a window that hangs, what moves
it away waits for that window: a minimise of the host with the keyboard inside
NikShBridge or in a dialog of it, or (held as an owned window) in a scrcpy.

A thread of its own does all this, a few times a second: the window's thread
may be the one that hangs.  Nothing it does waits for another program: which
windows there are and who owns them Windows answers itself, and taking an
owner away sends no message.

**Only windows of this process and of the scrcpy windows inside it are ever
changed.**  :func:`_set_owner` is the one place that changes an owner, and it
asks whose window it is right before; nothing runs without a real window of
this process (:func:`start`).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import NamedTuple

from . import scrcpy_watch

_log = logging.getLogger("nikshbridge.adb.gui")

# "0": nothing of this module runs; the same as --window-ties off.
SWITCH_ENV = "NIKSHBRIDGE_WINDOW_TIES"
# "1": the input of a thread that hangs is parted as well (see parting).
PART_ENV = "NIKSHBRIDGE_PART_INPUT"

# The hidden windows of the input method: one of each a thread.
_INPUT_WINDOWS = ("IME", "MSCTFIME UI")
_GWLP_HWNDPARENT, _GWL_EXSTYLE = -8, -20
_GW_OWNER, _GA_ROOT = 4, 2
_WS_EX_TOPMOST = 0x00000008
_DWMWA_CLOAK = 13
_SW_SHOWNA = 8
# NOSIZE | NOMOVE | NOACTIVATE | NOOWNERZORDER | ASYNCWINDOWPOS
_SWP = 0x0001 | 0x0002 | 0x0010 | 0x0200 | 0x4000
_MOST = 16  # joins of one pair undone at most


class Tie(NamedTuple):
    """A top-level window of one thread that a window of another thread owns."""

    hwnd: int
    owner: int
    hidden: bool  # an input method's


_API = []


def _api():
    if _API:
        return _API[0]
    import ctypes
    from ctypes import wintypes as w

    u = ctypes.WinDLL("user32", use_last_error=True)  # (argument types of its own)
    k = ctypes.WinDLL("kernel32")
    d = ctypes.WinDLL("dwmapi")
    each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    long_ptr = ctypes.c_ssize_t
    for lib, name, args, result in (
        (u, "IsWindow", (w.HWND,), w.BOOL),
        (u, "IsWindowVisible", (w.HWND,), w.BOOL),
        (u, "IsIconic", (w.HWND,), w.BOOL),
        (u, "GetWindow", (w.HWND, w.UINT), w.HWND),
        (u, "GetAncestor", (w.HWND, w.UINT), w.HWND),
        (u, "GetClassNameW", (w.HWND, w.LPWSTR, ctypes.c_int), ctypes.c_int),
        (u, "GetWindowThreadProcessId", (w.HWND, ctypes.POINTER(w.DWORD)), w.DWORD),
        (u, "EnumThreadWindows", (w.DWORD, each, w.LPARAM), w.BOOL),
        (u, "GetWindowLongPtrW", (w.HWND, ctypes.c_int), long_ptr),
        (u, "SetWindowLongPtrW", (w.HWND, ctypes.c_int, long_ptr), long_ptr),
        (u, "SetWindowPos", (w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, w.UINT), w.BOOL),
        (u, "ShowWindowAsync", (w.HWND, ctypes.c_int), w.BOOL),
        (u, "SendMessageTimeoutW", (w.HWND, w.UINT, ctypes.c_size_t, long_ptr, w.UINT, w.UINT,
                                    ctypes.POINTER(ctypes.c_size_t)), long_ptr),
        (u, "AttachThreadInput", (w.DWORD, w.DWORD, w.BOOL), w.BOOL),
        (u, "GetGUIThreadInfo", (w.DWORD, ctypes.c_void_p), w.BOOL),
        (k, "OpenThread", (w.DWORD, w.BOOL, w.DWORD), w.HANDLE),
        (k, "GetProcessIdOfThread", (w.HANDLE,), w.DWORD),
        (k, "GetExitCodeThread", (w.HANDLE, ctypes.POINTER(w.DWORD)), w.BOOL),
        (k, "CloseHandle", (w.HANDLE,), w.BOOL),
        (d, "DwmSetWindowAttribute", (w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD), ctypes.c_long),
    ):
        function = getattr(lib, name, None)
        if function is None:  # (32-bit Windows)
            function = getattr(lib, name.replace("Ptr", ""))
            setattr(lib, name, function)
        function.argtypes, function.restype = args, result

    class ThreadInfo(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND),
                    ("hwndFocus", w.HWND), ("hwndCapture", w.HWND), ("hwndMenuOwner", w.HWND),
                    ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND), ("rcCaret", w.RECT)]

    u.ctypes, u.w, u.each, u.ThreadInfo, u.kernel, u.dwm = ctypes, w, each, ThreadInfo, k, d
    _API.append(u)
    return u


# ---- whose window is it ----------------------------------------------------------------
def _process(hwnd: int) -> int:
    """The process of the window *hwnd*; 0 when there is no such window."""
    u = _api()
    pid = u.w.DWORD()
    if not hwnd or not u.GetWindowThreadProcessId(hwnd, u.ctypes.byref(pid)):
        return 0
    return int(pid.value)


def _ours(hwnd: int) -> bool:
    """Whether *hwnd* is a window of this process, or of a scrcpy inside ADB
    Central that is watched (one NikShBridge started)."""
    pid = _process(hwnd)
    return bool(pid) and (pid == os.getpid() or pid in scrcpy_watch.processes())


def _set_owner(hwnd: int, owner: int) -> bool:
    """Give the window *hwnd* another owner (0: none).  The one place that
    does; a window that is not ours is refused."""
    if not _ours(hwnd):
        return False
    _api().SetWindowLongPtrW(hwnd, _GWLP_HWNDPARENT, owner)
    return True


def _thread(hwnd: int) -> int:
    return int(_api().GetWindowThreadProcessId(hwnd, None) or 0) if hwnd else 0


def ties(thread: int) -> list:
    """The :class:`Tie` of every window of *thread* that belongs to a window
    of another one.  Asks Windows only, never the windows."""
    if not thread:
        return []  # (Windows takes 0 for every thread of the desktop)
    u = _api()
    found, name = [], u.ctypes.create_unicode_buffer(32)

    def look(hwnd, _param):
        owner = u.GetWindow(hwnd, _GW_OWNER)
        if owner:
            # (a window inside another program's counts as that one's: a
            # scrcpy's IME window may belong to scrcpy's own window, which
            # lies in NikShBridge's, and that in the host's)
            if _thread(u.GetAncestor(owner, _GA_ROOT) or owner) not in (0, thread):
                u.GetClassNameW(hwnd, name, 32)
                found.append(Tie(int(hwnd), int(owner), name.value in _INPUT_WINDOWS))
        return True

    u.EnumThreadWindows(thread, u.each(look), 0)
    return found


# ---- the input queues ------------------------------------------------------------------
# Held while threads' input is joined or parted: here, and where the window's
# thread joins a scrcpy's for a moment to give it the keyboard (mirror_panel).
# Never while anybody is asked or waited for: the window's thread may be the
# one that wants it.
_QUEUES = threading.RLock()
# The window's thread may hang while it holds that (it gives the keyboard to a
# scrcpy that stops answering at that moment).  It changes no queue then.
_HELD_S = 0.5
# (since when, last seen) of the collision with it that is under way
_held = None


@contextmanager
def joining():
    """Around joining two threads' input for a moment (the window's thread)."""
    with _QUEUES:
        yield


@contextmanager
def _changing():
    """Around a change of the queues by the looking thread.  Yields False
    while the window's thread changes them: look again next time."""
    global _held
    if _QUEUES.acquire(blocking=False):
        _held = None
        try:
            yield True
        finally:
            _QUEUES.release()
        return
    now = time.monotonic()
    # (nothing may have been changed since an earlier one, which then says
    # nothing about this one)
    since = _held[0] if _held is not None and now - _held[1] <= 1.0 else now
    _held = (since, now)
    yield now - since >= _HELD_S


def one_queue(thread: int, other: int) -> bool:
    """Whether the two threads surely share one input queue: they have the
    same active window.  (False says nothing: with the keyboard in a third
    program neither has one.)"""
    u = _api()

    def active(one):
        info = u.ThreadInfo()
        info.cbSize = u.ctypes.sizeof(info)
        if not u.GetGUIThreadInfo(one, u.ctypes.byref(info)):
            return 0
        return int(info.hwndActive or 0)

    window = active(thread)
    return bool(window) and window == active(other)


def _let_go(tie: Tie) -> bool:
    """Take the owner of *tie*'s window away, and leave the input queues as
    joined as they were.

    With the owner Windows takes away one join of the two threads, also one
    that somebody else made: keys typed into an embedded scrcpy went to ADB
    Central then.  So one more join is made first, where there is one.
    False: not now, or not ours."""
    u = _api()
    with _changing() as may:
        if not may or not _ours(tie.hwnd):
            return False
        thread, other = _thread(tie.hwnd), _thread(tie.owner)
        if thread and other and thread != other:
            if one_queue(thread, other):
                u.AttachThreadInput(thread, other, True)
            elif u.AttachThreadInput(thread, other, False):
                # (no active window to tell by: the keyboard is elsewhere, and
                # this moment apart costs nobody a key)
                u.AttachThreadInput(thread, other, True)
                u.AttachThreadInput(thread, other, True)
        return _set_owner(tie.hwnd, 0)


def part(thread: int, other: int) -> list:
    """Undo every join of the two threads' input; returns them, for
    :func:`join` ([]: there were none, or not now)."""
    u = _api()
    undone = []
    with _changing() as may:
        for pair in ((thread, other), (other, thread)) if may else ():
            while len(undone) < _MOST and u.AttachThreadInput(*pair, False):
                undone.append(pair)
    return undone


def join(undone) -> bool:
    """Make the joins again that :func:`part` undid; False: not now."""
    with _changing() as may:
        for pair in undone if may else ():
            _api().AttachThreadInput(*pair, True)
        return may


def _thread_runs(thread: int, pid: int) -> bool:
    """Whether *thread* of process *pid* still runs."""
    u = _api()
    handle = u.kernel.OpenThread(0x0800, False, thread)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = u.w.DWORD()
        return bool(u.kernel.GetProcessIdOfThread(handle) == pid
                    and u.kernel.GetExitCodeThread(handle, u.ctypes.byref(code))
                    and code.value == 259)  # STILL_ACTIVE
    finally:
        u.kernel.CloseHandle(handle)


class _Parted(NamedTuple):
    hwnd: int
    pid: int
    undone: list


class _Lent(NamedTuple):
    """A dialog let go: who owned it, whether the host's minimise had hidden
    it by then, and the windows it owns itself, at any depth (a message box
    over it), that were hidden along."""

    owner: int
    hidden: bool
    along: tuple = ()


def owned_by(thread: int, hwnd: int) -> list:
    """The windows of *thread* that belong to *hwnd*, at any depth."""
    if not thread:
        return []
    u = _api()
    owners = {}
    u.EnumThreadWindows(
        thread, u.each(lambda h, _p: owners.update({int(h): int(u.GetWindow(h, _GW_OWNER) or 0)})
                       or True), 0)
    found, more = [], [hwnd]
    while more:
        more = [h for h, owner in owners.items() if owner in more and h not in found]
        found += more
    return found


def _show(hwnd: int) -> None:
    if _ours(hwnd):
        _api().ShowWindowAsync(hwnd, _SW_SHOWNA)


def _show_wanted(handles) -> None:
    """Show those of *handles* again that the minimise had hidden, and not
    the program itself: Windows cannot tell, Qt can (on the window's
    thread)."""
    from PySide6.QtWidgets import QWidget

    for hwnd in handles:
        widget = QWidget.find(hwnd)
        if widget is None or widget.isVisible():
            _show(hwnd)


class Ties:
    """Keeps NikShBridge's window *hwnd* (a window of this process), its host
    and the scrcpy windows inside free of each other."""

    EVERY_S = 0.1
    ANSWER_MS = 200
    HUNG_ANSWER_MS = 50  # ... of a thread that has not answered before
    # The input is parted only from a thread silent for this long: one that is
    # merely busy (it opens a tab) would lose the keys typed meanwhile to the
    # other program.
    PART_S = 0.4
    # With the host's area gone and the thread of NikShBridge's window silent
    # for this long, the process is ended (longer while a recording is being
    # written).
    ORPHANED_S = 8.0
    ORPHANED_RECORDING_S = 30.0
    # On its own it runs only while a scrcpy is inside, and a little longer:
    # one that starts again finds it.
    IDLE_S = 2.0

    def __init__(self, hwnd: int, *, area: int = 0, dialogs: bool = False, parting: bool = False,
                 orphaned=None, show=None):
        self.hwnd = int(hwnd)
        self.thread = _thread(self.hwnd)
        self.area = int(area or 0)  # the host's window it lives in (0: no host)
        self.dialogs = dialogs  # the host owns NikShBridge's (a child window's)
        self.parting = parting
        self.orphaned = orphaned
        self._show = show or (lambda handles: [_show(hwnd) for hwnd in handles])
        self.lent = {}  # dialog -> _Lent, the frontmost first
        self.cloaked = set()
        self.freed = 0  # hidden windows taken back so far
        self.silent = {}  # a thread that does not answer -> since when
        self.parted = {}  # ... -> _Parted
        self._alive = True  # the window's thread has said so since the last look
        self._quiet = 0  # looks in a row without
        self._end = threading.Event()
        self._looker = None
        self._starting = threading.Lock()

    # ---- life ----
    def start(self) -> "Ties":
        """Look from now on (again, if it had stopped for want of a scrcpy)."""
        with self._starting:
            if self._looker is None and not self._end.is_set():
                self._looker = threading.Thread(target=self._run, name="nikshbridge-window-ties",
                                                daemon=True)
                self._looker.start()
        return self

    def beat(self) -> None:
        """The window's thread is alive (said from a timer of it)."""
        self._alive = True

    def close(self) -> None:
        self._end.set()

    @property
    def running(self) -> bool:
        return self._looker is not None

    def _run(self) -> None:
        said = False
        idle_since = None
        while not self._end.wait(self.EVERY_S):
            if not self.area:
                if scrcpy_watch.windows() or self.parted:
                    idle_since = None
                else:
                    idle_since = idle_since or time.monotonic()
                    with self._starting:
                        if (time.monotonic() - idle_since >= self.IDLE_S
                                and not scrcpy_watch.windows()):
                            self._looker = None
                            return
            try:
                self.look()
            except Exception:
                if not said:
                    said = True
                    _log.exception("the ties between the windows could not be looked at")

    # ---- one look ----
    def look(self) -> None:
        u = _api()
        mine = self._untie(self.thread) if _process(self.hwnd) == os.getpid() else []
        root = u.GetAncestor(self.hwnd, _GA_ROOT) if u.IsWindow(self.hwnd) else 0
        host = _thread(root)
        inside = {}
        for hwnd in scrcpy_watch.windows():
            thread = _thread(hwnd)
            if thread and thread != self.thread:
                inside[thread] = hwnd
                self._untie(thread)
        if self.parting:
            for thread, hwnd in inside.items():
                self._hold_input(thread, hwnd, (self.thread, host))
            for thread in set(self.parted) - set(inside) - {self.thread}:
                self._not_listed(thread)
        for thread in set(self.silent) - set(inside) - set(self.parted) - {self.thread}:
            del self.silent[thread]
        if self.area and not u.IsWindow(self.area):
            self._hold_orphan()
        elif self.area and u.IsWindow(self.hwnd):
            answers = self._hold_input(self.thread, self.hwnd, (host,))
            if self.dialogs and (mine or self.lent):
                self._hold_dialogs(mine, answers)

    def _untie(self, thread: int) -> list:
        """Free the hidden windows of *thread*; returns its other ties."""
        others = []
        for tie in ties(thread):
            if not tie.hidden:
                others.append(tie)
            elif _let_go(tie):
                self.freed += 1
        return others

    def _hold_input(self, thread: int, hwnd: int, others) -> bool:
        """Whether *thread* answers.  With :attr:`parting`, it shares its
        input with *others* only while it does."""
        asked = time.monotonic()
        if self._answers(hwnd, thread in self.silent):
            self.silent.pop(thread, None)
            known = self.parted.get(thread)
            if known is not None and join(known.undone):
                del self.parted[thread]
            return True
        if (time.monotonic() - self.silent.setdefault(thread, asked) < self.PART_S
                or not self.parting):
            return False
        known = self.parted.setdefault(thread, _Parted(hwnd, _process(hwnd), []))
        for other in others:
            if other and other != thread:
                known.undone.extend(part(thread, other))
        return False

    def _not_listed(self, thread: int) -> None:
        """*thread*'s input was parted, and its window is not watched at this
        moment (its panel takes care of it itself, or watches it anew)."""
        known = self.parted[thread]
        if not _thread_runs(thread, known.pid):
            del self.parted[thread]  # it has ended, and its queue with it
        elif not _api().IsWindow(known.hwnd) or self._answers(known.hwnd, True):
            if join(known.undone):
                del self.parted[thread]

    def _answers(self, hwnd: int, silent: bool) -> bool:
        u = _api()
        answer = u.ctypes.c_size_t()
        return bool(u.SendMessageTimeoutW(
            hwnd, 0, 0, 0, 0x0002,  # WM_NULL, ABORTIFHUNG
            self.HUNG_ANSWER_MS if silent else self.ANSWER_MS, u.ctypes.byref(answer)))

    # ---- the dialogs ----
    def _hold_dialogs(self, mine, answers: bool) -> None:
        """The dialogs belong to the host while NikShBridge answers."""
        u = _api()
        for hwnd in [h for h in self.lent if _process(h) != os.getpid()]:
            del self.lent[hwnd]  # closed meanwhile
            self.cloaked.discard(hwnd)
        if not answers:
            for tie in mine:
                # (hidden by the host's minimise, or by itself?)
                hidden = not u.IsWindowVisible(tie.hwnd) and bool(u.IsIconic(tie.owner))
                along = tuple(h for h in owned_by(self.thread, tie.hwnd)
                              if not u.IsWindowVisible(h)) if hidden else ()
                if _let_go(tie):
                    self.lent[tie.hwnd] = _Lent(tie.owner, hidden, along)
        # Without its owner a dialog stays on the desktop when the host is
        # minimised: left out of the picture until that is over (works on a
        # window that hangs, see owned_window.Overlay.cloak).
        for hwnd, lent in self.lent.items():
            self._cloak_all(hwnd, bool(u.IsIconic(lent.owner)))
        if not answers:
            return
        # Given back from the back to the front, each in front of all: their
        # order stays.  Not to a host that is minimised: Windows would bring
        # back with it only what it has hidden itself.
        for hwnd, lent in reversed(list(self.lent.items())):
            if u.IsWindow(lent.owner) and u.IsIconic(lent.owner) and not lent.hidden:
                continue
            if self._give_back(hwnd, lent):
                del self.lent[hwnd]

    def _give_back(self, hwnd: int, lent: _Lent) -> bool:
        u = _api()
        minimised = bool(u.IsWindow(lent.owner) and u.IsIconic(lent.owner))
        if u.IsWindow(lent.owner) and not u.GetWindow(hwnd, _GW_OWNER):
            if not give_owner(hwnd, lent.owner):
                return False  # (next time)
        if lent.hidden and not minimised:
            # the host came back while it belonged to nobody: Windows showed
            # the others, and this one (a modal one, maybe) stayed hidden
            self._show([hwnd, *lent.along])
        self._cloak_all(hwnd, False)
        return True

    def _cloak_all(self, hwnd: int, on: bool) -> None:
        """*hwnd* with the windows it owns: a message box over it, say."""
        for one in (hwnd, *owned_by(self.thread, hwnd)):
            self._cloak(one, on)

    def _cloak(self, hwnd: int, on: bool) -> None:
        if on == (hwnd in self.cloaked) or _process(hwnd) != os.getpid():
            return
        u = _api()
        value = u.w.BOOL(on)
        if u.dwm.DwmSetWindowAttribute(hwnd, _DWMWA_CLOAK, u.ctypes.byref(value), 4) == 0:
            (self.cloaked.add if on else self.cloaked.discard)(hwnd)

    # ---- left behind ----
    def _hold_orphan(self) -> None:
        """The host's area is gone.  NikShBridge closes by itself then; one
        that hangs never hears of it.  (Its own window may still be there:
        Windows cannot take it from a thread that hangs.)"""
        if self.orphaned is None:
            return
        # Counted in looks, not by a clock: that may go on while the PC sleeps
        self._quiet = 0 if self._alive else self._quiet + 1
        self._alive = False
        recording = scrcpy_watch.recording()
        limit = self.ORPHANED_RECORDING_S if recording else self.ORPHANED_S
        if self._quiet * self.EVERY_S >= limit:
            self._end.set()
            self.orphaned()


def give_owner(hwnd: int, owner: int) -> bool:
    """*hwnd* is a dialog of the host's window *owner* again, in front of it
    (the host may have been raised over it meanwhile).  Windows joins the
    two threads' input with that, as when the dialog got its owner first:
    :func:`_let_go` had left one join in its place, which goes now.
    False: not now, or not ours."""
    u = _api()
    with _changing() as may:
        thread, other = _thread(hwnd), _thread(owner)
        if not may or not _set_owner(hwnd, owner):
            return False
        if thread and other and thread != other:
            u.AttachThreadInput(thread, other, False)
    on_top = bool(u.GetWindowLongPtrW(owner, _GWL_EXSTYLE) & _WS_EX_TOPMOST)
    u.SetWindowPos(hwnd, -1 if on_top else 0, 0, 0, 0, 0, _SWP)
    return True


# ---- switched on -------------------------------------------------------------------------
def wanted(options=None, environ=None) -> bool:
    """Whether this runs at all (``NIKSHBRIDGE_WINDOW_TIES=0``, ``--window-ties
    off``)."""
    environ = os.environ if environ is None else environ
    if (environ.get(SWITCH_ENV) or "").strip().lower() in ("0", "off", "no", "false"):
        return False
    return options is None or bool(getattr(options, "window_ties", True))


def parting(environ=None) -> bool:
    """Whether the input of a thread that hangs is parted too: only when asked
    for (``NIKSHBRIDGE_PART_INPUT=1``)."""
    environ = os.environ if environ is None else environ
    return (environ.get(PART_ENV) or "").strip() == "1"


def _relay(parent):
    """Brings what the looking thread wants shown to the window's thread."""
    from PySide6.QtCore import QObject, Signal

    class Relay(QObject):
        show = Signal(object)

        def __init__(self):
            super().__init__(parent)
            self.show.connect(self.shown)

        def shown(self, handles):
            _show_wanted(handles)

    return Relay()


def start(window) -> "Ties | None":
    """Keep *window* (NikShBridge's main window, shown) free: inside a host
    all the time, on its own while a scrcpy is inside it.  None where it is
    switched off or there is no real window to keep: off Windows, and on Qt's
    other platforms (offscreen), whose handles are only numbers."""
    from . import embedding

    options = embedding.active()
    if os.name != "nt" or not wanted(options):
        return None
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.platformName() != "windows":
            return None
        hwnd = int(window.winId())
        if not _api().IsWindow(hwnd) or not _thread(hwnd) or _process(hwnd) != os.getpid():
            return None
        child = embedding.hosting() == "child"
        relay = _relay(QGuiApplication.instance())
        keeper = Ties(hwnd, area=options.parent or 0, dialogs=child, parting=parting(),
                      orphaned=embedding.end_orphaned if child else None,
                      show=relay.show.emit)
        if keeper.area:
            timer = QTimer(QGuiApplication.instance())  # (it outlives the window)
            timer.setInterval(500)
            timer.timeout.connect(keeper.beat)
            timer.start()
            return keeper.start()
        scrcpy_watch.on_watch(keeper.start)
        return keeper
    except Exception:
        _log.exception("the ties between the windows are not watched")
        return None

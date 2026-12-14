"""The watch over embedded scrcpy windows that stop answering.

A scrcpy window inside NikShBridge's shares one input queue with it, and with
the window of a host program around both: while scrcpy's window thread hangs (a
device going away, a stuck decoder or GPU driver), the mouse and the keyboard
of all three wait for it.  Windows frees the queue as soon as that process is
gone, so a scrcpy that answers nothing for :data:`HUNG_S` is ended here, on a
thread of this module: the window's own thread may be waiting for that very
scrcpy, and is asked nothing.

The panel reads what happened from its :class:`Watched` entry on its own poll
(``MirrorPanel._check_alive``).  No Qt here.
"""

from __future__ import annotations

import logging
import os
import threading
import time

_log = logging.getLogger(__name__)

_IS_WIN = os.name == "nt"
_WM_NULL = 0x0000

# Silent for this long, through at least MIN_ASKED questions: scrcpy hangs.
HUNG_S = 4.0
# One that records gets longer: ended, its MP4 has no index and does not play,
# while a recorder that stalls for some seconds (a slow disk) recovers.
HUNG_RECORDING_S = 15.0
MIN_ASKED = 4
# Every watched window is asked this often; the answer of a healthy one takes
# a few dozen microseconds.
ASK_EVERY_S = 1.0
ASK_TIMEOUT_MS = 250
# A window that was silent once is asked one question after the other, each
# waiting this long: a busy scrcpy that handles a single message is healthy.
SUSPECT_TIMEOUT_MS = 1000
# A question counts as silence when it came back within this of its timeout.
# Much later, the PC slept or is slow to wake, and all on it stood still; much
# earlier, the window could not be asked.  Neither says scrcpy hangs.
_NEAR_S = 0.4


def _user32():
    """user32 with the types used here, on a library object of this module's
    own (``ctypes.windll`` is shared, and other modules set types on it)."""
    global _USER32
    if _USER32 is None:
        import ctypes
        from ctypes import wintypes

        u = ctypes.WinDLL("user32")
        u.IsWindow.restype = wintypes.BOOL
        u.IsWindow.argtypes = [wintypes.HWND]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        u.SendMessageTimeoutW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
        _USER32 = u
    return _USER32


_USER32 = None


def window_process(hwnd) -> int:
    """The process the window *hwnd* belongs to; 0 when it is gone."""
    if not _IS_WIN or not hwnd:
        return 0
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    if not _user32().GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid)):
        return 0
    return int(pid.value)


def answers(hwnd, timeout_ms: int) -> bool:
    """Whether *hwnd* handles a message within *timeout_ms*.  One that is gone
    answers: nothing waits for it.  Waits that long: never on the UI thread."""
    if not _IS_WIN or not hwnd:
        return True
    import ctypes

    result = ctypes.c_size_t()
    if _user32().SendMessageTimeoutW(int(hwnd), _WM_NULL, 0, 0, 0, int(timeout_ms),
                                     ctypes.byref(result)):
        return True
    return not _user32().IsWindow(int(hwnd))


def hangs(hwnd, wanted=None, limit=None) -> bool:
    """Ask *hwnd* until it answers (False) or has been silent for *limit*
    seconds (True; :data:`HUNG_S`).  *wanted*: asked between the questions;
    False ends it early (then False).  Never on the UI thread."""
    limit = HUNG_S if limit is None else limit
    silent_since, asked = time.monotonic(), 0
    while True:
        began = time.monotonic()
        if answers(hwnd, SUSPECT_TIMEOUT_MS):
            return False
        now = time.monotonic()
        if wanted is not None and not wanted():
            return False
        late = now - began - SUSPECT_TIMEOUT_MS / 1000.0
        if late < -_NEAR_S:
            return False
        if late > _NEAR_S:
            silent_since, asked = now, 0
            continue
        asked += 1
        if asked >= MIN_ASKED and now - silent_since >= limit:
            return True


class Watched:
    """One embedded scrcpy under watch.

    :attr:`hung`: it stopped answering and is being ended (or has been);
    :attr:`ended`: that is done; :attr:`kept_log`: the copy of its log."""

    __slots__ = ("session", "hwnd", "pid", "keep_log", "limit", "hung", "ended", "kept_log", "suspect")

    def __init__(self, session, hwnd, keep_log=None, limit=None):
        self.session = session
        self.hwnd = int(hwnd)
        self.pid = window_process(hwnd)
        self.keep_log = keep_log
        self.limit = limit
        self.hung = False
        self.ended = False
        self.kept_log = None
        self.suspect = False


_lock = threading.Lock()
_entries: list = []
_wake = threading.Event()
_thread = None


def watch(session, hwnd, keep_log=None, limit=None) -> Watched:
    """Watch *session*'s embedded window *hwnd* until :func:`unwatch`.
    *limit*: the seconds of silence it is given (:data:`HUNG_S`).
    *keep_log(session)* keeps its log once it was ended, and returns where."""
    global _thread
    entry = Watched(session, hwnd, keep_log, limit)
    if not entry.pid:
        return entry  # (off Windows, or gone already: nothing to ask)
    with _lock:
        _entries.append(entry)
        if _thread is None:
            _thread = threading.Thread(target=_look_after, name="nikshbridge-scrcpy-watch",
                                       daemon=True)
            _thread.start()
    for call in list(_on_watch):
        call()
    return entry


def unwatch(entry) -> None:
    """The panel takes care of *entry*'s scrcpy itself from here on."""
    if entry is None:
        return
    with _lock:
        if entry in _entries:
            _entries.remove(entry)
        if not _entries:
            _wake.set()  # (the thread ends at once)


def _living() -> list:
    """The entries whose window is still their scrcpy's (Windows uses handles
    again, for other programs' windows)."""
    with _lock:
        entries = list(_entries)
    return [entry for entry in entries if entry.pid and window_process(entry.hwnd) == entry.pid]


def windows() -> list:
    """The embedded scrcpy windows under watch."""
    return [entry.hwnd for entry in _living()]


def processes() -> set:
    """The processes of those."""
    return {entry.pid for entry in _living()}


def recording() -> bool:
    """Whether one of them writes a recording (see ``watch``'s *limit*)."""
    with _lock:
        return any((entry.limit or 0) > HUNG_S for entry in _entries)


_on_watch: list = []


def on_watch(call) -> None:
    """*call* whenever a window comes under watch (on the caller's thread)."""
    _on_watch.append(call)


def _watched(entry) -> bool:
    with _lock:
        return entry in _entries


def _look_after() -> None:
    global _thread
    while True:
        with _lock:
            if not _entries:
                _thread = None
                return
            _wake.clear()
            entries = [e for e in _entries if not e.suspect]
        for entry in entries:
            if not answers(entry.hwnd, ASK_TIMEOUT_MS):
                # asked on by a thread of its own: the others' turn still comes
                entry.suspect = True
                threading.Thread(target=_judge, args=(entry,), name="nikshbridge-scrcpy-hung",
                                 daemon=True).start()
        _wake.wait(ASK_EVERY_S)


def _judge(entry) -> None:
    try:
        if not hangs(entry.hwnd, wanted=lambda: _watched(entry), limit=entry.limit):
            return
        with _lock:
            # (a window handle Windows gave to another process meanwhile says
            # nothing about this scrcpy)
            if entry not in _entries or window_process(entry.hwnd) != entry.pid:
                return
            _entries.remove(entry)
            entry.hung = True
        _log.warning("scrcpy (process %s) stopped answering: ending it", entry.pid)
        try:
            entry.session.stop(timeout=0)
        except Exception:
            _log.exception("could not end a scrcpy that stopped answering")
        try:
            if entry.keep_log is not None:
                entry.kept_log = entry.keep_log(entry.session)
        except Exception:
            pass
        entry.ended = True
    finally:
        entry.suspect = False

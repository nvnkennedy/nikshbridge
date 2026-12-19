"""Thread and teardown helpers shared by the GUI.

Three rules they exist to enforce:

* a ``QThread`` object must never be destroyed while its thread still runs (Qt
  aborts the whole app) — so a worker that outlives its widget is *parked*:
  silenced, and kept alive until it finishes on its own;
* a result that arrives after its widget is gone must not be delivered to it —
  parking disconnects the worker's signals (lambda slots are not disconnected
  automatically when the widget they capture is deleted);
* blocking work (network round trips, process waits) never runs on the GUI
  thread — and teardown that must complete before the process exits (releasing a
  remote COM port) is joined at quit.
"""

from __future__ import annotations

import inspect
import os
import sys
import threading
import time
import warnings

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QMainWindow, QMenu


class SignalGate:
    """Lets a plain Python thread emit a widget's signal until the widget closes.

    Emitting a signal of a widget Qt has already deleted crashes the process with
    an access violation, not an exception. A thread that can outlive its widget —
    a teardown that logs while it disconnects, a save or a recording that finishes
    later — emits through a gate, and the widget closes the gate before it goes.
    The lock means no emit is still running once ``close()`` has returned."""

    def __init__(self, signal):
        self._signal = signal
        self._lock = threading.RLock()   # re-entrant: a direct slot may close it

    def emit(self, *args) -> bool:
        with self._lock:
            if self._signal is None:
                return False
            self._signal.emit(*args)
            return True

    def close(self) -> None:
        with self._lock:
            self._signal = None


def owner_window(widget):
    """The NikShBridge window *widget* lives in. ``widget.window()`` is the top-level
    window, which is someone else's when NikShBridge is embedded: a dialog parented
    there would lose the theme, which only reaches NikShBridge's own widgets."""
    current = widget
    while current is not None and not isinstance(current, QMainWindow):
        current = current.parentWidget()
    return current if current is not None else widget.window()


# signal names our worker threads use for results; park_thread silences these
_RESULT_SIGNALS = ("ok", "fail", "done", "failed", "progress", "closed",
                   "stopped", "result")

_PARKED: set = set()


def park_thread(thread, orphan: dict | None = None) -> None:
    """Detach a (possibly still running) QThread from its owner.

    Its result signals are disconnected so nothing is delivered to a widget that
    is closing, and a reference is kept until it finishes. ``orphan`` maps a
    signal name to a callable that still receives that result — e.g. to close a
    connection the thread was busy opening, which would otherwise leak.
    """
    if thread is None:
        return
    for name in _RESULT_SIGNALS:
        signal = getattr(thread, name, None)
        if signal is not None:
            try:
                # nothing connected: PySide6 says so with a RuntimeWarning
                # (PyQt5 raised), which is no news here
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    signal.disconnect()
            except Exception:
                pass
    try:
        running = thread.isRunning()
    except RuntimeError:                 # the C++ object is already gone
        return
    if not running:
        return
    for name, callback in (orphan or {}).items():
        signal = getattr(thread, name, None)
        if signal is not None:
            signal.connect(callback)
    _PARKED.add(thread)
    thread.finished.connect(lambda t=thread: _PARKED.discard(t))
    if thread.isFinished():
        # it ended between isRunning() and connect(): finished() has already
        # been emitted, and it would otherwise stay parked for good
        _PARKED.discard(thread)


def menu_of(action):
    """The QMenu that opens from *action*, or None. Never by ``action.menu()``: with PySide6 6.10 the menu is deleted together with
    the object that call answers with."""
    for owner in action.associatedObjects():
        for menu in owner.findChildren(QMenu, options=Qt.FindDirectChildrenOnly):
            if menu.menuAction() == action:
                return menu
    return None


def single_shot(msec: int, owner, fn):
    """Call *fn* once after *msec* ms unless *owner* (a QObject) is deleted
    first: the timer is *owner*'s, so it goes with it. (QTimer.singleShot
    with a context object is not in every PySide6 the GUI supports.)"""
    from PySide6.QtCore import QTimer
    timer = QTimer(owner)
    timer.setSingleShot(True)
    timer.timeout.connect(fn)
    timer.timeout.connect(timer.deleteLater)
    timer.start(max(0, int(msec)))
    return timer


def wait_parked(timeout: float) -> bool:
    """Wait up to *timeout* seconds in all for the parked workers to finish;
    whether they all did. For the way out, once the event loop has ended."""
    deadline = time.monotonic() + max(0.0, timeout)
    pages = sys.modules.get("nikshbridge.adb.gui.qtutil")        # (the ADB pages park theirs themselves)
    for thread in [*_PARKED, *(pages._parked if pages is not None else ())]:
        try:
            if not thread.wait(max(0, int((deadline - time.monotonic()) * 1000))):
                return False
        except RuntimeError:             # the C++ object is gone: not running
            continue
    return True


def end_after_event_loop(code: int, wait: float) -> int:
    """After the event loop: *code* back to the caller, the ordinary way out,
    once the parked workers have ended (waiting up to *wait* seconds); with one
    still running, the process ends here (:func:`exit_process`)."""
    if wait_parked(wait):
        return code
    exit_process(code)
    return code                          # (not reached)


def _keep_clipboard() -> None:
    """Text copied in NikShBridge stays on the clipboard after it ends: Windows
    holds only a promise of it until OleFlushClipboard, which Qt calls when the
    application is destroyed, and exit_process ends it before that."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        clipboard = app.clipboard() if app is not None else None
        if clipboard is not None and clipboard.ownsClipboard():
            ctypes.windll.ole32.OleFlushClipboard()
    except Exception:
        pass


def _terminate_self(code: int) -> None:
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess(kernel32.GetCurrentProcess(), code & 0xFFFFFFFF)


def end_now(code: int) -> None:
    """End this process here, with *code*. On Windows os._exit() still lets
    every DLL clean up: Qt then delivers the waiting deleteLater()s into what
    PySide6 has freed, an access violation on the way out. So Windows is asked
    to end the process as it is. Any thread may call it."""
    if os.name == "nt":
        try:
            _terminate_self(code)
        except Exception:
            pass
    os._exit(code)


def exit_process(code: int):
    """End this process with *code*, now: the exit handlers run (logging, the
    library's own), then the process ends without Python's finalization.

    There PySide6 destroys every Qt object still alive, and a worker thread
    still running then (a connect to a machine that does not answer, a
    transfer being cancelled) made Qt abort the process (0xC0000409 on
    Windows, SIGABRT elsewhere) instead of ending with *code*: the exit code
    a host program or a script reads. The OS frees what is left."""
    import atexit
    import sys
    _keep_clipboard()
    try:
        from PySide6 import QtCore
        qt_shutdown = getattr(QtCore, "__moduleShutdown", None)
        if qt_shutdown is not None:
            atexit.unregister(qt_shutdown)
        atexit._run_exitfuncs()          # one that fails is reported, the rest run
    except Exception:
        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    end_now(code)


class FunctionThread(QThread):
    """Run one callable off the GUI thread; ``done(result)`` or ``fail(text)``."""
    done = Signal(object)
    fail = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            result = self._fn()
        except Exception as exc:        # noqa: BLE001 - reported to the caller
            self.fail.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.done.emit(result)


def while_wanted(call, thread, jobs):
    """*call*, as long as *thread* is in *jobs*. A result the worker emitted just
    before its widget closed is already on its way when close_jobs disconnects
    it, and still arrives: by then the widget may be deleted ("Internal C++
    object already deleted")."""
    try:
        inspect.signature(call).bind(None)
        takes = 1
    except TypeError:
        takes = 0                        # (a slot may leave the result out)
    except ValueError:                   # (no signature to read: a built-in)
        takes = 1
    return lambda result=None: call(*(result,)[:takes]) if thread in jobs else None


def run_job(jobs: set, fn, on_done=None, on_fail=None) -> FunctionThread:
    """Start *fn* on a worker thread tracked in *jobs* (a set owned by the
    widget). Call :func:`close_jobs` on that set when the widget closes: from
    then on, nothing of the job reaches the widget."""
    thread = FunctionThread(fn)
    if on_done is not None:
        thread.done.connect(while_wanted(on_done, thread, jobs))
    if on_fail is not None:
        thread.fail.connect(while_wanted(on_fail, thread, jobs))
    jobs.add(thread)
    thread.finished.connect(lambda t=thread: jobs.discard(t))
    thread.start()
    return thread


def close_jobs(jobs: set) -> None:
    """Park every worker in *jobs*: their results are dropped, none is destroyed
    while running, and the GUI thread does not wait for them."""
    for thread in list(jobs):
        park_thread(thread)
    jobs.clear()


# --------------------------------------------------------------------------- #
# Teardown that must finish before the process exits
# --------------------------------------------------------------------------- #
_TEARDOWNS: list = []
_teardown_lock = threading.Lock()


def run_teardown(fn, name: str = "teardown") -> threading.Thread:
    """Run a blocking teardown step (remote release, disconnect) on a background
    thread, so closing a tab never freezes the window. The thread is remembered:
    :func:`wait_for_teardowns` joins them at quit, because a daemon thread killed
    mid-way would leave the remote port locked."""
    def _safe():
        try:
            fn()
        except Exception:
            pass
    thread = threading.Thread(target=_safe, name=name, daemon=True)
    with _teardown_lock:
        _TEARDOWNS[:] = [t for t in _TEARDOWNS if t.is_alive()]
        _TEARDOWNS.append(thread)
    thread.start()
    return thread


_WORK: list = []                    # threads that write what the user asked for


def finish_before_the_end(thread: threading.Thread) -> None:
    """*thread* saves something the user asked for: the program waits for it when it ends, up to two minutes."""
    _WORK[:] = [t for t in _WORK if t.is_alive()] + [thread]


def wait_for_work(timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    for thread in list(_WORK):
        thread.join(max(0.0, deadline - time.monotonic()))


def wait_for_teardowns(timeout: float = 6.0) -> bool:
    """Join outstanding teardown threads, for at most *timeout* seconds in total.
    Returns True if they all finished."""
    deadline = time.monotonic() + timeout
    with _teardown_lock:
        pending = list(_TEARDOWNS)
    for thread in pending:
        thread.join(max(0.0, deadline - time.monotonic()))
    return not any(t.is_alive() for t in pending)

"""One device of a session: what NikShBridge's device tab does with it (its device_tab.py), without its terminals, its page strip and its
own split view. :class:`Device` connects, asks what the device is, follows it through reboots, restarts of the adb server and of adbd,
holds the pages that are built on first use, and closes all of it; the tab around it is :class:`.session.AdbSession`.

Functions taken from there keep their names and order, so that a change there finds its place here.
"""

from __future__ import annotations

import os
import queue
import re
import threading
import time
import weakref

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QLabel, QMessageBox, QSplitter, QToolButton,
                               QVBoxLayout, QWidget)

from ..config import ADBConfig
from ..core import ADBHandler
from ..results import OperationResult
from ..targets import config_fields
from . import busy, device_access, fileutil, icons, screen_registry
from . import settings as settings_mod
from .adb_path import gui_adb_path
from .apps_panel import AppsPanel
from .controls_panel import ControlsPanel
from .file_browser import FileBrowser
from .files_recovery import DeviceRecovery
from .logcat_view import LogcatPanel
from .mirror_panel import MirrorPanel
from .phone_panel import PhonePanel
from ...gui import qtutil as window_qtutil
from .qtutil import close_jobs, run_job


def config_from_session(session: dict) -> ADBConfig:
    """No scrcpy path: every screen start asks find_scrcpy, which reads the settings then."""
    return ADBConfig(adb_path=gui_adb_path(), **config_fields(session))


class _GateClosed(RuntimeError):
    """The device tab closed while a background command waited for a slot."""


class _AdbGate:
    """At most *slots* one-shot adb commands of one device tab run at once.

    A background job still gets its own worker thread, but it waits here for a
    slot before starting adb, so a burst of refreshes queues up instead of
    forking several adb.exe processes at the same moment.  Closing the tab
    wakes every waiting job with :class:`_GateClosed`: a job that had not
    started yet never starts adb for a tab that is gone.  Persistent streams
    (the shell, logcat, transfers) don't take a slot.
    """

    def __init__(self, slots: int = 2):
        self._cond = threading.Condition()
        self._free = max(1, int(slots))
        self._closed = False

    def acquire(self, *, cancel=None, patience=None) -> bool:
        """Wait for a slot; True once it is taken.  *cancel* (an Event) ends
        the wait (_GateClosed).  *patience*: seconds after which it returns
        False, without a slot."""
        end = None if patience is None else time.monotonic() + patience
        with self._cond:
            while self._free <= 0 and not self._closed:
                if cancel is not None and cancel.is_set():
                    break
                left = None if end is None else end - time.monotonic()
                if left is not None and left <= 0:
                    return False
                step = None if cancel is None else 0.1
                self._cond.wait(left if step is None else step if left is None
                                else min(step, left))
            if self._closed:
                raise _GateClosed("the device tab was closed")
            if cancel is not None and cancel.is_set():
                self._cond.notify()  # (a slot freed for this job goes to the next)
                raise _GateClosed("cancelled while waiting for an adb slot")
            self._free -= 1
            return True

    def release(self) -> None:
        with self._cond:
            self._free += 1
            self._cond.notify()

    def wrap(self, fn, *, cancel=None, patience=None):
        """*fn*, run inside a slot (for ``run_job`` workers).  *cancel* ends
        its wait for one.  With *patience* (seconds) it runs without a slot
        after that long: the slots may be held by calls to a device that
        stopped answering, and the folder the user looks at would wait for
        each of them to time out."""

        def gated(*args, **kwargs):
            slot = self.acquire(cancel=cancel, patience=patience)
            try:
                return fn(*args, **kwargs)
            finally:
                if slot:
                    self.release()

        return gated

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


class _Connections:
    """Which open device tabs use which network connection, and which of those
    connections an ``adb connect`` of this app made.

    Closing a tab used to run ``adb disconnect host:port`` whatever the
    connection was to anyone else: it cut the device off from another tab on
    it (a terminal-only session), from other tools (Android Studio's wireless
    debugging) and, through a remote adb server, from every user of that
    server.  A connection is now dropped only once the last open tab using it
    lets go, only when this app made it, and never on a remote server.  Keys
    are ``(adb server host or "", adb server port, serial)``.
    """

    def __init__(self):
        self._lock = threading.Lock()  # the connect worker lets go off the UI thread
        self._users = {}  # key -> WeakSet of the DeviceTabs using it
        # key -> a handler whose `adb connect` made that connection (and can
        # drop it), kept until the last tab using it lets go
        self._made_here = {}

    @staticmethod
    def key(config, serial):
        if config is None or not serial:
            return None
        return (config.adb_server_host or "", config.adb_server_port, str(serial))

    def use(self, key, user) -> None:
        if key is None:
            return
        with self._lock:
            self._users.setdefault(key, weakref.WeakSet()).add(user)

    def leave(self, key, user=None, handler=None):
        """*user* (a DeviceTab; None for a handler no tab took) no longer uses
        *key*, through *handler*. Returns the handler to drop the connection
        with once this app made it and no open tab uses it, else None."""
        if key is None:
            return None
        with self._lock:
            users = self._users.get(key)
            if users is not None:
                if user is not None:
                    users.discard(user)
                if not users:
                    del self._users[key]
            if key[0]:  # a remote server: its other users may rely on it
                return None
            if getattr(handler, "owns_connection", False):
                self._made_here[key] = handler
            if key in self._users:
                return None
            return self._made_here.pop(key, None)


_CONNECTIONS = _Connections()


def _connection_key(handler):
    """*handler*'s ``_Connections`` key, or None (no target, or a stand-in)."""
    return _Connections.key(getattr(handler, "config", None), getattr(handler, "serial", None))


def _disconnect_unless_shared(handler) -> None:
    """``adb disconnect`` *handler*'s target (blocking). A local server shared
    with other machines (``nikshbridge adb serve``) keeps it: they may be using it.

    Only while the local server answers, and under the lock its one stopper
    (``tools.kill_adb_server``) holds: ``adb disconnect`` starts a server when
    none answers, so one that ran just after the exit (or a restart) stopped
    the server started a new one, and that adb.exe outlived NikShBridge.  A
    server that is down has no connection left to drop anyway."""
    try:
        from .. import tools

        config = handler.config
        if config.adb_server_host:
            return  # never on a remote server: its other users rely on it
        port = config.adb_server_port
        lock = tools.adb_server_lock()
    except Exception:
        return
    try:
        getattr(handler, "adb_path", None)  # resolved now, never under the lock
    except Exception:
        pass
    with lock:
        try:
            if not tools.is_adb_server_alive(port=port):
                return
        except Exception:
            return
        try:
            from ..devices import server_is_shared

            if server_is_shared(port):
                return
        except Exception:
            pass
        try:
            handler.disconnect()
        except Exception:
            pass


def _drop_connection_later(handler, after=()) -> None:
    """Disconnect *handler*'s target once the QThreads in *after* have finished
    (they may still use the connection, and a reconnect among them could make
    it again). With *after*, call it on the UI thread.

    Never on the UI thread: against a server that stopped answering it froze
    the window.  A daemon thread, not a QThread: a QThread still running when
    the app exits aborts it.  The workers are waited for through their
    ``finished`` signals, never ``QThread.wait()`` from another thread, which
    raced their deleteLater."""
    from .qtutil import thread_running

    waiting = [worker for worker in after if thread_running(worker)]
    started = []

    def start():
        if not started:
            started.append(True)
            threading.Thread(target=_disconnect_unless_shared, args=(handler,),
                             name="nikshbridge-disconnect", daemon=True).start()

    def finished(worker):
        if worker in waiting:
            waiting.remove(worker)
        if not waiting:
            start()

    for worker in list(waiting):
        worker.finished.connect(lambda w=worker: finished(w))
    for worker in list(waiting):  # ended before its signal was connected
        if not thread_running(worker):
            finished(worker)
    if not waiting:
        start()


def _release_connection(handler) -> None:
    """Let go of a handler no tab took (a cancelled, failed or superseded connect)."""
    drop = _CONNECTIONS.leave(_connection_key(handler), None, handler)
    if drop is not None:
        _drop_connection_later(drop)


class _ConnectThread(QThread):
    ok = Signal(object, object)
    fail = Signal(str)
    # The handler's engine diagnostics ("[DEBUG] $ adb …", "… failed: …" from
    # ADBHandler._guard): log panel only, never a notification — the panel
    # that ran a failing command reports it itself.
    trace = Signal(str)
    # (handler, probe result): the rest of the connect-time probe, after ``ok``
    details = Signal(object, object)

    IDENTITY_TIMEOUT = 1.5

    def __init__(self, cfg, *, fetch_identity: bool = True, gate=None, known_state=None):
        super().__init__()
        self.cfg = cfg
        self.fetch_identity = bool(fetch_identity)
        self.gate = gate
        # The main window's device tracker on the target (DeviceTab.start_connect):
        # "device" spares the connect its wait-for-device and get-state.
        self.known_state = known_state
        self._probe = None
        self._cancelled = False
        # Set by cancel(): the engine kills an `adb connect` or `wait-for-device`
        # still waiting, instead of it running on behind a closed tab.
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancelled = True
        self._cancel_event.set()
        probe = self._probe
        if probe is not None:
            probe.close()  # never leave the probe's adb shell behind a closed tab

    def _make_handler(self):
        """The tab's handler. Its engine log lines go to ``trace``: the log
        panel, never a notification."""
        return ADBHandler(
            self.cfg,
            safe=True,
            log_callback=lambda m: None if self._cancelled else self.trace.emit(m),
        )

    def run(self):
        try:
            if self._cancelled:
                return
            h = self._make_handler()
            res = h.connect(known_state=self.known_state, cancel=self._cancel_event)
            if self._cancelled:
                _release_connection(h)  # only a connection it made, that no tab uses
                return
            if isinstance(res, OperationResult) and not res.success:
                # `adb connect` may have made the connection before the connect
                # failed (a device that never authorised this PC, or stayed
                # offline).  A retry's is then answered "already connected" and
                # owns nothing, so this handler remains the one to drop it
                # with, once the last tab on the device has closed.
                _release_connection(h)
                self.fail.emit(str(res.error))
                return
            if not self.fetch_identity:
                # A terminal-only duplicate needs no device profile.
                self.ok.emit(h, None)
                return
            self._probe_and_emit(h)
        except Exception as exc:
            self.fail.emit(f"{type(exc).__name__}: {exc}")

    def _probe_and_emit(self, handler):
        """One adb shell for identity, prompt, device kind and displays.

        ``ok`` goes out as soon as the identity sections are in (at most
        ``IDENTITY_TIMEOUT`` s, as the old quick-identity call), so the tab,
        its title and banner never wait for the slower feature list; the rest
        follows as ``details`` from the same process.  The probe is quiet: a
        phone that is slow right after connecting gets a plain banner, not an
        error popup.
        """
        probe = _DeviceProbe(handler)
        self._probe = probe
        emitted = []

        def identity(payload):
            if not self._cancelled:
                emitted.append(True)
                self.ok.emit(handler, dict(payload, _probe_pending=True))

        if self._cancelled:  # cancel() ran before the probe existed
            probe.close()
        try:
            result = probe.run(gate=self.gate, on_identity=identity,
                               identity_timeout=self.IDENTITY_TIMEOUT)
        except Exception as exc:
            # The device is connected: a probe failure must never reach
            # run()'s handler and turn into "Connect failed".
            probe.close()
            if not emitted:
                identity({})
            result = {"info": None, "prompt": None, "displays": None,
                      "error": f"{type(exc).__name__}: {exc}"}
        if self._cancelled:
            if not emitted:  # the tab never got this handler
                _release_connection(handler)
            return
        self.details.emit(handler, result)


class _ProbeThread(QThread):
    """Run the connect-time :class:`_DeviceProbe` for a tab that was handed a
    handler directly (not through its own connect worker), or again when the
    first probe got no device profile, or one without the feature list."""

    details = Signal(object)

    def __init__(self, handler, gate=None):
        super().__init__()
        self.probe = _DeviceProbe(handler)
        self.gate = gate
        self._cancelled = False

    def cancel(self):
        self._cancelled = True
        self.probe.close()

    def run(self):
        # The details are optional: a failure is a result like any other (as
        # in _ConnectThread._probe_and_emit), never an exception that reaches
        # the global error popup while the tab waits for details forever.
        try:
            result = self.probe.run(gate=self.gate)
        except Exception as exc:
            self.probe.close()
            result = {"info": None, "prompt": None, "displays": None,
                      "error": f"{type(exc).__name__}: {exc}"}
        if not self._cancelled:
            self.details.emit(result)


def _server_runs(port) -> bool:
    """Whether this PC's adb server answers (its socket only)."""
    from .. import tools

    return tools.is_adb_server_alive(port=port)


def _state_if_served(handler):
    """*handler*'s device state, or None when this PC's adb server has gone:
    ``adb get-state`` would start one, a tab at a time, while the main window
    starts it for all of them."""
    if not _server_runs(handler.config.adb_server_port):
        return None
    return handler.get_state()


class _ReconnectThread(QThread):
    """Wait for a device to become fully shell-ready after a transport reset.

    The wait has no end while it is wanted (cancel() ends it): after *timeout*
    seconds it says so once (``long``) and goes on, a little slower.  A network
    device is asked with a plain TCP connection first: ``adb connect`` to one
    that is off holds on for 20 seconds, and misses the moment it is back."""
    done = Signal(bool)
    long = Signal()

    PROBE_S = 1.0  # for a device in the network to take a connection
    CONNECT_S = 8.0  # for adb's own, once it does
    SLOWER = ((60.0, 2.0), (300.0, 5.0))  # after so many seconds: at least so far apart

    def __init__(self, handler, timeout=180, *, initial_delay=3.0, poll_interval=2.0):
        import threading

        super().__init__()
        self.handler = handler
        self.timeout = timeout
        self.initial_delay = initial_delay
        self.poll_interval = poll_interval
        self._cancelled = threading.Event()
        self._wake = threading.Event()  # set by cancel() and try_now()
        self._deadline = None  # set once the polling starts
        # Says whether the adb server runs, where the main window starts it
        # again should it die: a poll here would start one of adb's own.
        self.served = None

    def cancel(self):
        """Stop waiting; a closed tab must not keep re-connecting its device.

        No adb command starts after this (one that is running ends by
        itself), and nothing is reported: a tab held for an ADB restart ends
        its wait this way, and its next poll would have made adb start a
        server of its own."""
        self._cancelled.set()
        self._wake.set()

    def try_now(self):
        """Ask the device at once, not at the next turn (Reconnect, Shift+R)."""
        self._wake.set()

    def _pause(self, seconds) -> bool:
        """Wait *seconds*, or until :meth:`try_now`; True once cancelled."""
        self._wake.wait(seconds)
        if not self._cancelled.is_set():
            self._wake.clear()
        return self._cancelled.is_set()

    def time_left(self) -> float:
        """Seconds until this wait counts as long; all of them until it starts
        polling."""
        deadline = self._deadline
        return float(self.timeout) if deadline is None else max(0.0, deadline - time.time())

    def _answers(self, host, port) -> bool:
        """Whether *host* takes a TCP connection.  Behind another PC's adb
        server only that PC can tell: then adb is asked straight away."""
        import socket

        if getattr(getattr(self.handler, "config", None), "adb_server_host", None):
            return True
        try:
            socket.create_connection((host, int(port)), timeout=self.PROBE_S).close()
            return True
        except (OSError, ValueError):
            return False

    def _connect(self, host, port) -> None:
        """``adb connect``, and a connection that adb still holds from before
        the device went away is dropped first: it stays "offline"."""
        connect = getattr(self.handler, "_adb_connect", None)
        if connect is None:
            self.handler.connect_tcp(host, port, safe=True)
            return
        from ..config import format_host_port

        target = format_host_port(host, int(port))
        if connect(target, self.CONNECT_S, cancel=self._cancelled) != "already":
            return
        if self.handler.get_state() in ("offline", None) and not self._cancelled.is_set():
            self.handler._run_global(["disconnect", target], timeout=5, check=False)
            if not self._cancelled.is_set():
                connect(target, self.CONNECT_S, cancel=self._cancelled)

    def run(self):
        from ..results import OperationResult

        # A reboot genuinely needs time to disappear.  An ADB-server restart
        # does not: it only needs the new server to re-enumerate USB, which is
        # normally available within a few hundred milliseconds.
        if self.initial_delay and self._pause(self.initial_delay):
            return
        began = time.time()
        self._deadline = began + self.timeout
        host = getattr(getattr(self.handler, "config", None), "host", None)
        port = getattr(getattr(self.handler, "config", None), "port", 5555)
        cancelled, said = self._cancelled.is_set, False

        while not cancelled():
            if not said and time.time() >= self._deadline:
                said = True
                self.long.emit()
            waited = time.time() - began
            apart = max([self.poll_interval] + [gap for after, gap in self.SLOWER if waited >= after])
            if self.served is not None and not self.served():
                if self._pause(self.poll_interval):
                    return
                continue
            try:
                there = True
                if host:
                    there = self._answers(host, port)
                    if there and not cancelled():
                        try:
                            self._connect(host, port)
                        except Exception:
                            pass
                # (cancel() while one adb command runs: the next is not started)
                if (there and not cancelled() and self.handler.get_state() == "device"
                        and not cancelled()):
                    res = self.handler.shell("echo 1", timeout=3, safe=True)
                    if isinstance(res, OperationResult) and res.success and res.value.ok:
                        if not self._cancelled.wait(0.5):
                            self.done.emit(True)
                        return
            except Exception:
                pass
            if self._pause(apart):
                return


class _PromptThread(QThread):
    """Ask the device shell who and where it is, without blocking the UI.

    The prompt copies the device's own ``user@host`` (``root@adelegg``,
    ``shell@V2318``): the user from ``id -un`` and the host the way Android's
    shell sets ``HOSTNAME``, falling back to ``ro.product.device``. The
    friendly model name is for the banner, not the prompt.
    """
    ready = Signal(bool, str)

    COMMAND = 'echo "$(id -u)|$(id -un 2>/dev/null)|${HOSTNAME:-$(getprop ro.product.device)}"'

    def __init__(self, handler):
        super().__init__()
        self.handler = handler

    @staticmethod
    def parse(text):
        """``"0|root|adelegg"`` -> ``(True, "root@adelegg")``; ``(root, "")`` if unknown."""
        lines = (text or "").strip().splitlines()
        parts = [part.strip() for part in lines[-1].split("|")] if lines else []
        if len(parts) != 3 or not parts[0].isdigit():
            return False, ""
        uid, user, host = parts
        root = uid == "0"
        if not host:
            return root, ""
        return root, f"{user or ('root' if root else 'shell')}@{host}"

    def run(self):
        root, identity = False, ""
        try:
            res = self.handler.shell(self.COMMAND, timeout=3.0, safe=True)
            value = res.value if isinstance(res, OperationResult) else res
            ok = not isinstance(res, OperationResult) or res.success
            if ok and value is not None and value.ok:
                root, identity = self.parse(value.text)
        except Exception:
            pass
        self.ready.emit(root, identity)


class _DeviceProbe:
    """Everything a new device tab asks the device, in ONE ``adb shell``.

    Opening a tab used to start five short adb processes beside the
    interactive shell (quick identity, the prompt's ``user@host``, a full
    ``getprop`` dump, the device-kind script and a display scan), three of
    them at the same moment.  This script prints the same facts as delimited
    sections of one stream: the prompt and build properties come first (the
    tab title, banner and prompt need nothing else), then the feature list,
    ``wm size`` and the display list.  Parsing reuses the engine's own
    ``classify_device`` and ``parse_display_info``.

    Plain Python (no Qt): :meth:`run` blocks, so call it from a worker.
    """

    MARK = "__nikshbridge_probe_{}__"
    SECTIONS = ("prompt", "props", "kind", "displays", "end")
    # The first six are quick_identity's fields, in its order.
    PROPS = (
        "ro.product.manufacturer",
        "ro.product.model",
        "ro.build.version.release",
        "ro.build.version.sdk",
        "ro.product.device",
        "ro.product.cpu.abi",
        "ro.product.brand",
        "ro.product.name",
        "ro.build.display.id",
        "ro.serialno",
        "ro.build.characteristics",
    )
    IDENTITY_KEYS = ("manufacturer", "model", "android_version", "sdk", "device", "abi")
    # device_info's getprop (20 s) and device_kind (20 s) limits, as one budget.
    TIMEOUT = 25.0
    _PROP_RE = re.compile(r"\[(.+?)\]:\s*\[(.*)\]")

    def __init__(self, handler):
        self.handler = handler
        self.sections = {}
        self.error = ""
        self._marks = {self.MARK.format(name): name for name in self.SECTIONS}
        self._current = None
        self._lines = queue.Queue()
        self._lock = threading.Lock()
        self._proc = None
        self._eof = False
        self._closed = False

    @classmethod
    def script(cls) -> str:
        mark = cls.MARK.format
        return "; ".join((
            f"echo {mark('prompt')}",
            _PromptThread.COMMAND,
            f"echo {mark('props')}",
            f'for p in {" ".join(cls.PROPS)}; do echo "[$p]: [$(getprop $p)]"; done',
            f"echo {mark('kind')}",
            ADBHandler._KIND_SCRIPT,
            f"echo {mark('displays')}",
            # list_displays(method="adb"): dumpsys only when cmd lists nothing
            'd="$(cmd display get-displays 2>/dev/null)"; case "$d" in '
            '*DisplayInfo*) echo "$d" ;; *) dumpsys display 2>/dev/null ;; esac',
            f"echo {mark('end')}",
        ))

    # ---- the process ----
    def run(self, gate=None, on_identity=None, identity_timeout=1.5) -> dict:
        """Run the probe and return :meth:`result`.

        *on_identity(payload)* is called exactly once: when the prompt and
        property sections are complete, after *identity_timeout* seconds, or
        at once when the probe can't run (so a caller never waits on it).

        Whatever happens on the way, even an error in the first read, the
        probe's adb process ends and the tab's adb slot is given back: a slot
        kept by a failed probe held up every later background command.
        """
        slot = started = False
        try:
            try:
                if gate is not None:
                    gate.acquire()
                    slot = True
                started = self.start()
                if started:
                    self.read_until("kind", identity_timeout)
            except _GateClosed as exc:
                self.error = str(exc)
            if on_identity is not None:
                on_identity(self.identity_payload())
            if started:
                self.read_until("end", self.TIMEOUT)
        finally:
            self.close(wait=2.0)
            if slot:
                gate.release()
        return self.result()

    def start(self) -> bool:
        with self._lock:
            if self._closed:
                self._eof = True
                return False
        try:
            proc = self.handler.popen(["shell", self.script()])
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self._eof = True
            return False
        with self._lock:
            self._proc = proc
            closed = self._closed
        if closed:
            self._kill(proc)
            self._eof = True
            return False
        threading.Thread(
            target=self._pump, args=(proc,), name="nikshbridge-device-probe", daemon=True
        ).start()
        return True

    def _pump(self, proc) -> None:
        tail = b""
        try:
            read = getattr(proc.stdout, "read1", None) or proc.stdout.read
            while True:
                chunk = read(65536)
                if not chunk:
                    break
                lines = (tail + chunk).split(b"\n")
                tail = lines.pop()
                for line in lines:
                    self._lines.put(line)
        except (OSError, ValueError, AttributeError):
            pass  # pipe closed by close()
        if tail:
            self._lines.put(tail)
        self._lines.put(None)

    def read_until(self, section, timeout) -> bool:
        """Consume output until *section* has started; False at EOF, on
        :meth:`close` or after *timeout* seconds."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while section not in self.sections:
            if self._eof or self._closed:
                return False
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            try:
                raw = self._lines.get(timeout=min(left, 0.2))
            except queue.Empty:
                continue
            if raw is None:
                self._eof = True
                return False
            line = raw.decode("utf-8", "replace").rstrip("\r")
            name = self._marks.get(line.strip())
            if name is not None:
                self._current = name
                self.sections[name] = []
            elif self._current is not None:
                self.sections[self._current].append(line)
        return True

    def close(self, wait: float = 0.0) -> None:
        """End the probe's adb process (idempotent, any thread)."""
        with self._lock:
            self._closed = True
            proc = self._proc
        if proc is None:
            return
        if wait:
            try:
                proc.wait(timeout=wait)
            except Exception:
                pass
        # the probe's own worker (it waited) can afford to reap it as well
        self._kill(proc, reap=bool(wait))

    @staticmethod
    def _kill(proc, reap: bool = False) -> None:
        """Kill the probe's adb and close its output, so the pump returns."""
        from ..proctree import stop_process

        stop_process(proc, grace=0, close_pipes=True, reap=reap)

    # ---- parsing ----
    def props(self) -> dict:
        found = {}
        for line in self.sections.get("props", ()):
            match = self._PROP_RE.match(line.strip())
            if match:
                found[match.group(1)] = match.group(2)
        return found

    def prompt(self):
        """``(root, "user@host")`` once the prompt section is complete, else None."""
        if "props" not in self.sections:
            return None
        return _PromptThread.parse("\n".join(self.sections["prompt"]))

    def quick_identity(self) -> dict:
        """``ADBHandler.quick_identity()``'s dict, or {} before the properties are in."""
        if "kind" not in self.sections:
            return {}
        props = self.props()
        ident = {key: props.get(prop, "") for key, prop in zip(self.IDENTITY_KEYS, self.PROPS)}
        return ident if (ident["manufacturer"] or ident["model"]) else {}

    def identity_payload(self) -> dict:
        """What ``_ConnectThread.ok`` carries: quick identity and the prompt."""
        quick = self.quick_identity()
        payload = dict(quick, _quick_identity=True) if quick else {}
        prompt = self.prompt()
        if prompt is not None:
            payload["_prompt"] = prompt
        return payload

    def device_info(self):
        """``ADBHandler.device_info()``'s dict, or None when no properties came back."""
        if "kind" not in self.sections:
            return None
        props = self.props()
        if not any(props.get(p) for p in self.PROPS[:4]):
            return None
        characteristics = props.get("ro.build.characteristics", "")
        info = {
            "serial": getattr(self.handler, "serial", None) or props.get("ro.serialno", ""),
            "model": props.get("ro.product.model", ""),
            "brand": props.get("ro.product.brand", ""),
            "name": props.get("ro.product.name", ""),
            "device": props.get("ro.product.device", ""),
            "manufacturer": props.get("ro.product.manufacturer", ""),
            "android_version": props.get("ro.build.version.release", ""),
            "sdk": props.get("ro.build.version.sdk", ""),
            "build_id": props.get("ro.build.display.id", ""),
            "abi": props.get("ro.product.cpu.abi", ""),
            "characteristics": characteristics,
            "automotive": "automotive" in characteristics,
        }
        if "displays" in self.sections:  # the feature list / wm size section is complete
            kind = ADBHandler.classify_device("\n".join(self.sections["kind"]))
            ADBHandler.merge_kind(info, kind)
        return info

    def displays(self):
        """``list_displays(method="adb")``'s list, or None when the scan didn't finish."""
        if "end" not in self.sections:
            return None
        return ADBHandler.parse_display_info("\n".join(self.sections["displays"]))

    def has_feature_list(self) -> bool:
        """Whether the device listed its features.  One that is still starting
        (adbd answers, its package service does not yet) lists none, and
        classifies as a phone whatever it is."""
        return "displays" in self.sections and any(
            line.strip().startswith("feature:") for line in self.sections["kind"]
        )

    def result(self) -> dict:
        info = self.device_info()
        error = ""
        if info is None:
            error = self.error or (
                "the device did not answer in time" if not self._eof
                else "the device returned no properties"
            )
        return {
            "info": info,
            "prompt": self.prompt(),
            "displays": self.displays(),
            "error": error,
            # False: a profile to ask for again (see DeviceTab._on_probe_details)
            "features": self.has_feature_list(),
        }


def choose_control_layout(width, height, aspect, side_width, strip_height, current="side", margin=1.08):
    """``"side"`` or ``"below"``: where the device controls go so the device
    screen (*aspect* = width / height) is shown largest in a *width* x *height*
    area. The current choice is kept unless the other is clearly (*margin*)
    larger, so resizing near the boundary doesn't flip back and forth."""
    aspect = aspect if aspect and aspect > 0 else 16.0 / 9.0
    side = min(max(0.0, width - side_width), max(0.0, height) * aspect)
    below = min(max(0.0, width), max(0.0, height - strip_height) * aspect)
    if current == "below":
        return "side" if side > below * margin else "below"
    return "below" if below > side * margin else "side"


def plan_side_layout(width, height, aspect, chrome, toolbar_width, options, *,
                     frame=4, screen_min=300):
    """Split a Device Control row between the screen card and the controls
    beside it: ``(screen_width, controls_width, columns)``.

    *chrome* is the screen card's height above the picture with a one-row
    toolbar, *toolbar_width* the width that toolbar needs, and *options* the
    controls' ``(columns, narrowest, widest, height)`` layouts (see
    ``ControlsPanel.layout_options``; widths and heights of the whole card).

    * The screen card asks for the width its picture can use at this height —
      and at least its one-row toolbar, since every wrapped toolbar row costs
      the picture height.
    * The controls take the fewest columns that show every control without
      scrolling (fewer, fuller columns instead of a wide panel with empty space
      below it), or else the most columns that fit; each column stops growing
      at the panel's comfortable maximum.
    * Whatever is left goes to the screen card, which centres the picture.
    """
    aspect = aspect if aspect and aspect > 0 else 16.0 / 9.0
    width, height = max(0, int(width)), max(0, int(height))
    options = sorted(options) or [(1, 340, 400, 0)]
    first = options[0]
    picture = int(max(0, height - chrome) * aspect) + frame
    wanted = max(picture, int(toolbar_width), screen_min)
    wanted = min(wanted, max(screen_min, width - first[1]))  # one column always fits
    room = width - wanted
    fitting = [option for option in options if option[1] <= room] or [first]
    unscrolled = [option for option in fitting if option[3] <= height]
    columns, narrowest, widest, _height = unscrolled[0] if unscrolled else fitting[-1]
    controls = max(narrowest, min(widest, room))
    controls = max(1, min(controls, width - min(screen_min, width // 2)))
    return width - controls, controls, columns


class _ControlView(QWidget):
    """Device Control: the device screen with its controls beside or below it.

    The controls go wherever the screen ends up larger for this window and the
    screen's shape (choose_control_layout): a portrait phone keeps them at the
    side, a wide head-unit screen in a wide window gets them as a strip below.
    Beside the screen, plan_side_layout sizes both cards: the picture as large
    as the height allows with a one-row screen toolbar, the controls in the
    fewest comfortable columns that need no scrolling, and any spare width
    around the picture.

    Maximize view (the screen toolbar, Esc to restore) hides the controls so
    the screen card fills the tab; restoring brings back exactly what was shown.

    Too narrow for the screen and the narrowest controls column side by side
    (a split-view pane, a narrow host area), the controls fold by themselves
    and come back once there is room; shown by hand meanwhile, the screen gets
    smaller to make room for them.  Nothing is cut off (7.1.0).
    """

    SIDE_WIDTH = 360  # the controls' single-column width
    STRIP_MAX = 0.45  # a strip never takes more than this share of the height
    # Until the cards are laid out and can be measured: the controls card's
    # caption, and a card's border + margin on both sides.
    CARD_TITLE = 35
    CARD_FRAME = 4

    def __init__(self, mirror, screen_card, controls, controls_card, parent=None, toggle=None):
        """*mirror* and *controls* may come later (:meth:`attach`): the cards
        can be put in their place first, and the pages built inside them."""
        super().__init__(parent)
        self.mirror = None
        self.screen_card = screen_card
        self.controls = None
        self.controls_card = controls_card
        self.toggle = None  # the screen toolbar's show/hide-controls button
        self.mode = "side"
        self._user_sized = False
        self._applying = False
        self._controls_wanted = True  # the user's latest show/hide choice
        self._maximized = False
        # Maximize view hides the controls until the user asks for them again
        self._max_hides_controls = False
        # Too narrow for the screen and the controls: they fold (see _check_narrow)
        self._narrow_hides_controls = False
        # shown by hand while too narrow: the screen card's minimum gives way
        self._narrow_forced = False
        self._screen_min = None  # the screen card's own minimum width

        self.split = QSplitter(Qt.Horizontal)
        self.split.setHandleWidth(6)
        self.split.addWidget(screen_card)
        self.split.addWidget(controls_card)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setSizes([700, self.SIDE_WIDTH])
        self.split.setChildrenCollapsible(False)
        self.split.splitterMoved.connect(self._on_splitter_moved)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.split)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._apply)
        if mirror is not None:
            self.attach(mirror, controls, toggle)

    def attach(self, mirror, controls, toggle=None) -> None:
        """The screen (a MirrorPanel in the screen card) and the controls (a
        ControlsPanel in the controls card)."""
        self.mirror = mirror
        self.controls = controls
        self.toggle = toggle
        mirror.display_shape_changed.connect(self.schedule_layout)
        mirror.toolbar_changed.connect(self.schedule_layout)
        mirror.max_view_changed.connect(self.set_maximized)
        if toggle is not None:
            toggle.toggled.connect(self.set_controls_visible)
        self._sync_controls()

    # ---- showing and hiding the controls ----
    def controls_visible(self) -> bool:
        """Whether the controls panel is shown: the user's choice, unless
        Maximize view hid the controls and the user hasn't asked for them since,
        or the view is too narrow for them (see :meth:`_check_narrow`)."""
        return (self._controls_wanted and not self._max_hides_controls
                and not self._narrow_hides_controls)

    def set_controls_visible(self, visible) -> None:
        """The user's Show / Hide controls choice. It works while maximized too
        (the view stays maximized) and is what Restore view keeps.  Shown while
        the view is too narrow, the screen makes room for the controls."""
        self._controls_wanted = bool(visible)
        self._max_hides_controls = False
        self._narrow_hides_controls = False
        need = self.needed_width()
        self._set_narrow_forced(bool(visible) and bool(need) and self.width() < need)
        self._sync_controls()

    # ---- room for the screen and the controls side by side ----
    def _screen_min_width(self) -> int:
        if self._screen_min is None:
            self._screen_min = self.screen_card.minimumWidth()
        return self._screen_min

    def _narrowest_controls(self) -> int:
        """The controls card's narrowest width (one column), 0 while unknown."""
        if self.controls is None:
            return 0
        try:
            options = self._controls_options()
        except Exception:  # (a controls page that cannot measure itself yet)
            return 0
        return min((option[1] for option in options), default=0)

    def needed_width(self) -> int:
        """The width this view needs for its screen and its narrowest controls
        column side by side, margins included (0 while it cannot tell)."""
        narrowest = self._narrowest_controls()
        if not narrowest:
            return 0
        margins = self.layout().contentsMargins()
        return (self._screen_min_width() + narrowest + self.split.handleWidth()
                + margins.left() + margins.right())

    def minimumSizeHint(self):  # noqa: N802 (Qt's name)
        """Without the controls' width while they stand beside the screen:
        they fold where there is none.  Counted, they held the window at a
        width they would have folded in, with another page on screen too."""
        least = super().minimumSizeHint()
        if self.mode == "side" and not self._narrow_forced and self.controls is not None:
            margins = self.layout().contentsMargins()
            screen = max(self._screen_min_width(), self.screen_card.minimumSizeHint().width())
            least.setWidth(min(least.width(), screen + margins.left() + margins.right()))
        return least

    def _set_narrow_forced(self, forced: bool) -> None:
        """Let the screen card get narrower than its minimum while the user
        shows the controls in a view too narrow for both (or stop that)."""
        if forced:
            margins = self.layout().contentsMargins()
            room = (self.width() - margins.left() - margins.right()
                    - self.split.handleWidth() - self._narrowest_controls())
            self.screen_card.setMinimumWidth(max(160, min(self._screen_min_width(), room)))
        elif self._narrow_forced:
            self.screen_card.setMinimumWidth(self._screen_min_width())
        self._narrow_forced = bool(forced)

    def _check_narrow(self) -> None:
        """Fold the controls while the view is too narrow for the screen and the
        controls side by side, and bring them back once it is wide enough."""
        need = self.needed_width()
        if not need or self.mode == "below" or self.width() < 50:
            return
        if self.width() < need:
            if (self._controls_wanted and not self._narrow_hides_controls
                    and not self._narrow_forced and not self._max_hides_controls):
                self._narrow_hides_controls = True
                self._sync_controls()
            elif self._narrow_forced:
                self._set_narrow_forced(True)  # (the room changed)
        elif self._narrow_hides_controls or self._narrow_forced:
            self._narrow_hides_controls = False
            self._set_narrow_forced(False)
            self._sync_controls()

    def set_maximized(self, on) -> None:
        """Maximize view: the screen card fills the tab; off shows the
        controls as the user last chose."""
        on = bool(on)
        if on == self._maximized:
            return
        self._maximized = on
        self._max_hides_controls = on
        self._sync_controls()
        if not on:
            self._check_narrow()  # restored into a pane too narrow for both

    def _sync_controls(self) -> None:
        shown = self.controls_visible()
        self.controls_card.setVisible(shown)
        toggle = self.toggle
        if toggle is not None:
            # the button always says what a click does next, maximized or not
            toggle.blockSignals(True)
            toggle.setChecked(shown)
            toggle.blockSignals(False)
            text = "Hide controls" if shown else "Show controls"
            toggle.setText(text)
            toggle.setAccessibleName(text)
            toggle.setToolTip(
                "Hide the device controls panel" if shown else "Show the device controls panel"
            )
        self.schedule_layout()
        QTimer.singleShot(0, self.mirror._fit)

    # ---- layout ----
    def schedule_layout(self, *_args):
        self._timer.start(40)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._check_narrow()
        self.schedule_layout()

    def showEvent(self, event):  # noqa: N802 (Qt's name)
        super().showEvent(event)
        self.schedule_layout()  # (judged again with the room it has once shown)

    def _on_splitter_moved(self, *_args):
        if not self._applying:
            self._user_sized = True  # respect a dragged divider until the mode changes

    def _card_frame(self) -> int:
        """Width a card adds around its page (border and margin, both sides)."""
        card, inner = self.screen_card, self.mirror
        if card.width() > 1 and inner.width() > 1 and card.width() > inner.width():
            return card.width() - inner.width()
        return self.CARD_FRAME

    def _card_title(self) -> int:
        card, inner = self.controls_card, self.controls
        if card.height() > 1 and inner.height() > 1 and card.height() > inner.height():
            return card.height() - inner.height() - self._card_frame()
        return self.CARD_TITLE

    def _controls_options(self):
        """The controls' column layouts as card sizes (frame and caption added)."""
        frame, title = self._card_frame(), self._card_title()
        return [
            (columns, narrowest + frame, widest + frame, height + title + frame)
            for columns, narrowest, widest, height in self.controls.layout_options()
        ]

    def _apply(self):
        # Judged again once laid out: the fold was judged at a resize only, and
        # one before the controls could measure themselves left them folded
        # in a view wide enough for both (930 x 522, with 1.2.0's larger text)
        self._check_narrow()
        width, height = self.split.width(), self.split.height()
        if (self.mirror is None or width < 200 or height < 150
                or not self.controls_card.isVisibleTo(self)):
            return
        aspect = self.mirror.display_aspect()
        frame = self._card_frame()
        toolbar = self.mirror.toolbar_width() + frame
        # the picture's height with a one-row toolbar (+ the screen card's frame)
        chrome = self.mirror.chrome_height(toolbar - frame) + frame
        handle = self.split.handleWidth()
        strip = min(
            self.controls.content_height(width, strip=True) + self._card_title() + frame,
            int(height * self.STRIP_MAX),
        )
        mode = choose_control_layout(
            width - handle, height - chrome, aspect, self.SIDE_WIDTH, strip + handle, current=self.mode
        )
        self._applying = True
        try:
            if mode != self.mode:
                self.mode = mode
                self._user_sized = False
                self.split.setOrientation(Qt.Vertical if mode == "below" else Qt.Horizontal)
                self.controls.set_strip(mode == "below")
            if not self._user_sized:
                if mode == "below":
                    self.split.setSizes([max(1, height - strip - handle), strip])
                else:
                    def plan(toolbar):
                        return plan_side_layout(
                            width - handle, height, aspect, chrome, toolbar,
                            self._controls_options(), screen_min=self.screen_card.minimumWidth())

                    screen, controls, columns = plan(toolbar)
                    # Screenshot, Record and Maximize with their names, unless
                    # the controls would lose a column for it and have to scroll
                    named = self.mirror.toolbar_width(names=True) + frame
                    if screen < named:
                        wider = plan(named)
                        tall = {option[0]: option[3] for option in self._controls_options()}
                        if wider[0] >= named and (wider[2] >= columns
                                                  or tall.get(wider[2], 0) <= height):
                            screen, controls, columns = wider
                    self.split.setSizes([screen, controls])
        finally:
            self._applying = False
        QTimer.singleShot(0, self.mirror._fit)


class _StatePill(QLabel):
    """Connection state badge in the device header.

    Callers keep setting full sentences ("Connected — Pixel 7"); the pill shows
    the short state before " — ", keeps the sentence as its tooltip, and picks
    an ok / warn / error tint from the wording.
    """

    _ERROR_WORDS = ("fail", "timed out", "didn't come back", "lost", "error")
    _WARN_WORDS = ("connecting", "reconnecting", "rebooting", "rebooted", "restarting", "waiting")

    def __init__(self, text="", on_state=None):
        super().__init__()
        self.setObjectName("statePill")
        self._on_state = None
        self.setText(text)
        self._on_state = on_state  # told of each change of state from now on

    def setText(self, text):
        text = str(text or "")
        lowered = text.lower()
        if any(word in lowered for word in self._ERROR_WORDS):
            state = "error"
        elif any(word in lowered for word in self._WARN_WORDS):
            state = "warn"
        elif lowered.startswith("connected"):
            state = "ok"
        else:
            state = ""
        super().setText(text.split(" — ", 1)[0])
        self.setToolTip(text)
        self._full_text = text
        if self.property("state") != state:
            self.setProperty("state", state)
            self.style().unpolish(self)
            self.style().polish(self)
            if self._on_state is not None and state:
                self._on_state(state)

    def full_text(self):
        return self._full_text


class _LazyPage(QWidget):
    """A section page that is built the first time it is shown.

    Logcat, Files, Apps and Phone hold widgets, caches and (for Files)
    start-up workers that an unvisited page never needs.  This
    holder is the persistent page object for the tab order and split view;
    :attr:`page` is the real panel once built.  *factory(parent)* builds it
    inside the holder: a page built elsewhere and then moved in had the
    stylesheet applied to all of it again.
    """

    def __init__(self, factory, parent=None):
        super().__init__(parent)
        self._factory = factory
        self.page = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

    def ensure_built(self, *, show_now=True):
        """Build the page now if it wasn't yet; returns it (None once released)."""
        if self.page is None and self._factory is not None:
            factory, self._factory = self._factory, None
            self.page = factory(self)
            self.layout().addWidget(self.page)
            if show_now and self.isVisible():
                self.page.show()
        return self.page

    def showEvent(self, event):
        super().showEvent(event)
        if self.page is None and self._factory is not None:
            # Built now, shown on the next turn of the event loop: Qt 6 crashes
            # when a new child is shown from inside its parent's show event.
            self.ensure_built(show_now=False)
            window_qtutil.single_shot(0, self, self._show_page)        # (not once it is deleted)

    def _show_page(self):
        page = self.page
        if page is not None and self.isVisible() and page.isHidden():
            page.show()

    def release(self):
        """Never build after the tab closed; returns the page if it was built."""
        self._factory = None
        return self.page


def _lazy_page(key):
    """``DeviceTab.logcat`` and friends: the real page, built on first use,
    so code that reads the attribute keeps working while unvisited pages cost
    nothing.  Missing (AttributeError) before the tab has connected."""

    def get(self):
        holder = self.__dict__.get("_lazy_pages", {}).get(key)
        if holder is None or (holder.page is None and holder._factory is None):
            raise AttributeError(key)  # (not there before the tab has connected)
        return holder.ensure_built()

    return property(get)


class Device:
    """The device of a session. The tab (:class:`.session.AdbSession`) has the widgets and these of its own:

    ``shell`` (the Terminal page), ``status``, ``log`` / ``trace`` / ``access_step`` (signals), ``_lazy_pages`` (key -> holder),
    ``show_subtab``, ``_enable_actions``, ``_offer_reconnect``, ``_show_reconnect``, ``_link``, ``_apply_phone_page``, ``_place_displays``."""

    # One-shot adb commands of one tab running at the same time (_AdbGate).
    ADB_SLOTS = 2
    # Built on first show (see _LazyPage); the Terminal and Remote are not.
    logcat = _lazy_page("logcat")
    files = _lazy_page("files")
    apps = _lazy_page("apps")
    phone = _lazy_page("phone")

    def _init_device(self, session: dict) -> None:
        self.handler = None
        self._threads = []
        self._ct = None
        self._started_connect = False
        self._rc = None
        self._automotive = False
        # a head unit's Phone page shows only when asked for (More > Phone page)
        self._phone_on_head_unit = bool(settings_mod.get("phone_page_on_head_units", False))
        self._sdk = None  # the device's Android API level, once it has said
        self._details = {}  # what its build says, once it has said
        self._reconnecting = False
        self._reboot_in_progress = False
        self._adb_restart_in_progress = False
        # Seconds a wait for the device still had when an ADB restart ended it
        # (or would have had, asked for during one): see prepare_for_adb_restart.
        self._parked_wait = None
        # adb root / unroot / make writable running: terminals are held
        self._adbd_busy = False
        self._access_declined = {}  # device folder -> when its write-access offer was declined
        self.access_step.connect(self._on_access_step)
        self._probe_thread = None
        # A probe that got no device profile is run once more (see _on_probe_details).
        self._probe_retried = False
        self._unfinished_profile = None  # a profile without its feature list, held for that repeat
        self._probe_retry_timer = QTimer(self)
        self._probe_retry_timer.setSingleShot(True)
        self._probe_retry_timer.timeout.connect(self._retry_probe)
        self._lazy_pages = {}
        self._adb_gate = _AdbGate(self.ADB_SLOTS)
        self._conn_key = None  # the network connection this tab uses (_Connections)
        self._device_dispatcher = None
        self._session_closed = False
        self._extra_files = {}  # more Files pages: name -> FileBrowser
        self._recovery = None  # a DeviceRecovery, with the first Files page
        # what the device tracker last said of the device (see note_tracked_devices)
        self._tracked = None

    def _new_connect_thread(self):
        """Create the connect worker, detaching (and parking) a previous one."""
        from .qtutil import park_thread, thread_running

        previous = self._ct
        if previous is not None:
            for sig in ("ok", "details", "fail", "trace"):
                try:
                    getattr(previous, sig).disconnect()
                except Exception:
                    pass
            if thread_running(previous):
                previous.cancel()
                park_thread(previous)
        cfg = config_from_session(self.session)
        self._ct = _ConnectThread(cfg, gate=self._adb_gate)
        self._ct.ok.connect(self._on_connected)
        self._ct.details.connect(self._on_probe_details)
        self._ct.fail.connect(self._on_fail)
        self._ct.trace.connect(self.trace)
        self._started_connect = False

    def start_connect(self):
        from .qtutil import thread_running

        if (
            not self._session_closed
            and self._ct is not None
            and not thread_running(self._ct)
            and not self._started_connect
        ):
            self._started_connect = True
            cfg = self._ct.cfg
            self._ct.known_state = self._tracked_state(cfg)
            # a tab still connecting counts as a user too: another tab closing
            # meanwhile must not disconnect the device under it
            self._use_connection(_Connections.key(cfg, cfg.target))
            self._ct.start()

    def _tracked_state(self, cfg):
        """What the window's device tracker (devices.DeviceWatch) last saw of
        *cfg*'s target ("device", "unauthorized", ...), or None. The tracker watches this PC's
        adb server, so a remote-server target never has one."""
        from ..tools import DEFAULT_ADB_SERVER_PORT

        if (
            cfg is None
            or not cfg.target
            or cfg.is_remote_server
            or cfg.adb_server_port != DEFAULT_ADB_SERVER_PORT
        ):
            return None
        from . import devices

        for device in devices.seen():
            if getattr(device, "serial", None) == cfg.target:
                return getattr(device, "state", None)
        return None

    def _use_connection(self, key) -> None:
        """This tab now uses *key*'s connection (see :class:`_Connections`)."""
        if key is None or key == self._conn_key:
            return
        _CONNECTIONS.leave(self._conn_key, self)
        _CONNECTIONS.use(key, self)
        self._conn_key = key

    def _leave_connection(self, handler):
        """The tab closes: stop using its connection. Returns the handler to
        drop that connection with, or None to leave it connected."""
        key, registered = _connection_key(handler), self._conn_key
        self._conn_key = None
        drop = _CONNECTIONS.leave(key, self, handler)
        if registered is not None and registered != key:
            drop = _CONNECTIONS.leave(registered, self) or drop
        return drop

    def _auto_start_connect(self):
        if not self._session_closed and not self._started_connect:
            self.start_connect()

    def reconnect_device(self):
        """Retry after a failed connect or a recovery reboot; while the session
        waits for the device already, ask it at once."""
        if self._session_closed:
            return
        if self._reconnecting:
            waiting = self._rc
            if waiting is not None:
                self.status.setText("Reconnecting… asking the device now")
                waiting.try_now()
            return
        self._show_reconnect(False)
        if self.handler is None:
            self.status.setText("Connecting…")
            self._new_connect_thread()
            self.start_connect()
            return
        self._reboot_in_progress = False
        self._wait_and_reconnect(manual=True)

    @staticmethod
    def _release_handler(handler):
        """Let go of a handler this tab will not use. Its connection is dropped
        (off the UI thread) only if it made it and no open tab uses it."""
        if handler is not None:
            _release_connection(handler)

    def _on_shell_lost(self):
        if self._reboot_in_progress:
            # The reboot flow deliberately closed the Android stream and owns
            # the one reconnect attempt. Do not race it from ReaderThread.
            return
        if self._adb_restart_in_progress:
            # MainWindow will start exactly one recovery attempt after the
            # replacement daemon is confirmed.  Retrying here races USB
            # enumeration and produces repeated "device not found" output.
            return
        if self._adbd_busy:
            # adbd restarts on purpose (adb root, making files writable):
            # _release_terminals brings every terminal back once it is done.
            return
        if self._session_closed or not self.handler:
            return
        import time

        # A transport that accepts the shell and drops it at once (unauthorized
        # or restricted IVI adbd) must not spin reconnect -> closed -> reconnect.
        now = time.monotonic()
        resets = [t for t in getattr(self, "_shell_resets", ()) if now - t < 30.0]
        if len(resets) >= 3:
            self._shell_resets = []
            self._wait_and_reconnect()
            return
        self._shell_resets = resets + [now]
        # ``get-state`` can block for seconds exactly when the device vanished,
        # so it never runs on the UI thread.
        handler = self.handler
        get_state = handler.get_state
        if self._window_mends_server(handler):
            get_state = lambda: _state_if_served(handler)  # noqa: E731
        run_job(
            self._threads,
            self._adb_gate.wrap(get_state),
            lambda state, h=handler: self._on_shell_lost_state(h, state),
            lambda _msg, h=handler: self._on_shell_lost_state(h, None),
        )

    def _window_mends_server(self, handler) -> bool:
        """Whether the device tracker starts this PC's adb server again should
        it have died (see devices.DeviceWatch.watches_adb_server)."""
        from . import devices

        config = getattr(handler, "config", None)
        if config is None or getattr(config, "adb_server_host", None):
            return False
        return devices.watches_adb_server(getattr(config, "adb_server_port", None))

    def _on_shell_lost_state(self, handler, state):
        if (
            self._session_closed
            or handler is not self.handler
            or self._reboot_in_progress
            or self._adb_restart_in_progress
            or self._adbd_busy
        ):
            return
        if state == "device" and hasattr(self, "shell"):
            self.log.emit("[INFO] Shell connection reset; restarting shell…")
            try:
                self.shell.reconnect()
            except Exception as exc:
                self.log.emit(f"[ERROR] shell reconnect: {exc}")
            # The device is back as far as the Logcat page is concerned too: a
            # capture that ended with the shell (the adb server went away)
            # waits for this to resume; one still running is left alone.
            self._logcat_recovery("resume_after_reconnect")
            # (adbd restarted, perhaps: the Files pages ask the device)
            self._files_recovery("returned")
            return
        self._end_screens_if_gone(handler, state)
        self._wait_and_reconnect()

    def _end_screens_if_gone(self, handler, state) -> None:
        """End the device's screens only when adb says it left: "unknown" is
        also the state of a healthy device whose adb server is slow, and its
        screens run on.  (One that hangs meanwhile is the watch's: scrcpy_watch.)"""
        if state in ("offline", "recovery", "sideload", "bootloader"):
            self._screens_device_gone()
            return
        ask = getattr(handler, "has_left", None)
        if state not in (None, "unknown") or not callable(ask):
            return

        def answered(left):
            if left is True and handler is self.handler and not self._session_closed:
                self._screens_device_gone()

        run_job(self._threads, self._adb_gate.wrap(ask), answered, lambda _message: None)

    def _screens_device_gone(self) -> None:
        """The device rebooted or was unplugged: the screens embedded in any
        page of this window (this tab, another tab of the device, the Screens
        page) end at once (MirrorPanel.device_gone), each on a worker."""
        device = screen_registry.device_key(self.handler)
        if device is not None:
            screen_registry.registry().device_gone.emit(device)
            return
        for page in (self.__dict__.get("mirror_tab"), self.__dict__.get("display_wall")):
            if page is None:
                continue
            try:
                page.device_gone()
            except Exception as exc:
                self.log.emit(f"[WARNING] screen: {exc}")

    def _wait_and_reconnect(self, *, adb_restart=False, manual=False, at_least=None,
                            rebooting=False):
        """Wait for the device, for as long as the session is open, and bring it
        back when it answers.  *rebooting*: it is still there for a moment.

        *at_least*: seconds an earlier wait still had (see
        :meth:`prepare_for_adb_restart`); this one waits no less."""
        from .qtutil import park_thread, thread_running

        if self._reconnecting or not self.handler or self._session_closed:
            return
        timeout = max(25 if adb_restart else (60 if manual else 180), at_least or 0)
        if self._adb_restart_in_progress:
            # The server is being stopped and started: a wait that polled now
            # would make adb start one of its own.  finish_adb_restart starts
            # the one recovery, with the time this wait would have had.
            self._parked_wait = max(self._parked_wait or 0, timeout)
            return
        self._reconnecting = True
        self._show_reconnect(False)
        self._link(False, "waiting for the device to come back")
        self.shell.away()
        self.status.setText("Reconnecting… waiting for the device to come back")
        if manual:
            self.log.emit("[INFO] Reconnecting to the device…")
        elif adb_restart:
            self.log.emit("[INFO] ADB restarted — waiting for the USB transport to reappear…")
        else:
            self.log.emit("[WARNING] device went away (reboot/unplug) — waiting for it to come back…")
        self._enable_actions(False)
        previous = self._rc
        if thread_running(previous):
            # ``done`` is emitted just before run() returns; dropping the only
            # reference to a still-running QThread aborts Qt.
            park_thread(previous)
        quick = adb_restart or manual
        self._rc = _ReconnectThread(
            self.handler,
            timeout=timeout,
            initial_delay=3.0 if rebooting else (0.1 if quick else 0.5),
            poll_interval=0.5 if quick else 1.0,
        )
        if self._window_mends_server(self.handler):
            port = self.handler.config.adb_server_port
            self._rc.served = lambda: _server_runs(port)
        self._rc.done.connect(self._on_reconnected)
        self._rc.long.connect(self._on_long_wait)
        self._rc.start()
        if not adb_restart:
            self._show_reconnect(True)  # (it asks at once, as Shift+R does)

    def _page_recovery(self, key, action, **kwargs):
        """Call *action* on the page behind *key* if it was built; a page
        never shown is left unbuilt."""
        page = self._built_page(key)
        if page is None:
            return
        try:
            getattr(page, action)(**kwargs)
        except Exception as exc:
            self.log.emit(f"[WARNING] {key}: {exc}")

    def _logcat_recovery(self, action, **kwargs):
        """Tell a built Logcat page the device is going or back (a live capture
        pauses and resumes with it); a page never shown is left unbuilt."""
        self._page_recovery("logcat", action, **kwargs)

    def _phone_recovery(self, action, **kwargs):
        """Tell a built Phone page that the adb server is going, or that the
        device is back (it asks nothing meanwhile, then loads again)."""
        self._page_recovery("phone", action, **kwargs)

    def prepare_for_adb_restart(self, why=""):
        """Suspend what runs adb by itself before the shared daemon is killed
        (*why*, when it is not for a restart: the pause of a host program):
        the shell streams, a wait for the device and the Phone page.  A plain
        adb command that finds no server starts one, which NikShBridge would not
        know of (and, during a tools update, from the folder being replaced)."""
        if not self.handler:
            return
        self._adb_restart_in_progress = True
        self.status.setText(why or "Restarting local ADB server…")
        self._enable_actions(False)
        self._files_recovery("lost", "Waiting for the ADB server to restart…", limited=False)
        self._park_reconnect_wait()
        try:
            self.shell.pause_for_adb_restart(*([why] if why else []))
        except Exception:
            pass
        self._logcat_recovery("suspend_for_device_loss")
        self._phone_recovery("suspend_for_device_loss")

    def _park_reconnect_wait(self) -> None:
        """End a wait for the device (it rebooted or was unplugged): its polls
        are ``adb get-state`` and ``adb connect``.  finish_adb_restart starts
        the one recovery, for at least the time this wait had left."""
        from .qtutil import park_thread, thread_running

        waiting, self._rc = self._rc, None
        self._reconnecting = False
        if waiting is None:
            return
        try:
            waiting.done.disconnect()  # an answer on its way is out of date
        except Exception:
            pass
        if thread_running(waiting):
            self._parked_wait = max(self._parked_wait or 0, waiting.time_left())
            waiting.cancel()
            park_thread(waiting)

    def finish_adb_restart(self, success: bool):
        """Recover a paused shell once MainWindow has restarted the daemon."""
        if not self._adb_restart_in_progress:
            return
        self._adb_restart_in_progress = False
        parked, self._parked_wait = self._parked_wait, None
        if success:
            self._wait_and_reconnect(adb_restart=True, at_least=parked)
            return
        if parked is not None:
            # the wait that would have ended the reboot is not coming back
            self._reboot_in_progress = False
        self.status.setText("ADB restart failed — try Restart ADB again")
        self._files_recovery("give_up", "The ADB server could not be restarted.")
        self._enable_actions(True)
        # Nothing reconnects by itself now: Reconnect is the way back (after
        # _enable_actions, which hides it), and the paused shell says so.
        self._offer_reconnect()
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.adb_restart_failed()
        self._phone_recovery("resume_after_reconnect", reload=False)

    def _on_reconnected(self, ok):
        self._reconnecting = False
        self._reboot_in_progress = False
        if self._session_closed:
            return
        if ok:
            name = self.handler.serial or self.session.get("name")
            self.status.setText(f"Connected — {name}")
            self.log.emit("[OK] device back online — reconnected")
            self._link(True, "reconnected")
            if self._adbd_busy:
                # adbd is still being restarted on purpose: _release_terminals
                # enables the actions and brings the terminals back after it.
                return
            self._enable_actions(True)
            try:
                self.shell.reconnect()
            except Exception as exc:
                self.log.emit(f"[ERROR] shell reconnect: {exc}")
            self._logcat_recovery("resume_after_reconnect")
            self._phone_recovery("resume_after_reconnect")
            self._files_recovery("returned", reload=True)

    def _on_long_wait(self) -> None:
        """The device has been away for long.  The session goes on waiting; what
        else can be done is offered (recovery and bootloader have no shell)."""
        if self._session_closed or not self._reconnecting:
            return
        self._reboot_in_progress = False
        self.status.setText("Still waiting for the device. The session reconnects when it answers")
        self._files_recovery("give_up", "The device has not come back yet.")
        self._offer_reconnect()
        self._phone_recovery("resume_after_reconnect", reload=False)
        self.log.emit(
            "[WARNING] the device has not come back yet; the session goes on waiting and reconnects "
            "when it answers (Shift+R asks at once). In recovery or the bootloader it has no shell")

    def _run_action(self, label, fn, on_ok, *, on_error=None, gated=True):
        """Run one engine call off the UI thread and report its outcome.

        *fn* calls the engine with ``safe=True``.  A failed ``OperationResult``
        and a raised exception both go to *on_error* (default: an
        ``[ERROR] label: …`` log line); success passes the unwrapped value to
        *on_ok*.  The call waits for one of the tab's adb slots (_AdbGate)
        unless *gated* is False: a minutes-long bugreport must not hold one,
        and a reboot the header already announces must not wait for one.
        """

        def report(message):
            if on_error is not None:
                on_error(message)
            else:
                self.log.emit(f"[ERROR] {label}: {message}")

        def finished(result):
            error = self._action_error(result)
            if error:
                report(error)
            else:
                on_ok(self._action_value(result))

        run_job(self._threads, self._adb_gate.wrap(fn) if gated else fn, finished, report)

    def _op(self, label, fn):
        if not self.handler:
            return
        handler = self.handler
        self.log.emit(f"[INFO] {label}…")
        self._run_action(
            label,
            lambda: fn(handler),
            lambda value: self.log.emit(f"[OK] {label}: {value}"),
        )

    # ---- adbd restarts (root / unroot) and write access ----
    # the typed adb root/unroot gets this long to take adbd down before waiting
    ADBD_RESTART_SETTLE_S = 2.0

    # a declined write-access offer for a folder is not repeated for this long
    ACCESS_DECLINE_S = 60.0

    def _adbd_can_restart(self) -> bool:
        if not self.handler or self._session_closed:
            return False
        if self._adbd_busy or self._reboot_in_progress or self._adb_restart_in_progress:
            self.log.emit("[INFO] Wait for the running device restart to finish first.")
            return False
        return True

    def _hold_terminals(self, reason: str) -> None:
        """adbd is about to restart: every terminal waits for it instead of
        reporting a lost device, and follows it afterwards."""
        self._adbd_busy = True
        self._enable_actions(False)
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.hold_for_adbd_restart(reason)

    def _release_terminals(self) -> None:
        """adbd is back (as root or not): the Android shell reconnects (its
        prompt shows ``#`` as root), a
        Logcat capture that ended with adbd resumes, a built Files page lists
        its folder again and a built Phone page loads again."""
        self._adbd_busy = False
        if self._session_closed:
            return
        self._enable_actions(True)
        shell = getattr(self, "shell", None)
        if shell is not None:
            try:
                shell.reconnect()
            except Exception as exc:
                self.log.emit(f"[ERROR] shell reconnect: {exc}")
        # the shell-lost path, which resumes it otherwise, waits while adbd is held
        self._logcat_recovery("resume_after_reconnect")
        # (also a reconnect that ended while adbd was held left the page to here)
        self._phone_recovery("resume_after_reconnect")
        self._files_recovery("returned", reload=True)

    def _adbd_action(self, verb: str, fn) -> None:
        """More → Root and mount → adb root / adb unroot."""
        if not self._adbd_can_restart():
            return
        handler = self.handler
        label = f"adb {verb}"
        self.log.emit(f"[INFO] {label}…")
        self._hold_terminals(f"{label} — adbd restarting")

        def done(value):
            # (adbd that did not come back as asked in time is said as such, never as OK)
            self.log.emit(f"[{'WARNING' if getattr(value, 'warning', False) else 'OK'}] {label}: {value}")
            self._release_terminals()

        def failed(message):
            self.log.emit(f"[ERROR] {label}: {message}")
            self._release_terminals()

        self._run_action(label, lambda: fn(handler), done, on_error=failed, gated=False)

    # adb commands that run elsewhere than in a one-off adb call (typed as a device command: typed_command)
    _NOT_HERE = {
        "logcat": "adb logcat's output is the Logcat page's (its history choices dump the buffer too)",
        "wait-for-device": "adb wait-for-device waits for the device: Reconnect does that",
    }
    _REBOOT_MODES = ("bootloader", "recovery", "sideload", "fastboot")
    # typed adb commands that may take long: no time limit (the independent review: an install, a copy, a bug report or an OTA
    # sideload was ended at 30 s)
    _NO_TIME_LIMIT = ("install", "install-multiple", "install-multi-package", "push", "pull", "sync", "bugreport",
                      "sideload", "backup", "restore")

    def run_typed_on_pc(self, typed) -> None:
        """A command typed for this device that adb runs on this PC (typed_command: "adb root" or "root", "adb devices", one for
        another device): adb root / unroot / remount / reboot go the tab's own ways (the terminals wait for adbd and follow it, a
        reboot is asked about); another one runs as ``adb -s SERIAL …``, its output in the log."""
        if not self.handler or self._session_closed:
            return
        own = typed.serial == (getattr(self.handler, "serial", "") or "")
        args = tuple(typed.args) if typed.kind == "adb" else ("shell", typed.command)
        if (typed.kind == "adb" and not args) or (typed.kind == "shell" and not typed.command):
            # ("adb", "adb shell" alone: nothing to run, the note says what is missing)
            self.log.emit(f"[WARNING] {typed.typed.strip()}: {typed.note}")
            return
        if own and args in (("root",), ("unroot",)):
            self._root_from_files(args[0])
            return
        if own and args == ("remount",):
            self._op("adb remount", lambda h: h.remount(safe=True))
            return
        if own and args == ("reboot-bootloader",):              # (adb's other name for it)
            args = ("reboot", "bootloader")
        if own and args[0] == "reboot" and (len(args) == 1 or (len(args) == 2 and args[1] in self._REBOOT_MODES)):
            self.reboot(args[1] if len(args) == 2 else None)     # (asked about; the risky ones warned about)
            return
        if typed.kind == "adb" and args[0] in self._NOT_HERE:
            self.log.emit(f"[WARNING] {typed.typed.strip()}: {self._NOT_HERE[args[0]]}")
            return
        label = typed.runs()
        self.log.emit(f"[INFO] {label}…")
        target = typed.serial
        more = {"timeout": None} if args[0] in self._NO_TIME_LIMIT else {}
        self._run_action(label, lambda h=self.handler: h.run_adb(args, serial=target, safe=True, **more),
                         lambda value: self.log.emit(f"[OK] {label}: {str(value).strip()}"))

    def run_in_terminal(self, command: str) -> None:
        """*command* at the prompt of this device's terminal."""
        page = getattr(self, "term_page", None)
        if page is not None:
            page.run_quick_command(command)

    def _on_adb_typed(self, typed) -> None:
        """"adb …" typed at the device prompt: the device has no adb, so a card offers to run it on this PC (or the command
        alone, for adb shell)."""
        line = typed.typed.strip()
        if typed.kind == "shell" and not typed.command:
            fileutil.activity_toast(self.window(), f"'{line}' is for this PC: this terminal is the device's shell already",
                                    level="warning")
            return
        if typed.kind == "shell" and typed.serial == getattr(self.handler, "serial", None):
            fileutil.activity_toast(
                self.window(), f"'{line}' is for this PC: this terminal is the device's shell",
                detail=f"Type '{typed.command}' alone here", level="warning",
                action_text="Run it here", action=lambda c=typed.command: self.run_in_terminal(c))
            return
        fileutil.activity_toast(
            self.window(), f"'{line}' runs on this PC, not in the device's shell",
            detail=f"Runs: {typed.runs()}", level="warning",
            action_text="Run on this PC", action=lambda t=typed: self.run_typed_on_pc(t))

    def _root_from_files(self, what: str) -> None:
        """The Files view's shield: adb root, adb unroot, or Make files writable, as More → Root and mount has them."""
        if what == "writable":
            self.make_files_writable()
        elif what in ("root", "unroot"):
            self._adbd_action(what, (lambda h: h.root(safe=True)) if what == "root" else (lambda h: h.unroot(safe=True)))

    def _on_access_refused(self, line: str) -> None:
        """A terminal printed a refusal: offer write access in a toast, never a dialog."""
        if self._session_closed or self._adbd_busy or not self.handler:
            return
        fileutil.activity_toast(
            self.window(),
            f"The device refused: {line}",
            level="warning",
            action_text="Make writable…",
            action=lambda: self.make_files_writable(error=line),
        )

    def make_files_writable(self, *, path: str = "", error: str = "", action: str = "",
                            retry=None) -> None:
        """Ask which of adb root / disable-verity / remount to run, run them
        (rebooting when a step needs it), then call *retry*.

        Used by the Files page after a refused change, by a terminal's toast
        and by More → Root and mount → Make files writable."""
        if not self._adbd_can_restart():
            return
        declined = self._access_declined.get(path)
        if error and declined is not None and time.monotonic() - declined < self.ACCESS_DECLINE_S:
            return  # declined moments ago for this folder; the error is in the log
        handler = self.handler
        self._run_action(
            "device access state",
            lambda: handler.access_status(safe=True),
            lambda status: self._ask_write_access(status, path, error, action, retry),
            on_error=lambda _message: self._ask_write_access(None, path, error, action, retry),
        )

    def _ask_write_access(self, status, path, error, action, retry) -> None:
        if self._session_closed or not self.handler or self._adbd_busy:
            return
        dialog = device_access.WriteAccessDialog(status, path=path, error=error, action=action,
                                                 can_retry=retry is not None, parent=self)
        try:
            accepted = dialog.exec() == QDialog.Accepted
            choices = dialog.choices()
        finally:
            dialog.deleteLater()
        if not accepted:
            self._access_declined[path] = time.monotonic()
            return
        wants_retry = choices.pop("retry")
        self._run_make_writable(choices, retry if wants_retry else None)

    def _run_make_writable(self, choices: dict, retry) -> None:
        if not self._adbd_can_restart():
            return
        handler = self.handler
        steps = [name for name, key in (("root", "root"), ("disable-verity", "disable_verity"),
                                        ("remount", "remount")) if choices.get(key)]
        self.log.emit(f"[INFO] making device files writable: {', '.join(steps)}…")
        self.status.setText("Making device files writable…")
        self._hold_terminals("Making device files writable — the device may reboot")
        step_signal = self.access_step

        def work():
            return handler.make_writable(on_step=step_signal.emit, safe=True, **choices)

        def connected_text():
            return f"Connected — {handler.serial or self.session.get('name')}"

        def done(report):
            self._release_terminals()
            if self._session_closed:
                return
            self.status.setText(connected_text())
            if report.get("reboot_needed"):
                self.log.emit("[WARNING] make writable: reboot the device for the changes "
                              "to take effect")
                return
            self.log.emit("[OK] device files are writable"
                          + (" (the device rebooted)" if report.get("rebooted") else ""))
            if retry is not None:
                retry()

        def failed(message):
            self._release_terminals()
            if self._session_closed:
                return
            self.status.setText(connected_text())
            self.log.emit(f"[ERROR] make writable: {message}")

        self._run_action("make writable", work, done, on_error=failed, gated=False)

    def _on_access_step(self, text: str) -> None:
        if self._session_closed or not self._adbd_busy:
            return
        self.status.setText(f"Making device files writable: {text}…")
        self.log.emit(f"[INFO] make writable: {text}")

    def _verity(self, enable):
        if not self.handler:
            return
        handler = self.handler
        label = "enable-verity" if enable else "disable-verity"

        def work():
            out = (handler.enable_verity if enable else handler.disable_verity)(safe=True)
            handler.shell("sync", safe=True)
            return out

        self.log.emit(f"[INFO] {label}…")
        self._run_action(label, work, lambda value: self._after_verity(label, value))

    def _after_verity(self, label, value):
        self.log.emit(f"[OK] {label} (+ sync): {value}")
        if (
            QMessageBox.question(
                self,
                "Reboot required",
                f"{label} done and filesystem synced.\n\nA reboot is required for it to take effect. Reboot now?",
            )
            == QMessageBox.Yes
        ):
            self._start_reboot(None, confirm=False)

    def _on_connected(self, handler, info=None):
        if self._session_closed or self.handler is not None:
            # A queued result can arrive after the tab closed (or after a
            # retry already connected).  Never build panels for it; release
            # its transport instead.
            self._release_handler(handler)
            return
        self.handler = handler
        self._use_connection(_connection_key(handler))
        self._show_reconnect(False)
        payload = dict(info) if isinstance(info, dict) else {}
        # The connect worker's probe (_DeviceProbe) sends the rest of the
        # device profile and the display list later, from the same adb shell.
        probe_pending = bool(payload.pop("_probe_pending", False))
        payload.pop("_prompt", None)
        quick = payload if payload.pop("_quick_identity", False) else {}
        self._note_sdk(quick.get("sdk"))
        friendly = " ".join(
            bit for bit in (quick.get("manufacturer"), quick.get("model")) if bit
        ).strip()
        dev_name = friendly or self.session.get("name") or handler.serial or "android"
        self.status.setText(f"Connected — {dev_name}")
        self.log.emit(f"[OK] {self.session.get('name')}: connected")
        # the terminal is usable at once: details of the device follow
        self.shell.set_handler(handler)
        self._enable_actions(True)
        self._open_pages()
        self.mirror_tab.displays_changed.connect(self._on_displays_found)
        self.mirror_tab.all_displays_requested.connect(self._show_all_displays)
        self._link(True, "connected")

        if probe_pending:
            return  # the rest arrives as _on_probe_details

        if info is not None and not quick:
            self.mirror_tab.refresh_displays(quiet=True)
            self._on_device_info(handler, info)
            return

        # Connected without the connect worker: the same single probe lists the
        # device profile and the displays (plain adb, never scrcpy).
        thread = _ProbeThread(handler, gate=self._adb_gate)
        thread.details.connect(lambda result, h=handler: self._on_probe_details(h, result))
        thread.finished.connect(thread.deleteLater)
        self._probe_thread = thread
        thread.start()

    def _built_page(self, key):
        """The page behind *key* if it has been built; never builds it."""
        holder = self._lazy_pages.get(key)
        return holder.page if holder is not None else None

    def _build_logcat(self, parent=None):
        page = LogcatPanel(self.handler, parent=parent)
        page.log.connect(self.log)
        return page

    def _build_files(self, parent=None):
        page = FileBrowser(self.handler, start="/sdcard", parent=parent, adb_gate=self._adb_gate)
        self._wire_files_page(page)
        return page

    def _wire_files_page(self, page):
        """Connect a Files page to this tab - the first one and every extra one
        get exactly the same wiring."""
        page.log.connect(self.log)
        page.trace.connect(self.trace)  # per-file batch lines: log panel only
        page.write_access_needed.connect(lambda request: self.make_files_writable(**request))
        page.root_asked.connect(self._root_from_files)
        page.new_tab_requested.connect(self.open_files_tab)
        page.reconnect_requested.connect(self._reconnect_from_files)
        if self._recovery is None:
            self._recovery = DeviceRecovery(self.handler, self._files_pages, self.trace.emit, self)
            if self._tracked is None:
                self._tracked = self._tracked_state(getattr(self.handler, "config", None))
        self._recovery.adopt(page)

    def _reconnect_from_files(self) -> None:
        """Reconnect in a Files page: the tab's own Reconnect."""
        if self._reconnecting or self._adb_restart_in_progress or self._adbd_busy:
            self.log.emit("[INFO] Already waiting for the device to come back.")
            return
        self.reconnect_device()

    def _files_recovery(self, action, *args, **kwargs) -> None:
        """Tell the Files pages what happened to the device, if any was built."""
        if self._recovery is not None and not self._session_closed:
            getattr(self._recovery, action)(*args, **kwargs)

    def note_tracked_devices(self, devices) -> None:
        """A report of the main window's device tracker: this tab's device
        left, or is back.  The tracker sees a restart nobody here asked for
        (``adb root`` or ``adb reboot`` typed in another window), and one too
        short for the window's own device list to show."""
        config = getattr(self.handler, "config", None)
        serial = getattr(self.handler, "serial", None)
        if self._session_closed or config is None or not serial:
            return
        from ..tools import DEFAULT_ADB_SERVER_PORT

        if config.is_remote_server or config.adb_server_port != DEFAULT_ADB_SERVER_PORT:
            return  # (the tracker watches this PC's adb server)
        state = next((device.state for device in devices
                      if getattr(device, "serial", None) == serial), "")
        before, self._tracked = self._tracked, state
        if state == before or self._adb_restart_in_progress:
            return  # (a restart of the server: finish_adb_restart follows it)
        if state == "device":
            if before is not None:
                self._files_recovery("returned", was_away=True)
        elif before == "device":
            self._files_recovery("lost")

    # ---- more Files tabs on this connection ------------------------------
    # The first Files tab plus up to seven more: each is a full browser with
    # its own listings and transfer queue, so there is a sensible ceiling.
    MAX_FILES_TABS = 8

    def _files_pages(self):
        """Every built Files page: the first one (if it was ever shown) and
        each extra one."""
        pages = []
        first = self._built_page("files")
        if first is not None:
            pages.append(first)
        pages.extend(self._extra_files.values())
        return pages

    def _build_apps(self, parent=None):
        page = AppsPanel(self.handler, automotive=self._automotive, parent=parent,
                         adb_gate=self._adb_gate)
        page.log.connect(self.log)
        page.trace.connect(self.trace)  # listing counts: log panel only
        return page

    def _build_phone(self, parent=None):
        page = PhonePanel(self.handler, parent=parent, adb_gate=self._adb_gate)
        page.log.connect(self.log)
        if self._adb_restart_in_progress:
            # first shown while the adb server restarts: it loads after that
            page.suspend_for_device_loss()
        return page

    # A probe that got no device profile (adbd refused a second shell right
    # after connecting, the device served its properties slowly), or one
    # without the feature list (the device was still starting), runs once
    # more after this long.  Without it a head unit whose first probe failed
    # was a phone for the whole session: no IVI Displays tab, the phone
    # defaults in Apps and Device Control, no automotive reboot warning.
    PROBE_RETRY_MS = 2500

    def _on_probe_details(self, handler, result, *, retried=False) -> None:
        """The connect-time probe finished: device profile, prompt and displays.

        *retried*: the result of the one repeat of a probe that got no profile,
        or one without the feature list."""
        if self._session_closed or handler is not self.handler:
            return
        result = result if isinstance(result, dict) else {}
        info = result.get("info")
        # A device that is still starting (adbd answers, its package and window
        # services do not yet) sends its properties but lists no features: its
        # profile says "phone" whatever it is, so it is asked again like one
        # that sent none.
        unfinished = info is None or result.get("features") is False
        again = unfinished and not retried and not self._probe_retried
        mirror = getattr(self, "mirror_tab", None)
        if mirror is not None:
            # Displays first: an automotive profile below opens the displays
            # tab, which would otherwise start a scan of its own.
            displays = result.get("displays")
            if displays is not None:
                mirror.set_displays(displays, quiet=True)
            elif not retried:
                # The probe did not get that far: the panel's own quiet adb
                # scan (once: the repeated probe does not start another).
                mirror.refresh_displays(quiet=True)
        error = result.get("error") or (
            "no reply" if info is None
            else "the device listed no features, it may still be starting"
        )
        if again:
            self._probe_retried = True
            # (kept: should the repeat bring no profile, this one is applied)
            self._unfinished_profile = info
            self._probe_retry_timer.start(self.PROBE_RETRY_MS)
            self.log.emit(
                f"[INFO] Device details are still unavailable: {error} "
                "(asking the device again in a moment)"
            )
            return
        if info is None:
            # The repeat brought none: the profile the first probe did get is
            # better than none (a head unit says "automotive" in its build
            # characteristics, with or without a feature list).
            info = self._unfinished_profile
        self._unfinished_profile = None
        if info is None:
            info = OperationResult(False, "device_info", error=error)
        self._on_device_info(handler, info)

    def _retry_probe(self) -> None:
        """Run the connect-time probe once more (see :attr:`PROBE_RETRY_MS`),
        through the tab's adb slots like the first one."""
        handler = self.handler
        if self._session_closed or handler is None:
            return
        if (self._reconnecting or self._reboot_in_progress
                or self._adb_restart_in_progress or self._adbd_busy):
            # The device is away or adbd restarts: ask once it is back.
            self._probe_retry_timer.start(self.PROBE_RETRY_MS)
            return
        from .qtutil import park_thread, thread_running

        previous = self._probe_thread
        if thread_running(previous):
            park_thread(previous)
        thread = _ProbeThread(handler, gate=self._adb_gate)
        thread.details.connect(
            lambda result, h=handler: self._on_probe_details(h, result, retried=True)
        )
        thread.finished.connect(thread.deleteLater)
        self._probe_thread = thread
        thread.start()

    def _note_sdk(self, value) -> None:
        """Keep the device's Android API level from its identity or profile
        (it decides whether keys for display 0 can name their display)."""
        try:
            self._sdk = int(str(value).strip())
        except (TypeError, ValueError):
            return
        mirror = getattr(self, "mirror_tab", None)
        if mirror is not None:
            mirror.set_device(sdk=self._sdk)
        wall = getattr(self, "display_wall", None)
        if wall is not None:
            wall.set_sdk(self._sdk)

    def _on_device_info(self, handler, info) -> None:
        """Apply optional build identity without affecting transport readiness."""
        if handler is not self.handler:
            return

        if isinstance(info, OperationResult):
            if not info.success:
                self.log.emit(f"[INFO] Device details are still unavailable: {info.error}")
                return
            details = info.value
        else:
            details = info
        if not isinstance(details, dict):
            return

        details = self._details = dict(details)
        self._automotive = bool(details.get("automotive"))
        controls = getattr(self, "controls", None)
        if controls is not None and details.get("model"):
            controls.set_device_model(details.get("model"))
        self._apply_phone_page()
        self._note_sdk(details.get("sdk"))
        kind_label = details.get("kind_label") or ("Automotive" if self._automotive else "")
        kind_reason = details.get("kind_reason")
        self.log.emit(
            f"[OK] {details.get('manufacturer')} {details.get('model')} · "
            f"Android {details.get('android_version')} (SDK {details.get('sdk')}) · "
            f"{details.get('abi')}"
            + (f" · {kind_label}" if kind_label else "")
            + (f" (detected from {kind_reason})" if kind_reason else "")
        )
        self._show_details()
        apps = self._built_page("apps")  # an unbuilt Apps page reads _automotive when built
        if apps is not None:
            apps.set_automotive_default(self._automotive)
        mirror = getattr(self, "mirror_tab", None)
        if mirror is not None:
            mirror.set_automotive_default(self._automotive)
        wall = getattr(self, "display_wall", None)
        if wall is not None:
            wall.set_automotive(self._automotive)
        if self._automotive:
            self._add_ivi_tab()

        if mirror is not None and details.get("display_size"):
            setter = getattr(mirror, "set_default_display_size", None)
            if callable(setter):
                setter(details["display_size"])

    def _add_ivi_tab(self) -> None:
        """Show every display of a multi-display device (an IVI head unit's centre
        stack, cluster, passenger screen…) side by side, in its own tab. Every
        display starts stopped: the user starts one, or Start all."""
        mirror = getattr(self, "mirror_tab", None)
        if mirror is None or self.handler is None or self._session_closed:
            return
        if getattr(self, "display_wall", None) is not None:
            return
        from .display_wall import DisplayWall

        wall = DisplayWall(
            self.handler,
            self.session,
            automotive=self._automotive,
            dispatcher=self._device_dispatcher,
            sdk=self._sdk,
        )
        wall.log.connect(self.log)
        wall.rescan_requested.connect(lambda: mirror.refresh_displays())
        self.display_wall = wall
        self._place_displays(wall)
        displays = list(getattr(mirror, "_displays", None) or [])
        if displays:
            wall.set_displays(displays)
        else:
            mirror.refresh_displays(quiet=True)

    def _on_displays_found(self, displays) -> None:
        """A display scan finished: several displays (or a car) get the displays tab."""
        displays = list(displays or [])
        had_wall = getattr(self, "display_wall", None) is not None
        if len(displays) > 1 or self._automotive:
            self._add_ivi_tab()
        wall = getattr(self, "display_wall", None)
        if wall is None or (displays and not had_wall):
            # (a wall created just now was built from mirror_tab._displays,
            # which is this very scan: _got_displays sets it before emitting)
            return
        wall.set_displays(displays)

    def _show_all_displays(self) -> None:
        """Options → All displays: open the displays tab. It only navigates —
        every display stays stopped until the user starts it (or Start all)."""
        self._add_ivi_tab()
        wall = getattr(self, "display_wall", None)
        if wall is None:
            return
        self.show_subtab("ivi")
        if not wall._tiles:
            self.mirror_tab.refresh_displays()

    def _build_control_view(self, handler, place=None):
        """Device Control (a :class:`_ControlView`).  *place(view)* puts the
        empty view where it goes (the device tab's pages) before the screen
        and the controls are built inside it: moving a built page to another
        parent applies the stylesheet again to every widget in it, and the
        four moves of building it bottom-up took longer than building it."""
        from .device_commands import DeviceCommandDispatcher

        if self._device_dispatcher is None:
            self._device_dispatcher = DeviceCommandDispatcher()

        def card(title, object_name):
            # One surface per region: the page's own widgets sit directly on
            # it instead of inside a second nested frame.
            frame = QFrame()
            frame.setObjectName(object_name)
            fv = QVBoxLayout(frame)
            fv.setContentsMargins(1, 1, 1, 1)
            fv.setSpacing(0)
            if title:
                cap = QLabel(title)
                cap.setObjectName("cardTitle")
                fv.addWidget(cap)
            return frame

        m_card = card("", "mirrorView")
        # (with the controls' 280 and the page bar's narrowest 40, a phone's tab
        # fits the 676 px a host may give it)
        m_card.setMinimumWidth(326)
        c_card = card("Device controls", "sidePanel")
        c_card.setMinimumWidth(280)
        view = _ControlView(None, m_card, None, c_card)
        if place is not None:
            place(view)

        self.mirror_tab = MirrorPanel(
            handler,
            self.session,
            automotive=self._automotive,
            # Keep the screen in Device Control by default. Users can still
            # choose the dedicated native scrcpy window from Screen when a
            # device or remote desktop session does not embed cleanly.
            prefer_embed=True,
            parent=m_card,
            dispatcher=self._device_dispatcher,
        )
        m_card.layout().addWidget(self.mirror_tab, 1)
        self.mirror_tab.log.connect(self.log)
        self.mirror_tab.video_active_changed.connect(self.screen_active)
        if hasattr(self, "screen_maximized"):  # (not on a stand-in)
            self.mirror_tab.max_view_changed.connect(self.screen_maximized)
        self.mirror_tab.set_device(sdk=getattr(self, "_sdk", None))
        self.controls = ControlsPanel(
            handler,
            compact=True,
            on_reboot=lambda: self.reboot(None),
            dispatcher=self._device_dispatcher,
            # The display the screen shows, by the rule of the screen's own
            # keys.  Display 0 of several is named too: Android sends a key
            # without one to the display in focus.
            display_provider=self.mirror_tab.key_display_id,
            parent=c_card,
        )
        c_card.layout().addWidget(self.controls, 1)
        self.controls.log.connect(self.log)

        # An icon toggle at the end of the screen toolbar (checked while the
        # controls show), so the toolbar keeps to one row; its label is the
        # tooltip and accessible name. _ControlView keeps it in step.
        btn_tog = QToolButton()
        btn_tog.setObjectName("iconButton")
        btn_tog.setIcon(icons.icon("sliders", "purple"))
        btn_tog.setIconSize(QSize(18, 18))
        btn_tog.setToolButtonStyle(Qt.ToolButtonIconOnly)
        btn_tog.setCheckable(True)
        btn_tog.setChecked(True)
        self._device_controls_card = c_card
        self._device_controls_toggle = btn_tog
        self.mirror_tab.add_toolbar_widget(btn_tog)
        self.mirror_tab.name_screen_actions()

        view.attach(self.mirror_tab, self.controls, toggle=btn_tog)
        self._control_view = view
        return view

    def mirror(self, display_id="__use_combo__", embed=None):
        """Start the screen.  Unspecified options follow Device Control: the
        selected display and the embed choice."""
        if not self.handler:
            return
        self.show_subtab("controls")
        if hasattr(self, "mirror_tab") and self.mirror_tab:
            self.mirror_tab.start(display_id=display_id, embed=embed)

    def show_screen(self):
        """Screen: Remote opens, and the device's screen starts there if it is
        not showing already."""
        panel = getattr(self, "mirror_tab", None)
        if panel is not None and panel.is_active():
            self.show_subtab("controls")
            return
        self.mirror()

    def mirror_choose_display(self):
        if not self.handler:
            return
        self.show_subtab("controls")
        self.mirror_tab._show_display_manager()

    def screenshot(self):
        if not self.handler:
            return
        # One capture flow for the menu and Remote: it honours the selected
        # display and offers to open the saved file.
        self.mirror_tab._take_screenshot()

    def show_health(self):
        if not self.handler:
            return
        handler = self.handler
        self.log.emit("[INFO] Reading device health…")
        self._run_action("health", lambda: handler.health_report(safe=True), self._show_health_dialog)

    def show_build(self):
        if not self.handler:
            return
        handler = self.handler
        self.log.emit("[INFO] Reading the build report…")
        self._run_action(
            "build report", lambda: handler.build_report(safe=True), self._show_build_dialog
        )

    def _show_health_dialog(self, text):
        from .report_dialog import show_report_dialog

        show_report_dialog(
            self,
            "Device health report",
            text,
            "health-report",
            "Includes a readable summary and the raw battery, memory, CPU, and uptime dumps.",
        )

    def _show_build_dialog(self, text):
        from .report_dialog import show_report_dialog

        show_report_dialog(
            self,
            "Device build report",
            text,
            "build-report",
            "The summary is suitable for viewing or PNG export; the complete Android property dump is kept separately.",
        )

    def go_wireless(self):
        if not self.handler:
            return
        if (
            QMessageBox.question(
                self,
                "Go wireless",
                "Switch this device from USB to Wi-Fi?\n\nNikShBridge will read the "
                "device's IP, run 'adb tcpip', and connect to it — afterwards you "
                "can unplug the cable. The device must be on the same network as "
                "this PC.",
            )
            != QMessageBox.Yes
        ):
            return
        self.log.emit("[INFO] Switching the device to wireless (USB → Wi-Fi)…")
        handler = self.handler
        self._run_action(
            "go wireless",
            lambda: handler.go_wireless(safe=True),
            lambda s: self.log.emit(
                f"[OK] now reachable wirelessly at {s} — the USB cable can be "
                f"unplugged. New session › ADB opens it by that address."
            ),
        )

    def capture_bugreport(self):
        if not self.handler:
            return
        import time as _t
        from .fileutil import download_path

        default = download_path(_t.strftime("bugreport-%Y%m%d-%H%M%S.zip"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Save bugreport", default, "Zip (*.zip);;All files (*)"
        )
        if not path:
            return
        self.log.emit("[INFO] Capturing a bugreport (this takes a few minutes)…")
        handler = self.handler
        self._run_action(
            "bugreport",
            busy.while_running("save", getattr(handler, "serial", ""),
                               f"bugreport {os.path.basename(path)}",
                               lambda: handler.bugreport(path, safe=True)),
            lambda p: self.log.emit(f"[OK] bugreport saved: {p}"),
            gated=False,
        )

    @staticmethod
    def _action_value(result):
        return result.value if isinstance(result, OperationResult) else result

    @staticmethod
    def _action_error(result) -> str | None:
        """Return a useful failure message for a worker result, if any."""
        if isinstance(result, OperationResult):
            if not result.success:
                return str(result.error or "operation failed")
            result = result.value
        if result is False:
            return "ADB reported that the command did not succeed"
        if hasattr(result, "ok") and not result.ok:
            return str(getattr(result, "stderr", "") or "ADB command failed")
        return None

    def reboot(self, mode=None):
        """Confirm a reboot, then delegate to the one recovery-aware flow."""
        if not self.handler or self._reboot_in_progress:
            return
        label = mode or "system"
        if mode in ("bootloader", "sideload", "fastboot"):
            warn = (
                f"Reboot to {label.upper()}?\n\n"
                f"On Android Automotive / IVI head units this is risky: many "
                f"have no on-screen {label} UI and no hardware buttons, so the "
                f"unit can get STUCK with no easy way back. Only continue if you "
                f"know this device exposes {label} and how to recover it."
            )
            if self._automotive:
                warn = "⚠ AUTOMOTIVE DEVICE\n\n" + warn
            if (
                QMessageBox.warning(
                    self,
                    f"Reboot to {label} — risky",
                    warn,
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
        elif (
            QMessageBox.question(self, "Reboot", f"Reboot device to {label}?")
            != QMessageBox.Yes
        ):
            return
        self._start_reboot(mode, confirm=False)

    def reboot_for_host(self, mode=None, done=None) -> bool:
        """A reboot a host program asked for: the user is not asked (the host was), the rest is as Reboot's own (the
        session comes back after a normal one). *done(error)* once adb has answered: "" when the reboot went out. False,
        and nothing done, while the device has not connected or restarts already."""
        if not self.handler or self._reboot_in_progress or getattr(self, "_session_closed", False):
            return False
        self._start_reboot(mode, done=done)
        return True

    def _start_reboot(self, mode=None, *, confirm=False, done=None):
        """Send reboot once and recover the same terminal the user was using.
        *done(error)*: see :meth:`reboot_for_host`."""
        if not self.handler or self._reboot_in_progress:
            return
        if confirm:
            self.reboot(mode)
            return
        label = mode or "system"
        self._reboot_in_progress = True
        self.status.setText(f"Rebooting to {label}…")
        self._enable_actions(False)
        self.log.emit(f"[INFO] rebooting to {label}…")
        handler = self.handler

        def sent(_value, m=mode):
            try:
                self._on_reboot_sent(m)
            finally:
                if done is not None:
                    done("")

        def failed(message):
            try:
                self._on_reboot_failed(message)
            finally:
                if done is not None:
                    done(message)
        self._run_action(
            "reboot",
            lambda: handler.reboot(mode, safe=True),
            sent,
            on_error=failed,
            # The header already says "Rebooting…" with actions disabled: the
            # command must go out now, never queue behind busy slots.
            gated=False,
        )

    def _on_reboot_failed(self, message: str) -> None:
        self._reboot_in_progress = False
        self.status.setText("Connected — reboot was not sent")
        self._enable_actions(True)
        self.log.emit("[ERROR] reboot: " + message)

    def _on_reboot_sent(self, mode) -> None:
        label = mode or "system"
        self.log.emit(f"[OK] reboot command accepted — entering {label}…")
        self._begin_reboot_recovery(mode)

    def _begin_reboot_recovery(self, mode) -> None:
        """Suspend the Android stream and recover normal system reboots once."""
        label = mode or "system"
        try:
            self.shell.pause_for_device_reboot()
        except Exception as exc:
            self.log.emit(f"[WARNING] could not pause Android shell cleanly: {exc}")
        self._logcat_recovery("suspend_for_device_loss", reboot=True)
        self._files_recovery("lost", "The device is rebooting…")
        self._screens_device_gone()

        if mode is None:
            # Give adbd time to actually leave before considering the device
            # ready. This avoids reconnecting to the old pre-reboot transport.
            self._wait_and_reconnect(rebooting=True)
            return

        # Recovery / bootloader / sideload intentionally do not return an ADB
        # shell immediately. Keeping actions disabled is safer than a false
        # "connected" state; the user can reconnect once normal Android booted.
        self._reboot_in_progress = False
        self.status.setText(f"Rebooted to {label} — reconnect after Android is ready")
        self._offer_reconnect()
        self.shell.give_up(f"restarted into {label}")
        self.log.emit(
            f"[INFO] {label} does not provide a normal Android shell; "
            "click Reconnect after booting Android normally."
        )

    def close_session(self):
        from .qtutil import park_thread, thread_running

        if self._session_closed:
            return
        self._session_closed = True
        pending_workers = []
        # Background jobs still waiting for an adb slot give up now: nothing
        # may start adb for this tab once it is closing.
        self._adb_gate.close()
        if self._recovery is not None:
            self._recovery.close()
        self._probe_retry_timer.stop()

        # Nothing may start while the tab is torn down: release() drops a
        # page's factory and returns the page if it was built.
        pages = {key: holder.release() for key, holder in self._lazy_pages.items()}

        # These workers may have already finished and deleted themselves
        # (finished -> deleteLater), so every Qt call is guarded; one stale
        # wrapper must not abort the rest of the teardown.
        for attr in ("_ct", "_rc", "_probe_thread"):
            t = getattr(self, attr, None)
            if t is None:
                continue
            try:
                if hasattr(t, "cancel"):
                    t.cancel()
            except RuntimeError:
                pass
            for sig in ("ok", "details", "fail", "done"):
                try:
                    getattr(t, sig).disconnect()
                except Exception:
                    pass
            # Park only live workers: a never-started thread (e.g. a connect
            # the tab closed before) never emits ``finished`` and would stay
            # referenced forever.
            if thread_running(t):
                park_thread(t)
                pending_workers.append(t)
        # Action jobs: collect the live ones, then detach and park them all.
        pending_workers.extend(t for t in self._threads if thread_running(t))
        close_jobs(self._threads)

        # A page that was never shown was never built (pages[key] is None).
        for attr in (
            "logcat", "files", "apps", "controls",
            "mirror_tab", "display_wall", "phone",
        ):
            p = pages[attr] if attr in pages else self.__dict__.get(attr)
            if p is not None:
                try:
                    p.close_panel()
                except Exception:
                    pass
        self._close_terminals()
        # The extra Files tabs are not in the list above: close them as well,
        # or their workers and transfers would outlive the session.
        for page in list(self._extra_files.values()):
            try:
                page.close_panel()
            except Exception:
                pass
        mirror = getattr(self, "mirror_tab", None)
        if mirror is not None and hasattr(mirror, "shutdown_threads"):
            try:
                pending_workers.extend(mirror.shutdown_threads())
            except RuntimeError:
                pass
        for panel in (getattr(self, "display_wall", None), self.__dict__.get("controls")):
            if panel is not None:
                try:
                    pending_workers.extend(panel.shutdown_threads())
                except RuntimeError:
                    pass
        if self._device_dispatcher is not None:
            self._device_dispatcher.stop()
            if thread_running(self._device_dispatcher):
                park_thread(self._device_dispatcher)
                pending_workers.append(self._device_dispatcher)
        # Only a network connection this app made and no other open tab uses
        # is dropped, after the workers still using it (see _Connections);
        # anything else stays connected for its other users.  So does one a
        # separate screen window uses that the exit leaves open (Settings →
        # Startup): dropped, it cut that window off its device.
        drop = self._leave_connection(self.handler)
        if drop is not None and not self._keeps_a_screen():
            _drop_connection_later(drop, after=list(dict.fromkeys(pending_workers)))

    def _keeps_a_screen(self) -> bool:
        """True when a separate scrcpy window of this tab outlives it (see
        MirrorPanel.keep_window_open)."""
        try:
            return any(getattr(panel, "_window_kept", False)
                       for panel in self.findChildren(MirrorPanel))
        except RuntimeError:
            return False

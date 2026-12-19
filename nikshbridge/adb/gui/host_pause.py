"""A pause of the ADB part for a host program: it replaces adb or scrcpy on disk, or a flash needs the unit to itself. NikShBridge lets
go of adb and scrcpy and takes them back after; SSH and serial sessions go on. (ADB Central's host pause, rebuilt on NikShBridge's ADB
part: one process holds both parts here, so the host pauses the ADB part instead of ending the program.)

:meth:`AdbPause.pause` on the window's thread:

1. refused while a recording, a file copy, an app install or a save runs on a device: it is said which (nothing is cut off);
2. the open ADB sessions on this PC's adb server wait, as for a restart of the server, and the window's device list stops;
3. nothing starts adb or scrcpy any more (:func:`adbproc.pause`, the one gate in this process);
4. what still runs of them ends, then the adb server, where it is NikShBridge's to stop (one it started, or one from its tools folder;
   a server shared on the network and another program's are left alone);
5. the answer: ``{"paused": True, "reason", "timeout_s", "server", "running": [{"pid", "name", "path"}]}``. *server* is "stopped",
   "none" (none ran), "shared", "other" or "running" (it did not stop); *running* is what runs of adb and scrcpy from the tools folders
   all the same - replace the files once it is empty.

A pause nobody ends ends by itself after *timeout_s*. Asked again while paused, the new reason and time count and *running* is read
again. :meth:`AdbPause.resume`: the gate opens, the adb server starts, the sessions and the device list come back:
``{"paused": False, "server": whether it answers, "error"}``; fine without a pause. A step that fails ends the pause: everything comes
back and the host hears why.
"""
from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import adbproc
from .qtutil import close_jobs, run_job

RUNNING, PAUSING, PAUSED, RESUMING = "running", "pausing", "paused", "resuming"
DEFAULT_TIMEOUT_S = 600.0
MAX_TIMEOUT_S = 24 * 3600.0

# A start of adb or scrcpy on its way, or a tools update swapping folders.
_STARTS_S = 8.0
# The adb server's lock, its kill-server and the wait for its port.
_SERVER_S = 10.0
# An ended process leaves the process table a moment later.
_GONE_S = 2.0
# A stopped server is watched this long: a program that does not know of the pause starts it again at once.
_WATCH_S = 3.0

_WORK = {"recording": "a recording runs", "transfer": "a file copy runs", "install": "an app install runs", "save": "a save runs"}


# --------------------------------------------------------------------------- #
# What blocks (a worker's thread, no Qt) - as in ADB Central's host pause
# --------------------------------------------------------------------------- #
def tool_folders(more=()) -> list:
    """The folders NikShBridge runs adb and scrcpy from: its own tools folder, those of the copies in use, and *more*'s."""
    from .. import tools
    from .adb_path import gui_adb_path

    paths = list(more)
    for find in (gui_adb_path, lambda: tools.locate("adb").get("path"), lambda: tools.locate("scrcpy").get("path")):
        try:
            paths.append(find())
        except Exception:
            pass  # (not installed)
    folders = [tools.managed_tools_dir()]
    for path in paths:
        folder = os.path.dirname(path) if path else ""
        if folder and folder not in folders:
            folders.append(folder)
    return folders


def _below(path: str, folder: str) -> bool:
    def norm(value):
        return os.path.normcase(os.path.realpath(value))
    return norm(path).startswith(norm(folder).rstrip(os.sep) + os.sep)


def stop_server(port: int) -> tuple:
    """Stop the adb server on *port* where it is NikShBridge's to stop. ``(what, its executable)``: "none", "stopped", "shared",
    "other" or "running"."""
    from .. import tools
    from ..devices import server_is_shared

    if not tools.is_adb_server_alive(port=port, timeout=0.5):
        return "none", ""
    executable = (tools.adb_server_status(port) or {}).get("executable") or ""
    if server_is_shared(port):
        return "shared", executable
    with tools.server_lock_patience(_SERVER_S):
        adb = tools.owned_adb_server(port)
        if not adb and executable and _below(executable, tools.managed_tools_dir()):
            adb = executable
        if not adb:
            return "other", executable
        with adbproc.allowed_while_paused():
            tools.kill_adb_server(adb, port)
    alive = tools.is_adb_server_alive(port=port, timeout=0.5)
    return ("running" if alive else "stopped"), executable


def stop_servers() -> tuple:
    """:func:`stop_server` for this PC's adb server and those NikShBridge started on other ports: ``(what, executables, ports)``."""
    from .. import tools

    local = tools.local_adb_port()
    what, executable = stop_server(local)
    executables, stopped = [executable], []
    for port in tools.started_ports():
        if port == local:
            continue
        ended, executable = stop_server(port)
        executables.append(executable)
        if ended == "stopped":
            stopped.append(port)
    return what, [path for path in executables if path], stopped


def still_running(folders, expect_none: bool) -> list:
    """What runs of adb and scrcpy from *folders*; with *expect_none* an ending process gets a moment to go."""
    from .. import tools

    deadline = time.monotonic() + (_GONE_S if expect_none else 0.0)
    while True:
        found = tools.running_tools(folders)
        if found is None:
            raise RuntimeError("Windows did not say which processes run" if os.name == "nt" else "the system did not say which processes run")
        if not found or time.monotonic() >= deadline:
            return found
        time.sleep(0.1)


def _started_by_another(cancelled) -> str:
    from .. import tools

    port = tools.local_adb_port()
    deadline = time.monotonic() + _WATCH_S
    while time.monotonic() < deadline and not cancelled.is_set():
        if tools.is_adb_server_alive(port=port, timeout=0.2):
            return (tools.adb_server_status(port) or {}).get("executable") or "?"
        time.sleep(0.1)
    return ""


def stop_all(folders, cancelled) -> dict:
    """Steps 4 and 5, with the gate shut."""
    from .. import scrcpy, tools

    if not adbproc.wait_started(_STARTS_S):
        raise RuntimeError("an update of adb or scrcpy is still under way")
    with adbproc.allowed_while_paused():
        tools.settle_adb_server_start(timeout=2.0)       # (a server just being started says whose it is)
    if cancelled.is_set():
        return {}
    scrcpy.stop_all()
    adbproc.end_clients()
    if cancelled.is_set():
        return {}
    server, executables, ports = stop_servers()
    if server == "stopped":
        again = _started_by_another(cancelled)
        if again:
            server = "other"
            executables.append(again if again != "?" else "")
    folders = list(folders) + [os.path.dirname(path) for path in executables if path]
    return {"server": server, "folders": folders, "ports": ports, "running": still_running(folders, server in ("none", "stopped"))}


def start_again(ports) -> tuple:
    """The adb server of this PC, and those on other ports the pause stopped: ``(whether this PC's answers, why not)``."""
    from .. import tools
    from .adb_path import gui_adb_path
    from .devices import _start_server

    for port in ports:
        try:
            tools.ensure_adb_server(gui_adb_path(), port=port)
        except Exception:
            pass
    return _start_server(False)


# --------------------------------------------------------------------------- #
# The window's side
# --------------------------------------------------------------------------- #
def device_work() -> list:
    """What runs on the devices now and would be cut off: ``["a recording runs on ABC1", …]``."""
    try:
        from . import busy
        found = busy.current()
    except Exception:
        return []
    return [f"{_WORK.get(entry.get('kind'), str(entry.get('kind')) + ' runs')} on {entry.get('serial') or 'a device'}" for entry in found]


class AdbPause(QObject):
    """The pause of one window's ADB part (see the module). *watch_of*: () -> the window's device list (DeviceWatch) or None."""

    told = Signal(str, dict)            # "paused" / "resumed" and the answer, for a host

    def __init__(self, parent, watch_of=lambda: None, log=None):
        super().__init__(parent)
        self._watch_of = watch_of
        self._log = log or (lambda _text: None)
        self.state, self.reason, self.timeout_s = RUNNING, "", DEFAULT_TIMEOUT_S
        self._held, self._ports, self._folders = [], [], []
        self._watch_was_on = False
        self._jobs = []                 # (adb.gui.qtutil keeps its jobs in a list)
        self._cancelled = threading.Event()
        self._ends = QTimer(self)
        self._ends.setSingleShot(True)
        self._ends.timeout.connect(lambda: self.resume(lambda _a: None, why="its time ran out"))

    @property
    def active(self) -> bool:
        return self.state != RUNNING

    def pause(self, reason: str, timeout_s: float, done, failed) -> None:
        """*done(answer)* once paused; *failed(why)* when it could not be (then everything goes on as before)."""
        reason = str(reason or "")
        try:
            timeout_s = float(timeout_s)
        except (TypeError, ValueError):
            failed("timeout_s must be a number of seconds")
            return
        timeout_s = max(1.0, min(timeout_s, MAX_TIMEOUT_S))
        if self.state in (PAUSING, RESUMING):
            failed(f"a {'pause' if self.state == PAUSING else 'resume'} is under way; ask again once it is done")
            return
        if self.state == PAUSED:                 # asked again: the new reason and time count, and what runs is read again
            self.reason, self.timeout_s = reason, timeout_s
            self._ends.start(int(timeout_s * 1000))
            folders = list(self._folders)
            run_job(self._jobs, lambda: still_running(folders, False),
                    on_done=lambda running: done(self._answer("", running)), on_fail=lambda why: failed(str(why)))
            return
        work = device_work()
        if work:
            failed("refused: " + "; ".join(work) + " - it would be cut off; stop it first, then ask again")
            return
        from . import devices
        self.state, self.reason, self.timeout_s = PAUSING, reason, timeout_s
        self._cancelled.clear()
        self._held = devices._hold()             # (the open sessions on this PC's server wait, as for its restart)
        watch = self._watch_of()
        self._watch_was_on = bool(watch is not None and watch.running())
        if self._watch_was_on:
            watch.stop()
        adbproc.pause(reason or "a host program pauses the ADB part", wait=0.0, seconds=float(self.timeout_s) + 60.0)
        self._log("[INFO] Pausing the ADB part" + (f" ({reason})" if reason else "") + ": adb and scrcpy are let go")
        folders, cancelled = tool_folders(), self._cancelled
        run_job(self._jobs, lambda: stop_all(folders, cancelled),
                on_done=lambda result: self._stopped(result, done), on_fail=lambda why: self._pause_failed(str(why), failed))

    def _answer(self, server, running) -> dict:
        return {"paused": True, "reason": self.reason, "timeout_s": self.timeout_s, "server": server or self._server, "running": running}

    _server = "none"

    def _stopped(self, result, done) -> None:
        if self.state != PAUSING:
            return
        self.state = PAUSED
        self._server, self._ports, self._folders = result.get("server", "none"), result.get("ports", []), result.get("folders", [])
        self._ends.start(int(self.timeout_s * 1000))
        answer = self._answer(self._server, result.get("running", []))
        self._log(f"[INFO] The ADB part is paused: no adb or scrcpy starts until it goes on (adb's server: {self._server})")
        self.told.emit("paused", answer)
        done(answer)

    def _pause_failed(self, why, failed) -> None:
        self._log(f"[WARNING] The ADB part could not pause: {why}. Everything goes on")
        self._back(lambda _answer: failed(f"could not pause: {why}"), error=why)

    def resume(self, done, why: str = "asked") -> None:
        """*done(answer)*; fine without a pause."""
        if self.state == RUNNING:
            from .. import tools
            done({"paused": False, "server": bool(tools.is_adb_server_alive(port=tools.local_adb_port(), timeout=0.5)), "error": ""})
            return
        if self.state == PAUSING:
            self._cancelled.set()
        self._log(f"[INFO] The ADB part goes on ({why})")
        self._back(done)

    def _back(self, done, error: str = "") -> None:
        self.state = RESUMING
        self._ends.stop()
        adbproc.resume()
        ports = list(self._ports)
        run_job(self._jobs, lambda: start_again(ports),
                on_done=lambda result: self._came_back(result, done, error),
                on_fail=lambda why: self._came_back((False, str(why)), done, error))

    def _came_back(self, result, done, error) -> None:
        from . import devices
        ok, why = result if isinstance(result, tuple) else (bool(result), "")
        held, self._held = self._held, []
        devices._release(held, ok)
        watch = self._watch_of()
        if self._watch_was_on and watch is not None:
            watch.start()
        self.state, self.reason, self._ports, self._folders = RUNNING, "", [], []
        answer = {"paused": False, "server": bool(ok), "error": error or ("" if ok else why)}
        self.told.emit("resumed", answer)
        done(answer)

    def close(self) -> None:
        """The window goes: a pause ends with it (the gate opens; nothing waits for an answer)."""
        self._cancelled.set()
        self._ends.stop()
        close_jobs(self._jobs)
        if self.state != RUNNING:
            adbproc.resume()
            self.state = RUNNING

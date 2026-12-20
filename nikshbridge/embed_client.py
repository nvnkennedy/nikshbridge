"""Put the NikShBridge GUI inside any application — Tk, wxPython, PyQt5, PyQt6,
PySide6, a test framework's window — and drive it. No Qt needed on this side.

    from shellcentral.embed_client import NikShBridgeProcess

    gui = NikShBridgeProcess.launch(parent=frame.winfo_id())   # fills that window
    session = gui.connect_ssh("10.0.0.5", username="root", password="…")
    gui.wait_for("session_connected", session)
    gui.send_line(session, "uname -a")
    …
    gui.close()

NikShBridge runs as a process of its own (``python -m nikshbridge``, or the
bundled exe where this Python has no PySide6) started with ``--embed`` and
``--control stdio``; this module speaks the JSON-lines protocol described in
EMBEDDING.md. Hosts in other languages speak the same protocol directly.

Calls block until NikShBridge answers, which it does at once (see control.py). On
Windows a waiting call keeps answering the window messages the embedded window
sends to this thread, so calling from your UI thread cannot deadlock the two.
Events arrive on a background thread: use ``on_event`` callbacks (marshal to
your UI thread yourself), or ``poll_events()`` from a UI timer.

Two threads read for you. One reads NikShBridge's output and does nothing else: it
hands every answer to the call waiting for it. The other runs your ``on_event``
and ``call_async`` callbacks, one at a time, in the order things arrived — so a
callback may itself ``call()`` or ``wait_for()``: the answer is read meanwhile.
(Both used to run on the one reader, so a call from a callback waited for an
answer only it could read, for the whole timeout.)
"""

from __future__ import annotations

import base64
import collections
import importlib.util
import itertools
import json
import os
import queue
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Union

PROTOCOL = 1

__all__ = ["NikShBridgeProcess", "NikShBridgeError", "gui_command", "PROTOCOL"]


class NikShBridgeError(RuntimeError):
    """NikShBridge refused or failed a request, did not answer, or is not running.
    ``type`` is the name of the error on NikShBridge's side, when there was one."""

    def __init__(self, message: str, type: str = ""):
        super().__init__(message)
        self.type = type


def gui_command() -> List[str]:
    """How to start the NikShBridge GUI from here: this Python when it has
    PySide6, otherwise the Windows app bundled in the wheel (unpacked once per
    version, see bundled.py)."""
    if not getattr(sys, "frozen", False) and importlib.util.find_spec("PySide6"):
        return [sys.executable, "-m", "nikshbridge"]
    from . import bundled
    exe = bundled.ensure_app()
    if exe:
        return [exe]
    raise NikShBridgeError('the NikShBridge GUI needs PySide6 (pip install nikshbridge) '
                        "or the bundled Windows app")


# --------------------------------------------------------------------------- #
# Waiting without freezing a window that shares our input queue
# --------------------------------------------------------------------------- #
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32")
    _user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                     wintypes.UINT, wintypes.UINT, wintypes.UINT]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _PM_QS_SENDMESSAGE = 0x0040 << 16          # PM_NOREMOVE (0) | QS_SENDMESSAGE

    def _pump() -> None:
        """Deliver messages other threads SENT to this one (and nothing else: no
        posted message is taken off the queue). The embedded window is a child
        of a window of this thread, so focus changes there send messages here."""
        msg = wintypes.MSG()
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, _PM_QS_SENDMESSAGE)

    _kernel32 = ctypes.WinDLL("kernel32")
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.SetFocus.argtypes = [wintypes.HWND]
    _user32.SetFocus.restype = wintypes.HWND
    _user32.GetFocus.restype = wintypes.HWND
    _user32.IsChild.argtypes = [wintypes.HWND, wintypes.HWND]

    class _KeyboardMover:
        """Gives windows the keyboard from a thread of its own.

        SetFocus tells the window that loses the keyboard, and waits until it
        has taken that in. Between a host and the NikShBridge inside it that is a
        window of the other program: called on a window's own thread, a busy
        program on one side stops the other. Here only this thread waits."""

        def __init__(self):
            self._wanted: queue.Queue = queue.Queue()
            self._thread = None
            self._lock = threading.Lock()

        def move(self, window: int, beside: int = 0) -> None:
            """The keyboard to *window*; *beside*: a window whose thread shares
            its input (Windows joins a parent's and child's, but not reliably)."""
            self._wanted.put((int(window), int(beside or 0)))
            with self._lock:
                if self._thread is None:
                    self._thread = threading.Thread(target=self._run, daemon=True,
                                                    name="shellcentral-keyboard")
                    self._thread.start()

        def _run(self) -> None:
            message = wintypes.MSG()             # (gives the thread an input queue)
            _user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
            me = _kernel32.GetCurrentThreadId()
            while True:
                window, beside = self._wanted.get()
                while not self._wanted.empty():  # only the latest wish counts
                    window, beside = self._wanted.get()
                theirs = _user32.GetWindowThreadProcessId(window, None)
                other = _user32.GetWindowThreadProcessId(beside, None) if beside else 0
                if not theirs:
                    continue                     # the window has gone
                if other and other != theirs:
                    _user32.AttachThreadInput(theirs, other, True)
                if _user32.AttachThreadInput(me, theirs, True):
                    try:
                        _user32.SetFocus(window)
                    finally:
                        _user32.AttachThreadInput(me, theirs, False)

    move_keyboard = _KeyboardMover().move

    def keyboard_inside(window: int) -> bool:
        """Whether *window* or a child of it has the keyboard, as far as the
        calling thread's input state knows."""
        focus = _user32.GetFocus()
        return bool(focus) and (focus == window or bool(_user32.IsChild(window, focus)))
else:
    def _pump() -> None:
        pass

    def move_keyboard(window: int, beside: int = 0) -> None:
        pass

    def keyboard_inside(window: int) -> bool:
        return False


_MAX_SHUTDOWN_WAIT = 60.0      # the most `shutdown` waits for remote releases
_LAST_WAIT = 30.0              # s from its last output to the end of the process
_INBOX = 50_000                # events kept for poll_events()


def _shutdown_wait(wait) -> float:
    """``close(wait=…)`` as NikShBridge takes it: 0 to 60 s (more counts as 60)."""
    try:
        wait = float(wait)
    except (TypeError, ValueError):
        return 6.0
    if wait != wait:                     # NaN
        return 6.0
    return min(max(wait, 0.0), _MAX_SHUTDOWN_WAIT)


def _wait(flag: threading.Event, timeout: Optional[float]) -> bool:
    deadline = None if timeout is None else time.monotonic() + timeout
    while not flag.wait(0.01):
        _pump()
        if deadline is not None and time.monotonic() >= deadline:
            return flag.is_set()
    return True


class _Pending:
    def __init__(self, callback=None):
        self.done = threading.Event()
        self.message: dict = {}
        self.callback = callback
        self.rid = 0


# --------------------------------------------------------------------------- #
class NikShBridgeProcess:
    """A running NikShBridge GUI, embedded in (or next to) your application."""

    def __init__(self, process: subprocess.Popen,
                 on_event: Optional[Callable[[dict], None]] = None):
        self.process = process
        self._asked_to_end = False
        self._exit_code: Optional[int] = None
        self._crash_log: Optional[tuple] = None      # (path, its size at the start)
        self._ids = itertools.count(1)
        self._pending: Dict[int, _Pending] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._history: collections.deque = collections.deque(maxlen=5000)
        # (bounded: a host that takes its events by callback never polls)
        self._inbox: collections.deque = collections.deque(maxlen=_INBOX)
        self._callbacks: List[Callable[[dict], None]] = [on_event] if on_event else []
        self._stderr: collections.deque = collections.deque(maxlen=200)
        self.ready: dict = {}
        # (callback, argument) for the dispatcher, in arrival order; None ends it
        self._dispatch: queue.Queue = queue.Queue()
        self._stderr_reader = threading.Thread(target=self._drain_stderr,
                                               name="shellcentral-stderr", daemon=True)
        self._stderr_reader.start()
        threading.Thread(target=self._run_callbacks, name="shellcentral-callbacks",
                         daemon=True).start()
        threading.Thread(target=self._read, name="shellcentral-events", daemon=True).start()

    # ---- starting ----
    @classmethod
    def launch(cls, parent: Optional[int] = None, *, hide: Iterable[str] = (),
               theme: Optional[str] = None,
               command: Optional[Sequence[str]] = None, env: Optional[dict] = None,
               cwd: Optional[str] = None, timeout: float = 60.0,
               hosting: Optional[str] = None, layout: Optional[str] = None,
               font_family: Optional[str] = None, font_size: Optional[float] = None,
               on_event: Optional[Callable[[dict], None]] = None,
               frameless: bool = False) -> "NikShBridgeProcess":
        """Start NikShBridge. ``parent`` is the native handle of the window it should
        fill (an HWND on Windows: ``frame.winfo_id()``, ``int(widget.winId())``,
        ``panel.Handle``); without one it opens as a window of its own. ``hide``
        names parts not to show (menu_bar, ribbon, sidebar, log_dock,
        status_bar, home, settings_entry); ``theme`` as for NikShBridgeWidget.

        ``hosting``: ``"child"`` (the default: a child window of the parent) or
        ``"owned"`` (Windows: a window of its own kept exactly over the parent,
        sharing no input with your thread). ``layout`` (``"standard"`` or
        ``"compact"``), ``font_family`` and ``font_size`` (points, 8 to 12) are
        NikShBridge's for this run, from the first paint, and never saved; its
        terminals keep their own font. ``frameless`` (without a parent): a window
        without frame or taskbar button, hidden until you place it
        (``set_geometry``, in screen pixels) and show it (``set_visible``); its
        handle is ``window``. ``on_event`` is registered before the
        process is read: it misses no event, ``ready`` included.

        It waits for ``ready``, up to *timeout* seconds: call it from a worker
        thread (``embed_qt.NikShBridgeHost`` does), as :meth:`close`."""
        argv = list(command or gui_command()) + ["--control", "stdio"]
        if parent:
            argv += ["--embed", str(int(parent))]
            if hosting:
                argv += ["--hosting", hosting]
        elif frameless:
            argv += ["--frameless"]
        hide = list(hide)
        if hide:
            argv += ["--hide", ",".join(hide)]
        if theme:
            argv += ["--theme", theme]
        if layout:
            argv += ["--layout", layout]
        if font_family:
            argv += ["--font-family", font_family]
        if font_size:
            argv += ["--font-size", f"{float(font_size):g}"]
        flags = 0x08000000 if os.name == "nt" else 0       # CREATE_NO_WINDOW
        process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=env, cwd=cwd,
                                   creationflags=flags)
        gui = cls(process, on_event)
        try:
            gui.ready = gui.wait_for("ready", timeout=timeout)
        except NikShBridgeError:
            gui.kill()
            raise
        if gui.ready.get("protocol") != PROTOCOL:
            gui.kill()
            raise NikShBridgeError(f"NikShBridge speaks protocol {gui.ready.get('protocol')}, "
                                f"this client {PROTOCOL}")
        gui._remember_crash_log()
        return gui

    @property
    def window(self) -> Optional[int]:
        """NikShBridge's own native window handle."""
        return self.ready.get("window")

    @property
    def version(self) -> str:
        return self.ready.get("version", "")

    @property
    def is_running(self) -> bool:
        return self.process.poll() is None

    def stderr_tail(self) -> str:
        """The last lines NikShBridge wrote to standard error (for diagnostics)."""
        return "\n".join(self._stderr)

    @property
    def features(self) -> List[str]:
        """What this NikShBridge has beyond the first version of the protocol."""
        return list(self.ready.get("features") or ())

    @property
    def asked_to_end(self) -> bool:
        """Whether this side ended it, or asked it to (``close``, ``kill``, a
        ``shutdown`` request): the end is then no surprise."""
        return self._asked_to_end

    @property
    def exit_code(self) -> Optional[int]:
        """The process's exit code once it has ended (the ``exited`` event has it
        too), None before."""
        return self._exit_code if self._exit_code is not None else self.process.poll()

    def _remember_crash_log(self) -> None:
        path = self.ready.get("crash_log")
        if path:
            try:
                self._crash_log = (path, os.path.getsize(path))
            except OSError:
                self._crash_log = (path, 0)

    def crash_record(self) -> str:
        """What was written to NikShBridge's ``crash.log`` since it started (the
        last 8000 characters at most): where its threads were in a native crash,
        and errors it survived. Another NikShBridge running meanwhile writes to the
        same file."""
        if self._crash_log is None:
            return ""
        path, start = self._crash_log
        try:
            with open(path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                if fh.tell() >= start:           # (else it was trimmed meanwhile)
                    fh.seek(start)
                else:
                    fh.seek(0)
                return fh.read().decode("utf-8", "replace")[-8000:].strip()
        except OSError:
            return ""

    # ---- the wire ----
    def _read(self) -> None:
        for raw in self.process.stdout:
            try:
                message = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            if not isinstance(message, dict):    # something else printed it
                continue
            if "event" in message:
                # (its own "exited" is held back: the end is told once, below,
                # when the process has ended and the exit code is known)
                if message["event"] != "exited":
                    self._on_event(message)
                continue
            with self._lock:
                pending = self._pending.pop(message.get("id"), None)
            if pending is not None:
                self._answer(pending, message)
        # the process is gone: nobody will answer what is still waiting. Let its
        # last words on stderr arrive first, so errors can quote them.
        self._stderr_reader.join(2.0)
        with self._lock:
            waiting, self._pending = list(self._pending.values()), {}
        for pending in waiting:
            self._answer(pending, {"ok": False, "error": "NikShBridge has exited",
                                   "type": "Exited"})
        try:
            code = self.process.wait(_LAST_WAIT)
        except subprocess.TimeoutExpired:      # it said goodbye and hangs: end it
            try:
                self.process.kill()
            except OSError:
                pass
            code = self.process.wait()
        self._exit_code = code
        self._on_event({"event": "exited", "exit_code": code, "asked": self._asked_to_end})
        self._dispatch.put(None)

    def _answer(self, pending: "_Pending", message: dict) -> None:
        pending.message = message
        pending.done.set()               # a waiting call() returns now
        if pending.callback is not None:
            self._dispatch.put((pending.callback, self._outcome(message)))

    def _run_callbacks(self) -> None:
        """The host's callbacks, one at a time, in order, off the reader thread:
        a callback that calls NikShBridge waits for an answer the reader delivers."""
        while True:
            item = self._dispatch.get()
            if item is None:
                return
            self._safe(*item)

    def _drain_stderr(self) -> None:
        for raw in self.process.stderr:
            self._stderr.append(raw.decode("utf-8", "replace").rstrip())

    def _on_event(self, message: dict) -> None:
        self._history.append(message)    # here: wait_for() sees it at once
        self._inbox.append(message)
        for callback in list(self._callbacks):
            self._dispatch.put((callback, message))

    @staticmethod
    def _safe(fn, arg) -> None:
        try:
            fn(arg)
        except Exception:                # a host callback must not kill the reader
            import traceback
            traceback.print_exc()

    @staticmethod
    def _outcome(message: dict):
        if message.get("ok"):
            return message.get("result")
        return NikShBridgeError(message.get("error", "failed"), message.get("type", ""))

    def _send(self, cmd: str, args: dict, callback=None) -> _Pending:
        if not self.is_running:
            raise NikShBridgeError("NikShBridge is not running" + (
                f":\n{self.stderr_tail()}" if self._stderr else ""))
        if cmd == "shutdown":
            self._asked_to_end = True
        rid = next(self._ids)
        pending = _Pending(callback)
        pending.rid = rid
        with self._lock:
            self._pending[rid] = pending
        line = json.dumps({"id": rid, "cmd": cmd, "args": args}) + "\n"
        try:
            with self._write_lock:
                self.process.stdin.write(line.encode("utf-8"))
                self.process.stdin.flush()
        except (OSError, ValueError) as exc:    # ValueError: stdin closed (close())
            with self._lock:
                self._pending.pop(rid, None)
            raise NikShBridgeError(f"NikShBridge is not listening: {exc}") from exc
        return pending

    # ---- requests ----
    def call(self, cmd: str, *, timeout: float = 30.0, **args):
        """Send one request and return its result (``NikShBridgeError`` if refused)."""
        return self._request(cmd, args, timeout)

    def _request(self, cmd: str, args: dict, timeout: float):
        pending = self._send(cmd, args)
        if not _wait(pending.done, timeout):
            with self._lock:
                self._pending.pop(pending.rid, None)
            raise NikShBridgeError(f"{cmd}: no answer within {timeout} s")
        outcome = self._outcome(pending.message)
        if isinstance(outcome, NikShBridgeError):
            raise outcome
        return outcome

    def call_async(self, cmd: str, callback: Optional[Callable] = None, **args) -> None:
        """Send a request without waiting. ``callback(result_or_NikShBridgeError)``
        runs on the callback thread (with the events, in order); it also runs,
        with an error, if NikShBridge exits first."""
        self._send(cmd, args, callback)

    # ---- events ----
    def on_event(self, callback: Callable[[dict], None]) -> None:
        """``callback(event_dict)`` for every event, on the callback thread: one
        at a time, in order. It may ``call()`` NikShBridge and ``wait_for()``."""
        self._callbacks.append(callback)

    def poll_events(self) -> List[dict]:
        """Events since the last poll (the latest 50 000) — call it from a UI
        timer."""
        out = []
        while self._inbox:
            out.append(self._inbox.popleft())
        return out

    def wait_for(self, event: str, session: Optional[str] = None, *,
                 timeout: float = 30.0, since: int = 0) -> dict:
        """The first event of this kind (for this session) — including one that
        already arrived — waiting up to ``timeout`` seconds for it."""
        deadline = time.monotonic() + timeout
        while True:
            for message in list(self._history)[since:]:
                if message.get("event") == event and \
                        (session is None or message.get("session") == session):
                    return message
                if message.get("event") == "exited" and event != "exited":
                    raise NikShBridgeError(f"NikShBridge exited while waiting for {event}"
                                        + (f":\n{self.stderr_tail()}" if self._stderr else ""))
            if time.monotonic() >= deadline:
                raise NikShBridgeError(f"no {event} event within {timeout} s")
            _pump()
            time.sleep(0.01)

    # ---- opening ----
    # An opened session gets the keyboard (``focus``, default true): with
    # hosting="owned" that needs NikShBridge's window in front, which only a
    # program in front may allow, so each open allows it first, as activate does.
    def _opening(self, options: dict) -> dict:
        if options.get("focus", True):
            self.allow_foreground()
        return options

    def connect_ssh(self, host: str, **options) -> str:
        """Open an SSH tab; returns its session id at once. Watch for its
        ``session_connected`` / ``session_failed`` event. Options as
        NikShBridgeWidget.connect_ssh (username, password, port, key_file, …),
        and ``focus`` / ``twin`` (see EMBEDDING.md)."""
        return self.call("connect_ssh", host=host, **self._opening(options))["session"]

    def open_serial(self, device: str, **options) -> str:
        return self.call("open_serial", device=device, **self._opening(options))["session"]

    def open_serial_over_ssh(self, device: str, host: str, **options) -> str:
        return self.call("open_serial_over_ssh", device=device, host=host,
                         **self._opening(options))["session"]

    def pause(self, reason: str = "", timeout_s: float = 600.0) -> dict:
        """The ADB part lets go of adb and scrcpy until :meth:`resume` (a flash, an update of their files); SSH and serial sessions go
        on. Returns once it is so, ``{"paused", "reason", "timeout_s", "server", "running"}`` (up to about two minutes); raises
        NikShBridgeError with the reason when it could not ("refused: a recording runs on …")."""
        return self.call("pause", reason=reason, timeout_s=timeout_s, timeout=150.0)

    def resume(self) -> dict:
        """End :meth:`pause`: ``{"paused": False, "server", "error"}``; fine without a pause."""
        return self.call("resume", timeout=90.0)

    def hold_ssh(self, reason: str) -> dict:
        """SSH waits while a unit is flashed (no input, no reconnect, no new SSH session); ``""`` ends it and the sessions that
        lost their connection connect again. ``{"held", "sessions"}``."""
        return self.call("hold_ssh", reason=reason)

    def reserve_ports(self, ports: dict) -> dict:
        """The serial ports of this PC the host uses (``{"COM12": "why"}``, the whole set; ``{}`` none): those open are let go and
        stay closed until no longer reserved. Returns once they are free: ``{"reserved", "let_go"}``."""
        return self.call("reserve_ports", ports=ports, timeout=60.0)

    def watch_only(self, reason: str) -> dict:
        """While a test runs: no typing, no closing, no new session; ``""`` ends it. ``{"watch_only"}``."""
        return self.call("watch_only", reason=reason)

    def asleep(self, hosts: list, reason: str = "") -> dict:
        """These targets are known to be off: their SSH sessions wait quietly for :meth:`reconnect` (or Shift+R); ``[]`` ends it.
        ``{"asleep"}``."""
        return self.call("asleep", hosts=list(hosts), reason=reason)

    def open_device(self, serial: str = "", **options) -> str:
        """Open a phone or head unit over ADB; options as NikShBridgeWidget.open_device (host, port, first_page, …)."""
        return self.call("open_device", serial=serial, **self._opening(options))["session"]

    def open_saved(self, name: str, **options) -> str:
        return self.call("open_saved", name=name, **self._opening(options))["session"]

    def open_local_terminal(self, **options) -> str:
        return self.call("open_local_terminal", **self._opening(options))["session"]

    # ---- sessions ----
    def sessions(self) -> List[dict]:
        return self.call("sessions")

    def current_session(self) -> Optional[str]:
        return self.call("current_session")["session"]

    def saved_session_names(self) -> List[str]:
        return self.call("saved_session_names")

    def saved_sessions(self) -> List[dict]:
        """The saved sessions without their passwords: ``{"name", "kind", "host",
        "device", "username", "port"}`` each."""
        return self.call("saved_sessions")

    def save_session(self, kind: str, name: str, *, overwrite: bool = False,
                     **options) -> str:
        """Save a session without opening it; returns its name. ``kind``:
        ``"ssh"``, ``"serial"`` or ``"serial_over_ssh"``; options as
        ``connect_ssh`` / ``open_serial`` / ``open_serial_over_ssh``. No password
        is stored, and giving one is refused; so is a name in use, unless
        ``overwrite``."""
        return self.call("save_session", kind=kind, name=name, overwrite=overwrite,
                         **options)["name"]

    def send(self, session: str, data: Union[str, bytes]) -> None:
        if isinstance(data, str):
            self.call("send", session=session, text=data)
        else:
            self.call("send", session=session,
                      data_base64=base64.b64encode(bytes(data)).decode("ascii"))

    def send_line(self, session: str, text: str) -> None:
        self.call("send_line", session=session, text=text)

    def screen_text(self, session: str) -> str:
        return self.call("screen_text", session=session)["text"]

    def run(self, session: str, command: str, timeout: float = 60.0) -> dict:
        """Run a command over the session's SSH connection, or as ``adb shell``
        on an ADB session's device (never in its terminal): ``{"exit_code",
        "stdout", "stderr", "duration"}``. ``timeout`` 0 is no limit (the answer
        is then waited for as long as it takes)."""
        return self._request("run", {"session": session, "command": command,
                                     "timeout": timeout},
                             timeout + 15 if timeout else None)

    def device(self, session: str, action: str, *, timeout: Optional[float] = None, **args) -> dict:
        """Work an ADB session's device: *action* ``tap`` (x, y), ``swipe`` (x1, y1,
        x2, y2, ms), ``key`` (code, long), ``text`` (text), ``push`` (local, remote),
        ``pull`` (remote, local), ``install`` (apk, replace, downgrade, grant),
        ``reboot`` (mode) or ``screenshot`` (path), with those *args* (``display``
        too for a tap, swipe, key, text or screenshot). Returns ``{"ok": True, …}``
        or raises ``NikShBridgeError``. Waits up to *timeout* s for the answer
        (None: as long as it takes, for a big copy or an install)."""
        return self._request("device", dict(args, session=session, action=action), timeout)

    def activate(self, session: str) -> None:
        self.allow_foreground()
        self.call("activate", session=session)

    def rename_session(self, session: str, name: str) -> None:
        """Another name on an open session's tab (a saved session keeps its own)."""
        self.call("rename_session", session=session, name=name)

    def release_port(self, session: str, note: str = "") -> None:
        """Close a serial session's port on this PC for another program; returns
        once it is free. The tab and its text stay; ``note`` (why) shows in it."""
        self.call("release_port", session=session, note=note)

    def reopen_port(self, session: str) -> None:
        """Open a released port again: ``session_connected`` follows, or
        ``session_failed`` while another program has it (then ask again)."""
        self.call("reopen_port", session=session)

    def devices(self, follow: bool = True) -> list:
        """The phones and head units adb lists; with *follow* each change comes as a ``devices`` event (the first one once adb has
        answered)."""
        return self.call("devices", follow=follow)

    def pages(self, session: str) -> dict:
        """``{"pages": ["Terminal", "Files", ...], "page": the one that shows}``"""
        return self.call("pages", session=session)

    def show_page(self, session: str, page: str) -> None:
        self.call("show_page", session=session, page=page)

    def screen(self, session: str, action: str, display: Optional[int] = None) -> None:
        """"start" or "stop" a device's screen (that *display* of it): ``screen_started`` and ``screen_ended`` follow."""
        self.call("screen", session=session, action=action, display=display)

    def screens(self) -> list:
        """The devices' screens that run now."""
        return self.call("screens")

    def busy(self) -> list:
        """What would be lost if NikShBridge ended now: recordings, copies, installs of a device."""
        return self.call("busy")

    def close_session(self, session: str) -> None:
        self.call("close_session", session=session)

    # ---- the window ----
    def focus(self) -> None:
        """Give NikShBridge the keyboard."""
        self.allow_foreground()
        self.call("focus")

    def cancel_progress(self, progress: str) -> None:
        """Cancel the transfer whose ``progress`` event has that key ("p13")."""
        self.call("cancel_progress", progress=progress)

    def press_toast(self, toast: str, action: str) -> None:
        """Press a button of a message your program shows itself: one of the ``actions`` of its ``toast`` event."""
        self.call("press_toast", toast=toast, action=action)

    def allow_foreground(self) -> None:
        """Windows: let NikShBridge's process bring its window to the front, which it
        needs to take the keyboard with ``hosting="owned"`` (your program can
        allow it only while it is in front itself). ``focus`` and ``activate``
        do this themselves."""
        pid = self.ready.get("pid")
        if os.name == "nt" and pid:
            _user32.AllowSetForegroundWindow(wintypes.DWORD(pid))

    def ui(self) -> dict:
        """The parts that show, ``layout``, ``theme`` and the smallest size NikShBridge
        fits in: ``min_width_px`` / ``min_height_px`` in device pixels,
        ``min_width`` / ``min_height`` in its logical ones, ``pixel_ratio``. The
        ``min_size`` event says when that changes."""
        return self.call("ui")

    def set_geometry(self, x: int, y: int, width: int, height: int) -> None:
        """Sit at this rectangle of the parent window (physical pixels) instead of
        filling it — e.g. over a placeholder in a web page."""
        self.call("set_geometry", x=x, y=y, width=width, height=height)

    def fill_parent(self) -> None:
        self.call("fill_parent")

    def set_visible(self, visible: bool) -> None:
        self.call("set_visible", visible=visible)

    def set_theme(self, name: str) -> None:
        self.call("set_theme", name=name)

    def set_chrome(self, **parts: bool) -> None:
        self.call("set_chrome", **parts)

    def trigger_action(self, name: str) -> None:
        self.call("trigger_action", name=name)

    def menus(self) -> List[dict]:
        """NikShBridge's menus as they are now, to show in your own: each
        ``{"text", "visible", "items"}``, an item an action (``name`` for
        ``trigger_action``, ``text``, ``enabled``, ``checkable``, ``checked``,
        ``visible``, ``shortcut``, ``tip``), a menu or ``{"separator": True}``. The
        ``actions_changed`` event says when to ask again."""
        return self.call("menus")

    def confirm_close(self, ask: bool = True, timeout: Optional[float] = None) -> dict:
        """What closing would end: ``{"ok", "asked", "sessions", "unsaved_editors"}``.
        With something open the user is asked, unless ``ask`` is False; ``ok``
        is whether closing is fine (nothing open, or the user agreed). It waits
        for the user: on your UI thread use ``call_async("confirm_close",
        callback, detail=True)`` instead.

        A NikShBridge without the feature ``confirm_close_detail`` always asks
        (``ask=False`` is refused) and does not tell the editors (None)."""
        if "confirm_close_detail" not in self.features:
            if not ask:
                raise NikShBridgeError("confirm_close: this NikShBridge cannot answer without "
                                        "asking (it lacks the feature confirm_close_detail)")
            sessions = self._request("sessions", {}, 30.0)
            fine = bool(self._request("confirm_close", {}, timeout))
            return {"ok": fine, "asked": bool(sessions) or not fine, "sessions": sessions,
                    "unsaved_editors": None}
        return self._request("confirm_close", {"ask": ask, "detail": True}, timeout)

    def show_settings(self) -> None:
        self.call("show_settings")

    # ---- settings, for a host that shows them on a page of its own ----
    def settings_schema(self) -> dict:
        return self.call("settings_schema")

    def settings(self) -> dict:
        return self.call("settings")

    def apply_settings(self, changes: dict, persist: bool = True) -> dict:
        return self.call("apply_settings", changes=changes, persist=persist)

    def run_settings_action(self, key: str, timeout: float = 60.0) -> dict:
        return self.call("run_settings_action", key=key, timeout=timeout)

    def new_session_dialog(self) -> None:
        self.call("new_session_dialog")

    # ---- the end ----
    def close(self, wait: float = 6.0, timeout: float = 20.0) -> int:
        """Close every session (waiting up to ``wait`` s, 0 to 60, for remote
        ports to be released) and end the process. Returns its exit
        code. The process gets ``timeout`` s to end, and at least ``wait`` + 5;
        only then is it killed (its sessions are not released then)."""
        wait = _shutdown_wait(wait)
        self._asked_to_end = True
        if self.is_running:
            try:
                self.call("shutdown", wait=wait, timeout=5.0)
            except NikShBridgeError as exc:
                if exc.type != "Exited":
                    # refused, or no answer: closing its stdin ends it as cleanly
                    self._hang_up()
        deadline = time.monotonic() + max(float(timeout), wait + 5.0)
        while self.process.poll() is None and time.monotonic() < deadline:
            _pump()
            time.sleep(0.02)
        if self.process.poll() is None:
            self.kill()
        for stream in (self.process.stdin,):
            try:
                stream.close()
            except OSError:
                pass
        return self.process.wait()

    def _hang_up(self) -> None:
        """Close NikShBridge's stdin: it notices, closes every session cleanly and
        ends, as for ``shutdown``."""
        try:
            with self._write_lock:
                self.process.stdin.close()
        except (OSError, ValueError):
            pass

    def kill(self) -> None:
        self._asked_to_end = True
        try:
            self.process.kill()
        except OSError:
            pass

    def __enter__(self) -> "NikShBridgeProcess":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

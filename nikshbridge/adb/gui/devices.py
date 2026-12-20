"""Which devices there are, for the window: the start page, New session and the sessions themselves.

:class:`DeviceWatch` follows adb's own change feed (``host:track-devices-l``), so a device that is plugged in shows at once and no timer
runs adb. Where no adb server runs it starts the one adb has, once, and again should it die, with the open sessions held meanwhile.
Nothing of it runs on the window's thread, and nothing at all starts before :meth:`DeviceWatch.start`: with the ADB part off the window
does not call it.

:func:`connect_wifi`, :func:`pair` and :func:`discover` block; a form runs them with ``qtutil.run_job``.
"""

from __future__ import annotations

import json
import re
import logging
import os
import threading
import time
import weakref
from typing import NamedTuple

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from ..devices import _parse_line, is_mdns_serial, is_network_serial
from ..tools import adb_reply, adb_request, is_adb_server_alive, local_adb_port
from .adb_path import gui_adb_path
from ..._jsonstore import atomic_write_json
from ...gui import qtutil as window_qtutil
from ...paths import state_path
from .qtutil import FunctionThread, park_thread, thread_running

_log = logging.getLogger("nikshbridge.adb")
_HOST = "127.0.0.1"
_running = None                      # the DeviceWatch that runs, if any
_sessions = weakref.WeakSet()        # the open AdbSessions


class Found(NamedTuple):
    """A device adb lists."""
    serial: str
    name: str            # its model, as a person writes it
    state: str           # adb's word: "device" (ready), "unauthorized", "offline", "recovery" ...
    how: str             # "USB", "Wi-Fi", "Emulator"; "USB · Wi-Fi" for one phone there both ways (see merged)
    also: tuple = ()     # the serials of the same phone's other ways (M1)

    @property
    def ready(self) -> bool:
        return self.state == "device"

    @property
    def hint(self) -> str:
        """What to do about a device that is not ready ("" for one that is)."""
        return {"device": "", "unauthorized": "Accept the USB debugging question on its screen",
                "offline": "Not answering: plug it in again", "no permissions": "This account may not use it: see the udev rules"
                }.get(self.state, f"Started into {self.state}")


def address_of(serial: str) -> tuple:
    """``(host, port)`` of a device adb lists by its address, ``("", 0)`` for any other."""
    if is_network_serial(serial) and not is_mdns_serial(serial):
        host, _, port = serial.rpartition(":")
        if host and port.isdigit():
            return host.strip("[]"), int(port)
    return "", 0


def describe(device) -> Found:
    serial = device.serial
    how = ("Emulator" if serial.startswith("emulator-") else "Wi-Fi" if is_mdns_serial(serial) or is_network_serial(serial) else "USB")
    name = (device.model or device.product or device.device or "").replace("_", " ").strip()
    return Found(serial, name or serial, device.state, how)


# M1: a phone there by cable and by wireless debugging is one entry. One phone = the same serial of its own over both ways:
# the cable's serial, the "adb-SERIAL-xxxxxx" of an mDNS name, and for an address the phone's ro.serialno, asked once.
_own_serials: dict = {}          # address serial -> the phone's own serial ("" when it did not say)
_MDNS_TAIL_RE = re.compile(r"-[^-]*\._adb(?:-tls-connect)?\._tcp\.?$", re.IGNORECASE)


# (second reader, 19.12.) many head units and boards leave ro.serialno at a placeholder: such a serial says nothing about which
# unit it is, and two units never become one entry by it
_PLACEHOLDER_RE = re.compile(r"^(?:0123456789abcdef|1234567890abcdef|0123456789|unknown|null|none|(.)\1*)$", re.IGNORECASE)


def _says_who(serial: str) -> bool:
    return len(serial) >= 6 and not _PLACEHOLDER_RE.match(serial)


def own_serial(found) -> str:
    """The phone's own serial behind *found*'s way to it (its adb serial where that is all there is to know, or where its own is
    a placeholder that many units share)."""
    serial = found.serial
    if is_mdns_serial(serial):
        inner = _MDNS_TAIL_RE.sub("", serial)
        own = inner[4:] if inner.lower().startswith("adb-") and len(inner) > 4 else ""
        return own if _says_who(own) else serial
    if is_network_serial(serial):
        own = _own_serials.get(serial) or ""
        return own if _says_who(own) else serial
    return serial


def forget_gone(listed) -> None:
    """An address adb does not list any more forgets whose it was: on a bench it can be another unit's when it comes back."""
    listed = set(listed)
    for serial in [s for s in _own_serials if s not in listed]:
        del _own_serials[serial]


def merged(found: list) -> list:
    """*found* with one entry per phone: the ready way first and, both ready, the cable (a new session takes it); the
    others in ``also``. ``how`` names the ready ways ("USB · Wi-Fi")."""
    groups, order = {}, []
    for f in found:
        key = own_serial(f) if f.how != "Emulator" and _says_who(own_serial(f)) else f.serial
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(f)
    out = []
    for key in order:
        ways = groups[key]
        if len(ways) == 1:
            out.append(ways[0])
            continue
        ways = sorted(ways, key=lambda f: (not f.ready, f.how != "USB"))
        first = ways[0]
        hows = list(dict.fromkeys(f.how for f in ways if f.ready)) or [first.how]
        out.append(first._replace(how=" · ".join(hows), also=tuple(f.serial for f in ways[1:])))
    return out


def _ask_own_serial(serial: str) -> str:
    """The phone *serial* (an address) says its own serial, through adb's server (no adb process, 3 s at most)."""
    import socket
    with socket.create_connection(("127.0.0.1", local_adb_port()), timeout=3.0) as sock:
        if not adb_request(sock, f"host:transport:{serial}") or not adb_request(sock, "shell:getprop ro.serialno"):
            return ""
        data = b""
        while len(data) < 200:
            part = sock.recv(200)
            if not part:
                break
            data += part
    text = data.decode("ascii", "replace").strip()
    return text if text and len(text) < 64 and " " not in text else ""


def look_up_own_serial(serial: str) -> str:
    """Ask the phone at the address *serial* its own serial, once (its answer, also none, is kept)."""
    if serial not in _own_serials:
        try:
            _own_serials[serial] = _ask_own_serial(serial)
        except Exception:                        # (gone, or not a phone that answers: it stays an entry of its own)
            _own_serials[serial] = ""
    return _own_serials[serial]


class _Tracker(QThread):
    """Reads adb's change feed. ``lost``: the feed ended and nobody listens on the server's port any more (a feed that is only reset is
    opened again and says nothing)."""

    result = Signal(list)
    lost = Signal()

    def __init__(self):
        super().__init__()
        self._stop = threading.Event()
        self._sock = None
        self._expected = 0.0         # when somebody saw the server answer (expect)

    def expect(self) -> None:
        """The server has just answered somebody else: gone again before a feed has opened, it is lost all the same."""
        self._expected = time.monotonic()

    def stop(self) -> None:
        self._stop.set()
        sock = self._sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def run(self):
        import socket
        served, since = False, 0.0   # a feed ran since the server was last reported gone
        while not self._stop.is_set():
            opened = False
            sock = self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(4.0)             # (Windows takes 2 s to say that nobody listens on a port)
                asked = time.monotonic()
                try:
                    sock.connect((_HOST, local_adb_port()))
                except ConnectionRefusedError:
                    expected = 0.0 < self._expected < asked
                    if (served or expected) and not self._stop.is_set():
                        served = False
                        if expected:
                            self._expected = 0.0
                        self.lost.emit()
                    raise
                sock.settimeout(2.0)
                if adb_request(sock, "host:track-devices-l"):
                    served = opened = True
                    since = time.monotonic()
                    sock.settimeout(0.5)
                    while not self._stop.is_set():
                        data = self._reply(sock)
                        if data is None:
                            break
                        lines = data.decode("utf-8", errors="replace").splitlines()
                        found = [d for d in map(_parse_line, lines) if d is not None]
                        if not self._stop.is_set():
                            self.result.emit(found)
            except (OSError, ValueError):
                pass
            except Exception:                    # a malformed report must not end the watch
                _log.exception("the device list")
            finally:
                self._sock = None
                sock.close()
            # a feed that ran a while and ended: look at once whether the server is still there
            self._stop.wait(0.2 if opened and time.monotonic() - since > 5.0 else 1.0)

    def _reply(self, sock):
        """The next report; quiet between changes is no error, and :meth:`stop` ends the wait."""
        import socket
        while not self._stop.is_set():
            try:
                if not sock.recv(1, socket.MSG_PEEK):
                    return None
            except socket.timeout:
                continue
            return adb_reply(sock, retry_timeouts=True)
        return None


def _start_server(fetch):
    """(whether adb's server answers, why not)"""
    from .. import tools, toolsdl
    if not tools.adb_available(gui_adb_path()):
        if not fetch or not toolsdl.auto_fetch_enabled():
            return False, "adb is not installed"
        toolsdl.ensure_tools()
        if not tools.adb_available(gui_adb_path()):
            return False, "adb is not installed and could not be fetched"
    if tools.ensure_adb_server(tools.find_adb(gui_adb_path()), timeout=20.0, port=local_adb_port()):
        return True, ""
    return False, tools.last_adb_server_error() or "the adb server did not start"


def _port_here(session):
    """The port of this PC's adb server a session uses; None for one on another PC."""
    config = getattr(getattr(session, "handler", None), "config", None)
    host = str(getattr(config, "adb_server_host", None) or "").strip().strip("[]").lower()
    if host in ("localhost", "::1") or host.startswith("127."):
        return int(config.adb_server_port)
    return None if host else local_adb_port(getattr(config, "adb_server_port", None))


def _hold():
    """The open sessions on this PC's adb server wait for its restart: each one's own reconnecting would start a second server."""
    held = []
    for session in list(_sessions):
        if session.handler is not None and _port_here(session) == local_adb_port():
            session.prepare_for_adb_restart()
            held.append(weakref.ref(session))
    return held


def _release(held, ok: bool) -> None:
    for ref in held:
        session = ref()
        if session is not None and session in _sessions:
            session.finish_adb_restart(ok)


def _last_file() -> str:
    return state_path("last-devices.json")


def _last_time() -> list:
    try:
        with open(_last_file(), encoding="utf-8") as fh:
            found = json.load(fh)
        if not 0 <= time.time() - float(found["at"]) <= 86400:
            return []
        return [{"serial": str(d["serial"]), "name": str(d["name"])} for d in found["devices"] if d["serial"]]
    except (OSError, ValueError, TypeError, KeyError):
        return []


class DeviceWatch(QObject):
    """The window's list of devices.

    ``changed(list)``: the devices now, as :class:`Found`. ``server(state, text)``: ``"starting"``, ``"ready"`` or ``"down"`` and a line
    for a person. ``log(text)``: lines for the log."""

    changed = Signal(list)
    server = Signal(str, str)
    log = Signal(str)

    SERVER_LIVED_S = 60.0
    SERVER_RESTARTS = 4              # the first, and three more within a minute each
    START_TRIES, TRY_AGAIN_MS = 3, 5000      # a start that failed
    GONE_MS = 400                    # an empty report counts after this long (adbd's restart gives one, too)

    def __init__(self, parent=None, *, fetch: bool = True):
        """*fetch*: adb is fetched when there is none (as on the first connect)."""
        super().__init__(parent)
        self._fetch = fetch
        self._tracker = self._starter = None
        self._devices, self._shown = [], None
        self._last_time = []                 # shown until adb has answered
        self._deaths, self._back, self._tries = 0, 0.0, 0
        self._given_up = False
        self._is_shared = self._was_shared = False
        self._jobs = set()
        self._held = []
        self._gone = QTimer(self)
        self._gone.setSingleShot(True)
        self._gone.setInterval(self.GONE_MS)
        self._gone.timeout.connect(self._show)

    # ---- on and off ----
    def running(self) -> bool:
        return self._tracker is not None

    def start(self) -> None:
        global _running
        if self._tracker is not None:
            return
        self._before = _running              # (a form's watch lives for a moment beside the window's)
        _running = self
        self._given_up = False
        self._last_time = _last_time()
        tracker = self._tracker = _Tracker()
        tracker.result.connect(self._on_devices)
        tracker.lost.connect(self._on_lost)
        tracker.start()
        self._start_server()

    def stop(self) -> None:
        """No device is listed any more; the adb server is left as it is (:func:`finish` ends it if that is wanted)."""
        global _running
        if _running is self:
            before = getattr(self, "_before", None)
            _running = before if before is not None and before.running() else None
        tracker, self._tracker = self._tracker, None
        starter, self._starter = self._starter, None
        self._gone.stop()
        window_qtutil.close_jobs(self._jobs)
        for thread in (tracker, starter):
            if thread is None:
                continue
            for name in ("result", "lost", "done", "fail"):
                signal = getattr(thread, name, None)
                if signal is not None:
                    try:
                        signal.disconnect()
                    except (RuntimeError, TypeError):
                        pass
            if thread is tracker:
                tracker.stop()
            if thread_running(thread):
                park_thread(thread)
        held, self._held = self._held, []
        _release(held, is_adb_server_alive(port=local_adb_port()) if held else False)
        self._devices = []
        if self._shown:
            self._shown = None
            self.changed.emit([])

    def last_time(self) -> list:
        """The devices that were connected when the program was used last (a day at most), until adb has answered:
        ``[{"serial", "name"}]``."""
        return list(self._last_time)

    def _remember(self) -> None:
        there = [{"serial": d.serial, "name": d.name} for d in map(describe, self._devices) if d.ready]
        if there:
            try:
                atomic_write_json(_last_file(), {"at": time.time(), "devices": there})
            except OSError:
                pass

    def devices(self) -> list:
        """The devices now, as :class:`Found`: one entry per phone (M1, see :func:`merged`)."""
        return merged(self.all_devices())

    def all_devices(self) -> list:
        """Every way adb lists, one entry each (a host's rows; a look-up by serial)."""
        return [describe(d) for d in self._devices]

    # ---- adb's server ----
    def _start_server(self) -> None:
        if thread_running(self._starter):
            return
        self.server.emit("starting", "The adb server is starting")
        starter = self._starter = FunctionThread(lambda fetch=self._fetch: _start_server(fetch))
        starter.done.connect(lambda found: self._on_server(*found))
        starter.fail.connect(lambda why: self._on_server(False, why))
        starter.start()

    def restart_server(self) -> None:
        """Restart ADB server: for a device that does not show."""
        self.run_task(_restart, "The adb server restarts")

    def _note_shared(self, was: bool, shared: bool) -> None:
        self._is_shared = shared
        if was and not shared:
            self.log.emit("[WARNING] This PC's devices were shared with other PCs and are not any more: Device › Share this PC's devices… shares them again")

    def busy(self) -> bool:
        """The adb server is being started, restarted or shared."""
        return thread_running(self._starter)

    def run_task(self, work, words: str) -> bool:
        """Run *work*, which stops and starts the adb server and returns ``(it answers, why not)``, on a thread; the sessions wait for it.
        False: the server is being started already, or nothing is watched."""
        if self._tracker is None or thread_running(self._starter):
            return False
        self._deaths, self._given_up = 0, False
        self._held = self._held or _hold()
        self.server.emit("starting", words)
        self.log.emit(f"[INFO] {words}…")
        starter = self._starter = FunctionThread(work)
        starter.done.connect(lambda found: self._on_server(*found))
        starter.fail.connect(lambda why: self._on_server(False, why))
        starter.start()
        return True

    def _on_server(self, ok: bool, why: str) -> None:
        # its result comes out of the thread's run(): it is still running here, and dropped now Qt would end the whole program
        starter, self._starter = self._starter, None
        if thread_running(starter):
            park_thread(starter)
        if self._tracker is None:
            return
        if ok:
            self._back = time.monotonic()
            self._tracker.expect()
            self.server.emit("ready", "ADB is ready")
            was, self._was_shared = self._was_shared, False
            window_qtutil.run_job(self._jobs, _shared_now, on_done=lambda shared: self._note_shared(was, shared))
            self._tries = 0
        elif self._tries < self.START_TRIES and why and not self._deaths > self.SERVER_RESTARTS:
            self._tries += 1                     # (a busy PC, another adb that ends just now)
            self.log.emit(f"[WARNING] adb: {why}. Trying again in {self.TRY_AGAIN_MS // 1000} seconds")
            window_qtutil.single_shot(self.TRY_AGAIN_MS, self, lambda: self._start_server() if self._tracker is not None else None)
            return
        else:
            self._last_time = []
            self._tries, self._given_up = 0, True
            self.server.emit("down", why)
            self.log.emit(f"[ERROR] adb: {why}")
        held, self._held = self._held, []
        _release(held, ok)

    def _on_lost(self) -> None:
        """Nobody listens on the server's port any more: adb crashed, or somebody stopped it. It is started again here, once, not by
        whichever session runs the next adb command."""
        if self._tracker is None or thread_running(self._starter):
            return
        if time.monotonic() - self._back > self.SERVER_LIVED_S:
            self._deaths = 0
        self._deaths += 1
        self._held = self._held or _hold()
        self._devices = []
        self._gone.start()
        if self._deaths > self.SERVER_RESTARTS:
            self._on_server(False, f"the adb server stopped {self._deaths} times in a row and is not started again; "
                                   "Restart ADB server starts it")
            return
        self.log.emit("[WARNING] The adb server stopped; starting it again…")
        self._was_shared = self._is_shared       # (it comes back for this PC alone)
        self._start_server()

    def watches_adb_server(self, port) -> bool:
        return self._tracker is not None and not self._given_up and local_adb_port(port) == local_adb_port()

    # ---- the list ----
    def _on_devices(self, devices) -> None:
        if self._tracker is None:
            return
        before, self._devices = {d.serial for d in self._devices}, list(devices)
        forget_gone(d.serial for d in devices)
        if devices or self._starter is None:     # (an empty first report comes before the server is up, too)
            self._last_time = []
        self._remember()
        for d in devices:
            if d.serial not in before and d.state == "device" and is_network_serial(d.serial) \
                    and not is_mdns_serial(d.serial) and d.serial not in _own_serials:
                self._ask_serial(d.serial)
            if d.serial not in before:
                found = describe(d)
                self.log.emit(f"[INFO] Device: {found.name} ({d.serial}, {found.how}){'' if found.ready else ': ' + found.hint}")
        if before and not devices:
            self.log.emit("[INFO] No device is connected any more")
        if self._given_up:                       # somebody else started the server
            self._given_up = False
            self.server.emit("ready", "ADB is ready")
        for session in list(_sessions):
            session.note_tracked_devices(devices)
        if devices or not self._shown:
            self._show()
        else:
            self._gone.start()

    def _ask_serial(self, serial) -> None:
        """M1: ask the phone at an address its own serial (off the window's thread), then show the list again."""
        def _done(*_):
            if self._tracker is not None:
                self._show()
        window_qtutil.run_job(self._jobs, lambda: look_up_own_serial(serial), on_done=_done, on_fail=_done)      # (closed with the watch)

    def _show(self) -> None:
        self._gone.stop()
        found = self.devices()
        if found != self._shown:
            self._shown = found
            self.changed.emit(found)


def _restart():
    """Stop and start the server, shared with the network again where it was."""
    from .. import tools
    from ..config import ADBConfig
    from ..core import ADBHandler
    from ..devices import restart_shared_server, server_is_shared
    port, adb = local_adb_port(), gui_adb_path()
    if server_is_shared(port):
        with tools.adb_server_lock():            # (no other server in between)
            tools.kill_adb_server(adb, port)
            restart_shared_server(port, adb)
    else:
        done = ADBHandler(ADBConfig(adb_path=adb)).restart_server(safe=True)
        if not done.success:
            return False, " ".join(str(done.error or "the adb server did not restart").split())[:300]
    if not is_adb_server_alive(port=port, timeout=0.5):
        return False, f"the adb server did not restart: nothing answers on port {port}"
    return True, ""


def _shared_now() -> bool:
    from ..devices import server_is_shared
    try:
        return bool(server_is_shared(local_adb_port()))
    except Exception:
        return False


# ---- for the sessions ----
def join(session) -> None:
    _sessions.add(session)


def leave(session) -> None:
    _sessions.discard(session)


def watch():
    """The DeviceWatch that runs, or None."""
    return _running


def seen() -> list:
    """The devices as the engine has them (``nikshbridge.adb.Device``), [] while nothing watches."""
    return list(_running._devices) if _running is not None else []


def watches_adb_server(port) -> bool:
    return _running is not None and _running.watches_adb_server(port)


# ---- Wi-Fi ----
class Result(NamedTuple):
    ok: bool
    text: str            # a line for a person
    serial: str = ""     # the device it is about, for a session's "host" and "port"


def _address(text: str, port=None):
    from ..config import parse_host_port, validate_port
    host, given = parse_host_port(str(text or "").strip())
    if not host:
        raise ValueError("Type the device's address, for example 192.168.1.50")
    return host, validate_port(given or port or 5555)


def _said(error) -> str:
    return " ".join(str(error or "").split()) or "adb gave no reason"


def _handler(server=None):
    """*server*: ``(host, port)`` of an adb server on another PC; None, or no host: this PC's."""
    from ..config import ADBConfig
    from ..core import ADBHandler
    host, port = server or (None, None)
    more = {"adb_server_host": host, "adb_server_port": int(port or 5037)} if host else {}
    return ADBHandler(ADBConfig(adb_path=gui_adb_path(), **more), safe=True, quiet=True)


def connect_wifi(address: str, port=None, server=None) -> Result:
    """``adb connect``. *address*: ``host`` or ``host:port`` (else *port*, else 5555). Blocks up to about half a minute."""
    try:
        host, port = _address(address, port)
    except ValueError as exc:
        return Result(False, str(exc))
    done = _handler(server).connect_tcp(host, port)
    if not done.success:
        return Result(False, _said(done.error))
    return Result(True, f"Connected to {done.value}", str(done.value))


def pair(address: str, code: str, server=None) -> tuple:
    """``adb pair``: Android 11 and later, Wireless debugging > Pair device with pairing code. *address* with the port that dialog shows (it is
    not the port to connect to); *server*: ``(host, port)`` of the adb server that is to do it. ``(ok, text)``. Blocks up to 30 s."""
    from ..config import format_host_port
    text, code = str(address or "").strip(), "".join(str(code or "").split())
    try:
        host, port = _address(text)
    except ValueError as exc:
        return False, str(exc)
    if port == 5555 and not text.endswith(":5555"):
        return (False, "Type the port from the pairing dialog too, for example 192.168.1.50:37123")
    if not (code.isascii() and code.isdigit() and len(code) == 6):
        return False, "The pairing code has six digits"
    done = _handler(server).pair(host, port, code)
    if not done.success:
        return False, _said(done.error)
    return True, f"Paired with {format_host_port(host, port)}. Now connect to the address Wireless debugging shows."


def there(host: str, port: int = 5037) -> list:
    """The devices plugged into another PC that shares them, as :class:`Found`. Blocks a few seconds; an error says why there are none."""
    from ..devices import list_devices
    return [describe(d) for d in list_devices(gui_adb_path(), server_host=host, server_port=int(port or 5037), timeout=8.0, strict=True)]


def discover() -> list:
    """The devices on the network that offer Wireless debugging: ``{"name", "service" ("connect" or "pairing"), "host", "port",
    "address"}`` each. Blocks up to 10 s."""
    from ..devices import mdns_devices
    try:
        return mdns_devices(adb_path=gui_adb_path())
    except Exception as exc:
        _log.debug("discover: %s", exc)
        return []


# ---- the program's end ----
def keep_adb_server(setting: bool) -> bool:
    """Whether the adb server NikShBridge started stays when it closes: ``NIKSHBRIDGE_KEEP_ADB_SERVER`` (``1`` keeps it, ``0``
    stops it) when set, else *setting* (Settings > ADB). The variable is for a program that holds NikShBridge and goes on using the
    server after it: it sets it for its own NikShBridge only, where the setting is the user's (as ADB Central 1.7.0's
    ADBCENTRAL_KEEP_ADB_SERVER)."""
    value = (os.environ.get("NIKSHBRIDGE_KEEP_ADB_SERVER") or "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return bool(setting)


def finish() -> None:
    """When the program ends, after its sessions closed (blocks a few seconds at most): its scrcpy windows end, and the adb server it
    started only where the settings say so (``keep_adb_server`` off)."""
    from .. import scrcpy, tools
    from ..config import ADBConfig
    from ..core import ADBHandler
    from ..devices import server_is_shared
    from . import settings
    if settings.get("stop_adb_on_exit", True):       # (off: separate scrcpy windows stay, and adb's server with them)
        scrcpy.stop_all()
        if not keep_adb_server(settings.get("keep_adb_server", False)):
            try:
                with tools.server_lock_patience(4.0):
                    tools.settle_adb_server_start(timeout=3.0)
                    adb = tools.owned_adb_server() if tools.is_adb_server_alive() and not server_is_shared() else None
                    if adb and os.path.exists(adb):
                        ADBHandler(ADBConfig(adb_path=adb), quiet=True).stop_server(safe=True)
            except Exception as exc:
                _log.warning("the adb server was left running: %s", exc)
    try:
        with tools.server_lock_patience(1.0):
            tools.end_server_launchers()         # (one still starting a server, never the server)
    except Exception as exc:
        _log.debug("adb's launcher: %s", exc)


def sweep_histories() -> None:
    """When the program starts: the Logs pages' history files that a crash left behind, older than three days or empty, never those of
    a NikShBridge that runs."""
    import glob

    from ..config import user_path
    from .scrollback import forget_owners, history_owner, owner_running
    folder, cutoff, runs = user_path("logs"), time.time() - 3 * 86400, {}
    for path in glob.glob(os.path.join(folder, "nikshbridge-*.log")):
        owner = history_owner(path)
        if owner is not None and runs.setdefault(owner, owner_running(folder, owner)):
            continue
        try:
            if os.path.getsize(path) == 0 or os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass
    forget_owners(folder)

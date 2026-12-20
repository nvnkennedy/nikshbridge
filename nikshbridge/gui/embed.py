"""Put the whole NikShBridge GUI inside another PySide6 application.

(An application on another Qt binding — PyQt5, PyQt6 — or another toolkit
embeds NikShBridge as a process of its own instead: shellcentral.embed_client.)

    from nikshbridge.gui import NikShBridgeWidget

    central = NikShBridgeWidget(parent=self, log_dock=False)
    tabs.addTab(central, "SSH")                    # an ordinary QWidget

    session = central.connect_ssh("10.0.0.5", username="root", password="…")
    session.connected.connect(lambda: session.send_line("uname -a"))

It is the same window as the desktop app, running as a child widget. Everything
global stays with the host: the stylesheet and window icon are not touched, the
keyboard shortcuts only work while the focus is inside the widget, and nothing
here ever quits the application. EMBEDDING.md is the full reference.

Everything in this module must be used on the GUI thread.
"""

from __future__ import annotations

import math
import sys
import time
import traceback
import weakref
from typing import Dict, List, Optional, Sequence, Union

from PySide6.QtCore import QCoreApplication, QObject, QSize, Signal
from PySide6.QtWidgets import QMenu, QVBoxLayout, QWidget
from PySide6.QtGui import QAction

from . import qtutil, tidings
from . import settings as settings_mod
from . import settings_api
from . import theme as theme_mod
from .main_window import INHERIT_THEME, MainWindow, WindowOptions
from .options import LAYOUTS

__all__ = ["NikShBridgeWidget", "EmbeddedSession", "INHERIT_THEME"]

_QUIT_WAIT = 6.0        # seconds a quitting host gives remote ports to be released
_PARKED_WAIT = 3.0      # and then the workers that outlived their sessions

# Every widget that has not been shut down yet, by id(). A strong reference on
# purpose: its sessions own QThreads, and Qt aborts the whole process if one is
# destroyed while running — which is what would happen if a host simply dropped
# its last reference, or deleted a parent, with sessions open.
_LIVE: Dict[int, "NikShBridgeWidget"] = {}
_hooked_app = None
# True once the last shutdown has waited for the teardowns as long as its caller
# chose (``shutdown(wait=…)``, or control.py ending the process): quitting then
# does not wait another 6 s on top of it.
_teardowns_waited = False


def _finish_devices(windows, limit: float = 20.0) -> None:
    """A host that quits with a widget in it: recordings on their way to this PC are saved (*limit* seconds at most, no dialog: the
    host's own windows are gone), and adb's server ends if the settings say so."""
    panels = sys.modules.get("nikshbridge.adb.gui.mirror_panel")
    if panels is None or not windows:
        return
    deadline = time.monotonic() + limit
    for window in windows:
        try:
            while panels._recordings_being_saved(window) and time.monotonic() < deadline:
                QCoreApplication.processEvents()
                time.sleep(0.02)
        except RuntimeError:             # (the host has deleted it)
            pass
    from ..adb.gui import devices
    devices.finish()


def _shutdown_all() -> None:
    """The application is quitting (a child widget never gets a closeEvent)."""
    live = list(_LIVE.values())
    for widget in live:
        widget.shutdown()
    qtutil.wait_for_work()
    _finish_devices([widget._win for widget in live])
    if live or not _teardowns_waited:
        qtutil.wait_for_teardowns(_QUIT_WAIT)
    # The host's process ends after this, and PySide6's teardown then destroys
    # every QThread still running, which makes Qt abort the process. Workers
    # parked by the shutdown (a connect being stopped, a reader whose
    # connection is closing) end within moments: give them those.
    qtutil.wait_parked(_PARKED_WAIT)


def _quit_wait_done() -> None:
    """The owner of the process has given the teardowns the time it chose (even
    none): quitting must not add a wait of its own."""
    global _teardowns_waited
    _teardowns_waited = True


def _settings_listener(widget: "NikShBridgeWidget"):
    """Emits *widget*'s ``settings_changed`` with the schema's keys among those
    that changed; holds the widget weakly (the settings module outlives it)."""
    ref = weakref.ref(widget)

    def changed(keys):
        target = ref()
        known = settings_api._fields()           # (a part may have been switched on since)
        keys = [key for key in keys if key in known]
        if target is not None and keys:
            try:
                target.settings_changed.emit(keys)
            except (RuntimeError, TypeError):    # its C++ side is gone
                pass
    return changed


def _reap(key: int) -> None:
    """The host deleted the widget (or a parent of it) without shutting it down."""
    widget = _LIVE.get(key)
    if widget is not None:
        widget.shutdown()


def _install_crash_guard() -> None:
    """An exception that escapes an NikShBridge slot goes to ``sys.excepthook``:
    this puts it in NikShBridge's log as well as on stderr (where a windowed host
    has none), so a bug in an NikShBridge slot is seen and never takes the host
    down. A host that installed its own hook keeps it."""
    if sys.excepthook is not sys.__excepthook__:
        return

    def report(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:                             # None under pythonw or a windowed host
            if sys.stderr is not None:
                sys.stderr.write(text)
        except Exception:
            pass
        for widget in list(_LIVE.values()):
            try:
                widget.log_message.emit(f"[ERROR] Unexpected error:\n{text.rstrip()}")
            except (RuntimeError, TypeError):
                pass

    sys.excepthook = report


class EmbeddedSession(QObject):
    """One open tab: returned by the ``open_*`` / ``connect_*`` methods of
    :class:`NikShBridgeWidget` and delivered by its ``session_opened`` signal."""

    connected = Signal()            # the link is up (again, after a reconnect)
    disconnected = Signal(str)      # the link dropped; SSH retries by itself
    failed = Signal(str)            # it could not connect at all
    closed = Signal()               # the tab is gone

    def __init__(self, owner: "NikShBridgeWidget", page: QWidget, name: str):
        super().__init__()
        self._owner = owner
        self._page = page
        self.name = name
        self.kind: str = getattr(page, "session_kind", "other")
        self.state = "connecting" if self.kind in ("ssh", "serial", "adb") else "open"
        if hasattr(page, "connected"):
            page.connected.connect(self._on_link)
        if hasattr(page, "failed"):
            page.failed.connect(self._on_failed)

    def __repr__(self):
        return f"<EmbeddedSession {self.kind} {self.name!r} {self.state}>"

    # ---- what it is ----
    @property
    def widget(self) -> QWidget:
        """The tab's page."""
        return self._page

    @property
    def terminal(self):
        """The terminal widget, or ``None`` for a tab without one."""
        return getattr(self._page, "term", None)

    @property
    def handler(self):
        """The connection's :class:`~shellcentral.SSHHandler` (or
        :class:`~shellcentral.SerialHandler`), to run commands or transfer files over
        it; ``None`` until it has connected. It is in safe mode: calls return an
        ``OperationResult``. It blocks, so keep it off the GUI thread."""
        return getattr(self._page, "handler", None)

    @property
    def serial(self) -> Optional[str]:
        """A device's serial number, or its address, as adb lists it; "" while "the only device" has not answered, None for another kind."""
        if self.kind != "adb":
            return None
        config = getattr(getattr(self._page, "handler", None), "config", None)
        own = getattr(config, "serial", None) or self._page.session.get("serial")
        if own or not self._page.session.get("host"):
            return own or ""
        from .main_window import _address
        return _address(self._page.session)

    # ---- what it can do ----
    def send(self, data: Union[str, bytes]) -> None:
        """Type into the terminal: text, or bytes such as ``b"\\x03"`` for Ctrl-C.
        An SSH or serial session takes input only while connected — before that
        (or while it reconnects) it would be lost, so this raises instead."""
        if self.state == "closed":
            raise RuntimeError(f"session {self.name!r} is closed")
        term = self.terminal
        if term is None:
            raise TypeError(f"a {self.kind} tab has no terminal")
        if self.kind in ("ssh", "serial", "adb") and self.state != "connected":
            raise RuntimeError(f"session {self.name!r} is {self.state}, not connected; "
                               f"send from its connected signal")
        term._send(data.encode("utf-8") if isinstance(data, str) else bytes(data))

    def send_line(self, text: str) -> None:
        """Type a line and press Enter."""
        self.send(text + "\r")

    def screen_text(self) -> str:
        """What the terminal shows right now, as plain text."""
        term = self.terminal
        if term is None:
            return ""
        return "\n".join(line.rstrip() for line in term.screen.display).rstrip("\n")

    def activate(self) -> None:
        """Bring this tab to the front and give it the keyboard."""
        if self.state != "closed":
            self._owner.main_window.activate_session_widget(self._page)

    def pages(self) -> List[str]:
        """The names of this session's pages, in the order they stand in; [] for one without."""
        strip = getattr(self._page, "inner", None) if self.state != "closed" else None
        return [strip.tabText(i) for i in range(strip.count())] if strip is not None else []

    def current_page(self) -> Optional[str]:
        """The page that shows, None for a session without pages."""
        strip = getattr(self._page, "inner", None) if self.state != "closed" else None
        return strip.tabText(strip.currentIndex()) if strip is not None and strip.currentIndex() >= 0 else None

    # a device's log page was "Logs" up to 1.1.0, and is "Logcat" since: a host that asks for "Logs" finds it
    _FORMER_NAMES = {"logs": "logcat"}

    def page_named(self, name: str) -> Optional[str]:
        """This session's page called *name* (any case), or None. A device's "Logs" is its "Logcat"."""
        wanted = str(name).strip().lower()
        pages = self.pages()
        own = next((page for page in pages if page.lower() == wanted), None)
        if own is None and wanted in self._FORMER_NAMES:
            own = next((page for page in pages if page.lower() == self._FORMER_NAMES[wanted]), None)
        return own

    def show_page(self, name: str) -> None:
        """This session in front with its page *name* ("Files", "Logs", "Logcat" ...)."""
        if self.state == "closed":
            raise RuntimeError(f"session {self.name!r} is closed")
        own = self.page_named(name)
        if own is None:
            raise ValueError(f"no page {name!r}; there is {', '.join(self.pages()) or 'none'}")
        self._owner.main_window.activate_session_widget(self._page)
        self._owner.main_window._show_inner(own)

    def start_screen(self, display: Optional[int] = None) -> None:
        """A device's session: show its Remote page with its screen (that *display* of it). ``screen_started`` follows."""
        self._device_screen(True, display)

    def stop_screen(self) -> None:
        self._device_screen(False)

    def _device_screen(self, start, display=None) -> None:
        if self.kind != "adb":
            raise TypeError(f"session {self.name!r} is no device")
        if self.state == "closed":
            raise RuntimeError(f"session {self.name!r} is closed")
        from ..adb.gui.host import show_screen
        show_screen(self._page, start, display)

    def rename(self, name: str) -> None:
        """Another name on the tab. A saved session keeps the one it is saved
        under."""
        name = name.strip()
        if not name:
            raise ValueError("a session needs a name")
        if self.state != "closed":
            self.name = name
            self._owner.main_window.rename_page(self._page, name)

    def release_port(self, note: str = "", done=None) -> None:
        """A serial session of this PC: close its port for another program and
        keep the tab with its text. *done()* is called (on the GUI thread) once
        the port is free; *note* (why) shows in the terminal. ``state`` is
        "disconnected" until :meth:`reopen_port`."""
        self._serial_page().release_port(note, done)

    def reopen_port(self) -> None:
        """Open a released port again: ``connected`` follows, or ``failed`` while
        another program has it (then call this again)."""
        page = self._serial_page()
        self.state = "connecting"
        page.reopen_port()
        if getattr(page, "handler", None) is not None:       # it was open all along
            self.state = "connected"

    def _serial_page(self):
        if self.state == "closed":
            raise RuntimeError(f"session {self.name!r} is closed")
        if self.kind != "serial" or getattr(self._page, "via_ssh", False):
            raise TypeError(f"session {self.name!r} is not a serial port of this PC")
        return self._page

    def close(self) -> None:
        """Close the tab and its connection."""
        if self.state != "closed":
            self._owner.main_window._close_session_widget(self._page)

    # ---- internals ----
    def _on_link(self, up: bool, message: str) -> None:
        if up:
            self.state = "connected"
            self.connected.emit()
        else:
            self.state = "disconnected"
            self.disconnected.emit(message)

    def _on_failed(self, message: str) -> None:
        self.state = "failed"
        self.failed.emit(message)

    def _finish(self) -> None:
        """The tab is gone (or the host deleted it): close what is still open."""
        if self.state == "closed":
            return
        self.state = "closed"
        try:
            self._page.close_session()   # idempotent; copes with a deleted widget
        except Exception:
            pass
        self.closed.emit()


# ---- a session as the window and sessions.json describe it ----
# One function per way to open one; save_session() writes what they return, so a
# saved session opens exactly as the same call without saving would.
def _give_labels(page, labels: dict) -> None:
    """An open session gets the parts of its name a host gave (labels.LABELS); its tab's hover follows."""
    given = {key: value for key, value in labels.items() if value}
    described = getattr(page, "session", None)
    if not given or not isinstance(described, dict):
        return
    described.update(given)
    window = page.window() if hasattr(page, "window") else None
    sync = getattr(window, "_sync_pin_buttons", None)
    if callable(sync):
        sync()                           # (the tab's hover: the unit, where it goes, when it opened)


def _with_labels(description: dict, labels: dict) -> dict:
    """*description* with the parts of its name a host gave (labels.LABELS)."""
    description.update({key: value for key, value in labels.items() if value})
    return description


def _ssh_description(host: str, *, username=None, port=22, domain=None, key_file=None,
                     name=None, jump_host=None, jump_username=None, jump_port=22,
                     jump_domain=None, legacy_algorithms=False, ignore_host_key=False,
                     quick_commands=(), console=None, link=None, project=None,
                     hu=None) -> dict:
    return _with_labels({
        "name": name or (f"{username}@{host}" if username else host),
        "type": "ssh", "host": host, "port": port, "user": username or "",
        "domain": domain or "", "key_file": key_file or "",
        "ignore_hostkey": ignore_host_key, "legacy": legacy_algorithms,
        "use_jump": bool(jump_host), "jhost": jump_host or "", "jport": jump_port,
        "juser": jump_username or "", "jdomain": jump_domain or "",
        "quick_cmds": ",".join(quick_commands)},
        dict(console=console, link=link, project=project, hu=hu))


def _serial_description(device: str, *, baudrate=115200, name=None,
                        quick_commands=(), console=None, link=None, project=None,
                        hu=None) -> dict:
    return _with_labels({"name": name or device, "type": "serial", "device": device,
                         "baud": baudrate, "via_ssh": False,
                         "quick_cmds": ",".join(quick_commands)},
                        dict(console=console, link=link, project=project, hu=hu))


def _serial_over_ssh_description(device: str, host: str, *, username=None, port=22,
                                 domain=None, key_file=None, baudrate=115200, name=None,
                                 ignore_host_key=False, quick_commands=(), console=None,
                                 link=None, project=None, hu=None) -> dict:
    return _with_labels({
        "name": name or f"{device} on {host}", "type": "serial", "device": device,
        "baud": baudrate, "via_ssh": True, "host": host, "port": port,
        "user": username or "", "domain": domain or "", "key_file": key_file or "",
        "ignore_hostkey": ignore_host_key, "quick_cmds": ",".join(quick_commands)},
        dict(console=console, link=link, project=project, hu=hu))


def _device_description(serial: str = "", *, host=None, port=5555, server_host=None, server_port=5037, first_page="Terminal", name=None,
                        quick_commands=(), console=None, link=None, project=None, hu=None) -> dict:
    if first_page not in ("Terminal", "Remote"):
        raise ValueError("first_page is \"Terminal\" or \"Remote\"")
    return _with_labels({"name": name or serial or host or "Device", "type": "adb", "serial": "" if host else serial or "", "host": host or "",
                         "port": port, "server_host": server_host or "", "server_port": server_port, "first_page": first_page,
                         "quick_cmds": ",".join(quick_commands)},
                        dict(console=console, link=link, project=project, hu=hu))


_DESCRIPTIONS = {"ssh": _ssh_description, "serial": _serial_description,
                 "serial_over_ssh": _serial_over_ssh_description, "adb": _device_description}
SAVED_KINDS = tuple(_DESCRIPTIONS)


def _saved_row(session: dict) -> dict:
    """A saved session for a host: what it connects to, no secret and no hint
    of one."""
    kind = session.get("type")
    if kind in ("adb", "local"):
        return {"name": session.get("name"), "kind": kind, "host": session.get("host") or None, "device": session.get("serial") or None,
                "username": None, "port": (session.get("port") or 5555) if session.get("host") else None}
    serial = kind == "serial"
    remote = not serial or bool(session.get("via_ssh"))
    return {"name": session.get("name"),
            "kind": ("serial_over_ssh" if remote else "serial") if serial else "ssh",
            "host": (session.get("host") or "") if remote else None,
            "device": (session.get("device") or "") if serial else None,
            "username": (session.get("user") or "") if remote else None,
            "port": (session.get("port") or 22) if remote else None}


class NikShBridgeWidget(QWidget):
    """The entire NikShBridge GUI as a QWidget for another PySide6 application.

    ``menu_bar``, ``ribbon``, ``sidebar``, ``log_dock``, ``status_bar`` and
    ``home`` choose what is shown around the tabs; ``settings_entry=False``
    leaves File › Settings… out, for a host that shows NikShBridge's settings
    on a page of its own (see ``settings_schema()``). ``theme`` is ``None`` for
    the user's saved NikShBridge theme, one of ``theme.THEME_NAMES``, or
    ``"inherit"`` to keep the host's own styling. ``layout`` is ``None`` for the
    saved View › Layout, or ``"standard"`` / ``"compact"`` for this run only.
    """

    session_opened = Signal(object)             # EmbeddedSession
    session_closed = Signal(object)             # EmbeddedSession
    current_session_changed = Signal(object)    # EmbeddedSession or None
    log_message = Signal(str)                   # every line of the log dock
    sessions_panel_shown = Signal(bool)
    told = Signal(str, dict)         # something else of a device's pages: "recording_started", "recording_stopped"
    toast = Signal(dict)             # what a card says: see EMBEDDING.md, Toasts
    progress = Signal(dict)          # a transfer under way, and its end
    theme_changed = Signal(str)
    settings_changed = Signal(list)             # keys of settings_schema() that changed

    def __init__(self, parent: Optional[QWidget] = None, *, menu_bar: bool = True,
                 ribbon: bool = True, sidebar: bool = True, log_dock: bool = True,
                 status_bar: bool = True, home: bool = True,
                 settings_entry: bool = True, toasts: bool = True,
                 theme: Optional[str] = None,
                 layout: Optional[str] = None):
        super().__init__(parent)
        if theme not in (None, INHERIT_THEME) and theme_mod.resolve_name(theme, None) is None:
            raise ValueError(f"unknown theme {theme!r}; expected None, "
                             f"{INHERIT_THEME!r} or one of {theme_mod.THEME_NAMES}")
        if layout not in (None,) + LAYOUTS:
            raise ValueError(f"unknown layout {layout!r}; expected None or one of "
                             f"{list(LAYOUTS)}")
        self._sessions: Dict[QWidget, EmbeddedSession] = {}
        self._news = self._followed = None       # of the devices' screens; the list of devices that is followed
        self._is_shut_down = False
        self._win = MainWindow(self, WindowOptions(
            embedded=True, menu_bar=menu_bar, ribbon=ribbon, sidebar=sidebar,
            log_dock=log_dock, status_bar=status_bar, home=home,
            settings_entry=settings_entry, toasts=toasts, theme=theme, layout=layout))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._win)

        self._win.session_opened.connect(self._on_opened)
        self._win.session_closed.connect(self._on_closed)
        self._win.current_page_changed.connect(self._on_current_changed)
        self._win.log_panel.appended.connect(self.log_message)
        self._win.theme_changed.connect(self.theme_changed)
        self._win.sessions_panel_shown.connect(self.sessions_panel_shown)
        self._win._toasts.told.connect(self.toast)
        self._win._toasts.moved.connect(self.progress)
        tidings.listen(self._on_tidings)

        self._register()

    def _register(self) -> None:
        global _hooked_app
        key = id(self)
        _LIVE[key] = self
        # not a bound method: that would keep the widget alive after shutdown
        self.destroyed.connect(lambda _obj=None, k=key: _reap(k))
        self._settings_listener = _settings_listener(self)
        settings_mod.add_listener(self._settings_listener)
        app = QCoreApplication.instance()
        if app is not None and app is not _hooked_app:
            app.aboutToQuit.connect(_shutdown_all)
            _hooked_app = app
        _install_crash_guard()

    # ---- opening things ----
    def connect_ssh(self, host: str, *, username: Optional[str] = None,
                    password: Optional[str] = None, port: int = 22,
                    domain: Optional[str] = None, key_file: Optional[str] = None,
                    name: Optional[str] = None, jump_host: Optional[str] = None,
                    jump_username: Optional[str] = None,
                    jump_password: Optional[str] = None, jump_port: int = 22,
                    jump_domain: Optional[str] = None, legacy_algorithms: bool = False,
                    ignore_host_key: bool = False,
                    quick_commands: Sequence[str] = (), console: Optional[str] = None,
                    link: Optional[str] = None, project: Optional[str] = None,
                    hu: Optional[str] = None) -> EmbeddedSession:
        """Open an SSH tab. Nothing is written to the saved sessions or the vault,
        and with no password it logs in with the key file, the agent or the
        default keys. Host keys are checked like the library does (known_hosts,
        a changed key is refused); ``ignore_host_key=True`` accepts any key, for
        lab devices that are reimaged and get a new one. *console*, *link*,
        *project* and *hu* are the parts of the session's name (see labels.py):
        on the tab's hover, and the name a saved log is offered under."""
        return self._open(_ssh_description(
            host, username=username, port=port, domain=domain, key_file=key_file,
            name=name, jump_host=jump_host, jump_username=jump_username,
            jump_port=jump_port, jump_domain=jump_domain,
            legacy_algorithms=legacy_algorithms, ignore_host_key=ignore_host_key,
            quick_commands=quick_commands, console=console, link=link, project=project,
            hu=hu), password or "", jump_password or "")

    def open_serial(self, device: str, *, baudrate: int = 115200,
                    name: Optional[str] = None,
                    quick_commands: Sequence[str] = (), console: Optional[str] = None,
                    link: Optional[str] = None, project: Optional[str] = None,
                    hu: Optional[str] = None) -> Optional[EmbeddedSession]:
        """Open a serial port on this machine. ``None`` if the port is already
        open in another tab and the user chose to leave it there."""
        return self._open(_serial_description(
            device, baudrate=baudrate, name=name, quick_commands=quick_commands,
            console=console, link=link, project=project, hu=hu))

    def open_serial_over_ssh(self, device: str, host: str, *,
                             username: Optional[str] = None,
                             password: Optional[str] = None, port: int = 22,
                             domain: Optional[str] = None,
                             key_file: Optional[str] = None, baudrate: int = 115200,
                             name: Optional[str] = None, ignore_host_key: bool = False,
                             quick_commands: Sequence[str] = (),
                             console: Optional[str] = None, link: Optional[str] = None,
                             project: Optional[str] = None,
                             hu: Optional[str] = None) -> Optional[EmbeddedSession]:
        """Open a serial port on another machine, over SSH (not saved)."""
        return self._open(_serial_over_ssh_description(
            device, host, username=username, port=port, domain=domain,
            key_file=key_file, baudrate=baudrate, name=name,
            ignore_host_key=ignore_host_key, quick_commands=quick_commands,
            console=console, link=link, project=project, hu=hu),
            password or "")

    def open_device(self, serial: str = "", *, host: Optional[str] = None, port: int = 5555, server_host: Optional[str] = None,
                    server_port: int = 5037, first_page: str = "Terminal", name: Optional[str] = None,
                    quick_commands: Sequence[str] = (), console: Optional[str] = None, link: Optional[str] = None,
                    project: Optional[str] = None, hu: Optional[str] = None) -> EmbeddedSession:
        """Open a phone or head unit over ADB (not saved): by its *serial*, or by *host* and *port* over the network; with neither, the only
        device there is. *server_host*: another PC that shares its devices. *first_page*: "Terminal", or "Remote" for its screen.
        *console*, *link*, *project* and *hu*: the parts of its name (labels.py). RuntimeError while the ADB part is switched off."""
        from .. import kinds
        if "adb" not in kinds.parts_on():
            raise RuntimeError("the ADB part is switched off (the setting \"parts\")")
        return self._open(_device_description(serial, host=host, port=port, server_host=server_host, server_port=server_port,
                                              first_page=first_page, name=name, quick_commands=quick_commands,
                                              console=console, link=link, project=project, hu=hu))

    def open_saved(self, name: str, *, console: Optional[str] = None, link: Optional[str] = None,
                   project: Optional[str] = None, hu: Optional[str] = None) -> Optional[EmbeddedSession]:
        """Open a session saved in NikShBridge, with its stored passwords. ``KeyError``
        if there is none by that name; ``None`` if the user declined to take over
        a serial port that is already open. With Settings › Defaults › "A saved
        session that is open" set to go to it, a session of that name already
        open comes to the front and is returned (nothing new opens). *console*,
        *link*, *project* and *hu* are the parts of its name (labels.py) for this
        open session: its hover and a saved log's name; the saved one is not changed."""
        self._require_running()
        self._reload_saved()
        if not self._win.store.exists(name):
            raise KeyError(name)
        page = self._win.open_session_named(name)
        if page is not None:
            _give_labels(page, dict(console=console, link=link, project=project, hu=hu))
        return self._sessions.get(page)

    def _reload_saved(self) -> None:
        """Re-read sessions.json if it changed: the desktop app or another widget
        may have saved one since this widget was created. Only then: a host
        polling the names rebuilt the lists each time, losing the selection."""
        self._win.reload_saved_sessions()

    def open_local_terminal(self) -> EmbeddedSession:
        """Open a shell on this machine in a tab."""
        self._require_running()
        return self._sessions[self._win.open_local_terminal()]

    def open_home(self) -> None:
        """Show the start page (a Start tab while sessions are open)."""
        self._require_running()
        self._win.open_home()

    def new_session_dialog(self) -> None:
        """Show NikShBridge's own New session dialog."""
        self._require_running()
        self._win.new_session()

    def show_settings(self) -> None:
        """Show NikShBridge's own Settings dialog."""
        self._require_running()
        self._win.show_settings()

    def _open(self, description: dict, password: str = "",
              jump_password: str = "") -> Optional[EmbeddedSession]:
        self._require_running()
        return self._sessions.get(
            self._win.open_session_config(description, password, jump_password))

    # ---- what is open ----
    def sessions(self) -> List[EmbeddedSession]:
        """Every open tab, in the order they were opened."""
        return list(self._sessions.values())

    def current_session(self) -> Optional[EmbeddedSession]:
        """The session the user is working in, or ``None``."""
        return self._sessions.get(self._win._current_session_widget())

    def saved_session_names(self) -> List[str]:
        self._reload_saved()
        return self._win.store.names()

    def saved_sessions(self) -> List[dict]:
        """The saved sessions, ``{"name", "kind", "host", "device", "username",
        "port"}`` each (``None`` where one does not apply), without their
        passwords. ``kind``: ``"ssh"``, ``"serial"``, ``"serial_over_ssh"``, ``"adb"`` (``device``: its
        serial) or ``"local"`` (a console)."""
        self._reload_saved()
        return [_saved_row(session) for session in self._win.store.sessions]

    def save_session(self, kind: str, name: str, *, overwrite: bool = False,
                     **options) -> str:
        """Save a session without opening it; returns its name. *kind* is
        ``"ssh"``, ``"serial"``, ``"serial_over_ssh"`` or ``"adb"``, *options* those of
        ``connect_ssh`` / ``open_serial`` / ``open_serial_over_ssh`` / ``open_device`` except the
        passwords: none is stored, and the password vault is not changed. A name
        in use is refused (``ValueError``) unless *overwrite*."""
        self._require_running()
        describe = _DESCRIPTIONS.get(kind)
        if describe is None:
            raise ValueError(f"unknown kind {kind!r}; one of {list(SAVED_KINDS)}")
        secret = [key for key in ("password", "jump_password") if options.get(key) is not None]
        if secret:
            raise ValueError(f"save_session stores no password: leave {' and '.join(secret)} "
                             f"out (the user can save one in NikShBridge's session dialog)")
        options = {k: v for k, v in options.items() if k not in ("password", "jump_password")}
        name = name.strip()
        if not name:
            raise ValueError("a saved session needs a name")
        session = describe(name=name, **options)
        for key in ("host", "device"):
            if key in session and kind != "adb" and not str(session[key] or "").strip():
                raise ValueError(f"{key} must not be empty")
        self._win.store.save_without_secrets(session, overwrite=overwrite)
        self._win.refresh_sessions()
        self._win.log_panel.append(f"[OK] Saved session '{name}'")
        return name

    # ---- look ----
    def ui(self) -> dict:
        """What shows, and how much room it needs: each part (``menu_bar``,
        ``ribbon``, ``sidebar``, ``log_dock``, ``status_bar``,
        ``settings_entry``) true or false, ``layout``, ``theme``, ``min_width`` /
        ``min_height`` in NikShBridge's logical pixels, ``min_width_px`` /
        ``min_height_px`` in device pixels and ``pixel_ratio``. In less room than
        that, NikShBridge is cut off at the right and the bottom."""
        report = self._win.shown_parts()
        report["layout"] = "compact" if self._win.compact_layout() else "standard"
        report["theme"] = self.current_theme()
        report.update(self._minimum_report())
        return report

    def _minimum_report(self) -> dict:
        size = self.minimumSize().expandedTo(self.minimumSizeHint())
        ratio = float(self.devicePixelRatioF() or 1.0)
        width, height = max(0, size.width()), max(0, size.height())
        return {"min_width": width, "min_height": height,
                "min_width_px": math.ceil(round(width * ratio, 6)),
                "min_height_px": math.ceil(round(height * ratio, 6)),
                "pixel_ratio": round(ratio, 4)}

    def current_theme(self) -> str:
        return self._win.current_theme()

    def set_theme(self, name: str) -> None:
        """Switch theme at once: a name from ``theme.THEME_NAMES`` or ``"inherit"``.
        Saved as the user's choice unless the host set ``theme=`` when creating
        this widget, in which case it lasts for this run only."""
        self._require_running()
        self._win.set_theme(name)

    def set_chrome(self, *, menu_bar: Optional[bool] = None,
                   ribbon: Optional[bool] = None, sidebar: Optional[bool] = None,
                   log_dock: Optional[bool] = None,
                   status_bar: Optional[bool] = None,
                   settings_entry: Optional[bool] = None,
                   toasts: Optional[bool] = None) -> None:
        """Show or hide the parts around the tabs; ``None`` leaves one as it is."""
        self._require_running()
        self._win.set_chrome(menu_bar=menu_bar, ribbon=ribbon, sidebar=sidebar,
                             log_dock=log_dock, status_bar=status_bar,
                             settings_entry=settings_entry, toasts=toasts)

    def cancel_progress(self, key: str) -> bool:
        """Cancel the transfer whose :attr:`progress` has that key ("p13"); False
        when there is none under way."""
        self._require_running()
        return self._win._toasts.cancel(key) or tidings.press(key, "cancel")

    def press_toast(self, key: str, action: str) -> bool:
        """Press a button of a message (its ``actions``, for example ``"show_in_folder"``); False when it has none of that name."""
        self._require_running()
        return tidings.press(key, action)

    # ---- phones and head units ----
    def follow_devices(self, on: bool = True) -> None:
        """Follow the devices adb lists: ``told("devices", ...)`` says each change, the Sessions panel shows them, and the Device menu is
        there. It starts adb's server where none runs. On by itself from the first device that is opened. RuntimeError while the ADB part
        is off."""
        self._require_running()
        from .. import kinds
        if on and "adb" not in kinds.parts_on():
            raise RuntimeError("the ADB part is switched off")
        self._win.watch_devices(bool(on))
        watch = getattr(self._win, "_devices", None)
        if watch is not None and watch is not self._followed:
            watch.changed.connect(lambda _found: self._tell("devices", {"devices": self._device_rows(watch)}))
        self._followed = watch

    def devices(self) -> List[dict]:
        """The devices adb lists now, ``[{"serial", "name", "state", "connection", "ready", "hint"}]``; [] until they are followed."""
        if getattr(self._win, "_devices", None) is None:
            return []
        return self._device_rows(self._win._devices)

    def _device_rows(self, watch) -> List[dict]:
        from ..adb.gui.host import device_rows
        mine = [s for s in self._sessions.values() if s.kind == "adb" and not s.widget.session.get("server_host")]
        return [dict(row, sessions=[s for s in mine if s.serial == row["serial"]]) for row in device_rows(watch)]

    def screens(self) -> List[dict]:
        """The devices' screens that run now, each with ``"session"``: its :class:`EmbeddedSession`, None in the Screens tab."""
        if not self._device_pages() and self._news is None:
            return []
        from ..adb.gui.host import screens
        return [dict(facts, session=self._sessions.get(page)) for facts, page in screens(self._device_pages())]

    def busy(self) -> List[dict]:
        """What would be lost if NikShBridge ended now: ``[{"kind", "serial", "since", "detail"}]``, kind "recording", "transfer",
        "install" or "save" of a device."""
        if self._news is None:
            return []
        from ..adb.gui import busy
        return busy.current()

    def _device_pages(self) -> list:
        return [page for page, session in self._sessions.items() if session.kind == "adb"]

    def _hear_of_devices(self) -> None:
        """A device is open: its screens and what they do are told from now on."""
        if self._news is None:
            from ..adb.gui.host import DeviceNews
            self._news = DeviceNews(self._device_pages, self)
            self._news.told.connect(lambda event, facts, page: self._tell(
                event, dict(facts, session=self._sessions.get(page)) if event.startswith("screen") else facts))
        self._news.start()
        from .. import kinds
        if self._followed is None and "adb" in kinds.parts_on():
            self.follow_devices()

    def _tell(self, event: str, facts: dict) -> None:
        if not self._is_shut_down:
            self.told.emit(event, facts)

    def _on_tidings(self, event: str, facts: dict) -> None:
        if self._is_shut_down:
            return
        if event in ("toast", "progress"):
            getattr(self, event).emit(facts)
        else:
            self.told.emit(event, facts)

    # ---- settings, for a host that shows them on a page of its own ----
    def settings_schema(self) -> dict:
        """What there is to set: ``{"schema_version", "tool_version", "sections",
        "actions"}`` (see EMBEDDING.md, Settings). A setting NikShBridge adds
        later is in it too."""
        return settings_api.schema()

    def settings(self) -> dict:
        """``{key: value}`` for every setting in the schema, as saved now; the
        jump password only as ``{"set": true|false}``."""
        return settings_api.values()

    def apply_settings(self, changes: dict, persist: bool = True) -> dict:
        """Change settings: every change is checked first, then all are applied
        or none. Saved where NikShBridge keeps them (``persist=False``: for this
        run only). ``{"ok", "applied", "errors": {key: reason}, "next_start"}``."""
        self._require_running()
        return settings_api.apply(changes, persist, window=self._win)

    def run_settings_action(self, key: str) -> dict:
        """Run one of the schema's ``actions`` (``"test_jump_host"``):
        ``{"ok", "message", "values"}``. It blocks until done (a login: up to
        about 15 s) and touches no widget, so it may run on a worker thread."""
        return settings_api.run_action(key)

    # ---- joining the host's own menus and toolbars ----
    def action_names(self) -> List[str]:
        return list(self._win.named_actions)

    def action(self, name: str) -> QAction:
        """An NikShBridge command as a QAction, for the host's own toolbar or menu."""
        try:
            return self._win.named_actions[name]
        except KeyError:
            raise KeyError(f"no action {name!r}; have {self.action_names()}") from None

    def menus(self) -> List[QMenu]:
        """NikShBridge's menus, for ``host.menuBar().addMenu(menu)`` (pair with
        ``menu_bar=False``)."""
        return [menu for menu in map(qtutil.menu_of, self._win.menuBar().actions()) if menu is not None]

    @property
    def main_window(self) -> MainWindow:
        """The window inside, for what this API does not cover. Its methods are
        internal and may change between releases."""
        return self._win

    # ---- lifetime ----
    @property
    def is_shut_down(self) -> bool:
        return self._is_shut_down

    def confirm_close(self) -> bool:
        """Ask before closing, as the desktop app does: ``True`` when nothing is
        open or the user agreed. Call it from the host's own ``closeEvent``.
        Remote-file editors with unsaved changes are asked about too."""
        from .main_window import ask_before_closing
        rows = self._win.session_rows() if self._sessions else []
        return ask_before_closing(self, "Close NikShBridge", rows)

    def shutdown(self, wait: float = 0.0) -> None:
        """Close every session and stop all background work; the application keeps
        running. Safe to call twice, and done for you when the application quits
        or the widget is deleted. ``wait`` is how many seconds to block for remote
        ports to be released — pass some if the process is about to end."""
        global _teardowns_waited
        if not self._is_shut_down:
            self._is_shut_down = True
            _teardowns_waited = False    # new teardowns: nobody has waited for them
            _LIVE.pop(id(self), None)
            settings_mod.remove_listener(self._settings_listener)
            tidings.forget(self._on_tidings)
            if self._news is not None:
                self._news.stop()
            try:
                self._win.shut_down()
            except RuntimeError:         # the host already deleted the Qt side
                pass
            from . import indicators  # no longer anything to draw for it
            indicators.release(self._win)
            for session in list(self._sessions.values()):
                self._on_closed(session.widget)
            # the host's theme is process-wide: drop it only with its last user
            if self._win.theme_locked and not any(
                    other._win.theme_locked for other in _LIVE.values()):
                theme_mod.set_active(None)
        if wait > 0:
            qtutil.wait_for_teardowns(wait)
            _teardowns_waited = True

    def _require_running(self) -> None:
        if self._is_shut_down:
            raise RuntimeError("this NikShBridgeWidget has been shut down")

    # ---- Qt ----
    def sizeHint(self) -> QSize:
        return QSize(1100, 700)

    def focusInEvent(self, event) -> None:
        """``setFocus()`` from the host lands in the terminal, ready to type."""
        super().focusInEvent(event)
        term = self._win._current_term()
        if term is not None:
            term.setFocus()

    def closeEvent(self, event) -> None:
        """Reached only when this is shown as a window of its own."""
        self.shutdown()
        super().closeEvent(event)

    # ---- from the window inside ----
    def _on_opened(self, page: QWidget, name: str) -> None:
        session = EmbeddedSession(self, page, name)
        self._sessions[page] = session
        self.session_opened.emit(session)
        strip = getattr(page, "inner", None)
        if strip is not None:
            strip.currentChanged.connect(lambda _i, s=session: self._tell("page", {"session": s, "page": s.current_page()})
                                         if s.state != "closed" else None)
        if session.kind == "adb":
            qtutil.single_shot(0, self, lambda: None if self._is_shut_down else self._hear_of_devices())

    def _on_closed(self, page: QWidget) -> None:
        session = self._sessions.pop(page, None)
        if session is not None:
            session._finish()
            try:
                self.session_closed.emit(session)
            except (RuntimeError, TypeError):
                # the host deleted this widget: gone, or (from ``destroyed``)
                # half gone, when PySide6 no longer knows its signals' arguments
                pass

    def _on_current_changed(self, page) -> None:
        """The tab in front changed (a new tab is announced after session_opened,
        so it is known here: it used to come out as None)."""
        self.current_session_changed.emit(self._sessions.get(page))

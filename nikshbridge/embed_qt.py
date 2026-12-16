"""NikShBridge as a widget of your own Qt program, in a process of its own: PyQt5,
PySide6, PyQt6 or PySide2.

    from shellcentral.embed_qt import NikShBridgeHost

    view = NikShBridgeHost(hide=("menu_bar",))          # put it in any layout
    view.started.connect(lambda: view.client.connect_ssh("10.0.0.5", username="root"))
    view.event_received.connect(lambda e: print(e["event"], e))
    layout.addWidget(view)

Its Qt never meets your program's, so a PyQt5 program holds it as well as a PySide6
one, and a crash in it ends that process, not yours: :attr:`NikShBridgeHost.crashed`
says so, and the widget offers to start it again. (``NikShBridgeWidget``, the other
way in, runs in your own process: there a native crash ends your program.)

:attr:`NikShBridgeHost.client` is the :class:`shellcentral.embed_client.NikShBridgeProcess`
for everything the protocol offers. The signals and the widget's behaviour are those
of ADB Central's ``ADBCentralWidget``, so one piece of code in a host can hold both.

The widget uses the Qt your program has already imported (else the first of PyQt5,
PySide6, PyQt6, PySide2 found). EMBEDDING.md is the reference.
"""

from __future__ import annotations

import functools
import importlib
import math
import sys
import threading
from typing import Optional

from .embed_client import (NikShBridgeError, NikShBridgeProcess, keyboard_inside,
                           move_keyboard)

__all__ = ["NikShBridgeHost", "BINDING"]

_BINDINGS = ("PyQt5", "PySide6", "PyQt6", "PySide2")


def _binding() -> str:
    for name in _BINDINGS:
        if f"{name}.QtCore" in sys.modules:
            return name
    for name in _BINDINGS:
        try:
            importlib.import_module(f"{name}.QtWidgets")
            return name
        except ImportError:
            continue
    raise ImportError("shellcentral.embed_qt needs PyQt5, PySide6, PyQt6 or PySide2")


BINDING = _binding()
QtCore = importlib.import_module(f"{BINDING}.QtCore")
QtWidgets = importlib.import_module(f"{BINDING}.QtWidgets")
Signal = getattr(QtCore, "pyqtSignal", None) or QtCore.Signal

_HOSTINGS = ("child", "owned")
_LAYOUTS = (None, "standard", "compact")
# how Windows names the ends a native crash comes as
_CRASH_CODES = {0xC0000005: "access violation", 0xC0000374: "heap corruption",
                0xC0000409: "fail-fast (abort)", 0xC00000FD: "stack overflow",
                0xC000001D: "illegal instruction"}


def _qt(group: str, name: str):
    """A value of a Qt enum in any binding (PyQt6 has no short names)."""
    found = getattr(QtCore.Qt, name, None)
    return found if found is not None else getattr(getattr(QtCore.Qt, group), name)


def _signed(code: int) -> int:
    """An exit code as a signed 32-bit number, which a Qt int signal can carry."""
    code &= 0xFFFFFFFF
    return code - 0x100000000 if code >= 0x80000000 else code


def _describe_end(client: NikShBridgeProcess, code: int) -> str:
    """Everything known about an end nobody asked for."""
    number = code & 0xFFFFFFFF
    if number < 0x80000000:
        lines = [f"exit code {code}"]
    else:
        name = _CRASH_CODES.get(number)
        lines = [f"exit code 0x{number:08X}" + (f" ({name})" if name else "")]
    errors, record = client.stderr_tail().strip(), client.crash_record()
    if errors:
        lines.append(errors)
    if record and record not in errors:
        lines.append(f"crash.log:\n{record}")
    return "\n".join(lines)


class _Life:
    """One NikShBridge process of the widget, from the start to its end. Apart from
    the widget, so the process is ended also when the widget went first."""

    def __init__(self):
        self.lock = threading.Lock()
        self.client: Optional[NikShBridgeProcess] = None
        self.over = False                # nobody wants it any more
        self.exited = False              # its last event has come

    def took(self, client: NikShBridgeProcess) -> bool:
        """It is up. True when it has ended again already: its last event came
        before there was a client, and the caller reports the end."""
        with self.lock:
            self.client = client
            return self.exited

    def heard_exited(self) -> Optional[NikShBridgeProcess]:
        """Its last event: the client whose end is to be reported, or None while
        it was never up (``took`` then tells, or the start fails)."""
        with self.lock:
            self.exited = True
            return self.client

    def end(self) -> Optional[NikShBridgeProcess]:
        with self.lock:
            self.over = True
            return self.client


def _close(client: NikShBridgeProcess) -> None:
    try:
        threading.Thread(target=client.close, name="shellcentral-host-close",
                         daemon=True).start()
    except RuntimeError:                # Python is ending, and NikShBridge with it
        pass


class _Relay(QtCore.QObject):
    said = Signal(object)                # (life, kind, value), to the widget's _on_result


class _Teller:
    """What the worker threads tell the widget. They outlive it when a host deletes it
    while NikShBridge starts, and a signal of a widget that Qt is deleting ends the
    host's program. So they never use one of the widget's: the signal is an object's of
    its own, which is there until :meth:`close`, and Qt itself sees to it that nothing
    reaches a widget that has gone. The lock: no message is on its way any more once
    ``close`` has returned."""

    def __init__(self, slot):
        self._lock = threading.RLock()
        self._relay: Optional[_Relay] = _Relay()
        self._relay.said.connect(slot)

    def tell(self, item) -> None:
        with self._lock:
            if self._relay is not None:
                try:
                    self._relay.said.emit(item)
                except RuntimeError:     # (the application has gone, and it with it)
                    self._relay = None

    def close(self) -> None:
        with self._lock:
            relay, self._relay = self._relay, None
        if relay is not None:
            try:
                relay.deleteLater()
            except RuntimeError:
                pass


def _widget_gone(lives: list, *_args, teller: Optional[_Teller] = None) -> None:
    """The widget was deleted with NikShBridge still in it."""
    if teller is not None:
        teller.close()
    for life in lives:
        client = life.end()
        if client is not None and client.is_running and not client.asked_to_end:
            _close(client)


class NikShBridgeHost(QtWidgets.QWidget):
    """A widget that holds a whole NikShBridge (see the module's notes).

    It starts NikShBridge the first time it is shown (or on :meth:`start`), off your
    GUI thread; NikShBridge ends with the widget, with your application, or on
    :meth:`stop`. After an end nobody asked for, the widget says so and offers a
    Restart button (``show_crash_page=False``: it stays empty, for a host that has
    its own way); nothing restarts by itself.

    ``command`` (a list) or ``exe`` (a path) is how to start NikShBridge, when not as
    :func:`shellcentral.embed_client.gui_command` finds it. ``hide``, ``theme``,
    ``layout``, ``font_family``, ``font_size``, ``hosting``, ``env`` and ``timeout``
    are those of :meth:`NikShBridgeProcess.launch`. ``follow_minimum=True`` gives the
    widget NikShBridge's own minimum size, so your layout makes room instead of
    cutting it off.

    (No signal is called ``event``: that name is QWidget's own, and taking it
    crashes the widget.)"""

    started = Signal()                  # `client` can be used
    failed = Signal(str)                # it could not start: why
    event_received = Signal(object)     # every event of the protocol, a dict
    finished = Signal()                 # its process has ended, by any route
    minimum_changed = Signal(int, int)  # the least this widget needs, in its own pixels
    settings_changed = Signal(list)     # keys of NikShBridge's settings that changed
    crashed = Signal(int, str)          # an end nobody asked for: exit code, details

    BASE_MINIMUM = (320, 240)
    SETTLE_MS = 300                     # a minimum counts once it has held this long

    def __init__(self, parent=None, *, command=None, exe=None, hide=(),
                 theme: Optional[str] = None, autostart: bool = True,
                 timeout: float = 90.0, follow_minimum: bool = False,
                 layout: Optional[str] = None, font_family: Optional[str] = None,
                 font_size: Optional[float] = None, hosting: str = "child",
                 env: Optional[dict] = None, show_crash_page: bool = True):
        # (before there is a widget: refused, none is left behind in the parent)
        if hosting not in _HOSTINGS:
            raise ValueError(f"unknown hosting {hosting!r}; one of {list(_HOSTINGS)}")
        if layout not in _LAYOUTS:
            raise ValueError(f"unknown layout {layout!r}; one of {list(_LAYOUTS)}")
        if command and exe:
            raise ValueError("give command or exe, not both")
        super().__init__(parent)
        # A window of its own (a handle) for NikShBridge to live in, without turning
        # the widgets around it into windows as well.
        self.setAttribute(_qt("WidgetAttribute", "WA_NativeWindow"), True)
        self.setAttribute(_qt("WidgetAttribute", "WA_DontCreateNativeAncestors"), True)
        self.setMinimumSize(*self.BASE_MINIMUM)
        self.client: Optional[NikShBridgeProcess] = None
        self._options = {
            "command": [str(exe)] if exe else (list(command) if command else None),
            "hide": tuple(hide), "theme": theme, "layout": layout,
            "font_family": font_family, "font_size": font_size, "hosting": hosting,
            "env": dict(env) if env is not None else None, "timeout": float(timeout)}
        self._hosting = hosting
        self._autostart = bool(autostart)
        self._follow_minimum = bool(follow_minimum)
        self._show_crash_page = bool(show_crash_page)
        self._life: Optional[_Life] = None
        self._lives: list = []          # (shared with _widget_gone)
        self._early: list = []          # events that came before `started`
        self._restarting = False
        self._quitting = False
        self._page = None               # the message with the Restart button
        self._reported = None           # NikShBridge's last minimum (ui, min_size)
        self.nikshbridge_minimum = None    # (width, height) in this widget's pixels
        self._settle = QtCore.QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(self.SETTLE_MS)
        self._settle.timeout.connect(self._apply_minimum)
        self._teller = _Teller(self._on_result)     # for the worker threads
        self.destroyed.connect(functools.partial(_widget_gone, self._lives,
                                                  teller=self._teller))
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_quit)
            if hosting == "child":
                app.focusWindowChanged.connect(self._on_focus_window)
                app.focusChanged.connect(self._on_focus_widget)
        self._taking_note = False

    # ---- starting and ending ----
    @property
    def is_running(self) -> bool:
        """NikShBridge is up, or on its way up."""
        return self._life is not None

    def start(self) -> None:
        """Start NikShBridge in this widget, unless it runs already. Returns at once:
        :attr:`started` or :attr:`failed` follows."""
        if self._life is not None or self._quitting:
            return
        self._autostart = False         # (being shown again starts nothing)
        self._hide_page()
        life = self._life = _Life()
        self._lives.append(life)
        self._early = []
        parent, teller, options = int(self.winId()), self._teller, self._options

        def tell(kind, value):
            teller.tell((life, kind, value))

        def on_event(message):          # on the client's callback thread, in order
            tell("event", message)
            if message.get("event") == "exited":
                client = life.heard_exited()
                if client is not None:
                    tell("ended", the_end(client))

        def the_end(client):            # (its process has ended by now)
            code = _signed(client.exit_code)
            return code, None if client.asked_to_end else _describe_end(client, code)

        def work():
            try:
                client = NikShBridgeProcess.launch(parent, on_event=on_event, **options)
            except Exception as exc:    # noqa: BLE001 - NikShBridgeError, a missing exe …
                text = str(exc) if isinstance(exc, NikShBridgeError) \
                    else f"{type(exc).__name__}: {exc}"
                tell("failed", text)
                return
            ended = life.took(client)
            tell("started", client)
            if ended:
                tell("ended", the_end(client))
            elif life.over:             # stopped, or the widget went, meanwhile
                client.close()
            else:
                try:
                    tell("minimum", client.ui())
                except NikShBridgeError:
                    pass                # an older NikShBridge: no minimum to tell

        threading.Thread(target=work, name="shellcentral-host-start", daemon=True).start()

    def stop(self) -> None:
        """Close NikShBridge: every session is closed and its process ends
        (:attr:`finished` follows). :meth:`start` brings it up again."""
        self._restarting = False
        self._end()

    def restart(self) -> None:
        """End NikShBridge if it runs, and start it (again)."""
        if self._life is None:
            self.start()
        else:
            self._restarting = True
            self._end()

    def _end(self) -> None:
        if self._life is not None:
            client = self._life.end()   # (none yet: closed as soon as it is up)
            if client is not None:
                _close(client)

    def _on_quit(self) -> None:
        """The application quits: NikShBridge closes its sessions and ends by
        itself; nothing waits for it."""
        self._quitting = True
        for life in self._lives:
            client = life.end()
            if client is not None and client.is_running:
                try:
                    client.call_async("shutdown")
                except NikShBridgeError:
                    pass

    # ---- from the worker threads ----
    def _on_result(self, item) -> None:
        life, kind, value = item
        if life is not self._life:
            return                      # of a process that has ended already
        if kind == "started":
            self.client = value
            if not life.over:
                self.started.emit()
            early, self._early = self._early, []
            for message in early:
                self._on_event(message)
        elif kind == "event":
            if self.client is None:
                self._early.append(value)
            else:
                self._on_event(value)
        elif kind == "minimum":
            self._take_minimum(value)
        elif kind == "failed":
            self._forget(life)
            if life.over:               # stopped while it was starting
                self.finished.emit()
            else:
                self._say("NikShBridge could not start.", value, "Try again")
                self.failed.emit(value)
            self._start_again()
        elif kind == "ended":
            code, detail = value
            self._forget(life)
            if detail is not None and not life.over:
                self._say("NikShBridge has ended unexpectedly. Its sessions are closed; "
                          "this program is not affected.", detail.splitlines()[0], "Restart")
                self.crashed.emit(code, detail)
            self.finished.emit()
            self._start_again()

    def _forget(self, life: _Life) -> None:
        self._life = self.client = None
        self._early = []
        self._settle.stop()
        if life in self._lives:
            self._lives.remove(life)
        self.update()                   # its window is gone from this one

    def _start_again(self) -> None:
        if self._restarting:
            self._restarting = False
            self.start()

    def _on_event(self, message: dict) -> None:
        if message.get("event") == "min_size":
            self._take_minimum(message)
        self.event_received.emit(message)
        if message.get("event") == "settings_changed":
            self.settings_changed.emit(list(message.get("keys") or []))

    # ---- NikShBridge's minimum size ----
    def _take_minimum(self, report) -> None:
        if isinstance(report, dict) and "min_width_px" in report:
            self._reported = report
            self._settle.start()        # (again: it jumps while NikShBridge starts)

    def _apply_minimum(self) -> None:
        """NikShBridge's minimum in device pixels as this widget's logical pixels
        (the two programs may scale differently)."""
        try:
            ratio = float(self.devicePixelRatioF() or 1.0)
            size = tuple(math.ceil(round(int(self._reported[key]) / ratio, 6))
                         for key in ("min_width_px", "min_height_px"))
        except (KeyError, TypeError, ValueError):
            return
        if size != self.nikshbridge_minimum:
            self.nikshbridge_minimum = size
            if self._follow_minimum:
                self.setMinimumSize(max(self.BASE_MINIMUM[0], size[0]),
                                    max(self.BASE_MINIMUM[1], size[1]))
            self.minimum_changed.emit(*size)

    # ---- the message after an end ----
    def _say(self, text: str, detail: str, button: str) -> None:
        if not self._show_crash_page or self._restarting:
            return
        if self._page is None:
            page = self._page = QtWidgets.QWidget(self)
            rows = QtWidgets.QVBoxLayout(page)
            rows.setContentsMargins(24, 24, 24, 24)
            rows.setSpacing(12)
            middle = _qt("AlignmentFlag", "AlignHCenter")
            page.text, page.detail = QtWidgets.QLabel(), QtWidgets.QLabel()
            rows.addStretch(1)
            for label in (page.text, page.detail):
                label.setWordWrap(True)
                label.setAlignment(_qt("AlignmentFlag", "AlignCenter"))
                label.setTextFormat(_qt("TextFormat", "PlainText"))
                rows.addWidget(label)
            page.button = QtWidgets.QPushButton()
            page.button.clicked.connect(lambda _checked=False: self.restart())
            rows.addWidget(page.button, 0, middle)
            rows.addStretch(1)
        first = detail.strip().splitlines()
        self._page.text.setText(text)
        self._page.detail.setText(first[0][:300] if first else "")
        self._page.button.setText(button)
        self._page.setGeometry(self.rect())
        self._page.show()
        self._page.raise_()

    def _hide_page(self) -> None:
        if self._page is not None:
            self._page.hide()

    # ---- the keyboard between NikShBridge (a child window) and your widgets ----
    # Your Qt does not see clicks in another program's window, so the widget that
    # had the focus would keep it, in its own eyes: a click on it later changes
    # nothing, and the keys stay in NikShBridge.
    def _inside(self) -> bool:
        """Whether NikShBridge's window has the keyboard."""
        client = self.client
        return client is not None and bool(client.window) and keyboard_inside(client.window)

    def _on_focus_window(self, _window) -> None:
        if not self.hasFocus() and self._inside():
            self._taking_note = True
            try:
                self.setFocus()         # the focus is here: your widget's cursor rests
            finally:
                self._taking_note = False
            # (Qt gives this widget's own window the keyboard along with the focus)
            move_keyboard(self.client.window)

    def _on_focus_widget(self, _old, new) -> None:
        """The focus went from here to a widget of yours (a click, the Tab key,
        setFocus()): the keyboard follows."""
        if new is not None and new is not self and not self.isAncestorOf(new) \
                and self._inside():
            move_keyboard(int(new.window().winId()))

    # ---- Qt ----
    def sizeHint(self):
        return QtCore.QSize(1100, 700)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._page is not None:
            self._page.setGeometry(self.rect())

    def showEvent(self, event):
        super().showEvent(event)
        if self._autostart:
            self.start()

    def focusInEvent(self, event):
        """``setFocus()`` on this widget puts the keyboard in NikShBridge. So does
        coming back to your window with this widget in focus, except with
        ``hosting="owned"``: there it would take your window's activation away."""
        super().focusInEvent(event)
        back = event.reason() == _qt("FocusReason", "ActiveWindowFocusReason")
        if self.client is not None and not self._taking_note and not self._inside() \
                and not (back and self._hosting == "owned"):
            try:
                self.client.allow_foreground()
                # (coming back: to whatever had it in NikShBridge, if it can tell)
                keep = back and "focus_keep" in self.client.features
                self.client.call_async("focus", **({"keep": True} if keep else {}))
            except NikShBridgeError:
                pass                    # it is ending

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)

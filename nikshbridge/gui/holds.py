"""What a host program holds for a while, and what the window does meanwhile (the host's `hold_ssh`, `reserve_ports`, `watch_only`
and `asleep`; see docs/HOSTS.md).

* **SSH waits** (a flash): every SSH session (and its files, and a serial port reached over SSH) takes no input, a connection
  lost meanwhile is not tried again, and a new one is not opened; afterwards the sessions that lost theirs connect again.
* **Reserved ports** (a flash, a test): a serial port of this PC that a session has open is let go (as `release_port`) and is
  not opened again until it is no longer reserved (then as `reopen_port`); a new session on it is not opened.
* **Watch only** (a test): every terminal shows its output and takes no input, no session is closed by the user and no new one
  is opened.
* **Asleep** (the host knows a target is off): an SSH session to it that loses its connection waits quietly - no tries every
  3 s, no cards - with one line saying so; Shift+R (Ctrl+R) is still one reconnect. The host's `reconnect` brings it back.

The reasons are the host's own words, shown as they are. One set for the process: a host has one window here."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


def _port(device) -> str:
    """A port's name as the reservations know it: COM12 and com12 are the same port on Windows."""
    return str(device or "").strip().upper()


def _host(host) -> str:
    return str(host or "").strip().lower()


class Holds(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.ssh = ""                    # hold_ssh's reason; "" none
        self.watch = ""                  # watch_only's reason
        self.ports: dict = {}            # PORT -> reason
        self.asleep: dict = {}           # host -> reason

    # ---- what the host sets ----
    def set_ssh(self, reason: str) -> None:
        self.ssh = reason
        self.changed.emit()

    def set_watch(self, reason: str) -> None:
        self.watch = reason
        self.changed.emit()

    def set_ports(self, ports: dict) -> None:
        self.ports = {_port(name): str(why) for name, why in ports.items() if _port(name)}
        self.changed.emit()

    def set_asleep(self, hosts, reason: str) -> None:
        self.asleep = {_host(h): reason for h in hosts if _host(h)}
        self.changed.emit()

    def reset(self) -> None:
        self.ssh, self.watch, self.ports, self.asleep = "", "", {}, {}
        self.changed.emit()

    # ---- what the window asks ----
    def port_reason(self, device) -> str:
        return self.ports.get(_port(device), "")

    def asleep_reason(self, host) -> str:
        return self.asleep.get(_host(host), "")

    def ssh_waits(self, session: dict) -> str:
        """The reason an SSH connection of *session* waits now ("" none): an SSH session, or a serial port over SSH."""
        s = session or {}
        if s.get("type") == "ssh" or (s.get("type") == "serial" and s.get("via_ssh")):
            return self.ssh
        return ""

    def input_refusal(self, session: dict) -> str:
        """Why typing into *session*'s terminal is not sent now ("" it is)."""
        if self.watch:
            return f"watch only: {self.watch}"
        why = self.ssh_waits(session)
        return f"SSH waits: {why}" if why else ""

    def refusal(self, session: dict) -> str:
        """Why *session* (a description, saved or not) is not opened now ("" it is)."""
        s = session or {}
        if self.watch:
            return f"watch only: {self.watch}"
        why = self.ssh_waits(s)
        if why:
            return f"SSH waits: {why}"
        if s.get("type") == "serial" and not s.get("via_ssh"):
            why = self.port_reason(s.get("device"))
            if why:
                return f"{_port(s.get('device'))} is reserved: {why}"
        return ""

    def closing_refusal(self) -> str:
        return f"watch only: {self.watch}" if self.watch else ""


HOLDS = Holds()


def said_once(page, reason: str) -> bool:
    """Whether *reason* is new for *page* (its line is shown once per reason)."""
    if getattr(page, "_hold_said", None) == reason:
        return False
    page._hold_said = reason
    return True


def held_input(page, term, session: dict, data: bytes) -> bool:
    """Typing into *page* is held: True (and one calm line in its terminal, once per reason) when *data* is not to be sent.
    A terminal's own answers to the program (cursor position and the like) always go."""
    why = HOLDS.input_refusal(session)
    if not why:
        page._hold_said = None
        return False
    if data.startswith(b"\x1b[") and data[-1:] in (b"R", b"c", b"n") and len(data) < 32:
        return False                     # (an answer of the terminal, not typing)
    if said_once(page, why):
        try:
            term.notice(f"\x1b[90m  [{why} · what is typed is not sent]\x1b[0m\r\n".encode("utf-8"), line=True)
        except TypeError:
            term.notice(f"\r\n\x1b[90m  [{why} · what is typed is not sent]\x1b[0m\r\n".encode("utf-8"))
    return True

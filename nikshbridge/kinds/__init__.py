"""The kinds of session: what New session offers, and how each is opened.

A kind whose part is switched off or not installed is not in :func:`shown`, so the window never has to ask "is ADB here?". The window knows
this table; a kind knows the window's shared pieces (nikshbridge.gui) and its own engine, never another kind.
"""

from __future__ import annotations

import importlib.util
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    key: str            # the session's "type" in sessions.json
    name: str
    line: str           # what it is, in a few words
    glyph: str
    tone: str
    part: str = ""      # "" = always there


_THIS_PC = "PowerShell or cmd on this PC" if os.name == "nt" else "A shell on this computer"
CONSOLE = Kind("local", "Console", _THIS_PC, "terminal", "blue")
ADB = Kind("adb", "ADB", "Phone or head unit", "phone", "green", "adb")
SSH = Kind("ssh", "SSH", "Linux, QNX or a server", "server", "teal", "ssh")
SERIAL = Kind("serial", "Serial", "A COM port, here or over SSH", "plug", "amber", "ssh")
ALL = (CONSOLE, ADB, SSH, SERIAL)


@dataclass(frozen=True)
class Part:
    key: str
    name: str
    line: str
    needs: tuple        # the modules it cannot work without
    extra: str          # what pip installs them with


PARTS = (Part("adb", "ADB", "Phones and head units: terminal, screen, files, logs, apps", (), "nikshbridge[adb]"),
         Part("ssh", "SSH and Serial", "Linux and QNX boards, servers, COM ports", ("paramiko", "serial"), "nikshbridge[ssh]"))


def missing(part: Part) -> tuple:
    """The modules *part* needs that are not installed."""
    return tuple(name for name in part.needs if importlib.util.find_spec(name) is None)


def parts_on() -> tuple:
    """The keys of the parts that are switched on and can work. Nothing chosen yet counts as all of them."""
    from ..gui import settings
    chosen = settings.get("parts")
    return tuple(p.key for p in PARTS if (chosen is None or p.key in chosen) and not missing(p))


def shown() -> tuple:
    """The kinds to offer, in their order."""
    on = parts_on()
    return tuple(k for k in ALL if not k.part or k.part in on)


def by_key(key: str) -> Kind:
    return next((k for k in ALL if k.key == key), SSH)


def widget(session: dict, password: str = "", jump_password: str = ""):
    """The page of a session: its engine is loaded with the first one of its kind."""
    kind = session.get("type")
    if kind == "local":
        from ..gui.local_terminal import LocalTerminalWidget
        return LocalTerminalWidget(session=session)
    if kind == "adb":
        from ..adb.gui.session import AdbSession
        return AdbSession(session)
    from ..ssh.gui.session_widgets import SerialSessionWidget, SshSessionWidget
    return (SerialSessionWidget if kind == "serial" else SshSessionWidget)(session, password, jump_password)


def console_environment(session: dict):
    """What a Console's shell gets: with the ADB part on, the program's own adb before any other in PATH, and for a Console opened from a
    device that device. None: nothing special."""
    if "adb" not in parts_on():
        return None
    from ..adb.gui.adb_path import console_environment as made
    return made(session.get("for_device") or {})


def adb_in_use() -> str:
    """The adb the window runs; "" where there is none, or the ADB part is off."""
    if "adb" not in parts_on():
        return ""
    from ..adb.gui.adb_path import gui_adb_path
    from ..adb.tools import find_adb
    try:
        return os.path.abspath(gui_adb_path() or find_adb())
    except Exception:
        return ""


def settings_fields():
    """The settings of the parts in use beside the window's own, for a host's settings page: nikshbridge.adb.gui.settings_fields, or None."""
    if "adb" not in parts_on():
        return None
    from ..adb.gui import settings_fields as fields
    return fields


def settings_pages() -> list:
    """The Settings pages of the parts in use that have one of their own: [(title, widget)], each with ``save()``."""
    pages = []
    if "adb" in parts_on():
        from ..adb.gui.settings_page import SettingsPage
        pages.append(("ADB", SettingsPage()))
    return pages


def where(session: dict) -> str:
    """The second line of a session's row: its address."""
    kind = session.get("type")
    if kind == "local":
        return "this PC"
    if kind == "adb":
        if session.get("host"):
            return f"{session['host']}:{session.get('port') or 5555}"
        return session.get("serial") or "USB"
    if kind == "serial":
        device = session.get("device") or ""
        if session.get("via_ssh"):
            return f"{device[5:] if device.startswith('/dev/') else device} via SSH"
        return device
    return session.get("host") or ""

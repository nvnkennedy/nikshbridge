"""Takes over saved sessions, quick commands and settings of ADB Central and Shell Central. It only reads there; both go on working.

Passwords stay where they are unless the user says yes: then each is read from the old entry of the system's password store and written to one of
NikShBridge's.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

ADB, SHELL = "ADB Central", "Shell Central"
_VAULT = "shellcentral-sessions"            # Shell Central's entries in the password store

# settings that mean the same here: old name -> ours
_SETTINGS = {
    SHELL: {n: n for n in ("theme", "term_font", "term_font_size", "compact_ribbon", "sessions_layout", "highlight_keywords", "term_scrollback",
                           "default_baud", "confirm_multiline_paste", "save_format", "duplicate_session_action", "ls_colors", "tab_completion",
                           "jump_host", "jump_user", "jump_domain", "machines")},
    ADB: {n: n for n in ("terminal_quick_row", "terminal_quick_commands", "adb_path", "scrcpy_path", "adb_path_pinned", "scrcpy_path_pinned",
                         "scrcpy_audio", "scrcpy_turn_screen_off", "scrcpy_stay_awake", "max_live_screens", "lighter_screens", "logcat_format",
                         "apps_view", "screen_backend", "auto_update_tools", "auto_save_targets", "stop_adb_on_exit", "keep_adb_server",
                         "deploy_user")},
}
# taken from ADB Central only where Shell Central has no say
_SHARED = {n: n for n in ("theme", "term_font", "term_font_size", "save_format")}


def folder_of(tool: str) -> str:
    if tool == SHELL and os.environ.get("SHELLCENTRAL_HOME"):
        return os.path.abspath(os.path.expanduser(os.environ["SHELLCENTRAL_HOME"]))
    return os.path.join(os.path.expanduser("~"), ".adbcentral" if tool == ADB else ".shellcentral")


def found() -> list:
    """The old tools with something to take over."""
    return [tool for tool in (ADB, SHELL)
            if any(os.path.isfile(os.path.join(folder_of(tool), name)) for name in ("sessions.json", "settings.json"))]


def _read(tool, name, kind):
    try:
        with open(os.path.join(folder_of(tool), name), encoding="utf-8-sig") as fh:
            value = json.load(fh)
    except (OSError, ValueError):
        return kind()
    return value if isinstance(value, kind) else kind()


def _adb_session(old: dict):
    """An ADB Central target as a session here, None where it is none."""
    kind, session = str(old.get("type") or "usb").lower(), {"type": "adb", "serial": "", "host": "", "port": 5555, "server_host": "",
                                                           "server_port": 5037, "first_page": "Terminal", "icon": "", "quick_cmds": ""}
    try:
        if kind == "network":
            session.update(host=str(old["host"]), port=int(old.get("port") or 5555))
        elif kind == "remote":
            session.update(server_host=str(old["adb_host"]), server_port=int(old.get("adb_port") or 5037), serial=str(old.get("serial") or ""))
        elif kind == "usb":
            session["serial"] = str(old.get("serial") or "")
        else:
            return None
    except (KeyError, ValueError, TypeError):
        return None
    return session


def sessions_of(tool: str) -> list:
    sessions = []
    for old in _read(tool, "sessions.json", list):
        if not isinstance(old, dict) or not str(old.get("name") or "").strip():
            continue
        session = _adb_session(old) if tool == ADB else dict(old) if old.get("type", "ssh") in ("ssh", "serial") else None
        if session is not None:
            sessions.append(dict(session, name=str(old["name"]).strip(), pinned=old.get("pinned") is True))
    return sessions


def settings_of(tools) -> dict:
    values = {}
    for tool in (ADB, SHELL):                   # the later one wins: the terminal here is Shell Central's
        if tool in tools:
            old = _read(tool, "settings.json", dict)
            names = {**_SETTINGS[tool], **(_SHARED if tool == ADB else {})}
            values.update({ours: old[name] for name, ours in names.items() if old.get(name) is not None})
    return values


@dataclass
class Taken:
    sessions: list = field(default_factory=list)
    there: list = field(default_factory=list)       # were here already
    settings: int = 0
    passwords: int = 0

    def __str__(self):
        words = [f"{len(self.sessions)} session{'' if len(self.sessions) == 1 else 's'}"]
        if self.passwords:
            words.append(f"{self.passwords} password{'' if self.passwords == 1 else 's'}")
        words.append(f"{self.settings} setting{'' if self.settings == 1 else 's'}")
        return "Taken over: " + ", ".join(words) + (f"; {len(self.there)} were here already" if self.there else "")


def _target(session):
    return tuple(str(session.get(k) or "") for k in ("type", "serial", "host", "port", "user", "device", "via_ssh", "server_host", "server_port"))


def take(store, settings, tools, passwords=False) -> Taken:
    """Into *store* (a SessionStore) and *settings* (gui.settings) from *tools*. Nothing that is here is replaced."""
    taken = Taken()
    for tool in tools:
        for session in sessions_of(tool):
            name = session["name"]
            if any(_target(s) == _target(session) for s in store.sessions):
                taken.there.append(name)
                continue
            if store.exists(name):
                session["name"] = store.unique_name(name)
            store.save_without_secrets(session)
            taken.sessions.append(session["name"])
            if passwords and tool == SHELL:
                taken.passwords += _copy_passwords(store, name, session["name"])
    values = {k: v for k, v in settings_of(tools).items() if k in settings.DEFAULTS and settings.get(k) == settings.DEFAULTS[k] != v}
    if values:
        settings.save(values)
    taken.settings = len(values)
    return taken


def _copy_passwords(store, old_name, name) -> int:
    count = 0
    try:
        import keyring
    except ImportError:
        return 0
    for suffix in ("", "::jump"):
        try:
            secret = keyring.get_password(_VAULT, old_name + suffix)
        except Exception:
            continue
        if secret:
            store._set_secret(name + suffix, secret)
            count += 1
    return count

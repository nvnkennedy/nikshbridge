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
                         "deploy_user", "deploy_remember", "phone_page_on_head_units", "history_limit_mb", "recent_network_hosts",
                         "recent_remote_hosts")},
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
            if tool == ADB and old.get("duplicate_device_action") == "focus":
                values["duplicate_session_action"] = "switch"
    return values


@dataclass
class Taken:
    sessions: list = field(default_factory=list)
    there: list = field(default_factory=list)       # were here already
    failed: list = field(default_factory=list)      # "name: why"
    settings: int = 0
    passwords: int = 0

    def __str__(self):
        words = [f"{len(self.sessions)} session{'' if len(self.sessions) == 1 else 's'}"]
        if self.passwords:
            words.append(f"{self.passwords} password{'' if self.passwords == 1 else 's'}")
        words.append(f"{self.settings} setting{'' if self.settings == 1 else 's'}")
        text = "Taken over: " + ", ".join(words)
        if self.there:
            text += f"; {len(self.there)} were here already"
        return text + (f". Not taken over: {'; '.join(self.failed)}" if self.failed else "")


# what makes no other session: how it looks and where it stands
_LOOKS = ("name", "pinned", "icon")


def _same(one, other) -> bool:
    """Whether two sessions do the same: every field but their looks, an empty one and a missing one alike."""
    keys = (set(one) | set(other)) - set(_LOOKS)
    return all((one.get(k) or "") == (other.get(k) or "") for k in keys)


def _take_session(store, tool, session, before, passwords, taken) -> None:
    name = session["name"]
    twin = next((s for s in before if _same(s, session)), None)
    if twin is not None:
        taken.there.append(name)
        if passwords and tool == SHELL:             # (asked for now, not the first time)
            taken.passwords += _copy_passwords(store, name, twin["name"], only_missing=True)
        return
    if store.same_device(session) is not None:      # (one device is one entry)
        taken.there.append(name)
        return
    if store.exists(name):
        session["name"] = store.unique_name(name)
    for attempt in range(2, 50):
        try:
            store.save_without_secrets(session)
            break
        except ValueError:                          # the password store knows this name from an earlier time: never use that password
            if attempt == 49:
                raise
            session["name"] = store.unique_name(f"{name} ({attempt})")
    taken.sessions.append(session["name"])
    if passwords and tool == SHELL:
        taken.passwords += _copy_passwords(store, name, session["name"])


def _defaults(settings) -> dict:
    """What every setting is until someone chooses: the program's, and the ADB part's."""
    from .adb.gui.settings import DEFAULTS
    return {**DEFAULTS, **settings.DEFAULTS}


def take(store, settings, tools, passwords=False) -> Taken:
    """Into *store* (a SessionStore) and *settings* (gui.settings) from *tools*. Nothing that is here is replaced, and what does not go is
    named in the answer: it never stops the rest."""
    taken, before = Taken(), [dict(s) for s in store.sessions]
    for tool in tools:
        for session in sessions_of(tool):
            name = session["name"]
            try:
                _take_session(store, tool, session, before, passwords, taken)
            except Exception as exc:
                taken.failed.append(f"{name} ({exc})")
    try:
        usual = _defaults(settings)
        values = {}
        for key, value in settings_of(tools).items():
            now = settings.get(key)
            if key in usual and value != usual[key] and (now is None or now == usual[key]):
                values[key] = value
        if values:
            problem = settings.save(values)
            if problem:
                raise OSError(problem)
        taken.settings = len(values)
        if passwords and SHELL in tools and settings.get("jump_host") and not settings.jump_password():
            secret = _read_secret("::jump-default")
            if secret:
                settings.set_jump_password(secret)
                taken.passwords += 1
    except Exception as exc:
        taken.failed.append(f"the settings ({exc})")
    return taken


def _read_secret(name):
    try:
        import keyring
        return keyring.get_password(_VAULT, name)
    except Exception:
        return None


def _copy_passwords(store, old_name, name, only_missing=False) -> int:
    count = 0
    for suffix in ("", "::jump"):
        secret = _read_secret(old_name + suffix)
        if secret and not (only_missing and store.password(name + suffix)):
            store._set_secret(name + suffix, secret)
            count += 1
    return count

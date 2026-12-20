"""NikShBridge's settings, described for a program it is embedded in.

A host program with one Settings page of its own draws NikShBridge's part of it
from :func:`schema`, shows the values from :func:`values`, and changes them
through :func:`apply`, which checks every change first and then applies all of
them or none. NikShBridge stays the owner: the values are saved where it keeps
them (``settings.json``; the jump password in the system's password vault, never
read back). ``NikShBridgeWidget`` offers these as ``settings_schema()``,
``settings()``, ``apply_settings()`` and ``run_settings_action()``, with the
``settings_changed`` signal; the ``--control`` protocol as commands of the same
names and a ``settings_changed`` event (see EMBEDDING.md).

A setting added to NikShBridge later appears in the schema with it: a host that
draws its page from the schema shows it without a change of its own.
"""

from __future__ import annotations

import copy
from typing import Optional

from .. import __version__
from . import settings as settings_mod

SCHEMA_VERSION = 1

# settings.DEFAULTS keys that are not settings a user chooses: what the window
# remembers by itself. Every other key is in the schema (a test checks).
NOT_SETTINGS = ("local_browser_dir", "update_note_asked_at", "update_note_hidden_for", "folders_folded")

_TYPES = ("bool", "int", "float", "text", "choice", "file", "folder", "font", "secret",
          "list", "choices")
_TEXT_LIMIT = 1024


def _field(key, label, kind, help_text, *, choices=None, minimum=None, maximum=None,
           step=None, unit=None, applies="now", scope="user", list_fields=None,
           default=None):
    if default is None and key in settings_mod.DEFAULTS:
        default = copy.deepcopy(settings_mod.DEFAULTS[key])
    return {"key": key, "label": label, "help": help_text, "type": kind,
            "choices": choices, "min": minimum, "max": maximum, "step": step,
            "unit": unit, "default": default, "applies": applies, "scope": scope,
            "list_fields": list_fields}


def _theme_choices():
    from . import theme
    return [{"value": name, "label": theme.THEME_LABELS[name]}
            for name in theme.THEME_NAMES]


def _save_formats():
    from . import log_export
    return [{"value": fmt, "label": f"{log_export.LABELS[fmt]} ({log_export.EXTENSIONS[fmt]})"}
            for fmt in log_export.FORMATS]


_NEW_TERMINALS = "Terminals opened from now on use it."


def _sections():
    return [
        {"key": "appearance", "title": "Appearance",
         "help": "How NikShBridge and its terminals look.",
         "fields": [
             _field("theme", "Theme", "choice", "The colours of NikShBridge's window.",
                    choices=_theme_choices(), scope="host"),
             _field("compact_ribbon", "Compact layout", "bool",
                    "Icons only on the page bars, slimmer rows (View › Layout).",
                    scope="host"),
             _field("sessions_layout", "Sessions", "choice",
                    "Pinned sessions (up to four). Auto: side by side from 1600 x 900 "
                    "of room up, else as tabs. The room is the screen of NikShBridge's "
                    "window; inside a host program, the area it gives. Compact: "
                    "always tabs. Pinned: always side by side.",
                    choices=[{"value": value, "label": label}
                             for value, label in settings_mod.SESSIONS_LAYOUTS]),
             _field("parts", "Parts in use", "choices",
                    "Which kinds of session are offered besides Console: \"adb\" and \"ssh\" "
                    "(SSH and Serial). null: not chosen yet, all of them.",
                    choices=[{"value": "adb", "label": "ADB"}, {"value": "ssh", "label": "SSH and Serial"}]),
             _field("sessions_shown", "Show the Sessions panel beside the page", "bool",
                    "As its handle and Ctrl+B leave it."),
             _field("term_font", "Terminal font", "font",
                    "A monospaced font. " + _NEW_TERMINALS + " On a PC without it, "
                    "the terminal uses Cascadia Mono or Consolas."),
             _field("term_font_size", "Terminal font size", "int",
                    "One size for every terminal and the Logs pages. Ctrl + mouse wheel, "
                    "Ctrl+Plus and Ctrl+Minus in one change it too; Ctrl+0 is the default.",
                    minimum=7, maximum=28, step=1, unit="pt"),
             _field("term_scrollback", "Terminal scrollback", "int",
                    "Lines a terminal keeps to scroll back through. The whole "
                    "session is kept on disk for Save output whatever this is. "
                    + _NEW_TERMINALS,
                    minimum=2000, maximum=50000, step=1000, unit="lines"),
             _field("highlight_keywords", "Keyword colouring", "bool",
                    "Tints plain words like error, warning and success in the "
                    "terminal, on top of the server's own colours. " + _NEW_TERMINALS),
         ]},
        {"key": "defaults", "title": "Defaults",
         "help": "What new sessions and the terminal start from.",
         "fields": [
             _field("default_baud", "Default serial baud", "int",
                    "The baud rate a new serial session starts with.",
                    minimum=300, maximum=4000000, step=None, unit="baud"),
             _field("confirm_multiline_paste", "Ask before pasting several lines", "bool",
                    "A shell runs each line of a paste at once: ask first."),
             _field("save_format", "Save logs as", "choice",
                    "The type Save output and the other log saves offer first; "
                    "the save dialog still lists all six.",
                    choices=_save_formats()),
             _field("duplicate_session_action", "A saved session that is open", "choice",
                    "Opening it again: open another session (its tab numbered "
                    "\"name (2)\"), a terminal in the open tab (a device’s second terminal; another kind goes to the tab), "
                    "or go to the open tab. A serial port, which "
                    "cannot be shared, always asks.",
                    choices=[{"value": "new", "label": "Open another"},
                             {"value": "terminal", "label": "A terminal in the open tab"},
                             {"value": "switch", "label": "Go to the open tab"}]),
             _field("mute_popups_with_log", "Silent: no error popups while the log shows", "bool",
                    "Errors and warnings go to the log only while it is on screen; a card with something to do (Cancel, "
                    "Open) still shows (the log panel’s Silent box)."),
             _field("ls_colors", "Colour ls output on targets that do not", "bool",
                    "On a target whose shell does not colour a listing by itself "
                    "(busybox, toybox), ls colours it as on a Linux PC: set quietly "
                    "when an SSH session starts, where ls can. Sessions opened from "
                    "now on."),
             _field("tab_completion", "Tab completion in SSH terminals", "choice",
                    "Automatic: NikShBridge's list of folders, files and programs "
                    "(a coloured mark for each type) on shells whose own Tab is "
                    "poor (BusyBox ash, ksh, dash), the shell's own on bash and "
                    "zsh (on bash with the current folder's programs added as "
                    "./name on the first word). The list reads the folder with one "
                    "ls over the open "
                    "connection. SSH sessions opened from now on use it; serial, "
                    "local and Windows terminals keep the shell's own Tab.",
                    choices=[{"value": value, "label": label}
                             for value, label in settings_mod.TAB_COMPLETION_MODES]),
         ]},
        {"key": "jump_host", "title": "Jump host",
         "help": "The RDP / Windows machine NikShBridge hops through: entered once, "
                 "used by every session set to go via the jump host.",
         "fields": [
             _field("jump_host", "Host", "text", "Its address or name."),
             _field("jump_user", "User", "text", "The account NikShBridge logs in as."),
             _field("jump_domain", "Domain", "text", "The account's Windows domain, if any."),
             _field("jump_password", "Password", "secret",
                    "Kept in the system's password vault; never read back. "
                    "Empty removes it.", default=""),
         ]},
        {"key": "machines", "title": "Saved machines",
         "help": "RDP / Windows machines offered in the host lists of the "
                 "session dialog.",
         "fields": [
             _field("machines", "Machines", "list",
                    "One per machine; a machine needs a host.",
                    list_fields=[
                        _field("name", "Name", "text", "What the lists show.", default=""),
                        _field("host", "Host", "text", "Its address or name (needed).",
                               default=""),
                        _field("user", "User", "text", "", default=""),
                        _field("domain", "Domain", "text", "", default=""),
                    ]),
         ]},
        {"key": "startup", "title": "Startup",
         "help": "What the desktop app does the first time it starts.",
         "fields": [
             _field("open_docs_first_run", "Open the documentation on first run", "bool",
                    "", applies="next_start", scope="host"),
             _field("make_shortcut_first_run",
                    "Keep the Desktop and Start-menu shortcuts", "bool",
                    "", applies="next_start", scope="host"),
             _field("update_note", "Say when a newer NikShBridge is out", "bool",
                    "At the start, at most once a day, a quiet note in the status bar", applies="next_start", scope="host"),
         ]},
    ] + _of_the_parts()


def _of_the_parts():
    from .. import kinds
    parts = kinds.settings_fields()
    return parts.sections(_field) if parts is not None else []


def _actions():
    from .. import kinds
    parts = kinds.settings_fields()
    return (list(parts.ACTIONS) if parts is not None else []) + [{"key": "test_jump_host", "label": "Test the jump host",
             "help": "Logs in to the jump host with the saved host, user and "
                     "password, then logs out. Takes up to about 15 s.",
             "section": "jump_host"}]


def schema() -> dict:
    """``{"schema_version", "tool_version", "sections": [...], "actions": [...]}``;
    a section ``{"key", "title", "help", "fields"}``, a field ``{"key", "label",
    "help", "type", "choices", "min", "max", "step", "unit", "default",
    "applies", "scope", "list_fields"}`` (``None`` where it does not apply).
    ``scope: "host"``: the host program sets it (the theme, the layout);
    ``applies: "next_start"``: it takes effect when the app next starts."""
    return {"schema_version": SCHEMA_VERSION, "tool_version": __version__,
            "sections": _sections(), "actions": _actions()}


def _fields() -> dict:
    return {f["key"]: f for section in _sections() for f in section["fields"]}


def values() -> dict:
    """Every setting in the schema, ``{key: value}``, as saved now (what another
    NikShBridge process saved too). The jump password only as ``{"set": bool}``."""
    cfg = settings_mod.refresh()
    jump = settings_mod.shared_jump()
    from .. import kinds
    parts = kinds.settings_fields()
    out, theirs = {}, parts.values() if parts is not None else {}
    for key, field in _fields().items():
        if key in theirs:
            out[key] = theirs[key]
        elif field["type"] == "secret":
            out[key] = {"set": bool(jump["password"])}
        elif key in ("jump_host", "jump_user", "jump_domain"):
            out[key] = jump[key[len("jump_"):]]
        elif key == "machines":
            out[key] = [_machine(m) for m in (cfg.get("machines") or [])
                        if isinstance(m, dict)]
        elif key == "theme":                 # a retired one saved by 1.1: its kind
            from . import theme as _theme
            out[key] = _theme.resolve_name(cfg.get(key), field["default"])
        else:
            out[key] = copy.deepcopy(cfg.get(key, field["default"]))
    return out


def _machine(m: dict) -> dict:
    return {name: str(m.get(name) or "").strip() for name in ("name", "host", "user", "domain")}


# ---- checking a change -------------------------------------------------------
def _check(field: dict, value):
    """``(problem, the value to store)``; problem ``None`` when it is fine."""
    kind = field["type"]
    if kind == "bool":
        if not isinstance(value, bool):
            return "must be true or false", None
        return None, value
    if kind in ("int", "float"):
        number = (int, float) if kind == "float" else (int,)
        if isinstance(value, bool) or not isinstance(value, number):
            return f"must be {'a number' if kind == 'float' else 'a whole number'}", None
        if field["min"] is not None and value < field["min"]:
            return f"must be at least {field['min']}", None
        if field["max"] is not None and value > field["max"]:
            return f"must be at most {field['max']}", None
        return None, value
    if kind == "choice":
        if field["key"] == "theme" and isinstance(value, str):
            from . import theme as _theme  # a retired theme: its kind
            value = _theme.resolve_name(value, value)
        allowed = [c["value"] for c in field["choices"]]
        if value not in allowed:
            return f"must be one of: {', '.join(map(str, allowed))}", None
        return None, value
    if kind in ("text", "secret", "font", "file", "folder"):
        if not isinstance(value, str):
            return "must be text", None
        if len(value) > _TEXT_LIMIT:
            return f"is longer than {_TEXT_LIMIT} characters", None
        if kind == "font" and not value.strip():
            return "needs a font name", None
        return None, value if kind == "secret" else value.strip()
    if kind == "choices":                    # any number of them, or null
        if value is None:
            return None, None
        allowed = [c["value"] for c in field["choices"]]
        if not isinstance(value, list) or any(v not in allowed for v in value):
            return f"must be a list of: {', '.join(map(str, allowed))}", None
        return None, [v for v in allowed if v in value]
    if kind == "list":
        if not isinstance(value, list):
            return "must be a list", None
        names = [f["key"] for f in field["list_fields"]]
        items = []
        for number, item in enumerate(value, 1):
            if not isinstance(item, dict):
                return f"entry {number} must be an object with {', '.join(names)}", None
            unknown = sorted(set(item) - set(names))
            if unknown:
                return f"entry {number} has no field {', '.join(unknown)}", None
            if any(not isinstance(v, str) for v in item.values()):
                return f"entry {number}: every field must be text", None
            if field["key"] != "machines":
                from .. import kinds
                problem, clean = kinds.settings_fields().clean_item(field["key"], item)
                if problem is not None:
                    return f"entry {number} {problem}", None
                items.append(clean)
                continue
            clean = _machine(item)
            if not clean["host"]:
                return f"entry {number} needs a host", None
            items.append(clean)
        return None, items
    return f"has a type this version cannot set ({kind})", None


_JUMP = {"jump_host": "host", "jump_user": "user", "jump_domain": "domain",
         "jump_password": "password"}


def apply(changes: dict, persist: bool = True, *, window=None) -> dict:
    """Change the settings in *changes* (``{key: value}``): all of them, or none
    when one cannot be set. ``persist=False`` sets them for this run only.
    *window* (a ``MainWindow``) takes the theme and the layouts at once.

    Returns ``{"ok", "applied": [keys], "errors": {key: reason}, "next_start":
    [keys that take effect when the app next starts]}``."""
    result = {"ok": False, "applied": [], "errors": {}, "next_start": []}
    if not isinstance(changes, dict):
        result["errors"][""] = "the changes must be an object: {key: value}"
        return result
    fields = _fields()
    clean = {}
    for key, value in changes.items():
        field = fields.get(key)
        if field is None:
            result["errors"][key] = "not a setting of NikShBridge"
            continue
        problem, value = _check(field, value)
        if problem is not None:
            result["errors"][key] = f"{field['label']} {problem}"
        else:
            clean[key] = value
    if result["errors"]:
        return result
    host_theme = None
    if window is not None and "theme" in clean and getattr(window, "theme_locked", False):
        host_theme = clean["theme"]      # the host chose this window's theme: for this run
    host_layout = None                   # (and its layout)
    if window is not None and "compact_ribbon" in clean \
            and getattr(window, "layout_locked", False):
        host_layout = clean["compact_ribbon"]
    jump = {k: v for k, v in clean.items() if k in _JUMP}
    plain = {k: v for k, v in clean.items()
             if k not in _JUMP and not (k == "theme" and host_theme is not None)
             and not (k == "compact_ribbon" and host_layout is not None)}
    if jump:
        problem = _apply_jump(jump, persist, window)
        if problem is not None:
            for key in jump:
                result["errors"][key] = f"not changed: {problem}"
            return result
    from .. import kinds
    parts, before = kinds.settings_fields(), {}
    if parts is not None:
        before = parts.values()
    if plain:
        if persist:
            problem = settings_mod.save(plain, force=tuple(plain))
            if problem is not None:
                for key in plain:
                    # (kept and written by the next save that can read the file)
                    result["errors"][key] = (f"in effect now, but not saved yet: {problem}. "
                                             f"A later save writes it if it can read the "
                                             f"file; otherwise it lasts until NikShBridge "
                                             f"closes")
        else:
            settings_mod.set_for_this_run(plain)
    if window is not None:
        if any(key in before for key in plain):
            from ..adb.gui.host import take_effect
            take_effect(window, before, {k for k in plain if k in before and plain[k] != before[k]})
        if host_theme is not None:
            window.set_theme(host_theme)
        if "theme" in plain:
            window.apply_theme(plain["theme"])
        if host_layout is not None:
            window.set_compact_layout(host_layout, save=False)
        if "compact_ribbon" in plain:
            window.set_compact_layout(plain["compact_ribbon"], save=False)
        if "parts" in plain:
            window._follow_parts()
            window.refresh_sessions()
        if "sessions_layout" in plain:
            window.apply_sessions_layout()
        if "sessions_shown" in plain:
            window.show_sessions(plain["sessions_shown"])
    result["applied"] += sorted(clean)
    result["next_start"] = sorted(k for k in clean if fields[k]["applies"] == "next_start")
    result["ok"] = not result["errors"]
    return result


def _apply_jump(jump: dict, persist: bool, window) -> Optional[str]:
    """The jump host's host, user, domain and password are kept together (the
    password belongs to that host and user): the ones not in *jump* stay as
    saved. None when it is done, else why not."""
    # for good: on top of what is saved (not what is set for this run only)
    old = settings_mod.shared_jump() if not persist else settings_mod.saved_shared_jump()
    new = dict(old)
    for key, value in jump.items():
        new[_JUMP[key]] = value
    if not persist:
        settings_mod.set_for_this_run(
            {"jump_host": new["host"], "jump_user": new["user"],
             "jump_domain": new["domain"]},
            jump_password_value=new["password"] if "jump_password" in jump else None)
        return None
    problem = settings_mod.set_shared_jump(new["host"], new["user"], new["domain"],
                                           new["password"])
    if problem is not None:
        return problem
    if (old["host"], old["user"], old["password"]) != (new["host"], new["user"],
                                                        new["password"]):
        # as the Settings dialog does: sessions through the old jump host keep
        # its password (see SessionStore.shared_jump_changing)
        from .sessions import SessionStore
        kept = SessionStore().shared_jump_changing(old, new) or []
        if kept and window is not None:
            window.log_panel.append(
                "[WARN] These sessions keep the old jump password with a jump host "
                "written differently from the one in Settings — edit them if it is "
                "the same machine: " + ", ".join(kept))
    return None


# ---- actions -----------------------------------------------------------------
def run_action(key: str) -> dict:
    """Run the action *key* of the schema: ``{"ok", "message", "values"}``
    (``values``: settings it changed, ``{key: value}``). It blocks until done
    and touches no widget: a host may run it on a worker thread."""
    if key == "test_jump_host":
        return _test_jump_host()
    from .. import kinds
    parts = kinds.settings_fields()
    answer = parts.run_action(key) if parts is not None else None
    if answer is not None:
        return answer
    known = ", ".join(a["key"] for a in _actions())
    return {"ok": False, "message": f"no settings action {key!r}; there is {known}",
            "values": {}}


def _test_jump_host() -> dict:
    from ..ssh.engine.config import SSHConfig
    from ..ssh.core import SSHHandler
    jump = settings_mod.shared_jump()
    if not jump["host"]:
        return {"ok": False, "message": "No jump host is set.", "values": {}}
    config = SSHConfig(host=jump["host"], username=jump["user"] or None,
                       domain=jump["domain"] or None, password=jump["password"] or None,
                       host_key_policy="auto", connect_timeout=10, max_retries=1,
                       diagnose_on_failure=False)
    handler = SSHHandler(config, safe=True, quiet=True)
    try:
        outcome = handler.connect()
        if getattr(outcome, "success", True):
            return {"ok": True, "message": f"Logged in to {jump['host']} and out again.",
                    "values": {}}
        return {"ok": False, "message": f"{jump['host']}: {outcome.error}", "values": {}}
    finally:
        try:
            handler.disconnect()
        except Exception:
            pass

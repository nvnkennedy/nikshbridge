"""Persisted app settings (theme, fonts, defaults) in <state dir>/settings.json.

Written atomically, and merged: ``save`` re-reads the file and writes only the
keys this process sets, so two NikShBridge processes (the desktop app and one
hosted in another application, or two windows) never wipe out each other's
saved machines or jump host. What a running window shows (``LIVE``: its theme)
stays this process's own: another process saving a different one does not
switch it under the user. Keys this version no longer uses (an older one's
settings) are kept as they are and ignored. A file that cannot be read is
never written over: a damaged one only once a copy of it is kept (see
``load_problem``), a locked one not at all (see ``save_problem``)."""

from __future__ import annotations

import copy
import json
import os
import time

from .. import paths
from .._jsonstore import atomic_write_json, read_json, set_aside

_DIR = paths.state_dir()
_FILE = paths.state_path("settings.json")

DEFAULTS = {
    "theme": "dark",            # any name in theme.THEME_NAMES
    "term_font_size": 11,       # points (read it with term_font_size()); as ADB Central
    # crisp modern monospace (ships with Win10/11); falls back to Consolas/Courier
    "term_font": "Cascadia Mono",
    "compact_ribbon": False,    # View › Layout: Compact (icons only, slimmer rows)
    "sessions_layout": "auto",  # pinned sessions (see SESSIONS_LAYOUTS)
    # the parts in use: a list of "adb" and "ssh"; None = never asked (the first start asks)
    "parts": None,
    "sessions_shown": True,      # the Sessions panel beside the page, as it was left
    "folders_folded": [],        # the saved sessions' folders that are closed (M2)
    # Keyword colouring in the terminal: tints plain words like
    # error/warning/success. Never overrides the server's own ANSI colours.
    "highlight_keywords": True,
    # in-widget scrollback (lines kept in memory for wheel-scrolling). pyte costs
    # ~16 KB/line, so this is deliberately modest; the FULL session is always
    # teed to disk, so "Save all output" is unlimited regardless of this value.
    "term_scrollback": 10000,
    "default_baud": 115200,
    # ask before pasting several lines into a shell that would run them at once
    "confirm_multiline_paste": True,
    # the type a log save offers first (log_export.FORMATS): coloured HTML
    "save_format": "html",
    # opening a saved session that is open already: "new" opens another (its
    # tab numbered), "switch" brings the open tab to the front
    "duplicate_session_action": "new",
    # Silent (the log panel’s box; ADB Central: "no error popups while the log shows"): no cards in the corner
    # while the log is on screen - it has them all
    "mute_popups_with_log": True,
    # ls colours a listing on targets whose shell does not by itself (busybox)
    "ls_colors": True,
    # Tab in an SSH terminal (see TAB_COMPLETION_MODES and tab_completion.py)
    "tab_completion": "auto",
    # where the file browser's local pane opens (remembered from last time)
    "local_browser_dir": "",
    "open_docs_first_run": False,
    "make_shortcut_first_run": True,
    "update_note": True,            # at the start, once a day: a quiet note when a newer NikShBridge is out (never in a host)
    "update_note_asked_at": 0,      # when PyPI was last asked for it (time.time())
    "update_note_hidden_for": "",   # the version whose note was closed with x
    # shared jump host (the RDP/Windows machine) — entered once in Settings and
    # reused by every session that uses "Via jump host". Password -> OS vault.
    "jump_host": "",
    "jump_user": "",
    "jump_domain": "",
    # saved machines (RDP / Windows boxes you use often). Each is
    # {name, host, user, domain}. They populate the host dropdowns, e.g. in the
    # SSH/serial session dialog.
    "machines": [],
}

# "tab_completion": NikShBridge's list where the shell's own Tab is poor (BusyBox
# ash, ksh, dash) and the shell's own on bash and zsh; always the list; always
# the shell's own
TAB_COMPLETION_MODES = (("auto", "Automatic"), ("list", "NikShBridge's list"),
                        ("shell", "The shell's own"))

# "sessions_layout": pinned sessions side by side where there is room, else as
# tabs; always as tabs; always side by side
SESSIONS_LAYOUTS = (("auto", "Auto"), ("compact", "Compact"), ("pinned", "Pinned"))

_KR_JUMP = ("nikshbridge-sessions", "::jump-default")

# Values set for this run only (settings_api.apply(..., persist=False)): seen on
# top of what the file holds, never written; saving the key for good ends it.
_run_only: dict = {}
_run_only_jump_password = None      # str: the jump password for this run only

# Called with the sorted keys whose value this process sees changed: its own
# saves (the Settings dialog, the theme menu, "don't ask again"), values for
# this run only, and what another NikShBridge process saved, once taken in.
_listeners: list = []


def add_listener(callback) -> None:
    """Call ``callback(keys)`` whenever settings change (see ``_listeners``)."""
    if callback not in _listeners:
        _listeners.append(callback)


def remove_listener(callback) -> None:
    if callback in _listeners:
        _listeners.remove(callback)


def _notify(keys) -> None:
    keys = sorted(set(keys))
    if not keys:
        return
    for callback in list(_listeners):
        try:
            callback(list(keys))
        except Exception:                # a listener's error is not the saver's
            pass


def _changed(before: dict, after: dict) -> list:
    return [key for key in set(before) | set(after) if before.get(key) != after.get(key)]


def term_font_size() -> int:
    """The terminal's text size; the default where the file holds no number."""
    try:
        return int(_view().get("term_font_size") or DEFAULTS["term_font_size"])
    except (TypeError, ValueError):
        return DEFAULTS["term_font_size"]


def jump_password() -> str:
    if _run_only_jump_password is not None:
        return _run_only_jump_password
    try:
        import keyring
        return keyring.get_password(*_KR_JUMP) or ""
    except Exception:
        return ""


def set_jump_password(value: str):
    global _run_only_jump_password
    _run_only_jump_password = None       # saved for good: no longer for this run only
    try:
        import keyring
        if value:
            keyring.set_password(_KR_JUMP[0], _KR_JUMP[1], value)
        else:
            try:
                keyring.delete_password(_KR_JUMP[0], _KR_JUMP[1])
            except Exception:
                pass
    except Exception:
        pass
    _notify(["jump_password"])


def set_for_this_run(data: dict, jump_password_value=None) -> None:
    """Set the settings in *data* (and, unless None, the jump password) for this
    process until it ends, without writing them: a later save of another key
    does not write them either, and saving the key itself ends it."""
    global _run_only_jump_password
    view = _view()
    before = copy.deepcopy(view)
    _run_only.update(copy.deepcopy(data))
    view.update(copy.deepcopy(data))
    changed = _changed(before, view)
    if jump_password_value is not None:
        _run_only_jump_password = jump_password_value
        changed.append("jump_password")
    _notify(changed)


# In-memory cache of the merged settings. Populated from disk on first read and
# refreshed on every save(). Without it, load()/get() re-read + re-parse the JSON
# file on EVERY call — and theme.emoji_icon() calls get() for every icon, so
# building a menu/ribbon/tab fired a burst of disk reads and made the UI sluggish.
_cache: dict | None = None
# Set when settings.json existed but could not be read (it was copied aside, or,
# for a passing lock — the problem's ``transient`` — left as it was), or when the
# last save failed — so the app can say so instead of failing silently. Either way
# save() re-reads the file first and never writes the defaults in memory over it.
load_problem: str | None = None
save_problem: str | None = None
# Changes a save could not write yet (the file was locked): written with the next
# save that can read the file, so nothing the user chose is dropped on the way.
_unsaved: dict = {}
# What the running window shows. This process's value is the one that counts for
# it, even when another NikShBridge process saved a different one: taking that one
# in switched the window's theme under the user. So merging in what the file
# holds never changes these, and saving one writes it whenever the file differs
# (an explicit "dark" while the file says "light").
LIVE = ("theme",)


def _read_from_disk() -> dict:
    global load_problem
    data = copy.deepcopy(DEFAULTS)
    saved, problem = read_json(_FILE, dict)
    if problem:
        load_problem = problem
    if saved:
        data.update(saved)
    data.update(copy.deepcopy(_run_only))
    return data


def _view() -> dict:
    """This process's settings: the cache itself (not a copy), loaded once."""
    global _cache
    if _cache is None:
        _cache = _read_from_disk()
    return _cache


def load() -> dict:
    """Return the full settings (defaults + saved), from the in-memory cache."""
    # a deep copy, so callers can't mutate the cache (nested lists included)
    return copy.deepcopy(_view())


def _merged(saved: dict, view: dict) -> dict:
    """What this process sees once it has read *saved* (the file): the file on
    top of the defaults, except what its window shows (``LIVE``) and its own
    changes that are not written yet."""
    merged = copy.deepcopy(DEFAULTS)
    merged.update(copy.deepcopy(saved))
    for key in LIVE:
        if key in view:
            merged[key] = copy.deepcopy(view[key])
    merged.update(copy.deepcopy(_unsaved))
    merged.update(copy.deepcopy(_run_only))
    return merged


def save(data: dict, force=()):
    """Set the settings in *data* (a partial dict: what the caller sets).

    Written on top of the file as it is NOW, so what another NikShBridge process
    saved meanwhile stays. A key is written when this process changes it (its
    value differs from what this process had), and a ``LIVE`` key also whenever
    the file holds another value: ``set_theme("dark")`` in a window that shows
    dark must save dark, even if another process saved light since. A key passed
    back unchanged (``cfg = load(); cfg[k] = v; save(cfg)``) is not written, so
    that pattern does not undo another process's changes either.

    Afterwards this process also sees what the others saved, except its
    ``LIVE`` settings: a theme saved by another process does not switch this
    window (it used to, on any save at all).

    Keys in *force* are written like ``LIVE`` ones: whenever the file holds
    another value (see :func:`set_shared_jump`).

    A value set for this run only (:func:`set_for_this_run`) passed back
    unchanged stays so, neither written nor undone (the Settings dialog's OK
    saves every value it shows); a changed one, or one in *force*, is saved
    for good. Returns why the file could not be written, or None (also in
    ``save_problem``, which a nested save may have changed by then)."""
    global _cache, save_problem, load_problem
    view = _view()
    before = copy.deepcopy(view)
    data = {key: value for key, value in data.items()
            if key in force or key not in _run_only or _run_only[key] != value}
    for key in data:                     # saved for good: no longer for this run only
        _run_only.pop(key, None)
    wanted = {key: copy.deepcopy(value) for key, value in data.items()
              if key in LIVE or key in force or key not in view or view[key] != value}
    view.update(copy.deepcopy(wanted))   # the running app has it at once
    _unsaved.update(wanted)
    on_disk, problem = _read_for_save()
    if problem is not None:
        save_problem = problem           # kept in _unsaved for the next save
        _notify(_changed(before, view))
        return problem
    if on_disk:
        load_problem = None          # whatever went wrong at start-up, it reads now
    changes = {key: value for key, value in _unsaved.items()
               if key not in on_disk or on_disk[key] != value}
    try:
        if changes:
            on_disk.update(copy.deepcopy(changes))
            atomic_write_json(_FILE, on_disk)
    except Exception as exc:
        save_problem = f"settings could not be saved: {exc}"
    else:
        save_problem = None
        _unsaved.clear()
    _cache = _merged(on_disk, view)
    problem = save_problem
    _notify(_changed(before, _cache))
    return problem


def refresh() -> dict:
    """Take in what other NikShBridge processes saved since this one last read the
    file, as a save does, and return the settings (``load()``). The Settings
    dialog opens with this: it showed the machines and jump host this process
    read long ago, and saving them wrote that old list over newer ones. What the
    window shows (``LIVE``) and changes not written yet stay this process's. A
    file that cannot be read just now changes nothing."""
    global _cache
    view = _view()
    saved = _peek()
    if saved is not None:
        before = copy.deepcopy(view)
        _cache = _merged(saved, view)
        _notify(_changed(before, _cache))
    return load()


def _peek():
    """The saved settings as the file holds them now; None when it cannot be read
    just now. Nothing is copied aside or reported: that is for load and save."""
    try:
        raw = _read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


_JUMP_KEYS = ("jump_host", "jump_user", "jump_domain")


def set_shared_jump(host: str, user: str, domain: str, password: str):
    """Save the shared jump host, user and domain AND its password, together:
    the password (OS vault) belongs to that host and user (settings.json), and
    saving one without the other paired a host with another host's password.
    The three are written whatever this process had cached (another process
    may have saved another jump host since). If settings.json cannot be written
    now, nothing is changed — not the vault, and not later either — and the
    reason is returned (None: saved)."""
    view = _view()
    before = {key: copy.deepcopy(view.get(key)) for key in _JUMP_KEYS}
    problem = save({"jump_host": host, "jump_user": user, "jump_domain": domain},
                   force=_JUMP_KEYS)
    if problem is not None:
        for key in _JUMP_KEYS:           # not written later without its password
            _unsaved.pop(key, None)
            if before[key] is None:
                view.pop(key, None)
            else:
                view[key] = before[key]
        return problem
    set_jump_password(password)
    return None


def shared_jump() -> dict:
    """The shared jump host in Settings as saved NOW: ``{"host", "user",
    "domain", "password"}``. Read afresh because the password always is (every
    NikShBridge process shares the OS vault): a jump host another process changed
    must not be paired here with the password it saved for its new one."""
    cfg = load()
    saved = _peek()
    if saved is not None:
        cfg = _merged(saved, cfg)
    return {"host": str(cfg.get("jump_host") or "").strip(),
            "user": str(cfg.get("jump_user") or "").strip(),
            "domain": str(cfg.get("jump_domain") or "").strip(),
            "password": jump_password()}


def saved_shared_jump() -> dict:
    """The shared jump host as the file and the vault hold it, without what is
    set for this run only (:func:`shared_jump` has those on top)."""
    saved = _peek()
    if saved is None:
        saved = {key: value for key, value in _view().items() if key not in _run_only}
    try:
        import keyring
        password = keyring.get_password(*_KR_JUMP) or ""
    except Exception:
        password = ""
    return {"host": str(saved.get("jump_host") or "").strip(),
            "user": str(saved.get("jump_user") or "").strip(),
            "domain": str(saved.get("jump_domain") or "").strip(),
            "password": password}


def _read_bytes() -> bytes:
    """The file's bytes, riding out a short-lived lock (an antivirus or indexer
    holding it, another process saving)."""
    for attempt in range(3):
        try:
            with open(_FILE, "rb") as fh:
                return fh.read()
        except FileNotFoundError:
            raise
        except OSError:
            if attempt == 2:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise AssertionError("unreachable")


def _read_for_save():
    """``(the saved settings on disk now, None)``, or ``(None, why the file must
    not be written over)``. A damaged file is replaced only once its content is
    kept in a ``.corrupt-*`` copy; one that cannot be read at all (locked by
    another program, also when start-up could not read it: the defaults in
    memory then are not what it holds) is left alone."""
    try:
        raw = _read_bytes()
    except FileNotFoundError:
        return {}, None
    except OSError as exc:
        return None, (f"settings.json could not be read ({exc}), so it was not "
                      f"written over: the change lasts until NikShBridge closes "
                      f"unless a later save can read it")
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):   # UnicodeDecodeError is a ValueError
        value = None
    if isinstance(value, dict):
        return value, None
    if _kept_aside(raw) or set_aside(_FILE):
        return {}, None
    return None, ("settings.json is damaged and could not be copied aside, so it "
                  "was not written over")


def _kept_aside(raw: bytes) -> bool:
    """Whether a ``.corrupt-*`` copy of exactly this content exists already
    (start-up made one when it could not read the file): no copy per save."""
    folder, base = os.path.split(_FILE)
    try:
        names = [n for n in os.listdir(folder) if n.startswith(base + ".corrupt-")]
    except OSError:
        return False
    for name in names:
        try:
            with open(os.path.join(folder, name), "rb") as fh:
                if fh.read() == raw:
                    return True
        except OSError:
            pass
    return False


def reload() -> dict:
    """Drop the cache and re-read from disk, ``LIVE`` settings included (rarely
    needed: :func:`refresh` takes in other processes' changes without switching
    this window's theme). Changes not written yet stay."""
    global _cache
    before = copy.deepcopy(_view())
    _cache = _read_from_disk()
    _cache.update(copy.deepcopy(_unsaved))
    _cache.update(copy.deepcopy(_run_only))
    _notify(_changed(before, _cache))
    return load()


def get(key):
    """Return one setting from the cache (no disk hit on the hot path)."""
    return _view().get(key, DEFAULTS.get(key))


def machines() -> list:
    """Saved machines, cleaned: each {name, host, user, domain} with a non-empty
    host. Used to fill the host dropdowns in the session dialog."""
    out = []
    for m in (load().get("machines") or []):
        if not isinstance(m, dict):
            continue
        host = (m.get("host") or "").strip()
        if not host:
            continue
        out.append({"name": (m.get("name") or "").strip(), "host": host,
                    "user": (m.get("user") or "").strip(),
                    "domain": (m.get("domain") or "").strip()})
    return out

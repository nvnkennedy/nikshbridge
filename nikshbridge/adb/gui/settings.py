"""ADB Central's settings, kept in NikShBridge's one settings file under their own names.

What the program has itself (its theme, the terminals' font and text size, the type a log is saved as) is the program's: a page that asks
for it gets that, and one that sets it sets that. :data:`DEFAULTS` holds the rest, with ADB Central's values.
"""

from __future__ import annotations

import os
import threading
import time
import warnings

from ...gui import settings as _program

# One zoom range for every terminal/log view and the Settings dialog.
FONT_SIZE_MIN = 6
FONT_SIZE_MAX = 40

# Values of the "screen_backend" setting; the first is the default.
SCREEN_BACKENDS = ("scrcpy", "screencap")

# the program's own, under the same names
SHARED = ("theme", "term_font", "term_font_size", "save_format")

DEFAULTS = {
    **{key: _program.DEFAULTS[key] for key in SHARED},
    # The Quick row above the terminal (quick_commands.py): one-click commands,
    # each {"name": what its button says ("": the command), "command": …}.
    "terminal_quick_row": True,
    "terminal_quick_commands": [
        {"name": "", "command": "getprop"},
        {"name": "", "command": "logcat -d -t 200"},
        {"name": "", "command": "dumpsys activity top"},
        {"name": "", "command": "df -h"},
        {"name": "", "command": "ps -A"},
        {"name": "", "command": "ip addr"},
    ],
    "adb_path": "",  # blank = auto-detect
    "scrcpy_path": "",  # blank = auto-detect
    # A path above competes with NikShBridge's own copies: the newest release runs.
    # Pinned, the path's copy runs even while a newer one is on the PC.
    "adb_path_pinned": False,
    "scrcpy_path_pinned": False,
    # The screen's sound (a head unit's as car playback, any other device's
    # as scrcpy forwards it by default).
    "scrcpy_audio": True,
    # Asked for only when ticked: scrcpy's own default is neither.
    "scrcpy_turn_screen_off": False,
    "scrcpy_stay_awake": False,
    # How many screens run at once, in all pages together (1 to 12), and
    # whether the third and later ones get smaller video (screen_limit.py).
    "max_live_screens": 4,
    "lighter_screens": True,
    "logcat_format": "threadtime",
    # How the Apps page lays out the packages: "list" (one column) or
    # "columns" (top to bottom, then across the page).
    "apps_view": "list",
    # How a device screen is shown: "scrcpy" (fast video) or "screencap"
    # (periodic `adb screencap` frames for builds where scrcpy doesn't work).
    "screen_backend": "scrcpy",
    "auto_update_tools": True,  # keep adb and scrcpy at their newest releases (once a day)
    # Off: the adb server NikShBridge started ends with it (never a server another
    # program started); it starts again at once with the next start, on a thread of
    # its own (the user, 20.12.2026: "when the tool closes, adb ... also should
    # close"). On: it stays for the next start, as after Android Studio.
    "keep_adb_server": False,
    "stop_adb_on_exit": True,
    "auto_save_targets": True,  # a device that was opened joins the saved ones
    "recent_network_hosts": [],
    "recent_remote_hosts": [],
    # Set up sharing on other PCs (deploy_dialog.py): the last ones, the account there; its password is in the system's store.
    "deploy_user": "",
    "deploy_remember": True,
    "phone_page_on_head_units": False,  # a head unit's Phone page (More > Phone page)
    # What an app tile of the Device controls opens on a device model whose
    # app for it was not found: [{"model", "tile", "app"}] (gui/app_tiles.py)
    "app_tile_choices": [],
    # The user's own tiles in Apps & web: [{"name", "app"} or {"name", "url"}]
    "own_shortcuts": [],
    # Known Wi-Fi networks (their names; each password is in the OS vault), and
    # those of them kept as open networks (no password)
    "wifi_networks": [],
    "wifi_open_networks": [],
}

# Lists of records ({...}) whose default is an empty list.
_RECORD_LISTS = frozenset(("app_tile_choices", "own_shortcuts"))

_DEPLOY = ("nikshbridge-deploy", "password")      # its place in the system's password store


def deploy_password() -> str:
    try:
        import keyring
        return keyring.get_password(*_DEPLOY) or ""
    except Exception:                  # (no store on this PC: it is asked for each time)
        return ""


def set_deploy_password(value: str) -> None:
    try:
        import keyring
        if value:
            keyring.set_password(*_DEPLOY, value)
        elif keyring.get_password(*_DEPLOY) is not None:
            keyring.delete_password(*_DEPLOY)
    except Exception:
        return
    notify(("deploy_password",))


_LOCK = threading.RLock()      # (a page may save from a worker thread)


def settings_dir() -> str:
    return os.path.dirname(settings_file())


def settings_file() -> str:
    return _program._FILE


add_listener = _program.add_listener
remove_listener = _program.remove_listener
notify = _program._notify


_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


def _coerce(key: str, value):
    """Return *value* converted to the type of ``DEFAULTS[key]``.

    settings.json is hand-editable; a string "false" or a float font size must
    not reach ``bool()``/``QFont`` as the wrong type.  Unconvertible values fall
    back to the default (with a warning)."""
    default = DEFAULTS[key]
    try:
        if isinstance(default, bool):
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in (0, 1):
                return bool(value)
            if isinstance(value, str) and value.strip().lower() in _TRUE | _FALSE:
                return value.strip().lower() in _TRUE
        elif isinstance(default, int):
            if isinstance(value, bool):
                raise ValueError("boolean is not a number")
            if isinstance(value, (int, float)) and float(value).is_integer():
                return int(value)
            if isinstance(value, str) and value.strip().lstrip("-").isdigit():
                return int(value.strip())
        elif isinstance(default, str):
            if isinstance(value, str):
                return value
            if value is None:
                return default
        elif isinstance(default, list):
            if isinstance(value, list):
                records = key in _RECORD_LISTS or (default and isinstance(default[0], dict))
                kind = dict if records else str
                return _copy_value([x for x in value if isinstance(x, kind)])
        else:  # pragma: no cover - every default is one of the types above
            return value
    except (TypeError, ValueError, OverflowError):
        pass
    warnings.warn(
        f"NikShBridge ignored invalid setting {key}={value!r}; using {default!r}.",
        RuntimeWarning,
        stacklevel=3,
    )
    return _copy_value(default)


def _copy_value(value):
    if isinstance(value, list):  # (the rows of terminal_quick_commands too)
        return [dict(x) if isinstance(x, dict) else x for x in value]
    return value


def _copy(data: dict) -> dict:
    return {k: _copy_value(v) for k, v in data.items()}

def get(key: str, default=None):
    if key == "theme":
        from ...gui import theme
        return theme.current_name()        # (the one in force, a host program's choice too)
    if key == "term_font_size":
        return _program.term_font_size()
    value = _program.get(key)
    if value is None:
        return _copy_value(DEFAULTS[key]) if key in DEFAULTS else default
    return _coerce(key, value) if key in DEFAULTS else _copy_value(value)


def load() -> dict:
    """A copy of these settings, the file's other ADB ones included (``history_limit_mb``)."""
    found = {key: get(key) for key in DEFAULTS}
    limit = _program.get("history_limit_mb")
    return found if limit is None else dict(found, history_limit_mb=limit)


def update(changes: dict) -> None:
    """Set several at once. Raises OSError when they could not be written (they hold until NikShBridge closes)."""
    if not changes:
        return
    with _LOCK:
        problem = _program.save({key: _coerce(key, value) if key in DEFAULTS else value for key, value in changes.items()})
    if problem:
        raise OSError(problem)


save = update


def set(key: str, value) -> None:
    update({key: value})


def set_later(key: str, value, delay: float = 0.6) -> None:
    """A zoom: every terminal and log takes the size now, and it is saved once the wheel has stopped."""
    if key == "term_font_size":
        from ...gui import vt100
        vt100._pump().zoom(value)
    else:
        update({key: value})


def add_recent(key: str, value: str, cap: int = 10) -> None:
    """Push *value* to the front of a recent-list setting (de-duped, capped)."""
    if value:
        with _LOCK:
            update({key: [value, *(x for x in get(key) or [] if x != value)][:cap]})


# ---- the lock a page's history files are held with (scrollback.py) ----
def _lock_acquire(path: str, timeout: float):
    """Take an exclusive OS lock on *path*, or return None if we can't.

    Windows has no flock, so the first byte of the lock file is locked with
    ``msvcrt.locking``; everywhere else ``fcntl.flock``."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        handle = open(path, "a+b")
    except OSError:
        return None
    if os.name == "nt":
        import msvcrt

        def take():
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        def take():
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    deadline = time.monotonic() + timeout
    while True:
        try:
            take()
            return handle
        except OSError:
            if time.monotonic() >= deadline:
                # Never fail a save just because another process is slow: this
                # is the old, lock-free behaviour, not a regression.
                handle.close()
                return None
            time.sleep(0.02)


def _lock_release(handle) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        try:
            handle.close()
        except OSError:
            pass

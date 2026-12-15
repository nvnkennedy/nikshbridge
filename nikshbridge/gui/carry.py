"""Saved sessions as a file to take to another PC, and the list of the last ones opened. Passwords are in neither."""

from __future__ import annotations

import json
import time

from .. import paths
from .._jsonstore import atomic_write_json

KINDS = ("local", "adb", "ssh", "serial")
RECENT = 6


def write(store, path: str) -> int:
    """All saved sessions into *path*; how many."""
    sessions = [{k: v for k, v in s.items() if "password" not in k.lower()} for s in store.sessions]
    atomic_write_json(path, {"nikshbridge": 1, "sessions": sessions})
    return len(sessions)


def read(store, path: str) -> tuple:
    """Add the sessions of *path*: ``(added, [what could not be])``. A name in use gets a number; one that is here already stays as it is.
    ``ValueError`` when it is no file of saved sessions."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except ValueError:
        raise ValueError("This is no file of saved sessions.") from None
    found = data.get("sessions", data.get("targets")) if isinstance(data, dict) else data
    if not isinstance(found, list) or not all(isinstance(s, dict) for s in found):
        raise ValueError("This is no file of saved sessions.")
    added, left = 0, []
    for session in found:
        name = str(session.get("name") or "").strip()
        if session.get("type") in ("usb", "network", "remote"):      # a file of ADB Central's
            from ..adb.targets import session_of
            try:
                session = session_of(session)
            except ValueError as exc:
                left.append(f"{name or 'a device without a name'}: {exc}")
                continue
        if not name or session.get("type") not in KINDS:
            left.append(f"{name or 'a session without a name'}: no session NikShBridge knows")
            continue
        session = dict({k: v for k, v in session.items() if "password" not in k.lower()}, name=name)
        if store.same_device(session) is not None:       # one device is one entry
            continue
        same = store.get(name)
        if same is not None:
            if {k: v for k, v in same.items() if k != "pinned"} == {k: v for k, v in session.items() if k != "pinned"}:
                continue
            session["name"] = store.unique_name(name)
        try:
            store.save_without_secrets(session)
            added += 1
        except ValueError as exc:
            left.append(str(exc))
    return added, left


# ---- the last ones opened ----
def _key(session) -> tuple:
    return tuple(str(session.get(k) or "") for k in ("type", "serial", "host", "port", "user", "device", "server_host"))


def recent() -> list:
    """The sessions opened last, the newest first (those that were not saved)."""
    try:
        with open(paths.state_path("recent.json"), encoding="utf-8") as fh:
            found = json.load(fh)
        return [s for s in found if isinstance(s, dict) and s.get("name") and s.get("type") in KINDS][:RECENT]
    except (OSError, ValueError, TypeError):
        return []


def remember(session) -> None:
    """*session* was opened. Nothing to worry about when it cannot be written."""
    entry = {k: v for k, v in session.items() if "password" not in k.lower() and k != "pinned"}
    entry["opened"] = int(time.time())
    rest = [s for s in recent() if _key(s) != _key(entry)]
    try:
        atomic_write_json(paths.state_path("recent.json"), [entry, *rest][:RECENT])
    except (OSError, ValueError, TypeError):
        pass

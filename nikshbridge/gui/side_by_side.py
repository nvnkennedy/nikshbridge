"""Which sessions stood side by side, and where the lines between them were: a pinned session that is opened again goes back to its place."""

from __future__ import annotations

import json

from .. import paths
from .._jsonstore import atomic_write_json

MOST = 12                               # sessions remembered, the last ones


def _file() -> str:
    return paths.state_path("side-by-side.json")


def _read() -> dict:
    try:
        with open(_file(), encoding="utf-8") as fh:
            found = json.load(fh)
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(**values) -> None:
    try:
        atomic_write_json(_file(), dict(_read(), **values))
    except OSError:
        pass                            # (a profile that cannot be written: only not remembered)


def key(page) -> str:
    """What *page* is known by when it is opened again ("" for one nobody can tell: a Console)."""
    from .carry import _key
    session = getattr(page, "session", None) or {}
    if session.get("type") in (None, "local"):
        return ""
    return "|".join((*_key(session), str(session.get("name") or "")))


def remembered() -> list:
    known = _read().get("sessions")
    return [k for k in known if isinstance(k, str)] if isinstance(known, list) else []


def remember(page) -> None:
    own = key(page)
    if own and own not in remembered():
        _write(sessions=(remembered() + [own])[-MOST:])


def forget(pages) -> None:
    gone = {key(page) for page in pages}
    _write(sessions=[k for k in remembered() if k not in gone])


def sizes(count: int) -> list:
    """How *count* sessions were divided: one list of numbers per splitter; [] when nobody moved a line."""
    found = (_read().get("sizes") or {}).get(str(count)) if isinstance(_read().get("sizes"), dict) else None
    return found if isinstance(found, list) and all(isinstance(line, list) and all(isinstance(n, int) and n > 0 for n in line) for line in found) else []


def keep_sizes(count: int, lines: list) -> None:
    known = _read().get("sizes")
    _write(sizes=dict(known if isinstance(known, dict) else {}, **{str(count): lines}))

"""What would be lost if NikShBridge ended now.

A host program that guards itself against an NikShBridge that hangs ends it
sooner or later.  Told before that a recording runs, or a file is being
copied, it can give that its time.  So the control API says it (``busy`` in
``GET /v1/info``, the ``busy`` event) while all is well.

There are two kinds of sources, and both ask the thing itself, so that the
list empties by itself however the work ended (done, failed, cancelled, its
tab closed):

* :func:`during` around the work on its own thread: a copy, an install, a
  save.  It is busy as long as that runs.
* :func:`watch` for what has no thread all the time (a recording by scrcpy,
  transfers that wait): the object's ``busy_now()`` is asked at every look.
"""

from __future__ import annotations

import itertools
import threading
import time
import weakref
from contextlib import contextmanager

KINDS = ("recording", "transfer", "install", "save")

_lock = threading.Lock()
_numbers = itertools.count(1)
_running: dict = {}  # number -> entry
_watched = weakref.WeakSet()
_since: dict = {}  # (id of a watched object, its key) -> when it was first seen
_listeners: list = []


def _entry(kind: str, serial, detail: str, since: float) -> dict:
    return {"kind": kind, "serial": str(serial or ""), "since": round(since, 3),
            "detail": str(detail or "")}


@contextmanager
def during(kind: str, serial, detail: str):
    """Around work that must not be cut, on the thread that does it."""
    number = next(_numbers)
    with _lock:
        _running[number] = _entry(kind, serial, detail, time.time())
    changed()
    try:
        yield
    finally:
        with _lock:
            _running.pop(number, None)
        changed()


def while_running(kind: str, serial, detail: str, work):
    """*work*, a function for a worker, as one that says it is busy."""
    def run(*args, **kwargs):
        with during(kind, serial, detail):
            return work(*args, **kwargs)

    return run


def watch(source) -> None:
    """Ask *source* at every look: its ``busy_now()`` returns ``[(key, kind,
    serial, detail)]`` (on the window's thread); *key* names the same work
    from look to look."""
    _watched.add(source)


def current() -> list:
    """Everything that is under way: ``[{"kind", "serial", "since",
    "detail"}]``, the oldest first.  On the window's thread."""
    with _lock:
        found = [dict(entry) for entry in _running.values()]
    seen = {}
    for source in list(_watched):
        try:
            items = source.busy_now()
        except RuntimeError:  # (being destroyed)
            continue
        for key, kind, serial, detail in items:
            at = (id(source), key)
            seen[at] = _since.get(at) or time.time()
            found.append(_entry(kind, serial, detail, seen[at]))
    _since.clear()
    _since.update(seen)
    return sorted(found, key=lambda entry: (entry["since"], entry["kind"], entry["detail"]))


_event_listeners: list = []


def on_event(call) -> None:
    """*call(event, **data)* for what is told as it happens (a recording that
    runs, or is saved), not found at a look: on the window's thread."""
    _event_listeners.append(call)


def off_event(call) -> None:
    if call in _event_listeners:
        _event_listeners.remove(call)


def tell(event: str, /, **data) -> None:
    for call in list(_event_listeners):
        try:
            call(event, **data)
        except RuntimeError:  # (its object is gone)
            off_event(call)


def on_change(call) -> None:
    """*call* (from any thread) when the list may have changed."""
    _listeners.append(call)


def off_change(call) -> None:
    if call in _listeners:
        _listeners.remove(call)


def changed() -> None:
    for call in list(_listeners):
        try:
            call()
        except RuntimeError:  # (its object is gone)
            off_change(call)

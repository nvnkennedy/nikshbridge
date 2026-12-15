"""What a part's pages tell a host program beside the window's own cards: an event's name and its facts.

A part says it with :func:`tell` (the ADB pages: a toast, the progress of a copy, a recording that starts or ends); whoever hosts the
window listens. Keys a part gives for a toast or a progress come back to it through :func:`press`."""

from __future__ import annotations

_listeners: list = []
_pressers: dict = {}                 # "adb" -> call(key, action) -> whether there was such a button


def listen(call) -> None:
    """*call(event, facts)*, on the window's thread."""
    _listeners.append(call)


def forget(call) -> None:
    if call in _listeners:
        _listeners.remove(call)


def tell(event: str, facts: dict) -> None:
    for call in list(_listeners):
        try:
            call(event, dict(facts))
        except RuntimeError:                 # (its widget is gone)
            forget(call)


def presses(part: str, call) -> None:
    _pressers[part] = call


def press(key, action: str) -> bool:
    """A button of a toast, or ``"cancel"`` of a progress, by the key its event had ("adb-p13")."""
    part, dash, own = str(key).partition("-")
    call = _pressers.get(part)
    return bool(dash and call is not None and call(own, action))

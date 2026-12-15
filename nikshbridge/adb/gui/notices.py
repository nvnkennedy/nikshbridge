"""What a host program is told of NikShBridge's toasts and progress, so that it
can show them itself.

Every toast and every piece of work that shows a progress goes out as a
``toast`` or ``progress`` event of the control API (EMBEDDING.md, "Toasts and
progress").  A host that leaves out the part ``toasts`` shows them in its own
window: NikShBridge then draws none.  What a toast's button does is kept here
until the host asks for it (:func:`action`).
"""
from __future__ import annotations

import itertools
import time
from collections import OrderedDict

from . import busy

PROGRESS_EVERY_S = 0.25  # a running piece of work is told of at most this often
_KEEP = 60  # toasts whose buttons can still be pressed

_numbers = itertools.count(1)
_pressable: "OrderedDict[object, dict]" = OrderedDict()  # toast or work -> its buttons


def left_out(host) -> bool:
    """Whether a host program shows *host*'s toasts itself (set_ui_parts)."""
    return bool(getattr(host, "_toasts_left_out", False))


def toast(host, kind: str, text: str, detail: str = "", *, path: str = "", actions=()) -> bool:
    """Tell of a toast; True when NikShBridge draws it itself.

    *actions* are ``(key, words, call)``: the toast's buttons."""
    shown = not left_out(host)
    number = f"t{next(_numbers)}"
    actions = [(key, words, call) for key, words, call in actions if words and callable(call)]
    _pressable[number] = {key: call for key, _words, call in actions}
    while len(_pressable) > _KEEP:
        oldest = next((key for key in _pressable if key.startswith("t")), None)
        if oldest is None:
            break
        del _pressable[oldest]
    kind = "warn" if kind == "warning" else kind
    busy.tell("toast", toast=number, kind=kind, text=text, detail=detail, path=path or None,
              actions=[{"id": key, "text": words} for key, words, _call in actions], shown=shown)
    return shown


def action(which, key: str):
    """The button *key* of a toast, or ``cancel`` of a piece of work, as a
    call; None when there is none (any more)."""
    try:
        return _pressable.get(which, {}).get(key)
    except TypeError:  # (not a number or a name)
        return None


class Work:
    """One piece of work with a progress: ``running`` from its start on, then
    exactly one end."""

    def __init__(self, *, cancel=None, **facts):
        self.work, self.facts = f"p{next(_numbers)}", facts
        self._cancel, self._told_at, self._open = cancel, 0.0, False
        self._clock = time.monotonic

    def _tell(self, state: str, data: dict) -> None:
        self.facts.update(data)
        self._told_at = self._clock()
        busy.tell("progress", **{**self.facts, "progress": self.work, "state": state,
                                 "can_cancel": self._cancel is not None and self._open})

    def start(self, **data) -> None:
        self._open = True
        if self._cancel is not None:
            _pressable[self.work] = {"cancel": self._cancel}
        self._tell("running", data)

    def running(self, *, now: bool = False, **data) -> None:
        if self._open and (now or self._clock() - self._told_at >= PROGRESS_EVERY_S):
            self._tell("running", data)

    def end(self, state: str, **data) -> None:
        """*state*: ``done``, ``failed`` or ``cancelled``."""
        if not self._open:
            return
        self._open = False
        _pressable.pop(self.work, None)
        self._tell(state, data)

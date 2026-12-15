"""How this window stands, for :mod:`.window_ties`: a window of its own, or in another program's (:func:`inside`)."""

from __future__ import annotations

import logging


class _Stand:
    parent = None                # the host's window
    window_ties = True
    hosting = None               # "child" or "owned"


def inside(parent: int, hosting: str) -> None:
    """This process lives in the window *parent* of another program from now on."""
    _Stand.parent, _Stand.hosting = int(parent), hosting


def active():
    return _Stand


def hosting():
    return _Stand.hosting


def end_orphaned() -> None:
    """The host has gone while this program hangs: nobody sees a window of it, and nobody could close it. (On window_ties' thread.)"""
    logging.getLogger("nikshbridge.adb.gui").error("the host program has gone while NikShBridge did not answer: ending it")
    from ..proctree import end_this_process
    from . import scrcpy_watch
    try:
        from ..scrcpy import stop_all
        stop_all(timeout=15.0 if scrcpy_watch.recording() else 1.0)      # (a recording gets its time to write the file's end)
    finally:
        end_this_process(1)

"""How this window stands, for :mod:`.window_ties`: a window of its own."""

from __future__ import annotations


class _OwnWindow:
    parent = None
    window_ties = True


def active():
    return _OwnWindow


def hosting():
    return None


def end_orphaned() -> None:
    """(only inside another program's window)"""

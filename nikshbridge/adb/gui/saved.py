"""The saved sessions of type "adb" in the window's one list (sessions.json). No Qt: the commands use it, too."""

from __future__ import annotations

from ...gui.sessions import SessionStore


def store() -> SessionStore:
    return SessionStore()


def saved(kept: SessionStore = None) -> list:
    """The ADB sessions of *kept* (read now when not given), in the list's order."""
    return [s for s in (kept or store()).sessions if s.get("type") == "adb"]

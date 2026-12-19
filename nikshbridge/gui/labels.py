"""The parts of a session's name that a host gives with an open request: the
console (``console``), how it is reached (``link``), the project (``project``)
and the unit (``hu``). They show on the hover of the session's tab and name a
saved log: ``project_console_link_YYYY-MM-DD_HHMM``. Pure Python."""
from __future__ import annotations

import re
import time
from typing import Optional

LABELS = ("console", "link", "project", "hu")
_NOT_IN_A_FILE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\s]+')


def of(session: dict) -> dict:
    """The parts *session* (a session's description) has."""
    return {key: session[key] for key in LABELS if session.get(key)}


def place(session: dict) -> str:
    """Where *session* goes: the host, or the serial port (and the machine it is on)."""
    if session.get("type") == "serial":
        device = session.get("device") or ""
        return f"{device} on {session.get('host')}" if session.get("via_ssh") else device
    return session.get("host") or ""


def hover(session: dict, opened: str = "") -> str:
    """The tab's hover: the unit, where it goes, when it opened."""
    parts = [session.get("hu") or "", place(session), f"opened {opened}" if opened else ""]
    return " · ".join(part for part in parts if part)


def save_name(session: dict, now: Optional[float] = None) -> Optional[str]:
    """The name a saved log is offered under, or None without any of project,
    console and link: those, then the date and time of saving."""
    parts = [_NOT_IN_A_FILE_NAME.sub("-", str(session.get(key) or "")).strip("-.")
             for key in ("project", "console", "link")]
    parts = [part for part in parts if part]
    if not parts:
        return None
    stamp = time.strftime("%Y-%m-%d_%H%M", time.localtime(now))
    return "_".join(parts + [stamp])

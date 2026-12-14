"""How a line of the log is read: its level, its words, its tag. (The log itself is the window's, gui/log_panel.py.)"""

from __future__ import annotations

import re

_TAG = re.compile(r"^\s*\[(DEBUG|INFO|OK|SUCCESS|WARNING|WARN|STDERR|CRITICAL|FATAL|ERROR|CANCELLED|CANCELED)\]\s*", re.IGNORECASE)
_LEVELS = {"DEBUG": "DEBUG", "WARNING": "WARNING", "WARN": "WARNING", "STDERR": "WARNING", "CRITICAL": "ERROR", "FATAL": "ERROR", "ERROR": "ERROR"}


def classify(text: str) -> tuple:
    """``(level, message, tag)``; the tag is None for a line without one."""
    found = _TAG.match(text)
    if found is None:
        return ("DEBUG" if text.lstrip().startswith(("$ ", "-> ")) else "INFO"), text, None
    tag, message = found.group(1).upper(), text[found.end():]
    if tag in ("CANCELLED", "CANCELED") and message.strip():
        message = f"Cancelled: {message}"
    return _LEVELS.get(tag, "INFO"), message, tag

"""What makes a quick command one (:mod:`.quick_commands`)."""

from __future__ import annotations

import unicodedata


def quick_command_problem(row: dict):
    """Why *row* (``name``, ``command``) is no quick command, or None.  A command
    of several lines is not joined to one: that would be another command."""
    name, command = str(row.get("name") or ""), str(row.get("command") or "")
    if not command.strip():
        return "command is empty"
    for key, text in (("command", command), ("name", name)):
        if len(text.splitlines()) > 1 or text != text.rstrip("\r\n\u2028\u2029\x85\x0b\x0c"):
            return f"{key} must be one line"
        if any(unicodedata.category(char) == "Cc" for char in text):
            return f"{key} has a control character (a tab, Esc, Ctrl+C)"
    return None

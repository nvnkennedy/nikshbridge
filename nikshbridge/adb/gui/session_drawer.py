"""The event that says a widget around the device's screen moved or covers another part of it."""

from __future__ import annotations

from PySide6.QtCore import QEvent

COVER_CHANGED = QEvent.Type(QEvent.registerEventType())

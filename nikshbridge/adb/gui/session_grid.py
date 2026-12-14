"""What the pages ask of the Pinned and the Split tab, where several sessions show side by side."""

from __future__ import annotations

from PySide6.QtCore import Qt


def _holder(widget):
    """``(the Pinned or Split tab, the session in it)`` around *widget*, or ``(None, session)``."""
    from ...gui.split_view import _Pane

    session = None
    parent = widget
    while parent is not None:
        if getattr(parent, "session_kind", None) and session is None:
            session = parent
        if getattr(parent, "is_pinned_tab", False) or getattr(parent, "is_split_tab", False):
            return parent, session
        if session is None and isinstance(parent, _Pane):
            session = parent.session
        parent = parent.parentWidget()
    return None, session


def frame_cell_of(widget) -> None:
    """A click on *widget* that Qt does not see (on scrcpy's window): its cell is the one in use."""
    tab, session = _holder(widget)
    forward = getattr(tab, "bring_forward", None)
    if session is not None and callable(forward):
        forward(session)


def take_keyboard(widget) -> None:
    """The keyboard to *widget* for something its page did by itself (a shell that came back): side by side with other
    sessions only where the user works, never out of the one they type in."""
    tab, session = _holder(widget)
    if tab is None or session is None or tab.current_session() is session:
        widget.setFocus(Qt.OtherFocusReason)

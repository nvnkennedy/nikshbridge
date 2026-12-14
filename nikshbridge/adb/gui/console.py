"""One text size for the Logs page and every terminal: the terminals' (:mod:`nikshbridge.gui.vt100`)."""

from __future__ import annotations

from ...gui import vt100
from ...gui.vt100 import follow_text_size  # noqa: F401 - the Logs page calls it


def show_text_size(size: int) -> None:
    """Every terminal and log at *size* points (no settings write)."""
    vt100._pump().set_size(int(size))

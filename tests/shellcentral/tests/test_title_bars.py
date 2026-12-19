"""Windows: the title bars of NikShBridge's own windows follow its theme; a
light title bar over a black dialog stood out (a host's test of 1.1.0)."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")


def test_a_window_in_front_takes_the_themes_title_bar(qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QWidget
    from shellcentral.gui import theme, title_bars
    told = []
    monkeypatch.setattr(title_bars, "set_dark", lambda handle, dark: told.append((handle, dark)))
    dialog, outer = QDialog(), QWidget()
    inner = QWidget(outer)
    for widget in (dialog, outer, inner):
        widget.winId()
    try:
        theme.set_active("dark")
        title_bars._window_in_front(dialog.windowHandle())
        theme.set_active("light")
        title_bars._window_in_front(dialog.windowHandle())
        title_bars._window_in_front(None)
        inner.setAttribute(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.WA_NativeWindow)
        if inner.windowHandle() is not None:
            title_bars._window_in_front(inner.windowHandle())   # inside another: none
        assert told == [(int(dialog.winId()), True), (int(dialog.winId()), False)]
    finally:
        theme.set_active(None)
        for widget in (dialog, outer):
            widget.deleteLater()


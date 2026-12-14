"""What NikShBridge and ADB Central share, held as data on both sides: text
sizes, themes, setting names and shortcuts. A change here is a change in both."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeySequence, QShortcut  # noqa: E402

TERMINAL_SIZE, SMALLEST, LARGEST = 11, 7, 28
BODY, SECOND_LINE, NOTHING_BELOW = 10.5, 9.5, 9.0
LABELS = {
    "theme": "Theme",
    "term_font": "Terminal font",
    "term_font_size": "Terminal font size",
    "save_format": "Save logs as",
    "make_shortcut_first_run": "Keep the Desktop and Start-menu shortcuts",
}
SHORTCUTS = {"Ctrl+N": "save", "Ctrl+T": "new", "Ctrl+Shift+T": "new", "Ctrl+W": "close",
             "Ctrl+Shift+W": "close", "Ctrl+Return": "open", "Ctrl+B": "sessions",
             "Ctrl+Shift+B": "sessions", "F11": "work area", "F1": "help",
             "Ctrl+Shift+C": "copy", "Ctrl+Shift+V": "paste"}


def test_text_sizes(qapp):
    import re
    from shellcentral.gui import settings, settings_api, theme, vt100
    field = settings_api._fields()["term_font_size"]
    assert settings.DEFAULTS["term_font_size"] == field["default"] == TERMINAL_SIZE
    assert (field["min"], field["max"]) == (SMALLEST, LARGEST)
    assert (vt100.MIN_FONT_SIZE, vt100.MAX_FONT_SIZE) == (SMALLEST, LARGEST)
    assert theme.UI_FONT_POINTS == BODY
    for name in theme.THEME_NAMES:
        sizes = {float(x) for x in re.findall(r"font-size: ?([0-9.]+)pt", theme.stylesheet(name))}
        assert {BODY, SECOND_LINE} <= sizes and min(sizes) >= NOTHING_BELOW


def test_two_themes_and_older_names_open_as_one_of_them():
    from shellcentral.gui import theme
    assert theme.THEME_LABELS == {"dark": "Black", "light": "White"}
    assert theme.THEMES["dark"]["win"] == "#000000" and theme.THEMES["light"]["win"] == "#ffffff"
    assert theme.resolve_name("dracula") == "dark" and theme.resolve_name("paper") == "light"


def test_the_same_setting_has_the_same_name():
    from shellcentral.gui import settings_api
    fields = settings_api._fields()
    assert {key: fields[key]["label"] for key in LABELS} == LABELS


def test_the_same_keys(qapp):
    from shellcentral.gui.main_window import MainWindow
    window = MainWindow()
    try:
        keys = {s.key().toString(QKeySequence.PortableText) for s in window.findChildren(QShortcut)}
        for entry in window.menuBar().actions():
            for action in entry.menu().actions():
                keys |= {k.toString(QKeySequence.PortableText) for k in action.shortcuts()}
        assert not set(SHORTCUTS) - keys
    finally:
        window.shut_down()
        window.deleteLater()


def test_shift_r_reconnects_a_closed_terminal(qapp):
    from PySide6.QtTest import QTest
    from shellcentral.gui.vt100 import Vt100Terminal
    asked = []
    term = Vt100Terminal(lambda data: None)
    try:
        term.on_reconnect = lambda: asked.append(True)
        term.reconnect_armed = True
        QTest.keyClick(term, Qt.Key_R, Qt.ShiftModifier)
        assert asked == [True]
    finally:
        term.cleanup()
        term.deleteLater()

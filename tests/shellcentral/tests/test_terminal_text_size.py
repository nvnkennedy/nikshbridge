"""The terminal's text size: 11 pt unless the user chose another one, the same
value wherever it is read."""

from __future__ import annotations

import json

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")


@pytest.fixture()
def settings(qapp, tmp_path, monkeypatch):
    """The settings module on a file of its own."""
    from shellcentral.gui import settings as module
    monkeypatch.setattr(module, "_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(module, "_cache", None)
    monkeypatch.setattr(module, "_unsaved", {})
    monkeypatch.setattr(module, "_run_only", {})
    yield module
    module._cache = None


def saved(settings, **values):
    with open(settings._FILE, "w", encoding="utf-8") as fh:
        json.dump(values, fh)
    settings._cache = None


def sizes(settings):
    """The size in the settings, the Settings dialog, a new terminal and the API."""
    from shellcentral.gui import settings_api
    from shellcentral.gui.settings_dialog import SettingsDialog
    from shellcentral.gui.vt100 import Vt100Terminal
    dialog = SettingsDialog()
    term = Vt100Terminal(lambda data: None)
    try:
        return (settings.get("term_font_size"), dialog.font_size.value(),
                term._font_size, settings_api.values()["term_font_size"])
    finally:
        term.cleanup()
        term.deleteLater()
        dialog.deleteLater()


def test_eleven_by_default_everywhere(settings):
    from shellcentral.gui import settings_api
    assert sizes(settings) == (11, 11, 11, 11)
    fields = [f for s in settings_api.schema()["sections"] for f in s["fields"]]
    assert next(f for f in fields if f["key"] == "term_font_size")["default"] == 11


def test_an_older_settings_file_without_a_chosen_size_gets_eleven(settings):
    """Only what the user changed is in the file: no size there is the default."""
    saved(settings, theme="light", default_baud=9600)
    assert sizes(settings) == (11, 11, 11, 11)


@pytest.mark.parametrize("size", [9, 10, 14])
def test_a_size_the_user_chose_stays(settings, size):
    saved(settings, term_font_size=size)
    assert sizes(settings) == (size,) * 4


def test_the_old_font_migration_keeps_a_chosen_size(settings, tmp_path, monkeypatch):
    from shellcentral.gui import app
    monkeypatch.setattr(app, "_FLAG_DIR", str(tmp_path / "flags"))
    saved(settings, term_font="Consolas", term_font_size=9)
    app._migrate_settings_once()
    assert settings.get("term_font") == "Cascadia Mono"
    assert settings.get("term_font_size") == 9


def test_a_size_that_is_no_number_falls_back_to_the_default(settings):
    """(a settings file edited by hand: the Settings dialog opens, too)"""
    saved(settings, term_font_size="big")
    assert sizes(settings)[1:3] == (11, 11)


# ------------------------------------------------ one size for every open terminal
@pytest.fixture()
def terminals(settings):
    from shellcentral.gui.vt100 import Vt100Terminal
    sent = []
    made = [Vt100Terminal(sent.append) for _ in range(2)]
    for term in made:
        term.sent = sent
        term.show()
    yield made
    for term in made:
        term.cleanup()
        term.deleteLater()


def press(term, key, mods, text=""):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    QApplication.sendEvent(term, QKeyEvent(QEvent.KeyPress, key, mods, text))


def wheel(term, steps):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication
    QApplication.sendEvent(term, QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120 * steps), Qt.NoButton,
        Qt.ControlModifier, Qt.NoScrollPhase, False))


def test_zooming_one_terminal_zooms_them_all_and_is_remembered(settings, terminals):
    wheel(terminals[0], 1)
    wheel(terminals[0], 1)
    assert [t._font_size for t in terminals] == [13, 13]
    qt_pump(1200)
    with open(settings._FILE, encoding="utf-8") as fh:
        assert json.load(fh)["term_font_size"] == 13


def test_ctrl_plus_minus_and_zero(settings, terminals):
    from PySide6.QtCore import Qt
    a, b = terminals
    press(a, Qt.Key_Plus, Qt.ControlModifier | Qt.ShiftModifier, "+")    # US keyboard
    press(a, Qt.Key_Equal, Qt.ControlModifier)
    press(b, Qt.Key_Plus, Qt.ControlModifier | Qt.KeypadModifier, "+")
    assert [a._font_size, b._font_size] == [14, 14]
    press(b, Qt.Key_Minus, Qt.ControlModifier)
    assert [a._font_size, b._font_size] == [13, 13]
    press(b, Qt.Key_0, Qt.ControlModifier)
    assert [a._font_size, b._font_size] == [11, 11]
    assert a.sent == []                                  # none of them went to the shell


def test_the_zoom_stays_within_what_settings_take(settings, terminals):
    for _ in range(40):
        wheel(terminals[0], 1)
    assert terminals[1]._font_size == 28
    for _ in range(40):
        wheel(terminals[0], -1)
    assert terminals[1]._font_size == 7


def test_a_size_set_in_settings_reaches_open_terminals(settings, terminals):
    from shellcentral.gui import settings_api
    assert settings_api.apply({"term_font_size": 15})["ok"]
    assert [t._font_size for t in terminals] == [15, 15]

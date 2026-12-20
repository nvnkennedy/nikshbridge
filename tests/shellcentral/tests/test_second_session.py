"""A saved session opened again while it is open: another session with a
numbered tab, or (a setting) its open tab brought to the front."""

from __future__ import annotations

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtTest import QTest  # noqa: E402


@pytest.fixture()
def win(qapp, ssh_server, monkeypatch):
    from shellcentral.gui import qtutil, settings
    from shellcentral.gui.main_window import MainWindow

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()

    window = Window()
    window.show()
    window.store.save({"name": "board", "type": "ssh", "host": "127.0.0.1",
                       "port": ssh_server.port, "user": "u", "ignore_hostkey": True},
                      password="good")
    yield window
    for page in list(window._all_sessions()):
        window._close_session_widget(page)
    window.store.delete("board")
    settings.save({"duplicate_session_action": "new"})
    assert qtutil.wait_for_teardowns(10)
    window.hide()
    window.deleteLater()
    qt_pump(50)


def titles(window):
    return [window.tabs.tabText(i).strip() for i in range(window.tabs.count())
            if window.tabs.widget(i) in window._all_sessions()]


def test_another_session_of_an_open_one_gets_a_numbered_tab(win):
    first = win.open_session_named("board")
    second = win.open_session_named("board")
    third = win.open_session_named("board")
    assert len({id(first), id(second), id(third)}) == 3
    assert titles(win) == ["board", "board (2)", "board (3)"]
    win._close_session_widget(second)
    win.open_session_named("board")       # a number is not given twice
    assert titles(win) == ["board", "board (3)", "board (4)"]
    for page in list(win._all_sessions()):
        win._close_session_widget(page)
    win.open_session_named("board")       # all closed: plain again
    assert titles(win) == ["board"]


def test_a_setting_brings_the_open_tab_to_the_front_instead(win):
    from shellcentral.gui import settings
    first = win.open_session_named("board")
    win.open_local_terminal()             # another tab in front
    settings.save({"duplicate_session_action": "switch"})
    again = win.open_session_named("board")
    assert again is first and win.tabs.currentWidget() is first
    assert titles(win).count("board") == 1 and len(win._all_sessions()) == 2


def test_the_setting_is_in_settings_and_the_schema():
    from shellcentral.gui import settings, settings_api
    assert settings.DEFAULTS["duplicate_session_action"] == "new"
    fields = {f["key"]: f for s in settings_api.schema()["sections"] for f in s["fields"]}
    assert [c["value"] for c in fields["duplicate_session_action"]["choices"]] == [
        "new", "terminal", "switch"]                 # (1.2.0: ADB Central's "Terminal only", a terminal in the open tab)



def test_the_sessions_panel_and_the_page_bar_show_the_number(win):
    """Both tabs of one saved session read "board" in the Sessions panel's Open
    rows and on the page bar; the tabs said "board" and "board (2)"."""
    first = win.open_session_named("board")
    second = win.open_session_named("board")
    rows = win._sessions_panel.session_list
    texts = [rows.item(i).text() for i in range(rows.count())]
    assert "board" in texts and "board (2)" in texts, texts
    assert second.page_bar.session_name() == "board (2)"
    assert first.page_bar.session_name() == "board"


def test_a_double_click_on_a_saved_session_opens_it_once(win, monkeypatch):
    """Both itemDoubleClicked and itemActivated opened it: the first rebuilt the
    list, the second came with the deleted row (an error box: 'NoneType' object
    has no attribute 'data'), or opened it a second time."""
    import sys
    from PySide6.QtCore import Qt
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: errors.append(exc))
    win.refresh_sessions()
    win.toggle_sidebar(True)
    rows = win._sessions_panel.session_list

    def saved_row():
        return next(rows.item(i) for i in range(rows.count())
                    if rows.item(i).data(Qt.UserRole) == "board")
    qt_pump(50)
    point = rows.visualItemRect(saved_row()).center()
    # a double-click as a mouse makes it: a click, then the double-click
    QTest.mouseClick(rows.viewport(), Qt.LeftButton, Qt.NoModifier, point)
    QTest.mouseDClick(rows.viewport(), Qt.LeftButton, Qt.NoModifier, point)
    qt_pump(100)
    assert len(win._all_sessions()) == 1 and errors == []
    win.toggle_sidebar(True)
    rows.setCurrentItem(saved_row())
    rows.setFocus()
    QTest.keyClick(rows, Qt.Key_Return)                  # Enter still opens one
    qt_pump(100)
    assert len(win._all_sessions()) == 2 and errors == []

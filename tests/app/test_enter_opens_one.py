"""Enter once opens one session (findings 17.12.: "when i open a session and press enter, it continuously opens 5 session").
After a row of the Sessions list opened something, the keyboard is in the new session, so the next Enter is the shell's; a key held
down (auto-repeat) or pressed again on the same row within 2 s opens nothing more. As Shell Central does it (its Monday fix)."""
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from nikshbridge.gui.main_window import MainWindow  # noqa: E402
from nikshbridge.gui.sessions_panel import ROLE_KIND  # noqa: E402


@pytest.fixture
def window(gui):
    made = MainWindow()
    made.resize(1280, 800)
    made.show()
    made.activateWindow()
    yield made
    made.shut_down()
    made.deleteLater()


def _spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def _sessions(window):
    return [window.tabs.widget(i) for i in range(window.tabs.count()) if getattr(window.tabs.widget(i), "session", None) is not None]


def _row(window, kind):
    lst = window.session_list
    for i in range(lst.count()):
        item = lst.item(i)
        if item.data(ROLE_KIND) == kind and not item.isHidden():
            return item
    pytest.skip(f"no {kind} row on this system")


def _enter_on(window, item, times, apart):
    """Enter on the row (it is selected and the list has the keyboard), then on what has the keyboard after it."""
    lst = window.session_list
    lst.setCurrentItem(item)
    lst.setFocus()
    QTest.keyClick(lst, Qt.Key_Return)
    _spin(apart)
    _enter_on_focus(times - 1, apart)


def test_enter_on_a_pc_shell_opens_one_and_the_keyboard_goes_into_it(window):
    item = _row(window, "shell")
    _enter_on(window, item, 1, 1.0)
    assert len(_sessions(window)) == 1
    page = _sessions(window)[0]
    assert page.isAncestorOf(QApplication.focusWidget()), f"the keyboard is in {QApplication.focusWidget()!r}"
    _enter_on_focus(4, 0.3)
    assert len(_sessions(window)) == 1, "Enter after the first opened more sessions"


def _enter_on_focus(times, apart):
    for _ in range(times):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
        _spin(apart)


def test_enter_held_down_on_a_row_opens_one(window):
    item = _row(window, "shell")
    lst = window.session_list
    lst.setCurrentItem(item)
    lst.setFocus()
    QTest.keyClick(lst, Qt.Key_Return)
    for _ in range(5):                   # (auto-repeat: the key is still down)
        target = QApplication.focusWidget() or lst
        QApplication.sendEvent(target, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r", True))
        _spin(0.05)
    _spin(1.0)
    assert len(_sessions(window)) == 1


def test_the_same_row_asked_again_within_two_seconds_opens_nothing_more(window):
    lst = window.session_list
    for _ in range(3):                   # (the list keeps the keyboard: a click on it, then Enter; the list is built anew meanwhile)
        lst.setCurrentItem(_row(window, "shell"))
        lst.setFocus()
        QTest.keyClick(lst, Qt.Key_Return)
        _spin(0.4)
    assert len(_sessions(window)) == 1
    _spin(2.2)
    lst.setCurrentItem(_row(window, "shell"))
    lst.setFocus()
    QTest.keyClick(lst, Qt.Key_Return)
    _spin(1.0)
    assert len(_sessions(window)) == 2   # (later: a second one, as asked)


def test_enter_on_a_saved_session_opens_one_and_the_next_enter_is_the_sessions(window):
    window.store.save({"name": "Console A", "type": "local"})
    window.refresh_sessions()
    lst = window.session_list
    item = next((lst.item(i) for i in range(lst.count()) if lst.item(i).data(ROLE_KIND) == "saved"
                 and lst.item(i).text().startswith("Console A")), None)
    assert item is not None
    _enter_on(window, item, 1, 1.0)
    assert len(_sessions(window)) == 1
    _enter_on_focus(4, 0.3)
    assert len(_sessions(window)) == 1, "Enter after the first opened more sessions"


def test_the_two_seconds_count_from_when_it_has_opened(window, monkeypatch):
    """Opening can hold the window for a while (a slow PC): an Enter pressed meanwhile is handled after it, more than 2 s after the
    first ask. It must not open a second one: the 2 s count from when the first has opened."""
    real = type(window).open_shell

    def slow(self, label, as_admin=False):
        time.sleep(2.5)                  # (the window is held, as by a slow start)
        return real(self, label, as_admin)
    monkeypatch.setattr(type(window), "open_shell", slow)
    lst = window.session_list
    lst.setCurrentItem(_row(window, "shell"))
    lst.setFocus()
    QTest.keyClick(lst, Qt.Key_Return)
    _spin(0.3)                           # (opens: 2.5 s)
    lst.setCurrentItem(_row(window, "shell"))
    lst.setFocus()
    QTest.keyClick(lst, Qt.Key_Return)   # (the Enter that waited)
    _spin(3.0)
    assert len(_sessions(window)) == 1

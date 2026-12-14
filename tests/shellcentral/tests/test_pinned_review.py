"""Pinned sessions beside what else goes on: a session that reconnects in the
background leaves the keyboard where it is, the Split tab stays in front while
pinned sessions move, and the status bar tells what is pinned as it is.

Headless (Qt offscreen); the SSH sessions connect to the loopback server."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from test_pinned_grid import locals_, two, wait_until, window  # noqa: E402,F401


# --------------------------------------------------------------------------- #
# the keyboard
# --------------------------------------------------------------------------- #
def _reconnect(session):
    old = session.handler
    session._manual_reconnect()
    assert wait_until(lambda: session.handler is not None and session.handler is not old
                      and not session._reconnecting)
    QApplication.processEvents()


@pytest.mark.parametrize("where", ["pinned", "split"])
@pytest.mark.parametrize("page", [0, 2])
def test_a_reconnect_in_the_background_leaves_the_keyboard(two, where, page):  # noqa: F811
    """What is typed goes on to the session it was typed in, not to the one
    beside it that has just reconnected."""
    win, pi, router = two
    win.activateWindow()
    assert wait_until(lambda: QApplication.activeWindow() is win, 3)
    if where == "pinned":
        win.toggle_pin(pi)
        win.toggle_pin(router)
        pi.inner.setCurrentIndex(page)
    else:
        win.add_to_split(pi, "Terminal")
        win.add_to_split(router, "Terminal")
    win.activate_session_widget(router)
    assert router.term.hasFocus()
    _reconnect(pi)
    assert router.term.hasFocus() and win._current_session_widget() is router
    # the one worked in has it again after its own reconnect
    _reconnect(router)
    assert router.term.hasFocus()
    # giving up leaves it too
    pi._reconnecting, pi._reconnect_until = True, 0
    pi._on_reconnect_fail("no route")
    assert router.term.hasFocus() and win._current_session_widget() is router


# --------------------------------------------------------------------------- #
# the Split tab in front
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("what", ["room", "setting", "close"])
def test_the_split_tab_stays_in_front(locals_, what):  # noqa: F811
    from shellcentral.gui import settings
    win, (a, b, c, d, _e) = locals_
    win.toggle_pin(a)
    win.toggle_pin(b)
    win.add_to_split(c, "Terminal")
    split = win.add_to_split(d, "Terminal")
    assert win.tabs.currentWidget() is split and d.term.hasFocus()
    heard = []
    win.current_page_changed.connect(heard.append)
    if what == "room":
        win.room = QSize(1000, 700)
        win._sync_pins()
        assert win._grid is None and win.tabs.currentWidget() is split
        win.room = QSize(1920, 1032)
        win._sync_pins()
    elif what == "setting":
        settings.save({"sessions_layout": "compact"})
        win.apply_sessions_layout()
        assert win._grid is None
    else:
        win._close_session_widget(b)
    assert win.tabs.currentWidget() is split and d.term.hasFocus()
    assert heard == [] and win._current_session_widget() is d


# --------------------------------------------------------------------------- #
# the status bar
# --------------------------------------------------------------------------- #
def test_the_status_bar_counts_what_is_pinned(locals_):  # noqa: F811
    win, sessions = locals_
    said = win.statusBar().currentMessage
    for session in sessions[:3]:
        win.toggle_pin(session)
    assert said().startswith("3 sessions pinned")
    win._close_session_widget(sessions[0])
    assert said().startswith("2 sessions pinned")
    win.room = QSize(1000, 700)
    win._sync_pins()                     # tabs: nothing to say
    assert "pinned" not in said()
    win.room = QSize(1920, 1032)
    win._sync_pins()
    assert said().startswith("2 sessions pinned")
    win.toggle_pin(sessions[1])
    win.toggle_pin(sessions[2])
    assert "pinned" not in said()
    # another message is left alone
    win.toggle_pin(sessions[1])
    win.statusBar().showMessage("Connecting…")
    win._close_session_widget(sessions[1])
    assert said() == "Connecting…"


def test_a_damaged_setting_is_auto(window):  # noqa: F811
    from shellcentral.gui import settings
    settings.save({"sessions_layout": ["pinned"]})
    assert window._sessions_layout() == "auto"


def test_opening_a_local_terminal_shows_no_window_of_its_own(window, qapp):  # noqa: F811
    """The choice of shells was shown before it was in its row: for a moment a
    window of its own, which took the keyboard from the window."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QWidget
    shown = []

    class Watch(QObject):
        def eventFilter(self, what, event):
            if event.type() == QEvent.Show and isinstance(what, QWidget) and what.isWindow():
                shown.append(what.objectName() or type(what).__name__)
            return False

    watch = Watch()
    qapp.installEventFilter(watch)
    try:
        window.open_local_terminal()
        qapp.processEvents()
    finally:
        qapp.removeEventFilter(watch)
    assert shown == []


def test_closing_a_tab_before_the_one_in_front_says_nothing(locals_):  # noqa: F811
    win, (a, b, c, *_rest) = locals_
    win.tabs.setCurrentWidget(c)
    heard = []
    win.current_page_changed.connect(heard.append)
    win._close_session_widget(a)
    assert heard == [] and win._current_session_widget() is c
    win._close_session_widget(c)
    assert len(heard) == 1 and heard[0] is win._current_session_widget()

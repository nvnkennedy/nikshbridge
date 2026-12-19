"""Pinned sessions: side by side in the Pinned tab (two in a row, three and
four in two rows), or tabs where there is no room. The sessions' own widgets
move: nothing is opened again, nothing that came in is lost, and closing,
reconnecting, the Split tab and a host program work as with tabs.

Headless (Qt offscreen); the SSH sessions connect to the loopback server
(sshserver.py), so no network is used."""

from __future__ import annotations

import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QEvent, QRect, QSize, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QWidget  # noqa: E402

from shellcentral.gui import split_view as sv  # noqa: E402


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


@pytest.fixture()
def window(qapp):
    from shellcentral.gui import qtutil, settings
    from shellcentral.gui.main_window import MainWindow

    class Window(MainWindow):
        room = QSize(1920, 1032)

        def _room(self):
            return self.room

        def closeEvent(self, event):
            event.accept()

    settings.save({"sessions_layout": "auto"})
    win = Window()
    win._ROOM_SETTLE_MS = 40
    win._room_timer.setInterval(40)
    win.resize(1500, 860)
    win.show()
    win.activateWindow()
    qapp.processEvents()
    yield win
    win.shut_down()
    win.hide()
    win.deleteLater()
    qtutil.wait_for_teardowns(10)
    settings.save({"sessions_layout": "auto"})
    qt_pump(50)


def _ssh(window, server, name):
    page = window.open_session_config(
        {"name": name, "type": "ssh", "host": "127.0.0.1", "port": server.port,
         "user": "u", "ignore_hostkey": True}, "good", "")
    assert wait_until(lambda: type(page.sftp_page).__name__ == "FileBrowser")
    return page


@pytest.fixture()
def two(ssh_server, window):
    return window, _ssh(window, ssh_server, "pi"), _ssh(window, ssh_server, "router")


@pytest.fixture()
def locals_(window):
    """The window with five local terminals (no connection needed)."""
    sessions = [window.open_local_terminal() for _ in range(5)]
    qt_pump(30)                      # (offscreen gives the focus away once at the start)
    window.activateWindow()
    assert wait_until(lambda: QApplication.activeWindow() is window, 3)
    return window, sessions


def _visible_tabs(window):
    bar = window.tabs.tabBar()
    return [window.tabs.tabText(i) for i in range(window.tabs.count()) if bar.isTabVisible(i)]


def _text(session):
    return "\n".join(line.rstrip() for line in session.term.screen.display)


# --------------------------------------------------------------------------- #
# pinning and unpinning
# --------------------------------------------------------------------------- #
def test_pinned_sessions_are_side_by_side_in_one_tab(two):
    window, pi, router = two
    handler, reader = pi.handler, pi.reader
    assert window.toggle_pin(pi) is True and window.is_pinned(pi) and not window.is_pinned(router)
    assert _visible_tabs(window) == ["Pinned (1)", "router"]
    window.toggle_pin(router)
    assert _visible_tabs(window) == ["Pinned (2)"]
    grid = window._grid
    assert window.tabs.currentWidget() is grid and grid.sessions() == [pi, router]
    root = grid._root
    assert root.orientation() == Qt.Horizontal and root.count() == 2
    QApplication.processEvents()
    a, b = grid.cell(pi), grid.cell(router)
    assert abs(a.width() - b.width()) <= 2 and pi.term.isVisible() and router.term.isVisible()
    # the sessions themselves: listed, counted, the same connection and worker
    assert window._all_sessions() == [pi, router] and "2 sessions" in window._summary.text()
    assert pi.handler is handler and pi.reader is reader and pi.page_bar.isHidden()
    # the cell says what it is
    assert a.name.text() == "pi" and a.address.text().startswith("u@127.0.0.1:")
    assert a.dot.state == "ok"
    # unpinned: a tab of its own again, in its place, as it was
    window.toggle_pin(pi)
    assert _visible_tabs(window) == ["Pinned (1)", "pi"]
    assert window.tabs.currentWidget() is grid            # the others stay in front
    assert not pi.page_bar.isHidden() and not pi.toolbar.isHidden()
    window.toggle_pin(router)                             # the last one: the tab goes
    assert window._grid is None and _visible_tabs(window) == ["pi", "router"]
    assert window.tabs.currentWidget() is router and router.term.isVisible()


def test_three_and_four_are_in_two_rows_and_a_fifth_is_refused(locals_, monkeypatch):
    window, sessions = locals_
    for session in sessions[:3]:
        window.toggle_pin(session)
    root = window._grid._root
    assert root.orientation() == Qt.Vertical
    assert [root.widget(i).count() for i in range(root.count())] == [2, 1]
    assert window.can_pin(sessions[3])
    window.toggle_pin(sessions[3])
    root = window._grid._root
    assert [root.widget(i).count() for i in range(root.count())] == [2, 2]
    QApplication.processEvents()
    widths = [window._grid.cell(s).width() for s in sessions[:4]]
    heights = [window._grid.cell(s).height() for s in sessions[:4]]
    assert max(widths) - min(widths) <= 2 and max(heights) - min(heights) <= 2
    said = []
    monkeypatch.setattr(window, "notify", lambda text, *a, **k: said.append(text))
    assert not window.can_pin(sessions[4])
    assert window.toggle_pin(sessions[4]) is False and not window.is_pinned(sessions[4])
    assert "holds 4 sessions" in said[0] and "Unpin" in said[0]
    assert window.can_pin(sessions[0])                    # (to unpin it)


def test_only_open_sessions_can_be_pinned(window):
    window.open_local_terminal()
    window.open_home()
    start = window._start_tab
    assert not window.can_pin(start) and window.toggle_pin(start) is False
    assert not window.can_pin(None) and window.toggle_pin(None) is False


def test_the_cells_icons_open_the_sessions_pages(two):
    window, pi, router = two
    window.toggle_pin(pi)
    cell = window._grid.cell(pi)
    assert [b.toolTip() for b in cell.page_buttons] == ["Terminal", "Files", "Logs"]
    assert [b.isChecked() for b in cell.page_buttons] == [True, False, False]
    names = {b.accessibleName() for _o, b in cell.actions.pairs}
    assert {"Ctrl-C", "Paste", "Clear"} <= names and pi.toolbar.isHidden()
    cell.page_buttons[2].click()
    assert pi.inner.currentWidget() is pi.logs_tab and pi.logs_tab.isVisible()
    assert [b.isChecked() for b in cell.page_buttons] == [False, False, True]
    assert cell.actions is None and not pi.toolbar.isHidden()      # (over its page again)
    cell.page_buttons[2].click()                          # the open one stays marked
    assert cell.page_buttons[2].isChecked()
    # another file page comes with its icon, and goes with it
    browser = pi.add_files_tab()
    assert [b.toolTip() for b in cell.page_buttons] == [
        "Terminal", "Files", "Files 2", "Logs"]
    assert cell.page_buttons[2].isChecked()
    pi.close_files_tab(browser, ask=False)
    assert len(cell.page_buttons) == 3
    # View › Logs finds it in its cell
    pi.inner.setCurrentIndex(0)
    window.tabs.setCurrentWidget(router)
    window.activate_session_widget(pi)
    window._show_inner("Logs")
    assert window.tabs.currentWidget() is window._grid and cell.page_buttons[2].isChecked()


def test_maximise_and_back(locals_):
    window, sessions = locals_
    a, b, c, d = sessions[:4]
    for session in (a, b, c, d):
        window.toggle_pin(session)
    grid = window._grid
    QApplication.processEvents()
    small = grid.cell(c).size()
    grid.cell(c).max_button.click()
    QApplication.processEvents()
    assert grid.maximised() is c and [grid.cell(s).isVisible() for s in (a, b, c, d)] == [
        False, False, True, False]
    assert grid.cell(c).width() > 1.9 * small.width()
    assert grid.cell(c).height() > 1.9 * small.height()
    # another one brought forward fills the grid instead
    window.activate_session_widget(a)
    assert grid.maximised() is a and grid.cell(a).isVisible() and not grid.cell(c).isVisible()
    QApplication.processEvents()
    QTest.mouseDClick(grid.cell(a).name, Qt.LeftButton)     # and back: its header, twice
    QApplication.processEvents()
    assert grid.maximised() is None and all(grid.cell(s).isVisible() for s in (a, b, c, d))
    assert grid.cell(c).size() == small
    assert window._current_session_widget() is a
    # a session that fills the grid and closes leaves the others to see
    grid.toggle_maximised(b)
    window._close_session_widget(b)
    assert grid.maximised() is None and grid.sessions() == [a, c, d]


def test_narrow_cells_keep_their_buttons(two):
    """A small window set to Pinned: names give way, no button is cut off."""
    window, pi, router = two
    window.resize(900, 620)
    for session in (pi, router):
        window.toggle_pin(session)
        window.toggle_pin(window.open_local_terminal())
    window.rename_page(pi, "a session with a name far too long for half of a small window")
    qt_pump(100)
    for session in window._grid.sessions():
        cell = window._grid.cell(session)
        left = 0
        for button in cell.page_buttons + [b for _o, b in cell.actions.pairs if b.isVisible()] \
                + [cell.more]:
            at = button.mapTo(cell, button.rect().topLeft()).x()
            assert at >= left, button.toolTip()
            left = at + button.width()
        assert left <= cell.width()
        for button in (cell.max_button, cell.pin_button):
            assert cell.rect().contains(button.mapTo(cell, button.rect().bottomRight()))


def test_a_cells_buttons_by_keyboard(locals_):
    window, (a, b, *_rest) = locals_
    for session in (a, b):
        window.toggle_pin(session)
    assert wait_until(lambda: window._grid is not None)
    cell = window._grid.cell(a)
    for button in (cell.max_button, cell.pin_button, cell.more):
        assert button.focusPolicy() == Qt.TabFocus, button.toolTip()
    cell.max_button.setFocus(Qt.TabFocusReason)
    QTest.keyClick(cell.max_button, Qt.Key_Space)
    assert window._grid._maximised is a
    window._grid.toggle_maximised(a)


# --------------------------------------------------------------------------- #
# the cell in use
# --------------------------------------------------------------------------- #
def test_the_cell_in_use_is_the_current_session(locals_):
    window, (a, b, c, *_rest) = locals_
    heard = []
    for session in (a, b, c):
        window.toggle_pin(session)
    grid = window._grid
    window.current_page_changed.connect(heard.append)
    assert grid.cell(c).active and window._current_session_widget() is c
    a.term.setFocus()
    QApplication.processEvents()
    assert grid.cell(a).active and not grid.cell(c).active and heard == [a]
    assert window._current_session_widget() is a and window._current_term() is a.term
    QTest.mouseClick(grid.cell(b).name, Qt.LeftButton)
    assert heard == [a, b]
    assert b.term.hasFocus()
    # the keyboard elsewhere (Quick connect): the cell stays the one in use
    window.quick.setFocus()
    QApplication.processEvents()
    assert window._current_session_widget() is b and grid.cell(b).active
    # away and back: terminals that take the keyboard as they show do not change it
    window.tabs.setCurrentWidget(_rest[0])
    window.tabs.setCurrentWidget(grid)
    QApplication.processEvents()
    assert window._current_session_widget() is b and b.term.hasFocus()
    assert heard == [a, b, _rest[0], b]


@pytest.mark.parametrize("tab", ["pinned", "split"])
def test_rearranging_shows_no_window_of_its_own(locals_, qapp, tab):
    """Panes put in one after the other: the arrangement replaced at once was
    shown by Qt later, as a window of its own, which took the keyboard."""
    window, sessions = locals_
    before = set(qapp.topLevelWidgets())     # (what other tests left)
    for session in sessions[:3]:
        if tab == "pinned":
            window.toggle_pin(session)
        else:
            window.add_to_split(session, "Terminal")
    assert QApplication.activeWindow() is window
    seen = []
    for _ in range(5):
        qapp.processEvents()
        seen += [w for w in qapp.topLevelWidgets() if w.isVisible() and w not in before]
    assert seen == [] and QApplication.activeWindow() is window


def test_the_menus_pin_and_unpin(two, monkeypatch):
    import PySide6.QtWidgets as widgets
    window, pi, router = two
    shown = []

    class Menu(QMenu):
        def exec(self, *_a):
            shown.append({a.text(): a for a in self.actions() if a.text()})

    monkeypatch.setattr(widgets, "QMenu", Menu)
    window._tab_menu(None, window.tabs.indexOf(pi))
    shown[-1]["Pin"].trigger()
    assert window.is_pinned(pi)
    window._page_more_menu(router, None)
    shown[-1]["Pin"].trigger()
    assert window.is_pinned(router)
    more = window._grid.cell(pi).more.menu()
    more.aboutToShow.emit()
    acts = {a.text(): a for a in more.actions()}
    assert {"dmesg", "Reconnect", "Unpin", "Close this session"} <= set(acts)
    acts["Unpin"].trigger()
    assert not window.is_pinned(pi)
    window._tab_menu(None, window.tabs.indexOf(window._grid))
    shown[-1]["Unpin all (sessions back to their tabs)"].trigger()
    assert window._grid is None and window._all_sessions() == [pi, router]


def test_the_strips_pin_button_pins_and_unpins(window):
    """Clicked with the mouse: the page moves while its button is being clicked."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    for turn in range(3):
        session = window.open_local_terminal()
        bar = session.page_bar
        assert bar.pin_state() == (True, False)
        assert wait_until(bar.pin_button.isVisible, 3)
        QTest.mouseClick(bar.pin_button, Qt.LeftButton)
        assert window.is_pinned(session) and bar.pin_state() == (True, True)
        qt_pump(30)
        window.toggle_pin(session)
        assert bar.pin_state() == (True, False)
        qt_pump(30)
        assert window.tabs.indexOf(session) >= 0


# --------------------------------------------------------------------------- #
# room, setting
# --------------------------------------------------------------------------- #
def test_without_room_pins_are_tabs_and_remembered(two, monkeypatch):
    window, pi, router = two
    said = []
    monkeypatch.setattr(window, "notify", lambda text, *a, **k: said.append(text))
    window.room = QSize(1366, 728)
    window.toggle_pin(pi)
    assert window.is_pinned(pi) and window._grid is None and "1600 × 900" in said[0]
    assert "Pinned" in window.tabs.tabToolTip(window.tabs.indexOf(pi))
    window.toggle_pin(router)
    window.tabs.setCurrentWidget(pi)
    heard = []
    window.current_page_changed.connect(heard.append)
    window.room = QSize(1600, 900)
    window._room_may_have_changed()
    assert window._grid is None                            # not before it settled
    assert wait_until(lambda: window._grid is not None, 3)
    assert window._grid.sessions() == [pi, router]
    assert window._current_session_widget() is pi and heard == []     # the same one in front
    window.room = QSize(1366, 728)
    window._room_may_have_changed()
    assert wait_until(lambda: window._grid is None, 3)
    assert _visible_tabs(window) == ["pi", "router"] and window.tabs.currentWidget() is pi
    assert window.is_pinned(pi) and window.is_pinned(router) and heard == []
    assert not pi.page_bar.isHidden() and pi.term.isVisible() and not router.term.isVisible()


def test_around_the_limit_it_does_not_flip(locals_):
    window, sessions = locals_
    window.toggle_pin(sessions[0])
    changes = []
    real = window._sync_pins

    def sync(*a, **k):
        before = window._grid
        real(*a, **k)
        if window._grid is not before:
            changes.append(window._grid)

    window._room_timer.timeout.disconnect()
    window._room_timer.timeout.connect(sync)
    for width in (1590, 1605, 1580, 1600, 1560, 1601) * 3:
        window.room = QSize(width, 900)
        window._room_may_have_changed()
        qt_pump(60)                                    # (settled each time)
    assert changes == [] and window._grid is not None
    window.room = QSize(1600 - 49, 900)
    window._room_may_have_changed()
    assert wait_until(lambda: changes == [None], 3)
    window.room = QSize(1599, 900)                         # and back only at the limit
    window._room_may_have_changed()
    qt_pump(80)
    assert window._grid is None


def test_a_burst_of_changes_is_one_look(locals_):
    window, sessions = locals_
    window.toggle_pin(sessions[0])
    window._room_timer.setInterval(250)
    looks = []
    window._room_timer.timeout.connect(lambda: looks.append(1))
    for _ in range(10):
        window._room_may_have_changed()
        qt_pump(5)
    assert wait_until(lambda: looks, 3)
    qt_pump(300)
    assert looks == [1]


def test_the_windows_screen_is_listened_to(window, qapp):
    """QWindow.screenChanged, and the screen's own changes (resolution, scaling,
    the task bar), start the settling; the real measure is the screen's."""
    from shellcentral.gui.main_window import MainWindow
    session = window.open_local_terminal()
    window.toggle_pin(session)
    handle, screen = window.windowHandle(), window.screen()
    assert MainWindow._room(window) == screen.availableGeometry().size()
    for emit in (lambda: handle.screenChanged.emit(screen),
                 lambda: screen.availableGeometryChanged.emit(QRect(0, 0, 10, 10)),
                 lambda: screen.geometryChanged.emit(QRect(0, 0, 10, 10)),
                 lambda: screen.logicalDotsPerInchChanged.emit(120.0)):
        window._room_timer.stop()
        emit()
        assert window._room_timer.isActive()
    assert MainWindow._ROOM_SETTLE_MS == 300
    window.toggle_pin(session)
    window._room_timer.stop()
    handle.screenChanged.emit(screen)
    assert not window._room_timer.isActive()               # nothing pinned: nothing to do


def test_the_setting_decides(locals_):
    from shellcentral.gui import settings, settings_api
    window, sessions = locals_
    for session in sessions[:2]:
        window.toggle_pin(session)
    field = settings_api._fields()["sessions_layout"]
    assert field["label"] == "Sessions" and field["default"] == "auto" and field["scope"] == "user"
    assert [c["value"] for c in field["choices"]] == ["auto", "compact", "pinned"]
    assert settings_api.apply({"sessions_layout": "compact"}, window=window)["ok"]
    assert window._grid is None and window.is_pinned(sessions[0])
    window.room = QSize(800, 600)
    assert settings_api.apply({"sessions_layout": "pinned"}, window=window)["ok"]
    assert window._grid is not None and window._grid.sessions() == sessions[:2]
    assert settings_api.apply({"sessions_layout": "auto"}, window=window)["ok"]
    assert window._grid is None
    assert "sessions_layout" in settings_api.apply({"sessions_layout": "grid"})["errors"]
    settings.save({"sessions_layout": "nonsense"})         # an edited file: as Auto
    assert window._sessions_layout() == "auto"


def test_the_settings_dialog_has_it(window, monkeypatch):
    from shellcentral.gui import settings
    from shellcentral.gui.settings_dialog import SettingsDialog
    window.toggle_pin(window.open_local_terminal())

    def choose(dialog):
        assert dialog.sessions_layout.currentData() == "auto"
        dialog.sessions_layout.setCurrentIndex(dialog.sessions_layout.findData("compact"))
        return SettingsDialog.Accepted

    monkeypatch.setattr(SettingsDialog, "exec", choose)
    window.show_settings()
    assert settings.get("sessions_layout") == "compact" and window._grid is None


def test_the_command_line_sets_it(capsys):
    from shellcentral import cli
    from shellcentral.gui import settings
    assert cli.main(["settings", "set", "sessions_layout", "pinned"]) == 0
    assert "sessions_layout = pinned" in capsys.readouterr().out
    assert cli.main(["settings", "set", "sessions_layout", "auto"]) == 0
    assert settings.refresh()["sessions_layout"] == "auto"


# --------------------------------------------------------------------------- #
# nothing is lost on the way
# --------------------------------------------------------------------------- #
def test_output_goes_on_while_sessions_move(two):
    window, pi, router = two
    handler = pi.handler
    for turn in range(6):
        pi.term.feed(f"line-{turn}\r\n".encode())
        window.toggle_pin(pi)
        pi.term.feed(f"moved-{turn}\r\n".encode())
        if turn == 2:
            window.toggle_pin(router)
    qt_pump(100)
    text = _text(pi)
    for turn in range(6):
        assert f"line-{turn}" in text and f"moved-{turn}" in text
    assert pi.handler is handler and handler.is_connected
    assert pi.reader.isRunning() and router.reader.isRunning()


def test_a_pinned_session_reconnects_in_its_cell(two):
    window, pi, router = two
    window.toggle_pin(pi)
    window.toggle_pin(router)
    cell = window._grid.cell(pi)
    cell.page_buttons[1].click()                           # its Files page is replaced
    old = pi.handler
    pi._manual_reconnect()
    assert wait_until(lambda: pi.handler is not None and pi.handler is not old
                      and type(pi.sftp_page).__name__ == "FileBrowser")
    assert wait_until(lambda: cell.dot.state == "ok")
    assert window._grid.cell(pi) is cell and len(cell.page_buttons) == 3
    assert cell.shown_page() is pi.inner.currentWidget()
    assert [b.isChecked() for b in cell.page_buttons].index(True) == pi.inner.currentIndex()


def test_closing_pinned_sessions(locals_):
    window, sessions = locals_
    a, b, c, d, e = sessions
    closed, heard = [], []
    window.session_closed.connect(closed.append)
    for session in (a, b, c):
        window.toggle_pin(session)
    window.current_page_changed.connect(heard.append)
    grid = window._grid
    grid.use(b)
    heard.clear()
    window._close_session_widget(b)
    assert closed == [b] and grid.sessions() == [a, c] and not window.is_pinned(b)
    assert window.tabs.currentWidget() is grid and heard == [c]
    # Close other tabs and the like leave the pinned ones; Close ALL does not
    window._close_others(window.tabs.indexOf(d))
    assert closed == [b, e] and window._all_sessions() == [a, c, d]
    window._close_side(window.tabs.indexOf(d), "left")
    assert window._all_sessions() == [a, c, d]
    # Ctrl+W on the Pinned tab: it closes, the sessions are tabs again
    window.tabs.setCurrentWidget(grid)
    window._close_current_tab()
    assert window._grid is None and window._all_sessions() == [a, c, d]
    assert not window.is_pinned(a) and closed == [b, e]
    window.toggle_pin(a)
    window.toggle_pin(c)
    window._close_session_widget(c)
    window._close_session_widget(a)                        # the last one: the tab goes too
    assert window._grid is None and len(_visible_tabs(window)) == 1
    assert window._current_session_widget() is d
    window.toggle_pin(d)
    window._close_all_tabs()
    assert window.tabs.count() == 0 and window._grid is None and window._pins == []


def test_a_rename_shows_in_the_cell(locals_):
    window, sessions = locals_
    window.toggle_pin(sessions[0])
    window.rename_page(sessions[0], "bench")
    assert window._grid.cell(sessions[0]).name.text() == "bench"
    assert window._grid.cell(sessions[0]).accessibleName() == "bench"


# --------------------------------------------------------------------------- #
# with the Split tab
# --------------------------------------------------------------------------- #
def test_split_and_pinned_together(two):
    window, pi, router = two
    local = window.open_local_terminal()
    window.add_to_split(pi, "Terminal")
    split = window.add_to_split(pi, "Logs")
    window.add_to_split(router, "Terminal")
    # pinned: its pages are in its cell, out of the split
    window.toggle_pin(pi)
    assert split.sessions() == [router] or window._split_tab() is None
    assert sv.lent_to(pi, "Terminal") is None and pi.term.isVisible()
    if window._split_tab() is not None:
        window._close_split_tab(window._split_tab())
    # one page of it into a split: the cell shows its stand-in, with a way there
    grid, cell = window._grid, window._grid.cell(pi)
    split = window.add_to_split(pi, "Terminal")
    window.add_to_split(router, "Terminal")
    assert isinstance(cell.shown_page(), sv.LentPage) and cell.actions is None
    assert split.pane(pi, "Terminal").actions.pairs        # its buttons are the pane's
    window.tabs.setCurrentWidget(grid)
    cell.shown_page().button.click()
    assert window.tabs.currentWidget() is split
    window._close_split_tab(split)                         # and back into the cell
    assert cell.shown_page() is pi.term_page and cell.actions is not None
    assert pi.toolbar.isHidden()
    # Split all: the sessions that are not side by side already
    window.toggle_split()
    assert window._split_tab().entries() == [(router, "Terminal"), (local, "Terminal")]
    window.toggle_split()
    for session in (router, local):
        window.toggle_pin(session)
    window.toggle_split()                                  # all of them are
    assert window._split_tab() is None and window.tabs.currentWidget() is grid
    # a one-page session's terminal, to the split and home
    split = window.add_to_split(local, "Terminal")
    assert isinstance(grid.cell(local).shown_page(), sv.LentPage)
    window._close_split_tab(split)
    assert grid.cell(local).shown_page() is local.term_page and local.toolbar.isHidden()
    window.toggle_pin(local)
    assert not local.toolbar.isHidden()


def test_a_pinned_session_with_a_page_in_the_split_closes_whole(two):
    window, pi, router = two
    window.toggle_pin(pi)
    window.add_to_split(pi, "Logs")
    window.add_to_split(router, "Terminal")
    window._close_session_widget(pi)
    assert window._all_sessions() == [router] and window._grid is None


# --------------------------------------------------------------------------- #
# in a host program
# --------------------------------------------------------------------------- #
@pytest.fixture()
def hosted(qapp):
    from shellcentral.gui import NikShBridgeWidget, qtutil
    host = QWidget()
    host.resize(1700, 1000)
    central = NikShBridgeWidget(host, theme="dark")
    central.setGeometry(0, 0, 1200, 800)
    host.show()
    central.main_window._room_timer.setInterval(40)
    yield host, central
    try:
        central.shutdown()
        host.deleteLater()
    except RuntimeError:                 # (the test deleted it)
        pass
    qtutil.wait_for_teardowns(10)
    qt_pump(30)


def test_the_hosts_slot_is_the_room(hosted):
    _host, central = hosted
    window = central.main_window
    a, b = central.open_local_terminal(), central.open_local_terminal()
    window.toggle_pin(a.widget)
    window.toggle_pin(b.widget)
    assert window._grid is None
    minimum = central.ui()["min_width"]
    heard = []
    central.current_session_changed.connect(heard.append)
    central.resize(1650, 950)
    assert wait_until(lambda: window._grid is not None, 3)
    assert central.current_session() is b and heard == []
    a.activate()
    assert central.current_session() is a and heard == [a] and window._grid.cell(a.widget).active
    assert central.sessions() == [a, b]
    assert central.ui()["min_width"] <= max(minimum, 760)
    b.activate()
    b.rename("second")
    assert window._grid.cell(b.widget).name.text() == "second"
    central.resize(1200, 800)
    assert wait_until(lambda: window._grid is None, 3)
    assert central.current_session() is b and heard == [a, b]
    assert central.apply_settings({"sessions_layout": "pinned"}, persist=False)["ok"]
    assert window._grid is not None
    b.close()
    assert b.state == "closed" and central.sessions() == [a] and central.current_session() is a
    from shellcentral.gui import settings
    settings.save({"sessions_layout": "auto"}, force=("sessions_layout",))


@pytest.mark.parametrize("end", ["shutdown", "delete", "delete host"])
def test_a_host_ends_it_while_pinned(hosted, ssh_server, end):
    from shellcentral.gui import qtutil
    host, central = hosted
    central.resize(1650, 950)
    sessions = [central.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                                    password="good", ignore_host_key=True),
                central.open_local_terminal()]
    assert wait_until(lambda: sessions[0].state == "connected")
    for session in sessions:
        central.main_window.toggle_pin(session.widget)
    assert central.main_window._grid is not None
    if end == "shutdown":
        central.shutdown()
        assert central.main_window._grid is None
    else:
        (central if end == "delete" else host).deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert [s.state for s in sessions] == ["closed", "closed"]
    assert qtutil.wait_for_teardowns(20)
    assert wait_until(lambda: not qtutil._PARKED)

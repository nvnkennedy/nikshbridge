"""Split view across sessions: pages of different open sessions (one host's
Terminal beside another host's SFTP) in a Split tab of their own. A page lives
in one place (a placeholder holds its place in its session), each pane has one
slim header with the page's buttons as icons, and everything goes back when
the Split tab or a session closes.

Headless (Qt offscreen); the SSH sessions connect to the loopback server
(sshserver.py), so no network is used."""

from __future__ import annotations

import socket
import time

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLabel, QMenu, QPushButton,  # noqa: E402
                               QSplitter, QToolButton)

from shellcentral.gui import split_view as sv  # noqa: E402


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        QTest.qWait(20)
    return predicate()


@pytest.fixture()
def window(qapp):
    from shellcentral.gui import qtutil
    from shellcentral.gui.main_window import MainWindow

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()

    win = Window()
    win.resize(1400, 820)
    win.show()
    qapp.processEvents()
    yield win
    win.shut_down()
    win.hide()
    win.deleteLater()
    qtutil.wait_for_teardowns(10)
    QTest.qWait(50)


def _ssh(window, server, name):
    """An SSH session on the loopback server, connected, its SFTP page there."""
    page = window.open_session_config(
        {"name": name, "type": "ssh", "host": "127.0.0.1", "port": server.port,
         "user": "u", "ignore_hostkey": True}, "good", "")
    assert wait_until(lambda: type(page.sftp_page).__name__ == "FileBrowser")
    return page


@pytest.fixture()
def two(ssh_server, window):
    """The window with two SSH sessions open: pi and router."""
    pi = _ssh(window, ssh_server, "pi")
    router = _ssh(window, ssh_server, "router")
    return window, pi, router


def _tab_pages(window):
    return [window.tabs.widget(i) for i in range(window.tabs.count())]


def _page_texts(session):
    return [session.inner.tabText(i) for i in range(session.inner.count())]


def _header(pane):
    return pane.findChild(QLabel, "tileTitle").parentWidget()


def _icons(pane):
    """{name: button} of the page's buttons in its pane's header."""
    actions = pane.actions
    return {b.accessibleName(): b for _original, b in actions.pairs}


def _menu_texts(button):
    menu = button.menu()
    menu.aboutToShow.emit()
    return [a.text() for a in menu.actions() if a.text()]


# --------------------------------------------------------------------------- #
# making a split
# --------------------------------------------------------------------------- #
def test_add_to_split_opens_a_split_tab_of_its_own(two):
    window, pi, router = two
    split = window.add_to_split(pi, "Terminal")
    assert split is not None and split.is_split_tab
    assert window.tabs.currentWidget() is split
    # the split is a tab of its own: both sessions keep theirs
    assert _tab_pages(window) == [pi, router, split]
    assert window._all_sessions() == [pi, router]
    # one pane so far, and beside it every page that can go there
    assert split.entries() == [(pi, "Terminal")]
    chooser = split._chooser
    assert chooser is not None and chooser.isVisible()
    offered = [b.text() for b in chooser.buttons]
    assert offered == ["File transfer", "Logs", "Terminal", "File transfer", "Logs"]   # pi's, then router's
    router_sftp = chooser.buttons[3]
    router_sftp.click()
    assert split.entries() == [(pi, "Terminal"), (router, "File transfer")]
    assert split._chooser is None
    root = split._root
    assert isinstance(root, QSplitter) and root.orientation() == Qt.Horizontal
    assert [root.widget(i) for i in range(root.count())] == [
        split.pane(pi, "Terminal"), split.pane(router, "File transfer")]
    # the same widgets, moved: no second shell or connection
    assert split.pane(pi, "Terminal").page is pi.term_page
    assert split.pane(pi, "Terminal").isAncestorOf(pi.term)
    assert split.pane(router, "File transfer").page is router.sftp_page
    title = window.tabs.tabText(window.tabs.indexOf(split))
    assert title == "Split: pi, router"


def test_split_unsplit_all_makes_a_split_tab_of_every_terminal(two):
    window, pi, router = two
    window.open_home()                               # a Start tab beside them
    start = window._start_tab
    window.toggle_split()
    split = window._split_tab()
    assert split.entries() == [(pi, "Terminal"), (router, "Terminal")]
    assert window.tabs.indexOf(start) >= 0            # the Start tab stays a tab
    assert window.tabs.indexOf(pi) >= 0 and window.tabs.indexOf(router) >= 0
    # the sessions stay listed where they were
    assert "2 sessions open" in window._summary.text()
    from shellcentral.gui.sessions_panel import ROLE_KIND
    rows = [window.session_list.item(i) for i in range(window.session_list.count())]
    assert len([r for r in rows if r.data(ROLE_KIND) == "open"]) == 2
    window.toggle_split()                             # and back
    assert window._split_tab() is None
    assert pi.inner.widget(0) is pi.term_page and router.inner.widget(0) is router.term_page


def test_split_with_one_session_offers_its_other_pages(ssh_server, window):
    pi = _ssh(window, ssh_server, "pi")
    window.toggle_split()
    split = window._split_tab()
    assert split.entries() == [(pi, "Terminal")]
    assert [b.text() for b in split._chooser.buttons] == ["File transfer", "Logs"]
    split._chooser.buttons[0].click()                 # its own SFTP beside its Terminal
    assert split.entries() == [(pi, "Terminal"), (pi, "File transfer")]


def test_an_sftp_page_still_connecting_cannot_go_in_a_split(window):
    with socket.socket() as probe:                    # a port nobody listens on
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    page = window.open_session_config(
        {"name": "down", "type": "ssh", "host": "127.0.0.1", "port": port, "user": "u",
         "ignore_hostkey": True}, "good", "")
    assert not sv.ready(page, "File transfer") and sv.ready(page, "Terminal")
    assert window.add_to_split(page, "File transfer") is None and window._split_tab() is None
    menu = QMenu()
    sub = window._add_to_split_menu(menu, page)
    acts = {a.text(): a for a in sub.actions()}
    assert not acts["File transfer  (connecting…)"].isEnabled() and acts["Terminal"].isEnabled()
    menu.deleteLater()


# --------------------------------------------------------------------------- #
# Add to split: the tab's menu, the page bar's More, the panes' +
# --------------------------------------------------------------------------- #
def _record_menus(monkeypatch):
    """The window's context menus, recorded instead of shown (PySide6 cannot
    patch a method of Qt's own class: QMenu.exec would open the real one)."""
    import PySide6.QtWidgets as widgets
    shown = []

    class Menu(QMenu):
        def exec(self, *_a):
            shown.append(self)

    monkeypatch.setattr(widgets, "QMenu", Menu)
    return shown


def _texts(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def _submenu(menu, title):
    found = [m for m in menu.findChildren(QMenu) if m.title() == title]
    return found[0] if found else None


def test_a_tabs_context_menu_has_add_to_split(two, monkeypatch):
    window, pi, router = two
    shown = _record_menus(monkeypatch)
    window._tab_menu(None, window.tabs.indexOf(router))
    acts = _texts(_submenu(shown[-1], "Add to split"))
    assert list(acts) == ["Terminal", "File transfer", "Logs"]
    acts["File transfer"].trigger()
    split = window._split_tab()
    assert split.entries() == [(router, "File transfer")]
    # once there, it says so and cannot be added twice
    window._tab_menu(None, window.tabs.indexOf(router))
    acts = _texts(_submenu(shown[-1], "Add to split"))
    assert not acts["File transfer  (in the split)"].isEnabled()
    # the page bar's More has it too
    window._page_more_menu(pi, None)
    _texts(_submenu(shown[-1], "Add to split"))["Terminal"].trigger()
    assert split.entries() == [(router, "File transfer"), (pi, "Terminal")]
    # the Split tab's own menu offers no Add to split
    window._tab_menu(None, window.tabs.indexOf(split))
    assert _submenu(shown[-1], "Add to split") is None
    assert "Close the split (pages back to their tabs)" in _texts(shown[-1])


def test_the_add_button_in_a_pane_header_adds_a_page(two):
    window, pi, router = two
    window.add_to_split(pi, "Terminal")
    split = window.add_to_split(router, "Terminal")
    right = split.pane(router, "Terminal")
    assert split.add_button.parentWidget() is _header(right)   # the top right pane's
    assert not split.add_button.isHidden()
    texts = _menu_texts(split.add_button)
    assert texts == ["pi", "File transfer", "Logs", "router", "File transfer", "Logs"]
    menu = split.add_button.menu()
    router_logs = [a for a in menu.actions() if a.text() == "Logs"][1]
    router_logs.trigger()
    assert split.entries()[-1] == (router, "Logs")
    root = split._root                                  # three: two rows
    assert root.orientation() == Qt.Vertical and root.count() == 2
    assert root.widget(0).count() == 2 and root.widget(1).count() == 1


# --------------------------------------------------------------------------- #
# the panes' headers
# --------------------------------------------------------------------------- #
def test_each_pane_has_one_slim_header_with_its_pages_buttons_as_icons(two, monkeypatch):
    window, pi, router = two
    window.add_to_split(pi, "Terminal")
    split = window.add_to_split(router, "File transfer")
    QApplication.processEvents()
    term = split.pane(pi, "Terminal")
    files = split.pane(router, "File transfer")
    assert term.title.text() == "pi · Terminal" and files.title.text() == "router · File transfer"
    # the page's own row of buttons is not over the page: its buttons are icons
    # in the header
    assert pi.toolbar.isHidden()
    # an SFTP page has no row above it: its file panes carry their own header rows
    # (path, folder links, actions), so its pane's header has no page icons
    assert sv.own_row(router.sftp_page) is None and files.actions.pairs == []
    assert _header(term).height() <= 30
    icons = _icons(term)
    assert {"Ctrl-C", "Paste", "Clear", "Save output"} <= set(icons)
    for button in icons.values():
        assert button.toolButtonStyle() == Qt.ToolButtonIconOnly and not button.icon().isNull()
    # a click is the page's own button's click
    cleared = []
    monkeypatch.setattr(pi.term, "clear", lambda: cleared.append(True))
    icons["Clear"].click()
    assert cleared == [True]
    # they follow the page's own buttons
    save = next(o for o, b in term.actions.pairs if b is icons["Save output"])
    save.setEnabled(False)
    assert not icons["Save output"].isEnabled()
    save.hide()
    assert icons["Save output"].isHidden()
    save.show()
    save.setEnabled(True)
    # Quick commands, which have no icon, are in the pane's More
    sent = []
    monkeypatch.setattr(pi, "_send_cmd", sent.append)
    texts = _menu_texts(term.more)
    assert "Quick commands" in texts and "dmesg" in texts
    assert "Reconnect" in texts and "Back to its tab" in texts
    next(a for a in term.more.menu().actions() if a.text() == "dmesg").trigger()
    assert sent == ["dmesg"]
    # the title's tooltip says how the session is
    assert "connected" in term._tip()
    # back home, the rows are where they were
    window._close_split_tab(split)
    assert not pi.toolbar.isHidden()


# --------------------------------------------------------------------------- #
# a page lives in one place
# --------------------------------------------------------------------------- #
def test_a_lent_page_leaves_a_placeholder_that_goes_to_the_split_tab(two):
    window, pi, router = two
    before = _page_texts(pi)
    buttons = [b.property("label") for b in pi.page_bar.buttons()]
    split = window.add_to_split(pi, "Terminal")
    window.add_to_split(router, "Terminal")
    assert _page_texts(pi) == before                     # Terminal keeps its place
    assert [b.property("label") for b in pi.page_bar.buttons()] == buttons
    stand_in = pi.inner.widget(0)
    assert isinstance(stand_in, sv.LentPage) and pi.inner.currentWidget() is stand_in
    assert "Shown in the Split tab" in [label.text() for label in stand_in.findChildren(QLabel)]
    window.tabs.setCurrentWidget(pi)
    go = [b for b in stand_in.findChildren(QPushButton) if b.text() == "Go to the Split tab"]
    go[0].click()
    assert window.tabs.currentWidget() is split


def test_activating_a_session_shows_its_pane(two):
    window, pi, router = two
    window.add_to_split(pi, "Terminal")
    split = window.add_to_split(router, "File transfer")
    window.tabs.setCurrentWidget(router)
    window.activate_session_widget(pi)                   # its Terminal is in the split
    assert window.tabs.currentWidget() is split
    window._on_open_row(router)                          # the Sessions panel's row
    assert window.tabs.currentWidget() is router         # its Terminal is at home
    window._show_inner("File transfer")                           # View › File transfer: in the split
    assert window.tabs.currentWidget() is split


def test_closing_the_split_tab_gives_every_page_back(two):
    window, pi, router = two
    closed = []
    window.session_closed.connect(closed.append)
    pi_before, router_before = _page_texts(pi), _page_texts(router)
    pages = {"pi": pi.term_page, "logs": pi.logs_tab, "sftp": router.sftp_page}
    split = window.add_to_split(pi, "Terminal")
    window.add_to_split(pi, "Logs")
    window.add_to_split(router, "File transfer")
    window._close_tab(window.tabs.indexOf(split))
    QApplication.processEvents()
    assert window._split_tab() is None and _tab_pages(window) == [pi, router]
    assert _page_texts(pi) == pi_before and _page_texts(router) == router_before
    assert pi.inner.indexOf(pages["pi"]) == 0 and pi.inner.indexOf(pages["logs"]) == 2
    assert router.inner.indexOf(pages["sftp"]) == 1
    assert not pi.findChildren(sv.LentPage) and not router.findChildren(sv.LentPage)
    # no session closed
    assert closed == [] and not pi._closed and not router._closed


def test_closing_a_session_closes_its_pane_and_the_split_rearranges(two):
    window, pi, router = two
    window.add_to_split(pi, "Terminal")
    window.add_to_split(pi, "Logs")
    split = window.add_to_split(router, "File transfer")
    window._close_tab(window.tabs.indexOf(router))
    assert router._closed
    assert window._split_tab() is split                  # two panes left: still a split
    assert split.entries() == [(pi, "Terminal"), (pi, "Logs")]
    assert window.tabs.tabText(window.tabs.indexOf(split)) == "Split: pi"
    # ✕ on a pane: that page goes home; one left: the split closes, it goes home too
    split.pane(pi, "Logs").close_button.click()
    assert window._split_tab() is None
    assert pi.inner.widget(0) is pi.term_page and pi.inner.indexOf(pi.logs_tab) == 2
    assert window.tabs.currentWidget() is pi


def test_closing_an_sftp_page_that_is_in_the_split(two):
    window, pi, router = two
    extra = router.add_files_tab()
    assert wait_until(lambda: router.inner.indexOf(extra) >= 0)
    window.add_to_split(pi, "Terminal")
    window.add_to_split(pi, "Logs")
    split = window.add_to_split(router, "File transfer 2")
    assert split.pane(router, "File transfer 2").page is extra
    assert router.close_files_tab(extra, ask=False)
    assert not split.holds(router, "File transfer 2") and len(split.entries()) == 2
    assert "File transfer 2" not in _page_texts(router)
    assert not router.findChildren(sv.LentPage)


def test_ctrl_w_on_the_split_tab_closes_the_split_not_a_session(two):
    """Changed: in the old split view Ctrl+W closed the focused pane's session;
    the split is a tab of its own now, and Ctrl+W closes that tab."""
    window, pi, router = two
    window.toggle_split()
    window._close_current_tab()
    assert window._split_tab() is None
    assert _tab_pages(window) == [pi, router] and not pi._closed and not router._closed


def test_a_new_session_opens_in_a_tab_of_its_own(ssh_server, two):
    window, pi, router = two
    split = window.add_to_split(pi, "Terminal")
    third = _ssh(window, ssh_server, "nas")
    assert window.tabs.indexOf(third) >= 0 and split.entries() == [(pi, "Terminal")]


def test_quitting_closes_every_session_and_the_split(two):
    window, pi, router = two
    window.toggle_split()
    window.shut_down()
    assert window.tabs.count() == 0 and pi._closed and router._closed


# --------------------------------------------------------------------------- #
# which session is current: the menus, the embedding API
# --------------------------------------------------------------------------- #
def test_the_current_session_is_the_focused_panes(two, monkeypatch):
    window, pi, router = two
    seen = []
    window.current_page_changed.connect(seen.append)
    window.add_to_split(pi, "Terminal")
    split = window.add_to_split(router, "Terminal")
    assert seen and seen[-1] in (pi, router)             # never the Split tab itself
    assert split not in seen
    monkeypatch.setattr(sv, "_focus_widget", lambda: router.term)
    assert window._current_session_widget() is router
    assert window._current_term() is router.term
    monkeypatch.setattr(sv, "_focus_widget", lambda: None)
    assert window._current_session_widget() is pi        # else the first pane's


def test_embedding_keeps_listing_the_sessions_of_a_split(ssh_server, qapp):
    from shellcentral.gui import ShellCentralWidget, qtutil
    widget = ShellCentralWidget(home=False)
    widget.resize(1200, 700)
    widget.show()
    try:
        first = widget.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                                   password="good", name="pi", ignore_host_key=True)
        second = widget.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                                    password="good", name="router", ignore_host_key=True)
        assert wait_until(lambda: first.state == second.state == "connected")
        changed = []
        widget.current_session_changed.connect(changed.append)
        widget.action("split").trigger()
        win = widget.main_window
        assert win._split_tab() is not None
        assert widget.sessions() == [first, second]      # still those sessions
        # the session working in the Split tab, never "no session"
        assert changed and changed[-1] in (first, second)
        assert widget.current_session() in (first, second)
        first.activate()                                 # its terminal is in the split
        assert win.tabs.currentWidget() is win._split_tab()
        first.send_line("echo from-the-split")
        assert wait_until(lambda: "from-the-split" in first.screen_text())
        closed = []
        widget.session_closed.connect(closed.append)
        second.close()
        assert closed == [second] and widget.sessions() == [first]
        assert win._split_tab() is None                  # one pane left: back home
        assert first.widget.inner.widget(0) is first.widget.term_page
    finally:
        widget.shutdown()
        widget.deleteLater()
        qtutil.wait_for_teardowns(10)
        QTest.qWait(50)


# --------------------------------------------------------------------------- #
# a terminal without other pages (local, serial)
# --------------------------------------------------------------------------- #
def test_a_local_terminal_lends_its_terminal_page(window):
    local = window.open_local_terminal()
    try:
        layout = local.layout()
        assert layout.indexOf(local.term_page) == 1       # after its page bar
        split = window.add_to_split(local, "Terminal")
        pane = split.pane(local, "Terminal")
        assert pane.page is local.term_page and pane.isAncestorOf(local.term)
        assert local.toolbar.isHidden()
        assert {"Restart", "Ctrl-C", "Clear", "Save output"} <= set(_icons(pane))
        stand_in = layout.itemAt(1).widget()
        assert isinstance(stand_in, sv.LentPage)
        assert pane.title.text() == "Local · Terminal"
        window._close_split_tab(split)
        assert layout.itemAt(1).widget() is local.term_page
        assert layout.stretch(1) == 1 and not local.toolbar.isHidden()
        assert not local.findChildren(sv.LentPage) and not local.term_page.isHidden()
    finally:
        window._close_session_widget(local)


def test_a_page_with_its_terminal_alone_can_be_lent(window, qapp):
    """A session widget with only a terminal (no list of pages, no Terminal
    page around it) lends the terminal itself."""
    from PySide6.QtWidgets import QWidget
    from shellcentral.gui.vt100 import Vt100Terminal

    class Page(QWidget):
        session_kind = "ssh"
        _closed = False

        def __init__(self, name):
            super().__init__()
            self.session = {"name": name, "type": "ssh", "host": "h"}
            self.term = Vt100Terminal(send_fn=lambda data: None, parent=self)

        def close_session(self):
            self._closed = True
            self.term.cleanup()

    pages = [Page("a"), Page("b")]
    for page in pages:
        window.tabs.addTab(page, page.session["name"])
    window.toggle_split()
    split = window._split_tab()
    assert [split.pane(p, "Terminal").page for p in pages] == [p.term for p in pages]
    window.toggle_split()
    assert all(p.term.parentWidget() is p for p in pages)
    assert not any(p.findChildren(sv.LentPage) for p in pages)


def test_the_shell_choice_of_a_local_terminal_is_in_more(window, monkeypatch):
    local = window.open_local_terminal()
    try:
        local.which.clear()
        local.which.addItems(["PowerShell", "Command Prompt"])
        local.which.setVisible(True)
        restarted = []
        monkeypatch.setattr(local, "restart", lambda: restarted.append(local.which.currentText()))
        split = window.add_to_split(local, "Terminal")
        pane = split.pane(local, "Terminal")
        menu = pane.more.menu()
        menu.aboutToShow.emit()
        shells = _submenu(menu, "The shell")
        choice = next(a for a in shells.actions() if a.text() == "Command Prompt")
        assert next(a for a in shells.actions() if a.text() == "PowerShell").isChecked()
        choice.trigger()
        assert restarted == ["Command Prompt"]
    finally:
        window._close_session_widget(local)


def test_ctrl_c_keeps_its_red_in_the_header(two):
    window, pi, router = two
    split = window.add_to_split(pi, "Terminal")
    ctrl_c = _icons(split.pane(pi, "Terminal"))["Ctrl-C"]
    assert "background" in ctrl_c.styleSheet()
    assert isinstance(ctrl_c, QToolButton)


def test_the_file_page_is_called_file_transfer_and_sftp_still_finds_it(two):
    """The page was called SFTP (the protocol); host programs may still say so."""
    window, pi, router = two
    assert "File transfer" in sv.page_names(router) and "SFTP" not in sv.page_names(router)
    assert window.named_actions["sftp"].text() == "File transfer"
    split = window.add_to_split(router, "SFTP")          # the old name
    assert split is not None and split.holds(router, "File transfer")
    assert split.pane(router, "SFTP") is split.pane(router, "File transfer")
    window._show_inner("SFTP")
    window._close_split_tab(split)


# --------------------------------------------------------------------------- #
# what the window says is current, with a Split tab in front (review fixes)
# --------------------------------------------------------------------------- #
def test_closing_a_session_never_leaves_it_announced_as_current(ssh_server, two):
    """Closing the session whose pane was first in the Split tab: removing its
    tab brought the Split tab to the front still showing it, so it was
    announced as current; then nothing said which session was."""
    window, pi, router = two
    box = _ssh(window, ssh_server, "box")
    # tabs: pi, router, box, Split; box's pane first in the split
    split = window._open_split([(box, "Terminal"), (pi, "Terminal"), (router, "Terminal")])
    window.tabs.setCurrentWidget(box)
    heard = []
    window.current_page_changed.connect(heard.append)
    window._close_session_widget(box)                # its tab in front, beside the split
    QApplication.processEvents()
    assert box not in heard
    assert window.tabs.currentWidget() is split and split.entries()[0][0] is pi
    assert heard and heard[-1] is split.current_session() is pi
    # the Split tab in front: a session closed there is not the current one after
    heard.clear()
    window._close_session_widget(router)
    QApplication.processEvents()
    assert heard and heard[-1] is not router


def test_the_keyboard_moving_to_another_pane_is_announced(ssh_server, two, monkeypatch):
    window, pi, router = two
    split = window._open_split([(pi, "Terminal"), (router, "Terminal")])
    window.tabs.setCurrentWidget(split)
    QApplication.processEvents()
    heard = []
    window.current_page_changed.connect(heard.append)
    focused = [pi.term]
    monkeypatch.setattr(sv, "_focus_widget", lambda: focused[0])
    focused[0] = router.term
    QApplication.instance().focusChanged.emit(pi.term, router.term)
    assert heard == [router]
    QApplication.instance().focusChanged.emit(pi.term, router.term)     # no change
    assert heard == [router]
    window.tabs.setCurrentWidget(pi)                 # not on the Split tab: not listened
    heard.clear()
    focused[0] = router.term
    QApplication.instance().focusChanged.emit(pi.term, router.term)
    assert heard == []


def test_a_new_file_transfer_page_goes_before_logs_also_while_logs_is_lent(two):
    window, pi, router = two
    window.add_to_split(pi, "Logs")
    pi.add_files_tab()
    assert _page_texts(pi) == ["Terminal", "File transfer", "File transfer 2", "Logs"]


def test_closing_a_session_of_a_two_pane_split_in_front_is_not_announced(ssh_server, two):
    """Split(pi, router) in front, router closes: the Split tab goes, pi is in
    front. Removing the Split tab brought its neighbour, router, to the front
    for a moment: router was announced as current just before it closed."""
    window, pi, router = two
    split = window._open_split([(pi, "Terminal"), (router, "Terminal")])
    window.tabs.setCurrentWidget(split)
    QApplication.processEvents()
    heard = []
    window.current_page_changed.connect(heard.append)
    window._close_session_widget(router)
    QApplication.processEvents()
    assert router not in heard, heard
    assert window.tabs.currentWidget() is pi and heard and heard[-1] is pi

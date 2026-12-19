"""What a day on the bench found: the Logs page follows, a saved file is told to the
host, typing goes to the session just opened, its tabs begin over its page, marks that
show in both themes, and a target whose shell is not up yet."""

from __future__ import annotations

import os
import time

import paramiko
import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QEvent, QObject, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QAction, QColor, QImage, QWindow  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLineEdit, QMenu, QToolButton,  # noqa: E402
                               QVBoxLayout, QWidget)

from shellcentral.gui import log_sources as ls  # noqa: E402
from shellcentral.gui import theme  # noqa: E402

from test_control import bridge, wait_until  # noqa: E402,F401


# ------------------------------------------------------------------ 1: logs
def test_the_first_source_of_every_system_follows():
    assert ls.SOURCES[0].command == "journalctl -f"
    qnx = ls.Found("QNX", {"slog2info": "/ifs/bin/slog2info"}, (), (), False)
    linux = ls.Found("Linux", {"dmesg": "/bin/dmesg"}, (), (), True)
    old = ls.Found("Linux", {"dmesg": "/bin/dmesg"}, (), (), False)
    assert ls.stand_in("journalctl -f", qnx) == "slog2info -w"
    assert ls.stand_in("journalctl -f", linux) == "dmesg -w"
    assert ls.stand_in("journalctl -f", old) == "dmesg"         # (it cannot follow there)


@pytest.mark.parametrize("command, once", [
    ("slog2info", True), ("/ifs/bin/slog2info", True), ("slog2info -b app", True),
    ("slog2info -w", False), ("slog2info -b app -w", False), ("journalctl", True),
    ("journalctl -u ssh.service", True), ("journalctl -fu ssh", False),
    ("journalctl --follow", False), ("dmesg -w", False), ("dmesg -T", True),
    ("dmesg --follow", False), ("tail -F /var/log/syslog", False), ("tail -n 5 /x", True),
    ("slog2info | grep -w error", True), ("my-logger", False), ("", False)])
def test_what_prints_once(command, once):
    assert ls.prints_once(command) is once


# ------------------------------------------------------------------ 2: saved files
def test_every_save_is_told_to_the_host(bridge, tmp_path, ssh_server):  # noqa: F811
    """The Logs page, Save output and the log panel, with NikShBridge's own cards off."""
    win = bridge.widget.main_window
    assert bridge.out.reply(bridge.request("set_chrome", toasts=False, log_dock=False))["ok"]
    assert wait_until(lambda: win._toasts.silent)
    session = bridge.widget.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                                        password="good", ignore_host_key=True, name="t")
    assert wait_until(lambda: session.state == "connected")
    page = session.widget

    def told():
        return [(t["text"], t["path"]) for t in bridge.out.events("toast") if t["path"]]
    logs, output, panel = (str(tmp_path / n) for n in ("logs.txt", "output.txt", "panel.txt"))
    page.logs_tab._save_to(logs, "txt").join(10)
    assert wait_until(lambda: ("Log saved", logs) in told())
    page.term.save_output_to(output)
    assert wait_until(lambda: ("Output saved", output) in told())
    win.log_panel.save_to(panel, "txt")
    assert wait_until(lambda: ("Log saved", panel) in told())
    assert all(os.path.isfile(p) for p in (logs, output, panel))


# ------------------------------------------------------------------ 3: typing
class _Windows(QObject):
    """The windows that show while it watches."""

    def __init__(self):
        super().__init__()
        self.shown = []

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.Show and isinstance(obj, QWindow):
            self.shown.append(obj.objectName())
        return False


@pytest.fixture()
def slot(qapp):
    """NikShBridge in a host's window, which has a field of its own."""
    from shellcentral.gui import NikShBridgeWidget
    host = QWidget()
    column = QVBoxLayout(host)
    host.field = QLineEdit()
    column.addWidget(host.field)
    host.shell = NikShBridgeWidget(host, theme="dark")
    column.addWidget(host.shell, 1)
    host.resize(1200, 800)
    host.show()
    host.activateWindow()
    assert QTest.qWaitForWindowActive(host)
    yield host
    host.shell.shutdown(wait=5)
    host.deleteLater()


def test_a_session_opened_from_the_side_bar_takes_the_typing(slot, ssh_server, qapp, request):
    win = slot.shell.main_window
    ssh_server.server.none_ok = True
    win.store.save({"name": "bench", "type": "ssh", "host": "127.0.0.1",
                    "port": ssh_server.port, "user": "u"})
    request.addfinalizer(lambda: win.store.delete("bench"))
    win.refresh_sessions()
    win.show_sessions(True)
    qt_pump(50)
    slot.field.setFocus()
    rows = win.session_list
    at = rows.visualItemRect(win._sessions_panel.saved_items()[0]).center()
    windows = _Windows()
    qapp.installEventFilter(windows)
    QTest.mouseClick(rows.viewport(), Qt.LeftButton, Qt.NoModifier, at)
    QTest.mouseDClick(rows.viewport(), Qt.LeftButton, Qt.NoModifier, at)
    page = win._current_session_widget()
    assert QApplication.focusWidget() is page.term                # at once
    assert wait_until(lambda: "connected" in page.status.text())
    qt_pump(300)
    qapp.removeEventFilter(windows)
    assert QApplication.focusWidget() is page.term                # and once it is connected
    assert windows.shown == []                                    # (no window came and went)
    sent = []
    page.term.user_sent = sent.append
    QTest.keyClicks(QApplication.focusWidget(), "ls")
    assert b"".join(sent) == b"ls"


# ------------------------------------------------------------------ 4: the tabs
@pytest.mark.parametrize("panel", [True, False])
def test_the_tabs_begin_over_the_session(slot, panel):
    win = slot.shell.main_window
    win.show_sessions(panel)
    slot.shell.open_local_terminal()
    qt_pump(300)
    page = win.tabs.currentWidget()
    first = win.tabs.tabBar().mapTo(win, QPoint(0, 0)).x()
    assert abs(first - page.term.mapTo(win, QPoint(0, 0)).x()) <= 8
    spot = win._new_button.mapTo(win._tab_row, QPoint(0, 0))
    win._close_session_widget(page)
    qt_pump(50)
    assert win._new_button.isVisible()                            # nothing is open: there too
    assert win._new_button.mapTo(win._tab_row, QPoint(0, 0)) == spot


def test_a_narrow_window_gives_the_tabs_the_room(slot):
    win = slot.shell.main_window
    slot.shell.open_local_terminal()
    slot.resize(slot.minimumSizeHint().width(), 600)
    qt_pump(200)
    row = win._tab_row
    assert row.work_button.mapTo(row, QPoint(row.work_button.width(), 0)).x() <= row.width()


# ------------------------------------------------------------------ 5: marks that show
def colours(image: QImage, rect):
    return {image.pixelColor(x, y).name() for x in range(rect.left(), rect.right())
            for y in range(rect.top(), rect.bottom())}


@pytest.mark.parametrize("name", ["dark", "light"])
def test_the_marks_of_a_menu_show(qapp, name):
    menu = QMenu()
    menu.setStyleSheet(theme.stylesheet(name))
    looks = {}
    for checked in (False, True):
        action = QAction("Follow", menu)
        action.setCheckable(True)
        action.setChecked(checked)
        menu.addAction(action)
        looks[checked] = action
    menu.ensurePolished()
    menu.resize(menu.sizeHint())
    image = menu.grab().toImage()
    ground = theme.THEMES[name]["raised"]
    seen = {}
    for checked, action in looks.items():
        row = menu.actionGeometry(action)
        row.setRight(row.left() + 26)                             # the mark's room
        seen[checked] = colours(image, row)
        assert max(theme.contrast(c, ground) for c in seen[checked]) >= 3.0
    edge = QColor(theme.THEMES[name]["frame"]).name()
    assert edge in seen[False] and edge not in seen[True]
    assert QColor(theme.THEMES[name]["accent"]).name() in seen[True]


def test_what_can_be_checked_shows_its_box(slot):
    """An icon would be drawn in its place, checked or not."""
    def actions(menu):
        for action in menu.actions():
            yield action
            if action.menu() is not None:
                yield from actions(action.menu())
    bar = slot.shell.main_window.menuBar()
    checkable = [a for top in bar.actions() if top.menu() for a in actions(top.menu())
                 if a.isCheckable()]
    assert {a.text() for a in checkable} >= {"Sessions", "Work area", "Split / unsplit",
                                             "Show / hide the log"}
    assert not [a.text() for a in checkable if not a.icon().isNull() and a.isIconVisibleInMenu()]


def test_split_and_the_log_say_whether_they_are_open(slot, monkeypatch):
    from shellcentral.gui import main_window
    win = slot.shell.main_window
    split, log = win.named_actions["split"], win.named_actions["log_dock"]
    assert not split.isChecked() and not log.isChecked()
    log.trigger()
    assert log.isChecked() and not win._log_dock.isHidden()
    win._log_dock.titleBarWidget().close_button.click()           # closed by its own button
    assert not log.isChecked()
    asked = []
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a: asked.append(a[2]))
    split.trigger()                                               # nothing is open to split
    assert asked and win._split_tab() is None and not split.isChecked()
    for _ in range(2):
        slot.shell.open_local_terminal()
    qt_pump(50)
    split.trigger()
    assert split.isChecked() and win._split_tab() is not None
    win._close_tab(win.tabs.indexOf(win._split_tab()))            # closed as a tab
    assert not split.isChecked()
    slot.window().hide()                                          # (hidden is not closed)
    win._log_dock.show()
    win._sync_view_marks()
    assert log.isChecked()


def test_a_host_sees_the_states_in_the_menus(bridge):  # noqa: F811
    def entry(name):
        told = bridge.out.reply(bridge.request("menus"))["result"]
        return next(i for menu in told for i in menu["items"] if i.get("name") == name)
    assert entry("log_dock")["checkable"] and not entry("log_dock")["checked"]
    bridge.request("trigger_action", name="log_dock")
    assert wait_until(lambda: bridge.out.events("actions_changed"))   # (told, then asked)
    assert entry("log_dock")["checked"]
    assert entry("split")["checkable"] and not entry("split")["checked"]


def test_every_tab_shows_before_the_button_has_its_name(slot):
    win = slot.shell.main_window
    for _ in range(3):
        slot.shell.open_local_terminal()
    row, bar = win._tab_row, win.tabs.tabBar()
    for width in (1200, 900, 760, 640):
        slot.resize(width, 600)
        qt_pump(100)
        assert row._named == "plus" or wait_until(
            lambda: row._named == "plus" or bar.width() >= bar.sizeHint().width(), 5), width


@pytest.mark.parametrize("name", ["dark", "light"])
def test_the_logs_close_button_shows_and_closes(slot, name):
    win = slot.shell.main_window
    slot.shell.set_theme(name)
    win._log_dock.show()
    qt_pump(100)
    close = next(b for b in win._log_dock.titleBarWidget().findChildren(QToolButton))
    assert close.isVisible() and close.width() >= 20
    image = close.grab().toImage()
    ground = theme.THEMES[name]["ribbon"]
    assert max(theme.contrast(c, ground) for c in colours(image, image.rect())) >= 4.5
    QTest.mouseClick(close, Qt.LeftButton)
    assert win._log_dock.isHidden()


# ------------------------------------------------------------------ 6: no shell yet
@pytest.fixture()
def quick(monkeypatch):
    from shellcentral.gui import session_widgets as sw
    monkeypatch.setattr(sw, "_SHELL_RETRY_MS", 100)
    return sw


def open_session(slot, ssh_server):
    return slot.shell.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                                  password="good", ignore_host_key=True, name="hu")


def test_a_shell_that_is_not_up_yet_is_tried_again(slot, ssh_server, quick, monkeypatch):
    from shellcentral.core import SSHHandler
    was, tries = SSHHandler.open_shell, []

    def booting(self, **how):
        tries.append(time.monotonic())
        if len(tries) <= 2:
            return self._guard("open_shell", lambda: (_ for _ in ()).throw(
                paramiko.SSHException("Timeout opening channel.")))
        return was(self, **how)
    monkeypatch.setattr(SSHHandler, "open_shell", booting)
    session = open_session(slot, ssh_server)
    assert wait_until(lambda: session.state == "connected")
    assert len(tries) == 3
    log = slot.shell.main_window.log_panel.view.toPlainText()
    assert log.count("trying again for 60 s") == 1 and "could not open" not in log


def test_a_shell_that_never_comes_is_said_once(slot, ssh_server, quick, monkeypatch):
    from shellcentral.core import SSHHandler
    monkeypatch.setattr(quick, "_SHELL_WAIT", 1.0)
    monkeypatch.setattr(SSHHandler, "open_shell", lambda self, **how: self._guard(
        "open_shell", lambda: (_ for _ in ()).throw(paramiko.SSHException("Timeout"))))
    page = open_session(slot, ssh_server).widget
    assert wait_until(lambda: page.status.text() == "Connect failed")
    qt_pump(400)
    log = slot.shell.main_window.log_panel.view.toPlainText()
    assert log.count("the interactive shell could not open") == 1
    assert not page._reconnecting


def test_a_server_that_says_no_is_not_asked_again(slot, ssh_server, quick, monkeypatch):
    from shellcentral.core import SSHHandler
    tries = []

    def no(self, **how):
        tries.append(1)
        return self._guard("open_shell", lambda: (_ for _ in ()).throw(
            paramiko.ChannelException(1, "Administratively prohibited")))
    monkeypatch.setattr(SSHHandler, "open_shell", no)
    page = open_session(slot, ssh_server).widget
    assert wait_until(lambda: page.status.text() == "Connect failed")
    qt_pump(300)
    assert len(tries) == 1

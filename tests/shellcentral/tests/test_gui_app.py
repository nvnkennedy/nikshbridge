"""GUI behaviour above the terminal: sessions end to end against the loopback
server, tab lifetime, split view, the session dialog, logs tab, error popup."""

from __future__ import annotations

import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(25)
    return predicate()


def screen_text(term):
    return "\n".join(term.screen.display)


# ------------------------------------------------------------------ config
def test_blank_gui_password_means_keys_not_an_empty_password():
    """The dialog says "leave blank … uses keys"; a blank field used to be sent
    as an empty password with key lookup switched off."""
    from shellcentral import SSHHandler
    from shellcentral.gui.session_widgets import config_from_session
    session = {"host": "h", "user": "u", "use_jump": True, "jhost": "j"}
    cfg = config_from_session(session, "", "")
    assert cfg.password is None and cfg.jump_host.password is None
    kwargs = SSHHandler(cfg, quiet=True)._build_connect_kwargs(
        empty_password=False, sock=None)
    assert kwargs["look_for_keys"] is True and kwargs["allow_agent"] is True
    assert "password" not in kwargs

    cfg = config_from_session(dict(session, key_file="~/.ssh/id_x"), "pass", "")
    assert cfg.normalized_key_files() and cfg.password.reveal() == "pass"


# ------------------------------------------------------------------ sessions
def _session(port, **extra):
    data = {"name": "loop", "type": "ssh", "host": "127.0.0.1", "port": port,
            "user": "u", "ignore_hostkey": True}
    data.update(extra)
    return data


def test_ssh_session_connects_types_and_closes(qapp, ssh_server):
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    logged = []
    widget = SshSessionWidget(_session(ssh_server.port), "good", "")
    widget.log.connect(logged.append)
    widget.show()
    assert wait_until(lambda: "connected" in widget.status.text())
    handler = widget.handler
    assert handler.known_os == "linux"               # probed off the GUI thread
    assert "loop" in screen_text(widget.term)         # the welcome banner

    widget._send(b"hello-from-test")
    assert wait_until(lambda: "hello-from-test" in screen_text(widget.term))
    big = b"x" * 100_000                              # > one SSH packet
    widget._send(big + b"END")
    # joined without newlines: "END" can straddle a wrap ("…E" / "ND"), where
    # it falls depending on the terminal's width, i.e. on the font size setting
    assert wait_until(lambda: "END" in "".join(widget.term.screen.display))

    # the engine's own log lines reach the GUI log now
    assert any("Connected to" in line for line in logged)

    # SFTP tab was filled in
    assert type(widget.sftp_page).__name__ == "FileBrowser"

    widget.close_session()
    widget.close_session()                            # twice is fine
    assert qtutil.wait_for_teardowns(10)
    assert not handler.is_connected
    widget.deleteLater()
    qt_pump(100)


def test_a_closed_tab_gets_no_more_log_lines_from_its_connection(qapp, ssh_server):
    """The handler is disconnected on a teardown thread and logs while it does;
    emitting into the tab after Qt deleted it crashed the process."""
    import logging
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    widget = SshSessionWidget(_session(ssh_server.port), "good", "")
    assert wait_until(lambda: "connected" in widget.status.text())
    lines = []
    widget.log.connect(lines.append)
    handler = widget.handler
    handler._emit(logging.INFO, "while open")
    assert lines and "while open" in lines[-1]
    widget.close_session()
    count = len(lines)
    handler._emit(logging.WARNING, "after close")     # what the teardown thread does
    QApplication.processEvents()
    assert len(lines) == count
    assert qtutil.wait_for_teardowns(10)
    widget.deleteLater()


def test_a_save_that_finishes_after_the_terminal_closed_reports_nothing(qapp, tmp_path):
    from shellcentral.gui.vt100 import Vt100Terminal
    term = Vt100Terminal(send_fn=lambda data: None)
    reports = []
    term._saved.connect(lambda *a: reports.append(a))
    term._save_worker(None, str(tmp_path / "a.txt"), "on screen")
    QApplication.processEvents()
    assert len(reports) == 1
    term.cleanup()
    term._save_worker(None, str(tmp_path / "b.txt"), "on screen")
    QApplication.processEvents()
    assert len(reports) == 1
    term.deleteLater()


def test_failed_connect_is_reported_in_the_tab(qapp, ssh_server):
    from shellcentral.gui.session_widgets import SshSessionWidget
    failures = []
    widget = SshSessionWidget(_session(ssh_server.port), "WRONG", "")
    widget.failed.connect(failures.append)
    assert wait_until(lambda: widget.status.text() == "Connect failed")
    assert failures and "connect failed" in screen_text(widget.term)
    assert ssh_server.server.auth_log == ["WRONG"]
    widget.close_session()
    widget.deleteLater()


def test_closing_a_tab_mid_connect_closes_what_the_connect_opened(qapp, ssh_server,
                                                                  monkeypatch):
    from shellcentral.gui import qtutil
    from shellcentral.gui import session_widgets
    from shellcentral.gui.session_widgets import SshSessionWidget
    # a connect that got through before the tab's cancel reached it
    monkeypatch.setattr(session_widgets._SshConnectThread, "cancel", lambda self: None)
    widget = SshSessionWidget(_session(ssh_server.port), "good", "")
    widget.close_session()                            # before the connect returns
    widget.deleteLater()
    qt_pump(50)
    assert wait_until(lambda: len(ssh_server.transports) >= 1)
    assert wait_until(lambda: qtutil.wait_for_teardowns(0.1)
                      and not any(t.is_active() for t in ssh_server.transports), 20)


def test_closing_a_tab_stops_a_connect_to_a_machine_that_does_not_answer(qapp):
    """The connect of a closed tab went on for its whole timeout, every retry:
    a host program that quit meanwhile was aborted by Qt (the running thread)."""
    import socket
    from shellcentral.gui.session_widgets import SshSessionWidget
    silent = socket.socket()                 # accepts, never says a word
    silent.bind(("127.0.0.1", 0))
    silent.listen(5)
    try:
        widget = SshSessionWidget(_session(silent.getsockname()[1]), "good", "")
        connect = widget._ct
        qt_pump(300)                     # it is waiting for the server's greeting
        assert connect.isRunning()
        widget.close_session()
        widget.deleteLater()
        assert connect.wait(3000)            # stopped, not left to time out
    finally:
        silent.close()


def test_logs_tab_streams_and_refilters_what_already_arrived(qapp, ssh):
    from shellcentral.gui.logs_tab import LogsTab
    tab = LogsTab()
    tab.set_handler(ssh)
    tab.cmd.setEditText("echo")
    tab._start()
    assert wait_until(lambda: "ok" in tab.view.toPlainText())
    assert wait_until(lambda: tab._thread is None)    # command ended by itself
    assert not tab._timer.isActive()

    tab._accept(["alpha error", "beta ok", "gamma error"])
    tab.filter.setText("error")
    tab._apply_filter()
    assert tab.view.toPlainText().splitlines() == ["alpha error", "gamma error"]
    tab.filter.setText("")                            # lines were kept, not lost
    tab._apply_filter()
    assert "beta ok" in tab.view.toPlainText()
    tab.filter.setText("(")
    tab._apply_filter()
    assert "not a valid regex" in tab.statusrow.text()
    tab.close_tab()
    tab.deleteLater()


# ------------------------------------------------------------------ main window
@pytest.fixture()
def window(qapp):
    from shellcentral.gui.main_window import MainWindow

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()

    win = Window()
    win.show()
    yield win
    win.hide()
    win.deleteLater()
    qt_pump(50)


class _FakeSession:
    """Stands in for a session widget: records close_session."""

    def __new__(cls, *args, **kwargs):
        from PySide6.QtWidgets import QWidget

        class Fake(QWidget):
            closed = 0

            def close_session(self):
                type(self).closed += 1
        return Fake()


def test_closing_a_tab_deletes_its_widget(window):
    page = _FakeSession()
    window.tabs.addTab(page, "x")
    index = window.tabs.indexOf(page)
    window._close_tab(index)
    # deleteLater() is only honoured by an event loop; deliver it by hand here
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()
    assert type(page).closed == 1
    assert not shiboken6.isValid(page), "a closed tab was only hidden, not deleted"


def test_menu_actions_find_the_session_in_split_view(window):
    from shellcentral.gui.vt100 import Vt100Terminal
    panes = []
    for i in range(2):
        page = _FakeSession()
        page.term = Vt100Terminal(send_fn=lambda data: None, parent=page)
        window.tabs.addTab(page, f"s{i}")
        panes.append(page)
    window.toggle_split()
    split = window._split_tab()
    assert window.tabs.currentWidget() is split        # the split: a tab of its own
    assert window._current_session_widget() in panes  # used to be None
    assert window._current_term() is not None
    panes[1].term.setFocus()
    QApplication.processEvents()
    # Changed (the split is a tab now): Ctrl+W closes the Split tab, whose
    # sessions stay open in their own tabs, instead of the focused pane's session
    window._close_current_tab()
    assert window._split_tab() is None
    assert [window.tabs.widget(i) for i in range(window.tabs.count())] == panes
    assert type(panes[0]).closed == 0
    for page in panes:
        page.term.cleanup()


def test_session_dialog_round_trips_the_key_file(qapp):
    from shellcentral.gui.session_dialog import SessionDialog
    dlg = SessionDialog(None, existing={"name": "k", "type": "ssh", "host": "h",
                                        "user": "u", "key_file": "C:/keys/id"})
    assert dlg.key_file.text() == "C:/keys/id"
    assert dlg.result_session()["key_file"] == "C:/keys/id"
    dlg.done(0)
    dlg.deleteLater()


def test_one_error_box_however_many_errors(qapp):
    from shellcentral.gui import app as app_module

    class Relay(app_module._ErrorRelay):
        shown = 0

        def _present(self, box):         # QMessageBox.show() needs a real display
            Relay.shown += 1

    relay = Relay()
    for i in range(5):
        relay.error.emit(f"ValueError: {i}", "Traceback …")
    QApplication.processEvents()
    first = relay._box
    assert first is not None and relay._count == 5 and Relay.shown == 5
    assert "5 errors" in first.text() and "ValueError: 4" in first.text()
    relay._dismissed()                   # the user pressed OK
    relay.error.emit("KeyError: x", "Traceback …")
    assert relay._box is not first and relay._count == 1

"""A connection that fails because a Windows PC has no SSH server: the session
offers the way out."""

from __future__ import annotations

import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtWidgets import QLineEdit, QPushButton  # noqa: E402

from shellcentral import SSHHandler  # noqa: E402
from shellcentral.gui import ssh_setup  # noqa: E402


def wait_until(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        qt_pump(20)
    return bool(cond())


@pytest.fixture()
def refusing(monkeypatch):
    """Every connect is refused; *ports* are the open ones (no network used)."""
    ports = {3389}

    def refuse(self, opener, watch):
        if opener is not None:
            opener()
        raise ConnectionRefusedError(10061, "refused")
    monkeypatch.setattr(SSHHandler, "_port_open",
                        staticmethod(lambda host, port, timeout=3.0: port in ports))
    monkeypatch.setattr(SSHHandler, "_attempt_strategies", refuse)
    # no pause between the attempts
    monkeypatch.setattr("shellcentral.core._CancelWatch.wait", lambda self, s: self.check())
    return ports


@pytest.fixture()
def window(qapp):
    from shellcentral.gui.main_window import MainWindow
    w = MainWindow()
    yield w
    w.shut_down()
    w.deleteLater()


def open_session(window, **over):
    session = dict({"name": "Bench", "type": "ssh", "host": "BENCH-PC", "port": 22,
                    "user": "tester", "domain": "LAB"}, **over)
    page = window.open_session_config(session, "x", "x")
    assert wait_until(lambda: "failed" in page.status.text().lower(), 20)
    return page


def test_the_bar_names_the_pc_and_goes_with_the_next_connect(window, refusing):
    page = open_session(window)
    bar = page.setup_bar
    assert not bar.isHidden() and bar.host == "BENCH-PC"
    assert "BENCH-PC" in bar.button.text()
    page._manual_reconnect()
    assert bar.isHidden()
    page._user_closed = True


def test_no_bar_for_a_pc_that_does_not_answer(window, refusing):
    refusing.clear()
    assert open_session(window).setup_bar.isHidden()


def test_the_bar_names_the_jump_host_and_its_login(window, refusing, monkeypatch):
    page = open_session(window, host="10.0.0.9", user="root", domain="", use_jump=True,
                        jhost="BENCH-PC", juser="tester", jdomain="LAB")
    assert page.setup_bar.host == "BENCH-PC"
    asked = []
    monkeypatch.setattr(window, "setup_ssh_on", lambda *a, **kw: asked.append((a, kw)))
    page.setup_bar.button.click()
    assert asked == [(("BENCH-PC",), {"user": "tester", "domain": "LAB", "page": page})]


def test_a_serial_port_on_that_pc_has_the_bar_too(window, refusing):
    page = open_session(window, type="serial", via_ssh=True, device="COM4")
    assert page.setup_bar.host == "BENCH-PC" and not page.setup_bar.isHidden()


def test_the_toast_is_short_when_the_bar_says_it(window, refusing, monkeypatch):
    told = []
    monkeypatch.setattr(window, "notify", lambda text, *a, **kw: told.append(text))
    open_session(window)
    assert told[-1].endswith("no SSH server is running on BENCH-PC.")


def test_a_long_name_is_whole_in_the_text(qapp):
    bar = ssh_setup.SetupBar()
    bar.offer("bench-pc-017.lab.example.com")
    assert "bench-pc-017.lab.example.com" in bar.text.text()
    assert bar.button.text() == "Set up SSH there…"
    bar.deleteLater()


# ------------------------------------------------------------------ the dialog
@pytest.fixture()
def dialog(qapp, monkeypatch):
    made = []

    def make(reachable, **kw):
        monkeypatch.setattr(ssh_setup, "winrm_answers", lambda host: reachable)
        d = ssh_setup.SetupSshDialog("BENCH-PC", user="tester", domain="LAB", **kw)
        made.append(d)
        d.show()
        assert wait_until(lambda: d.stack.currentWidget() is not d.checking, 10)
        return d
    yield make
    for d in made:
        d.done(0)
        d.deleteLater()


def test_a_pc_that_can_be_set_up_from_here_asks_for_the_password_only(dialog):
    d = dialog(True)
    assert d.stack.currentWidget() is d.form
    assert d.values() == {"host": "BENCH-PC", "user": "tester", "domain": "LAB",
                          "password": "", "port": 22}
    assert not d.install.isEnabled()                      # no password yet
    d.password.setText("pw")
    assert d.install.isEnabled() and d.password.echoMode() == QLineEdit.Password
    d.install.click()
    assert d.result() == d.INSTALL


def test_a_pc_that_cannot_shows_the_way_that_works(dialog, monkeypatch):
    opened, copied = [], []
    monkeypatch.setattr(ssh_setup, "open_remote_desktop", lambda host: opened.append(host))
    monkeypatch.setattr(ssh_setup, "_copy", copied.append)
    d = dialog(False, can_reconnect=True)
    assert d.stack.currentWidget() is d.by_hand
    d.remote_desktop.click()
    d.copy.click()
    assert opened == ["BENCH-PC"]
    assert copied == ["python -m pip install -U nikshbridge\npython -m nikshbridge ssh setup-server"]
    d.reconnect.click()
    assert d.result() == d.RECONNECT


def test_closing_while_it_still_checks_is_safe(qapp, monkeypatch):
    import threading
    go = threading.Event()
    monkeypatch.setattr(ssh_setup, "winrm_answers", lambda host: go.wait(10))
    d = ssh_setup.SetupSshDialog("BENCH-PC")
    d.show()
    assert d.stack.currentWidget() is d.checking
    d.reject()
    go.set()
    assert wait_until(lambda: not d._jobs, 10)
    d.deleteLater()


def test_remote_desktop_gets_the_host_as_one_argument(monkeypatch):
    started = []
    monkeypatch.setattr(ssh_setup.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    ssh_setup.open_remote_desktop("bench pc")
    assert started[0][1:] == ["/v:bench pc"]
    assert started[0][0].lower().endswith("mstsc.exe")


@pytest.mark.parametrize("reachable", [True, False])
def test_nothing_is_cut_off(dialog, reachable):
    d = dialog(reachable)
    page = d.stack.currentWidget()
    needed = max(page.layout().totalHeightForWidth(page.width()), page.layout().minimumSize().height())
    assert needed <= page.height() <= needed + 24          # nor a big empty area
    for button in d.findChildren(QPushButton):
        if button.isVisible():
            assert button.width() >= button.sizeHint().width(), button.text()
    assert d.command.document().size().height() * d.command.fontMetrics().lineSpacing() \
        <= d.command.height() or reachable


# ------------------------------------------------------------------ the window
def test_the_window_installs_with_what_the_dialog_says(window, monkeypatch):
    started = []
    vals = {"host": "BENCH-PC", "user": "u", "domain": "", "password": "p", "port": 22}

    class Dialog:
        INSTALL, RECONNECT = 1, 2

        def __init__(self, host, parent=None, **kw):
            started.append((host, kw))

        def exec(self):
            return self.INSTALL

        def values(self):
            return vals

        def deleteLater(self):
            pass
    monkeypatch.setattr(ssh_setup, "SetupSshDialog", Dialog)
    monkeypatch.setattr(window, "_install_ssh_on", lambda v, page=None: started.append(v))
    window.setup_ssh_on("BENCH-PC", user="u")
    assert started == [("BENCH-PC", {"user": "u", "domain": "", "can_reconnect": False}), vals]


def test_the_session_connects_again_after_the_install(window, refusing, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    page = open_session(window)
    asked = []
    monkeypatch.setattr(page, "_manual_reconnect", lambda: asked.append(1))
    window._on_remote_install_done(True, "Running", "BENCH-PC", page)
    assert asked == [1]

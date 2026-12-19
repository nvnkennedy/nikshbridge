"""Typing around a reconnect. From a bench: "after reconnect sometimes, the typing
does not work", and keys typed while a session reconnected went nowhere without a
word (the log only said "send: the connection is closed"). Against the loopback
server: the link dies and comes back."""
from __future__ import annotations

import socket
import threading
import time

import pytest

pytest.importorskip("pyte")


def wait_until(predicate, timeout=20.0):
    """Wait in an event loop, as the program runs (QTest.qWait starves other threads)."""
    from PySide6.QtCore import QEventLoop, QTimer
    if predicate():
        return True
    deadline = time.monotonic() + timeout
    loop, timer = QEventLoop(), QTimer()

    def look():
        if predicate() or time.monotonic() >= deadline:
            loop.quit()
    timer.timeout.connect(look)
    timer.start(15)
    loop.exec()
    timer.stop()
    return bool(predicate())


class Recorder:
    """A shell for every connection: it echoes what it gets and keeps it."""

    def __init__(self):
        self.got = []                    # one bytearray per connection, in order

    def __call__(self, channel):
        got = bytearray()
        self.got.append(got)

        def run():
            try:
                channel.sendall(b"$ ")
                while True:
                    data = channel.recv(4096)
                    if not data:
                        break
                    got.extend(data)
                    channel.sendall(data)
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()
        return True


@pytest.fixture()
def session(qapp, ssh_server):
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    shell = Recorder()
    ssh_server.server.check_channel_shell_request = shell
    widget = SshSessionWidget({"name": "loop", "host": "127.0.0.1", "port": ssh_server.port,
                               "user": "u", "ignore_hostkey": True}, "good", "")
    widget.recorded = shell
    try:
        yield widget
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(10)
        widget.deleteLater()


def shown(widget):
    return "\n".join(widget.term.screen.display)


def type_in(widget, text):
    from PySide6.QtTest import QTest
    QTest.keyClicks(widget.term, text)


def back(widget, count=2):
    """Connected again: a live writer on the next connection."""
    return wait_until(lambda: widget._writer is not None and not widget._reconnecting
                      and len(widget.recorded.got) >= count)


def connected(widget):
    return wait_until(lambda: "connected" in widget.status.text() and widget.recorded.got
                      and "$" in shown(widget))


def test_what_is_typed_after_a_reconnect_reaches_the_target_and_shows(session, ssh_server):
    assert connected(session)
    ssh_server.transports[0].close()                     # the link goes away
    assert wait_until(lambda: session._reconnecting or len(session.recorded.got) >= 2)
    assert back(session)
    type_in(session, "hello")
    assert wait_until(lambda: b"hello" in session.recorded.got[-1], 5)
    assert wait_until(lambda: "hello" in shown(session), 1.0)


def test_what_is_typed_right_after_opening_shows_at_once(session):
    """The first prompt is there: what is typed shows within a moment, not after the
    start line's hold (up to 3 s)."""
    assert connected(session)
    type_in(session, "hello")
    assert wait_until(lambda: "hello" in shown(session), 1.0)


def test_keys_typed_while_it_reconnects_are_not_sent_later_and_it_says_so(session, ssh_server,
                                                                         monkeypatch):
    assert connected(session)
    said = []
    session.log.connect(said.append)
    held = []
    monkeypatch.setattr(session, "_connect", lambda: held.append(1))   # (it waits, as a host holds it)
    ssh_server.transports[0].close()
    assert wait_until(lambda: held and session._reconnecting)
    session._reconnecting = False        # (a host holding it while the unit is down)
    type_in(session, "reboot\r")
    type_in(session, "x")
    assert wait_until(lambda: "not sent" in shown(session), 2)
    assert shown(session).count("not sent") == 1
    monkeypatch.undo()                                   # the host lets it go on
    session._reconnecting = True
    session._connect()
    assert back(session)
    type_in(session, "ok")
    assert wait_until(lambda: b"ok" in session.recorded.got[-1], 5)
    assert b"reboot" not in session.recorded.got[-1]
    assert not any("connection is closed" in line for line in said)


class QuietProxy:
    """Between a session and the loopback server. ``quiet()``: every link open now
    goes silent both ways and stays open, as a head unit that lost power leaves
    its TCP connection here (on loopback the system answers for the peer, so TCP
    never gives up). Links made after that pass again: the unit is back up."""

    def __init__(self, port):
        self.target = port
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.links, self.sockets = [], []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                near, _ = self.sock.accept()
            except OSError:
                return
            far = socket.create_connection(("127.0.0.1", self.target))
            link = {"quiet": False}
            self.links.append(link)
            self.sockets += [near, far]
            for src, dst in ((near, far), (far, near)):
                threading.Thread(target=self._pump, args=(src, dst, link), daemon=True).start()

    @staticmethod
    def _pump(src, dst, link):
        while True:
            try:
                data = src.recv(65536)
            except OSError:
                return
            if not data:
                return
            if not link["quiet"]:
                try:
                    dst.sendall(data)
                except OSError:
                    return

    def quiet(self):
        for link in self.links:
            link["quiet"] = True

    def close(self):
        for s in [self.sock] + self.sockets:
            try:
                s.close()
            except OSError:
                pass


@pytest.fixture()
def quiet_session(qapp, ssh_server, monkeypatch):
    from shellcentral.gui import qtutil
    from shellcentral.gui import session_widgets as sw
    monkeypatch.setattr(sw, "_NO_ANSWER_S", 0.5, raising=False)
    monkeypatch.setattr(sw, "_LINK_CHECK_S", 1.0, raising=False)
    shell = Recorder()
    ssh_server.server.check_channel_shell_request = shell
    proxy = QuietProxy(ssh_server.port)
    widget = sw.SshSessionWidget({"name": "loop", "host": "127.0.0.1", "port": proxy.port,
                                  "user": "u", "ignore_hostkey": True}, "good", "")
    widget.recorded, widget.proxy = shell, proxy
    try:
        yield widget
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(10)
        widget.deleteLater()
        proxy.close()


def test_a_link_gone_quiet_is_found_when_typing_gets_no_answer(quiet_session):
    """The unit lost power and came back: the old link here is silent, not
    closed. What is typed gets no answer, the link is checked, found dead and
    the session reconnects; what is typed then reaches the unit."""
    session = quiet_session
    assert connected(session)
    session.proxy.quiet()
    type_in(session, "a")
    assert wait_until(lambda: len(session.recorded.got) >= 2, 15)
    assert back(session)
    type_in(session, "hello")
    assert wait_until(lambda: b"hello" in session.recorded.got[-1], 5)


def test_a_live_link_that_does_not_echo_is_left_alone(qapp, ssh_server, monkeypatch):
    """A password typed at a prompt is not echoed: the link answers the check and
    nothing reconnects."""
    from shellcentral.gui import qtutil
    from shellcentral.gui import session_widgets as sw
    monkeypatch.setattr(sw, "_NO_ANSWER_S", 0.5, raising=False)
    monkeypatch.setattr(sw, "_LINK_CHECK_S", 1.0, raising=False)
    checks = []
    alive = sw.SSHHandler._link_alive

    def checked(transport, timeout):
        checks.append(alive(transport, timeout))
        return checks[-1]
    monkeypatch.setattr(sw.SSHHandler, "_link_alive", staticmethod(checked))
    got = bytearray()

    def silent_shell(channel):
        def run():
            try:
                channel.sendall(b"Password: ")
                while True:
                    data = channel.recv(4096)
                    if not data:
                        break
                    got.extend(data)
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()
        return True
    ssh_server.server.check_channel_shell_request = silent_shell
    widget = sw.SshSessionWidget({"name": "loop", "host": "127.0.0.1", "port": ssh_server.port,
                                  "user": "u", "ignore_hostkey": True}, "good", "")
    try:
        assert wait_until(lambda: "connected" in widget.status.text() and "Password" in shown(widget))
        type_in(widget, "secret")
        assert wait_until(lambda: b"secret" in got, 5)
        assert wait_until(lambda: checks == [True], 10)        # it was checked: alive
        assert not wait_until(lambda: "reconnect" in shown(widget), 1)
        assert len(ssh_server.transports) == 1
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(10)
        widget.deleteLater()


def test_a_late_end_of_the_replaced_reader_leaves_the_new_connection_alone(session):
    """A reconnect asked while the old connection still ran (a host, the menu):
    the old reader's end can still be on its way when the new connection is
    up. It once took the new connection down: typing went nowhere right after
    "reconnected", and "connection lost" followed at once."""
    assert connected(session)
    old = session.reader
    session._reconnecting = True         # as a host asks for it
    session._connect()
    assert back(session)
    assert session.reader is not old
    old.closed.connect(session._on_disconnected)    # (its end, still on its way)
    old.closed.emit()
    assert session._writer is not None and not session._reconnecting
    type_in(session, "still here")
    assert wait_until(lambda: b"still here" in session.recorded.got[-1], 5)


# ------------------------------------------------------------------ the lines of a reconnect
_TIME = r"\d\d:\d\d:\d\d"


def test_a_drop_and_the_return_are_one_line_each_with_the_time(session, ssh_server):
    """As in the agreed picture: a rule with "connection lost hh:mm:ss ·
    reconnecting for 30 s", then "reconnected hh:mm:ss · was away m:ss"; a state
    is written once (no dots per try, no brackets)."""
    import re
    assert connected(session)
    ssh_server.transports[0].close()
    assert back(session)
    assert wait_until(lambda: "reconnected" in shown(session) and "was away" in shown(session))
    text = shown(session)
    assert re.search(rf"──── connection lost {_TIME} · reconnecting (in \d+ s, then )?for 30 s ─+",
                     text), text
    assert re.search(rf"──── reconnected {_TIME} · was away \d+:\d\d ─+", text), text
    assert "[reconnected]" not in text and "[connection lost" not in text
    assert text.count("connection lost") == 1 and text.count("reconnected ") == 1
    lines = text.splitlines()
    rule = next(line for line in lines if "connection lost" in line).rstrip()
    assert len(rule) >= session.term.cols - 2           # to the terminal's width
    at = lines.index(next(line for line in lines if "connection lost" in line))
    assert "reconnected" in lines[at + 1]               # no empty line between states


def test_given_up_it_says_ssh_closed_once(session, ssh_server):
    import re
    assert connected(session)
    ssh_server.close()                   # the unit is gone for good
    assert wait_until(lambda: session._reconnecting)
    session._reconnect_until = 0.0       # (its window is over at the next try)
    assert wait_until(lambda: "SSH closed" in shown(session), 30)
    text = shown(session)
    assert re.search(rf"──── SSH closed {_TIME} · Shift\+R reconnects ─+", text), text
    assert "." * 3 not in text.replace("...", "") and text.count("SSH closed") == 1

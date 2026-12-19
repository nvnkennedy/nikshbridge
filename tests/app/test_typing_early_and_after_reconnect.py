"""Typing after a reconnect and right after opening (findings 17.12.: "after reconnect sometimes, the typing does not work";
"typing come into view after opening immediately" = what is typed right after a session opens shows late or is lost).

A reconnect asked for while the link still answers (Reconnect, Shift+R, a host's reconnect) drops the old reader; its late
"closed" must not be taken for the new connection's end. Keys typed before the first shell is there go to it once it is."""

import time

import pytest

from nikshbridge.ssh.gui.session_widgets import SshSessionWidget
from test_worker_sessions import session, text_of  # noqa: F401  (the fixture)


_BACK = "──── reconnected "           # (R5-D: the green rule when the connection is back)


def _after_last(widget):
    text = text_of(widget.term)
    return text[text.rfind(_BACK):]


def _settle(gui, seconds):
    end = time.monotonic() + seconds
    gui(lambda: time.monotonic() >= end, seconds + 5)


def test_a_reconnect_asked_while_the_link_answers_stays_connected_and_takes_typing(session, gui):  # noqa: F811
    widget = session()
    assert gui(lambda: "$" in text_of(widget.term))
    for round_ in range(3):
        widget._manual_reconnect()
        assert gui(lambda: not widget._reconnecting and widget._writer is not None, 30), f"round {round_}: no reconnect"
        _settle(gui, 1.5)            # (a late "closed" of the dropped reader comes within this)
        text = text_of(widget.term)
        after = text[text.rfind(_BACK):]
        assert not widget._reconnecting and "connection lost" not in after, f"round {round_}: {after[-300:]!r}"
        widget._send(f"typed{round_}\r".encode())     # (the made-up server's shell echoes what it gets)
        assert gui(lambda: f"typed{round_}" in _after_last(widget)), f"round {round_}: typing went nowhere"


def test_a_dropped_link_comes_back_once_and_takes_typing(session, gui, ssh_server):  # noqa: F811
    widget = session()
    assert gui(lambda: "$" in text_of(widget.term))
    ssh_server.transports[0].close()                 # the link goes away under the shell
    assert gui(lambda: _BACK in text_of(widget.term), 40)
    _settle(gui, 1.5)
    text = text_of(widget.term)
    assert text.count(_BACK) == 1 and "connection lost" not in text[text.rfind(_BACK):]
    widget._send(b"after\r")
    assert gui(lambda: "after" in _after_last(widget))


def test_keys_typed_before_the_first_shell_reach_it(gui, ssh_session):
    widget = SshSessionWidget(ssh_session, "good", "")
    widget.resize(900, 600)
    widget.show()
    try:
        widget._send(b"early\r")                     # (at once: nothing is connected yet)
        assert gui(lambda: "early" in text_of(widget.term), 30), text_of(widget.term)[-300:]
    finally:
        worker = widget.handler.worker if widget.handler is not None else None
        widget.close_session()
        if worker is not None:
            gui(lambda: not worker.alive)
        widget.deleteLater()


def test_ctrl_c_before_the_first_shell_drops_what_was_typed_ahead(gui, ssh_session):
    widget = SshSessionWidget(ssh_session, "good", "")
    widget.resize(900, 600)
    widget.show()
    try:
        widget._send(b"never\r")
        widget._send(b"\x03")
        assert gui(lambda: widget._writer is not None and "$" in text_of(widget.term), 30)
        _settle(gui, 1.0)
        assert "never" not in text_of(widget.term)
    finally:
        worker = widget.handler.worker if widget.handler is not None else None
        widget.close_session()
        if worker is not None:
            gui(lambda: not worker.alive)
        widget.deleteLater()


def _serial_not_open_yet(monkeypatch):
    from PySide6.QtCore import QThread
    from nikshbridge.ssh.gui import session_widgets as sw

    class NoOpen(QThread):
        ok = sw._SerialConnectThread.ok
        fail = sw._SerialConnectThread.fail

        def __init__(self, *args):
            super().__init__()

        def start(self):
            pass
    monkeypatch.setattr(sw, "_SerialConnectThread", NoOpen)
    return sw.SerialSessionWidget({"name": "s", "device": "COM9", "baud": 115200})


class _Port:
    def __init__(self):
        self.written = bytearray()

    def write_bytes(self, data, safe=None):
        self.written += data
        return len(data)

    def read_available(self):
        time.sleep(0.02)
        return b""

    def close(self):
        pass


@pytest.mark.parametrize("ctrl_c", [False, True])
def test_keys_typed_before_a_serial_port_opens_reach_it(gui, monkeypatch, ctrl_c):
    from nikshbridge.gui import qtutil
    widget = _serial_not_open_yet(monkeypatch)
    try:
        widget._send(b"ver\r")                       # (the port is not open yet)
        if ctrl_c:
            widget._send(b"\x03")
        port = _Port()
        widget._on_open_local(port)
        assert gui(lambda: bytes(port.written) == (b"" if ctrl_c else b"ver\r"), 3) or not ctrl_c, bytes(port.written)
        _settle(gui, 0.3)
        assert bytes(port.written) == (b"" if ctrl_c else b"ver\r")
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()


# ---- a link that goes quiet (a unit that lost power leaves its TCP connection open here), with the engine in its worker ----
class _QuietProxy:
    """Between a session and the made-up server; quiet(): the links open now go silent both ways and stay open. Links made after
    that pass again (the unit is back up)."""

    def __init__(self, port):
        import socket
        import threading
        self.target, self.links, self.sockets = port, [], []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        import socket
        import threading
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


def test_a_quiet_link_is_found_in_the_worker_when_typing_gets_no_answer(gui, ssh_session, ssh_server, monkeypatch):
    from nikshbridge.ssh.gui import session_widgets as sw
    monkeypatch.setattr(sw, "_NO_ANSWER_S", 0.5)
    monkeypatch.setattr(sw, "_LINK_CHECK_S", 1.0)
    proxy = _QuietProxy(ssh_server.port)
    widget = SshSessionWidget(dict(ssh_session, port=proxy.port), "good", "")
    widget.resize(900, 600)
    widget.show()
    try:
        assert gui(lambda: widget._writer is not None and "$" in text_of(widget.term), 30)
        assert widget.handler.worker.process.pid is not None      # (the engine is in its worker)
        proxy.quiet()
        widget._send(b"a")
        assert gui(lambda: _BACK in text_of(widget.term), 40), text_of(widget.term)[-400:]
        _settle(gui, 0.5)
        widget._send(b"hello\r")
        assert gui(lambda: "hello" in _after_last(widget), 10), _after_last(widget)[-300:]
    finally:
        worker = widget.handler.worker if widget.handler is not None else None
        widget.close_session()
        if worker is not None:
            gui(lambda: not worker.alive)
        widget.deleteLater()
        proxy.close()

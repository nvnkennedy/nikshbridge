"""What a host holds for a while (asked for 20.12. by the program NikShBridge is embedded in, which did it by patching Shell Central
inside its own process): `hold_ssh` while a unit is flashed, `reserve_ports` for the serial ports a flash or a test uses, `watch_only`
while a test runs, and `asleep` while the host knows a target is off. With the made-up SSH server and stand-in serial ports: nothing
reaches a real port or target."""

import io
import json
import time

import pytest

from test_typing_early_and_after_reconnect import _Port, _serial_not_open_yet
from test_worker_sessions import session, text_of  # noqa: F401  (the fixture)


class _Out(io.RawIOBase):
    def __init__(self):
        self.lines = []

    def writable(self):
        return True

    def write(self, data):
        for line in bytes(data).decode("utf-8").splitlines():
            self.lines.append(json.loads(line))
        return len(data)

    def reply(self, rid):
        return next((m for m in self.lines if m.get("id") == rid), None)


@pytest.fixture(autouse=True)
def no_holds():
    from nikshbridge.gui.holds import HOLDS
    HOLDS.reset()
    yield HOLDS
    HOLDS.reset()


@pytest.fixture
def bridge(gui, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from nikshbridge.gui import qtutil
    from nikshbridge.gui.control import ControlBridge
    from nikshbridge.gui.embed import NikShBridgeWidget
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("asked the user"))
    widget = NikShBridgeWidget()
    widget.resize(1000, 600)
    widget.show()
    out = _Out()
    b = ControlBridge(widget, out)
    ids = iter(range(1, 10_000))

    def ask(cmd, seconds=20, **args):
        rid = next(ids)
        b._on_line(json.dumps({"id": rid, "cmd": cmd, "args": args}).encode())
        assert gui(lambda: out.reply(rid) is not None, seconds), f"{cmd} was not answered"
        return out.reply(rid)
    b.ask, b.out = ask, out
    yield b
    widget.shutdown()
    assert qtutil.wait_for_teardowns(15)
    assert qtutil.wait_parked(15)
    widget.deleteLater()


def _settle(gui, seconds):
    end = time.monotonic() + seconds
    gui(lambda: time.monotonic() >= end, seconds + 5)


def test_the_four_are_features_a_host_can_see():
    from nikshbridge.gui import control
    assert {"hold_ssh", "reserve_ports", "watch_only", "asleep_hosts"} <= set(control.FEATURES)


# ---- hold_ssh ----
def test_while_ssh_waits_typing_is_not_sent_a_lost_link_waits_and_comes_back_after(session, gui, ssh_server, no_holds):  # noqa: F811
    widget = session()
    assert gui(lambda: "$" in text_of(widget.term))
    assert gui(lambda: isinstance(widget.sftp_page, __import__("nikshbridge.gui.file_browser", fromlist=["x"]).FileBrowser), 20)
    no_holds.set_ssh("the unit is flashed")
    assert not widget.sftp_page.isEnabled(), "its files take copies while SSH waits"
    widget._send(b"held-typing\r")
    assert gui(lambda: "SSH waits: the unit is flashed" in text_of(widget.term))
    _settle(gui, 0.5)
    assert "held-typing" not in text_of(widget.term), "typed while SSH waits and it was sent"
    ssh_server.transports[0].close()                 # the unit restarts under the flash
    assert gui(lambda: widget._writer is None, 20)
    _settle(gui, 4)
    assert not widget._reconnecting and len(ssh_server.transports) == 1, "tried again while SSH waits"
    widget._manual_reconnect()                       # (Shift+R: still waits)
    assert not widget._reconnecting
    no_holds.set_ssh("")
    assert widget.sftp_page.isEnabled()
    assert gui(lambda: widget._writer is not None and not widget._reconnecting, 40), "did not come back after the hold"
    widget._send(b"after-hold\r")
    assert gui(lambda: "after-hold" in text_of(widget.term), 20)


def test_while_ssh_waits_a_host_cannot_open_ssh_but_can_open_a_shell_of_this_pc(bridge, no_holds):
    no_holds.set_ssh("the unit is flashed")
    answer = bridge.ask("connect_ssh", host="192.0.2.10", user="root")
    assert answer["ok"] is False and answer["type"] == "Refused" and "the unit is flashed" in answer["error"], answer
    assert bridge.ask("open_local_terminal")["ok"] is True
    assert bridge.ask("hold_ssh", reason="")["result"]["held"] is False


def test_hold_ssh_answers_which_sessions_wait(bridge, no_holds):
    answer = bridge.ask("hold_ssh", reason="the unit is flashed")
    assert answer["ok"] and answer["result"] == {"held": True, "sessions": []}, answer
    assert no_holds.ssh == "the unit is flashed"
    bad = bridge.ask("hold_ssh", reason=5)
    assert bad["ok"] is False


# ---- reserve_ports ----
def test_a_reserved_port_is_let_go_stays_closed_and_opens_again_after(gui, monkeypatch, no_holds):
    from nikshbridge.gui import qtutil
    widget = _serial_not_open_yet(monkeypatch)
    try:
        port = _Port()
        widget._on_open_local(port)
        assert gui(lambda: widget._writer is not None, 5)
        freed = []
        assert widget.hold_port("the power relay", lambda: freed.append(True)) is True
        assert gui(lambda: freed and widget._released, 5)
        assert "COM9 is released: reserved: the power relay" in text_of(widget.term)
        no_holds.set_ports({"COM9": "the power relay"})
        widget.reopen_port()                         # (the user's or a host's reopen: it stays closed)
        assert widget._released
        assert "stays closed" in text_of(widget.term)
        no_holds.set_ports({})
        widget.let_port_go_back()                    # (the reservation ended: opened again, as reopen_port)
        assert not widget._released
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()


def test_a_new_session_on_a_reserved_port_is_refused_and_another_port_is_not(bridge, no_holds):
    answer = bridge.ask("reserve_ports", ports={"com12": "the flash's adapter"})
    assert answer["ok"] and answer["result"] == {"reserved": ["COM12"], "let_go": []}, answer
    refused = bridge.ask("open_serial", device="COM12")
    assert refused["ok"] is False and refused["type"] == "Refused" and "the flash's adapter" in refused["error"], refused
    from nikshbridge.gui.holds import HOLDS
    assert HOLDS.refusal({"type": "serial", "device": "COM13"}) == ""
    assert HOLDS.refusal({"type": "serial", "device": "COM12", "via_ssh": True}) == ""      # (a port of another PC)
    bad = bridge.ask("reserve_ports", ports=["COM12"])
    assert bad["ok"] is False
    assert bridge.ask("reserve_ports", ports={})["result"] == {"reserved": [], "let_go": []}


def test_the_window_does_not_open_a_session_the_holds_refuse(gui, monkeypatch, no_holds):
    from nikshbridge.gui import main_window
    window = main_window.MainWindow()
    told = []
    monkeypatch.setattr(window, "notify", lambda text, kind="info", **k: told.append((kind, text)))
    try:
        no_holds.set_ports({"COM7": "a test runs on it"})
        assert window.open_session_config({"name": "Boot", "type": "serial", "device": "com7", "baud": 115200}) is None
        assert told and told[-1][0] == "warn" and "a test runs on it" in told[-1][1], told
    finally:
        window.shut_down()
        window.deleteLater()


# ---- watch_only ----
def test_watch_only_takes_no_typing_closes_no_tab_and_opens_nothing(gui, monkeypatch, bridge, no_holds):
    window = bridge.widget.main_window
    told = []
    monkeypatch.setattr(window, "notify", lambda text, kind="info", **k: told.append((kind, text)))
    opened = bridge.ask("open_local_terminal")["result"]["session"]
    assert gui(lambda: opened in bridge._by_id)
    page = bridge._session(opened).widget
    answer = bridge.ask("watch_only", reason="a test runs")
    assert answer["ok"] and answer["result"] == {"watch_only": True}
    window.tabs.tabCloseRequested.emit(window.tabs.indexOf(page))     # (the tab's ×)
    window._close_current_tab() if window.tabs.currentWidget() is page else None    # (Ctrl+W)
    _settle(gui, 0.3)
    assert window.tabs.indexOf(page) >= 0, "the user closed a tab while a test runs"
    assert any("a test runs" in text for _kind, text in told)
    sent = []
    # (the page's own writer stays: replaced, the real one was never closed and outlived the test on CI)
    if page.writer is not None:
        monkeypatch.setattr(page.writer, "send", sent.append)
    if getattr(page, "editor", None) is not None:
        monkeypatch.setattr(page.editor, "feed", sent.append)
    page._on_keys(b"dir\r")
    assert sent == [] and "watch only: a test runs" in text_of(page.term)
    refused = bridge.ask("open_local_terminal")
    assert refused["ok"] is False and refused["type"] == "Refused"
    window.new_session()                             # (the user's New session: not even the dialog)
    assert told[-1][0] == "warn"
    assert bridge.ask("watch_only", reason="")["result"] == {"watch_only": False}
    window.tabs.tabCloseRequested.emit(window.tabs.indexOf(page))
    assert gui(lambda: window.tabs.indexOf(page) < 0, 10)


def test_a_held_session_drops_without_a_card(gui, monkeypatch):
    from PySide6.QtCore import QObject, Signal
    from nikshbridge.gui import main_window

    class Page(QObject):
        connected = Signal(bool, str)
        quiet_drop = True
    window = main_window.MainWindow()
    told = []
    monkeypatch.setattr(window, "notify", lambda text, kind="info", **k: told.append(text))
    try:
        page = Page()
        page.connected.connect(window._on_session_connected)
        page.connected.emit(False, "Disconnected from 192.0.2.10")
        assert told == []
        page.quiet_drop = False
        page.connected.emit(False, "Disconnected from 192.0.2.10")
        assert told == ["Disconnected from 192.0.2.10"]
    finally:
        window.shut_down()
        window.deleteLater()


# ---- asleep ----
def test_asleep_answers_the_hosts_that_sleep(bridge, no_holds):
    answer = bridge.ask("asleep", hosts=["Target-1", "127.0.0.1"], reason="the target is off")
    assert answer["ok"] and answer["result"] == {"asleep": ["127.0.0.1", "target-1"]}, answer
    assert no_holds.asleep_reason("TARGET-1") == "the target is off"
    assert bridge.ask("asleep", hosts=[])["result"] == {"asleep": []}
    bad = bridge.ask("asleep", hosts="127.0.0.1")
    assert bad["ok"] is False


def test_a_target_asleep_is_not_tried_and_shift_r_is_one_reconnect(session, gui, ssh_server, no_holds):  # noqa: F811
    widget = session()
    assert gui(lambda: "$" in text_of(widget.term))
    no_holds.set_asleep(["127.0.0.1"], "the target is off · it reconnects when it is up")
    ssh_server.transports[0].close()                 # the target is switched off
    assert gui(lambda: "the target is off · it reconnects when it is up" in text_of(widget.term), 20)
    _settle(gui, 4)
    assert not widget._reconnecting and len(ssh_server.transports) == 1, "tried again while the target is asleep"
    assert widget.quiet_drop
    widget._manual_reconnect()                       # Shift+R: one reconnect of its own
    assert gui(lambda: widget._writer is not None and not widget._reconnecting, 40), "Shift+R did not reconnect"


def test_a_host_reserves_the_port_of_an_open_session_and_hears_once_it_is_free(gui, monkeypatch, bridge, no_holds):
    from PySide6.QtCore import QThread
    from nikshbridge.ssh.gui import session_widgets as sw

    class NoOpen(QThread):
        ok = sw._SerialConnectThread.ok
        fail = sw._SerialConnectThread.fail
        started_for = []

        def __init__(self, *args):
            super().__init__()
            NoOpen.started_for.append(args[0])

        def start(self):
            pass
    monkeypatch.setattr(sw, "_SerialConnectThread", NoOpen)
    sid = bridge.ask("open_serial", device="COM9")["result"]["session"]
    assert gui(lambda: sid in bridge._by_id)
    page = bridge._session(sid).widget
    page._on_open_local(_Port())
    assert gui(lambda: page._writer is not None, 5)
    answer = bridge.ask("reserve_ports", ports={"COM9": "the flash's adapter"})
    assert answer["ok"] and answer["result"] == {"reserved": ["COM9"], "let_go": [sid]}, answer
    assert page._released and page.handler is None
    refused = bridge.ask("reopen_port", session=sid)
    assert refused["ok"] is False and refused["type"] == "Refused", refused
    NoOpen.started_for.clear()
    assert bridge.ask("reserve_ports", ports={})["result"] == {"reserved": [], "let_go": []}
    assert not page._released and NoOpen.started_for == ["COM9"], "not opened again after the reservation"

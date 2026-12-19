"""A serial session lets go of its port for another program and takes it back;
its tab and its text stay."""

from __future__ import annotations

import threading
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")


from shellcentral.gui import NikShBridgeWidget  # noqa: E402
from shellcentral.gui import session_widgets as sw  # noqa: E402

from test_control import bridge  # noqa: E402,F401 - a fixture


def wait_until(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        qt_pump(10)
    return bool(cond())


class Ports:
    """Stands in for pyserial's world: who has which port."""

    def __init__(self):
        self.owner, self.opened, self.slow = None, 0, threading.Event()
        self.slow.set()


@pytest.fixture()
def ports(monkeypatch):
    world = Ports()

    class Handler:
        def __init__(self, device, **options):
            self.device = device

        def open(self):
            if world.owner is not None:
                raise OSError(f"could not open port {self.device!r}: Access is denied.")
            world.owner = self
            world.opened += 1

        def read_available(self):
            time.sleep(0.01)
            return b"" if world.owner is self else None

        def write_bytes(self, data, safe=False):
            pass

        def close(self):
            world.slow.wait(10)
            if world.owner is self:
                world.owner = None
    monkeypatch.setattr(sw, "SerialHandler", Handler)
    monkeypatch.setattr(sw.intro, "usb_adapter", lambda dev: "")
    return world


@pytest.fixture()
def central(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("asked the user"))
    widget = NikShBridgeWidget()
    widget.resize(900, 500)
    widget.show()
    yield widget
    widget.shutdown(wait=2)
    widget.deleteLater()


@pytest.fixture()
def session(central, ports):
    opened = central.open_serial("COM7")
    assert wait_until(lambda: opened.state == "connected")
    return opened


def test_the_port_is_free_when_it_says_so_and_comes_back(session, ports):
    events = []
    session.disconnected.connect(events.append)
    ports.slow.clear()
    session.release_port("flashing", lambda: events.append("free" if ports.owner is None else "?"))
    qt_pump(50)
    assert session.state == "disconnected" and "free" not in events and len(events) == 1
    ports.slow.set()
    assert wait_until(lambda: "free" in events)
    assert "COM7 is released: flashing" in session.screen_text()
    session.reopen_port()
    assert session.state == "connecting"
    assert wait_until(lambda: session.state == "connected")
    assert ports.opened == 2 and "flashing" in session.screen_text()      # its text stays


def test_wanted_back_before_it_is_closed(session, ports):
    ports.slow.clear()
    session.release_port()
    session.reopen_port()
    qt_pump(50)
    assert ports.opened == 1
    ports.slow.set()
    assert wait_until(lambda: session.state == "connected" and ports.opened == 2)


def test_while_another_program_has_it_the_host_may_ask_again(session, ports):
    failed, done = [], []
    session.failed.connect(failed.append)
    session.release_port(done=lambda: done.append(1))
    assert wait_until(lambda: done)
    ports.owner = "another program"
    session.reopen_port()
    assert wait_until(lambda: failed) and session.state == "failed"
    session.release_port(done=lambda: done.append(2))            # already released
    assert done == [1, 2]
    ports.owner = None
    session.reopen_port()
    assert wait_until(lambda: session.state == "connected")
    session.reopen_port()                                        # open: nothing to do
    assert session.state == "connected" and ports.opened == 2


def test_closing_the_tab_meanwhile(session, ports):
    ports.slow.clear()
    session.release_port()
    session.close()
    ports.slow.set()
    assert wait_until(lambda: ports.owner is None)
    with pytest.raises(RuntimeError):
        session.reopen_port()


def test_only_a_port_of_this_pc(central):
    terminal = central.open_local_terminal()
    with pytest.raises(TypeError, match="not a serial port of this PC"):
        terminal.release_port()


def test_over_the_process_interface(ports, bridge):  # noqa: F811
    """``release_port`` is answered once the port is free."""
    rid = bridge.request("open_serial", device="COM7")
    sid = bridge.out.reply(rid)["result"]["session"]
    assert wait_until(lambda: ports.owner is not None)
    qt_pump(50)
    ports.slow.clear()
    rid = bridge.request("release_port", session=sid, note="flashing")
    qt_pump(50)
    assert bridge.out.reply(rid) is None
    ports.slow.set()
    assert wait_until(lambda: bridge.out.reply(rid) is not None)
    assert bridge.out.reply(rid)["ok"] and ports.owner is None
    rid = bridge.request("reopen_port", session=sid)
    assert bridge.out.reply(rid)["ok"] and wait_until(lambda: ports.owner is not None)

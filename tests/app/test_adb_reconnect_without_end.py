"""An ADB session waits for its device for as long as it is open (ADB Central 1.5.0, acb611e, rebuilt here):
the wait says once that it is long and goes on; a network device is asked over plain TCP before adb; Reconnect
and Shift+R ask at once, from the terminal and from anywhere in the session; a reboot leaves the device a moment.
Made-up devices only (fakedevice.py, a local port): nothing reaches an adb of this PC."""

import socket
import time
import types

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from nikshbridge.adb.gui import device as dt  # noqa: E402
from nikshbridge.adb.results import CommandResult, OperationResult  # noqa: E402
from test_adb_session import device, opened, qapp, wait  # noqa: E402,F401  (the fixtures)


# ---- the wait itself ----
class _Unit:
    """A device in the network: off (its port is closed) until :meth:`on`."""

    def __init__(self):
        held = socket.create_server(("127.0.0.1", 0))
        self.port = held.getsockname()[1]
        held.close()
        self.server, self.said, self.stale = None, [], False
        self.config = types.SimpleNamespace(host="127.0.0.1", port=self.port, adb_server_host=None)

    def on(self):
        self.server = socket.create_server(("127.0.0.1", self.port))

    def off(self):
        if self.server is not None:
            self.server.close()

    def _adb_connect(self, target, timeout, *, cancel=None, **_k):
        self.said.append(("connect", timeout))
        return "already" if self.stale else "connected"

    def _run_global(self, args, **_k):
        self.said.append(tuple(args[:1]))
        self.stale = False

    def get_state(self):
        return "offline" if self.stale else "device"

    def shell(self, command, timeout=None, safe=None):
        return OperationResult(True, "shell", CommandResult(command, 0, "1", "", 0.0))


_MADE = []


@pytest.fixture(autouse=True)
def _ended():
    """(a wait has no end of its own: a failed test must not leave one)"""
    yield
    while _MADE:
        waiting = _MADE.pop()
        waiting.cancel()
        waiting.wait(15000)


def _thread(unit, **kwargs):
    made = dt._ReconnectThread(unit, **{"timeout": 60, "initial_delay": 0, "poll_interval": 0.05, **kwargs})
    _MADE.append(made)
    made.heard = []
    made.done.connect(lambda ok: made.heard.append(ok), Qt.DirectConnection)
    made.long.connect(lambda: made.heard.append("long"), Qt.DirectConnection)
    return made


def _until(done, seconds=10):
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    return done()


def test_a_unit_that_is_off_is_not_asked_by_adb_and_is_back_at_once(qapp):  # noqa: F811
    unit = _Unit()
    waiting = _thread(unit)
    waiting.start()
    time.sleep(0.4)
    assert unit.said == []               # (adb connect to a unit that is off holds on for 20 s)
    unit.on()
    began = time.monotonic()
    assert _until(lambda: waiting.heard == [True])
    assert time.monotonic() - began < 2.5 and unit.said == [("connect", waiting.CONNECT_S)]
    waiting.wait(3000)
    unit.off()


def test_a_connection_adb_still_holds_is_dropped_first(qapp):  # noqa: F811
    unit = _Unit()
    unit.stale = True
    unit.on()
    waiting = _thread(unit)
    waiting.start()
    assert _until(lambda: waiting.heard == [True])
    assert [said[0] for said in unit.said] == ["connect", "disconnect", "connect"]
    waiting.wait(3000)
    unit.off()


def test_the_wait_has_no_end_and_says_once_that_it_is_long(qapp):  # noqa: F811
    unit = _Unit()
    waiting = _thread(unit, timeout=0.2)
    waiting.start()
    assert _until(lambda: waiting.heard == ["long"])
    time.sleep(0.4)
    assert waiting.heard == ["long"] and waiting.isRunning()
    unit.on()
    assert _until(lambda: waiting.heard == ["long", True])
    waiting.wait(3000)
    unit.off()


def test_asked_to_it_tries_at_once_and_ends_when_cancelled(qapp):  # noqa: F811
    unit = _Unit()
    waiting = _thread(unit, poll_interval=30)
    waiting.start()
    time.sleep(0.2)
    unit.on()
    waiting.try_now()
    assert _until(lambda: waiting.heard == [True], 3)
    waiting.wait(3000)
    other = _thread(_Unit(), poll_interval=30)
    other.start()
    time.sleep(0.2)
    began = time.monotonic()
    other.cancel()
    assert other.wait(3000) and time.monotonic() - began < 1.5 and other.heard == []
    unit.off()


# ---- the session around it ----
def _gone(qapp, opened, device):  # noqa: F811
    tab = opened().ready()
    device.unplug()
    tab.says("connection lost")
    wait(qapp, lambda: tab.page._reconnecting and tab.page._rc is not None, "no wait")
    asked = []
    real = tab.page._rc.try_now
    tab.page._rc.try_now = lambda: (asked.append(1), real())
    return tab, asked


def test_shift_r_in_the_terminal_asks_at_once_while_the_session_waits(qapp, opened, device):  # noqa: F811
    tab, asked = _gone(qapp, opened, device)
    QTest.keyClick(tab.page.term, Qt.Key_R, Qt.ShiftModifier)
    wait(qapp, lambda: asked == [1], f"Shift+R did not ask: {tab.lines}")
    assert "asking the device now" in tab.page.status.text()
    device.plug()
    wait(qapp, lambda: tab.links[-1][0] is True, tab.lines, 40)


def test_shift_r_from_elsewhere_in_the_session_asks_too(qapp, opened, device):  # noqa: F811
    tab, asked = _gone(qapp, opened, device)
    button = tab.page.page_bar.reboot_button
    button.setFocus()
    QTest.keyClick(button, Qt.Key_R, Qt.ShiftModifier)
    wait(qapp, lambda: asked == [1], "Shift+R outside the terminal did not ask")
    device.plug()
    wait(qapp, lambda: tab.links[-1][0] is True, tab.lines, 40)


def test_a_long_wait_offers_reconnect_and_goes_on(qapp, opened, device):  # noqa: F811
    tab, asked = _gone(qapp, opened, device)
    tab.page._rc.long.emit()             # (as after 180 s)
    wait(qapp, lambda: "Still waiting" in tab.page.status.text(), tab.page.status.text())
    assert tab.page._reconnecting and tab.page._rc.isRunning()
    assert any("goes on waiting" in line for line in tab.lines)
    assert not any("did not return" in line for line in tab.lines)
    device.plug()
    wait(qapp, lambda: tab.links[-1][0] is True, tab.lines, 40)
    tab.ready()


def test_an_unplugged_device_is_asked_soon_a_rebooting_one_after_a_moment(qapp, opened, device, monkeypatch):  # noqa: F811
    made = []
    real = dt._ReconnectThread.__init__

    def noted(self, handler, timeout=180, **kwargs):
        made.append(kwargs)
        real(self, handler, timeout, **kwargs)
    monkeypatch.setattr(dt._ReconnectThread, "__init__", noted)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    tab = opened().ready()
    device.unplug()
    wait(qapp, lambda: made, "no wait")
    assert made[-1]["initial_delay"] <= 0.5
    device.plug()
    wait(qapp, lambda: tab.links[-1][0] is True, tab.lines, 40)
    tab.ready()
    tab.page.reboot(None)
    wait(qapp, lambda: len(made) == 2, "no wait after the reboot")
    assert made[-1]["initial_delay"] == 3.0


def test_a_capital_r_typed_at_a_live_prompt_is_a_letter(qapp, opened, device):  # noqa: F811
    tab = opened().ready()
    tab.type("echo one\r")
    tab.says("\none")
    tab.type("echo ")
    QTest.keyClick(tab.page.term, Qt.Key_R, Qt.ShiftModifier, 0)     # (QTest gives its text as "r")
    tab.type("ok\r")
    wait(qapp, lambda: "rok" in [line.strip().lower() for line in tab.all_text().splitlines()],
         f"the letter did not reach the shell: {tab.all_text()!r}")
    assert not tab.page._reconnecting

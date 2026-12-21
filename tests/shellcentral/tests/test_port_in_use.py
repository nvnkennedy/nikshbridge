"""A COM port in use by another program: NikShBridge finds the program and
offers to ask it to close, then connects (as a camera in use is offered). It
said only "in use by another application" (bench, 18.12.)."""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from shellcentral.gui import port_holder


def wait_until(predicate, timeout=20.0):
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


def test_a_port_is_found_in_the_serial_port_map():
    ports = {"\\Device\\VCP0": "COM13", "\\Device\\Serial0": "COM1"}
    assert port_holder.device_of("com13", ports) == "\\Device\\VCP0"
    assert port_holder.device_of("COM1", ports) == "\\Device\\Serial0"
    assert port_holder.device_of("COM7", ports) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows' handles")
def test_the_program_that_has_a_device_open_is_found():
    """A program of ours holds a character device open (NUL stands in for a COM
    port, which a test cannot rely on): it is found and named."""
    # (the interpreter itself: a venv's python.exe is a launcher that starts it as a
    # process of its own, and the device would be open in that one)
    child = subprocess.Popen(
        [getattr(sys, "_base_executable", sys.executable), "-c",
         "import sys, time; f = open('NUL', 'w'); print('ready', flush=True); time.sleep(60)"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        assert child.pid in port_holder.holders_of("\\Device\\Null")
        holder = port_holder.describe(child.pid)
        assert holder.pid == child.pid and holder.exe.lower().startswith("python")
        assert holder.name and holder.started
        assert port_holder.is_running(child.pid)
    finally:
        child.kill()
        child.wait(10)
    assert not port_holder.is_running(child.pid)


def test_the_question_names_the_program_and_cancel_comes_first(qapp):
    from shellcentral.gui import session_widgets as sw
    holder = port_holder.Holder(pid=4412, exe="putty.exe", name="PuTTY", started="08:31")
    box, close, retry, cancel = sw._port_in_use_box(None, "COM13", holder)
    assert box.text() == "COM13 is in use by PuTTY"
    assert "putty.exe · PID 4412 · started 08:31 by you" in box.informativeText()
    assert "asked to close like a normal close" in box.informativeText()
    assert close.text() == "Close PuTTY and connect" and retry.text() == "Try again"
    assert box.defaultButton() is cancel and box.escapeButton() is cancel
    box, close, retry, cancel = sw._port_in_use_box(None, "COM13", None)
    assert close is None and "cannot see which" in box.text() + box.informativeText()
    assert box.defaultButton() is cancel


def _refused():
    """A local port open that is refused as Windows refuses a port in use."""
    from PySide6.QtCore import QObject, QTimer, Signal

    class Thread(QObject):
        ok = Signal(object)
        fail = Signal(str)

        def __init__(self, device, baud):
            super().__init__()
            self.device = device

        def start(self):
            QTimer.singleShot(0, lambda: self.fail.emit(
                f"Could not open {self.device} (in use by another program?): access is denied"))

        def isRunning(self):  # noqa: N802 - Qt API
            return False

        def wait(self, *_a):
            return True
    return Thread


def test_close_asks_that_program_to_close_and_connects(qapp, monkeypatch):
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil
    from shellcentral.gui import session_widgets as sw
    holder = port_holder.Holder(pid=4412, exe="putty.exe", name="PuTTY", started="08:31")
    asked, closed, opened = [], [], []
    monkeypatch.setattr(sw, "_SerialConnectThread", _refused())
    monkeypatch.setattr(port_holder, "find_holder", lambda port: holder)
    monkeypatch.setattr(port_holder, "ask_to_close", lambda pid: closed.append(pid) or 1)
    monkeypatch.setattr(port_holder, "is_running", lambda pid: False)
    monkeypatch.setattr(sw, "_ask_port_in_use",
                        lambda parent, dev, found, why=None: asked.append((dev, found)) or "close")
    widget = sw.SerialSessionWidget({"name": "VCPU", "type": "serial", "device": "COM13",
                                     "baud": 115200, "via_ssh": False}, "", "")
    monkeypatch.setattr(widget, "_retry_open", lambda: opened.append(1))
    try:
        assert wait_until(lambda: opened, 10)
        assert asked == [("COM13", holder)] and closed == [4412]
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()


def test_try_again_and_cancel(qapp, monkeypatch):
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil
    from shellcentral.gui import session_widgets as sw
    answers, failed = ["retry", "cancel"], []
    monkeypatch.setattr(sw, "_SerialConnectThread", _refused())
    monkeypatch.setattr(port_holder, "find_holder", lambda port: None)
    monkeypatch.setattr(sw, "_ask_port_in_use", lambda parent, dev, found, why=None: answers.pop(0))
    widget = sw.SerialSessionWidget({"name": "VCPU", "type": "serial", "device": "COM13",
                                     "baud": 115200, "via_ssh": False}, "", "")
    widget.failed.connect(failed.append)
    try:
        assert wait_until(lambda: not answers and failed, 10)   # tried again, refused again
        assert "COM13 in use" in failed[0]
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()

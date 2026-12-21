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


# --------------------------------------------- a port that is not there at all
# (a missing port - the adapter unplugged, the board off, another number - was
# asked about as "in use by another program": the tab took the words "could not
# open", which both errors have, for a port in use. The engine says which.)
def test_the_connect_thread_keeps_the_engines_answer_for_a_missing_port(qapp):
    from shellcentral.gui import session_widgets as sw
    port = "COM250" if os.name == "nt" else "/dev/ttyNOSUCHPORT250"
    thread = sw._SerialConnectThread(port, 115200)
    said = []
    thread.fail.connect(said.append)
    thread.run()                                          # (inline: no thread needed)
    assert said and "no such port" in said[0]
    assert thread.fail_kind == "missing"
    assert isinstance(thread.ports_now, list)             # the ports there are now


def _close(widget):
    from shellcentral.gui import qtutil
    widget.close_session()
    qtutil.wait_for_teardowns(5)
    widget.deleteLater()


def _failing(kind, ports=None, text=None):
    """A local port open that fails as the engine says: *kind* "missing",
    "busy" or "error"."""
    from PySide6.QtCore import QObject, QTimer, Signal
    words = text or {
        "missing": "Could not open {dev} (no such port: unplugged, or another name?): "
                   "could not open port '{dev}': FileNotFoundError(2, 'The system cannot "
                   "find the file specified.', None, 2)",
        "busy": "Could not open {dev} (in use by another program?): could not open port "
                "'{dev}': PermissionError(13, 'Access is denied.', None, 5)",
        "error": "Could not open {dev}: [Errno 13] Permission denied: '{dev}'"}[kind]

    class Thread(QObject):
        ok = Signal(object)
        fail = Signal(str)

        def __init__(self, device, baud):
            super().__init__()
            self.device, self.fail_kind, self.ports_now = device, kind, ports

        def start(self):
            QTimer.singleShot(0, lambda: self.fail.emit(words.format(dev=self.device)))

        def isRunning(self):  # noqa: N802 - Qt API
            return False

        def wait(self, *_a):
            return True
    return Thread


def _serial_tab(monkeypatch, thread):
    from shellcentral.gui import session_widgets as sw
    seen = {"asked": [], "found": [], "failed": [], "log": []}
    monkeypatch.setattr(sw, "_SerialConnectThread", thread)
    monkeypatch.setattr(port_holder, "find_holder",
                        lambda port: seen["found"].append(port) or None)
    monkeypatch.setattr(sw, "_ask_port_in_use",
                        lambda parent, dev, found, why=None: seen["asked"].append(dev) or "cancel")
    widget = sw.SerialSessionWidget({"name": "VCPU", "type": "serial", "device": "COM13",
                                     "baud": 115200, "via_ssh": False}, "", "")
    widget.failed.connect(seen["failed"].append)
    widget.log.connect(seen["log"].append)
    return widget, seen


def test_a_missing_port_is_said_to_be_missing_with_the_ports_there_are(qapp, monkeypatch):
    pytest.importorskip("pyte")
    widget, seen = _serial_tab(monkeypatch, _failing("missing", ["COM3", "COM14"]))
    try:
        assert wait_until(lambda: seen["failed"], 10)
        assert seen["asked"] == [] and seen["found"] == []     # not "in use"
        assert "COM13 not found" in seen["failed"][0]
        line = next(text for text in seen["log"] if "COM13 is not on this PC" in text)
        assert "plug in the adapter" in line and "another number" in line
        assert "serial ports here now: COM3, COM14" in line
        assert "FileNotFoundError(2" in line                  # the OS's own words, logged
        assert widget.status.text() == "COM13 not found"
    finally:
        _close(widget)


def test_a_missing_port_with_no_ports_at_all_says_so(qapp, monkeypatch):
    pytest.importorskip("pyte")
    widget, seen = _serial_tab(monkeypatch, _failing("missing", []))
    try:
        assert wait_until(lambda: seen["failed"], 10)
        assert any("serial ports here now: none" in text for text in seen["log"])
    finally:
        _close(widget)


def test_a_port_in_use_still_asks_about_the_program(qapp, monkeypatch):
    """By the engine's answer: words that say nothing still ask."""
    pytest.importorskip("pyte")
    widget, seen = _serial_tab(monkeypatch, _failing("busy", text="x"))
    try:
        assert wait_until(lambda: seen["asked"], 10)
        assert seen["asked"] == ["COM13"] and seen["found"] == ["COM13"]
    finally:
        _close(widget)


def test_another_open_error_is_shown_as_it_is(qapp, monkeypatch):
    """Neither missing nor in use (a Linux port without the dialout group): the
    error itself, not a question about a program that holds the port."""
    pytest.importorskip("pyte")
    widget, seen = _serial_tab(monkeypatch, _failing("error"))
    try:
        assert wait_until(lambda: seen["failed"], 10)
        assert seen["asked"] == [] and seen["found"] == []
        assert any("Permission denied" in text for text in seen["log"])
    finally:
        _close(widget)

"""A COM port held by a program that does not close when asked (a bench test, 21.12.: COM13 held by MoTTY, MobaXterm's terminal,
"Close MoTTY and connect" pressed several times). The terminal repeated "[COM13 is in use by another application]" / "MoTTY
(PID 29720) is asked to close; COM13 opens once it has" with no reason, and MoTTY never closed: the windows asked were counted and
the count ignored (MoTTY has none of its own: it is shown inside MobaXterm), and after 10 s the port was tried again whatever had
happened. Now the reason is said and the question comes back with "End MoTTY (PID n) and connect", by its number only.

No real COM port and no program of the user's: stand-ins, and programs this test starts itself."""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from nikshbridge.gui import port_holder

MOTTY = port_holder.Holder(pid=29720, exe="MoTTY.exe", name="MoTTY", started="18.12. 10:53", created=133780000000000000)
MOBAXTERM = port_holder.Holder(pid=777, exe="MobaXterm.exe", name="MobaXterm", started="18.12. 10:50", created=133779990000000000)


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


@pytest.fixture
def serial(app, monkeypatch):
    """A serial tab whose port is refused, held by MoTTY; the questions it asks answered from *answers*."""
    pytest.importorskip("pyte")
    from nikshbridge.gui import qtutil
    from nikshbridge.ssh.gui import session_widgets as sw
    made = []

    def make(answers, asked_to_close=0, runs=True, host=MOBAXTERM, cannot_end="", opens=False):
        state = {"asked": [], "closed": [], "opened": [], "ended": [], "failed": [], "lines": [], "front": []}
        monkeypatch.setattr(sw, "_SerialConnectThread", _refused())
        monkeypatch.setattr(port_holder, "find_holder", lambda port: MOTTY)
        monkeypatch.setattr(port_holder, "ask_to_close", lambda pid: state["closed"].append(pid) or asked_to_close)
        monkeypatch.setattr(port_holder, "is_running", lambda pid: runs)
        monkeypatch.setattr(port_holder, "host_of", lambda holder: host)
        monkeypatch.setattr(port_holder, "bring_to_front", lambda pid: state["front"].append(pid) or True)
        monkeypatch.setattr(port_holder, "end", lambda holder: state["ended"].append(holder) or cannot_end)
        monkeypatch.setattr(sw, "_CLOSE_WAIT_S", 0.3)

        def ask(parent, dev, holder, why=None):
            state["asked"].append((dev, holder, why))
            return answers.pop(0) if answers else "cancel"
        monkeypatch.setattr(sw, "_ask_port_in_use", ask)
        widget = sw.SerialSessionWidget({"name": "VCPU", "type": "serial", "device": "COM13",
                                         "baud": 115200, "via_ssh": False}, "", "")
        widget.failed.connect(state["failed"].append)
        widget.log.connect(state["lines"].append)
        if not opens:                            # (else the port is tried again for real: refused again)
            monkeypatch.setattr(widget, "_retry_open", lambda: state["opened"].append(1))
        made.append(widget)
        widget.state = state
        return widget
    yield make
    for widget in made:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()


def _shown(widget):
    screen = widget.term.screen
    return "\n".join(screen.row_text(i).rstrip() for i in range(len(screen.history.top) + screen.lines))


def test_a_program_with_no_window_of_its_own_is_named_with_the_program_it_runs_in(serial):
    widget = serial(["close", "cancel"], asked_to_close=0)
    state = widget.state
    start = time.monotonic()
    assert wait_until(lambda: state["failed"], 10), state["asked"]
    assert time.monotonic() - start < 5                       # (nothing to wait 10 s for: nothing was asked)
    assert state["closed"] == [29720] and state["opened"] == [] and len(state["asked"]) == 2
    assert state["asked"][1][2] == ("MoTTY has no window that NikShBridge can close",
                                    "It runs inside MobaXterm (MobaXterm.exe · PID 777): close COM13 there, then Try again.")
    assert state["front"] == [777]                            # (MobaXterm comes to the front)
    assert wait_until(lambda: "[MoTTY (PID 29720) has no window to close: It runs inside MobaXterm" in _shown(widget), 5)


def test_a_program_without_a_window_and_no_known_host_is_told_plainly(serial):
    widget = serial(["close", "cancel"], asked_to_close=0, host=None)
    assert wait_until(lambda: widget.state["failed"], 10)
    assert widget.state["asked"][1][2] == ("MoTTY has no window that NikShBridge can close", "Close it yourself, then Try again.")
    assert widget.state["front"] == []


def test_a_program_that_does_not_close_in_time_is_said_so_and_not_tried_blindly(serial):
    widget = serial(["close", "cancel"], asked_to_close=1, runs=True)
    state = widget.state
    assert wait_until(lambda: state["failed"], 10), state["asked"]
    assert state["opened"] == [] and len(state["asked"]) == 2
    headline, info = state["asked"][1][2]
    assert headline == "MoTTY did not close in 0.3 s"
    assert info == "It may be asking something in its own window (brought to the front): answer it there, then Try again."
    assert state["front"] == [29720]
    assert wait_until(lambda: "[MoTTY (PID 29720) did not close in 0.3 s]" in _shown(widget), 5)


def test_try_again_after_a_failed_close_asks_with_the_reason_again(serial):
    widget = serial(["close", "retry", "cancel"], asked_to_close=0, opens=True)
    state = widget.state
    assert wait_until(lambda: state["failed"], 10), state["asked"]
    assert len(state["asked"]) == 3 and state["asked"][2][2] == state["asked"][1][2]     # (not Close again: End, with why)


def test_end_ends_that_one_program_by_its_number_and_connects(serial):
    widget = serial(["close", "end"], asked_to_close=0)
    state = widget.state
    assert wait_until(lambda: state["opened"], 10), state["asked"]
    assert state["ended"] == [MOTTY]                          # (the holder found: its PID and its start)
    assert any("MoTTY (PID 29720)" in line and "ended" in line for line in state["lines"])
    assert wait_until(lambda: "[MoTTY (PID 29720) is ended; COM13 opens once it is gone]" in _shown(widget), 5)


def test_a_program_that_cannot_be_ended_is_said_so_and_not_tried_again(serial):
    widget = serial(["close", "end"], asked_to_close=0, cannot_end="Windows refused (error 5)")
    state = widget.state
    assert wait_until(lambda: state["failed"], 10), state["asked"]
    assert state["opened"] == [] and len(state["asked"]) == 2
    assert wait_until(lambda: "[could not end MoTTY (PID 29720): Windows refused (error 5)]" in _shown(widget), 5)


def test_a_program_that_closes_is_connected_to_as_before(serial):
    widget = serial(["close"], asked_to_close=1, runs=False)
    assert wait_until(lambda: widget.state["opened"], 10)
    assert len(widget.state["asked"]) == 1 and widget.state["ended"] == []


def test_the_question_after_a_failed_close_offers_end_by_pid(app):
    from nikshbridge.ssh.gui import session_widgets as sw
    why = ("MoTTY did not close in 10 s",
           "It may be asking something in its own window (brought to the front): answer it there, then Try again.")
    box, end, retry, cancel = sw._port_in_use_box(None, "COM13", MOTTY, why=why)
    assert box.text() == "MoTTY did not close in 10 s"
    assert box.informativeText() == (why[1] + "\n\nEnd MoTTY ends that one program at once (PID 29720), as Task Manager does: "
                                     "what it has open there is lost.")
    assert end.text() == "End MoTTY (PID 29720)" and retry.text() == "Try again"
    assert not any(b.text().startswith("Close") for b in box.buttons())
    assert box.defaultButton() is cancel and box.escapeButton() is cancel
    box.deleteLater()


def test_a_program_whose_start_is_not_known_is_never_ended_nor_kept(serial, monkeypatch):
    """Without its start time NikShBridge cannot tell later whether the number is still that program: no End, and its reason is
    not kept (Try again asks the normal question)."""
    unknown = port_holder.Holder(pid=29720, exe="MoTTY.exe", name="MoTTY", started="", created=0)
    monkeypatch.setattr(port_holder, "find_holder", lambda port: unknown)
    widget = serial(["close", "retry", "cancel"], asked_to_close=0, opens=True)
    monkeypatch.setattr(port_holder, "find_holder", lambda port: unknown)
    state = widget.state
    assert wait_until(lambda: state["failed"], 10), state["asked"]
    assert len(state["asked"]) == 3 and state["asked"][1][2] and state["asked"][2][2] is None


def test_the_reason_box_has_no_end_for_a_program_whose_start_is_not_known(app):
    from nikshbridge.ssh.gui import session_widgets as sw
    unknown = port_holder.Holder(pid=29720, exe="MoTTY.exe", name="MoTTY", started="", created=0)
    why = ("MoTTY has no window that NikShBridge can close", "Close it yourself, then Try again.")
    box, end, retry, cancel = sw._port_in_use_box(None, "COM13", unknown, why=why)
    assert end is None and box.informativeText() == "Close it yourself, then Try again."
    assert [b.text() for b in box.buttons() if b is not cancel] == ["Try again"]
    box.deleteLater()


# ---- the real calls, on programs this test starts itself ----
def _sleeper():
    # (the interpreter itself: a venv's python.exe is a launcher that starts it as a process of its own)
    child = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c",
                              "import time; print('ready', flush=True); time.sleep(60)"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert child.stdout.readline().strip() == "ready"
    return child


@pytest.mark.skipif(os.name != "nt", reason="Windows' processes")
def test_a_program_without_windows_is_not_asked_and_its_parent_is_found():
    child = _sleeper()
    try:
        holder = port_holder.describe(child.pid)
        assert holder.created
        assert port_holder.ask_to_close(child.pid) == 0         # (it has no window)
        assert port_holder._Win().parent_of(child.pid) == os.getpid()      # (it runs under this test)
        assert port_holder.host_of(holder) is None                # (which has no window, and is not a host to name)
    finally:
        child.kill()
        child.wait(10)


@pytest.mark.skipif(os.name != "nt", reason="Windows' processes")
def test_end_ends_only_the_program_that_was_found():
    child = _sleeper()
    try:
        holder = port_holder.describe(child.pid)
        other = port_holder.Holder(pid=holder.pid, exe=holder.exe, name=holder.name, started=holder.started,
                                   created=holder.created + 1)
        assert "another program" in port_holder.end(other)        # (the number now belongs to another program)
        assert port_holder.is_running(child.pid)
        assert port_holder.end(holder) == ""
        assert not port_holder.is_running(child.pid)
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(10)


@pytest.mark.skipif(os.name != "nt", reason="Windows' processes")
def test_end_refuses_a_program_whose_start_is_not_known():
    child = _sleeper()
    try:
        holder = port_holder.describe(child.pid)
        unknown = port_holder.Holder(pid=holder.pid, exe=holder.exe, name=holder.name, started="", created=0)
        assert "start is not known" in port_holder.end(unknown)
        assert port_holder.is_running(child.pid)
    finally:
        child.kill()
        child.wait(10)


# ---- a port that is not there (the user, 21.12., asked through Shell Central's finding: an unplugged adapter, a board that is
# off, a new COM number was said as "in use by another program - NikShBridge cannot see which") ----
_MISSING = ("Could not open COM250 (no such port: unplugged, or another name?): could not open port 'COM250': "
            "FileNotFoundError(2, 'The system cannot find the file specified.', None, 2)")


def _refused_with(message):
    from PySide6.QtCore import QObject, QTimer, Signal

    class Thread(QObject):
        ok = Signal(object)
        fail = Signal(str)

        def __init__(self, device, baud):
            super().__init__()

        def start(self):
            QTimer.singleShot(0, lambda: self.fail.emit(message))

        def isRunning(self):  # noqa: N802 - Qt API
            return False

        def wait(self, *_a):
            return True
    return Thread


def test_a_port_that_is_not_there_is_said_so_and_no_program_is_looked_for(app, monkeypatch):
    pytest.importorskip("pyte")
    from nikshbridge.gui import qtutil
    from nikshbridge.ssh.gui import session_widgets as sw
    asked, looked, failed = [], [], []
    monkeypatch.setattr(sw, "_SerialConnectThread", _refused_with(_MISSING))
    monkeypatch.setattr(port_holder, "find_holder", lambda port: looked.append(port))
    monkeypatch.setattr(sw, "_ask_port_in_use", lambda *a, **k: asked.append(a) or "cancel")
    widget = sw.SerialSessionWidget({"name": "Board", "type": "serial", "device": "COM250", "baud": 115200, "via_ssh": False},
                                    "", "")
    widget.failed.connect(failed.append)
    try:
        assert wait_until(lambda: failed, 10)
        assert asked == [] and looked == []
        assert failed == ["Board: COM250 is not there (unplugged, or another name?)"]
        screen = widget.term.screen
        shown = "\n".join(screen.row_text(i) for i in range(len(screen.history.top) + screen.lines))
        assert "[COM250 is not there: unplugged, or another name?]" in shown and "in use" not in shown
        assert widget.status.text() == "COM250 is not there"
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()


def test_a_port_in_use_is_still_asked_about(app, monkeypatch):
    pytest.importorskip("pyte")
    from nikshbridge.gui import qtutil
    from nikshbridge.ssh.gui import session_widgets as sw
    asked = []
    monkeypatch.setattr(sw, "_SerialConnectThread", _refused_with(
        "Could not open COM13 (in use by another program?): could not open port 'COM13': PermissionError(13, 'Access is denied.')"))
    monkeypatch.setattr(port_holder, "find_holder", lambda port: None)
    monkeypatch.setattr(sw, "_ask_port_in_use", lambda *a, **k: asked.append(a[1]) or "cancel")
    widget = sw.SerialSessionWidget({"name": "Board", "type": "serial", "device": "COM13", "baud": 115200, "via_ssh": False},
                                    "", "")
    try:
        assert wait_until(lambda: asked, 10) and asked == ["COM13"]
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()

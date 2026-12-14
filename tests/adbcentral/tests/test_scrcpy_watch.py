"""An embedded scrcpy that stops answering is taken away.

Its window shares one input queue with NikShBridge (and with a host program
around it), so while it hangs, nobody's mouse or keyboard does anything.  No
single call of NikShBridge waits for it (test_hung_scrcpy_window), but nothing
ended it either: the input stayed blocked for as long as it hung.  The watch
(gui/scrcpy_watch) ends that one process after about four silent seconds; a
scrcpy that is only busy, or that waits for a busy NikShBridge, is left alone.

The stand-in for scrcpy is a real, hidden window of another process.  No adb,
scrcpy or device is used.
"""

import os
import subprocess
import sys
import threading
import time

import pytest

pytest.importorskip("PySide6")

import adbcentral.gui.mirror_panel as mp  # noqa: E402
from adbcentral.gui import scrcpy_watch  # noqa: E402
from test_hung_scrcpy_window import _StandIn, parent_window  # noqa: E402,F401

real_windows = pytest.mark.skipif(os.name != "nt", reason="Win32 windows of another process")


class _Session:
    """The scrcpy session of the stand-in window's process."""

    log_path = None

    def __init__(self, stand_in):
        self.proc = stand_in.proc
        self.pid = self.proc.pid
        self.stops = []

    @property
    def running(self):
        return self.proc.poll() is None

    def read_log(self):
        return ""

    def wait(self, timeout=None):
        return self.proc.wait(timeout)

    def stop(self, timeout=5.0):
        self.stops.append(timeout)
        if timeout:
            try:
                self.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                pass
        self.proc.kill()
        self.proc.wait(5)


@pytest.fixture
def stand_in():
    made = []

    def start():
        window = _StandIn()
        made.append(window)
        if not window.hwnd:
            pytest.skip("no window could be created in this session")
        return window

    mp._silent_until.clear()
    yield start
    for window in made:
        if window.proc.poll() is None:
            window.proc.kill()  # (one may still hang)
            window.proc.wait(5)
    mp._silent_until.clear()


def _until(done, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if done():
            return True
        time.sleep(0.02)
    return done()


@real_windows
def test_a_hung_scrcpy_is_ended_and_the_others_are_left_alone(stand_in):
    hung, healthy = stand_in(), stand_in()
    kept = []
    first = scrcpy_watch.watch(_Session(hung), hung.hwnd, keep_log=lambda s: kept.append(s) or "log")
    second = scrcpy_watch.watch(_Session(healthy), healthy.hwnd)
    try:
        hung.hang(60)
        began = time.monotonic()
        assert _until(lambda: first.ended)
        took = time.monotonic() - began
        assert scrcpy_watch.HUNG_S - 0.5 < took < scrcpy_watch.HUNG_S + 4, took
        assert first.hung and first.kept_log == "log" and kept == [first.session]
        assert first.session.stops == [0]  # ended, not asked
        assert not first.session.running
        assert second.session.running and not second.hung and not second.session.stops
    finally:
        scrcpy_watch.unwatch(first)
        scrcpy_watch.unwatch(second)


@real_windows
def test_a_busy_scrcpy_is_left_alone(stand_in):
    """It handles a message only now and then, or stands still for less than
    the watch allows: it is healthy."""
    slow, short = stand_in(), stand_in()
    entries = [scrcpy_watch.watch(_Session(slow), slow.hwnd),
               scrcpy_watch.watch(_Session(short), short.hwnd)]
    try:
        for _ in range(10):
            slow.proc.stdin.write("hang 0.7\n")
        slow.proc.stdin.flush()
        short.hang(2.5)
        time.sleep(7.5)
        assert all(e.session.running and not e.hung for e in entries)
    finally:
        for entry in entries:
            scrcpy_watch.unwatch(entry)


@real_windows
def test_a_scrcpy_whose_parent_window_is_busy_is_left_alone(stand_in, parent_window):  # noqa: F811
    """NikShBridge's own thread stands still: that is not scrcpy's fault."""
    window = stand_in()
    mp._reparent(window.hwnd, parent_window, 300, 200)
    entry = scrcpy_watch.watch(_Session(window), window.hwnd)
    try:
        time.sleep(scrcpy_watch.HUNG_S + 2.5)  # (no message of this thread is handled)
        assert entry.session.running and not entry.hung
    finally:
        scrcpy_watch.unwatch(entry)
        window.quit()


@real_windows
def test_a_screen_that_was_stopped_meanwhile_is_no_longer_watched(stand_in):
    window = stand_in()
    entry = scrcpy_watch.watch(_Session(window), window.hwnd)
    window.hang(60)
    time.sleep(2.0)
    scrcpy_watch.unwatch(entry)
    time.sleep(scrcpy_watch.HUNG_S)
    assert not entry.hung and entry.session.running and not entry.session.stops


@real_windows
def test_nothing_runs_once_no_screen_is_embedded(stand_in):
    window = stand_in()
    entry = scrcpy_watch.watch(_Session(window), window.hwnd)
    names = [t.name for t in threading.enumerate()]
    assert names.count("nikshbridge-scrcpy-watch") == 1
    scrcpy_watch.unwatch(entry)
    assert _until(lambda: "nikshbridge-scrcpy-watch" not in [
        t.name for t in threading.enumerate()], 3.0)


def test_a_pc_that_slept_says_nothing_about_scrcpy(monkeypatch):
    """The silence starts anew after a question that took far too long."""
    clock = [0.0]
    asked = []

    def answers(_hwnd, timeout_ms):
        asked.append(timeout_ms)
        clock[0] += 3600.0 if len(asked) == 2 else timeout_ms / 1000.0
        return len(asked) == 5  # (three silent ones after the sleep, then an answer)

    monkeypatch.setattr(scrcpy_watch, "answers", answers)
    monkeypatch.setattr(scrcpy_watch.time, "monotonic", lambda: clock[0])
    assert scrcpy_watch.hangs(1) is False
    assert len(asked) == 5


@real_windows
def test_letting_the_mouse_through_never_waits_for_a_hung_scrcpy(stand_in, parent_window):  # noqa: F811
    """Ctrl over the picture (zoom and pan): EnableWindow waits for the window."""
    window = stand_in()
    mp._reparent(window.hwnd, parent_window, 300, 200)
    window.hang(3)
    began = time.monotonic()
    assert mp._let_mouse_through(window.hwnd, True) is False
    assert time.monotonic() - began < 1.0
    window.wait_awake()


@real_windows
def test_stopping_a_hung_embedded_screen_frees_the_input_in_seconds(stand_in, parent_window):  # noqa: F811
    window = stand_in()
    mp._reparent(window.hwnd, parent_window, 300, 200)
    window.hang(60)
    session, ended = _Session(window), []
    worker = mp._MirrorStopThread(session, window_title=None, window_handle=window.hwnd)
    worker.done.connect(ended.append, mp.Qt.DirectConnection)
    began = time.monotonic()
    worker.run()
    assert time.monotonic() - began < 9.0
    assert session.stops == [0] and not session.running and ended == [False]


@real_windows
def test_a_recorder_that_stalls_for_seconds_is_left_to_finish(stand_in, parent_window):  # noqa: F811
    """Ended, its MP4 has no index.  Watched, and while it is being stopped."""
    watched, stopped = stand_in(), stand_in()
    mp._reparent(stopped.hwnd, parent_window, 300, 200)
    entry = scrcpy_watch.watch(_Session(watched), watched.hwnd,
                               limit=scrcpy_watch.HUNG_RECORDING_S)
    try:
        for window in (watched, stopped):
            window.hang(7)
        session = _Session(stopped)
        stopped.proc.stdin.write("quit\n")  # (its window closes once it answers)
        stopped.proc.stdin.flush()
        worker = mp._RecWaitThread(session, window_title=None, window_handle=stopped.hwnd)
        worker.run()
        assert 0 not in session.stops  # never ended without being asked
        time.sleep(2)
        assert entry.session.running and not entry.hung
    finally:
        scrcpy_watch.unwatch(entry)


@pytest.mark.parametrize("took", [0.0, 2.0, 2.9])
def test_only_a_question_that_ran_into_its_timeout_counts_as_silence(monkeypatch, took):
    """A PC slow to wake gives answers seconds late; a window that cannot be
    asked fails at once."""
    clock, asked = [0.0], []

    def answers(_hwnd, _timeout_ms):
        asked.append(1)
        clock[0] += took
        return False

    monkeypatch.setattr(scrcpy_watch, "answers", answers)
    monkeypatch.setattr(scrcpy_watch.time, "monotonic", lambda: clock[0])
    assert scrcpy_watch.hangs(1, wanted=lambda: len(asked) < 12) is False


# ---- the panel, with a watched entry made by hand ------------------------------
class _Dispatcher:
    def submit(self, fn, *, on_done=None, on_fail=None, priority=10):
        return True

    def stop(self):
        pass


class _Runs:
    log_path = None
    running = True
    pid = 4242

    def read_log(self):
        return ""

    def stop(self, timeout=None):
        self.running = False


@pytest.fixture
def panel(qapp):
    made = mp.MirrorPanel(type("H", (), {"serial": "s", "config": None})(), {"name": "s"},
                          dispatcher=_Dispatcher())
    made.logged = []
    made.log.connect(made.logged.append)
    yield made
    made._scrcpy = None
    made.close_panel()
    made.deleteLater()


def _hung(panel):
    panel._scrcpy, panel._embed_on, panel._launch_spec = _Runs(), True, {"display_id": None}
    panel._became_ready = True
    entry = scrcpy_watch.Watched(panel._scrcpy, 0)
    entry.hung = True
    panel._watched = entry
    panel._refresh_buttons()
    return entry


def test_the_panel_says_that_scrcpy_was_closed_and_starts_nothing(panel):
    entry = _hung(panel)
    panel._scrcpy.running = False  # its end is seen before the watch is done…
    panel._check_alive()
    assert panel._scrcpy is not None  # …and is not taken for a screen that ended
    entry.kept_log, entry.ended = "C:/logs/scrcpy-hung.log", True
    panel._check_alive()
    assert panel.status.text() == (
        "scrcpy stopped answering and was closed. Start shows the screen again.")
    assert not panel.is_active() and panel.ended_how() == "hung"
    assert any("scrcpy-hung.log" in line for line in panel.logged)


def test_an_end_the_watch_made_during_the_look_is_still_told_as_one(panel):
    entry = _hung(panel)
    entry.hung = False

    class Ends(_Runs):
        @property
        def running(self):  # the watch ends it just before the panel asks
            entry.hung = entry.ended = True
            return False

    panel._scrcpy = Ends()
    panel._start_t = time.time() - 60
    panel._check_alive()
    assert panel.ended_how() == "hung" and "stopped answering" in panel.status.text()


def test_a_recording_is_watched_with_more_patience(panel, monkeypatch):
    limits = []
    monkeypatch.setattr(scrcpy_watch, "watch", lambda *a, limit=None, **k: limits.append(limit))
    panel._watch_child()
    panel._rec_mode = "integrated"
    panel._watch_child()
    panel._rec_mode = None
    assert limits == [None, scrcpy_watch.HUNG_RECORDING_S]


@pytest.mark.parametrize("data, said", [
    (b"", "saved no data"),
    (b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64, "cut short"),
])
def test_a_recording_in_a_hung_scrcpy_is_reported_for_what_it_is(panel, tmp_path, data, said):
    path = tmp_path / "rec.mp4"
    path.write_bytes(data)
    entry = _hung(panel)
    panel._recording, panel._rec_mode = True, "integrated"
    panel._rec_path, panel._rec_overwrites = str(path), None
    entry.ended = True
    panel._check_alive()
    assert said in panel.status.text() and "stopped answering" in panel.status.text()
    assert not panel._recording and not panel._record_finalizing and panel._rec_mode is None
    assert path.read_bytes() == data  # what there is stays
    assert not panel.wants_screen()


# ---- with real windows: the whole way, from the launch to the status line ------
_REAL_WINDOWS = r'''
import os, sys, time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
sys.path.insert(0, os.path.join(os.getcwd(), "tests"))
import adbcentral.gui.mirror_panel as mp
from test_hung_scrcpy_window import _StandIn
from test_scrcpy_watch import _Session

app = QApplication([])
top = QWidget()
top.setAttribute(Qt.WA_DontShowOnScreen, True)
panel = mp.MirrorPanel(type("Handler", (), {"serial": "s", "config": None})(), {"name": "s"})
QVBoxLayout(top).addWidget(panel)
top.resize(900, 700)
top.show()
app.processEvents()
stand_in = _StandIn()
if not stand_in.hwnd or app.platformName() != "windows":
    print("no windows here", flush=True)
    stand_in.proc.kill()
    sys.exit(0)
mp._window_ready = lambda hwnd: bool(hwnd)  # (the stand-in is never shown)
panel._win_title = "scrcpy stand-in"
mp._find_window = lambda title: stand_in.hwnd
session = _Session(stand_in)
panel._launch_spec = {"display_id": None}
panel._on_mirror_launched(session, True)
hung_at = [0.0]
beats, longest = [time.monotonic()], [0.0]


def beat():
    now = time.monotonic()
    longest[0] = max(longest[0], now - beats[0])
    beats[0] = now
    if panel._child_hwnd and not hung_at[0]:
        stand_in.hang(60)
        hung_at[0] = beats[0] = time.monotonic()
    ended = hung_at[0] and "stopped answering" in panel.status.text()
    if ended or now - began > 20:
        print("embedded:", bool(hung_at[0]), flush=True)
        print("ended after: %.2f" % (now - hung_at[0]), flush=True)
        print("process gone:", not session.running, flush=True)
        print("longest stall: %.3f" % longest[0], flush=True)
        stand_in.proc.kill()
        app.quit()


began = time.monotonic()
heart = QTimer()
heart.timeout.connect(beat)
heart.start(20)
app.exec()
os._exit(0)
'''


@real_windows
def test_a_hung_embedded_scrcpy_is_gone_within_seconds(tmp_path):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, QT_QPA_PLATFORM="windows", PYTHONPATH=root, HOME=str(tmp_path),
               USERPROFILE=str(tmp_path), NIKSHBRIDGE_AUTO_FETCH="0", NIKSHBRIDGE_NO_LAUNCHER="1")
    done = subprocess.run([sys.executable, "-c", _REAL_WINDOWS], cwd=root, env=env,
                          capture_output=True, text=True, timeout=120)
    if "no windows here" in done.stdout:
        pytest.skip("no window could be created in this session")
    lines = dict(line.split(": ", 1) for line in done.stdout.splitlines() if ": " in line)
    assert lines.get("embedded") == "True", (done.stdout, done.stderr)
    assert lines["process gone"] == "True", done.stdout
    assert float(lines["ended after"]) < scrcpy_watch.HUNG_S + 5, done.stdout
    assert float(lines["longest stall"]) < 2.5, done.stdout

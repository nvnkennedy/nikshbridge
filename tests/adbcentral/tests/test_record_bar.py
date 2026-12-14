"""The red bar over the screen while it is recorded (gui/record_bar.py), and
what a host program is told of a recording (recording_started, recording_stopped).

Headless: no adb, scrcpy or device; a scrcpy start is noted and never runs."""
import time
import types

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget  # noqa: E402

from adbcentral.gui import busy, control_api, embedding  # noqa: E402
from adbcentral.gui import mirror_panel as mp, record_bar as rb  # noqa: E402

FINISHED = b"\x00\x00\x00\x08ftyp" + b"\x00\x00\x00\x08moov"  # an MP4 its recorder closed
CUT = b"\x00\x00\x00\x08ftyp" + b"\x00\x00\x00\x00mdat12345678"  # one it could not


def _pump(app, until, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.005)
    return False


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _Session:
    log_path, pid = None, 4711

    def __init__(self):
        self.running, self.log = True, ""

    def read_log(self):
        return self.log

    def stop(self, **_k):
        self.running = False

    def wait(self, timeout=None):
        self.running = False
        return 0


@pytest.fixture
def rec(qapp, monkeypatch, tmp_path):
    """The scrcpy starts and the workers that close a recording, in lists;
    the events a host would be sent; the file the user picked."""
    ns = types.SimpleNamespace(launches=[], closes=[], events=[], path=str(tmp_path / "drive.mp4"))

    class _Worker:
        def __init__(self, *args, **_k):
            self.args, self.done, self.fail = args, _Signal(), _Signal()

        def start(self):
            pass

        cancel = start

        def isRunning(self):
            return False

        def isFinished(self):
            return True

    def worker(kept):
        class Made(_Worker):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                kept.append(self)
        return Made

    monkeypatch.setattr(mp, "_MirrorLaunchThread", worker(ns.launches))
    monkeypatch.setattr(mp, "_RecWaitThread", worker(ns.closes))
    monkeypatch.setattr(mp, "_MirrorStopThread", worker([]))
    monkeypatch.setattr(mp.QFileDialog, "getSaveFileName", lambda *_a, **_k: (ns.path, ""))
    monkeypatch.setattr(mp, "saved_dialog", lambda *_a, **_k: None)
    monkeypatch.setattr(mp.QMessageBox, "warning", lambda *_a, **_k: None)

    def hear(event, /, **data):
        ns.events.append((event, data))

    busy.on_event(hear)
    yield ns
    busy.off_event(hear)


def _shown(panel, width=640, height=600):
    panel.setAttribute(Qt.WA_DontShowOnScreen, True)
    panel.resize(width, height)
    panel.show()
    QApplication.processEvents()
    return panel


@pytest.fixture
def panel(rec):
    handler = types.SimpleNamespace(serial="R5CT30ABCDE", config=None)
    made = _shown(mp.MirrorPanel(handler, {"name": "phone"}))
    yield made
    made._scrcpy, made._recording, made._child_hwnd = None, False, None
    made.close_panel()
    made.deleteLater()


def _start(rec, panel):
    """Record, up to scrcpy's process: not a picture of it recorded yet."""
    panel._begin_record()
    QApplication.processEvents()
    session = _Session()
    rec.launches[-1].done.emit(session)
    panel._mon.stop()  # (the tests look themselves)
    return session


def _runs(rec, panel):
    session = _start(rec, panel)
    session.log = "INFO: Recording started to mp4 file: drive.mp4"
    panel._check_alive()
    QApplication.processEvents()
    return session


def _write(path, data=FINISHED):
    with open(path, "wb") as fh:
        fh.write(data)


# ---- from the moment it runs until it is saved ---------------------------------------
def test_the_bar_shows_from_the_first_recorded_picture_until_the_file_is_saved(rec, panel):
    bar = panel._rec_bar
    assert bar.isHidden()
    session = _start(rec, panel)
    assert bar.isHidden() and not panel.status.isHidden()  # "Starting the recording…"
    session.log = "INFO: Recording started to mp4 file: drive.mp4"
    panel._check_alive()
    QApplication.processEvents()
    assert bar.isVisible() and bar.title.text() == "Recording" and bar.time.text() == "0:00"
    assert bar.file.text() == "drive.mp4" and rec.path in bar.file.toolTip()
    assert bar.btn_stop.isVisible() and bar.btn_stop.text() == "Stop and save"
    assert panel.status.isHidden()  # one line says it, not two
    launches = len(rec.launches)
    bar.btn_stop.click()
    assert bar.isVisible() and bar.title.text() == "Saving the recording…"
    assert not bar.btn_stop.isVisible() and not bar.time.isVisible()
    assert panel._record_finalizing and len(rec.closes) == 1  # as the Record button stops it
    assert len(rec.launches) == launches
    _write(rec.path)
    rec.closes[0].done.emit(True)
    assert bar.isHidden()


def test_a_start_that_fails_never_shows_the_bar(rec, panel):
    session = _start(rec, panel)
    session.running, session.log = False, "ERROR: Could not open the encoder"
    panel._check_alive()
    assert panel._rec_bar.isHidden() and not panel._recording
    assert rec.events == []


def test_a_recording_on_the_device_shows_the_same_bar(rec, panel, monkeypatch):
    class _Recorder:
        def __init__(self, *_a, **_k):
            self.done, self.fail, self.part = _Signal(), _Signal(), _Signal()

        def start(self):
            pass

        def isRunning(self):
            return True

    monkeypatch.setattr(mp, "_RecordThread", _Recorder)
    monkeypatch.setattr(mp, "park_thread", lambda thread: None)
    panel.set_screen_backend("screencap")
    panel._begin_record()
    bar, thread = panel._rec_bar, panel._rec_thread
    assert bar.isVisible() and bar.title.text() == "Recording"
    thread.part.emit(2)  # Android's limit of three minutes a file
    assert bar.title.text() == "Recording, part 2"
    stop = panel._rec_stop
    panel._toggle_record()
    assert stop.is_set() and bar.title.text() == "Saving the recording…"
    second = rec.path.replace(".mp4", "-part02.mp4")
    _write(rec.path)
    _write(second)
    thread.done.emit([rec.path, second])
    assert bar.isHidden()
    assert [name for name, _data in rec.events] == ["recording_started", "recording_stopped"]
    assert rec.events[1][1]["files"] == [rec.path, second]


# ---- its place ----------------------------------------------------------------------
def test_the_bar_lies_above_the_picture_and_the_plan_counts_it(rec, panel):
    """scrcpy's own window lies over the page where the picture is, and hides
    what is under it: the bar has a row of its own."""
    before = panel.chrome_height(640)
    told, least = [], panel.minimumSizeHint().height()
    panel.toolbar_changed.connect(lambda: told.append(panel.chrome_height(640)))
    _runs(rec, panel)
    bar, picture = panel._rec_bar, panel.container
    assert panel.record_bar_height() == bar.sizeHint().height() > 0
    assert panel.chrome_height(640) == before + panel.record_bar_height()
    assert told and told[-1] == panel.chrome_height(640)  # the owner plans again
    assert bar.mapTo(panel, QPoint(0, bar.height())).y() <= picture.mapTo(panel, QPoint(0, 0)).y()
    assert bar.width() == panel.width() and panel.chrome_height() == panel.chrome_height(640)
    # a small cell, or a host's small area, needs no more room for it
    assert panel.minimumSizeHint().height() <= least


def test_the_bar_takes_no_keyboard(rec, panel):
    panel.container.setFocus()
    had = panel.focusWidget()
    _runs(rec, panel)
    bar = panel._rec_bar
    assert panel.focusWidget() is had
    assert bar.focusPolicy() == Qt.NoFocus and bar.btn_stop.focusPolicy() == Qt.NoFocus


@pytest.mark.parametrize("width", [1400, 617, 420, 300, 200, 150])
def test_every_width_keeps_the_time_and_the_stop_button_whole(qapp, width):
    bar = rb.RecordBar()
    bar.setAttribute(Qt.WA_DontShowOnScreen, True)
    try:
        bar.show_recording("C:/videos/recording-of-the-long-test-drive-20261213-101500.mp4", 3723)
        bar.resize(max(width, bar.minimumSizeHint().width()), bar.sizeHint().height())
        bar.show()
        qapp.processEvents()
        assert bar.time.text() == "1:02:03"
        shown = [w for w in (bar.dot, bar.title, bar.time, bar.file, bar.btn_stop) if w.isVisible()]
        assert {bar.dot, bar.time, bar.btn_stop} <= set(shown)
        for widget in shown:
            assert bar.rect().contains(widget.geometry())
            if widget is not bar.file:  # (cut in the middle: the tooltip has it whole)
                assert widget.width() >= widget.sizeHint().width()
        for left, right in zip(shown, shown[1:]):
            assert left.geometry().right() < right.geometry().left()
        if width != 420:  # (there it depends on the font)
            assert bar.file.isVisible() == (width > 420)
    finally:
        bar.deleteLater()


@pytest.mark.parametrize("seconds, text", [
    (0, "0:00"), (42.9, "0:42"), (61, "1:01"), (3599, "59:59"), (3723, "1:02:03")])
def test_the_running_time(seconds, text):
    assert rb.clock(seconds) == text


@pytest.mark.parametrize("page", ["displays", "screens"])
def test_a_recorded_tile_does_not_move_the_others(rec, qapp, page):
    """The wall's columns are planned from a tile's header: a recording in one
    of them must not lay the whole wall out anew."""
    from adbcentral.gui import screens_page
    from adbcentral.gui.display_wall import DisplayTile

    handler = types.SimpleNamespace(serial="HU0001", config=None)
    display = {"id": 2, "size": "1920x720"}
    if page == "displays":
        tile = DisplayTile(handler, {"name": "head unit"}, display, True, None, lambda _t: None)
    else:
        device = screens_page._Device("HU0001", "head unit", "car", handler)
        tile = screens_page.ScreenTile(device, display, "head unit", None, lambda _t: None, None)
    tile.panel.set_screen_backend("scrcpy")
    try:
        _shown(tile, 700, 420)
        before = tile.header_height()
        _runs(rec, tile.panel)
        bar, picture = tile.panel._rec_bar, tile.panel.container
        assert _pump(qapp, lambda: bar.height() == tile.panel.record_bar_height())
        assert bar.isVisible() and bar.geometry().bottom() < picture.geometry().top()
        assert before > 0 and tile.header_height() == before
        assert rec.events[0][1]["display"] == 2
    finally:
        tile.panel._scrcpy, tile.panel._recording = None, False
        tile.close_tile()
        tile.deleteLater()


# ---- what a host is told -------------------------------------------------------------
def test_a_host_hears_when_a_recording_runs_and_when_it_is_saved(rec, panel):
    _runs(rec, panel)
    common = {"serial": "R5CT30ABCDE", "display": 0, "file": rec.path}
    assert rec.events == [("recording_started", common)]
    panel._toggle_record()
    assert len(rec.events) == 1  # (not saved yet)
    _write(rec.path)
    rec.closes[0].done.emit(True)
    assert rec.events[1:] == [("recording_stopped", {
        **common, "files": [rec.path], "saved": True, "reason": "stopped", "error": ""})]


def _stopped(rec):
    (data,) = [data for name, data in rec.events if name == "recording_stopped"]
    return data


def test_a_recording_that_saved_nothing_says_so(rec, panel):
    _runs(rec, panel)
    panel._toggle_record()
    rec.closes[0].done.emit(True)
    told = _stopped(rec)
    assert not told["saved"] and told["files"] == [] and told["file"] == rec.path
    assert told["reason"] == "stopped" and told["error"]


def test_a_file_its_recorder_could_not_finish_is_not_called_saved(rec, panel):
    _runs(rec, panel)
    panel._toggle_record()
    _write(rec.path, CUT)
    rec.closes[0].done.emit(False)
    told = _stopped(rec)
    assert not told["saved"] and told["files"] == [rec.path] and "not finished" in told["error"]


def test_a_screen_that_ends_by_itself_ends_its_recording(rec, panel):
    session = _runs(rec, panel)
    panel._embed_on = False
    _write(rec.path)
    session.running = False
    panel._check_alive()
    told = _stopped(rec)
    assert told["saved"] and told["reason"] == "ended"
    assert panel._rec_bar.isHidden()


def test_a_scrcpy_that_hangs_ends_its_recording(rec, panel):
    _runs(rec, panel)
    _write(rec.path, CUT)
    panel._on_scrcpy_hung(types.SimpleNamespace(kept_log=""))
    told = _stopped(rec)
    assert not told["saved"] and told["reason"] == "hung" and "cut short" in told["error"]
    assert panel._rec_bar.isHidden()


def test_a_device_that_goes_away_ends_its_recording(rec, panel):
    _runs(rec, panel)
    panel._embed_on = True
    assert panel.device_gone()
    _write(rec.path)
    rec.closes[0].done.emit(True)
    assert _stopped(rec)["reason"] == "device-gone"


def test_a_closed_tab_still_says_that_its_recording_is_saved(rec, panel):
    _runs(rec, panel)
    panel.close_panel()
    _write(rec.path)
    rec.closes[0].done.emit(True)
    told = _stopped(rec)
    assert told["saved"] and told["reason"] == "closed"


def test_stopped_before_the_first_picture_there_is_still_a_start_for_every_end(rec, panel):
    _start(rec, panel)
    panel._toggle_record()
    _write(rec.path)
    rec.closes[0].done.emit(True)
    assert [name for name, _data in rec.events] == ["recording_started", "recording_stopped"]


def test_the_control_api_passes_them_on(qapp, rec, panel):
    window = QWidget()
    window.tabs, window._live_devices = QTabWidget(window), []
    window.ui_parts = lambda: {part: True for part in embedding.HIDE_PARTS}
    api = control_api.ControlApi(window, token="secret")
    api.start()
    try:
        api._watch.stop()  # (told by itself, not found at the next look)
        _runs(rec, panel)
        panel._toggle_record()
        _write(rec.path)
        rec.closes[0].done.emit(True)
        told = [e for e in api.events.after(0)[0] if e["type"].startswith("recording_")]
        assert [e["type"] for e in told] == ["recording_started", "recording_stopped"]
        assert set(told[0]) == {"id", "time", "type", "serial", "display", "file"}
        assert set(told[1]) == {"id", "time", "type", "serial", "display", "file", "files",
                                "saved", "reason", "error"}
    finally:
        api.stop()
        window.deleteLater()
    busy.tell("recording_started", serial="S1", display=0, file="late.mp4")
    assert "late.mp4" not in str(api.events.after(0)[0])  # an API that ended hears nothing


def test_a_wait_for_a_save_that_was_given_up_is_told(rec, panel):
    _runs(rec, panel)
    panel._stop_record(restore_view=False, why="closed")
    panel.abandon_recording()
    told = _stopped(rec)
    assert not told["saved"] and told["reason"] == "closed" and "not waited for" in told["error"]
    rec.closes[0].done.emit(True)
    assert len(rec.events) == 2  # (said once)


@pytest.mark.parametrize("data, saved", [(FINISHED, True), (CUT, False)])
def test_a_file_that_was_cut_short_is_not_called_saved(rec, panel, monkeypatch, data, saved):
    """scrcpy killed while it saved: "Saved recording" stood over a file no
    player opens."""
    said, warned, logged = [], [], []
    monkeypatch.setattr(mp, "saved_dialog", lambda _p, path, _what: said.append(path))
    monkeypatch.setattr(mp.QMessageBox, "warning", lambda *a, **_k: warned.append(a[2]))
    panel.log.connect(logged.append)
    with open(rec.path, "wb") as fh:
        fh.write(data)
    panel._record_finished([rec.path])
    assert (said, len(warned)) == (([rec.path], 0) if saved else ([], 1))
    assert logged[-1].startswith("[OK]" if saved else "[WARNING]") and rec.path in logged[-1]

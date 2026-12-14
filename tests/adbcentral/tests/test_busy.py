"""What a host is told would be lost if NikShBridge ended now (``busy``).

Each kind of work is on the list while it runs, and goes off it however it
ended: done, failed, cancelled, or with its tab closed.  No device: the work
itself is one that waits until the test lets it end."""
import threading
import time
import types

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QTabWidget, QWidget  # noqa: E402

from adbcentral.gui import busy, control_api, device_tab, embedding  # noqa: E402
from adbcentral.gui import file_browser as fb, fileutil  # noqa: E402
from adbcentral.gui import mirror_panel as mp  # noqa: E402
from adbcentral.results import OperationResult  # noqa: E402


def _pump(qapp, until, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if until():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture(autouse=True)
def _nothing_before(qapp, monkeypatch):
    import weakref

    monkeypatch.setattr(busy, "_watched", weakref.WeakSet())
    monkeypatch.setattr(busy, "_running", {})
    monkeypatch.setattr(busy, "_listeners", [])
    monkeypatch.setattr(fileutil, "saved_toast", lambda *a, **k: None)
    yield


class _Work:
    """Work on a device that goes on until it is let end, or cancelled."""

    serial, config = "S1", None

    def __init__(self):
        self.inside, self.leave = threading.Event(), threading.Event()
        self.error = None

    def _do(self, cancel=None):
        self.inside.set()
        while not self.leave.wait(0.01):
            if cancel is not None and cancel.is_set():
                raise RuntimeError("adb pull cancelled")
        if self.error:
            raise RuntimeError(self.error)
        return "done"

    def push(self, a, b, *, cancel_event=None, **_k):
        return self._do(cancel_event)

    pull = push

    def install(self, path, **_k):
        self._do()
        return OperationResult(True, "install", value="Success")

    def bugreport(self, path, **_k):
        return OperationResult(True, "bugreport", value=self._do())

    def list_packages(self, *_a, **_k):
        return OperationResult(True, "list_packages", value=[])


def _kinds():
    return [(e["kind"], e["serial"], e["detail"]) for e in busy.current()]


def _ends(qapp, work, how, cancel=None, close=None):
    """Let *work* end in this way; the list empties."""
    if how == "failed":
        work.error = "no space left"
        work.leave.set()
    elif how == "cancelled":
        cancel()
        work.leave.set()
    elif how == "tab closed":
        close()
        work.leave.set()
    else:
        work.leave.set()
    assert _pump(qapp, lambda: busy.current() == []), busy.current()


WAYS = ["done", "failed", "cancelled", "tab closed"]


# ---- the kinds -----------------------------------------------------------------------
@pytest.mark.parametrize("how", WAYS)
def test_transfers_that_run_and_wait(qapp, monkeypatch, how):
    monkeypatch.setattr(fb.QMessageBox, "warning", lambda *a, **k: None)
    work = _Work()
    page = fb.FileBrowser(None)
    page.handler = work
    monkeypatch.setattr(page, "_measure_transfers", lambda pairs: None)
    monkeypatch.setattr(fb._TransferThread, "_merge_source", lambda self: self.a)
    try:
        before = time.time()
        page._enqueue_transfers([("/sdcard/a.mp4", "C:/x", "pull"),
                                 ("/sdcard/b.mp4", "C:/x", "pull")], "go")
        assert _pump(qapp, work.inside.is_set)
        assert sorted(_kinds()) == [("transfer", "S1", "1 more transfer waits"),
                                    ("transfer", "S1", "pull a.mp4")]
        first = busy.current()
        assert all(before - 1 <= e["since"] <= time.time() + 0.01 for e in first)
        time.sleep(0.05)
        assert busy.current() == first  # the same work: since stays
        _ends(qapp, work, how, page.cancel_transfers, page.close_panel)
    finally:
        work.leave.set()
        page.close_panel()


@pytest.mark.parametrize("how", ["done", "failed", "tab closed"])
def test_an_app_install(qapp, monkeypatch, how):
    from adbcentral.gui import apps_panel as ap

    monkeypatch.setattr(ap.QFileDialog, "getOpenFileNames",
                        staticmethod(lambda *a, **k: (["C:/apks/maps.apk"], "")))
    work = _Work()
    panel = ap.AppsPanel(work)
    try:
        panel._install()
        assert _pump(qapp, work.inside.is_set)
        assert _kinds() == [("install", "S1", "maps.apk")]
        _ends(qapp, work, how, close=panel.close_panel)
    finally:
        work.leave.set()
        panel.close_panel()


@pytest.mark.parametrize("how", ["done", "failed", "tab closed"])
def test_a_device_file_the_editor_saves(qapp, monkeypatch, how):
    work, page = _Work(), fb.FileBrowser(None)
    page.handler = work
    monkeypatch.setattr(page, "_offer_write_access", lambda *a, **k: True)
    try:
        page._open_editor("hosts", "/etc/hosts", "text", "\n", False,
                          lambda text, replace: work._do(), lambda: None)
        editor = page._editors[-1] if page._editors else page.findChild(fb._FileEditorDialog)
        editor._save()
        assert _pump(qapp, work.inside.is_set)
        assert _kinds() == [("save", "S1", "/etc/hosts")]
        _ends(qapp, work, how, close=page.close_panel)
    finally:
        work.leave.set()
        page.close_panel()


@pytest.mark.parametrize("how", ["done", "failed", "tab closed"])
def test_a_device_file_written_back_by_another_app(qapp, monkeypatch, tmp_path, how):
    work, page = _Work(), fb.FileBrowser(None)
    page.handler = work
    work.replace_file = lambda *a, **k: work._do()
    monkeypatch.setattr(fb, "_device_stamp", lambda *a: None)
    local = tmp_path / "notes.txt"
    local.write_text("x")
    copy = types.SimpleNamespace(saving=False, force=True, stamp=None, local=str(local),
                                 remote="/sdcard/notes.txt", mode=None, again=False,
                                 name="notes.txt", seen=None)
    monkeypatch.setattr(page, "_copy_sent", lambda *a: None)
    monkeypatch.setattr(page, "_copy_not_sent", lambda *a: None)
    try:
        page._send_copy_back(copy)
        assert _pump(qapp, work.inside.is_set)
        assert _kinds() == [("save", "S1", "/sdcard/notes.txt")]
        _ends(qapp, work, how, close=page.close_panel)
    finally:
        work.leave.set()
        page.close_panel()


@pytest.mark.parametrize("how", ["done", "failed", "tab closed"])
def test_a_log_saved_to_disk(qapp, how):
    work, parent = _Work(), QWidget()
    fileutil.write_file_async(parent, "C:/logs/boot.log", lambda path: work._do())
    assert _pump(qapp, work.inside.is_set)
    assert _kinds() == [("save", "", "boot.log")]
    _ends(qapp, work, how, close=parent.deleteLater)


@pytest.mark.parametrize("how", ["done", "failed"])
def test_a_bugreport(qapp, monkeypatch, how):
    work = _Work()
    monkeypatch.setattr(device_tab.QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: ("C:/x/bug.zip", "")))
    from adbcentral.gui.qtutil import run_job

    jobs = []
    tab = types.SimpleNamespace(
        handler=work, log=types.SimpleNamespace(emit=lambda text: None),
        _run_action=lambda label, fn, ok, gated=True: run_job(jobs, fn, lambda r: None))
    device_tab.DeviceTab.capture_bugreport(tab)
    assert _pump(qapp, work.inside.is_set)
    assert _kinds() == [("save", "S1", "bugreport bug.zip")]
    _ends(qapp, work, how)


class _Thread:
    def __init__(self):
        self.runs = True

    def isRunning(self):
        return self.runs


def test_a_recording_and_its_saving(qapp):
    handler = types.SimpleNamespace(serial="S1", config=None)
    panel = mp.MirrorPanel(handler, {"name": "phone"})
    try:
        assert busy.current() == []
        panel._rec_path, panel._recording = "C:/v/drive.mp4", True
        assert _kinds() == [("recording", "S1", "recording drive.mp4")]
        since = busy.current()[0]["since"]
        # stopped: the file is still written, or pulled from the device
        panel._recording, panel._rec_thread = False, _Thread()
        assert _kinds() == [("recording", "S1", "being saved: drive.mp4")]
        assert busy.current()[0]["since"] == since  # one recording
        # what the exit waits for, word for word
        root = QWidget()
        panel.setParent(root)
        assert [p for p, _path in mp._recordings_being_saved(root)] == [panel]
        panel._rec_thread.runs = False
        assert busy.current() == [] and mp._recordings_being_saved(root) == []
        # the user closed without waiting for it
        panel._rec_thread.runs, panel._rec_abandoned = True, True
        assert busy.current() == []
        panel.setParent(None)
    finally:
        panel._rec_thread = None
        panel.close_panel()


def test_a_recording_of_a_closed_tab_is_busy_until_it_is_saved(qapp):
    handler = types.SimpleNamespace(serial="S1", config=None)
    panel = mp.MirrorPanel(handler, {"name": "phone"})
    saved = threading.Event()
    saving = mp.FunctionThread(lambda: saved.wait(20))
    saving.start()
    panel._rec_path, panel._recording, panel._rec_mode = "C:/v/d.mp4", True, "device"
    panel._rec_stop, panel._rec_thread = threading.Event(), saving
    panel.close_panel()
    assert panel._rec_stop.is_set()
    assert _kinds() == [("recording", "S1", "being saved: d.mp4")]
    saved.set()
    assert _pump(qapp, lambda: busy.current() == [])
    panel._rec_thread = None


# ---- over the API -------------------------------------------------------------------------
class _Window(QWidget):
    def __init__(self):
        super().__init__()
        self.tabs, self._live_devices = QTabWidget(), []

    def ui_parts(self):
        return {part: True for part in embedding.HIDE_PARTS}


@pytest.fixture
def api(qapp):
    window = _Window()
    made = control_api.ControlApi(window, token="secret")
    made.start()
    yield made
    made.stop()
    window.deleteLater()


def _told(api):
    return [e["busy"] for e in api.events.after(0)[0] if e["type"] == "busy"]


def test_the_host_hears_of_it_at_once_and_again_when_it_is_over(qapp, api):
    api._watch.stop()  # (said by itself, not found at the next look)
    with busy.during("save", "S1", "x.log"):
        assert _pump(qapp, lambda: _told(api))
        assert [e["detail"] for e in _told(api)[0]] == ["x.log"]
        assert set(_told(api)[0][0]) == {"kind", "serial", "since", "detail"}
    assert _pump(qapp, lambda: _told(api)[-1] == [])


def test_many_changes_make_few_events(qapp, api):
    api._watch.stop()
    api._busy_soon.setInterval(600_000)  # (the pause between two events never ends)
    for n in range(100):
        with busy.during("save", "", f"{n}.log"):
            qapp.processEvents()
    assert len(_told(api)) == 1
    api._busy_soon.setInterval(1)  # ... it does
    assert _pump(qapp, lambda: _told(api)[-1] == [])  # the last word is the truth
    assert len(_told(api)) == 2


def test_a_window_that_hangs_still_says_what_would_be_lost(qapp, api):
    """The answer comes from the last look, which the change itself had made."""
    api.READ_WAIT_S = 0.1
    with busy.during("transfer", "S1", "pull film.mp4"):
        assert _pump(qapp, lambda: _told(api))
        box = []
        asking = threading.Thread(
            target=lambda: box.append(api.dispatch("GET", "/v1/info", {}, {})))
        asking.start()
        asking.join(5)  # this, the window's thread, runs nothing meanwhile
        assert [e["detail"] for e in box[0]["busy"]] == ["pull film.mp4"]


def test_device_commands_of_the_host_count_too(qapp, api, monkeypatch):
    work = _Work()
    monkeypatch.setattr(api, "_handler_for", lambda serial: work)
    asking = threading.Thread(target=lambda: api._device(
        {"serial": "S1", "method": "pull", "args": ["/sdcard/film.mp4", "C:/x"]}))
    asking.start()
    assert _pump(qapp, work.inside.is_set)
    assert _kinds() == [("transfer", "S1", "pull film.mp4")]
    work.leave.set()
    assert _pump(qapp, lambda: not asking.is_alive())
    assert busy.current() == []


def test_a_listener_that_stopped_hears_nothing(qapp):
    window = _Window()
    made = control_api.ControlApi(window, token="x")
    made.start()
    assert len(busy._listeners) == 1
    made.stop()
    assert busy._listeners == []
    window.deleteLater()

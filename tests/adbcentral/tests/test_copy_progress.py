"""A copy says how far it is whatever the device's shell can answer, a copy
that failed says why in one plain line, and a host program hears of both.

The engine's part is followed with real child processes; no adb, device or
network."""
import os
import subprocess
import sys

import pytest

import adbcentral.core as core
from adbcentral import ADBConfig, ADBHandler
from adbcentral.copy_reasons import plain_reason, reason_kind
from adbcentral.gui.transfer_log import FAILED, TransferLog

windows = pytest.mark.skipif(os.name != "nt", reason="Windows counts a process's bytes")


# --------------------------------------------------------------------------- #
# how far: what adb itself reads and writes
# --------------------------------------------------------------------------- #
_COPY = """
import sys, time
src, dst, pause = sys.argv[1], sys.argv[2], float(sys.argv[3])
with open(src, "rb", buffering=0) as a, open(dst, "wb", buffering=0) as b:
    while True:
        part = a.read(100_000)
        if not part:
            break
        b.write(part)
        time.sleep(pause)
"""


def _copier(tmp_path, size=2_000_000, pause=0.1):
    source, target = tmp_path / "a.bin", tmp_path / "b.bin"
    source.write_bytes(b"x" * size)
    return source, target, [getattr(sys, "_base_executable", "") or sys.executable, "-I", "-S",
                            "-c", _COPY, str(source), str(target), str(pause)]


@windows
def test_windows_counts_what_a_child_writes(tmp_path):
    source, target, command = _copier(tmp_path, pause=0.02)
    proc = subprocess.Popen(command, creationflags=core.NO_WINDOW)
    counter = core._ProcessBytes(proc, read=False)
    assert proc.wait(timeout=60) == 0
    assert counter.now() == 2_000_000  # (still told once it has ended)


@windows
def test_a_device_whose_shell_answers_nothing_still_gives_a_moving_push(fake_adb, monkeypatch,
                                                                      tmp_path):
    source, _target, command = _copier(tmp_path)
    monkeypatch.setattr(fake_adb, "_answer", lambda argv: (127, b"", b"stat: not found"))
    handler = ADBHandler(ADBConfig(serial="x"))
    real = subprocess.Popen
    monkeypatch.setattr(handler, "_spawn", lambda cmd, **kw: real(command, **kw))
    seen, moved = [], []
    handler.push(str(source), "/sdcard/a.bin", on_progress=seen.append,
                 on_bytes=lambda done, total: moved.append((done, total)))
    assert seen[-1] == 100 and len([p for p in seen if 0 < p < 99]) >= 3, seen
    assert seen == sorted(set(seen))
    assert moved[-1][1] == 2_000_000 and all(done <= 2_000_000 for done, _ in moved)


@windows
def test_a_pull_of_unknown_size_tells_its_bytes_and_no_made_up_percent(fake_adb, monkeypatch,
                                                                     tmp_path):
    _source, target, command = _copier(tmp_path)
    monkeypatch.setattr(fake_adb, "_answer", lambda argv: (127, b"", b"not found"))
    handler = ADBHandler(ADBConfig(serial="x"))
    real = subprocess.Popen
    monkeypatch.setattr(handler, "_spawn", lambda cmd, **kw: real(command, **kw))
    seen, moved = [], []
    handler.pull("/sdcard/a.bin", str(target), on_progress=seen.append,
                 on_bytes=lambda done, total: moved.append((done, total)))
    assert seen == [100]
    assert len(moved) >= 3 and all(done > 0 and total is None for done, total in moved[:-1])
    assert moved[-1] == (2_000_000, 2_000_000)  # known once it is over


def test_a_pulls_total_comes_from_adb_ls_when_the_shell_has_no_stat(fake_adb, monkeypatch,
                                                                  tmp_path):
    lists = {
        "/sdcard/": "000041f9 00001000 655a0000 .\n000041f9 00001000 655a0000 maps\n"
                    "000081b0 0000000a 655a0000 one file.bin\n",
        "/sdcard/maps/": "000081b0 00000064 655a0000 a.bin\n000041f9 00001000 655a0000 sub\n",
        "/sdcard/maps/sub/": "000081b0 000003e8 655a0000 b.bin\n",
    }

    def answer(argv):
        return (0, lists.get(argv[-1], "").encode(), b"") if "ls" in argv else (127, b"", b"")

    monkeypatch.setattr(fake_adb, "_answer", answer)
    handler = ADBHandler(ADBConfig(serial="x"))

    def total(remote):
        return core._TransferWatch(handler, "pull", str(tmp_path / "x"), remote)._total()

    assert total("/sdcard/maps") == total("/sdcard/maps/.") == 1100
    assert total("/sdcard/one file.bin") == 10
    assert total("/sdcard/gone") is None


# --------------------------------------------------------------------------- #
# why
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("said, direction, kind, plain", [
    ("adb: error: failed to copy 'C:\\x\\a.mp4' to '/vendor/a.mp4': remote couldn't create file: "
     "Read-only file system", "push", "readonly", "/vendor is read-only on the device"),
    ("adb: error: failed to copy 'a' to '/data/a': remote couldn't create file: Permission denied",
     "push", "denied", "the device does not allow writing to /vendor"),
    ("adb: error: failed to copy 'a' to 'b': remote couldn't write: No space left on device",
     "push", "space", "no space left on the device"),
    ("adb: error: connect failed: device unauthorized.", "push", "unauthorized",
     "the device has not allowed this PC yet: accept the question on its screen"),
    ("error: device 'ABC' not found", "pull", "gone", "the device is not connected"),
    ("adb: error: failed to stat remote object '/sdcard/a': No such file or directory", "pull",
     "missing", "it is not there on the device any more"),
])
def test_a_known_refusal_is_one_plain_line(said, direction, kind, plain):
    assert reason_kind(said) == kind
    assert plain_reason(said, direction, "/vendor/a.mp4") == plain


def test_a_path_is_no_reason():
    said = "adb: error: failed to copy 'C:\\permission denied\\a' to '/x/a': something else"
    assert reason_kind(said) == "" and plain_reason(said, "push", "/x/a") == ""


# --------------------------------------------------------------------------- #
# the history
# --------------------------------------------------------------------------- #
def test_the_log_counts_bytes_before_the_size_is_known():
    log = TransferLog()
    (item_id,) = log.add([("/sdcard/a", "C:/a", "pull")])
    log.start(item_id)
    log.moved(item_id, 3_000_000)
    stats = log.stats()
    assert stats.unknown and stats.bytes_done == 3_000_000 and stats.bytes_total is None
    log.moved(item_id, 5_000_000, 10_000_000)
    stats = log.stats()
    assert not stats.unknown and stats.fraction == 0.5 and log.get(item_id).percent == 50
    log.finish(item_id, FAILED, error="adb's words", why="plain")
    assert log.stats().bytes_done == 0
    assert "plain" in log.report() and "adb's words" in log.report()


# --------------------------------------------------------------------------- #
# the Files page and a host program
# --------------------------------------------------------------------------- #
@pytest.fixture
def page(qapp, monkeypatch):
    from PySide6.QtCore import QObject, Signal

    from adbcentral.gui import busy, file_browser as fb

    class Transfer(QObject):
        progress, moved = Signal(int), Signal(object, object)
        done, failed, finished = Signal(str), Signal(str), Signal()
        result = Signal(object)
        started = []

        def __init__(self, handler, direction, a, b):
            super().__init__()
            self.direction, self.a, self.b, self.stopped = direction, a, b, False

        def start(self):
            self.started.append(self)

        def stop(self):
            self.stopped = True

    monkeypatch.setattr(fb, "_TransferThread", Transfer)
    monkeypatch.setattr(fb, "park_thread", lambda t: None)
    for name in ("refresh_local", "refresh_remote"):
        monkeypatch.setattr(fb.FileBrowser, name, lambda self: None)
    monkeypatch.setattr(fb.FileBrowser, "_measure_transfers", lambda self, pairs: None)
    page = fb.FileBrowser(None)
    page.started, page.told, page.lines, page.traced = Transfer.started, [], [], []
    page.log.connect(page.lines.append)
    page.trace.connect(page.traced.append)

    def listen(event, /, **data):
        page.told.append((event, data))

    busy.on_event(listen)
    try:
        yield page
    finally:
        busy.off_event(listen)
        page.close_panel()


def _work(page):
    return [data for event, data in page.told if event == "progress"]


def test_a_copy_of_unknown_size_shows_bytes_not_zero(page):
    page._enqueue_transfers([("/sdcard/maps", "C:/maps", "pull")], "Pulling")
    page.started[0].moved.emit(5_000_000_000, None)  # (more than an int signal holds)
    assert page.bar.maximum() == 0 and "copied, size not known" in page.bar.format()
    page.transfer_panel.render()
    assert "copied, size not known" in page.transfer_panel.summary.text()
    page.started[0].moved.emit(6_000_000_000, 12_000_000_000)
    assert page.bar.maximum() == 100 and page.transfers.stats().fraction == 0.5


def test_a_host_hears_start_progress_and_one_end(page):
    page._enqueue_transfers([("C:/a", "/sdcard/a", "push")], "Pushing")
    page.started[0].result.emit(type("R", (), {"size_bytes": 8, "files": 1, "duration": 1.0})())
    page.started[0].done.emit("ok")
    told = _work(page)
    assert [data["state"] for data in told] == ["running", "done"]
    assert len({data["progress"] for data in told}) == 1
    assert told[0]["can_cancel"] and not told[-1]["can_cancel"]
    assert (told[-1]["percent"], told[-1]["bytes"], told[-1]["items"]) == (100, 8, 1)
    assert page.lines[-1].startswith("[OK] push: a (8")


def test_equal_failures_are_said_once_and_the_device_that_allows_nothing_ends_the_batch(page):
    jobs = [(f"C:/{i}", f"/vendor/{i}", "push") for i in range(3)]
    page._enqueue_transfers(jobs, "Pushing 3 items")
    for index in range(3):
        page.started[index].failed.emit("remote couldn't create file: Read-only file system")
    errors = [line for line in page.lines if line.startswith("[ERROR]")]
    assert errors == ["[ERROR] push 0: /vendor is read-only on the device"]
    assert any("3 failed: /vendor is read-only on the device" in line for line in page.lines)
    assert page.transfers.stats().fraction == 0 and _work(page)[-1]["percent"] == 0
    assert _work(page)[-1]["state"] == "failed" and "read-only" in _work(page)[-1]["error"]
    page._enqueue_transfers(jobs, "Pushing 3 items")
    page.started[3].failed.emit("adb: error: connect failed: device unauthorized.")
    assert len(page.started) == 4  # the other two are not tried against a locked door
    assert page.transfers.stats().failed == 3


def test_a_closed_page_ends_its_work(page):
    page._enqueue_transfers([("C:/a", "/sdcard/a", "push")], "Pushing")
    page.close_panel()
    assert [data["state"] for data in _work(page)] == ["running", "cancelled"]


def test_a_host_that_shows_the_toasts_itself_gets_them_and_no_window(qapp):
    from PySide6.QtWidgets import QWidget

    from adbcentral.gui import busy, fileutil, notices

    told, pressed = [], []

    def listen(event, /, **data):
        told.append((event, data))

    host = QWidget()
    busy.on_event(listen)
    try:
        assert fileutil.activity_toast(host, "Wi-Fi on", level="ok") is not None
        host._toasts_left_out = True
        fileutil.hide_toasts(host)
        assert host._nikshbridge_activity_toast.isHidden()
        assert fileutil.error_toast(host, "It failed", action=lambda: pressed.append(1)) is None
        assert fileutil.activity_toast(host, "Pushing a", progress=0) is None  # (a progress event)
    finally:
        busy.off_event(listen)
        host.deleteLater()
    assert [(event, data["kind"], data["shown"]) for event, data in told] == [
        ("toast", "ok", True), ("toast", "error", False)]
    last = told[-1][1]
    assert last["actions"] == [{"id": "show_log", "text": "Show log"}] and last["detail"] == "It failed"
    notices.action(last["toast"], "show_log")()
    assert pressed == [1] and notices.action(last["toast"], "no") is None


def test_a_bar_without_an_end_has_no_number(qapp):
    from PySide6.QtWidgets import QWidget

    from adbcentral.gui import fileutil

    host = QWidget()
    toast = fileutil.activity_toast(host, "Pulling maps", progress=0, key="w")
    fileutil.activity_progress(host, fileutil.UNKNOWN, key="w", detail="12.0 MB copied")
    assert toast.bar.maximum() == 0 and toast.percent.text() == ""
    assert toast.detail_text == "12.0 MB copied"
    fileutil.activity_progress(host, 40, key="w")
    assert toast.bar.maximum() == 100 and toast.percent.text() == "40%"
    host.deleteLater()


def test_a_folder_copied_in_part_names_the_refused_files():
    said = ("ADBTransferError: 3 of 5 files were copied, 2 were not:\n"
            "  b.txt: adb: error: failed to copy '/sdcard/rec/b.txt' to 'C:\\x\\b.txt': remote "
            "open failed: Permission denied\n"
            "  d/e.txt: adb: error: failed to copy '/sdcard/rec/d/e.txt' to 'C:\\x\\d\\e.txt': "
            "remote open failed: Permission denied")
    from adbcentral.copy_reasons import refused_files

    assert plain_reason(said, "pull", "/sdcard/rec") == (
        "3 of 5 files copied, not b.txt, d/e.txt: the device does not allow reading it")
    assert [name for name, _why in refused_files(said, "pull", "/sdcard/rec")] == ["b.txt", "d/e.txt"]
    lost = "ADBTransferError: the PC's drive F: did not keep a.txt and 4 more (0 of 9 bytes are there)"
    assert plain_reason(lost, "pull", "/x").startswith("the PC's drive F: did not keep a.txt")


def test_a_size_of_0_with_bytes_in_it_is_no_size(page):
    page._enqueue_transfers([("/proc/kallsyms", "C:/k", "pull")], "Pulling")
    page.transfers.set_size(page.transfers.items[0].id, 0)
    assert "starting" in page.bar.format() and _work(page)[0]["percent"] is None
    page.started[0].moved.emit(4_000_000, None)
    page.transfers.set_size(page.transfers.items[0].id, 0)  # (the device's late answer)
    assert page.transfers.stats().unknown and "copied, size not known" in page.bar.format()


def test_a_folder_copied_in_part_is_a_warning_with_the_refused_files(page):
    page._enqueue_transfers([("/sdcard/rec", "C:/rec", "pull")], "Pulling")
    page.started[0].failed.emit(
        "ADBTransferError: 2 of 3 files were copied, 1 was not:\n  b.txt: adb: error: failed to "
        "copy '/sdcard/rec/b.txt' to 'C:/rec/b.txt': remote open failed: Permission denied")
    assert "[WARNING] pull rec: 2 of 3 files copied\nnot copied: b.txt: the device does not allow " \
           "reading it" in page.lines
    assert not any(line.startswith("[ERROR]") for line in page.lines)
    assert _work(page)[-1]["state"] == "failed" and "b.txt" in _work(page)[-1]["error"]


@pytest.mark.parametrize("second, tail", [
    ("in use by Windows or another program on this PC",
     ": in use by Windows or another program on this PC"),
    ("it is not there on this PC any more", " (see the log)"),
])
def test_the_closing_line_gives_a_reason_only_when_it_is_every_files(page, second, tail):
    page._enqueue_transfers([(f"C:/u/{n}", f"/sdcard/r/{n}", "push") for n in "abc"], "Pushing")
    page.started[0].done.emit("ok")
    for number, why in ((1, "in use by Windows or another program on this PC"), (2, second)):
        page.started[number].failed.emit(
            f"ADBTransferError: adb push failed (exit 1): adb: error: opening 'C:/u/x' locally "
            f"failed: No such file or directory (on this PC: {why})")
    summary = next(line for line in page.lines if " of 3 items" in line)
    assert summary.endswith("1 of 3 items - 2 failed" + tail)
    assert not any("on the device" in line for line in page.lines)

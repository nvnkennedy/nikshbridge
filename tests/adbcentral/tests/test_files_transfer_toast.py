"""A push or pull shows in the window's activity toast: what moves now, how
many more wait, the whole batch's progress and Cancel.  The "[OK] push" line
or the batch summary that follows replaces it in place.

Headless (Qt offscreen); stand-in transfer threads, no device, adb or network."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal  # noqa: E402

from adbcentral.gui import file_browser as fb, fileutil  # noqa: E402


class _FakeTransfer(QObject):
    progress = Signal(int)
    done = Signal(str)
    failed = Signal(str)
    finished = Signal()
    started = []

    def __init__(self, handler, direction, a, b):
        super().__init__()
        self.direction, self.a, self.b = direction, a, b
        self.stopped = False

    def start(self):
        self.started.append(self)

    def stop(self):
        self.stopped = True


@pytest.fixture
def toasts(qapp, monkeypatch):
    """``(browser, shown, moved)``: the toasts shown and the progress moves."""
    shown, moved = [], []
    monkeypatch.setattr(fileutil, "activity_toast",
                        lambda parent, message, **kw: shown.append((parent, message, kw)))
    monkeypatch.setattr(fileutil, "activity_progress",
                        lambda parent, progress, **kw: moved.append((parent, progress)))
    monkeypatch.setattr(fb, "_TransferThread", _FakeTransfer)
    monkeypatch.setattr(fb, "park_thread", lambda t: None)
    monkeypatch.setattr(fb.FileBrowser, "_measure_transfers", lambda self, pairs: None)
    monkeypatch.setattr(fb.FileBrowser, "refresh_local", lambda self: None)
    monkeypatch.setattr(fb.FileBrowser, "refresh_remote", lambda self: None)
    _FakeTransfer.started = []
    browser = fb.FileBrowser(None)
    try:
        yield browser, shown, moved
    finally:
        browser.close_panel()


def test_a_batch_shows_each_file_its_progress_and_cancel(toasts):
    browser, shown, moved = toasts
    browser._enqueue_transfers([("C:/x/a.txt", "/sdcard/a.txt", "push"),
                                ("C:/x/b.txt", "/sdcard/b.txt", "push")], "Pushing 2 items")
    started = _FakeTransfer.started
    parent, message, kw = shown[-1]
    assert parent is browser.window() and message == "Pushing a.txt"
    assert kw["detail"] == "1 more queued" and kw["progress"] == fileutil.UNKNOWN
    assert callable(kw["on_cancel"])

    started[0].progress.emit(50)  # half of the first of two: a quarter of the batch
    assert moved[-1] == (browser.window(), 25)

    started[0].done.emit("ok")
    parent, message, kw = shown[-1]
    assert message == "Pushing b.txt" and kw["detail"] == "" and kw["progress"] == 50
    started[1].progress.emit(100)
    assert moved[-1][1] == 100

    kw["on_cancel"]()  # Cancel in the toast stops the running transfer
    assert started[1].stopped


def test_a_pull_says_pulling_and_a_late_report_moves_nothing(toasts):
    browser, shown, moved = toasts
    browser._enqueue_transfers([("/sdcard/DCIM/clip.mp4", "C:/x", "pull")], "Pulling clip.mp4")
    first = _FakeTransfer.started[0]
    assert shown[-1][1] == "Pulling clip.mp4" and shown[-1][2]["detail"] == ""
    first.done.emit("ok")
    count = len(moved)
    first.progress.emit(80)  # after it ended
    assert len(moved) == count


def test_cancel_in_the_toast_does_nothing_once_the_page_is_closed(toasts):
    browser, shown, _moved = toasts
    browser._enqueue_transfers([("C:/x/a.txt", "/sdcard/a.txt", "push"),
                                ("C:/x/b.txt", "/sdcard/b.txt", "push")], "Pushing 2 items")
    cancel = shown[-1][2]["on_cancel"]
    cancel()  # while open: it cancels (each press is counted)
    assert browser._cancels == 1
    browser.close_panel()
    pressed = browser._cancels
    cancel()  # the toast outlived the tab: nothing happens
    assert browser._cancels == pressed

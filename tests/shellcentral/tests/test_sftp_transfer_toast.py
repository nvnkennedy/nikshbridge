"""SFTP transfers in the window's activity toast: what moves now, how many
more wait, the whole batch's progress and Cancel. The outcome replaces it in
place; a failure is the error card and the progress goes at the end of the
batch. A download saved where the user said (Download… > Save as) and the
transfer report end with the "<What> saved" card.

Loopback SSH/SFTP server; the transfers are held by stand-ins so each step
can be looked at. Nothing is opened in the real Explorer."""

from __future__ import annotations

import threading
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QFileDialog, QMainWindow, QStatusBar  # noqa: E402

from shellcentral.gui import sftp_browser as sb  # noqa: E402
from shellcentral.gui import toast  # noqa: E402
from shellcentral.gui import transfer_log as tl  # noqa: E402


def wait_until(predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


@pytest.fixture()
def window(qapp, ssh, ssh_server, monkeypatch):
    """A main window with toasts and the Files tab, its notify wired as
    MainWindow wires it."""
    from shellcentral.gui.file_browser import FileBrowser
    monkeypatch.setattr(toast, "open_path", lambda path: None)
    monkeypatch.setattr(toast, "reveal_path", lambda path: None)
    for name in ("a.txt", "b.txt", "c.txt"):
        (ssh_server.root / name).write_text(name * 3)
    win = QMainWindow()
    win.setStatusBar(QStatusBar())
    win._toasts = toast.ToastHost(win)
    win.browser = FileBrowser(ssh)
    win.browser.notify.connect(lambda text, kind: win._toasts.show(text, kind))
    win.setCentralWidget(win.browser)
    win.resize(1400, 760)
    win.show()
    assert wait_until(lambda: not win.browser.busy
                      and win.browser.remote.tree.topLevelItemCount() > 1)
    yield win
    win.browser.close_browser()
    win._toasts.clear()
    win.hide()
    win.deleteLater()
    qt_pump(50)


@pytest.fixture()
def gates(monkeypatch):
    """Each download moves half its bytes, waits for its own gate, then the
    rest. ``gates[i]`` lets the i-th download finish; ``gates.fail`` names
    files that fail instead."""
    events = [threading.Event() for _ in range(6)]
    calls = []

    class Gates(list):
        fail = set()

    gates = Gates(events)

    def fake(sftp, remote_path, local, callback=None, *args, **kwargs):
        index = len(calls)
        calls.append(remote_path)
        time.sleep(sb._PROGRESS_EVERY * 1.5)            # so the progress shows
        callback(5, 10)
        events[index].wait(20)
        if remote_path.rsplit("/", 1)[-1] in gates.fail:
            raise IOError("the server said no")
        callback(10, 10)
        with open(local, "wb") as fh:
            fh.write(b"x" * 10)
        return 10

    monkeypatch.setattr(sb, "get_atomic", fake)
    return gates


def test_a_batch_shows_each_file_its_progress_and_cancel(window, gates, tmp_path):
    remote, host = window.browser.remote, window._toasts
    assert remote.queue_download("/a.txt", str(tmp_path / "a.txt"))
    assert remote.queue_download("/b.txt", str(tmp_path / "b.txt"))
    # half of the first of two: a quarter of the batch
    assert wait_until(lambda: host._activity is not None and host._activity.isVisible()
                      and host._activity.bar.value() == 25)
    card = host._activity
    assert card.text.text() == "Downloading a.txt"
    assert card.detail.text() == "1 more queued"
    assert card.percent.text() == "25%" and card.bar.isVisibleTo(card)
    assert card.cancel.isVisibleTo(card) and card.cancel.isEnabled()
    gates[0].set()
    # the next one, at half of the second: three quarters
    assert wait_until(lambda: card.text.text() == "Downloading b.txt" and card.bar.value() == 75)
    assert not card.detail.isVisibleTo(card)                   # nothing more queued
    gates[1].set()
    assert wait_until(lambda: not remote.busy)
    # the outcome replaced the progress in place: one card
    assert wait_until(lambda: card.text.text().startswith("Downloaded"))
    assert "b.txt" in card.text.text() and card.mark.level == "ok"
    assert not card.bar.isVisibleTo(card) and not card.cancel.isVisibleTo(card)
    assert [t.objectName() for t in host.toasts] == ["activityToast"]


def test_cancel_in_the_toast_stops_the_transfer_and_the_queue(window, gates, tmp_path):
    remote, host = window.browser.remote, window._toasts
    assert remote.queue_download("/a.txt", str(tmp_path / "a.txt"))
    assert remote.queue_download("/b.txt", str(tmp_path / "b.txt"))
    assert wait_until(lambda: host._activity is not None and host._activity.bar.value() == 25)
    card = host._activity
    card.cancel.click()
    # it says so, and there is nothing more to cancel
    assert card.detail.text() == "Cancelling…" and not card.cancel.isVisibleTo(card)
    gates[0].set()                       # the block in flight lands; the cancel stops it
    assert wait_until(lambda: not remote.busy)
    assert [i.status for i in remote.transfers] == [tl.CANCELLED, tl.CANCELLED]
    assert not (tmp_path / "a.txt").exists() and not (tmp_path / "b.txt").exists()
    assert card.isVisible() and card.text.text() == "Cancelled the download of a.txt"
    assert not card.bar.isVisibleTo(card)


def test_cancel_in_the_toast_does_nothing_once_the_tab_is_closed(window, gates, tmp_path):
    remote, host = window.browser.remote, window._toasts
    assert remote.queue_download("/a.txt", str(tmp_path / "a.txt"))
    assert wait_until(lambda: host._activity is not None and host._activity.bar.value() == 50)
    cancel = host._activity.on_cancel
    window.browser.close_browser()
    assert not host._activity.isVisible()              # its progress went with it
    cancel()                                           # a late press: no harm
    gates[0].set()


def test_a_failure_is_the_error_card_and_the_progress_goes(window, gates, tmp_path):
    remote, host = window.browser.remote, window._toasts
    gates.fail = {"a.txt"}
    assert remote.queue_download("/a.txt", str(tmp_path / "a.txt"))
    assert wait_until(lambda: host._activity is not None and host._activity.bar.value() == 50)
    gates[0].set()
    assert wait_until(lambda: not remote.busy)
    assert host._error is not None and host._error.isVisible()
    assert "a.txt failed" in host._error.text.text()
    assert not host._activity.isVisible()              # no progress left hanging


def test_dismissed_during_a_batch_it_stays_out_of_sight_until_the_end(window, gates,
                                                                       tmp_path):
    remote, host = window.browser.remote, window._toasts
    for name in ("a.txt", "b.txt"):
        assert remote.queue_download(f"/{name}", str(tmp_path / name))
    assert wait_until(lambda: host._activity is not None and host._activity.bar.value() == 25)
    card = host._activity
    card.close_button.click()
    gates[0].set()
    assert wait_until(lambda: remote.transfers.items()[1].status == tl.RUNNING
                      and remote._percent == 50)
    qt_pump(100)
    # the next file's progress stays out of sight (a.txt's outcome may show)
    assert not (card.isVisible() and card.bar.isVisibleTo(card))
    assert not card.text.text().startswith("Downloading")
    gates[1].set()
    assert wait_until(lambda: not remote.busy)
    assert wait_until(lambda: card.isVisible() and card.text.text().startswith("Downloaded")
                      and "b.txt" in card.text.text())
    # the next batch shows its progress again
    assert remote.queue_download("/c.txt", str(tmp_path / "c.txt"))
    assert wait_until(lambda: card.isVisible() and card.text.text() == "Downloading c.txt")
    gates[2].set()


def test_a_download_saved_as_ends_with_the_saved_card(window, monkeypatch, tmp_path):
    remote, host = window.browser.remote, window._toasts
    target = tmp_path / "Desktop" / "a copy.txt"
    target.parent.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: (str(target), "")))
    tree = remote.tree
    for i in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(i)
        item.setSelected(item.text(0) == "a.txt")
    remote._download()
    assert wait_until(lambda: not remote.busy and target.exists())
    assert wait_until(lambda: any(t.objectName() == "savedToast" for t in host.toasts))
    card = next(t for t in host.toasts if t.objectName() == "savedToast")
    assert card.title.text() == "File saved" and card.body.text() == "a copy.txt"
    assert card.detail.text() == "in Desktop · 15 bytes"
    # the progress went; no second card says the same
    assert host._activity is None or not host._activity.isVisible()


def test_the_transfer_report_ends_with_the_saved_card(window, monkeypatch, tmp_path):
    panel, host = window.browser.panel, window._toasts
    target = tmp_path / "transfers.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: (str(target), "")))
    panel._save_report()
    assert target.exists()
    card = host.toasts[-1]
    assert card.objectName() == "savedToast" and card.title.text() == "Transfer report saved"
    assert card.body.text() == "transfers.txt"

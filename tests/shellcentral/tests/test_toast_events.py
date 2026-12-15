"""A host that shows toasts itself: every message and every transfer's progress
as events, and NikShBridge's own cards only where the host wants them."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtWidgets import QWidget  # noqa: E402

from shellcentral.gui.toast import ToastHost  # noqa: E402

from test_control import bridge, wait_until  # noqa: E402,F401 - a fixture


@pytest.fixture()
def host(qapp):
    window = QWidget()
    window.resize(900, 600)
    window.show()
    toasts = ToastHost(window)
    toasts.said, toasts.went = [], []
    toasts.told.connect(toasts.said.append)
    toasts.moved.connect(toasts.went.append)
    yield toasts
    window.deleteLater()


def test_every_message_is_told_once(host, tmp_path):
    path = tmp_path / "slog.txt"
    path.write_text("x")
    host.show("Connected to QNX", "ok")
    host.show("Careful", "warn")
    host.show("Follows the warning", "info")           # (its card waits a moment)
    host.error("It failed")
    host.saved(str(path), "Log")
    assert [(t["kind"], t["text"]) for t in host.said] == [
        ("ok", "Connected to QNX"), ("warn", "Careful"), ("info", "Follows the warning"),
        ("error", "It failed"), ("ok", "Log saved")]
    assert host.said[-1]["path"] == str(path) and host.said[0]["path"] is None
    assert set(host.said[0]) == {"toast", "kind", "text", "detail", "path"}
    assert len({t["toast"] for t in host.said}) == 5
    card = host._activity
    card.hold.timeout.emit()                             # the held one shows now
    assert len(host.said) == 5


def test_a_progress_has_one_id_a_bounded_rate_and_an_end(host):
    work, stopped = object(), []
    for percent in range(0, 101):
        host.activity("Uploading a.bin", progress=percent, owner=work,
                      on_cancel=lambda: stopped.append(1))
    host.end_progress(work, "done")
    assert len({p["progress"] for p in host.went}) == 1 and len(host.went) < 20
    first, last = host.went[0], host.went[-1]
    assert set(first) == {"progress", "text", "detail", "percent", "state", "can_cancel"}
    assert (first["percent"], first["state"], first["can_cancel"]) == (0, "running", True)
    assert (last["percent"], last["state"], last["can_cancel"]) == (100, "done", False)
    assert host.said == []                               # a progress is no toast
    host.end_progress(work, "done")
    assert host.went[-1] is last                         # its end comes once


def test_cancel_by_id(host):
    work, stopped = object(), []
    host.activity("Uploading", progress=3, owner=work, on_cancel=lambda: stopped.append(1))
    assert host.cancel(host.went[0]["progress"]) and stopped == [1]
    assert not host.cancel("nothing")


def test_without_own_cards_nothing_shows_and_all_is_told(host, tmp_path):
    host.show("before", "ok")
    host.silent = True
    assert host.toasts == []
    work = object()
    assert host.show("a", "ok") is not None              # (callers look for None: no window)
    assert host.error("b") is not None and host.saved(str(tmp_path / "f"), "file") is not None
    host.activity("c", progress=10, owner=work)
    host.end_progress(work, "cancelled")
    assert host.toasts == []
    assert [t["text"] for t in host.said] == ["before", "a", "b", "File saved"]
    assert [p["state"] for p in host.went] == ["running", "cancelled"]
    host.silent = False
    host.show("again", "ok")
    assert len(host.toasts) == 1


def test_over_the_process_interface(bridge):  # noqa: F811
    from shellcentral.gui.control import FEATURES
    assert "toasts" in FEATURES
    win = bridge.widget.main_window
    assert bridge.out.reply(bridge.request("ui"))["result"]["toasts"] is True
    assert bridge.out.reply(bridge.request("set_chrome", toasts=False))["ok"]
    assert wait_until(lambda: win._toasts.silent)
    win.notify("Hello", "ok")
    assert wait_until(lambda: bridge.out.events("toast"))
    assert bridge.out.events("toast")[-1]["text"] == "Hello" and win._toasts.toasts == []
    stopped = []
    win._toasts.activity("Uploading", progress=1, owner=win, on_cancel=lambda: stopped.append(1))
    assert wait_until(lambda: bridge.out.events("progress"))
    rid = bridge.request("cancel_progress",
                         progress=bridge.out.events("progress")[-1]["progress"])
    assert bridge.out.reply(rid)["ok"] and wait_until(lambda: stopped)
    assert "no progress" in bridge.out.reply(bridge.request("cancel_progress", progress="p999"))["error"]


def test_a_transfer_tells_how_it_ended(qapp, ssh, ssh_server, tmp_path, monkeypatch):
    from shellcentral.gui import sftp_browser as sb
    window = QWidget()
    window._toasts = ToastHost(window)
    went = []
    window._toasts.moved.connect(went.append)
    page = sb.SftpBrowser(ssh)
    page.setParent(window)
    window.show()
    try:
        assert wait_until(lambda: not page.busy)
        local = tmp_path / "a.txt"
        local.write_bytes(b"data")
        page.queue_upload(str(local), "/a.txt")
        assert wait_until(lambda: went and went[-1]["state"] == "done")
        assert went[0]["text"] == "Uploading a.txt"

        def fails(*a, **k):
            raise OSError("no such thing")
        monkeypatch.setattr(sb, "put_atomic", fails)
        page.queue_upload(str(local), "/b.txt")
        assert wait_until(lambda: went[-1]["state"] == "failed")
        assert len({p["progress"] for p in went}) == 2
    finally:
        page.close_browser()
        window.deleteLater()

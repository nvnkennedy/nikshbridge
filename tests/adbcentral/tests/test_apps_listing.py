"""The Apps page keeps its list current: a listing that hangs does not block
Refresh, a failed one is tried again by itself, an app just installed is shown
and selected, and the page lists again when it comes back after a while.

Headless (Qt offscreen); the device is a fake and the jobs are held by the test."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from adbcentral.results import OperationResult  # noqa: E402


class _Device:
    def __init__(self):
        self.packages = ["com.example.app"]

    def list_packages(self, *_a, **_k):
        return OperationResult(True, "list_packages", value=list(self.packages))

    def install(self, path, **_k):
        self.packages.append("com.new.game")
        return OperationResult(True, "install", value="Success")


@pytest.fixture
def page(qapp, monkeypatch):
    """The Apps page, its jobs held in ``page.held`` until the test lets them run."""
    from adbcentral.gui import apps_panel as ap

    held = []
    clock = [1000.0]

    def run(jobs, fn, on_done=None, on_fail=None):
        held.append((fn, on_done, on_fail))

    monkeypatch.setattr(ap, "run_job", run)
    monkeypatch.setattr(ap.time, "monotonic", lambda: clock[0])
    timers = []
    monkeypatch.setattr(ap.QTimer, "singleShot", staticmethod(lambda ms, fn: timers.append((ms, fn))))
    device = _Device()
    panel = ap.AppsPanel(device)
    panel.held, panel.clock, panel.timers, panel.device = held, clock, timers, device
    try:
        yield panel
    finally:
        panel.close_panel()


def _finish(job, fail=None):
    fn, on_done, on_fail = job
    if fail is not None:
        on_fail(fail)
    else:
        on_done(fn())


def _rows(panel):
    return [panel.list.item(i).text() for i in range(panel.list.count())]


def test_refresh_is_not_blocked_by_a_listing_that_hangs(page):
    """A listing that never answered (the device went away, adb restarting)
    kept the page on Loading…: every Refresh only queued behind it."""
    page.refresh()
    stuck = page.held.pop()
    page.clock[0] += 3
    page.refresh()  # it only just started: this one waits for it
    assert page.held == []
    page.clock[0] += page._STUCK_S
    page.refresh()  # it has hung: a new listing starts
    assert len(page.held) == 1
    _finish(page.held.pop())
    assert _rows(page) == ["com.example.app"]
    page.device.packages = ["com.stale.answer"]
    _finish(stuck)  # its late answer changes nothing
    assert _rows(page) == ["com.example.app"] and not page._listing


def test_a_failed_listing_is_tried_again_by_itself(page):
    page.refresh()
    _finish(page.held.pop(), fail="adb: device offline")
    assert "trying again" in _rows(page)[0]
    (delay, retry), = page.timers
    assert delay == page._RETRY_MS[0]
    retry()
    _finish(page.held.pop())
    assert _rows(page) == ["com.example.app"]


def test_retries_end_with_the_reason_and_refresh_starts_over(page):
    page.refresh()
    for _ in range(page._RETRIES):
        _finish(page.held.pop(), fail="adb: device offline")
        page.timers.pop()[1]()
    _finish(page.held.pop(), fail="adb: device offline")
    assert page.timers == [] and _rows(page)[0].startswith("Could not list packages — Refresh")
    page.refresh()  # the user's Refresh: retries again
    _finish(page.held.pop(), fail="adb: device offline")
    assert len(page.timers) == 1


def test_an_installed_app_is_shown_and_selected_even_past_the_filter(page, monkeypatch):
    page.refresh()
    _finish(page.held.pop())
    page.filt.setText("example")
    monkeypatch.setattr(page, "_ask_splits", lambda files: False)
    from adbcentral.gui import apps_panel as ap

    monkeypatch.setattr(ap.QFileDialog, "getOpenFileNames",
                        staticmethod(lambda *a, **k: (["C:/apks/game.apk"], "")))
    page._install()
    _finish(page.held.pop())  # the install
    _finish(page.held.pop())  # the listing after it
    assert page.filt.text() == ""
    assert page.list.currentItem().text() == "com.new.game"


def test_the_page_lists_again_when_it_comes_back_after_a_while(page, qapp):
    page.show()
    _finish(page.held.pop())  # the first listing, on first view
    page.hide()
    page.device.packages.append("com.installed.elsewhere")
    page.clock[0] += 2
    page.show()
    assert page.held == []  # just listed: not again
    page.hide()
    page.clock[0] += page._STALE_S
    page.show()
    _finish(page.held.pop())
    assert "com.installed.elsewhere" in _rows(page)
    page.hide()


def test_coming_back_keeps_the_rows_and_the_selected_package(page, qapp):
    """The re-list on coming back cleared the page to Loading…: the package
    selected and the actions on it were gone."""
    page.show()
    _finish(page.held.pop())
    page._select_package("com.example.app")
    page.hide()
    page.clock[0] += page._STALE_S + 1
    page.show()
    assert "com.example.app" in _rows(page)  # the rows stay while it lists
    assert page._selected() == "com.example.app"
    _finish(page.held.pop())
    assert page._selected() == "com.example.app"
    page.hide()

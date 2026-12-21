"""File Transfer after ``adb root``, ``adb disable-verity`` and a reboot: the
device pane comes back by itself, whoever restarted the device.

The device is simulated under a real :class:`ADBHandler` (its adb runner is
replaced): the engine's own listing, boot wait and logging run.  Headless (Qt
offscreen); no adb, no device, no network."""
from __future__ import annotations

import os
import threading
import time
import types

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QTimer  # noqa: E402

from adbcentral import adbproc  # noqa: E402
from adbcentral.config import ADBConfig  # noqa: E402
from adbcentral.core import ADBHandler  # noqa: E402
from adbcentral.exceptions import ADBCancelledError, ADBTimeoutError  # noqa: E402
from adbcentral.gui import file_browser as fb  # noqa: E402
from adbcentral.results import CommandResult  # noqa: E402

from test_adb_processes import _close, _connect, _Device, _pump, _tab  # noqa: E402

SERIAL = "FAKE123"
HANG = object()


class _Engine(ADBHandler):
    """The real engine over a simulated device: only the adb runner is ours."""

    def __init__(self, bench):
        self.lines = []
        super().__init__(ADBConfig(serial=SERIAL), log_callback=self.lines.append)
        self._adb = "adb"
        self.bench = bench

    def _exec(self, args, *, timeout, target, check, binary=False, cancel=None, log_as=None):
        bench = self.bench
        if threading.current_thread() is threading.main_thread():
            bench.on_the_window.append(" ".join(args))
        started = time.monotonic()
        with bench.lock:
            bench.argvs.append(self._base(target=target) + list(args))
        command = " ".join(args)
        reply = bench.answer(list(args))
        if reply is HANG:
            stop = adbproc.cancel_check(cancel) or (lambda: False)
            with bench.lock:
                bench.hanging += 1
            try:
                while not stop():
                    if timeout is not None and time.monotonic() - started >= timeout:
                        raise ADBTimeoutError(f"adb command timed out after {timeout}s: {command!r}")
                    if bench.closed:
                        break
                    time.sleep(0.01)
                raise ADBCancelledError(f"adb {command} was cancelled")
            finally:
                with bench.lock:
                    bench.hanging -= 1
        code, out, err = reply
        return CommandResult(command, code, out, err, time.monotonic() - started, device=SERIAL)


class _Bench(_Device):
    """A device that can be rooted, rebooted and left half booted."""

    def __init__(self):
        super().__init__()
        self.config = ADBConfig(serial=SERIAL)
        self.lock = threading.Lock()
        self.argvs = []
        self.on_the_window = []  # adb calls made on the window's thread
        self.hanging = 0
        self.closed = False
        self.state = "device"
        self.boot = 1
        self.booted = True
        self.uid = 2000
        self.verity = "enforcing"
        self.hang_ls = False
        self.folders = {"/sdcard": ["Download"], "/": ["sdcard"], "/data": ["local"],
                        "/data/local": []}
        self.unreadable = 0  # how many listings still fail
        self.transfers = []
        self.engine = _Engine(self)

    def answer(self, args):
        if args[0] == "devices":
            row = "" if self.state is None else f"{SERIAL} {self.state} product:x\n"
            return 0, "List of devices attached\n" + row, ""
        if self.state != "device":
            return 1, "", f"error: device '{SERIAL}' not found"
        command = args[-1]
        flag, boot = "1" if self.booted else "", f"{self.boot:08d}-0000-4000-8000-000000000000"
        if command == ADBHandler._BOOT_READ:
            return 0, f"{flag}\n{boot}\n", ""
        if "@@" in command and "id -u" in command:
            return 0, f"@@{self.uid}|{self.verity}|{flag}|{boot}\n", ""
        if "ls -la" in command:
            if self.hang_ls:
                return HANG
            path = next((p for p in sorted(self.folders, key=len, reverse=True)
                         if f"{p.rstrip('/')}/" in command), None)
            if self.unreadable > 0:
                self.unreadable -= 1
                return 1, "", "ls: /sdcard/: Transport endpoint is not connected"
            if path is None or (path == "/" and "/gone" in command):
                return 1, "", "ls: no such folder: No such file or directory"
            rows = [f"drwxrwx--x 2 root root 4096 2026-12-12 10:00 {name}"
                    for name in self.folders[path]]
            return 0, "\n".join(["total 8", *rows]) + "\n", ""
        return 0, "", ""

    # ---- what the panels call: the real engine ----
    def shell(self, command, **kwargs):
        return self.engine.shell(command, **kwargs)

    def get_state(self, **kwargs):
        return self.engine.get_state(**kwargs)

    def wait_for_boot(self, *args, **kwargs):
        return self.engine.wait_for_boot(*args, **dict(kwargs, interval=0.05))

    def session_state(self, **kwargs):
        return self.engine.session_state(**kwargs)

    def access_status(self, safe=None):
        return self.engine.access_status(safe=safe)

    def _copy(self, *_args, on_progress=None, cancel_event=None, safe=None, **_kw):
        """A push or pull on a stream that died: it ends only when told to."""
        self.transfers.append(cancel_event)
        if on_progress:
            on_progress(30)
        while not cancel_event.is_set() and not self.closed:
            time.sleep(0.01)
        raise ADBCancelledError("adb pull cancelled; the unfinished file was removed")

    push = pull = _copy

    def listings(self):
        with self.lock:
            return [a for a in self.argvs if "ls -la" in a[-1]]


def _report(tab, state):
    """What the main window's device tracker tells every tab."""
    rows = [types.SimpleNamespace(serial="OTHER", state="device")]
    if state is not None:
        rows.append(types.SimpleNamespace(serial=SERIAL, state=state))
    note = getattr(tab, "note_tracked_devices", None)
    if note is not None:
        note(rows)


def _leave(tab, bench, state=None):
    bench.state = state
    _report(tab, state)


def _return(tab, bench):
    bench.state = "device"
    _report(tab, "device")


def _names(page):
    """The names listed in the device pane (without the row to the parent)."""
    table = page.remote_table
    rows = [table.item(r, 0) for r in range(table.rowCount())]
    names = [(item.data(fb.Qt.UserRole) or (item.text(),))[0] for item in rows]
    return [name for name in names if name != ".."]


class _Heartbeat(QTimer):
    """The longest pause between two ticks of the event loop."""

    def __init__(self):
        super().__init__()
        self.longest, self._last = 0.0, None
        self.timeout.connect(self._beat)
        self.start(10)

    def _beat(self):
        now = time.monotonic()
        if self._last is not None:
            self.longest = max(self.longest, now - self._last)
        self._last = now


def _only_by_serial(device):
    """Every call names the device by its serial, never by a transport id."""
    for argv in device.argvs:
        assert "-t" not in argv
        assert argv[1:3] == ["-s", SERIAL] or argv[1] == "devices", argv


def _notice(page):
    """The text in the pane's notice row, "" while it is hidden."""
    return "" if page.remote_notice.isHidden() else page.remote_notice.text.toolTip()


def _free_slots(tab):
    return tab._adb_gate._free


def _reboot(tab, device, *, booted=True, before=None):
    """The device restarts by itself; *before* runs while it is away."""
    _leave(tab, device)
    device.boot += 1
    device.booted = booted
    if before is not None:
        before()
    _return(tab, device)


@pytest.fixture
def bench(qapp, monkeypatch):
    """``(device, tab, first Files page)``, the page listed."""
    monkeypatch.setattr(fb.FileBrowser, "LIST_LIMIT_S", 1.0, raising=False)
    monkeypatch.setattr(fb.FileBrowser, "RELIST_MS", 30, raising=False)
    device = _Bench()
    tab = _tab(qapp)
    heart = _Heartbeat()
    try:
        _connect(tab, device)
        _report(tab, "device")
        tab.show()
        tab.show_subtab("files")
        assert _pump(qapp, lambda: tab._built_page("files") is not None)
        page = tab._built_page("files")
        assert _pump(qapp, lambda: _names(page) == ["Download"])
        assert _pump(qapp, lambda: tab._recovery is None or tab._recovery.info)
        heart.longest = 0.0  # (building the tab is not what is measured)
        yield device, tab, page
        assert device.on_the_window == []  # the UI thread never waited for the device
        assert heart.longest < 5  # (a busy PC stops a test for over a second)
        _only_by_serial(device)
    finally:
        heart.stop()
        device.closed = True
        _close(qapp, tab)


def test_the_pane_lists_again_after_root_disable_verity_and_a_reboot(qapp, bench):
    """Typed in another window: only the device leaving and coming back says so."""
    device, tab, page = bench
    # adb root: adbd restarts
    _leave(tab, device)
    device.uid = 0
    _return(tab, device)
    assert _pump(qapp, lambda: _names(page) == ["Download"])
    # adb disable-verity, adb reboot, with a listing caught on the dead stream
    device.hang_ls = True
    page.refresh_remote()
    assert _pump(qapp, lambda: device.hanging == 1)
    _leave(tab, device)
    device.hang_ls, device.boot, device.booted = False, 2, False
    device.uid, device.verity = 2000, "disabled"
    device.folders["/sdcard"] = ["after the reboot"]
    before = len(device.listings())
    _return(tab, device)  # `device`, long before Android has booted
    _pump(qapp, lambda: False, timeout=0.3)
    assert len(device.listings()) == before  # nothing asked of a half-booted device
    device.booted = True
    assert _pump(qapp, lambda: _names(page) == ["after the reboot"], timeout=30)
    assert _notice(page) == "" and device.hanging == 0
    assert _free_slots(tab) == tab.ADB_SLOTS
    tip = page.device_state.toolTip()
    assert not page.device_state.isHidden()
    assert "does not run as root" in tip and "verity disabled" in tip


def test_the_pane_says_what_it_waits_for_and_lists_the_same_folder(qapp, bench):
    device, tab, page = bench
    device.folders["/data/local"] = ["tmp"]
    page._jump_remote("/data/local")
    assert _pump(qapp, lambda: _names(page) == ["tmp"])
    _leave(tab, device)
    assert "not connected" in _notice(page) and _names(page) == []
    device.boot, device.booted = 2, False
    _return(tab, device)
    assert _notice(page) == "Waiting for device boot…"
    page.refresh_remote()  # F5 meanwhile: nothing is asked of it
    assert _notice(page) == "Waiting for device boot…"
    device.booted = True
    assert _pump(qapp, lambda: _names(page) == ["tmp"])
    assert page.remote_cwd == "/data/local" and _notice(page) == ""


def test_retry_lists_at_once_on_a_device_that_never_says_it_booted(qapp, bench):
    device, tab, page = bench
    _reboot(tab, device, booted=False)
    assert _notice(page) == "Waiting for device boot…"
    page.remote_notice.retry.click()
    assert _pump(qapp, lambda: _names(page) == ["Download"])


def test_boot_that_never_completes_ends_with_retry(qapp, bench, monkeypatch):
    device, tab, page = bench
    monkeypatch.setattr(type(tab._recovery), "BOOT_LIMIT_S", 0.5)
    _reboot(tab, device, booted=False)
    assert _pump(qapp, lambda: "did not finish booting" in _notice(page))
    assert not page.remote_notice.retry.isHidden()
    assert not page.remote_notice.reconnect.isHidden()
    page.remote_notice.retry.click()
    assert _pump(qapp, lambda: _names(page) == ["Download"])
    assert _notice(page) == "" and tab._recovery.state == ""


def test_a_folder_that_is_unreadable_right_after_the_boot_is_tried_again(qapp, bench):
    device, tab, page = bench
    logged = []
    tab.log.connect(logged.append)
    _reboot(tab, device, before=lambda: setattr(device, "unreadable", 2))
    assert _pump(qapp, lambda: _names(page) == ["Download"])
    assert not [line for line in logged if "[ERROR]" in line]  # no toast per try


def test_a_folder_that_is_gone_after_the_boot_gives_way_to_its_parent(qapp, bench):
    device, tab, page = bench
    device.folders["/data/local/usb"] = ["film.mp4"]
    page._jump_remote("/data/local/usb")
    assert _pump(qapp, lambda: _names(page) == ["film.mp4"])
    device.folders["/data/local"] = ["tmp"]
    real = device.answer

    def answer(args):
        if device.boot > 1 and "/data/local/usb" in args[-1]:
            return 1, "", "ls: /data/local/usb/: No such file or directory"
        return real(args)

    device.answer = answer
    _reboot(tab, device)
    assert _pump(qapp, lambda: _names(page) == ["tmp"])
    assert page.remote_cwd == "/data/local"
    assert "/data/local/usb is not on the device any more" in _notice(page)
    page.refresh_remote()
    assert _pump(qapp, lambda: _names(page) == ["tmp"]) and _notice(page) == ""


def test_every_files_tab_comes_back_after_one_wait(qapp, bench):
    device, tab, page = bench
    second = tab.open_files_tab("/data")
    assert _pump(qapp, lambda: _names(second) == ["local"])
    waits = []
    real = device.wait_for_boot
    device.wait_for_boot = lambda *a, **k: (waits.append(1), real(*a, **k))[1]
    _reboot(tab, device, booted=False)
    assert _notice(page) == _notice(second) == "Waiting for device boot…"
    device.folders["/data"] = ["fresh"]
    device.booted = True
    assert _pump(qapp, lambda: _names(page) == ["Download"] and _names(second) == ["fresh"])
    assert waits == [1]
    assert "root" in second.device_state.toolTip()


def test_closing_during_the_wait_ends_it(qapp, bench):
    device, tab, page = bench
    second = tab.open_files_tab("/data")
    assert _pump(qapp, lambda: _names(second) == ["local"])
    _reboot(tab, device, booted=False)
    assert tab.close_files_tab(second)  # one page goes, the other still waits
    assert _notice(page) == "Waiting for device boot…"
    tab.close_session()
    _pump(qapp, lambda: False, timeout=0.2)
    asked = len(device.argvs)
    device.booted = True
    _pump(qapp, lambda: False, timeout=0.3)
    assert len(device.argvs) == asked  # nothing polls for a closed tab


def test_a_reboot_during_a_transfer_fails_it_and_the_queue_goes_on(qapp, bench, tmp_path):
    from adbcentral.gui.transfer_log import CANCELLED, DONE, FAILED

    device, tab, page = bench
    jobs = [(f"/sdcard/{name}", str(tmp_path / name), "pull") for name in ("a.bin", "b.bin")]
    page._enqueue_transfers(jobs, "Pulling 2 items")
    assert _pump(qapp, lambda: len(device.transfers) == 1)

    def finishes(*_args, **_kw):
        return "copied"

    _reboot(tab, device, booted=False, before=lambda: setattr(device, "pull", finishes))
    _pump(qapp, lambda: False, timeout=0.2)
    device.booted = True
    first, second = list(page.transfers)
    assert _pump(qapp, lambda: second.status == DONE)
    assert first.status == FAILED and "the device restarted during the transfer" in first.error
    assert CANCELLED not in (first.status, second.status)
    assert page.transfers.retryable() == [first.id]
    page._retry_transfers([first.id])
    assert _pump(qapp, lambda: [item.status for item in page.transfers] == [DONE, DONE])


def test_a_transfer_and_a_restart_in_the_same_moment_are_told_apart(qapp, bench, tmp_path):
    """Windows' monotonic clock moves in steps of 16 ms: a transfer that began
    in the same step was taken for one begun after the restart, nobody ended
    it, and the queue stood still."""
    device, tab, page = bench
    from adbcentral.gui import file_browser, files_recovery

    frozen = types.SimpleNamespace(**{n: getattr(time, n) for n in dir(time) if n[0] != "_"})
    frozen.monotonic = lambda now=time.monotonic(): now
    for module in (file_browser, files_recovery):
        assert module.time is time
    page._enqueue_transfers([("/sdcard/a.bin", str(tmp_path / "a.bin"), "pull")], "Pulling")
    started = page._transfer
    real = file_browser.time, files_recovery.time
    file_browser.time = files_recovery.time = frozen
    try:
        started_again = frozen.perf_counter()
        _reboot(tab, device, booted=False)
        assert started._started < started_again < tab._recovery._since
    finally:
        file_browser.time, files_recovery.time = real
    device.booted = True
    assert _pump(qapp, lambda: page._transfer is None)  # it was ended


def test_queued_transfers_end_when_the_device_does_not_come_back(qapp, bench, tmp_path):
    from adbcentral.gui.transfer_log import FAILED

    device, tab, page = bench
    _leave(tab, device)
    page._enqueue_transfers([("/sdcard/a", str(tmp_path / "a"), "pull")], "Pulling a")
    assert device.transfers == [] and "waiting for the device" in page.bar.format()
    tab._recovery.give_up("The device did not come back.")
    (item,) = list(page.transfers)
    assert item.status == FAILED and page.transfers.retryable() == [item.id]
    assert "did not come back" in _notice(page) and page.bar.isHidden()


def test_a_transfer_started_after_the_restart_is_left_alone(qapp, bench, tmp_path):
    """Nobody saw the device leave: the question whether it restarted is asked
    while a transfer of the new boot already runs."""
    device, tab, page = bench
    device.boot = 2
    tab._files_recovery("returned", reload=True)
    page._enqueue_transfers([("/sdcard/a", str(tmp_path / "a"), "pull")], "Pulling a")
    assert _pump(qapp, lambda: len(device.transfers) == 1)
    assert _pump(qapp, lambda: tab._recovery.info["boot_id"].startswith("00000002"))
    _pump(qapp, lambda: False, timeout=0.2)
    assert not device.transfers[0].is_set() and page._transfer is not None
    page.cancel_transfers()


def test_a_restart_nobody_saw_is_found_when_the_shell_is_back(qapp, bench):
    """Without the device tracker (a remote adb server) the tab's own
    reconnect is what says the device is back."""
    device, tab, page = bench
    device.hang_ls = True
    page.refresh_remote()
    assert _pump(qapp, lambda: device.hanging == 1)
    device.hang_ls, device.boot, device.folders["/sdcard"] = False, 2, ["new boot"]
    tab._on_reconnected(True)
    assert _pump(qapp, lambda: _names(page) == ["new boot"])
    assert device.hanging == 0


def test_a_listing_that_hangs_ends_in_the_pane_with_retry(qapp, bench, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    device, tab, page = bench
    modal = []
    for name in ("warning", "information", "critical", "question"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: modal.append(a))
    device.hang_ls = True
    page.refresh_remote()
    assert _pump(qapp, lambda: "did not answer within 1 s" in _notice(page), timeout=30)
    assert device.hanging == 0 and modal == []
    assert not page.remote_notice.retry.isHidden()
    assert any("timed out, exit 124" in line for line in device.engine.lines)
    device.hang_ls = False
    page.remote_notice.retry.click()
    assert _pump(qapp, lambda: _names(page) == ["Download"]) and _notice(page) == ""


def test_a_slow_listing_can_be_cancelled(qapp, bench, monkeypatch):
    device, tab, page = bench
    monkeypatch.setattr(fb.FileBrowser, "LIST_LIMIT_S", 30.0)
    monkeypatch.setattr(fb.FileBrowser, "LIST_SLOW_MS", 50)
    device.hang_ls = True
    page.refresh_remote()
    assert _pump(qapp, lambda: not page.remote_notice.isHidden())
    assert not page.remote_notice.cancel.isHidden() and page.remote_notice.retry.isHidden()
    page.remote_notice.cancel.click()
    assert "cancelled" in _notice(page) and not page.remote_notice.retry.isHidden()
    assert _pump(qapp, lambda: device.hanging == 0 and _free_slots(tab) == tab.ADB_SLOTS)
    assert "cancelled" in _notice(page)  # its late answer changes nothing


def test_another_folder_does_not_wait_for_a_listing_that_hangs(qapp, bench, monkeypatch):
    device, tab, page = bench
    monkeypatch.setattr(fb.FileBrowser, "LIST_LIMIT_S", 30.0)
    device.hang_ls = True
    page.refresh_remote()
    assert _pump(qapp, lambda: device.hanging == 1)
    device.hang_ls = False
    page._jump_remote("/data")
    assert _pump(qapp, lambda: _names(page) == ["local"], timeout=30)


def test_slots_held_by_dead_calls_do_not_hold_the_listing(qapp, bench):
    device, tab, page = bench
    release = threading.Event()
    gate = tab._adb_gate
    held = [threading.Thread(target=gate.wrap(lambda: release.wait(20)), daemon=True)
            for _ in range(tab.ADB_SLOTS)]
    for thread in held:
        thread.start()
    try:
        assert _pump(qapp, lambda: _free_slots(tab) == 0)
        device.folders["/sdcard"] = ["listed"]
        page.refresh_remote()
        assert _pump(qapp, lambda: _names(page) == ["listed"], timeout=30)
    finally:
        release.set()
        for thread in held:
            thread.join(5)
    assert _free_slots(tab) == tab.ADB_SLOTS


def test_a_mistyped_folder_says_so_in_the_pane_and_the_last_one_stays(qapp, bench):
    device, tab, page = bench
    page._jump_remote("/gone")
    assert _pump(qapp, lambda: "/gone: " in _notice(page))
    assert _names(page) == ["Download"] and page.remote_cwd == "/sdcard"


def test_files_calls_are_logged_with_exit_code_and_duration(qapp, bench):
    device, tab, page = bench
    lines = device.engine.lines
    assert any("$ adb shell ls -la" in line for line in lines)
    assert any("-> shell: ok, exit 0 (" in line for line in lines)
    assert any("-> device state: ok, exit 0 (" in line for line in lines)


def test_an_adb_restart_holds_the_pane_without_asking_adb(qapp, bench):
    device, tab, page = bench
    tab.prepare_for_adb_restart()
    asked = len(device.argvs)
    _leave(tab, device)
    _return(tab, device)
    page.refresh_remote()
    page.remote_notice.retry.click()
    _pump(qapp, lambda: False, timeout=0.3)
    assert len(device.argvs) == asked and "ADB server" in _notice(page)
    tab._adb_restart_in_progress = False
    tab._on_reconnected(True)
    assert _pump(qapp, lambda: _names(page) == ["Download"])


def test_the_main_window_passes_every_tracker_report_on():
    """One empty report is not shown in the device list, but adb root takes
    the device away for no longer than that."""
    from adbcentral.gui.main_window import MainWindow

    seen = []
    tab = types.SimpleNamespace(note_tracked_devices=seen.append)
    window = types.SimpleNamespace(_tracker_reports=0, _on_devices=lambda devices: None,
                                   _device_tabs=lambda: [tab, object()])
    MainWindow._on_tracked_devices(window, [])
    assert seen == [[]]


@pytest.mark.parametrize("text", ["", "The device did not finish booting within 180 s.",
                                  "/sdcard/Android: " + "no answer " * 40])
def test_the_notice_is_whole_in_a_small_window(qapp, bench, text):
    from cutcheck import cut_widgets

    device, tab, page = bench
    tab.resize(930, 522)
    if text:
        page._show_listing_failed(text)
    _pump(qapp, lambda: False, timeout=0.1)
    assert cut_widgets(page) == []
    if text:
        # at the foot of the list, clear of the row to the parent folder
        table, notice = page.remote_table, page.remote_notice
        assert table.rect().contains(notice.geometry())
        assert notice.y() - table.viewport().y() > table.rowHeight(0)
    if os.environ.get("NIKSHBRIDGE_GRAB"):
        page.window().grab().save(f"{os.environ['NIKSHBRIDGE_GRAB']}-{len(text)}.png")


# ---- the slots ---- #
def test_a_wait_for_a_slot_ends_by_cancel_or_by_patience():
    from adbcentral.gui.device_tab import _AdbGate, _GateClosed

    gate = _AdbGate(1)
    assert gate.acquire()
    assert gate.acquire(patience=0.05) is False
    cancel = threading.Event()
    threading.Timer(0.1, cancel.set).start()
    with pytest.raises(_GateClosed):
        gate.acquire(cancel=cancel)
    assert gate.wrap(lambda: "ran", patience=0.05)() == "ran"
    assert gate._free == 0  # it ran without a slot, and gave none back
    gate.release()
    assert gate._free == 1


# ---- the engine's transfers ---- #
@pytest.fixture
def stalled(monkeypatch, tmp_path):
    """``pull(state, grow)``: a pull by an adb that prints nothing and never
    ends; *state* answers for the device list."""
    import subprocess
    import sys

    monkeypatch.setattr(ADBHandler, "_GONE_AFTER_S", 0.5)
    monkeypatch.setattr(ADBHandler, "_GONE_EVERY_S", 0.1)
    monkeypatch.setattr("adbcentral.core._TransferWatch.LOCAL_EVERY_S", 0.05)
    monkeypatch.setattr("adbcentral.core._TransferWatch.DELAY_S", 0.05)
    target = tmp_path / "big.bin"

    def pull(state, code, **kwargs):
        handler = ADBHandler(ADBConfig(serial=SERIAL))
        handler._adb = "adb"
        looks = []
        monkeypatch.setattr(handler, "_listed_state",
                            lambda **_kw: (looks.append(1), state)[1])
        monkeypatch.setattr(handler, "_spawn", lambda _cmd, **kw: subprocess.Popen(
            [sys.executable, "-c", code, str(target)], **kw))
        return handler, looks, lambda: handler.pull("/sdcard/big.bin", str(target), **kwargs)

    return pull


def test_a_copy_to_a_device_that_is_gone_ends(stalled):
    _handler, looks, pull = stalled(None, "import time; time.sleep(60)")
    started = time.monotonic()
    with pytest.raises(ADBTimeoutError, match="not connected and nothing was copied"):
        pull()
    assert time.monotonic() - started < 20 and len(looks) == 3


def test_a_copy_that_moves_is_never_cut(stalled, monkeypatch):
    # (a copy that moves writes every 0.15 s; the 0.5 s the fixture gives for speed was shorter than the stand-in's own start on a
    #  busy PC - a fresh Python at the runner's lowest priority, 21.12. at 94-100 % load - and it was cut before its first byte:
    #  the start gets room, every gap between its writes stays far below it)
    monkeypatch.setattr(ADBHandler, "_GONE_AFTER_S", 3.0)
    code = ("import sys, time\n"
            "with open(sys.argv[1], 'wb') as fh:\n"
            "    for _ in range(12):\n"
            "        fh.write(b'x' * 1000); fh.flush(); time.sleep(0.15)\n")
    _handler, _looks, pull = stalled(None, code)
    assert pull().size_bytes == 12000


def test_a_copy_that_stalls_on_a_device_that_is_there_has_the_whole_limit(stalled):
    _handler, looks, pull = stalled("device", "import time; time.sleep(60)", timeout=2)
    with pytest.raises(ADBTimeoutError, match="nothing was copied for 2 s"):
        pull()
    assert looks

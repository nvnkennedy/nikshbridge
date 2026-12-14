"""Brings a device tab's File Transfer pages back after the device restarted.

A reboot, ``adb root`` and ``adb unroot`` end every adb stream, and a device
is listed as ``device`` again long before its storage is mounted: a folder
listing asked for then hangs or fails, and nothing asked for another one.
:class:`DeviceRecovery` is told when the device leaves and returns (whoever
restarted it: the main window's device tracker, or the tab's own reconnect),
waits for Android to boot and has the pages list their folder again.  One
wait serves every Files page of the tab.

Everything that runs adb runs on a worker (``run_job``); an answer that comes
after the next loss, or after the tab closed, is dropped by its generation.
"""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, QTimer

from ..exceptions import ADBError
from .qtutil import close_jobs, run_job

WAITING_BOOT = "Waiting for device boot…"
WAITING_DEVICE = "The device is not connected. Waiting for it to come back…"


class DeviceRecovery(QObject):
    """One per device tab.  *handler* is the tab's ADBHandler, *pages* a
    callable returning its built Files pages, *trace* a log-panel-only sink."""

    # how long a returned device gets to finish booting
    BOOT_LIMIT_S = 180.0
    # how long the pages wait for a device that left, before they say so
    AWAY_LIMIT_S = 180.0

    def __init__(self, handler, pages, trace, parent=None):
        super().__init__(parent)
        self._handler, self._pages, self._trace = handler, pages, trace
        # "": the device is there; "away": it left; "boot": waiting for it to
        # boot; "failed": a wait ran out of time (the pages offer Retry)
        self.state = ""
        self.info = {}  # the last session_state read (empty: never read)
        self._text = ""  # what the pages show while state is "away" or "boot"
        # Streams opened before this moment are dead.  (perf_counter: the
        # monotonic clock moves in steps of 16 ms on Windows)
        self._since = 0.0
        self._gen = 0
        self._cancel = None  # the running worker's
        self._reading = False  # a read (_read) is under way
        self._reload = False  # ... and the pages list again after it
        self._claimed = False  # ... asked because the device is said to be back
        self._firm = False  # the wait is ended by who began it, not by Retry
        self._no_boot_flag = False  # this device never sets sys.boot_completed
        self._flag_read_again = False  # (see _flag_timer)
        self._closed = False
        self._jobs = []
        self._away_timer = QTimer(self)
        self._away_timer.setSingleShot(True)
        self._away_timer.timeout.connect(self._away_too_long)
        # A device that lists folders but has not booted by then never says
        # so (some images): its next boot is not waited for by that flag.
        self._flag_timer = QTimer(self)
        self._flag_timer.setSingleShot(True)
        self._flag_timer.timeout.connect(self._read_flag_again)

    # ---- what happened to the device ----
    def lost(self, text: str = WAITING_DEVICE, *, limited: bool = True) -> None:
        """The device left (or is about to): nothing is asked of it until
        :meth:`returned`.  *limited* False: the caller ends the wait itself."""
        if self._closed:
            return
        self._stop_worker()
        self.state, self._text, self._firm = "away", text, not limited
        self._since = time.perf_counter()
        for page in self._pages():
            page.device_lost(text)
        if limited:
            self._away_timer.start(int(self.AWAY_LIMIT_S * 1000))
        else:
            self._away_timer.stop()

    def returned(self, *, reload: bool = False, was_away: bool = False) -> None:
        """The device is listed as ``device``.  After a loss (or when
        *was_away* says there was one) the pages come back once it has
        booted; without one it is asked whether it restarted meanwhile.
        *reload*: the pages list again even when it did not."""
        if self._closed or self.state == "boot":
            return
        if not self.state and was_away:
            self._since = time.perf_counter()
        if self.state or was_away:
            self._wait_for_boot()
        else:
            self._since = time.perf_counter()
            self._claimed, self._reload = True, self._reload or reload
            self._read()

    def _away_too_long(self) -> None:
        self.give_up("The device did not come back.")

    def give_up(self, text: str) -> None:
        """No more waiting: the pages say why and offer Retry."""
        if self._closed or self.state not in ("away", "boot"):
            return
        self._stop_worker()
        self.state = "failed"
        self._trace(f"[WARNING] File Transfer: {text}")
        for page in self._pages():
            page.device_failed(text)

    def retry(self) -> None:
        """Retry in a page that waits: its folder is listed right away,
        whatever the device says about its boot."""
        if not self._closed and self.state in ("away", "boot") and not self._firm:
            self._back({}, relist=False)

    def adopt(self, page) -> None:
        """A new Files page: it waits with the others, or shows what is known."""
        if self._closed:
            return
        page.listed.connect(self._on_listed)
        page.retry_requested.connect(self.retry)
        if self.state in ("away", "boot"):
            page.device_lost(self._text)
        elif self.info:
            page.set_device_state(self.info)

    def close(self) -> None:
        self._closed = True
        self._stop_worker()
        close_jobs(self._jobs)

    # ---- workers ----
    def _stop_worker(self) -> None:
        self._gen += 1
        self._reading = self._reload = self._claimed = self._flag_read_again = False
        self._away_timer.stop()
        self._flag_timer.stop()
        cancel, self._cancel = self._cancel, None
        if cancel is not None:
            cancel.set()

    def _run(self, fn, done, failed) -> None:
        """*fn(cancel)* on a worker; its answer counts only while nothing else
        has happened to the device."""
        self._gen += 1
        gen = self._gen
        cancel = self._cancel = threading.Event()

        def current(call):
            return lambda value: call(value) if gen == self._gen and not self._closed else None

        run_job(self._jobs, lambda: fn(cancel), current(done), current(failed))

    def _state_of_device(self, cancel) -> dict:
        read = getattr(self._handler, "session_state", None)
        return dict(read(cancel=cancel, safe=False)) if read is not None else {}

    def _wait_for_boot(self) -> None:
        self._stop_worker()
        self.state, self._text, self._firm = "boot", WAITING_BOOT, False
        for page in self._pages():
            page.device_lost(WAITING_BOOT)
        self._trace("[INFO] File Transfer: waiting for sys.boot_completed=1 "
                    f"(at most {self.BOOT_LIMIT_S:g} s)")
        handler, limit, flagless = self._handler, self.BOOT_LIMIT_S, self._no_boot_flag

        def wait(cancel):
            """``(booted, seconds, the device's state)``"""
            started = time.monotonic()
            while True:
                left = max(0.5, limit - (time.monotonic() - started))
                if not flagless:
                    result = handler.wait_for_boot(left, cancel=cancel, safe=False)
                    if not result["ok"]:
                        return False, result["seconds"], result["state"], {}
                try:
                    info = self._state_of_device(cancel)
                    return True, time.monotonic() - started, "device", info
                except ADBError:  # it went again, or is not up yet
                    if cancel.wait(1.0) or time.monotonic() - started >= limit:
                        return False, time.monotonic() - started, "", {}

        def done(result):
            booted, seconds, state, info = result
            if booted:
                self._trace(f"[OK] File Transfer: the device has booted ({seconds:.1f} s)")
                self._back(info)
            elif state in ("device", ""):
                self.give_up(f"The device did not finish booting within {limit:g} s.")
            else:
                self.give_up(f"The device did not come back within {limit:g} s.")

        self._run(wait, done, lambda message: self.give_up(f"The device did not answer: {message}"))

    def _read(self) -> None:
        """Ask the device which boot and which adbd it is on."""
        if self._reading:
            return  # (its answer covers this call too)
        self._reading = True

        def done(info):
            self._reading = False
            reload, self._reload = self._reload, False
            self._claimed = False
            before = self.info
            changed = bool(before) and any(
                before.get(key) != info.get(key) for key in ("boot_id", "uid"))
            if changed:
                # restarted without anyone seeing it leave
                since = self._since
                self._wait_for_boot()
                self._since = since
                return
            self._learn(info)
            if reload:
                for page in self._pages():
                    page.device_ready(0.0)

        def failed(message):
            self._reading = False
            if self._claimed:  # said to be back, but it does not answer yet
                self._wait_for_boot()

        self._run(self._state_of_device, done, failed)

    def _learn(self, info: dict) -> None:
        if not info:
            return
        self.info = info
        if info.get("boot_completed"):
            self._no_boot_flag = False
            self._flag_timer.stop()
        elif self._flag_read_again:
            self._no_boot_flag = True
        else:
            self._flag_timer.start(int(self.BOOT_LIMIT_S * 1000))
        self._flag_read_again = False
        for page in self._pages():
            page.set_device_state(info)

    def _read_flag_again(self) -> None:
        if not self._closed and not self.state:
            self._flag_read_again = True
            self._since = time.perf_counter()
            self._read()

    def _on_listed(self) -> None:
        """A page listed its folder: the first time, learn the device's state
        (and whether it reports its boot at all: some images never do)."""
        if self._closed or self.state in ("away", "boot"):
            return
        self.state = ""  # (a Retry after a wait that ran out worked)
        if not self.info:
            self._since = time.perf_counter()
            self._read()

    def _back(self, info: dict, *, relist: bool = True) -> None:
        self._stop_worker()
        self.state = ""
        if info:
            self._learn(info)
        else:
            self.info = {}  # read again once a folder has listed
        for page in self._pages():
            page.device_ready(self._since, relist=relist)

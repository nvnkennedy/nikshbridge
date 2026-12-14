"""How many screens run at once, the lighter video of the later ones, what the
screens do when their device goes away, and the upkeep of hidden ones.

Headless (offscreen Qt); no device, adb or scrcpy is used: launches and stops
are stand-ins the test drives.
"""

import os
import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QStackedWidget, QWidget  # noqa: E402

import adbcentral.gui.mirror_panel as mp  # noqa: E402
from adbcentral.gui import screen_limit, screen_registry  # noqa: E402
from adbcentral.gui import settings as settings_mod  # noqa: E402


def _pump(qapp, ms):
    """*ms* of the event loop, and at least as many turns as a chain of timers
    takes: on a busy PC one turn alone can last longer than that."""
    end = time.monotonic() + ms / 1000.0
    turns = 0
    while time.monotonic() < end or turns < 12:
        qapp.processEvents()
        time.sleep(0.005)
        turns += 1


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _Launch:
    """_MirrorLaunchThread stand-in: the test says how the launch went."""

    made = []

    def __init__(self, handler, opts, log_path):
        self.handler, self.opts = handler, opts
        self.done, self.fail = _Signal(), _Signal()
        _Launch.made.append(self)

    def start(self):
        pass

    def cancel(self):
        pass

    def isRunning(self):
        return False

    def isFinished(self):
        return True


class _Stop:
    """_MirrorStopThread stand-in: ends when the test says so."""

    made = []

    def __init__(self, session, window_title=None, window_handle=None):
        self.session, self.at_once = session, False
        self.done = _Signal()
        self.running = True
        _Stop.made.append(self)

    def start(self):
        pass

    def finish(self):
        self.running = False
        self.session.running = False
        self.done.emit(True)

    def isRunning(self):
        return self.running

    def isFinished(self):
        return not self.running


class _Session:
    log_path = None
    pid = 4242

    def __init__(self):
        self.running = True

    def read_log(self):
        return ""

    def stop(self, timeout=None):
        self.running = False


class _Dispatcher:
    def submit(self, fn, *, on_done=None, on_fail=None, priority=10):
        return True

    def stop(self):
        pass


@pytest.fixture
def made(qapp, monkeypatch, tmp_path):
    """Makes panels of devices s1, s2, …; each is a page of one stack."""
    monkeypatch.setattr(settings_mod, "_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_mod, "_DIR", str(tmp_path))
    _Launch.made, _Stop.made = [], []
    monkeypatch.setattr(mp, "_MirrorLaunchThread", _Launch)
    monkeypatch.setattr(mp, "_MirrorStopThread", _Stop)
    monkeypatch.setattr(mp, "_RecWaitThread", _Stop)
    monkeypatch.setattr(mp, "park_thread", lambda thread: None)
    monkeypatch.setattr(mp.MirrorPanel, "embeds_scrcpy", staticmethod(lambda: True))
    monkeypatch.setattr(mp.MirrorPanel, "_scrcpy_needs_installing", lambda self: False)
    monkeypatch.setattr(mp.MirrorPanel, "_RESUME_DELAY_MS", 10)
    screen_limit.forget_all()
    stack = QStackedWidget()
    stack.setAttribute(Qt.WA_DontShowOnScreen, True)
    stack.addWidget(QWidget())
    panels = []

    def make(count):
        for _ in range(count):
            handler = type("H", (), {"serial": f"s{len(panels) + 1}", "config": None})()
            panel = mp.MirrorPanel(handler, {"name": handler.serial}, dispatcher=_Dispatcher())
            panel.logged = []
            panel.log.connect(panel.logged.append)
            panels.append(panel)
            stack.addWidget(panel)
        return panels[-count:]

    make.stack = stack
    stack.show()
    yield make
    for panel in panels:
        panel.close_panel()
    stack.close()
    stack.deleteLater()
    screen_limit.forget_all()
    qapp.processEvents()
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)


def _embedded(panel):
    """Its scrcpy came up and lies in the page."""
    launch = _Launch.made[-1]
    panel._on_mirror_launched(_Session(), True)
    panel._stop_embed_timer()
    panel._embed_on = True  # (off Windows too)
    panel._child_hwnd = 1  # (no window: Win32 calls leave it alone)
    panel._became_ready = True
    panel._refresh_buttons()
    return launch


def _run(panel, seen=None):
    panel.start(embed=True)
    _embedded(panel)
    if seen is not None:
        panel._seen_at = seen


def test_two_quick_starts_cannot_both_take_the_last_place(made):
    settings_mod.set("max_live_screens", 2)
    one, two, three = made(3)
    for panel in (one, two, three):
        panel.start()  # (none of them has come up yet)
    assert len(_Launch.made) == 2
    assert three.status.text() == ("Not started: 2 screens run, the most at once. Stop one, or "
                                   "raise Settings › Screen › Screens at once.")
    assert not three.is_active() and screen_registry.registry().holder(("s3", 0)) is None
    assert not three.btn_mirror.isHidden()


def test_the_screen_out_of_sight_the_longest_is_paused(made, qapp):
    settings_mod.set("max_live_screens", 3)
    one, two, three, four = made(4)
    _run(one, seen=30.0)
    _run(two, seen=10.0)
    _run(three, seen=20.0)
    four.start()
    assert two.is_paused() and not one.is_paused() and not three.is_paused()
    assert two.ended_how() == "paused" and "Paused" in two.status.text()
    assert four.is_active() and len(screen_limit.running()) == 3
    # its page shows while its scrcpy still closes, and there is room: it comes back
    one.stop()
    made.stack.setCurrentWidget(two)
    _pump(qapp, 60)
    assert two._queued_start is not None and not two.is_paused()
    launches = len(_Launch.made)
    next(stop for stop in _Stop.made).finish()
    _pump(qapp, 60)
    assert len(_Launch.made) == launches + 1 and two._launch_pending


def test_what_is_seen_recorded_heard_or_in_its_own_window_is_never_paused(made):
    settings_mod.set("max_live_screens", 4)
    seen, recorded, heard, separate, more = made(5)
    _run(seen)
    made.stack.setCurrentWidget(seen)
    _run(recorded)
    recorded._recording, recorded._rec_mode = True, "device"
    _run(heard)
    heard._sound_asked = True
    separate.start(embed=False)
    separate._on_mirror_launched(_Session(), False)
    more.start()
    assert "Not started: 4 screens run" in more.status.text()
    assert not any(panel.is_paused() for panel in (seen, recorded, heard, separate))
    recorded._recording, recorded._rec_mode = False, None
    more.start()
    assert recorded.is_paused() and more._launch_pending


def test_a_paused_screen_waits_for_room_and_stop_ends_the_wait(made, qapp):
    settings_mod.set("max_live_screens", 1)
    one, two = made(2)
    _run(one)
    two.start(embed=False)
    two._on_mirror_launched(_Session(), False)
    assert one.is_paused()
    _Stop.made[0].finish()
    launches = len(_Launch.made)
    made.stack.setCurrentWidget(one)
    _pump(qapp, 60)
    assert one.is_paused() and len(_Launch.made) == launches
    assert one.status.text() == ("Paused: 1 screen runs, the most at once. It starts again when "
                                 "one of them stops.")
    two.stop()
    _pump(qapp, 60)
    assert one._launch_pending and not one.is_paused()

    one.pause_screen()  # paused again, its launch still being cancelled
    one.stop()
    assert not one.is_paused()
    _Launch.made[-1].fail.emit("cancelled")
    _pump(qapp, 60)
    assert not one.wants_screen()


def test_more_screens_at_once_bring_a_paused_screen_back(made, qapp):
    settings_mod.set("max_live_screens", 1)
    one, two = made(2)
    _run(one)
    two.start(embed=False)
    two._on_mirror_launched(_Session(), False)
    _Stop.made[0].finish()
    made.stack.setCurrentWidget(one)
    _pump(qapp, 60)
    settings_mod.set("max_live_screens", 2)
    _pump(qapp, 60)
    assert one._launch_pending


def test_a_screen_that_starts_again_keeps_its_place(made, qapp):
    """Another display, the sound, a recording: the same screen, no new one."""
    settings_mod.set("max_live_screens", 2)
    one, two, three = made(3)
    _run(one)
    made.stack.setCurrentWidget(one)
    two.start(embed=False)
    two._on_mirror_launched(_Session(), False)
    place = one.screen_place()
    one.start()  # (replaces it: the old scrcpy closes first)
    _Stop.made[0].finish()  # the start follows from the event loop…
    three.start()  # …and nobody takes its place meanwhile
    assert "Not started" in three.status.text()
    _pump(qapp, 30)
    assert one._launch_pending and one.screen_place() == place


def test_a_paused_screen_in_sight_can_be_stopped_and_outlives_a_refused_start(made, qapp):
    settings_mod.set("max_live_screens", 1)
    one, two = made(2)
    _run(one)
    two.start(embed=False)
    two._on_mirror_launched(_Session(), False)
    _Stop.made[0].finish()
    made.stack.setCurrentWidget(one)
    _pump(qapp, 40)
    assert not one.btn_stop.isHidden() and one.btn_stop.isEnabled() and one.btn_mirror.isHidden()
    one.start()  # (the idle picture's Start: no room yet, and it stays paused)
    assert one.is_paused() and "Paused" in one.status.text()
    one.btn_stop.click()
    assert not one.is_paused() and one.ended_how() == "stopped"
    assert one.btn_stop.isHidden() and not one.btn_mirror.isHidden()
    two.stop()
    _pump(qapp, 40)
    assert not one.wants_screen()


def test_a_paused_screen_in_sight_takes_the_place_of_one_that_goes_out_of_sight(made, qapp):
    settings_mod.set("max_live_screens", 1)
    one, two = made(2)
    _run(one)
    made.stack.setCurrentWidget(two)
    two.start(embed=True)  # (launching: it cannot be paused yet)
    assert one.is_paused()
    _Stop.made[0].finish()
    made.stack.setCurrentWidget(one)
    _pump(qapp, 40)
    assert one.is_paused() and not two.is_paused()
    _embedded(two)  # its launch is over
    _pump(qapp, 40)
    assert two.is_paused() and one.wants_screen()
    launches = len(_Launch.made)
    _pump(qapp, 100)  # …and that is the end of it
    assert len(_Launch.made) == launches and two.is_paused()


@pytest.mark.parametrize("over", ["recording", "sound"])
def test_a_screen_that_may_be_paused_again_lets_a_waiting_one_in(made, qapp, over):
    settings_mod.set("max_live_screens", 1)
    one, two = made(2)
    _run(one)
    two.start()
    _Stop.made[0].finish()
    _embedded(two)
    if over == "recording":
        two._recording, two._rec_mode = True, "device"
    else:
        two._sound_asked = True
    two._refresh_buttons()
    made.stack.setCurrentWidget(one)
    _pump(qapp, 40)
    assert one.is_paused()
    if over == "recording":
        two._reset_record_state()
    else:
        two._restart_for_audio = lambda: None
        two._on_audio_enabled_changed(False)
    _pump(qapp, 40)
    assert two.is_paused() and one.wants_screen()


def test_a_refused_recording_leaves_no_recording_behind(made, monkeypatch):
    settings_mod.set("max_live_screens", 1)
    one, two = made(2)
    one.start(embed=False)
    two._recording, two._rec_path = True, "x.mp4"
    two._start_integrated_record("x.mp4", None)
    assert not two._recording and two._rec_mode is None and not two._rec_integrated_starting
    assert "Not started" in two.status.text() and two.btn_record.isEnabled()


def test_the_third_screen_gets_lighter_video(made, monkeypatch):
    monkeypatch.setattr(mp, "_IS_WIN", True)  # embedding is Windows-only
    monkeypatch.setattr(mp.MirrorPanel, "_take_back_keyboard", lambda self: None)
    settings_mod.set("max_live_screens", 12)
    panels = made(7)
    for panel, size in zip(panels, ("1080x2400", "1080x2400", "1080x2400", "1920x720")):
        panel._displays = [{"id": 0, "size": size}]
        panel.start(embed=True)
    panels[4].start(embed=True)  # (a display of unknown size)
    sizes = [(launch.opts.max_size, launch.opts.max_fps) for launch in _Launch.made]
    assert sizes == [(None, None), (None, None), (1600, 30), (None, 30), (None, 30)]
    args = _Launch.made[2].opts.to_args()
    assert args[:4] == ["--max-size", "1600", "--max-fps", "30"]
    said = [line for panel in panels for line in panel.logged if "lighter video" in line]
    assert len(said) == 1
    panels[5].start(embed=False)
    assert _Launch.made[-1].opts.max_fps is None
    settings_mod.set("lighter_screens", False)
    panels[6].start(embed=True)
    assert _Launch.made[-1].opts.max_fps is None


@pytest.mark.parametrize("size, edge", [
    ((1920, 720), None),  # 1920 keeps 720 lines: no smaller than the display
    ((4096, 672), None),
    ((1080, 2400), 1600),
    ((2560, 1440), 1280),
    ((3840, 2160), 1280),
    ((3840, 1080), 2560),
    ((1280, 720), None),
    ((2340, 1080), 1560),
    ((2400, 1000), 1728),
    ((None, None), None),
    ((0, 0), None),
])
def test_lighter_video_keeps_720_lines(size, edge):
    got = screen_limit.lighter_max_size(*size)
    assert got == edge
    if got:
        assert got % 8 == 0 and got * min(size) / max(size) >= 720 and got < max(size)


def test_a_known_shape_is_enough_for_lighter_video(made, monkeypatch):
    """The size is not listed, but this display's video was seen before."""
    monkeypatch.setattr(mp, "_IS_WIN", True)
    one, two, three = made(3)
    three._video_aspect, three._launch_spec = 4096 / 672, {"display_id": None}
    for panel in (one, two, three):
        panel.start(embed=True)
    assert _Launch.made[-1].opts.max_size == 4392  # (scrcpy never enlarges)


@pytest.mark.parametrize("how", ["no launch", "early exit", "no audio"])
def test_a_retry_of_the_first_screen_stays_scrcpys_own(made, monkeypatch, qapp, how):
    monkeypatch.setattr(mp, "_IS_WIN", True)
    schedule = mp.MirrorPanel._schedule_retry
    monkeypatch.setattr(mp.MirrorPanel, "_schedule_retry",
                        lambda self, _ms, callback: schedule(self, 0, callback))
    monkeypatch.setattr(mp.MirrorPanel, "_scrcpy_window_up", lambda self: False)
    one, two, three = made(3)
    for panel in (one, two, three):
        panel.start(embed=True)
    first = _Launch.made[0]
    if how == "no launch":
        first.fail.emit("adb: device offline")
    else:
        session = _Session()
        first.done.emit(session)
        if how == "no audio":
            session.read_log = lambda: "ERROR: Failed to start audio capture"
        session.running = False
        one._check_alive()
    _pump(qapp, 40)
    assert len(_Launch.made) == 4 and _Launch.made[-1].handler is one.handler
    assert _Launch.made[-1].opts.max_fps is None and _Launch.made[2].opts.max_fps == 30


def test_the_first_screen_stays_scrcpys_own_when_it_starts_again(made, monkeypatch, qapp):
    monkeypatch.setattr(mp, "_IS_WIN", os.name == "nt")
    one, two, three = made(3)
    for panel in (one, two, three):
        panel.start(embed=True)
    assert screen_limit.started_before(one) == 0 and screen_limit.started_before(three) == 2
    one.start(embed=True)
    _Launch.made[0].done.emit(_Session())  # cancelled, closing
    _Stop.made[-1].finish()
    _pump(qapp, 30)
    assert screen_limit.started_before(one) == 0


# ---- Start all ------------------------------------------------------------------
def test_start_all_starts_what_may_run_and_says_how_many_wait(made, qapp, monkeypatch):
    from adbcentral.gui.display_wall import DisplayWall

    monkeypatch.setattr(DisplayWall, "START_GAP_MS", 10)
    settings_mod.set("max_live_screens", 2)
    wall = DisplayWall(type("H", (), {"serial": "ivi", "config": None})(), {"name": "ivi"},
                       automotive=True, dispatcher=_Dispatcher())
    logged = []
    wall.log.connect(logged.append)
    wall.set_displays([{"id": i, "size": "1280x720"} for i in (0, 1, 2, 3)])
    try:
        wall.start_all()  # (the tab is hidden: the request carries on)
        for _ in range(4):
            panel = wall._waiting.panel if wall._waiting is not None else None
            if panel is not None:
                _embedded(panel)
                panel.screen_ready.emit()
            _pump(qapp, 60)
        panels = [tile.panel for tile in wall._tiles]
        assert [p.is_active() for p in panels] == [True, True, False, False]
        assert wall.summary.text() == "4 displays — 2 running, 2 waiting (at most 2 screens at once)"
        assert sum("2 screens wait to start" in line for line in logged) == 1
        panels[0].stop()
        _pump(qapp, 60)  # a place is free: the next one starts
        assert panels[2].is_active() and not panels[3].is_active()
        _embedded(panels[2])
        panels[2].screen_ready.emit()
        _pump(qapp, 60)
        assert "1 waiting" in wall.summary.text()
        wall.stop_all()
        _pump(qapp, 60)
        assert not any(p.wants_screen() for p in panels) and not wall.waiting_tiles()
        launches = len(_Launch.made)
        _pump(qapp, 60)
        assert len(_Launch.made) == launches
    finally:
        wall.close_panel()
        wall.deleteLater()


def _wall(serial, count):
    from adbcentral.gui.display_wall import DisplayWall

    wall = DisplayWall(type("H", (), {"serial": serial, "config": None})(), {"name": serial},
                       automotive=True, dispatcher=_Dispatcher())
    wall.setAttribute(Qt.WA_DontShowOnScreen, True)
    wall.set_displays([{"id": i, "size": "1280x720"} for i in range(count)])
    return wall


def _bring_up(qapp, *walls):
    """What launches on the walls comes up, until nothing launches any more."""
    for _ in range(8):
        for wall in walls:
            if wall._waiting is not None and wall._waiting.panel._launch_pending:
                panel = wall._waiting.panel
                _embedded(panel)
                panel.screen_ready.emit()
        for stop in _Stop.made:
            if stop.running:
                stop.finish()
        _pump(qapp, 30)


def test_two_hidden_walls_that_wait_never_take_each_others_places(made, qapp, monkeypatch):
    from adbcentral.gui.display_wall import DisplayWall

    monkeypatch.setattr(DisplayWall, "START_GAP_MS", 5)
    settings_mod.set("max_live_screens", 2)
    a, b = _wall("a", 3), _wall("b", 3)
    try:
        a.start_all()
        _bring_up(qapp, a, b)
        b.start_all()  # (the click may pause one; what follows by itself may not)
        _bring_up(qapp, a, b)
        launches = len(_Launch.made)
        assert launches == 3  # a's two, and the one of the click on b
        for _ in range(3):
            screen_limit.room().ask()
            _bring_up(qapp, a, b)
        assert len(_Launch.made) == launches and len(screen_limit.running()) == 2
        # in sight, a wall that waits may take the place of a screen that is not
        b.show()
        _bring_up(qapp, a, b)
        assert sum(tile.panel.wants_screen() for tile in b._tiles) == 2
        assert not any(tile.panel.wants_screen() for tile in a._tiles)
    finally:
        for wall in (a, b):
            wall.close_panel()
            wall.deleteLater()


# ---- the device goes away --------------------------------------------------------
def test_an_embedded_screen_ends_at_once_when_its_device_goes(made):
    one, two, three = made(3)
    _run(one)
    assert one.device_gone() is True
    assert _Stop.made[-1].at_once and not one.wants_screen()
    assert one.ended_how() == "device-gone" and "device went away" in one.status.text()
    two.start(embed=False)
    two._on_mirror_launched(_Session(), False)
    assert two.device_gone() is False and two._scrcpy.running  # a window of its own
    three.start()
    assert three.device_gone() is True and three._cancel_launch
    assert three.device_gone() in (True, False)  # (asked twice: nothing breaks)


def test_a_recording_is_still_finished_when_its_device_goes(made):
    (one,) = made(1)
    _run(one)
    one._recording, one._rec_mode, one._rec_path = True, "integrated", "x.mp4"
    assert one.device_gone() is True
    assert one._record_finalizing and not _Stop.made[-1].at_once


class _Lost:
    """A device tab whose shell ended, as far as its screens are concerned."""

    _session_closed = _reboot_in_progress = _adb_restart_in_progress = _adbd_busy = False

    def __init__(self, handler):
        from adbcentral.gui.device_tab import DeviceTab

        self.handler, self._threads, self.waits = handler, [], 0
        self._adb_gate = type("Gate", (), {"wrap": staticmethod(lambda fn: fn)})()
        self.log = type("Log", (), {"emit": staticmethod(lambda _text: None)})()
        for name in ("_on_shell_lost_state", "_end_screens_if_gone", "_screens_device_gone"):
            if hasattr(DeviceTab, name):
                setattr(self, name, getattr(DeviceTab, name).__get__(self))

    def _wait_and_reconnect(self):
        self.waits += 1


@pytest.mark.parametrize("state, left, ends", [
    ("offline", None, True),
    ("unknown", True, True),  # adb's list came, without the device
    ("unknown", None, False),  # adb did not answer: the screen may be healthy
    (None, None, False),
    ("unknown", False, False),  # there again
    ("unauthorized", True, False),
])
def test_screens_end_only_when_adb_says_the_device_left(made, qapp, state, left, ends):
    (one,) = made(1)
    _run(one)
    one.handler.has_left = lambda: left
    tab = _Lost(one.handler)
    tab.mirror_tab = one
    tab._on_shell_lost_state(one.handler, state)
    _pump(qapp, 150)
    assert (one.ended_how() == "device-gone") is ends and tab.waits == 1


def test_every_page_with_a_screen_of_the_device_hears_that_it_left(made, qapp):
    """Device Control, another tab of the device, the Screens page; a paused
    screen and what is left of a Start all too.  Other devices run on."""
    one, other_tab, paused, another = made(4)
    for panel in (other_tab, paused):
        panel.handler = type("H", (), {"serial": "s1", "config": None})()
    one.start(embed=True, display_id=None)
    _embedded(one)
    other_tab.start(embed=True, display_id=2)
    _embedded(other_tab)
    paused.start(embed=True, display_id=3)
    _embedded(paused)
    paused.pause_screen()
    _run(another)
    wall = _wall("s1", 2)
    wall._queue, wall._held = list(wall._tiles), True
    try:
        _Lost(one.handler)._screens_device_gone()
        assert one.ended_how() == other_tab.ended_how() == "device-gone"
        assert not paused.is_paused() and not wall.waiting_tiles()
        assert another.wants_screen()
    finally:
        wall.close_panel()
        wall.deleteLater()


def test_adb_says_for_sure_whether_a_device_left():
    import types

    from adbcentral import ADBHandler
    from adbcentral.config import ADBConfig
    from adbcentral.exceptions import ADBError

    handler = ADBHandler(ADBConfig(serial="X"), quiet=True)

    def says(text, ok=True):
        handler._run_global = lambda *a, **k: types.SimpleNamespace(ok=ok, text=text)
        return handler.has_left()

    head = "List of devices attached\n"
    assert says(head) is True and says(head + "Y\tdevice\n") is True
    assert says(head + "X\toffline\n") is True
    assert says(head + "X\tdevice\n") is False
    assert says("", ok=False) is None

    def late(*_a, **_k):
        raise ADBError("timed out")

    handler._run_global = late
    assert handler.has_left() is None and handler.get_state() == "unknown"


def test_the_stop_worker_ends_a_gone_devices_scrcpy_without_asking(monkeypatch):
    monkeypatch.setattr(mp, "_post_close", lambda *a, **k: pytest.fail("it was asked"))
    asked = []
    session = type("S", (), {"running": False, "stop": lambda self, timeout: asked.append(timeout)})()
    worker = mp._MirrorStopThread(session, "title", 1)
    worker.at_once = True
    worker.run()
    assert asked == [0]


# ---- upkeep ----------------------------------------------------------------------
def test_a_hidden_screen_is_looked_after_slowly(made, qapp):
    (one,) = made(1)
    made.stack.setCurrentWidget(one)
    _run(one)
    assert one._mon.interval() == one.POLL_MS
    one._view_timer.start()
    made.stack.setCurrentIndex(0)
    assert one._mon.interval() == one.IDLE_POLL_MS
    _pump(qapp, 80)
    assert not one._view_timer.isActive()
    made.stack.setCurrentWidget(one)
    assert one._mon.interval() == one.POLL_MS
    # the page may still ask for the slow pace itself
    one.set_polling_paused(True)
    assert one._mon.interval() == one.IDLE_POLL_MS


def test_a_rescan_of_the_displays_leaves_zoom_its_shape(made, tmp_path):
    (one,) = made(1)
    one.set_fixed_display({"id": 0, "size": "1920x720"})
    _run(one)
    log = tmp_path / "scrcpy.log"
    log.write_text("INFO: Texture: 1920x720\n", encoding="utf-8")
    one._scrcpy.log_path = str(log)
    one._follow_video_shape()
    assert abs(one._video_aspect - 1920 / 720) < 0.01
    one.set_fixed_display({"id": 0, "size": "1920x720", "name": "Centre"})
    assert one._video_aspect is None
    one._follow_video_shape()  # (the log has not changed since)
    assert abs(one._video_aspect - 1920 / 720) < 0.01


def test_a_paused_tile_offers_stop(made, qapp):
    from adbcentral.gui.screens_page import ScreensPage

    page = ScreensPage(make_handler=lambda serial, log: type(
        "H", (), {"serial": serial, "config": None,
                  "list_displays": lambda self, **k: [{"id": 0}],
                  "getprop": lambda self, **k: {}})())
    try:
        page.set_devices([type("D", (), {"serial": "t", "is_online": True, "model": "T"})()])
        _pump(qapp, 100)
        (tile,) = page.tiles()
        _run(tile.panel)
        tile.panel.pause_screen()
        _Stop.made[-1].finish()
        assert tile.btn_run.text() == "Stop"
        tile.btn_run.click()
        assert not tile.panel.is_paused() and tile.btn_run.text() == "Start"
    finally:
        page.close_session()
        page.deleteLater()


@pytest.mark.skipif(os.name != "nt", reason="Win32 windows")
def test_all_windows_are_gone_over_once_a_second_at_most(monkeypatch):
    _c, u = mp._win_api()
    title = f"nikshbridge-no-such-window-{time.monotonic_ns()}"
    assert mp._find_window(title) is None
    monkeypatch.setattr(mp, "_WINDOW_PASS_S", 30.0)
    assert title in mp._window_passes
    passes = mp._window_passes[title]
    assert mp._find_window(title) is None and mp._window_passes[title] == passes


def test_settings_take_one_to_twelve(made):
    for stored, used in ((0, 1), (1, 1), (12, 12), (99, 12)):
        settings_mod.set("max_live_screens", stored)
        assert screen_limit.limit() == used

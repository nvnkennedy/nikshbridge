"""The Screens tab: the screens of chosen connected devices side by side, and
one screen per device display across Device Control, the Displays tab and the
Screens tab (screen_registry).

Headless (offscreen Qt). No adb, scrcpy or device is used: the devices are
made up, a scrcpy launch is recorded and never runs, and key presses run on
the spot.
"""

import time

import pytest

pytest.importorskip("PySide6")

from adbcentral.devices import Device  # noqa: E402
from adbcentral.results import OperationResult  # noqa: E402

CAR_DISPLAYS = [
    {"id": 0, "size": "1920x720", "name": "Centre"},
    {"id": 2, "size": "1920x720", "name": "Cluster"},
    {"id": 3, "size": "1280x720", "name": "Passenger"},
]
PROPS = {
    "PHONE1": {"ro.product.manufacturer": "vivo", "ro.product.model": "V2318",
               "ro.build.characteristics": "default", "ro.build.version.sdk": "34"},
    "PHONE2": {"ro.product.manufacturer": "Google", "ro.product.model": "Pixel 7",
               "ro.build.characteristics": "nosdcard", "ro.build.version.sdk": "35"},
    "CAR1": {"ro.product.manufacturer": "Acme", "ro.product.model": "Head unit",
             "ro.build.characteristics": "automotive", "ro.build.version.sdk": "33"},
}
PHONE1 = Device("PHONE1", "device", model="V2318")
PHONE2 = Device("PHONE2", "device", model="Pixel_7")
CAR1 = Device("CAR1", "device", model="Head_unit")
OFFLINE = Device("OLD1", "offline", model="Old")
LOCKED = Device("NEW1", "unauthorized")
DEVICES = [PHONE1, PHONE2, CAR1, OFFLINE, LOCKED]
LABELS = ["vivo V2318", "Google Pixel 7", "Acme Head unit · Centre",
          "Acme Head unit · Cluster", "Acme Head unit · Passenger"]


def _pump(qapp, ms=30):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)


def _pump_until(qapp, until, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if until():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return until()


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _Handler:
    """A made-up connected device: its displays and properties, and the keys
    it was sent."""

    config = None

    def __init__(self, serial, log=None):
        self.serial = serial
        self.scans = []
        self.keys = []

    def list_displays(self, method="auto", safe=None):
        self.scans.append(method)
        if self.serial.startswith("CAR"):
            return OperationResult(True, "list_displays", value=[dict(d) for d in CAR_DISPLAYS])
        return OperationResult(True, "list_displays",
                               value=[{"id": 0, "size": "1080x2400", "name": "Built-in Screen"}])

    def getprop(self, name=None, safe=None):
        return OperationResult(True, "getprop", value=dict(PROPS.get(self.serial, {})))

    def keyevent(self, key, safe=None, **extra):
        self.keys.append((key, extra.get("display_id")))
        return OperationResult(True, "keyevent", value=True)


class _NowDispatcher:
    """A key queue that runs each press at once."""

    def __init__(self, *_args, **_kwargs):
        self.stopped = False

    def submit(self, fn, *, on_done=None, on_fail=None, priority=10):
        if self.stopped:
            return False
        result = fn()
        if on_done is not None:
            on_done(result)
        return True

    def stop(self):
        self.stopped = True

    def isRunning(self):
        return False


def _now_job(jobs, fn, on_done=None, on_fail=None):
    """run_job, on the spot (the display scan)."""
    try:
        result = fn()
    except Exception as exc:  # pragma: no cover - the fakes do not fail
        if on_fail is not None:
            on_fail(str(exc))
        return None
    if on_done is not None:
        on_done(result)
    return None


class _Launches(list):
    """``(serial, display)`` of every scrcpy launch, in order; ``threads``
    are the launch workers (they never finish by themselves)."""

    def __init__(self):
        super().__init__()
        self.threads = []


@pytest.fixture
def launches(monkeypatch):
    import adbcentral.gui.mirror_panel as mp
    import adbcentral.gui.screens_page as sp
    from adbcentral.gui import settings as settings_mod

    launched = _Launches()

    class Launch:
        def __init__(self, handler, opts, log_path):
            launched.append((handler.serial, opts.display_id))
            launched.threads.append(self)
            self.done, self.fail = _Signal(), _Signal()

        def start(self):
            pass

        def cancel(self):
            pass

        def isRunning(self):
            return False

        def isFinished(self):
            return True

    class Stop:
        def __init__(self, *_args, **_kwargs):
            self.done = _Signal()

        def start(self):
            self.done.emit(True)

        def isRunning(self):
            return False

        def isFinished(self):
            return True

    monkeypatch.setattr(mp, "_MirrorLaunchThread", Launch)
    monkeypatch.setattr(mp, "_MirrorStopThread", Stop)
    monkeypatch.setattr(mp, "park_thread", lambda thread: None)
    monkeypatch.setattr(mp.MirrorPanel, "embeds_scrcpy", staticmethod(lambda: True))
    monkeypatch.setattr(mp.MirrorPanel, "_scrcpy_needs_installing", lambda self: False)
    monkeypatch.setattr(sp, "run_job", _now_job)
    monkeypatch.setattr(sp, "DeviceCommandDispatcher", _NowDispatcher)
    monkeypatch.setattr(sp.ScreensPage, "START_GAP_MS", 20)
    settings_mod.update({"screen_backend": "scrcpy"})
    yield launched
    settings_mod.update({"screen_backend": "scrcpy"})


def _settle(panel):
    """A stopped screen's cancelled launch reports its end, as the real
    worker does: the panel is idle again."""
    thread = panel.__dict__.get("_launch_thread")
    if panel._launch_pending and panel._cancel_launch and thread is not None:
        thread.fail.emit("screen start cancelled")


def _page(qapp, devices=DEVICES):
    from PySide6.QtCore import Qt
    from adbcentral.gui.screens_page import ScreensPage

    page = ScreensPage(make_handler=_Handler,
                       kind_of=lambda serial: "car" if serial.startswith("CAR") else "phone")
    page.setAttribute(Qt.WA_DontShowOnScreen, True)
    page.resize(1468, 709)
    page.set_devices(list(devices))
    page.show()
    _pump(qapp)
    return page


def _close(qapp, page):
    tiles = page.tiles() + list(page._retiring)
    page.close_session()
    for tile in tiles:
        _settle(tile.panel)
    page.close()
    page.deleteLater()
    for _ in range(3):
        qapp.processEvents()


def _labels(page):
    return [label for _key, label, _ticked in page.entries()]


# ---- the list and the tiles -----------------------------------------------------
def test_every_online_device_is_listed_once_per_display_and_every_tile_starts_stopped(
        qapp, launches):
    page = _page(qapp)
    try:
        assert page.devices() == ["PHONE1", "PHONE2", "CAR1"]  # offline / unauthorized: not
        assert _labels(page) == LABELS
        assert [ticked for _key, _label, ticked in page.entries()] == [True] * 5
        rows = [page.device_list.item(i).text() for i in range(page.device_list.count())]
        assert rows == LABELS
        assert [tile.title_text() for tile in page.tiles()] == LABELS
        assert [tile.entry_key for tile in page.tiles()] == [
            ("PHONE1", 0), ("PHONE2", 0), ("CAR1", 0), ("CAR1", 2), ("CAR1", 3)]
        # displays are asked over adb, the way Device Control's quiet scan asks
        assert page.tiles()[0].handler.scans == ["adb"]
        assert launches == []  # every tile starts stopped
        assert not any(tile.panel.is_active() for tile in page.tiles())
        assert page.summary.text() == "5 screens — all stopped"
        assert page.btn_start_all.isEnabled() and not page.btn_stop_all.isEnabled()
        tile = page.tiles()[3]
        assert tile.btn_run.text() == "Start" and tile.panel.isVisible()
        assert tile.panel._toolbar_widget.isHidden()  # the tile's own header starts it
        assert tile.display_id == 2 and tile.panel.cmb_display.currentData() == 2
        # Auto's column count knows what a tile takes besides its screen
        assert 0 < tile.header_height() < page.TILE_HEADER
        assert page._tile_header() == page.tiles()[0].header_height() > 0
    finally:
        _close(qapp, page)


def test_a_new_device_is_named_and_drawn_as_it_says_once_it_has_answered(
        qapp, launches, monkeypatch):
    """Until its answer arrives a new device is listed once, by its model,
    with the icon the window knows it by; then by its own name and kind, once
    per display (its display 0 tile stays, renamed)."""
    import adbcentral.gui.screens_page as sp

    later = []
    monkeypatch.setattr(sp, "run_job",
                        lambda jobs, fn, on_done=None, on_fail=None: later.append((fn, on_done)))
    page = sp.ScreensPage(make_handler=_Handler, kind_of=lambda serial: "phone")
    page.set_devices([CAR1])
    try:
        assert _labels(page) == ["Head unit"] and len(later) == 1
        first = page.tiles()[0]
        assert first.entry_key == ("CAR1", 0) and first._kind == "phone"
        assert not first.panel.automotive
        probe, answered = later.pop()
        answered(probe())
        assert _labels(page) == LABELS[2:]
        assert page.tiles()[0] is first and first.title_text() == "Acme Head unit · Centre"
        assert all(tile._kind == "car" and tile.panel.automotive for tile in page.tiles())
        assert launches == []
    finally:
        _close(qapp, page)


def test_the_quick_keys_are_device_controls_keys_sent_to_the_tiles_display(qapp, launches):
    from adbcentral.gui.screens_page import QUICK_KEYS

    page = _page(qapp)
    try:
        phone, cluster, centre = page.tiles()[0], page.tile(("CAR1", 2)), page.tile(("CAR1", 0))
        shown = [button for button in phone.controls.findChildren(type(phone.btn_more))
                 if not button.isHidden()]
        layout = phone.controls.layout()
        order = [layout.itemAt(i).widget() for i in range(layout.count())
                 if layout.itemAt(i).widget() is not None]
        assert order == [phone.controls.buttons[key] for key in QUICK_KEYS]
        assert [b.text() for b in order] == ["Back", "Home", "Recents", "Power / sleep",
                                             "Volume down", "Volume up"]
        assert set(shown) == set(order)  # no Mute, no Screenshot in the row
        cluster.controls.buttons["back"].click()
        centre.controls.buttons["home"].click()
        phone.controls.buttons["power"].click()
        phone.controls.buttons["vol_up"].click()
        assert cluster.handler.keys == [("back", 2), ("home", 0)]  # one display of several
        assert phone.handler.keys == [("power", None), ("vol_up", None)]  # its only display
    finally:
        _close(qapp, page)


def test_unticking_stops_and_removes_the_tile_and_ticking_brings_it_back_stopped(
        qapp, launches):
    from PySide6.QtCore import Qt
    from adbcentral.gui import screen_registry

    page = _page(qapp)
    try:
        tile = page.tile(("PHONE2", 0))
        tile.btn_run.click()
        assert launches == [("PHONE2", None)] and tile.panel.is_active()
        assert tile.btn_run.text() == "Stop"
        assert screen_registry.registry().holder(("PHONE2", 0)) is tile.panel

        page.device_list.item(1).setCheckState(Qt.Unchecked)  # its box in the list
        assert page.tile(("PHONE2", 0)) is None and tile not in page.tiles()
        assert tile.isHidden() and tile in page._retiring
        assert tile.panel._closing and not tile.panel.holds_screen()  # its screen stops
        assert screen_registry.registry().holder(("PHONE2", 0)) is None
        assert page.summary.text() == "4 screens — all stopped"
        _settle(tile.panel)

        page.set_devices(list(DEVICES))  # the device list again: still unticked
        assert page.tile(("PHONE2", 0)) is None
        assert page.entries()[1] == (("PHONE2", 0), "Google Pixel 7", False)

        page.device_list.item(1).setCheckState(Qt.Checked)
        back = page.tile(("PHONE2", 0))
        assert back is not None and back is not tile and not back.panel.is_active()
        assert [t.entry_key[0] for t in page.tiles()][:2] == ["PHONE1", "PHONE2"]  # its place
        assert launches == [("PHONE2", None)]  # it came back stopped
    finally:
        _close(qapp, page)


def test_a_click_on_the_row_ticks_and_unticks_it(qapp, launches):
    from PySide6.QtCore import Qt

    page = _page(qapp)
    try:
        item = page.device_list.item(0)
        page.device_list.itemClicked.emit(item)  # a click on its name
        assert item.checkState() == Qt.Unchecked and page.tile(("PHONE1", 0)) is None
        page.device_list.itemClicked.emit(item)
        assert item.checkState() == Qt.Checked and page.tile(("PHONE1", 0)) is not None
    finally:
        _close(qapp, page)


def test_a_device_that_goes_away_takes_its_tiles_and_frees_its_displays(qapp, launches):
    from adbcentral.gui import screen_registry

    page = _page(qapp, [PHONE1])
    try:
        assert _labels(page) == ["vivo V2318"]
        page.set_devices([PHONE1, CAR1])  # a head unit is plugged in
        assert _labels(page) == ["vivo V2318"] + LABELS[2:]
        centre = page.tile(("CAR1", 0))
        assert not centre.panel.is_active() and launches == []
        centre.btn_run.click()
        assert launches == [("CAR1", None)]
        assert screen_registry.registry().holder(("CAR1", 0)) is centre.panel

        page.set_devices([PHONE1])  # …and goes away
        assert [tile.entry_key for tile in page.tiles()] == [("PHONE1", 0)]
        assert _labels(page) == ["vivo V2318"]
        assert centre.panel._closing and not centre.panel.holds_screen()
        assert not any(key[0] == "CAR1" for key in screen_registry.registry().held())
        _settle(centre.panel)

        page.set_devices([PHONE1, CAR1])  # back: its tiles return, stopped
        assert [tile.entry_key for tile in page.tiles()][1:] == [("CAR1", 0), ("CAR1", 2),
                                                                 ("CAR1", 3)]
        assert not any(tile.panel.is_active() for tile in page.tiles())
        assert launches == [("CAR1", None)]
    finally:
        _close(qapp, page)


def test_start_all_starts_one_screen_after_another_and_stop_all_stops_them(qapp, launches):
    page = _page(qapp, [PHONE1, CAR1])
    try:
        page.btn_start_all.click()
        assert launches == [("PHONE1", None)]  # one at a time
        assert page.summary.text() == "4 screens — 1 running, 3 more to start"
        page.tiles()[0].panel.screen_ready.emit()  # that one is up: the next follows
        assert _pump_until(qapp, lambda: len(launches) == 2)
        assert launches[1] == ("CAR1", None)
        page.tiles()[1].panel.screen_ready.emit()
        assert _pump_until(qapp, lambda: len(launches) == 3)
        assert launches[2] == ("CAR1", 2)
        page.btn_stop_all.click()  # Stop all ends the chain too
        for tile in page.tiles():
            _settle(tile.panel)
        _pump(qapp, 100)
        assert len(launches) == 3 and page._queue == [] and page._waiting is None
        assert not any(tile.panel.is_active() for tile in page.tiles())
        assert page.summary.text() == "4 screens — all stopped"
    finally:
        _close(qapp, page)


def test_tiles_per_row_and_one_tile_filling_the_page(qapp, launches):
    page = _page(qapp)
    try:
        assert [page.cmb_columns.itemText(i) for i in range(page.cmb_columns.count())] == [
            "Auto", "1", "2", "3", "4"]
        page.cmb_columns.setCurrentIndex(2)  # 2 tiles per row
        assert page.fixed_columns() == 2 and page._columns == 2
        for index, tile in enumerate(page.tiles()):
            position = page.grid.getItemPosition(page.grid.indexOf(tile))[:2]
            assert position == (index // 2, index % 2)
        page.cmb_columns.setCurrentIndex(4)
        assert page._columns == 4
        page.cmb_columns.setCurrentIndex(0)  # Auto: as large as they fit
        assert page.fixed_columns() == 0

        cluster = page.tile(("CAR1", 2))
        cluster.btn_focus.click()  # fills the page
        assert page.maximized_tile() is cluster
        assert [tile.isVisible() for tile in page.tiles()] == [False, False, False, True, False]
        assert cluster.btn_focus.toolTip().startswith("Show all the screens again")
        cluster.btn_focus.click()  # and back
        assert page.maximized_tile() is None
        assert all(tile.isVisible() for tile in page.tiles())
        assert cluster.btn_focus.toolTip() == "Fill the page with this screen"
    finally:
        _close(qapp, page)


def test_the_more_menu_opens_the_full_session_and_takes_a_screenshot(qapp, launches):
    page = _page(qapp)
    try:
        opened, shots = [], []
        page.open_session_requested.connect(opened.append)
        cluster = page.tile(("CAR1", 2))
        assert [a.text() for a in cluster.btn_more.menu().actions()] == [
            "Open full session", "Screenshot"]
        cluster.panel._take_screenshot = lambda display_id=None: shots.append(
            cluster.panel.cmb_display.currentData())
        cluster.act_open.trigger()
        cluster.act_shot.trigger()
        assert opened == ["CAR1"] and shots == [2]
    finally:
        _close(qapp, page)


def test_closing_the_tab_stops_every_screen_it_shows(qapp, launches):
    from adbcentral.gui import screen_registry

    page = _page(qapp, [PHONE1, PHONE2])
    tiles = page.tiles()
    try:
        for tile in tiles:
            tile.btn_run.click()
        assert len(launches) == 2
        assert set(screen_registry.registry().held()) >= {("PHONE1", 0), ("PHONE2", 0)}
        devices = list(page._devices.values())
        assert all(device.dispatcher is not None for device in devices)
        page.close_session()
        assert all(tile.panel._closing and not tile.panel.holds_screen() for tile in tiles)
        held = screen_registry.registry().held()
        assert ("PHONE1", 0) not in held and ("PHONE2", 0) not in held
        assert all(device.dispatcher is None for device in devices)
        page.set_devices([PHONE1, PHONE2, CAR1])  # a closed tab follows nothing
        assert len(page.tiles()) == 2 and len(launches) == 2
    finally:
        for tile in tiles:
            _settle(tile.panel)
        _close(qapp, page)


# ---- one screen per display --------------------------------------------------------
def test_a_screen_shown_in_a_device_tab_is_not_started_again_in_the_screens_tab(
        qapp, launches):
    """The tile says where the screen runs, with a button to go there; the
    device tab, asked to start a screen the Screens tab shows, says so too."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget
    from adbcentral.gui import screen_registry
    from adbcentral.gui.mirror_panel import MirrorPanel

    window = QTabWidget()
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    device_tab = QWidget()
    control = MirrorPanel(_Handler("PHONE1"), {"name": "vivo V2318"}, dispatcher=_NowDispatcher())
    QVBoxLayout(device_tab).addWidget(control)
    window.addTab(device_tab, "vivo V2318")
    page = _page(qapp, [PHONE1, PHONE2])
    window.addTab(page, "Screens")
    window.resize(1468, 740)
    window.show()
    window.setCurrentWidget(page)
    _pump(qapp)
    try:
        control.start()  # Device Control shows the phone's screen
        assert launches == [("PHONE1", None)]
        tile = page.tile(("PHONE1", 0))
        assert tile.runs_elsewhere() is control
        assert tile.elsewhere.isVisible() and not tile.panel.isVisible()
        assert tile.elsewhere.text.text() == "Showing in the vivo V2318 tab"
        assert not tile.btn_run.isEnabled()
        assert page.summary.text() == "2 screens — 1 showing elsewhere"

        assert tile.start_screen() is False  # no second scrcpy
        tile.panel.start()  # (nor from the panel itself)
        page.start_all()  # Start all leaves it out
        assert launches == [("PHONE1", None), ("PHONE2", None)]
        assert screen_registry.registry().holder(("PHONE1", 0)) is control

        tile.elsewhere.btn_go.click()  # Go there
        assert window.currentWidget() is device_tab

        control.stop()  # stopped there: free here
        _settle(control)
        assert not control.is_active()
        assert not tile.elsewhere.isVisible() and tile.btn_run.isEnabled()
        window.setCurrentWidget(page)
        _pump(qapp)
        assert tile.panel.isVisible()
        tile.btn_run.click()
        assert launches[-1] == ("PHONE1", None) and len(launches) == 3

        # …and the other way round: Device Control says where it shows
        refused = []
        control.screen_elsewhere.connect(refused.append)
        control.start()
        assert len(launches) == 3 and refused == [tile.panel] and not control.is_active()
        assert "This screen is showing in the Screens tab." in control.status.text()
        assert "#screen-elsewhere" in control.status.text()
        window.setCurrentWidget(device_tab)
        control._on_status_link("#screen-elsewhere")  # its Go there
        assert window.currentWidget() is page
        tile.btn_run.click()  # stopped in the Screens tab: Go there has nowhere to go
        _settle(tile.panel)
        window.setCurrentWidget(device_tab)
        control._on_status_link("#screen-elsewhere")
        assert window.currentWidget() is device_tab
        assert control.status.text() == "That screen has stopped there: it can start here now."
    finally:
        _close(qapp, page)
        control.close_panel()
        _settle(control)
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_a_displays_tab_tile_says_where_its_display_shows(qapp, launches):
    """The Displays tab of a head unit shares the rule: a display whose screen
    runs in the Screens tab is not started there, by its own Start or Start all."""
    from PySide6.QtCore import Qt
    from adbcentral.gui.display_wall import DisplayWall

    page = _page(qapp, [CAR1])
    wall = DisplayWall(_Handler("CAR1"), {"name": "car"}, automotive=True,
                       dispatcher=_NowDispatcher())
    wall.setAttribute(Qt.WA_DontShowOnScreen, True)
    wall.resize(1200, 700)
    wall.set_displays([dict(d) for d in CAR_DISPLAYS])
    wall.show()
    _pump(qapp)
    try:
        page.tile(("CAR1", 2)).btn_run.click()  # the cluster shows in the Screens tab
        assert launches == [("CAR1", 2)]
        cluster = wall._tiles[1]
        assert cluster.elsewhere.isVisible() and cluster.panel.isHidden()
        assert cluster.elsewhere.text.text() == "Showing in another window"
        assert wall.summary.text() == "3 displays — 1 showing elsewhere"
        wall.start_all()
        wall._tiles[0].panel.screen_ready.emit()
        assert _pump_until(qapp, lambda: len(launches) == 3)
        _pump(qapp, 100)
        assert launches == [("CAR1", 2), ("CAR1", None), ("CAR1", 3)]  # not the cluster again
        assert wall.summary.text() == "3 displays — 2 running, 1 showing elsewhere"
    finally:
        wall.stop_all()
        for tile in wall._tiles:
            _settle(tile.panel)
        wall.close_panel()
        wall.close()
        wall.deleteLater()
        _close(qapp, page)


def test_the_registry_keeps_one_screen_per_device_display(qapp):
    from adbcentral.gui import screen_registry
    from adbcentral.gui.screen_registry import ScreenRegistry, device_key, screen_key

    class Panel:
        def __init__(self):
            self.running = True

        def holds_screen(self):
            return self.running

    class Remote:
        serial = "R1"

        class config:  # noqa: N801 (a handler's config)
            adb_server_host = "10.0.0.9"
            adb_server_port = 5038

    assert screen_key(_Handler("PHONE1"), None) == ("PHONE1", 0)  # the default display
    assert screen_key(_Handler("CAR1"), "2") == ("CAR1", 2)
    assert device_key(Remote()) == "10.0.0.9:5038/R1"  # another PC's server: its own serials
    assert screen_key(type("NoSerial", (), {"serial": None, "config": None})(), 0) is None
    assert screen_registry.registry() is screen_registry.registry()

    registry = ScreenRegistry()
    changes = []
    registry.changed.connect(lambda: changes.append(1))
    first, second = Panel(), Panel()
    assert registry.hold(("A", 0), first) and registry.holder(("A", 0)) is first
    assert registry.holder(("A", 0), exclude=first) is None
    assert registry.hold(("A", 0), second) is False  # it runs in the first one
    assert registry.holder(("A", 0)) is first
    assert registry.hold(("A", 2), first)  # a panel shows one display: 0 is free now
    assert registry.holder(("A", 0)) is None and registry.hold(("A", 0), second)
    first.running = False  # stopped without saying so: blocks nothing
    assert registry.holder(("A", 2)) is None and ("A", 2) not in registry.held()
    registry.release(second)
    assert registry.held() == {}
    assert registry.hold(("A", 0), first) is True
    first.running = True
    registry.hold(("B", 3), second)
    registry.release_device("A")  # the device went away
    assert list(registry.held()) == [("B", 3)]
    assert len(changes) == 7  # every hold and release that changed something


# ---- the window ---------------------------------------------------------------------
def _quiet_thread_class():
    """The window's adb workers, doing nothing."""
    from PySide6.QtCore import QThread, Signal

    class _Quiet(QThread):
        result = Signal(list)
        failed = Signal(str)
        ready = Signal(bool, str)
        note = Signal(str)

        def __init__(self, *a, **k):
            super().__init__()

        def stop(self):
            pass

        def run(self):
            pass

    return _Quiet


@pytest.fixture
def window(qapp, tmp_path, monkeypatch, launches):
    import adbcentral.gui.main_window as mw
    import adbcentral.gui.screens_page as sp

    _Quiet = _quiet_thread_class()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in ("_DeviceTracker", "_DevicesPoll", "_AdbInitThread"):
        monkeypatch.setattr(mw, name, _Quiet)
    for name in ("_check_tools", "_ensure_shortcuts", "_quiet_update_check",
                 "_auto_update_tools", "_download_adb_first", "_begin_adb_startup"):
        monkeypatch.setattr(mw.MainWindow, name, lambda self, *a, **k: None)
    monkeypatch.setattr(mw, "user_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(mw.settings_mod, "update", lambda changes: None)
    monkeypatch.setattr(mw.MainWindow, "_log", lambda self, text: None)
    monkeypatch.setattr(sp, "_device_handler", _Handler)  # no adb: made-up devices
    win = mw.MainWindow()
    win.resize(1366, 768)
    win.show()
    qapp.processEvents()
    yield win
    win.close()
    win.deleteLater()
    qapp.processEvents()


def _action(menu, text):
    return next(action for action in menu.actions() if action.text() == text)


def test_tools_and_new_open_one_screens_tab_per_window(window, qapp):
    from adbcentral.gui.screens_page import ScreensPage

    tools = next(a.menu() for a in window.menuBar().actions() if a.text() == "&Tools")
    _action(tools, "Screens").trigger()
    tabs = window.tabs
    assert tabs.count() == 1 and isinstance(tabs.widget(0), ScreensPage)
    assert tabs.tabText(0) == "Screens" and not tabs.tabIcon(0).isNull()
    page = tabs.widget(0)

    window._on_devices([PHONE1, CAR1, OFFLINE])  # the window's live device list
    assert _labels(page) == ["vivo V2318"] + LABELS[2:]
    assert not any(tile.panel.is_active() for tile in page.tiles())

    _action(window._dev_btn.menu(), "Screens").trigger()  # New › Screens: the same tab
    assert tabs.count() == 1 and tabs.currentWidget() is page
    window._on_devices([CAR1])
    assert _labels(page) == LABELS[2:]

    window._close_tab(0)  # closed: its screens stop, and the next request opens a new one
    assert page._closing
    _action(tools, "Screens").trigger()
    assert tabs.count() == 1 and tabs.widget(0) is not page
    assert _labels(tabs.widget(0)) == LABELS[2:]

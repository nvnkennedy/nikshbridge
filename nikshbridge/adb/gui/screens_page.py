"""The Screens tab: the screens of chosen connected devices, side by side.

On the left, the window's connected devices, each with a tick box; a device
with several displays (a head unit's centre stack, cluster and passenger
screen) is listed once per display, its displays found the way Device Control
and the Displays tab find them (adb only: a scan never starts scrcpy).  Every
ticked entry gets a tile: the device's name, Start / Stop, a button that makes
the tile fill the page and a menu (Open full session, Screenshot); the screen
(scrcpy embedded as Device Control embeds it, ADB screencap frames off
Windows); and Back, Home, Recents, Power and the volume keys under it, sent as
Device Control's own keys are.

Every tile starts stopped: its own Start, or Start all (one screen after
another, as the Displays tab starts them).  A display's screen runs in one page
at a time (screen_registry): one that shows in a device tab is not started
again here, its tile says where it runs, with a button that goes there.
Unticking an entry stops its screen and removes its tile; a device that goes
away takes its tiles with it (they come back, stopped, when it returns, unless
they were unticked); closing the tab stops every screen it shows.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from ..results import OperationResult
from . import icons
from . import screen_registry
from .device_commands import DeviceCommandDispatcher
from .display_controls import DisplayControls
from .display_wall import DisplayTile, TileWall, glyph
from .qtutil import close_jobs, elided, park_thread, run_job, thread_running

# The keys under a tile's screen, in order (names from ADBHandler.KEYS).
QUICK_KEYS = ("back", "home", "recents", "power", "vol_down", "vol_up")
# "Tiles per row": (menu text, columns; 0 = the count that shows them largest)
COLUMN_CHOICES = (("Auto", 0), ("1", 1), ("2", 2), ("3", 3), ("4", 4))
SIDE_WIDTH = 236


def list_device_displays(handler) -> list:
    """The displays of *handler*'s device in display order, asked the way
    Device Control's quiet scan asks (MirrorPanel.refresh_displays): adb
    only, so it never starts scrcpy."""
    try:
        result = handler.list_displays(method="adb", safe=True)
    except TypeError:  # a handler without the *method* option
        result = handler.list_displays(safe=True)
    if isinstance(result, OperationResult):
        if not result.success:
            raise RuntimeError(str(result.error or "display discovery failed"))
        result = result.value
    displays = [dict(d) for d in (result or []) if isinstance(d, dict) and "id" in d]
    displays.sort(key=lambda d: int(d.get("id", 0) or 0))
    return displays


def probe_device(handler) -> dict:
    """What the Screens tab shows of a device: its displays (None when the
    scan failed, with the reason in ``error``), its name ("vivo V2318", as
    its device tab is named), whether it is a car, and its Android API level."""
    info = {"displays": None, "name": "", "automotive": False, "characteristics": "", "sdk": None}
    try:
        info["displays"] = list_device_displays(handler)
    except Exception as exc:  # the device keeps its one entry
        info["error"] = str(exc) or type(exc).__name__
    try:
        props = handler.getprop(safe=True)
        if isinstance(props, OperationResult):
            props = props.value if props.success else None
    except Exception:
        props = None
    if isinstance(props, dict):
        info["name"] = " ".join(
            bit for bit in (props.get("ro.product.manufacturer"), props.get("ro.product.model"))
            if bit
        ).strip()
        info["characteristics"] = props.get("ro.build.characteristics", "") or ""
        info["automotive"] = "automotive" in info["characteristics"]
        try:
            info["sdk"] = int(str(props.get("ro.build.version.sdk", "")).strip())
        except ValueError:
            pass
    return info


def device_name(device) -> str:
    """A connected device's name before it has been asked: its model, else
    its product, device or serial (as the window names its tab)."""
    for attr in ("model", "product", "device"):
        value = str(getattr(device, attr, "") or "").strip()
        if value:
            return value.replace("_", " ")
    return str(getattr(device, "serial", "") or "device")


def display_name(display) -> str:
    """A display's own name ("Instrument cluster"), else "Display 2"."""
    name = str((display or {}).get("name") or "").strip()
    return name or f"Display {int((display or {}).get('id', 0) or 0)}"


def _device_handler(serial, log=None):
    """A handler for the connected device *serial* (no connect: adb has it)."""
    from ..config import ADBConfig
    from ..core import ADBHandler
    from .adb_path import gui_adb_path

    return ADBHandler(ADBConfig(serial=serial, adb_path=gui_adb_path()), safe=True,
                      log_callback=log)


class _Device:
    """A connected device the page shows: its handler, key queue and displays."""

    def __init__(self, serial, name, kind, handler):
        self.serial = serial
        self.name = name
        self.kind = kind
        self.handler = handler
        self.displays = None  # None until (unless) the scan has found them
        self.automotive = kind == "car"
        self.sdk = None
        self.dispatcher = None

    def key_queue(self):
        """The device's key presses, in order, off the UI thread (one queue
        for all its tiles, as a device tab has one)."""
        if self.dispatcher is None:
            self.dispatcher = DeviceCommandDispatcher()
        return self.dispatcher

    def entries(self) -> list:
        """``(key, label, display)`` for each display it is listed with."""
        displays = self.displays or [{"id": 0}]
        if len(displays) == 1:
            return [((self.serial, int(displays[0].get("id", 0) or 0)), self.name, displays[0])]
        return [
            ((self.serial, int(d.get("id", 0) or 0)), f"{self.name} · {display_name(d)}", d)
            for d in displays
        ]

    def close(self) -> list:
        """Stop the key queue; the thread to wait for, if it still runs."""
        dispatcher, self.dispatcher = self.dispatcher, None
        if dispatcher is None:
            return []
        dispatcher.stop()
        if thread_running(dispatcher):
            park_thread(dispatcher)
            return [dispatcher]
        return []


class _ElidedLabel(QLabel):
    """A one-line label cut with "…" when the tile is narrow (never widening it)."""

    def minimumSizeHint(self):
        return QSize(1, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(1, super().sizeHint().height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        rect = self.contentsRect()
        text = elided(self.fontMetrics(), self.text(), Qt.ElideRight, rect.width())
        self.style().drawItemText(painter, rect, int(Qt.AlignLeft | Qt.AlignVCenter),
                                  self.palette(), self.isEnabled(), text, QPalette.WindowText)
        painter.end()


class ScreenTile(DisplayTile):
    """One entry's tile: the device's name, Start / Stop, Maximize and ⋯ over
    its screen, and the quick keys under it."""

    def __init__(self, device, display, title, dispatcher, on_focus, on_open_session, parent=None):
        self.device = device
        self.entry_key = (device.serial, int(display.get("id", 0) or 0))
        self._on_open_session = on_open_session
        super().__init__(
            device.handler,
            {"name": device.name, "serial": device.serial},
            display,
            device.automotive,
            dispatcher,
            on_focus,
            parent,
            title=title,
        )
        self.panel.video_active_changed.connect(lambda _on: self._sync_run_button())
        self.panel.screen_stopped.connect(self._sync_run_button)
        self.panel.pause_changed.connect(lambda _on: self._sync_run_button())
        self._sync_run_button()

    def _make_controls(self):
        """Back, Home, Recents, Power, Volume down, Volume up: Device
        Control's keys, sent to this display (DisplayControls)."""
        controls = DisplayControls(self.handler, self.display_id, self.panel._dispatcher)
        row = controls.layout()
        for button in controls.buttons.values():
            row.removeWidget(button)
            button.hide()
        row.addStretch(1)
        for key in QUICK_KEYS:
            button = controls.buttons[key]
            row.addWidget(button)
            button.show()
        row.addStretch(1)
        return controls

    def _build_layout(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(1, 1, 1, 1)
        v.setSpacing(0)

        head_w = QWidget()
        head_w.setObjectName("screenTileHead")
        head_w.setMinimumWidth(1)
        head = QHBoxLayout(head_w)
        head.setContentsMargins(10, 6, 6, 6)
        head.setSpacing(6)
        self._kind = self.device.kind
        self.kind_icon = glyph(None, None, 16, icons.device_icon(self._kind, "ok"))
        head.addWidget(self.kind_icon)
        title = _ElidedLabel(self.title_text())
        title.setObjectName("iviPreviewTitle")
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title = title
        head.addWidget(title, 1)

        self.btn_run = QPushButton("Start")
        self.btn_run.setIconSize(QSize(14, 14))
        self.btn_run.setCursor(Qt.PointingHandCursor)
        self.btn_run.clicked.connect(lambda _checked=False: self.toggle_screen())
        head.addWidget(self.btn_run)

        self.btn_focus.setIconSize(QSize(16, 16))
        self.btn_focus.setProperty("iconOnly", "true")
        head.addWidget(self.btn_focus)

        self.btn_more = QToolButton()
        self.btn_more.setObjectName("iconButton")
        self.btn_more.setIcon(icons.icon("more", "text"))
        self.btn_more.setIconSize(QSize(16, 16))
        self.btn_more.setToolTip("More")
        self.btn_more.setAccessibleName("More")
        self.btn_more.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.btn_more)
        self.act_open = menu.addAction(icons.icon("external", "accent"), "Open full session",
                                       self.open_session)
        self.act_shot = menu.addAction(icons.icon("camera", "blue"), "Screenshot",
                                       lambda: self.panel._take_screenshot())
        self.btn_more.setMenu(menu)
        head.addWidget(self.btn_more)
        v.addWidget(head_w)

        # The tile's own header starts and stops the screen: the panel's
        # toolbar (Start, zoom, record…) would take a row from every screen.
        self.panel._toolbar_widget.hide()
        v.addWidget(self.panel, 1)
        v.addWidget(self.elsewhere, 1)

        foot = QWidget()
        foot.setObjectName("screenTileKeys")
        foot_row = QHBoxLayout(foot)
        foot_row.setContentsMargins(6, 3, 6, 4)
        foot_row.setSpacing(0)
        foot_row.addWidget(self.controls, 1)
        v.addWidget(foot)
        self.sync_max_button()

    def header_height(self) -> int:
        """Height around the screen: the title row and the keys (the panel
        shows no toolbar here). 0 until the tile has been laid out."""
        container = self.panel.container
        if self.panel.isHidden() or container.height() <= 0 or self.height() <= 0:
            return 0
        return max(0, self.height() - container.height() - self.panel.record_bar_height())

    def sync_device(self) -> None:
        """The device turned out to be a car, a tablet…: its icon follows."""
        if self.device.kind != self._kind:
            self._kind = self.device.kind
            self.kind_icon.setIcon(icons.device_icon(self._kind, "ok"))
        if bool(self.panel.automotive) != self.device.automotive:
            self.panel.set_automotive_default(self.device.automotive)

    def sync_max_button(self, on=None) -> None:
        super().sync_max_button(on)
        button = self.btn_focus
        if button.property("iconOnly") != "true":
            return  # (still being built)
        on = button.isChecked()
        button.setText("")
        button.setAccessibleName("Show all screens" if on else "Fill the page")
        button.setToolTip(
            "Show all the screens again (Esc)" if on
            else "Fill the page with this screen"
        )

    def _sync_run_button(self) -> None:
        if self._closed:
            return
        try:
            paused = self.panel.is_paused()
            active = self.panel.is_active() or paused  # (Stop ends the pause too)
            elsewhere = not active and self.runs_elsewhere() is not None
            button = self.btn_run
        except RuntimeError:  # being destroyed
            return
        button.setText("Stop" if active else "Start")
        button.setProperty("role", "danger" if active else "ok")
        button.setIcon(icons.icon("stop", "on-danger") if active else icons.icon("play", "on-accent"))
        button.setEnabled(not elsewhere)
        if paused:
            button.setToolTip("Paused while other screens run: Stop keeps it from starting again")
        elif active:
            button.setToolTip("Stop this screen")
        elif elsewhere:
            button.setToolTip("This screen shows in another page: Go there, or stop it there")
        else:
            button.setToolTip("Start this screen")
        style = button.style()
        style.unpolish(button)
        style.polish(button)

    def sync_elsewhere(self) -> None:
        super().sync_elsewhere()
        if not self._closed:
            self._sync_run_button()

    def toggle_screen(self) -> None:
        """Start / Stop in the tile's header."""
        if self._closed:
            return
        if self.panel.is_active() or self.panel.is_paused():
            self.panel.stop()
        else:
            self.start_screen()
        self._sync_run_button()

    def open_session(self) -> None:
        """⋯ → Open full session: the device's own tab."""
        if self._on_open_session is not None:
            self._on_open_session(self.device.serial)


class ScreensPage(TileWall):
    """The Screens tab (see the module's docstring)."""

    # Engine lines (the adb commands the page runs): the log panel only.
    trace = Signal(str)
    # ⋯ → Open full session: the connected device's serial.
    open_session_requested = Signal(str)

    def __init__(self, parent=None, *, make_handler=None, kind_of=None):
        """*make_handler(serial, log)* makes a device's handler (default: an
        ADBHandler for the serial); *kind_of(serial)* says what a device is
        ("phone", "car", …: the icon) before it has been asked."""
        super().__init__(parent)
        self.setObjectName("screensPage")
        self._make_handler = make_handler or _device_handler
        self._kind_of = kind_of
        self._devices = {}  # serial -> _Device, the online devices in the window's order
        self._unchecked = set()  # entry keys the user unticked (kept while the tab is open)
        self._entries = []  # (key, label, display, device) in list order
        self._listed = []  # (key, label, kind) of the rows the list shows
        self._jobs = []
        self._threads = []  # key queues of devices that went away, still stopping
        self._box_changed = None  # the entry whose box a click has just changed

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 8, 8, 8)
        row.setSpacing(8)

        side = QFrame()
        side.setObjectName("sidePanel")
        side.setFixedWidth(SIDE_WIDTH)
        side_v = QVBoxLayout(side)
        side_v.setContentsMargins(0, 0, 0, 10)
        side_v.setSpacing(6)
        heading = QLabel("Connected devices")
        heading.setObjectName("cardTitle")
        side_v.addWidget(heading)
        self.device_list = QListWidget()
        self.device_list.setObjectName("screensDevices")
        self.device_list.setStyleSheet("QListWidget { background: transparent; border: none; }")
        self.device_list.setIconSize(QSize(16, 16))
        self.device_list.itemChanged.connect(self._on_item_changed)
        self.device_list.itemClicked.connect(self._on_item_clicked)
        side_v.addWidget(self.device_list, 1)

        pad = QVBoxLayout()
        pad.setContentsMargins(12, 0, 12, 0)
        pad.setSpacing(8)
        self.summary = QLabel("")
        self.summary.setObjectName("mutedHint")
        self.summary.setWordWrap(True)
        pad.addWidget(self.summary)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.btn_start_all = QPushButton("Start all")
        self.btn_start_all.setProperty("role", "ok")
        self.btn_start_all.setIcon(icons.icon("play", "on-accent"))
        self.btn_start_all.setToolTip("Start every stopped screen, one after another")
        self.btn_start_all.clicked.connect(lambda _checked=False: self.start_all())
        self.btn_stop_all = QPushButton("Stop all")
        self.btn_stop_all.setProperty("role", "danger")
        self.btn_stop_all.setIcon(icons.icon("stop", "on-danger"))
        self.btn_stop_all.setToolTip("Stop every screen in this tab")
        self.btn_stop_all.clicked.connect(lambda _checked=False: self.stop_all())
        buttons.addWidget(self.btn_start_all, 1)
        buttons.addWidget(self.btn_stop_all, 1)
        pad.addLayout(buttons)
        per_row = QHBoxLayout()
        per_row.setSpacing(6)
        per_label = QLabel("Tiles per row")
        per_row.addWidget(per_label)
        self.cmb_columns = QComboBox()
        for text, columns in COLUMN_CHOICES:
            self.cmb_columns.addItem(text, columns)
        self.cmb_columns.setToolTip("Auto shows the screens as large as the page allows")
        self.cmb_columns.currentIndexChanged.connect(
            lambda index: self.set_fixed_columns(self.cmb_columns.itemData(index))
        )
        per_label.setBuddy(self.cmb_columns)
        per_row.addWidget(self.cmb_columns, 1)
        pad.addLayout(per_row)
        side_v.addLayout(pad)
        row.addWidget(side)
        row.addWidget(self.scroll, 1)

        self._sync_list()
        self._sync_tiles()

    # ---- devices ----
    def set_devices(self, devices) -> None:
        """The window's connected devices (``adb devices`` entries): the
        online ones are listed; one that went away takes its tiles with it."""
        if self._closing:
            return
        online = []
        for device in devices or []:
            serial = str(getattr(device, "serial", "") or "")
            if serial and getattr(device, "is_online", False) and serial not in online:
                online.append(serial)
        for serial in [s for s in self._devices if s not in online]:
            self._drop_device(serial)
        known, listed, new = self._devices, {}, []
        for device in devices or []:
            serial = str(getattr(device, "serial", "") or "")
            if serial not in online or serial in listed:
                continue
            entry = known.get(serial)
            if entry is None:
                entry = self._new_device(serial, device)
                new.append(entry)
            listed[serial] = entry
        self._devices = listed
        for entry in new:
            self._probe(entry)
        self._sync_list()
        self._sync_tiles()

    def _new_device(self, serial, device) -> _Device:
        kind = None
        if self._kind_of is not None:
            try:
                kind = self._kind_of(serial)
            except Exception:
                kind = None
        kind = kind if kind in icons.DEVICE_KINDS and kind != "terminal" else "phone"
        handler = self._make_handler(serial, self._trace)
        return _Device(serial, device_name(device), kind, handler)

    def _probe(self, device) -> None:
        """Ask a new device for its displays, name and kind (off the UI thread)."""
        serial, handler = device.serial, device.handler
        run_job(
            self._jobs,
            lambda: probe_device(handler),
            on_done=lambda info: self._on_probed(serial, handler, info),
            on_fail=lambda message: self._on_probe_failed(serial, message),
        )

    def _trace(self, line) -> None:
        if not self._closing:
            self.trace.emit(str(line))

    def _on_probed(self, serial, handler, info) -> None:
        device = self._devices.get(serial)
        if self._closing or device is None or device.handler is not handler:
            return  # (gone, or gone and back: a newer probe follows)
        info = info if isinstance(info, dict) else {}
        if info.get("name"):
            device.name = info["name"]
        if info.get("sdk") is not None:
            device.sdk = info["sdk"]
        if info.get("automotive") or info.get("characteristics"):
            device.automotive = bool(info.get("automotive"))
            kind = icons.device_kind(info.get("characteristics") or "", serial,
                                     device.automotive)
            if device.kind in ("phone", None) or device.automotive:
                device.kind = kind
        displays = info.get("displays")
        if displays:
            device.displays = [dict(d) for d in displays]
        elif info.get("error"):
            self.log.emit(f"[WARNING] Screens: the displays of {device.name} could not be "
                          f"listed ({info['error']}); showing its default display")
        for tile in self._tiles:
            if tile.device is device:
                tile.sync_device()
        self._sync_list()
        self._sync_tiles()

    def _on_probe_failed(self, serial, message) -> None:
        device = self._devices.get(serial)
        if not self._closing and device is not None:
            self.log.emit(f"[WARNING] Screens: could not ask {device.name} about its "
                          f"displays ({message})")

    def _drop_device(self, serial) -> None:
        """*serial* went away: its tiles go (their screens stop) and its
        displays are free for any page."""
        device = self._devices.pop(serial, None)
        if device is None:
            return
        for tile in [t for t in self._tiles if t.device is device]:
            self._tiles.remove(tile)
            self._remove_tile(tile)
        screen_registry.registry().release_device(screen_registry.device_key(device.handler))
        self._threads.extend(device.close())
        self._threads = [t for t in self._threads if thread_running(t)]

    def devices(self) -> list:
        """The serials listed, in order."""
        return list(self._devices)

    # ---- the list ----
    def entries(self) -> list:
        """``(key, label, ticked)`` of every entry in the list, in order."""
        return [(key, label, key not in self._unchecked) for key, label, _d, _dev in self._entries]

    def set_checked(self, key, checked) -> None:
        """Tick (or untick) the entry *key* ``(serial, display id)``: its
        tile comes (stopped) or goes (its screen stops)."""
        key = (str(key[0]), int(key[1]))
        if checked:
            self._unchecked.discard(key)
        else:
            self._unchecked.add(key)
        item = self._item(key)
        if item is not None:
            state = Qt.Checked if checked else Qt.Unchecked
            if item.checkState() != state:
                self.device_list.blockSignals(True)
                item.setCheckState(state)
                self.device_list.blockSignals(False)
        self._sync_tiles()

    def _item(self, key):
        lst = self.device_list
        for row in range(lst.count()):
            item = lst.item(row)
            if item.data(Qt.UserRole) == key:
                return item
        return None

    def _sync_list(self) -> None:
        """List every display of every online device (rebuilt only when the
        entries change, so the list keeps its place)."""
        entries = []
        for device in self._devices.values():
            for key, label, display in device.entries():
                entries.append((key, label, display, device))
        listed = [(key, label, device.kind) for key, label, _display, device in entries]
        same = listed == self._listed
        self._entries, self._listed = entries, listed
        lst = self.device_list
        if same and lst.count():
            return
        lst.blockSignals(True)
        try:
            lst.clear()
            if not entries:
                item = QListWidgetItem("No devices connected")
                item.setFlags(Qt.NoItemFlags)
                lst.addItem(item)
            for key, label, display, device in entries:
                item = QListWidgetItem(icons.device_icon(device.kind, "ok"), label)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked if key in self._unchecked else Qt.Checked)
                item.setData(Qt.UserRole, key)
                size = display.get("size")
                item.setToolTip("\n".join(bit for bit in (
                    label, device.serial,
                    f"Display {key[1]}" + (f" · {size}" if size else ""),
                ) if bit))
                lst.addItem(item)
        finally:
            lst.blockSignals(False)

    def _on_item_changed(self, item) -> None:
        """The entry's box was ticked or unticked (by a click, the keyboard
        or a click on its row)."""
        key = item.data(Qt.UserRole)
        if key is None or self._closing:
            return
        self._box_changed = key
        QTimer.singleShot(0, self._forget_box_change)
        self.set_checked(key, item.checkState() == Qt.Checked)

    def _forget_box_change(self) -> None:
        self._box_changed = None

    def _on_item_clicked(self, item) -> None:
        """A click on the row, not only on its box, ticks or unticks it."""
        key = item.data(Qt.UserRole)
        if key is None or self._closing:
            return
        if self._box_changed == key:
            self._box_changed = None  # (the click was on the box: done already)
            return
        item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)
        self._box_changed = None  # (that change was this click's own)

    # ---- tiles ----
    def tiles(self) -> list:
        return list(self._tiles)

    def tile(self, key):
        """The tile of the entry *key* ``(serial, display id)``, or None."""
        key = (str(key[0]), int(key[1]))
        return next((tile for tile in self._tiles if tile.entry_key == key), None)

    def _sync_tiles(self) -> None:
        """A tile for every ticked entry, in the list's order: new ones
        arrive stopped, and one whose entry went (or was unticked) goes."""
        if self._closing:
            return
        wanted = [entry for entry in self._entries if entry[0] not in self._unchecked]
        keys = [entry[0] for entry in wanted]
        for tile in list(self._tiles):
            if tile.entry_key not in keys or self._devices.get(tile.device.serial) is not tile.device:
                self._tiles.remove(tile)
                self._remove_tile(tile)
        existing = {tile.entry_key: tile for tile in self._tiles}
        tiles = []
        for key, label, display, device in wanted:
            tile = existing.get(key)
            if tile is None:
                tile = ScreenTile(device, display, label, device.key_queue(), self._set_focus,
                                  self.open_session_requested.emit, self.body)
                self._wire_tile(tile)
                tile.sync_elsewhere()
            else:
                tile.set_title(label)
                tile.update_display(display)
            tiles.append(tile)
        self._tiles = tiles
        for tile in tiles:
            count = len(tile.device.displays or [None])
            tile.controls.set_device(count, tile.device.sdk)
            tile.panel.set_device(count, tile.device.sdk)
        self._set_tiles_paused(not self.isVisible())
        if not tiles:
            self.empty.setText(
                "Connect a device: its screen can show here."
                if not self._entries
                else "Tick a device on the left to show its screen here."
            )
        self.empty.setVisible(not tiles)
        self._sync_buttons()
        self._columns = 0
        self._relayout()

    def _sync_buttons(self) -> None:
        if self._closing:
            return
        tiles = self._tiles
        count = len(tiles)
        active = sum(1 for tile in tiles if tile.panel.is_active())
        elsewhere = sum(
            1 for tile in tiles if not tile.panel.is_active() and tile.runs_elsewhere() is not None
        )
        self.btn_start_all.setEnabled(active + elsewhere < count)
        self.btn_stop_all.setEnabled(active > 0 or bool(self.waiting_tiles()))
        if not count:
            self.summary.setText("No screens shown")
            return
        state = self._state_text(count, active, elsewhere)
        self.summary.setText(f"{count} screen{'s' if count != 1 else ''} — {state}")

    def _start_tile(self, tile) -> None:
        tile.start_screen()

    # ---- teardown ----
    def close_session(self) -> None:
        """The tab closes (or the window): every screen it shows stops."""
        if self._closing:
            return
        self.close_panel()
        close_jobs(self._jobs)
        for device in self._devices.values():
            self._threads.extend(device.close())

    def shutdown_threads(self):
        threads = super().shutdown_threads()
        threads.extend(t for t in self._threads if thread_running(t))
        for device in self._devices.values():
            if thread_running(device.dispatcher):
                threads.append(device.dispatcher)
        return threads

"""What New session asks for a Console and for an ADB session. SSH and Serial have theirs in gui/session_dialog.py."""

from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QCompleter, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from ..gui import glyphs
from ..gui.localshell import available_shells

ADDRESS = re.compile(r"(\[[0-9A-Fa-f:.%\w]+\]|[\w.\-]+)(?::(\d{1,5}))?")


def split_address(text: str, port: int):
    """(host, port) of ``host[:port]``, None where it is no address."""
    text = (text or "").strip()
    if text.count(":") > 1 and not text.startswith("["):
        text = f"[{text}]"                       # an IPv6 address by itself
    found = ADDRESS.fullmatch(text)
    if not found or not 0 < int(found[2] or port) < 65536:
        return None
    return found[1].strip("[]"), int(found[2] or port)


def join_address(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _hint(text):
    label = QLabel(text)
    label.setObjectName("mutedHint")
    label.setWordWrap(True)
    return label


class ConsoleForm(QGroupBox):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__("Console", parent)
        form = QFormLayout(self)
        self.shell = QComboBox()
        self.shell.addItems(available_shells())
        self.shell.setToolTip("The shell this session starts; another one can be chosen in its tab, too")
        form.addRow("Shell", self.shell)
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("your home folder")
        self.folder.setToolTip("The folder the shell starts in")
        browse = QPushButton("Browse…")
        browse.setProperty("role", "ghost")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        holder = QWidget()
        holder.setLayout(row)
        form.addRow("Start in", holder)

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "Start in", self.folder.text() or os.path.expanduser("~"))
        if path:
            self.folder.setText(os.path.normpath(path))

    def problem(self):
        folder = self.folder.text().strip()
        return f"There is no folder {folder}." if folder and not os.path.isdir(os.path.expanduser(folder)) else ""

    def load(self, session):
        self.shell.setCurrentText(session.get("shell") or self.shell.itemText(0))
        self.folder.setText(session.get("folder") or "")

    def values(self):
        return {"shell": self.shell.currentText(), "folder": self.folder.text().strip()}

    def name(self):
        folder = self.folder.text().strip()
        return f"{self.shell.currentText()} in {os.path.basename(folder.rstrip('/' + chr(92))) or folder}" if folder else self.shell.currentText()


class AdbForm(QGroupBox):
    """A device found by itself, an address over Wi-Fi, or a new device to pair."""

    changed = Signal()
    opened = Signal()                       # a device double-clicked in the list: open it
    _ADDRESS, _PAIR, _ANY = "address", "pair", "any"
    _TONES = {"device": "green", "unauthorized": "orange", "offline": "red", "not connected": "dim"}
    _FIXED = 3                              # the rows below the devices

    def __init__(self, parent=None):
        super().__init__("ADB", parent)
        column = QVBoxLayout(self)
        self.form = QFormLayout()
        column.addLayout(self.form)
        self.device = QComboBox()
        self.device.setToolTip("Devices on this PC show up here by themselves")
        self.device.addItem("Whichever device is plugged in", (self._ANY, ""))
        self.device.addItem("Over Wi-Fi: address and port", (self._ADDRESS, ""))
        self.device.addItem("Pair a new device (Android 11 and later)", (self._PAIR, ""))
        self.form.addRow("Device", self.device)
        # every device in sight, as ADB Central's "Devices on this PC": a click picks one, a double click opens it
        self.devices = QListWidget()
        self.devices.setObjectName("deviceList")
        self.devices.setMinimumHeight(84)
        self.devices.setMaximumHeight(150)
        self.devices.setToolTip("The devices adb sees: a click picks one, a double click opens it")
        self.devices.currentItemChanged.connect(self._picked_in_list)
        self.devices.itemDoubleClicked.connect(self._opened_in_list)
        self.form.addRow(self.devices)
        self.address = QLineEdit()
        self.address.setPlaceholderText("192.168.1.50:5555")
        self.address.setToolTip("The device's address; the port is 5555 unless the device says another")
        self.form.addRow("Address", self.address)
        self.pair_address = QLineEdit()
        self.pair_address.setPlaceholderText("the address and port the pairing screen shows")
        self.form.addRow("Pairing address", self.pair_address)
        self.code = QLineEdit()
        self.code.setPlaceholderText("six digits")
        self.code.setMaxLength(8)
        self.form.addRow("Pairing code", self.code)
        self.server = QLineEdit()
        self.server.setPlaceholderText("this PC")
        self.server.setToolTip("Another PC that shares its devices: its name or address, with :port if it is not 5037")
        self.form.addRow("adb on", self.server)
        self.first = QComboBox()
        self.first.addItem("Terminal", "Terminal")
        self.first.addItem("Screen (Remote)", "Remote")
        self.form.addRow("Open with", self.first)
        self.hint = _hint("")
        column.addWidget(self.hint)
        self.device.setCurrentIndex(1)          # (the address, until a device shows up)
        self.device.currentIndexChanged.connect(self._sync)
        self._watch = None
        self._names = {}                        # serial -> name, as last seen
        self._server = ""                       # what there is to say of adb itself
        self._there, self._jobs = None, set()   # the other PC whose devices are asked for
        self._listed, self._loaded = None, ""   # whose devices are in the list; the serial of the session being edited
        self.server.editingFinished.connect(self.look_there)
        self._offer_recent()
        self._sync()

    _RECENT = (("address", "recent_network_hosts"), ("server", "recent_remote_hosts"))

    def _offer_recent(self):
        """The addresses typed before, while typing."""
        try:
            from ..adb.gui import settings
        except ImportError:
            return
        for field, key in self._RECENT:
            known = [str(x) for x in settings.get(key) or [] if x]
            if known:
                completer = QCompleter(known, self)
                completer.setCaseSensitivity(Qt.CaseInsensitive)
                completer.setFilterMode(Qt.MatchContains)
                getattr(self, field).setCompleter(completer)

    def remember(self):
        """What was typed, for the next time."""
        from ..adb.gui import settings
        for field, key in self._RECENT:
            text = getattr(self, field).text().strip()
            if text and getattr(self, field).isVisibleTo(self):
                try:
                    settings.update({key: [text, *[x for x in settings.get(key) or [] if x != text]][:10]})
                except OSError:
                    pass                         # (settings that cannot be written: only not offered the next time)

    # ---- the devices on this PC ----
    def watch(self):
        """Look for devices while the form is in use."""
        if self._watch is not None:
            return
        try:
            from ..adb.gui.devices import DeviceWatch
        except ImportError:
            return
        self._watch = DeviceWatch(self)
        self._watch.changed.connect(self.show_devices)
        self._watch.server.connect(self._say_server)
        self._watch.start()

    def _say_server(self, state, words):
        """That adb is being fetched or started, or why there is none: else the form just stays without devices."""
        if state == "starting":
            from ..adb.tools import adb_available
            words = "adb starts…" if adb_available() else "adb is fetched from Google, once…"
        self._server = "" if state == "ready" else words
        self._sync()

    def end(self):
        from ..gui import qtutil
        qtutil.close_jobs(self._jobs)
        watch, self._watch = self._watch, None
        if watch is not None:
            watch.stop()

    def look_there(self):
        """The devices of the PC named in 'adb on', in place of this PC's; empty again: this PC's."""
        where = split_address(self.server.text(), 5037) if self.server.text().strip() else None
        if where == self._there:
            return
        self._there = where
        if where is None:
            self._server = ""
            self.show_devices(self._watch.devices() if self._watch is not None else [])
            return
        from ..adb.gui.devices import there
        from ..gui import qtutil
        self._server = f"Asking {where[0]} for its devices…"
        self._sync()

        def found(devices):
            if self._there == where:
                self._server = "" if devices else f"{where[0]} answers, and no device is plugged in there"
                self.show_devices(devices, there=True)

        def failed(why):
            if self._there == where:
                self._server = f"{where[0]} does not answer: {why}. Does it share its devices?"
                self.show_devices([], there=True)
        qtutil.run_job(self._jobs, lambda: there(*where), on_done=found, on_fail=failed)

    def show_devices(self, devices, there=False):
        """*devices*: [(serial, name, state, how it is connected, ...)] - the device watch's Found rows, or plain tuples -
        of this PC (or of another one: *there*)"""
        if self._there is not None and not there:
            return                              # (another PC's are shown)
        keep = self.device.currentData()
        if self._listed != self._there:         # another PC's list: a device of the one before is not there (a saved session's own may be)
            self._listed = self._there
            if keep and keep[0] == "device" and keep[1] != self._loaded:
                keep = None
                while self.device.count() > self._FIXED:
                    self.device.removeItem(0)
        # the address row is where the form starts: a device takes its place until somebody chose it, or typed or brought an address
        chosen = keep is not None and (keep[0] != self._ADDRESS or bool(self.address.text().strip()) or self.device.count() > self._FIXED)
        devices = list(devices)
        if keep and keep[0] == "device" and keep[1] not in [d[0] for d in devices]:
            # the one chosen stays chosen while it is not there: never another device in its place
            devices.insert(0, (keep[1], self._names.get(keep[1], ""), "not connected", ""))
        self._names.update({d[0]: d[1] for d in devices if d[1]})
        self.device.blockSignals(True)
        while self.device.count() > self._FIXED:
            self.device.removeItem(0)
        self.devices.blockSignals(True)
        self.devices.clear()
        for at, row in enumerate(devices):
            serial, name, state, how = tuple(row)[:4]     # (a Found row has a fifth field: the same phone's other serials)
            words = f"{name or serial} · {how}" if state == "device" else f"{name or serial} · {state}"
            self.device.insertItem(at, words, ("device", serial))
            item = QListWidgetItem(glyphs.icon("phone", self._TONES.get(str(state), "dim")),
                                   f"{name or serial}    {serial} · {how if state == 'device' else state}")
            item.setData(Qt.UserRole, ("device", serial))
            self.devices.addItem(item)
        if not devices:
            empty = QListWidgetItem("No device yet: plug one in with USB debugging on (Developer options), or pick Wi-Fi above")
            empty.setFlags(Qt.NoItemFlags)
            self.devices.addItem(empty)
        self.devices.blockSignals(False)
        index = next((i for i in range(self.device.count()) if self.device.itemData(i) == keep), 0)
        self.device.setCurrentIndex(index if chosen else 0 if devices else 1)
        self.device.blockSignals(False)
        self._sync()

    def _picked_in_list(self, item, _before=None) -> None:
        data = item.data(Qt.UserRole) if item is not None else None
        # (not findData: it does not compare the tuples the items hold)
        at = next((i for i in range(self.device.count()) if self.device.itemData(i) == data), -1) if data else -1
        if at >= 0 and at != self.device.currentIndex():
            self.device.setCurrentIndex(at)

    def _opened_in_list(self, item) -> None:
        if item is not None and item.data(Qt.UserRole):
            self._picked_in_list(item)
            self.opened.emit()

    def _sync(self, *_):
        how = (self.device.currentData() or (self._ADDRESS, ""))[0]
        shown = self.devices.currentItem()
        if (shown.data(Qt.UserRole) if shown is not None else None) != self.device.currentData():
            row = next((i for i in range(self.devices.count())
                        if self.devices.item(i).data(Qt.UserRole) == self.device.currentData()), -1)
            self.devices.blockSignals(True)
            self.devices.setCurrentRow(row)
            self.devices.blockSignals(False)
        self.form.setRowVisible(self.address, how in (self._ADDRESS, self._PAIR))
        for field in (self.pair_address, self.code):
            self.form.setRowVisible(field, how == self._PAIR)
        self.hint.setText({
            self._PAIR: "On the device: Developer options › Wireless debugging › Pair device with pairing code. The address for connecting is on the "
                        "page before that one.",
            self._ADDRESS: "The device and this PC have to be in the same network, with debugging over the network switched on.",
        }.get(how, ""))
        if self._server:
            self.hint.setText(" ".join(x for x in (self._server, self.hint.text()) if x))
        self.hint.setVisible(bool(self.hint.text()))
        self.changed.emit()

    def problem(self):
        how = self.device.currentData()[0]
        if how in (self._ADDRESS, self._PAIR) and split_address(self.address.text(), 5555) is None:
            return "Enter the device's address, for example 192.168.1.50:5555."
        if how == self._PAIR:
            if split_address(self.pair_address.text(), 0) is None:
                return "Enter the address and port the device's pairing screen shows."
            if not self.code.text().strip().isdigit():
                return "Enter the pairing code the device shows."
        if self.server.text().strip() and split_address(self.server.text(), 5037) is None:
            return "Enter the other PC as a name or address, with :port if it is not 5037."
        return ""

    def ask_to_pair(self, address=""):
        """Ready for a new device; *address*: the one its pairing screen shows."""
        self.device.setCurrentIndex(self.device.count() - 1)         # (always the last one)
        self.pair_address.setText(address or "")

    def pairing(self):
        """(address, code) when a new device has to be paired first, else None."""
        if self.device.currentData()[0] != self._PAIR:
            return None
        return self.pair_address.text().strip(), self.code.text().strip()

    def load(self, session):
        if session.get("serial") and not session.get("host"):
            self._loaded = session["serial"]
            self.device.insertItem(0, f"{session['serial']} · not connected", ("device", session["serial"]))
            self.device.setCurrentIndex(0)
        elif session.get("host"):
            self.address.setText(join_address(session["host"], session.get("port") or 5555))
        else:
            self.device.setCurrentIndex(self.device.findText("Whichever device is plugged in"))
        if session.get("server_host"):
            port = session.get("server_port") or 5037
            self.server.setText(session["server_host"] if port == 5037 else join_address(session["server_host"], port))
        self.first.setCurrentIndex(max(0, self.first.findData(session.get("first_page") or "Terminal")))

    def values(self):
        how, serial = self.device.currentData()
        values = {"serial": serial, "host": "", "port": 5555, "server_host": "", "server_port": 5037, "first_page": self.first.currentData()}
        if how in (self._ADDRESS, self._PAIR):
            values["host"], values["port"] = split_address(self.address.text(), 5555) or ("", 5555)
        server = split_address(self.server.text(), 5037) if self.server.text().strip() else None
        if server:
            values["server_host"], values["server_port"] = server
        return values

    def name(self):
        how, serial = self.device.currentData()
        if how == "device":
            return self.device.currentText().split(" · ")[0] or serial
        return self.address.text().strip() or "Device"


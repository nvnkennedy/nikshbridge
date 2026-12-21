"""What the window offers for ADB beside its sessions: the screen and a screenshot of the device in front, finding and pairing devices over
Wi-Fi, one command on all of them, sharing this PC's devices, setting that up on other PCs, and the Screens page. The window's Device menu
calls it; nothing here waits on its thread."""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout

from ...gui import glyphs, qtutil
from ..tools import is_adb_server_alive, local_adb_port
from . import devices, icons, looks
from .adb_path import gui_adb_path

COMMAND_S = 60.0                     # a command on all devices is stopped after this long
AT_ONCE = 16


def run_everywhere(serials, command, line, cancel=None) -> int:
    """*command* on each device at the same time, read as typed (typed_command): "adb shell X" runs X in its shell, "adb root" or
    "root" runs as adb -s SERIAL root. ``line(text)`` gets one line per device; the number that failed comes back."""
    from ..config import ADBConfig
    from ..core import ADBHandler
    from ..typed_command import read

    def one(serial):
        try:
            handler = ADBHandler(ADBConfig(serial=serial, adb_path=gui_adb_path()), safe=True)
            typed = read(command, serial)
            if typed.kind == "adb":
                said = handler.run_adb(typed.args, timeout=COMMAND_S, cancel=cancel, safe=True)
                if hasattr(said, "success"):
                    if not said.success:
                        return False, f"[ERROR] {serial}: {said.error}"
                    said = said.value
                head = (str(said).strip() or "(no output)").splitlines()[0][:200]
                return True, f"[OK] {serial}: OK · {head}"
            done = handler.shell(typed.command, timeout=COMMAND_S, cancel=cancel, safe=True)
            if hasattr(done, "success"):
                if not done.success:
                    return False, f"[ERROR] {serial}: {done.error}"
                done = done.value
            said = (done.text or (done.stderr or "").strip() or "(no output)").splitlines()[0][:200]
            return done.ok, f"[OK] {serial}: {said}" if done.ok else f"[WARNING] {serial}: exit status {done.exit_code} · {said}"
        except Exception as exc:
            return False, f"[ERROR] {serial}: {exc}"

    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, min(len(serials), AT_ONCE))) as pool:
        for future in as_completed([pool.submit(one, serial) for serial in serials]):
            ok, text = future.result()
            failed += not ok
            line(text)
    return failed


class _RunOnAllDialog(QDialog):
    """The command for every connected device, and what runs on each: a device command ("getprop …", "adb shell getprop …") or
    an adb command ("adb root", "root"), see typed_command. (It was an input box that said nothing of what runs.)"""

    def __init__(self, count: int, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QLineEdit
        self.setWindowTitle("Run on all devices")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel(f"One command on all {count} connected device(s) at once. Each device's command stops after {COMMAND_S:g} s, "
                      "so commands that keep running (logcat, ping, top) are not for this.")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.command = QLineEdit("getprop ro.build.version.release")
        self.command.setPlaceholderText("getprop ro.build.version.release, adb shell …, adb root")
        lay.addWidget(self.command)
        self.runs = QLabel()
        self.runs.setObjectName("mutedHint")
        self.runs.setWordWrap(True)
        lay.addWidget(self.runs)
        box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = box.addButton("Run", QDialogButtonBox.AcceptRole)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.command.textChanged.connect(self._show_runs)
        self._show_runs()

    def _show_runs(self) -> None:
        from ..typed_command import read
        typed = read(self.command.text(), "")
        if not self.command.text().strip():
            self.runs.setText("")
            self.ok.setEnabled(False)
            return
        named = typed.serial != ""          # (adb -s ONE … names one device)
        said = f"Runs on each device: {typed.runs()}"
        if named:
            said = f"This names one device (-s {typed.serial}): run it in that device's terminal, or leave out -s"
        elif typed.note:
            said += f"\n{typed.note[:1].upper()}{typed.note[1:]}."
        self.runs.setText(said)
        self.ok.setEnabled(not named and not (typed.kind == "adb" and not typed.args)
                           and not (typed.kind == "shell" and not typed.command))


def _ask_run_on_all(parent, count: int) -> str:
    """The command to run on all devices, as typed; "" when cancelled. (Tests replace it.)"""
    dialog = looks.dress(_RunOnAllDialog(count, parent)) if hasattr(looks, "dress") else _RunOnAllDialog(count, parent)
    try:
        return dialog.command.text().strip() if dialog.exec() == QDialog.Accepted else ""
    finally:
        dialog.deleteLater()


def kept_out(status: str) -> str:
    """What keeps other PCs out although the server is shared, from what opening the firewall said ("" = nothing)."""
    text = str(status or "").lower()
    if "not windows" in text or (text.startswith("firewall: opened") and "could not open" not in text and "a public network" not in text):
        return ""
    return f"This PC's devices are shared, but other PCs may be kept out: {status}"


def share(at_login: bool, say) -> tuple:
    """Start the adb server for other PCs too; ``(it answers, why not)``. Blocks: for :meth:`devices.DeviceWatch.run_task`."""
    from ..devices import install_startup, open_firewall, start_shared_server
    from ..scrcpy import TUNNEL_PORT_FIREWALL_RANGE
    port, why = local_adb_port(), ""
    try:
        say("[OK] " + start_shared_server(adb_path=gui_adb_path()))
        said = open_firewall((port, TUNNEL_PORT_FIREWALL_RANGE))
        if at_login:
            try:
                say(f"[OK] It starts at every login: {install_startup(adb_path=gui_adb_path())}")
            except Exception as exc:
                say(f"[WARNING] It does not start at login: {exc}")
        problem = kept_out(said)
        say(f"[WARNING] {problem}" if problem else "[OK] Other PCs can use this PC's devices: New session > ADB, 'adb on' = this PC's name or address")
    except Exception as exc:
        why = str(exc)
        say(f"[ERROR] Sharing the devices: {exc}")
    return is_adb_server_alive(port=port), why


def stop_share(say) -> tuple:
    """The opposite of :func:`share`, its starting at login and the system's task included."""
    from ..devices import stop_shared_server, uninstall_serve_task, uninstall_startup
    why = ""
    try:
        gone = ["the start at login"] if uninstall_startup() else []
        kept = ""
        try:
            gone += ["the system's task"] if uninstall_serve_task() else []
        except RuntimeError as exc:
            kept = str(exc)                      # (removing it takes an administrator)
        if gone:
            say("[OK] Removed: " + ", ".join(gone))
        say("[OK] " + stop_shared_server(adb_path=gui_adb_path()))
        say(f"[WARNING] Not shared for now, but {kept}. Start NikShBridge as administrator and stop sharing again." if kept
            else "[OK] This PC does not share its devices any more")
    except Exception as exc:
        why = str(exc)
        say(f"[ERROR] Stop sharing: {exc}")
    return is_adb_server_alive(port=local_adb_port()), why


class FoundDialog(QDialog):
    """The devices Wireless debugging announces in this network. ``choice``: the one to connect to or to pair, or None."""

    def __init__(self, found, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Devices over Wi-Fi")
        self.setMinimumWidth(440)
        self.choice, self.again = None, False
        column = QVBoxLayout(self)
        self.list = QListWidget()
        for entry in found:
            pairing = entry.get("service") == "pairing"
            item = QListWidgetItem(glyphs.icon("link" if pairing else "phone", "purple" if pairing else "green"),
                                   f"{entry.get('name') or entry['address']}\n{entry['address']} · {'waits for its pairing code' if pairing else 'ready to connect'}")
            item.setData(Qt.UserRole, entry)
            self.list.addItem(item)
        self.list.itemDoubleClicked.connect(lambda _item: self._take())
        self.list.setVisible(bool(found))
        words = QLabel("" if found else "No device was found.")
        words.setVisible(not found)
        hint = QLabel("On the device: Settings › Developer options › Wireless debugging, in the same Wi-Fi as this PC. "
                      "A device that is new to this PC is paired first.")
        hint.setWordWrap(True)
        for widget in (words, self.list, hint):
            column.addWidget(widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.open = QPushButton("Connect")
        self.open.setEnabled(False)
        self.open.clicked.connect(self._take)
        buttons.addButton(self.open, QDialogButtonBox.AcceptRole)
        search = buttons.addButton("Search again", QDialogButtonBox.ActionRole)
        search.clicked.connect(self._search)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)
        self.list.currentItemChanged.connect(self._sync)
        if found:
            self.list.setCurrentRow(0)

    def _sync(self, item, _before=None):
        self.open.setEnabled(item is not None)
        self.open.setText("Pair…" if item is not None and item.data(Qt.UserRole).get("service") == "pairing" else "Connect")

    def _take(self):
        item = self.list.currentItem()
        if item is not None:
            self.choice = item.data(Qt.UserRole)
            self.accept()

    def _search(self):
        self.again = True
        self.reject()


class DeviceActions(QObject):
    """One per window (its ``device_actions()``)."""

    said = Signal(str)               # a line for the log, from any thread

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._screens = None
        self._cancel = threading.Event()
        self._running = self._searching = False
        self._ports_tried = {}
        self._front = []                         # Mirror and Screenshot in the menu: for a connected device in front only
        self.said.connect(self._line)
        self._updates = QTimer(self)             # adb and scrcpy at their newest releases: asked every hour, done once a day
        self._updates.setInterval(3600_000)
        self._updates.timeout.connect(self._update_tools)
        self._updates.start()
        qtutil.single_shot(self.FIRST_LOOK_MS, self, self._update_tools)

    FIRST_LOOK_MS = 60_000                       # (not while the program starts)

    def _update_tools(self) -> None:
        """Off in Settings > ADB, with NIKSHBRIDGE_AUTO_FETCH=0, or for a path set on purpose: auto_update looks at all of it."""
        from ..toolsdl import auto_update, auto_update_enabled
        if self._window._devices is None or not auto_update_enabled()[0]:
            return

        def done(found):
            for tool, said in (found.get("results") or {}).items():
                if said.get("updated"):
                    self._window.notify(f"{tool} {said.get('version') or ''} is in use from its next start".replace("  ", " "), "ok")
        qtutil.run_job(self._window._jobs, lambda: auto_update(notify=self.said.emit), on_done=done, on_fail=lambda why: self.said.emit(f"[WARNING] {why}"))

    def _line(self, text):
        """Into the log; what went wrong, and the last word of a task, is told as well."""
        self._window.log_panel.append(text)

    def _ready(self) -> list:
        watch = self._window._devices
        return [d for d in watch.devices() if d.ready] if watch is not None else []

    def stop(self) -> None:
        """The window closes."""
        self._cancel.set()

    # ---- the menu ----
    def fill(self, menu) -> None:
        def add(glyph, tone, text, call, tip=""):
            action = menu.addAction(icons.icon(glyph, tone), text, call)
            action.setToolTip(tip)
            return action

        self._cancel.clear()
        menu.setToolTipsVisible(True)
        # for the device in front, as its More has them. Always offered (the review: greyed as the menu opened, they stayed greyed
        # for a host that draws the menus itself, and its trigger did nothing); with no connected device in front they say so
        self._front = [add("monitor", "blue", "Mirror (scrcpy)", self.mirror_current, "Show the screen of the device in front"),
                       add("camera", "teal", "Screenshot", self.screenshot_current, "Save a picture of the screen of the device in front")]
        menu.addSeparator()
        add("displays", "teal", "Screens", self.open_screens, "The screens of several devices side by side")
        add("run-all", "amber", "Run a command on all devices…", self.run_on_all)
        menu.addSeparator()
        add("wifi", "teal", "Discover Wi-Fi devices…", self.discover, "Android 11 and later, with Wireless debugging on")
        add("link", "purple", "Pair a device…", self.pair, "With the code Wireless debugging shows")
        menu.addSeparator()
        add("broadcast", "purple", "Share this PC's devices…", self.share, "Other PCs can then use the devices plugged in here")
        add("x", "danger", "Stop sharing", self.stop_sharing, "And nothing is shared at login any more")
        if os.name == "nt":
            add("server", "blue", "Set up sharing on other PCs…", self.deploy, "Over WinRM, with an administrator's account there")
        menu.addSeparator()
        add("refresh", "green", "Restart the adb server", self.restart_server, "For a device that does not show or answer")
        add("download", "blue", "adb and scrcpy…", self.show_tools, "Which adb and scrcpy run, and their updates")

    # ---- the device in front ----
    def _device_in_front(self):
        """The device session the window has in front (in Split or Pinned: the one in use), if its device is connected; else None."""
        find = getattr(self._window, "_current_session_widget", None)
        page = find() if callable(find) else None
        return page if getattr(page, "session_kind", "") == "adb" and getattr(page, "_ready", False) else None


    def mirror_current(self) -> None:
        """Device › Mirror (scrcpy): the screen of the device in front, as its Screen button and More › Show the screen start it."""
        page = self._device_in_front()
        if page is None:
            self._window.notify("No connected device is in front", "warn")
            return
        page.show_screen()

    def screenshot_current(self) -> None:
        """Device › Screenshot: a picture of the screen of the device in front, as its More › Screenshot takes it."""
        page = self._device_in_front()
        if page is None:
            self._window.notify("No connected device is in front", "warn")
            return
        page.screenshot()

    # ---- Wi-Fi ----
    def discover(self) -> None:
        if self._searching:
            return
        watch = self._window._devices
        if watch is not None and watch.busy():       # (the search would start a server of its own in between)
            self._window.notify("The adb server is busy: try again in a moment", "warn")
            return
        self._searching = True
        window = self._window
        window.statusBar().showMessage("Looking for devices in this network…")

        def found(entries):
            self._searching = False
            window.statusBar().clearMessage()
            dialog = FoundDialog(entries, window)
            dialog.exec()
            choice, again = dialog.choice, dialog.again
            dialog.deleteLater()
            if again:
                self.discover()
            elif choice is not None:
                self.take_found(choice)

        def failed(why):
            self._searching = False
            window.notify(f"Looking for devices: {why}", "error")
        qtutil.run_job(window._jobs, devices.discover, on_done=found, on_fail=failed)

    def take_found(self, entry) -> None:
        if entry.get("service") == "pairing":
            self.pair(entry["address"])
            return
        saved = self._window.device_has_new_port(entry["host"], entry["port"])
        if saved is not None:
            self._window.open_session_named(saved)
        else:
            self._window.new_session(prefer_type="adb", prefill_host=entry["host"], prefill_port=entry["port"])

    def look_for_new_port(self, page) -> None:
        """*page*'s device does not answer at its address: Wireless debugging may be on another port now. Looked for once, then opened there."""
        host, port, window = page.session.get("host"), int(page.session.get("port") or 5555), self._window
        tried = self._ports_tried.setdefault(host, set())        # (adb can list old ports: each is tried once, until one works)
        tried.add(port)

        def found(entries):
            new = next((e for e in entries if e.get("service") == "connect" and e.get("host") == host and int(e["port"]) not in tried), None)
            if new is None or page not in window._all_sessions():
                return
            name = window.device_has_new_port(host, new["port"])
            session = window.store.get(name) if name else dict(page.session, port=int(new["port"]))
            window._close_session_widget(page)
            window.open_session_config(session)
        qtutil.run_job(window._jobs, devices.discover, on_done=found)

    def port_works(self, host: str) -> None:
        self._ports_tried.pop(host, None)

    def pair(self, address: str = "") -> None:
        self._window.new_session(prefer_type="adb", prefill_pairing=address if isinstance(address, str) else "")

    # ---- all devices ----
    def run_on_all(self) -> None:
        window, ready = self._window, self._ready()
        if not ready:
            window.notify("No device is connected", "warn")
            return
        if self._running:
            window.notify("A command still runs on the devices", "warn")
            return
        command = _ask_run_on_all(window, len(ready))
        if command:
            self.run_command([d.serial for d in ready], command)

    def run_command(self, serials, command) -> None:
        window, total = self._window, len(serials)
        self._running = True
        self.said.emit(f"On {total} device{'s' * (total != 1)}: {command}")
        window._show_log()

        def done(failed):
            self._running = False
            window.notify(f"{failed} of {total} devices reported a failure: see the log" if failed else f"The command ran on {total} device{'s' * (total != 1)}",
                          "warn" if failed else "ok")

        def broke(why):
            self._running = False
            window.notify(f"The command did not run: {why}", "error")
        qtutil.run_job(window._jobs, lambda: run_everywhere(serials, command, self.said.emit, self._cancel), on_done=done, on_fail=broke)

    # ---- sharing ----
    def _server_task(self, work, words) -> None:
        watch = self._window._devices
        if watch is None or not watch.run_task(work, words):
            self._window.notify("The adb server is busy: try again in a moment", "warn")
        else:
            self._window._show_log()

    def share(self) -> None:
        port, windows = local_adb_port(), os.name == "nt"
        text = ("Other PCs can then use the phones and head units plugged in here.\n\n"
                f"The adb server has no password: anyone who reaches this PC on port {port} controls its devices. Share only in a network you trust.")
        if windows:
            text += "\n\nThe Windows firewall is opened for it, in private and domain networks only; that takes an administrator."
        box = QMessageBox(QMessageBox.Question, "Share this PC's devices", text, QMessageBox.NoButton, self._window)
        always = box.addButton("Share, at every login too", QMessageBox.YesRole) if windows else None
        once = box.addButton("Share now", QMessageBox.AcceptRole)
        cancel = box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        chosen = box.clickedButton()
        box.deleteLater()
        if chosen is once or (always is not None and chosen is always):
            at_login = chosen is always
            self._server_task(lambda: share(at_login, self.said.emit), "The adb server starts again, shared")

    def stop_sharing(self) -> None:
        if QMessageBox.question(self._window, "Stop sharing", "This PC's devices are for this PC alone again, and nothing is shared at login any more.",
                                QMessageBox.Ok | QMessageBox.Cancel) == QMessageBox.Ok:
            self._server_task(lambda: stop_share(self.said.emit), "The adb server starts again, for this PC alone")

    def deploy(self) -> None:
        from .deploy_dialog import DeployDialog
        window = self._window
        dialog = looks.dress(DeployDialog(window))
        values = dialog.values() if dialog.exec() == QDialog.Accepted else None
        dialog.deleteLater()
        if values is None:
            return
        count, lines = len(values["hosts"]), []

        def say(text):
            lines.append(text)
            self.said.emit(text)

        def work():
            from ..remote_deploy import deploy_serve
            ssl = values.get("use_ssl", False)
            deploy_serve(values["hosts"], values["user"], values["password"], update=values["update"], port=values["port"], use_ssl=ssl,
                         winrm_port=5986 if ssl else 5985, on_status=say)

        def done(_=None):
            good = sum(line.startswith("[OK]") for line in lines)
            window.notify(f"Sharing is set up on {good} of {count} PCs" + ("" if good >= count else ": see the log"), "ok" if good >= count else "warn")
        window.notify(f"Setting up sharing on {count} PC{'s' * (count != 1)}: this can take a few minutes")
        window._show_log()
        qtutil.run_job(window._jobs, work, on_done=done, on_fail=lambda why: window.notify(f"Nothing was set up: {why}", "error"))

    # ---- the server and the tools ----
    def restart_server(self) -> None:
        watch = self._window._devices
        if watch is not None:
            watch.restart_server()

    def show_tools(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from .tools_window import ToolsWindow
        if getattr(self, "_tools", None) is None:
            self._tools = looks.dress(ToolsWindow(self._window, log=self.said.emit))
        tools = self._tools
        # Settings is modal: a plain window opened from it waited behind it, and nothing in it could be clicked until
        # Settings closed (the user, 20.12.). Over a modal window it is modal itself, on top; elsewhere a plain one.
        over = QApplication.activeModalWidget()
        modality = Qt.ApplicationModal if over is not None and over is not tools else Qt.NonModal
        if tools.windowModality() != modality:
            tools.hide()                     # (a window's modality is set while it is hidden)
            tools.setWindowModality(modality)
        tools.show()
        tools.raise_()
        tools.activateWindow()

    # ---- Screens ----
    def open_screens(self):
        """The Screens tab: one per window, the open one comes to the front."""
        from .screens_page import ScreensPage
        window = self._window
        page = self._screens
        if page is not None and window.tabs.indexOf(page) >= 0:
            window.tabs.setCurrentWidget(page)
            return page
        page = self._screens = looks.dress(ScreensPage())
        page.session_kind = "screens"
        page.session = {"name": "Screens", "type": "screens", "unsaved": True}
        page.log.connect(window.log_panel.append)
        page.trace.connect(window.log_panel.append)
        page.open_session_requested.connect(window.open_device)
        watch = window._devices
        if watch is not None:
            follow = lambda _found: page.set_devices(list(watch._devices))      # noqa: E731
            watch.changed.connect(follow)
            page.destroyed.connect(lambda *_: _quietly(watch.changed.disconnect, follow))
            page.set_devices(list(watch._devices))
        page.destroyed.connect(lambda *_: setattr(self, "_screens", None) if self._screens is page else None)
        window._host_session_widget(page, "Screens", name="Screens", icon=glyphs.icon("displays", "teal"), tone="teal")
        return page


def _quietly(call, *args):
    try:
        call(*args)
    except (RuntimeError, TypeError):
        pass

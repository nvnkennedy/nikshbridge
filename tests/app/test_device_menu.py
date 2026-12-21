"""What the window offers for ADB beside its sessions, against a made-up adb: the Device menu, the connected devices in the list, the
Screens page, one command on all devices; saved sessions as a file; and that nothing the old tools offer has been forgotten."""

import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QMenu
from test_adb_session import SERIAL, device, qapp, spin, wait  # noqa: F401 - fixtures

from nikshbridge.gui import carry, glyphs, qtutil


@pytest.fixture
def window(qapp, device):  # noqa: F811
    from nikshbridge.adb.gui import settings as adb_settings
    from nikshbridge.gui.main_window import MainWindow
    adb_settings.update({"auto_save_targets": False})        # (its own test switches it on)
    made = MainWindow()
    for name in made.store.names():
        made.store.delete(name)
    made.resize(1366, 768)
    made.show()
    made.watch_devices(True)
    wait(qapp, lambda: made._devices.devices(), "adb lists no device")
    yield made
    made.watch_devices(False)
    made.shut_down()
    made.close()
    made.deleteLater()
    spin(qapp, seconds=0.2)
    from nikshbridge.adb.gui import qtutil as adb_qtutil
    from conftest import parked_report
    assert qtutil.wait_parked(15) and adb_qtutil.wait_parked(15) is not False, parked_report()   # (as the program does at its end)


def rows(window, kind):
    from nikshbridge.gui.sessions_panel import ROLE_KIND
    items = [window.session_list.item(i) for i in range(window.session_list.count())]
    return [item for item in items if item.data(ROLE_KIND) == kind]


def words(menu):
    found = []
    for action in menu.actions():
        below = qtutil.menu_of(action)
        if below is not None:
            found += words(below)
        if action.text():
            found.append(action.text().replace("&", "").split("\t")[0])
    return found


def test_a_connected_device_is_in_the_list_and_one_click_opens_it(window, qapp):  # noqa: F811
    [row] = rows(window, "device")
    assert SERIAL in row.data(Qt.UserRole + 3)
    window._sessions_panel._on_clicked(row)
    wait(qapp, window._all_sessions, "no session opened")
    [session] = window._all_sessions()
    assert session.session["serial"] == SERIAL and not rows(window, "device")
    assert not window.store.sessions                     # opened, not saved
    wait(qapp, lambda: "Connected" in window._where_label.text() and SERIAL in window._where_label.text(), window._where_label.text())
    assert window._sessions_panel._front is session       # its row is the marked one
    window._close_session_widget(session)
    assert len(rows(window, "device")) == 1 and "Connected" not in window._where_label.text()


def test_a_click_opens_the_saved_session_of_the_device(window):
    window.store.save({"name": "Mine", "type": "adb", "serial": SERIAL})
    window.refresh_sessions()
    [row] = rows(window, "saved")
    assert not rows(window, "device") and row.data(Qt.UserRole + 3).endswith("connected")        # listed once, as connected
    page = window.open_device(SERIAL)
    assert page.session["name"] == "Mine" and window.open_device(SERIAL) is page


def test_what_was_opened_unsaved_comes_back_under_recent(window, device, qapp):  # noqa: F811
    page = window.open_device(SERIAL)
    window._close_session_widget(page)
    assert not rows(window, "recent")                     # it is connected: listed there
    device.unplug()
    wait(qapp, lambda: rows(window, "recent"), "not under Recent")
    assert not rows(window, "device")


def test_one_command_on_all_devices(window, qapp, monkeypatch):  # noqa: F811
    from nikshbridge.adb.core import ADBHandler

    def shell(self, command, **_options):
        if self.config.serial != SERIAL:
            raise RuntimeError("device not found")
        return type("Done", (), {"ok": True, "text": f"ran {command}\nmore", "stderr": "", "exit_code": 0})()
    monkeypatch.setattr(ADBHandler, "shell", shell)
    lines = []
    actions = window.device_actions()
    actions.said.connect(lines.append)
    actions.run_command([SERIAL, "NOBODY"], "getprop ro.serialno")
    wait(qapp, lambda: not actions._running, "still running")
    assert any(line == f"[OK] {SERIAL}: ran getprop ro.serialno" for line in lines), lines
    assert any(line.startswith("[ERROR] NOBODY: device not found") for line in lines), lines


def test_screens_opens_once_with_the_connected_devices(window, qapp):  # noqa: F811
    page = window.device_actions().open_screens()
    assert window.device_actions().open_screens() is page and window.tabs.currentWidget() is page
    wait(qapp, lambda: page.device_list.count() == 1, "the device is not listed")
    window._close_session_widget(page)
    spin(qapp, seconds=0.3)
    window._devices.changed.emit(window._devices.devices())           # (nothing of the closed page listens any more)
    again = window.device_actions().open_screens()
    assert again is not page


def test_pairing_and_a_found_device_open_the_form_filled_in(window, monkeypatch):
    from nikshbridge.gui import main_window
    seen = []
    monkeypatch.setattr(main_window.SessionDialog, "exec",
                        lambda self: seen.append((self._type(), self.adb_form.address.text(), self.adb_form.pair_address.text(), self.adb_form.device.currentData()[0])) or self.done(0))
    window.device_actions().take_found({"service": "pairing", "address": "192.168.1.9:37000"})
    window.device_actions().take_found({"service": "connect", "address": "192.168.1.9:41000", "host": "192.168.1.9", "port": 41000})
    assert seen[0] == ("adb", "", "192.168.1.9:37000", "pair")
    assert seen[1][:2] == ("adb", "192.168.1.9:41000")


def test_sharing_holds_the_sessions_and_says_what_became_of_it(window, monkeypatch, qapp):  # noqa: F811
    from nikshbridge.adb import devices as engine
    calls = []
    monkeypatch.setattr(engine, "start_shared_server", lambda **_k: calls.append("share") or "shared")
    monkeypatch.setattr(engine, "open_firewall", lambda *_a: "firewall: not changed - needs Administrator")
    monkeypatch.setattr(engine, "install_startup", lambda **_k: calls.append("login") or "there")
    from nikshbridge.adb.gui import actions
    lines = []
    ok, _why = actions.share(False, lines.append)
    assert ok and calls == ["share"] and "kept out" in lines[-1]
    import threading
    go_on = threading.Event()
    assert window._devices.run_task(lambda: (go_on.wait(20), ""), "The adb server restarts")
    assert not window._devices.run_task(lambda: (True, ""), "twice")
    go_on.set()
    wait(qapp, lambda: window._devices._starter is None, "the task does not end")


def test_the_device_menu_is_there_only_with_the_adb_part(window):
    assert window._device_menu.menuAction().isVisible()
    window.watch_devices(False)
    assert not window._device_menu.menuAction().isVisible() and not rows(window, "device")


def test_the_device_menu_shows_the_screen_of_the_device_in_front_and_takes_a_screenshot(window, qapp, monkeypatch):  # noqa: F811
    """ADB Central's Device menu had Mirror (scrcpy) and Screenshot for the device in front; here they were in each device's More only
    (the audit of 20.12.). They do what More's Show the screen and Screenshot do. Always offered (the review: greyed as the menu
    opened, they stayed greyed for a host that draws the menus itself); with no connected device in front they say so."""
    menu = window._device_menu
    told = []
    monkeypatch.setattr(window, "notify", lambda text, kind="info", **k: told.append(text))

    def item(text):
        return next(a for a in menu.actions() if a.text().replace("&", "") == text)
    assert item("Mirror (scrcpy)").isEnabled() and item("Screenshot").isEnabled()
    item("Mirror (scrcpy)").trigger()                            # no session at all: it says so
    assert told == ["No connected device is in front"]
    page = window.open_device(SERIAL)
    wait(qapp, lambda: page._ready, "not connected")
    done = []
    monkeypatch.setattr(page, "show_screen", lambda: done.append("screen"))
    monkeypatch.setattr(page, "screenshot", lambda: done.append("shot"))
    item("Mirror (scrcpy)").trigger()
    item("Screenshot").trigger()
    assert done == ["screen", "shot"]
    page._enable_actions(False)                                  # the device is away
    page._ready = False
    item("Screenshot").trigger()
    assert done == ["screen", "shot"] and told[-1] == "No connected device is in front"


def test_saved_sessions_go_to_a_file_and_back_without_passwords(window, tmp_path):
    store, path = window.store, str(tmp_path / "sessions.json")
    store.save({"name": "Board", "type": "ssh", "host": "10.0.0.5", "port": 22, "user": "root", "pinned": True, "password": "never"})
    assert carry.write(store, path) == 1 and "never" not in Path(path).read_text(encoding="utf-8")
    assert carry.read(store, path)[0] in (0, 1)
    store.delete("Board")
    for name in store.names():
        store.delete(name)
    assert carry.read(store, path) == (1, []) and store.get("Board")["host"] == "10.0.0.5"
    Path(path).write_text(json.dumps({"sessions": [{"name": "Board", "type": "ssh", "host": "10.0.0.6"}, {"name": "x", "type": "what"}]}), encoding="utf-8")
    added, left = carry.read(store, path)
    assert added == 1 and len(left) == 1 and store.get("Board (2)")["host"] == "10.0.0.6" and store.get("Board")["host"] == "10.0.0.5"
    Path(path).write_text("no json", encoding="utf-8")
    with pytest.raises(ValueError):
        carry.read(store, path)


def test_nothing_the_old_tools_offer_is_missing(window, monkeypatch, qapp):  # noqa: F811
    page = window.open_device(SERIAL)
    wait(qapp, lambda: page._ready, "not connected")
    more, reboot = QMenu(), QMenu()
    page.fill_more(more)
    window.fill_page_menu(more, page)
    page._fill_reboot(reboot)
    buttons = [b.property("label") or b.text() or b.accessibleName() for b in page.findChildren(QAbstractButton)]
    offered = {"menu": words(window.menuBar()), "more": words(more), "reboot": words(reboot), "bar": [b.replace("▾", "").strip() for b in buttons],
               "log": [b.text() or b.toolTip() for b in window.log_panel.findChildren(QAbstractButton)]}
    missing, count = [], 0
    for line in (Path(__file__).parent / "old_offers.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        old, place, ours = (part.strip() for part in line.split(" | "))
        count += 1
        if ours.startswith("windows:"):
            if os.name != "nt":
                continue
            ours = ours[8:].strip()
        if place != "-" and not any(ours == text or (place in ("bar", "log") and ours in text) for text in offered[place]):
            missing.append(f"{old}: no {ours!r} in {place}")
    assert count > 60 and not missing, "\n".join(missing + [str(offered)])


def test_every_icon_asked_for_is_drawn():
    """An unknown name is drawn as nothing: the button looks empty."""
    import re

    from nikshbridge.adb.gui import icons, looks  # noqa: F401 - (puts its own glyphs in)
    root = Path(glyphs.__file__).parent
    unknown = set()
    for path in [*root.glob("*.py"), *(root.parent / "kinds").glob("*.py"), *(root.parent / "ssh" / "gui").glob("*.py"),
                 root.parent / "adb" / "gui" / "session.py", root.parent / "adb" / "gui" / "shell_page.py"]:
        text = path.read_text(encoding="utf-8")
        asked = re.findall(r'glyphs\.icon\("([\w-]+)"', text) + re.findall(r'(?:row_button|ActionButton)\(\s*"[^"]*",\s*"([\w-]+)"', text)
        unknown |= {f"{path.name}: {name}" for name in asked if name not in glyphs._GLYPHS}
    text = (root.parent / "adb" / "gui" / "actions.py").read_text(encoding="utf-8")
    unknown |= {f"actions.py: {name}" for name in re.findall(r'add\("([\w-]+)"', text) if icons.icon(name).pixmap(16, 16).toImage().allGray()
                and icons.icon(name).isNull()}
    assert not unknown


def test_the_prompt_of_a_device_is_coloured():
    from nikshbridge.adb.gui.shell_page import _PROMPT
    assert _PROMPT.match("127|vivo:/sdcard $ ls").groups() == ("127", "vivo", "/sdcard")
    assert _PROMPT.match("root@hu-2:/ # ").groups() == (None, "root@hu-2", "/")
    for text in ("http://x/ $ ", "error: no file", "12:30:01 up"):
        assert not _PROMPT.match(text)


# ---- what the audit of 15.12.2026 found missing ----
def test_an_open_session_can_be_edited_renamed_and_pinned(window, monkeypatch):
    from nikshbridge.gui import main_window
    window.store.save({"name": "Mine", "type": "adb", "serial": SERIAL})
    page, seen = window.open_device(SERIAL), []

    def answer(self):
        seen.append(self.result_session()["name"])
        self.name.setText("Bench 3")
        self.done(1)
        return 1
    monkeypatch.setattr(main_window.SessionDialog, "exec", answer)
    window._edit_named("Mine")
    assert seen == ["Mine"] and window.store.names() == ["Bench 3"]
    assert page.session["name"] == "Bench 3" and window.tabs.tabText(window.tabs.indexOf(page)) == "Bench 3"
    window.set_session_pinned("Bench 3", True)
    assert window.store.is_pinned("Bench 3")


def test_a_connected_device_and_an_open_session_can_be_saved(window):
    window.save_device(SERIAL, pinned=True)
    [name] = window.store.names()
    assert window.store.get(name)["serial"] == SERIAL and window.store.is_pinned(name) and not rows(window, "device")
    window.store.delete(name)
    window.refresh_sessions()
    page = window.open_device(SERIAL)
    assert page.session.get("unsaved")
    window.save_open_session(page)
    assert window.store.names() == [page.session["name"]] and not page.session.get("unsaved")


def test_a_device_saved_by_its_address_is_known_again():
    from nikshbridge.adb.gui.devices import address_of
    from nikshbridge.gui.main_window import _is_device, quick_connect_fields
    saved = {"type": "adb", "host": "192.168.1.50", "port": 41233, "serial": ""}
    assert _is_device(saved, "192.168.1.50:41233") and not _is_device(saved, "192.168.1.50:5555") and not _is_device(saved, "")
    assert _is_device({"type": "adb", "host": "10.0.0.5"}, "10.0.0.5:5555")
    assert not _is_device({"type": "adb", "serial": "A", "server_host": "lab-pc"}, "A") and not _is_device({"type": "ssh", "serial": "A"}, "A")
    assert address_of("192.168.1.50:41233") == ("192.168.1.50", 41233) and address_of(SERIAL) == ("", 0)
    assert quick_connect_fields("10.0.0.5", {"local", "adb"}) == {"prefer_type": "adb", "prefill_host": "10.0.0.5"}
    assert quick_connect_fields("10.0.0.5")["prefer_type"] == "ssh"


def test_a_pinned_row_opens_with_one_click_and_only_once(window, qapp):  # noqa: F811
    window.store.save({"name": "Mine", "type": "adb", "serial": SERIAL, "pinned": True})
    window.refresh_sessions()
    [row] = rows(window, "saved")
    window._sessions_panel._on_clicked(row)
    wait(qapp, window._all_sessions, "not opened")
    window._open_found("pinned", "Mine")                 # (the second half of a double-click)
    assert len(window._all_sessions()) == 1


def test_quick_connect_opens_the_connected_device_that_matches(window):
    window.quick.setText(SERIAL[:5])
    window._quick_enter()
    assert [s.session["serial"] for s in window._all_sessions()] == [SERIAL]


def test_the_keys_of_the_menus_work_in_the_work_area(window, qapp):  # noqa: F811
    from PySide6.QtTest import QTest
    window.activateWindow()
    window.toggle_work_area(True)
    assert window.in_work_area() and window._work_act in window.actions()
    QTest.keyClick(window, Qt.Key_F11)
    spin(qapp, seconds=0.2)
    assert not window.in_work_area()
    page = window.open_device(SERIAL)
    wait(qapp, page.term_page.at_prompt, "no prompt")
    page.term.setFocus()
    QTest.keyClick(page.term, Qt.Key_F11)                # the keyboard in a terminal
    spin(qapp, seconds=0.2)
    assert window.in_work_area()
    QTest.keyClick(page.term, Qt.Key_F11)
    spin(qapp, seconds=0.2)
    assert not window.in_work_area()


def test_a_file_of_adb_centrals_can_be_imported(window, tmp_path):
    path = tmp_path / "targets.json"
    path.write_text(json.dumps([{"name": "Phone", "type": "usb", "serial": "ABC"}, {"name": "Wi-Fi", "type": "network", "host": "10.0.0.7", "port": 5555},
                                {"name": "Lab", "type": "remote", "adb_host": "lab-pc", "adb_port": 5037, "serial": "XYZ"}]), encoding="utf-8")
    assert carry.read(window.store, str(path)) == (3, [])
    assert window.store.get("Lab")["server_host"] == "lab-pc" and window.store.get("Wi-Fi")["host"] == "10.0.0.7"


def test_a_device_that_answers_is_saved_by_itself_unless_switched_off(window, qapp):  # noqa: F811
    from nikshbridge.adb.gui import settings as adb_settings
    adb_settings.update({"auto_save_targets": True})
    try:
        page = window.open_device(SERIAL)
        wait(qapp, lambda: window.store.sessions, "not saved")
        assert window.store.sessions[0]["serial"] == SERIAL and not page.session.get("unsaved")
    finally:
        adb_settings.update({"auto_save_targets": False})


def test_a_server_that_does_not_start_is_tried_again(qapp, monkeypatch):  # noqa: F811
    from nikshbridge.adb.gui import devices
    tries = []
    monkeypatch.setattr(devices.DeviceWatch, "TRY_AGAIN_MS", 30)
    monkeypatch.setattr(devices, "_start_server", lambda fetch: tries.append(1) or (False, "nobody answers"))
    monkeypatch.setattr(devices._Tracker, "run", lambda self: None)
    watch, said = devices.DeviceWatch(fetch=False), []
    watch.server.connect(lambda state, words: said.append((state, words)))
    watch.start()
    wait(qapp, lambda: ("down", "nobody answers") in said, f"{said}")
    assert len(tries) == 1 + watch.START_TRIES
    watch.stop()


def test_stop_opens_a_fresh_shell_in_the_folder_when_ctrl_c_is_ignored(window, qapp, monkeypatch):  # noqa: F811
    page = window.open_device(SERIAL).term_page
    wait(qapp, page.at_prompt, "no prompt")
    monkeypatch.setattr(type(page), "STOPS_WITHIN_MS", 300)
    sent, send = [], page._send
    monkeypatch.setattr(page, "_send", lambda data: sent.append(data) or (send(data) if data != b"\x03" else None))      # (it never arrives)
    page._send(b"sleep 30\r")
    page._folder = "/data/my logs"                        # (the made-up shell has one prompt only)
    old = page.shell
    page.interrupt()
    wait(qapp, lambda: page.shell is not None and page.shell is not old and page.at_prompt(), "no fresh shell")
    wait(qapp, lambda: b"cd '/data/my logs'\r" in sent, f"{sent}")


def test_enter_copies_selected_text_in_a_devices_terminal(window, qapp, monkeypatch):  # noqa: F811
    from PySide6.QtTest import QTest
    term = window.open_device(SERIAL).term
    copied, sent = [], []
    monkeypatch.setattr(term, "copy_selection", lambda: copied.append(1))
    monkeypatch.setattr(term, "_send", sent.append)
    term._sel = ((0, 0), (0, 3))
    QTest.keyClick(term, Qt.Key_Return)
    assert copied and not sent and term._sel is None
    QTest.keyClick(term, Qt.Key_Return)
    assert sent == [b"\r"]


def test_the_log_shows_commands_on_request_and_can_be_silent(window):
    panel = window.log_panel
    assert panel._detect("$ adb devices")[1] == "DEBUG" and panel._detect("[ERROR] no")[1] == "ERROR"
    panel.append("$ adb shell getprop")
    assert "getprop" not in panel.view.toPlainText()
    panel.level_filter.setCurrentIndex(0)
    assert "getprop" in panel.view.toPlainText()
    window._log_dock.setVisible(True)
    panel.silent.setChecked(True)            # (ADB Central's Silent: no error cards while the log shows; the rest still shows)
    assert window._toasts.quiet_errors and not window._toasts.silent
    panel.silent.setChecked(False)
    assert not window._toasts.quiet_errors


def test_a_save_that_breaks_off_leaves_the_older_file(tmp_path):
    from nikshbridge.gui.wholefile import writing
    path = tmp_path / "log.txt"
    path.write_text("old", encoding="utf-8")
    with pytest.raises(RuntimeError), writing(str(path), "w", encoding="utf-8") as fh:
        fh.write("half")
        raise RuntimeError
    assert path.read_text(encoding="utf-8") == "old" and [p.name for p in tmp_path.iterdir()] == ["log.txt"]
    with writing(str(path), "w", encoding="utf-8") as fh:
        fh.write("new")
    assert path.read_text(encoding="utf-8") == "new"


def test_addresses_typed_before_are_offered_again(window):
    from nikshbridge.adb.gui import settings as adb_settings
    from nikshbridge.kinds.forms import AdbForm
    form = AdbForm()
    form.show()
    form.address.setText("192.168.1.77:5555")
    form.remember()
    again = AdbForm()
    assert adb_settings.get("recent_network_hosts")[0] == "192.168.1.77:5555" and again.address.completer().model().rowCount() >= 1
    for made in (form, again):
        made.close()
        made.deleteLater()


def test_a_console_finds_the_programs_adb_and_the_device(window, device, qapp):  # noqa: F811
    from nikshbridge import kinds
    env = kinds.console_environment({"for_device": {"serial": SERIAL, "server_host": "lab-pc", "server_port": 5040}})
    path = next(v for n, v in env.items() if n.upper() == "PATH")
    assert path.split(os.pathsep)[0] == os.path.dirname(device.path) and env["ANDROID_SERIAL"] == SERIAL
    assert env["ADB_SERVER_SOCKET"] == "tcp:lab-pc:5040" and "ANDROID_SERIAL" not in kinds.console_environment({})
    page = window.open_local_terminal(device={"serial": SERIAL})
    text = lambda: "".join(page.term.screen.row_text(i) for i in range(page.term.screen.total_rows))      # noqa: E731
    wait(qapp, lambda: text().strip(), "no console")
    page._on_keys(b"echo $env:ANDROID_SERIAL-is-it\r" if os.name == "nt" else b"echo $ANDROID_SERIAL-is-it\r")
    wait(qapp, lambda: f"{SERIAL}-is-it" in text(), text()[-400:])


def test_the_new_session_form_lists_the_devices_as_the_window_finds_them(gui):
    """The device watch hands Found rows (five fields since 19.12.: a phone on cable and Wi-Fi at once is one, with its other
    serials); the form took four and raised "too many values to unpack" - no device was offered (the user, 20.12.)."""
    from nikshbridge.adb.gui.devices import Found
    from nikshbridge.kinds.forms import AdbForm
    form = AdbForm()
    form.show_devices([Found("A1", "Phone", "device", "USB · Wi-Fi", ("192.168.1.5:5555",)), Found("B2", "Tablet", "unauthorized", "USB")])
    assert form.device.currentData() == ("device", "A1")
    texts = [form.device.itemText(i) for i in range(form.device.count())]
    assert "Phone · USB · Wi-Fi" in texts and "Tablet · unauthorized" in texts, texts
    form.deleteLater()


def test_the_new_session_form_shows_every_device_in_a_list_to_pick_from(gui):
    """The user, 20.12.: "lets say multiple devices are plugged in, then it needs to show like adbcentral of all the devices down
    and i can choose". As ADB Central's "Devices on this PC": each device a row with its state; a click picks it, a double click
    opens it; none, and the list says how to get one."""
    from nikshbridge.adb.gui.devices import Found
    from nikshbridge.kinds.forms import AdbForm
    form = AdbForm()
    form.show()
    form.show_devices([Found("A1", "Phone", "device", "USB"), Found("B2", "Tablet", "device", "Wi-Fi"),
                       Found("C3", "Head unit", "unauthorized", "USB")])
    rows = [form.devices.item(i).text() for i in range(form.devices.count())]
    assert form.devices.isVisibleTo(form) and len(rows) == 3, rows
    assert all(serial in row for serial, row in zip(("A1", "B2", "C3"), rows)) and "unauthorized" in rows[2], rows
    form.devices.setCurrentRow(1)
    assert form.device.currentData() == ("device", "B2")
    form.device.setCurrentIndex(0)
    assert form.devices.currentRow() == 0
    opened = []
    form.opened.connect(lambda: opened.append(True))
    form.devices.itemDoubleClicked.emit(form.devices.item(2))
    assert form.device.currentData() == ("device", "C3") and opened == [True]
    form.show_devices([])
    assert form.devices.count() == 1 and "C3" in form.devices.item(0).text() and "not connected" in form.devices.item(0).text()
    fresh = AdbForm()                       # (the one picked stays while it is away; with none picked the list says how)
    fresh.show_devices([])
    assert fresh.devices.count() == 1 and not fresh.devices.item(0).flags() & Qt.ItemIsSelectable
    assert "USB debugging" in fresh.devices.item(0).text()
    for made in (form, fresh):
        made.deleteLater()


def test_a_session_for_whichever_device_is_plugged_in_can_be_edited():
    from nikshbridge.kinds.forms import AdbForm
    form = AdbForm()
    form.load({"type": "adb", "serial": "", "host": ""})
    assert form.values()["serial"] == "" and form.values()["host"] == "" and not form.problem()
    form.show_devices([])
    assert form.device.currentData() == (form._ANY, "")
    fresh = AdbForm()
    fresh.show_devices([])
    assert fresh.device.currentData()[0] == fresh._ADDRESS
    fresh.show_devices([("A1", "Phone", "device", "USB")])
    assert fresh.device.currentData() == ("device", "A1")
    for made in (form, fresh):
        made.deleteLater()


def test_ctrl_1_to_4_bring_a_tab_forward_from_a_terminal(window, qapp):  # noqa: F811
    from PySide6.QtTest import QTest
    first, second = window.open_device(SERIAL), window.open_local_terminal()
    wait(qapp, first.term_page.at_prompt, "no prompt")
    window.activateWindow()
    assert window.tabs.currentWidget() is second
    second.term.setFocus()
    QTest.keyClick(second.term, Qt.Key_1, Qt.ControlModifier)
    spin(qapp, seconds=0.2)
    assert window.tabs.currentWidget() is first


def test_ctrl_shift_t_on_files_opens_another_files_page(window, qapp, monkeypatch):  # noqa: F811
    from PySide6.QtTest import QTest
    page, asked = window.open_device(SERIAL), []
    wait(qapp, lambda: page._ready, "not connected")
    monkeypatch.setattr(window, "new_session", lambda *a, **k: asked.append("new"))
    page.show_subtab("files")
    files = page._pages["files"].ensure_built()
    monkeypatch.setattr(files, "_request_new_tab", lambda *a: asked.append("files"))
    spin(qapp, seconds=0.5)
    window.activateWindow()
    files.setFocus()
    QTest.keyClick(files, Qt.Key_T, Qt.ControlModifier | Qt.ShiftModifier)
    QTest.keyClick(files, Qt.Key_T, Qt.ControlModifier | Qt.ShiftModifier)
    spin(qapp, seconds=0.2)
    print(asked, page.inner.count())
    assert "new" not in asked


def test_one_device_is_one_entry(window, tmp_path):
    window.store.save({"name": "Mine", "type": "adb", "serial": SERIAL})
    window.save_device(SERIAL, pinned=True)
    assert window.store.names() == ["Mine"] and window.store.is_pinned("Mine")
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"sessions": [{"name": "Other name", "type": "adb", "serial": SERIAL}, {"name": "Any", "type": "adb", "serial": ""}]}),
                    encoding="utf-8")
    assert carry.read(window.store, str(path)) == (1, []) and window.store.names() == ["Mine", "Any"]


def test_wireless_debugging_on_a_new_port(window, qapp, monkeypatch):  # noqa: F811
    from nikshbridge.adb.gui import devices
    window.store.save({"name": "Phone", "type": "adb", "host": "192.168.1.9", "port": 41000, "serial": ""})
    opened = []
    monkeypatch.setattr(window, "open_session_config", lambda s, *a: opened.append((s["name"], s["port"])))
    monkeypatch.setattr(window, "open_session_named", lambda name: opened.append((name, window.store.get(name)["port"])))
    window.device_actions().take_found({"service": "connect", "address": "192.168.1.9:42000", "host": "192.168.1.9", "port": 42000})
    assert opened == [("Phone", 42000)]
    page = type("Page", (), {"session": {"name": "Phone", "host": "192.168.1.9", "port": 42000}})()
    monkeypatch.setattr(devices, "discover", lambda: [{"service": "connect", "host": "192.168.1.9", "port": 43000}])
    with monkeypatch.context() as only_here:              # (the window's own way out asks for its sessions, too)
        only_here.setattr(window, "_all_sessions", lambda: [page])
        only_here.setattr(window, "_close_session_widget", lambda w: None)
        window.device_actions().look_for_new_port(page)
        wait(qapp, lambda: len(opened) == 2, "not looked for")
    assert opened[1] == ("Phone", 43000) and window.store.get("Phone")["port"] == 43000


def test_a_window_that_stopped_watching_devices_does_not_ask_to_install_adb(window, qapp, monkeypatch):  # noqa: F811
    """(CI, 21.12.) "Install adb and scrcpy now?" comes 500 ms after a window starts watching the devices. A test's window closed
    before that asked it in the next test, with no adb there any more, and Qt ended the whole run: the window, deleted later, was
    deleted inside its own question's event loop. Its install needs the watching anyway."""
    from PySide6.QtWidgets import QMessageBox
    from nikshbridge.adb import tools, toolsdl
    asked = []
    window.watch_devices(False)
    window.watch_devices(True)                    # (the question is due in 500 ms)
    window.watch_devices(False)                   # (and the watching stops before that, as the window closes)
    monkeypatch.setattr(tools, "adb_available", lambda *a, **k: False)
    monkeypatch.setattr(toolsdl, "auto_fetch_enabled", lambda: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    spin(qapp, seconds=1.0)
    assert asked == []


def test_the_devices_of_another_pc_can_be_chosen(qapp, monkeypatch):  # noqa: F811
    from nikshbridge.adb.gui import devices
    from nikshbridge.kinds.forms import AdbForm
    monkeypatch.setattr(devices, "there", lambda host, port: [("XYZ", "Head unit", "device", "USB")] if host == "lab-pc" else 1 / 0)
    form = AdbForm()
    form.show_devices([("MINE", "Phone", "device", "USB")])
    form.server.setText("lab-pc:5040")
    form.look_there()
    wait(qapp, lambda: form.device.currentData() == ("device", "XYZ"), "the other PC's device is not offered")
    form.show_devices([("MINE", "Phone", "device", "USB")])           # (this PC's list goes on changing)
    assert form.device.findText("Phone · USB") < 0
    assert (form.values()["serial"], form.values()["server_host"], form.values()["server_port"]) == ("XYZ", "lab-pc", 5040)
    form.server.setText("")                                           # this PC again
    form.look_there()
    form.show_devices([("MINE", "Phone", "device", "USB")])
    assert form.device.currentData() == ("device", "MINE") and form.device.findData(("device", "XYZ")) < 0
    form.server.setText("nobody")
    form.look_there()
    wait(qapp, lambda: "does not answer" in form.hint.text(), form.hint.text())
    form.end()
    form.deleteLater()


def test_stop_never_ends_what_was_started_after_it(window, qapp, monkeypatch):  # noqa: F811
    page = window.open_device(SERIAL).term_page
    wait(qapp, page.at_prompt, "no prompt")
    monkeypatch.setattr(type(page), "STOPS_WITHIN_MS", 300)
    page._folder = "/data"
    shell = page.shell
    page.interrupt()
    page._send(b"sleep 2")                    # (typed after Stop: the cursor is not at the prompt any more)
    spin(qapp, seconds=0.8)
    assert page.shell is shell


def test_a_devices_address_stays_when_another_device_shows_up():
    from nikshbridge.kinds.forms import AdbForm
    usb = [("USB1", "Phone", "device", "USB")]
    saved, pairing = AdbForm(), AdbForm()
    saved.load({"type": "adb", "serial": "", "host": "192.168.1.9", "port": 41000})
    saved.show_devices(usb)
    assert (saved.values()["serial"], saved.values()["host"], saved.values()["port"]) == ("", "192.168.1.9", 41000)
    pairing.ask_to_pair("192.168.1.9:37001")
    pairing.show_devices([])
    pairing.show_devices(usb)
    assert pairing.device.currentData()[0] == pairing._PAIR
    for made in (saved, pairing):
        made.deleteLater()


def test_enter_runs_the_line_after_copy_and_paste(window, qapp, monkeypatch):  # noqa: F811
    from PySide6.QtTest import QTest
    term = window.open_device(SERIAL).term
    sent = []
    monkeypatch.setattr(term, "_send", sent.append)
    term._sel = ((0, 0), (0, 3))
    term.copy_selection()                     # (the test's own clipboard: there is no real window)
    assert term._sel is None
    term._sel = ((0, 0), (0, 3))
    term.paste_text("ls")
    QTest.keyClick(term, Qt.Key_Return)
    assert sent[-1] == b"\r"


def test_each_old_port_is_tried_once(window, qapp, monkeypatch):  # noqa: F811
    from nikshbridge.adb.gui import devices
    opened = []
    page = type("Page", (), {"session": {"name": "x", "type": "adb", "host": "192.168.1.9", "port": 1}})()
    monkeypatch.setattr(devices, "discover", lambda: [{"service": "connect", "host": "192.168.1.9", "port": p} for p in (1, 2)])
    with monkeypatch.context() as here:
        here.setattr(window, "_all_sessions", lambda: [page])
        here.setattr(window, "_close_session_widget", lambda w: None)
        here.setattr(window, "open_session_config", lambda s: opened.append(s["port"]) or page.session.update(port=s["port"]))
        for _ in range(3):
            window.device_actions().look_for_new_port(page)
            spin(qapp, seconds=0.3)
    assert opened == [2]


def test_a_saved_device_added_again_keeps_its_pin_and_commands(window, monkeypatch):
    from PySide6.QtWidgets import QDialog, QMessageBox

    from nikshbridge.gui import main_window
    window.store.save({"name": "Car", "type": "adb", "serial": SERIAL, "quick_cmds": "df", "pinned": True, "first_page": "Remote"})
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    monkeypatch.setattr(main_window.SessionDialog, "exec", lambda dlg: dlg.done(QDialog.Accepted) or QDialog.Accepted)
    monkeypatch.setattr(main_window.SessionDialog, "result_session", lambda dlg: {
        "name": "Other", "type": "adb", "serial": SERIAL, "host": "", "quick_cmds": "", "pinned": False, "first_page": "Terminal"})
    window.new_session(connect=False)
    assert window.store.names() == ["Car"]
    assert {k: window.store.get("Car")[k] for k in ("quick_cmds", "pinned", "first_page")} == {"quick_cmds": "df", "pinned": True, "first_page": "Remote"}
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)


def test_an_ipv6_device_is_known_again():
    from nikshbridge.gui.main_window import _is_device
    assert _is_device({"type": "adb", "host": "fe80::1", "port": 5555}, "[fe80::1]:5555")


def test_the_windows_workers_are_kept_until_they_end(window, qapp):  # noqa: F811
    import threading

    from nikshbridge.gui import qtutil
    go_on, done = threading.Event(), []
    qtutil.run_job(window._jobs, lambda: go_on.wait(10), on_done=done.append)
    window.close()
    assert not qtutil.wait_parked(0.1)
    go_on.set()
    from conftest import parked_report
    assert qtutil.wait_parked(10) and not done, parked_report()


def test_a_quick_command_goes_to_a_prompt_only(window, qapp, monkeypatch):  # noqa: F811
    page = window.open_device(SERIAL).term_page
    wait(qapp, page.at_prompt, "no prompt")
    for line, there in (("vili:/ $ ", True), ("vili:/ # ", True), ("sqlite> ", False), ("> ", False), ("copied 45%", False)):
        monkeypatch.setattr(page, "_line_head", lambda line=line: line)
        assert page.at_prompt() is there, line


def test_stop_leaves_a_program_that_answered(window, qapp, monkeypatch):  # noqa: F811
    page = window.open_device(SERIAL).term_page
    wait(qapp, page.at_prompt, "no prompt")
    monkeypatch.setattr(type(page), "STOPS_WITHIN_MS", 400)
    page._folder, shell = "/data", page.shell
    page.interrupt()
    monkeypatch.setattr(page, "_line_head", lambda: "(gdb) ")
    spin(qapp, seconds=0.8)
    assert page.shell is shell


def test_what_is_typed_early_reaches_the_shell(window, qapp, monkeypatch):  # noqa: F811
    page = window.open_device(SERIAL).term_page
    wait(qapp, page.at_prompt, "no prompt")
    page.restart()
    assert page._opening is not None and page.shell is None
    page._send(b"echo early-bird\r")
    text = lambda: "".join(page.term.screen.row_text(i) for i in range(page.term.screen.total_rows))      # noqa: E731
    wait(qapp, lambda: "early-bird" in text(), text()[-300:])


def test_the_tab_takes_the_devices_own_name(window, qapp):  # noqa: F811
    page = window.open_device(SERIAL)
    page.session["name"] = SERIAL
    wait(qapp, lambda: page._details, "nothing known of the device")
    page._on_device_info(page.handler, dict(page._details))
    assert SERIAL not in window.tabs.tabText(window.tabs.indexOf(page))


def test_a_session_edited_onto_a_saved_device_is_refused(window, monkeypatch):
    from PySide6.QtWidgets import QDialog, QMessageBox

    from nikshbridge.gui import main_window
    window.store.save({"name": "Mine", "type": "adb", "serial": "A"})
    window.store.save({"name": "Other", "type": "adb", "serial": "B"})
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[-1]))
    monkeypatch.setattr(main_window.SessionDialog, "exec", lambda dlg: dlg.done(QDialog.Accepted) or QDialog.Accepted)
    monkeypatch.setattr(main_window.SessionDialog, "result_session", lambda dlg: {"name": "Other", "type": "adb", "serial": "A"})
    window.edit_session("Other")
    assert said and window.store.get("Other")["serial"] == "B"


def test_a_new_session_opens_also_when_it_cannot_be_saved(window, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from nikshbridge.gui import main_window
    opened = []
    monkeypatch.setattr(window, "_change_store", lambda *a, **k: False)
    monkeypatch.setattr(window, "open_session_config", lambda s, *a: opened.append(s))
    monkeypatch.setattr(main_window.SessionDialog, "exec", lambda dlg: dlg.done(QDialog.Accepted) or QDialog.Accepted)
    monkeypatch.setattr(main_window.SessionDialog, "opens", True, raising=False)
    monkeypatch.setattr(main_window.SessionDialog, "result_session", lambda dlg: {"name": "New", "type": "ssh", "host": "h"})
    window.new_session()
    assert opened and opened[0]["unsaved"] and opened[0]["name"] == "New"

"""The window itself: what only NikShBridge has."""

import os
import sys
import types

import pytest

from nikshbridge import kinds
from nikshbridge.gui import qtutil, settings
from nikshbridge.gui.main_window import MainWindow


@pytest.fixture
def window(gui):
    made = MainWindow()
    made.resize(1093, 614)
    made.show()
    yield made
    made.shut_down()
    made.deleteLater()


def test_quitting_asks_about_remote_editors_with_unsaved_changes(gui, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from nikshbridge.gui import main_window
    fake = types.SimpleNamespace(unsaved_editors=lambda: ["editor"])
    monkeypatch.setitem(sys.modules, "nikshbridge.gui.remote_edit", fake)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **_kw: asked.append(args[2]) or QMessageBox.No)
    assert main_window.unsaved_editor_count() == 1
    assert main_window.confirm_unsaved_editors(None) is False and "unsaved changes" in asked[0]
    fake.unsaved_editors = list
    assert main_window.confirm_unsaved_editors(None) is True


def test_a_kind_whose_part_is_off_is_offered_nowhere(gui):
    settings.save({"parts": ["adb"]})
    try:
        assert [k.key for k in kinds.shown()] == ["local", "adb"]
        window = MainWindow()
        assert list(window._home.tiles) == ["local", "adb"]
        window.shut_down()
        window.deleteLater()
    finally:
        settings.save({"parts": None})
    assert [k.key for k in kinds.shown()] == ["local", "adb", "ssh", "serial"]


def test_the_start_page_offers_each_kind_and_the_pinned_sessions(window, gui):
    assert list(window._home.tiles) == ["local", "adb", "ssh", "serial"]
    window.store.save({"name": "Head unit", "type": "adb", "serial": "ABC", "pinned": True})
    window.store.save({"name": "Build server", "type": "ssh", "host": "192.168.1.10"})
    window.refresh_sessions()
    assert [b.accessibleName() for b in window._home._pin_buttons] == ["Open Head unit"]


def test_the_menus_are_those_of_the_mock(window):
    menus = {a.text().replace("&", ""): [x.text() for x in qtutil.menu_of(a).actions() if x.text()] for a in window.menuBar().actions() if a.isVisible()}
    assert list(menus) == ["File", "View", "Session", "Tools", "Help"]        # (Device: with the ADB part, test_device_menu.py)
    assert "Settings…" in menus["Tools"] and "Switch Black / White" in menus["View"]


def test_new_offers_the_kinds_with_the_start_page(window):
    from nikshbridge.gui.localshell import available_shells
    shells = available_shells()                  # (in the Console's place)
    assert [row.source.text() for row in window._new_rows][:len(shells) + 3] == [*shells, "ADB…", "SSH…", "Serial…"]


@pytest.mark.parametrize("text, expected", [
    ("com5", {"prefer_type": "serial", "prefill_device": "COM5"}),
    ("root@192.168.1.42", {"prefer_type": "ssh", "prefill_user": "root", "prefill_host": "192.168.1.42"}),
    ("192.168.1.50:5555", {"prefer_type": "adb", "prefill_host": "192.168.1.50", "prefill_port": 5555}),
    ("target", {"prefer_type": "ssh", "prefill_host": "target"}),
    ("target:2222", {"prefer_type": "ssh", "prefill_host": "target", "prefill_port": 2222})])
def test_quick_connect_finds_the_kind(text, expected):
    from nikshbridge.gui.main_window import quick_connect_fields
    assert quick_connect_fields(text) == expected


def test_a_saved_console_session_starts_its_shell_in_its_folder(window, gui, tmp_path):
    window.store.save({"name": "Work", "type": "local", "shell": "", "folder": str(tmp_path)})
    window.refresh_sessions()
    page = window.open_session_named("Work")
    assert page.session_kind == "local" and page.shell.cwd == str(tmp_path)
    gui(lambda: "".join(page.term.screen.row_text(i) for i in range(page.term.screen.total_rows)).strip())
    # (not every shell's prompt names the folder. The folder's own name only, where the shell can: a whole path is longer than a
    # row, and a terminal made narrower after it came cuts its rows - GitHub's Mac: 122 columns, then 80, the name's start was cut)
    page._on_keys(b"pwd\r" if os.name == "nt" else b'echo "${PWD##*/}"\r')
    screen = lambda: "".join(page.term.screen.row_text(i) for i in range(page.term.screen.total_rows))  # noqa: E731
    assert gui(lambda: tmp_path.name in screen()), f"{tmp_path.name!r} not on the screen: {screen()!r}"


# ---- New session ----
def test_new_session_offers_the_kinds_and_shows_only_the_fields_of_the_one_chosen(window):
    from nikshbridge.gui.session_dialog import SessionDialog
    dialog = SessionDialog(window)
    assert dialog._offered == ["local", "adb", "ssh", "serial"]
    boxes = {"local": dialog.console_form, "adb": dialog.adb_form, "ssh": dialog.ssh_box, "serial": dialog.ser_box}
    for kind in boxes:
        dialog.rb[kind].setChecked(True)
        assert [k for k, box in boxes.items() if not box.isHidden()] == [kind]
    dialog.done(0)


def test_the_form_gives_back_what_was_saved(window):
    from nikshbridge.gui.session_dialog import SessionDialog
    for session in ({"name": "A", "type": "adb", "icon": "", "quick_cmds": "", "pinned": True, "serial": "", "host": "192.168.1.50", "port": 5556,
                     "server_host": "bench", "server_port": 5037, "first_page": "Remote"},
                    {"name": "B", "type": "adb", "icon": "", "quick_cmds": "", "pinned": False, "serial": "ABC", "host": "", "port": 5555,
                     "server_host": "", "server_port": 5037, "first_page": "Terminal"}):
        dialog = SessionDialog(window, existing=session)
        assert dialog.result_session() == session
        dialog.done(0)


def test_open_and_save_only(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from nikshbridge.gui.session_dialog import SessionDialog
    told = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: told.append(args[2]))
    dialog = SessionDialog(window)
    dialog.rb["adb"].setChecked(True)
    dialog.adb_form.device.setCurrentIndex(dialog.adb_form.device.count() - 2)
    dialog.save_only.click()
    assert told and dialog.result() == 0 and dialog.opens
    dialog.adb_form.address.setText("192.168.1.50")
    dialog.save_only.click()
    assert dialog.result() == 1 and not dialog.opens
    assert dialog.result_session()["name"] == "192.168.1.50"


def test_save_only_saves_and_opens_nothing(window, monkeypatch):
    from nikshbridge.gui import main_window

    class Dialog(main_window.SessionDialog):
        def exec(self):
            self.rb["ssh"].setChecked(True)
            self.host.setText("192.168.1.10")
            self._accept_saved_only()
            return self.result()
    monkeypatch.setattr(main_window, "SessionDialog", Dialog)
    window.new_session()
    assert window.store.exists("192.168.1.10") and window._all_sessions() == []


# ---- settings, parts ----
def test_settings_have_the_pages_of_the_mock_and_keep_everything(window):
    from nikshbridge.gui.settings_dialog import SettingsDialog
    dialog = SettingsDialog(window)
    assert [dialog.nav.item(i).text() for i in range(dialog.nav.count())] == ["Parts", "Look", "Terminal", "ADB", "SSH and Serial", "Startup", "About"]
    before = dict(settings.load())
    settings.save(dialog.result_settings())
    assert settings.load() == before
    dialog.parts["adb"].setChecked(False)
    assert dialog.result_settings()["parts"] == ["ssh"]
    dialog.done(0)


def test_the_first_start_asks_and_then_shows_the_start_page(window, gui):
    page = window.first_start()
    assert window._content.currentWidget() is page
    page.tiles["ssh"].click()
    assert window._content.currentWidget() is window._home and list(window._home.tiles) == ["local", "ssh", "serial"]
    assert {key: act.isVisible() for key, act in window._act_kinds.items()} == {"local": True, "adb": False, "ssh": True, "serial": True}
    settings.save({"parts": None})


def test_a_session_keeps_its_own_jump_password_only_when_it_differs(window, monkeypatch):
    """The shared jump password is not copied into each session: the copy would go stale."""
    import keyring
    vault = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, name: vault.get(name))
    monkeypatch.setattr(keyring, "set_password", lambda service, name, value: vault.__setitem__(name, value))
    monkeypatch.setattr(keyring, "delete_password", lambda service, name: vault.pop(name, None))
    from nikshbridge.gui import main_window
    from nikshbridge.gui.sessions import SessionStore
    settings.set_jump_password("shared-pw")
    settings.save({"jump_host": "j", "jump_user": ""})
    opened, current = [], {}
    monkeypatch.setattr(window, "open_session_config", lambda s, pw="", jpw="": opened.append((s["name"], jpw)))

    class Dialog(main_window.SessionDialog):
        def exec(self):
            return 1

        def result_session(self):
            return dict(current["session"])

        def jump_password_value(self):
            return current["entered"]
    monkeypatch.setattr(main_window, "SessionDialog", Dialog)
    for name, use_jump, entered, stored, used in (("plain", False, "shared-pw", None, ""), ("hop", True, "shared-pw", None, "shared-pw"),
                                                  ("own", True, "own-pw", "own-pw", "own-pw")):
        current.update(session={"name": name, "type": "ssh", "host": "h", "use_jump": use_jump, "jhost": "j"}, entered=entered)
        window.new_session()
        assert SessionStore.jump_password(name) == stored and opened[-1] == (name, used)
    settings.set_jump_password("")
    settings.save({"jump_host": ""})


def test_ctrl_tab_goes_round_the_tabs(window, gui):
    first, second = window.open_local_terminal(), window.open_local_terminal()
    assert window.tabs.currentWidget() is second
    window._step_tab(1)
    assert window.tabs.currentWidget() is first
    window._step_tab(-1)
    assert window.tabs.currentWidget() is second


def test_an_open_session_is_listed_once(window, tmp_path):
    window.store.save({"name": "Once", "type": "local", "folder": str(tmp_path)})
    window.open_session_named("Once")
    window.refresh_sessions()
    rows = window._sessions_panel.session_list
    assert [rows.item(i).text() for i in range(rows.count())].count("Once") == 1


def test_a_flood_is_shown_soon_and_never_holds_the_window(app):
    import time

    from nikshbridge.gui.vt100 import Vt100Terminal
    data, at, done = b"".join(b"12-14 07:00:00.000  1234  5678 I Tag: line number %d\r\n" % i for i in range(20000)), [0], []

    def pull(size=262144):
        piece = data[at[0]:at[0] + size]
        at[0] += len(piece)
        return piece
    terminal = Vt100Terminal(lambda _data: None)
    terminal.resize(1000, 620)
    terminal.show()
    for _ in range(50):                         # what earlier tests left to do is not its doing
        app.processEvents()
    terminal.set_source(pull)
    terminal.after_output(lambda: done.append(1))
    began, longest = time.monotonic(), 0
    while not done and time.monotonic() - began < 60:
        start = time.perf_counter()
        app.processEvents()
        longest = max(longest, time.perf_counter() - start)
    assert done and "19999" in "".join(terminal.screen.row_text(i) for i in range(terminal.screen.total_rows - 3, terminal.screen.total_rows))
    assert longest < 0.5                        # (a busy PC; alone it is under 50 ms)
    terminal.cleanup()
    terminal.deleteLater()


def test_the_adb_page_of_settings_saves_only_what_was_changed(window):
    from PySide6.QtWidgets import QCheckBox

    from nikshbridge.adb.gui import settings as adb_settings
    from nikshbridge.gui.settings_dialog import SettingsDialog
    dialog = SettingsDialog(window)
    page = dict(dialog._own_pages)["ADB"]
    box = next(b for b in page.findChildren(QCheckBox) if "third screen" in b.text())
    assert box.isChecked()
    box.setChecked(False)
    before = adb_settings.load()
    dialog.accept()
    after = adb_settings.load()
    assert {k for k in after if after[k] != before[k]} == {"lighter_screens"}
    adb_settings.set("lighter_screens", True)


def test_a_saved_device_that_is_not_there_stays_the_one_saved(window):
    from nikshbridge.gui.session_dialog import SessionDialog
    saved = {"name": "B", "type": "adb", "icon": "", "quick_cmds": "", "pinned": False, "serial": "HEADUNIT1", "host": "", "port": 5555, "server_host": "",
             "server_port": 5037, "first_page": "Terminal"}
    for devices in ([("MYPHONE", "Phone", "device", "USB")], [], [("HEADUNIT1", "Car", "device", "USB"), ("MYPHONE", "Phone", "device", "USB")], [("MYPHONE", "Phone", "device", "USB")]):
        dialog = SessionDialog(window, existing=saved)
        dialog.adb_form.show_devices(devices)
        assert dialog.adb_form.problem() == "" and dialog.result_session() == saved, devices
        dialog.done(0)


def test_an_ipv6_address_can_be_saved_again(window):
    from nikshbridge.gui.session_dialog import SessionDialog
    saved = {"name": "B", "type": "adb", "icon": "", "quick_cmds": "", "pinned": False, "serial": "", "host": "fe80::1", "port": 5556, "server_host": "fe80::2",
             "server_port": 5038, "first_page": "Terminal"}
    dialog = SessionDialog(window, existing=saved)
    assert dialog.adb_form.problem() == "" and dialog.result_session() == saved
    dialog.done(0)


def test_an_unsaved_console_does_not_hide_a_saved_session_of_its_name(window):
    page = window.open_local_terminal()
    window.store.save({"name": page.session["name"], "type": "local", "folder": ""})
    window.refresh_sessions()
    assert page.session["name"] in [i.text() for i in window._sessions_panel.saved_items()] and window._open_named(page.session["name"]) is None
    window.store.delete(page.session["name"])


def test_a_forms_device_watch_leaves_the_windows_in_charge(gui, monkeypatch):
    from nikshbridge.adb.gui import devices
    monkeypatch.setattr(devices.DeviceWatch, "_start_server", lambda self: None)
    main, form = devices.DeviceWatch(fetch=False), devices.DeviceWatch(fetch=False)
    main.start()
    form.start()
    form.stop()
    assert devices._running is main
    main.stop()
    assert devices._running is None


def test_the_shortcuts_icon_exists():
    import os

    from nikshbridge.ssh import cli
    assert os.path.isfile(cli._icon_path())


def test_the_whole_window_fits_the_screen_with_its_title_bar():
    from PySide6.QtCore import QRect

    from nikshbridge.gui.app import fit_on_screen

    class Window:
        """A window with a frame, on a screen of 1097 x 583 (Full HD at 175 %)."""
        bar, inner = 32, QRect(10, 42, 1200, 780)

        def screen(self):
            return type("Screen", (), {"availableGeometry": staticmethod(lambda: QRect(0, 0, 1097, 583))})

        def isMaximized(self):  # noqa: N802
            return False
        isFullScreen = isMaximized  # noqa: N815

        def geometry(self):
            return self.inner

        def frameGeometry(self):  # noqa: N802
            return self.inner.adjusted(-1, -self.bar, 1, 1)

        def resize(self, width, height):
            self.inner = QRect(self.inner.x(), self.inner.y(), width, height)

        def move(self, x, y):
            self.inner = QRect(x + 1, y + self.bar, self.inner.width(), self.inner.height())
    window = Window()
    fit_on_screen(window)
    assert QRect(0, 0, 1097, 583).contains(window.frameGeometry()) and window.inner.height() > 500


@pytest.mark.parametrize("look", ["dark", "light"])
def test_one_colour_marks_the_open_tab_its_page_and_its_row(window, gui, look, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QColor

    from nikshbridge.gui import theme
    from nikshbridge.gui.sessions_panel import ROLE_PAGE
    window.set_theme(look)
    first, second = window.open_local_terminal(), window.open_local_terminal()
    gui(lambda: window.session_list.count() >= 3)
    mark, shown = QColor(theme.THEMES[look]["mark"]), []
    for page in (first, second):
        window.tabs.setCurrentWidget(page)
        gui(lambda page=page: window._sessions_panel._front is page)
        picture = window.grab().toImage()
        ratio = picture.devicePixelRatio()

        def at(widget, x, y):
            spot = widget.mapTo(window, QPoint(x, y))
            return picture.pixelColor(int(spot.x() * ratio), int(spot.y() * ratio))
        bar, rows = window.tabs.tabBar(), window.session_list
        tabs = [at(bar, bar.tabRect(window.tabs.indexOf(p)).left() + 8, bar.height() - 4) == mark for p in (first, second)]
        listed = [rows.visualItemRect(rows.item(i)) for i in range(rows.count()) if rows.item(i).data(ROLE_PAGE) in (first, second)]
        shown.append((tabs, [at(rows.viewport(), r.right() - 3, r.top() + 2) == mark for r in listed]))
    assert shown == [([True, False], [True, False]), ([False, True], [False, True])]
    window.set_theme("dark")


def test_what_lies_on_the_mark_can_be_read():
    from nikshbridge.gui import theme
    for tokens in theme.THEMES.values():
        assert theme.contrast(tokens["text"], tokens["mark"]) >= 4.5 and theme.contrast(tokens["dim"], tokens["mark"]) >= 4.5
        assert theme.contrast(tokens["mark"], tokens["panel"]) >= 1.4 and theme.contrast(tokens["mark"], tokens["raised"]) >= 1.4

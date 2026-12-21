"""An ADB session as the window uses it, with a made-up device (fakedevice.py) and a made-up scrcpy: nothing reaches an adb of this PC."""

import os
import sys
import threading
import time

import pytest

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "adbcentral", "tests"))

from fakedevice import SERIAL, FakeDevice  # noqa: E402

pytest.importorskip("PySide6")
import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent, Qt, QThread  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: E402

from nikshbridge.gui import glyphs, page_bar, qtutil, split_view, theme  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.stylesheet("dark"))
    yield app


def spin(app, until=None, seconds=20.0):
    """Run the event loop until *until()* (or for *seconds*); whether it came true."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def wait(app, until, what, seconds=20.0):
    assert spin(app, until, seconds), what


@pytest.fixture
def device(tmp_path, monkeypatch):
    if os.name == "nt":                  # (a test runner's console may ignore Ctrl+C, and what it starts inherits that)
        import ctypes
        ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(None, False)
    from nikshbridge.adb import tools
    monkeypatch.setattr(tools, "_winget_package_roots", lambda: [])
    tools._reset_server_state()
    made = FakeDevice(tmp_path / "device", monkeypatch)
    yield made
    made.close()
    tools._reset_server_state()


class Tab:
    """An open session with what it said."""

    def __init__(self, app, session, show=True):
        from nikshbridge.adb.gui.session import AdbSession
        self.app = app
        self.page = AdbSession(session)
        self.links, self.fails, self.lines, self.toasts = [], [], [], []
        self.page.connected.connect(lambda ok, text: self.links.append((ok, text)))
        self.page.failed.connect(self.fails.append)
        self.page.log.connect(self.lines.append)
        self.page.notify.connect(lambda text, kind: self.toasts.append((kind, text)))
        self.page.resize(1280, 800)
        if show:
            self.page.show()

    def text(self):
        return "\n".join(line.rstrip() for line in self.page.term.screen.display).strip()

    def all_text(self):
        screen = self.page.term.screen
        return "\n".join(screen.row_text(i).rstrip() for i in range(len(screen.history.top) + screen.lines))

    def ready(self):
        wait(self.app, self.page.term_page.at_prompt, f"no prompt: {self.text()!r} {self.lines}")
        return self

    def type(self, text):
        self.page.term._send(text.encode("utf-8"))

    def says(self, text, seconds=20.0):
        wait(self.app, lambda: text in self.all_text(), f"{text!r} is not in {self.all_text()!r}", seconds)

    def open(self, key):
        self.page.show_subtab(key)
        self.app.processEvents()
        return self.page._built_page(key)

    def close(self):
        self.page.close_session()
        self.page.setParent(None)
        self.page.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def opened(qapp, device):
    tabs = []

    def make(session=None, **more):
        tab = Tab(qapp, dict(session or {"name": "Bench phone", "type": "adb", "serial": SERIAL}), **more)
        tabs.append(tab)
        return tab
    yield make
    for tab in tabs:
        if shiboken6.isValid(tab.page) and not tab.page._session_closed:
            tab.close()
    qtutil.wait_for_teardowns(10)
    qtutil.wait_parked(10)
    from nikshbridge.adb.gui import qtutil as adb_qtutil
    adb_qtutil.wait_parked(10)
    spin(qapp, seconds=0.1)


# ---- connecting ----
def test_the_engine_keeps_its_files_in_nikshbridges_folder():
    from nikshbridge import paths
    from nikshbridge.adb import config, tools
    assert config.user_path("tools") == paths.state_path("tools")
    assert tools.managed_tools_dir().startswith(paths.state_dir())


def test_it_connects_and_has_what_the_window_asks_for(qapp, opened, device, monkeypatch):
    # The tab is built without waiting on the device: no adb client is started on the window's thread while it is built. (It was
    # "built in under 3 s": on a busy PC, 21.12. at 100 % load, 1.2.1's own code took 7 and 12 s - a time says nothing there.)
    import threading
    from nikshbridge.adb import adbproc
    on_the_window, started = [], adbproc.popen

    def watched(cmd, **kwargs):
        if threading.current_thread() is threading.main_thread():
            on_the_window.append(" ".join(map(str, cmd))[:120])
        return started(cmd, **kwargs)
    monkeypatch.setattr(adbproc, "popen", watched)
    tab = opened()
    monkeypatch.setattr(adbproc, "popen", started)
    assert split_view.page_names(tab.page) == ["Terminal", "Logcat", "Files", "Remote", "Apps", "Phone"]
    assert not split_view.ready(tab.page, "Files")       # (nothing in it yet)
    tab.ready()
    assert tab.links == [(True, "Bench phone: connected")] and not tab.fails
    assert tab.page.handler.serial == SERIAL and tab.page.session_kind == "adb"
    assert split_view.ready(tab.page, "Files")
    wait(qapp, lambda: "Phone One" in tab.page.status.text(), tab.page.status.text())
    assert "Android 14" in tab.page.status.text()
    assert [b.text() for b in tab.page.page_bar._offered()] == ["Screen", "Split", "Reboot", "More"]
    assert glyphs.KINDS["adb"] and page_bar.page_look("Remote")[0] == "remote"
    assert on_the_window == [], on_the_window
    assert all(c["all"][:2] == ["-s", SERIAL] for c in device.shells())


def test_a_network_device_is_connected_by_its_address(qapp, opened, device):
    from nikshbridge.adb.targets import target_of
    assert target_of({"name": "x", "type": "adb", "serial": "10.0.0.5:5555"})["type"] == "network"
    assert target_of({"name": "x", "type": "adb", "serial": "A", "server_host": "lab"}) == {
        "name": "x", "type": "remote", "adb_host": "lab", "adb_port": 5037, "serial": "A"}
    opened({"name": "Head unit", "type": "adb", "host": "127.0.0.1", "port": 5556})
    wait(qapp, lambda: device.calls("connect"), "adb connect was not called")
    assert device.calls("connect")[0]["args"] == ["connect", "127.0.0.1:5556"]


def test_a_device_that_cannot_be_used_says_so_and_shift_r_tries_again(qapp, opened, device, monkeypatch):
    from nikshbridge.adb.gui import device as logic
    real = logic.config_from_session

    limit = [1]                              # (1 s for the try that is meant to fail; the one after Shift+R gets the ordinary time)

    def quick(session):
        config = real(session)
        if limit[0]:
            config.connect_timeout = limit[0]
        return config
    monkeypatch.setattr(logic, "config_from_session", quick)
    device.play(state="unauthorized")
    tab = opened()
    wait(qapp, lambda: tab.fails, "no failure")
    assert "waiting for FAKE0123" in tab.fails[0]
    tab.says("not connected")
    assert tab.page.term.reconnect_armed
    assert tab.page.page_bar.reconnect_button in tab.page.page_bar._offered()
    device.play(state="device", slow_s=1.5)    # (adb as slow as on a busy PC: the complete run of 19.12. failed here)
    limit[0] = None
    tab.page.term.on_reconnect()
    tab.ready()
    assert tab.links[-1][0] is True
    assert tab.page.page_bar.reconnect_button not in tab.page.page_bar._offered()


def test_a_saved_session_opens_on_its_page_with_its_commands(qapp, opened, device):
    tab = opened({"name": "Bench phone", "type": "adb", "serial": SERIAL, "host": "", "port": 5555, "server_host": "",
                  "server_port": 5037, "first_page": "Remote", "icon": "", "quick_cmds": "top -n 1, df -h", "pinned": False})
    assert tab.page.inner.tabText(tab.page.inner.currentIndex()) == "Remote"
    wait(qapp, lambda: tab.links, "not connected")
    spin(qapp, seconds=0.5)
    assert not device.shells()                   # (a terminal never shown opens no shell)
    assert [c["command"] for c in tab.page.term_page.quick_row._commands][:2] == ["top -n 1", "df -h"]
    tab.page.show_subtab("shell")
    tab.ready()


# ---- the terminal ----
def test_the_terminal_opens_with_the_welcome_block(qapp, opened):
    """As an SSH, serial or local terminal does (and ADB Central's did): NikShBridge's name and version, the session's kind,
    the device, its Android, its serial - before the device's own prompt. The user, 20.12.: "no welcome text"."""
    from nikshbridge import __version__
    tab = opened().ready()
    text = tab.all_text()
    for word in (f"NikShBridge {__version__}", "ADB session", "Acme Phone One", "Android 14", SERIAL):
        assert word in text, (word, text)
    assert text.index("ADB session") < text.index("$"), "the welcome block came after the prompt"


def test_the_welcome_block_is_on_the_screen_not_above_it(qapp, opened):
    """The user, 20.12., on the phone: "welcome text shown but automatically it scrolled to the last so they stayed hidden". A Windows
    console wipes the screen when it starts: the block written before went into the scrollback. It is on the screen, above the
    prompt, with nothing to scroll."""
    tab = opened().ready()
    shown = tab.text()
    assert "ADB session" in shown and "Acme Phone One" in shown, shown
    assert shown.index("ADB session") < shown.index("$")
    assert tab.page.term._view_offset == 0


def test_the_terminal_is_a_console_of_its_size(qapp, opened):
    tab = opened().ready()
    spin(qapp, seconds=0.5)
    tab.type("echo one two\r")
    tab.says("\none two")
    tab.type("size\r")
    tab.says(f"[{tab.page.term.cols}x{tab.page.term.rows}]")
    before = (tab.page.term.cols, tab.page.term.rows)
    tab.page.resize(900, 560)
    wait(qapp, lambda: (tab.page.term.cols, tab.page.term.rows) != before, "the terminal kept its size")
    spin(qapp, seconds=0.5)
    tab.type("size\r")
    tab.says(f"[{tab.page.term.cols}x{tab.page.term.rows}]")
    tab.type("colour\r")
    tab.says("green plain")


def test_ctrl_c_ends_the_command_and_the_shell_stays(qapp, opened, device):
    tab = opened().ready()
    tab.type("sleep 60\r")
    wait(qapp, lambda: not tab.page.term_page.at_prompt(), "the command did not start")
    spin(qapp, seconds=0.5)
    tab.page.term_page.btn_stop.click()
    tab.says("stopped")
    tab.ready()
    assert len(device.shells()) == 1


def test_exit_ends_the_shell_and_shift_r_opens_it_again(qapp, opened, device):
    tab = opened().ready()
    tab.type("exit 3\r")
    tab.says("Shift+R reconnects")
    assert "exit status 3" in tab.all_text()
    spin(qapp, seconds=0.5)
    assert len(device.shells()) == 1 and tab.links == [(True, "Bench phone: connected")]     # (the device is still there)
    tab.page.term.on_reconnect()
    tab.ready()
    assert len(device.shells()) == 2


def test_a_shell_that_drops_comes_back_by_itself(qapp, opened, device):
    tab = opened().ready()
    tab.type("drop\r")
    wait(qapp, lambda: len(device.shells()) == 2, f"no second shell: {tab.lines}")
    tab.ready()


def test_quick_commands_run_at_the_prompt_only(qapp, opened, device):
    tab = opened()
    page = tab.page.term_page
    assert page.run_quick_command("echo early") is False
    tab.ready()
    assert page.quick_row.isVisible()
    assert page.run_quick_command("echo quick") is True
    tab.says("\nquick")
    tab.ready()
    tab.type("sleep 60\r")
    wait(qapp, lambda: not page.at_prompt(), "the command did not start")
    assert page.run_quick_command("echo late") is False
    assert "late" not in tab.all_text()


def test_a_flood_leaves_the_window_free(qapp, opened):
    tab = opened().ready()
    tab.type("flood 5000\r")
    worst, last = 0.0, time.monotonic()
    while "line 4999" not in tab.all_text() and time.monotonic() - last < 30:
        began = time.monotonic()
        qapp.processEvents()
        worst = max(worst, time.monotonic() - began)
        time.sleep(0.002)
    tab.says("line 4999")
    assert worst < 0.5


def test_a_second_terminal_is_a_page_of_its_own(qapp, opened, device):
    tab = opened().ready()
    second = tab.page.add_terminal_page()
    assert split_view.page_names(tab.page)[:2] == ["Terminal", "Terminal 2"]
    wait(qapp, second.at_prompt, "no prompt in the second terminal")
    assert tab.page.term_page.at_prompt() and len(device.shells()) == 2
    assert tab.page.close_terminal_page(second) and not tab.page.close_terminal_page(tab.page.term_page)
    assert split_view.page_names(tab.page)[:2] == ["Terminal", "Logcat"]
    assert tab.page.term_page.at_prompt()


def test_the_terminals_row_has_latest_copy_and_restart_adb(qapp, opened, device, monkeypatch):
    """ADB Central's row over a device's terminal had Follow output, Copy and Restart ADB (the audit of 20.12.). Since 1.3.0 "↓ Latest"
    is in Follow output's place (a bench test, 21.12.: "Logs shud always go to latest or have latest button enabled or disabled";
    one control, as in ADB Central 1.8.0): at the end the view follows its output; scrolled back it stays where it is while a
    command runs, to read back, and Latest says so, counts what came, and brings it back. Copy: the selection. Restart ADB: what
    More › Restart the adb server does."""
    from PySide6.QtWidgets import QPushButton

    from nikshbridge.adb.gui import devices
    tab = opened().ready()
    page, term = tab.page.term_page, tab.page.term
    buttons = {b.property("label"): b for b in page.toolbar.findChildren(QPushButton)}
    assert {"Copy", "Restart ADB"} <= set(buttons) and "Follow output" not in buttons, list(buttons)
    latest = page.btn_latest
    top_line = lambda: term.screen.row_text(len(term.screen.history.top) - term._view_offset).rstrip()      # noqa: E731
    assert latest.text() == "↓ Latest" and not latest.isEnabled()     # (a terminal follows its output from the start)
    tab.type("flood 300\r")
    tab.says("line 299")
    term._scroll_lines(20)                                      # read back: what comes does not move the view
    assert latest.isEnabled()
    shown = top_line()
    tab.type("flood 100\r")
    # (the next command once this one is done: typed ahead, a pty echoes it at once, and on Linux and the Mac its answer came
    #  right after the next prompt, "fake:/ $ read-back" - CI 21.12., the device had read and answered everything)
    wait(qapp, lambda: tab.all_text().count("line 99\n") >= 2 and page.at_prompt(), "flood 100 did not end")
    tab.type("echo read-back\r")
    try:
        tab.says("\nread-back")
    except AssertionError:
        # (CI's Linux and Mac, 21.12., not every time: nothing after the prompt - not even the echo of what was typed. Which side
        #  it is: what the device read, what still waits to be sent, and the session's log)
        writer = page.writer
        raise AssertionError(f"device read {device.lines()[-6:]!r}; pending {page._pending!r}; writer "
                             f"{type(writer).__name__ if writer else None} alive "
                             f"{getattr(getattr(writer, '_thread', None), 'is_alive', lambda: '?')()}; shell "
                             f"{page.shell is not None and page.shell.wait(0)!r}; log {tab.lines[-8:]!r}; "
                             f"screen end {tab.all_text()[-120:]!r}") from None
    assert term._view_offset >= 100 and top_line() == shown, (term._view_offset, top_line(), shown)
    assert latest.text().startswith("↓ Latest (+"), latest.text()      # (the lines that came meanwhile)
    latest.click()                                              # at the end at once, following again
    assert term._following and term._view_offset == 0 and not latest.isEnabled() and latest.text() == "↓ Latest"
    term._scroll_lines(5)                                       # read back with the wheel: it does not follow now, and says so
    assert latest.isEnabled()
    term.scroll_to_bottom()
    assert not latest.isEnabled()

    monkeypatch.setattr(term, "selected_text", lambda: "picked out")
    buttons["Copy"].click()
    assert QApplication.clipboard().text() == "picked out"

    asked = []
    with monkeypatch.context() as here:
        here.setattr(devices, "watch", lambda: type("Watch", (), {"restart_server": lambda self: asked.append("restart")})())
        buttons["Restart ADB"].click()
    assert asked == ["restart"]


def test_follow_output_off_in_a_flood_counts_the_lines_not_drawn_yet(qapp):
    """(The row's Follow output, the helper's check, on a bare terminal: it fed lines into a live device's terminal, which
    failed on CI's Mac only.) In a flood the pump draws every third tick only: turning Follow output off counts what was fed
    and not drawn yet first, or the view was moved back by those lines as well at the next refresh."""
    from nikshbridge.gui.vt100 import Vt100Terminal
    term = Vt100Terminal(send_fn=lambda data: None, cols=80, rows=24)
    try:
        term.feed(b"".join(b"line %d\r\n" % i for i in range(300)))
        term._feed(b"".join(b"not drawn yet %d\r\n" % i for i in range(60)))      # (fed, not drawn)
        term.follow_output(False)
        top = len(term.screen.history.top) - term._view_offset
        shown = term.screen.row_text(top).rstrip()
        term.feed(b"".join(b"later %d\r\n" % i for i in range(100)))
        assert term.screen.row_text(len(term.screen.history.top) - term._view_offset).rstrip() == shown
        assert shown.startswith("not drawn yet"), shown
    finally:
        term.deleteLater()


# ---- the pages ----
def test_logs_files_and_apps(qapp, opened, device):
    tab = opened().ready()
    assert not any(tab.page._pages[k].page for k in ("logcat", "files", "apps", "phone"))    # (built when they are shown)
    logs = tab.open("logcat")
    logs.btn_start.click()
    wait(qapp, lambda: "message 3" in logs.view.toPlainText(), logs.view.toPlainText())
    files = tab.open("files")

    def names():
        table = files.remote_table
        return [table.item(i, 0).text() for i in range(table.rowCount()) if table.item(i, 0)]
    wait(qapp, lambda: "note.txt" in names(), names)
    assert files.remote_cwd == "/sdcard"
    apps = tab.open("apps")
    wait(qapp, lambda: any("pm list packages" in " ".join(c["args"]) for c in device.calls("shell")), "the packages were not read")
    assert apps is not None
    assert "message 3" in logs.view.toPlainText()


def test_more_files_pages(qapp, opened):
    tab = opened().ready()
    first = tab.open("files")
    second = tab.page.add_files_tab()
    assert second is not first and split_view.page_names(tab.page)[2:4] == ["Files", "Files 2"]
    assert tab.page.inner.currentWidget().page is second
    assert [b.text() for b in tab.page.page_bar.buttons()][2:4] == ["Files", "Files 2"]
    assert not tab.page.close_files_tab(first) and tab.page.close_files_tab(second)
    assert split_view.page_names(tab.page)[2:4] == ["Files", "Remote"]


def test_a_head_unit_has_displays_and_no_phone_page(qapp, opened, device):
    device.play(automotive=True, displays='Display id 0: DisplayInfo{"Center", displayId 0, real 1920 x 720, state ON}\n'
                                          'Display id 2: DisplayInfo{"Cluster", displayId 2, real 1280 x 480, state ON}\n')
    tab = opened().ready()
    wait(qapp, lambda: "Displays" in split_view.page_names(tab.page), split_view.page_names(tab.page))
    wait(qapp, lambda: "Phone" not in split_view.page_names(tab.page), split_view.page_names(tab.page))
    assert len(tab.page.display_wall._tiles) == 2
    tab.page.show_subtab("phone")
    assert split_view.page_names(tab.page)[-3:] == ["Apps", "Phone", "Displays"]
    assert tab.page.inner.tabText(tab.page.inner.currentIndex()) == "Phone"


# ---- the screen ----
@pytest.fixture
def scrcpy(tmp_path, monkeypatch):
    from fakescrcpy import FakeScrcpy
    made = FakeScrcpy(tmp_path / "scrcpy", monkeypatch)
    monkeypatch.setenv("NIKSHBRIDGE_SCRCPY", made.path)
    from nikshbridge.adb import tools
    tools.clear_tools_cache()
    return made


def test_the_screen_starts_with_scrcpys_own_defaults_and_stops(qapp, opened, device, scrcpy):
    from fakeadb import gone
    tab = opened().ready()
    tab.page.mirror(embed=False)
    assert tab.page.inner.tabText(tab.page.inner.currentIndex()) == "Remote"
    wait(qapp, scrcpy.calls, f"scrcpy was not started: {tab.lines}")
    call = scrcpy.calls()[0]
    given = [a.split("=")[0] for a in call["args"]]
    assert "--serial" in given or "-s" in given
    for option in ("--render-driver", "--video-bit-rate", "-b", "--max-size", "-m", "--max-fps", "--video-codec", "--video-encoder"):
        assert option not in given, call["args"]
    wait(qapp, tab.page.mirror_tab.is_active, "the screen is not active")
    tab.page.mirror_tab.stop()
    wait(qapp, lambda: gone(call["pid"], 0.0), "scrcpy still runs")


def test_closing_the_session_ends_its_screen(qapp, opened, device, scrcpy):
    from fakeadb import gone
    tab = opened().ready()
    tab.page.mirror(embed=False)
    wait(qapp, scrcpy.calls, f"scrcpy was not started: {tab.lines}")
    pid = scrcpy.calls()[0]["pid"]
    wait(qapp, tab.page.mirror_tab.is_active, "the screen is not active")
    tab.close()
    wait(qapp, lambda: gone(pid, 0.0), "scrcpy still runs")


# ---- the device goes and comes ----
def test_reboot_and_back(qapp, opened, device, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    tab = opened().ready()
    logs = tab.open("logcat")
    logs.btn_start.click()
    wait(qapp, lambda: "message 3" in logs.view.toPlainText(), "no log")
    tab.page.reboot(None)
    tab.says("the device restarts")
    assert not tab.page.page_bar.reboot_button.isEnabled()
    wait(qapp, lambda: [ok for ok, _ in tab.links] == [True, False, True], f"{tab.links} {tab.lines}", 40)
    tab.page.show_subtab("shell")
    tab.ready()
    assert len(device.shells()) == 2 and len(device.calls("reboot")) == 1
    assert tab.page.page_bar.reboot_button.isEnabled()
    wait(qapp, lambda: len(device.calls("logcat")) == 2, "the log did not go on")


def test_unplugged_it_waits_and_comes_back(qapp, opened, device):
    tab = opened().ready()
    device.unplug()
    tab.says("connection lost")
    assert tab.links[-1][0] is False
    assert not tab.page.page_bar.reboot_button.isEnabled()
    device.plug()
    wait(qapp, lambda: tab.links[-1][0] is True, tab.lines, 40)
    tab.ready()


def test_adb_root_holds_the_terminal_and_brings_it_back(qapp, opened, device):
    tab = opened().ready()
    tab.page._adbd_action("root", lambda h: "restarting adbd as root")
    tab.says("adb root — adbd restarting")
    wait(qapp, lambda: len(device.shells()) == 2, tab.lines)
    tab.ready()


# ---- closing ----
def _own_threads():
    """NikShBridge's threads a session may leave; not the look-up of this PC's own name, which on a Mac may never end and is
    left to it on purpose (adb.scrcpy._own_name_addresses: a daemon, never waited for again)."""
    return {t for t in threading.enumerate() if t.name.startswith(("adb-shell", "conpty", "nikshbridge", "term-writer"))
            and t.name != "nikshbridge-own-name"}


def test_closing_leaves_no_program_and_no_thread(qapp, opened, device):
    tab = opened().ready()
    for key in ("logcat", "files", "controls", "apps", "phone"):
        tab.open(key)
        spin(qapp, seconds=0.2)
    tab.page.logcat.btn_start.click()
    wait(qapp, lambda: device.calls("logcat"), "no log")
    began = time.monotonic()
    tab.page.close_session()
    assert time.monotonic() - began < 0.5        # (the window does not wait)
    tab.close()
    qtutil.wait_for_teardowns(10)
    wait(qapp, lambda: not device.left_running(), f"still running: {device.left_running()}")
    wait(qapp, lambda: not {t for t in _own_threads() if "scrollback" not in t.name and "watch" not in t.name},
         f"threads left: {_own_threads()}")


def test_closed_while_it_connects(qapp, opened, device):
    device.unplug()
    tab = opened()
    wait(qapp, lambda: device.calls("wait-for-device") or device.calls("devices"), "it did not start connecting")
    tab.close()
    wait(qapp, lambda: not device.left_running(), "adb still waits")


def test_open_and_close_twenty_times(qapp, opened, device):
    counts = []
    for number in range(20):
        tab = opened()
        if number % 3:
            tab.ready()
        tab.close()
        spin(qapp, seconds=0.05)
        counts.append(len(threading.enumerate()))
    qtutil.wait_for_teardowns(15)
    if not spin(qapp, lambda: not device.left_running()):
        left = device.left_running()
        calls = [c for c in device.calls() if c["pid"] in left or c["ppid"] in left]
        # (numbers count with their start time: Windows gave a launcher's number to another process at once - CI 20.12.)
        raise AssertionError(f"still running: {left}; launchers: {[c['ppid'] for c in calls if c['ppid'] in left]}, "
                             f"stand-ins: {[c['pid'] for c in calls if c['pid'] in left]}; calls: {calls}")
    qtutil.wait_parked(10)
    wait(qapp, lambda: len([t for t in _own_threads() if "scrollback" not in t.name and "watch" not in t.name]) == 0, f"{_own_threads()}")
    from nikshbridge.adb.gui import devices
    assert not [s for s in devices._sessions if not s._session_closed]


# ---- in the window ----
def test_the_pages_take_the_windows_theme(qapp, opened, monkeypatch):
    from nikshbridge.adb.gui import theme as pages
    from nikshbridge.gui import settings
    tab = opened().ready()
    tab.open("apps")
    holder = tab.page._pages["apps"]
    assert pages.THEMES["dark"]["panel"] in holder.styleSheet()
    try:
        settings.save({"theme": "light"})
        qapp.setStyleSheet(theme.stylesheet("light"))
        wait(qapp, lambda: pages.THEMES["light"]["panel"] in holder.styleSheet(), "the page kept the black look")
        assert pages.current_name() == "light"
    finally:
        settings.save({"theme": "dark"})
        qapp.setStyleSheet(theme.stylesheet("dark"))


def test_both_looks_have_the_same_colours():
    from nikshbridge.adb.gui import theme as pages
    same = {"win": "win", "panel": "panel", "raised": "raised", "input": "input", "button": "button", "button_hover": "hover",
            "border": "border", "frame": "frame", "text": "text", "dim": "dim", "placeholder": "placeholder", "accent": "accent",
            "accent_text": "accent_text", "section_text": "section", "danger": "danger", "danger_text": "danger_text",
            "ok_text": "ok", "warn_text": "warn"}
    for name in ("dark", "light"):
        assert {k: pages.THEMES[name][k] for k in same} == {k: theme.THEMES[name][v] for k, v in same.items()}


def test_one_text_size_for_the_terminal_and_the_logs(qapp, opened):
    from nikshbridge.gui import settings, vt100
    tab = opened().ready()
    logs = tab.open("logcat")
    size = settings.term_font_size()
    tab.page.term_page._zoom(1)
    assert logs.view.font().pointSize() == tab.page.term._font_size == size + 1
    logs.view._bump(-1)
    assert tab.page.term._font_size == size
    vt100._pump()._store_size()
    assert settings.term_font_size() == size


def test_adbs_settings_are_in_the_programs_file(qapp):
    from nikshbridge.adb.gui import settings as adb
    from nikshbridge.gui import settings
    assert adb.settings_file() == settings._FILE
    adb.set("apps_view", "columns")
    assert settings.get("apps_view") == "columns" and adb.get("apps_view") == "columns"
    adb.set("apps_view", "list")
    assert adb.get("term_font") == settings.get("term_font") and adb.get("theme") == theme.current_name()
    assert adb.get("terminal_quick_commands")[0]["command"] == "getprop"


def test_in_the_window_split_and_pinned(qapp, opened, device, monkeypatch):
    """The real window: its strip, More, a split with Remote and Logs of the device, the Pinned tab, closing."""
    from nikshbridge.gui.main_window import MainWindow
    window = MainWindow()
    window.setAttribute(Qt.WA_DontShowOnScreen)
    window.resize(1400, 860)
    window.show()
    try:
        tab = opened(show=False)
        page = tab.page
        window._states[page] = "busy"
        page.connected.connect(lambda ok, _t: window._set_state(page, "ok" if ok else "down"))
        window._host_session_widget(page, "Bench phone", name="Bench phone", icon=window._page_icon(page), tone="green")
        tab.ready()
        assert window._page_kind(page) == "adb" and window._current_term() is page.term
        split = window.add_to_split(page, "Remote")
        window.add_to_split(page, "Logcat")
        assert split is not None and split.holds(page, "Remote") and split.holds(page, "Logcat")
        spin(qapp, seconds=0.3)
        assert page.mirror_tab.window() is window
        page.show_subtab("controls")             # (asked for, it is found in the split)
        assert window.tabs.currentWidget() is split
        split.dissolve()
        window.tabs.setCurrentWidget(page)
        page.show_subtab("controls")             # maximized, the window's rows go; another page brings them back
        qapp.sendPostedEvents(None, QEvent.DeferredDelete)       # (the window's first status bar, which it replaced)
        rows = window.statusBar()
        page.mirror_tab.act_max.setChecked(True)
        spin(qapp, seconds=0.3)
        assert rows.isHidden()
        page.show_subtab("shell")
        spin(qapp, seconds=0.3)
        assert not rows.isHidden()
        page.show_subtab("controls")
        spin(qapp, seconds=0.3)
        assert rows.isHidden()
        page.mirror_tab.act_max.setChecked(False)
        spin(qapp, seconds=0.3)
        assert not rows.isHidden()
        assert split_view.page_names(page)[:4] == ["Terminal", "Logcat", "Files", "Remote"]
        assert page.mirror_tab.parentWidget() is not None
        window.toggle_pin(page)
        spin(qapp, seconds=0.3)
        window.toggle_pin(page)
        menu = QMenu()
        page.fill_more(menu)
        page.fill_more(menu)
        texts = [a.text() for a in menu.actions() if a.text()]
        assert texts.count("Screenshot") == 1 and "Root and mount" in texts
        window._close_session_widget(page)
        assert page._closed
    finally:
        window.shut_down()
        window.close()
        window.deleteLater()


@pytest.mark.parametrize("size", [(1093, 614), (1280, 720), (1900, 1000)])
@pytest.mark.parametrize("car", [False, True])
def test_nothing_is_cut(qapp, opened, device, size, car):
    """Every page of a phone and of a head unit, at the sizes a window has on a small scaled screen and on a big one."""
    from cutcheck import cut_widgets
    if car:
        device.play(automotive=True, displays='Display id 0: DisplayInfo{"Center", displayId 0, real 1920 x 720, state ON}\n')
    tab = opened().ready()
    # the window's own rows and the sessions beside the page; off screen Qt's font is wider than Segoe UI, and the page with it
    wide = max(1.0, tab.page.fontMetrics().horizontalAdvance("Device controls 0123") / 125)
    tab.page.resize(round((size[0] - 250) * wide), size[1] - 100)
    wait(qapp, lambda: tab.page._details, "no details")
    cut = {}
    for index in range(tab.page.inner.count()):
        tab.page.inner.setCurrentIndex(index)
        spin(qapp, seconds=0.6)
        # (a text that has just come is laid out a moment later; one that stays cut is cut)
        if not spin(qapp, lambda: not cut_widgets(tab.page), 5.0):
            cut[tab.page.inner.tabText(index)] = [f"{c['kind']} {c['widget']} in {c['where']}: {c['detail']}" for c in cut_widgets(tab.page)]
    assert not cut, cut


def test_the_dialogs_take_the_pages_look(qapp, opened, monkeypatch):
    from nikshbridge.adb.gui import quick_commands, report_dialog, tools_window
    from nikshbridge.adb.gui import theme as pages
    tab = opened().ready()
    seen = []

    def shown(dialog, *_a):
        seen.append((type(dialog).__name__, pages.THEMES["dark"]["panel"] in dialog.styleSheet()))
        return 0
    monkeypatch.setattr(quick_commands.QuickCommandsDialog, "exec", shown)
    quick_commands.edit(tab.page.term_page)
    tab.page.show_tools()
    assert tab.page._tools.isVisible() and isinstance(tab.page._tools, tools_window.ToolsWindow)
    shown(tab.page._tools)
    tab.page._tools.close()
    assert seen == [("QuickCommandsDialog", True), ("ToolsWindow", True)] and report_dialog


def test_a_tab_is_kept_until_its_screen_has_closed(qapp, opened, monkeypatch):
    """scrcpy's window is inside ours: the tab it belongs to goes only after it."""
    from nikshbridge.adb.gui.mirror_panel import MirrorPanel
    tab = opened().ready()
    home = tab.page.window()
    closing = [True]
    monkeypatch.setattr(MirrorPanel, "still_closing", lambda self: closing[0])
    tab.page.close_session()
    tab.page.deleteLater()
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
    spin(qapp, seconds=0.3)
    assert shiboken6.isValid(tab.page) and tab.page.isHidden() and home is tab.page
    closing[0] = False
    wait(qapp, lambda: not shiboken6.isValid(tab.page), "the tab stays")


# ---- the list of devices ----
def test_the_device_watch_lists_devices_and_starts_the_server_once(qapp, tmp_path, monkeypatch):
    from nikshbridge.adb import tools
    from nikshbridge.adb.gui import devices
    monkeypatch.setattr(tools, "_winget_package_roots", lambda: [])
    tools._reset_server_state()
    device = FakeDevice(tmp_path / "device", monkeypatch, server=False)
    watch = devices.DeviceWatch(fetch=False)
    lists, server = [], []
    watch.changed.connect(lists.append)
    watch.server.connect(lambda state, _text: server.append(state))
    try:
        spin(qapp, seconds=0.5)
        assert not device.calls() and devices.seen() == []           # (nothing before start)
        began = time.monotonic()
        watch.start()
        assert time.monotonic() - began < 0.3
        wait(qapp, lambda: lists and lists[-1], f"no devices: {server}")
        found = lists[-1][0]
        assert (found.serial, found.name, found.state, found.how, found.ready) == (SERIAL, "Phone One", "device", "USB", True)
        wait(qapp, lambda: server == ["starting", "ready"], server)
        assert len(device.calls("start-server")) == 1
        device.unplug()
        wait(qapp, lambda: lists[-1] == [], "the device stays listed")
        device.play(away_until=0, state="unauthorized")
        wait(qapp, lambda: lists[-1] and lists[-1][0].hint.startswith("Accept"), lists[-1])
        device.kill_server()
        wait(qapp, lambda: len(device.calls("start-server")) == 2, f"the server was not started again: {server}", 30)
        wait(qapp, lambda: server[-1] == "ready", server, 30)
    finally:
        watch.stop()
        assert devices.watch() is None
        spin(qapp, seconds=1.0)
        calls = len(device.calls())
        spin(qapp, seconds=1.0)
        assert len(device.calls()) == calls
        device.close()
        tools._reset_server_state()


def test_sessions_are_held_while_the_server_starts_again(qapp, opened, device):
    from nikshbridge.adb.gui import devices
    watch = devices.DeviceWatch(fetch=False)
    server = []
    watch.server.connect(lambda state, _text: server.append(state))
    try:
        watch.start()
        wait(qapp, lambda: server and server[-1] == "ready", server)
        tab = opened().ready()
        wait(qapp, devices.seen, "the watch lists nothing")
        device.kill_server()
        wait(qapp, lambda: server[1:].count("ready") == 2 or server.count("ready") == 2, server, 30)
        tab.says("the adb server restarts", 5)
        wait(qapp, lambda: tab.links[-1][0] is True, f"{tab.links} {tab.lines}", 40)
        assert len(device.calls("start-server")) == 1
    finally:
        watch.stop()


def test_the_end_of_the_program_ends_scrcpy_and_leaves_the_server(qapp, opened, device, scrcpy):
    from fakeadb import gone

    from nikshbridge.adb.gui.session import finish
    tab = opened().ready()
    tab.page.mirror(embed=False)
    wait(qapp, scrcpy.calls, f"scrcpy was not started: {tab.lines}")
    wait(qapp, tab.page.mirror_tab.is_active, "the screen is not active")
    tab.page.close_session()
    finish(tab.page)
    assert gone(scrcpy.calls()[0]["pid"], 10.0)
    assert not device.calls("kill-server")


def test_wifi_and_pairing(device):
    from nikshbridge.adb.gui import devices
    done = devices.connect_wifi("10.0.0.9")
    assert done.ok and done.serial == "10.0.0.9:5555", done
    assert not devices.connect_wifi("").ok
    device.play(connect="failed to connect to 10.0.0.9:5555")
    assert not devices.connect_wifi("10.0.0.9").ok
    ok, text = devices.pair("10.0.0.9:37123", "123 456")
    assert ok and "Paired" in text
    ok, text = devices.pair("10.0.0.9:37123", "654321", server=("10.0.0.7", 5040))
    assert not ok and "wrong code" in text
    assert device.calls("pair")[-1]["all"][:4] == ["-H", "10.0.0.7", "-P", "5040"]
    assert "port" in devices.pair("10.0.0.9", "123456")[1]
    assert "six digits" in devices.pair("10.0.0.9:37123", "12")[1]


def test_no_thread_of_qt_is_left(qapp):
    """(the last one in this file: what a session started has ended)"""
    from nikshbridge.adb.gui import qtutil as adb_qtutil
    from conftest import parked_report
    assert qtutil.wait_parked(10) and adb_qtutil.wait_parked(10) and qtutil.wait_for_teardowns(10), parked_report()
    assert QThread.currentThread().isRunning()


# ---- the commands ----
def test_the_commands_use_the_saved_sessions_of_the_window(device, capsys):
    import json

    from nikshbridge.__main__ import main
    from nikshbridge.gui.sessions import SessionStore
    store = SessionStore()
    store.save_without_secrets({"name": "server", "type": "ssh", "host": "10.0.0.1"})
    store.save_without_secrets({"name": "bench", "type": "adb", "serial": SERIAL, "host": "", "port": 5555, "server_host": "",
                                "server_port": 5037, "first_page": "Remote", "quick_cmds": "top"})
    assert main(["adb", "targets", "add", "car", "network", "10.0.0.5"]) == 0
    assert main(["adb", "targets", "add", "server", "usb", "X"]) != 0        # (that name is an SSH session's)
    capsys.readouterr()
    assert main(["adb", "targets", "list", "--json"]) == 0
    assert [s["name"] for s in json.loads(capsys.readouterr().out)] == ["bench", "car"]
    assert main(["adb", "-s", "@bench", "state"]) == 0
    assert capsys.readouterr().out.strip() == "device"
    assert main(["adb", "targets", "add", "bench", "usb", "OTHER"]) == 0
    again = SessionStore()
    assert again.get("bench")["serial"] == "OTHER" and again.get("bench")["first_page"] == "Remote"
    assert again.get("car")["host"] == "10.0.0.5" and again.get("server")["type"] == "ssh"
    for name in ("bench", "car"):
        assert main(["adb", "targets", "remove", name]) == 0
    assert SessionStore().names() == ["server"]


def test_no_command_names_the_old_tool(capsys):
    from nikshbridge.adb.cli import build_parser

    def helps(parser):
        yield parser.format_help()
        for action in parser._actions:
            for sub in (action.choices or {}).values() if isinstance(action.choices, dict) else ():
                yield from helps(sub)
    text = "\n".join(helps(build_parser()))
    assert "nikshbridge adb" in text and "adbcentral" not in text.lower() and "adb central" not in text.lower()


def test_a_shell_that_opened_just_before_its_tab_closed_is_ended(qapp, opened, device):
    """Its thread had opened it and ended, its "ok" still waited in the event queue, then the tab closed: the shell must end too
    (the complete run of 19.12. and GitHub's Windows on 15.12.: an adb shell was left running after twenty opens and closes)."""
    tab = opened()
    term = tab.page.term_page
    wait(qapp, lambda: term._opening is not None, "the shell did not start opening")
    thread = term._opening
    assert thread.wait(20000)                # opened; its "ok" is not handled yet (no event loop ran meanwhile)
    assert thread.shell._proc is not None
    tab.close()
    wait(qapp, lambda: not device.left_running(), f"still running: {device.left_running()}")

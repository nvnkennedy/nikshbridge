"""Typed device commands in the window (the user, 21.12.: "user might confuse between whether to write adb root or just root in
command or for any other command like adb devices or devices alone or adb shell cmd wifi like that"). A quick command, a line typed
at the device prompt and Run on all devices read "adb root" as "root" and "adb shell X" as "X", say what runs, and never run
"adb shell devices". Texts as ADB Central's (42b1bb9). Made-up device and answers only."""
from __future__ import annotations

import types

import pytest

from nikshbridge.adb.typed_command import read


@pytest.fixture
def page(app, monkeypatch):
    from nikshbridge.adb.gui.shell_page import ShellPage
    made = ShellPage()
    made.handler = types.SimpleNamespace(serial="SER1")
    made.sent, made.to_pc, made.typed_adb = [], [], []
    made.pc_command.connect(made.to_pc.append)
    made.adb_typed.connect(made.typed_adb.append)
    yield made
    made.deleteLater()


def _at_prompt(page, monkeypatch):
    monkeypatch.setattr(page, "at_prompt", lambda: True)
    monkeypatch.setattr(page, "_send", lambda data: page.sent.append(bytes(data)))


@pytest.mark.parametrize("command, line", [("ls /sdcard", b"ls /sdcard\r"), ("adb shell ls /sdcard", b"ls /sdcard\r"),
                                           ("adb -s SER1 shell cmd wifi status", b"cmd wifi status\r")])
def test_a_quick_command_runs_in_the_terminal_without_adb_shell(page, monkeypatch, command, line):
    _at_prompt(page, monkeypatch)
    assert page.run_quick_command(command) is True
    assert page.sent == [line] and page.to_pc == []


@pytest.mark.parametrize("command, args", [("adb root", ("root",)), ("root", ("root",)), ("devices", ("devices",))])
def test_a_quick_adb_command_runs_on_the_pc(page, monkeypatch, command, args):
    _at_prompt(page, monkeypatch)
    assert page.run_quick_command(command) is True
    assert page.sent == [] and [(t.kind, t.args, t.serial) for t in page.to_pc] == [("adb", args, "SER1")]


def test_a_quick_command_for_another_device_runs_there(page, monkeypatch):
    _at_prompt(page, monkeypatch)
    page.run_quick_command("adb -s OTHER shell ls")
    assert page.sent == [] and page.to_pc[0].runs() == "adb -s OTHER shell ls"


def test_adb_typed_at_the_device_prompt_is_noted_and_still_sent(page):
    sent = []
    page.writer = types.SimpleNamespace(send=sent.append)
    page.shell = types.SimpleNamespace()
    page._pending = None
    page.term.feed(b"fake:/ $ adb root")
    page._send(b"\r")
    assert sent == [b"\r"]                                   # (typing is never held)
    assert [t.runs() for t in page.typed_adb] == ["adb -s SER1 root"]
    page.term.feed(b"\r\nfake:/ $ ls")
    page._send(b"\r")
    assert len(page.typed_adb) == 1


def test_the_quick_commands_dialog_says_what_runs(app):
    from nikshbridge.adb.gui.quick_commands import QuickCommandsDialog
    dialog = QuickCommandsDialog([{"name": "Wi-Fi", "command": "adb shell cmd wifi status"},
                                  {"name": "Root", "command": "root"}], serial="SER1")
    try:
        assert dialog.runs.text() == "Runs: adb -s SER1 shell cmd wifi status"
        dialog.table.selectRow(1)
        assert dialog.runs.text() == "Runs: adb -s SER1 root\n'root' is a command of adb on this PC: it runs as adb -s SER1 root."
        assert dialog.commands()[1]["command"] == "root"      # (kept as typed)
    finally:
        dialog.deleteLater()


class _Tab:
    """The device's tab, as run_typed_on_pc and _on_adb_typed use it."""

    def __init__(self):
        from nikshbridge.adb.gui.device import Device
        self._NOT_HERE, self._REBOOT_MODES, self._NO_TIME_LIMIT = Device._NOT_HERE, Device._REBOOT_MODES, Device._NO_TIME_LIMIT
        self.handler = types.SimpleNamespace(serial="FAKE123")
        self._session_closed = False
        self.logs, self.roots, self.ops, self.reboots, self.runs = [], [], [], [], []
        self.log = types.SimpleNamespace(emit=self.logs.append)

    def _root_from_files(self, what):
        self.roots.append(what)

    def _op(self, label, fn):
        self.ops.append(label)

    def reboot(self, mode=None):
        self.reboots.append(mode or True)

    def _run_action(self, label, fn, on_ok, **kw):
        self.runs.append(label)
        on_ok("List of devices attached\nFAKE123\tdevice")

    def window(self):
        return None


def test_the_device_tab_runs_adb_root_its_own_way_and_others_by_adb(app):
    from nikshbridge.adb.gui.device import Device
    tab = _Tab()
    tab._NOT_HERE = Device._NOT_HERE
    for typed in ("adb root", "root", "adb remount", "adb reboot", "devices", "adb logcat"):
        Device.run_typed_on_pc(tab, read(typed, "FAKE123"))
    assert tab.roots == ["root", "root"] and tab.ops == ["adb remount"] and tab.reboots == [True]
    assert tab.runs == ["adb -s FAKE123 devices"]
    assert "[OK] adb -s FAKE123 devices: List of devices attached\nFAKE123\tdevice" in tab.logs
    assert tab.logs[-1] == "[WARNING] adb logcat: adb logcat's output is the Logcat page's (its history choices dump the buffer too)"


def test_adb_typed_in_the_terminal_offers_to_run_it_on_the_pc(app, monkeypatch):
    from nikshbridge.adb.gui import fileutil
    from nikshbridge.adb.gui.device import Device
    toasts, ran = [], []
    monkeypatch.setattr(fileutil, "activity_toast", lambda parent, message, **kwargs: toasts.append((message, kwargs)))
    tab = _Tab()
    tab.run_typed_on_pc = ran.append
    Device._on_adb_typed(tab, read("adb root", "FAKE123"))
    message, kwargs = toasts[-1]
    assert message == "'adb root' runs on this PC, not in the device's shell"
    assert kwargs["detail"] == "Runs: adb -s FAKE123 root" and kwargs["action_text"] == "Run on this PC"
    kwargs["action"]()
    assert [t.args for t in ran] == [("root",)]
    tab.terminal_run = []
    tab.run_in_terminal = tab.terminal_run.append
    Device._on_adb_typed(tab, read("adb shell cmd wifi status", "FAKE123"))
    message, kwargs = toasts[-1]
    assert message == "'adb shell cmd wifi status' is for this PC: this terminal is the device's shell"
    assert kwargs["detail"] == "Type 'cmd wifi status' alone here" and kwargs["action_text"] == "Run it here"
    kwargs["action"]()
    assert tab.terminal_run == ["cmd wifi status"]


def test_run_on_all_devices_says_what_runs_on_each(app):
    from nikshbridge.adb.gui.actions import _RunOnAllDialog
    dialog = _RunOnAllDialog(3)
    try:
        dialog.command.setText("adb shell getprop ro.product.model")
        assert dialog.runs.text() == "Runs on each device: adb -s SERIAL shell getprop ro.product.model"
        assert dialog.ok.isEnabled()
        dialog.command.setText("adb -s ONE shell ls")
        assert not dialog.ok.isEnabled() and "names one device" in dialog.runs.text()
        dialog.command.setText("root")
        assert dialog.ok.isEnabled() and "runs as adb -s SERIAL root" in dialog.runs.text()
    finally:
        dialog.deleteLater()


def test_run_on_all_devices_runs_adb_commands_as_adb(app, monkeypatch):
    from nikshbridge.adb import core
    from nikshbridge.adb.gui import actions
    from nikshbridge.adb.results import CommandResult
    shells, adbs = [], []
    monkeypatch.setattr(core.ADBHandler, "shell", lambda self, command, **_kw: (
        shells.append((self.serial, command)), CommandResult(command, 0, "x", "", 0.1))[1])
    monkeypatch.setattr(core.ADBHandler, "run_adb", lambda self, args, **_kw: (
        adbs.append((self.serial, tuple(args))), "restarting adbd as root")[1])
    monkeypatch.setattr(actions, "gui_adb_path", lambda: "adb")
    for command in ("adb shell getprop x", "adb root"):
        lines = []
        assert actions.run_everywhere(["A", "B"], command, lines.append) == 0
        assert len(lines) == 2 and all(line.startswith("[OK]") for line in lines), lines
    assert sorted(shells) == [("A", "getprop x"), ("B", "getprop x")]
    assert sorted(adbs) == [("A", ("root",)), ("B", ("root",))]


# ---- ADB Central's second read (93f73d8, bba7ccc), the same here ----
def test_a_typed_reboot_is_asked_about_with_its_mode(app):
    from nikshbridge.adb.gui.device import Device
    tab = _Tab()
    tab._NOT_HERE, tab._REBOOT_MODES = Device._NOT_HERE, Device._REBOOT_MODES
    for text in ("adb reboot", "adb reboot bootloader", "adb reboot recovery", "adb reboot-bootloader", "adb reboot fastboot"):
        Device.run_typed_on_pc(tab, read(text, "FAKE123"))
    assert tab.reboots == [True, "bootloader", "recovery", "bootloader", "fastboot"] and tab.runs == []


def test_adb_shell_alone_and_any_adb_logcat_run_nothing(app):
    from nikshbridge.adb.gui.device import Device
    tab = _Tab()
    tab._NOT_HERE, tab._REBOOT_MODES = Device._NOT_HERE, Device._REBOOT_MODES
    Device.run_typed_on_pc(tab, read("adb shell", "FAKE123"))
    assert tab.runs == [] and tab.logs[-1].startswith("[WARNING] adb shell: adb shell alone opens a shell")
    for text in ("adb logcat", "adb logcat -d", "adb logcat -t 200"):
        Device.run_typed_on_pc(tab, read(text, "FAKE123"))
    assert tab.runs == [] and all("the Logcat page" in line for line in tab.logs[-3:])


def test_adb_shell_alone_typed_in_the_terminal_says_it_is_the_shell_already(app, monkeypatch):
    from nikshbridge.adb.gui import fileutil
    from nikshbridge.adb.gui.device import Device
    toasts = []
    monkeypatch.setattr(fileutil, "activity_toast", lambda parent, message, **kwargs: toasts.append((message, kwargs)))
    Device._on_adb_typed(_Tab(), read("adb shell", "FAKE123"))
    assert toasts[-1][0] == "'adb shell' is for this PC: this terminal is the device's shell already"
    assert "action" not in toasts[-1][1]


def test_a_reboot_to_fastboot_is_warned_about_as_to_the_bootloader(app, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from nikshbridge.adb.gui.device import Device
    warned, asked = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[1]) or QMessageBox.No)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[1]) or QMessageBox.No)
    tab = types.SimpleNamespace(handler=object(), _reboot_in_progress=False, _automotive=True)
    Device.reboot(tab, "fastboot")
    assert warned == ["Reboot to fastboot — risky"] and asked == []


def test_a_long_typed_adb_command_has_no_time_limit(app):
    """(The independent review of 1.3.0.) Every other typed adb command ran with run_adb's 30 s: adb install of a big app, push,
    pull, bugreport and sideload (an OTA cut short) were ended at 30 s."""
    from nikshbridge.adb.gui.device import Device
    asked = []
    tab = _Tab()
    tab._NOT_HERE, tab._REBOOT_MODES, tab._NO_TIME_LIMIT = Device._NOT_HERE, Device._REBOOT_MODES, Device._NO_TIME_LIMIT
    tab.handler.run_adb = lambda args, serial=None, timeout=30.0, safe=None: asked.append((tuple(args)[0], timeout)) or "ok"
    tab._run_action = lambda label, fn, on_ok, **kw: on_ok(fn())
    for text in ("adb install big.apk", "adb push a.bin /sdcard/", "adb pull /sdcard/a.bin", "adb sideload ota.zip",
                 "adb bugreport", "devices"):
        Device.run_typed_on_pc(tab, read(text, "FAKE123"))
    assert dict(asked) == {"install": None, "push": None, "pull": None, "sideload": None, "bugreport": None, "devices": 30.0}

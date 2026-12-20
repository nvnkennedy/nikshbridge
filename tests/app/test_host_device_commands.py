"""A host program runs commands on a device and works it, as ADB Central's host API let it: `run` on an ADB session is an
``adb shell`` call of its own on the session's device (its terminal is not touched), and `device` taps, swipes, presses keys, types,
copies files, installs, reboots and takes screenshots. With the made-up device of fakedevice.py: nothing reaches a real phone."""

import io
import json
import os
import sys
import time

import pytest
from conftest import ROOT

sys.path += [os.path.join(ROOT, "tests", "app"), os.path.join(ROOT, "tests", "adbcentral", "tests")]

from fakedevice import SERIAL, FakeDevice  # noqa: E402

# screencap's raw picture of a screen one pixel big: width, height, format (RGBA), then the pixel (no byte of it is a line end)
_RAW_PIXEL = "\x01\x00\x00\x00\x01\x00\x00\x00\x01\x00\x00\x00\x10\x20\x30\x40"


class _Out(io.RawIOBase):
    def __init__(self):
        self.lines = []

    def writable(self):
        return True

    def write(self, data):
        for line in bytes(data).decode("utf-8").splitlines():
            self.lines.append(json.loads(line))
        return len(data)

    def reply(self, rid):
        return next((m for m in self.lines if m.get("id") == rid), None)

    def events(self, name, sid):
        return [m for m in self.lines if m.get("event") == name and m.get("session") == sid]


@pytest.fixture
def device(tmp_path, monkeypatch):
    from nikshbridge.adb import tools
    monkeypatch.setattr(tools, "_winget_package_roots", lambda: [])
    tools._reset_server_state()
    made = FakeDevice(tmp_path / "device", monkeypatch)
    yield made
    made.close()
    tools._reset_server_state()


@pytest.fixture
def bridge(gui, device):
    from nikshbridge.gui import qtutil
    from nikshbridge.gui.control import ControlBridge
    from nikshbridge.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget()
    widget.resize(1000, 600)
    widget.show()
    out = _Out()
    b = ControlBridge(widget, out)
    ids = iter(range(1, 10_000))

    def ask(cmd, seconds=30, **args):
        """The answer to a request, also one that comes later (`run`, `device`)."""
        rid = next(ids)
        b._on_line(json.dumps({"id": rid, "cmd": cmd, "args": args}).encode())
        assert gui(lambda: out.reply(rid) is not None, seconds), f"{cmd} was not answered"
        return out.reply(rid)
    b.ask, b.out = ask, out
    yield b
    widget.shutdown()
    assert qtutil.wait_for_teardowns(15)
    assert qtutil.wait_parked(15)
    widget.deleteLater()


@pytest.fixture
def phone(bridge, gui):
    """An open ADB session whose device has connected and whose terminal shows its prompt: ``(id, page)``."""
    sid = bridge.ask("open_device", serial=SERIAL)["result"]["session"]
    assert gui(lambda: sid in bridge._by_id), "never opened"
    page = bridge._session(sid).widget
    assert gui(lambda: page.handler is not None and bridge._session(sid).state == "connected", 40), "not connected"
    assert gui(lambda: page.term_page.at_prompt(), 30), "no prompt in its terminal"
    return sid, page


def _inputs(device):
    """The ``adb shell input ...`` calls, their words after -s SERIAL."""
    return [c["args"] for c in device.calls("shell") if c["args"][1:2] == ["input"]]


def test_device_commands_is_a_feature_the_host_can_see():
    from nikshbridge.gui import control
    assert "device_commands" in control.FEATURES


def test_run_on_a_device_is_an_adb_shell_call_of_its_own(bridge, device, phone):
    sid, _page = phone
    device.play(answers=[["fake-version", "Linux fake 5.10\n"]])
    answer = bridge.ask("run", session=sid, command="cat /proc/fake-version")
    assert answer["ok"], answer
    result = answer["result"]
    assert (result["exit_code"], result["stdout"], result["stderr"]) == (0, "Linux fake 5.10\n", "")
    assert isinstance(result["duration"], float) and result["duration"] >= 0
    made = [c for c in device.calls("shell") if "fake-version" in " ".join(c["args"])]
    assert [c["args"] for c in made] == [["shell", "cat /proc/fake-version"]]
    assert SERIAL in made[0]["all"]                              # (on the session's device)
    assert not [line for line in device.lines() if "fake-version" in line]       # (never typed into its terminal)


def test_run_on_a_device_tells_its_exit_code_and_ends_at_its_timeout(bridge, device, phone):
    sid, _page = phone
    device.play(answers=[["fake-fails", "half done\n", 3], ["fake-slow", "late\n", 0, 10]])
    result = bridge.ask("run", session=sid, command="fake-fails")["result"]
    assert (result["exit_code"], result["stdout"]) == (3, "half done\n")
    began = time.monotonic()
    answer = bridge.ask("run", session=sid, command="fake-slow", timeout=0.5)
    assert answer["ok"] is False and "timed out" in answer["error"] and answer["type"] == "ADBTimeoutError", answer
    assert time.monotonic() - began < 8


def test_the_device_is_tapped_swiped_keyed_and_typed_on(bridge, device, phone):
    sid, _page = phone
    for args, words in [
        ({"action": "tap", "x": 10, "y": 20}, ["shell", "input", "tap", "10", "20"]),
        ({"action": "tap", "x": "11", "y": 21, "display": 1}, ["shell", "input", "-d", "1", "tap", "11", "21"]),
        ({"action": "swipe", "x1": 1, "y1": 2, "x2": 3, "y2": 4, "ms": 300}, ["shell", "input", "swipe", "1", "2", "3", "4", "300"]),
        ({"action": "key", "code": "home"}, ["shell", "input", "keyevent", "3"]),
        ({"action": "key", "code": 66}, ["shell", "input", "keyevent", "66"]),
        ({"action": "key", "code": "KEYCODE_ENTER", "long": True}, ["shell", "input", "keyevent", "--longpress", "KEYCODE_ENTER"]),
        ({"action": "text", "text": "hi there"}, ["shell", "input", "text", "hi%sthere"]),
    ]:
        answer = bridge.ask("device", session=sid, **args)
        assert answer["ok"] and answer["result"] == {"ok": True}, (args, answer)
        assert _inputs(device)[-1] == words, args
    assert not device.calls("reboot") and not device.calls("install")         # (never without the host asking)


def test_files_go_both_ways_and_an_app_is_installed(bridge, device, phone, tmp_path):
    sid, _page = phone
    local = tmp_path / "note.txt"
    local.write_text("hello", encoding="utf-8")
    answer = bridge.ask("device", session=sid, action="push", local=str(local), remote="/sdcard/note.txt")
    assert answer["ok"] and answer["result"]["ok"] and answer["result"]["size_bytes"] == 5, answer
    assert device.calls("push")[-1]["args"] == ["push", str(local), "/sdcard/note.txt"]
    back = tmp_path / "back.txt"
    answer = bridge.ask("device", session=sid, action="pull", remote="/sdcard/note.txt", local=str(back))
    assert answer["ok"] and answer["result"]["ok"], answer
    assert device.calls("pull")[-1]["args"] == ["pull", "/sdcard/note.txt", str(back)]

    apk = tmp_path / "app.apk"
    apk.write_bytes(b"PK\x03\x04 not really an app")
    answer = bridge.ask("device", session=sid, action="install", apk=str(apk))
    assert answer["ok"] is False and "Install failed" in answer["error"], answer      # (the device did not say Success)
    device.play(answers=[["app.apk", "Performing Streamed Install\nSuccess\n"]])
    answer = bridge.ask("device", session=sid, action="install", apk=str(apk), downgrade=True)
    assert answer["ok"] and answer["result"]["ok"] and "Success" in answer["result"]["output"], answer
    assert device.calls("install")[-1]["args"] == ["install", "-r", "-d", str(apk)]
    assert not device.calls("reboot")


def test_a_screenshot_is_saved_where_the_host_says(bridge, device, phone, tmp_path):
    sid, _page = phone
    device.play(answers=[["screencap", _RAW_PIXEL]])
    path = tmp_path / "shots" / "screen.png"
    answer = bridge.ask("device", session=sid, action="screenshot", path=str(path))
    assert answer["ok"] and answer["result"] == {"ok": True, "path": str(path)}, answer
    assert path.read_bytes().startswith(b"\x89PNG")


def test_a_reboot_the_host_asks_for_and_the_session_comes_back(bridge, device, phone, gui):
    sid, page = phone
    assert not device.calls("reboot")
    answer = bridge.ask("device", session=sid, action="reboot")
    assert answer["ok"] and answer["result"] == {"ok": True}, answer
    assert [c["args"] for c in device.calls("reboot")] == [["reboot"]]
    out = bridge.out
    assert gui(lambda: out.events("session_disconnected", sid) and len(out.events("session_connected", sid)) == 2, 40), \
        f"it did not come back: {[m for m in out.lines if m.get('session') == sid]}"
    assert gui(lambda: page.term_page.at_prompt(), 30)


def test_a_device_that_has_not_connected_is_refused(bridge, device, gui):
    device.unplug()
    sid = bridge.ask("open_device", serial=SERIAL)["result"]["session"]
    assert gui(lambda: sid in bridge._by_id), "never opened"
    for cmd, args in [("run", {"command": "id"}), ("device", {"action": "tap", "x": 1, "y": 2})]:
        answer = bridge.ask(cmd, session=sid, **args)
        assert answer["ok"] is False and "not connected" in answer["error"], answer


def test_wrong_asks_are_answered(bridge, device, phone, tmp_path):
    sid, _page = phone
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    missing = str(tmp_path / "missing.apk")
    for cmd, args, says in [
        ("device", {"action": "jump"}, "action must be one of"),
        ("device", {"action": "tap", "x": 1}, "tap needs y"),
        ("device", {"action": "tap", "x": 1, "y": 2, "z": 3}, "tap takes no z"),
        ("device", {"action": "tap", "x": -1, "y": 2}, "x must be"),
        ("device", {"action": "tap", "x": 1.5, "y": 2}, "x must be"),
        ("device", {"action": "swipe", "x1": 1, "y1": 1, "x2": 2, "y2": 2, "ms": "slow"}, "ms must be"),
        ("device", {"action": "key", "code": "nope"}, "code must be"),
        ("device", {"action": "key", "code": "home", "long": "yes"}, "long must be true or false"),
        ("device", {"action": "text", "text": ""}, "text must be"),
        ("device", {"action": "push", "local": "note.txt", "remote": "/sdcard/x"}, "local must be"),
        ("device", {"action": "push", "local": str(tmp_path / "gone.txt"), "remote": "/sdcard/x"}, "no file"),
        ("device", {"action": "push", "local": str(there), "remote": ""}, "remote must be"),
        ("device", {"action": "pull", "remote": "/sdcard/x", "local": str(tmp_path / "no" / "such" / "x")}, "no folder"),
        ("device", {"action": "install", "apk": missing}, "no file"),
        ("device", {"action": "reboot", "mode": "moon"}, "mode must be"),
        ("device", {"action": "screenshot", "path": 5}, "path must be"),
        ("device", {"action": "tap", "x": 1, "y": 2, "display": -1}, "display must be"),
        ("run", {"command": ""}, "command must be"),
        ("run", {"command": "id", "timeout": "soon"}, "timeout must be"),
    ]:
        answer = bridge.ask(cmd, session=sid, **args)
        assert answer["ok"] is False and says in answer["error"] and answer["type"] == "ProtocolError", (args, answer)
    answer = bridge.ask("device", session="s99", action="tap", x=1, y=2)
    assert answer["ok"] is False and "no open session" in answer["error"]
    assert not device.calls("reboot") and not device.calls("install") and not device.calls("push")


def test_a_copy_stops_when_its_session_closes(bridge, phone, gui, tmp_path, monkeypatch):
    """(The review: the host was told "the session closed before it ended" while the copy went on.) The copy is asked to stop."""
    import threading
    sid, page = phone
    asked = threading.Event()

    def push(local, remote, cancel=None, safe=None):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            if cancel is not None and cancel():
                asked.set()
                raise RuntimeError("cancelled")
            time.sleep(0.05)
        raise AssertionError("never asked to stop")
    monkeypatch.setattr(page.handler, "push", push)
    local = tmp_path / "big.bin"
    local.write_bytes(b"x")
    rid = 777
    bridge._on_line(json.dumps({"id": rid, "cmd": "device", "args": {"session": sid, "action": "push", "local": str(local),
                                                                      "remote": "/sdcard/big.bin"}}).encode())
    gui(lambda: False, 0.5)
    bridge.ask("close_session", session=sid)
    assert gui(lambda: bridge.out.reply(rid) is not None, 20)
    assert bridge.out.reply(rid)["ok"] is False
    assert gui(asked.is_set, 20), "the copy was not asked to stop"

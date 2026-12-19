"""NikShBridge for any application: the GUI's hosting options, the JSON-lines control
channel (in-process and through a real child process), and — opt-in, on a real
Windows desktop — living inside a foreign (Tk) window."""

from __future__ import annotations

import io
import json
import os
import sys
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

try:
    from PySide6.QtTest import QTest
except ImportError:                      # (the GUI tests skip without PySide6)
    QTest = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def wait_until(predicate, timeout=20.0):
    """Wait in an event loop, as the program runs. (QTest.qWait hardly lets another
    Python thread run: a folder upload of 0.5 s took 107 s, and more on a slow machine.)"""
    from PySide6.QtCore import QEventLoop, QTimer
    if predicate():
        return True
    deadline = time.monotonic() + timeout
    loop, timer, failed = QEventLoop(), QTimer(), []

    def look():
        try:
            if predicate() or time.monotonic() >= deadline:
                loop.quit()
        except BaseException as exc:         # (a slot's exception would only be printed)
            failed.append(exc)
            loop.quit()
    timer.timeout.connect(look)
    timer.start(15)
    loop.exec()
    timer.stop()
    if failed:
        raise failed[0]
    return bool(predicate())


# ------------------------------------------------------------------ options (no Qt)
def test_hosting_options_parse():
    from shellcentral.gui import options
    args = options.parse(["--embed", "0x1A", "--control", "stdio",
                          "--hide", "ribbon,log-dock", "--theme", "light",
                          "-platform", "offscreen"])
    assert args.embed == 26 and args.control == "stdio" and options.is_hosted(args)
    assert args.hide == ["ribbon", "log_dock"]
    assert args.qt_args == ["-platform", "offscreen"]             # left for Qt
    assert options.parse(options.to_argv(args)).hide == ["ribbon", "log_dock"]
    assert not options.is_hosted(options.parse([]))


@pytest.mark.parametrize("argv", [["--hide", "ribbon"], ["--theme", "dark"],
                                  ["--embed", "nope"], ["--embed", "0"],
                                  ["--control", "stdio", "--hide", "wings"]])
def test_hosting_options_refuse_nonsense(argv):
    from shellcentral.gui import options
    with pytest.raises(SystemExit):
        options.parse(argv)


def test_shellcentral_gui_passes_the_hosting_options_on(monkeypatch):
    from shellcentral import cli
    seen = []
    monkeypatch.setattr(cli, "launch_gui", lambda argv=None: seen.append(argv) or 0)
    assert cli.main(["gui", "--embed", "123", "--control", "stdio",
                     "--hide", "home"]) == 0
    assert seen == [["--embed", "123", "--control", "stdio", "--hide", "home"]]
    assert cli.main(["gui"]) == 0 and seen[-1] == []
    with pytest.raises(SystemExit):
        cli.main(["gui", "--theme", "dark"])                      # needs hosting


def test_gui_help_prints_on_any_console():
    """`shellcentral gui --help` piped on Windows is cp1252: a non-ASCII character in
    the help text made it crash with UnicodeEncodeError."""
    import argparse
    from shellcentral import cli
    from shellcentral.gui import options
    sub = next(a for a in cli.build_parser()._actions
               if isinstance(a, argparse._SubParsersAction)).choices["gui"]
    for text in (options.build_parser().format_help(), sub.format_help()):
        assert "--embed" in text
        text.encode("ascii")


def test_the_client_imports_without_qt():
    import subprocess
    code = ("import sys, shellcentral.embed_client as c; assert 'PySide6' not in sys.modules;"
            " print(c.PROTOCOL)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "1"


# ------------------------------------------------------------------ the bridge, in-process


class _Out(io.RawIOBase):
    def __init__(self):
        self.lines = []
        self.broken = False

    def writable(self):
        return True

    def write(self, data):
        if self.broken:
            raise BrokenPipeError("host gone")
        for line in bytes(data).decode("utf-8").splitlines():
            self.lines.append(json.loads(line))
        return len(data)

    def events(self, name=None):
        return [m for m in self.lines if "event" in m and (name is None or m["event"] == name)]

    def reply(self, rid):
        return next((m for m in self.lines if m.get("id") == rid), None)


@pytest.fixture()
def bridge(qapp):
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil, settings, theme
    from shellcentral.gui.control import ControlBridge
    from shellcentral.gui.embed import NikShBridgeWidget
    before = settings.load()
    widget = NikShBridgeWidget()
    out = _Out()
    b = ControlBridge(widget, out)
    counter = iter(range(1, 10_000))

    def request(cmd, **args):
        rid = next(counter)
        b._on_line(json.dumps({"id": rid, "cmd": cmd, "args": args}).encode())
        b._outbox.join()                 # what it wrote has been delivered
        return rid
    b.request, b.out = request, out
    yield b
    widget.shutdown()
    assert qtutil.wait_for_teardowns(10)
    assert wait_until(lambda: not qtutil._PARKED, 30)
    theme.set_active(None)
    settings.save(before)
    widget.deleteLater()


def test_bad_requests_are_answered_not_fatal(bridge):
    out = bridge.out
    bridge._on_line(b"{not json")
    bridge._outbox.join()
    assert out.lines[-1]["ok"] is False and "not a JSON object" in out.lines[-1]["error"]
    bridge._on_line(b"[1, 2]")
    bridge._outbox.join()
    assert "JSON object" in out.lines[-1]["error"]
    rid = bridge.request("fly")
    assert out.reply(rid)["error"] == "unknown command 'fly'"
    rid = bridge.request("ping", extra=1)
    assert "unexpected keyword" in out.reply(rid)["error"]
    rid = bridge.request("connect_ssh")                            # no host
    assert "host" in out.reply(rid)["error"]
    rid = bridge.request("connect_ssh", host="h", colour="red")    # checked up front
    assert "colour" in out.reply(rid)["error"]
    bridge._on_line(json.dumps({"id": 99, "cmd": "ping", "args": [1]}).encode())
    bridge._outbox.join()
    assert "args must be" in out.reply(99)["error"]
    for cmd, args, words in (("screen_text", {"session": "s9"}, "no open session"),
                             ("set_theme", {"name": "neon"}, "unknown theme"),
                             ("set_chrome", {"wings": True}, "unknown part"),
                             ("trigger_action", {"name": "fly"}, "no action"),
                             ("set_geometry", {"x": 0, "y": 0, "width": 1, "height": 1},
                              "--embed"),
                             ("open_saved", {"name": "nobody"}, "no saved session")):
        rid = bridge.request(cmd, **args)
        assert words in out.reply(rid)["error"], cmd


def test_ping_and_queries(bridge):
    from shellcentral import __version__
    rid = bridge.request("ping")
    assert bridge.out.reply(rid)["result"]["version"] == __version__
    rid = bridge.request("action_names")
    assert "session" in bridge.out.reply(rid)["result"]
    rid = bridge.request("current_theme")
    assert bridge.out.reply(rid)["result"] == "dark"
    rid = bridge.request("window")
    assert bridge.out.reply(rid)["result"]["embedded_in"] is None


def test_an_ssh_session_over_the_channel(bridge, ssh_server):
    out = bridge.out
    rid = bridge.request("connect_ssh", host="127.0.0.1", port=ssh_server.port,
                         username="u", password="good", name="loop")
    reply = out.reply(rid)
    sid = reply["result"]["session"]
    # answered before anything was opened: the UI work comes after the answer
    assert out.lines.index(reply) == len(out.lines) - 1 and not out.events("session_opened")
    assert wait_until(lambda: out.events("session_opened"))
    assert out.events("session_opened")[0] == {"event": "session_opened", "session": sid,
                                               "name": "loop", "title": "loop",
                                               "kind": "ssh", "state": "connecting",
                                               "address": f"u@127.0.0.1:{ssh_server.port}",
                                               "busy": [],
                                               # NikShBridge's own, for a host's rows: what it connects to
                                               "host": "127.0.0.1", "port": ssh_server.port, "user": "u"}
    rid = bridge.request("send_line", session=sid, text="too early")
    assert "connecting" in out.reply(rid)["error"]
    assert wait_until(lambda: out.events("session_connected"))

    rid = bridge.request("send_line", session=sid, text="hello-channel")
    assert out.reply(rid)["ok"]

    def screen():
        rid = bridge.request("screen_text", session=sid)
        return out.reply(rid)["result"]["text"]
    assert wait_until(lambda: "hello-channel" in screen())
    rid = bridge.request("send", session=sid, data_base64="AwQ=")  # raw bytes
    assert out.reply(rid)["ok"]
    rid = bridge.request("send", session=sid)
    assert "exactly one" in out.reply(rid)["error"]

    rid = bridge.request("run", session=sid, command="exit 3")
    assert out.reply(rid) is None                                 # answered later
    assert wait_until(lambda: out.reply(rid) is not None)
    result = out.reply(rid)["result"]
    assert result["exit_code"] == 3 and "failing" in result["stderr"]
    rid = bridge.request("run", session=sid, command="uname -s")
    assert wait_until(lambda: out.reply(rid) is not None)
    assert out.reply(rid)["result"]["stdout"].strip() == "Linux"

    rid = bridge.request("sessions")
    assert out.reply(rid)["result"][0]["state"] == "connected"
    rid = bridge.request("current_session")
    assert out.reply(rid)["result"] == {"session": sid}
    rid = bridge.request("close_session", session=sid)
    assert out.reply(rid)["ok"]
    assert wait_until(lambda: out.events("session_closed"))
    rid = bridge.request("sessions")
    assert out.reply(rid)["result"] == []


def test_a_failed_open_is_reported_under_its_id(bridge, monkeypatch):
    out = bridge.out

    def boom(*_a, **_k):
        raise OSError("no such port")
    monkeypatch.setattr(bridge.widget, "open_serial", boom)
    rid = bridge.request("open_serial", device="COM99")
    sid = out.reply(rid)["result"]["session"]
    assert wait_until(lambda: out.events("session_closed"))
    failed = out.events("session_failed")[0]
    assert failed["session"] == sid and "no such port" in failed["message"]


def test_window_commands_happen_after_the_answer(bridge):
    out = bridge.out
    rid = bridge.request("set_theme", name="light")
    assert out.reply(rid)["ok"] and not out.events("theme_changed")
    assert wait_until(lambda: out.events("theme_changed"))
    assert out.events("theme_changed")[-1]["theme"] == "light"
    rid = bridge.request("set_chrome", ribbon=False)
    assert wait_until(lambda: not bridge.widget.main_window._ribbon.isVisible())
    rid = bridge.request("open_local_terminal")
    sid = out.reply(rid)["result"]["session"]
    assert wait_until(lambda: out.events("session_opened"))
    assert out.events("session_opened")[-1]["kind"] == "local"
    bridge.request("close_session", session=sid)
    assert wait_until(lambda: out.events("session_closed"))


def test_confirm_close_is_answered_when_the_user_has(bridge, monkeypatch):
    from shellcentral.gui import main_window as mw
    monkeypatch.setattr(mw, "_ask", lambda box, close: False)
    rid = bridge.request("confirm_close")
    assert bridge.out.reply(rid) is None
    assert wait_until(lambda: bridge.out.reply(rid) is not None)
    assert bridge.out.reply(rid)["result"] is True                 # nothing was open


def test_log_lines_become_events(bridge):
    bridge.widget.main_window.log_panel.append("[OK] something happened")
    bridge._outbox.join()
    assert bridge.out.events("log")[-1]["text"] == "[OK] something happened"


def test_a_host_that_stopped_listening_ends_it(bridge):
    gone = []
    bridge.host_gone.connect(lambda: gone.append(True))
    bridge.out.broken = True
    bridge.send_event("log", text="x")
    bridge.send_event("log", text="y")                             # once is enough
    assert wait_until(lambda: gone == [True])


def test_shutdown_answers_then_closes_and_quits(bridge, monkeypatch, ssh_server):
    from PySide6.QtWidgets import QApplication
    quits = []
    monkeypatch.setattr(QApplication, "quit", lambda *a: quits.append(True))
    rid = bridge.request("connect_ssh", host="127.0.0.1", port=ssh_server.port,
                         username="u", password="good")
    assert wait_until(lambda: bridge.out.events("session_connected"))
    rid = bridge.request("shutdown", wait=5)
    assert bridge.out.reply(rid)["ok"]
    assert wait_until(lambda: quits == [True])
    assert bridge.widget.is_shut_down
    # the writer delivers on a thread of its own: the event may still be on
    # its way when quit is asked for
    assert wait_until(lambda: bridge.out.events("session_closed"))


# ------------------------------------------------------------------ the reference
def test_every_command_event_and_client_method_is_in_the_reference():
    """EMBEDDING.md is the contract for hosts in other languages: it cannot drift.
    Read from the source, not imported: this check also runs where PySide6 is not
    installed (the library and Python 3.8 CI jobs)."""
    import re
    from shellcentral.embed_client import NikShBridgeProcess
    with open(os.path.join(ROOT, "EMBEDDING.md"), encoding="utf-8") as fh:
        text = fh.read()
    with open(os.path.join(ROOT, "shellcentral", "gui", "control.py"), encoding="utf-8") as fh:
        source = fh.read()
    commands = re.findall(r"^    def cmd_([a-z_]+)\(", source, flags=re.M)
    events = set(re.findall(r'send_event\("([a-z_]+)"', source))
    methods = [n for n, v in vars(NikShBridgeProcess).items()
               if not n.startswith("_") and (callable(v) or isinstance(v, (property, classmethod)))]
    assert len(commands) > 25 and len(events) > 10
    missing = [n for n in commands + sorted(events) + methods if f"`{n}" not in text]
    assert not missing, f"not documented in EMBEDDING.md: {missing}"


# ------------------------------------------------------------------ a real child process
def _child_env():
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
    env["QT_QPA_PLATFORM"] = "offscreen"
    from pc_adb import no_adb_of_this_pc
    return no_adb_of_this_pc(env)


def test_a_child_takes_no_adb_of_this_pc(tmp_path, monkeypatch):
    """The NikShBridge this file, test_embed_edges and test_embed_host start has an ADB part: it runs no adb of this PC (pc_adb.py)."""
    from pc_adb import adb_of_this_pc, adb_taken
    adb_of_this_pc(tmp_path, monkeypatch)
    assert adb_taken(_child_env()) == [None, "5999"]


def _launch(**kwargs):
    from shellcentral.embed_client import NikShBridgeProcess
    command = os.environ.get("SHELLCENTRAL_TEST_EXE")
    return NikShBridgeProcess.launch(command=[command] if command else None,
                                  env=_child_env(), cwd=ROOT, **kwargs)


def test_child_process_end_to_end(ssh_server):
    pytest.importorskip("PySide6")
    from shellcentral.embed_client import NikShBridgeError
    gui = _launch(hide=["log_dock"], theme="light")
    try:
        assert gui.ready["protocol"] == 1 and gui.window
        assert gui.call("current_theme") == "light"
        sid = gui.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                              password="good", name="child")
        assert gui.wait_for("session_opened", sid)["kind"] == "ssh"
        gui.wait_for("session_connected", sid)
        gui.send_line(sid, "from-the-host")
        deadline = time.monotonic() + 15
        while "from-the-host" not in gui.screen_text(sid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert "from-the-host" in gui.screen_text(sid)
        assert gui.run(sid, "uname -s")["stdout"].strip() == "Linux"
        assert gui.sessions()[0]["session"] == sid
        with pytest.raises(NikShBridgeError, match="unknown theme") as info:
            gui.set_theme("neon")
        assert info.value.type == "ProtocolError"
        events = []
        gui.on_event(events.append)
        gui.close_session(sid)
        gui.wait_for("session_closed", sid)
        assert any(e["event"] == "session_closed" for e in events + gui.poll_events())
    finally:
        code = gui.close(wait=3)
    assert code == 0
    assert gui.wait_for("exited", timeout=5)
    with pytest.raises(NikShBridgeError, match="not running"):
        gui.call("ping")


def test_child_process_ends_when_the_host_hangs_up():
    pytest.importorskip("PySide6")
    gui = _launch()
    gui.process.stdin.close()                       # the host went away
    assert gui.process.wait(timeout=30) == 0


def test_a_window_handle_that_does_not_exist_is_reported():
    pytest.importorskip("PySide6")
    if os.name != "nt":
        pytest.skip("handle checking is Windows-only")
    from shellcentral.embed_client import NikShBridgeError
    with pytest.raises(NikShBridgeError, match="no window with handle 1234567"):
        _launch(parent=1234567)


def test_a_host_that_reads_slowly_never_blocks_the_ui(bridge):
    """Writes go through a queue: a full pipe must not freeze NikShBridge."""
    from shellcentral.gui import control
    import threading
    gate = threading.Event()
    written = []

    class Stuck(io.RawIOBase):
        def writable(self):
            return True

        def write(self, data):
            gate.wait(10)                    # a host that is not reading
            written.append(data)
            return len(data)
    bridge._out = Stuck()
    started = time.monotonic()
    for i in range(control._BACKLOG + 50):
        bridge.send_event("log", text=f"line {i}")
    bridge.send_event("theme_changed", theme="x")    # never dropped
    assert time.monotonic() - started < 5
    assert bridge._outbox.qsize() <= control._BACKLOG + 3
    gate.set()
    bridge.flush(10)
    assert b'"theme_changed"' in written[-1]


def test_a_child_that_cannot_start_is_reported():
    from shellcentral.embed_client import NikShBridgeError, NikShBridgeProcess
    with pytest.raises(NikShBridgeError, match="exited"):
        NikShBridgeProcess.launch(command=[sys.executable, "-c", "import sys; "
                                        "sys.stderr.write('broken install'); sys.exit(3)"],
                               timeout=20)


# ------------------------------------------------------------------ a real desktop (opt-in)
desktop = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("SHELLCENTRAL_DESKTOP_TESTS") != "1",
    reason="opens real windows: set SHELLCENTRAL_DESKTOP_TESTS=1 on a Windows desktop")


@desktop
def test_lives_inside_a_tk_window_and_follows_it(tmp_path):
    import ctypes
    import tkinter as tk
    from ctypes import wintypes
    from shellcentral.embed_client import NikShBridgeProcess
    user32 = ctypes.WinDLL("user32")
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

    def rect(handle):
        r = wintypes.RECT()
        user32.GetWindowRect(handle, ctypes.byref(r))
        return (r.left, r.top, r.right, r.bottom)

    root = tk.Tk()
    root.geometry("900x600+100+80")
    box = tk.Frame(root)
    box.pack(fill="both", expand=True, padx=12, pady=12)

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            root.update()
            time.sleep(0.01)
    pump(0.3)
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)
    env["PYTHONPATH"] = ROOT
    command = os.environ.get("SHELLCENTRAL_TEST_EXE")
    gui = NikShBridgeProcess.launch(parent=box.winfo_id(), env=env, cwd=ROOT,
                                 command=[command] if command else None)
    try:
        pump(1.0)
        assert user32.GetParent(gui.window) == box.winfo_id()
        assert rect(gui.window) == rect(box.winfo_id())
        root.geometry("1150x720+100+80")
        pump(1.0)
        assert rect(gui.window) == rect(box.winfo_id())
        gui.set_geometry(10, 20, 300, 200)
        pump(0.5)
        left, top = rect(box.winfo_id())[:2]
        assert rect(gui.window)[:2] == (left + 10, top + 20)
        gui.fill_parent()
        pump(0.5)
        assert rect(gui.window) == rect(box.winfo_id())
        sid = gui.open_local_terminal()
        gui.wait_for("session_opened", sid)
        pump(1.5)
        gui.send_line(sid, "echo inside-tk")
        deadline = time.time() + 15
        while "inside-tk" not in gui.screen_text(sid).split("echo inside-tk")[-1] \
                and time.time() < deadline:
            pump(0.1)
        assert "inside-tk" in gui.screen_text(sid).split("echo inside-tk")[-1]
    finally:
        root.destroy()                              # the host just closes its window
    assert gui.process.wait(timeout=30) == 0        # NikShBridge notices and ends cleanly
    assert gui.wait_for("parent_closed", timeout=5)


def test_open_saved_answers_with_the_open_session_when_set_to_go_to_it(bridge, ssh_server):
    """Settings › "A saved session that is open": go to it. A second open_saved
    answers with the open session's id: it comes to the front, nothing new
    opens, and nothing is reported failed or closed (it answered a new id,
    then session_failed and session_closed for it)."""
    from shellcentral.gui import settings
    out, win = bridge.out, bridge.widget.main_window
    win.store.save({"name": "board", "type": "ssh", "host": "127.0.0.1",
                    "port": ssh_server.port, "user": "u", "ignore_hostkey": True},
                   password="good")
    try:
        settings.save({"duplicate_session_action": "switch"})
        first = out.reply(bridge.request("open_saved", name="board"))["result"]["session"]
        assert wait_until(lambda: out.events("session_opened"))
        bridge.request("open_local_terminal")          # another tab in front
        assert wait_until(lambda: len(out.events("session_opened")) == 2)
        again = out.reply(bridge.request("open_saved", name="board"))["result"]
        assert again == {"session": first}
        assert wait_until(lambda: win.tabs.currentWidget() is win._open_named("board"))
        qt_pump(300)
        assert len(out.events("session_opened")) == 2
        assert not out.events("session_failed") and not out.events("session_closed")
        settings.save({"duplicate_session_action": "new"})
        # (connected first: the same request while it still connects is that one)
        assert wait_until(lambda: any(e["session"] == first
                                      for e in out.events("session_connected")))
        third = out.reply(bridge.request("open_saved", name="board"))["result"]["session"]
        assert third != first
        assert wait_until(lambda: len(out.events("session_opened")) == 3)
    finally:
        settings.save({"duplicate_session_action": "new"})
        win.store.delete("board")


# ------------------------------------------------------------------ open requests and the keyboard
def _ssh_args(ssh_server, **more):
    return dict(host="127.0.0.1", port=ssh_server.port, username="u", password="good",
                ignore_host_key=True, **more)


def test_an_opened_session_gets_the_keyboard_while_the_host_is_in_front(bridge, ssh_server,
                                                                       monkeypatch):
    """A host's Connect button kept the keyboard after its open request: Enter,
    pressed once to see the prompt, pressed that button again, and each press
    opened one more session (four in three seconds on a bench). An open request
    gives the new session the keyboard as activate does - only while the host's
    window is in front and ours is shown."""
    out, win = bridge.out, bridge.widget.main_window
    taken, front = [], [True]

    class Native:
        handle = None

        def may_take_keyboard(self):
            return front[0]

        def take_keyboard(self):
            taken.append(1)

    bridge.native = Native()
    activated = []
    monkeypatch.setattr(win, "activate_session_widget",
                        lambda page, *a, **k: activated.append(page))
    sid = out.reply(bridge.request("connect_ssh", **_ssh_args(ssh_server)))["result"]["session"]
    assert wait_until(lambda: out.events("session_opened"))
    assert wait_until(lambda: taken == [1], 5)
    assert activated and activated[-1] is bridge._by_id[sid]._page
    front[0] = False                     # the user works in another program
    bridge.request("open_local_terminal")
    assert wait_until(lambda: len(out.events("session_opened")) == 2)
    assert not wait_until(lambda: len(taken) > 1, 0.5)
    assert len(activated) == 1
    front[0] = True                      # a session the host opens in the background
    bridge.request("open_local_terminal", focus=False, twin=True)
    assert wait_until(lambda: len(out.events("session_opened")) == 3)
    assert not wait_until(lambda: len(taken) > 1, 0.5)
    assert "focus must be true or false" in out.reply(
        bridge.request("open_local_terminal", focus="no"))["error"]


def test_the_same_open_request_twice_at_once_opens_one_session(bridge, ssh_server):
    """The same open request again while the first is still connecting (a key
    held down, a button pressed twice) is answered with the first session's
    id. Once that one is connected, the same request opens a second on purpose."""
    out = bridge.out
    args = _ssh_args(ssh_server, name="board")
    first = out.reply(bridge.request("connect_ssh", **args))["result"]["session"]
    second = out.reply(bridge.request("connect_ssh", **args))["result"]["session"]
    assert second == first
    assert wait_until(lambda: out.events("session_connected"))
    assert not wait_until(lambda: len(out.events("session_opened")) > 1, 0.5)
    assert not out.events("session_failed")
    third = out.reply(bridge.request("connect_ssh", **args))["result"]["session"]
    assert third != first
    assert wait_until(lambda: len(out.events("session_opened")) == 2)


def test_the_same_open_request_two_seconds_later_opens_another(bridge, ssh_server, monkeypatch):
    """Past two seconds a request is a request: a second session opens even if
    the first is still connecting. Another name is another request at once."""
    from shellcentral.gui import control
    now = [1000.0]
    monkeypatch.setattr(control, "_clock", lambda: now[0])
    out = bridge.out
    first = out.reply(bridge.request("connect_ssh", **_ssh_args(ssh_server, name="a")))
    other = out.reply(bridge.request("connect_ssh", **_ssh_args(ssh_server, name="b")))
    assert other["result"]["session"] != first["result"]["session"]
    now[0] += 2.5
    later = out.reply(bridge.request("connect_ssh", **_ssh_args(ssh_server, name="a")))
    assert later["result"]["session"] not in (first["result"]["session"],
                                              other["result"]["session"])
    assert wait_until(lambda: len(out.events("session_opened")) == 3)


def test_the_twin_window_slides_and_a_twin_can_be_asked_for(bridge, ssh_server, monkeypatch):
    """A key held down asks again and again: each ask keeps the window open for
    two more seconds. Another password is another request; "twin" opens one."""
    from shellcentral.gui import control
    now = [1000.0]
    monkeypatch.setattr(control, "_clock", lambda: now[0])
    out = bridge.out
    args = _ssh_args(ssh_server, name="held")
    first = out.reply(bridge.request("connect_ssh", **args))["result"]["session"]
    now[0] += 1.5
    assert out.reply(bridge.request("connect_ssh", **args))["result"]["session"] == first
    now[0] += 1.5                        # 3 s after the first, 1.5 s after the last
    assert out.reply(bridge.request("connect_ssh", **args))["result"]["session"] == first
    other = dict(args, password="other")
    assert out.reply(bridge.request("connect_ssh", **other))["result"]["session"] != first
    asked = out.reply(bridge.request("connect_ssh", twin=True, **args))["result"]["session"]
    assert asked != first
    assert wait_until(lambda: len(out.events("session_opened")) == 3)


def test_after_a_failed_open_the_same_request_opens_again(bridge):
    """A session whose connect failed is no twin to wait for."""
    import socket
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()                       # nothing listens there: refused at once
    out = bridge.out
    args = dict(host="127.0.0.1", port=port, username="u", password="x", ignore_host_key=True)
    first = out.reply(bridge.request("connect_ssh", **args))["result"]["session"]
    assert wait_until(lambda: any(e["session"] == first for e in out.events("session_failed")), 60)
    again = out.reply(bridge.request("connect_ssh", **args))["result"]["session"]
    assert again != first


def test_the_keyboard_goes_only_to_a_shown_window_of_the_program_in_front():
    """_Win32.in_front: the host (or NikShBridge) is the program in front, and
    NikShBridge's window is shown and not minimized."""
    pytest.importorskip("PySide6")       # (the module imports Qt)
    from shellcentral.gui import control
    state = {"front": 1, "visible": True, "iconic": False}

    class User32:
        def GetForegroundWindow(self):
            return state["front"]

        def IsWindowVisible(self, handle):
            return state["visible"]

        def IsIconic(self, handle):
            return state["iconic"]

        def GetAncestor(self, handle, how):
            return {10: 1, 20: 1, 30: 30}.get(handle, handle)   # 10 ours, 20 the host's, in 1

    native = control._Win32.__new__(control._Win32)
    native._u = User32()
    assert native.in_front(10, 20)
    state["front"] = 99                  # another program is in front
    assert not native.in_front(10, 20)
    state["front"] = 30                  # our own owned window is in front
    assert native.in_front(30, 20)
    state.update(front=1, visible=False)
    assert not native.in_front(10, 20)   # hidden (the host shows another page)
    state.update(visible=True, iconic=True)
    assert not native.in_front(10, 20)   # minimized
    assert not control._NoNative().in_front(10, 20)


# ------------------------------------------------------------------ a host's parts of a session's name
_LABELS = dict(console="QNX", link="DIAG", project="board7", hu="bench unit 3 - premium")


def test_an_open_request_takes_the_parts_of_a_name_and_shows_them(bridge, ssh_server):
    """A host names a session from parts (console, how it is reached, the
    project, the unit): the tab's hover shows the unit, the address and when it
    opened; the host gets the parts back with the session."""
    out, win = bridge.out, bridge.widget.main_window
    reply = out.reply(bridge.request("connect_ssh", name="QNX · DIAG",
                                     **_ssh_args(ssh_server), **_LABELS))
    assert reply["ok"], reply
    sid = reply["result"]["session"]
    assert wait_until(lambda: out.events("session_opened"))
    row = next(r for r in out.reply(bridge.request("sessions"))["result"] if r["session"] == sid)
    assert {k: row.get(k) for k in _LABELS} == _LABELS
    page = bridge._by_id[sid]._page
    tip = win.tabs.tabToolTip(win.tabs.indexOf(page))
    assert "bench unit 3 - premium" in tip and "127.0.0.1" in tip and "opened " in tip
    assert "must be a string" in out.reply(bridge.request(
        "connect_ssh", console=5, **_ssh_args(ssh_server)))["error"]


def test_a_saved_log_is_named_from_the_parts(bridge, ssh_server, monkeypatch):
    """Save all output and the Logs page's Save propose project_console_link_date_time."""
    import re
    from shellcentral.gui import log_export
    asked = []
    monkeypatch.setattr(log_export, "ask_save_path",
                        lambda parent, title, base, first=None: asked.append(base) or ("", None))
    out = bridge.out
    sid = out.reply(bridge.request("connect_ssh", **_ssh_args(ssh_server), **_LABELS))["result"]["session"]
    plain = out.reply(bridge.request("connect_ssh", twin=True, **_ssh_args(ssh_server)))["result"]["session"]
    assert wait_until(lambda: len(out.events("session_opened")) == 2)
    page, other = bridge._by_id[sid]._page, bridge._by_id[plain]._page
    page.term.save_output()
    page.logs_tab._save()
    other.term.save_output()
    assert re.fullmatch(r"board7_QNX_DIAG_\d{4}-\d\d-\d\d_\d{4}", asked[0]), asked
    assert re.fullmatch(r"board7_QNX_DIAG_\d{4}-\d\d-\d\d_\d{4}", asked[1]), asked
    assert asked[2] == "terminal"


def test_each_open_request_of_the_client_lets_shell_central_to_the_front(monkeypatch):
    """hosting="owned": taking the keyboard for a new session needs NikShBridge's
    window in front, which only the program in front may allow (real windows:
    Enter after a host's button opened four sessions there, one with child)."""
    from shellcentral import embed_client
    client = embed_client.NikShBridgeProcess.__new__(embed_client.NikShBridgeProcess)
    allowed, sent = [], []
    monkeypatch.setattr(client, "allow_foreground", lambda: allowed.append(1), raising=False)
    monkeypatch.setattr(client, "call", lambda cmd, **args: sent.append((cmd, args))
                        or {"session": "s1"}, raising=False)
    client.connect_ssh("h", username="u")
    client.open_serial("COM3")
    client.open_serial_over_ssh("/dev/ttyS0", "h")
    client.open_saved("board")
    client.open_local_terminal()
    assert len(allowed) == 5
    client.open_local_terminal(focus=False)
    assert len(allowed) == 5 and sent[-1] == ("open_local_terminal", {"focus": False})



def test_the_hosts_window_in_front_raises_our_open_dialogs(qapp):
    """Child hosting: a click on the host put NikShBridge's dialog behind the
    host's window (real windows). When the host's window comes to the front, our
    visible dialogs are raised above it, without taking the keyboard; another
    program in front, a hidden dialog or our window in the host: nothing."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QDialog, QWidget
    from shellcentral.gui import control
    raised = []

    class Native:
        def root(self, handle):
            return {500: 77, 501: 77, 900: 99}.get(handle, handle)

        def raise_above(self, handle):
            raised.append(handle)

    inside, shown, hidden = QWidget(), QDialog(), QDialog()
    for widget in (inside, shown, hidden):
        widget.winId()
    shown.show()
    try:
        stub = SimpleNamespace(_gone=False, widget=inside, handle=500, _native=Native())
        stub._open_dialogs = lambda: control.NativeParent._open_dialogs(stub)
        control.NativeParent._host_in_front(stub, 501)          # the host's window
        assert raised == [int(shown.winId())]
        control.NativeParent._host_in_front(stub, 900)          # another program
        assert raised == [int(shown.winId())]
        # the host already in front, clicked: no event; the follow tick sees it above
        front, above = [501], [True]
        stub._native.foreground = lambda: front[0]
        stub._native.is_above = lambda upper, lower: above[0]
        control.NativeParent._keep_dialogs_above(stub)
        assert raised == [int(shown.winId())] * 2
        above[0] = False                                        # the dialog is on top
        control.NativeParent._keep_dialogs_above(stub)
        front[0] = 900                                          # another program in front
        above[0] = True
        control.NativeParent._keep_dialogs_above(stub)
        assert raised == [int(shown.winId())] * 2
    finally:
        for widget in (inside, shown, hidden):
            widget.close()
            widget.deleteLater()

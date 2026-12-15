"""NikShBridgeHost (shellcentral.embed_qt) and what the control channel offers a host
on top of the open / drive commands of test_control.py: start hints, saving
sessions, the window's parts and minimum, the menus, questions to the user, the end.
Offscreen; tests/test_real_windows.py has the native side."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QTimer                                    # noqa: E402
from PySide6.QtWidgets import (QApplication, QLineEdit, QMessageBox,  # noqa: E402
                               QTabWidget, QWidget)

import test_control                                                  # noqa: E402
from test_control import ROOT, _child_env, wait_until                # noqa: E402

bridge = test_control.bridge                    # the fixture


# ------------------------------------------------------------------ options
def test_the_start_options_go_through_and_back():
    from shellcentral.gui import options
    argv = ["--embed", "26", "--hosting", "owned", "--control", "stdio", "--layout", "compact",
            "--font-family", "Segoe UI", "--font-size", "9.5"]
    args = options.parse(argv)
    assert (args.hosting, args.layout, args.font_family, args.font_size) == \
        ("owned", "compact", "Segoe UI", 9.5)
    assert options.to_argv(args) == argv
    assert options.to_argv(options.parse(["--control", "stdio", "--frameless"])) == \
        ["--frameless", "--control", "stdio"]


@pytest.mark.parametrize("argv", [
    ["--layout", "compact"], ["--font-size", "10"], ["--font-family", "Arial"],
    ["--control", "stdio", "--hosting", "owned"], ["--embed", "26", "--hosting", "beside"],
    ["--embed", "26", "--control", "stdio", "--frameless"], ["--frameless"],
    ["--control", "stdio", "--font-size", "40"], ["--control", "stdio", "--font-size", "nan"],
    ["--control", "stdio", "--font-size", "big"], ["--control", "stdio", "--font-family", " "],
    ["--control", "stdio", "--font-family", "x; color: red"],
    ["--control", "stdio", "--layout", "tiny"]])
def test_wrong_start_options_are_refused(argv):
    from shellcentral.gui import options
    with pytest.raises(SystemExit):
        options.parse(argv)


def test_a_host_font_scales_the_style_and_never_the_terminal(qapp):
    from shellcentral.gui import settings, theme, vt100
    before = settings.load()
    plain, terminal = theme.stylesheet("dark"), vt100.terminal_font("Cascadia Mono", 11)
    theme.set_host_font("Arial", 8.4)
    try:
        sheet = theme.stylesheet("dark")
        assert "font-size: 8.4pt" in sheet and "font-size: 10.5pt" not in sheet
        assert theme.ui_font().family() == "Arial" and theme.ui_font().pointSizeF() == 8.4
        assert vt100.terminal_font("Cascadia Mono", 11) == terminal
        assert theme.room(24) == 24                      # rows never shrink
        theme.set_host_font(None, 12)
        assert theme.room(24) == 27 and "font-size: 12pt" in theme.stylesheet("dark")
    finally:
        theme.set_host_font()
    assert theme.stylesheet("dark") == plain
    assert settings.load() == before


def test_the_hosts_layout_is_for_this_run_only(qapp):
    from shellcentral.gui import settings
    from shellcentral.gui.embed import NikShBridgeWidget
    with pytest.raises(ValueError, match="unknown layout"):
        NikShBridgeWidget(layout="tiny")
    saved = settings.get("compact_ribbon")
    widget = NikShBridgeWidget(layout="compact")
    try:
        win = widget.main_window
        assert win.compact_layout() and widget.ui()["layout"] == "compact"
        win.set_compact_layout(False)                        # the user, in View > Layout
        assert widget.ui()["layout"] == "standard"
        assert widget.apply_settings({"compact_ribbon": True})["ok"]     # the host
        assert win.compact_layout() and settings.get("compact_ribbon") == saved
    finally:
        widget.shutdown()
        widget.deleteLater()


# ------------------------------------------------------------------ saved sessions
def result(bridge, cmd, **args):
    answer = bridge.out.reply(bridge.request(cmd, **args))
    assert answer["ok"], answer
    return answer["result"]


def refusal(bridge, cmd, **args):
    answer = bridge.out.reply(bridge.request(cmd, **args))
    assert not answer["ok"], answer
    return answer["error"]


@pytest.fixture()
def no_sessions(bridge):
    store = bridge.widget.main_window.store
    yield store
    for name in list(store.names()):
        store.delete(name)


def test_a_session_is_saved_without_the_vault(bridge, no_sessions, monkeypatch):
    changed = []
    for name in ("set_password", "delete_password"):
        monkeypatch.setattr("keyring." + name, lambda *a, n=name: changed.append(n))
    assert result(bridge, "save_session", kind="ssh", name=" bench 1 ", host="10.0.0.5",
                  username="root", port="2222", ignore_host_key=True) == {"name": "bench 1"}
    result(bridge, "save_session", kind="serial", name="console", device="COM7", baudrate=921600)
    result(bridge, "save_session", kind="serial_over_ssh", name="far", device="COM3",
           host="10.0.0.9", username="lab")
    assert result(bridge, "saved_sessions") == [
        {"name": "bench 1", "kind": "ssh", "host": "10.0.0.5", "device": None,
         "username": "root", "port": 2222},
        {"name": "console", "kind": "serial", "host": None, "device": "COM7",
         "username": None, "port": None},
        {"name": "far", "kind": "serial_over_ssh", "host": "10.0.0.9", "device": "COM3",
         "username": "lab", "port": 22}]
    assert not changed
    panel = bridge.widget.main_window._sessions_panel
    assert [item.data(0x0100) for item in panel.saved_items()] == ["bench 1", "console", "far"]
    saved = no_sessions.get("bench 1")
    assert saved["ignore_hostkey"] is True and "password" not in json.dumps(saved)


def test_what_save_session_refuses(bridge, no_sessions):
    good = dict(kind="ssh", name="b", host="10.0.0.5")
    assert "stores no password" in refusal(bridge, "save_session", password="x", **good)
    assert "stores no password" in refusal(bridge, "save_session", jump_password="x", **good)
    assert "kind must be one of" in refusal(bridge, "save_session", **dict(good, kind="telnet"))
    assert "needs a name" in refusal(bridge, "save_session", **dict(good, name="  "))
    assert "host must not be empty" in refusal(bridge, "save_session", **dict(good, host=""))
    assert "port" in refusal(bridge, "save_session", port=0, **good)
    assert "baudrate" in refusal(bridge, "save_session", baudrate=9600, **good)
    assert "true or false" in refusal(bridge, "save_session", overwrite="yes", **good)
    assert result(bridge, "saved_sessions") == []
    result(bridge, "save_session", **good)
    assert "saved already" in refusal(bridge, "save_session", **good)
    result(bridge, "save_session", overwrite=True, username="root", **good)
    assert [s["username"] for s in result(bridge, "saved_sessions")] == ["root"]


def test_a_stored_password_is_never_sent_to_another_machine(bridge, no_sessions):
    """Overwriting leaves the vault alone, so a session saved with a password must
    not be pointed at another machine: the next open would log in there with it."""
    store = no_sessions
    store.save({"name": "b", "type": "ssh", "host": "10.0.0.5", "port": 22, "user": "root",
                "icon": "X"}, password="secret")
    same = dict(kind="ssh", name="b", host="10.0.0.5", username="root", overwrite=True)
    result(bridge, "save_session", quick_commands=["uptime"], **same)
    assert store.password("b") == "secret" and store.get("b")["icon"] == "X"
    assert "another machine or user" in refusal(bridge, "save_session",
                                                **dict(same, host="10.0.0.6"))
    assert store.get("b")["host"] == "10.0.0.5" and store.password("b") == "secret"


# ------------------------------------------------------------------ the window
def test_ui_tells_the_parts_and_the_minimum(bridge):
    ui = result(bridge, "ui")
    assert ui["menu_bar"] and ui["sidebar"] and ui["layout"] == "standard"
    assert ui["theme"] == bridge.widget.current_theme()
    assert ui["min_width_px"] > 0 and ui["min_height_px"] > 0 and ui["pixel_ratio"] > 0
    bridge.request("set_chrome", menu_bar=False, sidebar=False)
    assert wait_until(lambda: not result(bridge, "ui")["menu_bar"])
    assert result(bridge, "ui")["sidebar"] is False


def test_a_changed_minimum_is_told_once(bridge):
    bridge.widget.show()
    bridge.watch_minimum()
    wait_until(lambda: False, 0.3)
    told = len(bridge.out.events("min_size"))
    bridge.widget.main_window.centralWidget().setMinimumWidth(1500)
    assert wait_until(lambda: len(bridge.out.events("min_size")) > told, 5)
    wait_until(lambda: False, 0.3)
    events = bridge.out.events("min_size")
    assert len(events) == told + 1 and events[-1]["min_width"] >= 1500
    assert events[-1]["min_width_px"] == result(bridge, "ui")["min_width_px"]


def test_the_menus_with_their_state(bridge):
    menus = result(bridge, "menus")
    assert [m["text"] for m in menus][:3] == ["File", "Edit", "View"]
    view = next(m for m in menus if m["text"] == "View")
    layout = next(i for i in view["items"] if i.get("text") == "Layout")["items"]
    assert [i["checked"] for i in layout] == [True, False]
    everything = [i for m in menus for i in m["items"] if "name" in i]
    assert {"session", "local", "settings"} <= {i["name"] for i in everything}
    assert all(i["name"] and isinstance(i["enabled"], bool) for i in everything)
    # by its place in the menus, and the change is told
    bridge.request("trigger_action", name=layout[1]["name"])
    assert wait_until(lambda: bridge.out.events("actions_changed"), 5)
    view = next(m for m in result(bridge, "menus") if m["text"] == "View")
    layout = next(i for i in view["items"] if i.get("text") == "Layout")["items"]
    assert [i["checked"] for i in layout] == [False, True]
    assert "nothing at" in refusal(bridge, "trigger_action", name="menu:File/Nope")


def test_a_question_to_the_user_is_told_before_and_after(bridge):
    bridge.widget.show()

    def ask():
        QTimer.singleShot(400, lambda: QApplication.activeModalWidget().reject())
        QMessageBox.question(bridge.widget, "A title", "Really?")
    QTimer.singleShot(0, ask)
    assert wait_until(lambda: len(bridge.out.events("waiting_for_user")) == 2, 10)
    before, after = bridge.out.events("waiting_for_user")
    assert before == {"event": "waiting_for_user", "waiting": True, "title": "A title",
                      "text": "Really?"}
    assert after == {"event": "waiting_for_user", "waiting": False}


def test_confirm_close_tells_what_is_open_and_need_not_ask(bridge, monkeypatch):
    from shellcentral.gui.localshell import available_shells
    asked = []
    monkeypatch.setattr(bridge.widget, "confirm_close", lambda: asked.append(1) or True)

    def answer(**args):
        rid = bridge.request("confirm_close", **args)
        assert wait_until(lambda: bridge.out.reply(rid))
        return bridge.out.reply(rid)["result"]
    assert answer(ask=False, detail=True) == {"ok": True, "asked": False, "sessions": [],
                                              "unsaved_editors": 0}
    sid = result(bridge, "open_local_terminal")["session"]
    assert wait_until(lambda: bridge.out.events("session_opened"))
    told = answer(ask=False, detail=True)
    assert told["ok"] is False and not told["asked"]
    assert [(s["session"], s["name"]) for s in told["sessions"]] == [(sid, available_shells()[0])]
    assert answer(ask=False) is False and not asked
    assert answer() is True and asked == [1]              # as it always answered


def test_an_open_session_is_renamed(bridge):
    sid = result(bridge, "open_local_terminal")["session"]
    assert wait_until(lambda: bridge.out.events("session_opened"))
    result(bridge, "rename_session", session=sid, name=" Board A ")
    assert wait_until(lambda: bridge.out.events("session_renamed"))
    assert bridge.out.events("session_renamed")[0]["name"] == "Board A"
    assert result(bridge, "sessions")[0]["name"] == "Board A"
    tabs = bridge.widget.main_window.tabs
    assert tabs.tabText(tabs.currentIndex()).strip() == "Board A"
    assert "not empty" in refusal(bridge, "rename_session", session=sid, name=" ")


def test_closing_comes_once_and_before_the_sessions_end(bridge, monkeypatch):
    from shellcentral.gui import control
    monkeypatch.setattr(control.QApplication, "quit", lambda: None)
    result(bridge, "open_local_terminal")
    assert wait_until(lambda: bridge.out.events("session_opened"))
    bridge.finish(0)
    bridge.finish(0)
    bridge._say_exited()
    bridge._outbox.join()
    names = [m["event"] for m in bridge.out.events()]
    assert names.count("closing") == 1
    assert names.index("closing") < names.index("session_closed") < names.index("exited")


def test_ping_names_the_features(bridge):
    assert {"save_session", "ui", "menus", "closing"} <= set(result(bridge, "ping")["features"])


# ------------------------------------------------------------------ the host widget
class _Told:
    def __init__(self, view):
        self.events, self.order, self.crashes, self.failures = [], [], [], []
        self.settings, self.minimums = [], []
        view.started.connect(lambda: self.order.append("started"))
        view.failed.connect(lambda why: (self.order.append("failed"), self.failures.append(why)))
        view.finished.connect(lambda: self.order.append("finished"))
        view.crashed.connect(lambda code, detail: (self.order.append("crashed"),
                                                   self.crashes.append((code, detail))))
        view.event_received.connect(self.events.append)
        view.settings_changed.connect(self.settings.append)
        view.minimum_changed.connect(lambda w, h: self.minimums.append((w, h)))

    def names(self):
        return [e["event"] for e in self.events]


@pytest.fixture()
def view(qapp, tmp_path):
    """Makes hosts. Offscreen no native window can be given to the process, so
    each NikShBridge is one of its own (the commands and the end are the same)."""
    from shellcentral import embed_qt
    from shellcentral.embed_client import NikShBridgeProcess
    real, made = NikShBridgeProcess.launch, []
    patch = pytest.MonkeyPatch()
    patch.setattr(NikShBridgeProcess, "launch", classmethod(
        lambda cls, parent=None, *, hosting=None, **kw: real(None, cwd=ROOT, **kw)))

    def make(**options):
        options.setdefault("env", dict(_child_env(), SHELLCENTRAL_HOME=str(tmp_path / "state"),
                                       PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring"))
        widget = embed_qt.NikShBridgeHost(**options)
        told = _Told(widget)
        made.append(widget)
        return widget, told
    yield make
    for widget in made:
        try:
            widget.stop()
            wait_until(lambda w=widget: not w.is_running, 30)
            widget.deleteLater()
        except RuntimeError:                     # the test deleted it
            pass
    patch.undo()


def test_a_host_from_the_start_to_stop(view):
    widget, told = view(layout="compact", theme="light", font_size=9)
    assert not widget.is_running and widget.client is None
    widget.show()                                # (that starts it)
    assert wait_until(lambda: told.order, 60), told.failures
    assert told.order == ["started"]
    assert wait_until(told.names, 5) and told.names()[0] == "ready"     # (from another thread)
    assert wait_until(lambda: told.minimums, 10)
    assert told.minimums[-1] == widget.nikshbridge_minimum
    client = widget.client
    assert (client.ui()["layout"], client.ui()["theme"]) == ("compact", "light")
    assert "ui" in client.features
    assert client.settings()["compact_ribbon"] is False       # shown, not saved
    key = next(f["key"] for f in client.settings_schema()["sections"][0]["fields"]
               if f["type"] == "int")
    assert client.apply_settings({key: 13})["ok"]
    assert wait_until(lambda: [key] in told.settings, 10)
    assert client.settings()[key] == 13
    assert client.run_settings_action("test_jump_host")["message"] == "No jump host is set."
    assert client.save_session("ssh", "b", host="10.0.0.5") == "b"
    assert client.saved_sessions()[0]["host"] == "10.0.0.5"
    assert client.confirm_close(ask=False)["ok"] is True
    assert client.menus()[0]["text"] == "File"
    widget.stop()
    assert wait_until(lambda: "finished" in told.order, 30)
    assert told.order == ["started", "finished"] and not told.crashes
    assert told.names().count("exited") == 1 and "closing" in told.names()
    assert told.events[-1] == {"event": "exited", "exit_code": 0, "asked": True}
    assert widget.client is None and client.exit_code == 0
    widget.hide()
    widget.show()                                # a stopped one stays stopped
    assert not widget.is_running


def test_a_crash_is_told_once_and_restart_brings_it_back(view):
    widget, told = view()
    widget.resize(700, 500)
    widget.show()
    assert wait_until(lambda: widget.client, 60), told.failures
    first = widget.client
    first.process.kill()                         # not through the client: a surprise
    assert wait_until(lambda: "finished" in told.order, 30)
    assert told.order == ["started", "crashed", "finished"]
    assert told.crashes[0][1].startswith("exit code")
    assert told.events[-1]["asked"] is False
    assert widget._page.isVisible() and "ended unexpectedly" in widget._page.text.text()
    wait_until(lambda: False, 0.5)
    assert not widget.is_running                 # never by itself
    widget._page.button.click()
    assert wait_until(lambda: told.order.count("started") == 2, 60)
    assert not widget._page.isVisible() and widget.client is not first
    widget.restart()                             # while it runs: asked for, no crash
    assert wait_until(lambda: told.order.count("started") == 3, 60)
    assert len(told.crashes) == 1


def test_a_native_crash_leaves_its_record(view):
    """An access violation in the process: the exit code, named, and where every
    thread was (crash.log) reach the host."""
    code = ("import sys, faulthandler; from shellcentral.gui import control\n"
            "control.ControlBridge.cmd_ping = lambda self, rid: faulthandler._read_null()\n"
            "from shellcentral.gui.app import main; sys.exit(main())")
    widget, told = view(command=[sys.executable, "-c", code], show_crash_page=False)
    widget.start()
    assert wait_until(lambda: widget.client, 60), told.failures
    widget.client.call_async("ping")
    assert wait_until(lambda: "finished" in told.order, 30)
    number, detail = told.crashes[0]
    if os.name == "nt":
        assert number == -1073741819 and "0xC0000005 (access violation)" in detail
    assert "crash.log" in detail and "cmd_ping" not in detail.splitlines()[0]
    assert "most recent call first" in detail
    assert widget._page is None


def test_a_start_that_fails_says_why(view):
    widget, told = view(command=[sys.executable, "-c",
                                 "import sys; sys.stderr.write('broken install'); sys.exit(3)"])
    widget.show()
    assert wait_until(lambda: told.order, 30)
    assert told.order == ["failed"] and "broken install" in told.failures[0]
    assert widget._page.isVisible() and not widget.is_running
    widget, told = view(exe=os.path.join(ROOT, "no such.exe"))
    widget.start()
    assert wait_until(lambda: told.order, 30) and told.order == ["failed"]


def test_stopping_or_deleting_while_it_starts_leaves_nothing(view):
    widget, told = view()
    widget.start()
    widget.stop()
    assert wait_until(lambda: "finished" in told.order, 60)
    assert told.order == ["finished"]
    widget, told = view()
    started = []
    widget.started.connect(lambda: started.append(widget.client))
    widget.start()
    assert wait_until(lambda: started, 60)
    process = started[0].process
    widget.deleteLater()
    assert wait_until(lambda: process.poll() is not None, 30) and process.poll() == 0


def test_wrong_options_are_refused_at_once(qapp):
    from shellcentral.embed_qt import NikShBridgeHost
    for options in ({"hosting": "beside"}, {"layout": "tiny"},
                    {"command": ["a"], "exe": "b"}):
        with pytest.raises(ValueError):
            NikShBridgeHost(**options)


def test_the_host_module_brings_no_gui_and_takes_the_hosts_qt():
    code = ("import sys, PySide6.QtCore; import shellcentral.embed_qt as e;"
            "assert not [m for m in sys.modules if m.startswith('shellcentral.gui')];"
            "print(e.BINDING)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         timeout=60)
    assert out.stdout.strip() == "PySide6", out.stderr


def test_the_example_host_runs(view, qapp):
    import importlib.util
    path = os.path.join(ROOT, "examples", "embed_host_qt.py")
    spec = importlib.util.spec_from_file_location("embed_host_qt", path)
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    widget, _told = view()
    window = example.HostWindow(view=widget)
    window.show()
    assert wait_until(lambda: "ready" in window.status.text(), 60), window.status.text()
    assert isinstance(window.centralWidget(), QWidget) and window.findChild(QTabWidget)
    assert window.findChild(QLineEdit)
    window.close()
    assert wait_until(lambda: not widget.is_running, 30)


# ------------------------------------------------------------------ the end, for certain
def test_a_stuck_window_thread_does_not_outlive_the_host():
    """The host goes while NikShBridge's window thread hangs: the process ends."""
    code = ("import sys, time; from shellcentral.gui import control\n"
            "control._QUIT_WAIT, control._END_LIMIT = 0.5, 1.0\n"
            "control.ControlBridge.cmd_ping = lambda self, rid: time.sleep(600)\n"
            "from shellcentral.gui.app import main; sys.exit(main())")
    from shellcentral.embed_client import NikShBridgeProcess
    gui = NikShBridgeProcess.launch(command=[sys.executable, "-c", code], env=_child_env(),
                                     cwd=ROOT)
    gui.call_async("ping")
    time.sleep(0.5)
    gui.process.stdin.close()
    assert gui.process.wait(timeout=20) == 70
    assert gui.wait_for("exited", timeout=5)["exit_code"] == 70


# ------------------------------------------------------------------ the command line
@pytest.fixture()
def cli(qapp, capsys):
    from shellcentral import cli as module
    from shellcentral.gui import settings
    before = settings.load()

    def run(*argv):
        code = module.main(["settings", *argv])
        out = capsys.readouterr()
        return code, out.out.strip(), out.err.strip()
    yield run
    settings.save(before)


def test_settings_from_the_command_line(cli):
    assert cli("set", "term_font_size", "14") == (0, "term_font_size = 14", "")
    assert cli("get", "term_font_size")[1] == "14"
    assert cli("set", "highlight_keywords", "off")[0] == 0
    values = json.loads(cli("list", "--json")[1])
    assert values["term_font_size"] == 14 and values["highlight_keywords"] is False
    assert cli()[1].startswith("theme")
    assert cli("set", "machines", '[{"host": "10.0.0.20"}]')[0] == 0
    assert json.loads(cli("get", "machines")[1])[0]["host"] == "10.0.0.20"
    for wrong in (("set", "term_font_size", "99"), ("set", "term_font_size", "big"),
                  ("set", "theme", "neon"), ("set", "nope", "1"), ("get", "nope"),
                  ("set", "theme"), ("set", "highlight_keywords", "perhaps")):
        code, _out, err = cli(*wrong)
        assert code == 2 and err.startswith("ERROR"), wrong


def test_a_password_is_never_printed_or_taken_as_an_argument(cli, monkeypatch):
    from shellcentral.credentials import Secret
    from shellcentral.gui import settings
    assert "not taken from the command line" in cli("set", "jump_password", "hunter2")[2]
    monkeypatch.setattr("shellcentral.cli.prompt_password", lambda *a: Secret("hunter2"))
    assert cli("set", "jump_password") == (0, "jump_password = (set)", "")
    assert settings.jump_password() == "hunter2"
    monkeypatch.setattr("sys.stdin", io.StringIO("other3\n"))
    assert cli("set", "jump_password", "--password-stdin")[0] == 0
    assert settings.jump_password() == "other3"
    assert "other3" not in cli("list")[1] + cli("list", "--json")[1] + cli(
        "get", "jump_password")[1]
    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    assert cli("set", "jump_password", "--password-stdin")[1] == "jump_password = (not set)"


def test_settings_need_no_qt():
    code = ("import sys\nclass No:\n def find_spec(self, n, p=None, t=None):\n"
            "  if n.split('.')[0] in ('PySide6', 'shiboken6'): raise ImportError(n)\n"
            "sys.meta_path.insert(0, No())\n"
            "from shellcentral import cli; sys.exit(cli.main(['settings', 'get', 'theme']))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0 and out.stdout.strip() in ("dark", "light"), out.stderr

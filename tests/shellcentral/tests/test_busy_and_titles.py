"""What a host learns of each open session, and when.

* Two sessions of one name (a second one asked for with ``twin``) came out of
  ``sessions`` and ``confirm_close`` with the same name and address: a host's
  own close question could not tell them apart. Each row now has ``title``,
  the tab's own name ("name (2)").
* ``busy`` named running copies only. A command still at work counts now where
  that is known for sure: a program a local terminal's shell started, and a
  host's ``run`` under way. A command typed into an SSH or serial terminal is
  not known and not named. NikShBridge's own close question names them too.
* Nothing told a host that ``busy`` changed: ``session_busy`` does, when a copy
  or a command starts or ends (not for a copy's progress).
* The flags must be JSON true / false, and the host doc did not say so."""
from __future__ import annotations

import io
import json
import os
import re
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PROGRAMS_KNOWN = sys.platform == "win32" or os.path.isdir("/proc")


def wait_until(predicate, timeout=20.0):
    from PySide6.QtCore import QEventLoop, QTimer
    if predicate():
        return True
    deadline = time.monotonic() + timeout
    loop, timer = QEventLoop(), QTimer()

    def look():
        if predicate() or time.monotonic() >= deadline:
            loop.quit()
    timer.timeout.connect(look)
    timer.start(15)
    loop.exec()
    timer.stop()
    return bool(predicate())


class _Out(io.RawIOBase):
    def __init__(self):
        self.lines = []

    def writable(self):
        return True

    def write(self, data):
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
        b._outbox.join()
        return rid
    b.request, b.out = request, out
    yield b
    widget.shutdown()
    assert qtutil.wait_for_teardowns(10)
    assert wait_until(lambda: not qtutil._PARKED, 30)
    theme.set_active(None)
    settings.save(before)
    widget.deleteLater()


def _ssh_args(ssh_server, **more):
    return dict(host="127.0.0.1", port=ssh_server.port, username="u", password="good",
                ignore_host_key=True, **more)


def _rows(bridge):
    bridge._outbox.join()
    return bridge.out.reply(bridge.request("sessions"))["result"]


# ------------------------------------------------------------------ title
def test_a_second_session_of_one_name_has_a_title_of_its_own(bridge, ssh_server):
    out = bridge.out
    first = out.reply(bridge.request("connect_ssh", name="Twin · DIAG",
                                     **_ssh_args(ssh_server)))["result"]["session"]
    assert wait_until(lambda: out.events("session_connected"))
    second = out.reply(bridge.request("connect_ssh", name="Twin · DIAG", twin=True,
                                      **_ssh_args(ssh_server)))["result"]["session"]
    assert second != first
    assert wait_until(lambda: len(out.events("session_opened")) == 2)
    opened = {e["session"]: e for e in out.events("session_opened")}
    assert opened[first]["title"] == "Twin · DIAG"
    assert opened[second]["title"] == "Twin · DIAG (2)"
    rows = {r["session"]: r for r in _rows(bridge)}
    assert rows[first]["name"] == rows[second]["name"] == "Twin · DIAG"   # (as before)
    assert (rows[first]["title"], rows[second]["title"]) == ("Twin · DIAG", "Twin · DIAG (2)")
    rid = bridge.request("confirm_close", ask=False, detail=True)
    assert wait_until(lambda: out.reply(rid) is not None)
    titles = sorted(r["title"] for r in out.reply(rid)["result"]["sessions"])
    assert titles == ["Twin · DIAG", "Twin · DIAG (2)"]


def test_a_renamed_session_has_its_new_title(bridge, ssh_server):
    out = bridge.out
    sid = out.reply(bridge.request("connect_ssh", name="board",
                                   **_ssh_args(ssh_server)))["result"]["session"]
    assert wait_until(lambda: out.events("session_opened"))
    bridge.request("rename_session", session=sid, name="board, left")
    assert wait_until(lambda: out.events("session_renamed"))
    assert next(r for r in _rows(bridge) if r["session"] == sid)["title"] == "board, left"


# ------------------------------------------------------------------ a host's run
def test_a_run_under_way_is_busy_and_the_host_is_told(bridge, ssh_server):
    out = bridge.out
    sid = out.reply(bridge.request("connect_ssh", name="board",
                                   **_ssh_args(ssh_server)))["result"]["session"]
    assert wait_until(lambda: out.events("session_connected"))
    rid = bridge.request("run", session=sid, command="hang", timeout=3)
    assert wait_until(lambda: out.events("session_busy"), 5)
    assert out.events("session_busy")[0] == {"event": "session_busy", "session": sid,
                                             "busy": ["board, run: hang"]}
    assert next(r for r in _rows(bridge) if r["session"] == sid)["busy"] == ["board, run: hang"]
    assert wait_until(lambda: out.reply(rid) is not None, 30)
    assert wait_until(lambda: len(out.events("session_busy")) == 2, 5)
    assert out.events("session_busy")[1]["busy"] == []
    assert next(r for r in _rows(bridge) if r["session"] == sid)["busy"] == []


# ------------------------------------------------------------------ the event
def test_session_busy_is_told_when_a_copy_starts_and_ends_not_for_its_progress(bridge,
                                                                                monkeypatch):
    out, win = bridge.out, bridge.widget.main_window
    sid = out.reply(bridge.request("open_local_terminal"))["result"]["session"]
    assert wait_until(lambda: out.events("session_opened"))
    real, copies = win.session_rows, []
    monkeypatch.setattr(win, "session_rows",
                        lambda: [dict(r, busy=r["busy"] + list(copies)) for r in real()])
    copies.append("T, Files: ota.tar to /mnt/data (10 %)")
    assert wait_until(lambda: out.events("session_busy"), 5)
    assert out.events("session_busy") == [{"event": "session_busy", "session": sid,
                                           "busy": ["T, Files: ota.tar to /mnt/data (10 %)"]}]
    copies[0] = "T, Files: ota.tar to /mnt/data (55 %)"
    assert not wait_until(lambda: len(out.events("session_busy")) > 1, 1.5)
    copies.clear()
    assert wait_until(lambda: len(out.events("session_busy")) == 2, 5)
    assert out.events("session_busy")[1]["busy"] == []


def test_the_features_name_what_is_new(bridge):
    from shellcentral.gui import control
    assert {"session_title", "busy_commands", "busy_event"} <= set(control.FEATURES)


# ------------------------------------------------------------------ local programs
def _long_command():
    """A command that runs for about five seconds and ends by itself (a Ctrl+C
    may not reach it where the tests were started without a console)."""
    return (b"ping -n 6 127.0.0.1\r", "ping.exe") if sys.platform == "win32" \
        else (b"sleep 5\n", "sleep")


def _quiet(shell, spell=1.5, limit=30.0):
    """Wait until *shell* has run nothing of its own for *spell* s in a row. A
    shell's start-up runs programs (cmd's chcp, `groups` from a Linux system's
    bashrc), and one look that found none came before them."""
    deadline = time.monotonic() + limit
    since = None
    while time.monotonic() < deadline:
        if shell.programs():
            since = None
        elif since is None:
            since = time.monotonic()
        elif time.monotonic() - since >= spell:
            return True
        time.sleep(0.1)
    return False


def test_a_quiet_shell_is_quiet_for_a_while_not_for_one_look():
    """(Shell Central's CI on Linux, 21.12.: the first look found nothing, then the shell's
    start-up ran `groups`, and the test below took it for its own command.)"""
    looks = [[], ["groups"], ["groups"], []]

    class Shell:
        def programs(self):
            return looks.pop(0) if looks else []
    assert _quiet(Shell(), spell=0.3, limit=5)
    assert looks == []                   # it looked past the one empty look


@pytest.mark.skipif(not _PROGRAMS_KNOWN, reason="programs are read on Windows and Linux")
def test_a_program_the_local_shell_started_is_named_while_it_runs():
    from shellcentral.gui.localshell import LocalShell
    shell = LocalShell()
    shell.start()
    drained = threading.Thread(target=lambda: [None for _ in iter(shell.read, None)],
                               daemon=True)
    drained.start()
    command, program = _long_command()
    try:
        assert _quiet(shell, limit=30), shell.programs()     # (its own start-up)
        shell.write(command)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and program not in [p.lower() for p in shell.programs()]:
            time.sleep(0.2)
        assert program in [p.lower() for p in shell.programs()]
        assert _quiet(shell, limit=30), shell.programs()     # (it ends by itself)
    finally:
        shell.close()
    assert shell.programs() == []        # (closed)


@pytest.mark.skipif(not _PROGRAMS_KNOWN, reason="programs are read on Windows and Linux")
def test_a_local_terminal_row_names_its_running_program(bridge):
    out, win = bridge.out, bridge.widget.main_window
    sid = out.reply(bridge.request("open_local_terminal"))["result"]["session"]
    assert wait_until(lambda: out.events("session_opened"))
    page = bridge._by_id[sid].widget
    title = win.tabs.tabText(win.tabs.indexOf(page))
    command, program = _long_command()
    assert wait_until(lambda: page.shell is not None and page.shell.alive)
    page._on_keys(command)

    def named():
        row = next(r for r in win.session_rows() if r["page"] is page)
        return [c.lower() for c in row["commands"]] == [f"{title}, {program}".lower()]
    assert wait_until(named, 30)
    row = next(r for r in win.session_rows() if r["page"] is page)
    assert row["busy"] == row["copies"] + row["commands"] and row["copies"] == []
    assert wait_until(lambda: any(e["session"] == sid and e["busy"]
                                  for e in out.events("session_busy")), 5)
    assert wait_until(lambda: not next(r for r in win.session_rows()      # (it ends)
                                       if r["page"] is page)["commands"], 30)
    assert wait_until(lambda: out.events("session_busy")[-1]["busy"] == [], 5)


# ------------------------------------------------------------------ the close question
def test_the_close_question_names_running_commands(qapp):
    from shellcentral.gui import main_window as mw
    rows = [{"name": "Twin · DIAG", "kind": "SSH", "address": "root@10.0.0.2", "now": "connected",
             "copies": ["Twin · DIAG, Files: log.tgz to C:\\logs (40 %)"], "commands": [],
             "busy": ["Twin · DIAG, Files: log.tgz to C:\\logs (40 %)"]},
            {"name": "Local shell", "kind": "Local shell", "address": "this PC", "now": "open",
             "copies": [], "commands": ["Local shell, python.exe"],
             "busy": ["Local shell, python.exe"]}]
    box, _quit, _cancel = mw._close_box(None, "Quit NikShBridge", rows, [])
    text = box.text()
    assert "1 copy still running: Twin · DIAG, Files: log.tgz to C:\\logs (40 %)" in text
    assert "1 command still running: Local shell, python.exe" in text
    assert text.index("1 copy still running") < text.index("1 command still running")
    rows[1]["commands"] = rows[1]["busy"] = ["Local shell, python.exe", "Local shell, ping.exe"]
    box, _quit, _cancel = mw._close_box(None, "Close", rows, [])
    assert "2 commands still running: Local shell, python.exe; Local shell, ping.exe" in box.text()


# ------------------------------------------------------------------ the host doc
def test_the_host_doc_says_which_arguments_are_json_booleans():
    pytest.importorskip("PySide6")
    from shellcentral.gui import control
    with open(os.path.join(ROOT, "shellcentral", "gui", "control.py"), encoding="utf-8") as f:
        flags = set(re.findall(r'_flag\(\s*"(\w+)"', f.read())) | set(control._OPEN_FLAGS)
    with open(os.path.join(ROOT, "EMBEDDING.md"), encoding="utf-8") as f:
        doc = f.read()
    said = next((p for p in doc.split("\n\n") if "JSON `true` / `false`" in p), "")
    assert said, "EMBEDDING.md says nowhere which arguments are JSON true / false"
    assert "must be true or false" in said
    for name in sorted(flags):
        assert f"`{name}`" in said, name
    events = doc[doc.index("### Events"):doc.index("### Ending it")]
    assert "| `session_busy` |" in events
    for word in ("`title`", "`busy`", "`address`"):
        assert word in doc[doc.index("| `sessions` |"):].split("\n")[0], word
    for feature in ("session_title", "busy_commands", "busy_event"):
        assert f"`{feature}`" in doc, feature

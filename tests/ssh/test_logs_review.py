"""The Logs page at its edges: which process Stop may end, what a look at the
target that failed leaves behind, shells that are not POSIX, huge lines, and
who lets go of a worker when a session closes or connects again."""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
import time

import pytest

pytest.importorskip("PySide6")

from test_logs_sources import (SHELLS, following, in_shell, page, profile_home, qnx,  # noqa: E402,F401
                               run, unit, wait_until, without_etc)
from sshserver import LogTarget  # noqa: E402

from shellcentral.core import SSHHandler  # noqa: E402
from shellcentral.gui import log_sources  # noqa: E402

BEGIN, END = "shellcentral-target-begin\n", "shellcentral-target-end\n"
each_shell = pytest.mark.parametrize("shell", SHELLS, ids=os.path.basename)


class Answer:
    def __init__(self, stdout):
        self.stdout = stdout


class Target:
    """A handler whose looks are scripted: the answers in turn, an exception
    among them is raised."""
    known_os = "linux"

    def __init__(self, execs=(), logins=()):
        self.execs, self.logins = list(execs), list(logins)
        self.asked = []

    def _next(self, kind, answers, script):
        self.asked.append((kind, script))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Answer(answer)

    def run(self, script, **_more):
        return self._next("exec", self.execs, script)

    def run_login(self, script, **_more):
        return self._next("login", self.logins, script)


def look(uname=0, system="QNX"):
    return f"{BEGIN}uname {uname}\nos {system}\n{END}"


# ---------------------------------------------------------------- which process Stop ends
def test_only_the_line_of_this_start_names_the_process(qapp):
    """A log may hold such a line too (another page's output, saved)."""
    from shellcentral.gui.logs_tab import _LogThread
    sent = []

    class Handler:
        def iter_lines(self, command, _status=None, **_more):
            sent.append(command)
            tag = command.partition("#shellcentral-logs")[2].partition(" ")[0]
            yield "#shellcentral-logs 77"
            yield "#shellcentral-logs-00000000 78"
            assert "pid" not in _status
            yield f"noise without an end#shellcentral-logs{tag} 4242\r"
            assert _status["pid"] == 4242
            yield f"#shellcentral-logs{tag} 79"
            assert _status["pid"] == 4242

    target = log_sources.LogTarget(Target([look()]))
    names = set()
    for _ in range(2):
        thread = _LogThread(Handler(), "cat x", threading.Event(), target=target)
        thread.run()
        lines = thread.pull()
        names.add(lines[-1])
        assert lines[:3] == ["#shellcentral-logs 77", "#shellcentral-logs-00000000 78",
                             "noise without an end"]
        assert not any("ERROR" in line for line in lines)
    assert len(names) == 2


class Channel:
    """A login shell's channel: *answers* what it prints after each thing sent."""

    closed = False

    def __init__(self, answers):
        self.answers, self.sent, self.out = answers, [], b""

    def settimeout(self, _s):
        pass

    def exit_status_ready(self):
        return False

    def sendall(self, data):
        self.sent.append(data)
        self.out += self.answers.get(len(self.sent), b"")

    def recv(self, _n):
        if not self.out:
            time.sleep(0.02)
            raise TimeoutError
        data, self.out = self.out[:5], self.out[5:]
        return data


@pytest.mark.parametrize("gone", [True, False])
def test_no_kill_once_the_login_shell_has_gone_on(monkeypatch, gone):
    """The login shell outlives the command it ran (a slow logout script):
    once it has said so, the command's pid may be another process."""
    handler = SSHHandler.__new__(SSHHandler)
    kills = []
    monkeypatch.setattr(handler, "_login_exec", lambda cmd, **_k: kills.append(cmd), raising=False)
    monkeypatch.setattr(SSHHandler, "_END_WAIT", 0.3)
    channel = Channel({2: b"\r\nNDKEND\r\n"} if gone else {})
    handler._end_pty_command(channel, 4242, login=True)
    assert channel.sent[0] == b"\x03" and channel.sent[1].endswith(b"exit\n")
    assert len(kills) == (0 if gone else 2)


@pytest.mark.parametrize("pid", [None, 0, 1, -1])
def test_no_kill_without_a_process(monkeypatch, pid):
    handler = SSHHandler.__new__(SSHHandler)
    kills = []
    for name in ("_login_exec", "_exec"):
        monkeypatch.setattr(handler, name, lambda cmd, **_k: kills.append(cmd), raising=False)
    monkeypatch.setattr(SSHHandler, "_END_WAIT", 0.1)
    handler._end_pty_command(Channel({}), pid)
    assert kills == []


# ---------------------------------------------------------------- what is known of the target
def test_a_look_that_failed_is_taken_again():
    """A unit that still boots: its exec starts nothing and its login shell
    does not answer yet."""
    handler = Target([look(126, ""), look(126, "")], [TimeoutError("busy"), look()])
    target = log_sources.LogTarget(handler)
    target.ask()
    assert not target.login and not target.settled
    assert target.ask().starts and target.login and target.settled
    target.ask()
    assert len(handler.asked) == 4


def test_exec_that_refuses_is_not_used_though_the_login_shell_was_slow():
    """A unit whose exec starts nothing (126) and whose login shell took too
    long for the look: the log goes through a login shell all the same, and only
    that is asked again. (It went through exec, and failed with 126.)"""
    refused = Answer("")
    refused.exit_code = 126
    handler = Target(logins=[TimeoutError("slow"), look()])
    handler.run = lambda script, **_more: (handler.asked.append(("exec", script)), refused)[1]
    target = log_sources.LogTarget(handler)
    assert target.ask() is None
    assert target.login and not target.settled
    assert target.ask().starts and target.login and target.settled
    assert [kind for kind, _ in handler.asked] == ["exec", "exec", "login", "login"]


def test_a_target_that_never_answers_is_left_alone():
    handler = Target([TimeoutError()] * 4, [TimeoutError()] * 4)
    target = log_sources.LogTarget(handler)
    for _ in range(5):
        assert target.ask() is None
    assert target.settled and len(handler.asked) == 6


def test_one_that_waited_takes_the_answer_that_came():
    """A target that gives none is not asked by each caller in turn."""
    began, go = threading.Event(), threading.Event()

    class Slow:
        looks = 0

        def run(self, _script, **_more):
            self.looks += 1
            began.set()
            go.wait(10)
            raise TimeoutError

    handler = Slow()
    target = log_sources.LogTarget(handler)
    threads = [threading.Thread(target=target.ask) for _ in range(3)]
    threads[0].start()
    assert began.wait(10)
    for thread in threads[1:]:
        thread.start()
    time.sleep(0.2)
    go.set()
    for thread in threads:
        thread.join(10)
    assert handler.looks == 1


def test_a_target_without_uname_keeps_its_exec_sessions():
    handler = Target([look(127, "")], [look(127, "")])
    target = log_sources.LogTarget(handler)
    assert target.ask() is not None
    assert not target.login and target.settled


def test_an_answer_cut_off_after_its_end_counts():
    """A profile's background job holds the output open: the look times out
    with the whole answer there."""
    class Late(Exception):
        result = Answer(look(0, "Linux"))
    target = log_sources.LogTarget(Target([Late()]))
    assert target.ask().system == "Linux" and target.settled


def test_a_shell_that_is_not_posix_is_sent_an_sh():
    """fish refuses the whole line over its `if ...; then` and `$$`."""
    handler = Target(["fish: Missing end to balance this if statement\n", look(0, "Linux")])
    target = log_sources.LogTarget(handler)
    assert target.ask().system == "Linux" and target.sh and not target.login
    sent = [script for _kind, script in handler.asked]
    assert sent[1] == log_sources.in_sh(sent[0]) and sent[1].startswith("exec sh -c '")


@pytest.mark.skipif(not SHELLS, reason="no sh on this PC")
@each_shell
def test_the_sh_gets_the_command_unchanged(tmp_path, shell):
    command = r"""printf '%s|' 'a\b' "it's" '\\' 'end\'; (exit 4)"""
    text = log_sources.in_sh(log_sources.build_command(command))
    code, out, err = in_shell(shell, without_etc(text), tmp_path.as_posix())
    assert (code, out.splitlines()[1]) == (4, r"a\b|it's|\\|end\|"), err
    # fish: in its '...' a backslash escapes a quote or a backslash
    quoted, inside = log_sources.in_sh(command), False
    for at, ch in enumerate(quoted):
        if ch == "\\":
            assert not inside, quoted[at - 5:at + 5]
        if ch == "'" and quoted[at - 1:at + 2] != "\"'\"":
            inside = not inside
    assert shlex.split(quoted) == ["exec", "sh", "-c", command]


@pytest.mark.skipif(not SHELLS, reason="no sh on this PC")
@each_shell
def test_a_profile_that_leaves_a_job_running_does_not_hold_the_log_up(tmp_path, shell):
    home = profile_home(tmp_path, "( sleep 5; : ) &\nSC_MARK=set; export SC_MARK\n")
    argv = [shell, "sh"] if "busybox" in os.path.basename(shell) else [shell]
    text = without_etc(log_sources.build_command('echo "ran [$SC_MARK]"'))
    start = time.monotonic()
    with subprocess.Popen([*argv, "-c", text], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env={**os.environ, "HOME": home}) as process:
        lines = [process.stdout.readline().decode().strip() for _ in range(2)]
        took = time.monotonic() - start
    assert lines[1] == "ran [set]" and took < 4


# ---------------------------------------------------------------- typed is typed
def test_a_typed_source_runs_as_typed(page):  # noqa: F811
    from PySide6.QtTest import QTest
    target = LogTarget("Linux", {"logread": "/sbin/logread"})
    tab = page(target)
    tab.cmd.lineEdit().clear()
    QTest.keyClicks(tab.cmd.lineEdit(), "dmesg -w")
    QTest.keyClick(tab.cmd.lineEdit(), "\r")             # (the box says activated)
    assert "failed with exit code 127" in run(tab)
    assert target.ran == ["dmesg -w"]


# ---------------------------------------------------------------- lines
def test_stream_does_not_wait_for_an_exit_code(ssh, monkeypatch):
    """Only the Logs page asks for one: stream() ends with the output."""
    import paramiko
    waits = []
    real = paramiko.Channel.__init__

    def init(self, *args, **kw):
        real(self, *args, **kw)
        wait = self.status_event.wait
        self.status_event.wait = lambda timeout=None: waits.append(timeout) or wait(timeout)
    monkeypatch.setattr(paramiko.Channel, "__init__", init)
    assert ssh.stream("exit 4")["lines"] == 1
    assert 2.0 not in waits


def test_a_huge_line_does_not_freeze_the_window(page, tmp_path):  # noqa: F811
    tab = page(qnx())
    tab.resize(1000, 600)
    tab.show()
    line = "x" * 2_000_000
    start = time.perf_counter()
    tab._accept(["before", line, "after"] + ["y" * 9000] * 300)
    assert time.perf_counter() - start < 1.0
    assert wait_until(lambda: not tab._busy())
    shown = tab.view.toPlainText().splitlines()
    assert shown[0] == "before" and shown[2] == "after" and len(shown) == 303
    assert len(shown[1]) < 11_000 and "1,990,000 more characters" in shown[1]
    tab._save_to(str(tmp_path / "log.txt"), "txt").join(20)
    assert line in (tmp_path / "log.txt").read_text(encoding="utf-8")


def test_output_without_a_line_end_comes_in_pieces(monkeypatch):
    """The Logs page's way only: other callers get their line whole."""
    class Chan(Channel):
        status_event = threading.Event()
        exit_status = 0

        def __init__(self):
            super().__init__({})
            self.status_event.set()
            self.left = [b"z" * 65536] * 40

        def recv(self, _n):
            return self.left.pop() if self.left else b""

        def exec_command(self, _command):
            pass

        def set_combine_stderr(self, _on):
            pass

        def close(self):
            pass

    class Transport:
        def open_session(self, **_more):
            return Chan()

    handler = SSHHandler.__new__(SSHHandler)
    handler.config = type("C", (), {"connect_timeout": 5, "host": "h"})()
    monkeypatch.setattr(SSHHandler, "transport", Transport())
    monkeypatch.setattr(handler, "_emit", lambda *_a: None, raising=False)
    monkeypatch.setattr(handler, "_request", lambda _c, _t, call, *a, **k: call(*a), raising=False)
    assert [len(x) for x in handler.iter_lines("x")] == [40 * 65536]
    pieces = [len(x) for x in handler.iter_lines("x", _status={"exit_code": None})]
    assert sum(pieces) == 40 * 65536 and max(pieces) <= (1 << 20) + 65536


# ---------------------------------------------------------------- the workers
def test_a_late_end_of_the_last_stream_leaves_the_one_that_runs(page):  # noqa: F811
    """Its signal can be in the event queue already when Start comes."""
    tab = page(qnx())
    following(tab)
    thread = tab._thread
    tab._on_stream_ended()
    assert tab._thread is thread


def test_the_teardown_holds_no_worker(page):  # noqa: F811
    """A QThread whose last reference goes on the teardown's thread would be
    destroyed there: it gets events to wait for instead."""
    tab = page(qnx())
    following(tab)
    logs = tab.close_tab()
    assert len(logs) == 1 and isinstance(logs[0], threading.Event)
    assert logs[0].wait(10)


def test_a_reconnect_ends_the_command_before_its_connection_goes(qapp, ssh_server):
    """Shift+R after `exit`: the old connection is still up and has a log on it."""
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    target = ssh_server.server.log_target = qnx()
    widget = SshSessionWidget({"name": "bench", "host": "127.0.0.1", "port": ssh_server.port,
                               "user": "u", "ignore_hostkey": True}, "good", "")
    try:
        assert wait_until(lambda: widget.handler is not None)
        first, tab = widget.handler, widget.logs_tab
        following(tab)
        widget._start_reconnect()
        assert wait_until(lambda: widget.handler is not None and widget.handler is not first)
        assert wait_until(lambda: bool(target.ends))
        assert target.ends == ["ctrl-c"]                 # (not "closed")
        assert tab._thread is None
        assert "exit code" not in tab.view.toPlainText()
    finally:
        widget.close_session()
    assert qtutil.wait_for_teardowns(10)
    widget.deleteLater()


# ---------------------------------------------------------------- the text's size
def test_the_size_holds_under_the_programs_theme(qapp, page):  # noqa: F811
    """The theme gives every widget a font size of its own."""
    from shellcentral.gui import settings, theme, vt100
    old, sheet = settings.term_font_size(), qapp.styleSheet()
    settings.save({"term_font_size": 16})
    qapp.setStyleSheet(theme.stylesheet("dark"))
    try:
        tab = page(qnx())
        tab.show()
        family = vt100.terminal_font(settings.get("term_font"), 16).families()

        def size():
            assert tab.view.font().families() == family
            return tab.view.font().pointSizeF(), tab.view.document().defaultFont().pointSizeF()
        assert size() == (16, 16)
        vt100._pump().zoom(20)
        assert size() == (20, 20) and tab.view.size_pt == 20
    finally:
        vt100._pump()._save_size.stop()
        vt100._pump()._size = None
        settings.save({"term_font_size": old})
        qapp.setStyleSheet(sheet)


# ---------------------------------------------------------------- the end of a login shell
@pytest.mark.parametrize("by_line", [False, True], ids=["run_login", "the Logs page"])
def test_output_that_comes_with_the_close_is_not_lost(ssh_server, make_config, monkeypatch, by_line):
    """The wait for output runs out, and in that moment the last of it arrives
    and the shell closes: it was "closed before the command finished"."""
    import paramiko
    import socket
    ssh_server.server.qnx = True
    real_recv, real_send = paramiko.Channel.recv, paramiko.Channel.sendall
    late = set()

    def sendall(channel, data):
        if "NDK''BEGIN" in (data if isinstance(data, str) else bytes(data).decode()):
            late.add(id(channel))
        return real_send(channel, data)

    def recv(channel, size):
        if id(channel) in late:
            late.discard(id(channel))
            deadline = time.monotonic() + 10
            while not channel.closed and time.monotonic() < deadline:
                time.sleep(0.01)
            raise socket.timeout
        return real_recv(channel, size)
    monkeypatch.setattr(paramiko.Channel, "sendall", sendall)
    monkeypatch.setattr(paramiko.Channel, "recv", recv)
    handler = SSHHandler(make_config(), quiet=True)
    handler.connect()
    try:
        if by_line:
            lines = []
            result = handler._login_exec("uname", timeout=20, encoding="utf-8",
                                         on_line=lines.append)
            assert lines == ["QNX"]
        else:
            result = handler.run_login("uname", timeout=20)
            assert result.stdout.split() == ["QNX"]
        assert result.exit_code == 0
    finally:
        handler.disconnect()

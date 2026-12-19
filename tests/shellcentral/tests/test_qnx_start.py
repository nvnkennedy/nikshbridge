"""A session on a head unit's QNX: its sh is a ksh with no printf, its root
has no home folder, and its exec sessions cannot start programs. Opening a
session there shows nothing of the line typed at its start, no "Could not
chdir" line, and wastes no probe; Shift+R reconnects once it is down."""

from __future__ import annotations

import threading
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402

NO_HOME = b"Could not chdir to home directory /root: No such file or directory"
CANNOT = "sh: {}: cannot execute - No such file or directory\n"


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


def screen(term):
    s = term.screen
    return "\n".join(s.row_text(i) for i in range(s.total_rows))


class _QnxShell:
    """QNX's login shell over a pty: sshd's line about the home folder first,
    a banner and a "# " prompt, the terminal's echo of each line; the start
    line's ``print -n`` prints the mark, its ``printf`` cannot run."""

    def __init__(self):
        self.lines = []

    def __call__(self, channel):
        threading.Thread(target=self.run, args=(channel,), daemon=True).start()
        return True

    def run(self, channel):
        try:
            channel.sendall(NO_HOME + b"\r\nQNX Neutrino 7.1 head unit\r\n# ")
            line = b""
            while True:
                data = channel.recv(4096)
                if not data:
                    return
                for byte in data:
                    ch = bytes([byte])
                    if ch != b"\r":
                        line += ch
                        channel.sendall(ch)              # the terminal's echo
                        continue
                    self.lines.append(line)
                    out = b"\r\n"
                    if b"printf" in line:
                        out += CANNOT.format("printf").replace("\n", "\r\n").encode()
                    elif b"print -n '\\033]7719;shc\\007'" in line:
                        out += b"\x1b]7719;shc\x07"
                    channel.sendall(out + b"# ")
                    line = b""
        except Exception:
            pass


@pytest.fixture()
def qnx_target(ssh_server, monkeypatch):
    """The loopback server as the head unit: its exec runs the shell's own
    commands (the Tab list's probe: a ksh), programs cannot start."""
    from shellcentral.gui import session_widgets as sw
    from shellcentral.gui import tab_completion as tc
    monkeypatch.setattr(sw, "_LS_GIVE_UP_S", 60.0)
    monkeypatch.setattr(sw, "_LS_HOLD_MS", 60000)      # only the mark ends the hold
    server = ssh_server.server

    def run(channel, cmd):
        time.sleep(0.2)                  # (the exec request's reply goes out first)
        try:
            channel.sendall_stderr(NO_HOME + b"\n")
            if cmd == tc.PROBE:
                channel.sendall(b"@@sshc-tab@@ksh:/proc/boot:/bin:/usr/bin\n")
                status = 0
            elif cmd == sw._LS_PROBE:
                channel.sendall(b"/bin/sh\n")
                channel.sendall_stderr((CANNOT.format("ls") + CANNOT.format("uname")).encode())
                status = 126
            else:
                channel.sendall_stderr(CANNOT.format(cmd.split()[0]).encode())
                status = 126
            channel.send_exit_status(status)
            channel.close()
        except Exception:
            pass
    server._run = run
    shell = server.check_channel_shell_request = _QnxShell()
    return shell


@pytest.fixture()
def open_tab(qapp):
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    made = []

    def make(port):
        widget = SshSessionWidget({"name": "hu", "type": "ssh", "host": "127.0.0.1",
                                   "port": port, "user": "root", "ignore_hostkey": True},
                                  "good", "")
        widget.resize(900, 500)
        widget.setAttribute(Qt.WA_DontShowOnScreen, True)
        widget.show()
        widget.logged = []
        widget.log.connect(widget.logged.append)
        made.append(widget)
        return widget
    yield make
    for widget in made:
        widget.close_session()
        widget.deleteLater()
    assert qtutil.wait_for_teardowns(10)


def test_the_start_line_ends_in_print_and_nothing_of_it_is_shown(ssh_server, qnx_target,
                                                                  open_tab):
    """The bench: the line was echoed after a 3 s wait, with "sh: printf:
    cannot execute" and sshd's "Could not chdir" line above it."""
    tab = open_tab(ssh_server.port)
    shell = qnx_target
    assert wait_until(lambda: any(b"7719" in line for line in shell.lines)), screen(tab.term)
    line = next(line for line in shell.lines if b"7719" in line)
    from shellcentral.gui import session_widgets as sw
    assert b"printf" not in line and line.endswith(sw._LS_END_KSH.encode())
    assert b"print -n '\\033]7719;shc\\007' 2>/dev/null" in line
    assert len(line) + 1 <= 250                          # QNX reads 255 at most
    # the mark ended the hold (its timer is a minute away). The echo before it
    # comes a packet a character: a busy CI machine took over 10 s for those
    assert wait_until(lambda: tab._ls_hold is None, 45), screen(tab.term)
    qt_pump(200)
    text = screen(tab.term)
    assert "QNX Neutrino 7.1 head unit" in text and "#" in text
    for hidden in ("KSH_VERSION", "7719", "printf", "Could not chdir", "cannot execute"):
        assert hidden not in text, text
    log = "\n".join(tab.logged)
    assert "the user has no home folder there (/root)" in log
    assert "Could not chdir" not in log and "[WARN" not in log
    assert "open in" in log and "ssh hello" in log and "first prompt" in log


@pytest.mark.parametrize("late", [0.0, 1.5])
def test_a_slow_unit_shows_nothing_of_the_set_up_either(ssh_server, qnx_target, open_tab,
                                                        monkeypatch, late):
    """The same head unit (no home folder, no printf, uname exit 126), slow: the echo of
    the set-up line comes after the time its output is held back."""
    from shellcentral.gui import session_widgets as sw
    monkeypatch.setattr(sw, "_LS_HOLD_MS", 500)
    tab = open_tab(ssh_server.port)
    was = qnx_target.run

    class Slow:
        def __init__(self, channel):
            self.channel, self.typed = channel, False

        def sendall(self, data):
            if self.typed:
                time.sleep(late)
                self.typed = False
            self.channel.sendall(data)

        def recv(self, count):
            data = self.channel.recv(count)
            self.typed = bool(data)
            return data
    qnx_target.run = lambda channel: was(Slow(channel))
    assert wait_until(lambda: any(b"7719" in line for line in qnx_target.lines)), \
        screen(tab.term)
    qt_pump(int(1000 * late) + 1200)
    text = screen(tab.term)
    for hidden in ("KSH_VERSION", "7719", "print", "Could not chdir", "cannot execute", "PS1"):
        assert hidden not in text, text
    assert tab.status.text().count("connected")


def test_the_os_check_takes_one_probe_on_a_unix_that_cannot_run_uname(ssh_server,
                                                                       make_config):
    """uname cannot start on the head unit: "cmd /c ver" was asked next (a
    round trip more before the terminal showed), though a Unix shell had
    answered."""
    from shellcentral import SSHHandler
    ssh_server.server.qnx = True
    handler = SSHHandler(make_config(), quiet=True)
    handler.connect()
    try:
        assert handler.detect_os() == "linux"
        assert ssh_server.server.execs == ["uname -s"]
    finally:
        handler.disconnect()


@pytest.mark.parametrize("said, unix", [
    ("sh: uname: not found", True),
    ("bash: uname: command not found", True),
    ("zsh: command not found: uname", True),
    ("uname: Command not found.", True),
    ("fish: Unknown command: uname", True),
    ("'uname' is not recognized as an internal or external command,", False),
    ("uname : The term 'uname' is not recognized as the name of a cmdlet, function, "
     "script file, or operable program.\n+ CategoryInfo : ObjectNotFound: (uname:String) "
     "[], CommandNotFoundException", False),
])
def test_which_answers_to_uname_say_unix(said, unix):
    from shellcentral.core import _UNIX_SHELL_SAYS_NO
    assert bool(_UNIX_SHELL_SAYS_NO.search(said)) is unix


def test_a_line_whose_mark_never_comes_is_still_not_shown(qapp):
    from shellcentral.gui.session_widgets import _without_echo
    echo = b" [ -n \"$KS"
    held = b" [ -n \"$KSH_VERSION\" ]&&{ x; }; printf 'm'\r\nsh: printf: x\r\n# "
    assert _without_echo(held, echo) == b"\r\x1b[Ksh: printf: x\r\n# "
    assert _without_echo(b"late\r\n" + held, echo).startswith(b"late\r\n\r\x1b[K")
    # not ended: none of it, and the prompt line is cleared (the next prompt
    # was drawn after the old one on its row)
    assert _without_echo(b" [ -n \"$KSH_VER", echo) == b"\r\x1b[K"
    # fewer bytes of it than identify it, at the end: still the echo
    assert _without_echo(b"out\r\n [ -n", echo) == b"out\r\n\r\x1b[K"
    assert _without_echo(b"other output", echo) == b"other output"


def test_an_echo_that_comes_after_the_hold_is_still_left_out():
    """A slow target echoed the line after the hold had ended: it was shown
    (seen as a flaky test on a loaded machine)."""
    from types import SimpleNamespace
    from shellcentral.gui.session_widgets import SshSessionWidget
    drop = SshSessionWidget._drop_late_echo
    echo = b" [ -n \"$KS"
    me = SimpleNamespace(_late_echo=(echo, time.monotonic() + 5, False, 300), _late_tail=b"",
                         _keep_late_tail=lambda tail: setattr(me, "_late_tail", tail) or b"")
    assert drop(me, b"other\r\n") == b"other\r\n"
    assert drop(me, b" [ -n \"$KSH_VER") == b"\r\x1b[K"            # it begins
    assert me._late_echo[2] is True
    assert drop(me, b"SION\" ]; x\r\n# ") == b"# "                  # ... and ends
    assert me._late_echo is None
    me._late_echo = (echo, time.monotonic() - 1, False, 300)         # too late: shown
    assert drop(me, b" [ -n \"$KSH\r\n") == b" [ -n \"$KSH\r\n"
    # a line that does not end within the echo's length is not its echo: shown
    # (a program in raw mode printed nothing for 5 s)
    me._late_echo = (echo, time.monotonic() + 5, True, 40)
    assert drop(me, b"x" * 30) == b""
    assert drop(me, b"y" * 30) == b"y" * 30 and me._late_echo is None
    me._late_echo = (echo, time.monotonic() + 5, True, 5)            # ... a new line too
    assert drop(me, b"z" * 10 + b"\r\n") == b"z" * 10 + b"\r\n"
    # an echo that comes in two pieces, the first shorter than what identifies it
    me._late_echo = (echo, time.monotonic() + 5, False, 300)
    assert drop(me, b"# " + b" [ -n \"$K") == b"# "                  # (the rest waits)
    assert drop(me, b"SH_VERSION\" ]; x\r\n# ") == b"\r\x1b[K# " and me._late_echo is None
    # letter by letter
    me._late_echo = (echo, time.monotonic() + 5, False, 300)
    out = b"".join(drop(me, bytes([b])) if me._late_echo else bytes([b]) for b in b"#  [ -n \"$KSH_VERSION\" ]; x\r\n# ok")
    assert out == b"# \r\x1b[K# ok"


def _key(term, key, mods, text):
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        term.event(QKeyEvent(kind, key, mods, text))


def test_shift_r_reconnects_only_while_the_session_is_down(qapp):
    from shellcentral.gui.vt100 import Vt100Terminal
    sent, asked = [], []
    term = Vt100Terminal(send_fn=sent.append, cols=80, rows=12)
    term.on_reconnect = lambda: asked.append(1)
    _key(term, Qt.Key_R, Qt.ShiftModifier, "R")          # up: a capital R for the shell
    assert asked == [] and b"".join(sent) == b"R"
    term.reconnect_armed = True                          # down
    _key(term, Qt.Key_R, Qt.ShiftModifier, "R")
    assert asked == [1] and b"".join(sent) == b"R"
    _key(term, Qt.Key_R, Qt.ControlModifier, "\x12")     # Ctrl+R as before
    assert asked == [1, 1]
    term.deleteLater()


def test_the_notices_say_shift_r():
    import inspect
    from shellcentral.gui import session_widgets
    source = inspect.getsource(session_widgets.SshSessionWidget)
    assert "Shift+R reconnects" in source and "Ctrl+R" not in source

"""Tab in an SSH tab: NikShBridge's list of folders, files and programs.

The list marks each option by its type, offers the programs of the current
folder as ./name on the first word, shows only when the setting and the shell
want it, reads a folder once within the cache time with one ls over the open
connection, gives the Tab to the shell when the target is slow, quotes what
it types, and never runs on Windows targets, serial tabs or local terminals.
The shell's prompt reports its folder with an OSC 7 that never reaches the
screen. The "target" is the loopback server, with a scripted shell.
"""

from __future__ import annotations

import re
import threading
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

HOME = "/home/u"
PROMPT = b"u@box:~$ "
OSC7_HOME = b"\x1b]7;file://" + HOME.encode() + b"\x07"
LISTING = {
    HOME: ["notes.txt", "run.sh*", "rust*", "My File.txt", "src/", "lib@", ".hidden",
           "readme"],
    HOME + "/src": ["main.py", "util.py", "deep/"],
}
PATH_NAMES = ["ls*", "rm*", "run-parts*", "rustc@", "cat*"]


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


def rows(term):
    return [line.rstrip() for line in term.screen.display]


@pytest.fixture()
def mode():
    """Set the tab_completion setting for this test only (never saved)."""
    from shellcentral.gui import settings

    def set_mode(value):
        settings._run_only["tab_completion"] = value
        settings._view()["tab_completion"] = value
    set_mode("auto")
    yield set_mode
    settings._run_only.pop("tab_completion", None)
    settings._view()["tab_completion"] = settings.DEFAULTS["tab_completion"]


@pytest.fixture()
def term(qapp):
    from shellcentral.gui.vt100 import Vt100Terminal
    sent = []
    widget = Vt100Terminal(send_fn=sent.append, cols=80, rows=12)
    widget.sent = sent
    yield widget
    widget.cleanup()
    widget.deleteLater()


def show(term, data: bytes):
    """Output from the shell, as the terminal's pump hands it on."""
    if term.feed_filter is not None:
        term.feed_filter(data, term._feed)
    else:
        term._feed(data)


# ------------------------------------------------------------------ the marks
@pytest.mark.parametrize("name, kind, mark", [
    ("deploy.sh", "exec", "📜"), ("tool.py", "file", "🐍"), ("fw.deb", "file", "📦"),
    ("app.ipk", "file", "📦"), ("setup.exe", "file", "🪟"), ("photo.PNG", "file", "🖼"),
    ("clip.mp4", "file", "🎬"), ("song.mp3", "file", "🎵"), ("logs.tar.gz", "file", "🗜"),
    ("conf.json", "file", "🧾"), ("manual.pdf", "file", "📕"), ("notes.txt", "file", "📄"),
    ("data.bin", "file", "📄"), ("libc.so", "file", "🧩"), ("current", "link", "🔗"),
    ("a.out", "exec", "🚀"), ("busybox", "exec", "🚀"), ("src", "dir", "📁"),
    ("ls", "cmd", ""),
])
def test_each_option_has_the_mark_of_its_type(name, kind, mark):
    from shellcentral.gui.tab_completion import Completion, completion_mark
    assert completion_mark(Completion(name, name, 0, kind, name)) == mark


def test_ls_F_tells_folders_programs_and_links_apart():
    from shellcentral.gui.tab_completion import parse_ls
    assert parse_ls(["./", "../", "src/", "run.sh*", "lib@", "fifo|", "sock=",
                     "notes.txt"]) == [
        ("src", "dir"), ("run.sh", "exec"), ("lib", "link"), ("fifo", "file"),
        ("sock", "file"), ("notes.txt", "file")]


# ------------------------------------------------------- what the list offers
def _entries(folder):
    from shellcentral.gui.tab_completion import parse_ls
    return parse_ls(LISTING[folder])


def test_the_first_word_offers_commands_then_the_programs_here_as_dot_slash():
    from shellcentral.gui.tab_completion import build_options, plan_for
    plan = plan_for("ru", HOME)
    assert plan.commands and plan.folder == HOME
    options = build_options(plan, _entries(HOME), {"ls", "rm", "run-parts", "rustc"})
    assert [o.display for o in options] == ["run-parts", "rustc", "./run.sh", "./rust"]
    assert [o.kind for o in options] == ["cmd", "cmd", "exec", "exec"]
    assert options[2] == "./run.sh"
    # after ; | && the next word is a command again; after a command, a file
    assert plan_for("ls; ru", HOME).commands and plan_for("ls | ru", HOME).commands
    assert not plan_for("cat ru", HOME).commands
    files = build_options(plan_for("cat r", HOME), _entries(HOME))
    assert [o.display for o in files] == ["readme", "run.sh", "rust"]


def test_a_path_lists_its_folder_folders_first_and_dotfiles_only_when_asked():
    from shellcentral.gui.tab_completion import build_options, plan_for
    plan = plan_for("vi src/", HOME)
    assert plan.folder == HOME + "/src" and plan.base == "" and plan.dirpart == "src/"
    options = build_options(plan, _entries(HOME + "/src"))
    assert [str(o) for o in options] == ["src/deep/", "src/main.py", "src/util.py"]
    assert [o.display for o in options] == ["deep/", "main.py", "util.py"]
    assert ".hidden" not in [o.name for o in build_options(plan_for("cat ", HOME),
                                                           _entries(HOME))]
    assert [o.name for o in build_options(plan_for("cat .h", HOME), _entries(HOME))] == [
        ".hidden"]
    assert plan_for("ls /usr/l", HOME).folder == "/usr"
    assert plan_for("ls ~/sr", HOME).folder == "~/"
    assert plan_for("ls ~/.config/n", HOME).folder == "~/.config"
    assert plan_for("ls $HOME/x", HOME) is None           # the shell's own Tab
    assert plan_for("ls ~other/x", HOME) is None


@pytest.mark.parametrize("line, text", [
    ("cat My", r"My\ File.txt"),
    ('cat "My', '"My File.txt"'),
    ("cat 'My", "'My File.txt'"),
])
def test_a_name_with_a_space_goes_on_the_line_as_one_word(line, text):
    from shellcentral.gui.tab_completion import build_options, plan_for
    (option,) = build_options(plan_for(line, HOME), _entries(HOME))
    assert option == text and option.display == "My File.txt"


@pytest.mark.parametrize("name, written", [
    ("it's (1) & $x", r"it\'s\ \(1\)\ \&\ \$x"),
    ("plain-name_1.txt", "plain-name_1.txt"),
    ("a;b|c", r"a\;b\|c"),
])
def test_special_characters_are_quoted(name, written):
    from shellcentral.gui.tab_completion import word_for_line
    assert word_for_line(name) == written


def test_what_is_typed_is_the_rest_or_backspaces_and_the_new_word():
    from shellcentral.gui.tab_completion import keystrokes
    assert keystrokes("cat My", "cat My\\ File.txt ") == "\\ File.txt "
    assert keystrokes("cat my", "cat My\\ File.txt ") == "\x7f\x7fMy\\ File.txt "


# ------------------------------------------------------------------ the prompt
def test_the_osc_7_is_never_drawn_and_tells_the_folder_and_the_line(term):
    from shellcentral.gui.tab_completion import PromptTracker
    tracker = PromptTracker(term.screen)
    term.feed_filter = tracker.filter
    show(term, b"Welcome\r\n" + PROMPT + b"\x1b]7;file://box/home/u/My%20Dir\x07")
    assert rows(term)[:2] == ["Welcome", "u@box:~$"]
    assert tracker.cwd == "/home/u/My Dir"
    assert tracker.typed_line() == ""
    show(term, b"cat no")
    assert tracker.typed_line() == "cat no"
    # an OSC 7 cut in two (and one ended by ESC \) is still taken out whole
    show(term, b"\r\n" + PROMPT + b"\x1b]7;fi")
    show(term, b"le:///tmp\x1b")
    show(term, b"\\ls")
    assert rows(term)[2] == "u@box:~$ ls"
    assert tracker.cwd == "/tmp" and tracker.typed_line() == "ls"
    assert "7;file" not in "".join(term.screen.display)


@pytest.mark.parametrize("pieces", [
    [b"\x01\r$ \x01\x1b]7;file:///home/u\x07\x01ls"],
    [b"\x01\r$ \x01\x1b]7;file:///home/u\x07", b"\x01ls"],
])
def test_kshs_prompt_delimiters_around_the_osc_7_take_no_text_with_them(term, pieces):
    """ksh's PS1 has ^A around what takes no room; the screen drops the
    text after a ^A in its run, so the ^A next to the OSC 7 go with it."""
    from shellcentral.gui.tab_completion import PromptTracker
    tracker = PromptTracker(term.screen)
    term.feed_filter = tracker.filter
    for piece in pieces:
        show(term, piece)
    assert rows(term)[0] == "$ ls"
    assert tracker.cwd == HOME and tracker.typed_line() == "ls"


def test_a_line_longer_than_the_terminal_is_read_whole(term):
    from shellcentral.gui.tab_completion import PromptTracker
    tracker = PromptTracker(term.screen)
    term.feed_filter = tracker.filter
    show(term, PROMPT + OSC7_HOME)
    typed = "echo " + "x" * 100 + " /us"
    show(term, typed.encode())
    assert tracker.typed_line() == typed
    tracker.mark = None                                     # an Enter was sent
    assert tracker.typed_line() is None


@pytest.mark.parametrize("kind", ["bash", "zsh", "ksh", "ash", "dash"])
def test_the_setup_is_one_command_that_fits_the_start_line(kind):
    """The prompt's set-up is a part of the one line typed at the session's
    start: a single command group; with the mark that line stays under QNX's
    255-character input buffer (with the ls alias too long, the line holds
    the set-up alone: see SshSessionWidget._ls_try_send)."""
    from shellcentral.gui import session_widgets as sw
    from shellcentral.gui.tab_completion import probe_answer, probe_path, setup_part
    part = setup_part(kind)
    assert part and "\r" not in part and "\n" not in part and part.rstrip().endswith("}")
    assert len(" " + "; ".join([part, sw._LS_END]) + "\r") <= sw._LINE_MAX < 255
    assert probe_answer("@@sshc-tab@@" + kind + ":/usr/bin:/bin\n") == kind
    assert probe_path("@@sshc-tab@@" + kind + ":/usr/bin:/bin\n") == "/usr/bin:/bin"
    assert setup_part("none") == ""


# -------------------------------------------------- when the list shows (gate)
class _NoConnection:
    """A handler with no open connection: every lookup comes back empty."""
    _client = None
    known_os = "linux"


def _completer(term, kind, mode_value, mode, typed=b"cat r"):
    from shellcentral.gui.tab_completion import TabCompleter
    mode(mode_value)
    completer = TabCompleter(term, _NoConnection(), term.sent.append)
    qt_pump(50)                                  # (its probe: no answer)
    completer.kind = kind
    show(term, PROMPT + OSC7_HOME)
    show(term, typed)
    completer.cache.put_folder(HOME, _entries(HOME))
    return completer


@pytest.mark.parametrize("mode_value, kind, takes_it", [
    ("shell", "ash", False), ("shell", "bash", False),
    ("list", "bash", True), ("list", "ash", True), ("list", "zsh", True),
    ("auto", "bash", False), ("auto", "zsh", False),
    ("auto", "ash", True), ("auto", "ksh", True), ("auto", "dash", True),
    ("auto", "none", False),
])
def test_the_setting_and_the_shell_decide_who_takes_the_tab(term, mode, mode_value, kind,
                                                            takes_it):
    completer = _completer(term, kind, mode_value, mode)
    try:
        QTest.keyClick(term, Qt.Key_Tab)
        if takes_it:
            assert b"\t" not in term.sent
            assert completer.popup is not None and completer.popup.isVisible()
            assert [o.display for o in completer.popup.visible_options()] == [
                "readme", "run.sh", "rust"]
        else:
            assert term.sent == [b"\t"]
            assert completer.popup is None
    finally:
        completer.close()


def test_without_a_reported_prompt_the_tab_is_the_shells(term, mode):
    from shellcentral.gui.tab_completion import TabCompleter
    mode("list")
    completer = TabCompleter(term, _NoConnection(), term.sent.append)
    try:
        show(term, PROMPT + b"cat r")                # no OSC 7 from this prompt
        QTest.keyClick(term, Qt.Key_Tab)
        assert term.sent == [b"\t"]
    finally:
        completer.close()


def test_the_list_picks_narrows_and_closes_from_the_keyboard(term, mode):
    completer = _completer(term, "ash", "list", mode)
    try:
        QTest.keyClick(term, Qt.Key_Tab)
        popup = completer.popup
        QTest.keyClick(popup.list, Qt.Key_U)                       # narrows: "ru"
        assert term.sent == [b"u"]
        assert [o.display for o in popup.visible_options()] == ["run.sh", "rust"]
        QTest.keyClick(popup.list, Qt.Key_Down)
        QTest.keyClick(popup.list, Qt.Key_Return)
        assert not popup.isVisible()
        assert term.sent == [b"u", b"st "]                         # "cat rust "
        term.sent.clear()
        QTest.keyClick(term, Qt.Key_Tab)
        assert popup.isVisible()
        QTest.keyClick(popup.list, Qt.Key_Escape)
        assert not popup.isVisible() and term.sent == []
        QTest.keyClick(term, Qt.Key_Tab)
        QTest.keyClick(popup.list, Qt.Key_Tab)                     # Tab picks too
        assert term.sent == [b"eadme "]
    finally:
        completer.close()


def test_the_only_match_is_typed_at_once_quoted(term, mode):
    completer = _completer(term, "ash", "list", mode, typed=b"cat My")
    try:
        QTest.keyClick(term, Qt.Key_Tab)
        assert term.sent == [b"\\ File.txt "]
        assert completer.popup is None
    finally:
        completer.close()


# ------------------------------------------ against the loopback SSH server
def _target(ssh_server, kind="ash", hang=0.0, shell_log=None):
    """The loopback server as a small target: its exec channel answers the
    probe and the listings; its shell prints a prompt and runs the setup."""
    from shellcentral.gui import tab_completion as tc
    server = ssh_server.server

    def run(channel, cmd):
        # the exec request's reply goes out first (as sshserver's own: output
        # and a close before it made the client's exec_command fail)
        time.sleep(0.2)
        try:
            if cmd == tc.PROBE:
                channel.sendall(("@@sshc-tab@@" + kind + ":/usr/bin:/bin\n").encode())
            elif "@@sshc-tab@@" in cmd:
                if hang:
                    time.sleep(hang)
                out = []
                for index, folder in re.findall(r"echo '@@sshc-tab@@(\d+)'; ls -AF '([^']*)'",
                                                cmd):
                    out.append("@@sshc-tab@@" + index)
                    out += LISTING.get(folder.rstrip("/") or "/", [])
                if "@@sshc-tab@@P" in cmd:
                    out += ["@@sshc-tab@@P"] + PATH_NAMES
                channel.sendall(("\n".join(out) + "\n").encode())
            elif cmd == "uname -s":
                channel.sendall(b"Linux\n")
            channel.send_exit_status(0)
            channel.close()
        except Exception:
            pass

    server._run = run
    shell = _ScriptedShell(kind, shell_log)
    server.check_channel_shell_request = shell
    return shell


class _ScriptedShell:
    """A shell with a prompt, an echo, and the setup line understood: after
    it, the prompt ends in an OSC 7 with its folder."""

    def __init__(self, kind, log=None):
        self.kind = kind
        self.set_up = False
        self.received = bytearray() if log is None else log
        self.lines = []

    def __call__(self, channel):
        threading.Thread(target=self.run, args=(channel,), daemon=True).start()
        return True

    def prompt(self):
        return PROMPT + (OSC7_HOME if self.set_up else b"")

    def run(self, channel):
        try:
            channel.sendall(b"Welcome to the box\r\n" + self.prompt())
            line = b""
            while True:
                data = channel.recv(4096)
                if not data:
                    return
                self.received += data
                # (what it sends for a chunk goes out at once: a byte per packet
                # took seconds for a long line on a loaded machine)
                out = b""
                for byte in data:
                    ch = bytes([byte])
                    if ch == b"\r":
                        self.lines.append(line)
                        reply = b"\r\n"
                        if b"7;file://" in line:         # the prompt's set-up
                            self.set_up = True
                        if b"7719" in line:              # the start line's mark
                            reply += b"\x1b]7719;shc\x07"
                        out += reply + self.prompt()
                        line = b""
                    elif ch == b"\x7f":
                        line = line[:-1]
                        out += b"\x08\x1b[K"
                    elif ch != b"\t":
                        line += ch
                        out += ch
                if out:
                    channel.sendall(out)
        except Exception:
            pass


def _why(widget, shell, ssh_server):
    """What a failed end-to-end test saw."""
    tabs = widget._tabs
    state = None if tabs is None else dict(
        state=tabs._state, kind=tabs.kind, typed=tabs._typed, job=tabs._job,
        cwd=tabs.tracker.cwd, path=tabs.tracker.path,
        mark=tabs.tracker.mark, line=tabs.tracker.typed_line(),
        last=tabs.last_lookup_s, hold=widget._ls_hold, probe_error=tabs.probe_error)
    return "\n".join(map(str, (state, shell.lines, bytes(shell.received[-300:]),
                               ssh_server.server.execs, rows(widget.term))))


def _session(port):
    return {"name": "loop", "type": "ssh", "host": "127.0.0.1", "port": port, "user": "u",
            "ignore_hostkey": True}


@pytest.fixture()
def ssh_tab(qapp, ssh_server, mode, monkeypatch):
    """Opens SSH tabs on the loopback server. A busy test machine can take
    longer than the 2 s a Tab waits: here it waits longer (but in the test
    of that wait)."""
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    from shellcentral.gui.tab_completion import TabCompleter
    monkeypatch.setattr(TabCompleter, "FALLBACK_S", 15.0)
    monkeypatch.setattr(TabCompleter, "LOOKUP_S", 15.0)
    from shellcentral.gui import session_widgets
    monkeypatch.setattr(session_widgets, "_LS_GIVE_UP_S", 60.0)
    monkeypatch.setattr(session_widgets, "_LS_HOLD_MS", 30000)
    # The loopback server forgets a channel it accepted at its next accept
    # (0.5 s later); Paramiko holds channels weakly and closes one that is
    # collected, so on a busy machine a channel whose request came late was
    # closed under the client ("Channel is not open"). Here it keeps them.
    import paramiko
    accepted, accept = [], paramiko.Transport.accept

    def keep(self, timeout=None):
        chan = accept(self, timeout)
        if chan is not None:
            accepted.append(chan)
        return chan
    monkeypatch.setattr(paramiko.Transport, "accept", keep)
    widgets = []

    def open_tab():
        widget = SshSessionWidget(_session(ssh_server.port), "good", "")
        widget.resize(900, 500)
        widget.setAttribute(Qt.WA_DontShowOnScreen, True)
        widget.show()
        widgets.append(widget)
        return widget
    yield open_tab
    for widget in widgets:
        widget.close_session()
        widget.deleteLater()
    qtutil.wait_for_teardowns(10)
    qt_pump(50)


def test_end_to_end_the_list_opens_inserts_and_the_setup_stays_hidden(ssh_server, ssh_tab):
    from shellcentral.gui.tab_completion import TabCompleter
    shell = _target(ssh_server, "ash")
    widget = ssh_tab()
    assert wait_until(lambda: widget._tabs is not None and widget._tabs.tracker.cwd == HOME), \
        _why(widget, shell, ssh_server)
    tabs = widget._tabs
    assert tabs.kind == "ash" and tabs.tracker.path == "/usr/bin:/bin", \
        _why(widget, shell, ssh_server)
    screen = "\n".join(rows(widget.term))
    assert "SSHC" not in screen and "7;file" not in screen
    assert screen.count("u@box:~$") == 1 and "Welcome to the box" in screen
    widget._send(b"cat src/m")
    assert wait_until(lambda: tabs.tracker.typed_line() == "cat src/m")
    QTest.keyClick(widget.term, Qt.Key_Tab)
    assert wait_until(lambda: shell.received.endswith(b"ain.py ")), \
        _why(widget, shell, ssh_server)
    assert tabs.last_lookup_s is not None and tabs.last_lookup_s < TabCompleter.FALLBACK_S
    widget._send(b"\r")
    assert wait_until(lambda: shell.lines[-1:] == [b"cat src/main.py "])
    # the first word: commands and ./programs, in the list
    assert wait_until(lambda: tabs.tracker.typed_line() == "")
    widget._send(b"ru")
    assert wait_until(lambda: tabs.tracker.typed_line() == "ru")
    QTest.keyClick(widget.term, Qt.Key_Tab)
    assert wait_until(lambda: tabs.popup is not None and tabs.popup.isVisible())
    assert [o.display for o in tabs.popup.visible_options()] == [
        "run-parts", "rustc", "./run.sh", "./rust"]
    QTest.keyClick(tabs.popup.list, Qt.Key_End)
    QTest.keyClick(tabs.popup.list, Qt.Key_Return)
    assert wait_until(lambda: shell.received.endswith(b"\x7f\x7f./rust "))


def test_one_ls_per_folder_within_the_cache_time(ssh_server, ssh_tab, monkeypatch):
    from shellcentral.gui.tab_completion import ListingCache
    shell = _target(ssh_server, "ash")
    widget = ssh_tab()
    assert wait_until(lambda: widget._tabs is not None and widget._tabs.tracker.cwd == HOME), \
        _why(widget, shell, ssh_server)
    tabs = widget._tabs
    widget._send(b"cat src/")
    assert wait_until(lambda: tabs.tracker.typed_line() == "cat src/")

    def listings():
        return [c for c in ssh_server.server.execs if "ls -AF '/home/u/src/'" in c]
    for _ in range(3):
        QTest.keyClick(widget.term, Qt.Key_Tab)
        assert wait_until(lambda: tabs.popup is not None and tabs.popup.isVisible())
        QTest.keyClick(tabs.popup.list, Qt.Key_Escape)
    assert len(listings()) == 1
    monkeypatch.setattr(ListingCache, "TTL", 0.2)
    qt_pump(300)
    QTest.keyClick(widget.term, Qt.Key_Tab)
    assert wait_until(lambda: len(listings()) == 2)
    assert b"\t" not in shell.received


def test_a_tab_waits_two_seconds_for_the_target_at_most():
    from shellcentral.gui.tab_completion import ListingCache, TabCompleter
    assert TabCompleter.FALLBACK_S == 2.0 and TabCompleter.LOOKUP_S <= 5.0
    assert 2.0 <= ListingCache.TTL <= 10.0           # "a few seconds" per folder


def test_a_target_that_does_not_answer_in_time_gets_the_tab_itself(ssh_server, ssh_tab,
                                                                    monkeypatch):
    from shellcentral.gui.tab_completion import TabCompleter
    shell = _target(ssh_server, "ash", hang=3.0)
    widget = ssh_tab()
    assert wait_until(lambda: widget._tabs is not None and widget._tabs.tracker.cwd == HOME), \
        _why(widget, shell, ssh_server)
    monkeypatch.setattr(TabCompleter, "FALLBACK_S", 0.4)       # (2 s: see above)
    tabs = widget._tabs
    widget._send(b"cat no")
    assert wait_until(lambda: tabs.tracker.typed_line() == "cat no")
    started = time.monotonic()
    QTest.keyClick(widget.term, Qt.Key_Tab)
    assert wait_until(lambda: b"\t" in shell.received)
    assert 0.3 < time.monotonic() - started < 3.0
    # the listing comes in late: it is kept, but nothing more is typed or shown
    assert wait_until(lambda: tabs._job is None)
    qt_pump(100)
    assert tabs.popup is None and shell.received.count(b"\t") == 1
    assert not shell.received.endswith(b"tes.txt ")
    assert tabs.cache.folder(HOME) is not None


def test_bash_on_auto_keeps_its_own_tab_with_programs_added(ssh_server, ssh_tab):
    """bash keeps its own Tab; the start line only adds the first-word rule
    (./programs), and the prompt is not set up for NikShBridge's list."""
    from shellcentral.gui.tab_completion import BASH_FIRST_WORD
    shell = _target(ssh_server, "bash")
    widget = ssh_tab()
    assert wait_until(lambda: widget._tabs is not None and widget._tabs.kind == "bash")
    assert wait_until(lambda: any(b"complete -I" in line for line in shell.lines)), \
        _why(widget, shell, ssh_server)
    assert len(shell.lines) == 1 and BASH_FIRST_WORD.encode() in shell.lines[0]
    assert not shell.set_up and widget._tabs.tracker.cwd is None    # no list set-up
    widget._send(b"cat no")
    QTest.keyClick(widget.term, Qt.Key_Tab)
    assert wait_until(lambda: shell.received.endswith(b"cat no\t"))


# ------------------------------------------- never: Windows, serial, local
def test_a_windows_target_gets_no_lookup_and_keeps_its_tab(ssh_server, ssh_tab):
    from shellcentral.gui.tab_completion import PROBE, TabCompleter
    shell = _target(ssh_server, "ash")
    windows = ssh_server.server._run

    def run(channel, cmd):
        if cmd in ("uname -s", "cmd /c ver"):
            time.sleep(0.2)                    # (the exec reply goes out first)
        if cmd == "uname -s":
            channel.sendall_stderr(b"'uname' is not recognized\r\n")
            channel.send_exit_status(1)
            channel.close()
        elif cmd == "cmd /c ver":
            channel.sendall(b"\r\nMicrosoft Windows [Version 10.0.19045]\r\n")
            channel.send_exit_status(0)
            channel.close()
        else:
            windows(channel, cmd)
    ssh_server.server._run = run
    widget = ssh_tab()
    assert wait_until(lambda: "connected" in widget.status.text())
    assert widget.handler.known_os == "windows"
    qt_pump(500)
    assert widget._tabs is None and widget.term.feed_filter is None
    assert not widget.term.findChildren(TabCompleter)
    assert PROBE not in ssh_server.server.execs and shell.lines == []
    widget._send(b"di")
    QTest.keyClick(widget.term, Qt.Key_Tab)
    assert wait_until(lambda: shell.received.endswith(b"di\t"))


def test_a_serial_tab_has_no_list(qapp, monkeypatch):
    from PySide6.QtCore import QThread
    from shellcentral.gui import session_widgets as sw
    from shellcentral.gui.tab_completion import TabCompleter

    class NoOpen(QThread):
        ok = sw._SerialConnectThread.ok
        fail = sw._SerialConnectThread.fail

        def __init__(self, *args):
            super().__init__()

        def start(self):
            pass

    sent = []
    monkeypatch.setattr(sw, "_SerialConnectThread", NoOpen)
    monkeypatch.setattr(sw.SerialSessionWidget, "_send", lambda self, data: sent.append(data))
    widget = sw.SerialSessionWidget({"name": "s", "device": "COM9", "baud": 9600})
    try:
        assert widget.term.feed_filter is None
        assert not widget.findChildren(TabCompleter)
        QTest.keyClick(widget.term, Qt.Key_Tab)
        assert sent == [b"\t"]
    finally:
        widget.close_session()
        widget.deleteLater()


def test_a_local_terminal_has_no_list(qapp, monkeypatch):
    from shellcentral.gui import local_terminal
    from shellcentral.gui.tab_completion import TabCompleter
    sent = []
    monkeypatch.setattr(local_terminal.LocalTerminalWidget, "_start", lambda self: None)
    monkeypatch.setattr(local_terminal.LocalTerminalWidget, "_on_keys",
                        lambda self, data: sent.append(data))
    widget = local_terminal.LocalTerminalWidget()
    try:
        assert widget.term.feed_filter is None
        assert not widget.findChildren(TabCompleter)
        QTest.keyClick(widget.term, Qt.Key_Tab)
        assert sent == [b"\t"]
    finally:
        widget.close_session()
        widget.deleteLater()


# ------------------------------------------------------------------ the setting
def test_the_setting_is_offered_in_settings_and_the_dialog(qapp, mode):
    from shellcentral.gui import settings, settings_api
    from shellcentral.gui.settings_dialog import SettingsDialog
    assert settings.DEFAULTS["tab_completion"] == "auto"
    field = {f["key"]: f for s in settings_api.schema()["sections"]
             for f in s["fields"]}["tab_completion"]
    assert field["type"] == "choice" and field["scope"] == "user"
    assert [c["value"] for c in field["choices"]] == ["auto", "list", "shell"]
    mode("shell")
    dlg = SettingsDialog()
    try:
        assert dlg.tab_mode.currentData() == "shell"
        dlg.tab_mode.setCurrentIndex(dlg.tab_mode.findData("list"))
        assert dlg.result_settings()["tab_completion"] == "list"
    finally:
        dlg.done(0)
        dlg.deleteLater()



def test_a_file_name_with_a_control_character_is_never_offered():
    """ls writes names as they are: a carriage return in a name, typed into
    the shell, ran what followed it ('aa\\rreboot\\rb' ran reboot)."""
    from shellcentral.gui.tab_completion import parse_ls
    assert parse_ls(["aa\rreboot\rb", "ok.txt", "esc\x1b[2Jx", "tab\there", "del\x7f"]) == [
        ("ok.txt", "file")]


def test_a_command_name_that_is_not_plain_is_never_offered():
    from shellcentral.gui.tab_completion import Completion, build_options, plan_for
    plan = plan_for("ev", "/home/u")
    options = build_options(plan, [], ["evil;reboot", "evince", "ev$(x)"])
    offered = [str(o) for o in options if isinstance(o, Completion)]
    assert "evince" in offered and "evil;reboot" not in offered and "ev$(x)" not in offered



def _real_bash():
    """A bash 5 to run the first-word rule in (Git for Windows' on Windows)."""
    import os
    import shutil
    import subprocess
    candidates = ([r"C:\Program Files\Git\bin\bash.exe"] if os.name == "nt"
                  else [shutil.which("bash") or ""])
    for path in candidates:
        if path and os.path.exists(path):
            out = subprocess.run([path, "-c", "echo ${BASH_VERSINFO[0]}"],
                                 capture_output=True, text=True, timeout=30)
            if out.returncode == 0 and out.stdout.strip().isdigit() and \
                    int(out.stdout.strip()) >= 5:
                return path
    return None


@pytest.mark.parametrize("posix", [False, True])
def test_bash_offers_the_folders_programs_on_the_first_word(tmp_path, posix):
    """In a real bash: 'hell' + Tab offers ./hello.sh (bash itself only after
    ./ is typed), with the commands and folders as before; a word with a /
    and an existing first-word rule are bash's own. Also in bash's POSIX mode
    (bash as sh), and a user's noglob stays as it was."""
    import os
    import subprocess
    from shellcentral.gui.tab_completion import BASH_FIRST_WORD
    # process substitution is not parsed in POSIX mode before bash 5.1: the
    # whole start line would fail there
    assert "<(" not in BASH_FIRST_WORD and ">(" not in BASH_FIRST_WORD
    bash = _real_bash()
    if bash is None:
        pytest.skip("no bash 5 here")
    folder = tmp_path / "work"
    (folder / "scripts").mkdir(parents=True)
    script = folder / "hello.sh"
    script.write_text("#!/bin/sh\necho hi\n")
    os.chmod(script, 0o755)
    (folder / "help.txt").write_text("not a program\n")
    probe = ("cd \"$1\"; for w in hell scr ./he; do COMP_WORDS=(\"$w\"); COMP_CWORD=0; "
             "COMPREPLY=(); _sshc_i; printf '%s=%s\\n' \"$w\" \"${COMPREPLY[*]}\"; done; "
             "complete -p -I; COMP_WORDS=(hell); COMP_CWORD=0; _sshc_i; "
             "case $- in *f*) echo glob=off;; *) echo glob=on;; esac; set -f; _sshc_i; "
             "case $- in *f*) echo noglob=kept;; *) echo noglob=lost;; esac")
    out = subprocess.run([bash] + (["--posix"] if posix else [])
                         + ["-c", BASH_FIRST_WORD + "\n" + probe, "bash",
                            str(folder).replace("\\", "/")],
                         capture_output=True, text=True, timeout=60)
    lines = dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)
    assert lines["hell"].split() == ["./hello.sh"], out.stdout + out.stderr
    assert "scripts" in lines["scr"].split()             # folders as before
    assert lines["./he"] == ""                            # bash's own (the path)
    assert "-F _sshc_i" in out.stdout
    assert lines["glob"] == "on" and lines["noglob"] == "kept"
    mine = subprocess.run([bash, "-c", "complete -I -F mine; " + BASH_FIRST_WORD
                           + "; complete -p -I"], capture_output=True, text=True, timeout=60)
    assert "-F mine" in mine.stdout and "_sshc_i" not in mine.stdout   # theirs kept


@pytest.mark.parametrize("kernel", ["Linux", "QNX"])
def test_ksh_with_the_ls_alias_on_linux_gets_both_in_its_one_line(ssh_server, ssh_tab,
                                                                  kernel):
    """A ksh whose ls colours: on a Linux kernel (its terminal takes a line of
    4095) the ls alias and the Tab list's set-up go out together; the line was
    cut to the set-up alone, losing the colours. Elsewhere (QNX: 255) the line
    stays under 250: the set-up alone."""
    from shellcentral.gui import session_widgets as sw
    from shellcentral.gui.tab_completion import setup_part
    shell = _target(ssh_server, "ksh")
    run = ssh_server.server._run

    def answer_ls(channel, cmd):
        if cmd != sw._LS_PROBE:
            return run(channel, cmd)
        time.sleep(0.2)
        try:
            channel.sendall(f"/bin/ksh\nls-colour-ok\n{kernel}\n".encode())
            channel.send_exit_status(0)
            channel.close()
        except Exception:
            pass
    ssh_server.server._run = answer_ls
    widget = ssh_tab()
    assert wait_until(lambda: any(b"7719" in line for line in shell.lines)), \
        _why(widget, shell, ssh_server)
    line = next(line for line in shell.lines if b"7719" in line)
    assert setup_part("ksh").encode() in line
    if kernel == "Linux":
        assert sw._LS_PART.encode() in line
    else:
        assert sw._LS_PART.encode() not in line and len(line) + 1 <= sw._LINE_MAX
    assert line.endswith(sw._LS_END_KSH.encode())         # ksh's print: QNX has no printf
    assert len(" " + "; ".join([setup_part("ksh"), sw._LS_END_KSH]) + "\r") <= sw._LINE_MAX

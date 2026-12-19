"""The Logs page: what a target can show, the command it is sent, how it stops
and what a failure says. The targets are scripted (sshserver.LogTarget); the
command texts also run in the real shells of this PC, where there are any."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")

from sshserver import LogTarget  # noqa: E402

from shellcentral.gui import log_sources  # noqa: E402


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


def qnx(**opts):
    return LogTarget("QNX", {"slog2info": "/proc/boot/slog2info"}, **opts)


def systemd(**opts):
    return LogTarget("Linux", {"journalctl": "/usr/bin/journalctl",
                               "dmesg": "/usr/bin/dmesg", "tail": "/usr/bin/tail"},
                     dmesg_follow=True, **opts)


@pytest.fixture
def page(qapp, ssh, ssh_server):
    """page(target, command) -> a Logs page on a connection to it."""
    from shellcentral.gui.logs_tab import LogsTab
    made = []

    def make(target, own_command=None):
        ssh_server.server.log_target = target
        tab = LogsTab() if own_command is None else LogsTab(own_command)
        ssh._remote_os = "linux"              # (the connect thread asked already)
        tab.set_handler(ssh)
        made.append(tab)
        return tab
    yield make
    for tab in made:
        tab.close_tab()
        tab.deleteLater()


def run(tab, command=None):
    """Start (with *command* typed) and wait for the stream's end."""
    if command is not None:
        tab.cmd.setEditText(command)
    tab._start()
    assert wait_until(lambda: tab._thread is None and not tab._busy())
    return tab.view.toPlainText()


# ---------------------------------------------------------------- the bug
@pytest.mark.parametrize("make, command, shown", [
    (qnx, "slog2info", "slog2info line 1"), (systemd, "journalctl", "journalctl line 1")])
def test_a_target_without_the_profile_files_shows_its_log(page, make, command, shown):
    """``. $HOME/.profile`` on a login with no home folder ended the shell
    before the log command ran: all the page showed was the server's "Could
    not chdir to home directory /root: No such file or directory"."""
    text = run(page(make()), command)
    assert shown in text
    assert "No such file or directory" not in text


SHELLS = [s for s in dict.fromkeys(filter(None, (
    shutil.which(name) or next((p for p in (rf"C:\Program Files\Git\usr\bin\{name}.exe",)
                                if os.path.exists(p)), None)
    for name in ("dash", "sh", "bash", "busybox", "ksh", "mksh"))))]


def in_shell(shell, text, home, env=None):
    """What the real *shell* says to ``-c text``: (exit code, stdout, stderr)."""
    argv = [shell, "sh"] if "busybox" in os.path.basename(shell) else [shell]
    r = subprocess.run([*argv, "-c", text], stdin=subprocess.DEVNULL, timeout=60,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env={**os.environ, "HOME": home, **(env or {})})
    return r.returncode, r.stdout.decode(), r.stderr.decode()


class Recorder:
    known_os = "linux"

    def __init__(self):
        self.sent = []

    def iter_lines(self, command, stop_event=None, get_pty=True, **_more):
        self.sent.append((command, get_pty))
        return iter(())


def sent_for(qapp, command):
    from shellcentral.gui.logs_tab import LogsTab
    tab, handler = LogsTab(), Recorder()
    tab.set_handler(handler)
    run(tab, command)
    tab.close_tab()
    tab.deleteLater()
    return handler.sent[0][0]


@pytest.mark.skipif(not SHELLS, reason="no sh on this PC")
@pytest.mark.parametrize("shell", SHELLS, ids=os.path.basename)
def test_the_command_runs_in_a_real_shell_without_a_profile(qapp, tmp_path, shell):
    code, out, err = in_shell(shell, sent_for(qapp, "echo it ran; (exit 7)"),
                              (tmp_path / "missing").as_posix())
    assert "it ran" in out.splitlines(), (code, out, err)
    assert code == 7


# ---------------------------------------------------------------- what real shells do with it
def profile_home(tmp_path, text):
    """A home folder whose ~/.profile is *text*."""
    (tmp_path / ".profile").write_text(text, encoding="utf-8", newline="\n")
    return tmp_path.as_posix()


def without_etc(text):
    """*text* with an /etc/profile that does not exist on this PC."""
    return text.replace("/etc/profile", "/no-such-folder/profile")


PROFILES = {
    "sets a variable": ("SC_MARK=set; export SC_MARK\n", "set"),
    "its last command is false": ("SC_MARK=set; export SC_MARK\nfalse\n", "set"),
    "prints": ("echo welcome\nSC_MARK=set; export SC_MARK\n", "set"),
    "reads its input": ("read answer\nSC_MARK=set; export SC_MARK\n", "set"),
    "ends the shell": ("SC_MARK=set; export SC_MARK\nexit 5\n", ""),
    "reads a missing file": (". /no-such-folder/more\n", ""),
    "is not valid": ("if then fi (\n", ""),
}


@pytest.mark.skipif(not SHELLS, reason="no sh on this PC")
@pytest.mark.parametrize("shell", SHELLS, ids=os.path.basename)
@pytest.mark.parametrize("name", PROFILES)
def test_no_profile_keeps_the_command_from_running(tmp_path, shell, name):
    text, mark = PROFILES[name]
    command = log_sources.build_command('echo "ran [$SC_MARK]"; (exit 7)')
    code, out, err = in_shell(shell, without_etc(command), profile_home(tmp_path, text))
    lines = out.splitlines()
    assert code == 7 and err == "", (code, out, err)
    assert lines[-1].startswith("ran ["), out
    if "/more" not in text:                    # (bash itself reads on after it)
        assert lines[-1] == f"ran [{mark}]"
    assert log_sources.pid_of(lines[0]) and len(lines) == 2


@pytest.mark.skipif(not SHELLS, reason="no sh on this PC")
@pytest.mark.parametrize("shell", SHELLS, ids=os.path.basename)
def test_a_real_shell_answers_what_the_target_has(tmp_path, shell):
    """The tools are found on the PATH the login's profile sets."""
    tools = tmp_path / "log tools"
    tools.mkdir()
    for name, text in (("slog2info", "echo slog \"$@\""), ("dmesg", "echo usage: dmesg [-w]")):
        (tools / name).write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8", newline="\n")
        (tools / name).chmod(0o755)
    folder = tools.as_posix()
    if os.name == "nt":                        # (a PATH entry of Git's shells)
        folder = f"/{folder[0].lower()}{folder[2:]}"
    home = profile_home(tmp_path, f'PATH="{folder}:$PATH"; export PATH\n')
    code, out, err = in_shell(shell, without_etc(log_sources.probe_command()), home)
    found = log_sources.parse(out)
    assert code == 0 and found is not None, (code, out, err)
    assert found.system and found.tools["slog2info"] == f"{folder}/slog2info"
    assert found.dmesg_follows and "journalctl" not in found.tools
    # ... and one runs by its path, which needs its quotes
    command = log_sources.resolve("slog2info -w \"a b\" | tail -n 1", found)
    assert command.startswith(f"'{folder}/slog2info' -w")
    code, out, err = in_shell(shell, without_etc(log_sources.build_command(command)), home)
    assert (code, out.splitlines()[1:]) == (0, ["slog -w a b"]), err


# ---------------------------------------------------------------- what is offered
def rows(tab):
    """The command list: {command: reason it cannot be picked}."""
    from PySide6.QtCore import Qt
    model = tab.cmd.model()
    out = {}
    for i in range(tab.cmd.count()):
        item = model.item(i)
        why = item.data(int(Qt.UserRole) + 1) or ""
        assert item.isEnabled() is (not why)
        assert item.toolTip().lower() == why.lower() or not why
        out[item.text()] = why
    return out


def shown(tab):
    """Show the page and wait for what the target has."""
    tab.show()
    assert wait_until(lambda: tab._target.found is not None and any(rows(tab).values()))
    return rows(tab)


def test_a_qnx_target_offers_its_own_sources(page):
    target = LogTarget("QNX", {"slog2info": "/proc/boot/slog2info"})
    tab = page(target)
    assert not any(rows(tab).values())                   # nothing known: all offered
    assert tab.cmd.currentText() == "journalctl -f" and target.probes == []
    why = shown(tab)
    assert why["slog2info"] == why["slog2info -w"] == ""
    assert why["journalctl"] == why["logread -f"] == why["dmesg"] == "not on a QNX target"
    assert why["sloginfo"] == "sloginfo not found on this target"
    assert why["tail -F /var/log/messages"] == "tail not found on this target"
    assert tab.cmd.currentText() == "slog2info -w"       # nobody had picked one
    assert len(target.probes) == 1 and "\r" not in target.probes[0]


def test_a_linux_target_offers_its_own_sources(page):
    target = systemd(files=["/var/log/syslog"])
    why = shown(page(target))
    assert [c for c, reason in why.items() if not reason] == [
        "journalctl -f", "dmesg -w", "tail -F /var/log/syslog", "journalctl", "dmesg"]
    assert why["slog2info"] == "not on a Linux target"
    assert why["logread"] == "logread not found on this target"
    assert why["tail -F /var/log/messages"] == "/var/log/messages not found on this target"


def test_the_list_shows_the_reason_in_the_row(page):
    from PySide6.QtWidgets import QStyleOptionViewItem
    tab = page(qnx())
    shown(tab)
    option = QStyleOptionViewItem()
    index = tab.cmd.model().index(tab.cmd.findText("journalctl"), 0)
    tab.cmd.itemDelegate().initStyleOption(option, index)
    assert option.text == "journalctl   (not on a QNX target)"
    assert tab.cmd.itemText(index.row()) == "journalctl"
    for command, text in (("slog2info", "slog2info   (prints once)"),
                          ("slog2info -w", "slog2info -w")):
        tab.cmd.itemDelegate().initStyleOption(
            option, tab.cmd.model().index(tab.cmd.findText(command), 0))
        assert option.text == text


@pytest.mark.parametrize("theme_name", ["dark", "light"])
def test_a_row_that_cannot_be_picked_is_painted_grey(page, theme_name):
    """The theme gives list rows a text colour, which held for disabled ones too."""
    from shellcentral.gui import theme
    tab = page(qnx())
    tab.setStyleSheet(theme.stylesheet(theme_name))
    shown(tab)
    view = tab.cmd.view()
    tab.cmd.showPopup()

    def strongest(command):
        """How far the row's text stands out from its ground."""
        index = tab.cmd.model().index(tab.cmd.findText(command), 0)
        image = view.viewport().grab(view.visualRect(index)).toImage()
        light = [image.pixelColor(x, y).lightness() for x in range(image.width())
                 for y in range(4, image.height() - 4)]
        return max(light) - min(light)
    try:
        assert strongest("dmesg") < 0.8 * strongest("slog2info -w")
    finally:
        tab.cmd.hidePopup()


def test_without_an_answer_every_source_is_offered(page):
    target = systemd(answers=False)
    tab = page(target)
    tab.show()
    assert wait_until(lambda: target.probes and tab._target._asks)
    assert not any(rows(tab).values())
    assert "journalctl line 1" in run(tab, "journalctl")     # as typed
    assert target.ran == ["journalctl"] and len(target.probes) == 4   # (no answer by any way: taken once more)


def found(system, *tools, files=(), unreadable=(), follows=False):
    return log_sources.Found(system, {t: f"/bin/{t}" for t in tools},
                             tuple([*files, *unreadable]), tuple(files), follows)


@pytest.mark.parametrize("command, target, instead", [
    ("journalctl -f", found("Linux", "logread", "dmesg"), "logread -f"),
    ("journalctl -f", found("Linux", "dmesg", "tail", follows=True), "dmesg -w"),
    ("journalctl -f", found("Linux", "dmesg", "tail", files=["/var/log/messages"]),
     "tail -F /var/log/messages"),
    ("journalctl -f", found("Linux", "dmesg", "tail", files=["/var/log/syslog"],
                            unreadable=["/var/log/messages"]), "tail -F /var/log/syslog"),
    ("journalctl -f", found("Linux", "dmesg"), "dmesg"),
    ("journalctl", found("Linux", "logread", "dmesg"), "logread"),
    ("slog2info", found("QNX", "sloginfo"), "sloginfo"),
    ("slog2info -w", found("QNX", "sloginfo"), "sloginfo -w"),
    ("slog2info", found("QNX"), "slog2info"),                # nothing stands in
    ("journalctl -u ssh", found("Linux", "logread"), "journalctl -u ssh"),   # typed
    ("journalctl", None, "journalctl"),
])
def test_what_stands_in_for_a_missing_source(command, target, instead):
    assert log_sources.stand_in(command, target) == instead


def test_a_qnx_that_cannot_start_uname_is_still_a_qnx():
    out = "shellcentral-target-begin\r\nos \r\nprocboot\r\nshellcentral-target-end\r\n"
    assert log_sources.parse(out).system == "QNX"
    assert log_sources.parse(out.replace("-end", "")) is None


# ---------------------------------------------------------------- the command sent
def test_the_exact_command_sent(page):
    """One exec string: the environment, the pagers off, the process's line,
    the command by its path; on a pty, with no carriage return."""
    target = qnx()
    tab = page(target)
    text = run(tab, " slog2info  -b sys\r")
    assert "slog2info line 1" in text and "#shellcentral-logs" not in text
    tag = re.search(r"#shellcentral-logs(-[0-9a-f]{8}) ", target.commands[0]).group(1)
    assert target.commands == [log_sources.build_command("/proc/boot/slog2info  -b sys", tag=tag)]
    sent = target.commands[0]
    assert "\r" not in sent and "\n" not in sent
    assert "SYSTEMD_PAGER=cat PAGER=cat" in sent and "/proc/boot" in sent
    assert len(target.probes) == 1                       # (Start asked, once)


def test_start_shows_the_stand_in_and_says_so(page):
    target = LogTarget("Linux", {"logread": "/sbin/logread"})
    tab = page(target)
    tab.cmd.activated.emit(0)                            # picked: the page keeps it
    text = run(tab, "journalctl")
    assert text.splitlines() == ["[journalctl: journalctl not found on this target. "
                                 "Showing logread]", "logread line 1",
                                 "[/sbin/logread: finished: printed once]"]
    assert target.ran == ["/sbin/logread"]


def test_a_windows_target_gets_the_command_as_typed(qapp):
    from shellcentral.gui.logs_tab import LogsTab
    tab, handler = LogsTab(), Recorder()
    handler.known_os = "windows"
    tab.set_handler(handler)
    tab.show()
    run(tab, "Get-Content -Wait app.log")
    assert handler.sent == [("Get-Content -Wait app.log", False)]
    assert not any(rows(tab).values())
    tab.close_tab()
    tab.deleteLater()


# ---------------------------------------------------------------- Stop
def following(tab, command="slog2info -w"):
    tab.cmd.setEditText(command)
    tab._start()
    assert wait_until(lambda: "line 1" in tab.view.toPlainText())


def test_stop_ends_the_command_on_the_target(page):
    target = qnx()
    tab = page(target)
    following(tab)
    t0 = time.perf_counter()
    tab._stop()
    assert time.perf_counter() - t0 < 0.3                # the window does not wait
    assert wait_until(lambda: target.ends == ["ctrl-c"])
    assert wait_until(lambda: not tab._running(tab._stopping))
    assert not target.killed.is_set()
    assert "exit code" not in tab.view.toPlainText()     # a Stop is no failure


def test_stop_kills_the_process_that_ignores_ctrl_c(page, ssh_server):
    target = qnx(deaf=True)
    tab = page(target)
    following(tab)
    tab._stop()
    assert wait_until(lambda: target.ends == ["ctrl-c, ignored", "killed"])
    kills = [c for c in ssh_server.server.execs if c.startswith("kill")]
    assert kills == ["kill -TERM -4242 2>/dev/null || kill -TERM 4242"]


def test_closing_the_session_ends_the_command_first(qapp, ssh_server):
    """The whole session widget: connecting asks the target nothing for the
    Logs page, its own command is offered first, and closing it stops the
    command on the target before the connection goes."""
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    target = ssh_server.server.log_target = qnx()
    session = {"name": "bench", "host": "127.0.0.1", "port": ssh_server.port, "user": "u",
               "ignore_hostkey": True, "log_cmd": "slog2info -b app -w"}
    widget = SshSessionWidget(session, "good", "")
    try:
        assert wait_until(lambda: widget.handler is not None)
        widget.show()
        tab = widget.logs_tab
        assert tab.cmd.itemText(0) == tab.cmd.currentText() == "slog2info -b app -w"
        qt_pump(300)
        assert target.probes == []
        widget.inner.setCurrentWidget(tab)
        assert wait_until(lambda: len(target.probes) == 1)
        tab._start()
        assert wait_until(lambda: "line 1" in tab.view.toPlainText())
        assert target.ran[-1] == "/proc/boot/slog2info -b app -w"
    finally:
        t0 = time.perf_counter()
        widget.close_session()
        took = time.perf_counter() - t0
    assert took < 1.0
    assert wait_until(lambda: target.ends == ["ctrl-c"])
    assert qtutil.wait_for_teardowns(10)
    widget.deleteLater()


# ---------------------------------------------------------------- a failure
def test_a_failure_says_what_ran_and_how_it_ended(page):
    tab = page(qnx())
    tab.filter.setText("nothing matches this")
    tab._apply_filter()
    assert run(tab, "slog2info --bad").splitlines() == [
        "[/proc/boot/slog2info --bad: failed with exit code 3]",
        "[it said: unknown option --bad]"]


def test_a_command_that_is_not_there_names_the_ones_that_are(page):
    text = run(page(qnx()), "applog -x")
    assert text.splitlines() == [
        "sh: applog: not found", "[applog -x: failed with exit code 127]",
        "[it said: sh: applog: not found]", "[on this target: slog2info -w, slog2info]"]


def test_iter_lines_reports_the_exit_code_only_when_asked(ssh):
    status = {"exit_code": None}
    assert list(ssh.iter_lines("exit 4", _status=status)) == ["failing"]
    assert status == {"exit_code": 4}
    assert list(ssh.iter_lines("exit 4")) == ["failing"]


# ---------------------------------------------------------------- the session's own command
def test_the_sessions_own_command_is_first_and_never_replaced(page):
    target = LogTarget("QNX", {"slog2info": "/proc/boot/slog2info"})
    tab = page(target, "journalctl -f")                  # (also a source, not there)
    why = shown(tab)
    assert list(why)[0] == "journalctl -f" and why["journalctl -f"] == ""
    assert list(why).count("journalctl -f") == 1
    assert tab.cmd.currentText() == "journalctl -f"
    assert "failed with exit code 127" in run(tab)
    assert target.ran == ["journalctl -f"]


def test_the_dialog_keeps_the_log_command(qapp):
    from shellcentral.gui.session_dialog import SessionDialog
    from shellcentral.gui.sessions import SessionStore
    old = {"name": "old bench", "type": "ssh", "host": "h"}      # saved without it
    dialog = SessionDialog(existing=old)
    assert dialog.log_cmd.text() == ""
    dialog.log_cmd.setText("  tail -F /var/log/app.log ")
    store = SessionStore()
    store.save(dialog.result_session())
    saved = SessionStore().get("old bench")
    assert saved["log_cmd"] == "tail -F /var/log/app.log"
    again = SessionDialog(existing=saved)
    assert again.log_cmd.text() == "tail -F /var/log/app.log"
    assert not again.log_cmd.isHidden()
    again.rb["serial"].setChecked(True)                  # no Logs page there
    assert again.log_cmd.isHidden()
    store.delete("old bench")
    for d in (dialog, again):
        d.deleteLater()


def test_a_reconnect_forgets_what_the_target_had(page, ssh, ssh_server):
    tab = page(qnx())
    shown(tab)
    tab.hide()
    target = ssh_server.server.log_target = systemd()    # (another image was flashed)
    tab.set_handler(ssh)
    assert not any(rows(tab).values()) and target.probes == []
    why = shown(tab)
    assert why["journalctl"] == "" and why["slog2info"] == "not on a Linux target"
    assert tab.cmd.currentText() == "journalctl -f" and len(target.probes) == 1


# ---------------------------------------------------------------- a QNX whose exec starts nothing
@pytest.fixture
def unit(page, ssh_server):
    """unit(target) -> the Logs page on a head unit: its exec sessions cannot
    start programs, a login shell can."""
    def make(target, own_command=None):
        ssh_server.server.qnx = True
        return page(target, own_command)
    return make


def test_a_log_comes_through_a_login_shell_where_exec_starts_nothing(unit, ssh_server):
    target = qnx()
    tab = unit(target)
    text = run(tab, "slog2info")
    assert text.splitlines() == [                        # no prompt, echo, banner, mark
        "slog2info line 1", "[/proc/boot/slog2info: finished: printed once]"]
    assert tab.statusrow.text().startswith("○ finished: printed once — ")
    assert target.ran == ["/proc/boot/slog2info"]
    assert wait_until(lambda: rows(tab)["journalctl"] == "not on a QNX target")
    # the way is remembered: one look by exec, one in a shell, then only the log
    execs = len(ssh_server.server.execs)
    assert run(tab, "slog2info -b x").splitlines()[-2] == "slog2info line 1"
    assert len(ssh_server.server.execs) == execs and len(target.shell_probes) == 1
    # (a QNX terminal takes lines of at most 255 characters)
    assert max(map(len, ssh_server.server.shell_lines)) < 250


def test_the_login_shell_streams_and_stop_ends_it(unit, ssh_server):
    target = qnx()
    tab = unit(target)
    following(tab)
    assert tab._thread is not None
    before = ssh_server.server.shell_exits
    tab._stop()
    assert wait_until(lambda: target.ends == ["ctrl-c"])
    assert wait_until(lambda: ssh_server.server.shell_exits == before + 1)
    assert wait_until(lambda: not tab._running(tab._stopping))
    assert tab.view.toPlainText() == "slog2info line 1"


def test_stop_in_the_login_shell_kills_what_ignores_ctrl_c(unit):
    target = qnx(deaf=True)
    tab = unit(target)
    following(tab)
    tab._stop()
    assert wait_until(lambda: target.ends == ["ctrl-c, ignored", "killed"])
    assert wait_until(lambda: not tab._running(tab._stopping))


def test_the_login_shell_gives_the_exit_code(unit):
    assert run(unit(qnx()), "slog2info --bad").splitlines() == [
        "unknown option --bad", "[/proc/boot/slog2info --bad: failed with exit code 3]",
        "[it said: unknown option --bad]"]


def test_a_reconnect_forgets_the_way_too(unit, ssh, ssh_server):
    tab = unit(qnx())
    assert "line 1" in run(tab, "slog2info")
    ssh_server.server.qnx = False
    target = ssh_server.server.log_target = qnx()
    tab.set_handler(ssh)
    assert "line 1" in run(tab, "slog2info")
    assert len(target.probes) == 1 and target.shell_probes == []


def test_a_unix_whose_uname_does_not_start_is_asked_in_a_login_shell():
    """The exec could answer (the shell's builtins), but starts no program."""
    begin, end = "shellcentral-target-begin\n", "shellcentral-target-end\n"
    tools = "tool slog2info /proc/boot/slog2info\n"
    assert not log_sources.parse(begin + "os \nuname 126\n" + tools + end).starts
    assert log_sources.parse(begin + "os QNX\nuname 0\n" + tools + end).starts


@pytest.mark.skipif(not SHELLS, reason="no sh on this PC")
@pytest.mark.parametrize("shell", SHELLS, ids=os.path.basename)
def test_a_real_shell_reads_the_login_shells_lines(tmp_path, shell):
    """What the login shell is sent, as a shell's input: the log command's
    process is the one named, and the exit code is the command's."""
    from shellcentral.core import SSHHandler
    command = log_sources.build_command("echo \"it's [$PAGER]\"; (exit 6)", login=True)
    probe = log_sources.probe_command(login=True)
    argv = [shell, "sh"] if "busybox" in os.path.basename(shell) else [shell]

    def feed(text):
        script = "PAGER=cat; " + SSHHandler._login_script(text, None, "7") + "\n"
        assert max(map(len, script.split("\n"))) < 250
        return subprocess.run(argv, input=script.encode(), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=60,
                              env={**os.environ, "HOME": str(tmp_path)}).stdout.decode()
    out = feed(command).splitlines()
    assert out[0] == "NDKBEGIN7" and out[2:] == ["it's [cat]", "NDKEND7:6"]
    assert log_sources.pid_of(out[1]) > 1
    out = feed(probe)
    assert log_sources.parse(out).starts and out.endswith("NDKEND7:0\n")


# ---------------------------------------------------------------- the view's text
def test_the_view_has_the_terminals_font_and_size(page):
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication
    from shellcentral.gui import settings, vt100
    old = settings.term_font_size()
    settings.save({"term_font_size": 12})
    term = vt100.Vt100Terminal(lambda data: None)
    try:
        tab = page(qnx())
        tab.show()

        def sizes():
            return tab.view.font().pointSize(), term._font_size

        def press(widget, key):
            QApplication.sendEvent(widget, QKeyEvent(QEvent.KeyPress, key, Qt.ControlModifier))

        def wheel(steps):
            QApplication.sendEvent(tab.view.viewport(), QWheelEvent(
                QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120 * steps), Qt.NoButton,
                Qt.ControlModifier, Qt.NoScrollPhase, False))
        assert sizes() == (12, 12)
        assert tab.view.font().families() == term._font.families()
        wheel(1)
        assert sizes() == (13, 13)
        wheel(-1)
        press(tab.view, Qt.Key_Plus)
        press(tab.view, Qt.Key_Plus)
        assert sizes() == (14, 14)
        press(tab.view, Qt.Key_Minus)
        assert sizes() == (13, 13)
        press(tab.view, Qt.Key_0)
        assert sizes() == (11, 11)
        vt100._pump().zoom(16)                           # a terminal's zoom
        assert sizes() == (16, 16)
        settings.save({"term_font_size": 9})             # Settings
        assert sizes() == (9, 9)
    finally:
        vt100._pump()._save_size.stop()
        vt100._pump()._size = None
        settings.save({"term_font_size": old})
        term.cleanup()
        term.deleteLater()

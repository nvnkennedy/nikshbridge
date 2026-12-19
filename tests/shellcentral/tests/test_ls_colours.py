"""ls colours on targets whose shell does not colour a listing by itself: one
line, set quietly after the first prompt, only where it can work."""

from __future__ import annotations

import threading
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")



def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(25)
    return predicate()


def screen(term):
    s = term.screen
    return "".join(s.row_text(i) for i in range(s.total_rows))


@pytest.fixture()
def target(ssh_server, monkeypatch):
    """The loopback server as a busybox target: its exec answers the probe, its
    shell shows a banner and a prompt, records what is typed, and runs the ls
    line (printing the mark) unless told not to."""
    from shellcentral.gui import session_widgets
    # (a loaded machine draws slowly: the first prompt is not given up on)
    monkeypatch.setattr(session_widgets, "_LS_GIVE_UP_S", 30.0)
    server = ssh_server.server
    state = {"shell": "/bin/sh", "windows": False, "mark": True, "typed": [],
             "prompt": b"$ ", "late": b""}
    real_run = server._run

    def run(channel, cmd):
        time.sleep(0.2)                  # (the exec request's reply goes out first)
        if cmd == session_widgets._LS_PROBE:
            channel.sendall(f"{state['shell']}\nls-colour-ok\n".encode())
            server._finish(channel, 0)
        elif state["windows"] and cmd == "uname -s":
            server._finish(channel, 1)
        elif state["windows"] and cmd == "cmd /c ver":
            channel.sendall(b"Microsoft Windows [Version 10.0.19045]\n")
            server._finish(channel, 0)
        else:
            real_run(channel, cmd)

    def shell_request(channel):
        def serve():
            try:
                channel.sendall(b"BusyBox v1.36 built-in shell (ash)\r\n" + state["prompt"])
                while True:
                    data = channel.recv(4096)
                    if not data:
                        break
                    state["typed"].append(data)
                    if b"alias ls" in data and state["late"]:
                        channel.sendall(state["late"])   # output that came meanwhile
                    channel.sendall(data.replace(b"\r", b"\r\n"))       # the echo
                    if b"alias ls" in data and state["mark"]:
                        channel.sendall(session_widgets._LS_MARK + b"$ ")
                    if b"alias ls" in data and state.get("end"):
                        channel.sendall(b"output-before-the-end\r\n")
                        channel.send_exit_status(0)
                        channel.close()
                        break
            except Exception:
                pass
        threading.Thread(target=serve, daemon=True).start()
        return True
    monkeypatch.setattr(server, "_run", run)
    monkeypatch.setattr(server, "check_channel_shell_request", shell_request)
    return ssh_server, state


@pytest.fixture()
def open_tab(qapp):
    from shellcentral.gui import qtutil
    made = []

    def make(port):
        from shellcentral.gui.session_widgets import SshSessionWidget
        widget = SshSessionWidget({"name": "t", "type": "ssh", "host": "127.0.0.1",
                                   "port": port, "user": "u", "ignore_hostkey": True},
                                  "good", "")
        made.append(widget)
        assert wait_until(lambda: widget.handler is not None and widget.reader is not None)
        return widget
    yield make
    for widget in made:
        widget.close_session()
        widget.deleteLater()
    assert qtutil.wait_for_teardowns(10)


def typed_lines(state):
    return [chunk for chunk in state["typed"] if b"alias ls" in chunk]


def test_the_line_is_sent_once_and_not_shown(target, open_tab):
    (server, state) = target
    tab = open_tab(server.port)
    assert wait_until(lambda: typed_lines(state))
    assert wait_until(lambda: tab._ls_hold is None)      # its mark came
    qt_pump(300)
    assert len(typed_lines(state)) == 1
    text = screen(tab.term)
    assert "BusyBox v1.36 built-in shell" in text and "$" in text
    assert "alias" not in text and "7719" not in text
    assert tab._ls_hold is None


def test_not_when_the_setting_is_off(target, open_tab, monkeypatch):
    from shellcentral.gui import session_widgets, settings
    monkeypatch.setattr(settings, "get", lambda key, _real=settings.get:
                        False if key == "ls_colors" else _real(key))
    (server, state) = target
    open_tab(server.port)
    qt_pump(600)
    assert typed_lines(state) == []
    assert session_widgets._LS_PROBE not in server.server.execs


def test_not_on_a_windows_target(target, open_tab):
    from shellcentral.gui import session_widgets
    (server, state) = target
    state["windows"] = True
    open_tab(server.port)
    qt_pump(600)
    assert typed_lines(state) == []
    assert session_widgets._LS_PROBE not in server.server.execs


def test_not_with_a_shell_that_is_not_posix(target, open_tab):
    (server, state) = target
    state["shell"] = "/bin/csh"
    open_tab(server.port)
    qt_pump(600)
    assert typed_lines(state) == []


def test_with_no_mark_in_time_the_output_is_shown_but_not_the_line(target, open_tab,
                                                                    monkeypatch):
    """No mark (a shell without printf, a head unit's QNX): the line's echo
    was shown after the hold, injected line and all."""
    from shellcentral.gui import session_widgets
    monkeypatch.setattr(session_widgets, "_LS_HOLD_MS", 300)
    (server, state) = target
    state["mark"] = False
    tab = open_tab(server.port)
    assert wait_until(lambda: typed_lines(state))
    tab._send(b"after\r")                         # what the shell says next is shown
    assert wait_until(lambda: "after" in screen(tab.term), 5)
    assert tab._ls_hold is None
    text = screen(tab.term)
    assert "alias" not in text and "7719" not in text and "BusyBox" in text


def test_the_setting_is_in_settings_and_the_schema():
    from shellcentral.gui import settings, settings_api
    assert settings.DEFAULTS["ls_colors"] is True
    fields = {f["key"]: f for s in settings_api.schema()["sections"] for f in s["fields"]}
    assert fields["ls_colors"]["type"] == "bool"



def test_the_line_starts_with_a_space_and_goes_only_to_minimal_shells(target, open_tab):
    from shellcentral.gui import session_widgets
    assert not session_widgets._LS_PART.startswith(" ")    # (the line adds the space)
    (server, state) = target
    state["shell"] = "/bin/bash"                       # bash sets an alias of its own
    open_tab(server.port)
    qt_pump(1200)
    assert typed_lines(state) == []


def test_nothing_typed_or_sent_is_ever_mixed_with_the_line(target, open_tab):
    """Text typed at once (or a host program's first line) went out joined with
    the line, 600 ms after the connect: 'rm -rf /tmp/build' + 'alias …' ran."""
    (server, state) = target
    state["prompt"] = b""                              # the prompt comes later
    tab = open_tab(server.port)
    tab._send(b"rm -rf /tmp/build")                    # typed, no Enter yet
    qt_pump(1500)
    assert typed_lines(state) == []
    assert b"rm -rf /tmp/build" in b"".join(state["typed"])


def test_a_host_line_sent_on_connected_arrives(target, qapp):
    """connected was emitted before the session's writer existed: a host's
    first line, sent from its handler (as EMBEDDING.md shows), was dropped."""
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    (server, state) = target
    widget = SshSessionWidget({"name": "t", "type": "ssh", "host": "127.0.0.1",
                               "port": server.port, "user": "u", "ignore_hostkey": True},
                              "good", "")
    widget.connected.connect(lambda up, _msg: up and widget._send(b"uname -a\r"))
    try:
        assert wait_until(lambda: b"uname -a" in b"".join(state["typed"]))
        qt_pump(800)
        assert typed_lines(state) == []                # and no ls line after it
    finally:
        widget.close_session()
        widget.deleteLater()
        assert qtutil.wait_for_teardowns(10)


def test_only_the_echo_is_hidden(target, open_tab):
    """Everything up to the mark used to be dropped: output that came between
    the line and its echo (a late banner) was never shown or captured."""
    (server, state) = target
    state["late"] = b"Last login: Sat Dec  5 20:00\r\n"
    tab = open_tab(server.port)
    assert wait_until(lambda: typed_lines(state))
    assert wait_until(lambda: tab._ls_hold is None)
    qt_pump(200)
    text = screen(tab.term)
    assert "Last login: Sat Dec" in text and "alias" not in text


def test_no_line_without_a_prompt(target, open_tab, monkeypatch):
    from shellcentral.gui import session_widgets
    monkeypatch.setattr(session_widgets, "_LS_GIVE_UP_S", 1.0)
    (server, state) = target
    state["prompt"] = b"Password: "                    # not a shell prompt
    tab = open_tab(server.port)
    assert wait_until(lambda: tab._ls_waiting_since is None, 15)    # given up
    assert typed_lines(state) == []


def test_the_probe_leaves_no_line_in_the_log(target, make_config):
    from shellcentral import SSHHandler
    from shellcentral.gui import session_widgets
    (server, state) = target
    seen = []
    handler = SSHHandler(make_config(), safe=True, quiet=True, log_callback=seen.append)
    handler.connect()
    try:
        handler._remote_os = "linux"
        before = len(seen)
        assert session_widgets._ls_colours_wanted(handler) is True
        assert seen[before:] == []                     # a check: no lines in the log
        handler.run("echo after")                      # and the log works again
        assert len(seen) > before
    finally:
        handler.disconnect()


def test_held_output_is_shown_before_the_end_of_the_shell(target, open_tab, monkeypatch):
    """The shell ended (or the link dropped) before the line's mark came: what
    was held is shown at once, before the notice of the end (it waited for
    the hold's timer, after the notice, or was lost on a reconnect)."""
    from shellcentral.gui import session_widgets
    monkeypatch.setattr(session_widgets, "_LS_HOLD_MS", 60000)
    (server, state) = target
    state["mark"], state["end"] = False, True
    tab = open_tab(server.port)
    assert wait_until(lambda: "remote shell ended" in screen(tab.term), 20), screen(tab.term)
    text = screen(tab.term)
    assert "output-before-the-end" in text
    assert text.index("output-before-the-end") < text.index("remote shell ended")
    assert tab._ls_hold is None


def test_the_timer_of_an_earlier_line_leaves_a_later_hold_alone(target, open_tab,
                                                                monkeypatch):
    """A reconnect within the hold's time: the first line's timer must not
    release the next connection's hold (its echo would be shown)."""
    from shellcentral.gui import session_widgets
    monkeypatch.setattr(session_widgets, "_LS_HOLD_MS", 60000)
    (server, state) = target
    state["mark"] = False
    tab = open_tab(server.port)
    assert wait_until(lambda: tab._ls_hold is not None)
    earlier = tab._ls_hold
    later = tab._ls_hold = (bytearray(b"held"), time.monotonic())
    tab._release_ls_hold(earlier)                  # the earlier line's timer
    assert tab._ls_hold is later
    tab._release_ls_hold(later)                    # its own
    assert tab._ls_hold is None and "held" in screen(tab.term)


def test_held_output_is_shown_in_order_on_a_reconnect_asked_for(target, open_tab,
                                                               monkeypatch):
    """Reconnect asked for while the start line's output is held: what was held
    comes before the reconnect's notices (it came after them, with the line's
    echo, once the new connection replaced the reader)."""
    from shellcentral.gui import session_widgets
    monkeypatch.setattr(session_widgets, "_LS_HOLD_MS", 60000)
    (server, state) = target
    state["mark"], state["late"] = False, b"held-before-reconnect\r\n"
    tab = open_tab(server.port)
    assert wait_until(lambda: tab._ls_hold is not None and tab._ls_hold[0])
    tab._manual_reconnect()
    assert wait_until(lambda: "reconnecting" in screen(tab.term), 10), screen(tab.term)
    assert wait_until(lambda: "held-before-reconnect" in screen(tab.term), 10)
    text = screen(tab.term)
    assert text.index("held-before-reconnect") < text.index("reconnecting")


def test_the_probe_says_whether_the_kernel_is_linux(target, make_config):
    """known_os says "linux" for any Unix: a QNX target's terminal may read a
    line of only 255 characters, so the probe asks the kernel itself."""
    from shellcentral import SSHHandler
    from shellcentral.gui import session_widgets
    (server, state) = target
    handler = SSHHandler(make_config(), safe=True, quiet=True)
    handler.connect()
    try:
        handler._remote_os = "linux"
        assert "uname -s" in session_widgets._LS_PROBE
        assert session_widgets._ls_probe(handler) == (True, False)    # (no "Linux" line)
    finally:
        handler.disconnect()

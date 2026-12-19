"""What a day at a bench brought up: text under a prompt, a saved log without a
card, and answers that are normal on a target logged as warnings."""

from __future__ import annotations

import logging
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtWidgets import QWidget  # noqa: E402


def wait_until(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        qt_pump(10)
    return bool(cond())


# ------------------------------------------------------------------ a last line without an end
@pytest.fixture()
def term(qapp):
    from shellcentral.gui.vt100 import Vt100Terminal
    t = Vt100Terminal(send_fn=lambda data: None)
    t.resize(900, 400)
    t.show()
    qt_pump(120)
    t.feed(b"# ")
    yield t
    t.cleanup()
    t.deleteLater()


def shown(t):
    return [line.rstrip() for line in t.screen.display if line.strip()]


def typed(t, command):
    """The user types *command* and Enter; the shell echoes it."""
    for char in command:
        t.user_sent(char.encode())
        t.feed(char.encode())
    t.user_sent(b"\r")
    t.feed(b"\r\n")


LAST = "BUILD_REVISION=12345678"


@pytest.mark.parametrize("pieces", [
    [b"A=1\r\n" + LAST.encode() + b"\r# "],
    [b"A=1\r\n", LAST.encode(), b"\r# "],
    [b"A=1\r\n" + LAST.encode() + b"\r", b"# "]])
def test_the_prompt_does_not_cover_a_last_line_without_an_end(term, pieces):
    """`cat` of a file without a line end: the shell writes carriage return and
    its prompt over the first two characters ("# ILD_REVISION")."""
    typed(term, "cat f")
    for piece in pieces:
        term.feed(piece)
    assert shown(term) == ["# cat f", "A=1", LAST, "#"]


def test_one_line_without_an_end(term):
    typed(term, "cat f")
    term.feed(LAST.encode() + b"\r# ")
    assert shown(term) == ["# cat f", LAST, "#"]


def test_the_shells_own_drawing_stays_as_it_is(term):
    # the line being typed is drawn again (ksh at a history key)
    for char in "ls":
        term.user_sent(char.encode())
        term.feed(char.encode())
    term.feed(b"\r# ")
    assert shown(term) == ["# ls"]
    # finished output: the prompt is on a line of its own anyway
    term.user_sent(b"\r")
    term.feed(b"\r\na\r\n\r# ")
    assert shown(term) == ["# ls", "a", "#"]


def test_a_program_that_draws_over_its_line_stays_as_it_is(term):
    typed(term, "copy")
    term.feed(b"10 %\r50 %\r")
    term.feed(b"99 %")
    assert shown(term)[-1] == "99 %"
    term.feed(b"\r#2 of 3")                              # not this shell's prompt
    assert shown(term)[-1] == "#2 of 3"


def test_nothing_changes_on_a_full_screen_programs_screen(term):
    typed(term, "vi f")
    term.feed(b"\x1b[?1049h\x1b[H\r\nsome text\r# ")
    assert shown(term)[-1] == "# me text"
    term.feed(b"\x1b[?1049l")


# ------------------------------------------------------------------ the Logs page's Save
def test_a_saved_log_has_the_saved_card(qapp, tmp_path):
    from shellcentral.gui.logs_tab import LogsTab
    from shellcentral.gui.toast import ToastHost
    window = QWidget()
    window._toasts = ToastHost(window)
    window.resize(900, 600)
    tab = LogsTab("")
    tab.setParent(window)
    window.show()
    tab._lines.extend(["one", "two"])
    path = tmp_path / "slog2info.txt"
    tab._save_to(str(path), "txt").join(10)
    assert wait_until(lambda: window._toasts.toasts)
    card = window._toasts.toasts[-1]
    assert card.path == str(path) and card.title.text() == "Log saved"
    tab._save_to(str(tmp_path / "no" / "folder.txt"), "txt").join(10)
    assert wait_until(lambda: len(window._toasts.toasts) == 2)
    assert "could not save" in window._toasts.toasts[-1].message.lower()
    tab.close_tab()
    window.deleteLater()


# ------------------------------------------------------------------ normal answers
def test_a_target_that_starts_no_programs_is_no_warning(ssh_server, make_config):
    from shellcentral import SSHHandler
    said = []
    handler = SSHHandler(make_config(), quiet=True)
    handler.connect()
    real = handler._exec

    def refuses(command, **kw):
        result = real("true", **kw)
        result.exit_code, result.stderr = 126, "sh: uname: cannot execute - Permission denied"
        return result
    handler._exec = refuses
    handler._emit = lambda level, text: said.append((level, text))
    assert handler.detect_os() == "linux"
    assert not [s for s in said if s[0] >= logging.WARNING], said
    handler.disconnect()


def test_the_missing_home_folder_is_said_once_and_as_normal(qapp, monkeypatch):
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    monkeypatch.setattr(SshSessionWidget, "_connect", lambda self: None)
    page = SshSessionWidget({"name": "QNX", "host": "box", "user": "root"}, "", "")
    log = []
    page.log.connect(log.append)
    line = b"Could not chdir to home directory /root: No such file or directory\r\n"
    for _ in range(2):                                   # the connect, and a reconnect
        page._start_noise = 4096
        assert page._drop_start_noise(line + b"# ") == b"# "
    assert len(log) == 1 and log[0].startswith("[INFO] QNX: ")
    assert "no home folder" in log[0] and "/root" in log[0]
    page.close_session()
    qtutil.wait_for_teardowns(5)
    page.deleteLater()

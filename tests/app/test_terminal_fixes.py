"""What a terminal does with output its screen model does not know, and with what a program leaves behind."""
import os
import threading
import time

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QInputMethodEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from nikshbridge.gui.terminal import ReaderThread
from nikshbridge.gui.termscreen import TermScreen
from nikshbridge.gui.vt100 import Vt100Terminal
from nikshbridge.gui.vtstream import LONGEST, TermStream


def screen(*data, cols=20, rows=6, whole=False):
    made = TermScreen(cols, rows)
    stream = TermStream(made)
    for part in data:
        for piece in [part] if whole else [part[i:i + 1] for i in range(len(part))]:         # (each cut there can be)
            stream.feed(piece)
    return made


def text(made):
    return "\n".join(line.rstrip() for line in made.display).rstrip("\n")


@pytest.mark.parametrize("whole", [True, False])
@pytest.mark.parametrize("data, shown", [
    (b"a\x1b[!pb", "ab"), (b"\x1bPq#0;2;0\x1b\\ok", "ok"), (b"\x1b_Gi=1\x1b\\ok", "ok"), (b"\x1b^x\x1b\\ok", "ok"), (b"\x1bktitle\x1b\\ok", "ok"),
    (b"-\x1b[9bX", "-" * 10 + "X"), (b"\x1b]0;no end\r\nafter", "\nafter"), (b"\x1b]0;no end\x1b[31mred", "red"), (b"\x1b]0;t\x07ok", "ok"),
    (b"\x1b]52;c;QUJD\x1b\\ok", "ok"), (b"\x1b[?4mok", "ok"), (b"\x1b[?6nok", "ok"), (b"\x1b[>4;2mok", "ok"), (b"\x1b[2 qok", "ok"),
    (b"\x1b[\xd9\xa3mok", "٣mok"), (b"\xc2\x9d0;never\r\nok", "0;never\nok"), (b"\x1b[38:2::1:2:3mok\x1b[0m", "ok"),
    (b"a\x18b\x00c", "abc"), ("a\u200db".encode(), "ab"), (b"ab\x1b[sxy\x1b[uZ", "abZy"), (b"\x1b(Bok", "ok"), (b"\x1b\\ok", "ok"), ("grüße 日本".encode(), "grüße 日本"),
    (b"\x1b[1;1;3;3;3Hok", "ok"),
])
def test_what_the_model_does_not_know_is_left_out(data, shown, whole):
    assert text(screen(data, whole=whole)) == shown


def test_private_styles_do_not_underline():
    assert not screen(b"\x1b[>4;2mok").buffer[0][0].underscore and screen(b"\x1b[4:3mok").buffer[0][0].underscore


def test_a_string_that_never_ends_is_given_up():
    made = TermScreen(20, 4)
    stream = TermStream(made)
    stream.feed(b"\x1bP" + b"x" * (LONGEST + 10))
    stream.feed(b"\r\nhere")
    assert "here" in text(made)


def test_scrolling_by_command():
    lines = b"\r\n".join(b"%d" % i for i in range(6))
    assert text(screen(lines, b"\x1b[2S")) == "2\n3\n4\n5"
    assert text(screen(lines, b"\x1b[T")) == "\n0\n1\n2\n3\n4"
    assert text(screen(lines, b"\x1b[2;4r\x1b[S")) == "0\n2\n3\n\n4\n5"


def test_cleared_cells_have_the_background():
    made = screen(b"\x1b[44m\x1b[2J\x1b[1;1Hx")
    assert made.buffer[3][7].bg == "blue" and made.buffer[0][0].bg == "blue"
    assert screen(b"\x1b[2J").buffer.get(3) in (None, {})


_PROMPT = b"$ ls\r\nfile\r\n$ "
_BLANKED = {                                     # ways a console leaves the rows under its prompt erased, not empty
    "a console paints its empty rows": b"\x1b[H\x1b[2J" + b"\x1b[K\r\n" * 11 + b"\x1b[K\x1b[H" + _PROMPT,
    "a wipe over earlier text": b"\r\n".join(b"old %d" % i for i in range(12)) + b"\x1b[H\x1b[2J" + _PROMPT,
    "erased characters": b"\x1b[H\x1b[2J" + b"".join(b"\x1b[%d;1H\x1b[40X" % y for y in range(4, 13)) + b"\x1b[H" + _PROMPT,
}


def _kept(term):
    screen = term.screen
    return [screen.row_text(i).rstrip() for i in range(len(screen.history.top))]


@pytest.mark.parametrize("how", list(_BLANKED))
def test_a_new_shell_puts_no_empty_rows_into_the_scrollback(app, how):
    """(A bench test, 21.12.) After the device came back, some 48 empty lines stood between the green "reconnected" rule and the
    new shell's prompt. The new console's start moves the screen into the scrollback, up to the last row that held any cell, and an
    erased row holds blank cells: a screen height of them went in."""
    term = Vt100Terminal(lambda data: None, cols=40, rows=12)
    try:
        term.feed(_BLANKED[how])
        term.notice(b"\x1b[90m---- connection lost\x1b[0m\r\n", line=True)
        term.notice(b"\x1b[32m---- reconnected\x1b[0m\r\n", line=True)
        term.for_new_shell()
        assert _kept(term) == ["$ ls", "file", "$", "---- connection lost", "---- reconnected"]
    finally:
        term.deleteLater()


@pytest.mark.parametrize("how", list(_BLANKED))
def test_clear_puts_only_what_shows_into_the_scrollback(app, how):
    term = Vt100Terminal(lambda data: None, cols=40, rows=12)
    try:
        term.feed(_BLANKED[how])
        term.clear()
        assert _kept(term) == ["$ ls", "file", "$"]
    finally:
        term.deleteLater()


def test_clear_keeps_empty_lines_inside_the_output_and_rows_that_show_a_colour(app):
    term = Vt100Terminal(lambda data: None, cols=40, rows=12)
    try:
        term.feed(b"a\r\n\r\nb\r\n\x1b[44m\x1b[K\x1b[0m\r\n\x1b[7m  \x1b[0m\r\n\x1b[K")
        term.clear()
        assert _kept(term) == ["a", "", "b", "", ""]
        rows = term.screen.history.top
        assert rows[3][0].bg == "blue" and rows[4][0].reverse
    finally:
        term.deleteLater()


def test_a_wide_character_that_does_not_fit_wraps():
    made = screen(b"abc", "日".encode(), cols=4)
    assert text(made).splitlines() == ["abc", "日"]


def test_a_wrapped_line_is_copied_as_one():
    made = screen(b"0123456789" * 3 + b"\r\nnext", b"\r\n" * 5, cols=20, rows=4)
    everything = made.text_range((0, 0), (made.total_rows - 1, 19))
    assert everything.startswith("0123456789" * 3 + "\nnext")
    again = screen(b"0123456789" * 3, b"\x1b[1;1H" + b"-" * 20 + b"\x1b[2;1Hx\x1b[K", cols=20, rows=4)
    assert again.text_range((0, 0), (1, 5)).replace("\n", "") == "-" * 20 + "x"


@pytest.fixture
def term(app):
    sent = []
    made = Vt100Terminal(send_fn=sent.append)
    made.resize(700, 300)
    made.show()
    app.processEvents()
    made.sent = sent
    yield made
    made.close()
    made.deleteLater()


def source(term, *parts):
    parts = list(parts)
    term.set_source(lambda n=0: parts.pop(0) if parts else b"")
    for _ in range(6):
        term._tick()


def test_a_new_shell_does_not_open_on_the_old_programs_screen(term):
    source(term, b"before\r\n", b"\x1b[?1049h\x1b[?1h\x1b[?2004h\x1b[5;9r\x1b[31mVI\x1b]0;half")
    assert term.screen.in_alt_screen
    source(term, b"fresh\r\n")
    made = term.screen
    assert not made.in_alt_screen and not made.application_cursor_keys and not made.bracketed_paste and made.margins is None
    assert "before" in text(made) and "fresh" in text(made) and made.cursor.attrs.fg == "default"


def test_the_wheel_scrolls_a_full_screen_program(term):
    def wheel(steps):
        QApplication.sendEvent(term, QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120 * steps), Qt.NoButton, Qt.NoModifier,
                                                 Qt.NoScrollPhase, False))
    wheel(1)
    assert term.sent == []
    term.feed(b"\x1b[?1049h")
    wheel(1)
    term.feed(b"\x1b[?1h")
    wheel(-1)
    assert term.sent == [b"\x1b[A" * 3, b"\x1bOB" * 3]


def test_an_input_method_types_into_the_terminal(term):
    QApplication.sendEvent(term, QInputMethodEvent("に", []))
    assert term._composing == "に" and term.sent == []
    term.grab()
    done = QInputMethodEvent("", [])
    done.setCommitString("日本")
    QApplication.sendEvent(term, done)
    assert term.sent == ["日本".encode()] and term._composing == ""


def reader(*chunks, cap=1000):
    made = ReaderThread(lambda: None, cap=cap)
    left = list(chunks) + [None]
    made._read = lambda: left.pop(0)
    made.run()
    return made


def test_what_was_not_drawn_is_in_the_saved_output(term, tmp_path):
    made = reader(b"".join(b"line %03d\r\n" % i for i in range(300)))
    term.set_source(made.pull, made.take_dropped)
    for _ in range(5):
        term._tick()
    path = tmp_path / "all.txt"
    term.save_output_to(str(path), "txt").join(10)
    saved = path.read_text(encoding="utf-8")
    assert all(f"line {i:03d}" in saved for i in range(300)) and "skipped" in saved


def test_ctrl_c_in_a_flood_loses_nothing_for_save(term, tmp_path):
    made = reader(b"seen later? " * 20)
    term.set_source(made.pull, made.take_dropped)
    made.flush()
    term._tick()
    path = tmp_path / "all.txt"
    term.save_output_to(str(path), "txt").join(10)
    assert "seen later?" in path.read_text(encoding="utf-8") and "seen later?" not in text(term.screen)


def test_the_cut_of_a_flood_keeps_the_screen_switch_and_whole_lines():
    made = reader(b"\x1b[?1049h" + b"x" * 500 + b"\x1b[?1049l" + b"\x1b[31mred line\r\n" * 100, cap=1000)
    left = made.pull(10 ** 6)
    assert left.startswith(b"\x1b[?1049l\x1b[0m\x1b[31mred line") and made.take_dropped() > 0


def test_a_save_that_runs_is_waited_for(monkeypatch):
    from nikshbridge.gui import qtutil
    done = []
    thread = threading.Thread(target=lambda: (time.sleep(0.3), done.append(1)))
    thread.start()
    qtutil.finish_before_the_end(thread)
    qtutil.wait_for_work()
    assert done


def test_the_environment_of_a_shell_is_the_users(monkeypatch, tmp_path):
    import sys

    from nikshbridge.gui import shellenv
    inside = tmp_path / "packed"
    monkeypatch.setattr(sys, "_MEIPASS", str(inside), raising=False)
    env = shellenv.shell_environment({"PATH": os.pathsep.join([str(inside / "PySide6"), str(tmp_path)]), "_PYI_ARCHIVE_FILE": "x",
                                      "QT_PLUGIN_PATH": str(inside / "plugins"), "PSModulePath": "7", "NoDefaultCurrentDirectoryInExePath": "1", "A": "b"})
    assert env["PATH"].split(os.pathsep)[0] == str(tmp_path) and env["A"] == "b" and "_PYI_ARCHIVE_FILE" not in env and "QT_PLUGIN_PATH" not in env
    if os.name == "nt":
        assert "PSModulePath" not in env and "NoDefaultCurrentDirectoryInExePath" not in env


def test_files_with_a_mark_in_front_are_read_and_odd_entries_kept_aside(tmp_path, monkeypatch):
    import json

    from nikshbridge import _jsonstore
    from nikshbridge.gui import sessions
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps([{"name": "One", "type": "ssh", "host": "h"}, {"type": "ssh"}]), encoding="utf-8-sig")
    assert _jsonstore.read_json(str(path), list)[1] is None
    monkeypatch.setattr(sessions, "_FILE", str(path))
    store = sessions.SessionStore()
    assert store.names() == ["One"]
    store.save_without_secrets({"name": "Two", "type": "ssh", "host": "i"})
    assert store.names() == ["One", "Two"] and len(list(tmp_path.glob("*.corrupt-*"))) == 1
    path.write_text("{ broken", encoding="utf-8")
    monkeypatch.setattr(_jsonstore, "set_aside", lambda p: None)
    with pytest.raises(sessions.SessionStoreError):
        store.save_without_secrets({"name": "Three", "type": "ssh", "host": "i"})
    assert path.read_text(encoding="utf-8") == "{ broken"


_PIECES = ["plain text ", "é", "ü̈", "日本", "\r\n", "\r", "\x08", "\t", "\x1b[31m", "\x1b[1;4m", "\x1b[0m", "\x1b[7m", "\x1b[3;4H", "\x1b[K", "\x1b[1K",
           "\x1b[2J", "\x1b[J", "\x1b[2L", "\x1b[M", "\x1b[3P", "\x1b[2@", "\x1b[4X", "\x1b[2;5r", "\x1b[r", "\x1bM", "\x1bD", "\x1b7", "\x1b8", "\x1b[?7l",
           "\x1b[?7h", "\x1b[?25l", "\x1b[4h", "\x1b[4l", "\x1b]0;t\x07", "\x1b(B", "\x1b[25C"]
_MORE = ["\x1b[44m", "\x1b[S", "\x1b[T", "\x1b[5b", "\x1b[!p", "\x1bPx\x1b\\", "\x1b[?1049h", "\x1b[?1049l", "\x1b]0;open", "\x1b[>4;2m", "\x1b[4:3m", "\x9d",
         "\x1b", "\x1b[", "\x1b[?", "\x00", "\x18"]


@pytest.mark.parametrize("seed", range(25))
def test_what_the_model_knows_it_draws_as_before(seed):
    import random

    import pyte
    rng = random.Random(seed)
    data = "".join(rng.choice([p for p in _PIECES if p not in ("日本", "\x1b[2@")]) for _ in range(400)).encode()
    before, made = pyte.Screen(30, 8), TermScreen(30, 8)
    pyte.ByteStream(before).feed(data)
    TermStream(made).feed(data)
    for y in range(8):
        for x in range(30):
            assert made.buffer[y][x] == before.buffer[y][x], (seed, y, x)
    assert (made.cursor.x, made.cursor.y) == (before.cursor.x, before.cursor.y)


@pytest.mark.parametrize("seed", range(25))
def test_where_the_output_is_cut_makes_no_difference(seed):
    import random
    rng = random.Random(seed)
    data = "".join(rng.choice(_PIECES + _MORE) for _ in range(400)).encode()
    one, other = screen(data, whole=True, cols=30, rows=8), screen(data, cols=30, rows=8)
    assert one.display == other.display and (one.cursor.x, one.cursor.y, one.in_alt_screen) == (other.cursor.x, other.cursor.y, other.in_alt_screen)
    assert [tuple(r) for r in one.history.top] == [tuple(r) for r in other.history.top]


def test_a_question_of_the_input_method_is_answered(term):
    from PySide6.QtCore import QEvent, QRect
    from PySide6.QtGui import QInputMethodQueryEvent
    assert "inputMethodQuery" not in vars(Vt100Terminal)                 # (a question it has no answer for ended the program)
    asked = QInputMethodQueryEvent(Qt.ImQueryAll | Qt.ImQueryInput | Qt.ImEnabled)
    assert asked.type() == QEvent.InputMethodQuery and QApplication.sendEvent(term, asked) and asked.isAccepted()
    assert asked.value(Qt.ImEnabled) is True and isinstance(asked.value(Qt.ImCursorRectangle), QRect)


@pytest.mark.skipif(os.name != "nt", reason="Windows' own input methods")
def test_a_terminal_takes_the_keyboard_on_real_windows(tmp_path):
    """On Windows itself, not on the tests' platform without windows: in a process of its own, out of sight."""
    import subprocess
    import sys
    code = """
import time
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget
from nikshbridge.gui.vt100 import Vt100Terminal
app = QApplication([])
host = QWidget(); host.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint); host.setWindowOpacity(0.0)
line = QVBoxLayout(host); field = QLineEdit(); term = Vt100Terminal(send_fn=lambda data: None); line.addWidget(field); line.addWidget(term)
host.setGeometry(0, 0, 400, 300); host.show()
for _ in range(5):
    for widget in (field, term):
        widget.setFocus()
        app.inputMethod().update(Qt.ImQueryAll)
        end = time.time() + 0.05
        while time.time() < end: app.processEvents()
from PySide6.QtGui import QInputMethodQueryEvent
for query in Qt.InputMethodQuery:
    app.sendEvent(term, QInputMethodQueryEvent(query))
print("alive")
"""
    env = dict(os.environ, QT_QPA_PLATFORM="windows", NIKSHBRIDGE_HOME=str(tmp_path))
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, creationflags=0x08000000)
    assert done.returncode == 0 and "alive" in done.stdout, done.stderr[-600:]

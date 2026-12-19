"""Copy all: the terminal's whole history to the clipboard (the part kept on
disk too), with a question first when it is big."""

from __future__ import annotations

import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtWidgets import QApplication, QMainWindow  # noqa: E402


class Window(QMainWindow):
    """Where a terminal lives: says what notify() was told."""

    def __init__(self):
        super().__init__()
        self.told = []

    def notify(self, text, kind="info", log=True):
        self.told.append((text, kind))


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


@pytest.fixture()
def term(qapp):
    from shellcentral.gui import vt100
    window = Window()
    widget = vt100.Vt100Terminal(send_fn=lambda data: None)
    window.setCentralWidget(widget)
    widget.window_ = window
    QApplication.clipboard().setText("before")
    yield widget
    widget.cleanup()
    window.deleteLater()


def copied(term):
    assert wait_until(lambda: term.copied_lines is not None)
    return QApplication.clipboard().text()


def test_copy_all_is_the_whole_history_as_save_output_has_it(term, tmp_path, monkeypatch):
    from shellcentral.gui import settings
    monkeypatch.setattr(settings, "get", lambda key, _real=settings.get:
                        2000 if key == "term_scrollback" else _real(key))
    for i in range(3000):
        term._feed(b"line %04d \x1b[32mok\x1b[0m\r\n" % i)
    term.copy_all().join(30)
    text = copied(term)
    term.save_output_to(str(tmp_path / "all.txt")).join(30)
    assert text == (tmp_path / "all.txt").read_text(encoding="utf-8")
    assert text.startswith("line 0000 ok\n")          # beyond the in-memory scrollback
    assert term.copied_lines == text.count("\n") >= 3000
    assert term.window_.told[-1] == (f"Copied all {term.copied_lines:,} lines", "ok")


def test_a_small_history_is_copied_without_a_question(term, monkeypatch):
    asked = []
    monkeypatch.setattr(term, "_ask_big_copy", lambda size, lines: asked.append(size))
    term._feed(b"short\r\n")
    term.copy_all().join(30)
    assert copied(term).startswith("short") and asked == []


def big(term, monkeypatch, answer):
    from shellcentral.gui import vt100
    monkeypatch.setattr(vt100, "_COPY_ALL_MAX", 4000)
    asked = []
    monkeypatch.setattr(term, "_ask_big_copy",
                        lambda size, lines: asked.append((size, lines)) or answer)
    for i in range(1000):
        term._feed(b"history line %04d\r\n" % i)      # 19 bytes a line: about 19 KB
    return asked


def test_above_the_limit_it_asks_and_cancel_copies_nothing(term, monkeypatch):
    asked = big(term, monkeypatch, None)
    assert term.copy_all() is None
    qt_pump(100)
    assert QApplication.clipboard().text() == "before" and term.copied_lines is None
    (size, lines), = asked
    assert size > 4000 and 800 <= lines <= 1200            # "N lines, about"


def test_above_the_limit_everything(term, monkeypatch):
    big(term, monkeypatch, "all")
    term.copy_all().join(30)
    text = copied(term)
    assert text.startswith("history line 0000\n") and "history line 0999" in text


def test_above_the_limit_the_last_part_from_a_line_start(term, monkeypatch):
    big(term, monkeypatch, "tail")
    term.copy_all().join(30)
    text = copied(term)
    lines = text.splitlines()
    assert all(line.startswith("history line ") and len(line) == 17 for line in lines)
    assert lines[-1] == "history line 0999" and len(text.encode()) <= 4000
    assert term.window_.told[-1][0] == (f"Copied the last {term.copied_lines:,} lines, "
                                        f"the end of the history")


def test_above_the_limit_save_as_zipped_html(term, monkeypatch):
    big(term, monkeypatch, "zip")
    saved = []
    monkeypatch.setattr(term, "save_output", lambda fmt=None: saved.append(fmt))
    assert term.copy_all() is None
    assert saved == ["zip"]


def test_every_terminal_row_has_copy_all_before_save_output(qapp):
    from PySide6.QtWidgets import QAbstractButton
    from shellcentral.gui.session_widgets import SerialSessionWidget, SshSessionWidget

    def labels(widget):
        return [b.text().strip() or b.toolTip() for b in widget.toolbar.findChildren(
            QAbstractButton)]
    ssh = SshSessionWidget({"name": "x", "type": "ssh", "host": "127.0.0.1", "port": 9,
                            "user": "u"}, "", "")
    serial = SerialSessionWidget({"name": "c", "type": "serial", "device": "COM250",
                                  "baud": 115200})
    try:
        for widget in (ssh, serial):
            names = labels(widget)
            assert names.index("Copy all") == names.index("Save output") - 1
    finally:
        for widget in (ssh, serial):
            widget.close_session()
            widget.deleteLater()
    import inspect
    from shellcentral.gui import local_terminal
    source = inspect.getsource(local_terminal.LocalTerminalWidget.__init__)
    assert "row.addWidget(copy_all); row.addWidget(save)" in source

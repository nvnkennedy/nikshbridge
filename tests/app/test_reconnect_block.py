"""The lines of a loss after a reconnect on Windows (1.3.0's fix of a bench test, 21.12.: the old screen went into the scrollback
with them, the new prompt alone at the top): the device prints them again at the top of its clean screen. The independent
review of 1.3.0 found three ways they were lost or doubled; each is a test here. The page alone, no device: the console's
start is what ShellPage._fresh_console does, and what waits to be printed is ShellPage._reprint."""
from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication


def pump(seconds=0.1):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()


@pytest.fixture
def page(app):
    from nikshbridge.adb.gui.shell_page import ShellPage
    made = ShellPage()
    made.term.resize(800, 400)
    made._was_open = True
    yield made
    made.deleteLater()


def _scrollback(page):
    screen = page.term.screen
    return [screen.row_text(i).rstrip() for i in range(len(screen.history.top))]


def _away_and_back(page):
    page._lost()
    pump()
    page._fresh_console()
    pump()


def test_a_shell_replaced_before_its_first_prompt_keeps_the_lines_to_print(page):
    """A Restart (or a drop and a new shell) before the new console's first prompt: the lines waiting to be printed were replaced
    by nothing - they were neither on the screen nor in the scrollback any more."""
    page.term.feed(b"".join(b"line %d\r\n" % i for i in range(5)))
    _away_and_back(page)
    waiting = page._reprint.decode("utf-8")
    assert "connection lost" in waiting and "reconnected" in waiting
    page._fresh_console()                       # (Restart before the first prompt: no loss of its own)
    pump()
    assert page._reprint.decode("utf-8") == waiting


def test_a_window_made_taller_while_away_loses_no_output(page):
    """Growing the window pulls lines back out of the scrollback and moves the block down: its first line's old row was taken,
    and the output above it was dropped from the screen without going into the scrollback."""
    term = page.term
    term.feed(b"".join(b"line %d\r\n" % i for i in range(60)))
    page._lost()
    pump()
    term.screen.resize_keeping_cursor(term.screen.lines + 12, term.screen.columns)      # (taller, while away)
    page._fresh_console()
    pump()
    kept = _scrollback(page)
    assert "line 59" in kept and not any("connection lost" in line for line in kept)
    assert page._reprint.decode("utf-8").count("connection lost") == 1


def test_a_loss_during_a_full_screen_program_prints_all_its_lines(page):
    """The rule and its notes were drawn on the program's own screen, which a new shell drops: only the green rule was printed."""
    term = page.term
    term.feed(b"$ top\r\n\x1b[?1049h\x1b[H\x1b[2Jtop - 10:00:00 up 1 day")
    page._lost()
    pump()
    page._fresh_console()
    pump()
    waiting = page._reprint.decode("utf-8")
    assert "connection lost" in waiting and "reconnected" in waiting

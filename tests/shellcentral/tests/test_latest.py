"""Every log and output view follows the newest line. Scrolled up, it stays
where the user is while lines keep coming, and "↓ Latest" - enabled then,
with how many lines came meanwhile - brings it back to the newest. The app's
Log, a session's Logs, and the SSH, serial and local terminals; the same look
as the other tools of the family."""
from __future__ import annotations

import time

import pytest

from qtwait import pump

FOLLOWING = "Showing the newest line"
PAUSED = "Scrolled up: new lines keep coming - click for the newest"


def wait_until(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        pump(20)
    return bool(predicate())


def _shown(widget, width=700, height=260):
    widget.resize(width, height)
    widget.show()
    pump(50)


def test_the_button_says_whether_the_view_follows(qapp):
    from shellcentral.gui.latest import LatestButton
    button = LatestButton()
    assert button.text() == "↓ Latest" and not button.isEnabled()
    assert button.toolTip() == FOLLOWING
    button.show_state(False, 0)
    assert button.isEnabled() and button.text() == "↓ Latest" and button.toolTip() == PAUSED
    button.show_state(False, 1234)
    assert button.text() == "↓ Latest (+1234)" and button.isEnabled()
    button.show_state(True, 0)
    assert not button.isEnabled() and button.text() == "↓ Latest"
    assert button.toolTip() == FOLLOWING
    button.deleteLater()


def test_the_app_log_follows_stays_when_scrolled_up_and_latest_brings_it_back(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from shellcentral.gui.log_panel import LogPanel
    panel = LogPanel()
    _shown(panel)
    try:
        bar, latest = panel.view.verticalScrollBar(), panel.latest
        assert latest.parent() is not None and latest.isVisible()      # in its row
        for i in range(200):
            panel.append(f"[INFO] line {i}")
        pump(20)
        assert bar.maximum() > 0 and bar.value() == bar.maximum()
        assert not latest.isEnabled()
        bar.setValue(0)                                  # the user scrolls up
        assert latest.isEnabled() and latest.text() == "↓ Latest"
        for i in range(3):
            panel.append(f"[INFO] more {i}")
        pump(20)
        assert bar.value() == 0                          # it stays where the user is
        assert latest.text() == "↓ Latest (+3)" and latest.toolTip() == PAUSED
        latest.click()
        assert bar.value() == bar.maximum() and not latest.isEnabled()
        assert latest.text() == "↓ Latest"
        panel.append("[INFO] newest")
        pump(20)
        assert bar.value() == bar.maximum()              # following again
        bar.setValue(0)
        bar.setValue(bar.maximum())                      # back down by hand
        assert not latest.isEnabled()
        bar.setValue(0)
        QTest.keyClick(panel.view, Qt.Key_End, Qt.ControlModifier)
        pump(20)
        assert bar.value() == bar.maximum() and not latest.isEnabled()
    finally:
        panel.deleteLater()


def test_a_sessions_logs_follow_stay_when_scrolled_up_and_latest_brings_them_back(qapp):
    from shellcentral.gui.logs_tab import LogsTab
    tab = LogsTab("")
    _shown(tab)
    try:
        bar, latest = tab.view.verticalScrollBar(), tab.latest
        assert latest.isVisible()
        tab._accept([f"line {i}" for i in range(300)])
        assert wait_until(lambda: tab.view.document().blockCount() >= 300 and bar.maximum() > 0)
        assert bar.value() == bar.maximum() and not latest.isEnabled()
        bar.setValue(0)
        assert latest.isEnabled()
        tab._accept(["a", "b", "c", "d"])
        assert wait_until(lambda: latest.text() == "↓ Latest (+4)")
        assert bar.value() == 0
        latest.click()
        assert bar.value() == bar.maximum() and not latest.isEnabled()
        tab._accept(["e"])
        assert wait_until(lambda: tab.view.document().blockCount() >= 305)
        assert bar.value() == bar.maximum() and latest.text() == "↓ Latest"
    finally:
        tab.deleteLater()


def _rows(term):
    return [term.screen.row_text(i) for i in range(term.screen.total_rows)]


def test_a_terminal_follows_stays_when_scrolled_up_and_latest_brings_it_back(qapp):
    pytest.importorskip("pyte")
    from shellcentral.gui.latest import LatestButton
    from shellcentral.gui.vt100 import Vt100Terminal
    term = Vt100Terminal(send_fn=lambda data: None)
    _shown(term)
    button = LatestButton()
    button.follow_terminal(term)
    try:
        for i in range(100):
            term.feed(b"line %d\r\n" % i)
        assert term.following_state() == (True, 0) and not button.isEnabled()
        term._scroll_lines(20)                           # the user scrolls up
        assert term.following_state() == (False, 0)
        assert button.isEnabled() and button.text() == "↓ Latest"
        offset = term._view_offset
        term.feed(b"one\r\ntwo\r\nthree\r\n")
        assert term.following_state() == (False, 3)
        assert button.text() == "↓ Latest (+3)"
        assert term._view_offset == offset + 3           # the same lines in view
        button.click()
        assert term.following_state() == (True, 0) and term._view_offset == 0
        assert not button.isEnabled() and button.text() == "↓ Latest"
        term._scroll_lines(5)
        term._scroll_lines(-5)                           # back down by hand
        assert term.following_state() == (True, 0) and not button.isEnabled()
    finally:
        term.cleanup()
        term.deleteLater()
        button.deleteLater()


class _NoPort:
    """A serial port open that never ends (no port, no question about one)."""

    def __init__(self, device, baud):
        from PySide6.QtCore import QObject, Signal

        class Signals(QObject):
            ok = Signal(object)
            fail = Signal(str)
        self._signals = Signals()
        self.ok, self.fail = self._signals.ok, self._signals.fail

    def start(self):
        pass

    def isRunning(self):  # noqa: N802 - Qt API
        return False

    def wait(self, *_a):
        return True


def test_every_terminal_page_has_latest_in_its_row(qapp, monkeypatch):
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil
    from shellcentral.gui import session_widgets as sw
    from shellcentral.gui.latest import LatestButton
    from shellcentral.gui.local_terminal import LocalTerminalWidget
    from shellcentral.gui.session_widgets import SerialSessionWidget, SshSessionWidget
    monkeypatch.setattr(sw, "_SerialConnectThread", _NoPort)
    ssh = SshSessionWidget({"name": "x", "type": "ssh", "host": "127.0.0.1", "port": 9,
                            "user": "u"}, "", "")
    serial = SerialSessionWidget({"name": "c", "type": "serial", "device": "COM250",
                                  "baud": 115200})
    local = LocalTerminalWidget()
    pages = (ssh, serial, local)
    try:
        for page in pages:
            assert page.latest in page.toolbar.findChildren(LatestButton)
            _shown(page)
            assert not page.latest.isEnabled()
            for i in range(80):
                page.term.feed(b"row %d\r\n" % i)
            page.term._scroll_lines(10)
            page.term.feed(b"new\r\n")
            assert page.latest.isEnabled() and page.latest.text() == "↓ Latest (+1)"
            page.latest.click()
            assert page.term.following_state() == (True, 0)
    finally:
        for page in pages:
            page.close_session()
        qtutil.wait_for_teardowns(10)
        for page in pages:
            page.deleteLater()


# ---------------------------------------------- the second reader's findings
def _top_line(view):
    from PySide6.QtCore import QPoint
    return view.cursorForPosition(QPoint(0, 0)).block().text()


def test_a_full_log_view_keeps_following_also_behind_another_page(qapp):
    """At its line limit a log view drops its oldest lines; that moved the
    scroll bar, and it was taken for the user's scroll (most of all behind
    another page): it stopped following by itself."""
    from PySide6.QtWidgets import QLabel, QTabWidget
    from shellcentral.gui.logs_tab import LogsTab
    pages = QTabWidget()
    tab = LogsTab("")
    pages.addTab(tab, "Logs")
    pages.addTab(QLabel("terminal"), "Terminal")
    _shown(pages)
    try:
        tab.view.setMaximumBlockCount(200)
        tab._accept([f"line {i}" for i in range(200)])
        assert wait_until(lambda: not tab._pending)
        assert tab.follower.following and not tab.latest.isEnabled()
        said = []
        tab.follower.changed.connect(lambda following, new: said.append(following))
        for n in range(3):                                # a line at a time, in front
            tab._accept([f"seen {n}"])
            assert wait_until(lambda: not tab._pending)
        assert said == [] and tab.follower.following      # never "scrolled up"
        pages.setCurrentIndex(1)                          # another page in front
        for n in range(3):
            tab._accept([f"more {n}"])
            assert wait_until(lambda: not tab._pending)
        pages.setCurrentIndex(0)
        pump(50)
        bar = tab.view.verticalScrollBar()
        assert tab.follower.following and not tab.latest.isEnabled()
        assert bar.value() == bar.maximum()
    finally:
        pages.deleteLater()


def test_a_full_log_view_scrolled_up_keeps_the_lines_in_view(qapp):
    from shellcentral.gui.logs_tab import LogsTab
    tab = LogsTab("")
    _shown(tab)
    try:
        tab.view.setMaximumBlockCount(300)
        tab._accept([f"line {i}" for i in range(300)])
        assert wait_until(lambda: not tab._pending)
        bar = tab.view.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)                  # the user reads the middle
        top = _top_line(tab.view)
        tab._accept([f"more {i}" for i in range(40)])
        assert wait_until(lambda: not tab._pending)
        assert _top_line(tab.view) == top                 # the same line in view
        assert tab.latest.text() == "↓ Latest (+40)"
    finally:
        tab.deleteLater()


def test_the_full_app_log_scrolled_up_keeps_the_lines_in_view(qapp):
    from shellcentral.gui.log_panel import LogPanel
    panel = LogPanel()
    _shown(panel)
    try:
        panel.view.setMaximumBlockCount(150)
        for i in range(150):
            panel.append(f"[INFO] line {i}")
        pump(20)
        bar = panel.view.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        top = _top_line(panel.view)
        for i in range(20):
            panel.append(f"[INFO] more {i}")
        pump(20)
        assert _top_line(panel.view) == top
        assert panel.latest.text() == "↓ Latest (+20)"
    finally:
        panel.deleteLater()


def test_the_app_log_at_its_bottom_after_a_filter_or_clear_follows(qapp):
    """Scrolled up, then a filter that leaves fewer lines (or Clear): the view
    shows the bottom, and it said "scrolled up" still."""
    from shellcentral.gui.log_panel import LogPanel
    panel = LogPanel()
    _shown(panel)
    try:
        for i in range(200):
            panel.append(f"[INFO] line {i}")
        panel.append("[ERROR] the one error")
        pump(20)
        bar = panel.view.verticalScrollBar()
        bar.setValue(0)
        assert not panel.follower.following
        panel.level_filter.setCurrentIndex(3)             # Errors only: one line
        pump(20)
        assert panel.follower.following and not panel.latest.isEnabled()
        panel.level_filter.setCurrentIndex(0)
        pump(20)
        bar.setValue(0)
        panel.level_filter.setCurrentIndex(3)
        pump(20)
        panel.clear()                                     # already at its bottom
        assert panel.follower.following and not panel.latest.isEnabled()
    finally:
        panel.deleteLater()


@pytest.mark.parametrize("ghost", [True, False])
def test_the_button_looks_greyed_while_following(qapp, ghost):
    from PySide6.QtWidgets import QWidget
    from shellcentral.gui import theme
    from shellcentral.gui.latest import LatestButton
    for name in ("dark", "light"):
        holder = QWidget()
        holder.setStyleSheet(theme.stylesheet(name))
        button = LatestButton(holder, ghost=ghost)
        button.resize(120, 28)
        holder.resize(140, 40)
        holder.show()
        pump(20)
        button.show_state(True, 0)
        pump(20)
        greyed = button.grab().toImage()
        button.show_state(False, 0)
        pump(20)
        enabled = button.grab().toImage()
        assert greyed != enabled, f"{name}: the same look enabled and disabled"
        holder.deleteLater()


def test_a_terminal_back_at_its_newest_line_after_growing_follows(qapp):
    """A short session scrolled up a little, then the window made taller: the
    lines come back out of the scrollback and the view is at the newest line -
    but it said "scrolled up" and stopped following."""
    pytest.importorskip("pyte")
    from shellcentral.gui.vt100 import Vt100Terminal
    term = Vt100Terminal(send_fn=lambda data: None)

    def settled():
        # (a terminal takes its new size ~90 ms after a resize: its rows then
        # fit its height, in the font's own row height)
        return term._pending_size is None and term.rows == max(5, term.height() // term.ch)
    _shown(term, 700, 200)
    try:
        assert wait_until(settled)
        rows = term.rows
        for i in range(rows + 3):
            term.feed(b"line %d\r\n" % i)
        term._scroll_lines(2)
        assert term.following_state()[0] is False
        # taller by room for every line, in the font's own rows (a fixed height
        # gave a Linux font only two more rows: a line stayed in the scrollback)
        term.resize(700, term.height() + term.ch * 8)
        assert wait_until(lambda: settled() and term.rows >= rows + 5)
        pump(50)
        assert term._view_offset == 0
        assert term.following_state() == (True, 0)
    finally:
        term.cleanup()
        term.deleteLater()


def test_a_selection_in_a_following_log_survives_new_lines(qapp):
    """Following, each new chunk put the text cursor at the end: what the user
    had selected (to copy it) was gone."""
    from PySide6.QtGui import QTextCursor
    from shellcentral.gui.log_panel import LogPanel
    from shellcentral.gui.logs_tab import LogsTab
    tab, panel = LogsTab(""), LogPanel()
    _shown(tab)
    _shown(panel)
    try:
        tab._accept([f"line {i}" for i in range(300)])
        assert wait_until(lambda: not tab._pending)
        for i in range(300):
            panel.append(f"[INFO] line {i}")
        pump(20)
        for view in (tab.view, panel.view):           # a line in view (at the bottom)
            last = view.document().blockCount() - 2
            cursor = QTextCursor(view.document().findBlockByNumber(last))
            cursor.select(QTextCursor.LineUnderCursor)
            view.setTextCursor(cursor)
            bar = view.verticalScrollBar()
            assert bar.value() == bar.maximum()           # (it did not scroll)
        chosen = (tab.view.textCursor().selectedText(), panel.view.textCursor().selectedText())
        assert all(chosen)
        tab._accept([f"more {i}" for i in range(5)])
        assert wait_until(lambda: not tab._pending)
        for i in range(5):
            panel.append(f"[INFO] more {i}")
        pump(20)
        assert (tab.view.textCursor().selectedText(),
                panel.view.textCursor().selectedText()) == chosen
        for view in (tab.view, panel.view):
            bar = view.verticalScrollBar()
            assert bar.value() == bar.maximum()           # and still following
    finally:
        tab.deleteLater()
        panel.deleteLater()


def test_a_new_colour_keeps_the_count_of_new_lines(qapp):
    """A theme change re-draws the app's Log: the lines it had counted are
    still below the view, and the count was wiped."""
    from shellcentral.gui.log_panel import LogPanel
    panel = LogPanel()
    _shown(panel)
    try:
        for i in range(200):
            panel.append(f"[INFO] line {i}")
        pump(20)
        panel.view.verticalScrollBar().setValue(10)
        for i in range(5):
            panel.append(f"[INFO] more {i}")
        assert panel.latest.text() == "↓ Latest (+5)"
        top = _top_line(panel.view)
        panel.set_theme("light")
        assert wait_until(lambda: not panel._recolor.isActive())
        pump(50)
        assert panel.latest.text() == "↓ Latest (+5)" and _top_line(panel.view) == top
    finally:
        panel.deleteLater()

"""Themes, toasts, the status summary, the local-terminal entry point, and the
log viewer's colouring and find."""

from __future__ import annotations

import re
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


# ------------------------------------------------------------------ themes
def test_every_theme_defines_every_token_and_builds_a_stylesheet(qapp):
    from shellcentral.gui import theme
    tokens = set(theme.THEMES["dark"])
    assert theme.THEME_NAMES == ["dark", "light"]          # Black and White
    for name in theme.THEME_NAMES:
        palette = theme.THEMES[name]
        assert set(palette) == tokens, name
        assert all(re.fullmatch(r"#[0-9a-fA-F]{6}", v) for v in palette.values()), name
        sheet = theme.stylesheet(name)
        assert palette["win"] in sheet and palette["text"] in sheet
        assert theme.log_colors(name)["ERROR"]


def test_theme_toggle_pairs_dark_with_light():
    from shellcentral.gui import theme
    for name in theme.THEME_NAMES:
        other = theme.counterpart(name)
        assert other in theme.THEMES
        assert theme.is_light(other) != theme.is_light(name), name
    assert theme.counterpart("dark") == "light" and theme.counterpart("light") == "dark"
    assert theme.counterpart("dracula") == "light"            # a retired one: its kind's
    assert theme.counterpart("paper") == "dark"
    assert theme.accent_text("light") == theme.ACCENT_DARK      # readable on light


# ------------------------------------------------------------------ window
@pytest.fixture()
def window(qapp):
    from shellcentral.gui.main_window import MainWindow

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()

    win = Window()
    win.resize(1000, 650)
    win.show()
    yield win
    for widget in win._all_sessions():
        widget.close_session()
    win.hide()
    win.deleteLater()
    qt_pump(50)


def test_toasts_replace_in_place_and_stay_in_the_corner(window):
    """One activity card per window (a new message replaces the last one) and
    one error card that counts a burst of errors — not a pile of popups."""
    host = window._toasts
    for i in range(6):
        host.show(f"message {i}", "info" if i % 2 else "error")
    assert len(host.toasts) == 2, "one activity card and one error card"
    activity, error = host._activity, host._error
    assert activity.label.text() == "message 5"
    assert error.label.text() == "message 4" and error.title.text() == "Error (3)"
    for toast in host.toasts:
        assert toast.isVisible()
        assert 0 <= toast.x() and toast.x() + toast.width() <= window.width()
        assert toast.y() + toast.height() <= window.height()
    assert activity.y() + activity.height() <= error.y()      # never over each other
    host.dismiss(activity)
    assert host.toasts == [error]
    host.clear()
    assert host.toasts == []
    assert host.show("", "ok") is None


def test_notify_reaches_the_log_the_status_bar_and_a_toast(window):
    window.log_panel.clear()
    window.notify("Transfer finished", "ok")
    assert "Transfer finished" in window.log_panel.view.toPlainText()
    assert window.statusBar().currentMessage() == "Transfer finished"
    assert window._toasts.toasts[-1].kind == "ok"
    window.notify("already logged elsewhere", "error", log=False)
    assert "already logged elsewhere" not in window.log_panel.view.toPlainText()
    assert window._toasts.toasts[-1].kind == "error"
    # a failed connection is a toast now, never a modal dialog
    window._on_session_failed("box: timed out")
    assert "Connection failed" in window._toasts.toasts[-1].label.text()
    window._toasts.clear()


def test_local_terminal_opens_in_a_tab_and_the_summary_counts_it(window):
    assert window._summary.text() == "0 sessions open"
    window.open_local_terminal()
    page = window.tabs.currentWidget()
    assert type(page).__name__ == "LocalTerminalWidget"
    assert window._summary.text() == "1 session open"
    assert window._current_term() is page.term
    window._close_tab(window.tabs.indexOf(page))
    assert window._summary.text() == "0 sessions open"


# ------------------------------------------------------------------ log viewer
def test_log_lines_are_coloured_by_level(qapp):
    from shellcentral.gui.logs_tab import LogsTab
    tab = LogsTab()
    tab._accept(["kernel: all fine", "sshd[1]: error: bad key", "WARNING: disk 91%",
                 "DEBUG handshake ok"])
    QApplication.processEvents()
    doc = tab.view.document()

    def colour(row):
        formats = doc.findBlockByNumber(row).layout().formats()     # Qt 5: additionalFormats()
        return formats[0].format.foreground().color().name() if formats else None

    assert colour(0) is None                      # plain lines keep the default
    assert colour(1) == "#ff7a6e"
    assert colour(2) == "#ffc34d"
    assert colour(3) == "#7d8794"                 # "debug" wins over the "ok" in it
    tab.close_tab()
    tab.deleteLater()


def test_find_in_log_walks_matches_and_wraps(qapp):
    from shellcentral.gui.logs_tab import LogsTab
    tab = LogsTab()
    tab._accept(["alpha needle", "beta", "gamma NEEDLE", "delta"])

    def at():
        return tab.view.textCursor().blockNumber()

    cursor = tab.view.textCursor()
    cursor.movePosition(QTextCursor.Start)
    tab.view.setTextCursor(cursor)
    tab.find.setText("needle")
    assert tab.find_next() and at() == 0
    assert tab.find_next() and at() == 2          # case-insensitive by default
    assert tab.find_next() and at() == 0 and tab._find_status.text() == "wrapped"
    assert tab.find_previous() and at() == 2
    tab.find_case.setChecked(True)
    assert tab.find_previous() and at() == 0      # only the lower-case one now
    tab.find.setText("absent")
    assert tab.find_next() is False and tab._find_status.text() == "not found"
    tab.close_tab()
    tab.deleteLater()


def test_toast_goes_away_by_itself(window, monkeypatch):
    from shellcentral.gui import toast
    monkeypatch.setitem(toast.KINDS, "info", ("#fff", "#1f6feb", 0.2))
    window._toasts.show("brief", "info")
    assert len(window._toasts.toasts) == 1
    deadline = time.monotonic() + 3
    while window._toasts.toasts and time.monotonic() < deadline:
        qt_pump(30)
    assert window._toasts.toasts == []

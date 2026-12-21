"""Every log and output view follows its newest line, and says when it does not (a bench test, 21.12.: "Logs shud always go to
latest or have latest button enabled or disabled"). The look agreed with ADB Central and Shell Central: "↓ Latest" in the view's
button row, disabled while it follows ("Showing the newest line"); scrolled up it stays where the user reads, the button enabled
("Scrolled up: new lines keep coming - click for the newest"), "↓ Latest (+N)" with the lines that came since; a click goes to
the newest line and follows again. In the device's terminal it takes the place of "Follow output" (one control for one thing).
NikShBridge's own views: the window's log, the Logs tab, the device terminal (Logcat: ADB Central's test, in tests/adbcentral)."""
from __future__ import annotations

import time

from PySide6.QtWidgets import QApplication, QPushButton

LABEL = "↓ Latest"
TIP_FOLLOWING = "Showing the newest line"
TIP_PAUSED = "Scrolled up: new lines keep coming - click for the newest"


def pump(seconds=0.15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()


def _check(bar, button, add, scroll_up, at_end):
    """The agreed behaviour, on any view: *add(n)* adds n lines, *scroll_up()* scrolls back, *at_end()* says it shows the newest."""
    add(150)
    pump()
    assert at_end() and not button.isEnabled() and button.text() == LABEL and button.toolTip() == TIP_FOLLOWING
    scroll_up()
    pump()
    assert not at_end() and button.isEnabled() and button.toolTip() == TIP_PAUSED
    held = bar.value()
    add(3)
    pump()
    assert button.text() == f"{LABEL} (+3)" and bar.value() == held      # (it stays where the user reads)
    button.click()
    pump()
    assert at_end() and not button.isEnabled() and button.text() == LABEL


def test_the_window_log_follows_and_says_when_it_does_not(app):
    from nikshbridge.gui.log_panel import LogPanel
    panel = LogPanel()
    panel.resize(600, 220)
    panel.show()
    try:
        count = [0]

        def add(n):
            for _ in range(n):
                count[0] += 1
                panel.append(f"[INFO] line {count[0]}")
        bar = panel.view.verticalScrollBar()
        _check(bar, panel.latest, add, lambda: bar.setValue(0), lambda: bar.value() >= bar.maximum() - 4)
    finally:
        panel.deleteLater()


def test_the_logs_tab_follows_and_says_when_it_does_not(app):
    from nikshbridge.gui.logs_tab import LogsTab
    tab = LogsTab()
    tab.resize(700, 300)
    tab.show()
    try:
        count = [0]

        def add(n):
            for _ in range(n):
                count[0] += 1
                tab._accept([f"Dec 21 10:00:00 unit app[1]: line {count[0]}"])
        bar = tab.view.verticalScrollBar()
        _check(bar, tab.latest, add, lambda: bar.setValue(0), lambda: bar.value() >= bar.maximum() - 4)
    finally:
        tab.deleteLater()


def test_the_device_terminal_has_latest_in_place_of_follow_output(app):
    from nikshbridge.adb.gui.shell_page import ShellPage
    page = ShellPage()
    page.resize(800, 300)
    page.show()
    try:
        texts = [button.text() for button in page.findChildren(QPushButton)]
        assert "Follow output" not in texts and not hasattr(page, "btn_follow")
        term, count = page.term, [0]

        def add(n):
            for _ in range(n):
                count[0] += 1
                term.feed(f"line {count[0]}\r\n".encode())
        _check(term._sb, page.btn_latest, add, lambda: term._scroll_lines(20), lambda: term._following)
    finally:
        page.deleteLater()

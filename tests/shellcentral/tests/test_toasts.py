"""The toasts' cards (gui/toast.py): one look for all of them — a round badge
by level, a bold title over a muted line, compact buttons, a × — and none of
them ever takes the keyboard focus.

The "<What> saved" card names the file on one line (shortened in the middle,
the full path in its tooltip), says the folder and size, offers Open / Show in
folder / Copy path and counts down with a thin line that waits while it is
pointed at. The activity card (one per window, replaced in place) carries a
detail line, a progress bar with its percent and Cancel. The error card is the
same card in red, with Show log and Copy, and counts a burst of errors.

Headless (Qt offscreen); nothing is opened in the real Explorer."""

from __future__ import annotations

import os
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")

from PySide6.QtCore import QAbstractAnimation, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QEnterEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLineEdit, QMainWindow,  # noqa: E402
                               QPushButton, QStatusBar, QVBoxLayout, QWidget)

from shellcentral.gui import toast  # noqa: E402


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


@pytest.fixture
def opened(monkeypatch):
    """What Open and Show in folder were asked to do (never the real Explorer)."""
    calls = []
    monkeypatch.setattr(toast, "open_path", lambda path: calls.append(("open", path)))
    monkeypatch.setattr(toast, "reveal_path", lambda path: calls.append(("reveal", path)))
    return calls


@pytest.fixture
def window(qapp, opened):
    """A shown main window with a status bar, a line edit that has the
    keyboard (the terminal stands in), and its ToastHost."""
    win = QMainWindow()
    page = QWidget()
    lay = QVBoxLayout(page)
    win.edit = QLineEdit()
    lay.addWidget(win.edit)
    lay.addStretch(1)
    win.setCentralWidget(page)
    win.setStatusBar(QStatusBar())
    win.logs = []
    win._toasts = toast.ToastHost(win, show_log=lambda: win.logs.append("shown"))
    win.resize(1000, 650)
    win.show()
    win.activateWindow()
    win.edit.setFocus()
    qt_pump(30)
    yield win
    win._toasts.clear()
    win.hide()
    win.deleteLater()
    qt_pump(30)


def _file(tmp_path, name="build_20261205_181012.log", size=219_000, folder="Desktop"):
    directory = tmp_path / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"x" * size)
    return str(path)


def _buttons(card):
    return [b for b in card.findChildren(QPushButton) if b.isVisibleTo(card)]


def _button(card, text):
    return next(b for b in _buttons(card) if b.text() == text)


def _inside(card, widget):
    top_left = widget.mapTo(card, widget.rect().topLeft())
    return card.rect().contains(top_left) and card.rect().contains(
        top_left + widget.rect().bottomRight())


# --------------------------------------------------------------------------- #
# the saved card
# --------------------------------------------------------------------------- #
def test_the_saved_card_names_the_file_its_folder_and_size(window, tmp_path):
    from shellcentral.gui.transfer_log import human_size
    path = _file(tmp_path)
    card = toast.saved_toast(window.edit, path, "log")      # from any widget inside
    assert card is not None and card.isVisible()
    assert card.title.text() == "Log saved"
    assert card.body.text() == os.path.basename(path)         # whole, on one line
    assert card.body.heightForWidth(card.body.width()) < 2 * card.body.fontMetrics().lineSpacing()
    assert path in card.body.toolTip()                        # the full path
    assert card.detail.text() == f"in Desktop · {human_size(219_000)}"
    assert [b.text() for b in _buttons(card)] == ["Open", "Show in folder", "Copy path"]
    assert _button(card, "Open").property("role") == "primary"
    assert card.mark.level == "ok"                            # the green check
    assert card.close_button.toolTip() == "Dismiss"
    tops = [w.mapTo(card, w.rect().topLeft()).y()
            for w in (card.title, card.body, card.detail, _button(card, "Open"))]
    assert tops == sorted(tops) and len(set(tops)) == 4       # in reading order
    for widget in [card.title, card.body, card.detail, card.close_button] + _buttons(card):
        assert _inside(card, widget), widget
    # bottom right, inside the window and above its status bar
    assert card.x() + card.width() <= window.width()
    assert card.y() + card.height() <= window.height() - window.statusBar().height()
    assert card.x() + card.width() == window.width() - toast._SIDE


def test_a_long_file_name_is_wrapped_whole(window, tmp_path):
    """(A bench test, 21.12.: "toast popup are truncated".) It was shortened in the middle; a card never cuts now."""
    name = ("bugreport-2026-12-05-18-10-12-with-a-very-long-build-fingerprint-name-"
            "and-even-more-of-it-to-be-sure-it-cannot-fit-on-one-line.zip")
    path = _file(tmp_path, name, size=10, folder="a&b team")
    card = window._toasts.saved(path, "bug report")
    shown = card.body.text()
    assert "…" not in shown and shown.replace("\u200b", "") == name
    assert card.body.wordWrap() and card.body.height() >= 2 * card.body.fontMetrics().lineSpacing()
    assert _inside(card, card.body)
    assert card.title.text() == "Bug report saved"
    assert card.detail.text() == "in a&b team · 10 B"
    assert "a&amp;b team" in card.body.toolTip()            # a path is never markup


def test_open_show_in_folder_and_copy_path(window, tmp_path, opened):
    path = _file(tmp_path)
    host = window._toasts
    card = host.saved(path)
    _button(card, "Open").click()
    assert opened == [("open", path)]
    assert card not in host.toasts                            # it went with the click
    card = host.saved(path)
    _button(card, "Show in folder").click()
    assert opened[-1] == ("reveal", path) and card not in host.toasts
    card = host.saved(path)
    _button(card, "Copy path").click()
    assert QApplication.clipboard().text() == path
    assert card in host.toasts                                # it stays
    assert host._activity.text.text() == "Copied the path"


def test_the_countdown_waits_while_the_pointer_is_on_the_card(window, tmp_path,
                                                              monkeypatch):
    monkeypatch.setattr(toast, "_SAVED_S", 0.3)
    host = window._toasts
    card = host.saved(_file(tmp_path))
    assert card.show_line and card.countdown.state() == QAbstractAnimation.Running
    point = QPointF(5, 5)
    QApplication.sendEvent(card, QEnterEvent(point, point, card.mapToGlobal(point)))
    assert card.countdown.state() == QAbstractAnimation.Paused
    qt_pump(600)
    assert card in host.toasts                                # still there
    from PySide6.QtCore import QEvent
    QApplication.sendEvent(card, QEvent(QEvent.Leave))
    assert card.countdown.state() == QAbstractAnimation.Running
    assert wait_until(lambda: card not in host.toasts)


def test_saved_cards_stack_and_the_oldest_makes_room(window, tmp_path):
    host = window._toasts
    cards = [host.saved(_file(tmp_path, f"f{i}.txt", size=i + 1)) for i in range(6)]
    shown = [c for c in host.toasts if c.objectName() == "savedToast"]
    assert shown == cards[-toast._MAX_SAVED:]
    ys = [c.y() for c in shown]
    assert ys == sorted(ys, reverse=True)                     # the oldest lowest


# --------------------------------------------------------------------------- #
# the activity card
# --------------------------------------------------------------------------- #
def test_the_activity_card_shows_progress_and_cancel(window):
    host = window._toasts
    cancelled = []
    card = host.activity("Downloading build.log", detail="2 more queued", progress=0,
                         on_cancel=lambda: cancelled.append(1), owner="me")
    assert card.isVisible() and card.mark.level == "info"
    assert card.text.text() == "Downloading build.log"
    assert card.detail.isVisibleTo(card) and card.detail.text() == "2 more queued"
    assert card.bar.isVisibleTo(card) and card.percent.text() == "0%"
    assert card.cancel.isVisibleTo(card) and card.cancel.isEnabled()
    size = card.size()
    assert host.progress(45, owner="me") is card              # only the bar moves
    assert card.bar.value() == 45 and card.percent.text() == "45%"
    assert card.size() == size
    assert host.progress(50, owner="someone else") is None
    card.cancel.click()
    card.cancel.click()                                       # once
    assert cancelled == [1] and not card.cancel.isEnabled()
    for widget in (card.text, card.detail, card.bar, card.percent, card.cancel,
                   card.close_button):
        assert _inside(card, widget), widget


def test_the_outcome_replaces_the_progress_in_place(window):
    host = window._toasts
    card = host.activity("Uploading notes.txt", progress=60, on_cancel=lambda: None,
                         owner="me")
    window_toasts = list(host.toasts)
    assert host.show("Uploaded notes.txt (1.2 KB in 1s)", "ok") is card
    assert host.toasts == window_toasts                       # one card, not two
    assert card.text.text() == "Uploaded notes.txt (1.2 KB in 1s)"
    assert card.mark.level == "ok"
    assert not card.bar.isVisibleTo(card) and not card.cancel.isVisibleTo(card)
    host.end_progress("me")                                   # nothing of mine is up
    assert card.isVisible()


def test_one_activity_card_per_window(window):
    host = window._toasts
    for i in range(6):
        host.show(f"message {i}", "info")
    cards = host.toasts
    assert len(cards) == 1 and cards[0].text.text() == "message 5"


def test_end_progress_takes_only_the_owners_progress_away(window):
    host = window._toasts
    card = host.activity("Copying docs", progress=10, owner="a")
    host.end_progress("b")
    assert card.isVisible()
    host.end_progress("a")
    assert not card.isVisible()


def test_dismissed_during_a_progress_its_updates_stay_out_of_sight(window):
    host = window._toasts
    card = host.activity("Downloading a.txt", progress=10, owner="me")
    card.close_button.click()
    assert not card.isVisible()
    host.activity("Downloading a.txt", progress=30, owner="me")
    host.activity("Downloading b.txt", progress=0, owner="me")    # the same work
    assert host.progress(70, owner="me") is None
    assert not card.isVisible()
    host.show("Downloaded b.txt", "ok")                           # its outcome shows
    assert card.isVisible() and card.text.text() == "Downloaded b.txt"


def test_a_fresh_warning_is_not_replaced_at_once(window, monkeypatch):
    monkeypatch.setattr(toast, "_WARNING_HOLD_S", 0.3)
    host = window._toasts
    card = host.show("Upload of a.txt: 1 name changed (see the log)", "warn")
    assert card.mark.level == "warn"
    assert _button(card, "Show log")                          # warnings offer the log
    host.show("Connected", "ok")
    assert card.text.text().startswith("Upload of a.txt")
    assert wait_until(lambda: card.text.text() == "Connected")
    assert card.mark.level == "ok"


def test_a_long_message_wraps_and_breaks_inside_a_path(window):
    host = window._toasts
    path = "/var/log/" + "/".join(f"folder{i}" for i in range(40)) + "/x.log"
    card = host.activity(f"Downloading {path}")
    assert card.width() <= window.width()
    assert card.text.wordWrap() and toast._ZWSP in card.text.text()
    assert card.text.heightForWidth(card.text.width()) <= card.text.height()


def test_the_activity_card_goes_by_itself(window, monkeypatch):
    monkeypatch.setitem(toast.KINDS, "ok", ("check", "green", 0.2))
    host = window._toasts
    card = host.show("done", "ok")
    assert card.isVisible()
    assert wait_until(lambda: not card.isVisible())
    assert host.toasts == []


# --------------------------------------------------------------------------- #
# the error card
# --------------------------------------------------------------------------- #
def test_the_error_card_is_red_with_show_log_and_copy(window):
    host = window._toasts
    message = "Download of /data/" + "x" * 300 + " failed: " + "\n".join(
        f"line {i}" for i in range(60))
    card = host.show(message, "error")
    assert card.objectName() == "errorToast" and card.mark.level == "error"
    assert card.title.text() == "Error"
    assert [b.text() for b in _buttons(card)] == ["Show log", "Copy"]
    assert "shortened" in card.text.text()                    # 60 lines: not on screen
    assert card.height() < window.height()
    _button(card, "Show log").click()
    assert window.logs == ["shown"]
    _button(card, "Copy").click()
    assert QApplication.clipboard().text() == message         # all of it, no breaks
    assert host._activity.text.text() == "Copied the error message"
    host.show("second failure", "error")
    assert host._error is card and card.title.text() == "Error (2)"
    # washed in red: its background is not the activity card's
    background = card.grab().toImage().pixelColor(card.width() // 2, 4)
    plain = host._activity.grab().toImage().pixelColor(host._activity.width() // 2, 4)
    assert background.red() - background.green() > plain.red() - plain.green()
    for widget in [card.title, card.text, card.close_button] + _buttons(card):
        assert _inside(card, widget), widget


def test_errors_count_again_after_the_card_went(window):
    host = window._toasts
    card = host.error("one")
    host.error("two")
    assert card.title.text() == "Error (2)"
    card.close_button.click()
    host.error("three")
    assert card.title.text() == "Error"


def test_cards_never_cover_each_other(window, tmp_path):
    host = window._toasts
    host.error("Connection failed — lab: timed out")
    host.saved(_file(tmp_path, "a.txt", 10))
    host.saved(_file(tmp_path, "b.txt", 20))
    host.activity("Downloading c.txt", progress=5)
    cards = host.toasts
    assert len(cards) == 4
    for i, a in enumerate(cards):
        assert a.geometry().left() >= 0 and a.geometry().right() < window.width()
        assert a.geometry().bottom() < window.height()
        for b in cards[i + 1:]:
            assert not a.geometry().intersects(b.geometry()), (a.objectName(), b.objectName())


# --------------------------------------------------------------------------- #
# the keyboard stays where it is
# --------------------------------------------------------------------------- #
def test_no_card_takes_the_keyboard(window, tmp_path):
    edit = window.edit
    if not wait_until(lambda: edit.hasFocus(), 2):
        pytest.skip("this platform gives the test window no focus")
    host = window._toasts
    saved = host.saved(_file(tmp_path))
    activity = host.activity("Uploading x", progress=3, on_cancel=lambda: None)
    error = host.error("it failed")
    qt_pump(30)
    assert edit.hasFocus()
    for card in (saved, activity, error):
        assert card.focusPolicy() == Qt.NoFocus
        for child in card.findChildren(QWidget):
            assert child.focusPolicy() == Qt.NoFocus, child
    for button in (_button(saved, "Copy path"), _button(error, "Copy"), activity.cancel):
        QTest.mouseClick(button, Qt.LeftButton)
        assert edit.hasFocus(), button.text()
    QTest.mouseClick(error.text, Qt.LeftButton)               # the selectable text too
    assert edit.hasFocus()


def test_outside_a_window_with_toasts_nothing_is_shown(qapp, tmp_path):
    lone = QWidget()
    try:
        assert toast.host_of(lone) is None
        assert toast.saved_toast(lone, _file(tmp_path)) is None
        assert toast.activity_toast(lone, "x", progress=1) is None
        assert toast.activity_progress(lone, 5) is None
        assert toast.error_toast(lone, "x") is None
        toast.end_progress(lone, "me")
    finally:
        lone.deleteLater()


# ------------------------------------------------------------------ two works (review fixes)
def test_a_second_works_progress_waits_while_the_first_shows(window):
    """Two transfers at once flipped the card between them ten times a second."""
    host = window._toasts
    card = host.activity("Downloading a.bin", progress=10, on_cancel=lambda: None, owner="a")
    assert host.activity("Downloading b.bin", progress=50, on_cancel=lambda: None,
                         owner="b") is None
    assert card.text.text() == "Downloading a.bin" and card.owner == "a"
    host.end_progress("a")
    card = host.activity("Downloading b.bin", progress=60, on_cancel=lambda: None, owner="b")
    assert card.isVisible() and card.text.text() == "Downloading b.bin"


def test_a_dismissed_card_stays_away_for_every_work_under_way(window):
    host = window._toasts
    card = host.activity("Downloading a.bin", progress=10, owner="a")
    host.activity("Downloading b.bin", progress=10, owner="b")      # (waits)
    card.close_button.click()
    host.activity("Downloading b.bin", progress=40, owner="b")
    host.activity("Downloading a.bin", progress=40, owner="a")
    assert not card.isVisible()
    host.end_progress("a")
    host.end_progress("b")
    host.activity("Downloading c.bin", progress=0, owner="c")      # a new transfer shows
    assert card.isVisible() and card.text.text() == "Downloading c.bin"


def test_cancel_stops_the_work_shown_when_it_was_pressed(window):
    host = window._toasts
    stopped = []
    card = host.activity("Downloading a.bin", progress=10,
                         on_cancel=lambda: stopped.append("a"), owner="a")
    card.cancel.pressed.emit()                        # (a mouse press, then its release)
    card.on_cancel = lambda: stopped.append("b")      # changed before the release
    card.cancel.clicked.emit()
    assert stopped == ["a"]


def test_show_log_is_offered_only_while_the_log_is_the_windows(qapp):
    """A host that turned the log off: Show log on a card opened it anyway, and
    with its chip hidden the user could not close it again."""
    from shellcentral.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget(log_dock=False)
    try:
        host = widget.main_window._toasts
        assert host.show_log is None
        widget.set_chrome(log_dock=True)
        assert host.show_log is not None
        widget.set_chrome(log_dock=False)
        assert host.show_log is None
    finally:
        widget.shutdown()
        widget.deleteLater()

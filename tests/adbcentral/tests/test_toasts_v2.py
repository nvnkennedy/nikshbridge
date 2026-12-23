"""The toasts' new look: one card for every toast (a round icon by level, a
bold title over a muted line, compact buttons, a × at the top right).

The "<What> saved" card names the file on one line (shortened in the middle,
the full path in its tooltip), says the folder and size, offers Open / Show in
folder / Copy path and counts down with a thin line that stands still while
it is pointed at. The activity toast can carry a detail line, a progress bar
with its percent and a Cancel button, and moves the bar in place. The error
toast keeps what it does, in the same card washed in red.

Headless (Qt offscreen platform); no device, adb or network is used."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def host(qapp, monkeypatch):
    """A shown window well inside the offscreen screen, with quiet beeps, and
    every toast it showed gone again afterwards."""
    from PySide6.QtWidgets import QLabel, QMainWindow

    from adbcentral.gui import fileutil

    monkeypatch.setattr(fileutil, "_play_error_sound", lambda: None)
    monkeypatch.setattr(fileutil, "_LAST_ERROR_SOUND", [float("-inf")])
    window = QMainWindow()
    window.setCentralWidget(QLabel("host"))
    window.resize(900, 600)
    window.move(20, 20)
    window.show()
    qapp.processEvents()
    yield window
    for name in ("_nikshbridge_error_toast", "_nikshbridge_activity_toast"):
        toast = getattr(window, name, None)
        if toast is not None and fileutil._alive(toast):
            toast.hide()
    for note in list(getattr(window, "_nikshbridge_toasts", None) or ()):
        if fileutil._alive(note):
            note.close()
    window.close()
    window.deleteLater()
    qapp.processEvents()


@pytest.fixture
def themed(qapp, monkeypatch):
    from adbcentral.gui import theme

    monkeypatch.setattr(theme, "_ACTIVE_NAME", theme._ACTIVE_NAME)
    previous = qapp.styleSheet()

    def apply(name):
        theme.apply_to_app(qapp, name)
        return name

    yield apply
    qapp.setStyleSheet(previous)


def _saved_file(tmp_path, name="vivo_V2318_logcat_20261205_181012.txt", size=219_000,
                folder="Desktop"):
    directory = tmp_path / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"x" * size)
    return str(path)


def _buttons(toast):
    from PySide6.QtWidgets import QPushButton

    return [button for button in toast.findChildren(QPushButton) if button.isVisibleTo(toast)]


def _button(toast, text):
    return next(button for button in _buttons(toast) if button.text() == text)


def _plain(markup):
    from adbcentral.gui import fileutil

    return fileutil._plain_text(markup)


# --------------------------------------------------------------------------- #
# the saved card
# --------------------------------------------------------------------------- #
def test_the_saved_card_names_the_file_its_folder_and_size(qapp, host, themed, tmp_path):
    """It used to show "Saved log", the name as an underlined link, then the
    whole path repeating the name, a plain-text Open and a ×."""
    from adbcentral.gui import fileutil
    from adbcentral.results import human_bytes

    themed("dark")
    path = _saved_file(tmp_path)
    fileutil.saved_toast(host, path, "log")
    qapp.processEvents()
    note = host._nikshbridge_toasts[-1]
    assert note.objectName() == "notificationToast" and note.isVisible()
    assert note.title.text() == "Log saved"
    assert note.body.text() == os.path.basename(path)          # the name, whole, on one line
    assert not note.body.wordWrap()
    assert note.body.fontMetrics().horizontalAdvance(note.body.text()) <= note.body.width()
    assert _plain(note.body.toolTip()) == path                 # the full path in its tooltip
    assert note.detail.text() == f"in Desktop · {human_bytes(219_000)}"
    assert note.detail.toolTip() == "219,000 bytes"            # and its exact bytes
    assert [button.text() for button in _buttons(note)] == ["Open", "Show in folder", "Copy path"]
    assert _button(note, "Open").property("role") == "ok"      # the primary one
    assert note.mark.property("level") == "ok"                 # the green check
    assert note.close_button.toolTip() == "Dismiss"
    # every line sits inside the card, in reading order
    tops = [widget.geometry().top() for widget in (note.title, note.body, note.detail,
                                                   _button(note, "Open"))]
    assert tops == sorted(tops) and len(set(tops)) == 4
    for widget in [note.title, note.body, note.detail, note.close_button] + _buttons(note):
        assert note.rect().contains(widget.geometry()), widget


def test_a_long_file_name_is_shortened_in_the_middle(qapp, host, themed, tmp_path):
    from adbcentral.gui import fileutil

    themed("light")
    name = ("bugreport-V2318-UP1A.231005.007-2026-12-05-18-10-12-with-a-very-long-build-"
            "fingerprint-name-and-even-more-of-it-to-be-sure-it-cannot-fit.zip")
    path = _saved_file(tmp_path, name, size=10, folder="a&b team")
    fileutil.saved_toast(host, path, "bugreport")
    qapp.processEvents()
    note = host._nikshbridge_toasts[-1]
    shown = note.body.text()
    assert "…" in shown and shown != name
    head, tail = shown.split("…")
    assert name.startswith(head) and name.endswith(tail) and head and tail
    assert note.body.fontMetrics().horizontalAdvance(shown) <= note.body.width()
    assert _plain(note.body.toolTip()) == path      # markup characters in the path stay text
    assert note.detail.text() == "in a&b team · 10 B"
    widest = round(fileutil._NOTIFICATION_TEXT_MAX * fileutil._font_scale(note.title))
    assert note.body.width() <= widest
    assert qapp.primaryScreen().availableGeometry().contains(note.geometry())


def test_the_saved_card_opens_shows_in_folder_and_copies_the_path(qapp, host, themed, tmp_path,
                                                                    monkeypatch):
    from PySide6.QtWidgets import QApplication

    from adbcentral.gui import fileutil

    themed("dark")
    opened, revealed = [], []
    monkeypatch.setattr(fileutil, "open_path", opened.append)
    monkeypatch.setattr(fileutil, "reveal_path", revealed.append)
    path = _saved_file(tmp_path)

    def card():
        fileutil.saved_toast(host, path, "screenshot")
        qapp.processEvents()
        return host._nikshbridge_toasts[-1]

    note = card()
    _button(note, "Copy path").click()
    qapp.processEvents()
    assert QApplication.clipboard().text() == path
    assert host._nikshbridge_activity_toast.text.text() == "Copied the path"
    assert note.isVisible()                              # copying keeps the card up
    _button(note, "Open").click()
    qapp.processEvents()
    assert opened == [path]
    assert not fileutil._alive(note) or not note.isVisible()   # done with: it closes
    note = card()
    _button(note, "Show in folder").click()
    qapp.processEvents()
    assert revealed == [path]
    assert not fileutil._alive(note) or not note.isVisible()


def test_show_in_folder_selects_the_file_in_explorer(monkeypatch):
    from adbcentral.gui import fileutil

    started = []

    class Proc:
        def __init__(self, command):
            started.append(command)

        def wait(self):
            return 0

    monkeypatch.setattr(fileutil.subprocess, "Popen", Proc)
    monkeypatch.setattr(fileutil.sys, "platform", "win32")
    fileutil.reveal_path(r"C:\Users\jane\Desktop\log.txt")
    assert started == [r'explorer /select,"C:\Users\jane\Desktop\log.txt"']
    started.clear()
    monkeypatch.setattr(fileutil.sys, "platform", "linux")  # elsewhere: the folder opens
    fileutil.reveal_path("/home/someone/log.txt")
    assert started == [["xdg-open", os.path.dirname(os.path.normpath("/home/someone/log.txt"))]]


def test_the_saved_card_counts_down_and_stands_still_while_pointed_at(qapp, host, themed,
                                                                       tmp_path, monkeypatch):
    from PySide6.QtCore import QAbstractAnimation, QEvent, QPointF
    from PySide6.QtGui import QColor, QEnterEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from adbcentral.gui import fileutil, theme

    themed("dark")
    monkeypatch.setattr(fileutil, "_SAVED_DURATION_MS", 500)
    fileutil.saved_toast(host, _saved_file(tmp_path), "log")
    qapp.processEvents()
    note = host._nikshbridge_toasts[-1]
    countdown = note.countdown
    assert countdown.state() == QAbstractAnimation.Running and countdown.duration() == 500
    # pointed at: the countdown stands still, the card stays
    QApplication.sendEvent(note, QEnterEvent(QPointF(5, 5), QPointF(5, 5),
                                             QPointF(note.mapToGlobal(note.rect().topLeft()))))
    assert countdown.state() == QAbstractAnimation.Paused
    QTest.qWait(800)
    assert fileutil._alive(note) and note.isVisible()
    # the line along the bottom edge shows the time left: a quarter of it here
    countdown.setCurrentTime(375)
    qapp.processEvents()
    image = note.grab().toImage()
    y = note.height() - 2
    hue = QColor(theme.hue("ok")).name()
    assert QColor(image.pixel(int(note.width() * 0.12), y)).name() == hue
    assert QColor(image.pixel(int(note.width() * 0.6), y)).name() != hue
    # the pointer leaves: it counts down again and the card goes
    QApplication.sendEvent(note, QEvent(QEvent.Leave))
    assert countdown.state() == QAbstractAnimation.Running
    QTest.qWait(600)
    qapp.processEvents()
    assert not fileutil._alive(note) or not note.isVisible()


def test_a_saved_card_without_its_window_sits_on_the_screen(qapp, tmp_path):
    """The window that saved closed meanwhile: the card still shows, at the
    bottom right of the screen (it used to appear wherever Qt put it)."""
    from adbcentral.gui import fileutil

    note = fileutil.saved_toast(None, _saved_file(tmp_path), "log")
    qapp.processEvents()
    try:
        work = qapp.primaryScreen().availableGeometry()
        assert note.isVisible() and work.contains(note.geometry())
        assert note.geometry().center().x() > work.center().x()
        assert note.geometry().center().y() > work.center().y()
    finally:
        note.close()
        qapp.processEvents()


# --------------------------------------------------------------------------- #
# never the keyboard focus
# --------------------------------------------------------------------------- #
def test_no_toast_takes_the_keyboard_focus(qapp, host, themed, tmp_path):
    """The saved card was a dialog window that could take the keyboard focus
    (clicking its Open or × activated it): typing into a terminal then went
    nowhere until it was clicked back.

    (The offscreen platform activates every window it shows, whatever its
    flags, so the flags are what is checked here; on Windows they keep the
    focus where it is.)"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QAbstractButton

    from adbcentral.gui import fileutil

    themed("dark")

    def check(toast):
        assert toast.windowFlags() & Qt.WindowDoesNotAcceptFocus, toast.objectName()
        assert toast.testAttribute(Qt.WA_ShowWithoutActivating), toast.objectName()
        assert toast.focusPolicy() == Qt.NoFocus, toast.objectName()
        for button in toast.findChildren(QAbstractButton):
            assert button.focusPolicy() == Qt.NoFocus, (toast.objectName(), button.text())

    fileutil.saved_toast(host, _saved_file(tmp_path), "log")
    qapp.processEvents()
    check(host._nikshbridge_toasts[-1])
    check(fileutil.error_toast(host, "adb: device offline", action=lambda: None))
    check(fileutil.activity_toast(host, "Pushing photo.jpg", detail="to /sdcard", progress=5,
                                  on_cancel=lambda: None, action_text="Show log",
                                  action=lambda: None))


# --------------------------------------------------------------------------- #
# the activity toast: title, detail, progress, Cancel
# --------------------------------------------------------------------------- #
def test_the_activity_toast_has_a_bold_title_over_a_muted_detail_line(qapp, host, themed):
    from PySide6.QtGui import QFont

    from adbcentral.gui import fileutil, theme

    for name in ("dark", "light"):
        themed(name)
        toast = fileutil.activity_toast(host, "Pushing photo.jpg",
                                        detail="to /sdcard/DCIM/Camera · 2 of 5")
        qapp.processEvents()
        assert toast.text.text() == "Pushing photo.jpg"
        assert toast.detail.isVisibleTo(toast) and toast.detail.text() == "to /sdcard/DCIM/Camera · 2 of 5"
        assert toast.text.font().weight() >= QFont.DemiBold
        c = theme.palette(name)
        assert toast.text.palette().color(toast.text.foregroundRole()).name() == c["text"]
        assert toast.detail.palette().color(toast.detail.foregroundRole()).name() == c["dim"]
        assert toast.detail.geometry().top() >= toast.text.geometry().bottom()
        assert toast.mark.property("level") == "info"
        for label in (toast.text, toast.detail):
            assert toast.rect().contains(label.geometry())
            assert label.heightForWidth(label.width()) <= label.height()
        # a message without one has no detail line
        toast = fileutil.activity_toast(host, "Wi-Fi on", level="ok")
        qapp.processEvents()
        assert not toast.detail.isVisibleTo(toast) and toast.mark.property("level") == "ok"
        toast.hide()


def test_a_progress_moves_in_place_and_cancel_calls_back_once(qapp, host, themed):
    from PySide6.QtCore import QEvent, QObject

    from adbcentral.gui import fileutil

    themed("dark")
    cancels = []
    toast = fileutil.activity_toast(host, "Pushing photo.jpg", detail="to /sdcard",
                                    progress=10, on_cancel=lambda: cancels.append(1))
    qapp.processEvents()
    assert toast.bar.isVisibleTo(toast) and toast.bar.value() == 10
    assert toast.percent.text() == "10%"
    assert toast.cancel.isVisibleTo(toast) and toast.cancel.text() == "Cancel"
    assert toast.rect().contains(toast.bar.geometry().translated(0, 0))

    class Spy(QObject):
        changes = 0

        def eventFilter(self, _obj, event):
            if event.type() in (QEvent.Resize, QEvent.Move):
                self.changes += 1
            return False

    spy = Spy()
    toast.installEventFilter(spy)
    try:
        geometry = toast.geometry()
        for value in range(11, 60):
            assert fileutil.activity_progress(host, value) is toast
        for value in range(60, 100):
            fileutil.activity_toast(host, "Pushing photo.jpg", detail="to /sdcard",
                                    progress=value, on_cancel=lambda: cancels.append(1))
        qapp.processEvents()
        assert toast.bar.value() == 99 and toast.percent.text() == "99%"
        assert spy.changes == 0 and toast.geometry() == geometry   # only the bar moved
    finally:
        toast.removeEventFilter(spy)
    toast.cancel.click()
    toast.cancel.click()
    assert cancels == [1] and not toast.cancel.isEnabled()
    # the outcome replaces it: no bar, no Cancel, and nothing left to move
    fileutil.activity_toast(host, "push: photo.jpg", level="ok")
    qapp.processEvents()
    assert not toast.bar.isVisibleTo(toast) and not toast.cancel.isVisibleTo(toast)
    assert fileutil.activity_progress(host, 50) is None


def test_a_progress_toast_stays_up_while_the_work_goes_on(qapp, host):
    from adbcentral.gui import fileutil

    toast = fileutil.activity_toast(host, "Pulling 12 items", progress=3)
    assert toast.timer.interval() == fileutil._PROGRESS_IDLE_MS
    fileutil.activity_progress(host, 100)
    assert toast.timer.interval() == 4000      # done: the usual time
    fileutil.activity_toast(host, "Wi-Fi on")
    assert toast.timer.interval() == 4000


def test_a_dismissed_progress_stays_out_of_sight_until_the_outcome(qapp, host):
    from adbcentral.gui import fileutil

    toast = fileutil.activity_toast(host, "Pulling 12 items", progress=3, on_cancel=lambda: None)
    qapp.processEvents()
    close = next(button for button in toast.findChildren(type(toast.mark))
                 if button.objectName() == "toastClose")
    close.click()
    assert toast.isHidden()
    fileutil.activity_toast(host, "Pulling 12 items", progress=40, on_cancel=lambda: None)
    assert toast.isHidden()
    assert fileutil.activity_progress(host, 60) is None and toast.isHidden()
    fileutil.activity_toast(host, "Pulled 12 items", level="ok")
    assert not toast.isHidden() and toast.text.text() == "Pulled 12 items"


def test_a_progress_waits_behind_a_fresh_warning(qapp, host, monkeypatch):
    from PySide6.QtTest import QTest

    from adbcentral.gui import fileutil

    monkeypatch.setattr(fileutil, "_WARNING_HOLD_S", 0.3)
    toast = fileutil.activity_toast(host, "disk almost full", level="warning")
    fileutil.activity_toast(host, "Pushing photo.jpg", progress=5)
    assert toast.message == "disk almost full"
    assert fileutil.activity_progress(host, 70) is toast   # kept for when it shows
    QTest.qWait(500)
    assert toast.message == "Pushing photo.jpg" and toast.bar.value() == 70


def test_a_shorter_message_after_a_longer_one_shrinks_the_toast(qapp, host, themed):
    """The text sits in a column of its own; that column's cached size used
    to keep the previous, longer message's width."""
    from adbcentral.gui import fileutil

    themed("dark")
    long_message = "Pushing IMG_20261205_181012_with_a_longer_name.jpg to /sdcard/DCIM/Camera"
    toast = fileutil.activity_toast(host, long_message, detail="2 of 5", progress=10,
                                    on_cancel=lambda: None)
    qapp.processEvents()
    wide = toast.width()
    toast.hide()
    toast = fileutil.activity_toast(host, "Wi-Fi on", level="ok")
    qapp.processEvents()
    label = toast.text
    assert toast.width() < wide
    assert label.width() <= label.fontMetrics().horizontalAdvance("Wi-Fi on") + 8
    assert toast.width() == fileutil._row_chrome(toast.layout(), toast.column) + label.width()


# --------------------------------------------------------------------------- #
# the error toast, and the stack
# --------------------------------------------------------------------------- #
def test_the_error_toast_is_the_same_card_washed_in_red(qapp, host, themed):
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QToolButton

    from adbcentral.gui import fileutil, theme

    for name in ("dark", "light"):
        themed(name)
        error = fileutil.error_toast(host, "adb: failed to install app.apk", action=lambda: None)
        qapp.processEvents()
        assert error.mark.property("level") == "error"
        assert [button.text() for button in _buttons(error)] == ["Show log", "Copy"]
        assert error.findChild(QToolButton, "toastClose").toolTip() == "Dismiss"
        c = theme.palette(name)
        card = theme._mix(c["raised"], c["danger"], 0.1)
        inside = error.grab().toImage().pixel(error.width() // 2, error.height() - 6)
        assert QColor(inside).name() == card, name
        for label in (error.title, error.text):
            colour = label.palette().color(label.foregroundRole()).name()
            assert colour == c["text"] and theme._contrast(colour, card) >= 4.5, name
        error.hide()


def test_every_toast_reads_well_in_every_theme():
    from adbcentral.gui import theme

    for name in theme.theme_names():
        c = theme.palette(name)
        for colour in ("text", "dim"):
            assert theme._contrast(c[colour], c["raised"]) >= 4.5, (name, colour)
        assert theme._contrast(c["text"], theme._mix(c["raised"], c["danger"], 0.1)) >= 4.5, name
        sheet = theme.stylesheet(name)
        for rule in ("QFrame#activityToast", "QFrame#notificationToast", "QFrame#errorToast",
                     'QToolButton#toastBadge[level="ok"]', "QProgressBar#toastProgress::chunk"):
            assert rule in sheet, (name, rule)


def test_copying_from_a_toast_confirms_in_the_windows_toast(qapp, host, themed):
    """Copy on the error toast hung a second activity toast on the error toast
    itself (a toast is a window of its own), over its text."""
    from PySide6.QtWidgets import QApplication

    from adbcentral.gui import fileutil

    themed("dark")
    error = fileutil.error_toast(host, "adb: device offline", action=lambda: None)
    _button(error, "Copy").click()
    qapp.processEvents()
    assert QApplication.clipboard().text() == "adb: device offline"
    assert getattr(error, "_nikshbridge_activity_toast", None) is None
    activity = host._nikshbridge_activity_toast
    assert activity.text.text() == "Copied 1 line" and activity.isVisible()
    assert not activity.geometry().intersects(error.geometry())


def test_cards_stack_without_overlapping_inside_the_work_area(qapp, host, themed, tmp_path):
    from adbcentral.gui import fileutil

    work = qapp.primaryScreen().availableGeometry()
    for name in ("dark", "light"):
        themed(name)
        error = fileutil.error_toast(host, "adb: device offline while pulling a file",
                                     action=lambda: None)
        fileutil.saved_toast(host, _saved_file(tmp_path), "log")
        fileutil.saved_toast(host, _saved_file(tmp_path, "bugreport.zip"), "bugreport")
        activity = fileutil.activity_toast(host, "Pulling IMG_20261205_181012.jpg",
                                           detail="to Downloads · 3 of 12", progress=67,
                                           on_cancel=lambda: None)
        qapp.processEvents()
        notes = [note for note in host._nikshbridge_toasts if note.isVisible()]
        shown = [error, activity] + notes
        assert len(notes) == 2
        for index, toast in enumerate(shown):
            assert work.contains(toast.geometry()), (name, toast.objectName())
            for other in shown[index + 1:]:
                assert not toast.geometry().intersects(other.geometry()), name
        assert notes[0].y() > notes[1].y() > activity.y()  # oldest lowest, activity on top
        for note in notes:
            note.close()
        error.hide()
        activity.hide()
        qapp.processEvents()


def test_the_error_card_sits_lowest_in_the_one_column_at_the_lower_right(qapp, host, themed, tmp_path):
    """(picture A, 18.12.) Errors were centred at the bottom; every card is now in one
    column at the lower right of the window, the error lowest, its right edge with theirs."""
    from adbcentral.gui import fileutil

    themed("dark")
    note = fileutil.saved_toast(host, _saved_file(tmp_path), "log")
    error = fileutil.error_toast(host, "adb: device offline while pulling a file", action=lambda: None)
    activity = fileutil.activity_toast(host, "Taking the picture…", detail="Display 0")
    qapp.processEvents()
    area, _work = fileutil._toast_area(host)
    right = area.left() + area.width()
    for toast in (note, error, activity):
        assert abs(toast.geometry().right() + 1 - (right - fileutil._TOAST_SIDE)) <= 1, toast.objectName()
    assert error.y() > note.y() > activity.y()  # the error lowest, the activity on top
    assert error.geometry().center().x() > area.center().x()
    note.close()
    error.hide()
    activity.hide()
    qapp.processEvents()


# ---- a batch's progress toast: its own work -------------------------------------
def test_a_dismissed_batch_stays_away_for_its_next_files(qapp, host, themed):
    """Closed during a 20-file pull, the toast came back with the next file
    (its message names the file)."""
    from adbcentral.gui import fileutil

    toast = fileutil.activity_toast(host, "Pulling a.txt", progress=5, key="batch-1")
    toast.cancel.parent()  # (built)
    toast.hide()
    toast.dismissed = "batch-1"  # what the × does while a progress shows
    fileutil.activity_toast(host, "Pulling b.txt", progress=10, key="batch-1")
    assert toast.isHidden()
    fileutil.activity_toast(host, "Pulled 20 files")  # the outcome shows again
    assert not toast.isHidden()


def test_another_batch_never_moves_this_bar_and_the_end_takes_it_away(qapp, host, themed):
    from adbcentral.gui import fileutil

    toast = fileutil.activity_toast(host, "Pushing clip.mp4", progress=10, key="batch-A")
    assert fileutil.activity_progress(host, 80, key="batch-B") is None  # not its toast
    assert toast.bar.value() == 10
    assert fileutil.activity_progress(host, 40, key="batch-A") is toast
    assert toast.bar.value() == 40
    fileutil.end_activity(host, "batch-B")  # another batch's end: this one stays
    assert not toast.isHidden()
    fileutil.end_activity(host, "batch-A")
    assert toast.isHidden()


def test_toasts_are_muted_where_the_window_says_so(qapp, host):
    from adbcentral.gui import fileutil

    assert fileutil.toasts_muted(host) is False
    host.toasts_muted = lambda: True
    assert fileutil.toasts_muted(host) is True

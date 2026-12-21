"""A card says all it has to say (a bench test, 21.12.: "toast popup are truncated for device controls in nikshbridge").

Four ways a card was cut: the device's screen, a native window, wiped the hole a card shows through every time it was placed again
(every half second while it shows); a message was cut after 8 lines, its detail after 3, an error after 14, a saved file's name
in the middle; on a narrow window a card wider than the window ran past its edge; and the screen's saved cards came from a second
stack of top-level windows that lay over the window's own. Made-up messages; no device."""
from __future__ import annotations

import time
import types

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QStatusBar, QVBoxLayout, QWidget

from nikshbridge.gui import toast

ZWSP = "​"


def pump(seconds=0.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()


def shown(label) -> str:
    return label.text().replace(ZWSP, "")


@pytest.fixture
def window(app, monkeypatch):
    monkeypatch.setattr(toast, "open_path", lambda path: None)
    monkeypatch.setattr(toast, "reveal_path", lambda path: None)
    win = QMainWindow()
    page = QWidget()
    lay = QVBoxLayout(page)
    lay.addWidget(QLineEdit())
    lay.addStretch(1)
    win.setCentralWidget(page)
    win.setStatusBar(QStatusBar())
    win._toasts = toast.ToastHost(win, show_log=lambda: None)
    win.resize(1000, 800)
    win.show()
    pump()
    yield win
    win._toasts.clear()
    toast.SCREENS.clear()
    win.hide()
    win.deleteLater()
    pump()


def _inside(window, card) -> bool:
    return QRect(QPoint(0, 0), window.size()).contains(card.geometry())


def test_a_long_message_and_its_detail_are_shown_whole(window):
    message = "Bluetooth on: " + " ".join(f"the device answered part {i} of its long reply" for i in range(20))
    detail = "\n".join(f"adb: line {i} of what the device said" for i in range(7))
    card = window._toasts.show(message + "\n" + detail, "warn")
    pump()
    assert shown(card.text) == message and "shortened" not in card.text.text()
    assert shown(card.detail) == detail and "shortened" not in card.detail.text()
    assert card.text.heightForWidth(card.text.width()) <= card.text.height() + 1
    assert _inside(window, card)


def test_an_error_of_thirty_lines_is_shown_whole(window):
    message = "\n".join(f"line {i}: the device refused it" for i in range(30))
    card = window._toasts.error(message)
    pump()
    assert shown(card.text) == message and "shortened" not in card.text.text()
    assert _inside(window, card)


def test_a_saved_files_long_name_is_wrapped_not_cut(window, tmp_path):
    name = "screenshot_" + "_".join(f"part{i}" for i in range(30)) + ".png"
    path = tmp_path / name
    path.write_bytes(b"x" * 10)
    card = window._toasts.saved(str(path), "screenshot")
    pump()
    assert shown(card.body) == name and "…" not in card.body.text()
    assert _inside(window, card)


def test_a_card_on_a_narrow_window_stays_inside_it(window):
    window.setMinimumSize(0, 0)
    window.centralWidget().setMinimumSize(0, 0)
    window.resize(240, 600)
    pump()
    card = window._toasts.activity("Wi-Fi on: the device took it " * 6)
    pump()
    assert window.width() <= 300, window.width()
    assert card.x() >= 0 and card.geometry().right() < window.width(), (card.geometry(), window.width())


def test_a_card_over_the_device_screen_keeps_its_hole_when_the_screen_is_placed_again(window):
    """The screen is placed again every half second while it shows (MirrorPanel._place_video_host): it set its mask to the part
    that shows, and the card's hole was gone."""
    from nikshbridge.adb.gui.mirror_panel import MirrorPanel
    container = QWidget(window.centralWidget())
    container.setGeometry(QRect(QPoint(0, 0), window.centralWidget().size()))
    container.show()
    host = QWidget(window)
    host.setAttribute(Qt.WA_NativeWindow, True)
    host.show()
    toast.make_room_on(host)
    panel = types.SimpleNamespace(
        _video_host=host, container=container, _child_hwnd=1, _view_timer=types.SimpleNamespace(start=lambda: None),
        _watch_parents=lambda: None, window=lambda: window, isVisible=lambda: True,
        shown_part=lambda: QRect(QPoint(0, 0), container.size()))
    host.place_mask = lambda: MirrorPanel._place_video_host(panel)
    MirrorPanel._place_video_host(panel)
    card = window._toasts.activity("Hotspot on: the device took it")
    pump()
    hole = QRect(host.mapFromGlobal(card.mapToGlobal(QPoint(0, 0))), card.size())
    assert host.mask().intersected(QRegion(hole)).isEmpty()      # (the card shows through)
    MirrorPanel._place_video_host(panel)                          # (half a second later: placed again)
    assert not host.mask().isEmpty() and host.mask().intersected(QRegion(hole)).isEmpty()
    window._toasts.dismiss(card)
    pump()
    MirrorPanel._place_video_host(panel)
    assert host.mask().isEmpty()                                   # (no card: the whole screen shows again)


def test_a_card_keeps_its_hole_when_the_screen_moves_under_it(window):
    """(The independent review of 1.3.0.) The holes were kept from the screen's place when the card came: the screen placed
    again somewhere else (the window maximised, the page laid out anew) cut the old hole, and the card lay under it."""
    from nikshbridge.adb.gui.mirror_panel import MirrorPanel
    container = QWidget(window.centralWidget())
    container.setGeometry(QRect(QPoint(0, 0), window.centralWidget().size()))
    container.show()
    host = QWidget(window)
    host.setAttribute(Qt.WA_NativeWindow, True)
    host.show()
    toast.make_room_on(host)
    panel = types.SimpleNamespace(
        _video_host=host, container=container, _child_hwnd=1, _view_timer=types.SimpleNamespace(start=lambda: None),
        _watch_parents=lambda: None, window=lambda: window, isVisible=lambda: True,
        shown_part=lambda: QRect(QPoint(0, 0), container.size()))
    host.place_mask = lambda: MirrorPanel._place_video_host(panel)
    MirrorPanel._place_video_host(panel)
    card = window._toasts.activity("Hotspot on: the device took it")
    pump()
    container.move(40, 30)                                         # (the page laid out anew: the screen goes with it)
    MirrorPanel._place_video_host(panel)
    hole = QRect(host.mapFromGlobal(card.mapToGlobal(QPoint(0, 0))), card.size())
    assert host.mask().intersected(QRegion(hole)).isEmpty(), (host.geometry(), card.geometry())


def test_the_screens_saved_card_is_one_of_the_windows_cards(window, tmp_path):
    """fileutil.saved_dialog (a screenshot, a recording) made a card of its own, a top-level window over the window's cards."""
    from nikshbridge.adb.gui import fileutil
    path = tmp_path / "shot.png"
    path.write_bytes(b"x")
    inner = QWidget(window.centralWidget())
    before = set(QApplication.topLevelWidgets())
    fileutil.saved_dialog(inner, str(path), "screenshot")
    pump()
    cards = window._toasts.toasts
    assert any(getattr(card, "path", None) == str(path) for card in cards), cards
    # (a card of its own is a new top-level tool window; Qt.Tool has the plain window's bit too, so the windows other tests
    #  left open counted - CI, 21.12.: only the type tells)
    assert not [w for w in QApplication.topLevelWidgets() if w not in before and w.isVisible() and w.windowType() == Qt.Tool]

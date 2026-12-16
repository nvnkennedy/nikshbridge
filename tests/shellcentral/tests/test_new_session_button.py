"""New session over the open session's Pages: always there, always at one spot."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QVBoxLayout, QWidget  # noqa: E402

from shellcentral.gui import theme  # noqa: E402


@pytest.fixture(params=["dark", "light", "inherit"])
def slot(qapp, request):
    from shellcentral.gui import NikShBridgeWidget
    left = qapp.styleSheet()                 # (a desktop window of an earlier test's)
    qapp.setStyleSheet("")
    host = QWidget()
    column = QVBoxLayout(host)
    column.setContentsMargins(0, 0, 0, 0)
    host.shell = NikShBridgeWidget(host, theme=request.param)
    host.look = request.param
    column.addWidget(host.shell)
    host.resize(1200, 700)
    host.show()
    QTest.qWait(100)
    yield host
    host.shell.shutdown(wait=5)
    host.deleteLater()
    qapp.setStyleSheet(left)


def box(win):
    button = win._new_button
    return button.mapTo(win._tab_row, QPoint(0, 0)), button.size()


def test_one_spot_whatever_is_open(slot):
    win = slot.shell.main_window
    seen = []
    for panel in (True, False):
        win.show_sessions(panel)
        for _ in range(2):
            QTest.qWait(80)
            assert win._new_button.isVisible()
            seen.append(box(win))
            slot.shell.open_local_terminal()
    assert len({(at.x(), at.y(), size.height()) for at, size in seen}) == 1
    # (as wide as the strip, which a host's larger font widens once it is there)
    assert len({size.width() for _at, size in seen[1:]}) == 1
    for page in [win.tabs.widget(i) for i in range(1, win.tabs.count())]:
        win._close_session_widget(page)
    QTest.qWait(80)
    before = box(win)
    win._close_session_widget(win.tabs.currentWidget())
    QTest.qWait(80)
    assert win.tabs.count() == 0 and box(win) == before
    slot.shell.open_local_terminal()
    QTest.qWait(80)
    page = win.tabs.currentWidget()
    right = win._new_button.mapTo(win, QPoint(win._new_button.width(), 0)).x()
    assert right <= page.term.mapTo(win, QPoint(0, 0)).x()        # over the strip, whole


def test_the_name_or_the_plus_never_cut(slot):
    win = slot.shell.main_window
    for _ in range(2):
        slot.shell.open_local_terminal()
    button, row, names = win._new_button, win._tab_row, set()
    for width in range(1200, slot.minimumSizeHint().width() - 1, -40):
        slot.resize(width, 500)
        QTest.qWait(40)
        assert button.isVisible() and button.width() >= 26, width
        shown = button.toolButtonStyle() != Qt.ToolButtonIconOnly
        names.add(shown)
        if shown:
            need = (button.fontMetrics().horizontalAdvance(button.text())
                    + button.iconSize().width() + 8)
            assert need <= button.width(), width
        assert row.rect().contains(button.mapTo(row, button.rect().bottomRight()))
        assert button.accessibleName() == "New session" and button.toolTip()
    assert False in names and (True in names or slot.look == "inherit")


def test_compact_has_the_plus(slot):
    win = slot.shell.main_window
    win.set_compact_layout(True, save=False)
    slot.shell.open_local_terminal()
    QTest.qWait(80)
    assert win._new_button.toolButtonStyle() == Qt.ToolButtonIconOnly
    win.set_compact_layout(False, save=False)
    QTest.qWait(80)
    assert win._tab_row.place.width() >= 124


def test_it_is_the_only_one_and_has_the_menu(slot):
    win = slot.shell.main_window
    buttons = win.findChildren(QAbstractButton, "newButton")      # (what hosts look for)
    assert buttons == [win._new_button] and buttons[0].menu() is win._new_menu


def test_a_host_can_lock_and_hide_it(slot):
    win = slot.shell.main_window
    slot.shell.open_local_terminal()
    QTest.qWait(80)
    button = win._new_button
    button.setEnabled(False)
    slot.resize(700, 500)
    slot.resize(1200, 700)
    QTest.qWait(80)
    assert not button.isEnabled()                                 # (no resize unlocks it)
    button.setEnabled(True)
    tabs = win.tabs.tabBar().mapTo(win, QPoint(0, 0)).x()
    slot.shell.set_chrome(ribbon=False)
    QTest.qWait(80)
    assert not button.isVisible()
    slot.resize(800, 600)
    QTest.qWait(80)
    assert not button.isVisible()
    assert win.tabs.tabBar().mapTo(win, QPoint(0, 0)).x() == tabs  # (the tabs stay)


def test_it_shows_on_its_ground(slot):
    win = slot.shell.main_window
    QTest.qWait(80)
    image = win._new_button.grab().toImage()
    ground = image.pixelColor(8, 4).name()
    marks = {image.pixelColor(x, y).name() for x in range(6, image.width() - 6)
             for y in range(6, image.height() - 6)}
    assert max(theme.contrast(mark, ground) for mark in marks) >= 3.0
    if slot.look != "inherit":
        assert ground == theme.THEMES[slot.look]["accent"]


def test_a_new_style_changes_nothing_while_it_is_applied(slot, monkeypatch):
    """QApplication.setStyleSheet goes through every widget: one that polishes another
    meanwhile can end the program."""
    row = slot.shell.main_window._tab_row
    slot.shell.open_local_terminal()
    QTest.qWait(80)
    fits = []
    was = row._fit_new
    monkeypatch.setattr(row, "_fit_new", lambda width: (fits.append(width), was(width)))
    row.setStyleSheet("QLabel { color: red }")
    assert fits == []
    QTest.qWait(80)
    assert fits and row._named in ("name", "plus")

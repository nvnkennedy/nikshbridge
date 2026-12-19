"""Texts that were cut off with Windows' own fonts, in a host program's window."""

from __future__ import annotations

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QWidget  # noqa: E402


def test_the_list_columns_follow_a_font_that_comes_later(qapp):
    """A list gets its window's font once it is in the window: the columns were
    measured before, and a date read "2026-1… 11:36"."""
    from shellcentral.gui.sftp_browser import ListTree
    sheet = qapp.styleSheet()
    qapp.setStyleSheet("")               # (an application's sheet would set the list's font)
    host = QWidget()
    font = host.font()
    font.setPointSizeF(font.pointSizeF() + 6)
    tree = ListTree()
    try:
        before = tree.columnWidth(2)
        host.setFont(font)
        tree.setParent(host)
        tree.resize(900, 300)
        host.show()
        qt_pump(50)
        needed = QFontMetrics(tree.font()).horizontalAdvance("2026-09-01 10:00")
        margin = 2 * (tree.style().pixelMetric(QStyle.PM_FocusFrameHMargin,
                                               QStyleOptionViewItem(), tree) + 1)
        assert tree.columnWidth(2) >= needed + margin and tree.columnWidth(2) > before
        tree.setColumnWidth(2, 400)                      # dragged wider by the user
        host.setFont(qapp.font())
        qt_pump(50)
        assert tree.columnWidth(2) == 400
    finally:
        host.deleteLater()
        qt_pump(10)
        qapp.setStyleSheet(sheet)


def test_the_quick_connect_hint_fits_its_field(qapp):
    from shellcentral.gui.main_window import MainWindow, WindowOptions
    window = MainWindow(None, WindowOptions(embedded=True))
    window.resize(1000, 490)
    window.show()
    try:
        qt_pump(50)
        field = window._tab_row.quick
        text = field.placeholderText()
        assert "user@host" in text and "COM" in text
        # the search icon and the clear button take their part of the field; a
        # character is 8 px at most in 10.5 pt Segoe UI (the offscreen platform
        # has no fonts to measure)
        assert len(text) * 8 <= field.width() - 2 * 30
        assert field.accessibleName() == "Quick connect"
    finally:
        window.shut_down()
        window.deleteLater()


def test_no_arrow_is_drawn_over_an_icon_buttons_icon(qapp):
    from shellcentral.gui import theme
    from shellcentral.gui.widgets import folders_button
    button, _actions = folders_button("Folders", "blue", [("Home", "house", "~")], print)
    button.setStyleSheet(theme.stylesheet("dark"))
    button.show()
    try:
        with_menu = button.grab().toImage()
        menu, _ = button.menu(), button.setMenu(None)
        without = button.grab().toImage()
        button.setMenu(menu)
        assert with_menu == without
    finally:
        button.deleteLater()

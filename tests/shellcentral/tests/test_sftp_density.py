"""The Files tab's density (1.0.1): no toolbar row above the panes and no rows
under the lists. Each pane has one header row — its folder shortcuts, its
title with the item count beside it, the path, Up, Refresh and the file
operations as icons — so the lists get the height (27 rows where 20 fitted
in a 1366 x 728 window). The line under a list shows only while it has
something to say. The ".." row goes up on one click (a double-click is still
one step; Ctrl or Shift with the click select as before)."""

from __future__ import annotations

import os
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")

from PySide6.QtCore import QRect, QSize, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

OPS = ["New folder", "New file", "Open", "Edit", "Copy", "Paste", "Rename", "Delete"]


def wait_until(predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


def same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


@pytest.fixture()
def browser(qapp, ssh, ssh_server, tmp_path):
    from shellcentral.gui.file_browser import FileBrowser
    root = ssh_server.root
    (root / "tmp").mkdir()
    (root / "deep" / "er" / "est").mkdir(parents=True)
    for i in range(60):
        (root / f"file_{i:02d}.log").write_text("x" * i)
    local = tmp_path / "pc"
    (local / "one" / "two").mkdir(parents=True)
    for i in range(60):
        (local / f"local_{i:02d}.txt").write_text("y")
    widget = FileBrowser(ssh)
    widget.resize(1600, 700)
    widget.show()
    assert widget.local.navigate(str(local))
    assert wait_until(lambda: not widget.busy and not widget.local._loading
                      and widget.remote.tree.topLevelItemCount() > 1)
    qt_pump(50)
    widget.local_dir = local
    yield widget
    widget.close_browser()
    widget.deleteLater()
    qt_pump(50)


def settle(browser):
    assert wait_until(lambda: not browser.busy and not browser.local._loading)
    qt_pump(30)


def _top(widget, ancestor):
    return widget.mapTo(ancestor, widget.rect().topLeft()).y()


# --------------------------------------------------------------------------- #
# one header row per pane
# --------------------------------------------------------------------------- #
def test_each_pane_has_one_header_row_with_its_buttons_as_icons(browser):
    for pane in (browser.local, browser.remote):
        assert list(pane.ops_buttons) == OPS
        for name, button in pane.ops_buttons.items():
            assert pane.head.isAncestorOf(button), name          # in the header row
            assert button.text() == "" and not button.icon().isNull()
            assert button.toolTip().startswith(name) and button.accessibleName() == name
            assert button.width() <= 26 and button.height() <= 26
        assert pane.head.isAncestorOf(pane.count) and pane.head.isAncestorOf(pane.folders)
        # one row: no taller than its tallest widget
        tallest = max(w.height() for w in pane.head.findChildren(QWidget)
                      if w.isVisible() and w.parentWidget() is pane.head)
        assert pane.head.height() <= tallest + 2
    assert browser.local.count.text() == "1 folder, 60 files"
    assert browser.remote.count.text() == "2 folders, 60 files"
    assert browser.local.count.x() > browser.local.title.x()      # beside the title


def test_no_toolbar_above_the_panes_and_nothing_under_the_lists(browser):
    assert not browser.findChildren(QWidget, "pageToolbar")
    assert not browser.findChildren(QWidget, "paneOps")
    for pane, view in ((browser.local, browser.local.view), (browser.remote, browser.remote.tree)):
        assert pane.status.isHidden()                             # nothing to say
        bottom = view.mapTo(pane, view.rect().bottomLeft()).y()
        assert bottom == pane.height() - 1                        # the list ends the pane
        assert _top(view, pane) <= pane.head.height() + 8         # and starts under its row
    # the lists start level with each other
    assert _top(browser.local.view, browser) == _top(browser.remote.tree, browser)
    # the shortcuts' hint is the ? button's tooltip; a click shows the line
    assert browser.hint.isHidden() and "Backspace Up" in browser.hint_btn.toolTip()
    assert browser.remote.head.isAncestorOf(browser.hint_btn)
    browser.hint_btn.click()
    assert browser.hint.isVisible()
    browser.hint_btn.click()
    assert browser.hint.isHidden()


def test_the_lists_rows_stay_compact(browser):
    for view in (browser.local.view, browser.remote.tree):
        height = view.visualItemRect(view.topLevelItem(1)).height()
        assert 0 < height <= 22


def test_a_message_shows_under_the_list_and_goes_with_the_next_action(browser):
    remote = browser.remote
    remote.hint("Select the remote files or folders to pull first.")
    assert remote.status.isVisible() and "pull first" in remote.status.text()
    assert remote.count.text() == "2 folders, 60 files"           # the count stays
    assert remote.navigate("/tmp")
    settle(browser)
    assert remote.status.isHidden()
    local = browser.local
    local._say("Open a local folder to download into first.")
    assert local.status.isVisible()
    local.refresh()
    settle(browser)
    assert local.status.isHidden()


def test_the_lists_get_the_height_the_rows_gave_up(browser):
    """The header row, the list and nothing else: at least 27 rows of a
    643 px high Files tab are list (20 before)."""
    browser.resize(1364, 643)
    settle(browser)
    tree = browser.remote.tree
    row = tree.visualItemRect(tree.topLevelItem(1)).height()
    chrome = browser.height() - tree.viewport().height()
    # margins, the header row, the column titles: little else
    head = browser.remote.head.height()
    titles = tree.header().height()
    assert chrome <= head + titles + 40, (chrome, head, titles)
    assert row <= 22 and tree.viewport().height() // row >= 25


def test_the_folder_shortcuts_are_a_menu_on_the_header_row(browser, monkeypatch):
    from PySide6.QtCore import QStandardPaths
    local, remote = browser.local, browser.remote
    assert [a.text() for a in local.folder_links] == ["Home", "Desktop", "Downloads"]
    assert [a.text() for a in browser.remote_links] == ["Home", "/", "/tmp"]
    assert local.folders.menu() is not None and remote.folders.menu() is not None
    target = browser.local_dir / "one"
    monkeypatch.setattr(QStandardPaths, "writableLocation",
                        staticmethod(lambda where: str(target)))
    local.folder_links[1].trigger()                               # Desktop
    assert wait_until(lambda: same(local.cwd, target))
    tmp = browser.remote_links[2]
    tmp.trigger()
    assert wait_until(lambda: not browser.busy and remote.cwd == "/tmp")
    assert remote.navigate("/")
    assert not tmp.isEnabled()                                    # locked while it lists
    assert wait_until(lambda: not browser.busy and tmp.isEnabled())


def test_a_narrow_pane_wraps_its_header_and_the_lists_stay_level(browser):
    browser.resize(760, 600)
    settle(browser)
    qt_pump(50)
    heads = (browser.local.head, browser.remote.head)
    assert all(h.height() > 30 for h in heads)                    # wrapped
    assert heads[0].height() == heads[1].height()
    assert _top(browser.local.view, browser) == _top(browser.remote.tree, browser)
    for pane in (browser.local, browser.remote):
        for button in pane.ops_buttons.values():
            assert pane.head.rect().contains(QRect(button.mapTo(pane.head, button.rect()
                                                                .topLeft()), button.size()))


# --------------------------------------------------------------------------- #
# the header row's layout
# --------------------------------------------------------------------------- #
def test_the_pane_row_keeps_groups_whole_and_splits_icons_evenly(qapp):
    from shellcentral.gui.widgets import PaneRow
    holder = QWidget()
    row = PaneRow(holder)
    title = QPushButton("Title")
    path = QWidget()
    path.sizeHint = lambda: QSize(300, 24)
    icons = []
    for _i in range(8):
        b = QPushButton()
        b.setFixedSize(24, 24)
        icons.append(b)
    row.add(title, 0)
    row.add(path, 1, "path")
    for b in icons:
        row.add(b, 2, "icon")
    try:
        wide = 2000
        assert row.heightForWidth(wide) == max(title.sizeHint().height(), 24)
        holder.resize(wide, row.heightForWidth(wide))
        row.setGeometry(QRect(0, 0, wide, row.heightForWidth(wide)))
        assert path.width() > row.PATH_MIN                         # it takes the spare width
        assert len({b.y() for b in icons}) == 1                    # one row
        # 8 icons of 24 px with 2 px between: 4 fit in 102 px, so 4 and 4 —
        # never 7 and 1
        narrow = 4 * 24 + 3 * row.ICON_GAP + 6
        holder.resize(narrow, row.heightForWidth(narrow))
        row.setGeometry(QRect(0, 0, narrow, row.heightForWidth(narrow)))
        lines = {}
        for b in icons:
            lines.setdefault(b.y(), []).append(b)
        assert sorted(len(v) for v in lines.values()) == [4, 4]
        assert path.width() <= narrow and path.y() < icons[0].y()
    finally:
        holder.deleteLater()


# --------------------------------------------------------------------------- #
# one click on ".."
# --------------------------------------------------------------------------- #
def _row_center(tree, index):
    return tree.visualItemRect(tree.topLevelItem(index)).center()


@pytest.fixture()
def long_double_click(qapp):
    """A double-click interval long enough for a listing to come in within it."""
    hints = QApplication.styleHints()
    before = hints.mouseDoubleClickInterval()
    hints.setMouseDoubleClickInterval(4000)
    yield
    hints.setMouseDoubleClickInterval(before)


def test_one_click_on_the_parent_row_goes_up(browser):
    remote = browser.remote
    assert remote.navigate("/deep/er/est")
    settle(browser)
    tree = remote.tree
    assert tree.topLevelItem(0).text(0) == ".."
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, _row_center(tree, 0))
    assert wait_until(lambda: not browser.busy and remote.cwd == "/deep/er")
    local = browser.local
    assert local.navigate(str(browser.local_dir / "one" / "two"), checked=True)
    settle(browser)
    view = local.view
    assert view.topLevelItem(0).text(0) == ".."
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, _row_center(view, 0))
    assert wait_until(lambda: same(local.cwd, browser.local_dir / "one"))


def test_a_double_click_on_it_is_one_step_up(browser, long_double_click):
    remote = browser.remote
    assert remote.navigate("/deep/er/est")
    settle(browser)
    tree = remote.tree
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, _row_center(tree, 0))
    settle(browser)                                   # the new folder is listed...
    assert remote.cwd == "/deep/er"
    # ...and the double-click's second click and its activation land on its ".."
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, _row_center(tree, 0))
    tree.itemActivated.emit(tree.topLevelItem(0), 0)
    settle(browser)
    assert remote.cwd == "/deep/er"
    local = browser.local
    assert local.navigate(str(browser.local_dir / "one" / "two"), checked=True)
    settle(browser)
    view = local.view
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, _row_center(view, 0))
    settle(browser)
    view.itemActivated.emit(view.topLevelItem(0), 0)
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, _row_center(view, 0))
    settle(browser)
    assert same(local.cwd, browser.local_dir / "one")


def test_ctrl_or_shift_with_the_click_selects_as_before(browser):
    remote = browser.remote
    assert remote.navigate("/deep/er")
    settle(browser)
    tree = remote.tree
    for keys in (Qt.ControlModifier, Qt.ShiftModifier):
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, keys, _row_center(tree, 0))
        qt_pump(50)
        assert not browser.busy and remote.cwd == "/deep/er"
    # a click on another row only selects it
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, _row_center(tree, 1))
    qt_pump(50)
    assert remote.cwd == "/deep/er" and [e.name for e in remote._selection()] == ["est"]


def test_enter_on_the_parent_row_still_goes_up(browser):
    remote = browser.remote
    assert remote.navigate("/deep/er")
    settle(browser)
    tree = remote.tree
    tree.setFocus()
    tree.setCurrentItem(tree.topLevelItem(0))
    QTest.keyClick(tree, Qt.Key_Return)
    assert wait_until(lambda: not browser.busy and remote.cwd == "/deep")

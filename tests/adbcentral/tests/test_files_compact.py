"""The Files page gives its two lists the room (1.0.x): rows of 22 px, no
page toolbar and no row under the lists.

Each pane has one header row: its folders menu (a bookmark), its title and
count, the drive and path with Up and Refresh, and its file buttons as
icons, Delete last; New tab and the hints button end the device pane's row.
Narrower, the path field gives up its width first, then whole groups go onto
more rows; nothing is cut off and no row is left holding a lone icon.

Headless (Qt offscreen); no device, adb or network is used."""
from __future__ import annotations

import math
import os

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton, QComboBox, QLineEdit, QPushButton, QToolButton, QWidget,
)

from adbcentral.gui import file_browser as fb  # noqa: E402

ROWS = [("Android", 3452, "<DIR>", "Folder", "2025-01-01 10:00", "drwxrwx--x", "u0_a1", True),
        ("DCIM", 3452, "<DIR>", "Folder", "2025-01-01 10:00", "drwxrwx--x", "u0_a1", True)] + [
    (f"file{i:02d}.txt", 1000 + i, fb._human_size(1000 + i), "Text", "2025-01-01 10:00",
     "-rw-rw----", "u0_a1", False) for i in range(40)]

PC_ROW = ["PC folders", "This PC", "count", "drive", "path", "Up", "Refresh", "New folder",
          "New file", "Open", "Edit", "Copy", "Paste", "Rename", "Delete"]
DEVICE_ROW = ["Device folders", "Device", "count", "path", "Up", "Refresh", "New folder",
              "New file", "Open", "Edit", "Copy", "Paste", "Rename", "Delete", "New tab",
              "Shortcuts and drag hints"]


def _settle(qapp):
    for _ in range(10):
        qapp.processEvents()


@pytest.fixture
def make(qapp, monkeypatch, tmp_path):
    """``make(width, height, new_tab=False)``: a shown Files page (New tab
    shows where something listens for it, as a device tab does)."""
    monkeypatch.setattr(fb.FileBrowser, "refresh_local", lambda self: None)
    monkeypatch.setattr(fb.FileBrowser, "refresh_remote", lambda self: None)
    pages = []

    def build(width=1468, height=709, new_tab=False):
        page = fb.FileBrowser(None, local_start=str(tmp_path))
        if new_tab:
            page.new_tab_requested.connect(lambda *_a: None)
        page.setAttribute(Qt.WA_DontShowOnScreen, True)
        page.resize(width, height)
        page.show()
        _settle(qapp)
        pages.append(page)
        return page

    yield build
    for page in pages:
        page.hide()
        page.close_panel()
        page.deleteLater()
    qapp.processEvents()


def _head(page, side):
    return (page.local_path if side == "pc" else page.remote_path).parentWidget()


def _shown(head):
    """The header row's visible widgets, in the row's order."""
    layout = head.layout()
    items = (layout.itemAt(i) for i in range(layout.count()))
    return [item.widget() for item in items if not item.isEmpty()]


def _name(widget):
    if isinstance(widget, fb._PaneCount):
        return "count"
    if isinstance(widget, QComboBox):
        return "drive"
    if isinstance(widget, QLineEdit):
        return "path"
    return widget.text() or widget.accessibleName()


def _rows(head):
    """The header's widgets row by row (by their vertical centre), each row
    left to right."""
    rows = []
    for widget in sorted(_shown(head), key=lambda w: w.geometry().center().y()):
        middle = widget.geometry().center().y()
        if rows and middle - rows[-1][0] <= 3:
            rows[-1][1].append(widget)
        else:
            rows.append((middle, [widget]))
    return [sorted(row, key=lambda w: w.x()) for _middle, row in rows]


def _is_icon(widget):
    return isinstance(widget, QAbstractButton) and not widget.text() \
        and widget.objectName() != "paneTitle"


def _assert_nothing_cut_or_alone(head):
    widgets = _shown(head)
    for widget in widgets:
        box = widget.geometry()
        assert box.left() >= 0 and box.top() >= 0, _name(widget)
        assert box.right() < head.width() and box.bottom() < head.height(), _name(widget)
        if widget.minimumWidth() == widget.maximumWidth():  # an icon: its own size
            assert widget.width() == widget.minimumWidth(), _name(widget)
        elif not isinstance(widget, fb._PaneCount):  # the count may end in "…"
            assert widget.width() >= min(widget.sizeHint().width(), fb._PaneRow.PATH_MIN), \
                _name(widget)
    for i, one in enumerate(widgets):
        for other in widgets[i + 1:]:
            assert not one.geometry().intersects(other.geometry()), (_name(one), _name(other))
    for row in _rows(head):
        assert not (len(row) == 1 and _is_icon(row[0])), [_name(w) for w in row]


# --------------------------------------------------------------------------- #
# the rows of the lists
# --------------------------------------------------------------------------- #
def test_rows_are_22_px_in_both_lists_also_after_a_sort_a_refresh_and_a_new_style(make, qapp):
    """Qt 6 keeps a row at least the header's minimum section size (24 px with
    the app's style), so setting the default alone left 24 or 26 px rows."""
    page = make()
    for table in (page.local_table, page.remote_table):
        assert table.verticalHeader().minimumSectionSize() < fb.FileBrowser.ROW_HEIGHT == 22
        page._populate(table, ROWS, parent_row=True)
        assert {table.rowHeight(r) for r in range(table.rowCount())} == {22}
        table.sortByColumn(1, Qt.DescendingOrder)
        assert {table.rowHeight(r) for r in range(table.rowCount())} == {22}
        page._set_loading(table)  # a refresh: the Loading row, then the listing
        assert table.rowHeight(0) == 22
        page._populate(table, ROWS, parent_row=True)
        table.setStyleSheet("QTableWidget::item { padding: 4px 6px; }")  # a theme switch
        _settle(qapp)
        try:
            assert {table.rowHeight(r) for r in range(table.rowCount())} == {22}
        finally:
            table.setStyleSheet("")


def test_rows_stay_22_px_where_the_style_asks_for_taller_rows(make, qapp):
    """The app's style gives the header a 24 px minimum (here: a bigger font
    gives it 25): unless that minimum is lowered first, Qt 6 makes every row
    that tall whatever the default size says."""
    font = qapp.font()
    big = QFont(font)
    big.setPointSize(16)
    qapp.setFont(big)
    try:
        page = make()
        for table in (page.local_table, page.remote_table):
            page._populate(table, ROWS, parent_row=True)
            assert {table.rowHeight(r) for r in range(table.rowCount())} == {22}
    finally:
        qapp.setFont(font)


def test_no_page_toolbar_and_no_row_under_the_lists(make):
    page = make()
    assert page.findChildren(QWidget, "pageToolbar") == []
    for side, table in (("pc", page.local_table), ("device", page.remote_table)):
        head, pane = _head(page, side), table.parentWidget()
        assert head.parentWidget() is pane and head.geometry().top() == 0
        assert head.mapTo(page, QPoint(0, 0)).y() <= 8  # only the page's margin above it
        # the list starts right under the header row and ends at the pane's foot
        assert 0 <= table.geometry().top() - head.geometry().bottom() - 1 <= 8
        assert table.geometry().bottom() == pane.height() - 1
        # the count and every file button are in the header row now
        status = page.local_status if side == "pc" else page.remote_status
        assert status.parentWidget() is head
        names = [_name(w) for w in _shown(head)]
        assert {"New folder", "Open", "Rename", "Delete"} <= set(names)
    assert page.local_table.mapTo(page, QPoint(0, 0)).y() == \
        page.remote_table.mapTo(page, QPoint(0, 0)).y()


# --------------------------------------------------------------------------- #
# the header rows
# --------------------------------------------------------------------------- #
def test_the_folder_shortcuts_are_a_menu_at_the_start_of_each_path_row(make, monkeypatch):
    jumps = []
    monkeypatch.setattr(fb.FileBrowser, "_jump_local", lambda self, p: jumps.append(("pc", p)))
    monkeypatch.setattr(fb.FileBrowser, "_jump_remote", lambda self, p: jumps.append(("dev", p)))
    page = make()
    pc, device = page.btn_pc_folders, page.btn_device_folders
    assert [a.text() for a in pc.menu().actions()] == ["Home", "Desktop", "Downloads"]
    assert [a.text() for a in device.menu().actions()] == ["/sdcard", "/data/local/tmp", "/"]
    for button, side, name in ((pc, "pc", "PC folders"), (device, "device", "Device folders")):
        assert button.accessibleName() == name and button.toolTip().startswith(name)
        assert button.popupMode() == QToolButton.InstantPopup and not button.icon().isNull()
        assert all(not action.icon().isNull() for action in button.menu().actions())
        head = _head(page, side)
        assert _shown(head)[0] is button and button.x() == 0
        assert button in _rows(head)[0]
        for action in button.menu().actions():
            action.trigger()
    assert jumps == [("pc", os.path.expanduser("~")), ("pc", fb.desktop_dir()),
                     ("pc", fb.download_dir()), ("dev", "/sdcard"),
                     ("dev", "/data/local/tmp"), ("dev", "/")]


def test_each_pane_has_one_row_at_full_width_with_its_buttons_as_icons(make):
    page = make(new_tab=True)
    for side, expected in (("pc", PC_ROW), ("device", DEVICE_ROW)):
        head = _head(page, side)
        rows = _rows(head)
        assert len(rows) == 1, [[_name(w) for w in row] for row in rows]
        assert [_name(w) for w in rows[0]] == [_name(w) for w in _shown(head)] == expected
        path = page.local_path if side == "pc" else page.remote_path
        assert path.width() > fb._PaneRow.PATH_MIN  # the spare width is the path's
        last = rows[0][-1]
        assert abs(last.geometry().right() - (head.width() - 1)) <= 1  # the row is filled
        buttons = [w for w in rows[0] if isinstance(w, QAbstractButton)
                   and w.objectName() != "paneTitle"]
        for button in buttons:  # icons named by their accessible name and tooltip
            assert button.text() == "" and not button.icon().isNull(), _name(button)
            assert button.toolTip().startswith(_name(button)) or button.toolTip(), _name(button)
            assert button.focusPolicy() == Qt.TabFocus, _name(button)
        tips = {_name(b): b.toolTip() for b in buttons}
        assert tips["Up"] == "Up: Parent folder (Backspace)" and "(F5)" in tips["Refresh"]
        assert tips["Open"].startswith("Open in the app this PC has for it (Enter)")
        assert tips["Edit"] == "Edit as text in NikShBridge's editor (F4)"
        assert tips["New folder"] == "New folder" and tips["Delete"] == "Delete"
        delete = [b for b in buttons if _name(b) == "Delete"][0]
        assert delete.property("role") == "danger"
    assert "(Ctrl+Shift+T)" in page.btn_new_tab.toolTip()
    assert page._hint_button.isCheckable()


def test_each_icon_does_what_its_button_did(make, monkeypatch):
    called = []
    slots = ("_local_mkdir", "_local_newfile", "_local_open", "_local_edit", "_local_copy",
             "_local_paste", "_local_rename", "_local_delete", "_up_local",
             "_remote_mkdir", "_remote_newfile", "_remote_open", "_remote_edit", "_remote_copy",
             "_remote_paste", "_remote_rename", "_remote_delete", "_up_remote",
             "_request_new_tab")
    for slot in slots:
        monkeypatch.setattr(fb.FileBrowser, slot,
                            lambda self, *_a, _slot=slot: called.append(_slot))
    page = make(new_tab=True)
    for side in ("pc", "device"):
        for widget in _shown(_head(page, side)):
            if isinstance(widget, QPushButton) and _name(widget) != "Refresh":
                widget.click()
    ops = ["mkdir", "newfile", "open", "edit", "copy", "paste", "rename", "delete"]
    assert called == ["_up_local"] + [f"_local_{op}" for op in ops] + \
        ["_up_remote"] + [f"_remote_{op}" for op in ops] + ["_request_new_tab"]
    page._hint_button.click()  # the hints line under the panes, as before
    assert page.hint.isVisibleTo(page)


def test_the_count_shows_what_is_selected_when_it_is_short_of_width(qapp):
    """Beside the title the count may get less width than it asks for (after
    the path field): what is selected is what it shows then."""
    label = fb._PaneCount()
    text = "12 folders, 120 files   ·   2 selected (1.4 MB)"
    label.setText(text)
    assert label.text() == text and label.toolTip() == text
    assert label.minimumSizeHint().width() <= fb._PaneCount.MIN_WIDTH
    metrics = label.fontMetrics()
    label.resize(metrics.horizontalAdvance(text) + 4, 20)
    assert label.shown_text() == text
    label.resize(metrics.horizontalAdvance("2 selected (1.4 MB)") + 2, 20)
    assert label.shown_text() == "2 selected (1.4 MB)"
    label.resize(metrics.horizontalAdvance("2 selected") + 2, 20)
    assert label.shown_text().endswith("…") and label.shown_text() != text
    label.grab()  # draws without a complaint


# --------------------------------------------------------------------------- #
# narrower
# --------------------------------------------------------------------------- #
def test_the_path_field_gives_way_first_then_whole_groups_wrap(make, qapp):
    page = make(width=2000)
    page._populate(page.local_table, ROWS, parent_row=True)
    head, path, count = _head(page, "pc"), page.local_path, page.local_status
    widths, last_one_row = [], None
    for width in range(2000, 640, -8):
        page.resize(width, 709)
        _settle(qapp)
        rows = _rows(head)
        if len(rows) > 1:
            break
        widths.append(path.width())
        last_one_row = width
        assert path.width() >= fb._PaneRow.PATH_MIN
        if path.width() > fb._PaneRow.PATH_MIN:  # the count keeps all of its text
            assert count.shown_text() == count.text()
    assert last_one_row is not None and width < last_one_row
    assert widths == sorted(widths, reverse=True) and widths[0] > widths[-1]
    assert widths[-1] <= fb._PaneRow.PATH_MIN + 8  # all but used up before the row wrapped
    # it wrapped between groups: the file buttons went to a row of their own
    names = [[_name(w) for w in row] for row in _rows(head)]
    assert names[-1] == PC_ROW[PC_ROW.index("New folder"):], names
    assert sum(names, []) == PC_ROW

    # a selection makes the count longer, never the header taller
    page.resize(last_one_row, 709)
    _settle(qapp)
    height = head.height()
    table = page.local_table
    table.selectionModel().select(
        QItemSelection(table.model().index(1, 0), table.model().index(table.rowCount() - 1, 5)),
        QItemSelectionModel.ClearAndSelect)
    _settle(qapp)
    assert "selected" in count.text()
    assert head.height() == height and len(_rows(head)) == 1
    assert path.width() >= fb._PaneRow.PATH_MIN


@pytest.mark.parametrize("sizes", [None, [230, 104, 340]])
def test_half_width_cuts_nothing_off_and_leaves_no_icon_alone(make, qapp, sizes):
    """A split view gives the page about 720 px; a pane dragged narrower too."""
    page = make(width=720, new_tab=True)
    if sizes:
        page.local_table.parentWidget().parentWidget().setSizes(sizes)
        _settle(qapp)
    for side in ("pc", "device"):
        head = _head(page, side)
        assert len(_rows(head)) > 1  # wrapped, and
        _assert_nothing_cut_or_alone(head)
        assert sum(([_name(w) for w in row] for row in _rows(head)), []) == \
            (PC_ROW if side == "pc" else DEVICE_ROW)
    # the panes stay level
    left, right = page.local_table, page.remote_table
    assert left.mapTo(page, QPoint(0, 0)).y() == right.mapTo(page, QPoint(0, 0)).y()
    assert left.height() == right.height()


def test_names_keep_their_room_on_a_narrow_pane_and_stretch_on_a_wide_one(make, qapp):
    """At half width a stretched Name column got the header's 48 px: the
    names were cut down to their icons."""
    page = make(width=720)
    for table in (page.local_table, page.remote_table):
        header = table.horizontalHeader()
        assert header.sectionSize(0) >= table.NAME_MIN
        assert table.horizontalScrollBar().maximum() > 0  # the rest a sideways scroll away
    page.resize(2000, 709)
    _settle(qapp)
    for table in (page.local_table, page.remote_table):
        header = table.horizontalHeader()
        shown = sum(header.sectionSize(c) for c in range(header.count())
                    if not header.isSectionHidden(c))
        assert header.sectionSize(0) > table.NAME_MIN and shown == table.viewport().width()


def test_a_group_too_wide_for_a_row_is_split_evenly(qapp):
    holder = QWidget()
    row = fb._PaneRow(holder)
    side = fb.FileBrowser.ICON_BUTTON
    for i in range(8):
        button = QPushButton()
        button.setFixedSize(side, side)
        row.add(button, 2, "icon")
    holder.show()
    try:
        step = side + fb._PaneRow.ICON_GAP
        for width in range(side, 8 * step + 8):
            holder.resize(width, row.heightForWidth(width))
            row.setGeometry(holder.rect())
            lines = {}
            for i in range(row.count()):
                box = row.itemAt(i).geometry()
                lines.setdefault(box.y(), []).append(box)
                assert box.right() < max(width, side), width
            per_row = max(1, (width + fb._PaneRow.ICON_GAP) // step)
            counts = [len(line) for _y, line in sorted(lines.items())]
            assert len(counts) == math.ceil(8 / per_row), (width, counts)  # the fewest rows
            assert max(counts) - min(counts) <= 1, (width, counts)  # and even
            if per_row > 1:
                assert min(counts) > 1, (width, counts)  # never one icon alone
    finally:
        holder.close()

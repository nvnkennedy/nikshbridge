"""A page's row of buttons that does not fit its pane (a split view's): the
buttons' labels go first (the icon stays, the label goes into its tooltip and
comes back when there is room); only if the icons do not fit either do whole
groups wrap, into lines as even as they can be, never one icon alone on a
line. Before, the row was cut off at its right end, its status squeezed."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QObject, QThread, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QToolButton, QWidget  # noqa: E402

from shellcentral.gui import glyphs, page_bar  # noqa: E402
from shellcentral.gui.flowlayout import ToolbarFlowLayout  # noqa: E402

TIPS = {"Paste": "Paste the clipboard into the terminal",
        "Save output": "Save all of this terminal's output…"}
GROUPS = (("Paste", "Clear"), ("Copy", "Find"), ("Reconnect", "Follow", "Save output"))


def _settle(qapp):
    for _ in range(3):
        qapp.processEvents()


def _fit(row, width, qapp):
    """Lay *row* out *width* wide; its lines of shown widgets, top to bottom."""
    row.resize(width, row.heightForWidth(width))
    row.layout().setGeometry(row.rect())
    _settle(qapp)
    row.resize(width, row.heightForWidth(width))
    row.layout().setGeometry(row.rect())
    placed = sorted((w for w in row.findChildren(QWidget)
                     if w.parent() is row and w.isVisible() and w.geometry().left() >= 0),
                    key=lambda w: w.geometry().center().y())
    lines = []
    for widget in placed:                    # (a line's widgets share its middle)
        middle = widget.geometry().center().y()
        if lines and middle - lines[-1][0].geometry().center().y() <= 8:
            lines[-1].append(widget)
        else:
            lines.append([widget])
    return [sorted(line, key=lambda w: w.geometry().left()) for line in lines]


def _names(line):
    """The buttons' labels (and "|" for a separator, "status" for the status)."""
    out = []
    for widget in line:
        if widget.objectName() == "rowSep":
            out.append("|")
        elif widget.objectName() == "pageStatus":
            out.append("status")
        elif isinstance(widget, QPushButton):
            out.append(widget.property("label") or widget.text())
        else:
            out.append(widget.text())
    return out


@pytest.fixture
def row(qapp):
    """A page row as the terminal pages make theirs: groups of buttons with a
    line between them, the page's status at the right end."""
    widget, layout = page_bar.page_row()
    widget.buttons = {}
    for group in GROUPS:
        if widget.buttons:
            layout.addWidget(page_bar.row_separator())
        for name in group:
            button = page_bar.row_button(name, "refresh", "green", TIPS.get(name))
            layout.addWidget(button)
            widget.buttons[name] = button
    layout.addStretch(1)
    widget.status = QLabel("user@box:22  ·  connected")
    widget.status.setObjectName("pageStatus")
    layout.addWidget(widget.status)
    widget.ensurePolished()                  # (sized as the stylesheet draws them)
    # its width with every label, and with every icon alone (measured before
    # the layout has touched a label)
    m = layout.contentsMargins()
    items = [layout.itemAt(i) for i in range(layout.count())]
    gaps = 5 * (len(items) - 1) + m.left() + m.right()
    widget.full = sum(item.sizeHint().width() for item in items) + gaps
    widget.alone = {}
    for item in items:
        button = item.widget()
        if isinstance(button, QPushButton):
            button.setText("")
            widget.alone[button.property("label")] = item.sizeHint().width()
            button.setText(button.property("label"))
    labelled = sum(b.sizeHint().width() for b in widget.buttons.values())
    widget.icons = widget.full - labelled + sum(widget.alone.values())
    widget.show()
    _fit(widget, widget.full + 10, qapp)       # (every label shown to begin with)
    yield widget
    widget.close()
    widget.deleteLater()


def test_a_page_row_is_a_row_that_fits_its_pane(qapp):
    _row, layout = page_bar.page_row()
    assert isinstance(layout, ToolbarFlowLayout)
    _row.deleteLater()


def test_a_row_that_fits_keeps_every_label(row, qapp):
    lines = _fit(row, row.full + 10, qapp)
    assert len(lines) == 1 and row.layout().labels_shown()
    assert [b.text() for b in row.buttons.values()] == [n for g in GROUPS for n in g]
    assert row.height() == page_bar.ROW_HEIGHT


def test_labels_go_before_anything_wraps(row, qapp):
    assert row.icons + 4 < row.full
    lines = _fit(row, row.icons + 4, qapp)
    assert len(lines) == 1 and not row.layout().labels_shown()
    assert all(b.text() == "" and not b.icon().isNull() for b in row.buttons.values())
    assert row.height() == page_bar.ROW_HEIGHT                 # still one line


def test_a_button_showing_its_icon_alone_is_named_by_its_tooltip(row, qapp):
    _fit(row, row.icons + 4, qapp)
    assert row.buttons["Clear"].toolTip() == "Clear"           # its label
    # its own tooltip says what it does; the label goes in front of it
    assert row.buttons["Save output"].toolTip() == "Save output: " + TIPS["Save output"]
    assert row.buttons["Paste"].toolTip() == TIPS["Paste"]     # names it already
    assert row.buttons["Save output"].accessibleName() == "Save output"


def test_labels_and_tooltips_come_back_when_there_is_room(row, qapp):
    _fit(row, row.icons + 4, qapp)
    assert row.buttons["Save output"].text() == ""
    lines = _fit(row, row.full + 10, qapp)
    assert len(lines) == 1 and row.buttons["Save output"].text() == "Save output"
    assert row.buttons["Save output"].toolTip() == TIPS["Save output"]
    assert row.buttons["Clear"].toolTip() == "Clear"
    assert row.buttons["Save output"].accessibleName() == ""


def test_whole_groups_wrap_and_the_status_stays_readable_at_the_right(row, qapp):
    status = row.status.sizeHint().width()
    width = max(status, sum(row.alone[n] for n in GROUPS[2]) + 10) + 18
    assert width < row.icons
    lines = _fit(row, width, qapp)
    assert len(lines) >= 2 and row.height() > page_bar.ROW_HEIGHT
    named = [_names(line) for line in lines]
    for group in GROUPS:                                      # a group stays together
        assert any(all(n in line for n in group) for line in named), named
    for line in named:                                        # never one icon alone
        assert line == ["status"] or len([n for n in line if n not in "|"]) >= 2, named
    # a separator only between two groups on one line
    for line in named:
        assert line[0] != "|" and line[-1] != "|"
    geometry = row.status.geometry()
    assert geometry.width() == status                         # not squeezed, not cut
    assert geometry.right() == row.width() - 8 - 1            # at the right end
    for widget in (w for line in lines for w in line):
        assert widget.geometry().right() < row.width()        # nothing cut off


def _bare_row(qapp, groups, width_of=40):
    """A row of icon buttons *width_of* px wide, a line between the groups."""
    widget, layout = page_bar.page_row()
    widget.named = {}
    for number, group in enumerate(groups):
        if number:
            layout.addWidget(page_bar.row_separator())
        for name in group:
            button = QPushButton()
            button.setIcon(glyphs.icon("refresh", "green"))
            button.setFixedWidth(width_of)
            button.setProperty("label", name)
            layout.addWidget(button)
            widget.named[name] = button
    widget.show()
    _settle(qapp)
    return widget


def _width_for(count, groups, width_of=40):
    """A row width that fits *count* icons in *groups* groups, not one more."""
    return 16 + count * width_of + (count - 1) * 5 + (groups - 1) * 6 + 3


def test_never_one_icon_alone_on_a_line(qapp):
    """Five single-icon groups, room for four: not four and one."""
    row = _bare_row(qapp, [("a",), ("b",), ("c",), ("d",), ("e",)])
    try:
        lines = [[n for n in _names(line) if n != "|"]
                 for line in _fit(row, _width_for(4, 4), qapp)]
        assert len(lines) == 2 and all(len(line) >= 2 for line in lines), lines
    finally:
        row.deleteLater()


def test_groups_wrap_into_lines_as_even_as_they_can_be(qapp):
    """Four groups of two, room for three groups: two and two, not three and one."""
    row = _bare_row(qapp, [("a", "b"), ("c", "d"), ("e", "f"), ("g", "h")])
    try:
        lines = [_names(line) for line in _fit(row, _width_for(6, 3), qapp)]
        assert lines == [["a", "b", "|", "c", "d"], ["e", "f", "|", "g", "h"]]
    finally:
        row.deleteLater()


def test_whole_groups_wrap_even_where_cutting_one_would_save_a_line(qapp):
    """Four groups of three, room for four icons: a group a line, not three
    lines with groups cut across them."""
    row = _bare_row(qapp, [("a", "b", "c"), ("d", "e", "f"), ("g", "h", "i"), ("j", "k", "l")])
    try:
        lines = [_names(line) for line in _fit(row, _width_for(4, 2), qapp)]
        assert lines == [["a", "b", "c"], ["d", "e", "f"], ["g", "h", "i"], ["j", "k", "l"]]
    finally:
        row.deleteLater()


def test_a_group_is_cut_rather_than_leave_one_icon_alone(qapp):
    row = _bare_row(qapp, [("a", "b", "c", "d"), ("e",)])
    try:
        lines = [[n for n in _names(line) if n != "|"]
                 for line in _fit(row, _width_for(4, 1), qapp)]
        assert lines == [["a", "b", "c"], ["d", "e"]]
    finally:
        row.deleteLater()


def test_a_label_stays_with_what_it_labels(qapp):
    """"Quick" and its commands, wider than the line: cut after a command,
    never between "Quick" and the first one."""
    widget, layout = page_bar.page_row()
    try:
        label = page_bar.row_label("Quick")
        label.setFixedWidth(100)
        layout.addWidget(label)
        for name in ("q1", "q2", "q3"):
            button = page_bar.quick_button(name, name)
            button.setFixedWidth(30)
            layout.addWidget(button)
        widget.show()
        _settle(qapp)
        lines = [_names(line) for line in _fit(widget, 16 + 140, qapp)]
        assert lines == [["Quick", "q1"], ["q2", "q3"]]
    finally:
        widget.deleteLater()


def test_a_button_relabelled_while_it_shows_its_icon_keeps_its_new_label(row, qapp):
    """Start becomes Stop while the row shows icons alone: the old label came
    back when there was room again."""
    button = row.buttons["Clear"]
    button.setToolTip("")                                     # a button with none
    _fit(row, row.icons + 4, qapp)
    assert button.text() == "" and button.toolTip() == "Clear"
    button.setText("Wipe")                                    # the app relabels it
    _fit(row, row.icons + 4, qapp)
    assert button.text() == "" and button.toolTip() == "Wipe"
    assert button.accessibleName() == "Wipe"
    _fit(row, row.full + 60, qapp)
    assert button.text() == "Wipe" and button.toolTip() == ""


def test_a_tooltip_the_app_set_meanwhile_stays(row, qapp):
    _fit(row, row.icons + 4, qapp)
    assert row.buttons["Save output"].toolTip() == "Save output: " + TIPS["Save output"]
    row.buttons["Save output"].setToolTip("Save it all")
    _fit(row, row.full + 10, qapp)
    assert row.buttons["Save output"].text() == "Save output"
    assert row.buttons["Save output"].toolTip() == "Save it all"


def test_a_tool_button_shows_its_icon_alone_by_its_style_and_keeps_its_text(qapp):
    host = QWidget()
    layout = ToolbarFlowLayout(host, hspacing=6, vspacing=4)
    layout.setContentsMargins(0, 0, 0, 0)
    tools = []
    for name in ("Show controls", "Fit", "Record"):
        button = QToolButton()
        button.setText(name)
        button.setIcon(glyphs.icon("refresh", "green"))
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        layout.addWidget(button)
        tools.append(button)
    full = sum(b.sizeHint().width() for b in tools) + 40
    host.show()
    try:
        host.resize(full - 60, 40)
        layout.setGeometry(host.rect())
        assert tools[0].toolButtonStyle() == Qt.ToolButtonIconOnly
        assert tools[0].text() == "Show controls" and tools[0].toolTip() == "Show controls"
        tools[0].setText("Hide controls")                     # the app relabels it
        layout.setGeometry(host.rect())
        assert tools[0].toolTip() == "Hide controls"
        host.resize(full + 40, 40)
        layout.setGeometry(host.rect())
        assert tools[0].toolButtonStyle() == Qt.ToolButtonTextBesideIcon
        assert tools[0].text() == "Hide controls" and tools[0].toolTip() == ""
    finally:
        host.deleteLater()


def test_compact_keeps_its_icons_alone_when_the_room_comes_back(row, qapp):
    """View › Layout › Compact while the row showed its icons alone to fit:
    with more room the labels do not come back in Compact; in Standard they do."""
    _fit(row, row.icons + 4, qapp)
    assert not row.layout().labels_shown()
    page_bar.set_row_compact(row, True)
    lines = _fit(row, row.full + 60, qapp)
    assert len(lines) == 1 and row.height() == page_bar.COMPACT_ROW_HEIGHT
    assert all(b.text() == "" for b in row.buttons.values())
    assert row.buttons["Save output"].toolTip() == TIPS["Save output"]  # its own
    page_bar.set_row_compact(row, False)
    lines = _fit(row, row.full + 10, qapp)
    assert len(lines) == 1 and row.height() == page_bar.ROW_HEIGHT
    assert row.buttons["Save output"].text() == "Save output"


def test_taking_the_labels_away_lays_nothing_else_out_again(row, qapp):
    """The row's sizes do not depend on its labels: taking them away and
    giving them back asks for no other layout pass. Each relabelled button
    asked for one, and the window was laid out again a level per turn of the
    event loop (the Files tab took a while to settle after a resize)."""
    asked = []

    class Spy(QObject):
        def eventFilter(self, watched, event):  # noqa: N802 - Qt API
            if event.type() == QEvent.LayoutRequest:
                asked.append(watched)
            return False

    spy = Spy()
    row.installEventFilter(spy)
    try:
        for width in (row.icons + 4, row.full + 10, row.icons + 4):
            row.resize(width, row.heightForWidth(width))
            _settle(qapp)
        assert row.buttons["Paste"].text() == ""                # (it took them away)
        assert asked == []
    finally:
        row.removeEventFilter(spy)


def test_a_rows_minimum_is_its_widest_icon_with_or_without_labels(qapp):
    """The narrowest a row gets is its widest button as its icon alone, and
    the width it would like its widest button with its label, whether it
    shows the labels now or not (they moved with them, and the pane's)."""
    host, layout = page_bar.page_row()
    try:
        buttons = [page_bar.row_button(name, "refresh", "green") for name in
                   ("Save output", "Paste", "Clear")]
        for button in buttons:
            layout.addWidget(button)
        host.ensurePolished()                # (measured as the stylesheet draws them)
        liked = max(b.sizeHint().width() for b in buttons) + 16
        alone = []
        for button in buttons:
            button.setText("")
            alone.append(button.sizeHint().width())
            button.setText(button.property("label"))
        least = max(alone) + 16
        host.show()
        _fit(host, 3 * liked, qapp)
        assert all(b.text() for b in buttons)
        assert layout.minimumSize().width() == least            # labels shown
        assert layout.sizeHint().width() == liked
        _fit(host, least + 2, qapp)
        assert all(b.text() == "" for b in buttons)
        assert layout.minimumSize().width() == least            # icons alone
        assert layout.sizeHint().width() == liked
    finally:
        host.deleteLater()


def test_standard_again_in_a_narrow_pane_shows_icons_alone(row, qapp):
    page_bar.set_row_compact(row, True)
    _fit(row, row.icons + 4, qapp)
    page_bar.set_row_compact(row, False)
    lines = _fit(row, row.icons + 4, qapp)
    assert len(lines) == 1 and all(b.text() == "" for b in row.buttons.values())
    assert row.buttons["Save output"].toolTip() == "Save output: " + TIPS["Save output"]


# ---- the terminal pages' own rows ----
@pytest.fixture
def serial_tab(qapp, monkeypatch):
    """A serial terminal that opens no port."""
    from shellcentral.gui import qtutil
    from shellcentral.gui import session_widgets as sw

    class NoOpen(QThread):
        ok = sw._SerialConnectThread.ok
        fail = sw._SerialConnectThread.fail

        def __init__(self, *args):
            super().__init__()

        def start(self):
            pass

    monkeypatch.setattr(sw, "_SerialConnectThread", NoOpen)
    widget = sw.SerialSessionWidget({"name": "s", "device": "COM9", "baud": 9600,
                                     "quick_cmds": "reboot,ls"})
    widget.setAttribute(Qt.WA_DontShowOnScreen, True)
    yield widget
    widget.close_session()
    qtutil.wait_for_teardowns(5)
    widget.deleteLater()


def _show(widget, width, qapp):
    widget.resize(width, 400)
    widget.show()
    _settle(qapp)
    widget.resize(width, 400)
    _settle(qapp)


def _cut_off(row):
    """The row's widgets that are drawn past its right end (or under it)."""
    return [w for w in row.findChildren(QWidget)
            if w.parent() is row and w.isVisible() and w.geometry().left() >= 0
            and (w.geometry().right() >= row.width() or w.geometry().bottom() >= row.height())]


def test_the_serial_terminals_row_fits_a_narrow_pane(serial_tab, qapp):
    _show(serial_tab, 420, qapp)
    row = serial_tab.toolbar
    assert row.width() <= 420 - page_bar.STANDARD_WIDTH
    assert _cut_off(row) == []
    status = serial_tab.status
    assert status.geometry().width() == min(status.sizeHint().width(), row.width() - 16)
    assert serial_tab.term.geometry().top() >= row.geometry().bottom()  # below the row
    buttons = row.findChildren(QPushButton)
    assert len({b.geometry().top() for b in buttons}) >= 2      # (it wrapped)
    for top in {b.geometry().top() for b in buttons}:           # never one alone
        assert len([b for b in buttons if b.geometry().top() == top]) >= 2


def test_the_ssh_terminals_row_at_its_narrowest(qapp, monkeypatch):
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    monkeypatch.setattr(SshSessionWidget, "_connect", lambda self: None)
    widget = SshSessionWidget({"name": "fake", "host": "box", "user": "u"}, "", "")
    widget.setAttribute(Qt.WA_DontShowOnScreen, True)
    try:
        _show(widget, 300, qapp)                              # (its minimum width)
        row = widget.toolbar
        assert _cut_off(row) == []
        status = widget.status
        assert status.geometry().width() == min(status.sizeHint().width(), row.width() - 16)
        assert widget.term.geometry().top() >= row.geometry().bottom()
        # Compact: icons only, a slimmer row; the commands keep their text
        _show(widget, 4000, qapp)
        widget.set_compact(True)
        _settle(qapp)
        quick = [b for b in row.findChildren(QPushButton) if b.objectName() == "quickCmd"]
        icons = [b for b in row.findChildren(QPushButton) if b.objectName() == "rowButton"]
        assert row.height() == page_bar.COMPACT_ROW_HEIGHT
        assert all(b.text() for b in quick) and all(b.text() == "" for b in icons)
        widget.set_compact(False)
        _settle(qapp)
        assert row.height() == page_bar.ROW_HEIGHT
        assert [b.text() for b in icons] == ["Ctrl-C", "Paste", "Clear", "Copy all",
                                             "Save output"]
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()
        QApplication.processEvents()

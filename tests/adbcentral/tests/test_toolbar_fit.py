"""A page toolbar that does not fit its row: the buttons' labels go first (the
icon stays, the label becomes its tooltip), and only if the icons do not fit
either do whole groups wrap, into rows as even as they can be.  Before, it
wrapped button by button and a single icon ended up on a row of its own."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QFrame, QPushButton, QWidget  # noqa: E402

from adbcentral.gui import icons  # noqa: E402
from adbcentral.gui.flowlayout import ToolbarFlowLayout  # noqa: E402


@pytest.fixture
def bar(qapp):
    host = QWidget()
    row = ToolbarFlowLayout(host, hspacing=6, vspacing=4)
    row.setContentsMargins(0, 0, 0, 0)

    def separator():
        line = QFrame()
        line.setObjectName("barSeparator")
        line.setFrameShape(QFrame.VLine)
        line.setFixedSize(1, 22)
        return line

    buttons = []
    for group in (("Pause", "Clear"), ("Level", "Filter"), ("Reconnect", "Follow", "Save")):
        if buttons:
            row.addWidget(separator())
        for name in group:
            button = QPushButton(name)
            button.setIcon(icons.icon("refresh", "green"))
            row.addWidget(button)
            buttons.append(button)
    host.full = sum(b.sizeHint().width() for b in buttons) + 200  # labels shown, separators
    host.show()
    host.buttons, host.row = buttons, row
    yield host
    host.deleteLater()


def _fit(host, width, qapp):
    host.resize(width, host.row.heightForWidth(width))
    host.row.setGeometry(host.rect())
    qapp.processEvents()
    tops = sorted({b.geometry().top() for b in host.buttons})
    return [[b for b in host.buttons if b.geometry().top() == top] for top in tops]


def _full_width(host):
    return host.full


def _one_group_a_row(host, qapp):
    """A width that holds the widest group's icons but never two groups, from
    the buttons' own size in the style they have (Qt's bare buttons are 34 px
    wide, a theme's 44 px: a fixed 120 px held three of the one, not of the
    other)."""
    _fit(host, 1, qapp)  # the labels go
    icon = max(b.sizeHint().width() for b in host.buttons)
    return 3 * icon + 2 * 6 + 6  # three icons, their spacing, a little to spare


def test_a_row_that_fits_keeps_every_label(bar, qapp):
    rows = _fit(bar, _full_width(bar), qapp)
    assert len(rows) == 1 and [b.text() for b in bar.buttons][:2] == ["Pause", "Clear"]


def test_labels_go_before_anything_wraps(bar, qapp):
    full = _full_width(bar)
    rows = _fit(bar, full - 260, qapp)
    assert len(rows) == 1  # the icons alone fit
    assert all(b.text() == "" for b in bar.buttons)
    assert bar.buttons[0].toolTip() == "Pause"  # its name is its tooltip


@pytest.mark.parametrize("theme_name", [None, "dark", "light"])
def test_whole_groups_wrap_evenly_and_no_button_is_alone(bar, qapp, theme_name):
    if theme_name:
        from adbcentral.gui import theme

        theme.apply_to_app(qapp, theme_name)  # (conftest gives the look back)
    else:
        qapp.setStyleSheet("")  # Qt's own buttons
    rows = _fit(bar, _one_group_a_row(bar, qapp), qapp)
    assert len(rows) >= 2
    assert all(len(row) >= 2 for row in rows)  # never one icon on a row of its own
    names = [[b.property("flowLabel") for b in row] for row in rows]
    for group in (["Pause", "Clear"], ["Level", "Filter"]):
        assert any(all(n in row for n in group) for row in names)  # a group stays together


def test_some_labels_go_before_the_others(bar, qapp):
    """A button marked so shows its name only in room to spare."""
    late = [bar.buttons[1], bar.buttons[6]]  # Clear, Save
    for button in late:
        bar.row.set_label_first_to_go(button)
    _fit(bar, _full_width(bar), qapp)
    assert all(b.text() for b in bar.buttons)
    everything = sum(b.sizeHint().width() for b in bar.buttons) + 8 * 6 + 2
    assert len(_fit(bar, everything - 10, qapp)) == 1
    assert [b.text() for b in bar.buttons] == [
        "Pause", "", "Level", "Filter", "Reconnect", "Follow", ""]
    assert late[0].toolTip() == "Clear"
    _fit(bar, _full_width(bar), qapp)
    assert all(b.text() for b in bar.buttons)


def test_labels_come_back_when_there_is_room(bar, qapp):
    full = _full_width(bar)
    _fit(bar, full - 260, qapp)
    rows = _fit(bar, full, qapp)
    assert len(rows) == 1 and bar.buttons[0].text() == "Pause"
    assert bar.buttons[0].toolTip() == ""  # the tooltip it was given goes again


def test_a_separator_is_drawn_only_between_groups_on_one_row(bar, qapp):
    _fit(bar, _one_group_a_row(bar, qapp), qapp)
    separators = [w for w in bar.findChildren(QFrame) if w.objectName() == "barSeparator"]
    tops = {b.geometry().top() for b in bar.buttons}
    for line in separators:
        g = line.geometry()
        if not bar.rect().intersects(g):
            continue  # where a row ends: out of sight
        same_row = [b for b in bar.buttons if b.geometry().top() <= g.center().y() <= b.geometry().bottom()]
        assert any(b.geometry().right() < g.left() for b in same_row)
        assert any(b.geometry().left() > g.right() for b in same_row)
    assert len(tops) >= 2


def test_a_button_relabelled_while_it_shows_its_icon_keeps_its_new_label(bar, qapp):
    """Logcat's Start becomes Stop, Device Control's Audio on becomes Audio
    off: relabelled while the toolbar showed icons alone, the old label came
    back when there was room again."""
    full = _full_width(bar)
    _fit(bar, full - 260, qapp)
    start = bar.buttons[0]
    assert start.text() == "" and start.toolTip() == "Pause"
    start.setText("Resume")  # the app relabels it
    _fit(bar, full - 260, qapp)
    assert start.text() == "" and start.toolTip() == "Resume"  # still icons, the new name
    _fit(bar, full + 40, qapp)
    assert start.text() == "Resume" and start.toolTip() == ""


def test_a_tooltip_the_app_set_meanwhile_stays(bar, qapp):
    full = _full_width(bar)
    _fit(bar, full - 260, qapp)
    bar.buttons[1].setToolTip("Clear the log view")
    _fit(bar, full + 40, qapp)
    assert bar.buttons[1].text() == "Clear" and bar.buttons[1].toolTip() == "Clear the log view"


def test_a_tool_button_shows_its_icon_alone_by_its_style_and_keeps_its_text(qapp):
    """Device Control's Show controls / Hide controls is a tool button whose
    text the app reads and changes: it is never emptied."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QToolButton

    host = QWidget()
    row = ToolbarFlowLayout(host, hspacing=6, vspacing=4)
    row.setContentsMargins(0, 0, 0, 0)
    tools = []
    for name in ("Show controls", "Fit", "Record"):
        button = QToolButton()
        button.setText(name)
        button.setIcon(icons.icon("refresh", "green"))
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        row.addWidget(button)
        tools.append(button)
    full = sum(b.sizeHint().width() for b in tools) + 40
    host.show()
    try:
        host.resize(full - 60, 40)
        row.setGeometry(host.rect())
        assert tools[0].toolButtonStyle() == Qt.ToolButtonIconOnly
        assert tools[0].text() == "Show controls" and tools[0].toolTip() == "Show controls"
        tools[0].setText("Hide controls")  # the app relabels it
        row.setGeometry(host.rect())
        assert tools[0].toolTip() == "Hide controls"
        host.resize(full + 40, 40)
        row.setGeometry(host.rect())
        assert tools[0].toolButtonStyle() == Qt.ToolButtonTextBesideIcon
        assert tools[0].text() == "Hide controls" and tools[0].toolTip() == ""
    finally:
        host.deleteLater()

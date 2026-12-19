"""The Sessions drawer: the list with a slim handle as tall as the page beside
it. A click on the handle hides or shows the list; it stays as it was left."""

from __future__ import annotations

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

from shellcentral.gui import settings  # noqa: E402


def make(size=(1000, 700), options=None):
    from shellcentral.gui.main_window import MainWindow
    win = MainWindow(None, options) if options else MainWindow()
    win.resize(*size)
    win.show()
    qt_pump(30)
    return win


def drop(win):
    win.shut_down()
    win.hide()
    win.deleteLater()
    qt_pump(20)


@pytest.fixture()
def saved_settings(qapp):
    before = settings.load()
    yield
    settings.save(before)


@pytest.fixture()
def window(saved_settings):
    settings.save({"sessions_shown": True, "compact_ribbon": False})
    win = make()
    yield win
    drop(win)


def left_of(widget, win):
    return widget.mapTo(win, QPoint(0, 0))


def test_the_handle_is_as_tall_as_the_page_and_beside_the_list(window):
    panel, handle = window._sessions_panel, window._sessions_handle
    assert window.sidebar_shown() and panel.isVisible()
    assert handle.width() == 22
    assert left_of(handle, window).x() == left_of(panel, window).x() + panel.width()
    top = window.menuBar().height()
    assert abs(left_of(handle, window).y() - top) <= 1
    bottom = left_of(window.statusBar(), window).y()
    assert abs(left_of(handle, window).y() + handle.height() - bottom) <= 1


@pytest.mark.parametrize("where", [0.02, 0.5, 0.98])
def test_a_click_anywhere_on_it_hides_and_shows_at_once(window, where):
    handle, page = window._sessions_handle, window._central
    wide = page.width()
    assert handle.toolTip().startswith("Hide sessions") and handle.accessibleName() == "Hide sessions"
    spot = QPoint(11, int(handle.height() * where))
    QTest.mouseClick(handle, Qt.LeftButton, Qt.NoModifier, spot)
    QApplication.processEvents()
    assert not window.sidebar_shown() and not window._sessions_panel.isVisible()
    assert handle.isVisible() and left_of(handle, window).x() == 0
    assert page.width() == wide + window._sessions_panel.width()
    assert handle.toolTip().startswith("Show sessions") and handle.accessibleName() == "Show sessions"
    QTest.mouseClick(handle, Qt.LeftButton, Qt.NoModifier, spot)
    QApplication.processEvents()
    assert window.sidebar_shown() and page.width() == wide


def test_it_stays_as_it_was_left(window):
    window._sessions_handle.click()
    assert settings.get("sessions_shown") is False
    second = make()
    assert not second.sidebar_shown() and second._sessions_handle.isVisible()
    second._sessions_handle.click()
    drop(second)
    third = make()
    assert third.sidebar_shown()
    drop(third)


def test_a_host_can_set_it_for_this_run_only(window):
    from shellcentral.gui import settings_api
    assert settings_api._fields()["sessions_shown"]["type"] == "bool"
    assert settings_api.apply({"sessions_shown": False}, persist=False, window=window)["ok"]
    assert not window.sidebar_shown()
    assert settings_api.apply({"sessions_shown": True}, window=window)["ok"]
    assert window.sidebar_shown() and settings.get("sessions_shown") is True


def test_a_host_hears_of_it(window):
    heard = []
    window.sessions_panel_shown.connect(heard.append)
    window._sessions_handle.click()
    window.toggle_sidebar(False)                          # as it is: nothing to tell
    window._sessions_handle.click()
    assert heard == [False, True]


def test_open_the_first_time(saved_settings):
    assert settings.DEFAULTS["sessions_shown"] is True


def test_it_leaves_the_keyboard_where_it_is(window):
    from PySide6.QtWidgets import QLineEdit
    page = QLineEdit()
    window.tabs.addTab(page, "page")
    page.setFocus()
    window._sessions_handle.click()
    window._sessions_handle.click()
    assert window.focusWidget() is page
    handle = window._sessions_handle                      # … and Tab reaches it
    handle.setFocus(Qt.TabFocusReason)
    QTest.keyClick(handle, Qt.Key_Space)
    assert window.focusWidget() is handle and not window.sidebar_shown()
    window.tabs.removeTab(0)


def test_esc_in_the_list_leaves_it_open(window):
    QTest.keyClick(window._sessions_panel.session_list, Qt.Key_Escape)
    assert window.sidebar_shown()


def test_the_work_area_takes_it_away_and_brings_it_back_as_it_was(window):
    for opened in (True, False):
        window.toggle_sidebar(opened)
        window.toggle_work_area(True)
        assert not window._sessions_handle.isVisible() and not window._sessions_panel.isVisible()
        assert settings.get("sessions_shown") is opened        # not what the user left
        window.toggle_work_area(False)
        assert window._sessions_handle.isVisible() and window.sidebar_shown() is opened


def test_the_key_shows_the_list_in_the_work_area_for_a_look(window):
    window.toggle_sidebar(False)
    window.toggle_work_area(True)
    window._sidebar_act.trigger()
    assert window._sessions_panel.isVisible() and settings.get("sessions_shown") is False
    window._sidebar_act.trigger()
    assert not window._sessions_panel.isVisible()
    window.toggle_work_area(False)
    assert not window.sidebar_shown() and window._sessions_handle.isVisible()


def test_view_sessions_and_its_keys_do_the_same(window):
    action = window._sidebar_act
    assert action.isChecked()
    action.trigger()
    assert not window.sidebar_shown() and not action.isChecked()
    action.trigger()
    assert window.sidebar_shown() and "Ctrl+B" in window._sessions_handle.toolTip()


# ------------------------------------------------------------------ the narrow slot
def slot_failures(widths=(617, 700, 800, 1001, 1120)):
    """Inside a host, in its slot: the list open and closed, the start page and a
    session open. What is wider than the slot, outside the window or cut off."""
    from shellcentral.gui import NikShBridgeWidget
    failures = []
    settings.save({"sessions_shown": True})
    for width in widths:
        slot = QWidget()
        lay = QVBoxLayout(slot)
        lay.setContentsMargins(0, 0, 0, 0)
        widget = NikShBridgeWidget(slot)
        lay.addWidget(widget)
        slot.resize(width, 460)
        slot.show()
        qt_pump(40)
        win = widget.main_window
        if "Ctrl+Shift+B" not in win._sessions_handle.toolTip():
            failures.append("the handle names a key that is the host's")
        win.set_compact_layout(True, save=False)
        qt_pump(30)
        failures += [f"{width} px, compact: {f}" for f in misfits(win, slot, width)]
        win.set_compact_layout(False, save=False)
        for what in ("start page", "one tab", "four tabs"):
            while win.tabs.count() < {"start page": 0, "one tab": 1, "four tabs": 4}[what]:
                win.tabs.addTab(QWidget(), "Local terminal")
            for opened in (True, False):
                if win.sidebar_shown() != opened:
                    win._sessions_handle.click()
                qt_pump(30)
                failures += [f"{width} px, {what}, list {'open' if opened else 'closed'}: {f}"
                             for f in misfits(win, slot, width)]
        widget.shutdown(wait=2)
        slot.hide()
        slot.deleteLater()
    return failures


def misfits(win, slot, width):
    found = []
    if slot.width() != width or win.width() > width:
        found.append(f"wants {slot.width()} px")
    if left_of(win._central, win).x() + win._central.width() > win.width():
        found.append("the page sticks out")
    row, last = win._tab_row, win._tab_row.work_button
    if last.mapTo(row, QPoint(last.width(), 0)).x() > row.width():
        found.append("the tab row is cut")
    if not win.quick.isHidden() and not 110 <= win.quick.width() <= 250:
        found.append(f"Quick connect {win.quick.width()} px")
    empty = win._sessions_panel.empty
    if empty.isVisible():
        for part in (empty.title, empty.text, empty.button):
            least = part.heightForWidth(part.width()) if part.hasHeightForWidth() else 0
            if part.height() < least or (part is empty.button
                                         and part.width() < part.sizeHint().width()):
                found.append(f"the dashed card: {part.text()[:24]!r} {part.size()}")
    bar = win.statusBar()
    for text in ("Ready", "Connection failed: " + "a long reason " * 20):
        bar.showMessage(text)
        shown = bar.shown_text()
        whole = shown == text and not bar.toolTip()
        if not whole and not (len(shown) > 8 and shown.endswith("…") and bar.toolTip() == text):
            found.append(f"status text {shown!r}")
        if bar.fontMetrics().horizontalAdvance(shown) > bar.text_room().width():
            found.append("status text under the chips")
    for chip in win._chips():
        if chip.isHidden() or chip.width() < chip.sizeHint().width() \
                or chip.geometry().right() > bar.width() or chip.x() < bar.text_room().right():
            found.append(f"status chip {chip.text()!r}")
    return found


@pytest.mark.parametrize("scale", [1, 1.25, 1.5])
def test_everything_fits_a_hosts_narrow_slot(tmp_path, scale):
    """Quick connect kept its 250 px and made the window wider than its slot, and
    the status bar's text was cut without a sign of it."""
    from test_start_page_fit import run_scaled
    failures = run_scaled(tmp_path, scale, "t.slot_failures()", segoe_only=True,
                          module="test_sessions_drawer")
    assert not failures, "\n".join(failures[:40])


def test_a_session_has_its_address_below_its_name(window):
    from shellcentral.gui.sessions_panel import ROLE_KIND
    window.store.save({"name": "Bench target", "type": "ssh", "host": "192.168.1.40"})
    try:
        window.refresh_sessions()
        lst = window.session_list
        rows = [lst.item(i) for i in range(lst.count())]
        saved = next(r for r in rows if r.data(ROLE_KIND) == "saved")
        head = next(r for r in rows if r.data(ROLE_KIND) == "group")
        line = lst.fontMetrics().lineSpacing()
        assert lst.visualItemRect(saved).height() >= 2 * line - 2
        assert lst.visualItemRect(head).height() < 2 * line
        window.set_compact_layout(True)
        assert lst.visualItemRect(saved).height() < 2 * line       # one line each
        window.set_compact_layout(False)
    finally:
        window.store.delete("Bench target")


# ------------------------------------------------------------------ the status bar
def test_the_status_bars_text_ends_with_dots_where_it_is_cut(window):
    window.resize(1120, 460)
    bar = window.statusBar()
    long = "Connection failed: " + "a long reason " * 20
    bar.showMessage(long)
    qt_pump(30)
    shown = bar.shown_text()
    assert shown.endswith("…") and long.startswith(shown[:-1].rstrip())
    assert bar.fontMetrics().horizontalAdvance(shown) <= bar.text_room().width()
    chips = [c for c in window._chips() if c.isVisible()]
    assert len(chips) == 3
    for chip in chips:
        assert chip.width() >= chip.sizeHint().width()
        assert bar.text_room().right() < chip.x() and chip.geometry().right() <= bar.width()
    assert bar.toolTip() == long                          # the whole text is there
    bar.showMessage("Ready")
    assert bar.shown_text() == "Ready" and bar.toolTip() == ""

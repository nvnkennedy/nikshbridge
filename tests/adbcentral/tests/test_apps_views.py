"""The Apps page shows its packages in compact rows, as a List or in Columns.

Each row was 44 px (the theme's padded list rows), so a 1468 x 709 page showed
13 of 300 packages in one narrow column across a wide page.  Rows are now 26 px
and a switch on the toolbar lays the names out top to bottom, then on into the
next column across the page; the choice is kept in the settings.

Headless (Qt offscreen) under the dark theme's stylesheet; the device is a fake."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from adbcentral.results import OperationResult  # noqa: E402

_PACKAGES = sorted(f"com.vendor{i % 7}.app{i:03d}" for i in range(300))
_PAGE = (1468, 709)


class _Device:
    def __init__(self, packages=_PACKAGES):
        self.packages = list(packages)
        self.fail = None

    def list_packages(self, *_a, **_k):
        if self.fail:
            return OperationResult(False, "list_packages", error=RuntimeError(self.fail))
        return OperationResult(True, "list_packages", value=list(self.packages))

    def install(self, path, **_k):
        self.packages.append("zz.just.installed")
        return OperationResult(True, "install", value="Success")


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    from adbcentral.gui import settings

    monkeypatch.setattr(settings, "_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings, "_cache", None)
    return tmp_path / "settings.json"


@pytest.fixture
def make_page(qapp, monkeypatch, settings_file):
    """``make_page(packages=...)``: an Apps page of a 1468 x 709 holder, shown,
    its jobs run at once; every page made is closed after the test."""
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    from adbcentral.gui import apps_panel as ap, theme

    def run(jobs, fn, on_done=None, on_fail=None):
        try:
            result = fn()
        except Exception as exc:
            if on_fail is not None:
                on_fail(f"{type(exc).__name__}: {exc}")
            return None
        if on_done is not None:
            on_done(result)
        return None

    monkeypatch.setattr(ap, "run_job", run)
    monkeypatch.setattr(ap.QTimer, "singleShot", staticmethod(lambda *_a, **_k: None))
    css = theme.stylesheet("dark")
    made = []

    def make(packages=_PACKAGES):
        holder = QWidget()
        holder.setStyleSheet(css)  # the theme's padded rows, as in the app
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        panel = ap.AppsPanel(_Device(packages))
        lay.addWidget(panel)
        holder.resize(*_PAGE)
        holder.show()  # the first show lists the packages
        qapp.processEvents()
        panel.holder = holder
        made.append(panel)
        return panel

    yield make
    for panel in made:
        panel.close_panel()
        panel.holder.close()
        panel.holder.deleteLater()


def _rect(panel, row):
    return panel.list.visualItemRect(panel.list.item(row))


def _rows_per_column(panel):
    x = _rect(panel, 0).x()
    return sum(1 for row in range(panel.list.count()) if _rect(panel, row).x() == x)


def _in_sight(panel, row):
    return panel.list.viewport().rect().contains(_rect(panel, row))


def test_the_list_view_is_the_default_with_26_px_rows(make_page):
    from adbcentral.gui import settings

    assert settings.DEFAULTS["apps_view"] == "list"
    panel = make_page()
    assert panel.view() == "list"
    assert panel.view_buttons["list"].isChecked()
    assert not panel.view_buttons["columns"].isChecked()
    assert not panel.list.isWrapping()
    assert panel.list.count() == 300
    assert [_rect(panel, row).height() for row in (0, 1, 299)] == [26, 26, 26]
    assert _rect(panel, 1).top() == _rect(panel, 0).top() + 26
    assert 16 <= panel.list.iconSize().width() <= 18
    # one column across the page: the 26 px rows show 22 names, not 13
    shown = sum(1 for row in range(300) if _in_sight(panel, row))
    assert shown >= panel.list.viewport().height() // 26 >= 20


def test_the_switch_is_two_icon_buttons_one_pressed(make_page):
    panel = make_page()
    buttons = panel.view_buttons
    assert [buttons[v].toolTip() for v in ("list", "columns")] == ["List", "Columns"]
    assert all(b.isCheckable() and not b.icon().isNull() for b in buttons.values())
    buttons["columns"].click()
    assert panel.view() == "columns"
    assert buttons["columns"].isChecked() and not buttons["list"].isChecked()
    buttons["list"].click()
    assert panel.view() == "list" and not buttons["columns"].isChecked()


def test_columns_run_top_to_bottom_then_across_the_page(make_page):
    from PySide6.QtWidgets import QListView

    panel = make_page()
    panel.view_buttons["columns"].click()
    lst = panel.list
    assert lst.flow() == QListView.TopToBottom and lst.isWrapping()
    assert lst.uniformItemSizes() and lst.gridSize().height() == 26
    assert 220 <= lst.gridSize().width() <= 360
    # a column is as tall as the page lets it be (less the sideways scroll bar)
    per_column = _rows_per_column(panel)
    assert per_column * 26 <= lst.viewport().height() < (per_column + 2) * 26
    # the next name is under the first; the one after a full column starts the next
    assert (_rect(panel, 1).x(), _rect(panel, 1).top()) == (_rect(panel, 0).x(),
                                                              _rect(panel, 0).top() + 26)
    nxt = _rect(panel, per_column)
    assert nxt.top() == _rect(panel, 0).top()
    assert nxt.x() == _rect(panel, 0).x() + lst.gridSize().width()
    assert all(_rect(panel, row).height() == 26 for row in (0, per_column, 299))
    # the page's width is used: several columns at once, the rest sideways
    shown = sum(1 for row in range(300) if _in_sight(panel, row))
    assert shown >= per_column * (lst.viewport().width() // lst.gridSize().width()) >= 80
    assert lst.horizontalScrollBar().maximum() > 0
    assert lst.verticalScrollBar().maximum() == 0


def test_the_mouse_wheel_scrolls_the_columns_sideways(make_page, qapp):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    panel = make_page()
    panel.set_view("columns")
    qapp.processEvents()
    bar = panel.list.horizontalScrollBar()
    assert bar.value() == 0 < bar.maximum()
    viewport = panel.list.viewport()
    at = QPoint(100, 100)
    qapp.sendEvent(viewport, QWheelEvent(QPointF(at), QPointF(viewport.mapToGlobal(at)),
                                         QPoint(0, 0), QPoint(0, -120), Qt.NoButton,
                                         Qt.NoModifier, Qt.NoScrollPhase, False))
    assert bar.value() > 0


def test_a_column_is_as_wide_as_the_longest_name_shown(make_page):
    short = make_page(["a.b", "c.d"])
    short.set_view("columns")
    assert short.list.gridSize().width() == 220

    # a name that needs about 260 px with its icon (16) and padding (2 x 6)
    metrics = short.list.fontMetrics()
    long_name = "com.app"
    while metrics.horizontalAdvance(long_name) + 16 + 12 < 260:
        long_name += "x"
    text = metrics.horizontalAdvance(long_name)
    page = make_page(["a.b", long_name, "c.d"])
    page.set_view("columns")
    width = page.list.gridSize().width()
    assert text + 16 + 12 <= width < text + 16 + 12 + 60  # the name is not cut short
    # a filter that leaves short names makes the columns narrower again
    page.filt.setText("a.b")
    assert page.list.gridSize().width() == 220

    huge = make_page(["a.b", "com." + "verylongsegment." * 10 + "app"])
    huge.set_view("columns")
    assert huge.list.gridSize().width() == 360


def test_every_package_row_tells_its_whole_name(make_page):
    """A column cuts a long name short; its tooltip still shows all of it."""
    panel = make_page()
    assert all(panel.list.item(row).toolTip() == panel.list.item(row).text()
               for row in range(panel.list.count()))


def test_columns_lay_out_again_when_the_page_gets_taller(make_page, qapp):
    panel = make_page()
    panel.set_view("columns")
    before = _rows_per_column(panel)
    panel.holder.resize(_PAGE[0], _PAGE[1] + 10 * 26)
    qapp.processEvents()
    after = _rows_per_column(panel)
    assert after >= before + 9
    assert after * 26 <= panel.list.viewport().height() < (after + 2) * 26


def test_the_view_chosen_is_saved_and_the_next_page_opens_with_it(make_page, settings_file):
    from adbcentral.gui import settings

    first = make_page()
    first.view_buttons["columns"].click()
    assert settings.get("apps_view") == "columns"
    second = make_page()
    assert second.view() == "columns" and second.view_buttons["columns"].isChecked()
    assert second.list.isWrapping()
    second.view_buttons["list"].click()
    assert settings.get("apps_view") == "list"
    assert not make_page().list.isWrapping()


def test_an_unknown_saved_view_opens_the_list(make_page):
    from adbcentral.gui import settings

    settings.set("apps_view", "tiles")
    panel = make_page()
    assert panel.view() == "list" and panel.view_buttons["list"].isChecked()


def test_columns_keep_selection_actions_filter_and_count(make_page):
    panel = make_page()
    panel.set_view("columns")
    assert not panel.btn_uninstall.isEnabled()
    panel.list.setCurrentRow(40)
    assert panel._selected() == _PACKAGES[40]
    assert all(b.isEnabled() for b in (panel.btn_start, panel.btn_stop,
                                       panel.btn_clear, panel.btn_uninstall))
    panel.filt.setText("app01")
    assert panel.list.count() == 10 and panel.count.text() == "10 of 300 packages"
    assert panel.list.isWrapping() and not panel.empty.isVisible()
    panel.filt.setText("nothing.like.this")
    assert panel.empty.isVisible() and not panel.list.isVisible()
    assert "nothing.like.this" in panel.empty_title.text()
    panel.filt.setText("")
    assert panel.list.isVisible() and panel.list.count() == 300 and panel.list.isWrapping()


def test_a_status_row_is_one_row_across_in_columns(make_page):
    """A failed listing (or "Loading…") is a message, not a name in a column."""
    panel = make_page()
    panel.set_view("columns")
    panel.handler.fail = "device offline"
    panel.refresh()
    assert panel.list.count() == 1 and "Could not list packages" in panel.list.item(0).text()
    assert not panel.list.isWrapping() and not panel.list.gridSize().isValid()
    assert _rect(panel, 0).width() >= panel.list.viewport().width() - 4
    panel.handler.fail = None
    panel.refresh()
    assert panel.list.count() == 300 and panel.list.isWrapping()


def test_switching_views_keeps_the_selected_package_in_sight(make_page):
    panel = make_page()
    panel.list.setCurrentRow(250)
    panel.list.scrollToItem(panel.list.item(250))
    panel.set_view("columns")
    assert panel._selected() == _PACKAGES[250] and _in_sight(panel, 250)
    panel.set_view("list")
    assert panel._selected() == _PACKAGES[250] and _in_sight(panel, 250)


@pytest.mark.parametrize("view", ["list", "columns"])
def test_the_arrow_keys_move_through_the_names(make_page, view):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    panel = make_page()
    panel.set_view(view)
    panel.list.setCurrentRow(0)
    QTest.keyClick(panel.list, Qt.Key_Down)
    assert panel.list.currentRow() == 1
    QTest.keyClick(panel.list, Qt.Key_Up)
    assert panel.list.currentRow() == 0
    if view == "columns":
        per_column = _rows_per_column(panel)
        QTest.keyClick(panel.list, Qt.Key_Right)
        assert panel.list.currentRow() == per_column
        QTest.keyClick(panel.list, Qt.Key_Left)
        assert panel.list.currentRow() == 0


@pytest.mark.parametrize("view", ["list", "columns"])
def test_an_app_just_installed_is_selected_and_scrolled_to(make_page, monkeypatch, view):
    from adbcentral.gui import apps_panel as ap

    monkeypatch.setattr(ap.QFileDialog, "getOpenFileNames",
                        staticmethod(lambda *_a, **_k: (["C:/apks/new.apk"], "")))
    panel = make_page()
    panel.set_view(view)
    assert not _in_sight(panel, 299)
    panel._install()
    assert panel._selected() == "zz.just.installed"
    row = panel.list.currentRow()
    assert row == 300 and _in_sight(panel, row)
    assert panel.list.isWrapping() == (view == "columns")

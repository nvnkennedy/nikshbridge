"""Sessions side by side go back to their places; the devices of the last time; an installed program updates itself."""
import json
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from nikshbridge.gui import side_by_side
from nikshbridge.gui.main_window import MainWindow

from test_adb_session import qapp  # noqa: F401


@pytest.fixture
def window(qapp, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(MainWindow, "_remembers_pins", True)
    monkeypatch.setattr(MainWindow, "_pins_side_by_side", lambda self: True)
    side_by_side._write(sessions=[], sizes={})
    made = MainWindow()
    made.resize(1500, 950)
    made.show()
    yield made
    made.close()
    made.deleteLater()


def page_of(window, name):
    """A session nobody has to connect: a serial one, its port is not there."""
    from PySide6.QtWidgets import QWidget

    class Page(QWidget):
        session_kind = "serial"

        def __init__(self):
            super().__init__()
            self.session = {"name": name, "type": "serial", "device": f"COM-{name}"}

        def close_session(self):
            pass
    page = Page()
    window._host_session_widget(page, name, name=name)
    return page


def test_a_pinned_session_goes_back_to_its_place(window, qapp):  # noqa: F811
    a, b, c = (page_of(window, n) for n in "abc")
    for page in (a, b, c):
        window.toggle_pin(page)
    window._close_session_widget(a)
    assert window._grid.sessions() == [b, c]
    again = page_of(window, "a")
    window._back_to_its_place(again)
    assert window._grid.sessions() == [again, b, c]            # the first, as before
    twin = page_of(window, "a")
    window._back_to_its_place(twin)                            # the same session once more: a tab
    assert twin not in window._pins
    window.toggle_pin(again)
    assert len(side_by_side.remembered()) == 2                 # unpinned by the user: forgotten
    window._unpin_all()
    assert side_by_side.remembered() == []


def test_the_lines_between_them_stay_where_they_were_put(window, qapp):  # noqa: F811
    for name in "ab":
        window.toggle_pin(page_of(window, name))
    grid = window._grid
    line = grid._lines()[0]
    line.setSizes([900, 300])
    wide = line.sizes()
    grid._keep_sizes()
    grid._rebuild()
    qapp.processEvents()
    assert abs(grid._lines()[0].sizes()[0] - wide[0]) <= 2 and wide[0] > 2 * wide[1]
    grid.even_out()
    left, right = grid._lines()[0].sizes()
    assert abs(left - right) <= 2 and side_by_side.sizes(2)
    side_by_side._write(sizes={"2": "broken"})
    assert side_by_side.sizes(2) == []


def test_esc_brings_the_others_back(window, qapp):  # noqa: F811
    first, second = page_of(window, "a"), page_of(window, "b")
    window.toggle_pin(first)
    window.toggle_pin(second)
    grid = window._grid
    grid.toggle_maximised(first)
    assert grid.maximised() is first
    QTest.keyClick(first, Qt.Key_Escape)
    assert grid.maximised() is None


def test_the_devices_of_the_last_time_show_until_adb_answers(qapp, monkeypatch):  # noqa: F811
    from nikshbridge.adb.devices import Device
    from nikshbridge.adb.gui import devices
    monkeypatch.setattr(devices.DeviceWatch, "_start_server", lambda self: setattr(self, "_starter", object()))
    monkeypatch.setattr(devices._Tracker, "run", lambda self: None)
    with open(devices._last_file(), "w", encoding="utf-8") as fh:
        json.dump({"at": time.time() - 60, "devices": [{"serial": "A1", "name": "Phone"}]}, fh)
    watch = devices.DeviceWatch(fetch=False)
    watch.start()
    assert watch.last_time() == [{"serial": "A1", "name": "Phone"}] and watch.devices() == []
    watch._on_devices([])                                      # (before the server is up)
    assert watch.last_time()
    watch._starter = None
    watch._on_devices([Device("B2", "device", model="Head_unit")])
    assert not watch.last_time() and devices._last_time()[0]["serial"] == "B2"
    watch.stop()
    with open(devices._last_file(), "w", encoding="utf-8") as fh:
        json.dump({"at": time.time() - 90000, "devices": [{"serial": "A1", "name": "Phone"}]}, fh)
    assert devices._last_time() == []                          # older than a day


def test_an_installed_program_offers_to_update_itself(qapp, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QMessageBox, QWidget

    from nikshbridge import update
    from nikshbridge.gui import updater
    said, started = [], []
    monkeypatch.setattr(updater.update, "is_newer", lambda latest: True)
    monkeypatch.setattr(updater.update, "spawn_update", lambda *a, **k: started.append((a, k)) or True)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: said.append(box.informativeText()) or 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next((b for b in box.buttons() if b.text() == "Update now"), None))
    window = QWidget()
    monkeypatch.setattr(updater.update, "installed_by_pip", lambda: False)
    updater._on_result(window, "99.0.0")
    assert "from source" in said[-1] and not started
    monkeypatch.setattr(updater.update, "installed_by_pip", lambda: True)
    updater._on_result(window, "99.0.0")
    assert "Update now?" in said[-1] and started[0][0][0] == "99.0.0" and started[0][1]["relaunch_args"] == "-m nikshbridge"
    assert update.console_python("/nowhere/python") == "/nowhere/python"


def test_the_source_folder_is_not_taken_for_an_installed_program():
    from nikshbridge import update
    assert update.installed_by_pip() is False

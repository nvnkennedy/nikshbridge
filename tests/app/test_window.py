"""The window itself: what only NikShBridge has."""

import sys
import types

import pytest

from nikshbridge import kinds
from nikshbridge.gui import settings
from nikshbridge.gui.main_window import MainWindow


@pytest.fixture
def window(gui):
    made = MainWindow()
    made.resize(1093, 614)
    made.show()
    yield made
    made.shut_down()
    made.deleteLater()


def test_quitting_asks_about_remote_editors_with_unsaved_changes(gui, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from nikshbridge.gui import main_window
    fake = types.SimpleNamespace(unsaved_editors=lambda: ["editor"])
    monkeypatch.setitem(sys.modules, "nikshbridge.gui.remote_edit", fake)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **_kw: asked.append(args[2]) or QMessageBox.No)
    assert main_window.unsaved_editor_count() == 1
    assert main_window.confirm_unsaved_editors(None) is False and "unsaved changes" in asked[0]
    fake.unsaved_editors = list
    assert main_window.confirm_unsaved_editors(None) is True


def test_a_kind_whose_part_is_off_is_offered_nowhere(gui):
    settings.save({"parts": ["adb"]})
    try:
        assert [k.key for k in kinds.shown()] == ["local", "adb"]
        window = MainWindow()
        assert list(window._home.tiles) == ["local", "adb"]
        window.shut_down()
        window.deleteLater()
    finally:
        settings.save({"parts": None})
    assert [k.key for k in kinds.shown()] == ["local", "adb", "ssh", "serial"]


def test_the_start_page_offers_each_kind_and_the_pinned_sessions(window, gui):
    assert list(window._home.tiles) == ["local", "adb", "ssh", "serial"]
    window.store.save({"name": "Head unit", "type": "adb", "serial": "ABC", "pinned": True})
    window.store.save({"name": "Build server", "type": "ssh", "host": "192.168.1.10"})
    window.refresh_sessions()
    assert [b.accessibleName() for b in window._home._pin_buttons] == ["Open Head unit"]


def test_the_menus_are_those_of_the_mock(window):
    menus = {a.text().replace("&", ""): [x.text() for x in a.menu().actions() if x.text()] for a in window.menuBar().actions() if a.isVisible()}
    assert list(menus) == ["File", "View", "Session", "Tools", "Help"]
    assert "Settings…" in menus["Tools"] and "Switch Black / White" in menus["View"]


def test_new_offers_the_kinds_with_the_start_page(window):
    assert [row.source.text() for row in window._new_rows][:4] == ["Console", "ADB…", "SSH…", "Serial…"]


@pytest.mark.parametrize("text, expected", [
    ("com5", {"prefer_type": "serial", "prefill_device": "COM5"}),
    ("root@192.168.1.42", {"prefer_type": "ssh", "prefill_user": "root", "prefill_host": "192.168.1.42"}),
    ("192.168.1.50:5555", {"prefer_type": "adb", "prefill_host": "192.168.1.50", "prefill_port": 5555}),
    ("target", {"prefer_type": "ssh", "prefill_host": "target"}),
    ("target:2222", {"prefer_type": "ssh", "prefill_host": "target", "prefill_port": 2222})])
def test_quick_connect_finds_the_kind(text, expected):
    from nikshbridge.gui.main_window import quick_connect_fields
    assert quick_connect_fields(text) == expected


def test_a_saved_console_session_starts_its_shell_in_its_folder(window, gui, tmp_path):
    window.store.save({"name": "Work", "type": "local", "shell": "", "folder": str(tmp_path)})
    window.refresh_sessions()
    page = window.open_session_named("Work")
    assert page.session_kind == "local" and page.shell.cwd == str(tmp_path)
    assert gui(lambda: tmp_path.name in "".join(page.term.screen.row_text(i) for i in range(page.term.screen.total_rows)))


# ---- New session ----
def test_new_session_offers_the_kinds_and_shows_only_the_fields_of_the_one_chosen(window):
    from nikshbridge.gui.session_dialog import SessionDialog
    dialog = SessionDialog(window)
    assert dialog._offered == ["local", "adb", "ssh", "serial"]
    boxes = {"local": dialog.console_form, "adb": dialog.adb_form, "ssh": dialog.ssh_box, "serial": dialog.ser_box}
    for kind in boxes:
        dialog.rb[kind].setChecked(True)
        assert [k for k, box in boxes.items() if not box.isHidden()] == [kind]
    dialog.done(0)


def test_the_form_gives_back_what_was_saved(window):
    from nikshbridge.gui.session_dialog import SessionDialog
    for session in ({"name": "A", "type": "adb", "icon": "", "quick_cmds": "", "pinned": True, "serial": "", "host": "192.168.1.50", "port": 5556,
                     "server_host": "bench", "server_port": 5037, "first_page": "Remote"},
                    {"name": "B", "type": "adb", "icon": "", "quick_cmds": "", "pinned": False, "serial": "ABC", "host": "", "port": 5555,
                     "server_host": "", "server_port": 5037, "first_page": "Terminal"}):
        dialog = SessionDialog(window, existing=session)
        assert dialog.result_session() == session
        dialog.done(0)


def test_open_and_save_only(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from nikshbridge.gui.session_dialog import SessionDialog
    told = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: told.append(args[2]))
    dialog = SessionDialog(window)
    dialog.rb["adb"].setChecked(True)
    dialog.adb_form.device.setCurrentIndex(dialog.adb_form.device.count() - 2)
    dialog.save_only.click()
    assert told and dialog.result() == 0 and dialog.opens
    dialog.adb_form.address.setText("192.168.1.50")
    dialog.save_only.click()
    assert dialog.result() == 1 and not dialog.opens
    assert dialog.result_session()["name"] == "192.168.1.50"

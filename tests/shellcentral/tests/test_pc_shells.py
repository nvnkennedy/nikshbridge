"""PowerShell and Command Prompt one click away: in the Sessions panel, on the start
page and under New, also as administrator (never started here: Windows would ask)."""

from __future__ import annotations

import os

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

from shellcentral.gui import localshell as sh  # noqa: E402

from test_control import wait_until  # noqa: E402

WINDOWS = os.name == "nt"
SHELLS = sh.available_shells()


@pytest.fixture()
def asked(monkeypatch):
    """What was to start as administrator; ``asked.says`` is Windows' answer."""
    class Asked(list):
        says = ""
    asked = Asked()
    monkeypatch.setattr(sh, "start_as_admin", lambda label: asked.append(label) or asked.says)
    monkeypatch.setattr(sh, "is_admin", lambda: False)
    return asked


@pytest.fixture()
def win(qapp, asked):
    from shellcentral.gui import NikShBridgeWidget
    host = QWidget()
    QVBoxLayout(host).addWidget(shell := NikShBridgeWidget(host, theme="dark"))
    host.resize(1200, 800)
    host.show()
    host.activateWindow()
    window = shell.main_window
    window.show_sessions(True)
    qt_pump(50)
    yield window
    shell.shutdown(wait=5)
    host.deleteLater()


def rows(win):
    from shellcentral.gui.sessions_panel import ROLE_KIND
    lst = win.session_list
    return [lst.item(i) for i in range(lst.count()) if lst.item(i).data(ROLE_KIND) == "shell"]


def click(win, item, shield=False, double=False):
    view = win.session_list
    rect = view.visualItemRect(item)
    at = QPoint(rect.right() - 14, rect.center().y()) if shield else QPoint(60, rect.center().y())
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, at)
    if double:
        QTest.mouseDClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, at)
    qt_pump(50)


def titles(win):
    return [win.tabs.tabText(i) for i in range(win.tabs.count())]


def test_the_shells_are_the_panels_first_rows(win):
    assert [item.text() for item in rows(win)] == SHELLS
    assert win.session_list.item(0).text() == "This PC"
    assert win.session_list.isVisible()                       # with nothing saved too


@pytest.mark.parametrize("number", range(len(SHELLS)))
def test_one_click_opens_it_and_takes_the_typing(win, number):
    click(win, rows(win)[number])
    assert titles(win) == [SHELLS[number]]
    page = win.tabs.currentWidget()
    assert page.shell_name == SHELLS[number] and page.shell is not None
    assert QApplication.focusWidget() is page.term


def test_a_double_click_opens_one(win):
    click(win, rows(win)[0], double=True)
    qt_pump(200)
    assert titles(win) == [SHELLS[0]]


def test_enter_opens_the_row(win):
    win.session_list.setCurrentItem(rows(win)[-1])
    win.session_list.setFocus()
    QTest.keyClick(win.session_list, Qt.Key_Return)
    qt_pump(50)
    assert titles(win) == [SHELLS[-1]]


def test_the_second_one_has_a_number_and_the_panel_the_same_names(win):
    from shellcentral.gui.sessions_panel import ROLE_KIND
    win.open_shell(SHELLS[0])
    win.open_shell(SHELLS[0])
    names = [SHELLS[0], f"{SHELLS[0]} (2)"]
    assert titles(win) == names
    lst = win.session_list
    assert [lst.item(i).text() for i in range(lst.count())
            if lst.item(i).data(ROLE_KIND) == "open"] == names


def test_folding_and_the_filter_work_on_the_shells(win):
    from shellcentral.gui.sessions_panel import ROLE_GROUP
    win._sessions_panel._on_clicked(win.session_list.item(0))
    assert all(item.isHidden() for item in rows(win))
    win.refresh_sessions()                                    # (it stays folded)
    assert all(item.isHidden() for item in rows(win))
    win._sessions_panel._on_clicked(win.session_list.item(0))
    win._sessions_panel.apply_filter(SHELLS[0][:5])
    assert not rows(win)[0].isHidden() and rows(win)[0].data(ROLE_GROUP) == "shells"


def test_the_start_page_and_new_have_them(win):
    tiles = [tile.accessibleName() for tile in win._home.tiles.values()]
    new = [act.text() for act in win._act_shells]
    assert set(SHELLS) <= set(tiles) and new[:len(SHELLS)] == SHELLS
    if WINDOWS:
        assert "As admin" in tiles
        assert new[2:] == ["PowerShell as administrator", "Command Prompt as administrator"]


def test_the_key_opens_the_first(win):
    keys = [k.toString() for k in win._act_shells[0].shortcuts()]
    assert keys == ["Ctrl+Shift+L"]
    win.named_actions["local"].trigger()
    assert titles(win) == [SHELLS[0]]


windows_only = pytest.mark.skipif(not WINDOWS, reason="Windows' administrator")


@windows_only
def test_another_shell_in_the_tab_changes_its_name(win):
    win.open_shell("PowerShell")
    page = win.tabs.currentWidget()
    page.which.setCurrentIndex(1)
    assert titles(win) == ["Command Prompt"]


@windows_only
@pytest.mark.parametrize("label", ["PowerShell", "Command Prompt"])
def test_the_shield_asks_for_administrator_and_opens_no_tab(win, asked, label):
    click(win, rows(win)[SHELLS.index(label)], shield=True, double=True)
    assert wait_until(lambda: asked)
    qt_pump(200)
    assert wait_until(lambda: "opened as administrator" in win.statusBar().currentMessage())
    assert asked == [label] and titles(win) == []


@windows_only
def test_declined_is_said_calmly(win, asked):
    asked.says = "Windows did not give it administrator rights"
    win.open_shell("PowerShell", True)
    assert wait_until(lambda: "did not open" in win.statusBar().currentMessage())
    log = win.log_panel.view.toPlainText()
    assert "[WARN] PowerShell as administrator did not open" in log and "[ERROR]" not in log


@windows_only
def test_the_program_comes_from_windows_own_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    for label, name in (("PowerShell", "powershell.exe"), ("Command Prompt", "cmd.exe")):
        program, _arguments = sh.admin_command(label)
        assert os.path.isabs(program) and os.path.basename(program) == name
        assert os.path.isfile(program) and "system32" in program.lower()


@windows_only
def test_with_administrator_rights_already_there_are_no_shields(qapp, asked, monkeypatch):
    from shellcentral.gui import NikShBridgeWidget
    from shellcentral.gui.sessions_panel import ROLE_ADMIN
    monkeypatch.setattr(sh, "is_admin", lambda: True)
    shell = NikShBridgeWidget(theme="dark")
    try:
        window = shell.main_window
        assert not any(item.data(ROLE_ADMIN) for item in rows(window))
        assert [a.text() for a in window._act_shells] == SHELLS
        assert "admin" not in window._home.tiles
    finally:
        shell.shutdown(wait=5)


def test_the_tiles_use_the_room(win):
    """Two columns where the page is high enough, two rows of three on a low one."""
    home = win._home
    host = win.window()
    win.show_sessions(False)
    seen = {}
    for width, height in ((900, 900), (1100, 420), (760, 330)):
        host.resize(width, height)
        qt_pump(100)
        shown = [tile for tile in home.tiles.values() if not tile.isHidden()]
        assert shown == list(home._shown_tiles())
        seen[height] = home._columns, len(shown)
        bar = home._scroll.verticalScrollBar()
        assert bar.maximum() == bar.minimum(), height
    count = len(home.tiles)
    assert seen[900] == (2, count) and seen[420][1] == count and seen[330][1] >= 4
    if count == 6:
        assert seen[420][0] >= 3

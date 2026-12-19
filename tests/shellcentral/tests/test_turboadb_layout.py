"""The window's layout (one tab row, the Sessions panel floating or pinned, the
page bars, the start page, Compact, the work area, the intro) and the Files
tab's operations — New file, Open, Edit, Copy, Paste — with the clipboard both
panes share."""

from __future__ import annotations

import os
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget  # noqa: E402


def alpha(browser):
    """What is in the remote alpha.txt; None while it is being replaced (Windows)."""
    try:
        return (browser.root / "alpha.txt").read_text()
    except PermissionError:
        return None


def wait_until(predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


def names(tree):
    return [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]


def select(tree, *wanted):
    tree.clearSelection()
    for i in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(i)
        item.setSelected(item.text(0) in wanted)


@pytest.fixture()
def answer(monkeypatch):
    """Every question box answers what ``answer.value`` says (Yes by default)
    and is recorded."""
    class Answer:
        value = QMessageBox.Yes
        asked = []

    def question(_parent, title, text, *_args, **_kwargs):
        Answer.asked.append((title, text))
        return Answer.value
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    Answer.asked = []
    return Answer


# --------------------------------------------------------------------------- #
# The window: the tab row, the Sessions panel, the page bars, the start page
# --------------------------------------------------------------------------- #
@pytest.fixture()
def window(qapp):
    from shellcentral.gui import settings
    from shellcentral.gui.main_window import MainWindow
    settings.save({"sessions_shown": False, "compact_ribbon": False})

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()

    win = Window()
    win.resize(1000, 700)
    win.show()
    qt_pump(30)
    yield win
    win.toggle_sidebar(False)
    win.hide()
    win.deleteLater()
    qt_pump(50)
    settings.save({"sessions_shown": False, "compact_ribbon": False})


class _Page(QWidget):
    """A session page with nothing behind it."""
    session_kind = "ssh"

    def __init__(self, name="fake"):
        super().__init__()
        self.session = {"name": name, "type": "ssh", "host": "10.0.0.7"}
        self.compact = None

    def close_session(self):
        pass

    def set_compact(self, compact):
        self.compact = compact


def test_the_sessions_dock_cannot_be_closed_or_floated_away(window):
    from PySide6.QtWidgets import QDockWidget
    dock = window._sidebar_dock
    assert dock.features() == QDockWidget.NoDockWidgetFeatures
    assert dock.titleBarWidget() is not None              # no ✕ / float buttons


def test_the_shortcut_works_in_a_terminal_and_ctrl_b_stays_the_shells(window):
    from shellcentral.gui.vt100 import Vt100Terminal
    keys = [k.toString() for k in window._sidebar_act.shortcuts()]
    assert keys == ["Ctrl+Shift+B", "Ctrl+B"]
    claims = Vt100Terminal._claims
    assert claims(QKeyEvent(QEvent.ShortcutOverride, Qt.Key_B, Qt.ControlModifier))
    assert not claims(QKeyEvent(QEvent.ShortcutOverride, Qt.Key_B,
                                Qt.ControlModifier | Qt.ShiftModifier))
    window._sidebar_act.trigger()                           # View › Sessions
    assert window.sidebar_shown()
    window._sidebar_act.trigger()
    assert not window.sidebar_shown()


def test_open_now_and_saved(window):
    from shellcentral.gui.sessions_panel import ROLE_COUNT, ROLE_KIND, ROLE_PAGE
    window.store.save({"name": "count-me", "type": "ssh", "host": "10.0.0.9",
                       "user": "myuser"})
    page = _Page("count-me")
    try:
        window._host_session_widget(page, "count-me", name="count-me")
        lst = window.session_list
        rows = [lst.item(i) for i in range(lst.count())]
        groups = [r for r in rows if r.data(ROLE_KIND) == "group"]
        assert groups.pop(0).text() == "This PC"             # (its shells)
        assert [g.text() for g in groups] == ["Open now", "Saved"]
        assert groups[0].data(ROLE_COUNT) == 1
        assert groups[1].data(ROLE_COUNT) == len(window.store.sessions)
        opened = [r for r in rows if r.data(ROLE_KIND) == "open"]
        assert [r.data(ROLE_PAGE) for r in opened] == [page]
        saved = [r for r in rows if r.data(ROLE_KIND) == "saved"]
        assert "count-me" in [r.data(Qt.UserRole) for r in saved]
        host = [r for r in saved if r.data(Qt.UserRole) == "count-me"][0]
        assert host.data(Qt.UserRole + 3) == "10.0.0.9"      # grey, on the right
        window._sessions_panel.apply_filter("count")         # what Quick connect types
        assert all(r.isHidden() for r in saved if r.data(Qt.UserRole) != "count-me")
        window._sessions_panel.apply_filter("")
    finally:
        window._close_session_widget(page)
        window.store.delete("count-me")
        window.refresh_sessions()
    kinds = [window.session_list.item(i).data(ROLE_KIND)
             for i in range(window.session_list.count())]
    assert "open" not in kinds                               # closed: off Open now


def test_a_group_folds(window):
    from shellcentral.gui.sessions_panel import ROLE_KIND
    window.store.save({"name": "fold-me", "type": "ssh", "host": "10.0.0.9"})
    try:
        window.refresh_sessions()
        panel = window._sessions_panel
        header = panel._groups["saved"]
        panel._on_clicked(header)
        assert all(item.isHidden() for item in panel.saved_items())
        window.refresh_sessions()                             # stays folded
        assert all(item.isHidden() for item in panel.saved_items())
        panel._on_clicked(panel._groups["saved"])
        assert not any(item.isHidden() for item in panel.saved_items())
        assert panel._groups["saved"].data(ROLE_KIND) == "group"
    finally:
        window.store.delete("fold-me")


def test_split_view_keeps_the_tab_row_and_the_panel(window):
    from shellcentral.gui.vt100 import Vt100Terminal
    pages = []
    for i in range(2):
        page = _Page(f"s{i}")
        page.term = Vt100Terminal(send_fn=lambda data: None, parent=page)
        window.tabs.addTab(page, f"s{i}")
        pages.append(page)
    window.toggle_split()
    try:
        split = window._split_tab()
        assert window._content.currentWidget() is window.tabs     # a tab of its own
        assert window.tabs.currentWidget() is split
        assert window._tab_row.isVisible() and window._new_button.isVisible()
        window.toggle_sidebar(True)
        assert window.sidebar_shown()
        window.toggle_sidebar(False)
        assert "2 sessions open" in window._summary.text()
    finally:
        window.toggle_split()
    assert window._content.currentWidget() is window.tabs
    assert [window.tabs.widget(i) for i in range(window.tabs.count())] == pages
    for page in pages:
        page.term.cleanup()


def test_the_start_page_shows_while_no_tab_is_open(window):
    assert window.tabs.count() == 0
    assert window._content.currentWidget() is window._home
    assert not window.tabs.tabBar().isVisible()             # New sits by the icon
    page = _Page()
    window._host_session_widget(page, "fake", name="fake")
    assert window._content.currentWidget() is window.tabs
    assert window.tabs.tabBar().isVisible()
    window.open_home()                                       # File › Start page: a tab
    assert window.tabs.currentWidget() is window._start_tab
    assert window.tabs.tabText(window.tabs.currentIndex()) == "Start"
    window._close_tab(window.tabs.indexOf(window._start_tab))
    assert window._start_tab is None
    window._close_session_widget(page)
    assert window._content.currentWidget() is window._home


def test_the_start_page_tiles_do_what_they_say(window, monkeypatch):
    calls = []
    monkeypatch.setattr(window, "new_session", lambda *a, **k: calls.append("new"))
    monkeypatch.setattr(window, "open_local_terminal", lambda *a, **k: calls.append("local"))
    from shellcentral.gui.start_page import StartPage
    page = StartPage(window)
    try:
        page.tiles["ssh"].click()
        page.tiles["local"].click()
        assert calls == ["new", "local"]
    finally:
        page.deleteLater()


def test_the_new_menu_has_a_row_for_each_way_in_and_no_camera(window):
    rows = [a.source for a in window._new_rows]
    texts = [a.text() for a in rows]
    from shellcentral.gui.localshell import available_shells, is_admin
    shells = available_shells()
    admin = [f"{n} as administrator" for n in shells] if os.name == "nt" and not is_admin() else []
    assert texts == ["New SSH session…", "New serial session…",
                     "Save a session (without connecting)…", *shells, *admin,
                     "Set up SSH server on this PC…"]
    assert rows[2].shortcut().toString() == "Ctrl+N"
    assert rows[3].shortcut().toString() == "Ctrl+Shift+L"
    assert window._new_button.menu() is window._new_menu
    names = set(window.named_actions)
    assert "camera" not in names
    assert {"session", "local", "sftp", "logs", "split", "log_dock", "ssh_server",
            "settings", "help"} <= names
    menus = [entry.text().replace("&", "") for entry in window.menuBar().actions()]
    assert menus == ["File", "Edit", "View", "Session", "Themes", "Help"]


def test_save_a_session_does_not_connect(window, monkeypatch):
    from shellcentral.gui import main_window as module

    class Dialog:
        rb = {}

        def __init__(self, *_a, **_k):
            pass

        def exec(self):
            return module.QDialog.Accepted

        def deleteLater(self):
            pass

        def result_session(self):
            return {"name": "saved-only", "type": "ssh", "host": "10.0.0.8"}

        def password_value(self):
            return ""

        def jump_password_value(self):
            return ""
    monkeypatch.setattr(module, "SessionDialog", Dialog)
    opened = []
    monkeypatch.setattr(window, "open_selected", lambda: opened.append(True))
    try:
        window._act_save_session.trigger()
        assert window.store.exists("saved-only") and opened == []
        assert window._selected_name() == "saved-only"
    finally:
        window.store.delete("saved-only")


def test_quick_connect_reads_what_was_typed():
    from shellcentral.gui.main_window import quick_connect_fields as fields
    assert fields("myuser@10.0.0.5:2222") == {"prefer_type": "ssh", "prefill_user": "myuser",
                                              "prefill_host": "10.0.0.5", "prefill_port": 2222}
    assert fields("target-ecu") == {"prefer_type": "ssh", "prefill_host": "target-ecu"}
    assert fields("com3") == {"prefer_type": "serial", "prefill_device": "COM3"}
    assert fields("/dev/ttyUSB0") == {"prefer_type": "serial",
                                      "prefill_device": "/dev/ttyUSB0"}


def test_quick_connect_opens_a_saved_session_by_its_name(window, monkeypatch):
    window.store.save({"name": "by-name", "type": "ssh", "host": "10.0.0.9"})
    opened, made = [], []
    monkeypatch.setattr(window, "open_session_named", lambda name: opened.append(name))
    monkeypatch.setattr(window, "new_session", lambda *a, **k: made.append(k))
    try:
        window.refresh_sessions()
        window.quick.setText("by-name")
        window._quick_enter()
        assert opened == ["by-name"] and made == []
        window.quick.setText("myuser@10.9.9.9")              # matches nothing saved
        window._quick_enter()
        assert made and made[-1]["prefill_host"] == "10.9.9.9"
    finally:
        window.store.delete("by-name")


def test_compact_layout_reaches_every_page_and_is_remembered(window):
    from shellcentral.gui import settings
    from shellcentral.gui.session_tabs import COMPACT_ROW_HEIGHT, ROW_HEIGHT
    page = _Page()
    window._host_session_widget(page, "fake", name="fake")
    assert page.compact is False and window._tab_row.height() == ROW_HEIGHT
    window._density_act.trigger()                            # View › Layout › Compact
    try:
        assert page.compact is True and settings.get("compact_ribbon") is True
        assert window._tab_row.height() == COMPACT_ROW_HEIGHT
        assert window._density_act.isChecked() and not window._standard_act.isChecked()
        late = _Page("late")
        window._host_session_widget(late, "late", name="late")
        assert late.compact is True                          # a new tab follows
        window._close_session_widget(late)
    finally:
        window._standard_act.trigger()
    assert page.compact is False and settings.get("compact_ribbon") is False
    window._close_session_widget(page)


def test_the_work_area_shows_only_the_tabs_and_the_page(window):
    window.toggle_sidebar(True)
    window.toggle_work_area(True)
    try:
        assert window.menuBar().isHidden() and window.statusBar().isHidden()
        assert not window._sessions_handle.isVisible() and window._tab_row.isVisible()
        assert window._work_act.isChecked() and window._tab_row.work_button.isChecked()
    finally:
        window.toggle_work_area(False)
    assert not window.menuBar().isHidden() and not window.statusBar().isHidden()
    assert window.sidebar_shown()                            # what showed, comes back
    assert not window._work_act.isChecked()


def test_the_log_is_hidden_and_its_chip_counts_errors(window):
    assert window._log_dock.isHidden()
    assert window._log_chip.text() == "Log"
    window.log_panel.append("[ERROR] something failed")
    window.log_panel.append("[OK] something worked")
    window.log_panel.append("[ERROR] something else failed")
    assert window._log_chip.text() == "Log · 2 errors"
    window._log_chip.click()
    assert not window._log_dock.isHidden() and window._log_chip.text() == "Log"
    window.log_panel.append("[ERROR] seen as it happens")
    assert window._log_chip.text() == "Log"                  # shown: nothing to count
    window._log_chip.click()
    assert window._log_dock.isHidden()


def test_a_tab_shows_its_kind_and_its_state(window):
    page = _Page("dot")
    window._host_session_widget(page, "dot", name="dot", tone="green")
    try:
        assert window._states.get(page) is None              # no connection of its own
        window._set_state(page, "busy")
        assert window._states[page] == "busy"
        index = window.tabs.indexOf(page)
        assert not window.tabs.tabIcon(index).isNull()
        assert window.tabs._tone_at(index) == "green"
    finally:
        window._close_session_widget(page)
    assert page not in window._states


def test_a_page_bar_mirrors_its_pages(qapp):
    from shellcentral.gui.page_bar import (COMPACT_WIDTH, STANDARD_WIDTH, PageBar,
                                           PageTabs)
    tabs = PageTabs()
    bar = PageBar(tabs)
    try:
        for name in ("Terminal", "SFTP", "Logs"):
            tabs.addTab(QWidget(), name)
        assert [b.property("label") for b in bar.buttons()] == ["Terminal", "SFTP", "Logs"]
        assert bar.buttons()[0].isChecked()
        bar.buttons()[2].click()
        assert tabs.currentIndex() == 2 and bar.buttons()[2].isChecked()
        tabs.insertTab(2, QWidget(), "SFTP 2")
        assert [b.property("label") for b in bar.buttons()] == ["Terminal", "SFTP", "SFTP 2",
                                                               "Logs"]
        tabs.removeTab(2)
        assert len(bar.buttons()) == 3
        assert not tabs.tabBar().isVisible()                 # the bar shows the pages
        bar.set_compact(True)
        assert bar.width() == COMPACT_WIDTH and bar.buttons()[0].text() == "Terminal"
        assert bar.buttons()[0].toolButtonStyle() == Qt.ToolButtonIconOnly
        bar.set_compact(False)
        assert bar.width() >= STANDARD_WIDTH                 # (a wide stand-in test font)
    finally:
        bar.deleteLater()
        tabs.deleteLater()


def test_the_intro_is_three_lines_and_leaves_chips_out_when_narrow():
    import re
    from shellcentral.gui import intro
    chips = intro.ssh_chips({"name": "target-ecu", "host": "10.0.0.12", "port": 22,
                             "user": "myuser", "use_jump": True, "jhost": "10.0.0.5"},
                            "Linux")

    def lines(columns):
        text = intro.build(chips, columns)
        plain = re.sub(r"\x1b\[[0-9;]*m", "", text)
        assert plain.endswith("\r\n") and not plain.endswith("\r\n\r\n")
        return plain[:-2].split("\r\n")

    wide = lines(140)
    assert len(wide) == 3 and "NikShBridge" in wide[0] and "toolkit" in wide[2]
    assert all(len(line) == len(wide[0]) for line in wide)   # a closed frame
    for part in ("SSH session", "target-ecu", "myuser@10.0.0.12:22", "Linux", "via 10.0.0.5"):
        assert part in wide[1]
    narrow = lines(60)
    assert len(narrow) == 3 and all(len(line) <= 60 for line in narrow)
    assert "SSH session" in narrow[1] and "via 10.0.0.5" not in narrow[1]


def test_a_host_that_hides_the_sessions_gets_no_handle(qapp):
    from shellcentral.gui.main_window import MainWindow, WindowOptions
    holder = QWidget()
    win = MainWindow(holder, WindowOptions(embedded=True, sidebar=False, home=False))
    holder.show()
    try:
        assert not win.sidebar_shown() and not win._sessions_handle.isVisible()
        assert not win._sidebar_act.isEnabled()
        win.toggle_sidebar(True)                              # nothing: the host's choice
        assert not win.sidebar_shown()
        win.set_chrome(sidebar=True)
        assert win._sessions_handle.isVisible() and win._sidebar_act.isEnabled()
        win.set_chrome(ribbon=False)
        assert not win._ribbon.isVisible() and not win._new_button.isVisible()
    finally:
        holder.hide()
        win.deleteLater()
        holder.deleteLater()
        qt_pump(50)


# --------------------------------------------------------------------------- #
# The Files tab
# --------------------------------------------------------------------------- #
@pytest.fixture()
def browser(qapp, ssh, ssh_server, tmp_path):
    from shellcentral.gui.file_browser import FileBrowser
    root = ssh_server.root
    (root / "docs").mkdir()
    (root / "docs" / "inner.txt").write_text("inner")
    (root / "tmp").mkdir()
    (root / "alpha.txt").write_text("alpha")
    local = tmp_path / "pc"
    (local / "folder").mkdir(parents=True)
    (local / "note.txt").write_text("note")
    widget = FileBrowser(ssh)
    widget.resize(1200, 600)
    widget.show()
    assert widget.local.navigate(str(local))
    assert wait_until(lambda: not widget.busy and not widget.local._loading
                      and widget.remote.tree.topLevelItemCount() > 1)
    widget.local_dir = local
    widget.root = root
    yield widget
    widget.close_browser()
    widget.deleteLater()
    qt_pump(50)


def settle(browser):
    assert wait_until(lambda: not browser.busy and not browser.local._loading
                      and not browser.local._pasting)
    qt_pump(30)


OPS = ["New folder", "New file", "Open", "Edit", "Copy", "Paste", "Rename", "Delete"]


def test_both_panes_have_turboadbs_buttons_with_icons(browser):
    for pane in (browser.local, browser.remote):
        assert list(pane.ops_buttons) == OPS
        assert all(not b.icon().isNull() for b in pane.ops_buttons.values())
        assert pane.ops_buttons["Delete"].property("role") == "danger"
        assert pane.ops_buttons["Copy"].property("role") == "ghost"


def test_the_button_row_wraps_rather_than_widen_the_pane(qapp):
    from shellcentral.gui.widgets import ops_row
    row, buttons = ops_row([(name, lambda: None, "") for name in OPS[:-1]], lambda: None)
    layout = row.layout()
    wide = sum(b.sizeHint().width() for b in buttons)
    assert row.minimumSizeHint().width() < wide / 3
    assert layout.heightForWidth(200) > layout.heightForWidth(wide + 200)


def test_a_standalone_remote_browser_keeps_download_and_upload(qapp, ssh):
    from shellcentral.gui.sftp_browser import SftpBrowser
    pane = SftpBrowser(ssh)
    try:
        assert list(pane.ops_buttons) == ["New folder", "New file", "Edit", "Rename",
                                          "Download…", "Upload…", "Delete"]
    finally:
        pane.close_browser()
        pane.deleteLater()


def test_transfers_show_only_once_there_are_some(browser):
    assert browser.panel.isHidden()
    select(browser.local.view, "note.txt")
    assert browser.upload() == 1
    settle(browser)
    assert wait_until(lambda: not browser.panel.isHidden())
    browser.panel._clear_finished()
    assert wait_until(lambda: browser.panel.isHidden())


def test_local_new_file_never_replaces_one(browser):
    pane = browser.local
    assert pane.do_new_file("fresh.cfg")
    assert (browser.local_dir / "fresh.cfg").read_bytes() == b""
    assert not pane.do_new_file("note.txt")
    assert (browser.local_dir / "note.txt").read_text() == "note"
    assert not pane.do_new_file("..")
    assert not pane.do_new_file(os.path.join("folder", "x"))


def test_local_edit_saves_and_asks_before_overwriting_a_change(browser, answer):
    pane = browser.local
    select(pane.view, "note.txt")
    dialog = pane.edit_selected()
    try:
        assert wait_until(lambda: dialog._loaded)
        assert dialog.edit.toPlainText() == "note"
        dialog.edit.setPlainText("note, edited")
        dialog.edit.document().setModified(True)     # (as typing does)
        dialog.save()
        assert wait_until(lambda: not dialog._saving and not dialog.has_unsaved_changes())
        assert (browser.local_dir / "note.txt").read_text() == "note, edited"
        # another program changes it: the save asks first
        (browser.local_dir / "note.txt").write_text("someone else's")
        os.utime(browser.local_dir / "note.txt", (1, 1))
        dialog.edit.setPlainText("mine")
        dialog.edit.document().setModified(True)
        answer.value = QMessageBox.No
        dialog.save()
        assert wait_until(lambda: answer.asked)
        assert (browser.local_dir / "note.txt").read_text() == "someone else's"
        assert dialog.has_unsaved_changes()
    finally:
        dialog.discard()
        dialog.close()
    select(pane.view, "folder")
    assert pane.edit_selected() is None              # a folder is not edited


def test_local_copy_paste_names_copies_and_refuses_a_folder_into_itself(browser, answer):
    pane = browser.local
    select(pane.view, "note.txt")
    pane.copy_selected()
    assert browser.clipboard == ("local", [str(browser.local_dir / "note.txt")])
    assert browser.paste_local() == 1                # into its own folder
    settle(browser)
    assert (browser.local_dir / "note - Copy.txt").read_text() == "note"
    assert browser.paste_local() == 1
    settle(browser)
    assert (browser.local_dir / "note - Copy (2).txt").read_text() == "note"
    # into another folder: the same name
    pane.navigate(str(browser.local_dir / "folder"))
    settle(browser)
    assert browser.paste_local() == 1
    settle(browser)
    assert (browser.local_dir / "folder" / "note.txt").read_text() == "note"
    # again: it is there — "No" pastes nothing
    answer.value = QMessageBox.No
    assert browser.paste_local() == 0 and answer.asked
    # a folder into itself
    pane.navigate(str(browser.local_dir))
    settle(browser)
    select(pane.view, "folder")
    pane.copy_selected()
    pane.navigate(str(browser.local_dir / "folder"))
    settle(browser)
    assert browser.paste_local() == 0
    assert "into itself" in pane.status.text()
    assert not (browser.local_dir / "folder" / "folder").exists()


def test_a_folder_pasted_beside_itself_is_copied_whole(browser):
    (browser.local_dir / "folder" / "sub").mkdir()
    (browser.local_dir / "folder" / "sub" / "deep.txt").write_text("deep")
    pane = browser.local
    select(pane.view, "folder")
    pane.copy_selected()
    assert browser.paste_local() == 1
    settle(browser)
    assert (browser.local_dir / "folder - Copy" / "sub" / "deep.txt").read_text() == "deep"


def test_remote_new_file_never_replaces_one(browser):
    remote = browser.remote
    assert remote.do_new_file("fresh.cfg")
    settle(browser)
    assert (browser.root / "fresh.cfg").read_bytes() == b""
    assert "fresh.cfg" in names(remote.tree)
    assert not remote.do_new_file("alpha.txt")       # in the listing
    assert (browser.root / "alpha.txt").read_text() == "alpha"


def test_remote_copy_paste_copies_on_the_remote_host(browser, answer):
    from shellcentral.gui import transfer_log as tl
    remote = browser.remote
    select(remote.tree, "alpha.txt")
    browser.copy_remote()
    assert browser.clipboard == ("remote", [("/alpha.txt", False)])
    assert browser.paste_remote() == 1               # into its own folder
    settle(browser)
    assert (browser.root / "alpha - Copy.txt").read_text() == "alpha"
    assert wait_until(lambda: "alpha - Copy.txt" in names(remote.tree))
    item = browser.transfers.items()[-1]
    assert item.kind == "copy" and item.status == tl.DONE
    # a folder, into another folder
    select(remote.tree, "docs")
    browser.copy_remote()
    assert remote.navigate("/tmp")
    settle(browser)
    assert browser.paste_remote() == 1
    settle(browser)
    assert (browser.root / "tmp" / "docs" / "inner.txt").read_text() == "inner"
    # and never into itself
    assert remote.navigate("/docs")
    settle(browser)
    browser.clipboard = ("remote", [("/docs", True)])
    assert browser.paste_remote() == 0
    assert "into itself" in remote.status.text()


def test_paste_across_the_panes_uploads_and_downloads(browser, answer):
    select(browser.local.view, "note.txt")
    browser.local.copy_selected()
    assert browser.paste_remote() == 1
    settle(browser)
    assert (browser.root / "note.txt").read_text() == "note"
    select(browser.remote.tree, "alpha.txt")
    browser.copy_remote()
    assert browser.paste_local() == 1
    settle(browser)
    assert (browser.local_dir / "alpha.txt").read_text() == "alpha"


def test_the_lists_claim_ctrl_c_and_ctrl_v_over_a_hosts_shortcut(browser):
    """No QShortcut of ours on Copy / Paste: a window-wide one of an embedding
    application would make the key ambiguous, and Qt fires neither. The list
    claims the key while it has the keyboard instead."""
    from PySide6.QtGui import QShortcut
    host = []
    QShortcut(QKeySequence(QKeySequence.Copy), browser, activated=lambda: host.append(1),
              context=Qt.WindowShortcut)
    browser.activateWindow()
    QApplication.setActiveWindow(browser)
    copy = QKeySequence(QKeySequence.Copy)
    for view in (browser.local.view, browser.remote.tree):
        assert not [s for s in view.findChildren(QShortcut) if s.key() == copy]
        override = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_C, Qt.ControlModifier)
        assert view.event(override) and override.isAccepted()
    select(browser.local.view, "note.txt")
    browser.local.view.setFocus()
    QTest.keyClick(browser.local.view, Qt.Key_C, Qt.ControlModifier)
    assert browser.clipboard == ("local", [str(browser.local_dir / "note.txt")])
    select(browser.remote.tree, "alpha.txt")
    browser.remote.tree.setFocus()
    QTest.keyClick(browser.remote.tree, Qt.Key_C, Qt.ControlModifier)
    assert browser.clipboard == ("remote", [("/alpha.txt", False)])
    assert host == []
    for view in (browser.local.view, browser.remote.tree):
        keys = {s.key().toString() for s in view.findChildren(QShortcut)}
        assert {"F4", "Shift+Del"} <= keys


def test_open_copies_a_remote_file_and_sends_its_saves_back(browser, monkeypatch, answer):
    from shellcentral.gui import file_open
    opened = []
    monkeypatch.setattr(file_open, "how_to_open", lambda name: (file_open.OPEN, ""))
    monkeypatch.setattr(file_open, "start", lambda path: opened.append(path) or True)
    select(browser.remote.tree, "alpha.txt")
    copy = browser.open_remote()
    assert copy is not None
    assert wait_until(lambda: opened)
    assert opened == [copy.local]
    with open(copy.local, encoding="utf-8") as fh:
        assert fh.read() == "alpha"
    # the app saves it: it goes back to the remote file
    with open(copy.local, "w", encoding="utf-8") as fh:
        fh.write("alpha, saved on this PC")
    browser._copies.check()                          # changed…
    browser._copies.check()                          # …and settled: saved
    assert wait_until(lambda: alpha(browser)
                      == "alpha, saved on this PC")
    assert wait_until(lambda: not copy.saving)
    assert not answer.asked
    # changed on the remote meanwhile: asked first, "No" leaves it
    (browser.root / "alpha.txt").write_text("changed over there")
    os.utime(browser.root / "alpha.txt", (1, 1))
    with open(copy.local, "w", encoding="utf-8") as fh:
        fh.write("second save")
    answer.value = QMessageBox.No
    browser._copies.check()
    browser._copies.check()
    assert wait_until(lambda: answer.asked)
    assert wait_until(lambda: not copy.saving)
    assert (browser.root / "alpha.txt").read_text() == "changed over there"


def test_open_refuses_programs_and_edits_scripts(browser, monkeypatch):
    (browser.root / "tool.exe").write_bytes(b"MZ")
    (browser.root / "run.sh").write_text("echo hi")
    browser.remote.refresh()
    settle(browser)
    edited = []
    monkeypatch.setattr(browser.remote, "edit_entry", lambda entry: edited.append(entry.name))
    select(browser.remote.tree, "tool.exe")
    assert browser.open_remote() is None
    assert "program" in browser.remote.status.text()
    assert len(browser.transfers) == 0
    select(browser.remote.tree, "run.sh")
    browser.open_remote()
    assert edited == ["run.sh"] and len(browser.transfers) == 0
    select(browser.remote.tree, "docs")
    browser.open_remote()                            # a folder is entered
    assert wait_until(lambda: browser.remote.cwd == "/docs")


def _put(browser, name, data):
    (browser.root / name).write_bytes(data)
    browser.remote.refresh()
    settle(browser)
    assert wait_until(lambda: name in browser.remote._entries)
    return browser.remote._entries[name]


def test_a_double_clicked_picture_opens_in_its_app_not_the_editor(browser, monkeypatch):
    """The bench (a head unit's QNX): a PNG double-clicked in the Files tab
    went to the text editor, which only said it "looks like a binary file"."""
    from shellcentral.gui import file_open
    entry = _put(browser, "logo.png", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
    opened, edited = [], []
    monkeypatch.setattr(file_open, "how_to_open", lambda name: (file_open.OPEN, ""))
    monkeypatch.setattr(file_open, "start", lambda path: opened.append(path) or True)
    monkeypatch.setattr(browser.remote, "edit_entry", lambda e: edited.append(e.name))
    browser.remote._open_file(entry)
    assert wait_until(lambda: opened) and edited == []
    with open(opened[0], "rb") as fh:
        assert fh.read().startswith(b"\x89PNG")
    assert file_open.is_binary_document("Photo.JPG") and file_open.is_binary_document("a.pdf")
    assert not file_open.is_binary_document("notes.txt")
    assert not file_open.is_binary_document("Makefile")


def test_a_double_clicked_text_file_opens_in_the_editor(browser, monkeypatch):
    edited = []
    monkeypatch.setattr(browser.remote, "edit_entry", lambda e: edited.append(e.name))
    browser.remote._open_file(browser.remote._entries["alpha.txt"])
    assert edited == ["alpha.txt"] and len(browser.transfers) == 0


def test_a_file_the_editor_finds_binary_opens_in_its_app(browser, monkeypatch):
    """No extension says what it is (common on a target): the editor reads it,
    finds it is not text, and hands it to its app on this PC."""
    from shellcentral.gui import file_open
    entry = _put(browser, "splash", b"\0\1\2 not text")
    opened = []
    monkeypatch.setattr(file_open, "how_to_open", lambda name: (file_open.OPEN, ""))
    monkeypatch.setattr(file_open, "start", lambda path: opened.append(path) or True)
    dialog = browser.remote._open_file(entry)
    assert dialog is not None                        # the editor, first
    assert wait_until(lambda: opened, 20)
    assert os.path.basename(opened[0]) == "splash"


def test_a_binary_file_no_app_opens_says_so_once(browser, monkeypatch):
    """Not text, and no app on this PC for it: one message, no loop between
    the editor and the app."""
    from shellcentral.gui import file_open
    entry = _put(browser, "blob.bin", b"\0" * 64)
    asked = []
    monkeypatch.setattr(file_open, "how_to_open",
                        lambda name: asked.append(name) or (file_open.EDIT, "no app"))
    browser.remote._open_file(entry)
    assert wait_until(lambda: "download it" in browser.remote.status.text(), 20)
    qt_pump(300)
    assert asked == ["blob.bin"] and len(browser.transfers) == 0


def test_remote_rows_get_icons_by_kind():
    import stat as st
    from shellcentral.gui.sftp_browser import kind_glyph
    assert kind_glyph("docs", True) == ("folder", "amber")
    assert kind_glyph("lib", True, True) == ("link", "teal")
    assert kind_glyph("photo.JPG", False) == ("image", "purple")
    assert kind_glyph("app.log", False) == ("file", "blue")
    assert kind_glyph("fw.tar.gz", False) == ("file", "orange")
    assert kind_glyph("ttyS0", False, ftype=st.S_IFCHR) == ("chip", "dim")
    assert kind_glyph("blob", False) == ("file", "dim")


def test_copies_are_named_as_explorer_names_them():
    from shellcentral.gui.sftp_browser import copy_name
    assert copy_name("notes.txt", set()) == "notes - Copy.txt"
    assert copy_name("notes.txt", {"notes - Copy.txt"}) == "notes - Copy (2).txt"
    assert copy_name("my.dir", set(), is_dir=True) == "my.dir - Copy"
    assert copy_name(".bashrc", set()) == ".bashrc - Copy"
    assert copy_name("A.txt", {"a - copy.txt"}, fold=str.casefold) == "A - Copy (2).txt"


def test_a_copy_has_its_own_labels_in_the_history():
    from shellcentral.gui import transfer_log as tl
    log = tl.TransferLog()
    item_id = log.add("copy", "/srv/a - Copy.txt", "/srv/a.txt")
    log.start(item_id)
    log.finish(item_id, tl.DONE, size=5)
    item = log.get(item_id)
    assert tl.DIRECTION_LABELS[item.kind] == "Remote → Remote"
    assert tl.past_tense(item).startswith("Copied a - Copy.txt")
    assert "Remote → Remote" in log.report()


def test_programs_are_never_opened_and_scripts_are_edited():
    from shellcentral.gui import file_open
    assert file_open.how_to_open("setup.exe")[0] == file_open.REFUSE
    assert file_open.how_to_open("flash.apk")[0] == file_open.REFUSE
    assert file_open.how_to_open("start.sh")[0] == file_open.EDIT
    assert file_open.how_to_open("Makefile")[0] == file_open.EDIT     # no app for it


def test_an_application_wide_sheet_keeps_flat_pane_buttons(qapp):
    from shellcentral.gui import theme
    sheet = theme.stylesheet("dark")
    assert 'QPushButton#paneOp[role="ghost"] {' in sheet
    assert "QSplitter#filePanes::handle" in sheet
    for part in ("QWidget#tabRow", "QFrame#pageBar", "QFrame#sessionsPanel",
                 "QFrame#startCard", "QToolButton#statusChip"):
        assert part in sheet
    QApplication.processEvents()


# --------------------------------------------------------------------------- #
# What the review of the above found
# --------------------------------------------------------------------------- #
def _opened(browser, monkeypatch):
    from shellcentral.gui import file_open
    opened = []
    monkeypatch.setattr(file_open, "how_to_open", lambda name: (file_open.OPEN, ""))
    monkeypatch.setattr(file_open, "start", lambda path: opened.append(path) or True)
    select(browser.remote.tree, "alpha.txt")
    copy = browser.open_remote()
    assert wait_until(lambda: opened)
    return copy


def _save(browser, copy, text):
    with open(copy.local, "w", encoding="utf-8") as fh:
        fh.write(text)
    browser._copies.check()
    browser._copies.check()


def test_a_save_waiting_on_a_dropped_look_up_is_sent_after_a_reconnect(browser, monkeypatch):
    copy = _opened(browser, monkeypatch)
    real = browser.remote.stamp_of
    held = []
    monkeypatch.setattr(browser.remote, "stamp_of",
                        lambda path, done, fail: held.append(path) or True)
    _save(browser, copy, "saved while the link died")
    assert held and copy.saving                  # its look-up never answers
    monkeypatch.setattr(browser.remote, "stamp_of", real)
    browser.remote.rebound.emit()                # the reconnect: asked again
    assert wait_until(lambda: alpha(browser) == "saved while the link died")
    assert wait_until(lambda: not copy.saving)


def test_a_cancelled_save_back_is_reported_and_the_next_one_goes(browser, monkeypatch, tmp_path):
    from shellcentral.gui import sftp_browser as sb
    copy = _opened(browser, monkeypatch)
    original = sb._TransferThread._download

    def held(self, sftp, remote, local):         # until cancelled
        while True:
            self._check()
            time.sleep(0.02)
    monkeypatch.setattr(sb._TransferThread, "_download", held)
    browser.remote.queue_download("/docs/inner.txt", str(tmp_path / "inner.txt"))
    _save(browser, copy, "queued behind the big one")
    assert wait_until(lambda: browser._sending)  # its upload waits in the queue
    said = []
    browser.notify.connect(lambda text, kind: said.append(text))
    browser.remote.cancel_transfer()
    assert wait_until(lambda: not copy.saving)
    assert any("NOT sent" in text for text in said), said
    assert wait_until(lambda: not browser.busy)
    monkeypatch.setattr(sb._TransferThread, "_download", original)
    _save(browser, copy, "the next save")
    assert wait_until(lambda: alpha(browser) == "the next save")


def test_keeping_the_remote_change_asks_again_at_the_next_save(browser, monkeypatch, answer):
    copy = _opened(browser, monkeypatch)
    (browser.root / "alpha.txt").write_text("changed over there")
    os.utime(browser.root / "alpha.txt", (1, 1))
    answer.value = QMessageBox.No
    _save(browser, copy, "first")
    assert wait_until(lambda: len(answer.asked) == 1 and not copy.saving)
    _save(browser, copy, "second")
    assert wait_until(lambda: len(answer.asked) == 2 and not copy.saving)
    assert (browser.root / "alpha.txt").read_text() == "changed over there"


def test_a_remote_copy_never_writes_its_own_source_in_place(browser, monkeypatch, answer):
    from test_fixes_round2_core import _report_link_counts
    from shellcentral.gui import transfer_log as tl
    root = browser.root
    (root / "data.bin").write_bytes(b"precious")
    try:
        os.link(str(root / "data.bin"), str(root / "docs" / "data.bin"))
    except (OSError, NotImplementedError):
        pytest.skip("this file system cannot make hard links")
    _report_link_counts(monkeypatch)
    browser.remote.refresh()
    settle(browser)
    select(browser.remote.tree, "data.bin")
    browser.copy_remote()
    assert browser.remote.navigate("/docs")
    settle(browser)
    assert browser.paste_remote() == 1                # "Replace?" — Yes
    settle(browser)
    assert (root / "data.bin").read_bytes() == b"precious"
    assert (root / "docs" / "data.bin").read_bytes() == b"precious"
    item = browser.transfers.items()[-1]
    assert item.status == tl.FAILED and "hard links" in item.error


def test_local_edit_through_a_link_edits_the_file(browser):
    target = browser.local_dir / "real.txt"
    target.write_text("real")
    link = browser.local_dir / "link.txt"
    try:
        os.symlink(str(target), str(link))
    except (OSError, NotImplementedError):
        pytest.skip("cannot make symbolic links here")
    from shellcentral.gui.remote_edit import read_local_text, write_local_text
    loaded = read_local_text(str(link))
    write_local_text(str(link), b"edited", stamp=loaded.stamp, mode=loaded.mode)
    assert os.path.islink(str(link))
    assert target.read_text() == "edited"


def test_hosted_only_ctrl_shift_b_and_not_while_the_host_hides_the_list(qapp):
    from shellcentral.gui.main_window import MainWindow, WindowOptions
    holder = QWidget()
    win = MainWindow(holder, WindowOptions(embedded=True, home=False))
    try:
        keys = [k.toString() for k in win._sidebar_act.shortcuts()]
        assert keys == ["Ctrl+Shift+B"]
        win.set_chrome(sidebar=False)
        assert not win._sidebar_act.isEnabled()
        win.set_chrome(sidebar=True)
        assert win._sidebar_act.isEnabled()
    finally:
        win.deleteLater()
        holder.deleteLater()
        qt_pump(50)


def test_remote_new_file_folds_case_where_the_remote_does(browser, monkeypatch):
    monkeypatch.setattr(browser.remote, "remote_ignores_case", lambda: True)
    assert not browser.remote.do_new_file("ALPHA.TXT")
    assert "already exists" in browser.remote.status.text()


def test_windows_names_with_a_colon_are_refused(browser, monkeypatch):
    from shellcentral.gui import file_browser
    monkeypatch.setattr(file_browser, "_WINDOWS", True)
    for name in ("C:x", "note.txt:hidden", "a|b"):
        assert not browser.local.do_new_file(name)
        assert not browser.local.do_new_folder(name)


def test_the_white_delete_glyph_shows_on_a_light_button(qapp):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage, QPainter
    from shellcentral.gui import glyphs
    image = QImage(QSize(32, 32), QImage.Format_ARGB32)
    image.fill(QColor("#f0f0f0"))
    painter = QPainter(image)
    glyphs.icon("trash", "on-danger").paint(painter, 0, 0, 32, 32)
    painter.end()
    dark = sum(1 for x in range(32) for y in range(32)
               if QColor(image.pixel(x, y)).lightness() < 200)
    assert dark >= 20, "the trash can vanished on a light button"


def test_opened_copies_go_where_the_environment_says(monkeypatch, tmp_path):
    from shellcentral.gui import file_open
    monkeypatch.setenv("SHELLCENTRAL_OPENED_DIR", str(tmp_path / "copies"))
    folder = file_open.new_copy_folder()
    assert os.path.dirname(folder) == str(tmp_path / "copies")


def test_a_save_not_checked_afterwards_asks_before_the_next(browser, monkeypatch, answer):
    copy = _opened(browser, monkeypatch)
    real = browser.remote.stamp_of
    calls = []

    def flaky(path, done, fail):                  # the look-up after the upload fails
        calls.append(path)
        if len(calls) == 2:
            fail("the remote host did not answer")
            return True
        return real(path, done, fail)
    monkeypatch.setattr(browser.remote, "stamp_of", flaky)
    _save(browser, copy, "first")
    assert wait_until(lambda: len(calls) >= 2 and not copy.saving)
    assert (browser.root / "alpha.txt").read_text() == "first"
    answer.value = QMessageBox.No
    _save(browser, copy, "second")
    assert wait_until(lambda: answer.asked and not copy.saving)
    assert "could not look" in answer.asked[0][1]
    assert (browser.root / "alpha.txt").read_text() == "first"


def test_a_folder_copy_skips_a_file_it_may_not_replace_and_goes_on(browser, monkeypatch,
                                                                    answer):
    from test_fixes_round2_core import _report_link_counts
    root = browser.root
    (root / "tree").mkdir()
    (root / "tree" / "a.bin").write_bytes(b"aaa")
    (root / "tree" / "b.bin").write_bytes(b"bbb")
    (root / "tmp" / "tree").mkdir()
    try:
        os.link(str(root / "tree" / "a.bin"), str(root / "tmp" / "tree" / "a.bin"))
    except (OSError, NotImplementedError):
        pytest.skip("this file system cannot make hard links")
    _report_link_counts(monkeypatch)
    browser.remote.refresh()
    settle(browser)
    browser.clipboard = ("remote", [("/tree", True)])
    assert browser.remote.navigate("/tmp")
    settle(browser)
    assert browser.paste_remote() == 1             # "Replace? (merged)" — Yes
    settle(browser)
    assert (root / "tree" / "a.bin").read_bytes() == b"aaa"
    assert (root / "tmp" / "tree" / "b.bin").read_bytes() == b"bbb"
    item = browser.transfers.items()[-1]
    assert item.status == "done" and "skipped" in item.error


def test_a_retried_open_still_opens(browser, monkeypatch):
    from shellcentral.gui import file_open
    opened = []
    monkeypatch.setattr(file_open, "how_to_open", lambda name: (file_open.OPEN, ""))
    monkeypatch.setattr(file_open, "start", lambda path: opened.append(path) or True)
    (browser.root / "late.txt").write_text("late")
    browser.remote.refresh()
    settle(browser)
    select(browser.remote.tree, "late.txt")
    (browser.root / "late.txt").unlink()           # gone before it is copied
    copy = browser.open_remote()
    assert wait_until(lambda: not browser.busy)
    assert not opened and browser.transfers.items()[-1].status == "failed"
    (browser.root / "late.txt").write_text("late")
    browser.panel.refresh()
    browser.panel._retry_failed()
    assert wait_until(lambda: opened == [copy.local])


def test_reserved_windows_names_are_refused(browser, monkeypatch):
    from shellcentral.gui import file_browser
    monkeypatch.setattr(file_browser, "_WINDOWS", True)
    for name in ("NUL", "con.txt", "COM1", "trailing."):
        assert not browser.local.do_new_file(name), name
    assert browser.local.do_new_file("console.txt")


def test_only_folders_made_for_opened_files_are_tidied(monkeypatch, tmp_path):
    from shellcentral.gui import file_open
    monkeypatch.setenv("SHELLCENTRAL_OPENED_DIR", str(tmp_path))
    ours = file_open.new_copy_folder()
    theirs = tmp_path / "keep-me"
    theirs.mkdir()
    for path in (ours, str(theirs)):
        os.utime(path, (1, 1))
    file_open.forget_old_copies()
    assert not os.path.exists(ours) and theirs.is_dir()


# --------------------------------------------------------------------------- #
# 2.6.0: the Files tab as TurboADB's, also embedded in a host's own look
# --------------------------------------------------------------------------- #
def _solid(color, side=16):
    from PySide6.QtGui import QColor, QImage
    image = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor(color))
    return image


def test_remote_rows_get_the_systems_icon_by_type(qapp, ssh, ssh_server, tmp_path,
                                                   monkeypatch):
    """As on TurboADB's device pane: a remote folder gets the system's folder
    icon and a file its type's, looked up by extension on a thread of their own
    (a remote file does not exist here); the ".." row keeps its arrow."""
    from shellcentral.gui import file_icons
    from shellcentral.gui.file_browser import FileBrowser
    from shellcentral.gui.shell_icons import ShellIcons
    colours = {".txt": "#00aa00", "": "#0000aa"}
    asked = []

    def lookup(path, attributes, flags):
        asked.append(path)
        if attributes & 0x10:                       # the folder icon
            return [_solid("#aa0000")]
        return [_solid(colours.get(os.path.splitext(path)[1], "#555555"))]
    shell = ShellIcons(qapp, lookup=lookup)
    monkeypatch.setattr(file_icons, "_shared",
                        file_icons.FileIcons(native=True, shell=shell))
    root = ssh_server.root
    (root / "docs").mkdir()
    (root / "alpha.txt").write_text("alpha")
    (root / "README").write_text("readme")
    widget = FileBrowser(ssh)
    widget.show()
    try:
        tree = widget.remote.tree

        def colour_of(name):
            for i in range(tree.topLevelItemCount()):
                it = tree.topLevelItem(i)
                if it.data(0, Qt.UserRole) == name:
                    return it.icon(0).pixmap(16, 16).toImage().pixelColor(8, 8).name()
            return None
        assert wait_until(lambda: colour_of("alpha.txt") == "#00aa00"
                          and colour_of("docs") == "#aa0000"
                          and colour_of("README") == "#0000aa")
        assert colour_of("..") not in ("#00aa00", "#aa0000", "#0000aa", "#555555")
        # by extension, in a folder that does not exist: never a file of this PC
        assert asked and set(asked) <= {"folder", "x.txt", "x"}
        assert not widget.remote._icon_wait
    finally:
        widget.close_browser()
        widget.deleteLater()
        shell.stop()
        qt_pump(50)


def test_a_row_waits_with_its_glyph_and_takes_the_icon_when_it_comes(qapp):
    from PySide6.QtGui import QIcon
    from shellcentral.gui import file_icons

    class Shell:
        changed = None

        def __init__(self):
            self.icons = {}

        def folder(self, ask=True):
            return self.icons.get("folder")

        def type_icon(self, ext, ask=True):
            return self.icons.get(ext)

        def new_batch(self):
            pass
    shell = Shell()
    icons = file_icons.FileIcons(native=True, shell=shell)
    glyph = QIcon()
    icon, ready = icons.row_icon_ready("a.log", False, False, False, glyph)
    assert icon is glyph and not ready
    from PySide6.QtGui import QPixmap
    shell.icons[".log"] = QIcon(QPixmap.fromImage(_solid("#123456")))
    icon, ready = icons.row_icon_ready("a.log", False, False, False, glyph)
    assert ready and icon is shell.icons[".log"]
    # a device node or pipe: the system has no icon for it, the glyph stays
    assert icons.row_icon_ready("tty0", False, False, True, glyph) == (glyph, True)
    # a link: its kind's icon with the link badge
    shell.icons["folder"] = QIcon(QPixmap.fromImage(_solid("#aa0000")))
    linked, ready = icons.row_icon_ready("conf", True, True, False, glyph)
    assert ready and linked is not shell.icons["folder"] and not linked.isNull()
    # headless (the tests' platform): the glyphs, as before
    plain = file_icons.FileIcons(native=False)
    assert plain.row_icon_ready("a.log", False, False, False, glyph) == (glyph, True)


def test_the_parent_rows_say_dir(browser):
    for tree in (browser.remote.tree, browser.local.view):
        top = tree.topLevelItem(0)
        assert top.data(0, Qt.UserRole) == ".." and top.text(1) == "<DIR>"


def test_this_pcs_owner_column_is_hidden_on_windows(qapp, monkeypatch, tmp_path):
    """Windows keeps no owner a listing can show: the column was always empty."""
    from shellcentral.gui import file_browser
    for windows in (True, False):
        monkeypatch.setattr(file_browser, "_WINDOWS", windows)
        pane = file_browser.LocalPane(str(tmp_path))
        try:
            assert pane.view.isColumnHidden(4) is windows
            assert not pane.view.isColumnHidden(3)
        finally:
            pane.close_pane()
            pane.deleteLater()
    qt_pump(50)


def test_the_files_tab_buttons_are_flat_in_any_look(browser):
    """Embedded in a host's own look (theme="inherit", no stylesheet of ours)
    the Files tab's buttons were the host's plain boxed ones: they are flat
    buttons, as TurboADB's, so no style draws a box round them."""
    from PySide6.QtWidgets import QPushButton
    found = [b for b in browser.findChildren(QPushButton)
             if b.objectName() in ("paneOp", "quickLink")]
    ghost = [b for b in found if b.property("role") != "danger"]
    assert len(ghost) >= 14 and all(b.isFlat() for b in ghost)


def test_shellcentrals_own_windows_use_segoe_ui_not_tahoma(qapp, monkeypatch):
    """Qt 5 on Windows starts from MS Shell Dlg 2, drawn as Tahoma: NikShBridge
    uses Segoe UI there, as TurboADB (10.5 pt from 1.2: ADB Central's look);
    other systems keep their own font."""
    from shellcentral.gui import theme
    monkeypatch.setattr(theme, "_ON_WINDOWS", True)
    font = theme.ui_font()
    assert (font.family(), font.pointSizeF()) == ("Segoe UI", 10.5)
    monkeypatch.setattr(theme, "_ON_WINDOWS", False)
    assert theme.ui_font() is None


def test_a_themed_window_takes_the_ui_font_and_inherit_gives_it_back(qapp, monkeypatch):
    from PySide6.QtGui import QFont
    from shellcentral.gui import theme
    from shellcentral.gui.main_window import INHERIT_THEME, MainWindow, WindowOptions
    monkeypatch.setattr(theme, "ui_font", lambda: QFont("Segoe UI", 9))
    holder = QWidget()
    win = MainWindow(holder, WindowOptions(embedded=True, home=False, theme="dark"))
    try:
        assert win.testAttribute(Qt.WA_SetFont) and win.font().family() == "Segoe UI"
        win.set_theme(INHERIT_THEME)
        assert not win.testAttribute(Qt.WA_SetFont)
        win.set_theme("dark")
        assert win.font().family() == "Segoe UI"
    finally:
        win.deleteLater()
        holder.deleteLater()
        qt_pump(50)
        theme.set_active(None)           # the theme the window chose, for this run


def test_the_text_is_turboadbs_size_and_weight(qapp):
    from shellcentral.gui import theme
    sheet = theme.stylesheet("dark")
    # 10.5 pt from 1.2 (it was 9 pt): the one look with ADB Central
    assert "font-size: 10.5pt" in sheet.split("QWidget {", 1)[1].split("}", 1)[0]
    ghost = sheet.split('QPushButton#paneOp[role="ghost"] {', 1)[1].split("}", 1)[0]
    assert "font-weight: 500" in ghost
    link = sheet.split("QPushButton#quickLink {", 1)[1].split("}", 1)[0]
    assert "font-weight: 500" in link
    # the weight is the tab bar's, never a bolder selected tab (clipped labels)
    selected = sheet.split("QTabBar::tab:selected {", 1)[1].split("}", 1)[0]
    assert "font-weight" not in selected
    # bold (700) only where the one look has it: the primary button, the
    # start page's name; never heavier (Segoe UI Black)
    import re
    for name in theme.THEME_NAMES:
        weights = {int(w) for w in re.findall(r"font-weight:\s*(\d+)", theme.stylesheet(name))}
        assert weights and max(weights) <= 700, name


def test_odd_suffixes_are_no_file_type(qapp):
    """A Maildir message, core.1234 or x.001 would each be a type of its own,
    looked up and kept for good: they get the generic file icon."""
    from shellcentral.gui.file_icons import type_of
    assert type_of("notes.TXT") == ".txt" and type_of("a.tar.gz") == ".gz"
    for name in ("1700000000.M1P2.host,S=1234:2,S", "core.1234", "x.001", "README",
                 "dump.verylongext", ".bashrc", "f.\u00e9t\u00e9"):
        assert type_of(name) == "", name


def test_waiting_rows_are_grouped_by_what_they_wait_for(qapp):
    from shellcentral.gui.file_icons import FileIcons
    key = FileIcons.wait_key
    assert key("a.txt", False, False) == key("b.TXT", False, False)
    assert key("a.txt", False, False) != key("a.txt", False, True)
    assert key("docs", True, False) == key("etc.d", True, False)
    assert key("core.1", False, False) == key("x.001", False, False)


def test_the_owner_column_steps_aside_for_the_names_in_a_narrow_pane(browser):
    """TurboADB's lists have no Owner column: NikShBridge's remote one steps aside
    while the names would be cut short, and is back once there is room. (Done
    once a resize is over: hidden from inside the header's own resize, Qt
    crashed.)"""
    from shellcentral.gui import sftp_browser as sb
    tree = browser.remote.tree
    head = tree.header()

    def crowded():
        others = sum(head.sectionSize(c) for c in (1, 2, 3))
        return tree.viewport().width() - others - tree._owner_width < sb._NAME_ROOM

    # (waited for: the step aside comes a turn of the event loop after the
    # resize, and a busy machine took longer than a fixed 80 ms)
    for _round in range(2):
        browser.resize(3200, 600)
        assert wait_until(lambda: not crowded() and not tree.isColumnHidden(4), 3)
        browser.resize(600, 600)                     # as narrow as it goes
        assert wait_until(lambda: crowded() and tree.isColumnHidden(4), 3)


def test_the_details_step_aside_before_the_names_go(qapp):
    """In a cell of the Pinned tab a file list is about 300 px wide: its names
    had no room at all. Permissions, then the date, make it for them."""
    from shellcentral.gui import sftp_browser as sb
    for owner in (True, False):              # the remote list, this PC's
        tree = sb._FileTree()
        tree.owner_room = owner
        tree.setColumnHidden(4, not owner)
        tree.show()
        wide = sum(tree.columnWidth(c) for c in (1, 2, 3)) + 400
        shown = []
        for width in (wide, 330, 220, 330, wide):
            tree.resize(width, 300)
            qt_pump(30)
            shown.append([c for c in (2, 3) if not tree.isColumnHidden(c)])
            assert tree.header().sectionSize(0) >= min(sb._NAME_LEAST, width - 150)
        assert shown[0] == shown[-1] == [2, 3] and shown[1] == shown[3] and shown[2] == []
        assert len(shown[1]) < 2
        tree.hide()
        tree.deleteLater()

"""A session tab's strip (its pages and its actions, told apart) and the start
page: the saved sessions at its side, pinned ones first, the dashed card while
none is saved, and the shortcuts shown as keys, read from the window's actions."""

from __future__ import annotations

import json
import os

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402


def settle():
    for _ in range(6):
        QApplication.processEvents()


# ------------------------------------------------------------------ the strip
@pytest.fixture()
def strip(qapp):
    from shellcentral.gui import theme
    from shellcentral.gui.page_bar import PageBar, PageTabs
    holder = QWidget()
    holder.setStyleSheet(theme.stylesheet("dark"))
    tabs = PageTabs(holder)
    bar = PageBar(tabs, parent=holder)
    for name in ("Terminal", "Files", "Logs"):
        tabs.addTab(QWidget(), name)
    holder.resize(400, 600)
    bar.setGeometry(0, 0, bar.width(), 600)
    holder.show()
    settle()
    yield bar, tabs
    holder.hide()
    holder.deleteLater()
    settle()


def place(bar, height):
    bar.setGeometry(0, 0, bar.width(), height)
    settle()


def shown_actions(bar):
    return [b.property("label") for b in bar.action_buttons() if b.isVisible()]


def test_pages_and_actions_stand_under_their_own_headings(strip):
    bar, _tabs = strip
    assert bar.pages_caption.text() == "Pages" and bar.actions_caption.text() == "Actions"
    assert bar.pages_caption.isVisible() and bar.actions_caption.isVisible()
    assert [b.text() for b in bar.buttons()] == ["Terminal", "Files", "Logs"]
    # the name hosts and the pages use stays, also for a screen reader
    assert [b.property("label") for b in bar.buttons()] == ["Terminal", "Files", "Logs"]
    assert bar.buttons()[1].accessibleName() == "Files"
    assert "Files" in bar.buttons()[1].toolTip()
    assert shown_actions(bar) == ["Split", "More"]
    top = {w: w.mapTo(bar, QPoint(0, 0)).y() for w in
           [bar.pages_caption, *bar.buttons(), bar.rule, bar.actions_caption, bar.split_button]}
    assert list(top.values()) == sorted(top.values())
    for button in bar.buttons() + bar.action_buttons():
        assert button.toolTip() and button.accessibleName()
        assert button.focusPolicy() & Qt.TabFocus


def test_a_second_files_page_is_files_2(strip):
    bar, tabs = strip
    tabs.insertTab(2, QWidget(), "Files 2")
    assert bar.buttons()[2].text() == "Files 2"
    assert bar.buttons()[2].property("label") == "Files 2"


@pytest.mark.parametrize("name", ["dark", "light"])
@pytest.mark.parametrize("compact", [False, True])
def test_a_page_is_flat_and_an_action_is_a_round_outlined_button(strip, name, compact):
    """Users could not tell options from tabs: a page that is not open has no
    shape of its own, the open one is filled with a blue bar at its left, an
    action has an outline; also in Compact, and in both themes."""
    from shellcentral.gui import glyphs, theme
    bar, _tabs = strip
    theme.set_active(name)
    try:
        bar.parentWidget().setStyleSheet(theme.stylesheet(name))
        bar.set_compact(compact)
        place(bar, 600)
        image = bar.grab().toImage()
        ratio = image.devicePixelRatio()

        def colour(widget, x, y):
            at = widget.mapTo(bar, QPoint(x, y))
            return image.pixelColor(int(at.x() * ratio), int(at.y() * ratio))
        panel = QColor(theme.THEMES[name]["panel"])
        open_page, other = bar.buttons()[0], bar.buttons()[2]
        middle = open_page.height() // 2
        assert colour(other, 1, middle) == panel                         # flat
        assert colour(other, other.width() // 2, 2) == panel
        assert colour(open_page, open_page.width() // 2, 2) == QColor(theme.THEMES[name]["sel"])
        assert colour(open_page, 1, middle) == QColor(glyphs.tone_color("blue", name))
        split = bar.split_button
        assert colour(split, 0, 0) == panel                              # round
        edge = colour(split, split.width() // 2, 0)
        assert theme.contrast(edge.name(), panel.name()) >= 1.8          # an outline
        assert colour(split, split.width() // 2, 3) != panel             # and a fill
        assert bar.pages_caption.isVisible() != compact
        assert bar.actions_caption.isVisible() != compact
        assert bar.rule.isVisible()
    finally:
        theme.set_active(None)


def test_pin_is_one_hook_hidden_until_something_offers_it(strip):
    bar, _tabs = strip
    asked = []
    bar.pin_clicked.connect(lambda: asked.append(True))
    assert not bar.pin_button.isVisible()
    bar.set_pin_state(True, False)
    settle()
    assert shown_actions(bar) == ["Split", "Pin", "More"] and not bar.pin_button.isChecked()
    bar.pin_button.click()
    assert asked == [True] and not bar.pin_button.isChecked()    # who pins says so
    bar.set_pin_state(True, True)
    assert bar.pin_button.isChecked() and bar.pin_button.text() == "Unpin"
    bar.set_pin_state(False, False)
    assert not bar.pin_button.isVisible()


def test_reconnect_shows_where_there_is_one_and_works_when_it_can(strip):
    bar, _tabs = strip
    asked = []
    bar.reconnect_clicked.connect(lambda: asked.append(True))
    assert not bar.reconnect_button.isVisible()
    bar.set_reconnect_state(True, False)
    assert bar.reconnect_button.isVisible() and not bar.reconnect_button.isEnabled()
    bar.set_reconnect_state(True, True)
    bar.reconnect_button.click()
    assert asked == [True]


def test_the_keyboard_opens_pages_and_runs_actions(strip):
    bar, tabs = strip
    asked = []
    bar.more_clicked.connect(lambda pos: asked.append(pos))
    QTest.keyClick(bar.buttons()[2], Qt.Key_Space)
    assert tabs.currentIndex() == 2
    QTest.keyClick(bar.buttons()[1], Qt.Key_Return)
    assert tabs.currentIndex() == 1
    QTest.keyClick(bar.more_button, Qt.Key_Return)
    assert len(asked) == 1


@pytest.mark.parametrize("compact", [False, True])
def test_every_button_stays_inside_the_strip_in_little_height(strip, compact):
    """A host's low slot: the headings go first, then the actions stand side by
    side as icons; Split and More are there at every height."""
    bar, _tabs = strip
    bar.set_pin_state(True, False)
    bar.set_reconnect_state(True, True)
    bar.set_compact(compact)
    for height in (600, 360, 320, 290, 260, 220, 190, 170, 150):
        place(bar, height)
        assert bar.height() == height, "the strip sets no height of its own"
        shown = [b for b in bar.action_buttons() if b.isVisible()]
        assert {bar.split_button, bar.more_button} <= set(shown), height
        boxes = [b.rect().translated(b.mapTo(bar, QPoint(0, 0))) for b in shown]
        for box in boxes:
            assert bar.rect().contains(box), (height, box)
        assert not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
        assert bar.buttons()[0].isVisible()


def test_the_strip_grows_for_a_larger_host_font(strip):
    from shellcentral.gui.page_bar import STANDARD_WIDTH
    bar, _tabs = strip
    bar.set_reconnect_state(True, True)
    bar.parentWidget().setStyleSheet("QToolButton#pageButton, QToolButton#pageAction "
                                     "{ font-size: 16pt; }")
    settle()
    bar.set_compact(False)
    assert bar.width() > STANDARD_WIDTH
    for button in bar.buttons() + bar.action_buttons():
        assert button.needed_width() <= button.width()


def test_a_narrow_tab_gives_its_pages_the_room(qapp, monkeypatch):
    """The names need more width than the icons: where the pages would be cut,
    the strip shows its icons alone, and the tab is no wider at least than that."""
    from shellcentral.gui import qtutil
    from shellcentral.gui.page_bar import COMPACT_WIDTH, STANDARD_WIDTH
    from shellcentral.gui.session_widgets import SshSessionWidget
    monkeypatch.setattr(SshSessionWidget, "_connect", lambda self: None)
    holder = QWidget()                       # (a window of its own grows to its layout)
    page = SshSessionWidget({"name": "fake", "host": "box", "user": "u"}, "", "", holder)
    try:
        page.resize(1600, 600)
        holder.show()
        settle()
        bar = page.page_bar
        assert bar.width() >= STANDARD_WIDTH and bar.buttons()[0].width() > 80
        least = page.minimumSizeHint().width()
        page.resize(least, 600)
        settle()
        assert bar.width() == COMPACT_WIDTH and bar.icons_only() and not bar.is_compact()
        assert page.inner.width() >= page.inner.minimumSizeHint().width()
        assert page.minimumSizeHint().width() == least
        page.resize(1600, 600)
        settle()
        assert bar.width() >= STANDARD_WIDTH and bar.pages_caption.isVisible()
    finally:
        page.close_session()
        qtutil.wait_for_teardowns(5)
        holder.deleteLater()


def test_an_ssh_tab_reconnects_from_its_strip(qapp, monkeypatch):
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    connects = []
    monkeypatch.setattr(SshSessionWidget, "_connect", lambda self: connects.append(self))
    page = SshSessionWidget({"name": "fake", "host": "box", "user": "u"}, "", "")
    try:
        button = page.page_bar.reconnect_button
        assert not button.isHidden() and not button.isEnabled()      # connecting now
        page._on_fail("no route")
        assert button.isEnabled()
        button.click()
        assert len(connects) == 2 and not button.isEnabled()         # under way
        page._reconnect_until = 0.0
        page._on_reconnect_fail("no route")
        assert button.isEnabled()                                    # can be tried again
    finally:
        page.close_session()
        qtutil.wait_for_teardowns(5)
        page.deleteLater()


def test_a_serial_tab_shows_only_what_it_has(qapp, monkeypatch):
    from shellcentral.gui import qtutil, session_widgets as sw

    class NoOpen(sw._SerialConnectThread):
        def start(self):
            pass
    monkeypatch.setattr(sw, "_SerialConnectThread", NoOpen)
    page = sw.SerialSessionWidget({"name": "s", "device": "COM9", "baud": 9600})
    try:
        bar = page.page_bar
        assert [b.text() for b in bar.buttons()] == ["Terminal"]
        assert [b.property("label") for b in bar.action_buttons() if not b.isHidden()] == [
            "Split", "More"]
    finally:
        page.close_session()
        qtutil.wait_for_teardowns(5)
        page.deleteLater()


# ------------------------------------------------------------- the saved pins
@pytest.fixture()
def window(qapp):
    from shellcentral.gui import settings, theme
    from shellcentral.gui.main_window import MainWindow
    settings.save({"sessions_shown": False, "compact_ribbon": False, "theme": "dark"})

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()
    win = Window()
    before = list(win.store.sessions)
    win.store.sessions = []
    win.store._commit = keep_in_memory(win.store)
    win.resize(1200, 760)
    win.show()
    qt_pump(20)
    win.refresh_sessions()
    yield win
    win.toggle_sidebar(False)
    win.hide()
    win.store.sessions = before
    win.deleteLater()
    qt_pump(30)
    theme.set_active(None)
    settings.save({"sessions_shown": False})


def keep_in_memory(store):
    def commit(change):
        change(store.sessions)
    return commit


SAVED = [
    {"name": "Bench target", "type": "ssh", "host": "192.168.1.40", "user": "root"},
    {"name": "Build server", "type": "ssh", "host": "192.168.1.10", "user": "dev", "port": 2222},
    {"name": "Serial console", "type": "serial", "device": "COM5", "baud": 115200},
    {"name": "Far console", "type": "serial", "device": "/dev/ttyUSB0", "baud": 9600,
     "via_ssh": True, "host": "box", "user": "u"},
]


def fill(win, pinned=()):
    for session in SAVED:
        win.store.save(dict(session))
    for name in pinned:
        win.store.set_pinned(name, True)
    win.refresh_sessions()
    settle()


def test_the_pin_is_kept_in_the_saved_session(tmp_path, monkeypatch):
    from shellcentral.gui import sessions
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps([{"name": "old", "type": "ssh", "host": "h"}]), encoding="utf-8")
    monkeypatch.setattr(sessions, "_FILE", str(path))
    store = sessions.SessionStore()
    assert not store.is_pinned("old")                      # a file without pins is fine
    store.set_pinned("old", True)
    assert json.loads(path.read_text(encoding="utf-8"))[0]["pinned"] is True
    assert sessions.SessionStore().is_pinned("old")
    # edited in the dialog, which knows nothing of the pin; saved again by a host; renamed
    store.save({"name": "old", "type": "ssh", "host": "other"})
    assert store.is_pinned("old") and store.get("old")["host"] == "other"
    store.save_without_secrets({"name": "old", "type": "ssh", "host": "third"}, overwrite=True)
    assert store.is_pinned("old")
    store.rename("old", "fresh")
    assert store.is_pinned("fresh")
    store.set_pinned("fresh", False)
    assert "pinned" not in json.loads(path.read_text(encoding="utf-8"))[0]


def test_a_copy_of_a_pinned_session_is_not_pinned(window):
    fill(window, pinned=["Bench target"])
    for item in window._sessions_panel.saved_items():
        if item.text() == "Bench target":
            window.session_list.setCurrentItem(item)
    window._duplicate_session()
    assert window.store.exists("Bench target (copy)")
    assert not window.store.is_pinned("Bench target (copy)")


# ------------------------------------------------------------------ the saved ones in the panel
def rows(win):
    """What the Sessions panel lists: headers as text, sessions as (name, pinned).
    (Without this PC's shells, its first group: see test_pc_shells.)"""
    from shellcentral.gui.sessions_panel import ROLE_GROUP, ROLE_KIND, ROLE_PINNED
    lst = win.session_list
    items = [lst.item(i) for i in range(lst.count())
             if lst.item(i).data(ROLE_GROUP) != "shells"]
    return [item.text() if item.data(ROLE_KIND) == "group"
            else (item.text(), bool(item.data(ROLE_PINNED))) for item in items]


def saved(win, name):
    return next(i for i in win._sessions_panel.saved_items() if i.text() == name)


def test_pinned_sessions_first_then_the_others(window):
    window.toggle_sidebar(True)
    fill(window)
    assert rows(window)[0] == "Saved"
    fill(window, pinned=["Serial console"])
    assert rows(window) == ["Pinned", ("Serial console", True), "Other saved",
                            ("Bench target", False), ("Build server", False),
                            ("Far console", False)]


def test_the_pin_on_a_row_pins_and_opens_nothing(window, monkeypatch):
    opened = []
    monkeypatch.setattr(window, "open_session_named", opened.append)
    window.toggle_sidebar(True)
    fill(window)
    lst = window.session_list

    def pin_of(name):
        return lst.itemDelegate().pin_rect(lst.visualItemRect(saved(window, name))).center()
    QTest.mouseClick(lst.viewport(), Qt.LeftButton, Qt.NoModifier, pin_of("Build server"))
    settle()
    assert window.store.is_pinned("Build server") and rows(window)[1] == ("Build server", True)
    QTest.mouseClick(lst.viewport(), Qt.LeftButton, Qt.NoModifier, pin_of("Build server"))
    settle()
    assert not window.store.is_pinned("Build server") and opened == []
    spot = lst.visualItemRect(saved(window, "Far console")).center()
    QTest.mouseClick(lst.viewport(), Qt.LeftButton, Qt.NoModifier, spot)
    QTest.mouseDClick(lst.viewport(), Qt.LeftButton, Qt.NoModifier, spot)
    settle()
    assert opened == ["Far console"]


def test_the_panel_saves_the_first_session_from_its_dashed_card(window, monkeypatch):
    """Open and empty, the panel showed "Saved" and nothing under it."""
    asked = []
    monkeypatch.setattr(window, "new_session", lambda *a, **k: asked.append(k))
    window.toggle_sidebar(True)
    settle()
    panel = window._sessions_panel
    assert panel.empty.isVisible() and rows(window) == []
    assert panel.empty.title.text() == "No sessions yet"
    assert panel.empty.button.text() == "Save your first session"
    for part in (panel.empty.title, panel.empty.text, panel.empty.button):
        box = QRect(part.mapTo(panel, QPoint(0, 0)), part.size())
        assert panel.rect().contains(box) and part.height() >= (
            part.heightForWidth(part.width()) if part.hasHeightForWidth() else 1)
    panel.empty.button.click()
    assert asked == [{"connect": False}]                   # saves, does not connect
    fill(window)
    assert not panel.empty.isVisible() and len(panel.saved_items()) == len(SAVED)


def test_with_a_terminal_open_and_nothing_saved(window):
    class Page(QWidget):
        session_kind = "local"
        session = {"name": "Local terminal"}

        def close_session(self):
            pass
    window.toggle_sidebar(True)
    page = Page()
    window._host_session_widget(page, "Local terminal", name="Local terminal")
    settle()
    assert rows(window)[0] == "Open now" and window._sessions_panel.empty.isVisible()
    window._close_session_widget(page)


def test_closed_is_closed_on_the_start_page_too(window):
    """The panel closed, the start page listed the sessions in the same place: for
    the user it did not close."""
    from PySide6.QtWidgets import QLabel
    for names in ((), ("Serial console",)):
        fill(window, pinned=names) if names else None
        window.toggle_sidebar(True)
        settle()
        window._sessions_handle.click()
        settle()
        home, central = window._home, window._central
        assert home.width() == central.width() == window.width() - window._sessions_handle.width() - 1 \
            or home.width() == central.width()
        shown = " ".join(label.text() for label in home.findChildren(QLabel) if label.isVisible())
        assert "No sessions yet" not in shown and "Bench target" not in shown
        card = home.card
        left = card.mapTo(home, QPoint(0, 0)).x()
        assert abs(left - (home.width() - left - card.width())) <= 1        # in the middle


def test_the_tiles(window, monkeypatch):
    asked = []
    monkeypatch.setattr(window, "new_session", lambda *a, **k: asked.append(k.get("prefer_type")))
    monkeypatch.setattr(window, "open_local_terminal", lambda *a, shell="": asked.append(shell))
    monkeypatch.setattr(window, "setup_ssh_server", lambda *a: asked.append("server"))
    from shellcentral.gui.localshell import available_shells, is_admin
    shells = available_shells()
    admin = ["As admin"] if os.name == "nt" and not is_admin() else []
    tiles = window._home.tiles
    assert [t.accessibleName() for t in tiles.values()] == [
        "New SSH session", "New serial session", *shells, *admin, "Set up SSH server"]
    for key, tile in tiles.items():
        if key != "admin":                   # (it opens a menu)
            tile.click()
    assert asked == ["ssh", "serial", *shells, "server"]


# ------------------------------------------------------------------ the keys
def test_the_shortcuts_are_the_windows_own(window):
    home = window._home
    window.resize(1300, 900)
    settle()
    assert home.keys.isVisible()
    assert home.shown_keys() == [
        ("Ctrl+N", "Save a session"), ("Ctrl+T", "New session"), ("Ctrl+B", "Sessions"),
        ("F11", "Work area"), ("Shift+R", "Reconnect a closed session"),
        ("Ctrl+Wheel", "Text size")]
    window._work_act.setShortcut(QKeySequence("F10"))      # whatever the key is
    window._act_save_session.setShortcuts([])              # none: no line for it
    home.refresh()
    keys = dict((text, key) for key, text in home.shown_keys())
    assert keys["Work area"] == "F10" and "Save a session" not in keys


def test_hosted_the_keys_are_the_ones_that_work_there(qapp):
    from shellcentral.gui.main_window import MainWindow, WindowOptions
    holder = QWidget()
    win = MainWindow(holder, WindowOptions(embedded=True))
    try:
        assert dict((t, k) for k, t in win._home.shown_keys())["Sessions"] == "Ctrl+Shift+B"
        win.set_chrome(sidebar=False)
        assert "Sessions" not in dict((t, k) for k, t in win._home.shown_keys())
    finally:
        win.deleteLater()
        holder.deleteLater()
        settle()


# ------------------------------------------------------------------ the look
@pytest.mark.parametrize("name", ["dark", "light"])
def test_the_text_is_readable(name):
    """At least 4.5:1 for every text on what it stands on."""
    from shellcentral.gui import theme
    c = theme.THEMES[name]
    for text, under in (("section", "panel"), ("text", "panel"), ("text", "sel"), ("text", "raised"),
                        ("dim", "raised"), ("dim", "sel"), ("accent_text", "panel"),
                        ("on_accent", "accent")):
        assert theme.contrast(c[text], c[under]) >= 4.5, (text, under)


@pytest.mark.parametrize("window_colour,text", [("#2b2b2b", "#f0f0f0"), ("#efefef", "#101010")])
def test_a_hosts_own_look_gets_readable_colours_too(qapp, window_colour, text):
    """theme="inherit": no stylesheet, so the colours come from the palette."""
    from PySide6.QtGui import QPalette
    from shellcentral.gui import theme
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(window_colour))
    palette.setColor(QPalette.WindowText, QColor(text))
    palette.setColor(QPalette.Highlight, QColor("#2a82da"))
    c = theme.palette_colors(palette)
    for ink, under in (("text", "panel"), ("text", "sel"), ("text", "raised"), ("dim", "raised"),
                       ("dim", "panel"), ("section", "panel")):
        assert theme.contrast(c[ink], c[under]) >= 4.5, (ink, under, c)

"""What the user found in NikShBridge 1.1.0's window (20.12.): its version at the bottom, as Shell Central's had it; the
'adb & scrcpy' window, opened from Settings, in front and usable."""

import pytest


@pytest.fixture
def window(gui, monkeypatch):
    from nikshbridge.gui import main_window
    win = main_window.MainWindow()
    yield win
    monkeypatch.setattr(win, "_all_sessions", lambda: [])
    win.shut_down()
    win.deleteLater()


def test_the_version_is_at_the_bottom(window):
    from PySide6.QtWidgets import QAbstractButton, QLabel
    from nikshbridge import __version__
    bar = window.statusBar()
    texts = [w.text() for kind in (QAbstractButton, QLabel) for w in bar.findChildren(kind) if w.isVisibleTo(window)]
    assert f"NikShBridge {__version__}" in texts, texts


def test_the_tools_window_opened_from_settings_is_in_front_and_usable(window, gui):
    """Settings is modal: every other window waits behind it. Its 'adb & scrcpy' button opened the tools window as a plain
    one - behind Settings, and nothing in it could be clicked until Settings closed."""
    from PySide6.QtWidgets import QApplication, QDialog
    settings_box = QDialog(window)
    settings_box.setModal(True)
    settings_box.show()
    gui(lambda: QApplication.activeModalWidget() is settings_box, 5)
    try:
        window.device_actions().show_tools()
        tools = window.device_actions()._tools
        assert gui(lambda: tools.isVisible(), 5)
        assert QApplication.activeModalWidget() is tools, "the tools window waits behind the open Settings"
    finally:
        window.device_actions()._tools.close()
        settings_box.close()


# ---- ADB Central's own, back in 1.2.0 (the user, 20.12.: "match all the features") ----
def test_a_devices_chip_counts_the_devices_and_says_which_are_not_ready(window):
    from nikshbridge.adb.gui.devices import Found
    window._show_devices_chip([])
    assert window._devices_chip.text() == "No devices"
    window._show_devices_chip([Found("A1", "Phone", "device", "USB")])
    assert window._devices_chip.text() == "1 device online"
    window._show_devices_chip([Found("A1", "Phone", "device", "USB"), Found("B2", "Tablet", "unauthorized", "USB")])
    assert window._devices_chip.text() == "1 of 2 online"
    assert "B2: unauthorized" in window._devices_chip.toolTip()


def test_the_adb_chip_opens_the_servers_menu(window):
    texts = [a.text() for a in window._adb_menu().actions() if not a.isSeparator()]
    for wanted in ("New ADB session…", "Restart the adb server", "adb and scrcpy…", "Share this PC's devices…", "Stop sharing"):
        assert wanted in texts, texts


def test_without_adb_the_window_asks_to_install_it(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from nikshbridge.adb import tools, toolsdl
    asked, fetched = [], []
    monkeypatch.setattr(tools, "adb_available", lambda *a, **k: False)
    monkeypatch.setattr(toolsdl, "auto_fetch_enabled", lambda: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(window, "_install_adb", lambda: fetched.append(True))
    with monkeypatch.context() as here:          # (it watches the devices: only then it asks)
        here.setattr(window, "_devices", object(), raising=False)
        window._offer_adb()
    assert asked and "Install adb and scrcpy now?" in asked[0] and fetched == [True]


def test_about_names_the_third_party_notices_that_are_shipped():
    import os
    from nikshbridge.gui import about
    import nikshbridge
    html = about.about_html()
    assert "Third-party notices" in html and "THIRD-PARTY-NOTICES.md" in html
    shipped = os.path.join(os.path.dirname(nikshbridge.__file__), "licenses", "THIRD-PARTY-NOTICES.md")
    assert os.path.isfile(shipped)
    from conftest import ROOT
    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as fh:
        assert '"licenses/*"' in fh.read(), "the notices are not in the package"


def test_a_folder_can_be_renamed_and_its_sessions_go_along(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    store = window.store
    for name in ("bench a", "bench b"):
        store.save_without_secrets({"name": name, "type": "ssh", "host": "10.0.0.1", "user": "u"}, overwrite=True)
    store.set_folder(["bench a", "bench b"], "Bench")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Lab bench", True))
    window.rename_folder("Bench")
    assert store.folder_of("bench a") == store.folder_of("bench b") == "Lab bench"
    assert "Bench" not in store.folders()


def test_a_folder_is_not_renamed_onto_one_that_is_there(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    store = window.store
    store.save_without_secrets({"name": "one", "type": "ssh", "host": "10.0.0.1", "user": "u"}, overwrite=True)
    store.save_without_secrets({"name": "two", "type": "ssh", "host": "10.0.0.2", "user": "u"}, overwrite=True)
    store.set_folder(["one"], "A")
    store.set_folder(["two"], "B")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("B", True))
    told = []
    monkeypatch.setattr(window, "notify", lambda text, kind="info", log=True: told.append((kind, text)))
    window.rename_folder("A")
    assert store.folder_of("one") == "A" and told and told[0][0] == "warn"


def test_silent_keeps_the_cards_away_only_while_the_log_shows_and_is_remembered(window, gui):
    """ADB Central's "Silent: no error popups while the log shows" (on by default, remembered)."""
    from nikshbridge.gui import settings
    assert settings.get("mute_popups_with_log") is True
    window.show()
    window.log_panel.silent.setChecked(True)
    window._log_dock.setVisible(True)
    gui(lambda: False, 0.2)
    assert window._toasts.quiet_errors, "error cards while the log shows them"
    assert not window._toasts.silent, "(the review) every card went, Cancel and Open too"
    window.notify("it broke", "error")
    assert window._toasts._error is None or window._toasts._error.isHidden()
    window._log_dock.setVisible(False)
    gui(lambda: False, 0.2)
    assert not window._toasts.quiet_errors, "no cards although the log is not on screen"
    window.log_panel.silent.setChecked(False)
    assert settings.get("mute_popups_with_log") is False
    window.log_panel.silent.setChecked(True)
    window.hide()


def test_terminal_only_opens_a_terminal_in_the_open_tab(window, monkeypatch):
    """ADB Central's "A saved target that is open: Terminal only"."""
    from nikshbridge.gui import settings
    added = []

    class Page:
        session = {"name": "Bench phone", "type": "adb"}

        def add_terminal_page(self):
            added.append(True)
            return "terminal"
    page = Page()
    order = []
    monkeypatch.setattr(window.store, "get", lambda name: {"name": name, "type": "adb"})
    monkeypatch.setattr(window, "_open_named", lambda name, but=None: page)
    monkeypatch.setattr(window, "activate_session_widget", lambda w: order.append("front"))
    page.add_terminal_page = lambda: (added.append(True), order.append("terminal"))
    settings.save({"duplicate_session_action": "terminal"})
    try:
        # (the review: a host's open_saved looked it up, then opened it: two terminals) looking it up opens nothing
        assert window.open_page_to_go_to("Bench phone") is page and added == []
        assert window.open_session_named("Bench phone") is page and added == [True]
        assert order == ["front", "terminal"], "the keyboard stays on the terminal hidden behind the new one"
    finally:
        settings.save({"duplicate_session_action": "new"})
    choices = [c["value"] for f in __import__("nikshbridge.gui.settings_api", fromlist=["x"]).schema()["sections"]
               for f in f.get("fields", []) if f.get("key") == "duplicate_session_action" for c in f.get("choices", [])]
    assert "terminal" in choices, choices


def test_the_version_and_devices_chips_never_hold_the_window_wide(window, gui):
    """(CI on 820ef44: with the version chip the window could not get narrower than about 670 px, and the Sessions panel never
    folded.) The two chips give way: shortened, then empty, in a narrow window; whole again in a wide one."""
    window.show()
    window._devices_chip.set_state("2 devices online", "ok")
    window._devices_chip.setVisible(True)
    window.resize(1400, 800)
    gui(lambda: False, 0.2)
    shown = window.minimumSizeHint().width()
    whole = (window._version_chip.text(), window._devices_chip.text())
    assert whole == (f"NikShBridge {__import__('nikshbridge').__version__}", "2 devices online")
    window._version_chip.hide()
    window._devices_chip.hide()
    gui(lambda: False, 0.2)
    assert window.minimumSizeHint().width() == shown, "the chips hold the window wide"
    window._version_chip.show()
    window._devices_chip.show()
    window.resize(400, 800)
    gui(lambda: False, 0.3)
    assert window.width() < 500
    assert window._version_chip.text() != whole[0] and window._version_chip.full_text == whole[0]
    window.resize(1400, 800)
    gui(lambda: False, 0.3)
    assert (window._version_chip.text(), window._devices_chip.text()) == whole
    window.hide()


def test_a_card_over_a_device_screen_shows_through_it(window, gui):
    """(The review: with the window one surface, a card under a device's screen - a native window - was not seen.) The screen
    leaves a hole where a card lies over it, and none when the card has gone."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget
    from nikshbridge.gui import toast
    window.show()
    window.resize(1200, 800)
    gui(lambda: False, 0.2)
    screen = QWidget(window)
    screen.setAttribute(Qt.WA_NativeWindow, True)
    screen.setGeometry(0, 0, window.width(), window.height())
    screen.show()
    toast.make_room_on(screen)
    try:
        card = window._toasts.error("it broke")
        assert gui(lambda: not screen.mask().isEmpty(), 3), "the card lies under the screen"
        middle = screen.mapFromGlobal(card.mapToGlobal(card.rect().center()))
        assert not screen.mask().contains(middle) and screen.mask().contains(screen.rect().topLeft())
        window._toasts.dismiss(card)
        assert gui(lambda: screen.mask().isEmpty(), 3)
    finally:
        screen.deleteLater()
        window.hide()


def test_install_adb_with_no_fetching_of_its_own_fetches_on_the_users_yes(window, monkeypatch):
    """(The review: with NIKSHBRIDGE_AUTO_FETCH=0 "Install adb and scrcpy now?" - Yes did nothing: the server's start fetches only
    where fetching is on.) The yes fetches them, then the server starts."""
    from nikshbridge.adb import toolsdl
    from nikshbridge.gui import qtutil
    done = []
    monkeypatch.setattr(toolsdl, "auto_fetch_enabled", lambda: False)
    monkeypatch.setattr(toolsdl, "download_platform_tools", lambda **k: done.append("adb") or "adb.exe")
    monkeypatch.setattr(toolsdl, "install_missing_scrcpy", lambda **k: done.append("scrcpy") or "scrcpy.exe")
    monkeypatch.setattr(qtutil, "run_job", lambda jobs, work, on_done=None, on_fail=None: on_done(work()))
    watch = type("Watch", (), {"restart_server": lambda self: done.append("server")})()
    monkeypatch.setattr(window, "_devices", watch, raising=False)
    try:
        window._install_adb()
    finally:
        monkeypatch.undo()                   # (the window's own watch again, for its end)
    assert done == ["adb", "scrcpy", "server"]

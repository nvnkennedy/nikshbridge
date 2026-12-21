"""The Device controls' app tiles in the window: a device that has nothing for
a tile is asked about once, the answer is kept per device model and opened
from then on, and the user's own shortcuts are added, changed and removed.

A fake device, the commands run at once (test_device_control_commands'
recorder), and the two dialogs are replaced by their answers."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from adbcentral.core import NeedsChoice  # noqa: E402
from adbcentral.gui import app_tiles, settings as settings_mod  # noqa: E402
from adbcentral.results import OperationResult  # noqa: E402

from test_device_control_commands import _Recorder, _button  # noqa: E402

APP_MANAGER = "com.maker.appmanager/.Main"


class _Car:
    """A device with no app store of a name NikShBridge knows."""

    def __init__(self, model="Car HU 9", has=()):
        self.model, self.has = model, set(has)
        self.opened, self.models_read = [], 0

    def getprop(self, name, safe=None):
        assert name == "ro.product.model"
        self.models_read += 1
        return self.model

    def open_shortcut(self, key, choice="", safe=None):
        if choice:
            value = f"→ {choice}"
        elif key in self.has:
            value = f"→ its own {key}"
        else:
            value = NeedsChoice("this device has no app store that NikShBridge knows")
        if not isinstance(value, NeedsChoice):
            self.opened.append((key, choice))
        return OperationResult(True, "open_shortcut", value=value)

    def launchable_apps(self, safe=None):
        return ["com.maker.radio/.Main", APP_MANAGER]

    def browser_package(self, safe=None):
        return "org.chromium.webview_shell"

    def start_activity(self, component, safe=None):
        self.opened.append(("own", component))
        return OperationResult(True, "start_activity", value="Starting: Intent { }")

    def start_app(self, package, safe=None):
        self.opened.append(("own", package))
        return OperationResult(True, "start_app", value=True)

    def open_url(self, url, safe=None):
        self.opened.append(("own", url))
        return OperationResult(True, "open_url", value=True)


@pytest.fixture
def settings_file(monkeypatch, tmp_path):
    monkeypatch.setattr(settings_mod, "_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_mod, "_cache", None)


@pytest.fixture
def asked(monkeypatch):
    """The questions the panel asked, and the answers it gets (in order)."""
    questions = []

    class Asked:
        answers = []

    def choose(parent, title, text, apps, extras=(), current=""):
        questions.append({"title": title, "text": text, "apps": list(apps),
                          "extras": list(extras), "current": current})
        return Asked.answers.pop(0) if Asked.answers else None

    monkeypatch.setattr(app_tiles, "choose_app", choose)
    Asked.questions = questions
    return Asked


def _panel(device):
    from adbcentral.gui.controls_panel import ControlsPanel

    queues = []
    panel = ControlsPanel(device, compact=True, dispatcher=_Recorder("input", queues),
                          slow_dispatcher=_Recorder("slow", queues))
    logs = []
    panel.log.connect(logs.append)
    return panel, logs


def _tile_names(panel):
    return [b.accessibleName() for b in panel._apps_grid.buttons]


def test_the_store_tile_asks_once_and_keeps_the_answer_for_the_model(qapp, settings_file, asked):
    device = _Car()
    panel, logs = _panel(device)
    try:
        assert "App store" in _tile_names(panel) and "Play Store" not in _tile_names(panel)
        asked.answers = [APP_MANAGER]
        _button(panel, "App store").click()
        (question,) = asked.questions
        assert question["title"] == "Choose the app store on Car HU 9"
        assert question["text"].startswith("This device has no app store that NikShBridge knows.")
        assert question["apps"] == ["com.maker.radio/.Main", APP_MANAGER]
        assert question["extras"] == [(app_tiles.SETTINGS_APPS,
                                       "Settings › Apps (the installed apps)")]
        assert device.opened == [("app-store", APP_MANAGER)]
        assert app_tiles.tile_choice("Car HU 9", "app-store") == APP_MANAGER
        assert f"[OK] App store opens {APP_MANAGER} on Car HU 9 from now on " \
               "(right-click the tile to change it)" in logs
        _button(panel, "App store").click()  # no question again
        assert len(asked.questions) == 1
        assert device.opened[-1] == ("app-store", APP_MANAGER)
        assert device.models_read == 1
    finally:
        panel.close_panel()
        panel.deleteLater()


def test_another_model_is_asked_on_its_own(qapp, settings_file, asked):
    app_tiles.set_tile_choice("Car HU 9", "app-store", APP_MANAGER)
    device = _Car(model="Car HU 10")
    panel, logs = _panel(device)
    try:
        _button(panel, "App store").click()  # (no answer: nothing opens)
        assert len(asked.questions) == 1 and device.opened == []
        assert "[INFO] App store: nothing chosen, nothing opened" in logs
    finally:
        panel.close_panel()
        panel.deleteLater()


def test_a_device_with_its_own_app_is_not_asked(qapp, settings_file, asked):
    device = _Car(has=("spotify",))
    panel, logs = _panel(device)
    try:
        _button(panel, "Spotify").click()
        assert asked.questions == [] and device.opened == [("spotify", "")]
        assert logs[-1] == "[OK] Spotify → its own spotify"
    finally:
        panel.close_panel()
        panel.deleteLater()


def test_the_web_is_offered_for_spotify_and_the_choice_can_be_forgotten(
        qapp, settings_file, asked):
    device = _Car()
    panel, _logs = _panel(device)
    try:
        asked.answers = [app_tiles.WEB]
        _button(panel, "Spotify").click()
        assert asked.questions[0]["extras"] == [
            (app_tiles.WEB, "The web, in org.chromium.webview_shell")]
        assert device.opened == [("spotify", app_tiles.WEB)]
        menu = panel._tile_menu(panel.app_tiles["spotify"], "spotify", "Spotify")
        texts = {action.text(): action for action in menu.actions()}
        assert not texts["Opens the web (in the browser) on Car HU 9"].isEnabled()
        texts["Forget the choice"].trigger()
        assert app_tiles.tile_choice("Car HU 9", "spotify") == ""
        asked.answers = ["com.maker.radio/.Main"]
        texts["Choose app…"].trigger()  # (right-click: choose again)
        assert app_tiles.tile_choice("Car HU 9", "spotify") == "com.maker.radio/.Main"
        assert device.opened[-1] == ("spotify", "com.maker.radio/.Main")
    finally:
        panel.close_panel()
        panel.deleteLater()


def test_own_shortcuts_are_added_changed_and_removed(qapp, settings_file, monkeypatch):
    answers = []
    monkeypatch.setattr(app_tiles, "edit_shortcut",
                        lambda parent, shortcut=None, apps=(): answers.pop(0))
    device = _Car()
    panel, _logs = _panel(device)
    try:
        answers.append({"name": "Radio", "app": "com.maker.radio/.Main"})
        panel.btn_add_shortcut.click()
        assert _tile_names(panel)[-2:] == ["Radio", "Add a shortcut"]
        _button(panel, "Radio").click()
        assert device.opened == [("own", "com.maker.radio/.Main")]
        answers.append({"name": "Weather", "url": "https://example.com/weather"})
        panel._edit_shortcut(app_tiles.own_shortcuts()[0])
        assert app_tiles.own_shortcuts() == [{"name": "Weather",
                                              "url": "https://example.com/weather"}]
        _button(panel, "Weather").click()
        assert device.opened[-1] == ("own", "https://example.com/weather")
        panel._remove_shortcut(app_tiles.own_shortcuts()[0])
        assert app_tiles.own_shortcuts() == []
        assert "Weather" not in _tile_names(panel)
    finally:
        panel.close_panel()
        panel.deleteLater()


def test_a_shortcut_dialog_needs_a_name_and_a_target(qapp):
    from PySide6.QtWidgets import QDialog

    dialog = app_tiles.ShortcutDialog(None, ["com.maker.radio/.Main"])
    try:
        dialog._save()
        assert dialog.problem.text() == "Give the shortcut a name."
        dialog.name.setText("Radio")
        dialog._save()
        assert dialog.problem.text() == "Say which app or web address it opens."
        dialog.app.setText("com.maker.radio")
        dialog._save()
        assert dialog.result() == QDialog.Accepted
        assert dialog.shortcut() == {"name": "Radio", "app": "com.maker.radio"}
    finally:
        dialog.deleteLater()


def test_the_choice_dialog_searches_the_apps(qapp):
    dialog = app_tiles.ChooseAppDialog("Choose", "Which app?", ["com.a/.Main", APP_MANAGER],
                                       [(app_tiles.SETTINGS_APPS, "Settings › Apps")])
    try:
        dialog.search.setText("appmanager")
        shown = [dialog.list.item(r).text() for r in range(dialog.list.count())
                 if not dialog.list.item(r).isHidden()]
        assert shown == [APP_MANAGER] and dialog.choice() == APP_MANAGER
        assert dialog.ok.isEnabled()
        dialog.search.setText("nothing like it")
        assert not dialog.ok.isEnabled()
    finally:
        dialog.deleteLater()


def test_a_known_wifi_network_is_kept_in_the_vault_and_joined_with_one_click(
        qapp, settings_file, monkeypatch):
    import sys
    import types

    from PySide6.QtWidgets import QMenu

    from adbcentral.gui import wifi_networks

    vault = {}
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(
        get_password=lambda service, user: vault.get((service, user)),
        set_password=lambda service, user, secret: vault.__setitem__((service, user), secret),
        delete_password=lambda service, user: vault.pop((service, user))))
    monkeypatch.setattr(wifi_networks, "ask_network", lambda parent: ("Office", "s3cret pass"))
    joined = []
    device = _Car()
    device.connect_wifi = lambda ssid, secret="", safe=None: (
        joined.append((ssid, secret)),
        OperationResult(True, "connect_wifi", value=f"connected to {ssid}"))[1]
    device.bluetooth_connect_page = lambda safe=None: OperationResult(
        True, "bluetooth_connect_page", value="Bluetooth is on: tap a device on its page to connect")
    panel, logs = _panel(device)
    try:
        panel._add_wifi()
        assert wifi_networks.known() == ["Office"]
        assert vault == {("NikShBridge/Wi-Fi/Office", "Office"): "s3cret pass"}
        assert joined == [("Office", "s3cret pass")]
        assert "[OK] Wi-Fi connect Office: connected to Office" in logs
        menu = QMenu()
        panel._fill_wifi_menu(menu)
        assert [a.text() for a in menu.actions()] == ["Office", "", "Add a network…",
                                                      "Forget a network"]
        menu.actions()[0].trigger()  # one click
        assert joined[-1] == ("Office", "s3cret pass")
        panel.btn_bluetooth_connect.click()
        assert logs[-1] == ("[OK] Bluetooth connect: Bluetooth is on: tap a device on its page "
                            "to connect")
        with open(settings_mod.settings_file(), encoding="utf-8") as saved:
            assert "s3cret" not in saved.read()
        assert not [line for line in logs if "s3cret" in line]
        panel._forget_wifi("Office")
        assert wifi_networks.known() == [] and vault == {}
    finally:
        panel.close_panel()
        panel.deleteLater()


def test_an_own_shortcut_shows_in_every_open_panel(qapp, settings_file, monkeypatch):
    monkeypatch.setattr(app_tiles, "edit_shortcut",
                        lambda parent, shortcut=None, apps=(): {"name": "Radio",
                                                                "app": "com.maker.radio"})
    first, _logs = _panel(_Car())
    second, second_logs = _panel(_Car())
    try:
        first.btn_add_shortcut.click()
        assert "Radio" in _tile_names(second)
        second._remove_shortcut({"name": "Radio", "app": "com.maker.radio"})
        assert "Radio" not in _tile_names(first) and app_tiles.own_shortcuts() == []
    finally:
        for panel in (first, second):
            panel.close_panel()
            panel.deleteLater()


def test_a_vault_that_cannot_be_read_never_joins_as_an_open_network(
        qapp, settings_file, monkeypatch):
    import sys
    import types

    def broken(*_args):
        raise OSError("the vault is locked")

    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(
        get_password=broken, set_password=broken, delete_password=broken))
    settings_mod.set("wifi_networks", ["Office"])
    joined = []
    device = _Car()
    device.connect_wifi = lambda ssid, secret="", safe=None: joined.append((ssid, secret))
    panel, logs = _panel(device)
    try:
        panel._connect_wifi("Office")
        assert joined == []
        assert logs[-1] == ("[ERROR] Wi-Fi connect Office: the password of Office can't be read "
                            "from Windows Credential Manager (OSError)")
    finally:
        panel.close_panel()
        panel.deleteLater()


def test_an_open_network_kept_without_a_vault_still_joins(qapp, settings_file, monkeypatch):
    import sys

    from adbcentral.gui import wifi_networks

    monkeypatch.setitem(sys.modules, "keyring", None)  # (no keyring: import fails)
    wifi_networks.add("Guest")
    assert wifi_networks.known() == ["Guest"] and wifi_networks.password("Guest") == ""


def test_a_wpa2_network_is_never_joined_as_open_when_its_password_is_gone(
        qapp, settings_file, monkeypatch):
    import sys
    import types

    from adbcentral.gui import wifi_networks

    vault = {}
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(
        get_password=lambda service, user: vault.get((service, user)),
        set_password=lambda service, user, secret: vault.__setitem__((service, user), secret),
        delete_password=lambda service, user: vault.pop((service, user))))
    wifi_networks.add("Office", "s3cret pass")
    wifi_networks.add("Guest")
    assert wifi_networks.password("Office") == "s3cret pass"
    assert wifi_networks.password("Guest") == ""
    vault.clear()  # (taken out of Credential Manager by hand)
    with pytest.raises(RuntimeError, match="no password of Office is kept"):
        wifi_networks.password("Office")
    monkeypatch.setitem(sys.modules, "keyring", None)  # (keyring gone)
    with pytest.raises(RuntimeError, match="can't be read"):
        wifi_networks.password("Office")
    assert wifi_networks.password("Guest") == ""
    wifi_networks.forget("Guest")
    assert wifi_networks.known() == ["Office"]

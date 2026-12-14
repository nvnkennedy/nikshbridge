"""Taking over from ADB Central and Shell Central: made-up profiles of both, read only."""

import json
import os

import pytest
from PySide6.QtWidgets import QLabel

from nikshbridge import old_tools
from nikshbridge.gui import settings
from nikshbridge.gui.sessions import SessionStore

ADB_SESSIONS = [{"name": "Bench", "type": "network", "host": "192.168.1.50", "port": 5556, "pinned": True},
                {"name": "Phone", "type": "usb", "serial": "ABC"}, {"name": "Far", "type": "remote", "adb_host": "bench", "adb_port": 5038, "serial": "X"},
                {"name": "broken", "type": "network"}, "nonsense", {"type": "usb"}]
SHELL_SESSIONS = [{"name": "Bench", "type": "ssh", "host": "192.168.1.42", "user": "root", "pinned": True}, {"name": "Boot", "type": "serial", "device": "COM5"}]


@pytest.fixture
def old(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    for folder, sessions, values in ((".adbcentral", ADB_SESSIONS, {"theme": "light", "term_font_size": 12, "adb_path": "C:/adb.exe"}),
                                     (".shellcentral", SHELL_SESSIONS, {"term_font_size": 13, "default_baud": 9600})):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "sessions.json").write_text(json.dumps(sessions), encoding="utf-8")
        (tmp_path / folder / "settings.json").write_text(json.dumps(values), encoding="utf-8")
    store = SessionStore()
    for name in list(store.names()):
        store.delete(name)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    yield store
    assert {p: p.read_bytes() for p in before} == before, "the old tools' files were changed"
    for name in list(store.names()):
        store.delete(name)
    settings.save(dict(settings.DEFAULTS))


def test_nothing_found_nothing_offered(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("SHELLCENTRAL_HOME", raising=False)
    assert old_tools.found() == []


def test_sessions_of_both(old):
    taken = old_tools.take(old, settings, old_tools.found())
    assert [s["name"] for s in old.sessions] == ["Bench", "Phone", "Far", "Bench (2)", "Boot"] and len(taken.sessions) == 5
    bench, phone, far, ssh, _ = old.sessions
    assert (bench["type"], bench["host"], bench["port"], bench["pinned"]) == ("adb", "192.168.1.50", 5556, True)
    assert phone["serial"] == "ABC" and (far["server_host"], far["server_port"], far["serial"]) == ("bench", 5038, "X")
    assert (ssh["type"], ssh["user"]) == ("ssh", "root")


def test_twice_adds_nothing(old):
    old_tools.take(old, settings, old_tools.found())
    again = old_tools.take(old, settings, old_tools.found())
    assert again.sessions == [] and len(again.there) == 5


def test_settings_that_mean_the_same(old):
    old_tools.take(old, settings, old_tools.found())
    assert (settings.get("theme"), settings.get("term_font_size"), settings.get("default_baud")) == ("light", 13, 9600)


def test_a_setting_chosen_here_stays(old):
    settings.save({"term_font_size": 15})
    old_tools.take(old, settings, old_tools.found())
    assert settings.get("term_font_size") == 15


def test_passwords_only_after_a_yes(old, monkeypatch):
    import keyring
    vault = {("shellcentral-sessions", "Bench"): "secret"}
    monkeypatch.setattr(keyring, "get_password", lambda service, name: vault.get((service, name)))
    monkeypatch.setattr(keyring, "set_password", lambda service, name, value: vault.__setitem__((service, name), value))
    monkeypatch.setattr(keyring, "delete_password", lambda service, name: vault.pop((service, name)))
    old_tools.take(old, settings, [old_tools.SHELL])
    assert len(vault) == 1
    for name in list(old.names()):
        old.delete(name)
    assert old_tools.take(old, settings, [old_tools.SHELL], passwords=True).passwords == 1
    assert vault == {("shellcentral-sessions", "Bench"): "secret", ("nikshbridge-sessions", "Bench"): "secret"}


def test_the_first_start_saves_the_choice(old, gui):
    from nikshbridge.gui.first_start import FirstStart
    page = FirstStart(old)
    page.show()
    said = []
    page.chosen.connect(said.append)
    words = [label.text() for label in page.findChildren(QLabel)]
    assert "Coming from ADB Central and Shell Central?" in words and "ADB Central and Shell Central stay as they are." in words
    assert page.take.isChecked() and not page.passwords.isChecked()
    page.tiles["adb"].click()
    assert settings.get("parts") == ["adb"] and "5 sessions" in said[0]
    assert os.path.isdir(old_tools.folder_of(old_tools.ADB))
    page.deleteLater()

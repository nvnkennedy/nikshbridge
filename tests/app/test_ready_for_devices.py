"""With the ADB part on, NikShBridge gets ready for devices as it starts, and leaves no adb server of its own behind when it closes.

The user, 20.12.: "when the tool closes, adb and scrcpy if open also should close, and when you open, open adb also to check the
devices faster". The early start of adb's server (adb_path.prewarm_adb_server) was there, but nothing called it; and the server
NikShBridge started stayed after it closed (keep_adb_server was on)."""

import inspect

import pytest


@pytest.fixture
def parts(monkeypatch):
    from nikshbridge.gui import settings

    def set_parts(value):
        real = settings.get
        monkeypatch.setattr(settings, "get", lambda key, *more: value if key == "parts" else real(key, *more))
    return set_parts


def test_the_adb_part_starts_its_server_as_nikshbridge_starts(parts, monkeypatch):
    from nikshbridge.adb.gui import adb_path
    from nikshbridge.gui import app
    started = []
    monkeypatch.setattr(adb_path, "prewarm_adb_server", lambda: started.append(True))
    parts(["adb", "ssh"])
    app.start_adb_early()
    assert started == [True]


@pytest.mark.parametrize("chosen", [["ssh"], [], None])
def test_without_the_adb_part_no_adb_starts(parts, monkeypatch, chosen):
    from nikshbridge.adb.gui import adb_path
    from nikshbridge.gui import app
    started = []
    monkeypatch.setattr(adb_path, "prewarm_adb_server", lambda: started.append(True))
    parts(chosen)                        # (None: the first start, which asks for the parts)
    app.start_adb_early()
    assert started == []


def test_the_code_of_a_device_tab_is_loaded_while_the_window_waits(gui, parts, monkeypatch):
    from nikshbridge.gui import app
    loaded = []
    monkeypatch.setattr(app, "_load_device_tabs", lambda: loaded.append(True))
    parts(["adb"])
    app.load_device_tabs_later()
    assert not loaded, "not on the way in: the window shows first"
    assert gui(lambda: loaded, 10), "the first device opened would load it on the window thread"


def test_both_ways_nikshbridge_runs_get_ready(parts):
    from nikshbridge.gui import app, control
    for start in (app.main, control.run_hosted):
        source = inspect.getsource(start)
        assert "start_adb_early()" in source and "load_device_tabs_later()" in source, start.__qualname__


def test_the_adb_server_it_started_ends_with_nikshbridge():
    from nikshbridge.adb.gui import settings
    assert settings.DEFAULTS["stop_adb_on_exit"] is True
    assert settings.DEFAULTS["keep_adb_server"] is False


@pytest.mark.parametrize("value, setting, kept", [
    ("1", False, True), ("true", False, True), ("0", True, False), ("off", True, False), ("", True, True), (None, False, False),
])
def test_a_host_keeps_the_server_for_itself_without_the_users_setting(monkeypatch, value, setting, kept):
    """A program that holds NikShBridge and goes on using adb after it sets NIKSHBRIDGE_KEEP_ADB_SERVER for its own NikShBridge:
    the setting is the user's, read by their own NikShBridge too (ADB Central 1.7.0: ADBCENTRAL_KEEP_ADB_SERVER)."""
    from nikshbridge.adb.gui import devices
    if value is None:
        monkeypatch.delenv("NIKSHBRIDGE_KEEP_ADB_SERVER", raising=False)
    else:
        monkeypatch.setenv("NIKSHBRIDGE_KEEP_ADB_SERVER", value)
    assert devices.keep_adb_server(setting) is kept

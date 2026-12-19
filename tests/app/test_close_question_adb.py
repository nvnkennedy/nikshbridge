"""The close question and a host's session rows name an ADB session as one (findings 18.12. #5, picture "C2 Close question"): its kind,
the device's serial or address, its state, and what still runs there (a recording, a file copy) - on top of Shell Central's rows."""
import types

import pytest

pytest.importorskip("PySide6")


class _Page:
    """An open ADB session as the window sees it (hashable, as a widget is)."""
    session_kind = "adb"

    def __init__(self, name, serial="", host="", reconnecting=False):
        self.session = {"name": name, "type": "adb", "serial": serial, "host": host, "port": 5555}
        self.handler = types.SimpleNamespace(serial=serial or (f"{host}:5555" if host else ""))
        self._reconnecting = reconnecting


def _adb(name, serial="", host="", reconnecting=False):
    return _Page(name, serial, host, reconnecting)


@pytest.fixture
def window(gui, monkeypatch):
    from nikshbridge.gui import main_window
    win = main_window.MainWindow()
    yield win
    monkeypatch.setattr(win, "_all_sessions", lambda: [])
    win.shut_down()
    win.deleteLater()


def test_an_adb_session_is_a_row_of_its_own_with_what_runs(window, monkeypatch):
    from nikshbridge.adb.gui import busy
    phone, unit = _adb("Phone", serial="ABC1"), _adb("Unit", host="192.168.1.20", reconnecting=True)
    monkeypatch.setattr(window, "_all_sessions", lambda: [phone, unit])
    window._states[phone] = "ok"
    monkeypatch.setattr(busy, "current", lambda: [{"kind": "recording", "serial": "ABC1", "since": 0, "detail": "screen"},
                                                  {"kind": "transfer", "serial": "OTHER", "since": 0, "detail": "x"}])
    rows = {r["name"]: r for r in window.session_rows()}
    assert rows["Phone"]["kind"] == "ADB" and rows["Phone"]["address"] == "ABC1" and rows["Phone"]["now"] == "connected"
    assert rows["Phone"]["busy"] == ["Phone, a recording runs"]
    assert rows["Unit"]["kind"] == "ADB" and rows["Unit"]["address"] == "192.168.1.20:5555"
    assert rows["Unit"]["now"] == "waiting for the device" and rows["Unit"]["busy"] == []

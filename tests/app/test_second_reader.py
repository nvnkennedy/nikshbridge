"""What the second reader found on 19.12. in what writes to a unit (each failed before its fix)."""
import pytest

pytest.importorskip("PySide6")

from tests.app.test_typing_early_and_after_reconnect import _Port, _serial_not_open_yet, _settle  # noqa: E402


def test_typing_while_a_host_released_the_port_is_not_sent_at_reopen(gui, monkeypatch):
    """(5) A host released the port before it first opened (to flash the unit): what is typed meanwhile is not sent when it opens."""
    from nikshbridge.gui import qtutil
    widget = _serial_not_open_yet(monkeypatch)
    try:
        widget.release_port("flashing")
        widget._send(b"reset\r")
        assert gui(lambda: not widget._freeing, 5)
        widget.reopen_port()                         # (the host is done: the port opens again)
        assert not widget._released
        port = _Port()
        widget._on_open_local(port)
        _settle(gui, 0.5)
        assert bytes(port.written) == b""
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(5)
        widget.deleteLater()


def test_a_pause_tells_the_other_nikshbridges_and_resume_takes_it_back():
    """(3) A host pauses the ADB part to flash the unit: another NikShBridge of the account (the desktop one) must not start adb's
    server again meanwhile. It reads the others' "pause" notes already; the pause never wrote one."""
    import json
    import os
    from nikshbridge.adb import adbproc, neighbours
    path = neighbours._path("pause")
    try:
        adbproc.pause("flashing the unit", wait=0.0)
        assert os.path.exists(path)
        with open(path, encoding="utf-8") as fh:
            note = json.load(fh)
        assert note["state"] == "paused" and note["reason"] == "flashing the unit"
    finally:
        adbproc.resume()
    assert not os.path.exists(path)

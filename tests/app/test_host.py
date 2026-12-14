"""A host program opens each kind through the way in for hosts."""

import os
import sys

import pytest
from conftest import ROOT

sys.path += [os.path.join(ROOT, "tests", "app"), os.path.join(ROOT, "tests", "adbcentral", "tests")]


@pytest.fixture
def device(tmp_path, monkeypatch):
    from fakedevice import FakeDevice

    from nikshbridge.adb import tools
    monkeypatch.setattr(tools, "_winget_package_roots", lambda: [])
    tools._reset_server_state()
    made = FakeDevice(tmp_path / "device", monkeypatch)
    yield made
    made.close()
    tools._reset_server_state()


@pytest.fixture
def widget(gui):
    from nikshbridge.gui.embed import NikShBridgeWidget
    made = NikShBridgeWidget()
    made.resize(1000, 600)
    made.show()
    yield made
    made.shutdown()
    made.deleteLater()


def test_a_device_over_adb(widget, device, gui):
    from fakedevice import SERIAL
    session = widget.open_device(SERIAL, name="Head unit")
    assert session.kind == "adb" and session.state == "connecting"
    assert gui(lambda: session.state == "connected", 30)
    assert session.name == "Head unit"


def test_saved_sessions_of_every_kind_are_told(widget):
    widget.save_session("adb", "Car", host="192.168.1.50")
    widget.save_session("ssh", "Target", host="192.168.1.42", username="root")
    told = {row["name"]: row for row in widget.saved_sessions()}
    assert (told["Car"]["kind"], told["Car"]["host"], told["Car"]["port"]) == ("adb", "192.168.1.50", 5555)
    assert told["Target"]["kind"] == "ssh"
    for name in ("Car", "Target"):
        widget._win.store.delete(name)


def test_a_wrong_first_page_is_refused(widget):
    with pytest.raises(ValueError):
        widget.open_device("X", first_page="Nowhere")

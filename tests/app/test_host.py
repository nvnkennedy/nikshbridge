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


def test_the_copies_of_a_device_reach_the_host(widget, device, gui, tmp_path):
    """Their progress, their end as a message, and Cancel and the message's buttons by the key of the event."""
    from fakedevice import SERIAL

    from nikshbridge.adb.gui import notices
    toasts, works, told, pressed = [], [], [], []
    widget.toast.connect(toasts.append)
    widget.progress.connect(works.append)
    widget.told.connect(lambda event, facts: told.append((event, facts)))
    session = widget.open_device(SERIAL)
    page = session.page if hasattr(session, "page") else widget._win._all_sessions()[0]
    assert gui(lambda: page._ready)
    files = page._pages["files"].ensure_built()
    window = widget._win
    work = notices.Work(cancel=lambda: pressed.append("cancel"), text="Pushing a.bin", detail="", percent=None)
    work.start()
    assert works[-1]["progress"].startswith("adb-p") and works[-1]["state"] == "running" and works[-1]["can_cancel"]
    assert widget.cancel_progress(works[-1]["progress"]) and gui(lambda: pressed == ["cancel"])
    work.end("cancelled")
    assert works[-1]["state"] == "cancelled" and not widget.cancel_progress(works[-1]["progress"])
    shown = notices.toast(files, "ok", "Saved", "a.bin", path=str(tmp_path), actions=[("show", "Show in folder", lambda: pressed.append("show"))])
    assert shown and toasts[-1]["actions"] == [{"id": "show", "text": "Show in folder"}] and toasts[-1]["shown"]
    assert widget.press_toast(toasts[-1]["toast"], "show") and gui(lambda: pressed[-1] == "show")
    assert not widget.press_toast(toasts[-1]["toast"], "other") and not widget.press_toast("t1", "show")
    widget.set_chrome(toasts=False)
    assert not notices.toast(files, "ok", "Saved again") and not toasts[-1]["shown"]        # (the host shows it)
    widget.set_chrome(toasts=True)
    from nikshbridge.adb.gui import busy
    busy.tell("recording_started", serial=SERIAL, display=0, file="a.mp4")
    assert told == [("recording_started", {"serial": SERIAL, "display": 0, "file": "a.mp4"})]
    assert window._toasts is not None

"""R5-B for the ADB kind too (findings 18.12. #3): a host gives the parts of a session's name (console, link, project, hu) with its
open request; they are in the session's description, so its tab's hover and a saved log's name have them, and sessions() tells them."""
import pytest

from nikshbridge.gui import embed, labels


def test_an_adb_open_request_keeps_the_parts_of_its_name():
    described = embed._device_description("ABC123", name="Android · DIAG", console="Android", link="DIAG", project="proj1", hu="unit 7")
    assert labels.of(described) == {"console": "Android", "link": "DIAG", "project": "proj1", "hu": "unit 7"}
    assert described["name"] == "Android · DIAG"
    assert labels.save_name(described, now=0).startswith("proj1_Android_DIAG_")


def test_without_them_nothing_changes():
    described = embed._device_description("ABC123")
    assert labels.of(described) == {} and described["name"] == "ABC123"


def test_the_widgets_open_device_takes_them(monkeypatch):
    import inspect
    taken = inspect.signature(embed.NikShBridgeWidget.open_device).parameters
    assert {"console", "link", "project", "hu"} <= set(taken)


def test_an_adb_terminal_saves_under_the_parts_of_its_name(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from nikshbridge.adb.gui import session as adb_session
    monkeypatch.setattr(adb_session.AdbSession, "_auto_start_connect", lambda self: None)
    page = adb_session.AdbSession(embed._device_description("ABC123", console="Android", link="DIAG", project="proj1"))
    try:
        base = page.term.save_base()
        assert base.startswith("proj1_Android_DIAG_"), base
    finally:
        page.close_session()
        page.deleteLater()


def test_a_saved_session_opened_by_a_host_takes_the_parts_of_its_name(monkeypatch):
    """A host opens saved sessions too (findings 18.12. #3): the parts of the name it gives are the open session's, for its hover and
    a saved log's name; the saved session itself is not changed."""
    import inspect
    from nikshbridge.gui import control
    taken = inspect.signature(embed.NikShBridgeWidget.open_saved).parameters
    assert {"console", "link", "project", "hu"} <= set(taken)
    assert {"console", "link", "project", "hu"} <= set(inspect.signature(control.ControlBridge.cmd_open_saved).parameters)
    page = type("Page", (), {})()
    page.session = {"name": "Unit", "type": "ssh", "host": "10.0.0.2"}
    embed._give_labels(page, dict(console="QNX", link="VLAN", project="proj1", hu=None))
    assert labels.of(page.session) == {"console": "QNX", "link": "VLAN", "project": "proj1"}

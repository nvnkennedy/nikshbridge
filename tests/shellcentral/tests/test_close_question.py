"""The close question names what it ends: each open session with its kind,
address and state, then running copies and unsaved files; Cancel is the
default. It said only "3 open session(s) will be disconnected" (bench, 18.12.),
and a host's own question had the session names alone."""
from __future__ import annotations

import time

import pytest

pytest.importorskip("pyte")


def wait_until(predicate, timeout=20.0):
    from PySide6.QtCore import QEventLoop, QTimer
    if predicate():
        return True
    deadline = time.monotonic() + timeout
    loop, timer = QEventLoop(), QTimer()

    def look():
        if predicate() or time.monotonic() >= deadline:
            loop.quit()
    timer.timeout.connect(look)
    timer.start(15)
    loop.exec()
    timer.stop()
    return bool(predicate())


@pytest.fixture()
def gui(qapp, ssh_server):
    from shellcentral.gui import qtutil, settings
    from shellcentral.gui.embed import NikShBridgeWidget
    before = settings.load()
    widget = NikShBridgeWidget()
    try:
        yield widget
    finally:
        widget.shutdown()
        qtutil.wait_for_teardowns(10)
        settings.save(before)
        widget.deleteLater()


def test_the_rows_name_each_session_its_kind_address_and_state(gui, ssh_server):
    ssh = gui.connect_ssh("127.0.0.1", port=ssh_server.port, username="u", password="good",
                          ignore_host_key=True, name="QNX · DIAG")
    gui.open_local_terminal()
    assert wait_until(lambda: ssh.state == "connected")
    rows = gui.main_window.session_rows()
    assert [r["name"] for r in rows] == ["QNX · DIAG", rows[1]["name"]]
    first = rows[0]
    assert first["kind"] == "SSH" and first["address"] == f"u@127.0.0.1:{ssh_server.port}"
    assert first["now"] == "connected" and first["busy"] == []
    assert rows[1]["kind"] == "Local shell" and rows[1]["now"] == "open"


def test_the_question_shows_the_rows_and_cancel_is_the_default(qapp):
    from PySide6.QtWidgets import QMessageBox
    from shellcentral.gui import main_window as mw
    rows = [{"name": "QNX · DIAG", "kind": "SSH", "address": "root@169.254.17.90",
             "now": "connected", "busy": ["QNX, Files: ota.tar to /mnt/data (42 %)"]},
            {"name": "VCPU · COM13", "kind": "Serial", "address": "COM13 · 115200 baud",
             "now": "open", "busy": []}]
    box, quit_, cancel = mw._close_box(None, "Quit NikShBridge", rows, ["/etc/hosts"])
    text = box.text()
    assert "These 2 sessions are open. Quitting disconnects and closes them." in text
    for part in ("QNX · DIAG", "SSH", "root@169.254.17.90", "connected", "VCPU · COM13",
                 "COM13 · 115200 baud", "Ended with them", "1 copy still running",
                 "ota.tar to /mnt/data (42 %)", "1 file not saved", "/etc/hosts"):
        assert part in text, part
    assert quit_.text() == "Quit and close them" and quit_.property("role") == "danger"
    assert box.defaultButton() is cancel and box.escapeButton() is cancel
    assert box.windowTitle() == "Quit NikShBridge"
    assert isinstance(box, QMessageBox)


def test_a_host_gets_the_address_and_what_still_runs(gui, ssh_server):
    from shellcentral.gui.control import ControlBridge
    ssh = gui.connect_ssh("127.0.0.1", port=ssh_server.port, username="u", password="good",
                          ignore_host_key=True, name="board")
    assert wait_until(lambda: ssh.state == "connected")

    class Out:
        def write(self, data):
            return len(data)

        def flush(self):
            pass
    bridge = ControlBridge(gui, Out())
    bridge._on_session_opened(ssh)
    row = bridge.cmd_sessions(0)[-1]
    assert row["address"] == f"u@127.0.0.1:{ssh_server.port}" and row["busy"] == []

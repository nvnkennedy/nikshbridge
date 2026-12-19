"""No part of NikShBridge shows as a window of its own, not for a moment: in a host's
window, that takes the activation away, and the host's keys and the typing with it."""

from __future__ import annotations

import traceback

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtGui import QKeySequence, QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

from test_control import wait_until  # noqa: E402


class Watch(QObject):
    """The widgets that showed as windows, and where in the code."""

    def __init__(self):
        super().__init__()
        self.seen = []

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
            where = [f"{f.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{f.lineno}"
                     for f in traceback.extract_stack()[:-1] if "shellcentral/gui" in
                     f.filename.replace(chr(92), "/")]
            self.seen.append(f"{type(obj).__name__}/{obj.objectName()} at {where[-3:]}")
        return False


@pytest.mark.parametrize("look", ["dark", "inherit"])
def test_nothing_shows_as_a_window(qapp, ssh_server, look):
    from shellcentral.gui import NikShBridgeWidget
    host = QWidget()
    column = QVBoxLayout(host)
    host.field = QLineEdit()
    column.addWidget(host.field)
    host.resize(1200, 800)
    host.show()
    host.activateWindow()
    assert QTest.qWaitForWindowActive(host)
    pressed = []
    key = QShortcut(QKeySequence("Ctrl+1"), host)
    key.activated.connect(lambda: pressed.append(1))
    watch = Watch()
    qapp.installEventFilter(watch)
    try:
        shell = NikShBridgeWidget(host, theme=look)
        column.addWidget(shell, 1)
        qt_pump(100)
        win = shell.main_window
        assert watch.seen == [] and host.isActiveWindow()
        for size in ((1200, 800), (900, 420), (700, 330), (1200, 800)):     # its layouts
            host.resize(*size)
            qt_pump(50)
        win.show_sessions(True)
        local = shell.open_local_terminal().widget
        session = shell.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                                    password="good", ignore_host_key=True, name="t")
        assert wait_until(lambda: session.state == "connected")
        for page in ("Files", "Logs", "Terminal"):
            win._show_inner(page)
            qt_pump(100)
        win.toggle_split()
        qt_pump(100)
        win.toggle_split()
        win.toggle_pin(local)
        qt_pump(100)
        win.toggle_pin(local)
        win.set_compact_layout(True, save=False)
        win._log_dock.show()
        win.set_compact_layout(False, save=False)
        win.open_home()
        qt_pump(100)
        assert watch.seen == []
        assert host.isActiveWindow()
        host.field.setFocus()
        QTest.keyClick(host.field, Qt.Key_1, Qt.ControlModifier)
        assert pressed == [1] and QApplication.focusWidget() is host.field
    finally:
        qapp.removeEventFilter(watch)
        shell.shutdown(wait=5)
        host.deleteLater()

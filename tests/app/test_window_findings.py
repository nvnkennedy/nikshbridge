"""What the user found in NikShBridge 1.1.0's window (20.12.): its version at the bottom, as Shell Central's had it; the
'adb & scrcpy' window, opened from Settings, in front and usable."""

import pytest


@pytest.fixture
def window(gui, monkeypatch):
    from nikshbridge.gui import main_window
    win = main_window.MainWindow()
    yield win
    monkeypatch.setattr(win, "_all_sessions", lambda: [])
    win.shut_down()
    win.deleteLater()


def test_the_version_is_at_the_bottom(window):
    from PySide6.QtWidgets import QAbstractButton, QLabel
    from nikshbridge import __version__
    bar = window.statusBar()
    texts = [w.text() for kind in (QAbstractButton, QLabel) for w in bar.findChildren(kind) if w.isVisibleTo(window)]
    assert f"NikShBridge {__version__}" in texts, texts


def test_the_tools_window_opened_from_settings_is_in_front_and_usable(window, gui):
    """Settings is modal: every other window waits behind it. Its 'adb & scrcpy' button opened the tools window as a plain
    one - behind Settings, and nothing in it could be clicked until Settings closed."""
    from PySide6.QtWidgets import QApplication, QDialog
    settings_box = QDialog(window)
    settings_box.setModal(True)
    settings_box.show()
    gui(lambda: QApplication.activeModalWidget() is settings_box, 5)
    try:
        window.device_actions().show_tools()
        tools = window.device_actions()._tools
        assert gui(lambda: tools.isVisible(), 5)
        assert QApplication.activeModalWidget() is tools, "the tools window waits behind the open Settings"
    finally:
        window.device_actions()._tools.close()
        settings_box.close()

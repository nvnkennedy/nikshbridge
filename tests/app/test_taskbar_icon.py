"""M6 (item 47, the picture "M5 + M6" OKed 18.12.): the taskbar and window icon follow Windows' taskbar mode - icon-light on a light
taskbar, the dark tile on a dark one - also when the mode changes while NikShBridge runs; a hosted window leaves the icon to its host."""
import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def window(gui, monkeypatch):
    from nikshbridge.gui import main_window, theme
    light = {"on": False}
    monkeypatch.setattr(theme, "taskbar_is_light", lambda: light["on"])
    made = main_window.MainWindow()
    made.show()                          # (as at a real start: the icon is set once the window shows)
    made.light = light
    yield made
    made.shut_down()
    made.deleteLater()


def test_the_icon_follows_the_taskbars_mode_not_the_theme(window):
    from nikshbridge.gui import theme
    assert window._icon_mode == "dark"
    window.light["on"] = True
    window._follow_taskbar()
    assert window._icon_mode == "light"
    window.set_theme("dark") if hasattr(window, "set_theme") else None
    assert window._icon_mode == "light"          # (the window's own theme does not decide it)
    assert theme.icon_path("light", "ico").endswith("icon-light.ico")


def test_hosted_the_icon_is_the_hosts(gui, monkeypatch):
    from nikshbridge.gui import main_window, theme
    monkeypatch.setattr(theme, "taskbar_is_light", lambda: True)
    win = main_window.MainWindow(options=main_window.WindowOptions(embedded=True))
    win.show()
    try:
        assert getattr(win, "_icon_mode", None) is None
    finally:
        win.shut_down()
        win.deleteLater()


def test_the_mode_is_read_from_windows():
    import sys
    from nikshbridge.gui import theme
    assert theme.taskbar_is_light() in (True, False)
    if sys.platform != "win32":
        assert theme.taskbar_is_light() is False

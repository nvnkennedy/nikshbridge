"""M3 (item 21, the picture "M3 Sessions panel, narrow window" OKed 18.12.): too narrow for the panel and the page side by side, the
panel opens over the page (a window of its own: above a running screen, with a shadow); picking a session, a click elsewhere or Esc
folds it; the page does not move. Wide, it stands beside the page as before."""
import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def window(gui):
    from nikshbridge.gui import main_window
    made = main_window.MainWindow()
    made.resize(1400, 800)
    made.show()
    gui(lambda: made.isVisible(), 5)
    yield made
    made.shut_down()
    made.deleteLater()


def test_narrow_the_panel_lies_over_the_page_and_the_page_stays(gui, window, monkeypatch):
    from nikshbridge.gui import settings
    window.toggle_sidebar(False)
    gui(lambda: window._sessions_panel.isHidden(), 5)
    shown_before = settings.get("sessions_shown")
    monkeypatch.setattr(window, "_narrow", lambda: True)
    page = window.centralWidget()
    before = page.geometry()
    window.toggle_sidebar(True)
    pop = window._sessions_pop
    assert gui(lambda: pop.isVisible(), 5)
    assert pop.isAncestorOf(window._sessions_panel) and window._sessions_panel.isVisible()
    gui(lambda: False, 0.3)
    assert page.geometry() == before and settings.get("sessions_shown") == shown_before
    pop.hide()                                       # (a click elsewhere or Esc: Qt closes the popup)
    assert gui(lambda: not pop.isAncestorOf(window._sessions_panel) and window._sessions_panel.isHidden(), 5)


def test_picking_a_session_folds_it(gui, window, monkeypatch):
    from nikshbridge.gui.sessions_panel import ROLE_KIND
    window.store.save({"name": "Console B", "type": "local"})
    window.refresh_sessions()
    monkeypatch.setattr(window, "_narrow", lambda: True)
    window.toggle_sidebar(True)
    pop = window._sessions_pop
    assert gui(lambda: pop.isVisible(), 5)
    lst = window.session_list
    item = next(lst.item(i) for i in range(lst.count()) if lst.item(i).data(ROLE_KIND) == "saved")
    lst.itemActivated.emit(item)
    assert gui(lambda: not pop.isVisible(), 5)


def test_wide_it_stands_beside_the_page(gui, window, monkeypatch):
    monkeypatch.setattr(window, "_narrow", lambda: False)
    window.toggle_sidebar(True)
    assert gui(lambda: window._sessions_panel.isVisible(), 5)
    pop = getattr(window, "_sessions_pop", None)
    assert pop is None or not pop.isVisible()


def test_narrow_is_measured_from_the_least_widths(gui, window):
    window.resize(1600, 800)
    gui(lambda: False, 0.2)
    assert window._narrow() is False
    window.toggle_sidebar(False)          # (shown, the panel and the page's least widths are the window's least: it gets no narrower)
    gui(lambda: window._sessions_panel.isHidden(), 5)
    gui(lambda: False, 0.3)
    window.resize(window._sessions_panel.minimumWidth() + 200, 800)
    gui(lambda: False, 0.2)
    assert window._narrow() is True


def test_a_window_made_narrow_folds_the_panel_and_wide_again_brings_it_back(gui, window, monkeypatch):
    from nikshbridge.gui import settings
    window.toggle_sidebar(True)
    assert gui(lambda: window._sessions_panel.isVisible(), 5) and settings.get("sessions_shown")
    narrow = {"on": True}
    monkeypatch.setattr(window, "_narrow", lambda: narrow["on"])
    window._follow_width()
    assert window._sessions_panel.isHidden() and settings.get("sessions_shown")          # (folded; still wanted)
    narrow["on"] = False
    window._follow_width()
    assert window._sessions_panel.isVisible()


def test_inside_a_host_nothing_folds_the_host_owns_the_room(gui, window, monkeypatch):
    """(CI 50482181324: a host's 800 px slot counted as narrow on Linux and the tabs moved.) In a host the panel stays as the host
    set it: the host has its own setting for it."""
    window.toggle_sidebar(True)
    assert gui(lambda: window._sessions_panel.isVisible(), 5)
    monkeypatch.setattr(window, "embedded", True)
    monkeypatch.setattr(window, "_narrow", lambda: True)
    window._follow_width()
    assert window._sessions_panel.isVisible()
    window.toggle_sidebar(False)
    window.toggle_sidebar(True)
    pop = getattr(window, "_sessions_pop", None)
    assert (pop is None or not pop.isVisible()) and window._sessions_panel.isVisible()


def test_a_page_that_would_like_more_room_does_not_make_the_window_narrow(gui, window, monkeypatch):
    """(The built program, 19.12.: at 1024 px the panel folded, because the start page asked for its preferred ~830 px. The decision:
    measured from the least widths.)"""
    from PySide6.QtCore import QSize
    page = window.centralWidget()
    monkeypatch.setattr(page, "sizeHint", lambda: QSize(900, 600))
    window.resize(1024, 700)
    gui(lambda: False, 0.2)
    assert window._narrow() is False

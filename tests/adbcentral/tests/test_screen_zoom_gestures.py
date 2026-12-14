"""Remote Control: zoom and pan with the mouse.

Ctrl + wheel over the screen zooms in and out where the pointer is (Fit and
Fill existed, the wheel did not); a zoomed picture is moved with Ctrl + drag
(or a middle-button drag around it), with the wheel around it, or with the
scroll bars.  Over scrcpy's own picture the mouse is scrcpy's: while Ctrl is
held there, its window lets the mouse through to NikShBridge's (a disabled
child window gets no mouse input), and takes it back when Ctrl is let go.

Headless (Qt offscreen) apart from the one test of real Windows windows."""

import os
import types

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QWheelEvent  # noqa: E402

from test_screen_start_and_zoom import _pump, _showing, panel  # noqa: E402,F401  (a fixture)
from adbcentral.gui import mirror_panel as mp  # noqa: E402


def _wheel(widget, local, steps=1, modifiers=Qt.ControlModifier, units=120):
    where = QPointF(local)
    event = QWheelEvent(where, QPointF(widget.mapToGlobal(local)), QPoint(), QPoint(0, units * steps),
                        Qt.NoButton, modifiers, Qt.NoScrollPhase, False)
    return event


def _send_wheel(panel, local, steps=1, modifiers=Qt.ControlModifier, units=120):  # noqa: F811
    event = _wheel(panel.container, local, steps, modifiers, units)
    return panel.eventFilter(panel.container, event)


def _mouse(panel, kind, local, button=Qt.LeftButton, modifiers=Qt.ControlModifier):  # noqa: F811
    widget = panel.container
    event = QMouseEvent(kind, QPointF(local), QPointF(widget.mapToGlobal(local)), button,
                        button if kind != QEvent.MouseButtonRelease else Qt.NoButton, modifiers)
    return panel.eventFilter(widget, event)


def _picture_point(panel, local):
    """Which part of the picture (0 to 1 across and down) is under *local*."""
    area = panel.container.rect()
    x, y, w, h = mp._picture_rect(area.width(), area.height(), panel._video_aspect, panel._zoom, *panel._pan)
    return (local.x() - x) / w, (local.y() - y) / h


def test_ctrl_wheel_zooms_where_the_pointer_is(panel, monkeypatch):  # noqa: F811
    panel.container.resize(800, 600)
    _showing(panel, monkeypatch, aspect=0.5)  # fitted: 300 x 600, centred
    point = QPoint(500, 150)
    before = _picture_point(panel, point)
    assert _send_wheel(panel, point)
    assert panel._zoom == 1.25 and panel.btn_zoom.text() == "125%"
    for _ in range(2):  # 1.5, 2.0
        assert _send_wheel(panel, point)
    assert panel._zoom == 2.0
    after = _picture_point(panel, point)
    # the same part stays under the pointer, up and down; across, the 600 px
    # picture still fits its 800 px place, and stays in its middle
    assert after[1] == pytest.approx(before[1], abs=0.01)
    assert panel._pan[1] != 0.5
    area = panel.container.rect()
    assert mp._picture_rect(area.width(), area.height(), 0.5, 2.0, *panel._pan)[0] == 100
    assert _send_wheel(panel, point, steps=-8)
    assert panel._zoom == 1.0 and panel.btn_zoom.text() == "Fit"


def test_a_touchpads_small_steps_add_up(panel, monkeypatch):  # noqa: F811
    panel.container.resize(800, 600)
    _showing(panel, monkeypatch)
    for _ in range(2):
        assert _send_wheel(panel, QPoint(400, 300), units=40)
    assert panel._zoom == 1.0
    assert _send_wheel(panel, QPoint(400, 300), units=40)
    assert panel._zoom == 1.25


def test_the_wheel_alone_is_left_alone_at_fit(panel, monkeypatch):  # noqa: F811
    panel.container.resize(800, 600)
    _showing(panel, monkeypatch)
    assert not _send_wheel(panel, QPoint(400, 300), modifiers=Qt.NoModifier)
    assert panel._zoom == 1.0


def test_the_wheel_around_a_zoomed_picture_moves_it(panel, monkeypatch):  # noqa: F811
    panel.container.resize(800, 600)
    _showing(panel, monkeypatch)
    panel._zoom_to(2.0)  # 600 x 1200 in 800 x 600: up and down only
    assert _send_wheel(panel, QPoint(50, 300), steps=-1, modifiers=Qt.NoModifier)
    assert panel._pan == pytest.approx([0.5, 0.6])  # 60 px of 600
    assert panel._pan_v.value() == round(0.6 * panel._pan_v.maximum())


def test_ctrl_drag_moves_a_zoomed_picture(panel, qapp, monkeypatch):  # noqa: F811
    panel.container.resize(800, 600)
    _showing(panel, monkeypatch)
    fits = []
    monkeypatch.setattr(panel, "_fit", lambda: fits.append(list(panel._pan)))
    assert not _mouse(panel, QEvent.MouseButtonPress, QPoint(400, 300))  # at Fit: the device's click
    panel._zoom_to(2.0)
    assert _mouse(panel, QEvent.MouseButtonPress, QPoint(400, 300))
    assert _mouse(panel, QEvent.MouseMove, QPoint(400, 240))  # the picture follows the pointer up
    assert _mouse(panel, QEvent.MouseMove, QPoint(400, 180))
    _pump(qapp, 50)
    assert _mouse(panel, QEvent.MouseButtonRelease, QPoint(400, 180), modifiers=Qt.NoModifier)
    assert panel._pan == pytest.approx([0.5, 0.7])  # 120 px of 600
    assert fits[-1] == pytest.approx([0.5, 0.7])
    assert panel._view_drag is None
    # a plain click is the device's
    assert not _mouse(panel, QEvent.MouseButtonPress, QPoint(400, 300), modifiers=Qt.NoModifier)


def test_the_screencap_views_wheel_stays_the_devices_without_ctrl(panel, monkeypatch):  # noqa: F811
    panel.container.resize(800, 600)
    _showing(panel, monkeypatch)
    panel._zoom_to(2.0)
    view = panel.container  # (stands in: the view's own wheel scrolls the device)
    monkeypatch.setattr(panel, "_screencap", view)
    event = _wheel(view, QPoint(400, 300), modifiers=Qt.NoModifier)
    assert not panel._on_view_event(view, event)
    assert panel._on_view_event(view, _wheel(view, QPoint(400, 300)))  # Ctrl: zoom


@pytest.fixture
def through(panel, qapp, monkeypatch):  # noqa: F811
    """A screen embedded and shown; ``state`` drives the pointer, Ctrl, the
    window in front, and records what scrcpy's window was told."""
    panel.resize(800, 600)
    panel.show()
    _pump(qapp, 50)
    _showing(panel, monkeypatch)
    host = panel._ensure_video_host()
    host.setGeometry(0, 0, 400, 300)
    host.show()
    state = types.SimpleNamespace(over=True, ctrl=True, front=True, told=[])
    monkeypatch.setattr(mp, "_let_mouse_through", lambda hwnd, on: state.told.append((hwnd, on)) or True)
    monkeypatch.setattr(mp, "_in_front", lambda hwnd: state.front)
    monkeypatch.setattr(mp.QCursor, "pos", staticmethod(
        lambda: host.mapToGlobal(QPoint(200, 150) if state.over else QPoint(900, 900))))
    monkeypatch.setattr(mp.QGuiApplication, "queryKeyboardModifiers", staticmethod(
        lambda: Qt.ControlModifier if state.ctrl else Qt.NoModifier))
    state.host = host
    return state


def test_holding_ctrl_over_the_picture_lets_the_mouse_through_to_adbcentral(panel, through):  # noqa: F811
    panel._check_view_mode()
    assert panel._view_through and through.told == [(1234, True)]
    panel._check_view_mode()
    assert through.told == [(1234, True)]  # (told once)
    through.ctrl = False
    panel._check_view_mode()
    assert not panel._view_through and through.told[-1] == (1234, False)
    through.ctrl, through.over = True, False  # Ctrl held elsewhere
    panel._check_view_mode()
    assert not panel._view_through
    through.over, through.front = True, False  # another program in front
    panel._check_view_mode()
    assert not panel._view_through


def test_a_drag_keeps_the_mouse_through_until_it_ends(panel, through):  # noqa: F811
    panel._zoom_to(2.0)
    panel._check_view_mode()
    assert panel._view_through and through.host.cursor().shape() == Qt.OpenHandCursor
    host = through.host
    press = QMouseEvent(QEvent.MouseButtonPress, QPointF(200, 150), QPointF(host.mapToGlobal(QPoint(200, 150))),
                        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)  # (Ctrl as seen by the poll)
    assert panel._on_view_event(host, press)
    through.ctrl = False  # Ctrl let go mid-drag
    panel._check_view_mode()
    assert panel._view_through
    release = QMouseEvent(QEvent.MouseButtonRelease, QPointF(200, 150),
                          QPointF(host.mapToGlobal(QPoint(200, 150))), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
    assert panel._on_view_event(host, release)
    panel._check_view_mode()
    assert not panel._view_through and through.told[-1] == (1234, False)


def test_stopping_the_screen_gives_scrcpy_its_mouse_back(panel, through):  # noqa: F811
    panel._view_timer.start()
    panel._check_view_mode()
    assert panel._view_through
    panel._release_viewer()
    assert not panel._view_through and through.told[-1] == (1234, False)
    assert not panel._view_timer.isActive()


@pytest.mark.skipif(os.name != "nt", reason="Windows windows")
def test_a_window_that_lets_the_mouse_through_is_passed_over_by_the_hit_test():
    """What the gestures over scrcpy's picture rest on: Windows routes the
    mouse to the window WindowFromPoint finds, which passes a disabled child
    window by and finds its parent."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                       wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = (wintypes.POINT,)
    user32.DestroyWindow.argtypes = (wintypes.HWND,)
    # a small top-most tool window that takes no focus, and a child over all of
    # it (SS_NOTIFY: a static window is otherwise passed over by the hit test too)
    parent = user32.CreateWindowExW(0x00000008 | 0x00000080 | 0x08000000, "STATIC", "nikshbridge-test",
                                    0x80000000 | 0x10000000 | 0x00000100, 40, 40, 60, 40, None, None, None, None)
    child = user32.CreateWindowExW(0, "STATIC", "", 0x40000000 | 0x10000000 | 0x00000100, 0, 0, 60, 40,
                                   parent, None, None, None)
    try:
        assert parent and child
        point = wintypes.POINT(70, 60)
        if user32.WindowFromPoint(point) not in (child, parent):
            pytest.skip("another top-most window is over the test's")
        assert user32.WindowFromPoint(point) == child
        assert mp._let_mouse_through(child, True)
        assert user32.WindowFromPoint(point) == parent
        assert mp._let_mouse_through(child, False)
        assert user32.WindowFromPoint(point) == child
    finally:
        user32.DestroyWindow(child)
        user32.DestroyWindow(parent)

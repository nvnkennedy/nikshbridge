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
    state = types.SimpleNamespace(over=True, ctrl=True, front=True, told=[], real=mp._let_mouse_through)
    monkeypatch.setattr(mp, "_let_mouse_through", lambda hwnd, on: state.told.append((hwnd, on)) or True)
    monkeypatch.setattr(mp, "_in_front", lambda hwnd: state.front)
    monkeypatch.setattr(mp.QCursor, "pos", staticmethod(
        lambda: host.mapToGlobal(QPoint(200, 150) if state.over else QPoint(900, 900))))
    monkeypatch.setattr(mp.QGuiApplication, "queryKeyboardModifiers", staticmethod(
        lambda: Qt.ControlModifier if state.ctrl else Qt.NoModifier))
    monkeypatch.setattr(mp, "_a_button_is_down", lambda: True, raising=False)  # (no real mouse here)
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


# ---- scrcpy's window is never left switched off -----------------------------------------
# (bench, 15.12.: after Ctrl + wheel, now and then neither clicks nor keys
#  reached the device until the screen was started again)
def test_a_window_still_switched_off_is_switched_on_at_the_next_look(panel, through, monkeypatch):  # noqa: F811
    """scrcpy is busy with the new size when Ctrl is let go, and answers a
    moment later: what counts is the window, not what was asked of it."""
    window = types.SimpleNamespace(off=False, busy=False)

    def let_through(_hwnd, on):
        if window.busy:
            window.busy = False  # (it answers again by the second question)
            return False
        window.off = on
        return True

    monkeypatch.setattr(mp, "_let_mouse_through", let_through)
    monkeypatch.setattr(mp, "_switched_off", lambda _hwnd: window.off, raising=False)
    panel._check_view_mode()
    assert window.off
    through.ctrl, window.busy = False, True
    panel._check_view_mode()
    panel._check_view_mode()
    assert not window.off and not panel._view_through


def test_a_window_found_switched_off_is_switched_on(panel, through, monkeypatch):  # noqa: F811
    through.ctrl = False
    monkeypatch.setattr(mp, "_switched_off", lambda _hwnd: not through.told, raising=False)
    assert not panel._view_through
    panel._check_view_mode()
    assert through.told == [(1234, False)]


def test_a_drag_whose_end_never_came_is_over_once_no_button_is_down(panel, through, monkeypatch):  # noqa: F811
    """Alt+Tab, a message box or a host's window can take the mouse mid-drag:
    the release goes there."""
    panel._zoom_to(2.0)
    panel._check_view_mode()
    host, down = through.host, [True]
    monkeypatch.setattr(mp, "_a_button_is_down", lambda: down[0], raising=False)
    press = QMouseEvent(QEvent.MouseButtonPress, QPointF(200, 150), QPointF(host.mapToGlobal(QPoint(200, 150))),
                        Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier)
    assert panel._on_view_event(host, press)
    through.ctrl = False
    panel._check_view_mode()
    assert panel._view_drag is not None and panel._view_through  # (still dragging)
    down[0] = False
    panel._check_view_mode()
    assert panel._view_drag is None and not panel._view_through
    assert through.told[-1] == (1234, False)


def test_the_keyboard_goes_back_to_scrcpy_after_the_zoom(panel, qapp, through, monkeypatch):  # noqa: F811
    """A switched-off window cannot take the keyboard: what asks for it
    meanwhile waits, and does not settle on the slow way over adb."""
    asked = []
    monkeypatch.setattr(mp, "_focus_embedded_child",
                        lambda *_a: asked.append(panel._view_through) or not panel._view_through)
    monkeypatch.setattr(mp, "_claim_native_focus", lambda *_a: None)
    monkeypatch.setattr(panel, "isActiveWindow", lambda: True)
    panel.container.setFocus()
    monkeypatch.setattr(panel.container, "hasFocus", lambda: True)
    panel._native_keyboard = True
    panel._check_view_mode()
    panel._reassert_native_keyboard()  # (the window came to the front while Ctrl was down)
    assert panel._native_keyboard and not asked
    through.ctrl = False
    panel._check_view_mode()
    _pump(qapp, 120)
    assert panel._native_keyboard and asked == [False]


@pytest.mark.skipif(os.name != "nt", reason="Win32 windows of another process")
def test_a_real_window_that_was_busy_takes_the_mouse_again(panel, through, monkeypatch):  # noqa: F811
    """With Windows' own calls on a hidden window of another process, which
    handles no message for a second just when Ctrl is let go."""
    import time

    from test_hung_scrcpy_window import _StandIn

    window = _StandIn()
    if not window.hwnd:
        pytest.skip("no window could be created in this session")
    try:
        monkeypatch.setattr(mp, "_let_mouse_through", through.real)
        panel._child_hwnd = window.hwnd
        panel._check_view_mode()
        assert mp._switched_off(window.hwnd) and panel._view_through
        window.hang(1)
        through.ctrl = False
        panel._check_view_mode()
        assert mp._switched_off(window.hwnd) and panel._view_through  # (not forgotten)
        until = time.monotonic() + 8
        while panel._view_through and time.monotonic() < until:
            panel._check_view_mode()
            time.sleep(0.04)
        assert not panel._view_through and not mp._switched_off(window.hwnd)
    finally:
        panel._child_hwnd = None
        window.proc.kill()
        window.proc.wait(5)
        mp._silent_until.clear()


# ---- keys let go in another window -------------------------------------------------------
# (bench, 16.12.: the picture stood still without a word. scrcpy does not
#  notice in here that it lost the keyboard: after Alt+Tab, Alt stayed down for
#  it, and each letter was a shortcut of its own; z pauses the picture)
def _told_keys(monkeypatch, held=()):
    posted = []
    api = types.SimpleNamespace(IsWindow=lambda hwnd: True,
                                PostMessageW=lambda hwnd, msg, key, how: posted.append((hwnd, msg, key, how)) or True)
    monkeypatch.setattr(mp, "_IS_WIN", True)
    monkeypatch.setattr(mp, "_win_api", lambda: (None, api))
    monkeypatch.setattr(mp, "_held_modifiers", lambda: frozenset(held))
    return posted


def test_every_modifier_that_is_up_is_told_to_scrcpy(monkeypatch):
    posted = _told_keys(monkeypatch, held=[0xA2])  # (the left Ctrl is still held)
    mp._let_go_of_keys(1234)
    assert len(posted) == 7 and {p[:2] for p in posted} == {(1234, 0x0101)}
    assert [p[2] for p in posted].count(0x12) == 2 and [p[2] for p in posted].count(0x11) == 1
    for *_rest, how in posted:
        assert -(1 << 31) <= how < 0  # (a signed LPARAM; "was down" and "goes up" are its top bits)
        assert how & 0xFFFF == 1 and (how >> 16) & 0xFF in (0x1D, 0x38, 0x2A, 0x36, 0x5B, 0x5C)


@pytest.mark.parametrize("change", ["behind", "back", "let go"])
def test_scrcpy_is_told_when_keys_may_have_been_let_go_elsewhere(panel, through, monkeypatch, change):  # noqa: F811
    told, held = [], [frozenset({0xA4})]
    monkeypatch.setattr(mp, "_let_go_of_keys", told.append)
    monkeypatch.setattr(mp, "_held_modifiers", lambda: held[0])
    through.ctrl, through.front = False, change != "back"
    panel._check_view_mode()
    panel._check_view_mode()
    assert told == []  # (nothing changed)
    if change == "let go":
        held[0] = frozenset()
    else:
        through.front = not through.front
    panel._check_view_mode()
    assert told == [1234]


def test_scrcpy_is_told_when_another_field_takes_the_keyboard(panel, through, monkeypatch):  # noqa: F811
    told = []
    monkeypatch.setattr(mp, "_let_go_of_keys", told.append)
    monkeypatch.setattr(mp, "_release_child_focus", lambda *_a, **_k: True)
    panel._native_keyboard = True
    panel._release_native_keyboard()
    assert told == [1234]

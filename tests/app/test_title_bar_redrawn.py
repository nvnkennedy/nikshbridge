"""A window's title bar that turns dark (or light) is drawn anew at once.

The theme's title bar is set when a window gets the keyboard - after it is on screen. Windows draws a title bar anew only when
the window is activated again: until then its text kept the old colours, unreadable on the new background (the user, 20.12.:
"the text in the header is not seen in dark mode randomly and unless brought up into view")."""

import os
import subprocess
import sys

import pytest

from conftest import ROOT

pytestmark = pytest.mark.skipif(os.name != "nt", reason="the title bars of Windows")


@pytest.fixture
def bar(monkeypatch):
    """A title bar as Windows keeps it, and what was drawn anew."""
    from nikshbridge.gui import title_bars
    state = {"dark": 0, "drawn": []}
    monkeypatch.setattr(title_bars, "_dwm_get", lambda handle, attribute: state["dark"])

    def put(handle, attribute, value):
        state["dark"] = value
        return True
    monkeypatch.setattr(title_bars, "_dwm_set", put)
    monkeypatch.setattr(title_bars, "_redraw_title", lambda handle: state["drawn"].append(handle))
    return state


def test_a_title_bar_that_changes_is_drawn_anew(bar):
    from nikshbridge.gui import title_bars
    assert title_bars.set_dark(77, True) and bar["dark"] == 1
    assert bar["drawn"] == [77], "the title bar turned dark and was not drawn anew"
    assert title_bars.set_dark(77, False) and bar["drawn"] == [77, 77]


def test_one_that_stays_as_it_is_is_left_alone(bar):
    from nikshbridge.gui import title_bars
    bar["dark"] = 1
    assert title_bars.set_dark(77, True)
    assert bar["drawn"] == [], "drawn anew though nothing changed (it would flicker at each focus change)"


def test_on_a_real_window_it_turns_dark_and_back():
    """Windows' own calls, on a window that is never shown on the screen (a process of its own: Qt's real platform)."""
    code = r"""
import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from nikshbridge.gui import title_bars
app = QApplication([])
w = QWidget(); w.setAttribute(Qt.WA_DontShowOnScreen, True); w.show(); app.processEvents()
handle = int(w.winId())
print(title_bars.set_dark(handle, True), title_bars.is_dark(handle), title_bars.set_dark(handle, False), title_bars.is_dark(handle))
"""
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env["PYTHONPATH"] = ROOT
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["True", "True", "True", "False"], done.stdout


def test_a_window_comes_with_the_themes_title_bar_and_a_switch_changes_those_open():
    """(It was set when a window got the keyboard - after it was on screen; one that never got it kept Windows' own colours,
    and a theme switch left the open ones as they were until each was activated.) Qt makes each window with the theme's title
    bar before it is on screen, and a switch changes those open. Windows' own calls, on windows never shown."""
    code = r"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog
from nikshbridge.gui import theme, title_bars
app = QApplication([])

def made():
    d = QDialog(); d.setAttribute(Qt.WA_DontShowOnScreen, True)
    return d, int(d.winId())
theme.set_active("light"); title_bars.follow(app)
white, white_handle = made()
theme.set_active("dark"); title_bars.theme_changed("dark"); app.processEvents()
black, black_handle = made()
print(title_bars.is_dark(white_handle) is not None, title_bars.is_dark(black_handle), title_bars.is_dark(white_handle))
theme.set_active("light"); title_bars.theme_changed("light"); app.processEvents()
print(title_bars.is_dark(white_handle), title_bars.is_dark(black_handle))
"""
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env["PYTHONPATH"] = ROOT
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["True", "True", "True", "False", "False"], done.stdout


def test_a_window_that_comes_on_screen_has_its_title_drawn_anew(gui, monkeypatch):
    """A dark window that came up behind another program had its title's text in a light one's colours until it was
    activated (the user, 20.12., after the first fix). Each window of ours that comes on screen is drawn once more."""
    from nikshbridge.gui import title_bars
    drawn = []
    monkeypatch.setattr(title_bars, "_has_title", lambda handle: handle == 4242)
    monkeypatch.setattr(title_bars, "_redraw_title", drawn.append)
    title_bars._shown(None, 0x8002, 4242, 0, 0, 0, 0)
    title_bars._shown(None, 0x8002, 4242, -4, 0, 0, 0)          # (a part of it, not the window)
    title_bars._shown(None, 0x8002, 5151, 0, 0, 0, 0)           # (no title bar: a menu, a tooltip)
    gui(lambda: drawn, 2)
    assert drawn == [4242]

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

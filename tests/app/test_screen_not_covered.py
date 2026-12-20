"""An embedded device screen is not covered by the window's other parts.

The screen's holder is a native window (scrcpy's window lives in it). Qt by default turns every sibling of a native widget into
a native window too: in NikShBridge's own window that made the work area, the session list, the log, the status bar and the
menu bar native when a screen was embedded - and the work area's native window lay over the screen: black (20.12., the user's
phone, NikShBridge 1.1.0). ADB Central sets Qt.AA_DontCreateNativeWidgetSiblings before its QApplication; NikShBridge's start
lost that line."""

import inspect
import os
import subprocess
import sys

from conftest import ROOT

_CHILD = r"""
import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget
if sys.argv[1] == "kept":
    from nikshbridge.gui.app import keep_widgets_in_one_window
    keep_widgets_in_one_window()
app = QApplication([])
win = QMainWindow()
work = QWidget(); win.setCentralWidget(work)
win.resize(800, 600); win.show(); app.processEvents()
holder = QWidget(win)                              # the screen's holder, over the page, as the mirror's _VideoHost
holder.setAttribute(Qt.WA_DontCreateNativeAncestors, True)
holder.setAttribute(Qt.WA_NativeWindow, True)
holder.setGeometry(100, 100, 300, 300); holder.show(); app.processEvents()
print("work-native" if work.internalWinId() else "work-plain", "holder-native" if holder.internalWinId() else "holder-plain")
"""


def _run(mode):
    env = dict(os.environ, PYTHONPATH=ROOT)
    done = subprocess.run([sys.executable, "-c", _CHILD, mode], capture_output=True, text=True, timeout=60, env=env, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def test_by_default_qt_makes_the_work_area_native_beside_a_native_holder():
    """(Why the setting is needed: without it the page's area gets a native window of its own.)"""
    assert _run("default") == ["work-native", "holder-native"]


def test_nikshbridges_setting_keeps_the_work_area_out_of_it():
    assert _run("kept") == ["work-plain", "holder-native"]


def test_both_ways_nikshbridge_starts_set_it_before_the_application():
    from nikshbridge.gui import app, control
    for start in (app.main, control.run_hosted):
        source = inspect.getsource(start)
        assert "keep_widgets_in_one_window()" in source, start.__qualname__
        assert source.index("keep_widgets_in_one_window()") < source.index("QApplication("), start.__qualname__

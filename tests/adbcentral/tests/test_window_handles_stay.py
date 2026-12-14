"""The native windows around an embedded screen are never made anew.

A host program holds the handle of NikShBridge's window, and scrcpy's window
is a child of the screen's own native window: a handle that changed would take
scrcpy's window with it, or leave the host with a dead one.  Qt says
WinIdChange whenever it makes a native window anew, on its offscreen platform
too.  No device, adb or scrcpy is used.
"""

import os
import subprocess
import sys

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtWidgets import QSplitter, QWidget  # noqa: E402

from test_closing_screens import _open, _Tab, window  # noqa: E402,F401


class _Handles(QObject):
    """Records every native window made anew for the widgets it watches."""

    def __init__(self, *widgets):
        super().__init__()
        self.changed = []
        for widget in widgets:
            widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.WinIdChange:
            self.changed.append(obj)
        return False


def test_the_window_and_the_screens_window_keep_their_handles(qapp, window):  # noqa: F811
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    window.show()
    tab = _open(window, _Tab())
    window.tabs.setCurrentWidget(tab)
    tab.show_screen()
    qapp.processEvents()
    panel = tab.panel
    host = panel._ensure_video_host()
    host.show()
    handles = int(window.winId()), int(host.winId())
    watch = _Handles(window, host)

    def same(step):
        qapp.processEvents()
        assert watch.changed == [] and (int(window.winId()), int(host.winId())) == handles, step

    for on in (True, False):
        panel._toggle_max(on)
        same(f"maximize view {on}")
        window.toggle_work_area(on)
        same(f"work area {on}")
    for theme in ("light", "dark"):
        window._apply_theme(theme, persist=False, announce=False)
        same(f"theme {theme}")
    for layout in ("compact", "standard"):
        window.set_layout_mode(layout, persist=False)
        same(f"layout {layout}")
    # the split view: the page moves into a pane of a splitter, and back
    splitter = QSplitter(window)
    splitter.addWidget(panel)
    splitter.show()
    panel.ensure_embedded()
    panel._ensure_video_host()
    same("split")
    tab.layout().addWidget(panel)
    panel._ensure_video_host()
    same("split closed")
    other = QWidget()
    window.tabs.addTab(other, "other")
    window.tabs.setCurrentWidget(other)
    same("another page")
    window.tabs.setCurrentWidget(tab)
    same("back")
    for state in (Qt.WindowMinimized, Qt.WindowMaximized, Qt.WindowNoState):
        window.setWindowState(state)
        same(f"window state {state}")
    panel._scrcpy = None


_ON_WINDOWS = r'''
import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
import adbcentral.gui.mirror_panel as mp

app = QApplication([])
tops = []
for _ in range(2):
    top = QWidget()
    top.setAttribute(Qt.WA_DontShowOnScreen, True)
    QVBoxLayout(top)
    top.resize(800, 600)
    top.show()
    tops.append(top)
panel = mp.MirrorPanel(type("Handler", (), {"serial": "s", "config": None})(), {"name": "s"})
tops[0].layout().addWidget(panel)
app.processEvents()
host = panel._ensure_video_host()
host.show()
before = [int(w.winId()) for w in (*tops, host)]
tops[1].layout().addWidget(panel)  # into another window
panel._ensure_video_host()
app.processEvents()
after = [int(w.winId()) for w in (*tops, host)]
print(app.platformName(), before == after, host.window() is tops[1], flush=True)
'''


@pytest.mark.skipif(os.name != "nt", reason="Windows' own window handles")
def test_the_screens_window_keeps_its_handle_in_another_window(tmp_path):
    """On the Windows platform (nothing shows on screen): scrcpy's window
    would be destroyed with the native window it lies in."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, QT_QPA_PLATFORM="windows", PYTHONPATH=root, HOME=str(tmp_path),
               USERPROFILE=str(tmp_path), NIKSHBRIDGE_AUTO_FETCH="0", NIKSHBRIDGE_NO_LAUNCHER="1")
    done = subprocess.run([sys.executable, "-c", _ON_WINDOWS], cwd=root, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.stdout.split() == ["windows", "True", "True"], (done.stdout, done.stderr)

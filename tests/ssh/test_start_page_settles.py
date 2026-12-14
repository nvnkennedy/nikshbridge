"""The start page's card and its shortcuts settle on one width: each used to
follow the other for ever, until the stack was full and the program was gone."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# in a process of its own: the fault ends it. The theme comes and goes (other
# fonts, other sizes) at every few pixels of width, the Sessions panel open.
_CODE = """
from PySide6.QtWidgets import QApplication
app = QApplication([])
from shellcentral.gui import theme
from shellcentral.gui.main_window import MainWindow
from shellcentral.gui.start_page import StartPage
calls = [0]
fit = StartPage._fit_keys
def counted(self, room):
    calls[0] += 1
    assert calls[0] < 400, 'the widths do not settle'
    fit(self, room)
StartPage._fit_keys = counted
win = MainWindow()
win.show()
most = 0
for width in range(760, 1400, 8):
    for sheet in ('', theme.stylesheet('dark')):
        win.resize(width, 700)
        calls[0] = 0
        app.setStyleSheet(sheet)
        for _ in range(3):
            app.processEvents()
        most = max(most, calls[0])
        card = win._home.card
        assert card.isHidden() or card.width() <= win._home.width(), width
print('SETTLED', most, flush=True)
import os
os._exit(0)
"""


def test_the_card_and_the_shortcuts_settle(tmp_path):
    env = dict(os.environ, SHELLCENTRAL_HOME=str(tmp_path), HOME=str(tmp_path),
               USERPROFILE=str(tmp_path), QT_QPA_PLATFORM="offscreen",
               PYTHONPATH=os.pathsep.join([ROOT, os.environ.get("PYTHONPATH", "")]))
    done = subprocess.run([sys.executable, "-c", _CODE], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=240)
    assert "SETTLED" in done.stdout, f"exit {done.returncode}\n{done.stdout}\n{done.stderr[-1500:]}"

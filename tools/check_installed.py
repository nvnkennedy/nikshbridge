"""Run with the Python of a clean install: everything imports, the window opens at each screen size, a worker starts and ends."""
import importlib
import os
import pkgutil
import sys

import nikshbridge

for module in pkgutil.walk_packages(nikshbridge.__path__, "nikshbridge."):
    if not module.name.endswith("__main__"):
        importlib.import_module(module.name)
from PySide6.QtWidgets import QApplication  # noqa: E402

from nikshbridge.gui import settings  # noqa: E402
from nikshbridge.gui.main_window import MainWindow  # noqa: E402
from nikshbridge.worker import Worker  # noqa: E402

if "nikshbridge-install-" not in os.path.expanduser("~"):
    sys.exit("this needs a user profile of its own (tools/release.py makes one)")
settings.save({"make_shortcut_first_run": False})
app = QApplication.instance() or QApplication([])
window = MainWindow()
for width, height in ((1093, 614), (1366, 728), (1280, 680), (2560, 1400)):    # what is left of common screens, in logical pixels
    window.resize(width, height)
    window.show()
    app.processEvents()
    low = window.minimumSizeHint()
    if low.width() > width - 30 or low.height() > height - 30:
        sys.exit(f"the window needs {low.width()} x {low.height()}, a screen of {width} x {height} is too small for it")
with Worker() as worker:
    assert worker._host.ping()
print("the installed package works")
window.close()

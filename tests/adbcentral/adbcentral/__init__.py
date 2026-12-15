"""``adbcentral`` for the tests of ADB Central (see tests/alias.py)."""

import os
import sys

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path += [os.path.dirname(_HERE), _HERE]
import alias  # noqa: E402


# (see absent.py)
_ABSENT = {"app", "main_window", "control_api", "connect_dialog", "session_dialog", "settings_dialog", "welcome",
           "sessions", "split_workspace", "page_bar", "host_pause", "local_terminal", "terminal"}


def _place(name):
    parts = name.split(".")[1:]
    if parts == ["gui", "device_tab"]:
        parts = ["gui", "device"]
    elif parts == ["gui", "admin_shell"]:            # (serves every shell of this PC)
        return "nikshbridge.gui.admin_shell"
    elif parts[:1] == ["gui"] and parts[1:] and parts[1] in _ABSENT:
        return "absent"
    return ".".join(["nikshbridge.adb", *parts])


alias.install("adbcentral", _place, __spec__, {"ADBCENTRAL_HOME": "NIKSHBRIDGE_HOME"})

# the old tests look for the engine's files in ~/.adbcentral; NikShBridge's own place for them is checked in tests/app
from nikshbridge.adb import config as _config  # noqa: E402

_config.user_dir = lambda: os.path.join(os.path.expanduser("~"), ".adbcentral")

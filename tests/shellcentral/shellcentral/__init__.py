"""``shellcentral`` for the tests of Shell Central (see tests/alias.py)."""

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import alias  # noqa: E402

_ENGINE = {"_folder_copy", "_logging", "_refused", "_transfer", "config", "core", "credentials", "exceptions", "ftp", "pool", "serial_handler", "tunnel",
           "winrm_bootstrap"}
_KIND = {"session_widgets", "ssh_setup", "log_sources", "tab_completion"}


def _place(name):
    parts = name.split(".")[1:]
    if not parts:
        return "nikshbridge.ssh.engine"
    if parts[0] in _ENGINE:
        return "nikshbridge.ssh.engine." + ".".join(parts)
    if parts[0] in ("cli", "__main__"):
        return "nikshbridge.ssh." + parts[0]
    if len(parts) > 1 and parts[0] == "gui" and parts[1] in _KIND:
        return "nikshbridge.ssh.gui." + parts[1]
    return "nikshbridge." + ".".join(parts)


os.environ["NIKSHBRIDGE_WORKERS"] = "0"                 # the old tests look into the engine's objects
alias.install("shellcentral", _place, __spec__, {"SHELLCENTRAL_HOME": "NIKSHBRIDGE_HOME"})

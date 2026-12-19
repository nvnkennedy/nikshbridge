"""Self-update logic with no GUI dependency.

The GUI's "Check updates" button drives this, but nothing here imports Qt, so it
can be tested headless and reused from the command line.

Updating a running, pip-installed Windows exe has three traps this module is
built around:

* the exe is locked while the app runs, and pip removes the old version before
  installing the new one — so the helper must wait for the app to really exit
  (by PID), not sleep and hope;
* "the interpreter that owns this install" has to be found from where the exe
  actually lives; guessing a ``python`` from PATH can upgrade a *different*
  Python and then report success;
* a zero exit code from pip is not proof — the installed version is read back.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Optional

from . import __version__

PYPI_JSON = "https://pypi.org/pypi/nikshbridge/json"
RELEASES_URL = "https://github.com/nvnkennedy/nikshbridge/releases/latest"


def version_tuple(version: str) -> tuple:
    """Numeric parts of a version; only the LEADING digits of each chunk count,
    so ``1.3.0rc1`` reads as (1, 3, 0) rather than something newer than 1.3.0."""
    parts = []
    for chunk in str(version).split("."):
        match = re.match(r"\d+", chunk)
        parts.append(int(match.group()) if match else 0)
    return tuple(parts)


def is_newer(latest: Optional[str], current: Optional[str] = None) -> bool:
    """True if *latest* is a later version than *current* (default: this one)."""
    current = __version__ if current is None else current
    if not latest:
        return False
    a, b = version_tuple(latest), version_tuple(current)
    width = max(len(a), len(b))            # so 1.6 == 1.6.0
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def latest_version(timeout: float = 5.0) -> Optional[str]:
    """The newest release on PyPI, or None if it could not be fetched."""
    return latest_or_why(timeout)[0] or None


def latest_or_why(timeout: float = 5.0) -> tuple:
    """``(version, "")``, or ``("", why)``: ``"not_listed"`` (PyPI has no
    NikShBridge yet: 404) or ``"unreachable"`` (no answer, or not one to read)."""
    try:
        request = urllib.request.Request(
            PYPI_JSON, headers={"User-Agent": f"nikshbridge/{__version__}"})
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            return str(json.load(reply)["info"]["version"]), ""
    except urllib.error.HTTPError as exc:
        return "", "not_listed" if exc.code == 404 else "unreachable"
    except Exception:
        return "", "unreachable"


def owning_python(exe_path: Optional[str] = None) -> Optional[str]:
    """The interpreter whose ``site-packages`` holds the bundled GUI exe.

    The bundled app unpacked from the wheel (bundled.py) records that Python
    beside its exe; an exe at ``<site-packages>/shellcentral/bin/`` (as before
    1.0.1) is placed by where it lives. Returns None for a standalone download
    pip knows nothing about, or when no interpreter can be found next to that
    ``site-packages`` — in both cases there is nothing pip can safely upgrade.
    """
    exe_path = os.path.abspath(exe_path or sys.executable)
    # the bundled app, unpacked from the wheel to %LOCALAPPDATA% (bundled.py):
    # it records the Python that unpacked it
    from .bundled import SOURCE
    try:
        with open(os.path.join(os.path.dirname(exe_path), SOURCE), encoding="utf-8") as fh:
            recorded = json.load(fh).get("python")
        if isinstance(recorded, str) and os.path.isfile(recorded):
            # pip in python.exe: PowerShell does not wait for the windowed pythonw.exe
            console = os.path.join(os.path.dirname(recorded), "python.exe")
            if os.path.basename(recorded).lower() == "pythonw.exe" and os.path.isfile(console):
                return console
            return recorded
    except (OSError, ValueError, AttributeError):
        pass
    package = os.path.dirname(os.path.dirname(exe_path))       # …/shellcentral
    site_packages = os.path.dirname(package)
    if (os.path.basename(package).lower() != "nikshbridge"
            or os.path.basename(site_packages).lower() != "site-packages"):
        return None
    prefix = os.path.dirname(os.path.dirname(site_packages))   # above Lib/
    for relative in ("python.exe", os.path.join("Scripts", "python.exe"),
                     os.path.join("bin", "python3"), os.path.join("bin", "python")):
        candidate = os.path.join(prefix, relative)
        if os.path.isfile(candidate):
            return candidate
    return None


def installed_by_pip() -> bool:
    """This program runs from a package pip put into this Python on Windows (no source folder, no "pip install -e"): the update's own
    script may replace it."""
    if os.name != "nt":
        return False
    import importlib.metadata
    try:
        dist = importlib.metadata.distribution("nikshbridge")
        url = json.loads(dist.read_text("direct_url.json") or "{}")
        ours = os.path.join(os.path.dirname(os.path.abspath(__file__)), "update.py")
        return not (url.get("dir_info") or {}).get("editable") and (dist.read_text("INSTALLER") or "").strip() == "pip" \
            and os.path.samefile(str(dist.locate_file("nikshbridge/update.py")), ours)
    except (importlib.metadata.PackageNotFoundError, OSError, ValueError):
        return False


def console_python(python: str) -> str:
    """python.exe beside *python*, which may be pythonw.exe: PowerShell waits for the former only."""
    console = os.path.join(os.path.dirname(python), "python.exe")
    return console if os.path.basename(python).lower() == "pythonw.exe" and os.path.isfile(console) else python


_PS_QUOTES = "'‘’‚‛"


def _ps_quote(value) -> str:
    """A PowerShell single-quoted literal. Every quote PowerShell ends such a
    string at is doubled: ' and the typographic U+2018..U+201B."""
    return "'" + "".join(c * 2 if c in _PS_QUOTES else c for c in str(value)) + "'"


def build_update_script(python: str, version: str, relaunch: str, wait_pid: int,
                        relaunch_args: str = "") -> str:
    """The PowerShell helper that upgrades to exactly *version* and relaunches
    (*relaunch* with *relaunch_args*)."""
    message = "[System.Windows.MessageBox]::Show"
    start = f"Start-Process -FilePath {_ps_quote(relaunch)}"
    if relaunch_args:
        start += f" -ArgumentList {_ps_quote(relaunch_args)}"
    manual = "Open a terminal and run:`n`n    pip install -U nikshbridge"
    return f"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName PresentationFramework
$py = {_ps_quote(python)}
# The running exe is locked until the app exits, and pip removes the old version
# before installing the new one - so wait for the app itself, not a fixed delay.
try {{ Wait-Process -Id {int(wait_pid)} -Timeout 120 }} catch {{}}
if (Get-Process -Id {int(wait_pid)}) {{
  {message}("NikShBridge is still running, so it was not updated. Close it, then:`n`n    pip install -U nikshbridge","NikShBridge update") | Out-Null
  exit 1
}}
& $py -m pip install --upgrade --no-input {_ps_quote("nikshbridge==" + version)}
$code = $LASTEXITCODE
# pip's exit code is not proof: read the installed version back
$installed = (& $py -c "import nikshbridge; print(nikshbridge.__version__)" | Out-String).Trim()
if ($code -eq 0 -and $installed -eq {_ps_quote(version)}) {{
  {message}("NikShBridge has been updated to {version}.","NikShBridge update") | Out-Null
  {start}
}} else {{
  {message}("Couldn't update automatically (installed version: $installed). {manual}","NikShBridge update") | Out-Null
}}
"""


def spawn_update(version: str, python: str, relaunch: str,
                 wait_pid: Optional[int] = None, relaunch_args: str = "") -> bool:
    """Start the detached helper. The caller must then exit the app."""
    script = build_update_script(python, version, relaunch,
                                 os.getpid() if wait_pid is None else wait_pid,
                                 relaunch_args)
    try:
        detached = 0x00000008 | 0x00000200     # DETACHED_PROCESS | NEW_PROCESS_GROUP
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            creationflags=detached if os.name == "nt" else 0, close_fds=True)
        return True
    except Exception:
        return False

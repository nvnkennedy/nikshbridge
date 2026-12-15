"""The environment a shell of the user gets: theirs, not this program's."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager


def _registry_path() -> list:
    """The folders in PATH as Windows has them now (a program installed since this one started is in there)."""
    import winreg
    found = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as handle:
                value, _kind = winreg.QueryValueEx(handle, "Path")
            found += [os.path.expandvars(folder) for folder in str(value).split(os.pathsep) if folder.strip()]
        except OSError:
            pass
    return found


def _inside(path: str, folder: str) -> bool:
    path, folder = (os.path.normcase(os.path.abspath(p)) for p in (path, folder))
    return path == folder or path.startswith(folder + os.sep)


def shell_environment(base=None) -> dict:
    """*base* (None: this program's) without what only concerns this program or the one that started it."""
    env = dict(os.environ if base is None else base)
    packed = getattr(sys, "_MEIPASS", None)          # (the program that needs no Python: its own folder is in there)
    for name in list(env):
        upper = name.upper()
        if upper.startswith(("_PYI", "_MEIPASS")) or packed and upper in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH") \
                and _inside(env[name].split(os.pathsep)[0], packed):
            del env[name]
        elif os.name == "nt" and (upper == "NODEFAULTCURRENTDIRECTORYINEXEPATH" or upper == "PSMODULEPATH"):
            # some consoles of editors set the first one, and cmd then does not run tool.exe of the current folder; the second one is
            # PowerShell 7's when this program was started from it, and hides Windows PowerShell's own modules (which sets it itself)
            del env[name]
    path = next((n for n in env if n.upper() == "PATH"), "PATH")
    folders = [f for f in env.get(path, "").split(os.pathsep) if f and not (packed and _inside(f, packed))]
    if os.name == "nt":
        have = {os.path.normcase(f.rstrip("\\/")) for f in folders}
        folders += [f for f in _registry_path() if os.path.normcase(f.rstrip("\\/")) not in have]
    if folders:
        env[path] = os.pathsep.join(folders)
    return env


@contextmanager
def own_libraries():
    """While a shell starts: the packed program's folder for libraries is not handed on (a Python or Qt tool would load them)."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        yield
        return
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.SetDllDirectoryW.argtypes = (ctypes.c_wchar_p,)
    before = ctypes.create_unicode_buffer(32768)
    kernel.GetDllDirectoryW(32768, before)
    kernel.SetDllDirectoryW(None)
    try:
        yield
    finally:
        if before.value:
            kernel.SetDllDirectoryW(before.value)

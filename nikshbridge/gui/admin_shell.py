"""PowerShell and Command Prompt as administrator.

Windows gives a running program no administrator rights, and neither what it
starts: a shell in the Terminal page has the rights NikShBridge has.  An
administrator shell is therefore a window of its own.  Windows asks for it
(the "User Account Control" question), and the window opens in the folder of
the terminal it was asked from, with that terminal's device and adb.

Nothing connects NikShBridge with it afterwards.  An administrator shell shown
inside the page would take its keys from this program, and so from any other
program of this user: that question of Windows would protect nothing.

What is passed on are a folder, a device's serial, an address and the path of
adb, each put between quotes it cannot leave; one that could is left out.
"""
from __future__ import annotations

import ntpath
import os
import re



def _system_root() -> str:
    """Windows' own folder, as Windows says it: not by a variable that another program may have set, for what gets administrator rights."""
    if os.name != "nt":
        return ""
    import ctypes
    found = ctypes.create_unicode_buffer(260)
    return found.value if ctypes.windll.kernel32.GetSystemWindowsDirectoryW(found, 260) else r"C:\Windows"


# What the new window gets of the terminal's environment (Windows starts it
# with this user's own, not with NikShBridge's).
KEEP = ("ANDROID_SERIAL", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ADB_SERVER_SOCKET")
_VALUE_RE = re.compile(r"[A-Za-z0-9 ._:()\[\]%/-]{1,200}\Z")
_PS_QUOTES_RE = re.compile("(['\u2018\u2019\u201a\u201b])")  # PowerShell ends a '…' with any of them
_CANCELLED = 1223  # ERROR_CANCELLED: No, at Windows' question


class Declined(Exception):
    """The question was answered with No."""


def is_admin() -> bool:
    """Whether this program, and so every terminal in it, is administrator."""
    if os.name != "nt":
        return False
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _plain(path) -> bool:
    return bool(path) and not re.search(r'["\x00-\x1f]', path)


def command(shell_type: str, folder: str = "", env=None, adb: str = "") -> tuple:
    """``(program, parameters)`` of the administrator window for *shell_type*
    (``powershell`` or ``cmd``)."""
    root = _system_root() or r"C:\Windows"
    env = {key: str(value) for key, value in (env or {}).items()
           if key in KEEP and _VALUE_RE.match(str(value or ""))}
    folder = folder if _plain(folder) else ""
    adb = adb if _plain(adb) else ""
    if shell_type == "powershell":
        def quoted(text):
            return "'" + _PS_QUOTES_RE.sub(r"\1\1", text) + "'"

        steps = [f"$env:{key}={quoted(value)}" for key, value in env.items()]
        if adb:
            steps += [f"function adb {{ & {quoted(adb)} @args }}",
                      f"$env:PATH+={quoted(';' + ntpath.dirname(adb))}"]
        if folder:
            steps.append(f"Set-Location -LiteralPath {quoted(folder)}")
        exe = ntpath.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        return exe, '-NoLogo -NoExit -Command "' + "; ".join(steps or ["$null"]) + '"'
    # (cmd replaces %NAME% also between quotes: a path with a % is left out)
    steps = [f'set "{key}={value}"' for key, value in env.items() if "%" not in value]
    if adb and "%" not in adb:
        macro = adb.replace("$", "$$")
        steps += [f'doskey adb="{macro}" $*', f'set "PATH=%PATH%;{ntpath.dirname(adb)}"']
    if folder and "%" not in folder:
        steps.append(f'cd /d "{folder}"')
    return ntpath.join(root, "System32", "cmd.exe"), '/k "' + " & ".join(steps or ["rem"]) + '"'


def _ask_windows(program: str, parameters: str) -> None:
    """Start *program* as administrator.  Waits for the answer to Windows'
    question: call it off the window's thread.  Raises :class:`Declined` or OSError."""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                    ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR),
                    ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(Info),)
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    info = Info(lpVerb="runas", lpFile=program, lpParameters=parameters, nShow=1)
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x100 | 0x400  # SEE_MASK_NOASYNC, SEE_MASK_FLAG_NO_UI (its errors are shown here)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        code = ctypes.get_last_error()
        if code == _CANCELLED:
            raise Declined()
        raise ctypes.WinError(code)


def open_window(shell_type: str, folder: str = "", env=None) -> None:
    """Open the administrator window (see :func:`_ask_windows`)."""
    from .. import kinds

    adb = kinds.adb_in_use()  # ("": none on this PC, or the ADB part is off; the shell opens all the same)
    _ask_windows(*command(shell_type, folder, env, adb))

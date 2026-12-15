"""Why a copy failed, in one plain line.

adb says it in its own words and names both paths in full
(``adb: error: failed to copy 'C:\\…\\clip.mp4' to '/vendor/clip.mp4': remote
couldn't create file: Read-only file system``), once per file of a folder.
:func:`plain_reason` says what that means; adb's own words stay in the log and
in the row's tooltip.

adb words a refusal by this PC like one by the device, and not always truly: a
file another program holds open is "No such file or directory" to it.
:func:`look_here` finds the lines that are about this PC, looks at the file
itself and adds what it found; :func:`plain_reason` then says that.
"""
from __future__ import annotations

import os
import posixpath
import re

# What ends every copy to this device, not only the one that met it.
STOPS_ALL = ("unauthorized",)

_KINDS = (
    ("unauthorized", r"device unauthorized|unauthorized\b|vendor_keys"),
    ("offline", r"device offline|device is offline"),
    ("gone", r"device '[^']*' not found|no devices(?:/emulators)? found|device not found|"
             r"device is not connected|device still connecting"),
    ("cut", r"connection reset|connection closed|protocol fault|read: unexpected eof|"
            r"broken pipe|connect failed: closed"),
    ("space", r"no space left on device|not enough space|disk full|disk quota"),
    ("readonly", r"read-only file system"),
    ("denied", r"permission denied|operation not permitted|access is denied"),
    ("missing", r"does not exist|no such file or directory|cannot stat|failed to stat"),
    ("folder", r"is a directory"),
    ("notfolder", r"not a directory"),
    ("toolong", r"file name too long|filename too long"),
    ("big", r"file too large"),
    ("stalled", r"timed out|nothing was copied for"),
)
_KINDS = tuple((kind, re.compile(pattern, re.IGNORECASE)) for kind, pattern in _KINDS)
# The message without the paths: a folder called "read-only" is no reason.
_QUOTED_RE = re.compile(
    r"'(?:[^'\n]*)'(?=\s+to\s+'|\s*:|\s+does\b|\s+is\b|\s+locally\b|\s*\(on this PC: |$)")
_UNQUOTED_RE = re.compile(r"(Local path does not exist): [^\n]*|"
                          r"(cannot put) [^\n]* in [^\n]*(?= \()|"
                          r"(cannot create files in) [^\n]*(?= \([^()\n]*\); pick)")

# The lines about this PC's own file: (pattern with its path, what adb wanted).
_HERE_RES = tuple((re.compile(pattern), wanted) for pattern, wanted in (
    (r"opening '([^\n]+)' locally failed", "read"),
    (r"failed to read(?: all of)? '([^\n]+)': ", "read"),
    (r"cannot (?:l?stat|open) '([^\n]+)': ", "read"),
    (r"Local path does not exist: ([^\n]+)", "read"),
    (r"(?:cannot|failed to) create directory '([^\n]+)': ", "folder"),
    (r"cannot create (?:file/directory )?'([^\n]+)': ", "write"),
    (r"cannot write '([^\n]+)': ", "write"),
    (r"cannot create files in ([^\n]+) \([^()\n]*\); pick", "inside"),
    (r"cannot put [^\n]+ in ([^\n]+) \(", "replace"),
))
_FOUND_RE = re.compile(r" \(on this PC: ([^()\n]+)\)")
IN_USE = "in use by Windows or another program on this PC"
# What adb says right of itself (a full drive, a file in a folder's place)
_TOLD = frozenset(("space", "folder", "notfolder", "toolong", "big", "readonly"))


_DRIVE_RE = re.compile(r"the PC's drive \S+ did not keep .+")
# A folder that was copied in part (core._finish_folder), one file to a line.
_PARTLY_RE = re.compile(r"(\d+) of (\d+) files were copied, (\d+) (?:was|were) not:\n(.*)", re.S)
_ROW_RE = re.compile(r"^  (.+?): (.+)$", re.M)


def refused_files(error, direction: str, device_path: str = "") -> list:
    """``[(file, why)]`` of a folder that was copied in part, else ``[]``."""
    partly = _PARTLY_RE.search(str(error or ""))
    if partly is None:
        return []
    return [(name, plain_reason(words, direction,
                                posixpath.join(device_path.rstrip("/.") or "/", name)) or words)
            for name, words in _ROW_RE.findall(partly.group(4))]


def _partly(partly, direction, device_path) -> str:
    rows = refused_files(partly.group(0), direction, device_path)
    kinds = set()
    for _name, words in _ROW_RE.findall(partly.group(4)):
        found = _FOUND_RE.search(words)
        kinds.add(found.group(1) if found else
                  reason_kind(words) and (reason_kind(words), is_here(words)))
    head = f"{partly.group(1)} of {partly.group(2)} files copied"
    if len(kinds) == 1 and rows and "" not in kinds:
        names = ", ".join(name for name, _why in rows[:2])
        count = int(partly.group(3))
        more = f" and {count - 2} more" if count > 2 else ""
        return f"{head}, not {names}{more}: {rows[0][1]}"
    return f"{head}, {partly.group(3)} not (the log names them)"


def reason_kind(error) -> str:
    """Which of the known reasons *error* (adb's words) gives, or ``""``."""
    text = _FOUND_RE.sub("", str(error or ""))
    text = _UNQUOTED_RE.sub(lambda m: next(filter(None, m.groups())), text)
    text = _QUOTED_RE.sub("''", re.sub(r"device '[^']*' not found", "device not found", text))
    for kind, pattern in _KINDS:
        if pattern.search(text):
            return kind
    return ""


def _here(error):
    """``(path, what adb wanted)`` of a line about this PC's file, or None."""
    for pattern, wanted in _HERE_RES:
        found = pattern.search(str(error or ""))
        if found:
            return found.group(1), wanted
    return None


def is_here(error) -> bool:
    """Whether *error* is a refusal by this PC, not by the device."""
    return _here(error) is not None


def _refusal(path: str, wanted: str) -> str:
    """Why this PC does not let *path* be opened, or "" when it does.
    Nothing is written or created to find out."""
    if wanted != "read" and not os.path.isdir(path) and not os.path.lexists(path):
        path = os.path.dirname(os.path.abspath(path.rstrip("/\\")))
        wanted = "inside" if wanted in ("write", "replace") else wanted
    elif wanted in ("write", "replace") and os.path.isdir(path):
        return "a folder of that name is in the way"
    if wanted in ("inside", "folder"):
        if os.path.isfile(path):
            return "a file is in the way where a folder is needed"
        if not os.path.isdir(path):
            return "the folder is not there on this PC"
    may_not = ("no right to read it on this PC" if wanted == "read"
               else "no right to write there on this PC")
    gone = "it is not there on this PC any more"
    if os.name != "nt":
        if not os.path.lexists(path):
            return gone
        mode = {"read": os.R_OK, "write": os.W_OK, "replace": os.W_OK}.get(wanted, os.W_OK | os.X_OK)
        return "" if os.access(path, mode) else may_not
    import ctypes
    from ctypes import wintypes

    from .folder_copy import long_path

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    # GENERIC_READ, GENERIC_WRITE, that and DELETE, FILE_ADD_FILE, FILE_ADD_SUBDIRECTORY
    access = {"read": 0x80000000, "write": 0x40000000, "replace": 0x40010000,
              "inside": 2, "folder": 4}[wanted]
    # FILE_FLAG_BACKUP_SEMANTICS opens a folder.  A file is opened without it, as
    # adb does: with it an administrator's backup right passes over "no right to it".
    flags = 0x02000000 if os.path.isdir(path) else 0
    for share in (7, 3):  # (with and without "may be deleted": adb's versions differ)
        handle = k32.CreateFileW(long_path(path), access, share, None, 3, flags, None)  # OPEN_EXISTING
        if handle not in (None, wintypes.HANDLE(-1).value):
            k32.CloseHandle(handle)
            continue
        code = ctypes.get_last_error()
        if code in (32, 33):
            return IN_USE
        if code == 5 and wanted in ("write", "replace") and not os.access(path, os.W_OK):
            return "the file there is read-only on this PC"
        if code == 5:
            return may_not
        if code in (2, 3):
            return gone
        words = ctypes.FormatError(code).strip().rstrip(".")
        return re.sub(r"[()\r\n]+", " ", f"Windows says: {words}")
    return ""


def look_here(words: str, path: str = "") -> str:
    """*words* (one line of adb's) with what this PC says of the file, when
    the line is about a file here.  *path* is the file when the line names
    only its folder.  Looks at the file: not for a window's thread."""
    here = _here(words)
    if here is None or _FOUND_RE.search(words) or reason_kind(words) in _TOLD:
        return words
    try:
        why = _refusal(path or here[0], here[1])
    except (OSError, ValueError):
        why = ""
    return f"{words} (on this PC: {why})" if why else words


def plain_reason(error, direction: str, device_path: str = "", *, here: bool = False) -> str:
    """One plain line for *error*, or ``""`` when it is none we know.

    *direction* is ``push`` or ``pull``, *device_path* the path on the device;
    *here* says that this PC refused, not the device."""
    text = str(error or "")
    kept = _DRIVE_RE.search(text)
    if kept:
        return kept.group(0)
    partly = _PARTLY_RE.search(text)
    if partly:
        return _partly(partly, direction, device_path)
    push = direction == "push"
    found = _FOUND_RE.search(text)
    if found:
        return found.group(1)
    if is_here(text) and reason_kind(text) not in _TOLD:
        # (what stopped it was over by the look, or nobody looked: adb's own
        # reason may be wrong here, see above)
        return ("this PC could not read it" if _here(text)[1] == "read"
                else "this PC could not write it")
    folder = posixpath.dirname((device_path or "").rstrip("/")) or "/"
    if push and (device_path or "").endswith("/"):
        folder = device_path.rstrip("/") or "/"
    kind = reason_kind(error)
    if kind == "unauthorized":
        return "the device has not allowed this PC yet: accept the question on its screen"
    if kind == "offline":
        return "the device is offline"
    if kind == "gone":
        return "the device is not connected"
    if kind == "cut":
        return "the connection to the device broke off"
    if kind == "space":
        return ("no space left on the device" if push else "no space left on this PC")
    if kind == "readonly":
        return f"{folder} is read-only on the device" if push else "the folder on this PC is read-only"
    if kind == "denied":
        if here:
            return ("this PC may not read the file" if push
                    else "this PC may not write to the folder")
        return (f"the device does not allow writing to {folder}" if push
                else "the device does not allow reading it")
    if kind == "missing":
        return (f"{folder} is not there on the device" if push
                else "it is not there on the device any more")
    if kind == "folder":
        return "a folder of that name is in the way"
    if kind == "notfolder" and push and not is_here(text):
        return f"{folder} is no folder on the device"  # (adb says so too when it is missing)
    if kind == "notfolder":
        return "a file is in the way where a folder is needed"
    if kind == "toolong":
        return "the file name is too long"
    if kind == "big":
        return "the file is too large for the storage it goes to"
    if kind == "stalled":
        return "the copy stopped moving"
    return ""

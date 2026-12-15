"""What a copy of many files needs besides copying them. No Qt here.

One refused file does not end a folder: :class:`FolderCopy` keeps what arrived and
what was refused, with the reason, and :class:`Partly` says both at the end. Long
Windows paths work (:func:`long_path`). What was downloaded is written to the drive
and its size compared before the copy counts as done (:func:`keep`).
"""

from __future__ import annotations

import errno
import os
import re
import socket
import time
from collections import Counter
from typing import Dict, Tuple

UNKNOWN = -1                     # a percentage nobody can tell: the size is not known
FLUSH_FOR_S = 30.0               # on a built-in drive; one that can be pulled out
FLUSH_LOOSE_S = 600.0            # gets all the time it needs
_HOPELESS = 20                   # uploads refused alike, none arrived: the rest too
_NAMED = 50                      # files an error text names
_FULL = (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))


def long_path(path: str) -> str:
    """*path* as Windows takes it however long it is (over 260 characters)."""
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    path = os.path.abspath(path)
    if path.startswith("\\\\.\\"):       # a device
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def shown(path: str) -> str:
    """*path* for the user's eyes, without :func:`long_path`'s prefix."""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    return path[4:] if path.startswith("\\\\?\\") else path


# --------------------------------------------------------------------------- #
# A folder, file by file
# --------------------------------------------------------------------------- #
def reason(exc, direction: str) -> str:
    """Why one file was refused, in one plain line (*direction*: push, pull, or copy
    for a copy on the target)."""
    push = direction != "pull"
    here = bool(getattr(exc, "filename", None))      # this PC said so, not the target
    code = getattr(exc, "errno", None)
    if code in (errno.EACCES, errno.EPERM):
        if here:
            return ("this PC may not read the file" if push
                    else "this PC may not write to the folder")
        return ("the target does not allow it" if direction == "copy"
                else "the target does not allow writing it" if push
                else "the target does not allow reading it")
    if code == errno.ENOENT:
        return ("it is not there on this PC any more" if here and push
                else "its folder is not there on this PC" if here
                else "its folder is not there on the target" if push
                else "it is not there on the target any more")
    if code == errno.ENAMETOOLONG or getattr(exc, "winerror", None) == 206:
        return "the file name is too long"
    if here:
        return exc.strerror or str(exc)
    words = str(exc) or type(exc).__name__
    return words if " " in words else f"the target said: {words}"


class Partly(IOError):
    """A folder that was copied in part: ``copied`` files arrived, ``refused`` is
    ``{file in the folder: why}``; ``first`` is the first refusal's own error."""

    def __init__(self, copy: "FolderCopy", rest: bool = False):
        self.copied, self.refused = len(copy.files), dict(copy.refused)
        self.size = sum(copy.files.values())
        self.first, self.first_path, self.rest = copy.first, copy.first_path, rest
        super().__init__(self.text())

    def _head(self, were: str = "") -> str:
        count = self.copied + len(self.refused)
        return f"{self.copied} of {count} files {were}copied"

    def text(self) -> str:
        """Every refused file on a line of its own."""
        count = len(self.refused)
        rows = [f"  {name}: {why}" for name, why in list(self.refused.items())[:_NAMED]]
        if count > _NAMED:
            rows.append(f"  … and {count - _NAMED} more")
        if self.rest:
            rows.append("  The rest was not tried.")
        return (f"{self._head('were ')}, {count} {'was' if count == 1 else 'were'} not:\n"
                + "\n".join(rows))

    def head(self) -> str:
        """"2 of 3 files copied"."""
        return self._head()

    def named(self, most: int = 3) -> str:
        """The refused files with their reasons, in one line."""
        reasons, names = set(self.refused.values()), list(self.refused)
        more = f" and {len(names) - most} more" if len(names) > most else ""
        rest = "; the rest was not tried" if self.rest else ""
        if len(reasons) == 1:
            return f"not {', '.join(names[:most])}{more}: {self.refused[names[0]]}{rest}"
        return "not " + ", ".join(f"{name} ({self.refused[name]})"
                                  for name in names[:most]) + more + rest

    def line(self) -> str:
        """The same in one line."""
        rest = "; the rest was not tried" if self.rest else ""
        if len(set(self.refused.values())) == 1:
            names = list(self.refused)
            more = f" and {len(names) - 2} more" if len(names) > 2 else ""
            return (f"{self._head()}, not {', '.join(names[:2])}{more}: "
                    f"{self.refused[names[0]]}{rest}")
        return f"{self._head()}, {len(self.refused)} not (the log names them){rest}"


class FolderCopy:
    """What arrived (``files``: path -> bytes) and what was refused of the folder
    *root* (its path on the side the files come from)."""

    def __init__(self, direction: str, sftp, root: str):
        self.direction, self._sftp = direction, sftp
        self._root = shown(root).replace("\\", "/").rstrip("/") + "/"
        self.files: Dict[str, int] = {}
        self.refused: Dict[str, str] = {}
        self.first, self.first_path = None, ""
        self._words = Counter()

    def name(self, path: str) -> str:
        path = shown(path).replace("\\", "/")
        return path[len(self._root):] if path.startswith(self._root) else path

    def ends(self, exc) -> bool:
        """Does *exc* end the copy as a whole (no other file can go on)?"""
        if isinstance(exc, (socket.timeout, EOFError)) or not isinstance(exc, OSError):
            return True
        if getattr(exc, "errno", None) in _FULL or getattr(exc, "winerror", None) == 112:
            return True
        if isinstance(exc, ConnectionError):
            return True
        channel = getattr(self._sftp, "get_channel", lambda: None)()
        return bool(getattr(channel, "closed", False) is True)

    def refuse(self, exc, path: str, folder: bool = False, target: str = "") -> None:
        """*path* was refused: note it and go on, or raise *exc* when no file can
        (a dropped link, a full drive here). *target*: where it was to go."""
        if self.ends(exc):
            raise exc
        if self.first is None:
            self.first, self.first_path = exc, target or path
        self.refused[self.name(path) + ("/" if folder else "")] = reason(exc, self.direction)
        self._words[str(exc)] += 1
        if (self.direction != "pull" and not self.files and len(self._words) == 1
                and not getattr(exc, "filename", None) and len(self.refused) >= _HOPELESS):
            raise Partly(self, rest=True)

    def check(self, eject: str = "") -> None:
        """Raise :class:`Partly` when a file was refused."""
        if self.refused:
            partly = Partly(self)
            if eject:
                partly.args = (f"{partly.text()}\n{eject_text(eject)}",)
            raise partly


# --------------------------------------------------------------------------- #
# What this PC's drive kept
# --------------------------------------------------------------------------- #
def drive_of(path: str) -> Tuple[str, bool]:
    """``("F:", True)``: the drive *path* is on, and whether what is written there
    may still be only in Windows' memory when the copy is over: a drive that can be
    pulled out, or one without a journal (FAT, exFAT)."""
    if os.name != "nt":
        return "", False
    import ctypes

    root = os.path.splitdrive(shown(os.path.abspath(path)))[0]
    if not re.fullmatch(r"[A-Za-z]:", root):
        return root, False
    k32 = ctypes.windll.kernel32
    kind = k32.GetDriveTypeW(ctypes.c_wchar_p(root + "\\"))
    system = ctypes.create_unicode_buffer(32)
    k32.GetVolumeInformationW(ctypes.c_wchar_p(root + "\\"), None, 0, None, None, None,
                              system, 32)
    return root.upper(), kind == 2 or system.value.upper() in ("FAT", "FAT32", "EXFAT")


def _flush_file(path: str) -> None:
    with open(long_path(path), "r+b") as held:
        os.fsync(held.fileno())


def _flush_folder(path: str) -> None:
    """Have Windows write a folder's entries (names and sizes) to the drive."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.FlushFileBuffers.argtypes = k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    # GENERIC_WRITE, shared with everyone, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
    handle = k32.CreateFileW(long_path(path), 0x40000000, 7, None, 3, 0x02000000, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return                           # (a drive's root may refuse it)
    try:
        k32.FlushFileBuffers(handle)
    finally:
        k32.CloseHandle(handle)


def settle(files: Dict[str, int], limit: float = FLUSH_FOR_S) -> Dict[str, str]:
    """Have the drive write *files* (``{path: bytes}``, at their final places) and
    their folders now, and look at their sizes again: ``{path: what is wrong}``.

    A file's size is in its folder's entry, which Windows writes later: a stick
    pulled out before that shows the file with 0 bytes although all of it is there.
    After *limit* seconds the rest is only looked at."""
    from concurrent.futures import ThreadPoolExecutor

    until = time.monotonic() + limit

    def one(row):
        path, size = row
        try:
            if time.monotonic() < until:
                try:
                    _flush_file(path)
                except PermissionError:
                    pass                 # (read-only, or another program has it open)
            now = os.stat(long_path(path)).st_size
            return "" if now >= size else f"{now} of {size} bytes are there"
        except OSError as exc:
            return exc.strerror or str(exc)

    with ThreadPoolExecutor(8, thread_name_prefix="shellcentral-flush") as pool:
        found = list(pool.map(one, files.items()))
    if os.name == "nt":
        folders = {os.path.dirname(path) for path in files}
        folders |= {os.path.dirname(folder) for folder in folders}
        for folder in sorted(filter(None, folders), key=len, reverse=True):
            if time.monotonic() >= until:
                break
            _flush_folder(folder)
    return {path: words for path, words in zip(files, found) if words}


def keep(files: Dict[str, int]) -> str:
    """:func:`settle` after a download: the drive to eject before it is unplugged
    ("F:"), or "". Raises IOError when the drive did not keep a file."""
    files = {path: size for path, size in files.items() if os.path.isfile(long_path(path))
             or not os.path.lexists(long_path(path))}       # (not os.devnull)
    if not files:
        return ""
    drive, loose = drive_of(next(iter(files)))
    wrong = settle(files, FLUSH_LOOSE_S if loose else FLUSH_FOR_S)
    if wrong:
        path, why = next(iter(wrong.items()))
        more = f" and {len(wrong) - 1} more" if len(wrong) > 1 else ""
        raise IOError(f"the PC's drive {drive or 'here'} did not keep "
                      f"{os.path.basename(path)}{more} ({why})")
    return drive if loose else ""


def eject_text(drive: str) -> str:
    return f"Eject {drive} before you unplug it" if drive else ""

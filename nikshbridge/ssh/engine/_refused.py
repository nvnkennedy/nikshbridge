"""Why a target refused an upload, in plain words.

SFTP has words of its own for "no such file" and "permission denied" only: a
read-only file system, a full disk and a file in use all arrive as "Failure". The
target's shell says which it is, without anything written there: the mount that
holds the folder (``df`` names it, through links) and whether ``mount`` lists it
read-only; whether this user may write there (``[ -w ]``; BusyBox's says yes to
root even on a read-only mount, so the mount is asked first; a no to root on a
mount listed without its flags, as QNX lists a writable one, is a read-only mount);
and the room left (``df``).
A file in use cannot be told without opening it to write, so it is not said. No Qt
here; *ask* runs one command on the target and returns what it printed (stdout and
stderr together).
"""

from __future__ import annotations

import posixpath
import re
import shlex
from typing import Callable, NamedTuple, Optional

from .results import size_and_bytes, size_text

_READ_ONLY = re.compile(r"read-?\s?only", re.I)
_NO_ROOM = re.compile(r"no space|not enough space|quota", re.I)
_IN_USE = re.compile(r"text file busy|resource busy|device busy|file is busy|in use", re.I)
_NO_RIGHTS = re.compile(r"permission denied|not permitted", re.I)
_MOUNT = re.compile(r"^(?P<device>.+?) on (?P<where>/.*?)(?: type (?P<type>\S+))?(?P<rest>\s*\(.*\))?\s*$")
# file systems that are an image: they are never writable
_IMAGES = frozenset(("squashfs", "erofs", "iso9660", "cramfs", "romfs", "ifs", "cd", "udf"))


class Refusal(NamedTuple):
    text: str                # the reason, for the user
    mount: str = ""          # the mount that holds the folder, where that is the reason
    remount: str = ""        # the command that makes it writable ("": there is none)


def worth_asking(error: str) -> bool:
    """Could the target's shell say more about this upload's *error*?"""
    return bool(re.search(r"\bFailure\b", error) or _READ_ONLY.search(error)
                or _NO_ROOM.search(error) or _IN_USE.search(error) or _NO_RIGHTS.search(error))


_RO_OPTION = re.compile(r"[(,\s](ro|read-?only)(?=[,)\s])", re.I)


def _holds(mounts: str, folder: str, on: str = ""):
    """``(where, type, read_only, flags_shown)`` of the mount in ``mount``'s answer
    that holds *folder*: the one at *on* (where ``df`` said the folder is; it
    follows links) when ``mount`` lists it, else the longest that holds *folder* by
    its name."""
    best = exact = None
    for line in mounts.splitlines():
        found = _MOUNT.match(line.strip())
        if not found:
            continue
        where = found.group("where")
        rest = found.group("rest") or ""
        entry = (where, (found.group("type") or "").lower(),
                 bool(_RO_OPTION.search(f" {rest} ")), "(" in rest)
        # (the last of two on one place is the one in force)
        if on and where == on:
            exact = entry
        inside = where == "/" or folder == where or folder.startswith(where.rstrip("/") + "/")
        if inside and (best is None or len(where) >= len(best[0])):
            best = entry
    return exact or best


def _free_kb(df: str) -> Optional[int]:
    """The free KB in the answer of ``df -k <folder>``."""
    for line in reversed(df.splitlines()):
        numbers = re.findall(r"(?<!\S)\d+(?!\S)", line)
        if len(numbers) >= 3:
            return int(numbers[2])
    return None


def _mounted_on(df: str) -> str:
    """The mount point in the answer of ``df -k <folder>`` ("" when it names none):
    what follows the use in per cent, else the last word."""
    after = re.findall(r"\d+%\s+(/.*?)\s*$", df, re.M)
    words = df.split()
    on = after[-1] if after else words[-1] if words and words[-1].startswith("/") else ""
    return on.rstrip("/") or on[:1]                 # ("/mnt/" is /mnt)


def _may_write(ask: Callable[[str], str], path: str) -> Optional[bool]:
    """Whether this user may write *path* (a folder or a file), by the system's own
    check: nothing is made, opened or changed there. None: the shell did not say.
    (The answers are split in the command, so a shell that repeats a command it
    did not take never gives one.)"""
    said = ask(f"if [ -w {shlex.quote(path)} ]; then echo @@''w; else echo @@''n; fi")
    return True if "@@w" in said else False if "@@n" in said else None


def _is_file(ask: Callable[[str], str], path: str) -> bool:
    return "@@f" in ask(f"if [ -f {shlex.quote(path)} ]; then echo @@''f; fi")


def _is_folder(ask: Callable[[str], str], path: str) -> bool:
    return "@@d" in ask(f"if [ -d {shlex.quote(path)} ]; then echo @@''d; fi")


def _is_root(ask: Callable[[str], str]) -> bool:
    return bool(re.search(r"(?m)^\s*0\s*$", ask("id -u 2>/dev/null")))


def explain(ask: Callable[[str], str], path: str, size: int,
            exists: bool = False) -> Optional[Refusal]:
    """Why *path* (*size* bytes) could not be written; None when the target does
    not say. *exists*: a file is there already. Nothing is written on the target."""
    folder = posixpath.dirname(path) or "/"
    try:
        df = ask(f"df -k {shlex.quote(folder)} 2>&1")
        where, kind, read_only, flags_shown = _holds(ask("mount"), folder, _mounted_on(df)) \
            or ("", "", False, False)
        if read_only or kind in _IMAGES:
            return _read_only(ask, folder, where, kind)
        if not _is_folder(ask, folder):  # (the upload's own error says that)
            return None
        may = _may_write(ask, folder)
        if may is None:
            return None
        if not may:
            if not _is_root(ask):
                return Refusal(f"this user may not write to {folder} on the target")
            if flags_shown:              # listed writable: immutable, SELinux, NFS... not told
                return None
            # root may write wherever the mount lets it; this mount's flags not shown
            return _read_only(ask, folder, where, kind)
        if exists and _is_file(ask, path) and _may_write(ask, path) is False:
            return Refusal(f"this user may not change {path} on the target")
        free = _free_kb(df)
        if free is not None and free * 1024 < size:
            return Refusal(f"there is no room for it in {folder} on the target: "
                           f"{size_text(free * 1024)} are free (df counts whole KB), the file has "
                           f"{size_and_bytes(size)}")
    except Exception:                    # (the error as it came says enough then)
        return None
    return None


def _read_only(ask, folder: str, where: str, kind: str) -> Refusal:
    if not where:
        return Refusal(f"{folder} is read-only on the target")
    if kind in _IMAGES:
        return Refusal(f"{where} is a read-only image ({kind}) on the target: nothing can be "
                       f"written there", where)
    quoted = shlex.quote(where)
    command = (f"mount -uw {quoted}" if "qnx" in ask("uname -s").lower()
               else f"mount -o remount,rw {quoted}")
    return Refusal(f"{where} is read-only on the target", where, command)


def make_writable(ask: Callable[[str], str], why: Refusal, path: str) -> str:
    """Run *why*'s command and look whether *path*'s folder can be written now:
    "" when it can, else what the target said. (``mount`` is read again: BusyBox's
    ``[ -w ]`` says yes to root on a mount that is still read-only.)"""
    said = " ".join(ask(f"{why.remount} 2>&1").split())
    folder = posixpath.dirname(path) or "/"
    read_only = (_holds(ask("mount"), folder, why.mount) or ("", "", False, False))[2]
    if not read_only and _may_write(ask, folder) is not False:
        return ""
    return said or f"{why.mount} is still read-only"

"""Why a target refused an upload, in plain words.

SFTP has words of its own for "no such file" and "permission denied" only: a
read-only file system, a full disk and a file in use all arrive as "Failure". The
target's shell says which it is: it is asked to make an empty file where the upload
was to go, and which mount that is. No Qt here; *ask* runs one command on the
target and returns what it printed (stdout and stderr together).
"""

from __future__ import annotations

import os
import posixpath
import re
import shlex
from typing import Callable, NamedTuple, Optional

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


def _holds(mounts: str, folder: str):
    """``(where, type)`` of the mount in ``mount``'s answer that holds *folder*."""
    best = None
    for line in mounts.splitlines():
        found = _MOUNT.match(line.strip())
        if not found:
            continue
        where = found.group("where").strip()
        inside = where == "/" or folder == where or folder.startswith(where.rstrip("/") + "/")
        # (the last of two on one place is the one in force)
        if inside and (best is None or len(where) >= len(best[0])):
            best = (where, (found.group("type") or "").lower())
    return best


def _free_kb(df: str) -> Optional[int]:
    """The free KB in the answer of ``df -k <folder>``."""
    for line in reversed(df.splitlines()):
        numbers = re.findall(r"(?<!\S)\d+(?!\S)", line)
        if len(numbers) >= 3:
            return int(numbers[2])
    return None


def _try_folder(ask: Callable[[str], str], folder: str) -> str:
    """Make an empty file in *folder* and take it away again: what was said."""
    probe = shlex.quote(posixpath.join(folder, f".shellcentral-{os.urandom(4).hex()}"))
    return ask(f"( : > {probe} ) 2>&1; rm -f {probe} 2>/dev/null")


def explain(ask: Callable[[str], str], path: str, size: int,
            exists: bool = False) -> Optional[Refusal]:
    """Why *path* (*size* bytes) could not be written; None when the target does
    not say. *exists*: a file is there already."""
    folder = posixpath.dirname(path) or "/"
    try:
        said = _try_folder(ask, folder)
        if _READ_ONLY.search(said):
            return _read_only(ask, folder)
        if _NO_ROOM.search(said):
            return Refusal(f"there is no room left in {folder} on the target")
        if _NO_RIGHTS.search(said):
            return Refusal(f"this user may not write to {folder} on the target")
        if exists:
            # opened to append nothing it stays as it is (and is never made)
            name = shlex.quote(path)
            said = ask(f"[ -f {name} ] && ( : >> {name} ) 2>&1; :")
            if _IN_USE.search(said):
                return Refusal(f"{path} is in use on the target (a program is running from it "
                               f"or has it open)")
            if _READ_ONLY.search(said):
                return _read_only(ask, path)
            if _NO_RIGHTS.search(said):
                return Refusal(f"this user may not change {path} on the target")
        free = _free_kb(ask(f"df -k {shlex.quote(folder)} 2>&1"))
        if free is not None and free * 1024 < size:
            return Refusal(f"there is no room for it in {folder} on the target: "
                           f"{free:,} KB are free, the file has {-(-size // 1024):,} KB")
    except Exception:                    # (the error as it came says enough then)
        return None
    return None


def _read_only(ask, folder: str) -> Refusal:
    where, kind = _holds(ask("mount"), folder) or ("", "")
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
    "" when it can, else what the target said."""
    said = " ".join(ask(f"{why.remount} 2>&1").split())
    still = _try_folder(ask, posixpath.dirname(path) or "/")
    if not (_READ_ONLY.search(still) or _NO_RIGHTS.search(still)):
        return ""
    return said or f"{why.mount} is still read-only"

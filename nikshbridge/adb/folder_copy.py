"""What adb leaves out of a folder, copied file by file.

``adb pull FOLDER`` ends at the first file the device refuses, or whose name
the PC cannot store, and leaves every file after it behind (and the refused one
with 0 bytes); ``adb push FOLDER`` ends soon after one, and passes over paths
longer than Windows' 260 characters without a word.  After a folder copy the
two sides are compared (:func:`finish_pull`, :func:`finish_push`): what is
missing is copied by name, which adb does not give up at the first refusal, and
what was really refused comes back as ``{file: adb's words}``.
"""
from __future__ import annotations

import os
import posixpath
import re
import shlex
import time
from collections import OrderedDict
from typing import Dict, Optional, Tuple

from .copy_reasons import is_here, look_here, reason_kind

# What ends a copy as a whole: no file of it can go on.
ENDS_ALL = frozenset(("unauthorized", "offline", "gone", "cut", "space"))

CHUNK_FILES = 100
CHUNK_CHARS = 20000  # (Windows starts no command line over 32,767)
CHUNK_BYTES = 256 * 1024 * 1024  # so that a big rest shows how far it is
LIST_FOLDERS = 400
SLOWEST_BPS = 64 * 1024  # a chunk's time limit: its bytes at this speed, and a minute

_LS_RE = re.compile(r"^([0-9a-f]{8}) ([0-9a-f]{8,16}) [0-9a-f]{8,16} (.+)$")
_FOUND_RE = re.compile(r"^(\d+) \./(.+)$")
_CLOSED_RE = re.compile(r"find: '?\./(.+?)'?: (Permission denied|Operation not permitted)")


def long_path(path: str) -> str:
    """*path* as Windows and adb take it however long it is."""
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    path = os.path.abspath(path)
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


# --------------------------------------------------------------------------- #
# what is in a folder
# --------------------------------------------------------------------------- #
class Tree:
    """A folder's files (``{relative path: bytes}``, "/" between the parts),
    its folders, and the folders that may not be read (``{path: words}``)."""

    def __init__(self):
        self.files: Dict[str, int] = {}
        self.dirs = set()
        self.closed: Dict[str, str] = {}


def local_tree(folder: str) -> Tree:
    tree = Tree()
    root = long_path(folder)
    stack = [("", root)]
    while stack:
        inner, path = stack.pop()
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    name = inner + entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            tree.dirs.add(name)
                            stack.append((name + "/", entry.path))
                        elif entry.is_file():
                            # (asked for itself: a Windows folder lists a file that is
                            # still open at its old size)
                            tree.files[name] = os.stat(entry.path).st_size
                    except OSError:
                        continue
        except OSError as exc:
            tree.closed[inner.rstrip("/")] = look_here(
                f"cannot open '{os.path.join(folder, *inner.split('/')[:-1])}': {exc.strerror or exc}")
    return tree


def _shell_tree(handler, folder: str, cancel) -> Optional[Tree]:
    script = (f"cd {shlex.quote(folder.rstrip('/') + '/')} && "
              "{ find . -type f -exec stat -c '%s %n' {} +; "
              # (a link to a file is copied as the file, as adb does)
              "find . -type l | while IFS= read -r l; do "
              "[ -f \"$l\" ] && stat -L -c '%s %n' \"$l\"; done; "
              "echo @@D; find . -type d; echo @@E; }")
    res = handler._run(["shell", script], timeout=120, check=False, cancel=cancel)
    lines = (res.stdout or "").replace("\r\n", "\n").split("\n")
    if "@@D" not in lines or "@@E" not in lines:
        return None
    tree, at = Tree(), lines.index("@@D")
    for line in lines[:at]:
        found = _FOUND_RE.match(line)
        if found:
            tree.files[found.group(2)] = int(found.group(1))
    for line in lines[at + 1:lines.index("@@E")]:
        if line.startswith("./"):
            tree.dirs.add(line[2:])
    for path, words in _CLOSED_RE.findall("\n".join((res.stdout or "", res.stderr or ""))):
        tree.closed[path] = words
    if not tree.files and len(tree.dirs) == 0 and "not found" in (res.stderr or ""):
        return None  # (no find, or no stat)
    return tree


def _listed_tree(handler, folder: str, cancel) -> Optional[Tree]:
    """From ``adb ls``: the file service that copies, so it answers where the
    shell does not."""
    tree, stack = Tree(), [""]
    for looked in range(LIST_FOLDERS):
        if not stack:
            return tree
        inner = stack.pop()
        res = handler._run(["ls", posixpath.join(folder, inner).rstrip("/") + "/"], timeout=15,
                           check=False, cancel=cancel)
        rows = [m for m in map(_LS_RE.match, (res.stdout or "").splitlines()) if m]
        if not rows and not looked:
            return None
        for row in rows:
            mode, size, name = int(row.group(1), 16), int(row.group(2), 16), row.group(3)
            if name in (".", ".."):
                continue
            if mode & 0o170000 == 0o040000:
                tree.dirs.add(inner + name)
                stack.append(inner + name + "/")
            elif mode & 0o170000 == 0o100000:
                tree.files[inner + name] = size
    return None  # (too many folders to ask for one by one)


def device_tree(handler, folder: str, cancel=None) -> Optional[Tree]:
    """What *folder* on the device holds, or None when it can't be told."""
    tree = _shell_tree(handler, folder, cancel)
    if tree is None or not (tree.files or tree.dirs):
        listed = _listed_tree(handler, folder, cancel)
        return listed if listed is not None else tree
    return tree


# --------------------------------------------------------------------------- #
# the rest, by name
# --------------------------------------------------------------------------- #
def _chunks(rows):
    """*rows* ``(name, source, target, bytes)`` in parts one adb call takes."""
    part, chars, size = [], 0, 0
    for row in rows:
        room = len(row[1]) + 3
        if part and (len(part) >= CHUNK_FILES or chars + room > CHUNK_CHARS
                     or size + row[3] > CHUNK_BYTES):
            yield part
            part, chars, size = [], 0, 0
        part.append(row)
        chars, size = chars + room, size + row[3]
    if part:
        yield part


def _words_for(output: str, source: str) -> str:
    """What adb said of the file *source* in *output* (and, when that is about
    the file on this PC, what is wrong with it: see copy_reasons.look_here)."""
    for line in output.splitlines():
        # (in its quotes: "a.log" is not "a.log.1")
        if "error:" in line and (f"'{source}'" in line or f"{source}: " in line):
            return look_here(line.strip())
    return ""


def needs_folders(words: str) -> bool:
    """Whether adb's own making of a missing folder failed.

    The device's file service makes a folder and then sets its owner.  A card
    without owners (FAT, exFAT) refuses the second step: the folder is there,
    its file is not copied, and the next folder down is made at the next try."""
    return "secure_mkdirs" in (words or "")


def make_folders(handler, folders, cancel=None) -> set:
    """Make *folders* (full device paths) with the shell's ``mkdir -p``, which
    sets no owner.  Returns those that are there after it."""
    folders, there = sorted(folders), set()
    for at in range(0, len(folders), CHUNK_FILES):
        part = folders[at:at + CHUNK_FILES]
        # (each for itself: one the device refuses is not the end of the others)
        script = ("n=0; for d in " + " ".join(map(shlex.quote, part))
                  + "; do mkdir -p \"$d\" && echo \"@@$n\"; n=$((n+1)); done")
        res = handler._run(["shell", script], timeout=60, check=False, cancel=cancel)
        there.update(part[int(n)] for n in re.findall(r"^@@(\d+)\s*$", res.stdout or "", re.M)
                     if int(n) < len(part))
    return there


class _Rest:
    """Copies files by name and keeps what was refused."""

    def __init__(self, handler, direction, *, cancel, said="", on_bytes=None, base=0, total=0):
        self._handler, self._direction, self._cancel = handler, direction, cancel
        self._on_bytes, self._done, self._total = on_bytes, base, total
        self._first_words = said  # what adb said when it copied the folder
        self.refused: Dict[str, str] = OrderedDict()
        self.copied = 0
        self.ended = ""  # adb's words when the connection or the space went

    def known(self, name: str, source: str) -> bool:
        """Whether adb has refused *source* already: it is not asked again."""
        words = _words_for(self._first_words, source)
        if words:
            self.refused[name] = words
        return bool(words)

    def copy(self, rows, arrived, target=None) -> None:
        """Copy *rows* ``(name, source, target, bytes)``: into the folder
        *target* in one call, or, without it, each to its own target.
        *arrived(name)* tells whether a file is whole at its place."""
        parts = _chunks(rows) if target is not None else ([row] for row in rows)
        for part in parts:
            if self.ended:
                return
            size = sum(row[3] for row in part)
            res = self._handler._run(
                [self._direction] + [row[1] for row in part] + [target or part[0][2]],
                timeout=60 + size / SLOWEST_BPS, check=False, cancel=self._cancel)
            output = "\n".join(filter(None, (res.stdout or "", res.stderr or "")))
            for name, source, _target, bytes_ in part:
                # (its words first: a file of that name may have been there)
                words = _words_for(output, source)
                if not words and arrived(name):
                    self.copied += 1
                    self._done += bytes_
                    continue
                if not words and not res.ok:
                    words = next((line.strip() for line in output.splitlines()
                                  if "error:" in line), "")
                    if reason_kind(words) in ENDS_ALL:
                        self.ended = words
                        return
                if words and reason_kind(words) in ENDS_ALL:
                    self.ended = words
                    return
                self.refused[name] = words or "adb passed over it"
            if self._on_bytes is not None and self._total:
                try:
                    self._on_bytes(min(self._done, self._total), self._total)
                except Exception:
                    pass


def stored_names(names, stored) -> Dict[str, str]:
    """``{device path: path on this PC}`` (relative, "/" between the parts).

    *stored* makes one name storable.  Names that would be the same file on
    Windows ("Readme" and "README") get a number: "README (2)"."""
    if stored is None:
        return {name: name for name in names}
    folders, taken, out = {"": ""}, set(), {}

    def free(parent, name):
        base, dot, ending = name.rpartition(".")
        if not base:
            base, dot, ending = name, "", ""
        tried, number = name, 2
        while (parent + tried).casefold() in taken:
            tried, number = f"{base} ({number}){dot}{ending}", number + 1
        taken.add((parent + tried).casefold())
        return parent + tried

    def folder(path):
        if path not in folders:
            above, _sep, name = path.rpartition("/")
            folders[path] = free(folder(above), stored(name)) + "/"
        return folders[path]

    for name in sorted(names):
        above, _sep, last = name.rpartition("/")
        out[name] = free(folder(above), stored(last))
    return out


def finish_pull(handler, remote: str, local: str, tree: Tree, *, written, stored=None,
                said: str = "", cancel=None, on_bytes=None) -> Tuple[Dict[str, int], Dict[str, str], str]:
    """Bring what is missing of the device's *remote* (its *tree*) to *local*.

    *written(path)* tells whether this pull wrote that file (one of the same
    name may have been there).  Returns ``(files here, refused, ended)``."""
    remote = posixpath.normpath(remote)
    here = stored_names(tree.files, stored)
    clash = {}
    for name in tree.files:  # (adb wrote these over each other)
        clash.setdefault(name.casefold() if stored else name, []).append(name)
    again = {name for names in clash.values() if len(names) > 1 for name in names}

    def place(name):
        return long_path(os.path.join(local, *here[name].split("/")))

    def size(name):
        try:
            return os.stat(place(name)).st_size
        except OSError:
            return -1

    def whole(name):
        return size(name) >= tree.files[name]

    def source(name):
        return posixpath.join(remote, name)

    missing = [name for name in sorted(tree.files)
               if name in again or not (whole(name) and written(place(name)))]
    rest = _Rest(handler, "pull", cancel=cancel, said=said.replace("/./", "/"), on_bytes=on_bytes,
                 total=sum(tree.files.values()))
    rest._done = rest._total - sum(tree.files[name] for name in missing)
    for name in tree.dirs if missing or tree.dirs else ():
        inner = [stored(part) if stored else part for part in name.split("/")]
        try:
            os.makedirs(long_path(os.path.join(local, *inner)), exist_ok=True)
        except OSError:
            pass
    missing = [name for name in missing if not rest.known(name, source(name))]
    # adb took some names its own way: Windows drops a trailing dot, and what
    # stands before a ":" became an empty file
    for name in list(missing):
        raw = os.path.join(local, *name.split("/"))
        if here[name] == name or name in again:
            continue
        taken = raw if ":" not in name else os.path.join(local, *name.split(":")[0].split("/"))
        path = long_path(taken)
        if path in map(place, tree.files) or not os.path.isfile(path) or not written(path):
            continue
        try:
            if ":" not in name and os.stat(path).st_size >= tree.files[name]:
                os.makedirs(os.path.dirname(place(name)), exist_ok=True)
                os.replace(path, place(name))
                missing.remove(name)
            elif os.stat(path).st_size == 0:
                os.remove(path)
        except OSError:
            pass
    together, alone = OrderedDict(), []
    for name in missing:
        os.makedirs(os.path.dirname(place(name)), exist_ok=True)
        if here[name].rpartition("/")[2] != name.rpartition("/")[2]:
            alone.append((name, source(name), place(name), tree.files[name]))
        else:
            together.setdefault(os.path.dirname(place(name)), []).append(
                (name, source(name), "", tree.files[name]))
    for folder, rows in together.items():
        rest.copy(rows, whole, folder)
    rest.copy(alone, whole)
    for name in rest.refused:  # adb leaves an empty file in its place
        if size(name) == 0 and tree.files[name] > 0 and written(place(name)):
            try:
                os.remove(place(name))
            except OSError:
                pass
    for name, words in tree.closed.items():
        rest.refused.setdefault(name + "/", words)
    got = {place(name): size(name) for name in tree.files if name not in rest.refused
           and whole(name)}
    return got, rest.refused, rest.ended


def finish_push(handler, local: str, remote: str, tree: Tree, *, said: str = "", failed=False,
                cancel=None, on_bytes=None) -> Tuple[Dict[str, int], Dict[str, str], str]:
    """Bring what is missing of *local* (its *tree*) to *remote*, the folder
    on the device it was copied to.  Returns as :func:`finish_pull`."""
    there = device_tree(handler, remote, cancel)
    if there is None:
        if not failed and os.name != "nt":
            return dict(tree.files), {}, ""
        there = Tree()
        if not failed:  # adb says it is done, and nobody can look: all but what it passes over
            there.files = {name: size for name, size in tree.files.items()
                           if len(os.path.join(os.path.abspath(local), name)) < 259}
    present = dict(there.files)

    def whole(name):
        return present.get(name) == tree.files[name]

    def source(name):
        return os.path.join(local, *name.split("/"))

    missing = [name for name in sorted(tree.files) if not whole(name)]
    rest = _Rest(handler, "push", cancel=cancel, said=said, on_bytes=on_bytes,
                 total=sum(tree.files.values()))
    rest._done = rest._total - sum(tree.files[name] for name in missing)
    folders = {name.rpartition("/")[0] for name in missing}
    made_here = None  # the folders the shell made, once adb could not

    def make_them(words):
        nonlocal made_here
        if made_here is not None or not needs_folders(words):
            return False
        want = {posixpath.join(remote, folder).rstrip("/"): folder for folder in folders}
        made_here = {want[path] for path in make_folders(handler, want, cancel)}
        there.dirs.update(made_here)
        return bool(made_here)

    if make_them(said):
        rest._first_words = "\n".join(line for line in said.splitlines() if not needs_folders(line))
    missing = [name for name in missing if not rest.known(name, source(name))]
    groups = OrderedDict()
    for name in missing:
        path = source(name)
        if len(os.path.abspath(path)) >= 250:
            path = long_path(path)
        groups.setdefault(name.rpartition("/")[0], []).append((name, path, "", tree.files[name]))
    # Folders without files, as far as the shell makes them.  The others adb
    # makes itself, for a file pushed to its full path (see below).
    full = {name[:at] for name in tree.files for at, c in enumerate(name) if c == "/"}
    want = sorted(d for d in tree.dirs if d not in there.dirs and d not in full)
    for at in range(0, len(want), CHUNK_FILES):
        paths = [posixpath.join(remote, folder) for folder in want[at:at + CHUNK_FILES]]
        handler._run(["shell", "mkdir -p " + " ".join(map(shlex.quote, paths))], timeout=60,
                     check=False, cancel=cancel)
    for folder, rows in groups.items():
        target = posixpath.join(remote, folder).rstrip("/") + "/"
        # A folder that is not there yet comes with its first file, pushed to
        # its full path: one by one until this PC lets one be read.
        made_it = (folder in there.dirs or folder in (made_here or ())
                   or (not folder and bool(present or there.dirs)))
        left = list(rows)
        while left and not rest.ended:
            part = next(_chunks(left)) if made_it else left[:1]
            left = left[len(part):]
            size = sum(row[3] for row in part)
            made = target
            if len(part) == 1:
                made = posixpath.join(remote, part[0][0])
            res = handler._run(["push"] + [row[1] for row in part] + [made],
                               timeout=60 + size / SLOWEST_BPS, check=False, cancel=cancel)
            output = "\n".join(filter(None, (res.stdout or "", res.stderr or "")))
            if make_them(output):
                left, made_it = part + left, folder in made_here
                continue
            for name, path, _t, _bytes in part:
                words = _words_for(output, path)
                if not words and "error:" in output and not re.search(r"\d+ files? pushed", output):
                    words = look_here(next(line.strip() for line in output.splitlines()
                                           if "error:" in line))
                if words and reason_kind(words) in ENDS_ALL:
                    rest.ended = words
                    break
                if words:
                    rest.refused[name] = words
                else:
                    present[name] = tree.files[name]
            if on_bytes is not None:
                rest._done += size
                try:
                    on_bytes(min(rest._done, rest._total), rest._total)
                except Exception:
                    pass
            said_no = [rest.refused.get(row[0], "") for row in part]
            made_it = made_it or not any(map(is_here, said_no))
            if (all(said_no) and not any(map(is_here, said_no))
                    and not any(map(whole, tree.files))):
                # nothing at all may be written there: not asked for every file
                words = said_no[-1]
                for name in missing:
                    if not whole(name):
                        rest.refused.setdefault(name, words)
                return {}, rest.refused, rest.ended
    for name, words in tree.closed.items():
        rest.refused.setdefault(name + "/", words)
    got = {name: tree.files[name] for name in tree.files
           if name not in rest.refused and whole(name)}
    return got, rest.refused, rest.ended


def drop_unfinished(stage: str) -> int:
    """After a pull into *stage* that broke off: remove the file adb was
    writing, the newest one.  Returns how many finished files are left when a
    folder was pulled; a single file leaves nothing."""
    files = []
    for name in local_tree(stage).files:
        path = long_path(os.path.join(stage, *name.split("/")))
        try:
            files.append((os.stat(path).st_mtime_ns, path))
        except OSError:
            continue
    if len(files) < 2:
        return 0
    newest = max(files)[1]
    for _attempt in range(10):
        try:
            os.remove(newest)
            return len(files) - 1
        except OSError:
            time.sleep(0.1)  # (adb's handle may close a moment later)
    return 0


# --------------------------------------------------------------------------- #
# what the PC's drive kept
# --------------------------------------------------------------------------- #
FLUSH_FOR_S = 30.0  # on a built-in drive; one that can be pulled out gets all the time
FLUSH_LOOSE_S = 600.0
STAGE = ".nikshbridge-pull-"  # a pull into a drive root goes through a folder of this name


def drive_of(path: str) -> Tuple[str, bool]:
    """``("F:", True)``: the drive *path* is on, and whether what is written
    there may still be only in Windows' memory when the copy is over: a drive
    that can be pulled out, or one without a journal (FAT, exFAT)."""
    if os.name != "nt":
        return "", False
    import ctypes

    root = os.path.splitdrive(os.path.abspath(path))[0]
    if not re.fullmatch(r"[A-Za-z]:", root):
        return root, False
    k32 = ctypes.windll.kernel32
    kind = k32.GetDriveTypeW(ctypes.c_wchar_p(root + "\\"))
    system = ctypes.create_unicode_buffer(32)
    k32.GetVolumeInformationW(ctypes.c_wchar_p(root + "\\"), None, 0, None, None, None, system, 32)
    return root.upper(), kind == 2 or system.value.upper() in ("FAT", "FAT32", "EXFAT")


def _flush_file(path: str) -> None:
    with open(long_path(path), "r+b") as held:
        os.fsync(held.fileno())


def _flush_folder(path: str) -> None:
    """Have Windows write a folder's entries (names and sizes) to the drive."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.FlushFileBuffers.argtypes = k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    # GENERIC_WRITE, shared with everyone, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
    handle = k32.CreateFileW(long_path(path), 0x40000000, 7, None, 3, 0x02000000, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return  # (a drive's root may refuse it: the files were flushed themselves)
    try:
        k32.FlushFileBuffers(handle)
    finally:
        k32.CloseHandle(handle)


def settle(files: Dict[str, int], limit: float = FLUSH_FOR_S) -> Dict[str, str]:
    """Have Windows write *files* (``{path: bytes}``) and their folders to
    the drive now, and look at their sizes again: ``{path: what is wrong}``.

    A file's size is in its folder's entry, which Windows writes later: a
    stick pulled out before that shows the file with 0 bytes although all of
    it is there.  Call it once the files are at their final place.  After
    *limit* seconds the rest is only looked at."""
    from concurrent.futures import ThreadPoolExecutor

    until = time.monotonic() + limit

    def one(row):
        path, size = row
        try:
            if time.monotonic() < until:
                try:
                    _flush_file(path)
                except PermissionError:
                    pass  # (read-only, or another program has it open already)
            now = os.stat(long_path(path)).st_size
            return "" if now >= size else f"{now} of {size} bytes are there"
        except OSError as exc:
            return exc.strerror or str(exc)

    # eight at a time: 5,000 small files in 2 to 6 s instead of 6 to 12
    with ThreadPoolExecutor(8, thread_name_prefix="nikshbridge-flush") as pool:
        found = list(pool.map(one, files.items()))
    if os.name == "nt":
        folders = {os.path.dirname(path) for path in files}
        folders |= {os.path.dirname(folder) for folder in folders}
        for folder in sorted(filter(None, folders), key=len, reverse=True):
            if time.monotonic() >= until:
                break
            _flush_folder(folder)
    return {path: words for path, words in zip(files, found) if words}

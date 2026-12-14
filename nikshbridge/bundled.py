r"""
The bundled Windows app: NikShBridge built into a folder of its own
(PyInstaller, one folder), shipped in the wheel as ``shellcentral/bin/shellcentral-gui.zip``.

It is unpacked once per version, the first time it is wanted, to
``%LOCALAPPDATA%\NikShBridge\app-<version>\``: into a temporary folder beside
that one, which is renamed into place when every file is there, so a
half-unpacked app never runs; a folder that is not whole, or holds another
build, is replaced. Later starts run its ``shellcentral-gui.exe`` straight away.
(A single-file exe unpacks itself, about 70 MB, to the temporary folder on every
start: that is what made the window take seconds to come.)

It runs where the GUI cannot run from source (a Windows without PySide6 wheels),
and behind the Desktop and Start-menu shortcuts: ``pythonw -m shellcentral.bundled``
starts it and ends, so the app is a program of its own, with its own icon in
Task Manager (a GUI run by pythonw.exe shows Python's). Without the zip (a source
checkout, Linux) that runs the GUI from source instead.

No Qt and nothing heavy here: it runs before any window.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import List, Optional

from . import __version__

ZIP_NAME = "shellcentral-gui.zip"
EXE_NAME = "shellcentral-gui.exe"
APPS_FOLDER = "NikShBridge"         # under %LOCALAPPDATA%
STAMP = "shellcentral-app.json"       # written last into a folder being unpacked
SOURCE = "shellcentral-source.json"   # the Python and package that unpacked it
# the GUI's AppUserModelID: the process sets it, the shortcuts carry it (so the
# taskbar takes a running window and a pinned shortcut for the same app)
APP_ID = "ShellCentral.Terminal.1"
_STALE_PART_S = 3600                # an unpacking folder this old was abandoned
_RENAME_RETRIES = (0.1, 0.2, 0.4, 0.8, 1.5, 2.0, None)   # s between tries; None: give up

_DETACHED = 0x00000008 | 0x00000200     # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
_BREAKAWAY = 0x01000000                 # CREATE_BREAKAWAY_FROM_JOB


def zip_path() -> str:
    """Where the wheel puts the zipped app."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", ZIP_NAME)


def apps_root() -> str:
    """``%LOCALAPPDATA%\\NikShBridge``: the unpacked apps, one folder a version."""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, APPS_FOLDER)


def app_dir(version: Optional[str] = None) -> str:
    return os.path.join(apps_root(), f"app-{version or __version__}")


def _read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(path: str, data: dict) -> None:
    """Whole or not at all: a temporary file renamed over *path*."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


def _zip_identity(path: str) -> dict:
    st = os.stat(path)
    return {"zip_size": st.st_size, "zip_mtime_ns": st.st_mtime_ns}


def _fingerprint(archive: zipfile.ZipFile) -> str:
    """What the zip holds, by name, size and checksum (not where it lies)."""
    digest = hashlib.sha256()
    for info in sorted(archive.infolist(), key=lambda i: i.filename):
        digest.update(f"{info.filename}\0{info.file_size}\0{info.CRC}\n".encode("utf-8"))
    return digest.hexdigest()[:24]


def _whole(folder: str, fingerprint: Optional[str] = None) -> bool:
    """Is *folder* an unpacked app, every file of it there (its stamp is
    written last), of the zip with *fingerprint* (None: any)?"""
    stamp = _read_json(os.path.join(folder, STAMP))
    try:
        if not stamp or os.path.getsize(os.path.join(folder, EXE_NAME)) == 0:
            return False
    except OSError:
        return False
    if fingerprint is not None and stamp.get("fingerprint") != fingerprint:
        return False
    # the files it was unpacked with: one gone (a clean-up, an antivirus) breaks it
    count = stamp.get("files")
    if isinstance(count, int):
        found = sum(len(files) for _, _, files in os.walk(folder))
        if os.path.isfile(os.path.join(folder, SOURCE)):     # written after the stamp
            found -= 1
        if found < count:
            return False
    return True


def _safe_members(archive: zipfile.ZipFile) -> List[zipfile.ZipInfo]:
    """The zip's entries, refusing any that would land outside the folder."""
    members = []
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if name.startswith("/") or ":" in name or ".." in parts:
            raise zipfile.BadZipFile(f"unsafe path in the app's zip: {info.filename!r}")
        members.append(info)
    return members


def _version_key(text: str) -> tuple:
    """1.0.2 > 1.0.2rc1 > 1.0.1: the release numbers, then a release before
    its pre-releases."""
    match = re.match(r"(\d+(?:\.\d+)*)(.*)$", text)
    if not match:
        return ((), 0)
    numbers = tuple(int(part) for part in match.group(1).split("."))
    pre = re.match(r"[.-]?(a|b|rc|c|alpha|beta|pre|preview|dev)\d*", match.group(2), re.I)
    return (numbers, 0 if pre else 1)


def _in_use(exe: str) -> bool:
    """Is the program file *exe* running? (Windows does not let a running
    program's file be opened for writing.) Never creates the file."""
    try:
        os.close(os.open(exe, os.O_WRONLY | os.O_APPEND))
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _sweep(root: str, keep: str) -> None:
    """Abandoned unpacking folders, and the apps of older versions that are
    not running. (A newer version's stays: another Python may use it.)"""
    now = time.time()
    mine = _version_key(os.path.basename(keep)[len("app-"):])
    try:
        names = os.listdir(root)
    except OSError:
        return
    for name in names:
        path = os.path.join(root, name)
        if path == keep or not name.startswith("app-") or not os.path.isdir(path):
            continue
        if ".part-" in name or ".old-" in name:
            try:
                if ".part-" in name and now - os.path.getmtime(path) < _STALE_PART_S:
                    continue                      # another start may be unpacking it
            except OSError:
                continue
            shutil.rmtree(path, ignore_errors=True)
            continue
        if _version_key(name[len("app-"):]) >= mine or _in_use(os.path.join(path, EXE_NAME)):
            continue
        aside = f"{path}.old-{os.getpid()}"
        try:
            os.rename(path, aside)
        except OSError:
            continue
        shutil.rmtree(aside, ignore_errors=True)


def _sweep_parts(root: str) -> None:
    """Half-unpacked copies an hour old (the app closed, or the launcher was
    ended, while it unpacked): gone on any start, not only the next unpack,
    which may be the next version's. One listdir when there are none."""
    try:
        names = [name for name in os.listdir(root)
                 if name.startswith("app-") and ".part-" in name]
    except OSError:
        return
    now = time.time()
    for name in names:
        path = os.path.join(root, name)
        try:
            if now - os.path.getmtime(path) < _STALE_PART_S:
                continue                          # another start may be unpacking it
        except OSError:
            continue
        shutil.rmtree(path, ignore_errors=True)


def _note_source(folder: str) -> None:
    """Record which Python and package unpacked the app: the app itself asks
    (to make shortcuts that survive an update, and to update with pip). Both
    of its programs: pip runs in python.exe (PowerShell does not wait for the
    windowed pythonw.exe, which the shortcuts start). A frozen program that
    ships shellcentral is no Python: nothing is recorded for it."""
    if getattr(sys, "frozen", False):
        return
    here = os.path.dirname(sys.executable)
    py, pyw = os.path.join(here, "python.exe"), os.path.join(here, "pythonw.exe")
    source = {"python": py if os.path.isfile(py) else sys.executable,
              "pythonw": pyw if os.path.isfile(pyw) else sys.executable,
              "package": os.path.dirname(os.path.abspath(__file__))}
    path = os.path.join(folder, SOURCE)
    if _read_json(path) != source:
        try:
            _write_json(path, source)
        except OSError:
            pass


def ensure_app(zip_file: Optional[str] = None, version: Optional[str] = None) -> Optional[str]:
    """The bundled app's ``shellcentral-gui.exe`` for this version, unpacked first
    if it is not yet (or not whole); None without the zip, off Windows, or when
    it cannot be unpacked. (In the bundled app itself: None.)"""
    if os.name != "nt" or running_app_dir() is not None:
        return None
    zip_file = zip_file or zip_path()
    if not os.path.isfile(zip_file):
        return None
    folder = app_dir(version)
    exe = os.path.join(folder, EXE_NAME)
    try:
        identity = _zip_identity(zip_file)
    except OSError:
        return None
    stamp = _read_json(os.path.join(folder, STAMP)) or {}
    # the same zip as last time (size and time): no need to open it
    if all(stamp.get(k) == v for k, v in identity.items()) and _whole(folder):
        _note_source(folder)
        _sweep_parts(os.path.dirname(folder))
        return exe
    try:
        with zipfile.ZipFile(zip_file) as archive:
            fingerprint = _fingerprint(archive)
            if _whole(folder, fingerprint):
                # the same app from a zip written again (a reinstall): next
                # time the size and time say so without opening it
                try:
                    _write_json(os.path.join(folder, STAMP), dict(stamp, **identity))
                except OSError:
                    pass
                _note_source(folder)
                return exe
            members = _safe_members(archive)
            if not any(m.filename == EXE_NAME for m in members):
                return None
            root = os.path.dirname(folder)
            os.makedirs(root, exist_ok=True)
            part = tempfile.mkdtemp(prefix=f"{os.path.basename(folder)}.part-", dir=root)
            try:
                archive.extractall(part, members)
                files = sum(len(names) for _, _, names in os.walk(part))
                _write_json(os.path.join(part, STAMP), dict(
                    identity, version=version or __version__, fingerprint=fingerprint,
                    files=files + 1))
                _place(part, folder, fingerprint)
            finally:
                if os.path.isdir(part):
                    shutil.rmtree(part, ignore_errors=True)
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
        if not _whole(folder):
            return None
    if not _whole(folder):
        return None
    _note_source(folder)
    _sweep(os.path.dirname(folder), folder)
    return exe


def _rename(src: str, dst: str) -> None:
    """os.rename, tried again for a while when something has a file in *src*
    open (an antivirus scanning the files just unpacked, the search indexer):
    Windows renames no folder then."""
    for delay in _RENAME_RETRIES:
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def _place(part: str, folder: str, fingerprint: str) -> None:
    """Rename the unpacked *part* to *folder*; a folder there that is not this
    whole app is moved aside and removed first - unless its app is running
    (Windows renames the folder of a running program, and removing its files
    would pull them from under it): then it stays (OSError). Another start that
    placed the same app meanwhile wins."""
    if not os.path.exists(folder):
        try:
            _rename(part, folder)
            return
        except FileExistsError:
            pass                          # another start placed one meanwhile
    if _whole(folder, fingerprint):
        return
    if os.path.exists(folder):
        if _in_use(os.path.join(folder, EXE_NAME)):
            raise OSError(f"{folder} is in use")
        aside = f"{folder}.old-{os.getpid()}-{int(time.time())}"
        _rename(folder, aside)
        shutil.rmtree(aside, ignore_errors=True)
    _rename(part, folder)


def running_app_dir() -> Optional[str]:
    """In the bundled app: the folder it was unpacked to (None elsewhere, and in
    a single-file exe)."""
    if not getattr(sys, "frozen", False):
        return None
    folder = os.path.dirname(os.path.abspath(sys.executable))
    return folder if os.path.isfile(os.path.join(folder, STAMP)) else None


def source_of_running_app() -> Optional[dict]:
    """In the bundled app: the Python and package that unpacked it, when they
    are still there (None otherwise)."""
    folder = running_app_dir()
    source = _read_json(os.path.join(folder, SOURCE)) if folder else None
    if not source:
        return None
    pyw, package = source.get("pythonw"), source.get("package")
    if not (isinstance(pyw, str) and os.path.isfile(pyw) and isinstance(package, str)
            and os.path.isfile(os.path.join(package, "__init__.py"))):
        return None
    return source


def start_detached(cmd: List[str], cwd: Optional[str] = None) -> bool:
    """Start *cmd* as a program of its own (not a child that ends with this
    process, or with the job of the launcher that started it)."""
    kwargs = dict(cwd=cwd, close_fds=True, stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for flags in ((_DETACHED | _BREAKAWAY, _DETACHED) if os.name == "nt" else (0,)):
        try:
            subprocess.Popen(cmd, creationflags=flags, **kwargs)
            return True
        except OSError:
            continue                    # a job that allows no breakaway: without it
    return False


def is_hosted(args: List[str]) -> bool:
    """Is this a run for another program: --embed or --control, or a prefix of
    one (the GUI's options take those, as argparse does)?"""
    for arg in args:
        name = arg.split("=", 1)[0]
        if len(name) > 2 and any(full.startswith(name) for full in ("--embed", "--control")):
            return True
    return False


def run_app(exe: str, args: List[str]) -> int:
    """Run the bundled app *exe*: the desktop app on its own (0 once started); a
    run for another program (``--embed`` / ``--control``) waited for, since that
    program talks to it over this process's stdio."""
    if not is_hosted(args) and start_detached([exe] + list(args), cwd=os.path.dirname(exe)):
        return 0
    return subprocess.call([exe] + list(args))


def note_not_started(exe: str, exc: BaseException) -> None:
    """Windows did not start the bundled app (a policy that allows no programs
    under %LOCALAPPDATA%, an antivirus): said in crash.log, which the shortcuts'
    windowless Python has no other place to say it."""
    try:
        from . import paths
        folder = paths.state_dir()
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "crash.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} the bundled app {exe} "
                     f"could not be started ({exc}); the GUI runs from source "
                     f"where it can\n")
    except Exception:
        pass


def main(argv=None) -> int:
    """``pythonw -m shellcentral.bundled [GUI options]`` (the shortcuts): the
    bundled app, unpacked if need be; without it, or where Windows does not
    start it, the GUI from source."""
    args = list(sys.argv[1:] if argv is None else argv)
    exe = ensure_app()
    if exe:
        try:
            return run_app(exe, args)
        except OSError as exc:
            note_not_started(exe, exc)
            from .ssh.cli import launch_gui
            return launch_gui(args, bundled_app=False)
    from .ssh.cli import launch_gui
    return launch_gui(args)


if __name__ == "__main__":
    raise SystemExit(main())

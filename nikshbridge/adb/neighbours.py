"""What the NikShBridges of one account tell each other.

They share one adb server and one tools folder: a window of the user's own,
one inside a host program, a command in a terminal.  One that is paused (a
host program replaces adb or scrcpy), or that stops the server to start it
again, must not have another one start the server meanwhile.

Each process writes what it does into a small file of its own,
``~/.adbcentral/run/<pid>.<kind>``, and reads those of the others.  A note
counts while its process lives and its time has not run out: one that crashed
holds nobody up.  Writing and reading never fail: without notes everybody does
as if alone.

``pause`` notes say how far a window's pause is (``idle``: an open window that
is not paused; ``pausing``, ``paused``; ``following`` and ``followed``: it
pauses because another one does).  A ``restart`` note says that the adb server
was stopped and is about to be started again.
"""

from __future__ import annotations

import json
import os
import time
from typing import List, NamedTuple

from .config import replace_file, user_path

_BORN = []


class Note(NamedTuple):
    pid: int
    state: str
    reason: str
    until: float  # time.time()


def folder() -> str:
    return user_path("run")


def _path(kind: str) -> str:
    return os.path.join(folder(), f"{os.getpid()}.{kind}")


def _born(pid: int) -> float:
    """When *pid* started (0.0: not known), so that a pid used again later is
    not taken for the process that wrote the note."""
    from . import proctree

    return round(proctree._created(pid), 3)


def _lives(pid: int, born: float) -> bool:
    from . import proctree

    if proctree.image_path(pid) is None:
        return False
    now = _born(pid)
    return not born or not now or abs(now - born) < 0.01


def say(kind: str, state: str, reason: str = "", seconds: float = 60.0) -> None:
    """Tell the others *state* for *seconds*, instead of what was said before."""
    if not _BORN:
        _BORN.append(_born(os.getpid()))
    path = _path(kind)
    try:
        os.makedirs(folder(), exist_ok=True)
        temp = f"{path}.tmp"
        with open(temp, "w", encoding="utf-8") as fh:
            json.dump({"born": _BORN[0], "state": state, "reason": reason,
                       "until": time.time() + float(seconds)}, fh)
        replace_file(temp, path, attempts=3)
    except OSError:
        pass


def unsay(kind: str) -> None:
    """Take the note back.  Windows does not remove a file that another process
    reads at this instant: left there, the others waited until its time ran
    out.  Half a second at most."""
    for _ in range(50):
        try:
            os.remove(_path(kind))
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.01)


def others(kind: str) -> List[Note]:
    """The notes of *kind* the other living processes have written."""
    try:
        with os.scandir(folder()) as entries:
            names = [entry.name for entry in entries]
    except OSError:
        return []
    found = []
    for name in names:
        pid, _, what = name.partition(".")
        if what != kind or not pid.isdigit() or int(pid) == os.getpid():
            continue
        path = os.path.join(folder(), name)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            note = Note(int(pid), str(data["state"]), str(data["reason"]), float(data["until"]))
            born = float(data["born"])
        except (OSError, ValueError, KeyError, TypeError):
            continue  # (being replaced this instant, or damaged)
        if not _lives(note.pid, born):
            try:
                os.remove(path)
            except OSError:
                pass
        elif note.until > time.time():
            found.append(note)
    return sorted(found)

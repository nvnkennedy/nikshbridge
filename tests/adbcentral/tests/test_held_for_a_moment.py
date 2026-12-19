"""A file another program holds for a moment (a virus scanner, another ADB
Central reading a note) is waited for, not given up on (found in an audit,
15.12.)."""
import os
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows keeps an open file from going")


def _hold(path, seconds):
    """Open *path* as a reader does, for *seconds*, on a thread; returns once it is open."""
    opened = threading.Event()

    def run():
        with open(path, "rb"):
            opened.set()
            time.sleep(seconds)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert opened.wait(5)
    return thread


def test_a_note_another_process_reads_just_then_is_still_taken_back(tmp_path, monkeypatch):
    """It stayed, and the others waited until its time ran out."""
    from adbcentral import neighbours

    monkeypatch.setattr(neighbours, "folder", lambda: str(tmp_path))
    neighbours.say("pause", "paused", "a test", 60)
    note = neighbours._path("pause")
    assert os.path.isfile(note)
    reader = _hold(note, 0.3)
    neighbours.unsay("pause")
    reader.join()
    assert not os.path.exists(note)


def test_a_tools_folder_is_swapped_once_the_scanner_is_done_with_it(tmp_path):
    """The update of adb or scrcpy failed with "a file in it is still in use"."""
    from adbcentral import toolsdl

    dest, new = tmp_path / "scrcpy", tmp_path / "scrcpy.new"
    dest.mkdir()
    new.mkdir()
    (dest / "scrcpy.exe").write_bytes(b"old")
    (new / "scrcpy.exe").write_bytes(b"new")
    scanner = _hold(str(dest / "scrcpy.exe"), 0.6)
    toolsdl._swap_dir(str(new), str(dest))
    scanner.join()
    assert (dest / "scrcpy.exe").read_bytes() == b"new"


def test_a_folder_that_stays_in_use_still_fails_with_its_reason(tmp_path):
    """A running adb server holds its exe for good: that is said, after a short wait."""
    from adbcentral import toolsdl
    from adbcentral.exceptions import ADBError

    dest, new = tmp_path / "adb", tmp_path / "adb.new"
    dest.mkdir()
    new.mkdir()
    (dest / "adb.exe").write_bytes(b"old")
    (new / "adb.exe").write_bytes(b"new")
    server = _hold(str(dest / "adb.exe"), 3)
    started = time.monotonic()
    with pytest.raises(ADBError, match="still in use"):
        toolsdl._swap_dir(str(new), str(dest))
    assert time.monotonic() - started < 4
    server.join()

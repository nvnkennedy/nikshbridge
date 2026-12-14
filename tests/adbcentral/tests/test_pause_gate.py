"""While NikShBridge is paused no adb and no scrcpy starts from its process,
whichever way leads there, and what it can see running is told honestly."""
import os
import subprocess
import sys
import threading
import time
import types

import pytest

from adbcentral import adbproc, devices, proctree, scrcpy, tools, toolsdl
from adbcentral.config import ADBConfig
from adbcentral.core import ADBHandler
from adbcentral.exceptions import ADBError, ScrcpyError

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


@pytest.fixture(autouse=True)
def _open_again():
    yield
    adbproc.resume()
    adbproc.end_clients()


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Every process start is recorded and none happens; an adb file."""
    adb = tmp_path / ("adb.exe" if os.name == "nt" else "adb")
    adb.write_text("")
    made = []

    def popen(cmd, **kw):
        made.append(list(cmd))
        raise OSError("a process was started")

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(tools, "is_adb_server_alive", lambda *a, **kw: False)
    monkeypatch.setattr(tools, "find_adb", lambda path=None: str(adb))
    return types.SimpleNamespace(made=made, adb=str(adb))


def test_every_way_to_start_adb_or_scrcpy_is_shut(started, monkeypatch):
    monkeypatch.setattr(scrcpy, "find_scrcpy", lambda path=None: "scrcpy")
    handler = ADBHandler(ADBConfig(serial="S1", adb_path=started.adb), quiet=True)
    assert adbproc.pause("updating adb") is True

    assert tools.ensure_adb_server(started.adb, timeout=0.2) is False
    assert tools.last_adb_server_error() == "NikShBridge is paused: updating adb"
    with pytest.raises(adbproc.AdbPaused, match="paused: updating adb"):
        adbproc.popen([started.adb, "devices"])
    with pytest.raises(ConnectionError, match="paused: updating adb"):
        devices.list_devices(adb_path=started.adb, strict=True)
    with pytest.raises(ADBError, match="^NikShBridge is paused: updating adb"):
        handler.shell("ls", safe=False)
    with pytest.raises(ScrcpyError, match="paused: updating adb"):
        scrcpy.launch_scrcpy("S1")
    with pytest.raises(OSError, match="paused"):
        scrcpy.list_displays("S1")
    with pytest.raises(OSError, match="paused"):
        devices._launch_shared_server(5999, started.adb)
    with pytest.raises(OSError, match="paused"):
        toolsdl._swap_dir("new", "old")
    assert toolsdl.ensure_tools()["note"] == "paused"
    assert started.made == []

    adbproc.resume()
    with pytest.raises(OSError, match="a process was started"):
        adbproc.popen([started.adb, "devices"])


def test_the_pauses_own_kill_server_is_allowed_on_its_thread_only(started):
    adbproc.pause("x")
    other = []
    with adbproc.allowed_while_paused():
        assert adbproc.paused() is None
        thread = threading.Thread(target=lambda: other.append(adbproc.paused()))
        thread.start()
        thread.join(5)
    assert other == ["NikShBridge is paused: x"]
    assert adbproc.paused() == "NikShBridge is paused: x"


def test_a_caller_waiting_for_the_server_stops_waiting(started, monkeypatch):
    launcher = types.SimpleNamespace(poll=lambda: None, kill=lambda: None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: launcher)
    result = []
    thread = threading.Thread(
        target=lambda: result.append(tools.ensure_adb_server(started.adb, timeout=20)))
    thread.start()
    time.sleep(0.2)
    adbproc.pause("x")
    thread.join(3)
    assert result == [False]


def test_a_pause_waits_for_a_start_on_its_way_and_says_when_it_did_not_finish():
    inside, leave = threading.Event(), threading.Event()

    def start():
        with adbproc.starting():
            inside.set()
            leave.wait(10)

    thread = threading.Thread(target=start)
    thread.start()
    assert inside.wait(5)
    assert adbproc.pause("x", wait=0.1) is False
    threading.Timer(0.2, leave.set).start()
    assert adbproc.pause("x", wait=5) is True
    thread.join(5)


def test_clients_on_record_end_and_their_call_is_cancelled_not_failed():
    done = []
    thread = threading.Thread(target=lambda: done.append(adbproc.run(SLEEP, timeout=50)))
    thread.start()
    deadline = time.monotonic() + 10
    while not adbproc.live_clients() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(adbproc.live_clients()) == 1
    adbproc.pause("x")
    assert adbproc.end_clients() == [] and adbproc.live_clients() == []
    thread.join(10)
    assert done[0].ended == "cancelled"


def test_running_tools_lists_whoever_runs_from_the_folders(monkeypatch, tmp_path):
    info = proctree.ProcInfo
    folder = str(tmp_path / "tools")
    procs = {
        5: info(5, 1, "adb.exe", 0.0), 6: info(6, 1, "scrcpy.exe", 0.0),
        7: info(7, 1, "adb.exe", 0.0), 8: info(8, 1, "adb.exe", 0.0),
        9: info(9, 1, "cmd.exe", 0.0), 10: info(10, 1, "adb.exe", 0.0),
    }
    paths = {5: os.path.join(folder, "platform-tools", "adb.exe"),
             6: os.path.join(folder, "scrcpy.exe"),
             7: str(tmp_path / "tools-of-another" / "adb.exe"),
             8: "",  # another account's: it may be one of them
             10: None}  # ended meanwhile
    monkeypatch.setattr(proctree, "snapshot", lambda: procs)
    monkeypatch.setattr(proctree, "image_path", paths.__getitem__)
    found = tools.running_tools([folder])
    assert [(p["pid"], p["name"]) for p in found] == [(5, "adb.exe"), (6, "scrcpy.exe"),
                                                      (8, "adb.exe")]
    monkeypatch.setattr(proctree, "snapshot", lambda: None)
    assert tools.running_tools([folder]) is None


def test_image_path_of_a_real_process():
    proc = subprocess.Popen(SLEEP)
    try:
        path = proctree.image_path(proc.pid)
        assert path is not None
        assert path == "" or os.path.isfile(path)
    finally:
        proc.kill()
        proc.wait(10)
    assert proctree.image_path(proc.pid) is None  # ended, though its handle is still open

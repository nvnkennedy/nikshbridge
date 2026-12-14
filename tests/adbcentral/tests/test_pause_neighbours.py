"""Several NikShBridges on one PC, one adb server: while one of them is
paused, or restarts the server, the others must not start it.

The other one is a real process here that only says so (see
adbcentral.neighbours)."""
import os
import signal
import subprocess
import sys
import time
import types

import pytest

from adbcentral import adbproc, neighbours, tools, toolsdl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OTHER = """
import os, sys
from adbcentral import neighbours
neighbours.say(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]))
print(os.getpid(), flush=True)
for line in sys.stdin:
    words = line.split()
    if words[0] == "say":
        neighbours.say(words[1], words[2], "", 60)
    else:
        neighbours.unsay(words[1])
    print("ok", flush=True)
"""


class Other:
    """Another NikShBridge of this account."""

    def __init__(self, kind, state, reason="", seconds=60):
        self.proc = subprocess.Popen(
            [sys.executable, "-c", OTHER, kind, state, reason, str(seconds)], text=True,
            env=dict(os.environ, PYTHONPATH=ROOT), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE)
        # (its own pid: a venv's python.exe starts another one)
        self.pid = int(self.proc.stdout.readline())

    def tell(self, *words):
        self.proc.stdin.write(" ".join(words) + "\n")
        self.proc.stdin.flush()
        assert self.proc.stdout.readline().strip() == "ok"

    def end(self):
        """It is ended, as a crash would: it takes nothing back."""
        try:
            os.kill(self.pid, signal.SIGTERM)
        except OSError:
            pass  # ended already
        self.proc.wait(10)
        self.proc.stdin.close()
        self.proc.stdout.close()


@pytest.fixture
def other(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    made = []

    def make(*args):
        made.append(Other(*args))
        return made[-1]

    yield make
    for one in made:
        one.end()
    neighbours.unsay("pause")
    neighbours.unsay("restart")


def test_what_a_neighbour_says_ends_with_it(other):
    one = other("pause", "paused", "updating adb")
    found = neighbours.others("pause")
    assert [(n.pid, n.state, n.reason) for n in found] == [(one.pid, "paused", "updating adb")]
    assert adbproc.paused() == "NikShBridge is paused: updating adb"
    one.end()
    assert neighbours.others("pause") == [] and adbproc.paused() is None


def test_it_expires(other):
    other("pause", "paused", "x", 0.5)
    assert adbproc.paused() is not None
    time.sleep(0.7)
    assert adbproc.paused() is None


def test_only_paused_holds_not_pausing_or_following(other):
    one = other("pause", "pausing")
    assert adbproc.paused() is None  # it still finishes its recordings
    one.tell("say", "pause", "followed")
    assert adbproc.paused() is None
    one.tell("say", "pause", "paused")
    assert adbproc.paused() == "NikShBridge is paused"
    with pytest.raises(adbproc.AdbPaused), adbproc.starting():
        pass
    with adbproc.allowed_while_paused(), adbproc.starting():
        pass
    one.tell("unsay", "pause")
    with adbproc.starting():
        pass


def test_what_this_process_says_does_not_hold_itself(other):
    neighbours.say("pause", "paused", "x", 60)
    neighbours.say("restart", "on", "", 60)
    assert neighbours.others("pause") == [] and adbproc.paused() is None


def test_a_damaged_note_is_no_pause(other, tmp_path):
    folder = neighbours.folder()
    os.makedirs(folder, exist_ok=True)
    for name, text in (("1.pause", "{"), ("x.pause", "{}"), (f"{os.getppid()}.pause", "[]")):
        with open(os.path.join(folder, name), "w") as fh:
            fh.write(text)
    assert neighbours.others("pause") == []


def test_a_start_waits_for_a_neighbours_restart(other):
    """The neighbour stopped the server to start it again: a command here
    would start one in the gap."""
    import threading

    one = other("restart", "on")
    threading.Timer(0.6, lambda: one.tell("unsay", "restart")).start()
    started = time.monotonic()
    with adbproc.starting():
        waited = time.monotonic() - started
    assert 0.4 < waited < 5


def test_a_stop_of_the_server_is_said_until_it_runs_again(other, monkeypatch, tmp_path):
    alive, said = [True], []

    def kill(cmd, **kw):
        said.append(os.listdir(neighbours.folder()))
        alive[0] = False
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(adbproc, "run_compat", kill)
    monkeypatch.setattr(tools, "is_adb_server_alive", lambda *a, **k: alive[0])
    tools.kill_adb_server("adb")
    assert said == [[f"{os.getpid()}.restart"]]  # before it stops
    assert os.listdir(neighbours.folder()) == [f"{os.getpid()}.restart"]
    alive[0] = True
    assert tools.ensure_adb_server("adb") is True
    assert os.listdir(neighbours.folder()) == []


def test_an_install_and_its_copy_beside_scrcpy_are_one_step(monkeypatch, tmp_path):
    """A pause between the two let the second half replace scrcpy's adb while
    the host did."""
    paused_between = []

    def swap(new, dest):
        with adbproc.starting():  # (what _swap_dir itself does)
            pass
        paused_between.append(adbproc.pause("x", wait=0))

    def sync():
        paused_between.append(adbproc.wait_started(0))

    (tmp_path / "new").mkdir()
    adb = tmp_path / "adb"
    adb.write_text("")
    monkeypatch.setattr(toolsdl, "_swap_dir", swap)
    monkeypatch.setattr(toolsdl, "_sync_scrcpy_adb", sync)
    monkeypatch.setattr(toolsdl, "_require_runnable", lambda a: None)
    monkeypatch.setattr(toolsdl, "managed_adb", lambda: str(adb))

    def extract(zip_path, dest, **kw):
        os.makedirs(os.path.join(dest, "platform-tools"))
        open(os.path.join(dest, "platform-tools", toolsdl._exe("adb")), "w").close()

    monkeypatch.setattr(toolsdl, "_extract_zip", extract)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    try:
        toolsdl._install_platform_tools("x.zip", None, live=True)
        # the pause was told both times that a step is under way
        assert paused_between == [False, False]
        assert adbproc.wait_started(0) is True
    finally:
        adbproc.resume()


# ---- two windows ------------------------------------------------------------------------
try:
    from test_host_pause import _Panel, _Tab, _Tracker, _paused, _pump, _resumed, world  # noqa: F401
except ImportError:  # (no PySide6)
    pass
else:
    from adbcentral.gui import host_pause

    @pytest.fixture
    def along(world, other):  # noqa: F811
        """*world*'s window, its notes in the folder *other* writes to."""
        world.pause.NEIGHBOURS_MS = 50
        world.pause._neighbours_timer.setInterval(50)
        world.pause._say("idle")
        return world

    def test_a_window_pauses_along_with_another_and_goes_on_with_it(qapp, along, other):
        tab = _Tab()
        panel = _Panel(along.window)
        along.tabs, along.panels = [tab], [panel]
        said = []
        along.pause.resumed.connect(said.append)
        one = other("pause", "pausing", "updating adb")
        assert _pump(qapp, lambda: along.pause.state == "paused")
        assert along.pause.reason == "updating adb" and along.window._adb_state == "paused"
        assert panel.calls == ["stop"] and tab.calls[-1].startswith("hold")
        assert along.kills == []  # the server is the other one's business
        one.tell("say", "pause", "paused")
        _pump(qapp, lambda: False, 0.3)
        assert along.pause.state == "paused"
        one.tell("say", "pause", "idle")
        assert _pump(qapp, lambda: tab.calls[-1] == "go on: True")
        assert said == [{"why": "other", "error": ""}] and not along.pause.active

    def test_a_crash_of_the_paused_one_ends_it_here_too(qapp, along, other):
        one = other("pause", "paused", "x")
        assert _pump(qapp, lambda: along.pause.state == "paused")
        one.end()
        assert _pump(qapp, lambda: not along.pause.active and along.window._adb_state == "ready")

    def test_a_lost_server_is_left_to_the_one_that_paused(qapp, along, other, monkeypatch):
        along.pause._neighbours_timer.stop()  # (not even looked yet)
        started = []
        monkeypatch.setattr(tools, "ensure_adb_server", lambda *a, **k: started.append(1) or True)
        other("pause", "paused", "x")
        along.window._on_server_lost()
        _pump(qapp, lambda: False, 0.5)
        assert started == [] and along.pause.active

    def test_the_server_stays_until_the_other_windows_are_done(qapp, along, other):
        one = other("pause", "following")  # it saves a recording through the server
        ticket = along.pause.pause("x")
        _pump(qapp, lambda: False, 0.5)
        assert not ticket.done and along.kills == []
        one.tell("say", "pause", "followed")
        assert _pump(qapp, lambda: ticket.done)
        assert ticket.result["paused"] and len(along.kills) == 1

    def test_another_window_that_does_not_answer_is_not_waited_for_long(qapp, along, other):
        along.pause.NEIGHBOUR_ANSWER_S = 0.4
        other("pause", "idle")  # it hangs
        ticket = along.pause.pause("x")
        _pump(qapp, lambda: False, 0.2)
        assert not ticket.done
        assert _pump(qapp, lambda: ticket.done) and ticket.result["paused"]

    def test_a_host_of_its_own_may_pause_it_as_well(qapp, along, other):
        one = other("pause", "paused", "theirs")
        assert _pump(qapp, lambda: along.pause.state == "paused")
        answer = _paused(qapp, along, "ours", 60)
        assert answer["reason"] == "ours" and len(along.kills) == 1
        # ours ends, theirs does not: it stays paused, and says so
        ticket = along.pause.resume()
        assert ticket.done and "another NikShBridge on this PC is paused (theirs)" in ticket.error
        assert along.pause.state == "paused" and along.pause.reason == "theirs"
        one.tell("unsay", "pause")
        assert _pump(qapp, lambda: not along.pause.active)

    def test_the_gate_of_the_others_is_shut_before_the_server_stops(qapp, along, monkeypatch):
        seen = []

        def kill(*_a, **_k):
            path = os.path.join(neighbours.folder(), f"{os.getpid()}.pause")
            with open(path, encoding="utf-8") as fh:
                seen.append(fh.read())
            along.alive = False

        monkeypatch.setattr(tools, "kill_adb_server", kill)
        _paused(qapp, along, "x")
        assert len(seen) == 1 and '"state": "paused"' in seen[0]
        _resumed(qapp, along)
        assert host_pause.neighbours.others("pause") == []

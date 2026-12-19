"""Pause and resume of the ADB part for a host program (H2, the user's choice 18.12.: a flash or an update of adb / scrcpy pauses the
ADB part only, SSH and serial go on; the host waits for the answer and never assumes it). Made-up devices only."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QObject  # noqa: E402

from test_adb_session import device, opened, qapp, spin, wait  # noqa: E402,F401  (the fixtures)


class _Watch:
    """The window's device list, as far as the pause uses it."""

    def __init__(self):
        self.on, self.said = True, []

    def running(self):
        return self.on

    def stop(self):
        self.on = False
        self.said.append("stop")

    def start(self):
        self.on = True
        self.said.append("start")


@pytest.fixture
def pauser(qapp):  # noqa: F811
    from nikshbridge.adb.gui.host_pause import AdbPause
    owner, watch, lines = QObject(), _Watch(), []
    made = AdbPause(owner, watch_of=lambda: watch, log=lines.append)
    made.watch, made.lines, made.events = watch, lines, []
    made.told.connect(lambda event, facts: made.events.append((event, facts)))
    yield made
    made.close()
    owner.deleteLater()


def _ask(qapp, call, *args):  # noqa: F811
    answers, errors = [], []
    call(*args, answers.append, errors.append) if len(args) == 2 else call(answers.append, *args)
    wait(qapp, lambda: answers or errors, "no answer", 60)
    return (answers or [None])[0], (errors or [None])[0]


def test_paused_the_sessions_wait_nothing_starts_adb_and_it_comes_back(qapp, opened, device, pauser):  # noqa: F811
    from nikshbridge.adb import adbproc
    tab = opened().ready()
    answer, error = _ask(qapp, pauser.pause, "a flash runs", 300)
    assert error is None, error
    assert answer["paused"] is True and answer["reason"] == "a flash runs" and answer["timeout_s"] == 300
    assert answer["server"] in ("none", "stopped", "shared", "other", "running") and isinstance(answer["running"], list)
    assert adbproc.paused() is not None and pauser.watch.said == ["stop"]
    assert tab.page._adb_restart_in_progress          # (the session waits, as for a restart of adb's server)
    assert pauser.events[-1][0] == "paused"
    answer, error = _ask(qapp, pauser.resume)
    assert error is None and answer["paused"] is False and "server" in answer and "error" in answer
    assert adbproc.paused() is None and pauser.watch.said == ["stop", "start"] and pauser.events[-1][0] == "resumed"
    wait(qapp, lambda: not tab.page._adb_restart_in_progress, "the session still waits", 40)


def test_refused_while_a_recording_runs_and_nothing_changes(qapp, pauser, monkeypatch):  # noqa: F811
    from nikshbridge.adb import adbproc
    from nikshbridge.adb.gui import busy
    monkeypatch.setattr(busy, "current", lambda: [{"kind": "recording", "serial": "ABC1", "since": 0, "detail": ""}])
    answer, error = _ask(qapp, pauser.pause, "update", 60)
    assert answer is None and error.startswith("refused: a recording runs on ABC1")
    assert adbproc.paused() is None and pauser.watch.said == [] and not pauser.active


def test_a_pause_nobody_ends_ends_by_itself(qapp, pauser):  # noqa: F811
    from nikshbridge.adb import adbproc
    answer, error = _ask(qapp, pauser.pause, "update", 1)
    assert error is None and answer["paused"]
    wait(qapp, lambda: not pauser.active and adbproc.paused() is None, "it did not end by itself", 30)
    assert pauser.events[-1][0] == "resumed"


def test_resume_without_a_pause_is_fine(qapp, pauser):  # noqa: F811
    answer, error = _ask(qapp, pauser.resume)
    assert error is None and answer["paused"] is False


def _env(tmp_path, port):
    import os
    from pc_adb import no_adb_of_this_pc
    return no_adb_of_this_pc(dict(os.environ, QT_QPA_PLATFORM="offscreen", NIKSHBRIDGE_HOME=str(tmp_path / "home"),
                                  PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", ANDROID_ADB_SERVER_PORT=str(port)))


def test_the_real_program_takes_no_adb_of_this_pc(tmp_path, monkeypatch):
    """The program started below runs no adb of this PC (pc_adb.py): ADB Central's did, with the developer's phone."""
    from pc_adb import adb_of_this_pc, adb_taken
    adb_of_this_pc(tmp_path / "pc", monkeypatch)
    assert adb_taken(_env(tmp_path, 5041)) == [None, "5041"]


def test_a_host_pauses_and_resumes_over_the_wire(tmp_path):
    """The commands a host sends (before a flash, before an update of adb and scrcpy): answered only once it is so, and told as events."""
    import socket
    from nikshbridge.embed_client import NikShBridgeProcess
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    port = free.getsockname()[1]
    free.close()                             # (adb's port moved there: no adb server of this PC is reached)
    env = _env(tmp_path, port)
    heard = []
    client = NikShBridgeProcess.launch(None, env=env, timeout=90.0)
    try:
        client.on_event(lambda message: heard.append(message.get("event")))
        assert "adb_pause" in client.features
        answer = client.pause("a flash runs", 120)
        assert answer["paused"] is True and answer["reason"] == "a flash runs" and answer["server"] in ("none", "stopped", "other", "shared")
        again = client.pause("an update", 60)          # (asked again: the new reason counts)
        assert again["paused"] is True and again["reason"] == "an update"
        back = client.resume()
        assert back["paused"] is False and "server" in back
        import time
        until = time.monotonic() + 10
        while time.monotonic() < until and not ("paused" in heard and "resumed" in heard):
            time.sleep(0.05)
        assert "paused" in heard and "resumed" in heard, heard
    finally:
        client.close()

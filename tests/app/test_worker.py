"""Engines in a worker process: values, stand-ins, errors, callbacks, cancelling, a crash, a hang, the end."""

import io
import os
import pickle
import threading
import time

import pytest

from nikshbridge.ssh.engine import _transfer, core, exceptions
from nikshbridge.worker import Remote, Worker, WorkerGone, client, host, wire
from nikshbridge.worker.host import _lines_for_tests as _lines


@pytest.fixture
def worker():
    with Worker() as w:
        yield w


@pytest.fixture
def handler(worker, config):
    h = worker.run(core.SSHHandler, config)
    h.connect()
    yield h
    h.disconnect()


def test_results_come_back_as_values(handler):
    result = handler.run("echo")
    assert type(result).__name__ == "CommandResult" and result.stdout == "ok\n"


def test_an_engine_object_stays_there(handler):
    assert isinstance(handler, Remote) and isinstance(handler.sftp(), Remote)


def test_errors_keep_their_class(handler):
    with pytest.raises(FileNotFoundError):
        handler.sftp().stat("/nope")


def test_a_wrong_password_is_the_engines_own_error(worker, config):
    import dataclasses
    with pytest.raises(exceptions.SSHAuthenticationError):
        worker.run(core.SSHHandler, dataclasses.replace(config, password="bad")).connect()


def test_files_and_progress(handler, ssh_server, tmp_path):
    data = os.urandom(300_000)
    (tmp_path / "a.bin").write_bytes(data)
    seen = []
    handler.push(str(tmp_path / "a.bin"), "/a.bin", callback=lambda *a: seen.append(a))
    assert (ssh_server.root / "a.bin").read_bytes() == data and seen
    handler.pull("/a.bin", str(tmp_path / "b.bin"))
    assert (tmp_path / "b.bin").read_bytes() == data


def test_a_function_gets_its_stand_ins_back_as_the_real_thing(worker, handler, ssh_server):
    (ssh_server.root / "x").write_text("hello")
    assert worker.run(_transfer.stat_or_none, handler.sftp(), "/x").st_size == 5
    assert worker.run(_transfer.stat_or_none, handler.sftp(), "/y") is None


def test_an_open_file_works_from_here(handler, ssh_server):
    with handler.sftp().open("/n.txt", "w") as fh:
        fh.write("one\ntwo\n")
    assert (ssh_server.root / "n.txt").read_text() == "one\ntwo\n"


def test_an_event_set_here_cancels_there(handler, ssh_server, tmp_path):
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    began = time.monotonic()
    result = handler.run("hang", cancel=cancel)
    assert result.cancelled and time.monotonic() - began < 5


def test_lines_come_while_the_command_runs(handler):
    assert list(handler.iter_lines("echo")) == ["ok"]


def test_many_calls_at_once(handler):
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(handler.run("echo").stdout)) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert answers == ["ok\n"] * 8


def test_a_crash_ends_waiting_calls_and_is_told(config):
    told = []
    w = Worker(on_end=told.append)
    h = w.run(core.SSHHandler, config)
    h.connect()
    caught = []

    def wait():
        try:
            h.run("hang")
        except WorkerGone as exc:
            caught.append(exc)
    waiting = threading.Thread(target=wait)
    waiting.start()
    time.sleep(0.3)
    w.process.kill()
    waiting.join(5)
    assert len(caught) == 1 and len(told) == 1
    with pytest.raises(WorkerGone):
        h.run("echo")


def test_one_crash_leaves_the_other_connection_alone(worker, handler, config):
    with Worker() as other:
        other.run(core.SSHHandler, config).connect()
        other.process.kill()
        assert handler.run("echo").stdout == "ok\n"


def _suspend(process):
    """The whole process stands still, as one that hangs in a library does."""
    if os.name == "nt":
        import ctypes
        ctypes.WinDLL("ntdll").NtSuspendProcess(int(process._handle))
    else:
        import signal
        os.kill(process.pid, signal.SIGSTOP)


def test_a_worker_that_hangs_with_a_full_pipe_is_ended():
    w = Worker()
    w._host.ping()
    _suspend(w.process)
    threading.Thread(target=_ignore, args=(w.run, host.kept_objects, b"x" * 10_000_000), daemon=True).start()
    time.sleep(0.3)
    began = time.monotonic()
    w.close(wait=0.5)
    assert w.process.returncode is not None and time.monotonic() - began < 5


def test_a_silent_worker_is_noticed_and_ended(monkeypatch):
    monkeypatch.setattr(client, "HUNG_AFTER", 4)
    monkeypatch.setattr(client, "_ASK_AFTER", 1)
    told = []
    healthy, hung = Worker(on_end=told.append), Worker(on_end=told.append)
    healthy._host.ping()
    hung._host.ping()
    _suspend(hung.process)
    deadline = time.monotonic() + 15
    while not told and time.monotonic() < deadline:
        time.sleep(0.1)
    time.sleep(1.5)
    assert len(told) == 1 and not hung.alive and healthy.alive
    healthy.close()


def _ignore(function, *args):
    try:
        function(*args)
    except Exception:
        pass


def test_the_end_of_the_window_is_the_end_of_the_worker():
    w = Worker()
    w._host.ping()
    w.process.stdin.close()
    assert w.process.wait(10) == 0


def test_close_twice_is_calm():
    w = Worker()
    w.close()
    w.close()


@pytest.fixture
def window():
    """The window's end of a wire whose other end a hostile worker holds: what it is sent, and what it answers."""
    sent = []
    peer = wire.Peer(lambda size: b"", lambda data: sent.append(bytes(data)), on_end=None)
    peer.sent = sent
    return peer


def _hostile(peer, *message):
    """A message as a worker could make it up: persistent ids and all."""
    class Pickler(pickle.Pickler):
        def persistent_id(self, obj):
            return obj.pid if isinstance(obj, _Made) else None
    fh = io.BytesIO()
    Pickler(fh, 4).dump(message)
    peer._take(fh.getvalue())
    deadline = time.monotonic() + 3
    while not peer.sent and time.monotonic() < deadline:
        time.sleep(0.01)
    return _answer(peer)


class _Made:
    def __init__(self, *pid):
        self.pid = pid


def _answer(peer):
    if not peer.sent:
        return None
    reader = wire.Peer(None, None)
    return wire._Unpickler(io.BytesIO(peer.sent.pop()[4:]), reader).load()


def test_a_worker_may_call_only_what_it_was_given(window):
    ran = []
    ref = window.keep(lambda *a: ran.append(a) or "fine")
    assert _hostile(window, "ask", 1, "call", ref, (None, (5,), {}))[2:] == (True, "fine") and ran == [(5,)]
    for what, rest in (("get", ("__globals__",)), ("set", ("x", 1)), ("del", ("x",)), ("next", ()), ("call", ("__call__", (), {})),
                       ("call", ("__getattribute__", ("__globals__",), {}))):
        good, value = _hostile(window, "ask", 2, what, ref, rest)[2:]
        assert not good and isinstance(value, PermissionError), what
    event = window.keep(threading.Event())
    assert not _hostile(window, "ask", 3, "call", event, (None, (), {}))[2]


@pytest.mark.parametrize("pid", [("function", "os", "system"), ("function", "nikshbridge.worker.host", "main"), ("event", 1, True), ("yours", 1, "__globals__")])
def test_a_worker_may_not_name_functions(window, pid):
    ref = window.keep(print)
    assert ref == 1
    assert _hostile(window, "ask", 1, "call", ref, (None, (_Made(*pid),), {})) is None


@pytest.mark.parametrize("module, name", [("os", "system"), ("builtins", "eval"), ("nikshbridge.worker.host", "main"), ("nikshbridge.worker.host", "_Host"),
                                          ("nikshbridge.__main__", "main"), ("subprocess", "Popen")])
def test_a_class_outside_the_table_is_not_even_imported(window, module, name):
    with pytest.raises(pickle.UnpicklingError):
        wire._Unpickler(io.BytesIO(b""), window).find_class(module, name)


# ---- errors ----
def _across(exc):
    peer = wire.Peer(None, None)
    fh = io.BytesIO()
    wire._Pickler(fh, peer, []).dump(exc)
    return wire._Unpickler(io.BytesIO(fh.getvalue()), peer).load()


def test_errors_arrive_with_their_class_text_and_details():
    import ftplib
    import json

    from nikshbridge.results import CommandResult
    own = exceptions.SSHCommandError("failed", CommandResult("x", 3, "", "", 0.1))
    back = _across(own)
    assert type(back) is exceptions.SSHCommandError and str(back) == str(own) and back.result.exit_code == 3
    back = _across(FileNotFoundError(2, "gone", "/x"))
    assert type(back) is FileNotFoundError and back.errno == 2 and back.filename == "/x"
    assert "530 no" in str(_across(ftplib.error_perm("530 no")))
    try:
        json.loads("{")
    except ValueError as exc:
        back = _across(exc)
        assert isinstance(back, ValueError) and str(back) == str(exc)


def test_every_error_class_in_the_table_is_there():
    import importlib
    for module, name in wire.ERRORS | {v for v in wire.VALUES if v[0].startswith("nikshbridge")}:
        assert hasattr(importlib.import_module(module), name), f"{module}.{name}"


def test_an_answer_that_is_too_big_fails_alone(worker, handler, monkeypatch):
    monkeypatch.setattr(wire, "LIMIT", 1_000_000)
    with pytest.raises(ValueError):
        worker.run(host.kept_objects, b"x" * 2_000_000)
    monkeypatch.undo()
    assert handler.run("echo").stdout == "ok\n"


# ---- what is kept, and for how long ----
def test_an_event_set_after_its_call_has_returned(handler):
    stop = threading.Event()
    lines = handler.iter_lines("hang", stop_event=stop)
    threading.Timer(0.5, stop.set).start()
    began = time.monotonic()
    assert list(lines) == [] and time.monotonic() - began < 5


def test_dropped_stand_ins_and_events_are_freed_without_another_call(worker, handler):
    for _ in range(30):
        handler.run("echo", cancel=threading.Event())
    deadline = time.monotonic() + 5
    while worker._peer._objects and time.monotonic() < deadline:
        time.sleep(0.1)
    assert worker._peer._objects == {}


def test_an_object_whose_end_asks_the_window_does_not_block_the_worker(worker):
    told = []
    half_read = worker.run(_lines, told.append)
    assert next(half_read) == 1
    del half_read
    deadline = time.monotonic() + 5
    while not told and time.monotonic() < deadline:
        time.sleep(0.1)
    assert told == ["the end"] and worker._host.ping()


def test_the_windows_thread_never_waits(worker, monkeypatch):
    monkeypatch.setattr(wire, "window_thread", threading.get_ident())
    with pytest.raises(RuntimeError, match="must not wait"):
        worker._host.ping()


def test_modules_in_the_current_folder_are_not_run(tmp_path, monkeypatch):
    (tmp_path / "queue.py").write_text("raise SystemExit('run from the current folder')")
    monkeypatch.chdir(tmp_path)
    with Worker() as w:
        assert w._host.ping()


def test_only_this_packages_functions_run_there(worker):
    with pytest.raises(TypeError):
        worker.run(time.sleep, 1)


def test_a_password_shows_nowhere(worker, config):
    import subprocess
    assert "good" not in " ".join(worker.process.args)
    assert "good" not in repr(worker.run(core.SSHHandler, config))
    assert subprocess is not None


def test_stand_ins_that_are_gone_free_the_object(worker, config):
    for _ in range(20):
        worker.run(core.SSHHandler, config)
    time.sleep(1.5)
    assert worker.run(host.kept_objects) < 10

"""Engines in a worker process: values, stand-ins, errors, callbacks, cancelling, a crash, a hang, the end."""

import io
import os
import pickle
import queue
import sys
import threading
import time

import pytest

from nikshbridge.ssh.engine import _transfer, core, exceptions
from nikshbridge.worker import Remote, Worker, WorkerGone, client, host, plain, wire
from nikshbridge.worker.host import _lines_for_tests as _lines


@pytest.fixture(autouse=True)
def _no_window_here(monkeypatch):
    """These tests call from their own thread; a window of an earlier test may have claimed it."""
    monkeypatch.setattr(wire, "window_thread", None)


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
        if sys.prefix != sys.base_prefix:
            pytest.skip("in a virtual environment python.exe only starts the worker: there is nothing to make hang")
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


def test_a_silent_worker_is_ended_also_while_something_waits_to_be_sent(monkeypatch):
    monkeypatch.setattr(client, "HUNG_AFTER", 4)
    w = Worker()
    w._host.ping()
    _suspend(w.process)
    threading.Thread(target=_ignore, args=(w.run, host.kept_objects, b"x" * 10_000_000), daemon=True).start()
    time.sleep(0.2)
    w._peer.dropped.append(12345)            # the thread that tells what was dropped waits behind it
    deadline = time.monotonic() + 15
    while w.alive and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not w.alive
    w.close()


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


class _Mark:
    """Bytes a hostile worker could put into a message itself."""

    def __init__(self, data):
        self.data = data


def _bytes_of(*message):
    writer = plain.Writer(lambda obj: (b"o", obj.ref) if isinstance(obj, _Own) else (b"r", 7), wire._pack_error)
    for part in message:
        if isinstance(part, _Mark):
            writer.out += part.data
        else:
            writer.write(part)
    return bytes(writer.out)


class _Own:
    def __init__(self, ref):
        self.ref = ref


def _hostile(peer, *message):
    """What the window answers to a message a worker has made up."""
    peer._take(_bytes_of(*message))
    deadline = time.monotonic() + 3
    while not peer.sent and time.monotonic() < deadline:
        time.sleep(0.01)
    if not peer.sent:
        return None
    reader = wire.Peer(None, None, serves=True)
    return wire._Unpickler(io.BytesIO(peer.sent.pop()[4:]), reader).load()


def test_a_worker_may_call_only_what_it_was_given(window):
    ran = []
    ref = window.keep(lambda *a: ran.append(a) or "fine")
    assert _hostile(window, "ask", 1, "call", ref, (None, (5,), {}))[2:] == (True, "fine") and ran == [(5,)]
    for what, rest in (("get", ("__globals__",)), ("set", ("x", 1)), ("del", ("x",)), ("next", ()), ("call", ("__call__", (), {})),
                       ("call", ("__getattribute__", ("__globals__",), {})), ("call", (None, [1], {})), ("call", (None, (), None))):
        good, value = _hostile(window, "ask", 2, what, ref, rest)[2:]
        assert not good and isinstance(value, PermissionError), what
    event = window.keep(threading.Event())
    assert not _hostile(window, "ask", 3, "call", event, (None, (), {}))[2]


def test_a_worker_gets_its_own_callback_back_and_nothing_else(window):
    got = []
    tell, secret = window.keep(got.append), window.keep(object())
    assert _hostile(window, "ask", 1, "call", tell, (None, (_Own(tell),), {}))[2] and got[0] == got.append
    for ref in (secret, 99):
        window._take(_bytes_of("ask", 2, "call", tell, (None, (_Own(ref),), {})))
    time.sleep(0.2)
    assert len(got) == 1


@pytest.mark.parametrize("data", [
    pickle.dumps(("answer", 1, True, "x")), b"", b"\xff" * 50, b"s\xff\xff\xff\xffabc", b"l\x7f\xff\xff\xffN", b"l\0\0\0\1" * 500 + b"N",
    b"c\xc8d\0\0\0\0", b"I\0\0\x10\0" + b"9" * 4096])
def test_nonsense_from_a_worker_is_an_error_of_that_call_at_most(window, data):
    waiting = window._waiting[1] = queue.SimpleQueue()
    window._take(data)
    window._take(_bytes_of("answer", 1, True, _Mark(data)) if data[:1] not in (b"", b"\x80") else _bytes_of("answer", 1, True, _Mark(b"?")))
    good, value = waiting.get(timeout=2)
    assert not good and isinstance(value, TypeError)


def test_an_object_has_only_the_fields_of_its_class(window):
    from nikshbridge.results import CommandResult
    index = list(plain.CLASSES).index(("nikshbridge.results", "CommandResult"))
    for fields in ({"ok": True}, {"__class__": int}, {"stdout": "x", "extra": 1}, [1]):
        waiting = window._waiting[1] = queue.SimpleQueue()
        window._take(_bytes_of("answer", 1, True, _Mark(b"c" + bytes([index])), fields))
        assert not waiting.get(timeout=2)[0], fields
    assert CommandResult("x", 0, "", "", 0.1).ok


def test_the_details_of_an_error_stay_its_own(window):
    waiting = window._waiting[1] = queue.SimpleQueue()
    details = {"__class__": "x", "reason": "because", "not a name": 1}
    window._take(_bytes_of("answer", 1, False, _Mark(b"X"), ([("builtins", "ValueError")], ("a",), details, "a")))
    good, value = waiting.get(timeout=2)
    assert not good and type(value) is ValueError and value.reason == "because" and "not a name" not in value.__dict__


def test_values_survive_the_way():
    from nikshbridge.results import CommandResult, OperationResult
    values = [None, True, False, 0, -5, 2 ** 80, 1.5, "ä\ud800", b"\0\xff", [1, (2, {"a": {3}})], {1: None}, CommandResult("c", 1, "o", "e", 0.5, "h", 2.0, True),
              OperationResult(True, "run", [1]), OperationResult(False, "run", None, None)]
    data = _bytes_of(values)
    assert plain.Reader(data, None, None, None).read() == values


# ---- errors ----
def _across(exc):
    """An error on its way from a worker to the window."""
    return plain.Reader(_bytes_of(exc), None, None, wire._unpack_error).read()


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
    with monkeypatch.context() as small:
        small.setattr(wire, "LIMIT", 1_000_000)
        with pytest.raises(ValueError):
            worker.run(host.kept_objects, b"x" * 2_000_000)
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


def test_a_threads_first_job_is_not_kept(worker, handler):
    """Several at once: each is the first job of a thread of its own, which then waits for the next one."""
    calls = [threading.Thread(target=handler.run, args=("echo",), kwargs={"cancel": threading.Event()}) for _ in range(6)]
    for call in calls:
        call.start()
    for call in calls:
        call.join()
    del call, calls
    deadline = time.monotonic() + 10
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


def test_the_windows_thread_gives_up_after_a_second_in_the_program(worker, monkeypatch):
    monkeypatch.setattr(wire, "window_thread", threading.get_ident())
    monkeypatch.setenv("NIKSHBRIDGE_TESTS", "")
    assert worker.run(host.kept_objects) >= 1
    _suspend(worker.process)
    for weight in (b"", b"x" * 10_000_000):     # (the second fills the pipe)
        began = time.monotonic()
        with pytest.raises(WorkerGone):
            worker.run(host.kept_objects, weight)
        assert time.monotonic() - began < 2.5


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

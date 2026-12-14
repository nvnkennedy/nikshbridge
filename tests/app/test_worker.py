"""Engines in a worker process: values, stand-ins, errors, callbacks, cancelling, a crash, a hang, the end."""

import os
import threading
import time

import pytest

from nikshbridge.ssh.engine import _transfer, core, exceptions
from nikshbridge.worker import Remote, Worker, WorkerGone
from nikshbridge.worker import host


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


def test_a_worker_that_hangs_is_ended():
    w = Worker()
    threading.Thread(target=_ignore, args=(w.run, time.sleep, 60), daemon=True).start()
    began = time.monotonic()
    w.close(wait=0.5)
    assert w.process.returncode is not None and time.monotonic() - began < 5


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


def test_a_worker_cannot_make_the_window_run_code(worker):
    """The window reads only values: a class that is neither an error, a result nor a configuration is refused."""
    import io
    import pickle

    from nikshbridge.worker.wire import _Unpickler

    class Evil:
        def __reduce__(self):
            return os.system, ("echo",)
    for bad in (Evil(), subprocess_call()):
        with pytest.raises(pickle.UnpicklingError):
            _Unpickler(io.BytesIO(pickle.dumps(bad)), worker._peer).load()


def subprocess_call():
    class Call:
        def __reduce__(self):
            return host.at_end, (print,)        # a function of this package
    return Call()


def test_a_password_shows_nowhere(worker, config):
    import subprocess
    assert "good" not in " ".join(worker.process.args)
    assert "good" not in repr(worker.run(core.SSHHandler, config))
    assert subprocess is not None


def test_stand_ins_that_are_gone_free_the_object(worker, config):
    for _ in range(20):
        worker.run(core.SSHHandler, config)
    worker._host.ping()
    worker._host.ping()
    assert worker.run(host.kept_objects) < 10

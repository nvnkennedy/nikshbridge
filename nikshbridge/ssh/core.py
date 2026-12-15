"""The window's side of SSH and serial: the engine's classes, each connection in a worker process of its own.

``SSHHandler`` and ``SerialHandler`` are used as the engine's (:mod:`nikshbridge.ssh.engine`): the same methods, the same results. What is
special here is what would be many small calls (reading a terminal, log lines), and what the window asks on its own thread, which never
waits for the worker. ``NIKSHBRIDGE_WORKERS=0`` gives the engine's classes themselves.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import weakref

from ..worker import Remote, Worker, WorkerGone, beside

IN_WORKERS = (os.environ.get("NIKSHBRIDGE_WORKERS") != "0"
              # another built program that shows the widget cannot be started as our worker: there the engines run in its process
              and not (getattr(sys, "frozen", False) and not getattr(sys, "_nikshbridge_program", False)))


def _own(obj, name, value):
    object.__setattr__(obj, name, value)


class _Session(Remote):
    """An engine object together with the worker it lives in: the worker ends with it."""

    __slots__ = ("_worker", "_far", "_safe", "_os", "_unlogged", "_config")

    def _start(self, opener, *args):
        worker = Worker()
        try:
            far = worker.run(opener, *args)
        except BaseException:
            worker.close(0)
            raise
        # this stands for what *far* stands for, and holds it: there is one stand-in to drop
        for name, value in (("_peer", far._peer), ("_ref", far._ref), ("_far", far), ("_worker", worker), ("_os", None), ("_unlogged", False)):
            _own(self, name, value)
        weakref.finalize(self, worker.let_go)

    def _ask(self, name, *args, **kwargs):
        try:
            return super().__getattr__(name)(*args, **kwargs)
        except WorkerGone as exc:
            safe = kwargs.get("safe")
            if not (self._safe if safe is None else safe):
                raise
            from ..results import OperationResult
            return OperationResult(False, name, None, exc)

    def _end(self, name, **kwargs):
        """Close the connection there, then the worker. A worker that does not answer is ended."""
        done = threading.Event()

        def ask():
            try:
                super(_Session, self).__getattr__(name)(**kwargs)
            except Exception:
                pass
            done.set()
        threading.Thread(target=ask, name="session-end", daemon=True).start()
        done.wait(5)
        self._worker.close()

    @property
    def worker(self):
        return self._worker


class _SSHHandler(_Session):
    __slots__ = ()

    def __init__(self, config, *, safe=False, quiet=False, log_callback=None):
        from . import far
        _own(self, "_safe", safe)
        _own(self, "_config", config)
        self._start(far.open_handler, config, {"safe": safe, "quiet": quiet, "log_callback": log_callback})

    @property
    def config(self):
        return self._config

    def connect(self, **kwargs):
        result = self._ask("connect", **kwargs)
        try:
            _own(self, "_os", super().__getattr__("known_os"))
        except WorkerGone:
            pass
        return result

    def detect_os(self):
        found = self._ask("detect_os")
        _own(self, "_os", found if isinstance(found, str) else "")        # (a worker that ended answers with its error)
        return self._os

    @property
    def known_os(self):
        """What :meth:`detect_os` found; never asks, the window's thread reads it."""
        return self._os

    def run(self, command, **kwargs):
        if self._unlogged:
            from . import far
            return beside(self, far.run_unlogged, self, command, kwargs)
        return self._ask("run", command, **kwargs)

    def __setattr__(self, name, value):
        if name != "_emit":
            super().__setattr__(name, value)
        else:
            _own(self, "_unlogged", True)

    def __delattr__(self, name):
        if name != "_emit":
            raise AttributeError(name)
        _own(self, "_unlogged", False)

    def open_shell(self, **kwargs):
        from ..results import OperationResult
        result = self._ask("open_shell", **kwargs)
        if isinstance(result, OperationResult):
            if not result.success:
                return result
            return OperationResult(True, result.action, Shell(result.value))
        return Shell(result)

    def serial_bridge(self, device, **kwargs):
        return Channel(self._ask("serial_bridge", device, **kwargs))

    def iter_lines(self, command, *, stop_event=None, _status=None, **kwargs):
        status = {} if _status is None else _status
        for lines in self._lines("exec", command, stop_event, status, kwargs):
            yield from lines

    def _login_exec(self, command, *, on_line, stop_event=None, status=None, **kwargs):
        from ..results import CommandResult
        status = {} if status is None else status
        for lines in self._lines("login", command, stop_event, status, kwargs):
            for line in lines:
                on_line(line)
        return CommandResult(command, status.get("exit_code"), "", "", 0.0)

    def _lines(self, way, command, stop_event, status, options):
        from . import far
        run = beside(self, far.LineRun, self, way, command, options, status)
        over = False
        try:
            while not over:
                lines, dropped, over, last, error = run.take(bool(stop_event is not None and stop_event.is_set()), status.get("pid"))
                if dropped:
                    yield [f"[{dropped} lines skipped: they came faster than they could be shown]"]
                if lines:
                    yield lines
            status.update(last)
            if error is not None:
                raise error
        finally:
            if not over:                        # nobody reads on: the command ends there too
                try:
                    run.take(True)
                except WorkerGone:
                    pass

    def disconnect(self, sticky=False):
        if sticky:
            self._end("disconnect", sticky=True)
        else:
            self._ask("disconnect")


class _SerialHandler(_Session):
    __slots__ = ()

    def __init__(self, *args, safe=False, **options):
        from . import far
        _own(self, "_safe", safe)
        self._start(far.open_serial, args, dict(options, safe=safe))

    def open(self, **kwargs):
        return self._ask("open", **kwargs)

    def close(self):
        self._end("close")


class Shell:
    """An open remote shell: its channel, and its size."""

    def __init__(self, far_shell):
        self._far = far_shell
        self.channel = Channel(far_shell.channel)

    def resize(self, width, height):
        self._far.resize(width, height)

    def __getattr__(self, name):
        return getattr(self._far, name)


class Channel:
    """A channel as the reader and the writer of a terminal use it: one call for each, and no question that waits."""

    def __init__(self, far_channel):
        self._far = far_channel
        self._wait = 0.1
        self.closed = False
        self.ended = None                   # how the shell ended (see far.how_it_ended), once the last output was read

    def settimeout(self, seconds):
        self._wait = seconds

    def recv_ready(self):
        return False                        # recv says "closed" only once everything was read

    def recv(self, size):
        from . import far
        if self.closed:
            return b""
        try:
            data, self.closed = beside(self._far, far.receive, self._far, size, self._wait)
        except WorkerGone:
            self.closed = True
            return b""
        if self.closed:
            self.ended = self.how_it_ended()
        if not data and not self.closed:
            raise socket.timeout()
        return data

    def send(self, data):
        from . import far
        return beside(self._far, far.send, self._far, bytes(data))

    def how_it_ended(self):
        """The exit status if the shell ended by itself (-1: none came), None if the link or the worker is gone."""
        from . import far
        try:
            return beside(self._far, far.how_it_ended, self._far)
        except Exception:
            return None

    def resize_pty(self, **size):
        self._far.resize_pty(**size)

    def shutdown_write(self):
        self._far.shutdown_write()

    def close(self):
        self.closed = True
        self._far.close()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(self._far, name)


if IN_WORKERS:
    SSHHandler, SerialHandler = _SSHHandler, _SerialHandler
else:
    from .engine.core import SSHHandler                         # noqa: F401
    from .engine.serial_handler import SerialHandler            # noqa: F401

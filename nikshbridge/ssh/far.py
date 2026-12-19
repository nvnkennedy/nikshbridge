"""The worker's side of an SSH or serial session: what is done beside the connection in one call from the window.

No Qt in here. Each function gets the engine's own objects; called through :func:`nikshbridge.worker.beside` it runs in the process they
live in.
"""

from __future__ import annotations

import collections
import socket
import threading
import time

from ..worker import host

_SFTP_TIMEOUT = 30.0
_STAT_WINDOW = 64
_MAX_OUTPUT = 2 * 1024 * 1024


class Cancelled(Exception):
    """Ends a transfer from its progress callback. Not an OSError on purpose: that is what a failure looks like."""


def open_handler(config, options):
    from .engine.core import SSHHandler
    handler = SSHHandler(config, **options)
    host.at_end(lambda: handler.disconnect(sticky=True))
    return handler


def open_serial(args, options):
    from .engine.serial_handler import SerialHandler
    handler = SerialHandler(*args, **options)
    host.at_end(handler.close)
    return handler


# ---- the terminal ----
def receive(chan, size, wait):
    """(data, the channel has ended): waits up to *wait* seconds for the first byte; data b"" = nothing came."""
    chan.settimeout(wait)
    try:
        data = chan.recv(size)
    except socket.timeout:
        return b"", chan.closed and not chan.recv_ready()
    except Exception:
        return b"", True
    return data, not data


def send(chan, data):
    """How many bytes were taken; 0 = the connection's window is full for now."""
    if chan.closed:
        raise OSError("the connection is closed")
    chan.settimeout(0.1)
    try:
        return chan.send(data)
    except socket.timeout:
        return 0


def how_it_ended(chan):
    """The exit status of a shell that ended by itself (-1: none came), or None where the link is gone."""
    transport = chan.get_transport()
    if transport is None or not transport.is_active():
        return None
    return chan.exit_status if chan.exit_status_ready() else -1


# ---- the log pages ----
class LineRun:
    """A command whose lines are fetched in batches. The window says with each :meth:`take` whether to stop, and the process number it has
    read from the first line (the engine ends the command by it)."""

    _MOST, _WAIT, _KEEP = 5000, 0.2, 200_000

    def __init__(self, handler, way, command, options, status):
        self._lines: collections.deque = collections.deque()
        self._more = threading.Condition()
        self._stop = threading.Event()
        self.status = dict(status)
        self._over, self._error, self._dropped = False, None, 0
        threading.Thread(target=self._run, args=(handler, way, command, options), name="lines", daemon=True).start()

    def _put(self, line):
        with self._more:
            if len(self._lines) >= self._KEEP:
                self._lines.popleft()
                self._dropped += 1
            self._lines.append(line)
            self._more.notify()

    def _run(self, handler, way, command, options):
        try:
            if way == "login":
                result = handler._login_exec(command, stop_event=self._stop, on_line=self._put, status=self.status, **options)
                self.status["exit_code"] = result.exit_code
            else:
                for line in handler.iter_lines(command, stop_event=self._stop, _status=self.status, **options):
                    self._put(line)
        except Exception as exc:
            self._error = exc
        with self._more:
            self._over = True
            self._more.notify()

    def take(self, stop=False, pid=None):
        """(lines, how many were dropped, over, status, error)"""
        if pid is not None:
            self.status["pid"] = pid
        if stop:
            self._stop.set()
        with self._more:
            if not self._lines and not self._over:
                self._more.wait(self._WAIT)
        if len(self._lines) < 50 and not self._over:
            time.sleep(0.01)                # a few more come with it
        with self._more:
            lines = [self._lines.popleft() for _ in range(min(self._MOST, len(self._lines)))]
            dropped, self._dropped = self._dropped, 0
            over = self._over and not self._lines
        return lines, dropped, over, dict(self.status) if over else None, self._error if over else None


# ---- files ----
def open_sftp(handler):
    """An SFTP client whose requests give up after a while of silence (Paramiko's own waits for an hour)."""
    import paramiko
    client = handler.client
    transport = client.get_transport() if client is not None else None
    if transport is None or not transport.is_active():
        raise OSError("the SSH connection is closed")
    try:
        chan = transport.open_session(timeout=_SFTP_TIMEOUT)
    except paramiko.ChannelException as exc:
        raise OSError(f"the server refused another channel on this connection ({exc}) — it may allow only a few at a time: close a file "
                      f"browser tab or another session to this host") from None
    try:
        chan.settimeout(_SFTP_TIMEOUT)
        chan.invoke_subsystem("sftp")
        return paramiko.SFTPClient(chan)
    except BaseException:
        chan.close()
        raise


def is_open(sftp):
    chan = sftp.get_channel()
    return chan is not None and not chan.closed


class _Replies:
    """Collects the replies to requests sent together, as Paramiko's own read-ahead does."""

    def __init__(self):
        self.got = {}

    def _async_response(self, t, msg, num):
        self.got[num] = (t, msg)


def _stat_together(sftp, paths):
    import paramiko
    from paramiko.sftp import CMD_ATTRS, CMD_STAT
    replies, results, pending, sent = _Replies(), [None] * len(paths), {}, 0
    while sent < len(paths) or pending:
        while sent < len(paths) and len(pending) < _STAT_WINDOW:
            pending[sftp._async_request(replies, CMD_STAT, paths[sent])] = sent
            sent += 1
        sftp._read_response()
        for num in [n for n in pending if n in replies.got]:
            t, msg = replies.got.pop(num)
            index = pending.pop(num)
            if t == CMD_ATTRS:              # else a status: the link leads nowhere
                results[index] = paramiko.SFTPAttributes._from_msg(msg)
    return results


def stat_many(sftp, paths):
    """``stat()`` of every path, None where it failed; about one round trip for a whole folder."""
    if not paths:
        return []
    if hasattr(sftp, "_async_request") and hasattr(sftp, "_read_response"):
        try:
            return _stat_together(sftp, paths)
        except (AttributeError, TypeError, ImportError):
            pass                            # not the Paramiko this was written for
    results = []
    for path in paths:
        try:
            results.append(sftp.stat(path))
        except socket.timeout:
            raise
        except OSError:
            results.append(None)
    return results


# ---- Tab completion ----
def ask_quietly(handler, command, timeout):
    """*command*'s output over a channel of its own on the open connection (never a new login), None if it took too long."""
    client = getattr(handler, "_client", None)
    transport = client.get_transport() if client is not None else None
    if transport is None or not transport.is_active():
        return None
    deadline = time.monotonic() + timeout
    chan = transport.open_session(timeout=timeout)
    try:
        request = getattr(type(handler), "_request", None)
        try:
            if request is not None:
                request(chan, timeout, chan.exec_command, command)
            else:
                chan.exec_command(command)
        except Exception:
            if not chan.recv_ready():       # its answer and end may have overtaken the reply to the request
                raise
        chan.settimeout(0.2)
        out = bytearray()
        while len(out) < _MAX_OUTPUT:
            if time.monotonic() > deadline:
                return None
            try:
                piece = chan.recv(65536)
            except socket.timeout:
                continue
            if not piece:
                break
            out += piece
        return out.decode("utf-8", "replace")
    finally:
        chan.close()


def run_unlogged(handler, command, options):
    """``handler.run`` without lines in the log: a look the program takes for itself."""
    handler._emit = lambda level, text: None
    try:
        return handler.run(command, **options)
    finally:
        handler.__dict__.pop("_emit", None)


def link_alive(handler, timeout=None) -> bool:
    """Whether *handler*'s connection answers (a session channel opened and closed, see SSHHandler._link_alive), in the process
    it lives in. A dead one is closed here, so its shell's reader ends and the session reconnects as after any drop. *timeout*:
    None = the engine's own (its keepalive's)."""
    client = getattr(handler, "_client", None)
    transport = client.get_transport() if client is not None else None
    if transport is None:
        return True
    wait = handler._liveness_timeout() if timeout is None else timeout
    alive = type(handler)._link_alive(transport, wait)
    if not alive:
        try:
            transport.close()
        except Exception:
            pass
    return alive

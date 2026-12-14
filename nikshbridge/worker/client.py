"""The window's side of a worker process."""

from __future__ import annotations

import os
import subprocess
import sys
import threading

from .wire import Peer, Remote, WorkerGone

FLAG = "--nikshbridge-worker"


def command() -> list:
    """How a worker is started: the built program starts itself, an installed package its Python."""
    if getattr(sys, "frozen", False):
        return [sys.executable, FLAG]
    return [sys.executable, "-m", "nikshbridge.worker"]


class Worker:
    """One worker process.

    ``worker.run(function, *args)`` runs a function of this package there. What it returns is a value, or a
    :class:`Remote` where the value has to stay (a connection, an open shell). *on_end(reason)* is called once, on the
    thread that reads the worker's answers, when the process is gone for another reason than :meth:`close`.
    """

    def __init__(self, on_end=None):
        self._told = on_end
        self._closing = False
        env = dict(os.environ)
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env["PYTHONPATH"] = os.pathsep.join(p for p in (root, env.get("PYTHONPATH")) if p)
        env["PYTHONUNBUFFERED"] = "1"
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.process = subprocess.Popen(command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env=env, creationflags=flags, bufsize=0)
        self._peer = Peer(self.process.stdout.read, self._put, on_end=self._ended)
        self._host = Remote(self._peer, 0)
        threading.Thread(target=self._peer.serve, name="worker-answers", daemon=True).start()

    def _put(self, data) -> None:
        out = self.process.stdin
        view = memoryview(data)
        while view:
            view = view[out.write(view):]

    def run(self, function, *args, **kwargs):
        return self._host.run(function, *args, **kwargs)

    @property
    def alive(self) -> bool:
        return self.process.poll() is None

    def _ended(self, why) -> None:
        if self._told is not None and not self._closing:
            self._told(why)

    def close(self, wait: float = 3.0) -> None:
        """End the process: it closes its connections itself; one that does not within *wait* seconds is ended."""
        self._closing = True
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(wait)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(5)
        self._peer.end("closed")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


__all__ = ["FLAG", "Worker", "WorkerGone", "command"]

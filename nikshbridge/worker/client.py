"""The window's side of a worker process."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

from .wire import Peer, Remote

FLAG = "--nikshbridge-worker"
#: checks without any message before a worker counts as hung (two checks a second; time the PC sleeps does not count)
HUNG_AFTER = 60
_ASK_AFTER = 10

# the folder the program runs in must not be searched for modules, so not "-m"
_START = ("import sys; sys.path[:] = [p for p in sys.path if p]; root = {root!r}; root in sys.path or sys.path.insert(0, root); "
          "from nikshbridge.worker.host import main; main()")


def command() -> list:
    """How a worker is started: the built program starts itself, an installed package its Python."""
    if getattr(sys, "frozen", False):
        if not getattr(sys, "_nikshbridge_program", False):
            raise RuntimeError("NikShBridge runs in a process of its own inside another built program (see nikshbridge.embed_client)")
        return [sys.executable, FLAG]
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return [sys.executable, "-c", _START.format(root=root)]


class Worker:
    """One worker process.

    ``worker.run(function, *args)`` runs a function of this package there. What it returns is a value, or a
    :class:`Remote` where the value has to stay (a connection, an open shell). *on_end(reason)* is called once, on a
    thread of the worker's, when the process is gone for another reason than :meth:`close`.
    """

    def __init__(self, on_end=None):
        self._told = on_end
        self._closing = False
        self._quiet = self._seen = 0
        how = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        self.process = subprocess.Popen(command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        bufsize=0, **how)
        self._peer = Peer(self.process.stdout.read, self._put, on_end=self._ended)
        self._host = Remote(self._peer, 0)
        for name, target in (("answers", self._peer.serve), ("care", self._peer.look_after), ("watch", self._watch)):
            threading.Thread(target=target, name=f"worker-{name}", daemon=True).start()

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

    def _watch(self) -> None:
        """Until the end. This thread never writes to the pipe: it has to notice a worker that does not read it any more."""
        while self._peer._gone is None and not self._closing:
            time.sleep(0.5)
            self._check()

    def _check(self) -> None:
        """Two times a second: a worker that has not said a word for long is asked, and ended if it stays silent."""
        if self._peer.answered != self._seen:
            self._seen, self._quiet = self._peer.answered, 0
            return
        self._quiet += 1
        if self._quiet % _ASK_AFTER == 0:
            threading.Thread(target=self._ping, name="worker-ping", daemon=True).start()    # its pipe may be full
        if self._quiet >= HUNG_AFTER:
            self.process.kill()

    def _ping(self) -> None:
        try:
            self._peer.send("ping")
        except Exception:
            pass

    def _ended(self, why) -> None:
        if self._told is not None and not self._closing:
            self._told(why)

    def let_go(self) -> None:
        """End the process without waiting: for one whose session was dropped instead of closed."""
        threading.Thread(target=self.close, name="worker-close", daemon=True).start()

    def close(self, wait: float = 3.0) -> None:
        """End the process: it closes its connections itself; one that does not within *wait* seconds is ended."""
        self._closing = True

        def hang_up():                          # (this waits for a write that is stuck in a full pipe)
            try:
                self.process.stdin.close()
            except OSError:
                pass
        threading.Thread(target=hang_up, name="worker-hang-up", daemon=True).start()
        try:
            self.process.wait(wait)
        except subprocess.TimeoutExpired:
            self.process.kill()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:   # held by a driver: it goes when that lets it
                pass
        finally:
            self._peer.end("closed")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


__all__ = ["FLAG", "Worker", "command"]

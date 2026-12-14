"""The worker process itself: reads what is asked, runs it, answers. It ends when the window's end of the pipe closes."""

from __future__ import annotations

import os
import sys
import threading

from .wire import Peer

#: seconds the engines get to close their connections once the window is gone
LAST_WORDS = 2.0


class _Host:
    def __init__(self):
        self._at_end = []

    def run(self, function, *args, **kwargs):
        return function(*args, **kwargs)

    def ping(self):
        return os.getpid()


_host = _Host()


def at_end(function) -> None:
    """Call *function* when the window is gone (an engine closing its connection)."""
    _host._at_end.append(function)


def _leave(code: int = 0) -> None:
    if os.name == "nt":                     # no clean-up of loaded libraries: it can crash, and nothing is left to save
        import ctypes
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k.TerminateProcess(k.GetCurrentProcess(), code)
    os._exit(code)


def main() -> None:
    source, sink = os.dup(0), os.dup(1)
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(source, os.O_BINARY)
        msvcrt.setmode(sink, os.O_BINARY)
    # the pipe belongs to the messages alone: what a library prints goes nowhere, and nothing reads from the window's pipe
    nowhere = os.open(os.devnull, os.O_RDWR)
    os.dup2(nowhere, 0)
    os.dup2(nowhere, 1)
    sys.stdin = open(os.devnull, encoding="utf-8")
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")

    def put(data):
        view = memoryview(data)
        while view:
            view = view[os.write(sink, view[:1 << 20]):]

    def ended(_why):
        timer = threading.Timer(LAST_WORDS, _leave)
        timer.daemon = True
        timer.start()
        for function in list(_host._at_end):
            try:
                function()
            except Exception:
                pass
        _leave()

    peer = Peer(lambda size: os.read(source, min(size, 1 << 20)), put, trusts=True, on_end=ended)
    _host.peer = peer
    peer._objects[0] = [_host, 1 << 30]
    peer._refs[id(_host)] = 0
    peer.serve()


def kept_objects() -> int:
    """How many objects the window still holds here (a leak would show as a growing number)."""
    return len(_host.peer._objects)

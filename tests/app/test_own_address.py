"""This PC's own addresses, asked whether the adb server is shared: a look-up of the PC's own name that never comes back (GitHub's Mac,
19.12.: socket.getaddrinfo(gethostname()) hung, the worker never ended, and every window's end waited for it) holds nothing up."""
import threading
import time

from nikshbridge.adb import devices


def _hanging_lookup(monkeypatch):
    """The name look-up hangs until the test ends; how often it was asked."""
    release, asked = threading.Event(), []

    def getaddrinfo(*args, **kwargs):
        asked.append(args)
        release.wait(30)
        raise OSError("no answer")

    import socket

    from nikshbridge.adb import scrcpy
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    # (a look-up of its own each: the one of the test before may still be on its way out)
    monkeypatch.setattr(scrcpy, "_OWN_NAME", {"lookup": None, "since": 0.0, "ips": frozenset()})
    return release, asked


def test_a_lookup_of_the_own_name_that_hangs_holds_nothing_up(monkeypatch):
    release, asked = _hanging_lookup(monkeypatch)
    try:
        done = []
        worker = threading.Thread(target=lambda: done.append(devices._lan_addresses()), daemon=True)
        began = time.monotonic()
        worker.start()
        worker.join(5)
        assert not worker.is_alive(), "it waited for the name look-up"
        assert time.monotonic() - began < 3 and asked
        assert all(not ip.startswith("127.") for ip in done[0])
    finally:
        release.set()


def test_a_lookup_that_still_hangs_is_not_asked_again(monkeypatch):
    release, asked = _hanging_lookup(monkeypatch)
    try:
        for _ in range(3):
            worker = threading.Thread(target=devices._lan_addresses, daemon=True)
            worker.start()
            worker.join(5)
            assert not worker.is_alive()
        assert len(asked) == 1           # (a PC asking every few seconds would gather a hung thread each time)
    finally:
        release.set()

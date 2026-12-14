"""A thread of Qt that is dropped while it runs ends the whole program."""

import threading
import time


def test_the_servers_starter_is_kept_until_it_has_ended(gui, monkeypatch):
    """Its result arrives while its run() is still returning: dropped there, "QThread: Destroyed while thread is still running"."""
    from nikshbridge.adb.gui import devices, qtutil
    still_returning, go_on = threading.Event(), threading.Event()

    class Slow(qtutil.FunctionThread):
        def run(self):
            super().run()                       # (the result is on its way to the window now)
            still_returning.set()
            go_on.wait(10)
    monkeypatch.setattr(devices, "FunctionThread", Slow)
    monkeypatch.setattr(devices, "_start_server", lambda fetch: (True, ""))
    monkeypatch.setattr(devices._Tracker, "run", lambda self: time.sleep(0.05))
    watch, said = devices.DeviceWatch(fetch=False), []
    watch.server.connect(lambda state, _text: said.append(state))
    watch.start()
    assert gui(lambda: "ready" in said) and still_returning.is_set()
    kept = [t for t in qtutil._parked if isinstance(t, Slow)]
    assert len(kept) == 1 and kept[0].isRunning()
    go_on.set()
    assert gui(lambda: not [t for t in qtutil._parked if isinstance(t, Slow)])
    watch.stop()

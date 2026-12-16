"""NikShBridgeHost deleted by the host while NikShBridge starts in it, with the worker
threads telling it things: the host's program goes on."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

pytest.importorskip("PySide6")

PROGRAM = textwrap.dedent("""
    import sys, threading, time
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    from shellcentral import embed_qt
    from shellcentral.embed_client import NikShBridgeError

    class Process:                           # a start that has a lot to say
        @staticmethod
        def launch(parent, on_event=None, **options):
            ends = time.monotonic() + 0.03
            others = [threading.Thread(target=lambda: [on_event({"event": "log"})
                                                       for _ in range(200)])
                      for _ in range(3)]
            for other in others:
                other.start()
            while time.monotonic() < ends:
                on_event({"event": "log"})
            for other in others:
                other.join()
            raise NikShBridgeError("no start")

    embed_qt.NikShBridgeProcess = Process
    sys.setswitchinterval(1e-5)              # (the threads take turns all the time)
    app = QApplication([])
    heard = []
    stay = embed_qt.NikShBridgeHost(autostart=False)
    stay.event_received.connect(heard.append)
    stay.failed.connect(heard.append)
    stay.start()
    for number in range(int(sys.argv[1])):
        view = embed_qt.NikShBridgeHost(autostart=False)
        view.start()
        until = time.monotonic() + (number % 10) / 1000
        while time.monotonic() < until:
            app.processEvents()
        view.deleteLater()
        del view
        app.sendPostedEvents(None, QEvent.DeferredDelete)
    until = time.monotonic() + 10
    while time.monotonic() < until and (stay.is_running or any(
            t.name == "shellcentral-host-start" for t in threading.enumerate())):
        app.processEvents()
    assert heard[-1] == "no start", heard[-3:]         # (one that stays hears all)
    print("went on")
""")


def test_the_host_goes_on(tmp_path):
    script = tmp_path / "host.py"
    script.write_text(PROGRAM, encoding="utf-8")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=os.pathsep.join(
        [here, os.environ.get("PYTHONPATH", "")]), PYTHONFAULTHANDLER="1")
    done = subprocess.run([sys.executable, str(script), "300"], env=env, timeout=120,
                          capture_output=True, text=True)
    assert done.returncode == 0 and "went on" in done.stdout, (
        done.returncode, done.stdout[-300:], done.stderr[-1500:])


def test_nothing_is_told_after_close(qapp):
    from shellcentral import embed_qt
    heard = []
    teller = embed_qt._Teller(heard.append)
    teller.tell(1)
    qapp.processEvents()
    teller.close()
    teller.close()
    teller.tell(2)
    qapp.processEvents()
    assert heard == [1]

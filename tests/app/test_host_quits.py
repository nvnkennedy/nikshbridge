"""A host program that ends while NikShBridge runs in it and still talks: it quits, it stops NikShBridge and ends at once (as a
host does before it updates its tools), or it deletes the widget. NikShBridge's event thread and its callback thread must let the
host's process end cleanly: exit code 0, no "QThread: Destroyed while thread is still running", no crash."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

pytest.importorskip("PySide6")

PROGRAM = textwrap.dedent("""
    import sys, time
    from PySide6.QtWidgets import QApplication
    from nikshbridge import embed_qt
    from nikshbridge.embed_client import NikShBridgeProcess
    # (offscreen no native window can be given to the process: it gets one of its own; the commands and the end are the same)
    real = NikShBridgeProcess.launch
    NikShBridgeProcess.launch = classmethod(lambda cls, parent=None, *, hosting=None, **kw: real(None, **kw))
    how = sys.argv[1]
    app = QApplication([])
    view = embed_qt.NikShBridgeHost(autostart=False)
    heard, why = [], []
    view.event_received.connect(heard.append)
    view.failed.connect(why.append)
    view.resize(900, 600)
    view.show()
    view.start()
    until = time.monotonic() + 90
    while time.monotonic() < until and (view.client is None or not view.is_running) and not why:
        app.processEvents()
        time.sleep(0.01)
    assert view.client is not None and not why, f"no start: {why}"
    client = view.client
    for _ in range(50):                      # it answers and tells while the host goes
        client.call_async("sessions", lambda *_a: None)
        client.call_async("ui", lambda *_a: None)
    if how == "stop_then_quit":              # (as a host before it updates its tools: stop it, then end at once)
        view.stop()
    elif how == "delete_then_quit":
        from PySide6.QtCore import QEvent
        view.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)   # (deleteLater acts only in a running loop)
    app.processEvents()
    app.quit()
    print("ending", flush=True)
""")


@pytest.mark.parametrize("how", ["quit", "stop_then_quit", "delete_then_quit"])
def test_the_host_ends_cleanly_while_nikshbridge_talks(tmp_path, how):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", NIKSHBRIDGE_HOME=str(tmp_path / "home"),
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    script = tmp_path / "host.py"
    script.write_text(PROGRAM, encoding="utf-8")
    for _ in range(3):
        done = subprocess.run([sys.executable, str(script), how], capture_output=True, text=True, env=env, timeout=180)
        said = done.stdout + done.stderr
        assert done.returncode == 0 and "ending" in done.stdout, f"exit {done.returncode}: {said[-1500:]}"
        assert "Destroyed while thread" not in said, said[-1500:]

"""How the processes NikShBridge owns end: the desktop app and the process a
host program starts (``--control``). Each test runs the real program in a
child process with a profile of its own (see :func:`child_env`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def child_env(tmp_path, settings=None):
    """The environment of a real NikShBridge started by a test: a profile of its
    own (its settings, sessions, temporary files), and settings that neither
    write the Desktop and Start-menu shortcuts nor open the website. Windows
    finds the Desktop and Start menu through the registry, not USERPROFILE: a
    child with the first-run settings on rewrote the developer's own shortcuts."""
    home = tmp_path / "home"
    state = home / ".shellcentral"
    for folder in (state, home / "AppData" / "Roaming", home / "AppData" / "Local",
                   tmp_path / "temp"):
        folder.mkdir(parents=True, exist_ok=True)
    values = {"make_shortcut_first_run": False, "open_docs_first_run": False}
    values.update(settings or {})
    (state / "settings.json").write_text(json.dumps(values), encoding="utf-8")
    env = dict(os.environ)
    env.update(HOME=str(home), USERPROFILE=str(home), SHELLCENTRAL_HOME=str(state),
               APPDATA=str(home / "AppData" / "Roaming"),
               LOCALAPPDATA=str(home / "AppData" / "Local"),
               TEMP=str(tmp_path / "temp"), TMP=str(tmp_path / "temp"),
               QT_QPA_PLATFORM="offscreen",
               PYTHONPATH=ROOT + os.pathsep + env.get("PYTHONPATH", ""))
    env.pop("SHELLCENTRAL_OPENED_DIR", None)
    from pc_adb import no_adb_of_this_pc
    return no_adb_of_this_pc(env, tmp_path)


def test_the_real_program_takes_no_adb_of_this_pc(tmp_path, monkeypatch):
    """The program these tests start has an ADB part: it runs no adb of this PC (pc_adb.py)."""
    from pc_adb import adb_of_this_pc, adb_taken
    adb_of_this_pc(tmp_path / "pc", monkeypatch)
    assert adb_taken(child_env(tmp_path)) == [None, "5999"]


# A worker that outlives its window, as a closed tab's connect to a machine that
# does not answer: parked (qtutil.park_thread), still running for minutes.
_PARK_A_WORKER = """
import time
from shellcentral.gui import qtutil
worker = qtutil.FunctionThread(lambda: time.sleep(120))
worker.start()
qtutil.park_thread(worker)
"""


def test_the_app_closed_while_a_worker_still_runs_exits_with_0(tmp_path):
    """The window closed while a worker thread still ran: Python's teardown
    destroyed the running QThread and Qt aborted the process (0xC0000409 on
    Windows, SIGABRT elsewhere) instead of ending it with 0."""
    pytest.importorskip("PySide6")
    code = textwrap.dedent("""
        import sys
        from PySide6.QtCore import QTimer
        from shellcentral.gui import app

        def close():
        %s
            print("closing", flush=True)
            app._window.close()

        hook = app._install_excepthook

        def hooked():
            hook()
            QTimer.singleShot(200, close)

        app._install_excepthook = hooked
        sys.exit(app.main([]))
        """) % textwrap.indent(_PARK_A_WORKER.strip(), "    ")
    child = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT,
                             env=child_env(tmp_path), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "closing", child.stderr.read()
        closed = time.monotonic()
        returncode = child.wait(timeout=60)
    finally:
        if child.poll() is None:
            child.kill()
    took = time.monotonic() - closed
    assert returncode == 0, child.stderr.read()
    assert took < 15                     # the worker is not waited for: 3 s at most


def test_the_hosted_process_ended_while_a_worker_still_runs_exits_with_0(tmp_path):
    """The same for the process a host program starts: the host reads its exit
    code, and got the abort's."""
    pytest.importorskip("PySide6")
    from shellcentral.embed_client import NikShBridgeProcess
    code = textwrap.dedent("""
        import sys
        from shellcentral.gui import app, control
        built = control.build_hosted

        def build(args, qt_app, out=None):
        %s
            return built(args, qt_app, out)

        control.build_hosted = build
        sys.exit(app.main(sys.argv[1:]))
        """) % textwrap.indent(_PARK_A_WORKER.strip(), "    ")
    gui = NikShBridgeProcess.launch(command=[sys.executable, "-c", code],
                                   env=child_env(tmp_path), cwd=ROOT)
    started = time.monotonic()
    returncode = gui.close(wait=0)
    assert returncode == 0, gui.stderr_tail()
    assert time.monotonic() - started < 15


def test_a_host_that_quits_while_a_connect_is_still_trying_ends_normally(tmp_path):
    """A program with NikShBridge in its own window (NikShBridgeWidget) quit
    while an SSH tab was still connecting to a machine that did not answer:
    the connect went on, and Qt aborted the host's process at its end."""
    pytest.importorskip("PySide6")
    code = textwrap.dedent("""
        import socket, sys, threading
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QMainWindow
        silent = socket.socket()             # accepts, never says a word
        silent.bind(("127.0.0.1", 0))
        silent.listen(5)
        held = []
        threading.Thread(target=lambda: [held.append(silent.accept()) for _ in range(5)],
                         daemon=True).start()
        app = QApplication([])
        from shellcentral.gui.embed import NikShBridgeWidget
        window = QMainWindow()
        widget = NikShBridgeWidget()
        window.setCentralWidget(widget)
        window.show()
        widget.connect_ssh("127.0.0.1", port=silent.getsockname()[1], username="u",
                           password="p")
        QTimer.singleShot(500, app.quit)
        app.exec()
        print("quit", flush=True)
        """)
    started = time.monotonic()
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=child_env(tmp_path),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-3000:]
    assert out.stdout.strip() == "quit"
    assert time.monotonic() - started < 30


def test_the_app_with_nothing_still_running_ends_the_ordinary_way(tmp_path):
    """No worker left: main() returns its code to the caller and Python ends as
    usual, Qt's own clean-up included (it keeps text copied in NikShBridge on
    the clipboard after it ends: Windows' OleFlushClipboard)."""
    pytest.importorskip("PySide6")
    code = textwrap.dedent("""
        import sys
        from PySide6.QtCore import QTimer
        from shellcentral.gui import app
        hook = app._install_excepthook

        def hooked():
            hook()
            QTimer.singleShot(200, lambda: app._window.close())

        app._install_excepthook = hooked
        code = app.main([])
        print("main returned", code, flush=True)
        sys.exit(code)
        """)
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=child_env(tmp_path),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-3000:]
    assert out.stdout.strip() == "main returned 0"


def test_a_window_deleted_at_once_does_not_report_on_its_deleted_self(tmp_path):
    """A window made while settings.json could not be read, and deleted before
    the event loop ran (a host that drops the widget at once): its start-up
    report still ran, on the deleted window (heap corruption, 0xC0000374)."""
    pytest.importorskip("PySide6")
    code = textwrap.dedent("""
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        app = QApplication([])
        from shellcentral.gui import settings
        from shellcentral.gui.embed import NikShBridgeWidget
        settings.save_problem = "settings.json could not be read (locked)"
        widget = NikShBridgeWidget()
        widget.shutdown()
        widget.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        for _ in range(5):
            app.processEvents()
        print("ok", flush=True)
        """)
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=child_env(tmp_path),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and out.stdout.strip() == "ok", (out.returncode,
                                                                out.stderr[-2000:])


@pytest.mark.skipif(os.name != "nt", reason="how Windows ends a process")
def test_the_end_does_not_run_the_dlls_clean_up(tmp_path):
    """os._exit() on Windows still lets every DLL clean up: Qt delivered the
    waiting deleteLater()s there, into what PySide6 had freed already (an access
    violation in the crash records of a PC). Windows is asked to end the process
    as it is: the exit code and what was written still arrive."""
    code = textwrap.dedent("""
        import atexit, sys
        from shellcentral.gui import qtutil
        out = open(sys.argv[1], "wb", buffering=0)
        atexit.register(lambda: out.write(b"python's exit handlers ran"))
        sys.stdout.write("flushed")
        if sys.argv[2] == "stuck":
            qtutil.end_now(70)
        qtutil.exit_process(7)
        """)
    pytest.importorskip("PySide6")
    for how, status, said in (("end", 7, b"python's exit handlers ran"), ("stuck", 70, b"")):
        seen = tmp_path / how
        done = subprocess.run([sys.executable, "-c", code, str(seen), how], cwd=ROOT,
                              env=child_env(tmp_path), capture_output=True, timeout=120)
        assert done.returncode == status, done.stderr
        assert seen.read_bytes() == said
        assert done.stdout == (b"flushed" if how == "end" else b"")


@pytest.mark.skipif(os.name != "nt", reason="how Windows ends a process")
def test_windows_is_asked_to_end_the_process_at_once(monkeypatch):
    pytest.importorskip("PySide6")
    from shellcentral.gui import qtutil
    asked = []
    monkeypatch.setattr(qtutil, "_terminate_self", asked.append)
    monkeypatch.setattr(qtutil.os, "_exit", lambda code: asked.append(("os", code)))
    qtutil.end_now(7)
    assert asked == [7, ("os", 7)]           # (os._exit only if Windows refused)

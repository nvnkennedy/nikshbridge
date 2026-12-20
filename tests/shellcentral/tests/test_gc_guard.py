"""Qt objects in reference cycles are destroyed on the GUI thread, whichever
thread's allocations make Python look for them (gui/gc_guard.py)."""

from __future__ import annotations

import gc
import os
import subprocess
import sys
import threading
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt, QTimer  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def guard(qapp):
    """A guard of the test's own: the run's (conftest) is off meanwhile."""
    from shellcentral.gui import gc_guard
    gc_guard.uninstall()
    was = gc.isenabled()
    gc.collect()
    assert gc_guard.install()
    yield gc_guard
    gc_guard.uninstall()
    assert gc.isenabled() == was
    assert gc_guard.install()            # the run's guard again


class _Holder:
    """Holds itself: only the cycle collector frees it."""

    def __init__(self, **things):
        self.me = self
        self.__dict__.update(things)


def allocate_on_a_worker(rounds=60):
    def work():
        for _ in range(rounds):
            kept = []
            for _i in range(300):
                kept.append({"me": kept})
            time.sleep(0.001)
    thread = threading.Thread(target=work)
    thread.start()
    return thread


def test_a_timer_in_a_cycle_is_destroyed_on_the_gui_thread(guard):
    destroyed = []
    timer = QTimer()
    timer.destroyed.connect(lambda *_: destroyed.append(threading.get_ident()),
                            Qt.DirectConnection)
    timer.start(5)
    _Holder(timer=timer)
    del timer
    worker = allocate_on_a_worker()
    deadline = time.monotonic() + 10
    while not destroyed and time.monotonic() < deadline:
        qt_pump(20)
    worker.join()
    assert destroyed == [threading.get_ident()]


def test_no_collection_runs_on_a_worker_even_if_a_library_switches_it_on(guard):
    where = []

    def note(phase, _info):
        where.append(threading.get_ident())
    gc.callbacks.append(note)
    try:
        gc.enable()
        guard._collector.check()
        worker = allocate_on_a_worker()
        while worker.is_alive():
            qt_pump(20)
        qt_pump(300)
    finally:
        gc.callbacks.remove(note)
    assert where and set(where) == {threading.get_ident()}


def test_old_garbage_is_collected_too_but_a_full_round_is_not_repeated(guard, monkeypatch):
    collector = guard._collector
    rounds = []
    monkeypatch.setattr(guard.gc, "get_count", lambda: (9999, 99, 99))
    monkeypatch.setattr(guard.gc, "collect", rounds.append)
    assert collector.check() == 2
    assert collector.check() == 1                     # (a full one just ran)
    collector._full_after = 0.0
    assert collector.check() == 2
    assert rounds == [2, 1, 2]


def test_a_program_that_collects_by_itself_is_left_alone(qapp):
    """A host that switched the collector off has a guard of its own: no second
    one beside it, and it stays off."""
    from shellcentral.gui import gc_guard
    gc_guard.uninstall()                 # (the run's own guard, conftest)
    try:
        assert gc.isenabled() and gc_guard._collector is None
        gc.disable()
        try:
            assert gc_guard.install() is False
            assert gc_guard._collector is None and not gc.isenabled()
        finally:
            gc.enable()
    finally:
        assert gc_guard.install()        # the run's guard again


def test_the_suite_collects_on_the_gui_thread_as_shell_central_does(qapp):
    """The tests run as NikShBridge's own processes do (conftest's qapp). Without
    the guard, a host bridge a test left behind, its 500 ms busy timer still
    running, was freed on a thread of the test SSH server, and the next event
    loop crashed (access violation) some runs in five."""
    from shellcentral.gui import gc_guard
    assert gc_guard._collector is not None and not gc.isenabled()


def test_install_twice_and_off_the_gui_thread(guard):
    first = guard._collector
    assert guard.install() and guard._collector is first
    answers = []
    thread = threading.Thread(target=lambda: answers.append(guard.install()))
    thread.start()
    thread.join()
    assert answers == [False]


@pytest.mark.parametrize("module, call", [
    ("app", "app.main([])"),
    ("control", "control.run_hosted(options.parse(['--control', 'stdio']))"),
])
def test_shell_centrals_own_processes_collect_on_the_gui_thread(module, call, tmp_path):
    """Both ways NikShBridge runs as a process of its own have the guard once
    the event loop runs."""
    code = f"""
import gc, sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from shellcentral.gui import settings, options, {module}
settings.save({{"open_docs_first_run": False, "make_shortcut_first_run": False}})
real = QApplication.exec
def run(*_args):
    def look():
        from shellcentral.gui import gc_guard
        ok = gc_guard._collector is not None and not gc.isenabled()
        open({str(tmp_path / "answer")!r}, "w").write("guarded" if ok else "not guarded")
        QApplication.quit()
    QTimer.singleShot(0, look)
    return real()
QApplication.exec = run
sys.exit({call})
"""
    env = dict(os.environ, SHELLCENTRAL_HOME=str(tmp_path / "home"),
               QT_QPA_PLATFORM="offscreen", PYTHONPATH=ROOT,
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=str(tmp_path),
                         stdin=subprocess.PIPE, capture_output=True, text=True, timeout=120)
    assert (tmp_path / "answer").read_text() == "guarded", out.stderr

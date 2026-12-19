"""NikShBridge's own tests. They run in a user profile of their own (tools/run_tests.py makes it; alone, this file does)."""

import atexit
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools"), os.path.join(ROOT, "tests", "shellcentral", "tests")]
if os.environ.get("NIKSHBRIDGE_TESTS") != "1":
    _home = tempfile.mkdtemp(prefix="nikshbridge-tests-")
    atexit.register(shutil.rmtree, _home, ignore_errors=True)
    from run_tests import use_here
    use_here(_home)

import pytest  # noqa: E402


@pytest.fixture
def ssh_server(tmp_path):
    """A made-up SSH server on this PC (tests/shellcentral/tests/sshserver.py)."""
    from sshserver import LoopbackSSH
    root = tmp_path / "remote"
    root.mkdir()
    server = LoopbackSSH(root)
    server.root = root
    yield server
    server.close()


@pytest.fixture
def config(ssh_server):
    from nikshbridge.ssh.engine import SSHConfig
    return SSHConfig(host="127.0.0.1", port=ssh_server.port, username="u", password="good", host_key_policy="ignore", max_retries=1,
                     diagnose_on_failure=False, allow_agent=False, look_for_keys=False)


@pytest.fixture(scope="session")
def app():
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def gui(app, monkeypatch):
    """The window's thread is this one, and it must never wait for a worker. ``gui(condition)`` runs the events until it is true."""
    import threading
    import time

    from nikshbridge.gui import qtutil
    from nikshbridge.worker import wire
    monkeypatch.setattr(wire, "window_thread", threading.get_ident())

    def until(condition, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.005)
        return bool(condition())
    yield until
    qtutil.wait_for_teardowns(10)


@pytest.fixture
def ssh_session(ssh_server):
    return {"name": "Target", "type": "ssh", "host": "127.0.0.1", "port": ssh_server.port, "user": "u", "ignore_hostkey": True}


def pytest_sessionfinish(session):
    """Threads the tests parked end before Qt goes, as at the program's own end."""
    for name in ("nikshbridge.gui.qtutil", "nikshbridge.adb.gui.qtutil"):
        if name in sys.modules:
            sys.modules[name].wait_parked(15)


@pytest.fixture(autouse=True)
def _close_question_answered(monkeypatch):
    """The window's close question (Shell Central's: a box of its own, named sessions) is answered "close", as the fixtures here
    meant with their QMessageBox.question -> Yes; a test that wants another answer patches main_window._ask itself. A box nobody
    answers would wait for ever."""
    try:
        from nikshbridge.gui import main_window
    except ImportError:
        return
    monkeypatch.setattr(main_window, "_ask", lambda box, close: True)


@pytest.fixture(autouse=True)
def _pypi_is_not_asked(monkeypatch):
    """Nothing reaches the network: PyPI "does not answer" (the version note, Check for updates) unless a test gives its own answer."""
    from nikshbridge import update
    monkeypatch.setattr(update, "latest_or_why", lambda timeout=5.0: ("", "unreachable"))


def parked_report():
    """What the parked workers do, for a wait for them that failed (GitHub's Mac: one never ends, 19.12., cause not found):
    each one's name, and the stack of every Python thread."""
    import threading
    import traceback
    from nikshbridge.gui import qtutil
    pages = sys.modules.get("nikshbridge.adb.gui.qtutil")
    lines = []
    for thread in [*qtutil._PARKED, *(pages._parked if pages is not None else ())]:
        try:
            lines.append(f"parked: {type(thread).__name__} {thread.objectName()!r} running={thread.isRunning()}")
        except RuntimeError:
            lines.append("parked: (its C++ object is gone)")
    names = {t.ident: t.name for t in threading.enumerate()}
    for ident, frame in sys._current_frames().items():
        lines.append(f"--- thread {names.get(ident, ident)}")
        lines.extend(line.rstrip() for line in traceback.format_stack(frame)[-10:])
    return "\n".join(lines)

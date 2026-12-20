"""The tests of NikShBridge 1.3.0, as they are there, against the same code here.

They say ``shellcentral``; the package beside this folder answers with the module's place in NikShBridge (tests/alias.py).
Tests that cannot hold here are listed with the reason in ../not_here.txt.
"""

import atexit
import logging
import os
import shutil
import sys
import tempfile

_HOME = tempfile.mkdtemp(prefix="nikshbridge-tests-")
atexit.register(shutil.rmtree, _HOME, ignore_errors=True)

def _as_run_tests_has_it(home):
    """Started without tools/run_tests.py (pytest on this folder or a file): its environment, so no adb of this PC is within reach."""
    if os.environ.get("NIKSHBRIDGE_TESTS") != "1":
        import importlib.util
        spec = importlib.util.spec_from_file_location("run_tests", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "tools", "run_tests.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.use_here(home)


_as_run_tests_has_it(_HOME)
os.environ["NIKSHBRIDGE_HOME"] = os.environ["SHELLCENTRAL_HOME"] = os.path.join(_HOME, ".nikshbridge")
os.environ["SHELLCENTRAL_OPENED_DIR"] = os.path.join(_HOME, "opened")
os.environ["HOME"] = os.environ["USERPROFILE"] = _HOME
for _name, _sub in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
    os.environ[_name] = os.path.join(_HOME, "AppData", _sub)
    os.makedirs(os.environ[_name], exist_ok=True)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(_TOP, "tests"), _TOP]
# a process a test starts finds the names of the old tool here too, never an installed one
os.environ["PYTHONPATH"] = os.pathsep.join([_TOP, os.path.dirname(os.path.dirname(_TOP))])

# a test reads this file at the place it has in the old tool's repository
shutil.copyfile(os.path.join(os.path.dirname(os.path.dirname(_TOP)), "nikshbridge", "ssh", "engine", "setup_openssh_server.ps1"),
                os.path.join(_TOP, "shellcentral", "setup_openssh_server.ps1"))

import pytest  # noqa: E402

logging.getLogger("paramiko").setLevel(logging.CRITICAL)


@pytest.fixture
def console_ctrl_c():
    """Windows: Ctrl+C typed into a pseudo console reaches the programs in it.
    Some runners start the test process in a new process group, which makes it
    ignore Ctrl+C — and everything it starts inherits that, a shell's programs
    in a pseudo console too. (the windowed program clears the setting itself:
    it has no console. This process has one, so the test does it.)"""
    if os.name == "nt":
        import ctypes
        ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(None, False)
    yield


@pytest.fixture(autouse=True, scope="session")
def _memory_keyring():
    """Route keyring to an in-memory backend for the whole run, so no test can
    read or write the developer's real credential vault."""
    try:
        import keyring
        from keyring.backend import KeyringBackend
    except Exception:
        yield None
        return

    class Memory(KeyringBackend):
        priority = 1

        def __init__(self):
            super().__init__()
            self.store = {}

        def get_password(self, service, username):
            return self.store.get((service, username))

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def delete_password(self, service, username):
            if (service, username) not in self.store:
                from keyring.errors import PasswordDeleteError
                raise PasswordDeleteError("not found")
            del self.store[(service, username)]

    previous = keyring.get_keyring()
    backend = Memory()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


@pytest.fixture()
def ssh_server(tmp_path):
    """A loopback SSH server (see sshserver.py); ``.server`` scripts it."""
    from sshserver import LoopbackSSH
    root = tmp_path / "remote"
    root.mkdir()
    srv = LoopbackSSH(root)
    srv.root = root
    yield srv
    srv.close()


@pytest.fixture()
def make_config(ssh_server):
    """Build an SSHConfig for the loopback server (fast-failing by default)."""
    from shellcentral import SSHConfig

    def _make(**overrides):
        opts = dict(host="127.0.0.1", port=ssh_server.port, username="u",
                    password="good", host_key_policy="ignore", max_retries=1,
                    diagnose_on_failure=False, allow_agent=False,
                    look_for_keys=False)
        opts.update(overrides)
        return SSHConfig(**opts)
    return _make


@pytest.fixture()
def ssh(make_config):
    """A connected, quiet SSHHandler on the loopback server."""
    from shellcentral import SSHHandler
    handler = SSHHandler(make_config(), quiet=True)
    handler.connect()
    yield handler
    handler.disconnect()


@pytest.fixture(scope="session")
def qapp():
    """One QApplication for the whole run (GUI tests skip without PySide6)."""
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    # As NikShBridge's own processes do (app.main, run_hosted): Python's
    # collector on the GUI thread only. Without it a cycle holding a Qt object
    # was freed on whichever thread allocated (an SSH thread of the test server)
    # with its timer still running, and the next event loop crashed.
    from shellcentral.gui import gc_guard
    gc_guard.install()
    yield app
    # As the program does on its way out: a connect still stopping when Python
    # ends makes Qt abort the process (0xC0000409), and a real crash at the end
    # of a run would look the same.
    qtutil = sys.modules.get("shellcentral.gui.qtutil")
    if qtutil is not None:
        qtutil.wait_for_teardowns(20)
        qtutil.wait_parked(20)


def pytest_collection_modifyitems(items):
    """Skip what ../not_here.txt lists: ``file::test  reason``, a ``*`` at the end of a name counts for all that begin so,
    and ``[linux]`` before the reason for that system alone."""
    import fnmatch
    with open(os.path.join(_TOP, "not_here.txt"), encoding="utf-8") as fh:
        rules = [line.split(None, 1) for line in fh if line.strip() and line[0] != "#"]
    for item in items:
        name = f"{os.path.basename(str(item.fspath))}::{item.name}"
        for rule, why in rules:
            where = why[1:why.index("]")] if why[0] == "[" else ""
            if where and not (os.environ.get("CI") if where == "ci" else sys.platform.startswith(where)):
                continue
            if fnmatch.fnmatchcase(name, rule) or fnmatch.fnmatchcase(name.split("[")[0], rule):
                item.add_marker(pytest.mark.skip(reason=why.strip()))


@pytest.fixture(autouse=True)
def _openssh_is_there(monkeypatch, tmp_path_factory):
    """Nothing is fetched from the network: Microsoft's files count as there (tests/app/test_openssh.py tests the fetching)."""
    from nikshbridge.ssh import openssh
    monkeypatch.setattr(openssh, "missing", list)


@pytest.fixture(autouse=True)
def _pypi_is_not_asked(monkeypatch):
    """Nothing reaches the network: PyPI "does not answer" (the version note, Check for updates) unless a test gives its own answer."""
    from nikshbridge import update
    monkeypatch.setattr(update, "latest_or_why", lambda timeout=5.0: ("", "unreachable"))

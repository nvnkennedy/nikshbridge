"""The tests of Shell Central 1.3.0, as they are there, against the same code here.

They say ``shellcentral``; an import alias answers with the module's place in NikShBridge (docs/upstream.json), so a
change to one of these tests can be taken over like any other file.
"""

import atexit
import importlib
import importlib.abc
import importlib.util
import logging
import os
import shutil
import sys
import tempfile
import types

_HOME = tempfile.mkdtemp(prefix="nikshbridge-tests-")
atexit.register(shutil.rmtree, _HOME, ignore_errors=True)
os.environ["NIKSHBRIDGE_HOME"] = os.environ["SHELLCENTRAL_HOME"] = os.path.join(_HOME, ".nikshbridge")
os.environ["SHELLCENTRAL_OPENED_DIR"] = os.path.join(_HOME, "opened")
os.environ["HOME"] = os.environ["USERPROFILE"] = _HOME
for _name, _sub in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
    os.environ[_name] = os.path.join(_HOME, "AppData", _sub)
    os.makedirs(os.environ[_name], exist_ok=True)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["NIKSHBRIDGE_WORKERS"] = "0"
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [_HERE, os.path.dirname(os.path.dirname(_HERE))]

_ENGINE = {"_logging", "_transfer", "config", "core", "credentials", "exceptions", "ftp", "pool", "serial_handler",
           "tunnel", "winrm_bootstrap"}
_KIND = {"session_widgets", "ssh_setup", "log_sources", "tab_completion"}


def _place(name):
    parts = name.split(".")[1:]
    if not parts:
        return "nikshbridge.ssh.engine"
    if parts[0] in _ENGINE:
        return "nikshbridge.ssh.engine." + ".".join(parts)
    if parts[0] == "cli":
        return "nikshbridge.ssh.cli"
    if len(parts) > 1 and parts[0] == "gui" and parts[1] in _KIND:
        return "nikshbridge.ssh.gui." + parts[1]
    return "nikshbridge." + ".".join(parts)


class _Package(types.ModuleType):
    """``shellcentral`` and ``shellcentral.gui``: what is read or patched there is read or patched at its place here."""

    def __init__(self, name):
        super().__init__(name)
        self.__dict__.update(__path__=[], _real=importlib.import_module(_place(name)))

    def __getattr__(self, name):
        if name.startswith("__") and name != "__version__":
            return getattr(self._real, name)
        if hasattr(self._real, name):
            return getattr(self._real, name)
        try:
            return importlib.import_module(f"{self.__name__}.{name}")
        except ModuleNotFoundError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        if name.startswith("__") or isinstance(value, types.ModuleType):
            self.__dict__[name] = value
        else:
            setattr(self._real, name, value)

    def __delattr__(self, name):
        delattr(self._real, name)


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        if name == "shellcentral" or name.startswith("shellcentral."):
            return importlib.util.spec_from_loader(name, self, is_package=name in ("shellcentral", "shellcentral.gui"))
        return None

    def create_module(self, spec):
        if spec.name in ("shellcentral", "shellcentral.gui"):
            return _Package(spec.name)
        module = importlib.import_module(_place(spec.name))
        self.own = module.__spec__
        return module

    def exec_module(self, module):
        if not isinstance(module, _Package):
            module.__spec__ = self.own


sys.meta_path.insert(0, _Alias())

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
    yield app
    # As the program does on its way out: a connect still stopping when Python
    # ends makes Qt abort the process (0xC0000409), and a real crash at the end
    # of a run would look the same.
    qtutil = sys.modules.get("shellcentral.gui.qtutil")
    if qtutil is not None:
        qtutil.wait_for_teardowns(20)
        qtutil.wait_parked(20)

"""The tests of ADB Central 1.4.0, as they are there, against the same code here: its engine and the pages of an ADB session.

They say ``adbcentral``; the package beside this folder answers with the module's place in NikShBridge (tests/alias.py). The fixtures are
ADB Central's. Tests that cannot hold here are listed with the reason in ../not_here.txt."""
import atexit
import gc
import os
import shutil
import sys
import tempfile

_TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO = os.path.dirname(os.path.dirname(_TOP))
sys.path[:0] = [os.path.join(_TOP, "tests"), _TOP]
# a process a test starts finds the names of the old tool here too, never an installed one
os.environ["PYTHONPATH"] = os.pathsep.join([_TOP, _REPO])

_TEST_HOME = tempfile.mkdtemp(prefix="nikshbridge-tests-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)

def _as_run_tests_has_it(home):
    """Started without tools/run_tests.py (pytest on this folder or a file): its environment, so no adb of this PC is within reach."""
    if os.environ.get("NIKSHBRIDGE_TESTS") != "1":
        import importlib.util
        spec = importlib.util.spec_from_file_location("run_tests", os.path.join(_REPO, "tools", "run_tests.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.use_here(home)


_as_run_tests_has_it(_TEST_HOME)
os.environ["HOME"] = os.environ["USERPROFILE"] = _TEST_HOME
os.environ["NIKSHBRIDGE_HOME"] = os.path.join(_TEST_HOME, ".nikshbridge")
# No download: one on a worker thread outlived its test, and Qt crashed the run. Tests of it switch it on again.
os.environ["NIKSHBRIDGE_AUTO_FETCH"] = "0"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

# As in the app (gui/gc_guard.py): collected on a worker thread, a test's dropped
# QTimer or QObject dies there, and the run ends in an access violation.  The
# fixture below collects after every test, on the main thread.
gc.disable()

# The ports an adb server of this PC may be listening on (the default, and the
# one its environment names): no test reaches them, see _no_adb_server_of_this_pc.
ADB_PORTS_OF_THIS_PC = {5037}
if os.environ.get("ANDROID_ADB_SERVER_PORT", "").isdigit():
    ADB_PORTS_OF_THIS_PC.add(int(os.environ["ANDROID_ADB_SERVER_PORT"]))




def _as_the_old_tool_has_it():
    """Two names the tests know: a device's tab, and a settings file of its own, which a test points elsewhere."""
    import types

    from nikshbridge.adb.gui import settings as shim
    from nikshbridge.gui import settings as program

    class Settings(types.ModuleType):
        @property
        def _FILE(self):
            return program._FILE

        @_FILE.setter
        def _FILE(self, path):
            program._FILE = str(path)
            program._unsaved.clear()
            program.reload()

        @property
        def _DIR(self):
            return os.path.dirname(program._FILE)

        @_DIR.setter
        def _DIR(self, folder):
            pass                         # (it goes with the file)

        @property
        def _cache(self):
            return None

        @_cache.setter
        def _cache(self, value):
            program.reload()

        _unreadable = None

    shim.__class__ = Settings
    try:
        from nikshbridge.adb.gui import device
        from nikshbridge.adb.gui.session import AdbSession
    except ImportError:                  # (no PySide6)
        return
    device.DeviceTab = AdbSession
    AdbSession.btn_reconnect = property(lambda self: self.page_bar.reconnect_button)
    AdbSession._subtabs = property(lambda self: {"shell": self.term_page, "terminal": self.term_page, **self._pages,
                                                 "mirror": self._pages["controls"]})

    # the old window took a theme with apply_to_app; the pages here follow the window's
    from nikshbridge.adb.gui import theme
    from nikshbridge.gui import theme as window_theme
    apply_to_app = theme.apply_to_app

    def applied(app, name=None):
        window_theme.set_active(theme.resolve_name(name, None) or theme.current_name())
        apply_to_app(app, name)

    theme.apply_to_app = applied


_as_the_old_tool_has_it()


class FakeCompleted:
    def __init__(self, args, returncode=0, stdout=b"", stderr=b""):
        self.args = args
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeAdb:
    """Records every adb argv and answers a configurable set of responses.

    responses: maps a matching function OR a substring (matched against the
    joined argv after the adb path) to (returncode, stdout, stderr). bytes or str
    stdout both accepted. Default: success with empty output.

    For ``adb shell`` it is the device's shell too: a command that ends with
    the mark of a change that worked (``… && echo NIKSHBRIDGE_DONE``, see
    remotefs._marked) prints the mark after an answer whose return code is 0.
    With ``exit_status = False`` it is a device before Android 7: adb exits 0
    whatever the command did, and its errors arrive with its output.
    """

    exit_status = True

    def __init__(self):
        self.calls = []  # list of argv lists
        self.rules = []  # (predicate, (rc, out, err))

    def add(self, needle, stdout=b"", returncode=0, stderr=b""):
        if isinstance(stdout, str):
            stdout = stdout.encode()
        if isinstance(stderr, str):
            stderr = stderr.encode()
        if callable(needle):
            pred = needle
        else:

            def pred(argv, n=needle):
                return n in " ".join(argv)

        self.rules.append((pred, (returncode, stdout, stderr)))
        return self

    def _answer(self, argv):
        for pred, resp in self.rules:
            if pred(argv):
                return resp
        return (0, b"", b"")

    def run(self, cmd, **kw):
        argv = list(cmd)
        self.calls.append(argv)
        rc, out, err = self._answer(argv)
        if "shell" in argv:
            rc, out, err = self._as_the_device_shell(str(argv[-1]), rc, out, err)
        text = kw.get("text") or kw.get("universal_newlines")
        if text:
            out = out.decode() if isinstance(out, bytes) else out
            err = err.decode() if isinstance(err, bytes) else err
        return FakeCompleted(argv, rc, out, err)

    def adbproc_run(self, cmd, *, timeout=None, cancel=None, input=None, **kw):
        """adbcentral.adbproc.run (every adb client goes through it): the answer
        of subprocess.run, which the fixture makes this fake's (a test may
        replace it again: one that raises), as the result of a client run to
        its end.  A TimeoutExpired it raises is a client ended at its time
        limit; an OSError goes on (adb could not be started)."""
        import subprocess

        from adbcentral import adbproc

        try:
            done = subprocess.run(cmd, timeout=timeout, input=input, **kw)
        except subprocess.TimeoutExpired as exc:
            return adbproc.Finished(adbproc.TIMEOUT_EXIT_CODE, exc.stdout or b"",
                                    exc.stderr or b"", "timeout")

        def raw(data):
            return data.encode() if isinstance(data, str) else (data or b"")

        return adbproc.Finished(done.returncode, raw(done.stdout), raw(done.stderr), "")

    def _as_the_device_shell(self, command, rc, out, err):
        from adbcentral.remotefs import DONE_MARK

        done = rc == 0 and command.endswith("&& echo " + DONE_MARK)
        if not self.exit_status:
            rc, out, err = 0, out + err, err[:0]  # one stream, and no status
        if done:  # after everything the command itself said
            mark = DONE_MARK + "\n"
            out += mark.encode() if isinstance(out, bytes) else mark
        return rc, out, err

    def last(self):
        return self.calls[-1] if self.calls else None

    def argv_after_adb(self, index=-1):
        """The call's argv with the adb executable path stripped off the front."""
        return self.calls[index][1:]


@pytest.fixture
def fake_adb(monkeypatch, tmp_path):
    """Install a FakeAdb, point find_adb at a dummy file, and patch subprocess.run
    inside adbcentral.core / adbcentral.tools so the handler uses it."""
    import adbcentral.core as core
    import adbcentral.tools as tools

    dummy = tmp_path / ("adb.exe" if __import__("os").name == "nt" else "adb")
    dummy.write_text("")
    monkeypatch.setenv("NIKSHBRIDGE_ADB", str(dummy))
    monkeypatch.setenv("NIKSHBRIDGE_AUTO_FETCH", "0")  # never touch the network

    from adbcentral import adbproc

    fake = FakeAdb()
    monkeypatch.setattr(core.subprocess, "run", fake.run)
    monkeypatch.setattr(tools.subprocess, "run", fake.run)
    # every adb client goes through adbcentral.adbproc (6.5.0); its run_compat,
    # run_text and call answer from a replaced subprocess.run / call by themselves
    monkeypatch.setattr(adbproc, "run", fake.adbproc_run)
    return fake


@pytest.fixture(autouse=True)
def _no_open_message_box(monkeypatch):
    """Qt's offscreen platform crashes in QMessageBox (a real desktop does not),
    and a question left open would wait for nobody.  A window left open by one
    test can ask it during another (the launch check of a PC with no adb)."""
    try:
        from PySide6.QtWidgets import QMessageBox
    except ImportError:
        return
    monkeypatch.setattr(QMessageBox, "open", lambda self: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.No)
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *_a, **_k: QMessageBox.Ok)


@pytest.fixture(autouse=True)
def _no_screens_of_earlier_tests():
    """A screen an earlier test left "running" (its panel not collected yet)
    takes no place among those that may run at once."""
    limit = sys.modules.get("adbcentral.gui.screen_limit")
    if limit is not None:
        limit.forget_all()
    yield


@pytest.fixture(autouse=True)
def _no_winget(monkeypatch):
    """This PC's winget, and what it installed, stay out of the tests."""
    from adbcentral import tools, toolsdl

    monkeypatch.setattr(tools, "_winget_package_roots", lambda: [])
    monkeypatch.setattr(toolsdl, "winget_exe", lambda: None)


@pytest.fixture(autouse=True)
def _app_look_restored():
    """The application's look (a theme's stylesheet and palette, its font)
    is given back after every test.  A window built on an unstyled app themes
    it, and a test that switches themes left the last one on: a later test in
    the same process then measured its widgets in that theme's padding, so
    whether it passed hung on which tests ran before it."""
    try:
        from PySide6.QtGui import QFont, QPalette
        from PySide6.QtWidgets import QApplication

        from adbcentral.gui import theme
    except ImportError:  # (no PySide6)
        yield
        return
    app = QApplication.instance()
    if app is None:
        yield
        return
    sheet, font, name = app.styleSheet(), QFont(app.font()), theme._ACTIVE_NAME
    palette, tab_bars = QPalette(app.palette()), QPalette(app.palette("QTabBar"))
    yield
    if app.styleSheet() != sheet:
        app.setStyleSheet(sheet)
    if app.palette() != palette or app.palette("QTabBar") != tab_bars:
        app.setPalette(palette)  # (this also drops the class palettes)
        if tab_bars != palette:
            app.setPalette(tab_bars, "QTabBar")
    if app.font() != font:
        app.setFont(font)
    theme._ACTIVE_NAME = name
    from nikshbridge.gui import theme as window_theme
    window_theme.set_active(name)


@pytest.fixture(autouse=True)
def _fresh_host_lookups():
    """Clear the scrcpy host-lookup memo between tests.

    resolve_host()/is_local_host() memoise their blocking name lookups for 30 s,
    so without this a value resolved by one test would leak into the next one's
    monkeypatched socket and make the outcome depend on test order."""
    from adbcentral import scrcpy

    scrcpy.resolve_host.cache_clear()
    scrcpy.is_local_host.cache_clear()
    yield
    scrcpy.resolve_host.cache_clear()
    scrcpy.is_local_host.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_adb_server_state():
    """Forget the adb server launchers and ownership records between tests.

    ensure_adb_server remembers its in-flight launcher and the servers it
    started: a fake launcher left running by one test would make every later
    start wait on it instead of launching, and a recorded server would make a
    later exit test stop a server it never started."""
    from adbcentral import adbproc, tools

    tools._reset_server_state()
    yield
    tools._reset_server_state()
    adbproc.resume()  # a test may end (or fail) with ADB Central paused


@pytest.fixture(autouse=True)
def _no_real_device_connect(monkeypatch):
    """GUI tests build DeviceTabs for made-up serials such as "123". Their
    automatic connect ran the real ``adb -s 123 wait-for-device``, which waits
    for a device that never appears; when pytest exited, that adb child was
    orphaned, and dozens piled up across runs. The connect thread still starts
    (tab lifecycle stays as in the app) but runs no adb; tests that need a
    connection call ``_on_connected`` with a fake handler."""
    try:
        from adbcentral.gui import device_tab
    except Exception:  # PySide6 is not installed (CI installs only [test])
        yield
        return
    monkeypatch.setattr(device_tab._ConnectThread, "run", lambda self: None)
    yield


@pytest.fixture(autouse=True, scope="session")
def _no_real_adb_server_start():
    """No test starts an adb server from an adb of this PC (winget's, PATH's,
    the SDK's): it would serve the developer's own phones and outlive the run.
    Only an adb the tests made (under the temp folder) may be started; any
    other start fails loudly, naming the adb, instead of quietly running it."""
    import tempfile

    from adbcentral import adbproc

    real = adbproc.popen
    allowed = [os.path.normcase(os.path.realpath(tempfile.gettempdir())),
               os.path.normcase(os.path.realpath(_TEST_HOME))]

    import subprocess

    def guarded(cmd, *args, **kwargs):
        if subprocess.Popen is not adbproc._REAL_POPEN:
            return real(cmd, *args, **kwargs)  # a test's stand-in: no process starts
        try:
            argv = [str(part) for part in cmd]
        except TypeError:
            argv = [str(cmd)]
        if any(part in ("start-server", "fork-server") for part in argv):
            exe = os.path.normcase(os.path.realpath(argv[0])) if argv else ""
            if os.path.isabs(argv[0]) and not any(exe.startswith(root) for root in allowed):
                raise OSError(f"a test tried to start this PC's adb server with {argv[0]}")
            if not os.path.isabs(argv[0]):
                raise OSError(f"a test tried to start an adb server with {argv[0]!r} from PATH")
        return real(cmd, *args, **kwargs)

    # Any adb command but "version" starts a server when none answers (adb
    # forks "fork-server" by itself): so no real process of an adb of this PC
    # runs at all, whatever starts it (subprocess.run, Popen, adbproc).
    real_execute = subprocess.Popen._execute_child

    def first_word(args):
        if isinstance(args, (list, tuple)):
            return str(args[0]) if args else "", [str(a) for a in args[1:]]
        text = str(args).strip()
        if text.startswith('"'):
            head, _, rest = text[1:].partition('"')
        else:
            head, _, rest = text.partition(" ")
        return head, rest.split()

    def execute_child(self, args, executable, *rest, **kwargs):
        program, words = first_word(args)
        name = os.path.basename(str(executable or program)).lower()
        if name in ("adb", "adb.exe") and words[:1] != ["version"]:
            exe = os.path.normcase(os.path.realpath(str(executable or program)))
            if not (os.path.isabs(str(executable or program))
                    and any(exe.startswith(root) for root in allowed)):
                raise OSError(f"a test tried to run this PC's adb: {program} {' '.join(words)}")
        return real_execute(self, args, executable, *rest, **kwargs)

    stand_in = pytest.MonkeyPatch()
    stand_in.setattr(adbproc, "popen", guarded)
    stand_in.setattr(subprocess.Popen, "_execute_child", execute_child)
    yield
    stand_in.undo()


@pytest.fixture(autouse=True, scope="session")
def _no_adb_server_of_this_pc():
    """A developer's PC often has an adb server running, with devices
    attached, and no test may reach it: a connection to its port on this PC
    is refused, as on a machine where none runs.  (The adb commands the
    engine starts are faked; this covers the code that asks a server over a
    socket.)  The tests' own stand-in servers listen on ports of their own."""
    import errno
    import socket

    this_pc = {"127.0.0.1", "localhost", "::1"}

    def refused(address):
        try:
            host, port = address[0], address[1]
        except (TypeError, IndexError, KeyError):
            return False
        return port in ADB_PORTS_OF_THIS_PC and str(host).lower() in this_pc

    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

    def guarded_connect(self, address):
        if refused(address):
            raise ConnectionRefusedError(errno.ECONNREFUSED, "no test reaches an adb server of this PC")
        return connect(self, address)

    def guarded_connect_ex(self, address):
        if refused(address):
            return errno.ECONNREFUSED
        return connect_ex(self, address)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    try:
        yield
    finally:
        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex


@pytest.fixture(autouse=True)
def _shells_of_made_up_devices(monkeypatch):
    """The tests' devices are stand-ins for the engine's handler: their terminal runs on what their ``open_shell`` gives, if they have
    one, instead of on an adb in a console."""
    try:
        from nikshbridge.adb.gui import shell_page
    except ImportError:                  # (no PySide6)
        yield
        return
    import threading
    import time
    real = shell_page.DeviceShell

    class OnOpenShell(real):
        console = False

        def start(self):
            opened = self.handler.open_shell(tty=True) if hasattr(self.handler, "open_shell") else None
            self.session = getattr(opened, "value", opened)
            self.ended = threading.Event()

        def read(self, size=65536):
            while not self.ended.is_set() and (self.session is None or self.session.running):
                data = self.session.read(size) if self.session is not None else b""
                if data:
                    return data
                time.sleep(0.005)
            return None

        def write(self, data):
            if self.session is not None:
                self.session.send(data)

        def resize(self, cols, rows):
            pass

        def wait(self, timeout=0):
            return None

        def close(self):
            self.ended.set()
            if self.session is not None:
                self.session.close()

    monkeypatch.setattr(shell_page, "DeviceShell", lambda handler, cols, rows: (
        real if hasattr(handler, "_base") else OnOpenShell)(handler, cols, rows))
    yield


@pytest.fixture(autouse=True)
def _no_real_apps(monkeypatch, tmp_path):
    """Opening a file from the Files tab starts the app this PC has for it
    (``file_open.start``): no test ever does, and the copies of opened device
    files go to the test's own folder. Tests that check what was opened patch
    ``start`` themselves."""
    try:
        from adbcentral.gui import file_open
    except Exception:  # PySide6 is not installed
        yield
        return
    monkeypatch.setattr(file_open, "start", lambda path, choose=False: None)
    monkeypatch.setattr(file_open, "copies_root", lambda: str(tmp_path / "opened"))
    yield


@pytest.fixture(scope="session", autouse=True)
def _no_internet():
    """No test reaches the internet: ``urllib.request.urlopen`` answers any
    host but this PC's own with "no network" (the control API's tests talk to
    127.0.0.1).  A test that fakes ``urlopen`` replaces this for itself.

    For the whole run, as ``_no_release_lookup``: a window a test leaves open
    runs its once-a-day adb / scrcpy update later, on a worker of its own, in
    whichever test is running then.  In a test that had turned automatic
    downloads back on, one downloaded Google's platform-tools into that test's
    profile, and the window started an adb server from it."""
    import socket
    import urllib.error
    import urllib.parse
    import urllib.request

    real = urllib.request.urlopen

    def guarded(url, *args, **kwargs):
        target = getattr(url, "full_url", url)
        host = (urllib.parse.urlparse(str(target)).hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise urllib.error.URLError(socket.gaierror(11001, f"no test reaches {host}"))
        return real(url, *args, **kwargs)

    stand_in = pytest.MonkeyPatch()
    stand_in.setattr(urllib.request, "urlopen", guarded)

    # netfetch's two other ways out: urllib without following a redirect (an
    # opener of its own, not urlopen), and Windows PowerShell with the system
    # proxy.  Neither runs in a test unless the test fakes it.
    from adbcentral import netfetch

    real_open = netfetch._open

    def guarded_open(req, timeout, follow):
        if not follow:
            host = (urllib.parse.urlparse(req.full_url).hostname or "").lower()
            if host not in ("127.0.0.1", "localhost", "::1"):
                raise urllib.error.URLError(socket.gaierror(11001, f"no test reaches {host}"))
        return real_open(req, timeout, follow)  # (follow: urlopen, guarded above)

    def no_system_fetch(url, *args, **kwargs):
        raise netfetch.FetchError(f"no test reaches {urllib.parse.urlparse(url).hostname}")

    stand_in.setattr(netfetch, "_open", guarded_open)
    stand_in.setattr(netfetch, "system_fetch_supported", lambda: False)
    stand_in.setattr(netfetch, "system_fetch", no_system_fetch)
    yield
    stand_in.undo()


@pytest.fixture(autouse=True)
def _stand_in_downloads(monkeypatch):
    """A tools download that a test fakes unpacks a file that is only named
    adb, on whichever machine the suite runs. The checks that Google builds
    adb for this machine, and that the downloaded one runs here, would refuse
    it; the tests of those checks put them back."""
    from adbcentral import toolsdl

    monkeypatch.setattr(toolsdl, "adb_download_supported", lambda: True)
    monkeypatch.setattr(toolsdl, "_require_runnable", lambda adb: None)
    yield


@pytest.fixture(autouse=True)
def _settle_qt():
    """Let Qt finish with a test's widgets before the next test starts.

    Tests call ``close()`` and ``deleteLater()``, but with no event loop running
    those deletions only queue up: they are carried out by whichever later test
    happens to spin the event loop. By then Python may have dropped the last
    reference and freed the C++ object with it, so the queued delete lands on
    freed memory — a native access violation in the middle of an unrelated test
    (seen in the console tests, and only in a full run). Draining the queue here
    keeps every test's cleanup inside that test."""
    yield
    try:
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
    except Exception:  # PySide6 is not installed (CI installs only [test])
        return
    app = QApplication.instance()
    if app is None:
        return
    # Collect first: a widget the test dropped is deleted here, and Qt drops
    # its posted events with it. Collected *during* the dispatch below, the
    # same deletion leaves Qt holding a pointer to freed memory.
    gc.collect()
    try:
        app.processEvents()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
    except RuntimeError:
        pass


@pytest.fixture(scope="session")
def qapp():
    """The ONE QApplication for the whole pytest process.

    Qt allows a single QApplication per process and fixes the platform plugin
    when it is created, so every GUI test module must share this fixture rather
    than build its own — competing fixtures made the outcome depend on test
    order.  Also exposed as ``app`` for modules that used that name."""
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication(["adbcentral-test"])
    return app


@pytest.fixture(scope="session")
def app(qapp):
    """Alias of :func:`qapp` (some modules ask for ``app``)."""
    return qapp


def pytest_collection_modifyitems(items):
    """Skip what ../not_here.txt lists: ``file::test  reason``, a ``*`` at the end of a name counts for all that begin so,
    and ``[darwin]`` before the reason for that system alone."""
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

"""M4 (item 35, the user's choice 18.12.: one window): a second start of the desktop app brings the open window forward and ends; a
NikShBridge hosted by another program is never counted and never blocked."""
import os
import subprocess
import sys
import time

import pytest

pytest.importorskip("PySide6")


class _Window:
    def __init__(self):
        self.said = []

    def isMinimized(self):
        return True

    def showNormal(self):
        self.said.append("normal")

    def show(self):
        self.said.append("show")

    def raise_(self):
        self.said.append("raise")

    def activateWindow(self):
        self.said.append("activate")


def test_a_second_start_brings_the_first_window_forward(gui, tmp_path, monkeypatch):
    from PySide6.QtCore import QObject
    from nikshbridge.gui import one_window
    monkeypatch.setenv("NIKSHBRIDGE_HOME", str(tmp_path / "home"))
    assert one_window.already_running() is False                 # (none runs: the first start goes on)
    holder, window = QObject(), _Window()
    first = one_window.FirstWindow.__new__(one_window.FirstWindow)
    QObject.__init__(first, holder)
    first._window, first.asked = window, 0
    from PySide6.QtNetwork import QLocalServer
    first._server = QLocalServer(first)
    first._server.listen(one_window.channel_name())
    first._server.newConnection.connect(first._asked)
    try:
        # (a second start, in a process of its own as in real use: it asks, then ends)
        code = "from PySide6.QtCore import QCoreApplication; a = QCoreApplication([]); from nikshbridge.gui import one_window; print(one_window.already_running())"
        second = subprocess.Popen([sys.executable, "-c", code], env=dict(os.environ), stdout=subprocess.PIPE, text=True)
        assert gui(lambda: second.poll() is not None and first.asked == 1, 30), (second.poll(), first.asked)
        assert second.stdout.read().strip() == "True"
        assert window.said[:1] == ["normal"] and "activate" in window.said
    finally:
        first.close()
        holder.deleteLater()


def test_another_folder_is_another_window(gui, tmp_path, monkeypatch):
    from nikshbridge.gui import one_window
    monkeypatch.setenv("NIKSHBRIDGE_HOME", str(tmp_path / "a"))
    a = one_window.channel_name()
    monkeypatch.setenv("NIKSHBRIDGE_HOME", str(tmp_path / "b"))
    assert one_window.channel_name() != a


def _env(tmp_path):
    from pc_adb import no_adb_of_this_pc
    return no_adb_of_this_pc(dict(os.environ, QT_QPA_PLATFORM="offscreen", NIKSHBRIDGE_HOME=str(tmp_path / "home"),
                                  PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", ANDROID_ADB_SERVER_PORT="5998",
                                  NIKSHBRIDGE_AUTO_FETCH="0"))


def test_the_real_starts_take_no_adb_of_this_pc(tmp_path, monkeypatch):
    """The program started below runs no adb of this PC (pc_adb.py): ADB Central's did, with the developer's phone."""
    from pc_adb import adb_of_this_pc, adb_taken
    adb_of_this_pc(tmp_path / "pc", monkeypatch)
    assert adb_taken(_env(tmp_path)) == [None, "5998"]


def _channel_up(name):
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(name)
    up = sock.waitForConnected(200)
    sock.abort()
    return up


def test_two_real_starts_one_window_and_a_hosted_one_beside_it(gui, tmp_path, monkeypatch):
    from nikshbridge.gui import one_window
    env = _env(tmp_path)
    monkeypatch.setenv("NIKSHBRIDGE_HOME", env["NIKSHBRIDGE_HOME"])
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "settings.json").write_text('{"parts": ["ssh"], "make_shortcut_first_run": false, "update_note": false}')
    first = subprocess.Popen([sys.executable, "-m", "nikshbridge"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        assert gui(lambda: first.poll() is not None or _channel_up(one_window.channel_name()), 90), "the first window opened no channel"
        assert first.poll() is None, first.stderr.read().decode(errors="replace")[-800:]
        began = time.monotonic()
        second = subprocess.run([sys.executable, "-m", "nikshbridge"], env=env, capture_output=True, timeout=60)
        assert second.returncode == 0 and time.monotonic() - began < 30 and first.poll() is None
        from nikshbridge.embed_client import NikShBridgeProcess
        hosted = NikShBridgeProcess.launch(None, env=env, timeout=90.0)      # (hosted: never counted, never blocked)
        try:
            assert hosted.is_running and first.poll() is None
        finally:
            hosted.close()
    finally:
        first.kill()                                 # (our own child, by its handle)
        first.wait(10)

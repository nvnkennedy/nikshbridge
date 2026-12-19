"""One window (item 35; the user's choice 18.12.): a second start of the desktop app on the same PC brings the open window forward and
ends; nothing opens twice and settings and saved sessions are written by one program only.

A local channel named after this Windows user's NikShBridge folder (``NIKSHBRIDGE_HOME`` moves it: two folders, two windows). A
NikShBridge hosted by another program (``--embed`` / ``--control``, embed_qt, embed_client) never gets here: it is never counted, never
blocked, and never blocks a standalone one."""
from __future__ import annotations

import getpass
import hashlib
import os

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from ..paths import state_dir

_WAIT_MS = 1000


def channel_name() -> str:
    try:
        who = getpass.getuser()
    except Exception:
        who = ""
    folder = os.path.normcase(os.path.abspath(state_dir()))
    return "nikshbridge-" + hashlib.sha1(f"{who}|{folder}".encode("utf-8")).hexdigest()[:16]


def already_running() -> bool:
    """Whether a window of this folder runs; if so it is asked to come forward (and may: this process lets it take the front)."""
    sock = QLocalSocket()
    sock.connectToServer(channel_name())
    if not sock.waitForConnected(_WAIT_MS):
        return False
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)     # (ASFW_ANY: the first window may come to the front)
        except Exception:
            pass
    sock.write(b"front\n")
    sock.flush()
    sock.waitForBytesWritten(_WAIT_MS)
    sock.disconnectFromServer()
    return True


class FirstWindow(QObject):
    """The open window's end of the channel: a second start asks, the window comes forward."""

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self.asked = 0
        server = self._server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.UserAccessOption)
        if not server.listen(channel_name()):
            QLocalServer.removeServer(channel_name())         # (one left by a program that ended without closing it)
            server.listen(channel_name())
        server.newConnection.connect(self._asked)

    def _asked(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)
            if sock.bytesAvailable():
                self._read(sock)

    def _read(self, sock) -> None:
        if b"front" in bytes(sock.readAll()):
            self.asked += 1
            self.to_front()

    def to_front(self) -> None:
        window = self._window
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()

    def close(self) -> None:
        self._server.close()

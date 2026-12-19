"""NikShBridge inside a host program under churn: the host's theme and
stylesheet switching, sessions opening and closing, output and log streams
coming in, the Split view and the Pinned tab, the widget itself coming and going.

One round in the suite; ``SHELLCENTRAL_SOAK=<rounds>`` runs as many as asked
for (and prints what it measured). What must hold: the process lives (a native
crash ends the run), no session, worker or Qt object piles up, and the native
stack stays far from its end.
"""

from __future__ import annotations

import ctypes
import os
import random
import sys
import threading
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QMainWindow, QVBoxLayout, QWidget  # noqa: E402

ROUNDS = int(os.environ.get("SHELLCENTRAL_SOAK") or 1)
MB = 1024 * 1024


def stack_used():
    """``(deepest use so far, size)`` of this thread's native stack in bytes, or
    None off Windows. Windows commits the stack page by page as it is used and
    never gives a page back: what is committed is the high-water mark."""
    if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 8:
        return None

    class Region(ctypes.Structure):
        _fields_ = [("base", ctypes.c_void_p), ("allocation", ctypes.c_void_p),
                    ("allocation_protect", ctypes.c_uint32), ("partition", ctypes.c_uint16),
                    ("size", ctypes.c_size_t), ("state", ctypes.c_uint32),
                    ("protect", ctypes.c_uint32), ("type", ctypes.c_uint32)]
    kernel = ctypes.WinDLL("kernel32")
    low, high = ctypes.c_size_t(), ctypes.c_size_t()
    kernel.GetCurrentThreadStackLimits(ctypes.byref(low), ctypes.byref(high))
    kernel.VirtualQuery.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    kernel.VirtualQuery.restype = ctypes.c_size_t
    at = low.value
    while at < high.value:
        region = Region()
        if not kernel.VirtualQuery(at, ctypes.byref(region), ctypes.sizeof(region)):
            return None
        if region.state == 0x1000 and not region.protect & 0x100:    # committed, no guard
            return high.value - at, high.value - low.value
        at += region.size
    return None


def threads_alive():
    """Running Python threads. (Before 3.12, a Qt thread that asked Python for
    its name leaves a record behind, a _DummyThread, when it ends.)"""
    return sum(1 for t in threading.enumerate() if not isinstance(t, threading._DummyThread))


def wait_until(predicate, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(20)
    return predicate()


HOST_LOOK = ("QWidget {{ background: {0}; color: {1}; font-size: {2}pt; }}\n"
             "QPushButton {{ border: 1px solid {1}; border-radius: 4px; padding: 3px; }}\n"
             "QCheckBox::indicator {{ width: {2}px; height: {2}px; border: 1px solid {1}; }}")
LOOKS = [HOST_LOOK.format("#101014", "#f4f4f8", 10), HOST_LOOK.format("#ffffff", "#101010", 11), ""]


@pytest.fixture()
def quiet_settings(qapp):
    from shellcentral.gui import settings, theme
    before, sheet = settings.load(), qapp.styleSheet()
    settings.save({"theme": "dark"})
    yield
    qapp.setStyleSheet(sheet)
    theme.set_active(None)
    settings.save(before)


@pytest.fixture()
def flooding(ssh_server):
    """A log command on the loopback server that never ends by itself: lines as
    fast as the link takes them, until the client closes the channel."""
    server = ssh_server.server
    real = server._run

    def run(channel, cmd):
        if "soak-flood" not in cmd:
            return real(channel, cmd)
        time.sleep(0.05)
        line = b"Dec 12 07:00:00 unit[42]: error: something failed; warning 17 of 20\r\n" * 20
        try:
            while not channel.closed:
                channel.sendall(line)
                time.sleep(0.002)
        except Exception:
            pass
    server._run = run
    return ssh_server


def open_session(central, server):
    return central.connect_ssh("127.0.0.1", port=server.port, username="u", password="good",
                               ignore_host_key=True)


@pytest.mark.parametrize("host_styles", ["application", "window"])
@pytest.mark.parametrize("theme_of_tool", ["own", "inherit"])
def test_soak_inside_a_host(qapp, quiet_settings, flooding, host_styles, theme_of_tool,
                            monkeypatch):
    from shellcentral.gui import NikShBridgeWidget, qtutil
    errors = []                          # what escapes a slot ends here
    monkeypatch.setattr(sys, "excepthook", lambda *exc: errors.append(repr(exc[1])))
    dice = random.Random(20261212)
    host = QMainWindow()
    page = QWidget()
    layout = QVBoxLayout(page)
    for i in range(10):
        layout.addWidget(QCheckBox(f"host {i}"))
    host.setCentralWidget(page)
    host.resize(1100, 760)
    host.show()
    styled = qapp if host_styles == "application" else host
    threads_before = threads_alive()
    slowest, grids = 0.0, 0
    try:
        for turn in range(ROUNDS):
            central = NikShBridgeWidget(page, theme="dark" if theme_of_tool == "own" else "inherit")
            layout.addWidget(central)
            sessions = [open_session(central, flooding) for _ in range(2)]
            sessions.append(central.open_local_terminal())
            assert wait_until(lambda both=sessions[:2]: all(s.state == "connected" for s in both))
            for session in sessions[:2]:
                logs = session.widget.logs_tab
                logs.cmd.setEditText("soak-flood")
                logs._start()
            for step in range(12):
                for session in sessions[:2]:
                    if session.state == "connected":
                        session.send("\x1b[31merror\x1b[0m row of output " * 60 + "\r\n")
                started = time.monotonic()
                styled.setStyleSheet(LOOKS[(turn + step) % len(LOOKS)])
                if theme_of_tool == "own":
                    central.set_theme(("light", "dark")[step % 2])
                elif step % 4 == 3:
                    central.set_theme("dark")        # a look of its own, and back
                    central.set_theme("inherit")
                slowest = max(slowest, time.monotonic() - started)
                if step % 3 == 0:
                    central.main_window.toggle_split()
                # pinned and unpinned, the grid coming and going with the setting
                window = central.main_window
                window.toggle_pin(dice.choice(sessions).widget)
                if step % 3 == 1:
                    central.apply_settings(
                        {"sessions_layout": dice.choice(("pinned", "compact", "auto"))})
                if window._grid is not None and step % 2:
                    window._grid.toggle_maximised(dice.choice(window._grid.sessions()))
                if step % 5 == 2:
                    gone = sessions.pop(dice.randrange(len(sessions)))
                    gone.close()
                    sessions.append(open_session(central, flooding))
                host.resize(900 + 40 * (step % 6), 600 + 30 * (step % 5))
                qt_pump(dice.choice((0, 5, 20)))
                grids += window._grid is not None
            central.apply_settings({"sessions_layout": "pinned"})    # it ends with some pinned
            for session in sessions:
                if not window.is_pinned(session.widget):
                    window.toggle_pin(session.widget)
            assert len(window._grid.sessions()) == 3
            if turn % 3 == 0:
                central.shutdown()                   # the three ways a host ends it
            elif turn % 3 == 1:
                styled.setStyleSheet(LOOKS[turn % 2])
            central.setParent(None)
            central.deleteLater()
            del central, window, sessions, session, logs, gone
            QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            qt_pump(10)
        assert qtutil.wait_for_teardowns(20)
        assert wait_until(lambda: not qtutil._PARKED), qtutil._PARKED
        assert wait_until(lambda: threads_alive() <= threads_before + 6), \
            [t.name for t in threading.enumerate()]
    finally:
        qapp.setStyleSheet("")
        host.deleteLater()
        qt_pump(20)
    assert errors == [] and grids
    used = stack_used()
    if ROUNDS > 1:
        print(f"\n{host_styles}/{theme_of_tool}: {ROUNDS} rounds, slowest restyle "
              f"{slowest * 1000:.0f} ms, stack {used and used[0] // 1024} of "
              f"{used and used[1] // 1024} KB")
    if used is not None:
        assert used[0] < 0.6 * used[1], f"{used[0]} of {used[1]} bytes of stack"

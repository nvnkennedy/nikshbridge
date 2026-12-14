"""Open, use and close, again and again, inside a host program: nothing may be left over. NIKSHBRIDGE_SOAK=100 for the long run before a release."""

import gc
import os
import subprocess
import threading
import time

import pytest
from PySide6.QtWidgets import QMainWindow

ROUNDS = int(os.environ.get("NIKSHBRIDGE_SOAK", "8"))


def children():
    """The PIDs of everything this process has started that still runs."""
    if os.name != "nt":
        done = subprocess.run(["pgrep", "-P", str(os.getpid())], stdout=subprocess.PIPE, text=True)
        return set(done.stdout.split())
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t), ("module", wintypes.DWORD),
                    ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD), ("name", ctypes.c_char * 260)]
    k = ctypes.WinDLL("kernel32")
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    for name in ("Process32First", "Process32Next", "CloseHandle"):
        getattr(k, name).argtypes = [ctypes.c_void_p, ctypes.POINTER(Entry)] if name != "CloseHandle" else [ctypes.c_void_p]
    snapshot, entry, found = k.CreateToolhelp32Snapshot(2, 0), Entry(), set()
    entry.size = ctypes.sizeof(Entry)
    more = k.Process32First(snapshot, ctypes.byref(entry))
    while more:
        if entry.parent == os.getpid():
            found.add(entry.pid)
        more = k.Process32Next(snapshot, ctypes.byref(entry))
    k.CloseHandle(snapshot)
    return found


@pytest.mark.parametrize("way", ["sessions", "window"])
def test_nothing_is_left_after_many_rounds(gui, ssh_session, way):
    from nikshbridge.gui.embed import NikShBridgeWidget
    from nikshbridge.gui.sessions import SessionStore

    def one_round(window):
        console = window.open_local_terminal()
        remote = window.open_session_config(dict(ssh_session), "good", "")
        assert gui(lambda: remote.handler is not None and hasattr(remote.sftp_page, "remote"), 30)
        remote._send(b"hello\r")
        assert gui(lambda: remote.term.screen.total_rows > 0)
        for page in (console, remote):
            window._close_session_widget(page)
        gui(lambda: False, 0.1)

    def host():
        frame = QMainWindow()
        widget = NikShBridgeWidget(frame)
        frame.setCentralWidget(widget)
        frame.resize(1000, 600)
        frame.show()
        return frame, widget

    others = children()                     # (what earlier tests of this process keep: a made-up adb server)

    def settled():
        from nikshbridge.gui import qtutil
        qtutil.wait_for_teardowns(10)
        gc.collect()
        gui(lambda: not children() - others, 15)
        return threading.active_count(), children() - others
    frame, widget = host()
    window = widget._win
    one_round(window)
    threads, left = settled()
    assert not left, f"left after the first round: {left}"
    began = time.monotonic()
    for _ in range(ROUNDS):
        if way == "window":
            widget.shutdown()
            frame.close()
            frame.deleteLater()
            frame, widget = host()
            window = widget._win
        one_round(window)
    now, left = settled()
    assert not left, f"left after {ROUNDS} rounds: {left}"
    assert now <= threads + 2, [t.name for t in threading.enumerate()]
    print(f"{ROUNDS} rounds, {(time.monotonic() - began) / ROUNDS:.1f} s each, threads {threads} -> {now}")
    widget.shutdown()
    frame.close()
    frame.deleteLater()
    for name in list(SessionStore().names()):
        SessionStore().delete(name)

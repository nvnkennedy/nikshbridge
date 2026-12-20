"""What 1.5.3's busy work leaves behind, and where it runs.

* A host bridge's half-second busy check kept running after its window had
  shut down: every bridge of an earlier test went on firing in the event loops
  of the later ones (20 of them at once, seen in one CI run).
* The window's list of command sources held the bridge itself, so the window
  kept it alive.
* The local terminal looked at the shell's programs once a second on a thread
  of its own, whether anyone asked or not. It now looks them up only when
  asked, at most every two seconds, on the GUI thread, and starts no thread
  for them.

(The test runs' crash in Qt's event loop was none of these: see
test_gc_guard.py, test_the_suite_collects_on_the_gui_thread_as_shell_central_does.)"""
from __future__ import annotations

import gc
import io
import threading
import time
import types

import pytest


def wait_until(predicate, timeout=10.0):
    from PySide6.QtCore import QEventLoop, QTimer
    if predicate():
        return True
    deadline = time.monotonic() + timeout
    loop, timer = QEventLoop(), QTimer()

    def look():
        if predicate() or time.monotonic() >= deadline:
            loop.quit()
    timer.timeout.connect(look)
    timer.start(15)
    loop.exec()
    timer.stop()
    return bool(predicate())


def _reaches(root, target, depth=4) -> bool:
    """Whether *target* can be reached from *root* through strong references
    (a few steps; classes, modules and module globals are not followed)."""
    seen, layer = {id(root)}, [root]
    for _ in range(depth):
        following = []
        for obj in layer:
            for ref in gc.get_referents(obj):
                if ref is target:
                    return True
                if (id(ref) in seen or isinstance(ref, (type, types.ModuleType))
                        or (isinstance(ref, dict) and "__builtins__" in ref)):
                    continue
                seen.add(id(ref))
                following.append(ref)
        layer = following
    return False


class _Out(io.RawIOBase):
    def writable(self):
        return True

    def write(self, data):
        return len(data)


@pytest.fixture()
def widget(qapp):
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil, settings
    from shellcentral.gui.embed import NikShBridgeWidget
    before = settings.load()
    w = NikShBridgeWidget()
    yield w
    w.shutdown()
    qtutil.wait_for_teardowns(10)
    settings.save(before)
    w.deleteLater()


def test_the_busy_check_stops_once_the_window_has_shut_down(widget):
    from shellcentral.gui.control import ControlBridge
    bridge = ControlBridge(widget, _Out())
    assert bridge._busy_timer.isActive()
    widget.shutdown()
    assert wait_until(lambda: not bridge._busy_timer.isActive(), 3)


def test_the_windows_command_sources_hold_the_bridge_weakly(widget):
    from shellcentral.gui.control import ControlBridge
    bridge = ControlBridge(widget, _Out())
    source = widget.main_window.command_sources[-1]
    assert not _reaches(source, bridge)
    assert source(object()) == []            # (a page with no run of its own)


def test_a_local_terminal_starts_no_thread_for_its_programs(qapp):
    """1.5.3 looked at the shell's programs once a second on a thread of its
    own. Only the threads a terminal had before 1.5.3 are started."""
    pytest.importorskip("pyte")
    from shellcentral.gui.local_terminal import LocalTerminalWidget
    before = {t.ident for t in threading.enumerate()}
    tab = LocalTerminalWidget()
    try:
        new = [t.name for t in threading.enumerate() if t.ident not in before]
        assert not [name for name in new if "program" in name], new
    finally:
        tab.close_session()
        tab.deleteLater()


class _Shell:
    """A shell that only counts how often its programs are asked for."""

    def __init__(self):
        self.asked = 0

    def programs(self):
        self.asked += 1
        return ["ping.exe"]

    def close(self):
        pass


def test_the_programs_are_looked_up_when_asked_at_most_every_two_seconds(qapp):
    pytest.importorskip("pyte")
    from shellcentral.gui.local_terminal import LocalTerminalWidget
    tab = LocalTerminalWidget()
    try:
        tab._stop_shell()                # (the real shell goes; a counting one comes)
        tab.shell = shell = _Shell()
        assert tab.programs_now() == ["ping.exe"] and shell.asked == 1
        assert tab.programs_now() == ["ping.exe"] and shell.asked == 1     # (2 s not yet)
        tab._programs_at -= tab._PROGRAMS_S
        assert tab.programs_now() == ["ping.exe"] and shell.asked == 2
    finally:
        tab.close_session()
        tab.deleteLater()
    assert tab.programs_now() == []      # (closed)


def test_the_tab_is_wired_to_no_destroyed_signal(qapp):
    """Nothing of the tab's own is connected to its `destroyed`."""
    pytest.importorskip("pyte")
    from PySide6.QtCore import SIGNAL
    from shellcentral.gui.local_terminal import LocalTerminalWidget
    tab = LocalTerminalWidget()
    try:
        assert tab.receivers(SIGNAL("destroyed(QObject*)")) == 0
        assert tab.receivers(SIGNAL("destroyed()")) == 0
    finally:
        tab.close_session()
        tab.deleteLater()

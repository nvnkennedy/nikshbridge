"""Python's garbage collector on the GUI thread only.

Python looks for reference cycles on whichever thread happens to allocate: here
often an SSH reader, an engine or an icon thread. What it finds it destroys on
that thread. PySide6 hands widgets over to the main thread for that, but not
other Qt objects: a QTimer, a QAction or a plain QObject dies on the worker, with
its timer still running or an event for it still queued on the GUI thread, and
the next one is an access violation. It depends on timing, so it looks like a
crash "sometimes" while output comes in.

:func:`install` switches the automatic collection off and runs the same
generations from a timer on the GUI thread. NikShBridge does that in every
process of its own (the desktop app, and ``--embed`` / ``--control``). In a host
program that has :class:`~shellcentral.gui.ShellCentralWidget` in its own process,
the collector is the host's: it calls :func:`install` itself, once its
QApplication exists, if it wants this too.
"""

from __future__ import annotations

import gc
import time

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer

_INTERVAL_MS = 250
# a full collection walks every object there is: at most this often, and never
# for more than about 1 % of the time
_FULL_EVERY_S = 20.0
_FULL_SHARE = 100.0

_collector = None


class _Collector(QObject):
    """Collects on the thread it lives on, as often as Python's thresholds say."""

    def __init__(self, parent):
        super().__init__(parent)
        self._was_enabled = gc.isenabled()
        self._full_after = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(_INTERVAL_MS)
        self._timer.timeout.connect(self.check)
        gc.disable()
        self._timer.start()

    def check(self) -> int:
        """Collect what is due; the generation collected, or -1."""
        if gc.isenabled():                # someone (a library) switched it on again
            gc.disable()
        young, middle, old = gc.get_count()
        most_young, most_middle, most_old = gc.get_threshold()
        if not most_young or young <= most_young:     # (0: switched off by the program)
            return -1
        if old > most_old and middle > most_middle:
            started = time.monotonic()
            if started >= self._full_after:
                gc.collect(2)
                took = time.monotonic() - started
                self._full_after = started + max(_FULL_EVERY_S, took * _FULL_SHARE)
                return 2
        generation = 1 if middle > most_middle else 0
        gc.collect(generation)
        return generation

    def stop(self) -> None:
        self._timer.stop()
        if self._was_enabled:
            gc.enable()


def install() -> bool:
    """Collect on the GUI thread only, from now until :func:`uninstall` or the
    end of the application. Call it on the GUI thread, with a QApplication;
    False (and nothing changes) elsewhere, or where the program switched the
    collector off itself (it has a guard of its own). Calling it again is
    harmless."""
    global _collector
    import shiboken6
    app = QCoreApplication.instance()
    if app is None or QThread.currentThread() != app.thread():
        return False
    if _collector is None or not shiboken6.isValid(_collector):
        if not gc.isenabled():
            return False                 # the program sees to it itself: left alone
        _collector = _Collector(app)
    return True


def uninstall() -> None:
    """Back to Python's own collection (if it was on)."""
    global _collector
    import shiboken6
    collector, _collector = _collector, None
    if collector is not None and shiboken6.isValid(collector):
        collector.stop()
        collector.deleteLater()

"""Waiting in a test as the program waits: in an event loop.

QTest.qWait hardly lets another Python thread run while it waits (a folder
upload of 0.5 s took 107 s in a test, and more on a slow machine): a test's
worker threads, the loopback server's among them, starved. ``pump`` waits in
a QEventLoop instead, which lets them run, and deletes what was deleteLater'd
meanwhile, as qWait does. Qt is imported on use: the module imports anywhere."""
from __future__ import annotations


def pump(ms: int) -> None:
    """Wait *ms* milliseconds, Qt's events handled meanwhile."""
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(max(0, int(ms)), loop.quit)
    loop.exec()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

"""Engines in a process of their own.

A connection's engine (SSH, serial) runs in a worker process. The window talks to it through
:class:`~nikshbridge.worker.client.Worker` and gets stand-ins (:class:`~nikshbridge.worker.wire.Remote`) that
are used like the objects themselves. A worker that crashes or hangs ends only its own session.
"""

from .client import Worker
from .wire import Remote, WorkerGone, beside

__all__ = ["Worker", "Remote", "WorkerGone", "beside"]

"""A job's result on its way when its page closed (a host saw "Internal C++ object
already deleted"): the worker had emitted before close_jobs disconnected it, and
the queued result still reached the closed page. It is dropped."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")


def test_a_result_on_its_way_when_the_page_closes_is_dropped(qapp):
    from PySide6.QtCore import QCoreApplication
    from shellcentral.gui import qtutil
    jobs, got, failed = set(), [], []
    thread = qtutil.run_job(jobs, lambda: 42, on_done=got.append, on_fail=failed.append)
    assert thread.wait(5000)             # finished: its result waits for the event loop
    qtutil.close_jobs(jobs)              # the page closes first
    for _ in range(5):
        QCoreApplication.processEvents()
    assert got == [] and failed == []


def test_a_failure_on_its_way_when_the_page_closes_is_dropped(qapp):
    from PySide6.QtCore import QCoreApplication
    from shellcentral.gui import qtutil
    jobs, failed = set(), []

    def boom():
        raise OSError("gone")
    thread = qtutil.run_job(jobs, boom, on_fail=failed.append)
    assert thread.wait(5000)
    qtutil.close_jobs(jobs)
    for _ in range(5):
        QCoreApplication.processEvents()
    assert failed == []


def test_a_result_of_a_page_still_open_arrives(qapp):
    from PySide6.QtCore import QCoreApplication
    from shellcentral.gui import qtutil
    jobs, got, bare = set(), [], []
    thread = qtutil.run_job(jobs, lambda: 42, on_done=got.append)
    other = qtutil.run_job(jobs, lambda: 7, on_done=lambda: bare.append(1))   # (a slot without it)
    assert thread.wait(5000) and other.wait(5000)
    for _ in range(5):
        QCoreApplication.processEvents()
    assert got == [42] and bare == [1]

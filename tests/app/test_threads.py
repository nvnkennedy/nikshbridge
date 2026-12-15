"""A thread of Qt that is dropped while it runs ends the whole program."""

import os
import threading

import pytest
import time


def test_the_servers_starter_is_kept_until_it_has_ended(gui, monkeypatch):
    """Its result arrives while its run() is still returning: dropped there, "QThread: Destroyed while thread is still running"."""
    from nikshbridge.adb.gui import devices, qtutil
    still_returning, go_on = threading.Event(), threading.Event()

    class Slow(qtutil.FunctionThread):
        def run(self):
            super().run()                       # (the result is on its way to the window now)
            still_returning.set()
            go_on.wait(10)
    monkeypatch.setattr(devices, "FunctionThread", Slow)
    monkeypatch.setattr(devices, "_start_server", lambda fetch: (True, ""))
    monkeypatch.setattr(devices._Tracker, "run", lambda self: time.sleep(0.05))
    watch, said = devices.DeviceWatch(fetch=False), []
    watch.server.connect(lambda state, _text: said.append(state))
    watch.start()
    assert gui(lambda: "ready" in said) and still_returning.is_set()
    kept = [t for t in qtutil._parked if isinstance(t, Slow)]
    assert len(kept) == 1 and kept[0].isRunning()
    go_on.set()
    assert gui(lambda: not [t for t in qtutil._parked if isinstance(t, Slow)])
    watch.stop()


def test_a_result_that_arrives_after_the_page_closed_is_dropped(gui):
    """The worker has sent it, the page closes before it is read: it used to reach the deleted page."""
    from nikshbridge.adb.gui import qtutil as adb_qtutil
    from nikshbridge.gui import qtutil
    for module, jobs in ((qtutil, set()), (adb_qtutil, [])):
        got = []
        job = module.run_job(jobs, lambda: 5, on_done=got.append)
        assert job.wait(5000)                   # sent, and not read yet
        module.close_jobs(jobs)
        gui(lambda: False, seconds=0.3)
        assert got == []
        module.run_job(jobs, lambda: 5, on_done=got.append)
        module.run_job(jobs, lambda: 6, on_done=lambda: got.append("no argument"))
        module.run_job(jobs, lambda: 1 / 0, on_fail=got.append)
        assert gui(lambda: len(got) == 3) and 5 in got and "no argument" in got


def test_the_program_waits_for_the_threads_of_the_adb_pages_too(gui):
    from nikshbridge.adb.gui import qtutil as adb_qtutil
    from nikshbridge.gui import qtutil
    go_on = threading.Event()
    job = adb_qtutil.run_job([], lambda: go_on.wait(10))
    assert gui(job.isRunning) and not qtutil.wait_parked(0.1)
    go_on.set()
    assert qtutil.wait_parked(10)


def test_a_note_is_taken_back_while_another_window_reads_it():
    from nikshbridge.adb import neighbours
    neighbours.say("restart", "on")
    path = neighbours._path("restart")
    reader = open(path, encoding="utf-8")
    threading.Timer(0.1, reader.close).start()
    neighbours.unsay("restart")
    assert not os.path.exists(path)


@pytest.mark.skipif(os.name != "nt", reason="Windows does not rename a folder with an open file in it")
def test_a_tools_folder_is_swapped_once_the_scanner_is_done_with_it(tmp_path):
    from nikshbridge.adb import toolsdl
    new, dest = tmp_path / "new", tmp_path / "tool"
    for folder in (new, dest):
        folder.mkdir()
        (folder / "adb.exe").write_text(folder.name, encoding="utf-8")
    scanner = open(dest / "adb.exe", encoding="utf-8")
    threading.Timer(0.5, scanner.close).start()
    toolsdl._swap_dir(str(new), str(dest))
    assert (dest / "adb.exe").read_text(encoding="utf-8") == "new"

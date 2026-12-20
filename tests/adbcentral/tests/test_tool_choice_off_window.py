"""1.7.0: which adb runs is never worked out by running adb on the window's
thread.  The first run of a copy just swapped in takes seconds on Windows
(another program sharing this PC's NikShBridge copies updated it), and a
device tab opening then held the whole window."""

import os
import pathlib
import threading
import time

import pytest

from adbcentral import tools, toolsdl


@pytest.fixture
def pc(monkeypatch, tmp_path):
    """No tools anywhere but where a test puts them, and no Settings path."""
    home = tmp_path / "home"
    (home / ".adbcentral").mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    for name in ("NIKSHBRIDGE_ADB", "NIKSHBRIDGE_SCRCPY", "NIKSHBRIDGE_AUTO_FETCH"):
        monkeypatch.delenv(name, raising=False)
    packages = tmp_path / "Packages"
    packages.mkdir()
    monkeypatch.setattr(tools, "_winget_package_roots", lambda: [str(packages)])
    monkeypatch.setattr(tools, "_on_path", lambda _name: None)
    monkeypatch.setattr(tools, "_sdk_candidates", lambda _name: [])
    monkeypatch.setattr(tools, "_bundled_candidates", lambda _name: [])
    settings = {}
    monkeypatch.setattr(tools, "_gui_setting", lambda name: settings.get(f"{name}_path"))
    monkeypatch.setattr(tools, "_gui_pinned", lambda name: bool(settings.get(f"{name}_pinned")))
    monkeypatch.setattr(tools, "_NOTES_LOGGED", set())
    monkeypatch.setattr(tools, "_VERSIONS", {})
    from adbcentral.gui import adb_path as adb_path_mod

    monkeypatch.setattr(adb_path_mod.settings_mod, "get",
                        lambda key, default=None: settings.get(key, default))
    tools.clear_tools_cache()
    yield settings
    tools.wait_choice_refresh(5.0)
    tools.clear_tools_cache()


@pytest.fixture
def asked(monkeypatch):
    """``adb version`` answers from the file's text, and says which thread ran it."""
    threads = []

    def output(path, timeout=15.0):
        threads.append(threading.current_thread())
        time.sleep(0.2)  # (the first run of a new copy: seconds on Windows)
        with open(path, encoding="utf-8") as fh:
            return f"Android Debug Bridge version 1.0.41\nVersion {fh.read().strip()}-12345\n"

    monkeypatch.setattr(tools, "_adb_version_output", output)
    return threads


def _file(path, text, later=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if later:
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + later * 1_000_000_000))
    return str(path)


def _on_a_worker(fn):
    out = []
    thread = threading.Thread(target=lambda: out.append(fn()))
    thread.start()
    thread.join(10)
    return out[0]


def _two_copies(pc, tmp_path):
    """The Settings one and NikShBridge's own, both 37.0.3."""
    from adbcentral.gui.adb_path import gui_adb_path

    mine = _file(tmp_path / "mine" / tools._exe("adb"), "37.0.3")
    own = pathlib.Path(toolsdl.adb_dir()) / tools._exe("adb")
    _file(own, "37.0.3")
    pc["adb_path"] = mine
    # the early start at launch finds it, on a thread of its own (a tie: the Settings one)
    assert _on_a_worker(gui_adb_path) == mine
    return mine, own


def test_a_copy_another_program_updated_is_not_run_on_the_window_thread(
        pc, asked, monkeypatch, tmp_path):
    from adbcentral.gui.adb_path import gui_adb_path

    mine, own = _two_copies(pc, tmp_path)
    asked.clear()
    # another program on this PC that uses NikShBridge's copies updates the own one
    own = _file(own, "37.0.4\n", later=5)
    monkeypatch.setattr(tools, "_CHOICE_TTL_S", 0.0)  # (the tab opens a minute later)
    assert gui_adb_path() == mine  # a device tab opens: the window's thread
    assert threading.main_thread() not in asked
    # the new copy is read on a thread of its own, and runs from then on
    until = time.monotonic() + 10
    while gui_adb_path() != own and time.monotonic() < until:
        time.sleep(0.02)
    assert gui_adb_path() == own
    assert asked and threading.main_thread() not in asked


def test_a_copy_that_is_gone_is_not_handed_out(pc, asked, monkeypatch, tmp_path):
    """The one chosen before was removed (winget took away its old release):
    the window waits for the answer rather than name a file that is not there."""
    from adbcentral.gui.adb_path import gui_adb_path

    mine, own = _two_copies(pc, tmp_path)
    _file(own, "37.0.4\n", later=5)
    os.remove(mine)
    monkeypatch.setattr(tools, "_CHOICE_TTL_S", 0.0)
    assert gui_adb_path() == str(own)


def test_after_its_own_update_the_window_thread_runs_no_adb_version(
        pc, asked, monkeypatch, tmp_path):
    """NikShBridge's own update (on a worker) reads the new copy's release
    there: the next device tab gets the new copy at once."""
    from adbcentral.gui.adb_path import gui_adb_path

    mine, own = _two_copies(pc, tmp_path)

    def download(current, on_progress, stop_if_in_use):
        return _file(own, "37.0.4\n", later=5)

    monkeypatch.setattr(toolsdl, "auto_update_enabled", lambda: (True, None))
    monkeypatch.setattr(toolsdl, "winget_exe", lambda: None)
    monkeypatch.setattr(toolsdl, "adb_download_supported", lambda: True)
    monkeypatch.setattr(toolsdl, "_newest_by_source",
                        lambda tool, latest=None, automatic=False: ({"google": "37.0.4"}, {}))
    monkeypatch.setattr(toolsdl, "_download_adb_live", download)
    monkeypatch.setattr(toolsdl, "_write_update_state", lambda results: None)
    done = _on_a_worker(lambda: toolsdl.auto_update(force=True, tools=("adb",)))
    assert done["results"]["adb"]["state"] == "updated"
    asked.clear()
    monkeypatch.setattr(tools, "_CHOICE_TTL_S", 0.0)
    assert gui_adb_path() == str(own)
    assert threading.main_thread() not in asked


def test_a_settings_change_is_answered_at_once(pc, asked, tmp_path):
    """Only a copy changed on disk is looked at again later: a new Settings
    path is a new question, answered before the window goes on."""
    from adbcentral.gui.adb_path import gui_adb_path

    mine, own = _two_copies(pc, tmp_path)
    newer = _file(tmp_path / "newer" / tools._exe("adb"), "37.0.9")
    pc["adb_path"] = newer
    assert gui_adb_path() == newer


def test_a_worker_still_waits_for_the_answer(pc, asked, monkeypatch, tmp_path):
    """Off the window's thread (a device tab's connect, the early start) the
    copy that runs is worked out before the answer, as before."""
    from adbcentral.gui.adb_path import gui_adb_path

    mine, own = _two_copies(pc, tmp_path)
    own = _file(own, "37.0.4\n", later=5)
    monkeypatch.setattr(tools, "_CHOICE_TTL_S", 0.0)
    assert _on_a_worker(gui_adb_path) == own

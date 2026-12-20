"""The first device opened after adb or scrcpy was updated: the window reads no release of the new copies itself.

A device tab asks which adb to give its connection (gui_adb_path), on the window's thread. With two copies of NikShBridge's own
(winget's and the tools folder's) the newer release wins, read from each executable (`adb version`) and kept until a file changes.
An update changes one: the next look ran the freshly swapped adb on the window thread, and the first run of a new executable takes
seconds on Windows - a window that stopped for ~20 s while a phone opened (20.12., a real phone). The update reads them itself now,
on its own thread."""

import threading

import pytest


@pytest.fixture
def two_copies(tmp_path, monkeypatch):
    """winget's adb 37.0.3 and the tools folder's, which the update makes 37.0.4; every `adb version` noted with its thread."""
    from nikshbridge.adb import tools, toolsdl
    winget, own = tmp_path / "winget" / "adb.exe", tmp_path / "tools" / "adb.exe"
    for path in (winget, own):
        path.parent.mkdir()
        path.write_bytes(b"37.0.3")
    monkeypatch.delenv("NIKSHBRIDGE_ADB", raising=False)
    monkeypatch.delenv("NIKSHBRIDGE_AUTO_FETCH", raising=False)
    monkeypatch.setattr(tools, "_nikshbridge_copies",
                        lambda name: [(str(winget), "winget"), (str(own), "nikshbridge")] if name == "adb" else [])
    monkeypatch.setattr(tools, "_VERSIONS", {})
    monkeypatch.setattr(tools, "_CACHE", {})
    monkeypatch.setattr(tools, "_CHOICE_TTL_S", 0.0)    # (the phone is opened a minute after the update, as on 20.12.)
    reads = []

    def version_output(exe, timeout=15.0):
        reads.append(threading.current_thread() is threading.main_thread())
        with open(exe, "rb") as fh:
            return f"Android Debug Bridge version 1.0.41\nVersion {fh.read().decode()}-12345678\n"
    monkeypatch.setattr(tools, "_adb_version_output", version_output)

    def update_tool(tool, **_kw):
        own.write_bytes(b"37.0.4")          # the new release in its place: another size and time
        return {"tool": tool, "state": "updated", "updated": True, "before": "37.0.3", "after": "37.0.4", "path": str(own)}
    monkeypatch.setattr(toolsdl, "update_tool", update_tool)
    return {"winget": str(winget), "own": str(own), "reads": reads}


def test_after_an_update_the_window_runs_no_adb_to_choose_one(two_copies):
    from nikshbridge.adb import toolsdl
    from nikshbridge.adb.gui.adb_path import gui_adb_path
    assert gui_adb_path() == two_copies["winget"]          # (37.0.3 both: winget's wins a tie)
    reads = two_copies["reads"]
    reads.clear()
    done = {}
    worker = threading.Thread(target=lambda: done.update(toolsdl.auto_update(force=True, tools=("adb",))))
    worker.start()
    worker.join(30)
    assert done["results"]["adb"]["updated"]
    assert gui_adb_path() == two_copies["own"], "the new release is not the one that runs"
    assert True not in reads, "the window thread ran adb to read a release"
    assert reads, "nobody read the new copy's release"

"""A device opened after another program updated the adb that NikShBridge shares: the window runs no adb to choose one.

A device tab asks which adb its connection gets (gui_adb_path), on the window's thread. With two copies of NikShBridge's own
(winget's and the tools folder's) the newer release wins, read from each executable (`adb version`) and kept until a file changes.
NikShBridge's own update reads the new copy on its own thread; a copy another program swapped in (ADB Central's or winget's update
of the shared copy) was read on the window thread when a device opened - and the first start of a new executable takes seconds
on Windows (20.12., a real phone: the window stood ~20 s). ADB Central 1.7.0: the window keeps the copy it knows and the new one is
read on a thread of its own."""

import threading
import time

import pytest


@pytest.fixture
def two_copies(tmp_path, monkeypatch):
    """winget's adb 37.0.3 and the tools folder's; every `adb version` noted with its thread."""
    from nikshbridge.adb import tools
    winget, own = tmp_path / "winget" / "adb.exe", tmp_path / "tools" / "adb.exe"
    for path in (winget, own):
        path.parent.mkdir()
        path.write_bytes(b"37.0.3")
    monkeypatch.delenv("NIKSHBRIDGE_ADB", raising=False)
    monkeypatch.setattr(tools, "_nikshbridge_copies",
                        lambda name: [(str(winget), "winget"), (str(own), "nikshbridge")] if name == "adb" else [])
    monkeypatch.setattr(tools, "_VERSIONS", {})
    monkeypatch.setattr(tools, "_CACHE", {})
    monkeypatch.setattr(tools, "_CHOICE_TTL_S", 0.0)    # (the phone is opened a while after the update)
    reads = []

    def version_output(exe, timeout=15.0):
        reads.append(threading.current_thread() is threading.main_thread())
        time.sleep(0.2)                                # (a new executable's first start is slow)
        with open(exe, "rb") as fh:
            return f"Android Debug Bridge version 1.0.41\nVersion {fh.read().decode()}-12345678\n"
    monkeypatch.setattr(tools, "_adb_version_output", version_output)
    return {"winget": str(winget), "own": str(own), "reads": reads}


def test_a_copy_another_program_swapped_in_is_not_run_on_the_window_thread(two_copies):
    from nikshbridge.adb.gui.adb_path import gui_adb_path
    worker = threading.Thread(target=gui_adb_path)     # (NikShBridge's own look at its start, on a thread)
    worker.start()
    worker.join(10)
    reads = two_copies["reads"]
    reads.clear()
    with open(two_copies["own"], "wb") as fh:          # another program puts 37.0.4 in its place
        fh.write(b"37.0.4")
    assert gui_adb_path() == two_copies["winget"], "the window waited for the new copy instead of keeping the one it knew"
    assert True not in reads, "the window thread ran adb to read a release"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and gui_adb_path() != two_copies["own"]:
        time.sleep(0.05)
    assert gui_adb_path() == two_copies["own"], "the new release never came into use"
    assert True not in reads, "the window thread ran adb to read a release"

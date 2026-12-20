"""The tests' own check that no adb program was left running counts a process as theirs only while its number still belongs to it.

test_open_and_close_twenty_times failed on CI's Windows 3.14 (20.12.): "still running: [5552]" - the launcher of a call whose own
process was gone, 20 s and more later. A launcher does not outlive its child that long: Windows had given the number to another
process. The check looked at numbers alone."""

import os
import subprocess
import sys

import pytest

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "adbcentral", "tests"))

from fakedevice import FakeDevice  # noqa: E402
import fakedevice  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows hands a number on at once; elsewhere it comes round late")


def _device_with_call(folder, pid, born_then):
    device = FakeDevice.__new__(FakeDevice)
    device.folder = str(folder)
    calls = folder / "calls"
    calls.mkdir(parents=True)
    import json
    (calls / "1-1.json").write_text(json.dumps({"pid": pid, "ppid": pid, "pid_born": born_then, "ppid_born": born_then,
                                                "args": ["wait-for-device"], "all": []}))
    return device


@pytest.fixture
def other_process():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield proc
    proc.kill()                          # (ours, by its handle)
    proc.wait(10)


def test_a_number_another_process_has_now_is_not_a_leftover(tmp_path, other_process):
    device = _device_with_call(tmp_path, other_process.pid, fakedevice.born(other_process.pid) - 10_000_000)   # (born a second earlier)
    assert device.left_running() == []


def test_the_same_process_still_running_is_one(tmp_path, other_process):
    device = _device_with_call(tmp_path, other_process.pid, fakedevice.born(other_process.pid))
    assert device.left_running() == [other_process.pid]

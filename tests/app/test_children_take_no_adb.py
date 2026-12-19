"""The PC's adb stays out of a test run started without tools/run_tests.py too (pytest on one folder or file): ADB Central found its tests
reaching the developer's adb server, with the phone (fd6f6bf, 19.12.). The PC's adb here: stand-ins that are never run (pc_adb.py)."""
import os

import pytest

from conftest import ROOT
from pc_adb import adb_of_this_pc, adb_taken


@pytest.mark.parametrize("suite", ["tests/app", "tests/shellcentral/tests", "tests/adbcentral/tests"])
def test_a_suite_started_without_run_tests_hides_this_pcs_adb(suite, tmp_path, monkeypatch):
    """Winget's folder of the machine is not moved for pytest's own process (ProgramFiles names the shells the console tests start); a
    NikShBridge a test starts is kept from it (pc_adb.no_adb_of_this_pc)."""
    adb_of_this_pc(tmp_path, monkeypatch, machine=False)
    folder = os.path.join(ROOT, *suite.split("/"))
    assert adb_taken(dict(os.environ), f"import sys; sys.path.insert(0, {folder!r})", "import conftest") == [None, "5999"]

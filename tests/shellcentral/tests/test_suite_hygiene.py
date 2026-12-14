"""The test suite itself: what a run leaves behind on the developer's PC."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_a_run_leaves_no_test_home_in_the_temporary_folder(tmp_path):
    """conftest gives each run a home of its own in the temporary folder: every
    run left it there (the developer's temporary folder held dozens)."""
    temp = tmp_path / "temp"
    temp.mkdir()
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
    # conftest is loaded, its home made; no test runs (pytest's exit code 5)
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          "tests/test_suite_hygiene.py", "-k", "no_test_has_this_name"],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 5, out.stdout + out.stderr
    left = [p.name for p in temp.iterdir() if p.name.startswith("shellcentral-tests-")]
    assert not left


@pytest.mark.skipif(os.name != "nt", reason="Windows' AppData folders")
def test_the_test_home_has_the_appdata_folders_windows_looks_for(tmp_path):
    """Windows finds AppData as %USERPROFILE%\\AppData\\...; the test home had
    none, the lookup came back empty, and PowerShell started by a test wrote
    Microsoft\\Windows\\PowerShell\\ModuleAnalysisCache into its working folder
    (the checkout)."""
    command = "[Environment]::GetFolderPath('LocalApplicationData')"
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                         cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    found = out.stdout.strip()
    assert found, out.stderr
    assert os.path.normcase(found).startswith(os.path.normcase(os.environ["USERPROFILE"]))

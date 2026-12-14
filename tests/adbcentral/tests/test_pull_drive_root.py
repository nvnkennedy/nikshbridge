"""A pull into the root of a drive (E:\\x): adb on Windows cannot create
anything there ("cannot create file/directory 'E:\\pdf_Handler': No such file
or directory"), so the copy goes into a folder of its own on that drive and is
moved into place.  The "root" here is a folder the test names one."""
import io
import os

import pytest

import adbcentral.core as core
from adbcentral import ADBConfig, ADBHandler
from adbcentral.exceptions import ADBTransferError


class _Pull:
    """A fake ``adb pull`` (as ``subprocess.Popen``): writes what the copy
    leaves at the target it was given, or fails with adb's words."""

    def __init__(self, *, folder=False, fail=None):
        self.folder, self.fail, self.targets = folder, fail, []

    def __call__(self, cmd, **kwargs):
        target = cmd[-1]
        self.targets.append(target)
        if self.fail is None:
            if self.folder:
                os.makedirs(target)
                with open(os.path.join(target, "pdf_Handler.py"), "w") as fh:
                    fh.write("print('hi')")
            else:
                with open(target, "w") as fh:
                    fh.write("data")
            self.lines, self.returncode = ["1 file pulled, 0 skipped."], 0
        else:
            self.lines, self.returncode = [self.fail], 1
        self.stdout = io.StringIO("".join(line + "\n" for line in self.lines))
        return self

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        pass

    kill = terminate


@pytest.fixture
def root(tmp_path, monkeypatch, fake_adb):
    drive = tmp_path / "E"
    drive.mkdir()
    monkeypatch.setattr(core, "_DRIVE_ROOT_STAGING", True)
    monkeypatch.setattr(core, "_in_drive_root",
                        lambda path: os.path.dirname(os.path.abspath(path)) == str(drive))
    return drive


def _left(drive):
    return sorted(n for n in os.listdir(drive) if n.startswith(".nikshbridge-pull-"))


def test_a_folder_pulled_into_a_drive_root_arrives_there(root, monkeypatch):
    adb = _Pull(folder=True)
    monkeypatch.setattr(core.subprocess, "Popen", adb)
    final = root / "pdf_Handler"
    result = ADBHandler(ADBConfig(serial="x")).pull("/tmp/pdf_Handler", str(final))
    assert (final / "pdf_Handler.py").read_text() == "print('hi')"
    assert adb.targets[0] != str(final)  # adb was never asked to create it in the root
    assert result.dest == str(final) and _left(root) == []


def test_a_file_pulled_into_a_drive_root_replaces_one_there(root, monkeypatch):
    monkeypatch.setattr(core.subprocess, "Popen", _Pull())
    final = root / "pdf_Handler.exe"
    final.write_text("old")
    ADBHandler(ADBConfig(serial="x")).pull("/tmp/pdf_Handler/pdf_Handler.exe", str(final))
    assert final.read_text() == "data" and _left(root) == []


def test_a_failed_pull_leaves_nothing_in_the_root(root, monkeypatch):
    monkeypatch.setattr(core.subprocess, "Popen", _Pull(
        fail="adb: error: failed to stat remote object '/tmp/gone': No such file or directory"))
    with pytest.raises(ADBTransferError) as failed:
        ADBHandler(ADBConfig(serial="x")).pull("/tmp/gone", str(root / "gone"))
    assert "failed to stat remote object" in str(failed.value)
    assert ".nikshbridge-pull-" not in str(failed.value)
    assert os.listdir(root) == []


def test_a_pull_into_a_folder_is_left_as_it_was(root, monkeypatch):
    adb = _Pull()
    monkeypatch.setattr(core.subprocess, "Popen", adb)
    inside = root / "project"
    inside.mkdir()
    ADBHandler(ADBConfig(serial="x")).pull("/tmp/a.py", str(inside / "a.py"))
    assert adb.targets == [str(inside / "a.py")]


@pytest.mark.parametrize("path, expected", [
    ("E:\\pdf_Handler", True), ("E:\\project\\pdf_Handler", False),
    ("\\\\server\\share\\x", True), ("\\\\server\\share\\dir\\x", False),
])
def test_what_counts_as_a_drive_root(path, expected):
    if os.name != "nt":
        pytest.skip("Windows paths")
    assert core._in_drive_root(path) is expected


def test_a_root_that_takes_no_files_fails_at_once_naming_it(root, monkeypatch):
    """A standard user may make folders in C:\ but no files: the whole copy
    went into the folder of its own and only the move out failed, naming that
    folder.  Now it is asked first, and no adb pull runs."""
    pull = _Pull()
    monkeypatch.setattr(core.subprocess, "Popen", pull)
    real = core.tempfile.mkstemp if hasattr(core, "tempfile") else None
    import tempfile

    def no_files(*a, **k):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(tempfile, "mkstemp", no_files)
    with pytest.raises(ADBTransferError) as failed:
        ADBHandler(ADBConfig(serial="x")).pull("/tmp/pdf_Handler", str(root / "pdf_Handler"))
    assert f"cannot create files in {root}" in str(failed.value)
    assert ".nikshbridge-pull-" not in str(failed.value)
    assert pull.targets == [] and os.listdir(root) == []
    assert real is None or real is not no_files


def test_into_the_root_itself_an_error_names_its_files_with_one_separator(root, monkeypatch):
    monkeypatch.setattr(core.subprocess, "Popen", _Pull(fail="adb: error: no space left"))
    calls = []
    real = core.ADBHandler._transfer

    def transfer(self, direction, remote, local, *a, **k):
        calls.append(local)
        raise ADBTransferError(f"adb pull failed: cannot write {os.path.join(local, 'big.bin')}")

    monkeypatch.setattr(core.ADBHandler, "_transfer", transfer)
    with pytest.raises(ADBTransferError) as failed:
        ADBHandler(ADBConfig(serial="x")).pull("/sdcard/big.bin", str(root))
    message = str(failed.value)
    assert message.endswith(os.path.join(str(root), "big.bin"))
    assert os.sep + os.sep not in message.replace("\\?\\", "")
    assert real is not transfer

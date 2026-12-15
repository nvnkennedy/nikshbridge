"""A copy this PC itself refuses: the reason is this PC's, never the device's."""
import os

import pytest

from adbcentral import folder_copy
from adbcentral.copy_reasons import IN_USE, is_here, look_here, plain_reason, reason_kind, refused_files

windows = pytest.mark.skipif(os.name != "nt", reason="a file is held open by another program")


@pytest.fixture
def held(tmp_path):
    """A file open without sharing, as Windows has NTUSER.DAT."""
    import ctypes
    from ctypes import wintypes

    path = tmp_path / "NTUSER.DAT"
    path.write_bytes(b"x" * 500)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle not in (None, wintypes.HANDLE(-1).value)
    yield str(path)
    k32.CloseHandle(handle)


# What adb's versions say of a file that is open without sharing.
PUSH = ("adb: error: opening '{}' locally failed: No such file or directory",
        "adb: error: failed to read all of '{}': Permission denied",
        "adb: error: cannot stat '{}': No such file or directory")


@windows
@pytest.mark.parametrize("said", PUSH)
def test_a_file_in_use_is_not_a_missing_folder_on_the_device(held, said):
    words = look_here(said.format(held))
    assert plain_reason(words, "push", "/sdcard/Recordings/NTUSER.DAT") == IN_USE
    assert words.startswith(said.format(held))  # adb's own words stay


@windows
def test_a_pull_onto_a_file_in_use(held):
    for said in (f"adb: error: cannot create '{held}': No such file or directory",
                 f"adb pull failed: cannot put NTUSER.DAT in {os.path.dirname(held)} (Access is denied)"):
        assert plain_reason(look_here(said, held), "pull", "/sdcard/NTUSER.DAT") == IN_USE


@pytest.mark.parametrize("said", PUSH + ("Local path does not exist: {}",))
def test_a_file_that_is_really_gone(tmp_path, said):
    words = look_here(said.format(tmp_path / "gone.txt"))
    assert plain_reason(words, "push", "/sdcard/x/gone.txt") == "it is not there on this PC any more"


def test_a_pull_into_a_folder_that_is_not_there(tmp_path):
    words = look_here(f"adb: error: cannot create file/directory '{tmp_path / 'no' / 'a.txt'}': "
                      "No such file or directory")
    assert plain_reason(words, "pull", "/sdcard/a.txt") == "the folder is not there on this PC"
    assert os.listdir(tmp_path) == []


def test_nobody_looked_or_it_is_over_says_no_wrong_place(tmp_path):
    path = tmp_path / "fine.txt"
    path.write_text("x")
    for said in PUSH:
        assert look_here(said.format(path)) == said.format(path)
        assert plain_reason(said.format(path), "push", "/sdcard/x/fine.txt") == "this PC could not read it"
    said = f"adb: error: cannot create '{path}': No such file or directory"
    assert plain_reason(said, "pull", "/sdcard/fine.txt") == "this PC could not write it"


def test_adb_is_right_about_a_full_drive_here():
    said = "adb: error: cannot write 'C:\\x\\a.mp4': No space left on device"
    assert look_here(said) == said
    assert plain_reason(said, "pull", "/sdcard/a.mp4") == "no space left on this PC"


def test_the_devices_words_are_left_alone():
    for said in ("adb: error: failed to stat remote object '/sdcard/a': No such file or directory",
                 "adb: error: failed to copy '/sdcard/a' to 'C:\\a': remote open failed: Permission denied",
                 "adb: error: failed to copy 'a' to '/x/a': remote couldn't create file: No such file or directory"):
        assert not is_here(said) and look_here(said) == said


def test_a_path_in_a_line_about_this_pc_is_no_reason():
    assert reason_kind("adb: error: opening 'C:\\unauthorized\\a' locally failed: Bad thing") == ""
    assert reason_kind("Local path does not exist: C:\\permission denied\\a") == "missing"


def test_files_with_different_reasons_get_no_common_one():
    said = ("ADBTransferError: 3 of 5 files were copied, 2 were not:\n"
            f"  a: adb: error: opening 'C:\\a' locally failed: No such file or directory (on this PC: {IN_USE})\n"
            "  b: adb: error: opening 'C:\\b' locally failed: No such file or directory "
            "(on this PC: it is not there on this PC any more)")
    assert plain_reason(said, "push", "/sdcard/x") == "3 of 5 files copied, 2 not (the log names them)"
    assert [why for _name, why in refused_files(said, "push", "/sdcard/x")] == [
        IN_USE, "it is not there on this PC any more"]


def test_a_name_that_begins_like_another_gets_its_own_words():
    said = "adb: error: failed to copy '/sdcard/log.1' to 'C:\\log.1': remote open failed: Permission denied"
    assert folder_copy._words_for(said, "/sdcard/log") == ""
    assert folder_copy._words_for(said, "/sdcard/log.1") == said


@windows
def test_a_folder_moves_around_a_file_in_use(held, tmp_path):
    from adbcentral.core import _move_into_place

    src = tmp_path / "stage"
    src.mkdir()
    for name in ("a.txt", "NTUSER.DAT", "z.txt"):
        (src / name).write_text("new")
    stuck = _move_into_place(str(src), str(tmp_path))
    assert list(stuck) == [held]
    assert (tmp_path / "a.txt").read_text() == (tmp_path / "z.txt").read_text() == "new"


def test_the_first_files_in_use_do_not_cost_the_rest_of_the_folder(tmp_path, monkeypatch):
    """adb makes a folder with the first file pushed into it: when this PC
    refuses that one, the next one makes it."""
    for name in ("a.txt", "b.txt", "c.txt", "d.txt"):
        (tmp_path / name).write_text("x")
    monkeypatch.setattr(folder_copy, "look_here",
                        lambda words: f"{words} (on this PC: {IN_USE})" if is_here(words) else words)
    arrived = []

    class Result:
        ok, stderr = False, ""

        def __init__(self, stdout):
            self.stdout = stdout

    class Handler:
        def _run(self, args, **_kw):
            if args[0] != "push":
                return Result("")
            if args[-1].endswith("/") and not arrived:
                return Result("adb: error: target '/sdcard/f/' is not a directory")
            out = []
            for source in args[1:-1]:
                if source.endswith(("a.txt", "b.txt")):
                    out.append(f"adb: error: opening '{source}' locally failed: No such file or directory")
                else:
                    arrived.append(os.path.basename(source))
                    out.append(f"{source}: 1 file pushed, 0 skipped.")
            return Result("\n".join(out))

    tree = folder_copy.local_tree(str(tmp_path))
    got, refused, ended = folder_copy.finish_push(Handler(), str(tmp_path), "/sdcard/f", tree, failed=True)
    assert arrived == ["c.txt", "d.txt"] and set(got) == {"c.txt", "d.txt"} and not ended
    assert {name: plain_reason(words, "push", "/sdcard/f/" + name) for name, words in refused.items()} == {
        "a.txt": IN_USE, "b.txt": IN_USE}

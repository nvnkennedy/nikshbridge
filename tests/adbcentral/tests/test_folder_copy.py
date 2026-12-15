"""What adb leaves out of a folder is copied by name: one refused file, a name
Windows cannot store or a long path does not cost the files after it.

``_Device`` stands in for a handler's ``_run``: it answers ``pull``, ``push``,
``ls`` and the shell from a dict, as adb does."""
import os
import posixpath
import re
import shlex
import types

import pytest

from adbcentral import folder_copy as fc
from adbcentral.core import _windows_file_name


class _Device:
    def __init__(self, files, *, locked=(), shell=True, dies=False):
        self.files, self.locked, self.shell, self.dies = dict(files), set(locked), shell, dies
        self.calls = []

    def _run(self, args, **_kw):
        self.calls.append(args)
        verb = args[0]
        code, out = getattr(self, "_" + verb)(args[1:])
        return types.SimpleNamespace(ok=code == 0, stdout=out, stderr="")

    def _shell(self, args):
        if not self.shell:
            return 127, ""
        folder = re.match(r"cd (\S+)/ ", args[0])
        if not folder:
            return 0, ""
        at = folder.group(1) + "/"
        inner = {p[len(at):]: n for p, n in self.files.items() if p.startswith(at)}
        dirs = {name[:i] for name in inner for i, c in enumerate(name) if c == "/"}
        return 0, "\n".join([f"{n} ./{p}" for p, n in inner.items()] + ["@@D", "."]
                            + [f"./{d}" for d in dirs] + ["@@E", ""])

    def _ls(self, args):
        rows, seen = [], set()
        for path, size in self.files.items():
            if path.startswith(args[0]):
                head, _sep, rest = path[len(args[0]):].partition("/")
                if head not in seen:
                    seen.add(head)
                    rows.append(f"{0o40755 if rest else 0o100644:08x} {size:08x} 655a0000 {head}")
        return 0, "\n".join(rows)

    def _refuse(self, source, target, why):
        return f"adb: error: failed to copy '{source}' to '{target}': remote {why}"

    def _pull(self, args):
        if self.dies:
            return 1, "adb: error: connect failed: device offline"
        *sources, target = args
        out, code = [], 0
        for source in sources:
            path = os.path.join(target, posixpath.basename(source)) if os.path.isdir(target) else target
            if source in self.locked:
                open(path, "wb").close()
                out.append(self._refuse(source, path, "open failed: Permission denied"))
                code = 1
                continue
            with open(path, "wb") as fh:
                fh.write(b"x" * self.files[source])
        return code, "\n".join(out)

    def _push(self, args):
        *sources, target = args
        out, code = [], 0
        for source in sources:
            path = target + re.split(r"[\\/]", source)[-1] if target.endswith("/") else target
            if path in self.locked or posixpath.dirname(path) in self.locked:
                out.append(self._refuse(source, path, "couldn't create file: Permission denied"))
                code = 1
            else:
                self.files[path] = os.path.getsize(source)
        return code, "\n".join(out + [f"{len(sources)} files pushed, 0 skipped."])


def _pull(device, tmp_path, *, stored=_windows_file_name, said="", old=()):
    tree = fc.device_tree(device, "/sdcard/rec")
    place = tmp_path / "rec"
    place.mkdir(exist_ok=True)
    before = {os.path.normcase(fc.long_path(str(place / name))) for name in old}
    result = fc.finish_pull(device, "/sdcard/rec", str(place), tree, stored=stored, said=said,
                            written=lambda p: os.path.normcase(p) not in before)
    return result, fc.local_tree(str(place)).files


@pytest.mark.parametrize("shell", [True, False])
def test_one_refused_file_does_not_stop_the_others(tmp_path, shell):
    device = _Device({f"/sdcard/rec/{n}.txt": 10 for n in "abcd"}, locked=["/sdcard/rec/b.txt"],
                     shell=shell)
    (got, refused, ended), here = _pull(device, tmp_path)
    assert len(got) == 3 and not ended
    assert list(refused) == ["b.txt"] and "Permission denied" in refused["b.txt"]
    assert here == {"a.txt": 10, "c.txt": 10, "d.txt": 10}  # no empty b.txt is left


def test_what_adb_refused_already_is_not_asked_again(tmp_path):
    device = _Device({"/sdcard/rec/a.txt": 1, "/sdcard/rec/b.txt": 2})
    said = "adb: error: failed to copy '/sdcard/rec/./b.txt' to 'x': remote open failed: Permission denied"
    (_got, refused, _ended), here = _pull(device, tmp_path, said=said)
    assert list(refused) == ["b.txt"] and here == {"a.txt": 1}
    assert not any("/sdcard/rec/b.txt" in call for call in device.calls if call[0] == "pull")


def test_names_windows_cannot_store_get_one_it_can(tmp_path):
    device = _Device({"/sdcard/rec/log_16:51:24.txt": 30, "/sdcard/rec/x|y/a.txt": 5,
                      "/sdcard/rec/Readme.txt": 1, "/sdcard/rec/README.txt": 2})
    (got, refused, _ended), here = _pull(device, tmp_path)
    assert not refused and len(got) == 4
    assert here == {"log_16_51_24.txt": 30, "x_y/a.txt": 5, "README.txt": 2, "Readme (2).txt": 1}


def test_a_long_path_arrives(tmp_path):
    name = "/".join(["a folder with quite a long name %d" % i for i in range(9)]) + "/f.txt"
    device = _Device({"/sdcard/rec/" + name: 7})
    (got, refused, _ended), here = _pull(device, tmp_path)
    assert not refused and here == {name: 7}


def test_a_file_that_was_there_before_does_not_pass_for_a_copied_one(tmp_path):
    (tmp_path / "rec").mkdir()
    (tmp_path / "rec" / "a.txt").write_bytes(b"o" * 10)
    device = _Device({"/sdcard/rec/a.txt": 10})
    _result, _here = _pull(device, tmp_path, old=["a.txt"])
    assert (tmp_path / "rec" / "a.txt").read_bytes() == b"x" * 10


def test_a_lost_connection_ends_the_copy_at_once(tmp_path):
    device = _Device({f"/sdcard/rec/{n}/a.txt": 1 for n in range(5)}, dies=True)
    (got, refused, ended), _here = _pull(device, tmp_path)
    assert "offline" in ended and not got and not refused
    assert len([c for c in device.calls if c[0] == "pull"]) == 1


def test_a_push_brings_what_is_missing_and_names_what_was_refused(tmp_path):
    for name in ("a.txt", "b.txt", "sub/c.txt", "sub/d.txt"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(b"12345")
    device = _Device({"/sdcard/maps/a.txt": 5}, locked=["/sdcard/maps/b.txt"])
    tree = fc.local_tree(str(tmp_path))
    got, refused, ended = fc.finish_push(device, str(tmp_path), "/sdcard/maps", tree, failed=True)
    assert set(got) == {"a.txt", "sub/c.txt", "sub/d.txt"} and list(refused) == ["b.txt"]
    assert not ended and device.files["/sdcard/maps/sub/d.txt"] == 5


def test_a_folder_that_takes_nothing_is_not_asked_for_every_file(tmp_path):
    for number in range(250):
        (tmp_path / f"{number}.txt").write_bytes(b"1")
    device = _Device({}, locked=["/vendor/maps"])
    tree = fc.local_tree(str(tmp_path))
    got, refused, _ended = fc.finish_push(device, str(tmp_path), "/vendor/maps", tree, failed=True)
    assert not got and len(refused) == 250
    assert len([c for c in device.calls if c[0] == "push"]) == 1


def test_files_are_flushed_and_a_drive_that_lost_one_is_caught(tmp_path, monkeypatch):
    good, bad = tmp_path / "good", tmp_path / "bad"
    good.write_bytes(b"12345")
    bad.write_bytes(b"")
    flushed = []
    monkeypatch.setattr(fc.os, "fsync", flushed.append)
    wrong = fc.settle({str(good): 5, str(bad): 9, str(tmp_path / "gone"): 1})
    assert len(flushed) == 2 and str(good) not in wrong
    flushed.clear()
    assert fc.settle({str(good): 5}, limit=0) == {} and not flushed  # (out of time: looked at only)
    assert wrong[str(bad)] == "0 of 9 bytes are there" and str(tmp_path / "gone") in wrong


@pytest.mark.skipif(os.name != "nt", reason="drives")
def test_a_pull_to_a_removable_drive_says_to_eject_it(monkeypatch, tmp_path):
    from adbcentral.core import ADBHandler
    from adbcentral.exceptions import ADBTransferError

    path = tmp_path / "a"
    path.write_bytes(b"123")
    monkeypatch.setattr(fc, "drive_of", lambda _path: ("F:", True))
    assert ADBHandler._settle("pull", {str(path): 3}) == "F:"
    assert ADBHandler._settle("push", {str(path): 3}) == ""
    with pytest.raises(ADBTransferError, match="the PC's drive F: did not keep a"):
        ADBHandler._settle("pull", {str(path): 4})
    monkeypatch.setattr(fc, "drive_of", lambda _path: ("C:", False))
    assert ADBHandler._settle("pull", {str(path): 3}) == ""  # (written all the same)


def test_a_folder_with_a_refused_file_keeps_the_others_in_a_drive_root(monkeypatch, tmp_path):
    # (a pull there goes through a folder of its own, which is removed at the end)
    import adbcentral.core as core
    from adbcentral import ADBConfig, ADBHandler
    from adbcentral.exceptions import ADBTransferError

    monkeypatch.setattr(core, "_DRIVE_ROOT_STAGING", True)
    monkeypatch.setattr(core, "_in_drive_root", lambda path: True)

    def transfer(self, direction, remote, local, *_rest):
        folder = os.path.join(local, "rec") if os.path.isdir(local) else local
        os.makedirs(folder)
        with open(os.path.join(folder, "a.txt"), "wb") as fh:
            fh.write(b"123")
        error = ADBTransferError("1 of 2 files were copied, 1 was not:\n  b.txt: Permission denied")
        error.copied, error.refused = 1, {"b.txt": "Permission denied"}
        raise error

    monkeypatch.setattr(ADBHandler, "_transfer", transfer)
    with pytest.raises(ADBTransferError, match="1 of 2 files"):
        ADBHandler(ADBConfig(serial="x")).pull("/sdcard/rec", str(tmp_path))
    assert fc.local_tree(str(tmp_path)).files == {"rec/a.txt": 3}


@pytest.mark.skipif(os.name != "nt", reason="drives")
def test_every_file_is_flushed_at_its_final_place_after_the_move(monkeypatch, tmp_path):
    # a stick pulled out after a pull into its root showed the files inside
    # the pulled folder with 0 bytes: only the folder itself had been renamed
    import adbcentral.core as core
    from adbcentral import ADBConfig, ADBHandler
    from adbcentral.results import TransferResult

    steps = []
    move, flush = core._move_into_place, fc._flush_file
    monkeypatch.setattr(core, "_in_drive_root", lambda path: True)
    monkeypatch.setattr(core, "_move_into_place",
                        lambda src, dst: (move(src, dst),
                                          steps.append(("moved", dst.replace("\\\\?\\", ""))))[0])
    monkeypatch.setattr(fc, "_flush_file", lambda path: (flush(path), steps.append(("file", path))))
    monkeypatch.setattr(fc, "_flush_folder", lambda path: steps.append(("folder", path)))
    monkeypatch.setattr(fc, "drive_of", lambda _path: ("F:", True))

    def transfer(self, direction, remote, local, *_rest):
        folder = os.path.join(local, "rec", "sub")
        os.makedirs(folder)
        for name in ("a.txt", "b.txt"):
            with open(os.path.join(folder, name), "wb") as fh:
                fh.write(b"123")
        return TransferResult(remote, local, "pull", 6, 0.1, 2)

    monkeypatch.setattr(ADBHandler, "_transfer", transfer)
    result = ADBHandler(ADBConfig(serial="x")).pull("/sdcard/rec", str(tmp_path))
    place = str(tmp_path / "rec")
    assert steps[0] == ("moved", place) and result.eject == "F:"
    assert {
        os.path.normpath(path) for kind, path in steps if kind == "file"} == {
        os.path.join(place, "sub", name) for name in ("a.txt", "b.txt")}
    assert any(kind == "folder" for kind, _path in steps[3:])


@pytest.mark.parametrize("into", [False, True])
def test_a_refused_pull_leaves_the_file_that_was_there(monkeypatch, tmp_path, into):
    # adb empties the file before the device refuses it
    from adbcentral import ADBConfig, ADBHandler
    from adbcentral.exceptions import ADBTransferError

    there = tmp_path / "a.txt"
    there.write_bytes(b"good")

    def transfer(self, direction, remote, local, *_rest):
        path = os.path.join(local, "a.txt") if os.path.isdir(local) else local
        open(path, "wb").close()
        raise ADBTransferError("adb pull failed (exit 1): Permission denied")

    monkeypatch.setattr(ADBHandler, "_transfer", transfer)
    with pytest.raises(ADBTransferError):
        ADBHandler(ADBConfig(serial="x")).pull("/sdcard/a.txt", str(tmp_path if into else there))
    assert there.read_bytes() == b"good" and os.listdir(tmp_path) == ["a.txt"]


def test_a_folder_pull_that_breaks_off_keeps_its_finished_files(monkeypatch, tmp_path):
    from adbcentral import ADBConfig, ADBHandler
    from adbcentral.exceptions import ADBTransferError

    (tmp_path / "rec").mkdir()
    for name in ("a.txt", "c.txt"):
        (tmp_path / "rec" / name).write_bytes(b"old")

    def transfer(self, direction, remote, local, *_rest):
        for number, name in enumerate(("a.txt", "b.txt", "c.txt")):  # c.txt is cut short
            path = os.path.join(local, name)
            with open(path, "wb") as fh:
                fh.write(b"new")
            os.utime(path, (1000 + number, 1000 + number))
        raise ADBTransferError("adb pull failed (exit 1): device offline")

    monkeypatch.setattr(ADBHandler, "_transfer", transfer)
    with pytest.raises(ADBTransferError, match="offline; the files finished until then are in"):
        ADBHandler(ADBConfig(serial="x")).pull("/sdcard/rec/.", str(tmp_path / "rec"))
    here = {p.name: p.read_bytes() for p in (tmp_path / "rec").iterdir()}
    assert here == {"a.txt": b"new", "b.txt": b"new", "c.txt": b"old"}


class _CardDevice(_Device):
    """A card without owners (FAT): for a missing folder the device's file service
    makes one level, may not set its owner, and the file fails."""

    def __init__(self, card, *, takes_folders=True):
        super().__init__({})
        self.folders, self.takes_folders = {card}, takes_folders

    def _shell(self, args):
        made = re.match(r"n=0; for d in (.+?); do mkdir -p ", args[0])
        if not made:
            code, out = super()._shell(args)
            at = args[0].split("/ ")[0][3:] + "/"
            return code, out.replace("@@E", "\n".join(
                [f"./{d[len(at):]}" for d in self.folders if d.startswith(at)] + ["@@E"]))
        if not self.takes_folders:
            return 1, "mkdir: Operation not permitted"
        paths = shlex.split(made.group(1))
        for path in paths:
            while path not in self.folders and path != "/":
                self.folders.add(path)
                path = posixpath.dirname(path)
        return 0, "".join(f"@@{n}\n" for n in range(len(paths)))

    def _push(self, args):
        *sources, target = args
        if target.endswith("/") and target.rstrip("/") not in self.folders:
            return 1, f"adb: error: target '{target}' is not a directory"
        above = (target if target.endswith("/") else posixpath.dirname(target)).rstrip("/")
        levels = [above]
        while levels[-1] not in self.folders:
            levels.append(posixpath.dirname(levels[-1]))
        if len(levels) > 1:
            self.folders.add(levels[-2])
            return 1, self._refuse(sources[0], target, "secure_mkdirs() failed: Operation not permitted")
        return super()._push(args)


CARD_FILES = ("a.txt", "b.txt", "x/one two/a.log", "x/one two/b.log", "x/three/a.log", "y/z/q/a.log")


def _card_folder(tmp_path):
    for name in CARD_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"12345")
    return fc.local_tree(str(tmp_path))


@pytest.mark.parametrize("told_first", [True, False])
def test_a_folder_arrives_whole_on_a_card_without_owners(tmp_path, told_first):
    tree, device = _card_folder(tmp_path), _CardDevice("/mnt/card")
    said = ""
    if told_first:  # (adb's own push of the whole folder made the first level and gave up)
        _code, said = device._push([os.path.join(str(tmp_path), "a.txt"), "/mnt/card/new/a.txt"])
    got, refused, ended = fc.finish_push(device, str(tmp_path), "/mnt/card/new", tree,
                                         said=said, failed=True)
    assert set(got) == set(CARD_FILES) and not refused and not ended
    assert {p for p in device.files} == {"/mnt/card/new/" + name for name in CARD_FILES}


def test_a_card_that_takes_no_folder_is_still_named(tmp_path):
    tree, device = _card_folder(tmp_path), _CardDevice("/mnt/card", takes_folders=False)
    got, refused, _ended = fc.finish_push(device, str(tmp_path), "/mnt/card/new", tree, failed=True)
    assert refused and all("not permitted" in words or "not a directory" in words
                           for words in refused.values())
    assert len([c for c in device.calls if "mkdir -p" in c[-1] and "@@" in c[-1]]) == 1

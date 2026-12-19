"""A folder goes on after a refused file, long paths are not left out, a download is
on the drive before it is done, and no size or percentage stands at 0."""

from __future__ import annotations

import errno
import os
import socket

import paramiko
import pytest

import sshserver
from shellcentral import _transfer as tr, core
from shellcentral.exceptions import SSHTransferError

try:
    from shellcentral import _folder_copy as fc
except ImportError:                      # (these tests also run against 1.3.0)
    fc = None


@pytest.fixture()
def root(ssh_server, tmp_path):
    server = getattr(ssh_server, "server", ssh_server)
    return server.sftp_root


def fill(folder, names):
    os.makedirs(folder, exist_ok=True)
    for name in names:
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(name.encode())


def refuse(monkeypatch, what, answer=paramiko.SFTP_PERMISSION_DENIED):
    """The server refuses to open what has *what* in its path."""
    was = sshserver.StubSFTP.open

    def opens(self, path, flags, attr):
        return answer if what in path else was(self, path, flags, attr)
    monkeypatch.setattr(sshserver.StubSFTP, "open", opens)


def deep(folder):
    path = str(folder)
    while len(path) < 300:
        path = os.path.join(path, "a_long_folder_name_" + "x" * 30)
    return path


def prefixed(path):
    return "\\\\?\\" + os.path.abspath(path) if os.name == "nt" else path


# ------------------------------------------------------------ 1: a refused file
def test_a_refused_file_does_not_end_a_download(ssh, root, tmp_path, monkeypatch):
    fill(os.path.join(root, "log"), ["a.txt", "secret.txt", "z.txt", "sub/b.txt"])
    refuse(monkeypatch, "secret")
    with pytest.raises(SSHTransferError) as err:
        ssh.pull("/log", str(tmp_path / "here"), recursive=True)
    for name in ("a.txt", "z.txt", "sub/b.txt"):
        assert (tmp_path / "here" / name).read_bytes() == name.encode()
    assert not (tmp_path / "here" / "secret.txt").exists()
    assert err.value.copied == 3
    assert err.value.refused == {"secret.txt": "the target does not allow reading it"}
    assert "3 of 4 files were copied, 1 was not:\n  secret.txt: the target" in str(err.value)


def test_a_refused_file_does_not_end_an_upload(ssh, root, tmp_path, monkeypatch):
    fill(tmp_path / "log", ["a.txt", "secret.txt", "z.txt"])
    refuse(monkeypatch, "secret")
    with pytest.raises(SSHTransferError) as err:
        ssh.push(str(tmp_path / "log"), "/log", recursive=True)
    assert sorted(os.listdir(os.path.join(root, "log"))) == ["a.txt", "z.txt"]
    assert err.value.refused == {"secret.txt": "the target does not allow writing it"}


def test_a_folder_that_may_not_be_listed_is_named(ssh, root, tmp_path, monkeypatch):
    fill(os.path.join(root, "log"), ["a.txt", "closed/b.txt", "z.txt"])
    was = sshserver.StubSFTP.list_folder
    monkeypatch.setattr(sshserver.StubSFTP, "list_folder", lambda self, path: (
        paramiko.SFTP_PERMISSION_DENIED if "closed" in path else was(self, path)))
    with pytest.raises(SSHTransferError) as err:
        ssh.pull("/log", str(tmp_path / "here"), recursive=True)
    assert list(err.value.refused) == ["closed/"] and err.value.copied == 2


def test_a_read_only_target_is_not_asked_for_every_file(ssh, tmp_path, monkeypatch):
    fill(tmp_path / "log", [f"{n:03}.txt" for n in range(200)])
    asked = []
    monkeypatch.setattr(sshserver.StubSFTP, "open",
                        lambda self, path, flags, attr: asked.append(path) or paramiko.SFTP_FAILURE)
    with pytest.raises(SSHTransferError, match="The rest was not tried"):
        ssh.push(str(tmp_path / "log"), "/log", recursive=True)
    assert len(asked) < 100


@pytest.mark.parametrize("exc, ends", [
    (socket.timeout("timed out"), True), (EOFError(), True),
    (OSError(errno.ENOSPC, "No space left on device"), True),
    (OSError(errno.EACCES, "Permission denied"), False), (OSError("Failure"), False)])
def test_what_ends_a_folder(exc, ends):
    assert fc.FolderCopy("pull", object(), "/log").ends(exc) is ends


@pytest.mark.skipif(os.name != "nt", reason="Windows' file names")
def test_names_that_differ_only_in_case_all_arrive(ssh):
    entries = []
    for name in ("README", "Readme", "a:b", "a_b", "end.", "end_"):
        attr = paramiko.SFTPAttributes()
        attr.filename = name
        entries.append(attr)
    names = list(ssh._local_names(entries, "/log").values())
    assert len({n.casefold() for n in names}) == len(entries)
    assert not any(":" in n or n.endswith(".") for n in names)


# ------------------------------------------------------------ 2: long paths
def test_long_paths_go_both_ways(ssh, root, tmp_path):
    """Over 260 characters on this PC; on the target they are short."""
    fill(os.path.join(root, "log"), ["a.txt", "sub/b.txt"])
    here = deep(tmp_path / "pc")
    result = ssh.pull("/log", here, recursive=True)
    assert result.files == 2
    with open(prefixed(os.path.join(here, "sub", "b.txt")), "rb") as fh:
        assert fh.read() == b"sub/b.txt"
    assert ssh.push(here, "/back", recursive=True).files == 2
    assert os.path.isfile(os.path.join(root, "back", "sub", "b.txt"))
    single = os.path.join(here, "one.txt")
    ssh.pull("/log/a.txt", single)
    ssh.push(single, "/one.txt")
    assert os.path.isfile(os.path.join(root, "one.txt"))


# ------------------------------------------------------------ 3: on the drive
def test_every_downloaded_file_is_flushed_at_its_final_place(ssh, root, tmp_path, monkeypatch):
    fill(os.path.join(root, "log"), ["a.txt", "sub/b.txt"])
    flushed = []
    was = os.fsync

    def fsync(fd):
        flushed.append(os.fstat(fd).st_size)
        was(fd)
    monkeypatch.setattr(os, "fsync", fsync)
    ssh.pull("/log", str(tmp_path / "here"), recursive=True)
    assert sorted(flushed) == [len("a.txt"), len("sub/b.txt")]
    ssh.pull("/log/a.txt", str(tmp_path / "a.txt"))
    assert len(flushed) == 3


def test_a_drive_that_lost_a_file_is_named(tmp_path):
    whole, cut = tmp_path / "whole", tmp_path / "cut"
    whole.write_bytes(b"12345")
    cut.write_bytes(b"")
    assert fc.keep({str(whole): 5}) == "" or os.name == "nt"
    with pytest.raises(OSError, match=r"did not keep cut \(0 of 5 bytes are there\)"):
        fc.keep({str(whole): 5, str(cut): 5})


def test_a_removable_drive_is_to_be_ejected(ssh, root, tmp_path, monkeypatch):
    fill(root, ["a.txt"])
    monkeypatch.setattr(fc, "drive_of", lambda path: ("F:", True))
    result = ssh.pull("/a.txt", str(tmp_path / "a.txt"))
    assert result.eject == "F:" and str(result).endswith("Eject F: before you unplug it")


def test_a_file_goes_into_a_folder_that_is_there(ssh, root, tmp_path):
    """A drive's root, "F:\\", is such a folder."""
    fill(root, ["a.txt"])
    assert ssh.pull("/a.txt", str(tmp_path)).size_bytes == 5
    assert (tmp_path / "a.txt").read_bytes() == b"a.txt"


@pytest.mark.skipif(os.name != "nt", reason="Windows' drives")
def test_a_drive_root_as_the_place():
    assert fc.long_path("F:\\") == "\\\\?\\F:\\" and fc.shown("\\\\?\\F:\\x") == "F:\\x"
    assert fc.long_path("\\\\pc\\share\\x") == "\\\\?\\UNC\\pc\\share\\x"
    assert fc.shown("\\\\?\\UNC\\pc\\share\\x") == "\\\\pc\\share\\x"
    assert core.SSHHandler._inside("\\\\?\\F:\\", "\\\\?\\F:\\log\\a.txt")


# ------------------------------------------------------------ 4: never a standing 0
@pytest.fixture()
def zero(monkeypatch):
    """The server tells 0 for every size (/proc, shared memory)."""
    def smaller(was):
        def told(self, *args):
            attr = was(self, *args)
            if isinstance(attr, paramiko.SFTPAttributes):
                attr.st_size = 0
            return attr
        return told
    for cls, names in ((sshserver.StubSFTP, ("stat", "lstat")), (sshserver._Handle, ("stat",))):
        for name in names:
            monkeypatch.setattr(cls, name, smaller(getattr(cls, name)))


def test_files_the_server_calls_empty_arrive_whole(ssh, root, tmp_path, zero):
    data = os.urandom(300_000)
    with open(os.path.join(root, "slog"), "wb") as fh:
        fh.write(data)
    assert ssh.pull("/slog", str(tmp_path / "slog")).size_bytes == len(data)
    assert (tmp_path / "slog").read_bytes() == data
    ssh.push(str(tmp_path / "slog"), "/new")
    with open(os.path.join(root, "new"), "rb") as fh:
        assert fh.read() == data


def test_into_shared_memory_that_tells_no_sizes(ssh, root, tmp_path, zero, monkeypatch):
    monkeypatch.setattr(tr, "_SHMEM", "/")
    local = tmp_path / "a.bin"
    local.write_bytes(os.urandom(100_000))
    ssh.push(str(local), "/a.bin")
    assert os.path.getsize(os.path.join(root, "a.bin")) == 100_000


def test_a_file_that_is_shorter_or_longer_than_told(ssh, root, tmp_path, monkeypatch):
    """/sys tells 4096 for a few bytes; a log grows while it is copied."""
    with open(os.path.join(root, "f"), "wb") as fh:
        fh.write(b"x" * 50_000)
    was = sshserver.StubSFTP.stat
    for told in (40_000, 60_000):
        def stat(self, path, told=told):
            attr = was(self, path)
            attr.st_size = told
            return attr
        monkeypatch.setattr(sshserver.StubSFTP, "stat", stat)
        assert ssh.pull("/f", str(tmp_path / "f")).size_bytes == 50_000


# ------------------------------------------------------------ the Files page
@pytest.fixture()
def page(request, ssh):
    pytest.importorskip("PySide6")
    pytest.importorskip("pyte")
    qapp = request.getfixturevalue("qapp")
    from PySide6.QtWidgets import QWidget
    from shellcentral.gui import sftp_browser as sb
    from shellcentral.gui.toast import ToastHost
    from test_control import wait_until
    window = QWidget()
    window._toasts = ToastHost(window)
    page = sb.SftpBrowser(ssh)
    page.setParent(window)
    page.wait, page.went, page.said, page.lines = wait_until, [], [], []
    moved = getattr(window._toasts, "moved", None)
    if moved is not None:
        moved.connect(page.went.append)
    page.notify.connect(lambda text, kind: page.said.append((text, kind)))
    page.log.connect(page.lines.append)
    window.show()
    assert wait_until(lambda: not page.busy)
    yield page
    page.close_browser()
    window.deleteLater()
    qapp.processEvents()


def test_the_page_copies_the_rest_and_names_the_refused(page, root, tmp_path, monkeypatch):
    fill(os.path.join(root, "log"), ["a.txt", "secret.txt", "z.txt"])
    refuse(monkeypatch, "secret")
    assert page.queue_download("/log", str(tmp_path / "here"), True)
    assert page.wait(lambda: page.said)
    assert sorted(os.listdir(tmp_path / "here")) == ["a.txt", "z.txt"]
    assert page.said[0] == ("2 of 3 files copied\nlog: not secret.txt: the target does not "
                            "allow reading it", "warn")
    assert page.wait(lambda: page.went[-1]["state"] == "failed")
    assert any("not copied: secret.txt: " in line for line in page.lines)
    item = list(page.transfers)[0]
    assert item.files == 2 and item.moved == 10


def test_the_page_uploads_the_rest_too(page, root, tmp_path, monkeypatch):
    fill(tmp_path / "log", ["a.txt", "secret.txt", "z.txt"])
    refuse(monkeypatch, "secret")
    page.queue_upload(str(tmp_path / "log"), "/log")
    assert page.wait(lambda: page.said)
    assert sorted(os.listdir(os.path.join(root, "log"))) == ["a.txt", "z.txt"]
    assert page.said[0][0].startswith("2 of 3 files copied\nlog: not secret.txt: ")
    assert page.said[0][1] == "warn"


def test_nothing_arrived_is_an_error(page, root, tmp_path, monkeypatch):
    fill(os.path.join(root, "log"), ["a.txt", "b.txt"])
    refuse(monkeypatch, "/log/")
    page.queue_download("/log", str(tmp_path / "here"), True)
    assert page.wait(lambda: page.said) and page.said[0][1] == "error"
    assert "0 of 2 files copied, not a.txt, b.txt: the target" in page.said[0][0]


def test_the_toast_has_the_refused_in_its_detail(page):
    told = []
    page.window()._toasts.told.connect(told.append)
    page.window()._toasts.show("2 of 3 files copied\nlog: not a.txt: why", "warn")
    assert (told[0]["kind"], told[0]["text"], told[0]["detail"]) == (
        "warn", "2 of 3 files copied", "log: not a.txt: why")


def test_the_page_takes_long_paths(page, root, tmp_path):
    fill(os.path.join(root, "log"), ["a.txt", "sub/b.txt"])
    here = deep(tmp_path / "pc")
    page.queue_download("/log", here, True)
    assert page.wait(lambda: page.said) and page.said[0][1] == "ok"
    page.queue_upload(here, "/back")
    assert page.wait(lambda: len(page.said) == 2) and page.said[1][1] == "ok"
    assert os.path.isfile(os.path.join(root, "back", "sub", "b.txt"))


def test_a_small_file_reaches_100(page, root, tmp_path):
    fill(root, ["a.txt"])
    seen = []
    was = page._on_progress
    page._on_progress = lambda name, percent, figures: (seen.append((percent, figures)),
                                                        was(name, percent, figures))
    page.queue_download("/a.txt", str(tmp_path / "a.txt"))
    assert page.wait(lambda: page.said)
    assert seen[-1][0] == 100 and seen[-1][1][0] == 5


def test_the_real_size_is_found_where_the_server_tells_none(page, root, tmp_path, zero):
    with open(os.path.join(root, "slog"), "wb") as fh:
        fh.write(os.urandom(3_000_000))
    page.queue_download("/slog", str(tmp_path / "slog"))
    assert page.wait(lambda: page.said) and page.said[0][1] == "ok"
    assert os.path.getsize(tmp_path / "slog") == 3_000_000
    assert page.wait(lambda: page.went[-1]["state"] == "done")
    assert page.went[-1]["percent"] == 100


@pytest.mark.parametrize("size", [1, 32767, 32768, 32769, 65536, 65537, 700_001])
def test_the_real_size_to_the_byte(ssh, root, tmp_path, zero, size):
    with open(os.path.join(root, "f"), "wb") as fh:
        fh.write(os.urandom(size))
    if size >= tr._CHUNK:
        assert tr._real_size(ssh.sftp(), "/f", tr._CHUNK) == size
    assert ssh.pull("/f", str(tmp_path / "f")).size_bytes == size


def test_a_file_that_cannot_be_searched_arrives(ssh, root, tmp_path, zero, monkeypatch):
    with open(os.path.join(root, "f"), "wb") as fh:
        fh.write(b"x" * 100_000)

    def fails(*a):
        raise OSError("Failure")
    monkeypatch.setattr(tr, "_real_size", fails)
    assert ssh.pull("/f", str(tmp_path / "f")).size_bytes == 100_000


def test_an_unknown_size_is_said_and_not_0_percent(page, root, tmp_path, zero, monkeypatch):
    monkeypatch.setattr(tr, "_real_size", lambda *a: 0)
    from shellcentral.gui import sftp_browser as sb
    monkeypatch.setattr(sb, "_PROGRESS_EVERY", 0)            # (every step is told)
    with open(os.path.join(root, "slog"), "wb") as fh:
        fh.write(os.urandom(600_000))
    seen = []
    was = page._show_transfer
    page._show_transfer = lambda: (was(), seen.append(page.xfer_label.text()))
    page.queue_download("/slog", str(tmp_path / "slog"))
    assert page.wait(lambda: page.said)
    assert os.path.getsize(tmp_path / "slog") == 600_000
    assert any("copied, size not known" in text for text in seen)
    assert page.went[-1]["percent"] is None                  # (a host is told the same)
    assert list(page.transfers)[0].moved == 600_000


def test_a_folder_upload_counts_all_its_bytes(page, tmp_path):
    fill(tmp_path / "log", [f"{n:03}.txt" for n in range(60)])
    seen = []
    was = page._on_progress
    page._on_progress = lambda name, percent, figures: (seen.append(percent),
                                                        was(name, percent, figures))
    page.queue_upload(str(tmp_path / "log"), "/log")
    assert page.wait(lambda: page.said, 60)
    assert seen == sorted(seen) and seen[-1] > 90


def test_eject_is_said_in_the_window(page, root, tmp_path, monkeypatch):
    fill(root, ["a.txt"])
    monkeypatch.setattr(fc, "drive_of", lambda path: ("F:", True))
    page.queue_download("/a.txt", str(tmp_path / "a.txt"))
    assert page.wait(lambda: page.said)
    assert page.said[0][0].endswith("Eject F: before you unplug it")

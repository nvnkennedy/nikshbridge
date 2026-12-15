"""Uploads into a folder that cannot rename (QNX's shared memory, /dev/shmem, which
/tmp points at there): written straight to the target name, and never half a file
left that looks complete."""

from __future__ import annotations

import io
import os
import socket
import stat

import paramiko
import pytest

from shellcentral import _transfer as tr


class Shmem:
    """An SFTP client (the methods _transfer uses) over one folder in memory."""

    def __init__(self, real="/dev/shmem", renames=False, room=None, posix=True):
        self.files, self.real, self.renames = {}, real, renames
        self.room, self.posix = room, posix
        self.opened, self.cut = [], None

    def normalize(self, path):
        return path.replace("/tmp", self.real, 1)

    def _attr(self, path):
        attr = paramiko.SFTPAttributes()
        attr.st_mode, attr.st_size = stat.S_IFREG | 0o666, len(self.files[path])
        attr.st_uid = attr.st_gid = 0
        return attr

    def stat(self, path):
        path = path.replace(self.real, "/tmp", 1)
        if path not in self.files:
            raise FileNotFoundError(2, "No such file")
        attr = self._attr(path)
        if self.cut is not None:
            attr.st_size = min(attr.st_size, self.cut)
        return attr

    lstat = stat

    def listdir_attr(self, folder):
        return []

    def open(self, path, mode):
        path = path.replace(self.real, "/tmp", 1)
        if "x" in mode and path in self.files:
            raise OSError("Failure")
        self.opened.append(path)
        self.files[path] = b""
        return _File(self, path)

    def remove(self, path):
        path = path.replace(self.real, "/tmp", 1)
        if path not in self.files:
            raise FileNotFoundError(2, "No such file")
        del self.files[path]

    def chmod(self, path, mode):
        pass

    def chown(self, path, uid, gid):
        pass

    def rename(self, old, new):
        if not self.renames or new in self.files:
            raise OSError("Failure")
        self.files[new] = self.files.pop(old)

    def posix_rename(self, old, new):
        if not self.posix:
            raise OSError("Operation unsupported")
        if not self.renames:
            raise OSError("Failure")
        self.files[new] = self.files.pop(old)


class _File:
    def __init__(self, sftp, path):
        self.sftp, self.path = sftp, path

    def write(self, data):
        if self.sftp.room is not None and sum(
                map(len, self.sftp.files.values())) + len(data) > self.sftp.room:
            raise OSError("Failure")
        self.sftp.files[self.path] += data

    def stat(self):
        return self.sftp._attr(self.path)

    def close(self):
        pass


def put(sftp, data, name="/tmp/a.bin", **how):
    return tr.put_stream(sftp, io.BytesIO(data), len(data), name, **how)


@pytest.mark.parametrize("posix", [True, False])
@pytest.mark.parametrize("real", ["/dev/shmem", "/ram"])
def test_a_new_file_arrives(real, posix):
    sftp = Shmem(real=real, posix=posix)
    how = put(sftp, b"x" * 100_000)
    assert sftp.files == {"/tmp/a.bin": b"x" * 100_000}
    assert ("shared memory" in how and "restart" in how) == (real == "/dev/shmem")
    assert how


def test_shared_memory_is_known_before_anything_is_sent_twice():
    sftp = Shmem()
    put(sftp, b"1")
    put(sftp, b"2", "/tmp/b.bin", existing=None)
    assert sftp.opened == ["/tmp/a.bin", "/tmp/b.bin"]


def test_another_such_folder_is_learned_from_its_first_file():
    sftp = Shmem(real="/ram")
    put(sftp, b"1")
    sftp.opened.clear()
    put(sftp, b"2", "/tmp/b.bin")
    assert sftp.opened == ["/tmp/b.bin"]


@pytest.mark.parametrize("posix", [True, False])
@pytest.mark.parametrize("real", ["/dev/shmem", "/ram"])
def test_over_an_existing_file(real, posix):
    sftp = Shmem(real=real, posix=posix)
    sftp.files["/tmp/a.bin"] = b"old and longer"
    assert put(sftp, b"new").startswith("in place (")
    assert sftp.files == {"/tmp/a.bin": b"new"}


@pytest.mark.parametrize("old", [None, b"old"])
@pytest.mark.parametrize("real", ["/dev/shmem", "/ram"])
def test_a_cut_file_is_removed(real, old):
    """Full part-way, cancelled, or shorter there than sent."""
    def stop(done, total):
        raise RuntimeError("cancelled")
    for trouble in ("full", "cancel", "short"):
        sftp = Shmem(real=real)
        if old is not None:
            sftp.files["/tmp/a.bin"] = old
        put(sftp, b"first", "/tmp/first") if real == "/ram" else None
        kept = {k: v for k, v in sftp.files.items() if k == "/tmp/first"}
        sftp.room = 50_000 if trouble == "full" else None
        sftp.cut = 10 if trouble == "short" else None
        with pytest.raises((OSError, RuntimeError)):
            put(sftp, b"x" * 100_000, callback=stop if trouble == "cancel" else None)
        assert sftp.files == kept, trouble


def test_a_dropped_link_says_what_may_be_left():
    def drop(done, total):
        raise socket.timeout("timed out")
    sftp = Shmem()
    with pytest.raises(socket.timeout) as err:
        put(sftp, b"x" * 100_000, callback=drop)
    assert tr.left_half(err.value) == "/tmp/a.bin"


def test_a_folder_that_renames_is_served_as_ever():
    sftp = Shmem(real="/data", renames=True)
    assert put(sftp, b"1") == "" and put(sftp, b"2") == ""
    assert sftp.files == {"/tmp/a.bin": b"2"}
    assert all(name.endswith(tr.TEMP_SUFFIX) for name in sftp.opened)


def test_a_file_that_came_meanwhile_is_kept():
    """The rename of a new file fails because the name is taken by now."""
    sftp = Shmem(real="/data", renames=True, posix=False)
    body = io.BytesIO(b"mine")

    def comes(done, total):
        sftp.files["/tmp/a.bin"] = b"theirs"
    with pytest.raises(OSError):
        tr.put_stream(sftp, body, 4, "/tmp/a.bin", callback=comes)
    assert sftp.files == {"/tmp/a.bin": b"theirs"}


def test_the_files_page_says_it_once(request, ssh, ssh_server, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("pyte")
    request.getfixturevalue("qapp")
    import sshserver
    from shellcentral.gui import sftp_browser as sb
    from test_control import wait_until
    monkeypatch.setattr(sshserver.StubSFTP, "rename", lambda *a: paramiko.SFTP_FAILURE)
    monkeypatch.setattr(sshserver.StubSFTP, "posix_rename", lambda *a: paramiko.SFTP_FAILURE)
    monkeypatch.setattr(sshserver.StubSFTP, "mkdir", lambda *a: paramiko.SFTP_FAILURE)
    monkeypatch.setattr(tr, "_SHMEM", "/")
    page, said = sb.SftpBrowser(ssh), []
    page.notify.connect(lambda text, kind: said.append((text, kind)))
    try:
        assert wait_until(lambda: not page.busy)
        for n, name in enumerate(("a.txt", "b.txt"), 1):
            (tmp_path / name).write_bytes(b"data")
            page.queue_upload(str(tmp_path / name), f"/{name}")
            assert wait_until(lambda: len(said) == n)
        assert [kind for _text, kind in said] == ["ok", "ok"]
        assert [tr.SHARED_MEMORY in text for text, _kind in said] == [True, False]
        folder = tmp_path / "folder"
        folder.mkdir()
        (folder / "c.txt").write_bytes(b"data")
        page.queue_upload(str(folder), "/folder")
        assert wait_until(lambda: len(said) == 3)
        assert said[2][1] == "error" and "has no folders" in said[2][0]
        assert not page.refused_bar.isVisibleTo(page)        # no remount is offered
    finally:
        page.close_browser()


def test_over_a_real_connection(ssh, ssh_server, tmp_path, monkeypatch):
    import sshserver
    monkeypatch.setattr(sshserver.StubSFTP, "rename", lambda *a: paramiko.SFTP_FAILURE)
    monkeypatch.setattr(sshserver.StubSFTP, "posix_rename", lambda *a: paramiko.SFTP_FAILURE)
    local = tmp_path / "a.bin"
    root = ssh_server.server.sftp_root if hasattr(ssh_server, "server") else ssh_server.sftp_root
    for data in (os.urandom(200_000), os.urandom(70_000)):
        local.write_bytes(data)
        ssh.push(str(local), "/a.bin")
        assert open(os.path.join(root, "a.bin"), "rb").read() == data
        assert [n for n in os.listdir(root) if n.endswith(tr.TEMP_SUFFIX)] == []

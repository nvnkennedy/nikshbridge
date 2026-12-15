"""A copy that is refused or cut off leaves the file of the same name as it was, on
both sides, and no empty or half file beside it."""

from __future__ import annotations

import ftplib
import os

import paramiko
import pytest

import sshserver
from shellcentral import ftp
from shellcentral.config import FTPConfig
from shellcentral.exceptions import FTPError, SSHError, SSHTransferError

OLD = b"the good old file"
NEW = os.urandom(300_000)


@pytest.fixture()
def root(ssh_server):
    return getattr(ssh_server, "server", ssh_server).sftp_root


@pytest.fixture()
def pc(tmp_path):
    """A folder of this PC's own (the server's is in tmp_path too)."""
    (tmp_path / "pc").mkdir()
    return tmp_path / "pc"


def write(path, data):
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def cut(done, total):
    raise RuntimeError("cut off")


@pytest.mark.parametrize("old", [True, False])
@pytest.mark.parametrize("how", ["refused", "read error", "cut"])
def test_a_download(ssh, root, tmp_path, monkeypatch, how, old):
    write(os.path.join(root, "f.txt"), NEW)
    here = tmp_path / "pc"
    here.mkdir()
    if old:
        write(here / "f.txt", OLD)
    if how == "refused":
        monkeypatch.setattr(sshserver.StubSFTP, "open",
                            lambda *a: paramiko.SFTP_PERMISSION_DENIED)
    elif how == "read error":
        monkeypatch.setattr(sshserver._Handle, "read", lambda *a: paramiko.SFTP_FAILURE)
    with pytest.raises((SSHError, RuntimeError)):
        ssh.pull("/f.txt", str(here / "f.txt"), callback=cut if how == "cut" else None)
    assert os.listdir(here) == (["f.txt"] if old else [])
    assert not old or read(here / "f.txt") == OLD


@pytest.mark.parametrize("old", [True, False])
@pytest.mark.parametrize("how", ["refused", "write error", "cut"])
def test_an_upload(ssh, root, tmp_path, monkeypatch, how, old):
    local = write(tmp_path / "f.txt", NEW)
    if old:
        write(os.path.join(root, "f.txt"), OLD)
    before = os.listdir(root)
    if how == "refused":
        monkeypatch.setattr(sshserver.StubSFTP, "open",
                            lambda *a: paramiko.SFTP_PERMISSION_DENIED)
    elif how == "write error":
        monkeypatch.setattr(sshserver._Handle, "write", lambda *a: paramiko.SFTP_FAILURE)
    with pytest.raises((SSHError, RuntimeError)):
        ssh.push(local, "/f.txt", callback=cut if how == "cut" else None)
    assert os.listdir(root) == before
    assert not old or read(os.path.join(root, "f.txt")) == OLD


def test_the_files_page(request, ssh, root, pc, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("pyte")
    request.getfixturevalue("qapp")
    from shellcentral.gui import sftp_browser as sb
    from test_control import wait_until
    write(os.path.join(root, "f.txt"), NEW)
    write(pc / "f.txt", OLD)
    page, said = sb.SftpBrowser(ssh), []
    page.notify.connect(lambda text, kind: said.append(kind))
    try:
        assert wait_until(lambda: not page.busy)
        monkeypatch.setattr(sshserver.StubSFTP, "open",
                            lambda *a: paramiko.SFTP_PERMISSION_DENIED)
        page.queue_download("/f.txt", str(pc / "f.txt"))
        assert wait_until(lambda: said) and said == ["error"]
        assert read(pc / "f.txt") == OLD and os.listdir(pc) == ["f.txt"]
    finally:
        page.close_browser()


def test_a_finished_download_that_cannot_take_its_place_is_kept(ssh, root, pc,
                                                                monkeypatch):
    """The old file is held open, and writing over it fails part-way."""
    from shellcentral import _transfer as tr
    write(os.path.join(root, "f.txt"), NEW)
    local = write(pc / "f.txt", OLD)

    def held(*a):
        raise PermissionError(13, "in use")

    def full(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(tr.os, "replace", held)
    monkeypatch.setattr(tr.shutil, "copyfile", full)
    with pytest.raises(SSHTransferError, match="is kept as"):
        ssh.pull("/f.txt", local)
    kept = [n for n in os.listdir(pc) if n != "f.txt"]
    assert len(kept) == 1 and read(pc / kept[0]) == NEW


# ------------------------------------------------------------------ SCP
class _Scp:
    """scp's client: writes straight to the place it is given."""
    how = "cut"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, remote, local, recursive=False):
        if os.path.isdir(local):
            local = os.path.join(local, os.path.basename(remote))
        if recursive:
            os.makedirs(local)
            write(os.path.join(local, "a.txt"), NEW)
            local = os.path.join(local, "f.txt")
        if self.how == "refused":
            raise OSError("Permission denied")
        write(local, NEW[:100] if self.how == "cut" else NEW)
        if self.how == "cut":
            raise OSError("closed")


@pytest.mark.parametrize("how", ["refused", "cut"])
@pytest.mark.parametrize("recursive", [False, True])
def test_an_scp_download(ssh, pc, monkeypatch, how, recursive):
    client = _Scp()
    client.how = how
    monkeypatch.setattr(ssh, "_scp_client", lambda callback=None: client)
    (pc / "log").mkdir()
    write(pc / "log" / "f.txt", OLD)
    with pytest.raises(SSHTransferError):
        if recursive:
            ssh.scp_pull("/log", str(pc), recursive=True)
        else:
            ssh.scp_pull("/f.txt", str(pc / "log" / "f.txt"))
    assert os.listdir(pc) == ["log"] and os.listdir(pc / "log") == ["f.txt"]
    assert read(pc / "log" / "f.txt") == OLD


def test_an_scp_download_that_works(ssh, pc, monkeypatch):
    client = _Scp()
    client.how = "whole"
    monkeypatch.setattr(ssh, "_scp_client", lambda callback=None: client)
    write(pc / "f.txt", OLD)
    assert ssh.scp_pull("/f.txt", str(pc / "f.txt")).size_bytes == len(NEW)
    assert read(pc / "f.txt") == NEW
    ssh.scp_pull("/log", str(pc / "new"), recursive=True)       # takes that name
    assert sorted(os.listdir(pc / "new")) == ["a.txt", "f.txt"]
    result = ssh.scp_pull("/log", str(pc / "new"), recursive=True)      # goes into it
    assert sorted(os.listdir(pc / "new")) == ["a.txt", "f.txt", "log"]
    assert result.files == 2 and result.size_bytes == 2 * len(NEW)
    assert sorted(os.listdir(pc)) == ["f.txt", "new"]


# ------------------------------------------------------------------ FTP
class _Ftp:
    """An FTP server's files; STOR empties the file first, as servers do."""

    def __init__(self, cut_after=None, replaces=True, only=None):
        self.files = {"f.txt": OLD}
        self.cut_after, self.replaces, self.only = cut_after, replaces, only

    def storbinary(self, command, fh, callback=None):
        name = command.split(" ", 1)[1]
        if self.only and name != self.only:
            raise ftplib.error_perm("553 name not allowed")
        self.files[name] = b""
        data = fh.read()
        if self.cut_after is not None:
            self.files[name] = data[:self.cut_after]
            raise ConnectionResetError("cut")
        self.files[name] = data

    def size(self, name):
        if name not in self.files:
            raise ftplib.error_perm("550 no such file")
        return len(self.files[name])

    def rename(self, old, new):
        if new in self.files and not self.replaces:
            raise ftplib.error_perm("550 exists")
        self.files[new] = self.files.pop(old)

    def delete(self, name):
        if name not in self.files:
            raise ftplib.error_perm("550 no such file")
        del self.files[name]


def pushed(server, tmp_path):
    handler = ftp.FTPHandler(FTPConfig(host="ftp.lab"))
    handler._ftp = server
    handler.push(write(tmp_path / "f.txt", NEW), "f.txt")


def test_an_ftp_upload_that_is_cut(tmp_path):
    server = _Ftp(cut_after=100)
    with pytest.raises(FTPError):
        pushed(server, tmp_path)
    assert server.files == {"f.txt": OLD}


@pytest.mark.parametrize("server", [_Ftp(), _Ftp(replaces=False), _Ftp(only="f.txt")])
def test_an_ftp_upload_that_works(tmp_path, server):
    pushed(server, tmp_path)
    assert server.files == {"f.txt": NEW}


def test_an_ftp_upload_never_moves_a_folder_away(tmp_path):
    server = _Ftp(replaces=False)
    server.size = lambda name: (_ for _ in ()).throw(ftplib.error_perm("550 not a plain file"))
    with pytest.raises(FTPError):
        pushed(server, tmp_path)
    assert server.files == {"f.txt": OLD}

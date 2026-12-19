"""A new file sent to a name where nothing was when the upload began does not
replace a file that came there meanwhile (a reviewer of what writes to a unit:
posix-rename put the upload over it without a word)."""

from __future__ import annotations

import errno
import io

import pytest

from shellcentral import _transfer


@pytest.mark.parametrize("posix_rename", [True, False])
def test_a_file_that_came_during_the_upload_is_left_as_it_is(ssh, ssh_server, posix_rename,
                                                             monkeypatch):
    monkeypatch.setattr(_transfer, "_LOOK_AFTER_S", 0.0)      # (this upload is quick)
    ssh_server.server.posix_rename_supported = posix_rename
    data = b"new data " * 40_000
    came = ssh_server.root / "report.txt"

    def meanwhile(done, total):
        if done and not came.exists():
            came.write_bytes(b"somebody else's file")      # another program writes it

    with pytest.raises(IOError) as raised:
        _transfer.put_stream(ssh.sftp(), io.BytesIO(data), len(data), "/report.txt",
                             callback=meanwhile, existing=None)
    assert came.read_bytes() == b"somebody else's file"
    assert raised.value.errno == errno.EEXIST
    assert "/report.txt" in str(raised.value) and "during the upload" in str(raised.value)
    assert sorted(p.name for p in ssh_server.root.iterdir()) == ["report.txt"]   # no copy left


def test_a_quick_upload_costs_no_request_more():
    sftp = _Sftp()
    _transfer.rename_over(sftp, "/d/.tmp", "/d/f", existed=False)
    assert sftp.files == {"/d/f": "new"} and sftp.calls == ["posix_rename"]


def test_a_long_upload_looks_first_and_still_moves_the_file_in():
    sftp = _Sftp()
    _transfer.rename_over(sftp, "/d/.tmp", "/d/f", existed=False, look=True)
    assert sftp.files == {"/d/f": "new"} and sftp.calls == ["lstat /d/f", "posix_rename"]
    sftp = _Sftp(came=True)
    with pytest.raises(IOError) as raised:
        _transfer.rename_over(sftp, "/d/.tmp", "/d/f", existed=False, look=True)
    assert raised.value.errno == errno.EEXIST
    assert sftp.files["/d/f"] == "theirs" and sftp.calls == ["lstat /d/f"]


def test_without_posix_rename_the_plain_rename_never_replaces():
    """A server without posix-rename: its plain rename refuses a taken name; the
    upload says so, as it does after a look."""
    sftp = _Sftp(posix=False, came=True)
    with pytest.raises(IOError):
        _transfer.rename_over(sftp, "/d/.tmp", "/d/f", existed=False)
    assert sftp.files["/d/f"] == "theirs"
    assert sftp.calls == ["posix_rename", "rename"]
    assert _transfer._flag(_transfer._NO_POSIX_RENAME, sftp)    # asked once per client


class _Sftp:
    """A server whose plain rename never replaces (as the SFTP draft says)."""

    def __init__(self, came=False, posix=True):
        self.files = {"/d/.tmp": "new"}
        if came:
            self.files["/d/f"] = "theirs"
        self.posix = posix
        self.calls = []

    def lstat(self, path):
        self.calls.append(f"lstat {path}")
        if path not in self.files:
            raise IOError(errno.ENOENT, "No such file")
        return object()

    def rename(self, old, new):
        self.calls.append("rename")
        if new in self.files:
            raise IOError("Failure")
        self.files[new] = self.files.pop(old)

    def posix_rename(self, old, new):
        self.calls.append("posix_rename")
        if not self.posix:
            raise IOError("Operation unsupported")
        self.files[new] = self.files.pop(old)

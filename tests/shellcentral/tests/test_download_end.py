"""The end of a download: everything has arrived, and the thread that asked for it
is late. It waited for an answer nobody sends, until the SFTP time limit."""

from __future__ import annotations

import os
import time

import pytest

import sshserver
from shellcentral import _transfer as tr


@pytest.fixture()
def late(monkeypatch):
    """The read-ahead's thread comes back seconds after its last request."""
    def held(self):
        n = self.start
        try:
            while n < self.size and not self.stopped:
                length = min(self.step, self.size - n)
                yield n, length
                n += length
                if n >= self.size:
                    time.sleep(6)
        finally:
            self._release()
    monkeypatch.setattr(tr._ReadAhead, "__iter__", held)


def pull(ssh, ssh_server, tmp_path, size, told, monkeypatch):
    data = os.urandom(size)
    (ssh_server.root / "part.bin").write_bytes(data)
    if told != size:
        was = sshserver.StubSFTP.stat

        def stat(self, path):
            attr = was(self, path)
            if path.endswith("part.bin"):
                attr.st_size = told
            return attr
        monkeypatch.setattr(sshserver.StubSFTP, "stat", stat)
    ssh.sftp().get_channel().settimeout(8)           # (a wait without end fails then)
    began = time.monotonic()
    ssh.pull("/part.bin", str(tmp_path / "part.bin"))
    took = time.monotonic() - began
    assert (tmp_path / "part.bin").read_bytes() == data
    assert took < 4, f"{took:.1f} s"


SIZES = [
    (6, 6), (32768, 32768), (32769, 32769), (400_000, 400_000),
    (5, 4096), (50_000, 60_000), (50_000, 90_000), (50_000, 100_000), (65536, 90_000),
    (0, 4096), (32768, 4_000_000),                       # shorter than told
    (50_000, 40_000), (400_000, 32768),                  # it grew
    (6, 0), (32768, 0), (400_000, 0)]                    # told as empty


@pytest.mark.parametrize("size, told", SIZES)
def test_a_late_thread(ssh, ssh_server, tmp_path, monkeypatch, late, size, told):
    pull(ssh, ssh_server, tmp_path, size, told, monkeypatch)


@pytest.mark.parametrize("size, told", SIZES)
def test_a_thread_in_time(ssh, ssh_server, tmp_path, monkeypatch, size, told):
    pull(ssh, ssh_server, tmp_path, size, told, monkeypatch)

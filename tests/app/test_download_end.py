"""The end of a download: everything has arrived, and the thread that asked for it is late. It used to wait for an answer nobody sends."""

import time

import pytest


@pytest.mark.parametrize("size", [6, 32768, 32769, 400_000])
def test_a_late_read_ahead_does_not_hold_the_end_up(ssh_server, config, tmp_path, monkeypatch, size):
    from nikshbridge.ssh.engine import SSHHandler, _transfer
    (ssh_server.root / "part.bin").write_bytes(bytes(i % 251 for i in range(size)))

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
    monkeypatch.setattr(_transfer._ReadAhead, "__iter__", held)
    with SSHHandler(config) as handler:
        began = time.monotonic()
        handler.pull("/part.bin", str(tmp_path / "part.bin"))
        took = time.monotonic() - began
    assert (tmp_path / "part.bin").read_bytes() == (ssh_server.root / "part.bin").read_bytes()
    assert took < 4, f"{took:.1f} s"

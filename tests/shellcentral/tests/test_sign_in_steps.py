"""The log names where a sign-in's time goes: the TCP connection, the server's
SSH hello, the keys, the password or key. A bench saw "sign-in 43 s" every time a
unit came back and could not tell which step waited. A channel that does not
open says how many this connection has open."""
from __future__ import annotations

import logging

import paramiko
import pytest

from shellcentral import SSHHandler
from shellcentral.exceptions import SSHError


def test_a_sign_in_is_timed_step_by_step(ssh_server, make_config):
    handler = SSHHandler(make_config(), quiet=True)
    handler.connect()
    try:
        steps = handler.last_connect_steps
        assert [name for name, _s in steps] == ["tcp", "ssh hello", "keys", "password / key"]
        assert all(seconds >= 0 for _n, seconds in steps)
    finally:
        handler.disconnect()


def test_paramikos_own_lines_still_reach_its_logger(ssh_server, make_config):
    seen = []

    class Keep(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())
    keep = Keep(logging.INFO)
    logger = logging.getLogger("paramiko.transport")
    logger.addHandler(keep)
    old = logger.level
    logger.setLevel(logging.INFO)
    try:
        handler = SSHHandler(make_config(), quiet=True)
        handler.connect()
        handler.disconnect()
    finally:
        logger.removeHandler(keep)
        logger.setLevel(old)
    assert any(line.startswith("Connected (version") for line in seen)
    assert not any(line.startswith("Switch to new keys") for line in seen)   # (DEBUG: not)


def test_a_channel_that_does_not_open_says_how_many_are_open(ssh_server, make_config,
                                                             monkeypatch):
    handler = SSHHandler(make_config(), quiet=True)
    handler.connect()
    try:
        transport = handler.client.get_transport()

        def stuck(*_a, **_k):
            raise paramiko.SSHException("Timeout opening channel.")
        monkeypatch.setattr(transport, "open_session", stuck)
        with pytest.raises(SSHError) as caught:
            handler.open_sftp()
        assert "channels open on this connection" in str(caught.value)
    finally:
        handler.disconnect()


def test_the_session_log_names_the_steps(qapp, ssh_server):
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil
    from shellcentral.gui.session_widgets import SshSessionWidget
    lines = []
    widget = SshSessionWidget({"name": "loop", "host": "127.0.0.1", "port": ssh_server.port,
                               "user": "u", "ignore_hostkey": True}, "good", "")
    widget.log.connect(lines.append)
    try:
        from test_typing_after_reconnect import wait_until
        assert wait_until(lambda: any("open in" in line for line in lines))
        line = next(line for line in lines if "open in" in line)
        for step in ("tcp ", "ssh hello ", "keys ", "password / key ", "shell "):
            assert step in line, line
    finally:
        widget.close_session()
        qtutil.wait_for_teardowns(10)
        widget.deleteLater()

"""A handler disposed of for good stops a reconnect under way: its worker ends
within moments, not after every retry. A worker still running when a host
program quits makes Qt abort the process."""

from __future__ import annotations

import threading
import time

import pytest

from shellcentral import SSHHandler
from shellcentral.exceptions import SSHNotConnectedError


def retrying(monkeypatch, handler):
    """Set once *handler* waits between two attempts to connect."""
    waiting = threading.Event()
    emit = handler._emit

    def note(level, message):
        if "attempt" in message:
            waiting.set()
        emit(level, message)
    monkeypatch.setattr(handler, "_emit", note)
    return waiting


def test_disposing_of_a_handler_stops_its_reconnect(ssh_server, make_config, monkeypatch):
    handler = SSHHandler(make_config(max_retries=8, retry_backoff=3.0), quiet=True)
    handler.connect()
    link = handler.transport                             # (asked later, it would reconnect)
    ssh_server.close()
    link.close()
    waiting, errors = retrying(monkeypatch, handler), []

    def work():
        try:
            handler.run("uname -s")
        except Exception as exc:
            errors.append(exc)
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    assert waiting.wait(20)
    started = time.monotonic()
    handler.disconnect(sticky=True)
    worker.join(10)
    assert not worker.is_alive() and time.monotonic() - started < 3
    assert len(errors) == 1 and isinstance(errors[0], SSHNotConnectedError)


def test_an_explicit_connect_opens_it_again(ssh_server, make_config):
    handler = SSHHandler(make_config(), quiet=True)
    handler.connect()
    handler.disconnect(sticky=True)
    with pytest.raises(SSHNotConnectedError):
        handler.run("uname -s")
    handler.connect()
    handler.disconnect()                                 # (not for good)
    assert handler.run("uname -s").ok                    # reconnects by itself
    handler.disconnect()


@pytest.mark.parametrize("kind", ["ssh", "serial over ssh"])
def test_closing_the_tab_stops_the_questions_after_the_login(qapp, ssh_server, make_config,
                                                              monkeypatch, kind):
    """Signed in, the connect thread asks the target a few things. The link
    dropped there, and they reconnected with every retry, the tab closed."""
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil, session_widgets as sw
    asked = threading.Event()
    name = "detect_os" if kind == "ssh" else "serial_in_use"

    def ask(handler, *_args, **_more):
        link = handler.transport                         # (asked later, it would reconnect)
        ssh_server.close()
        link.close()
        asked.set()
        return handler.run("uname -s")
    monkeypatch.setattr(SSHHandler, name, ask)
    config = make_config(max_retries=8, retry_backoff=3.0)
    thread = (sw._SshConnectThread(config) if kind == "ssh"
              else sw._SerialSshConnectThread(config, "COM9"))
    thread.start()
    assert asked.wait(20)
    time.sleep(0.5)                                      # (it is at its retries)
    started = time.monotonic()
    thread.cancel()
    assert thread.wait(15000)
    assert time.monotonic() - started < 3
    assert qtutil.wait_for_teardowns(10)

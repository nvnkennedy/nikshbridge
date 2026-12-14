"""SSH sessions of the window with their engine in a worker process: the terminal, files, logs, a crash, the end."""

import os

import pytest

from nikshbridge.ssh import core
from nikshbridge.ssh.gui.session_widgets import SshSessionWidget


def text_of(term):
    return "\n".join(term.screen.row_text(i) for i in range(term.screen.total_rows))


@pytest.fixture
def session(gui, ssh_session):
    said, opened = [], []

    def make():
        widget = SshSessionWidget(ssh_session, "good", "")
        widget.resize(900, 600)
        widget.connected.connect(lambda ok, _msg: said.append(ok))
        widget.failed.connect(lambda msg: said.append(msg))
        widget.log.connect(make.log.append)
        widget.show()
        opened.append(widget)
        assert gui(lambda: said), "not connected"
        assert said[-1] is True, said
        return widget
    make.said, make.log = said, []
    yield make
    for widget in opened:
        worker = widget.handler.worker if widget.handler is not None else None
        widget.close_session()
        if worker is not None:
            assert gui(lambda: not worker.alive), "the worker outlives its session"
        widget.deleteLater()


def test_the_engine_is_in_another_process(session):
    widget = session()
    assert isinstance(widget.handler, core._SSHHandler) and widget.handler.worker.process.pid != os.getpid()


def test_typing_and_output(session, gui):
    widget = session()
    assert gui(lambda: "$" in text_of(widget.term))
    widget._send(b"hello worker\r")
    assert gui(lambda: "hello worker" in text_of(widget.term))


def test_the_files_page_lists_and_sends(session, gui, ssh_server, tmp_path):
    (ssh_server.root / "there.txt").write_text("x")
    widget = session()
    assert gui(lambda: hasattr(widget.sftp_page, "remote")), session.log
    page = widget.sftp_page
    widget.inner.setCurrentWidget(page)
    remote = page.remote
    assert gui(lambda: "there.txt" in names(remote)), names(remote)
    (tmp_path / "sent.bin").write_bytes(b"y" * 100_000)
    remote._upload_paths([str(tmp_path / "sent.bin")])
    assert gui(lambda: (ssh_server.root / "sent.bin").exists() and (ssh_server.root / "sent.bin").stat().st_size == 100_000)


def names(pane):
    tree = next(getattr(pane, n) for n in ("tree", "table", "view") if hasattr(pane, n))
    model = tree.model()
    return [str(model.index(r, 0).data()) for r in range(model.rowCount())]


def test_a_crash_ends_only_its_own_session_and_it_comes_back(session, gui):
    first, second = session(), session()
    assert gui(lambda: "$" in text_of(second.term))
    old = first.handler.worker
    count = len(session.said)
    old.process.kill()
    assert gui(lambda: len(session.said) > count), "the end of the worker is not shown"
    second._send(b"still here\r")
    assert gui(lambda: "still here" in text_of(second.term))
    assert gui(lambda: first.handler is not None and first.handler.worker is not old and session.said[-1] is True, 40), "not connected again"
    first._send(b"back again\r")
    assert gui(lambda: "back again" in text_of(first.term))


def test_a_wrong_password_is_said(gui, ssh_session):
    widget = SshSessionWidget(ssh_session, "wrong", "")
    said = []
    widget.failed.connect(said.append)
    widget.show()
    assert gui(lambda: said) and "uthenticat" in said[0]
    widget.close_session()


def test_closing_while_it_connects_leaves_no_worker(gui, ssh_session, monkeypatch):
    made = []
    real = core.Worker
    monkeypatch.setattr(core, "Worker", lambda: made.append(real()) or made[-1])
    for wait in (0, 0.2, 0.5):
        widget = SshSessionWidget(ssh_session, "good", "")
        widget.show()
        gui(lambda: False, wait)
        widget.close_session()
        widget.deleteLater()
    assert gui(lambda: made and not any(w.alive for w in made), 20)


# ---- serial: a port whose lines are joined, so what is sent comes back ----
@pytest.fixture
def joined_port(monkeypatch):
    from nikshbridge.worker import client
    monkeypatch.setattr(client, "_START", "import serial; serial.Serial = lambda port, baud, **kw: serial.serial_for_url('loop://', baud, **kw); "
                        + client._START)


def test_a_serial_port_in_its_worker(gui, joined_port):
    from nikshbridge.ssh.gui.session_widgets import SerialSessionWidget
    widget = SerialSessionWidget({"name": "Boot", "type": "serial", "device": "COM5", "baud": 115200})
    said = []
    widget.connected.connect(lambda ok, _msg: said.append(ok))
    widget.resize(900, 600)
    widget.show()
    assert gui(lambda: said) and said == [True]
    assert isinstance(widget.handler, core._SerialHandler)
    widget._send(b"one and another\r")
    assert gui(lambda: "one and another" in text_of(widget.term))
    worker = widget.handler.worker
    worker.process.kill()
    assert gui(lambda: said == [True, False]), "a port whose worker is gone still says it is open"
    widget.close_session()
    assert gui(lambda: not worker.alive)


def test_the_logs_page_follows_and_stops(session, gui):
    widget = session()
    logs = widget.logs_tab
    widget.inner.setCurrentWidget(logs)
    assert gui(lambda: logs.handler is not None)
    edit = next(getattr(logs, n) for n in ("cmd", "command", "cmd_edit", "source") if hasattr(logs, n))
    (edit.setEditText if hasattr(edit, "setEditText") else edit.setText)("echo hello")
    logs._start()
    assert gui(lambda: "ok" in logs.view.toPlainText()), logs.view.toPlainText()
    (edit.setEditText if hasattr(edit, "setEditText") else edit.setText)("hang")
    logs._start()
    gui(lambda: False, 1)
    logs._stop()
    assert gui(lambda: not logs._running(logs._stopping), 10)

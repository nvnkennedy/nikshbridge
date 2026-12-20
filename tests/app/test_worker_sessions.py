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


def test_a_folder_goes_on_after_a_refused_file_both_ways(session, gui, ssh_server, tmp_path, monkeypatch):
    """The copy runs in the window's process, what reads and writes on the target in the worker's: reasons, sizes and long paths pass."""
    import sshserver
    was = sshserver.StubSFTP.open
    monkeypatch.setattr(sshserver.StubSFTP, "open", lambda self, path, flags, attr: sshserver.paramiko.SFTP_PERMISSION_DENIED
                        if "secret" in path else was(self, path, flags, attr))
    inside = {"a.txt": b"a" * 70_000, "secret.txt": b"s", "sub/z.txt": b"z"}
    for top in (ssh_server.root / "log", tmp_path / "mine"):
        for name, data in inside.items():
            (top / name).parent.mkdir(parents=True, exist_ok=True)
            (top / name).write_bytes(data)
    widget = session()
    assert gui(lambda: hasattr(widget.sftp_page, "remote")), session.log
    widget.inner.setCurrentWidget(widget.sftp_page)
    remote, said = widget.sftp_page.remote, []
    remote.notify.connect(lambda text, kind: said.append((text, kind)))
    assert gui(lambda: "log" in names(remote))
    here = tmp_path
    while len(str(here)) < 280:                     # (longer than Windows' old limit)
        here = here / ("a_long_folder_name_" + "x" * 30)
    assert remote.queue_download("/log", str(here), True)
    assert gui(lambda: said), session.log
    assert said[0] == ("2 of 3 files copied\nlog: not secret.txt: the target does not allow reading it", "warn")
    found = "\\\\?\\" + str(here) if os.name == "nt" else str(here)
    assert open(os.path.join(found, "a.txt"), "rb").read() == inside["a.txt"] and os.path.isfile(os.path.join(found, "sub", "z.txt"))
    remote.queue_upload(str(tmp_path / "mine"), "/back")
    assert gui(lambda: len(said) > 1), session.log
    assert said[1][0].startswith("2 of 3 files copied\nback: not secret.txt: ") and said[1][1] == "warn", said
    assert (ssh_server.root / "back" / "a.txt").read_bytes() == inside["a.txt"] and not (ssh_server.root / "back" / "secret.txt").exists()
    import shutil
    shutil.rmtree("\\\\?\\" + str(tmp_path) if os.name == "nt" else str(tmp_path), ignore_errors=True)


def test_shared_memory_is_written_in_place_and_said(session, gui, ssh_server, tmp_path, monkeypatch):
    import sshserver
    (ssh_server.root / "shm").mkdir()
    monkeypatch.setattr(sshserver.StubSFTP, "canonicalize", lambda self, path: "/dev/shmem" + path[4:] if path.startswith("/shm") else path)
    widget = session()
    assert gui(lambda: hasattr(widget.sftp_page, "remote")), session.log
    widget.inner.setCurrentWidget(widget.sftp_page)
    (tmp_path / "x.bin").write_bytes(b"x" * 5000)
    widget.sftp_page.remote.queue_upload(str(tmp_path / "x.bin"), "/shm/x.bin")
    there = ssh_server.root / "shm" / "x.bin"
    assert gui(lambda: there.exists() and there.stat().st_size == 5000), session.log
    assert "posix_rename" not in ssh_server.server.rename_calls and "rename" not in ssh_server.server.rename_calls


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
    # Stop does not cut short the question what log tools the target has: a stream stopped while it is asked ends when it is answered,
    # or at its limit (LogTarget._TIMEOUT, 10 s: this server never answers it), and then by Ctrl-C, TERM and KILL (up to ~13 s).
    # The wait was 10 s, the question's own limit: here it ended after 9.5 s, on macOS (CI, 19. and 20.12.) after more than 10.
    from nikshbridge.ssh.gui.log_sources import LogTarget
    assert gui(lambda: not logs._running(logs._stopping), LogTarget._TIMEOUT + 15)


def test_a_shell_that_is_late_is_tried_again_and_a_no_is_taken(gui, ssh_session, ssh_server, monkeypatch):
    """Through the worker, too: right after a restart a target takes the login before it can start a shell."""
    import paramiko

    from nikshbridge.ssh.gui import session_widgets
    monkeypatch.setattr(session_widgets, "_SHELL_RETRY_MS", 100)
    was, tries = ssh_server.server.check_channel_request, []

    def booting(kind, chanid):
        tries.append(kind)
        return paramiko.OPEN_FAILED_RESOURCE_SHORTAGE if len(tries) <= 2 else was(kind, chanid)

    def no(kind, chanid):
        tries.append(kind)
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
    for answer in (booting, no):
        tries.clear()
        monkeypatch.setattr(ssh_server.server, "check_channel_request", answer)
        said, widget = [], SshSessionWidget(ssh_session, "good", "")
        widget.connected.connect(lambda ok, _msg, said=said: said.append(ok))
        widget.failed.connect(lambda _msg, said=said: said.append("failed"))
        widget.show()
        assert gui(lambda said=said: said, 30)
        assert said == ([True] if answer is booting else ["failed"]) and (len(tries) > 2) is (answer is booting), tries
        widget.close_session()
        widget.deleteLater()
        # (one made-up server answers every connection: what the first widget still does while it goes - a retry, a channel of a
        #  link that closes - must not be counted for the second; CI Linux 19.12. counted three for the "no", cause NOT PROVEN)
        from nikshbridge.gui import qtutil
        qtutil.wait_for_teardowns(10)
        gui(lambda: False, 0.5)

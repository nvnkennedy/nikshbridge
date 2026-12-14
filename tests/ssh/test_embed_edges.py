"""The edges of hosting NikShBridge: a NikShBridge of the first protocol version, the
end in the middle of something else, answers that must come, passwords."""

from __future__ import annotations

import os
import sys
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt                                        # noqa: E402
from PySide6.QtGui import QFocusEvent                                # noqa: E402
from PySide6.QtWidgets import QWidget                                # noqa: E402

import test_control                                                  # noqa: E402
import test_embed_host                                               # noqa: E402
from test_control import ROOT, _child_env, wait_until                # noqa: E402
from test_embed_host import refusal, result                          # noqa: E402

bridge = test_control.bridge                    # the fixtures
no_sessions = test_embed_host.no_sessions

_START = "from shellcentral.gui.app import main; sys.exit(main())"


def _launch(code):
    from shellcentral.embed_client import ShellCentralProcess
    return ShellCentralProcess.launch(command=[sys.executable, "-c", code], env=_child_env(),
                                      cwd=ROOT)


# ------------------------------------------------------------------ the end
def test_hanging_up_does_not_cut_the_wait_of_shutdown_short():
    """shutdown(wait=10), then the host goes: the sessions keep their 10 s."""
    gui = _launch("import sys, time; from shellcentral.gui import control, qtutil\n"
                  "control._QUIT_WAIT, control._END_LIMIT = 0.5, 1.0\n"
                  "qtutil.wait_for_teardowns = lambda timeout=0: time.sleep(4)\n" + _START)
    gui.call("shutdown", wait=10)
    gui.process.stdin.close()
    assert gui.process.wait(timeout=30) == 0


class _Native:
    """What OwnedWindow asks of Windows, with a host that is there and visible."""
    def __init__(self):
        self.watching = True

    def client_size(self, _handle):
        return 800, 600

    def client_rect(self, _handle):
        return 0, 0, 800, 600

    visible_rect = window_rect = client_rect

    def alive(self, _handle):
        return True

    shown = enabled = alive

    def root(self, handle):
        return handle

    def unwatch(self):
        self.watching = False

    def __getattr__(self, _name):
        return lambda *args: None


def test_an_owned_window_stays_away_once_it_ends(qapp, monkeypatch):
    """Its timer or a system event may still come while the program ends."""
    from shellcentral.gui import control
    monkeypatch.setattr(control, "_native", _Native)
    monkeypatch.setattr(control.QApplication, "quit", lambda: None)

    class Widget(QWidget):
        def shutdown(self, wait):
            pass
    widget = Widget()
    widget.native = native = control.OwnedWindow(widget, 26)
    assert widget.isVisible()
    control.end_process(widget, 0)
    native._tick()
    assert not widget.isVisible() and not native._native.watching
    assert not native._timer.isActive()
    widget.deleteLater()


@pytest.mark.skipif(os.name != "nt", reason="Windows' event hooks")
def test_the_hooks_callback_outlives_the_hook(qapp):
    """unwatch() is called from inside it (the host's window has gone): freed there,
    the code that is running would be gone."""
    from shellcentral.gui import control
    widget, native = QWidget(), control._Win32()
    native.watch(int(widget.winId()), lambda: None)
    function = native._hook[1]
    native.unwatch()
    native.unwatch()
    assert native._hook == ([], function)


def test_a_widget_deleted_as_python_ends_raises_nothing(monkeypatch):
    """No thread can be started then; PyQt ends the program for an exception in a
    slot. One that was asked to end already is left alone."""
    from shellcentral import embed_qt

    class Client:
        is_running, asked_to_end, closed = True, False, 0

        def close(self):
            Client.closed += 1

    def no_thread(_self):
        raise RuntimeError("can't create new thread at interpreter shutdown")
    life = embed_qt._Life()
    life.took(Client())
    with monkeypatch.context() as patch:
        patch.setattr(embed_qt.threading.Thread, "start", no_thread)
        embed_qt._widget_gone([life])
    assert life.over
    life.client.asked_to_end = True
    embed_qt._widget_gone([life])
    time.sleep(0.1)
    assert Client.closed == 0


def test_a_refused_host_widget_is_not_left_in_its_parent(qapp):
    from shellcentral.embed_qt import ShellCentralHost
    parent = QWidget()
    with pytest.raises(ValueError):
        ShellCentralHost(parent, hosting="beside")
    assert parent.children() == []


# ------------------------------------------------------------------ the first protocol version
def test_coming_back_gives_an_older_shell_central_the_keyboard(qapp):
    from shellcentral.embed_qt import ShellCentralHost

    class Client:
        window, features = 0, []

        def __init__(self):
            self.sent = []

        def allow_foreground(self):
            pass

        def call_async(self, cmd, callback=None, **args):
            self.sent.append((cmd, args))
    view = ShellCentralHost(autostart=False)
    view.client = client = Client()
    back = QFocusEvent(QFocusEvent.Type.FocusIn, Qt.FocusReason.ActiveWindowFocusReason)
    view.focusInEvent(back)
    assert client.sent == [("focus", {})]        # (it refuses an argument)
    client.features = ["focus_keep"]
    view.focusInEvent(back)
    assert client.sent[1:] == [("focus", {"keep": True})]
    view.client = None
    view.deleteLater()


def test_confirm_close_with_an_older_shell_central(monkeypatch):
    from shellcentral.embed_client import ShellCentralError, ShellCentralProcess
    old, sent = ShellCentralProcess.__new__(ShellCentralProcess), []
    old.ready = {"protocol": 1}
    rows = [{"session": "s1"}]

    def request(cmd, args, timeout):
        sent.append((cmd, args))
        return rows if cmd == "sessions" else True
    monkeypatch.setattr(old, "_request", request)
    assert old.confirm_close() == {"ok": True, "asked": True, "sessions": rows,
                                   "unsaved_editors": None}
    assert sent == [("sessions", {}), ("confirm_close", {})]
    with pytest.raises(ShellCentralError, match="confirm_close_detail"):
        old.confirm_close(ask=False)             # it cannot but ask
    assert len(sent) == 2


# ------------------------------------------------------------------ answers
def test_a_line_that_is_no_object_does_not_stop_the_reader():
    gui = _launch("import sys; print('5'); print('[1]'); print('null', flush=True)\n" + _START)
    try:
        assert gui.call("ping")["protocol"] == 1
    finally:
        assert gui.close(wait=0) == 0


def test_events_nobody_polls_do_not_pile_up_for_ever():
    from shellcentral import embed_client
    gui = embed_client.ShellCentralProcess.__new__(embed_client.ShellCentralProcess)

    class Process:
        stdout = stderr = ()

        def wait(self, _timeout=None):
            return 0
    gui.__init__(Process())
    assert wait_until(lambda: gui._exit_code == 0)
    for number in range(embed_client._INBOX + 10):
        gui._on_event({"event": "log", "text": str(number)})
    assert len(gui.poll_events()) == embed_client._INBOX


def test_confirm_close_is_answered_whatever_happens_to_the_question(bridge, monkeypatch):
    from shellcentral.gui import control
    monkeypatch.setattr(control.QApplication, "quit", lambda: None)

    def broken():
        raise RuntimeError("no question")
    monkeypatch.setattr(bridge.widget, "confirm_close", broken)
    rid = bridge.request("confirm_close")
    assert wait_until(lambda: bridge.out.reply(rid), 5)
    assert "no question" in bridge.out.reply(rid)["error"]

    monkeypatch.setattr(bridge.widget, "confirm_close", lambda: bridge.finish(0) or False)
    rid = bridge.request("confirm_close")        # NikShBridge ends while it is asked
    assert wait_until(lambda: bridge.out.reply(rid), 5)
    wait_until(lambda: False, 0.2)
    answers = [m for m in bridge.out.lines if m.get("id") == rid]
    assert len(answers) == 1 and "has shut down" in answers[0]["error"]


# ------------------------------------------------------------------ passwords
def test_a_password_of_the_wrong_type_is_not_repeated(bridge):
    for key in ("password", "jump_password"):
        said = refusal(bridge, "connect_ssh", host="10.0.0.5", **{key: 83741})
        assert key in said and "83741" not in said


def test_a_new_session_never_gets_a_password_left_in_the_vault(bridge, no_sessions):
    """The vault finds a password by the session's name, on Windows in any case."""
    store = no_sessions
    good = dict(kind="ssh", host="10.0.0.6", username="root")
    store._set_secret("Bench", "secret")
    try:
        assert "password" in refusal(bridge, "save_session", name="Bench", **good)
        assert store.names() == []
        result(bridge, "save_session", name="console", kind="serial", device="COM7")
        result(bridge, "save_session", name="other", **good)
        assert store.password("Bench") == "secret"
    finally:
        store._set_secret("Bench", None)

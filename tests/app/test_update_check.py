"""Check for updates (findings 17.12., ADB Central 2: "update just do 'Checking for updates…' and not really updates"; decided 18.12.:
hidden inside a host, alone always a real answer). NikShBridge is not on PyPI yet: that is said as it is, not "Couldn't reach PyPI".
Nothing here reaches the network."""
import io
import json
import urllib.error

import pytest

from nikshbridge import update

_ASK = update.latest_or_why              # (the real one: the conftest makes PyPI "not answer" for every other test)


def _reply(payload):
    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False
    return Reply(json.dumps(payload).encode())


def test_pypi_answers_its_version(monkeypatch):
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda *a, **k: _reply({"info": {"version": "1.0.1"}}))
    assert _ASK() == ("1.0.1", "")


def test_not_on_pypi_is_not_a_network_fault(monkeypatch):
    def missing(*_a, **_k):
        raise urllib.error.HTTPError(update.PYPI_JSON, 404, "Not Found", {}, None)
    monkeypatch.setattr(update.urllib.request, "urlopen", missing)
    assert _ASK() == ("", "not_listed")


def test_no_network_is_said_so(monkeypatch):
    def away(*_a, **_k):
        raise urllib.error.URLError("no route")
    monkeypatch.setattr(update.urllib.request, "urlopen", away)
    assert _ASK() == ("", "unreachable")


@pytest.mark.parametrize("why, words", [("not_listed", "not on PyPI yet"), ("unreachable", "Couldn't reach PyPI")])
def test_the_answer_says_what_happened(gui, monkeypatch, why, words):
    from PySide6.QtWidgets import QMessageBox, QWidget
    from nikshbridge.gui import updater
    said = []
    for kind in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, kind, lambda _p, _t, text, *a, **k: said.append(text))
    updater._on_result(QWidget(), "", manual=True, why=why)
    assert said and words in said[0], said


def test_inside_a_host_there_is_no_update_check(gui, monkeypatch):
    from nikshbridge.gui import main_window, updater
    asked = []
    monkeypatch.setattr(updater, "check_now", lambda window: asked.append(window))
    win = main_window.MainWindow(options=main_window.WindowOptions(embedded=True))
    try:
        action = win.named_actions.get("updates")
        assert action is None or not action.isVisible()
        win.check_updates()
        assert asked == []
    finally:
        win.shut_down()
        win.deleteLater()


def test_alone_the_check_is_offered(gui, monkeypatch):
    from nikshbridge.gui import main_window, updater
    asked = []
    monkeypatch.setattr(updater, "check_now", lambda window: asked.append(window))
    win = main_window.MainWindow()
    try:
        assert win.named_actions["updates"].isVisible()
        win.check_updates()
        assert asked == [win]
    finally:
        win.shut_down()
        win.deleteLater()

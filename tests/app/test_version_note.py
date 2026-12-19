"""M5 (item 36, the picture "M5 + M6" OKed 18.12.): at the start, at most once a day, PyPI is asked in the background; a newer
NikShBridge gives a quiet note in the status bar (What's new, Update..., x hides it until the next version); nothing newer or no network:
nothing. Settings > Startup turns it off; never inside a host. Made-up PyPI answers only: nothing here reaches the network."""
import time

import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def pypi(monkeypatch):
    from nikshbridge import update
    asked = []
    answer = {"now": ("9.9.9", "")}

    def latest_or_why(timeout=5.0):
        asked.append(time.monotonic())
        return answer["now"]
    monkeypatch.setattr(update, "latest_or_why", latest_or_why)
    answer["asked"] = asked
    return answer


@pytest.fixture
def fresh_settings():
    from nikshbridge.gui import settings
    keys = ("update_note", "update_note_asked_at", "update_note_hidden_for")
    before = {key: settings.get(key) for key in keys}
    settings.save({"update_note": True, "update_note_asked_at": 0, "update_note_hidden_for": ""})
    yield settings
    settings.save(before)


def _note(gui, options=None):
    from nikshbridge.gui import main_window, version_note
    win = main_window.MainWindow(options=options) if options is not None else main_window.MainWindow()
    note = version_note.VersionNote(win)
    note.start()
    return win, note


def _close(win):
    win.shut_down()
    win.deleteLater()


def test_a_newer_version_is_a_quiet_note(gui, pypi, fresh_settings):
    win, note = _note(gui)
    try:
        assert gui(lambda: note.shown_for == "9.9.9", 10)
        assert "NikShBridge 9.9.9 is out" in note.text() and not note.isHidden()
    finally:
        _close(win)


def test_nothing_newer_or_no_network_shows_nothing(gui, pypi, fresh_settings):
    for answer in (("0.0.1", ""), ("", "unreachable"), ("", "not_listed")):
        pypi["now"] = answer
        fresh_settings.save({"update_note_asked_at": 0})
        win, note = _note(gui)
        try:
            gui(lambda: len(pypi["asked"]) > 0 and not note.asking, 10)
            assert note.shown_for is None and note.isHidden()
        finally:
            _close(win)
        pypi["asked"].clear()


def test_x_hides_it_until_the_next_version(gui, pypi, fresh_settings):
    win, note = _note(gui)
    try:
        assert gui(lambda: note.shown_for == "9.9.9", 10)
        note.hide_until_next()
        assert note.isHidden() and fresh_settings.get("update_note_hidden_for") == "9.9.9"
    finally:
        _close(win)
    fresh_settings.save({"update_note_asked_at": 0})
    win, note = _note(gui)
    try:
        gui(lambda: not note.asking and pypi["asked"], 10)
        assert note.shown_for is None                    # (the same version: hidden)
    finally:
        _close(win)
    pypi["now"] = ("9.9.10", "")
    fresh_settings.save({"update_note_asked_at": 0})
    win, note = _note(gui)
    try:
        assert gui(lambda: note.shown_for == "9.9.10", 10)
    finally:
        _close(win)


def test_asked_at_most_once_a_day(gui, pypi, fresh_settings):
    win, note = _note(gui)
    gui(lambda: not note.asking and pypi["asked"], 10)
    _close(win)
    win, note = _note(gui)
    try:
        time.sleep(0.2)
        assert len(pypi["asked"]) == 1
    finally:
        _close(win)


def test_never_in_a_host_and_not_when_turned_off(gui, pypi, fresh_settings):
    from nikshbridge.gui import main_window
    win, _note_ = _note(gui, main_window.WindowOptions(embedded=True))
    _close(win)
    fresh_settings.save({"update_note": False})
    win, _note_ = _note(gui)
    _close(win)
    time.sleep(0.2)
    assert pypi["asked"] == []


def test_the_switch_is_in_settings_startup():
    from nikshbridge.gui import settings_api
    startup = next(s for s in settings_api._sections() if s["key"] == "startup")
    assert "update_note" in [f["key"] for f in startup["fields"]]


def test_the_window_carries_the_note_and_asks_after_its_start(gui, pypi, fresh_settings):
    from nikshbridge.gui import main_window
    win = main_window.MainWindow()
    win.show()
    try:
        note = win._version_note
        assert note.parent() is not None and note.isHidden()
        assert gui(lambda: note.shown_for == "9.9.9", 15) and len(pypi["asked"]) == 1
    finally:
        _close(win)
    hosted = main_window.MainWindow(options=main_window.WindowOptions(embedded=True))
    try:
        assert getattr(hosted, "_version_note", None) is None
    finally:
        _close(hosted)

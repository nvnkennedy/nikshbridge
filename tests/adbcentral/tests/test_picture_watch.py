"""A picture that stands still although the device's screen changes is noticed,
told with what is known, and started again (gui/picture_watch.py)."""
import os
import types

import pytest

pytest.importorskip("PySide6")

from adbcentral.gui import mirror_panel as mp, picture_watch as pw  # noqa: E402
from test_screen_start_and_zoom import _pump, _showing, panel  # noqa: E402,F401  (a fixture)


class _Scene:
    """A window's picture, a device's screen and the time."""

    def __init__(self):
        self.now, self.here, self.there, self.asked = 1000.0, "a", "A", 0
        self.watch = pw.Watch(lambda: self.here, self.screen, clock=lambda: self.now, wait=self.wait)

    def screen(self):
        self.asked += 1
        return self.there

    def wait(self, seconds):
        self.now += seconds

    def look(self, seconds=5):
        self.now += seconds
        return self.watch.look()


def test_a_moving_picture_asks_the_device_nothing():
    scene = _Scene()
    for n in range(20):
        scene.here = str(n)
        assert not scene.look()
    assert scene.asked == 0


def test_a_device_on_which_nothing_happens_is_fine():
    scene = _Scene()
    assert not any(scene.look() for _ in range(50))
    assert scene.asked > 5


def test_two_changes_that_are_not_seen_here_are_a_standstill():
    scene = _Scene()
    for _ in range(4):
        assert not scene.look()
    since = scene.watch.since
    scene.there = "B"
    assert not scene.look()
    assert not scene.look()  # (nothing more happens there)
    scene.there = "C"
    assert scene.look() and scene.watch.changes == 2 and scene.watch.since == since


def test_a_picture_that_is_only_late_is_fine():
    scene = _Scene()
    for _ in range(4):
        scene.look()
    for n in range(10):
        scene.there = f"B{n}"
        scene.wait = lambda seconds, n=n: setattr(scene, "here", f"b{n}")
        scene.watch._wait = scene.wait
        assert not any(scene.look() for _ in range(3))


def test_what_cannot_be_looked_at_is_no_standstill():
    scene = _Scene()
    scene.there = None
    assert not any(scene.look() for _ in range(10))  # (screencap refused)
    scene.here = None
    scene.there = "A"
    assert not any(scene.look() for _ in range(10))  # (the window is hidden)


@pytest.mark.parametrize("said, told", [
    ("5d41402abc4b2a76b9719d911017c592  -\n", "5d41402abc4b2a76b9719d911017c592"),
    ("d41d8cd98f00b204e9800998ecf8427e  -\n", None),  # of nothing
    ("screencap: not found\n", None)])
def test_the_device_makes_the_checksum(said, told):
    asked = []
    handler = types.SimpleNamespace(
        _run=lambda args, **_k: asked.append(args) or types.SimpleNamespace(stdout=said),
        _screencap_candidates=lambda display: [4630946650788219010, display])
    assert pw.screen_of(handler) == told
    assert asked[0] == ["shell", "screencap | md5sum"]
    asked.clear()
    assert pw.screen_of(handler, 2) == told
    assert asked[0] == ["shell", "screencap -d 4630946650788219010 | md5sum"]
    assert len(asked) == (1 if told else 2)


@pytest.mark.skipif(os.name != "nt", reason="a window of Windows")
def test_a_window_that_is_gone_has_no_picture():
    assert pw.picture_of(None) is None and pw.picture_of(0x7FFFFFF0) is None


# ---- the panel ---------------------------------------------------------------------------
@pytest.fixture
def still(panel, qapp, monkeypatch):  # noqa: F811
    panel.resize(800, 600)
    panel.show()
    _pump(qapp, 50)
    _showing(panel, monkeypatch)
    panel._ensure_video_host().show()
    session = types.SimpleNamespace(log="INFO: Texture: 640x360", scrcpy_version="5.1", log_path=None, running=True)
    session.read_log = lambda: session.log
    panel._scrcpy, panel._launch_spec = session, {"display_id": None, "_retry": True}
    panel.handler = types.SimpleNamespace(_run=lambda *a, **k: None, serial="x")
    starts, logged = [], []
    monkeypatch.setattr(panel, "start", lambda **spec: starts.append(spec))
    monkeypatch.setattr(mp, "keep_scrcpy_log", lambda *_a: None)
    panel.log.connect(logged.append)
    found = [True]
    monkeypatch.setattr(pw.Watch, "look", lambda self: setattr(self, "changes", 2) or found[0])

    def look():
        panel._look_for_standstill()
        for _ in range(200):
            if not panel._still_jobs:
                break
            _pump(qapp, 10)

    yield types.SimpleNamespace(panel=panel, session=session, starts=starts, log=logged, look=look, found=found)
    panel._scrcpy = None


def test_a_standstill_is_told_and_the_screen_starts_again(still):
    still.look()
    assert still.starts == [{"display_id": None}]
    (line,) = still.log
    assert line.startswith("[WARNING]") and "has stood still since" in line
    assert "scrcpy 5.1" in line and "Texture: 640x360" in line and "starts again by itself" in line


def test_it_is_not_started_again_and_again(still):
    for _ in range(6):
        still.look()
    assert len(still.starts) == still.panel._STILL_RESTARTS
    assert sum("left as it is" in line for line in still.log) == 1


def test_a_paused_picture_is_named_and_left_to_the_user(still):
    still.session.log += "\nINFO: Display screen paused\nINFO: something else"
    still.look()
    still.look()
    assert not still.starts and len(still.log) == 1 and "Alt+Shift+Z" in still.log[0]
    still.session.log += "\nINFO: Display screen unpaused"
    still.found[0] = False
    still.look()
    assert len(still.log) == 1


@pytest.mark.parametrize("state", ["recording", "zoomed", "hidden"])
def test_it_looks_only_at_a_whole_picture_and_never_ends_a_recording(still, state):
    panel = still.panel
    if state == "recording":
        panel._recording = True
    elif state == "zoomed":
        panel._zoom = 2.0
    else:
        panel._video_host.hide()
    still.look()
    assert not still.starts and not still.log
    panel._recording, panel._zoom = False, 1.0

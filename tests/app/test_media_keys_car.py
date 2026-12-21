"""Media keys on a car (a bench test, 21.12., Android Automotive with com.carmaker.youtube playing):

    [WARNING] Next track: sent to com.carmaker.youtube, not confirmed (no change seen in 1.6 s)
    [WARNING] Previous track: sent to com.carmaker.youtube, not confirmed (no change seen in 1.6 s)
    [OK] Play / pause → com.carmaker.youtube        (four times; the user: "even though play pause shows success, it was not")

Two faults:
* The key went by ``cmd media_session dispatch``, which the shell sends as its own user; on the car it reached nothing. A car's own
  steering-wheel keys go through the car service, to what the car plays: ``cmd car_service inject-key``. That goes first on a car;
  only a command the device refuses (nothing was sent) is followed by another way: still one key.
* A change in ANY session counted as taken (another app's state, a radio's), so a key that did nothing was said as done. Only the
  app it went to counts now: its session's state, or its own player.

Made-up answers only; no device."""
from __future__ import annotations

import pytest

from nikshbridge.adb import mediakeys as mk
from nikshbridge.adb.exceptions import ADBError

YOUTUBE = "com.carmaker.youtube"
RADIO = "com.carmaker.radio"
NUMBERS = {"PLAYING": 3, "PAUSED": 2, "STOPPED": 1}


class _Car:
    """A head unit: *sessions* {package: [state, what is on, position]} in the stack's order; *takes*: the ways a key reaches the
    app (``car`` = the car service, ``input``, ``dispatch``); *refuses*: commands the device refuses (unknown, not allowed)."""

    def __init__(self, sessions, takes=("car",), refuses=(), front="com.android.car.carlauncher"):
        self.sessions, self.takes, self.refuses, self.front = sessions, set(takes), set(refuses), front
        self.sent, self.now, self.others = [], [0.0], []

    def ask(self):
        if self.sent:                           # (once a key went: something else on the car changes, a radio, a station)
            for change in self.others:
                change()
        out = ["MEDIA SESSION SERVICE (dumpsys media_session)", "  Sessions Stack - have 2 sessions:"]
        for package, (state, on, position) in self.sessions.items():
            out += [f"    {package} {package}/session (userId=10)", f"      package={package}", "      active=true",
                    f"      state=PlaybackState {{state={state}({NUMBERS[state]}), position={position}, active item id=1}}",
                    f"      metadata: size=4, description={on}, null"]
        out += ["@@A", "@@W", f"  mCurrentFocus=Window{{1f2 u10 {self.front}/{self.front}.Main}}", "@@I", "  mInputShown=false"]
        return "\n".join(out)

    def run(self, words):
        self.sent.append(list(words))
        way = {"car_service": "car", "media_session": "dispatch"}.get(words[1], "input") if words[0] == "cmd" else "input"
        if way in self.refuses:
            return False
        if way in self.takes:
            key = words[-1]
            state, on, position = self.sessions[YOUTUBE]
            if key in ("85", "play-pause"):
                self.sessions[YOUTUBE][0] = "PAUSED" if state == "PLAYING" else "PLAYING"
            elif key in ("87", "next"):
                self.sessions[YOUTUBE][1] = "another video"
            elif key in ("88", "previous"):
                self.sessions[YOUTUBE][1] = "the video before"
        return True

    def press(self, action, car=True):
        now, more = self.now, ({"car": True} if car else {})
        return mk.press(self.ask, self.run, action, wait=lambda s: now.__setitem__(0, now[0] + s),
                        clock=lambda: now[0], **more)


def _bench():
    return {YOUTUBE: ["PLAYING", "a video", 1000], RADIO: ["PAUSED", "FM 98.4", 0]}


@pytest.mark.parametrize("action, code", [("play-pause", "85"), ("next", "87"), ("previous", "88")])
def test_on_a_car_the_key_goes_as_the_steering_wheel_sends_it(action, code):
    car = _Car(_bench(), takes=("car",))
    assert car.press(action) == YOUTUBE
    assert car.sent == [["cmd", "car_service", "inject-key", code]]       # (one key, the car's way)


def test_a_car_that_refuses_the_car_service_gets_the_key_as_input_and_still_one():
    car = _Car(_bench(), takes=("input",), refuses=("car",))
    assert car.press("next") == YOUTUBE
    assert car.sent == [["cmd", "car_service", "inject-key", "87"], ["input", "keyevent", "87"]]


def test_a_car_that_refuses_both_is_asked_through_the_media_session():
    car = _Car(_bench(), takes=("dispatch",), refuses=("car", "input"))
    assert car.press("previous") == YOUTUBE
    assert car.sent[-1] == ["cmd", "media_session", "dispatch", "previous"] and len(car.sent) == 3


def test_a_key_that_reached_nothing_is_not_said_as_done_when_another_session_changes():
    """The four "[OK] Play / pause →" of the bench: YouTube did not pause, but something else on the car changed."""
    car = _Car(_bench(), takes=())                                       # (the key reaches nothing)
    car.others.append(lambda: car.sessions[RADIO].__setitem__(0, "STOPPED"))
    said = car.press("play-pause", car=False)
    assert said == f"sent to {YOUTUBE}, not confirmed (no change seen in 1.6 s)"


def test_play_counts_only_the_app_it_went_to():
    """The radio starting by itself is no Play for YouTube."""
    bench = _bench()
    bench[YOUTUBE][0] = "PAUSED"
    car = _Car(bench, takes=())
    car.others.append(lambda: car.sessions[RADIO].__setitem__(0, "PLAYING"))
    assert car.press("play", car=False).startswith(f"sent to {YOUTUBE}, not confirmed")


def test_not_a_car_goes_as_before_through_the_media_session():
    car = _Car(_bench(), takes=("dispatch",))
    assert car.press("next", car=False) == YOUTUBE
    assert car.sent == [["cmd", "media_session", "dispatch", "next"]]


def test_a_refused_key_everywhere_is_an_error():
    car = _Car(_bench(), takes=(), refuses=("car", "input", "dispatch"))
    with pytest.raises(ADBError, match="refused"):
        car.press("next")


def test_the_engine_asks_whether_it_is_a_car_once(monkeypatch):
    from nikshbridge.adb.core import ADBConfig, ADBHandler
    handler = ADBHandler(ADBConfig(serial="X1"))
    asked = []
    monkeypatch.setattr(handler, "is_automotive", lambda **k: asked.append(1) or True)
    seen = []
    monkeypatch.setattr(mk, "press", lambda ask, run, action, **k: seen.append(k.get("car")) or YOUTUBE)
    handler.media("next")
    handler.media("previous")
    assert seen == [True, True] and asked == [1]

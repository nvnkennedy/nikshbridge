"""Play, pause, next, previous: to whatever plays, and whether it took it.

Android hands a media key to a *media session*.  Apps have one; a web page in
a WebView (a head unit's web apps, its test browser) has none, and then
``cmd media_session dispatch`` says OK and nothing happens.  So the device is
asked who plays first, the key goes the way that reaches that one, and the
device is asked again:

1. a media session: ``cmd media_session dispatch``, as Android does it;
2. the window in front: the key itself (``input keyevent``), which a web
   page's player may take;
3. a page in front that plays, or was playing, when neither did: YouTube's own
   keys (k, Shift+N, Shift+P), never while something can be typed there.

What nothing took is an error that says what was found, not an OK.
"""
from __future__ import annotations

import re
import time

from .exceptions import ADBError

KEYS = {"play": 126, "pause": 127, "play-pause": 85, "next": 87, "previous": 88}
PAGE_KEYS = {"play": (39,), "pause": (39,), "play-pause": (39,), "next": (59, 42), "previous": (59, 44)}
SETTLE_S = 1.6  # for the player to react
POLL_S = 0.35

ASK = ("dumpsys media_session; echo @@A; dumpsys audio | grep -i 'piid:'; echo @@W; "
       "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'; echo @@I; "
       "dumpsys input_method | grep -m1 mInputShown")
_SESSION_RE = re.compile(r"^\s+package=(\S+)", re.M)
_PLAYER_RE = re.compile(r"piid:(\d+).*?u/pid:\s*(\d+)/(\d+).*?state:(\w+)", re.I)
_FRONT_RE = re.compile(r"m(?:CurrentFocus|FocusedApp)=.*?\s([\w.]+)/[\w.$]+")


class Playing:
    """What the device says plays, at one moment."""

    def __init__(self, said: str):
        sessions, _a, rest = (said or "").partition("@@A")
        audio, _w, rest = rest.partition("@@W")
        window, _i, keyboard = rest.partition("@@I")
        # {package: (state, what is on)} of the active sessions, first one first
        self.sessions = {}
        stack = sessions.partition("Sessions Stack")[2] or sessions
        marks = list(_SESSION_RE.finditer(stack))
        for at, found in enumerate(marks):
            part = stack[found.start():marks[at + 1].start() if at + 1 < len(marks) else len(stack)]
            if "active=false" in part:
                continue
            state = re.search(r"state=(?:PlaybackState \{state=)?([A-Z_]+\(\d+\)|\d+)", part)
            on = re.search(r"description=([^\n]*)", part)
            item = re.search(r"active item id=(-?\d+)", part)
            self.sessions.setdefault(found.group(1), (
                _state(state.group(1)) if state else "", on.group(1).strip() if on else "",
                item.group(1) if item else ""))
        # {player: state} of everything that makes sound
        self.players = {piid: state.lower() for piid, _uid, _pid, state in _PLAYER_RE.findall(audio)}
        front = _FRONT_RE.search(window)
        self.front = front.group(1) if front else ""
        self.typing = "mInputShown=true" in keyboard

    @property
    def sounding(self) -> bool:
        return "started" in self.players.values()

    @property
    def playing(self) -> bool:
        return self.sounding or any(state == "playing" for state, *_rest in self.sessions.values())


def _state(text: str) -> str:
    number = re.search(r"\d+", text)
    return {"0": "none", "1": "stopped", "2": "paused", "3": "playing", "6": "buffering"}.get(
        number.group(0) if number else "", text.lower())


def _took(action: str, before: Playing, now: Playing) -> bool:
    """Whether *action* has shown an effect."""
    if action in ("next", "previous"):
        if now.sessions != before.sessions:
            return True
        # (a page's player: the old sound ends, and another begins)
        return set(now.players) != set(before.players)
    if action == "play":
        return now.playing
    if action == "pause":
        return not now.playing
    return now.playing != before.playing or (
        [state for state, *_rest in now.sessions.values()]
        != [state for state, *_rest in before.sessions.values()])


def press(ask, run, action: str, *, wait=time.sleep, clock=time.monotonic) -> str:
    """Do *action* (:data:`KEYS`); returns who took it.

    *ask()* returns what :data:`ASK` prints, *run(words)* runs a device
    command and says whether it worked.  Raises ADBError when nothing took it."""
    said = ask()
    if "@@I" not in said:  # (a device that tells nothing: as Android does it)
        if run(["cmd", "media_session", "dispatch", action]) or run(["input", "keyevent", str(KEYS[action])]):
            return "not known"
        raise ADBError("the device refused the media key")
    before = Playing(said)
    if action == "play" and before.playing:
        return "it plays already"
    if action == "pause" and not before.playing:
        raise ADBError("nothing is playing on the device")

    def took() -> bool:
        until = clock() + SETTLE_S
        while True:
            wait(POLL_S)
            if _took(action, before, Playing(ask())):
                return True
            if clock() >= until:
                return False

    tried = []
    owner = next((name for name, (state, *_rest) in before.sessions.items() if state == "playing"),
                 next(iter(before.sessions), ""))
    # (a head unit's radio always has a session: what sounds, or did, without
    # one that plays is the page in front)
    page = bool(before.front and before.front not in before.sessions and before.players
                and not any(state == "playing" for state, *_rest in before.sessions.values()))

    def session() -> str:
        if not owner or not run(["cmd", "media_session", "dispatch", action]):
            return ""
        if took():
            return owner
        tried.append(f"{owner} got the key and did not react")
        return ""

    def window() -> str:
        if not before.front:
            return ""
        if run(["input", "keyevent", str(KEYS[action])]) and took():
            return before.front
        tried.append(f"{before.front}, which is in front, did not react to the media key")
        # its page's own keys, when it has a player of its own and nothing is typed
        if not page or before.typing:
            return ""
        keys = PAGE_KEYS[action]
        words = (["input", "keyevent", str(keys[0])] if len(keys) == 1
                 else ["input", "keycombination", *map(str, keys)])
        if run(words) and took():
            return before.front
        tried.append("nor to YouTube's own key for it")
        return ""

    for way in (window, session) if page else (session, window):
        done = way()
        if done:
            return done
    if not before.sessions:
        tried.insert(0, "no app on the device has media controls now (a web page has none)")
    raise ADBError("nothing took it: " + "; ".join(tried))

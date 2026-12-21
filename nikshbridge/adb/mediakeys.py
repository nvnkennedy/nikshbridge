"""Play, pause, next, previous: to whatever plays, and whether it took it.

Android hands a media key to a *media session*.  Apps have one; a web page in
a WebView (a head unit's web apps, its test browser) has none, and then
``cmd media_session dispatch`` says OK and nothing happens.  So the device is
asked who plays first, ONE key goes the way that reaches that one, and the
device is asked again:

1. the app in front plays the sound itself and has no session (a web page):
   YouTube's own keys (k, Shift+N, Shift+P) when YouTube is in front and
   nothing is typed there, else the media key itself (``input keyevent``);
2. else the media session that plays, or the last one that did:
   ``cmd media_session dispatch``, as Android does it.  On a car (Android
   Automotive) the key goes as its steering wheel sends it, through the car
   service (``cmd car_service inject-key``), to what the car plays: the shell's
   own dispatch reached nothing there (a bench test, 21.12.: Next and Previous
   "not confirmed" for the car's YouTube).  A way the device refuses sent
   nothing, so the next way is tried: still one key.

Never a second key: a player that reacts late took the first one, and a second
undid it (play / pause twice) or went two tracks on.  A key the device took
without a change seen is said as not confirmed, a warning; what nothing could
take (no session, no sound) is an error that says so.  A change counts only in
the app the key went to: a change elsewhere (a radio's state) said a key that
did nothing as done (the same bench: "even though play pause shows success, it
was not").
"""
from __future__ import annotations

import re
import time

from .exceptions import ADBError

KEYS = {"play": 126, "pause": 127, "play-pause": 85, "next": 87, "previous": 88}
PAGE_KEYS = {"play": (39,), "pause": (39,), "play-pause": (39,), "next": (59, 42), "previous": (59, 44)}
SETTLE_S = 1.6  # for the player to react
POLL_S = 0.35

# Cut down on the device: only the lines read here (the whole session list is
# long on a head unit, and it is asked a few times a second while waiting).  @@P:
# the app of each process that plays (its command line), to know whose sound it is.
ASK = ("dumpsys media_session | grep -E 'Sessions Stack|package=|active=|state=|description='; "
       "echo @@A; A=$(dumpsys audio | grep -i 'piid:'); echo \"$A\"; echo @@P; "
       "for p in $(echo \"$A\" | grep -o 'u/pid: *[0-9]*/[0-9]*' | cut -d/ -f3 | sort -u); do "
       "echo \"$p $(tr '\\0' ' ' < /proc/$p/cmdline 2>/dev/null)\"; done; echo @@W; "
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
        audio, told, owners = audio.partition("@@P")
        # {pid: app} of the processes that play; None when the device did not say
        self.owners = None
        if told:
            named = {}
            for line in owners.splitlines():
                words = line.split()
                if len(words) >= 2 and words[0].isdigit():
                    named[words[0]] = words[1].split(":")[0]  # (an app's other process: its app)
            # (no name at all: its processes could not be read - not "nobody's")
            self.owners = named if named or "piid:" not in audio.lower() else None
        # {package: (state, what is on, item)} of the active sessions, first one
        # first, and {package: position in ms} (a track started again: it jumps back)
        self.sessions = {}
        self.positions = {}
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
            where = re.search(r"position=(-?\d+)", part)
            self.positions.setdefault(found.group(1), int(where.group(1)) if where else None)
        # {player: state} of everything that makes sound, and {player: pid}
        found = _PLAYER_RE.findall(audio)
        self.players = {piid: state.lower() for piid, _uid, _pid, state in found}
        self.player_pids = {piid: pid for piid, _uid, pid, _state in found}
        front = _FRONT_RE.search(window)
        self.front = front.group(1) if front else ""
        self.typing = "mInputShown=true" in keyboard

    @property
    def sounding(self) -> bool:
        return "started" in self.players.values()

    @property
    def playing(self) -> bool:
        return self.sounding or any(state == "playing" for state, *_rest in self.sessions.values())

    def own_player(self, app: str):
        """The state of *app*'s own player (one in its process) that counts:
        "started", "paused" (also one that says stopped: a web page may stop
        its sound when it pauses), or "" for none (an idle or released one, the
        sounds of a home screen, is none); None when the device did not say
        whose they are."""
        if self.owners is None:
            return None
        states = {self.players.get(piid) for piid, pid in self.player_pids.items()
                  if self.owners.get(pid) == app}
        if "started" in states:
            return "started"
        return "paused" if states & {"paused", "stopped"} else ""


def _state(text: str) -> str:
    number = re.search(r"\d+", text)
    return {"0": "none", "1": "stopped", "2": "paused", "3": "playing", "6": "buffering"}.get(
        number.group(0) if number else "", text.lower())


def _took(action: str, before: Playing, now: Playing, target: str = "") -> bool:
    """Whether *action* to *target* has shown an effect."""
    if target and target in before.sessions:
        return _took_by(action, before, now, target)
    if action in ("next", "previous"):
        if now.sessions != before.sessions:
            return True
        if action == "previous" and target:  # (the same track from its start: back to its start)
            then, position = before.positions.get(target), now.positions.get(target)
            if then is not None and position is not None and position < then and (
                    position <= 1500 or position + 1500 < then):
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


def _took_by(action: str, before: Playing, now: Playing, app: str) -> bool:
    """Whether *action* has changed *app* itself: its session (what is on, its state, where it is), or its own player."""
    was, then = before.sessions[app], now.sessions.get(app)
    mine_was, mine_now = before.own_player(app), now.own_player(app)
    if action in ("next", "previous"):
        if then is not None and then[1:] != was[1:]:            # (another title, or another item)
            return True
        if action == "previous":  # (the same track from its start: back to its start)
            position, at = before.positions.get(app), now.positions.get(app)
            if position is not None and at is not None and at < position and (at <= 1500 or at + 1500 < position):
                return True
        return False
    playing_now = (then is not None and then[0] == "playing") or mine_now == "started"
    if action == "play":
        return playing_now
    if action == "pause":
        return not playing_now
    return playing_now != (was[0] == "playing" or mine_was == "started")


def _keys_for(action: str, car: bool) -> list:
    """The ways a key reaches a media session, the one to try first first."""
    dispatch = ["cmd", "media_session", "dispatch", action]
    if not car:
        return [dispatch]
    code = str(KEYS[action])
    return [["cmd", "car_service", "inject-key", code], ["input", "keyevent", code], dispatch]


def _send_one(run, ways) -> bool:
    """The first way the device takes: one key (a refused way sent nothing)."""
    return any(run(words) for words in ways)


def _is_youtube(app: str, youtube) -> bool:
    """Whether YouTube is open in *app*: one NikShBridge opened it in (a
    browser, its web app); a name alone does not say so."""
    return bool(app) and app in set(youtube or ())


def press(ask, run, action: str, *, wait=time.sleep, clock=time.monotonic, youtube=(), car=False) -> str:
    """Do *action* (:data:`KEYS`) with ONE key; returns who took it, or
    ``"sent to <app>, not confirmed (…)"`` when no change was seen.

    *ask()* returns what :data:`ASK` prints, *run(words)* runs a device
    command and says whether it worked.  *youtube*: the apps NikShBridge
    opened YouTube in (a browser, its web app).  *car*: Android Automotive (the
    key goes as the steering wheel sends it).  Raises ADBError when nothing could
    take it, or the device refused the key."""
    said = ask()
    if "@@I" not in said:  # (a device that tells nothing: as Android does it)
        ways = _keys_for(action, car)
        if not car:
            ways.append(["input", "keyevent", str(KEYS[action])])
        if _send_one(run, ways):
            return "not known"
        raise ADBError("the device refused the media key")
    before = Playing(said)
    if action == "play" and before.playing:
        return "it plays already"
    if action == "pause" and not before.playing:
        # (what Pause is for is so already: said as Play says "it plays already", no key)
        return "it is paused already" if before.sessions else "nothing plays"

    front = before.front
    playing = next((name for name, (state, *_rest) in before.sessions.items() if state == "playing"), "")
    owner = playing or next(iter(before.sessions), "")
    # The app in front plays a sound of its own, with no session of its own (a
    # web page).  When the device does not say whose the sounds are: the old
    # guess, a sound while no session plays.  (A head unit's radio always has a
    # session: what sounds, or did, without one that plays is the page in front.)
    state = before.own_player(front) if front else ""
    if state is None:
        own = bool(before.players) and not playing
    else:  # (a session that plays wins over a page that waits)
        own = state == "started" or (state == "paused" and not playing)
    if front and own and front not in before.sessions:
        target = front
        if _is_youtube(front, youtube) and not before.typing:
            keys = PAGE_KEYS[action]
            words = (["input", "keyevent", str(keys[0])] if len(keys) == 1
                     else ["input", "keycombination", *map(str, keys)])
        else:
            words = ["input", "keyevent", str(KEYS[action])]
    elif owner:
        target, words = owner, None
    else:
        raise ADBError("no app plays or has media controls now"
                       + (f" ({front} is in front)" if front else ""))
    if not _send_one(run, [words] if words is not None else _keys_for(action, car)):
        raise ADBError(f"the device refused the key for {target}")
    until = clock() + SETTLE_S
    while True:
        wait(POLL_S)
        try:
            now = ask()
        except Exception:  # (the key went: a look that failed is no change seen, never an error)
            now = ""
        if "@@I" in now and _took(action, before, Playing(now), target):  # (no answer: no change)
            return target
        if clock() >= until:
            return f"sent to {target}, not confirmed (no change seen in {SETTLE_S:g} s)"

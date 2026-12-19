"""A media key reaches what plays, a web page too, and is an error when nothing
took it; YouTube opens in its app, else its web app, else the browser."""
import pytest

from adbcentral import ADBError, mediakeys as mk
from test_engine_cli_features import handler

BROWSER = "org.chromium.webview_shell"


class _Device:
    """*session*: [package, state, what is on]; *page*: the state of a page's
    player in the app in front; *hears*: the ways the page listens to."""

    def __init__(self, session=None, page=None, front=BROWSER, hears=(), typing=False, owner=None,
                 late=0.0, position=None):
        self.session, self.page, self.front, self.hears = session, page, front, hears
        self.typing, self.sent, self.piid = typing, [], 55
        # *owner*: the app whose process plays the page's sound (None: the device does not say)
        self.owner, self.late, self.position = owner, late, position
        self.now, self.changes = [0.0], []

    def ask(self):
        for at, change in list(self.changes):  # (a player that reacts late)
            if self.now[0] >= at:
                change()
                self.changes.remove((at, change))
        out = ["MEDIA SESSION SERVICE (dumpsys media_session)", "  Sessions Stack - have 1 sessions:"]
        if self.session:
            package, state, on = self.session[:3]
            number = {"PLAYING": 3, "PAUSED": 2}[state]
            position = self.position if self.position is not None else 1
            out += [f"    Session {package}/x (userId=10)", f"      package={package}", "      active=true",
                    f"      state=PlaybackState {{state={state}({number}), position={position}, "
                    "active item id=1}",
                    f"      metadata: size=4, description={on}, null"]
        out.append("@@A")
        if self.page:
            out.append(f"  AudioPlaybackConfiguration piid:{self.piid} deviceIds:[3] "
                       f"type:android.media.AudioTrack u/pid:1010130/4242 state:{self.page} attr:x")
        if self.owner is not None:
            out += ["@@P", f"4242 {self.owner}"]
        out += ["@@W", f"  mCurrentFocus=Window{{1f2 u10 {self.front}/{self.front}.Main}}", "@@I",
                f"  mInputShown={'true' if self.typing else 'false'}"]
        return "\n".join(out)

    def run(self, words):
        self.sent.append(words[:3] if words[0] == "cmd" else words)
        toggles = {"started": "paused", "paused": "started", "stopped": "started"}
        if words[:2] == ["cmd", "media_session"]:
            if self.session:
                if words[3] == "previous" and self.position is not None:
                    change = lambda: setattr(self, "position", 0)  # noqa: E731 (the same track again)
                elif words[3] in ("next", "previous"):
                    change = lambda: self.session.__setitem__(2, "another")  # noqa: E731
                else:
                    change = lambda: self.session.__setitem__(  # noqa: E731
                        1, {"PLAYING": "PAUSED", "PAUSED": "PLAYING"}[self.session[1]])
                self.changes.append((self.now[0] + self.late, change))
        elif self.page and " ".join(words[1:]) in self.hears:
            if words[1] == "keycombination" or words[2] in ("87", "88"):
                self.piid += 1
            else:
                self.page = toggles[self.page]
        return True

    def press(self, action, youtube=()):
        now = self.now
        return mk.press(self.ask, self.run, action, wait=lambda s: now.__setitem__(0, now[0] + s),
                        clock=lambda: now[0], youtube=youtube)


@pytest.mark.parametrize("action", ["play-pause", "pause", "next", "previous"])
def test_an_app_with_media_controls_gets_the_key(action):
    device = _Device(session=["com.spotify.music", "PLAYING", "a song"])
    assert device.press(action) == "com.spotify.music"
    assert device.sent == [["cmd", "media_session", "dispatch"]]


@pytest.mark.parametrize("action, key", [("play-pause", "keyevent 39"), ("pause", "keyevent 39"),
                                         ("next", "keycombination 59 42"), ("previous", "keycombination 59 44")])
def test_youtube_in_a_web_page_gets_its_own_key_and_only_that(action, key):
    """(bench, 16.12.: Android said OK to a media session that was not there)
    The browser NikShBridge opened YouTube in counts as YouTube."""
    device = _Device(page="started", hears=(key,))
    assert device.press(action, youtube={BROWSER}) == BROWSER
    assert device.sent == [["input", *key.split()]]


def test_another_page_gets_the_media_key_and_no_letter():
    device = _Device(page="started", hears=("keyevent 85",))
    assert device.press("play-pause") == BROWSER and device.sent == [["input", "keyevent", "85"]]


def test_a_paused_radio_is_not_started_instead_of_the_page():
    device = _Device(session=["com.radio", "PAUSED", "FM"], page="started", hears=("keyevent 39",))
    assert device.press("play-pause", youtube={BROWSER}) == BROWSER and device.session[1] == "PAUSED"


def test_no_letter_goes_where_something_is_typed():
    device = _Device(page="started", hears=("keyevent 39",), typing=True)
    said = device.press("play-pause", youtube={BROWSER})
    assert said.startswith(f"sent to {BROWSER}, not confirmed")
    assert device.sent == [["input", "keyevent", "85"]]


def test_only_nothing_to_take_it_is_an_error():
    with pytest.raises(ADBError, match="no app plays or has media controls now"):
        _Device(front="com.home").press("next")
    assert _Device(session=["a.b", "PLAYING", "x"]).press("play") == "it plays already"


def test_pause_when_nothing_plays_says_so_without_an_error():
    """(1.6.1, the user: on the phone Pause while paused was red "nothing is playing on the
    device", while Play while playing said "it plays already".)  No key is sent."""
    paused = _Device(session=["com.maker.youtube", "PAUSED", "a video"])
    assert paused.press("pause") == "it is paused already" and paused.sent == []
    quiet = _Device(front="com.home")
    assert quiet.press("pause") == "nothing plays" and quiet.sent == []


def test_the_panel_says_paused_already_as_ok():
    pytest.importorskip("PySide6")
    from adbcentral.gui.controls_panel import ControlsPanel

    assert ControlsPanel._result_msg("Pause", "it is paused already") == "[OK] Pause: it is paused already"


# ---- one key per press (the user, 18.12.: never a second key; not confirmed is a warning)
def test_the_logs_case_goes_to_youtube_and_not_to_the_home_screen():
    """Bench 17.12. 09:18:06: the home screen in front, YouTube paused: the home
    got the media key and YouTube's own key, then YouTube's session; red."""
    device = _Device(session=["com.maker.youtube", "PAUSED", "a video"], page="paused",
                     front="com.maker.home", owner="com.maker.youtube", hears=("keyevent 85", "keyevent 39"))
    assert device.press("previous") == "com.maker.youtube"
    assert device.sent == [["cmd", "media_session", "dispatch"]]


def test_a_late_player_gets_one_key_and_a_warning():
    device = _Device(session=["com.maker.youtube", "PLAYING", "a video"], late=5.0)
    said = device.press("play-pause")
    assert said == "sent to com.maker.youtube, not confirmed (no change seen in 1.6 s)"
    assert device.sent == [["cmd", "media_session", "dispatch"]]  # (one key: never a second)


def test_previous_that_starts_the_same_video_again_is_taken():
    device = _Device(session=["com.maker.youtube", "PLAYING", "a video"], position=93000)
    assert device.press("previous") == "com.maker.youtube"
    assert len(device.sent) == 1


def test_the_question_is_lighter():
    """The session list is cut down on the device: only the lines read here."""
    assert "dumpsys media_session | grep" in mk.ASK


def test_the_panel_says_a_warning_for_not_confirmed():
    pytest.importorskip("PySide6")
    from adbcentral.gui.controls_panel import ControlsPanel

    said = ControlsPanel._result_msg("Previous track", "sent to com.x, not confirmed (no change seen in 1.6 s)")
    assert said == "[WARNING] Previous track: sent to com.x, not confirmed (no change seen in 1.6 s)"
    assert ControlsPanel._result_msg("Next track", "→ com.x") == "[OK] Next track → com.x"


def test_a_device_that_tells_nothing_is_asked_as_before(fake_adb):
    assert handler().media("play-pause") is True
    assert any("media_session dispatch" in " ".join(call) for call in
               [fake_adb.argv_after_adb(i) for i in range(len(fake_adb.calls))])


# ---- YouTube -----------------------------------------------------------------------------
def _opens(fake_adb, takes=(), starts=()):
    """The commands that open YouTube on a device with a test browser for every link."""
    anyone = f"  {BROWSER}/.Main"
    fake_adb.add("@@B", stdout="\n".join(
        [anyone, *(f"  {c}" for c in takes), "@@B", anyone, "@@L", anyone, *(f"  {c}" for c in starts), "@@E"]))
    fake_adb.add("am start", stdout="Starting: Intent { }")
    assert handler().open_url("youtube") is True
    sent = [" ".join(fake_adb.argv_after_adb(i)) for i in range(len(fake_adb.calls))]
    return [line for line in sent if "am start" in line]


def test_the_youtube_app_comes_first(fake_adb):
    (sent,) = _opens(fake_adb, ["com.google.android.youtube/.UrlActivity", "org.chromium.webapk.a1/x.Main"])
    assert sent.endswith("-p com.google.android.youtube")


def test_then_its_web_app(fake_adb):
    (sent,) = _opens(fake_adb, ["org.chromium.webapk.a1/x.Main"])
    assert sent.endswith("-p org.chromium.webapk.a1")


def test_a_web_app_that_is_only_an_icon_is_started(fake_adb):
    (sent,) = _opens(fake_adb, starts=["com.maker.webapps/com.maker.webapps.YouTubeActivity"])
    assert sent.endswith("-n com.maker.webapps/com.maker.webapps.YouTubeActivity")


def test_the_browser_only_when_there_is_neither(fake_adb):
    (sent,) = _opens(fake_adb)
    assert sent.endswith("https://www.youtube.com") and "-p" not in sent.split()


def test_the_browser_that_got_youtube_counts_as_youtube(fake_adb):
    """Its media keys then are YouTube's own (the page in it has no session)."""
    from test_engine_cli_features import handler as make

    anyone = f"  {BROWSER}/.Main"
    fake_adb.add("@@B", stdout="\n".join([anyone, "@@B", anyone, "@@L", anyone, "@@E"]))
    fake_adb.add("am start", stdout="Starting: Intent { }")
    device = make()
    assert device.open_url("youtube") is True
    assert BROWSER in device._youtube_pages


# ---- the second reader's cases (19.12.)
def test_a_playing_session_wins_over_a_paused_page_in_front():
    """The radio plays, a paused YouTube page is in front: Pause is for the radio;
    YouTube's k would have started the video while the radio went on."""
    device = _Device(session=["com.radio", "PLAYING", "FM"], page="paused", owner=BROWSER,
                     hears=("keyevent 39",))
    assert device.press("pause", youtube={BROWSER}) == "com.radio"
    assert device.sent == [["cmd", "media_session", "dispatch"]] and device.page == "paused"


def test_an_idle_player_of_the_app_in_front_makes_it_no_page():
    """A home screen keeps an idle player (its sounds): the key is still YouTube's."""
    device = _Device(session=["com.maker.youtube", "PAUSED", "a video"], page="idle",
                     front="com.maker.home", owner="com.maker.home")
    assert device.press("next") == "com.maker.youtube"
    assert device.sent == [["cmd", "media_session", "dispatch"]]


def test_an_empty_answer_while_waiting_is_no_change():
    """adb did not answer one look: that is not "it took it"."""
    device = _Device(session=["com.maker.youtube", "PLAYING", "a video"], late=5.0)
    asked = []

    def ask():
        asked.append(1)
        return device.ask() if len(asked) == 1 else ""

    now = device.now
    said = mk.press(ask, device.run, "pause", wait=lambda s: now.__setitem__(0, now[0] + s),
                    clock=lambda: now[0])
    assert said.startswith("sent to com.maker.youtube, not confirmed")


def test_a_device_that_names_no_app_for_a_sound_is_guessed_as_before():
    device = _Device(page="started", owner="", hears=("keyevent 39",))
    assert device.press("play-pause", youtube={BROWSER}) == BROWSER
    assert device.sent == [["input", "keyevent", "39"]]


def test_previous_from_early_in_a_track_is_taken():
    device = _Device(session=["com.maker.youtube", "PLAYING", "a video"], position=1000)
    assert device.press("previous") == "com.maker.youtube"


def test_a_name_with_youtube_alone_is_no_page_of_youtube():
    """Only where NikShBridge opened YouTube itself are YouTube's letters sent."""
    device = _Device(page="started", front="com.google.android.youtube",
                     owner="com.google.android.youtube", hears=("keyevent 85",))
    assert device.press("play-pause") == "com.google.android.youtube"
    assert device.sent == [["input", "keyevent", "85"]]


def test_the_youtube_hint_ends_with_another_link(fake_adb):
    from test_engine_cli_features import handler as make

    anyone = f"  {BROWSER}/.Main"
    fake_adb.add("@@B", stdout="\n".join([anyone, "@@B", anyone, "@@L", anyone, "@@E"]))
    fake_adb.add("am start", stdout="Starting: Intent { }")
    device = make()
    device.open_url("youtube")
    assert BROWSER in device._youtube_pages
    device.open_url("https://example.com/")
    assert not device._youtube_pages


def test_a_look_that_fails_after_the_key_is_no_error():
    """The key went: a look that times out says "not confirmed", never an error
    that has the user press again."""
    device = _Device(session=["com.maker.youtube", "PLAYING", "a video"], late=5.0)
    asked = []

    def ask():
        asked.append(1)
        if len(asked) > 1:
            raise ADBError("adb did not answer within 15 s")
        return device.ask()

    now = device.now
    said = mk.press(ask, device.run, "pause", wait=lambda s: now.__setitem__(0, now[0] + s),
                    clock=lambda: now[0])
    assert said.startswith("sent to com.maker.youtube, not confirmed") and len(device.sent) == 1


def test_a_page_whose_paused_player_says_stopped_still_gets_the_key():
    """A web page may stop its sound when it pauses: that is still its player."""
    device = _Device(page="stopped", owner=BROWSER, hears=("keyevent 39",))
    device.press("play-pause", youtube={BROWSER})
    assert device.sent == [["input", "keyevent", "39"]]


def test_the_youtube_app_itself_is_not_marked_for_youtubes_letters(fake_adb):
    from test_engine_cli_features import handler as make

    anyone = f"  {BROWSER}/.Main"
    fake_adb.add("@@B", stdout="\n".join(
        [anyone, "  com.google.android.youtube/.UrlActivity", "@@B", anyone, "@@L", anyone, "@@E"]))
    fake_adb.add("am start", stdout="Starting: Intent { }")
    device = make()
    assert device.open_url("youtube") is True
    assert not device._youtube_pages  # (an app has media controls: its own keys are the media keys)


def test_only_the_browser_youtube_opened_in_is_marked(fake_adb):
    """Every app that opens web links counted as YouTube (second reader, 19.12.)."""
    from test_engine_cli_features import handler as make

    links = [f"  {BROWSER}/.Main", "  com.other.browser/.Main"]
    fake_adb.add("@@B", stdout="\n".join([*links, "@@B", *links, "@@L", *links, "@@E"]))
    fake_adb.add("am start", stdout="Starting: Intent { }")
    fake_adb.add("dumpsys window", stdout=f"  mCurrentFocus=Window{{1f2 u0 {BROWSER}/{BROWSER}.Main}}\n")
    device = make()
    assert device.open_url("youtube") is True
    assert device._youtube_pages == frozenset({BROWSER})


def test_when_the_front_app_is_not_told_every_browser_stays_marked(fake_adb):
    from test_engine_cli_features import handler as make

    links = [f"  {BROWSER}/.Main", "  com.other.browser/.Main"]
    fake_adb.add("@@B", stdout="\n".join([*links, "@@B", *links, "@@L", *links, "@@E"]))
    fake_adb.add("am start", stdout="Starting: Intent { }")
    device = make()
    assert device.open_url("youtube") is True
    assert device._youtube_pages == frozenset({BROWSER, "com.other.browser"})

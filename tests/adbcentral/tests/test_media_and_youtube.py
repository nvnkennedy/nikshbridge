"""A media key reaches what plays, a web page too, and is an error when nothing
took it; YouTube opens in its app, else its web app, else the browser."""
import pytest

from adbcentral import ADBError, mediakeys as mk
from test_engine_cli_features import handler

BROWSER = "org.chromium.webview_shell"


class _Device:
    """*session*: [package, state, what is on]; *page*: the state of a page's
    player in the app in front; *hears*: the ways the page listens to."""

    def __init__(self, session=None, page=None, front=BROWSER, hears=(), typing=False):
        self.session, self.page, self.front, self.hears = session, page, front, hears
        self.typing, self.sent, self.piid = typing, [], 55

    def ask(self):
        out = ["MEDIA SESSION SERVICE (dumpsys media_session)", "  Sessions Stack - have 1 sessions:"]
        if self.session:
            package, state, on = self.session
            number = {"PLAYING": 3, "PAUSED": 2}[state]
            out += [f"    Session {package}/x (userId=10)", f"      package={package}", "      active=true",
                    f"      state=PlaybackState {{state={state}({number}), position=1, active item id=1}}",
                    f"      metadata: size=4, description={on}, null"]
        out.append("@@A")
        if self.page:
            out.append(f"  AudioPlaybackConfiguration piid:{self.piid} deviceIds:[3] "
                       f"type:android.media.AudioTrack u/pid:1010130/4242 state:{self.page} attr:x")
        out += ["@@W", f"  mCurrentFocus=Window{{1f2 u10 {self.front}/{self.front}.Main}}", "@@I",
                f"  mInputShown={'true' if self.typing else 'false'}"]
        return "\n".join(out)

    def run(self, words):
        self.sent.append(words[:3] if words[0] == "cmd" else words)
        toggles = {"started": "paused", "paused": "started"}
        if words[:2] == ["cmd", "media_session"]:
            if self.session:
                if words[3] in ("next", "previous"):
                    self.session[2] = "another"
                else:
                    self.session[1] = {"PLAYING": "PAUSED", "PAUSED": "PLAYING"}[self.session[1]]
        elif self.page and " ".join(words[1:]) in self.hears:
            if words[1] == "keycombination" or words[2] in ("87", "88"):
                self.piid += 1
            else:
                self.page = toggles[self.page]
        return True

    def press(self, action):
        now = [0.0]
        return mk.press(self.ask, self.run, action, wait=lambda s: now.__setitem__(0, now[0] + s),
                        clock=lambda: now[0])


@pytest.mark.parametrize("action", ["play-pause", "pause", "next", "previous"])
def test_an_app_with_media_controls_gets_the_key(action):
    device = _Device(session=["com.spotify.music", "PLAYING", "a song"])
    assert device.press(action) == "com.spotify.music"
    assert device.sent == [["cmd", "media_session", "dispatch"]]


@pytest.mark.parametrize("action, key", [("play-pause", "keyevent 39"), ("pause", "keyevent 39"),
                                         ("next", "keycombination 59 42"), ("previous", "keycombination 59 44")])
def test_a_web_page_without_controls_gets_its_own_key(action, key):
    """(bench, 16.12.: Android said OK to a media session that was not there)"""
    device = _Device(page="started", hears=(key,))
    assert device.press(action) == BROWSER
    assert device.sent[-1] == ["input", *key.split()]


def test_a_page_that_listens_to_the_media_key_gets_no_letter():
    device = _Device(page="started", hears=("keyevent 85",))
    assert device.press("play-pause") == BROWSER and device.sent == [["input", "keyevent", "85"]]


def test_a_paused_radio_is_not_started_instead_of_the_page():
    device = _Device(session=["com.radio", "PAUSED", "FM"], page="started", hears=("keyevent 39",))
    assert device.press("play-pause") == BROWSER and device.session[1] == "PAUSED"


def test_no_letter_goes_where_something_is_typed():
    device = _Device(page="started", hears=("keyevent 39",), typing=True)
    with pytest.raises(ADBError, match="nothing took it"):
        device.press("play-pause")
    assert ["input", "keyevent", "39"] not in device.sent


def test_what_nothing_took_is_said_with_what_was_found():
    with pytest.raises(ADBError) as error:
        _Device(page="started").press("next")
    assert "no app on the device has media controls" in str(error.value) and BROWSER in str(error.value)
    with pytest.raises(ADBError, match="nothing is playing"):
        _Device().press("pause")
    assert _Device(session=["a.b", "PLAYING", "x"]).press("play") == "it plays already"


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

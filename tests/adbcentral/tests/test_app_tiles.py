"""The Device controls' app tiles open the device's own app for them, never
just any app that takes a link.  The app store is Play, else an app store the
device has, else what the user chose once for this device model; YouTube,
Spotify, Maps and the browser open their app, else the web, else the user is
asked once.  No device: the adb client is faked (conftest.FakeAdb)."""
import pytest

from adbcentral.core import NeedsChoice
from test_engine_cli_features import handler

BROWSER = "org.chromium.webview_shell"
OPENED = "Starting: Intent { }"
GONE = "Error type 3\nError: Activity class {com.maker.home/.AppList} does not exist."
NO_ACTIVITY = ("Starting: Intent { act=android.intent.action.VIEW dat=https://... }\n"
               "Error: Activity not started, unable to resolve Intent")


def _store_device(fake_adb, *, market=(), launchers=()):
    """Who answers market:// links, and the launchable apps."""
    fake_adb.add("@@M", stdout="\n".join(
        [*(f"  {c}" for c in market), "@@M0", *(f"  {c}" for c in launchers), "@@E0"]))


def _sent(fake_adb):
    """Every adb call after ``adb -s x``."""
    lines = [" ".join(fake_adb.argv_after_adb(i)) for i in range(len(fake_adb.calls))]
    return [line[len("-s x "):] if line.startswith("-s x ") else line for line in lines]


def _started(fake_adb):
    return [line for line in _sent(fake_adb) if " am start " in f" {line} " or "monkey" in line]


# ---- the app store -----------------------------------------------------------------------
def test_the_store_is_play_when_the_device_has_it(fake_adb):
    play = "com.android.vending/.AssetBrowserActivity"
    _store_device(fake_adb, market=[play], launchers=[play, f"{BROWSER}/.Main"])
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("app-store") == f"→ {play}"
    assert _started(fake_adb)[-1].endswith(f"-n {play}")
    assert not [line for line in _sent(fake_adb) if "play.google" in line]


def test_without_play_an_app_that_answers_market_links_is_the_store(fake_adb):
    _store_device(fake_adb, market=["com.maker.shop/.Details"],
                  launchers=["com.maker.shop/.Home", f"{BROWSER}/.Main"])
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("app-store") == "→ com.maker.shop/.Home"


@pytest.mark.parametrize("store", ["com.maker.appmanager/.MainActivity",
                                   "com.maker.app_manager/.Main",
                                   "com.maker.app.manager/.Main",
                                   "com.maker.apps.appstore/.Main"])
def test_then_an_app_whose_name_says_app_manager_or_app_store(fake_adb, store):
    _store_device(fake_adb, launchers=["com.maker.restore/.Main", store, f"{BROWSER}/.Main"])
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("app-store") == f"→ {store}"
    assert len(_started(fake_adb)) == 1 and _started(fake_adb)[0].endswith(f"-n {store}")


def test_a_device_without_a_store_asks_and_opens_nothing(fake_adb):
    """The head unit's case: no store, and a browser that takes every link."""
    _store_device(fake_adb, launchers=["com.maker.restore/.Main", f"{BROWSER}/.Main"])
    fake_adb.add("am start", stdout=OPENED)
    said = handler().open_shortcut("app-store")
    assert isinstance(said, NeedsChoice)
    assert _started(fake_adb) == []
    assert not [line for line in _sent(fake_adb) if "play.google" in line]


def test_the_play_store_name_never_opens_the_web_either(fake_adb):
    """open_url's shortcut name (the CLI's open-url play-store)."""
    _store_device(fake_adb, launchers=[f"{BROWSER}/.Main"])
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_url("play-store") is False
    assert _started(fake_adb) == []


def test_what_was_chosen_for_the_tile_goes_first(fake_adb):
    play = "com.android.vending/.AssetBrowserActivity"
    _store_device(fake_adb, market=[play], launchers=[play])
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("app-store", "com.maker.home/.AppList") == \
        "→ com.maker.home/.AppList"
    assert _started(fake_adb) == ["shell am start -n com.maker.home/.AppList"]


def test_the_apps_list_in_settings_can_be_the_choice(fake_adb):
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("app-store", "settings:apps") == "→ Settings › Apps"
    assert _started(fake_adb)[0].endswith("-a android.settings.MANAGE_APPLICATIONS_SETTINGS")


def test_a_chosen_app_that_is_gone_is_asked_for_again(fake_adb):
    fake_adb.add("am start", stdout=GONE)
    said = handler().open_shortcut("app-store", "com.maker.home/.AppList")
    assert isinstance(said, NeedsChoice) and "com.maker.home/.AppList" in said


def test_the_launchable_apps_to_choose_from(fake_adb):
    fake_adb.add("query-activities", stdout="\n".join(
        ["  com.maker.zeta/.Main", "  com.maker.alpha/.Main", "  com.maker.alpha/.Main"]))
    assert handler().launchable_apps() == ["com.maker.alpha/.Main", "com.maker.zeta/.Main"]


# ---- YouTube, Spotify, Maps and the browser ----------------------------------------------
def _no_own_app_and_no_browser(fake_adb):
    fake_adb.add("@@B", stdout="@@B\n@@L\n@@E")
    fake_adb.add("am start", stdout=NO_ACTIVITY)


@pytest.mark.parametrize("tile, why", [
    ("spotify", "this device has no Spotify app and no browser"),
    ("maps", "this device has no Maps app and no browser"),
    ("youtube", "this device has no YouTube app and no browser"),
    ("browser", "this device has no browser")])
def test_without_its_app_or_a_browser_the_user_is_asked(fake_adb, tile, why):
    _no_own_app_and_no_browser(fake_adb)
    fake_adb.add("@@R", stdout="@@R\n@@E0")  # (the device says: no browser)
    said = handler().open_shortcut(tile)
    assert isinstance(said, NeedsChoice) and said == why


def test_an_android_that_cannot_say_opens_the_link_as_before(fake_adb):
    """No cmd package query-activities (before Android 7): the link decides."""
    fake_adb.add("@@B", stdout="/system/bin/sh: cmd: not found\n@@B\n@@L\n@@E")
    fake_adb.add("@@R", stdout="/system/bin/sh: cmd: not found\n@@R\n@@E127")
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("spotify") is True
    assert _started(fake_adb)[-1] == (
        "shell am start -a android.intent.action.VIEW -d https://open.spotify.com")


def test_an_android_that_cannot_say_still_finds_play_and_offers_its_packages(fake_adb):
    fake_adb.add("@@M", stdout="sh: cmd: not found\n@@M127\nsh: cmd: not found\n@@E127")
    fake_adb.add("pm list packages", stdout="package:com.android.vending\npackage:com.maker.a\n")
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("app-store") == "→ com.android.vending"
    fake_adb.add("query-activities", stdout="/system/bin/sh: cmd: not found", returncode=127)
    assert handler().launchable_apps() == ["com.android.vending", "com.maker.a"]


def _browsers(fake_adb, role="", links=(BROWSER,)):
    """The browser role's holder, and the apps that open any web link."""
    fake_adb.add("@@R", stdout="\n".join(
        [role, "@@R", *(f"  {p}/.Main" for p in links), "@@E0"]))


def test_spotify_opens_in_the_browser_when_it_is_not_installed(fake_adb):
    anyone = f"  {BROWSER}/.Main"
    fake_adb.add("@@B", stdout="\n".join([anyone, "@@B", anyone, "@@L", anyone, "@@E"]))
    _browsers(fake_adb)
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("spotify") is True
    assert _started(fake_adb) == [
        f"shell am start -a android.intent.action.VIEW -d https://open.spotify.com -p {BROWSER}"]


def test_the_browser_tile_opens_the_browser_by_its_name(fake_adb):
    _browsers(fake_adb, role="com.maker.browser", links=(BROWSER, "com.maker.browser"))
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("browser") is True
    assert _started(fake_adb) == [
        "shell am start -a android.intent.action.VIEW -d https://www.google.com "
        "-p com.maker.browser"]


def test_a_launcher_with_the_sites_word_in_its_name_is_not_its_app(fake_adb):
    """"play" started Display or a media player; "maps" another navigation app."""
    links = f"  {BROWSER}/.Main"
    starts = ["  com.maker.settings/.DisplayActivity", "  com.maker.car/.MapsActivity", links]
    fake_adb.add("@@B", stdout="\n".join([links, "@@B", links, "@@L", *starts, "@@E"]))
    _browsers(fake_adb)
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("maps") is True
    assert [line for line in _started(fake_adb) if "Activity" in line] == []


def test_the_web_can_be_the_choice(fake_adb):
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("maps", "web") is True
    assert _started(fake_adb) == [
        "shell am start -a android.intent.action.VIEW -d https://maps.google.com"]


def test_the_web_choice_names_the_browser_when_the_device_says_which(fake_adb):
    _browsers(fake_adb)
    fake_adb.add("am start", stdout=OPENED)
    assert handler().open_shortcut("maps", "web") is True
    assert _started(fake_adb)[-1].endswith(f"-p {BROWSER}")

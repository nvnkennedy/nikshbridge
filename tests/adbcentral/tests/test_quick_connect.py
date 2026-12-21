"""Quick settings with one click: a known Wi-Fi network, Bluetooth with its
page, and the device's own hotspot.  A password is never on a command line
of this PC, in the log, in a result or in an error.  No device: the adb
client is faked (conftest.FakeAdb)."""
import pytest

from adbcentral import ADBError
from adbcentral.config import ADBConfig
from adbcentral.core import ADBHandler

SECRET = "p@ss w0rd;$(reboot)"


def _handler(lines):
    return ADBHandler(ADBConfig(serial="x"), log_callback=lines.append)


@pytest.fixture
def inputs(fake_adb, monkeypatch):
    """What each adb client got on its input."""
    import subprocess

    got = []
    real = subprocess.run  # (the fake's, see conftest.fake_adb)

    def run(cmd, **kw):
        got.append((list(cmd), kw.get("input")))
        return real(cmd, **kw)

    monkeypatch.setattr(subprocess, "run", run)
    return got


def _everything_said(fake_adb, lines, extra=()):
    argvs = [" ".join(map(str, call)) for call in fake_adb.calls]
    return "\n".join(argvs + [str(line) for line in lines] + [str(x) for x in extra])


def test_a_known_network_is_joined_and_its_password_goes_on_the_input(fake_adb, inputs):
    fake_adb.add("cmd wifi status", stdout='Wifi is enabled\nWifi is connected to "Office"\n')
    lines = []
    said = _handler(lines).connect_wifi("Office", SECRET, wait=1)
    assert said == "connected to Office"
    (argv, data), = [(a, d) for a, d in inputs if d]
    assert argv[-2:] == ["shell", "sh"]
    assert data.decode() == ("cmd wifi connect-network Office wpa2 'p@ss w0rd;$(reboot)'\n"
                             "exit\n")
    assert SECRET not in _everything_said(fake_adb, lines, [said])
    assert any("cmd wifi connect-network Office wpa2 ***" in str(line) for line in lines)


def test_an_open_network_needs_no_password(fake_adb, inputs):
    fake_adb.add("cmd wifi status", stdout='Wifi is connected to "Guest net"\n')
    assert _handler([]).connect_wifi("Guest net", wait=1) == "connected to Guest net"
    (data,) = [d for _a, d in inputs if d]
    assert data.decode().startswith("cmd wifi connect-network 'Guest net' open\n")


def test_a_refusal_is_an_error_that_does_not_show_the_password(fake_adb, inputs):
    fake_adb.add(lambda argv: argv[-1] == "sh",
                 stdout=f"Exception occurred while executing 'connect-network': bad {SECRET}")
    lines = []
    with pytest.raises(ADBError) as caught:
        _handler(lines).connect_wifi("Office", SECRET, wait=1)
    assert "***" in str(caught.value)
    assert SECRET not in _everything_said(fake_adb, lines, [caught.value])


def test_a_network_the_device_does_not_join_ends_in_time(fake_adb, inputs):
    fake_adb.add("cmd wifi status", stdout="Wifi is enabled\nWifi is disconnected\n")
    with pytest.raises(ADBError, match="did not say it is connected to Office within 0.2 s"):
        _handler([]).connect_wifi("Office", SECRET, wait=0.2)


def test_a_device_without_cmd_wifi_status_is_read_from_dumpsys(fake_adb, inputs):
    fake_adb.add("cmd wifi status", stdout="Unknown command: status\n")
    fake_adb.add("dumpsys wifi", stdout='mWifiInfo SSID: "Office", BSSID: 02:00:00:00:00:00, '
                                        "Supplicant state: COMPLETED\n")
    assert _handler([]).connect_wifi("Office", SECRET, wait=1) == "connected to Office"


def test_the_hotspot_is_the_devices_own_and_no_password_is_made_up(fake_adb):
    lines = []
    said = _handler(lines).set_hotspot(True)
    assert said == "ok"
    sent = [" ".join(call[1:]) for call in fake_adb.calls]
    assert not [line for line in sent if "start-softap" in line]
    assert "password" not in said
    assert [line for line in sent if "start-tethering wifi" in line]


def test_a_hotspot_adb_may_not_switch_opens_its_page_and_says_so(fake_adb):
    fake_adb.add("tethering", stdout="Error: permission denied")
    said = _handler([]).set_hotspot(True)
    assert said.startswith("the hotspot can't be switched via adb on this device")
    sent = [" ".join(call[1:]) for call in fake_adb.calls]
    assert [line for line in sent if "TETHER_SETTINGS" in line]


DUMPSYS_BT = """Bluetooth Status
  enabled: true
Bonded devices:
  00:11:22:33:44:55 [ DUAL ] Car Kit
  AA:BB:CC:DD:EE:FF [BR/EDR]
  12:34:56:78:9A:BC [  LE  ] Watch 4

AdapterProperties
"""


def test_the_paired_bluetooth_devices_are_named(fake_adb):
    fake_adb.add("dumpsys bluetooth_manager", stdout=DUMPSYS_BT)
    assert _handler([]).paired_bluetooth() == ["Car Kit", "AA:BB:CC:DD:EE:FF", "Watch 4"]


def test_a_newer_androids_masked_addresses_and_class_are_read_too(fake_adb):
    fake_adb.add("dumpsys bluetooth_manager", stdout=(
        "Bonded devices:\n  XX:XX:XX:XX:12:34 [BR/EDR][ 0x240404 ] Buds\n"
        "  XX:XX:XX:XX:AB:CD [  LE  ][ 0x0 ] Watch 4\n\n"))
    assert _handler([]).paired_bluetooth() == ["Buds", "Watch 4"]


def test_bluetooth_the_device_refuses_to_switch_on_is_said(fake_adb):
    # (svc bluetooth enable, cmd bluetooth_manager enable; the adb path holds the test's name)
    fake_adb.add(lambda argv: argv[-1] == "enable", stdout="Error: permission denied")
    fake_adb.add("am start", stdout="Starting: Intent { act=android.settings.BLUETOOTH_SETTINGS }")
    said = _handler([]).bluetooth_connect_page()
    assert said.startswith("Bluetooth can't be switched on via adb on this device: its page is "
                           "open, switch it on there")
    assert "Bluetooth is on" not in said


def test_a_password_a_device_echoes_back_quoted_is_masked_too(fake_adb, inputs):
    import shlex

    secret = "it's s3cret"  # (quoted, it is no longer itself: 'it'"'"'s s3cret')
    fake_adb.add(lambda argv: argv[-1] == "sh",
                 stdout=f"$ cmd wifi connect-network Office wpa2 {shlex.quote(secret)}\n"
                        "Exception occurred while executing 'connect-network'")
    with pytest.raises(ADBError) as caught:
        _handler([]).connect_wifi("Office", secret, wait=1)
    said = str(caught.value)
    assert "s3cret" not in said and "***" in said


def test_bluetooth_connect_switches_it_on_and_opens_its_page(fake_adb):
    fake_adb.add("dumpsys bluetooth_manager", stdout=DUMPSYS_BT)
    fake_adb.add("am start", stdout="Starting: Intent { act=android.settings.BLUETOOTH_SETTINGS }")
    said = _handler([]).bluetooth_connect_page()
    assert said == ("Bluetooth is on: tap a device on its page to connect "
                    "(paired: Car Kit, AA:BB:CC:DD:EE:FF, Watch 4)")
    sent = [" ".join(call[1:]) for call in fake_adb.calls]
    assert [line for line in sent if "bluetooth" in line and "enable" in line]
    assert [line for line in sent if "android.settings.BLUETOOTH_SETTINGS" in line]


def test_a_name_in_brackets_keeps_them(fake_adb):
    fake_adb.add("dumpsys bluetooth_manager", stdout=(
        "Bonded devices:\n  XX:XX:XX:XX:12:34 [BR/EDR][ 0x240404 ] [TV] Samsung 7 Series\n"
        "  00:11:22:33:44:55 [ DUAL ] [Car] Kit\n\n"))
    assert _handler([]).paired_bluetooth() == ["[TV] Samsung 7 Series", "[Car] Kit"]


def test_a_device_of_unknown_type_is_named_without_its_question_marks(fake_adb):
    fake_adb.add("dumpsys bluetooth_manager", stdout=(
        "Bonded devices:\n  XX:XX:XX:XX:12:34 [ ???? ][ 0x0 ] Car Kit\n"
        "  00:11:22:33:44:55 [ ??? ] Phone\n\n"))
    assert _handler([]).paired_bluetooth() == ["Car Kit", "Phone"]

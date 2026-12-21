"""adb root and adb unroot over Wi-Fi.  The connection ends with the old adbd,
and adb then waits for a device that does not come back by itself: it says
"restarting adbd as root", then "timeout expired while waiting for device",
and exits 1.  adbd restarted all the same, so ADB Central connects the device
again and asks adbd who it is.  A build that refuses root stays an error.
No device: the adb client is faked (conftest.FakeAdb)."""
import pytest

from adbcentral import ADBError
from adbcentral.config import ADBConfig
from adbcentral.core import ADBHandler

SERIAL = "10.0.0.5:5555"


class _WifiDevice:
    """A device over Wi-Fi whose adbd restarts on adb root / adb unroot."""

    def __init__(self, debuggable=True, comes_back=True):
        self.debuggable, self.comes_back = debuggable, comes_back
        self.connected, self.uid, self.connects = True, 2000, 0

    def answer(self, argv):
        words = [str(w) for w in argv[1:]]
        if "shell" not in words and words[-1:] in (["root"], ["unroot"]):
            verb = words[-1]
            if verb == "root" and not self.debuggable:
                return 1, b"adbd cannot run as root in production builds\n", b""
            self.connected = False  # (the old adbd took the connection with it)
            self.uid = 0 if verb == "root" else 2000
            said = "restarting adbd as root\n" if verb == "root" else "restarting adbd as non root\n"
            return 1, said.encode(), b"timeout expired while waiting for device\n"
        if words[:1] == ["connect"]:
            self.connects += 1
            if not self.comes_back:
                return 1, f"failed to connect to {SERIAL}\n".encode(), b""
            self.connected = True
            return 0, f"connected to {SERIAL}\n".encode(), b""
        if "shell" in words:
            if not self.connected:
                return 1, b"", f"error: device '{SERIAL}' not found\n".encode()
            if "id" in words:
                return 0, f"{self.uid}\n".encode(), b""
        return 0, b"", b""


@pytest.fixture
def wifi(fake_adb, monkeypatch):
    device = _WifiDevice()
    monkeypatch.setattr(fake_adb, "_answer", lambda argv: device.answer(argv))
    return device


def test_adb_root_over_wifi_connects_again_and_checks_adbd(wifi):
    said = ADBHandler(ADBConfig(serial=SERIAL)).root()
    assert "restarting adbd as root" in said and "did not come back" not in said
    assert wifi.connects >= 1 and wifi.connected and wifi.uid == 0


def test_adb_unroot_over_wifi_too(wifi):
    wifi.uid = 0
    said = ADBHandler(ADBConfig(serial=SERIAL)).unroot()
    assert "restarting adbd as non root" in said
    assert wifi.connects >= 1 and wifi.uid == 2000


def test_a_build_that_refuses_root_is_still_an_error(wifi):
    wifi.debuggable = False
    with pytest.raises(ADBError, match="cannot run as root"):
        ADBHandler(ADBConfig(serial=SERIAL)).root()
    assert wifi.connects == 0


def test_a_device_that_does_not_come_back_is_said(wifi, monkeypatch):
    wifi.comes_back = False
    monkeypatch.setattr(ADBHandler, "ADBD_RESTART_WAIT_S", 0.6)
    said = ADBHandler(ADBConfig(serial=SERIAL)).root()
    assert said == "adbd did not come back as root within 0.6 s"
    assert wifi.connects >= 1


def test_a_remount_that_restarts_adbd_over_wifi_connects_again(fake_adb, monkeypatch):
    """adb remount may restart adbd too: the retry finds the device again."""
    device = _WifiDevice()
    device.uid = 0
    remounts = []

    def answer(argv):
        words = [str(w) for w in argv[1:]]
        if "shell" not in words and words[-1:] == ["remount"]:
            remounts.append(device.connected)
            if not device.connected:
                return 1, b"", f"error: device '{SERIAL}' not found\n".encode()
            if len(remounts) == 1:  # (the first one restarts adbd)
                device.connected = False
                return 1, b"", b"error: closed\n"
            return 0, b"remount succeeded\n", b""
        return device.answer(argv)

    monkeypatch.setattr(fake_adb, "_answer", answer)
    said = ADBHandler(ADBConfig(serial=SERIAL)).remount()
    assert "remount succeeded" in said
    assert device.connects >= 1 and remounts[-1] is True

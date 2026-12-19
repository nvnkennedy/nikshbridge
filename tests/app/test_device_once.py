"""M1 (the picture "M1 Phone shows once", OKed 18.12.): a phone connected by cable and by wireless debugging at once is one entry in
the Sessions list - one phone = the same serial of its own over both ways. A new session takes the cable while it is there. NOT PROVEN
with a real phone (the user's, Sunday): that adb gives the phone's own serial over Wi-Fi as here."""
import pytest

pytest.importorskip("PySide6")

from nikshbridge.adb.gui import devices  # noqa: E402
from nikshbridge.adb.gui.devices import Found  # noqa: E402

USB = Found("FAKE0123", "Phone One", "device", "USB")
MDNS = Found("adb-FAKE0123-AbCdEf._adb-tls-connect._tcp", "Phone One", "device", "Wi-Fi")
TCP = Found("192.168.1.23:5555", "Phone One", "device", "Wi-Fi")


@pytest.fixture(autouse=True)
def _nothing_looked_up(monkeypatch):
    monkeypatch.setattr(devices, "_own_serials", {})


def test_cable_and_wireless_debugging_are_one_entry_the_cable_first():
    one = devices.merged([MDNS, USB])
    assert len(one) == 1
    assert one[0].serial == "FAKE0123" and one[0].how == "USB · Wi-Fi" and MDNS.serial in one[0].also


def test_an_address_counts_once_the_phone_told_its_serial():
    assert len(devices.merged([USB, TCP])) == 2              # (not known yet: two)
    devices._own_serials[TCP.serial] = "FAKE0123"
    one = devices.merged([USB, TCP])
    assert len(one) == 1 and one[0].serial == "FAKE0123" and one[0].also == (TCP.serial,)


def test_the_cable_pulled_wifi_is_the_way():
    one = devices.merged([MDNS])
    assert len(one) == 1 and one[0].serial == MDNS.serial and one[0].how == "Wi-Fi"


def test_a_cable_not_ready_leaves_the_ready_way_first():
    asking = USB._replace(state="unauthorized")
    one = devices.merged([asking, MDNS])
    assert len(one) == 1 and one[0].serial == MDNS.serial and one[0].ready and asking.serial in one[0].also


def test_two_phones_stay_two():
    other = Found("OTHER9", "Phone Two", "device", "USB")
    assert len(devices.merged([USB, MDNS, other])) == 2


def test_the_phone_is_asked_its_serial_once(monkeypatch):
    asked = []
    monkeypatch.setattr(devices, "_ask_own_serial", lambda serial: asked.append(serial) or "FAKE0123")
    devices.look_up_own_serial(TCP.serial)
    devices.look_up_own_serial(TCP.serial)
    assert asked == [TCP.serial] and devices._own_serials[TCP.serial] == "FAKE0123"


def test_the_sessions_list_shows_one_row(gui, monkeypatch):
    from nikshbridge.gui import main_window

    class _Watch:
        devices = devices.DeviceWatch.devices         # (the real merge)

        def all_devices(self):
            return [USB, MDNS]

        def last_time(self):
            return []
    win = main_window.MainWindow()
    try:
        win._devices = _Watch()
        win.refresh_sessions()
        from nikshbridge.gui.sessions_panel import ROLE_HOST, ROLE_KIND
        lst = win.session_list
        rows = [lst.item(i) for i in range(lst.count()) if lst.item(i).data(ROLE_KIND) == "device"]
        assert len(rows) == 1 and rows[0].data(ROLE_HOST) == "FAKE0123 · USB · Wi-Fi", [r.data(ROLE_HOST) for r in rows]
    finally:
        win._devices = None
        win.shut_down()
        win.deleteLater()


# ---- (second reader, 19.12.) never two units as one ----
@pytest.mark.parametrize("placeholder", ["0123456789ABCDEF", "0123456789abcdef", "unknown", "000000", "1"])
def test_a_serial_many_units_share_never_merges(placeholder):
    """Many head units and boards leave ro.serialno at a placeholder: a unit on the cable and another on Wi-Fi stay two entries."""
    cable = Found(placeholder, "Unit A", "device", "USB")
    other = Found("192.168.1.30:5555", "Unit B", "device", "Wi-Fi")
    devices._own_serials[other.serial] = placeholder
    mdns = Found(f"adb-{placeholder}-AbCdEf._adb-tls-connect._tcp", "Unit C", "device", "Wi-Fi")
    assert len(devices.merged([cable, other, mdns])) == 3


def test_an_address_that_left_forgets_whose_it_was():
    """An address on a bench can belong to another unit tomorrow: once it is not listed, it is asked again when it comes back."""
    devices._own_serials[TCP.serial] = "FAKE0123"
    devices.forget_gone([USB.serial])
    assert TCP.serial not in devices._own_serials

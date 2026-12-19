"""One rule for "this PC's adb server".

The device list called a server local only when it was addressed as
127.0.0.1, localhost or ::1, while the mirror (scrcpy.is_local_host) also knew
this PC by its LAN addresses and its name: the same "remote" target was this
PC for the screen and another machine for the device list.  Both follow the
mirror's rule now.
"""
import socket
import threading
import types

import pytest

from adbcentral import devices, scrcpy, tools


@pytest.fixture
def this_pc(monkeypatch):
    """192.168.1.5 is this PC; the first socket query finds no server there."""
    monkeypatch.setattr(scrcpy, "is_local_host",
                        lambda host: host in ("127.0.0.1", "192.168.1.5"))
    world = {"queries": [], "started": [], "ran": []}

    def query(host, port, timeout=1.0):
        world["queries"].append((host, port, timeout))
        return None if len(world["queries"]) == 1 else [devices.Device("R58M1", "device")]

    monkeypatch.setattr(devices, "_list_devices_socket", query)
    monkeypatch.setattr(tools, "ensure_adb_server",
                        lambda adb, timeout=15.0, port=5037: world["started"].append(port) or True)
    monkeypatch.setattr(devices, "find_adb", lambda explicit=None: "adb")
    monkeypatch.setattr(devices.subprocess, "run", lambda cmd, **kw: world["ran"].append(cmd)
                        or types.SimpleNamespace(returncode=1, stdout="", stderr="cannot connect"))
    return world


def test_a_lan_address_of_this_pc_is_its_own_server_for_the_device_list(this_pc):
    found = devices.list_devices(server_host="192.168.1.5", server_port=5038)
    assert [d.serial for d in found] == ["R58M1"]
    # as for 127.0.0.1: the quick probe, and a server that does not answer is started
    assert this_pc["queries"][0] == ("192.168.1.5", 5038, 0.25)
    assert this_pc["started"] == [5038] and this_pc["ran"] == []


def test_another_machine_is_still_remote(this_pc):
    with pytest.raises(ConnectionError, match="10.0.0.9:5038"):
        devices.list_devices(server_host="10.0.0.9", server_port=5038)
    assert this_pc["queries"] == [("10.0.0.9", 5038, 2.0)]
    assert this_pc["started"] == []  # never a server of our own for another machine
    assert this_pc["ran"][0][1:] == ["-H", "10.0.0.9", "-P", "5038", "devices", "-l"]


def test_the_mirror_and_the_device_list_ask_the_same_question(monkeypatch):
    asked = []
    monkeypatch.setattr(scrcpy, "is_local_host", lambda host: asked.append(host) or False)
    monkeypatch.setattr(devices, "_list_devices_socket", lambda *a, **k: [])
    devices.list_devices(server_host="lab-pc", server_port=5037)
    assert asked == ["lab-pc"]


# ---- this PC's own addresses, told without asking its own name ------------------
@pytest.fixture
def own_name_hangs(monkeypatch):
    """This PC's own name never resolves (on GitHub's macOS that look-up never came
    back, 19.12.): its look-ups hang until the test ends; every other is real."""
    release, asked = threading.Event(), []
    real, name = socket.getaddrinfo, socket.gethostname()

    def getaddrinfo(host, *args, **kwargs):
        if host != name:
            return real(host, *args, **kwargs)
        asked.append(host)
        release.wait(60)
        raise socket.gaierror("no answer")

    def getfqdn(host=""):
        asked.append("fqdn")
        release.wait(60)
        return name

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "getfqdn", getfqdn)
    monkeypatch.setattr(scrcpy, "_OWN_NAME", {"lookup": None, "since": 0.0, "ips": frozenset()})
    yield asked
    release.set()
    lookup = scrcpy._OWN_NAME["lookup"]
    if lookup is not None:
        lookup.join(5)


def _within(seconds, ask):
    """What *ask* returned, in a list; empty when it had not returned after *seconds*."""
    got = []
    worker = threading.Thread(target=lambda: got.append(ask()), daemon=True)
    worker.start()
    worker.join(seconds)
    return got


def test_another_machine_is_told_without_asking_this_pcs_name(own_name_hangs):
    """The device list and the mirror ask this for every remote server; on a Mac
    whose own name never resolves they waited for good."""
    assert _within(5, lambda: scrcpy.is_local_host("192.0.2.10")) == [False], \
        "it waited for this PC's own name"


def test_this_pcs_own_address_is_its_own_without_its_name(own_name_hangs):
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 9))  # only picks the way out: sends nothing
        own = probe.getsockname()[0]
    except OSError:
        pytest.skip("this PC has no way out")
    finally:
        probe.close()
    if own.startswith(("127.", "0.")):
        pytest.skip("this PC has no way out")
    assert _within(5, lambda: scrcpy.is_local_host(own)) == [True], \
        "it waited for this PC's own name"
    assert _within(5, lambda: scrcpy.is_local_host(f"{own}:5037")) == [True]

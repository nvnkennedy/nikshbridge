"""A host that powered a target off and on tells the target's SSH sessions to connect again for a while (`reconnect`): the target
boots for a minute or more, longer than a lost connection is tried by itself."""

import io
import json
import time

import pytest


class _Out(io.RawIOBase):
    def __init__(self):
        self.lines = []

    def writable(self):
        return True

    def write(self, data):
        for line in bytes(data).decode("utf-8").splitlines():
            self.lines.append(json.loads(line))
        return len(data)

    def reply(self, rid):
        return next((m for m in self.lines if m.get("id") == rid), None)


@pytest.fixture
def bridge(gui):
    from nikshbridge.gui import qtutil
    from nikshbridge.gui.control import ControlBridge
    from nikshbridge.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget()
    out = _Out()
    b = ControlBridge(widget, out)
    ids = iter(range(1, 10_000))

    def request(cmd, **args):
        rid = next(ids)
        b._on_line(json.dumps({"id": rid, "cmd": cmd, "args": args}).encode())
        b._outbox.join()                 # what it wrote has been delivered
        return out.reply(rid)
    b.request, b.out = request, out
    yield b
    widget.shutdown()
    assert qtutil.wait_for_teardowns(15)
    widget.deleteLater()


def _open(bridge, gui, ssh_server):
    answer = bridge.request("connect_ssh", host="127.0.0.1", port=ssh_server.port, username="u", password="good",
                            ignore_host_key=True)
    assert answer["ok"], answer
    sid = answer["result"]["session"]
    assert gui(lambda: sid in bridge._by_id), "never opened"
    page = bridge._session(sid).widget
    assert gui(lambda: page.handler is not None and not page._reconnecting), "not connected"
    return sid, page


def test_reconnect_is_a_feature_the_host_can_see():
    from nikshbridge.gui import control
    assert "reconnect" in control.FEATURES


def test_the_ssh_sessions_of_a_host_connect_again_for_the_window(bridge, gui, ssh_server):
    sid, page = _open(bridge, gui, ssh_server)
    first = page.handler
    answer = bridge.request("reconnect", hosts=["127.0.0.1"], window=60)
    assert answer == {"id": answer["id"], "ok": True, "result": {"count": 1}}
    assert gui(lambda: page._reconnecting or page.handler is not first, 5)
    assert gui(lambda: page.handler is not first and page.handler is not None and not page._reconnecting), \
        "it did not connect again"
    assert bridge.request("reconnect", session=sid, delay=0, window=30)["result"] == {"count": 1}


def test_a_running_reconnect_goes_on_at_least_as_long_as_asked(bridge, gui, ssh_server):
    sid, page = _open(bridge, gui, ssh_server)
    assert bridge.request("reconnect", session=sid, delay=30, window=10)["result"] == {"count": 1}
    assert gui(lambda: page._reconnecting, 5)
    asked = time.time()
    assert bridge.request("reconnect", hosts=["127.0.0.1"], delay=0, window=300)["result"] == {"count": 1}
    gui(lambda: False, 0.3)
    assert page._reconnecting and page._reconnect_until >= asked + 299


def test_other_hosts_and_closed_sessions_are_left_alone(bridge, gui, ssh_server):
    sid, page = _open(bridge, gui, ssh_server)
    first = page.handler
    assert bridge.request("reconnect", hosts=["10.0.0.99"])["result"] == {"count": 0}
    gui(lambda: False, 0.5)
    assert page.handler is first and not page._reconnecting
    page.close_session()
    assert bridge.request("reconnect", hosts=["127.0.0.1"])["result"] == {"count": 0}


@pytest.mark.parametrize("args, says", [
    ({}, "session or hosts"),
    ({"session": "s1", "hosts": ["h"]}, "session or hosts"),
    ({"hosts": "127.0.0.1"}, "hosts must be a list"),
    ({"hosts": ["h"], "window": -1}, "window must be"),
    ({"hosts": ["h"], "delay": "soon"}, "delay must be"),
    ({"session": "nope"}, "no open session"),
])
def test_wrong_asks_are_answered(bridge, args, says):
    answer = bridge.request("reconnect", **args)
    assert answer["ok"] is False and says in answer["error"], answer

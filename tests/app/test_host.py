"""A host program opens each kind through the way in for hosts."""

import os
import sys

import pytest
from conftest import ROOT

sys.path += [os.path.join(ROOT, "tests", "app"), os.path.join(ROOT, "tests", "adbcentral", "tests")]


@pytest.fixture
def device(tmp_path, monkeypatch):
    from fakedevice import FakeDevice

    from nikshbridge.adb import tools
    monkeypatch.setattr(tools, "_winget_package_roots", lambda: [])
    tools._reset_server_state()
    made = FakeDevice(tmp_path / "device", monkeypatch)
    yield made
    made.close()
    tools._reset_server_state()


@pytest.fixture
def widget(gui):
    from nikshbridge.gui.embed import NikShBridgeWidget
    made = NikShBridgeWidget()
    made.resize(1000, 600)
    made.show()
    yield made
    made.shutdown()
    made.deleteLater()
    from nikshbridge.gui import qtutil
    assert qtutil.wait_parked(15)                # (a host's end waits for them, too: embed._shutdown_all)


def test_a_device_over_adb(widget, device, gui):
    from fakedevice import SERIAL
    session = widget.open_device(SERIAL, name="Head unit")
    assert session.kind == "adb" and session.state == "connecting"
    assert gui(lambda: session.state == "connected", 30)
    assert session.name == "Head unit"


def test_saved_sessions_of_every_kind_are_told(widget):
    widget.save_session("adb", "Car", host="192.168.1.50")
    widget.save_session("ssh", "Target", host="192.168.1.42", username="root")
    told = {row["name"]: row for row in widget.saved_sessions()}
    assert (told["Car"]["kind"], told["Car"]["host"], told["Car"]["port"]) == ("adb", "192.168.1.50", 5555)
    assert told["Target"]["kind"] == "ssh"
    for name in ("Car", "Target"):
        widget._win.store.delete(name)


def test_a_wrong_first_page_is_refused(widget):
    with pytest.raises(ValueError):
        widget.open_device("X", first_page="Nowhere")


def test_the_copies_of_a_device_reach_the_host(widget, device, gui, tmp_path):
    """Their progress, their end as a message, and Cancel and the message's buttons by the key of the event."""
    from fakedevice import SERIAL

    from nikshbridge.adb.gui import notices
    toasts, works, told, pressed = [], [], [], []
    widget.toast.connect(toasts.append)
    widget.progress.connect(works.append)
    widget.told.connect(lambda event, facts: told.append((event, facts)))
    session = widget.open_device(SERIAL)
    page = session.page if hasattr(session, "page") else widget._win._all_sessions()[0]
    assert gui(lambda: page._ready)
    files = page._pages["files"].ensure_built()
    window = widget._win
    work = notices.Work(cancel=lambda: pressed.append("cancel"), text="Pushing a.bin", detail="", percent=None)
    work.start()
    assert works[-1]["progress"].startswith("adb-p") and works[-1]["state"] == "running" and works[-1]["can_cancel"]
    assert widget.cancel_progress(works[-1]["progress"]) and gui(lambda: pressed == ["cancel"])
    work.end("cancelled")
    assert works[-1]["state"] == "cancelled" and not widget.cancel_progress(works[-1]["progress"])
    shown = notices.toast(files, "ok", "Saved", "a.bin", path=str(tmp_path), actions=[("show", "Show in folder", lambda: pressed.append("show"))])
    assert shown and toasts[-1]["actions"] == [{"id": "show", "text": "Show in folder"}] and toasts[-1]["shown"]
    assert widget.press_toast(toasts[-1]["toast"], "show") and gui(lambda: pressed[-1] == "show")
    assert not widget.press_toast(toasts[-1]["toast"], "other") and not widget.press_toast("t1", "show")
    widget.set_chrome(toasts=False)
    assert not notices.toast(files, "ok", "Saved again") and not toasts[-1]["shown"]        # (the host shows it)
    widget.set_chrome(toasts=True)
    from nikshbridge.adb.gui import busy
    busy.tell("recording_started", serial=SERIAL, display=0, file="a.mp4")
    assert [t for t in told if t[0].startswith("recording")] == [("recording_started", {"serial": SERIAL, "display": 0, "file": "a.mp4"})]
    assert window._toasts is not None


def test_a_host_follows_the_devices_their_pages_and_screens(widget, device, gui):
    from fakedevice import SERIAL
    told = []
    widget.told.connect(lambda event, facts: told.append((event, facts)))
    assert widget.devices() == [] and widget.screens() == [] and widget.busy() == []
    session = widget.open_device(SERIAL)
    assert gui(lambda: session.state == "connected", 30)
    assert gui(lambda: [d["serial"] for d in widget.devices()] == [SERIAL], 20)          # (nobody had to ask)
    assert session.serial == SERIAL and widget.devices()[0]["sessions"] == [session]
    assert gui(lambda: any(e == "devices" and f["devices"] and f["devices"][0]["ready"] for e, f in told), 10)
    assert session.pages()[:2] == ["Terminal", session.pages()[1]] and session.current_page() == "Terminal"
    session.show_page("logs")                    # (a device's page is "Logcat" since 1.2.0; "Logs" still finds it)
    assert gui(lambda: session.current_page() == "Logcat") and ("page", {"session": session, "page": "Logcat"}) in told, \
        (session.pages(), session.current_page(), [t for t in told if t[0] == "page"])
    with pytest.raises(ValueError):
        session.show_page("Nothing")
    widget.open_local_terminal()
    local = widget.sessions()[-1]
    with pytest.raises(TypeError):
        local.start_screen()


def test_a_host_hears_of_screens_and_of_what_would_be_lost(gui, monkeypatch):
    from types import SimpleNamespace

    from nikshbridge.adb.gui import busy, host
    gui(lambda: True)
    running, told = [], []
    monkeypatch.setattr(host, "_screens", lambda pages: list(running))
    news = host.DeviceNews(lambda: [])
    news.told.connect(lambda event, facts, page: told.append((event, facts)))
    scrcpy = SimpleNamespace(running=True, outcome=lambda: {"exit_code": 2, "error": "device disconnected"})
    running.append(({"serial": "A", "display": 0, "pid": 7, "window": 5}, 1, scrcpy, None))
    news.look()
    news.look()
    assert told == [("screen_started", {"serial": "A", "display": 0, "pid": 7, "window": 5})]
    running.clear()
    scrcpy.running = False
    news.look()
    assert told[-1][0] == "screen_ended" and told[-1][1]["reason"] == "device disconnected" and told[-1][1]["exit_code"] == 2
    with busy.during("transfer", "A", "a.bin"):
        assert gui(lambda: told[-1][0] == "busy" and told[-1][1]["busy"][0]["detail"] == "a.bin")
    assert gui(lambda: told[-1] == ("busy", {"busy": []}))
    news.stop()


def test_the_adb_settings_are_on_a_hosts_page(widget):
    from nikshbridge.adb.gui import settings, settings_fields
    fields = {f["key"]: f for section in widget.settings_schema()["sections"] for f in section["fields"]}
    missing = set(settings.DEFAULTS) - set(fields) - set(settings_fields.NOT_SETTINGS)
    assert not missing and set(widget.settings()) >= set(settings.DEFAULTS) - set(settings_fields.NOT_SETTINGS)
    changed = []
    widget.settings_changed.connect(changed.extend)
    before = widget.settings()
    good = widget.apply_settings({"max_live_screens": 6, "terminal_quick_commands": [{"name": "", "command": " df "}], "logcat_format": "brief"})
    assert good["ok"] and settings.get("max_live_screens") == 6 and settings.get("terminal_quick_commands") == [{"name": "", "command": "df"}]
    assert {"max_live_screens", "logcat_format"} <= set(changed)
    bad = widget.apply_settings({"max_live_screens": 99, "screen_backend": "magic", "terminal_quick_commands": [{"name": "x", "command": ""}]})
    assert not bad["ok"] and set(bad["errors"]) == {"max_live_screens", "screen_backend", "terminal_quick_commands"}
    widget.apply_settings({k: before[k] for k in ("max_live_screens", "terminal_quick_commands", "logcat_format")})
    assert {"detect_adb", "detect_scrcpy", "test_jump_host"} == {a["key"] for a in widget.settings_schema()["actions"]}
    assert set(widget.run_settings_action("detect_adb")) == {"ok", "message", "values"}


def test_the_requests_for_devices_over_the_wire(widget, device, gui):
    import io
    import json

    from fakedevice import SERIAL
    from nikshbridge.gui.control import ControlBridge
    out = io.BytesIO()
    bridge = ControlBridge(widget, out)

    def ask(cmd, **args):
        bridge._on_line(json.dumps({"id": ask.n, "cmd": cmd, "args": args}).encode())
        ask.n += 1
        mine = ask.n - 1
        assert gui(lambda: any(line.get("id") == mine for line in lines()))
        return next(line for line in lines() if line.get("id") == mine)
    ask.n = 1

    def lines():
        return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    assert ask("devices")["result"] == []
    assert gui(lambda: any(line.get("event") == "devices" and line["devices"] for line in lines()), 20)
    assert ask("devices")["result"][0]["serial"] == SERIAL
    sid = ask("open_device", serial=SERIAL)["result"]["session"]
    assert not ask("screen", session=sid, action="start")["ok"]                  # (not connected yet)
    assert gui(lambda: any(line.get("event") == "session_connected" for line in lines()), 30)
    assert ask("pages", session=sid)["result"]["page"] == "Terminal"
    assert ask("devices")["result"][0]["sessions"] == [sid] and ask("sessions")["result"][0]["serial"] == SERIAL
    assert ask("show_page", session=sid, page="Apps")["ok"] and not ask("show_page", session=sid, page="Nope")["ok"]
    assert gui(lambda: any(line.get("event") == "page" and line["session"] == sid and line["page"] == "Apps" for line in lines()))
    assert ask("screens")["result"] == [] and ask("busy")["result"] == [] and not ask("screen", session=sid, action="jump")["ok"]
    bridge.finish(0)


def test_the_window_in_a_host_is_kept_free_of_it(widget, monkeypatch):
    from nikshbridge.adb.gui import embedding, window_ties
    from nikshbridge.gui import control
    stand = embedding.active()
    monkeypatch.setattr(stand, "parent", None)
    monkeypatch.setattr(stand, "hosting", None)
    started = []
    monkeypatch.setattr(window_ties, "start", lambda window: started.append((window, embedding.active().parent, embedding.hosting())) or "ties")
    assert control._keep_free(widget, 4711, "child") == "ties" and started == [(widget, 4711, "child")]


def test_a_part_switched_off_by_the_host_is_gone_from_the_window(widget, device, gui):
    from fakedevice import SERIAL
    before = widget.settings()["parts"]
    widget.follow_devices()
    try:
        assert widget.apply_settings({"parts": ["ssh"]}, persist=False)["ok"]
        assert widget._win._devices is None and not widget._win._act_kinds["adb"].isVisible()
        with pytest.raises(RuntimeError):
            widget.open_device(SERIAL)
    finally:
        widget.apply_settings({"parts": before}, persist=False)
    assert widget._win._act_kinds["adb"].isVisible()


def test_a_recording_is_saved_before_the_process_is_ended_for_sure(monkeypatch):
    import time

    from nikshbridge.gui import control
    ended = []
    monkeypatch.setattr(control.qtutil, "end_now", ended.append)
    control._saving.set()
    control._end_for_sure(0.05)
    time.sleep(0.7)
    assert not ended
    control._saving.clear()
    time.sleep(0.8)
    assert ended == [control._EXIT_STUCK]


def test_a_device_that_leaves_is_told_also_without_a_terminal(gui, device):
    from fakedevice import SERIAL
    from nikshbridge.gui import qtutil
    from nikshbridge.gui.embed import NikShBridgeWidget
    hidden = NikShBridgeWidget()                          # (the host has not shown it yet: no shell runs)
    try:
        session = hidden.open_device(SERIAL)
        assert gui(lambda: session.state == "connected", 30) and not session.widget.term_page.live
        assert gui(lambda: hidden.devices(), 20)
        device.unplug()
        assert gui(lambda: session.state == "disconnected", 30)
        device.plug()
        assert gui(lambda: session.state == "connected", 60)
    finally:
        hidden.shutdown()
        hidden.deleteLater()
        assert qtutil.wait_parked(15)


def test_a_host_may_delete_the_widget_while_nikshbridge_starts(tmp_path):
    """In a process of its own: what a worker thread says to a widget Qt is deleting ended the whole host program."""
    import subprocess
    code = """
import time, shiboken6
from PySide6.QtWidgets import QApplication
from nikshbridge import embed_qt
app = QApplication([])
def launch(parent, on_event=None, **options):
    end = time.time() + 0.02
    while time.time() < end:
        on_event({"event": "log", "text": "x"})
    raise embed_qt.NikShBridgeError("no")
embed_qt.NikShBridgeProcess.launch = staticmethod(launch)
for i in range(400):
    host = embed_qt.NikShBridgeHost(autostart=False)
    host.start()
    time.sleep(0.0005 * (i % 12))
    shiboken6.delete(host)
    if i % 20 == 0:
        app.processEvents()
time.sleep(0.3)
print("alive", flush=True)
import os; os._exit(0)
"""
    done = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, NIKSHBRIDGE_HOME=str(tmp_path)), capture_output=True, text=True, timeout=120)
    assert "alive" in done.stdout, done.stderr[-800:]


def test_a_twin_device_session_has_a_title_of_its_own_and_its_work_is_told(widget, device, gui, monkeypatch):
    """A host's findings in Shell Central 1.5.2 (points 1 and 3), for NikShBridge's own ADB rows: a second session of one device has a
    title of its own; work starting and ending on the device (a recording) is told as session_busy, once each, not while it runs."""
    import io
    import json

    from fakedevice import SERIAL

    from nikshbridge.adb.gui import busy
    from nikshbridge.gui.control import ControlBridge
    out = io.BytesIO()
    bridge = ControlBridge(widget, out)

    def lines():
        return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]

    def events(name):
        return [line for line in lines() if line.get("event") == name]

    def ask(cmd, **args):
        ask.n += 1
        bridge._on_line(json.dumps({"id": ask.n, "cmd": cmd, "args": args}).encode())
        assert gui(lambda: any(line.get("id") == ask.n for line in lines()))
        return next(line for line in lines() if line.get("id") == ask.n)
    ask.n = 0
    work = []
    monkeypatch.setattr(busy, "current", lambda: list(work))
    first = ask("open_device", serial=SERIAL, name="Head unit")["result"]["session"]
    assert gui(lambda: events("session_opened"), 30)
    second = ask("open_device", serial=SERIAL, name="Head unit", twin=True)["result"]["session"]
    assert gui(lambda: len(events("session_opened")) == 2, 30)
    titles = {e["session"]: e["title"] for e in events("session_opened")}
    assert (titles[first], titles[second]) == ("Head unit", "Head unit (2)")
    rows = {r["session"]: r for r in ask("sessions")["result"]}
    assert (rows[first]["title"], rows[second]["title"]) == ("Head unit", "Head unit (2)")
    assert rows[first]["name"] == rows[second]["name"] == "Head unit"           # (as before)
    work.append({"kind": "recording", "serial": SERIAL, "since": 0, "detail": "screen"})
    assert gui(lambda: len(events("session_busy")) == 2, 5)
    assert {e["session"]: e["busy"] for e in events("session_busy")} == {
        first: ["Head unit, a recording runs"], second: ["Head unit (2), a recording runs"]}
    gui(lambda: False, 1.5)                  # (three more looks: nothing new to tell)
    assert len(events("session_busy")) == 2
    work.clear()
    assert gui(lambda: len(events("session_busy")) == 4, 5)
    assert [e["busy"] for e in events("session_busy")[2:]] == [[], []]
    bridge.finish(0)

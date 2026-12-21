"""The shield beside "Device · 30 folders, 5 files" in the Files view (a bench test, 21.12.: "this root enabling button does not
work for both, check it"). It only showed root and verity in its tooltip: nothing was connected to a click. Now a click opens
adb root / adb unroot (the one in force ticked and off) and Make files writable…; a build that does not allow adb root
(ro.debuggable is not 1) says so. And adb root over Wi-Fi: adbd came back as nothing after 20 s and "[OK] adb root" was said
all the same; the link was not made again while waiting. Texts agreed with ADB Central. Made-up answers; no device."""
from __future__ import annotations

import types

import pytest
from PySide6.QtWidgets import QToolButton

from nikshbridge.adb import core
from nikshbridge.adb.core import ADBConfig, ADBHandler
from nikshbridge.adb.results import CommandResult

CLICK = "Click for adb root, adb unroot and Make files writable"
USER_BUILD = "This build does not allow adb root (ro.debuggable is not 1)"


def _said(text, code=0):
    return CommandResult(command="", exit_code=code, stdout=text, stderr="", duration=0.0)


class _Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def engine(monkeypatch):
    """An engine whose adb answers are made up: adb root is accepted; `id -u` says *uid*; time runs only when it pauses."""
    clock = _Clock()
    monkeypatch.setattr(core, "time", types.SimpleNamespace(monotonic=clock.monotonic, time=lambda: 0.0, sleep=clock.sleep))

    def make(serial="192.168.1.20:5555", uid="2000"):
        handler = ADBHandler(ADBConfig(serial=serial))
        handler.calls = []

        def run(args, **_kw):
            handler.calls.append(list(args))
            if args[:1] == ["root"]:
                return _said("restarting adbd as root")
            if "id" in args:
                return _said(handler.uid)
            return _said("")

        def run_global(args, **_kw):
            handler.calls.append(["global", *args])
            return _said(f"already connected to {args[-1]}")
        handler.uid = uid
        monkeypatch.setattr(handler, "_run", run)
        monkeypatch.setattr(handler, "_run_global", run_global)
        monkeypatch.setattr(handler, "_pause", lambda seconds, stop=None: clock.sleep(seconds))
        return handler
    return make


def test_adb_root_that_never_comes_back_as_root_says_so(engine):
    handler = engine(serial="X1234")
    said = handler.root()
    assert getattr(said, "warning", False) and str(said) == "adbd did not come back as root within 20 s"


def test_adb_root_that_comes_back_as_root_is_ok(engine):
    handler = engine(serial="X1234", uid="0")
    said = handler.root()
    assert not getattr(said, "warning", False)


def test_adb_root_over_wifi_makes_the_link_again_while_it_waits(engine):
    handler = engine(serial="192.168.1.20:5555")
    handler.root()
    connects = [call for call in handler.calls if call[:2] == ["global", "connect"]]
    assert connects and all(call[-1] == "192.168.1.20:5555" for call in connects)
    assert 5 <= len(connects) <= 12                     # (every 2 s of the 20 s)
    usb = engine(serial="X1234")
    usb.root()
    assert not [call for call in usb.calls if call[:2] == ["global", "connect"]]


def test_the_device_state_says_whether_adb_root_is_allowed(engine, monkeypatch):
    handler = engine(serial="X1234")
    monkeypatch.setattr(handler, "_logged_run", lambda label, args, **kw: _said("@@2000|enforcing|1|abc-123|0"))
    assert handler.session_state()["debuggable"] is False
    monkeypatch.setattr(handler, "_logged_run", lambda label, args, **kw: _said("@@0|enforcing|1|abc-123|1"))
    assert handler.session_state()["debuggable"] is True


# ---- the shield ----
class _Signal:
    def __init__(self):
        self.sent = []

    def emit(self, value):
        self.sent.append(value)


def _pane(app):
    return types.SimpleNamespace(device_state=QToolButton(), _closing=False, root_asked=_Signal())


def _shown(pane, **info):
    from nikshbridge.adb.gui.file_browser import FileBrowser
    FileBrowser.set_device_state(pane, {"uid": 2000, "root": False, "verity": "enforcing", **info})
    return pane.device_state.menu()


def _items(menu):
    return [(a.text(), a.isEnabled(), a.isChecked()) for a in menu.actions() if not a.isSeparator()]


def test_a_click_on_the_shield_offers_root_unroot_and_writable(app):
    pane = _pane(app)
    menu = _shown(pane, debuggable=True)
    assert menu is not None and pane.device_state.popupMode() == QToolButton.InstantPopup
    assert _items(menu) == [("adb root", True, False), ("adb unroot", False, True), ("Make files writable…", True, False)]
    assert pane.device_state.toolTip().endswith(CLICK)
    menu.actions()[0].trigger()
    next(a for a in menu.actions() if a.text() == "Make files writable…").trigger()
    assert pane.root_asked.sent == ["root", "writable"]


def test_as_root_the_shield_offers_unroot(app):
    pane = _pane(app)
    menu = _shown(pane, uid=0, root=True, debuggable=True)
    assert _items(menu)[:2] == [("adb root", False, True), ("adb unroot", True, False)]


def test_a_user_build_says_it_does_not_allow_adb_root(app):
    pane = _pane(app)
    menu = _shown(pane, debuggable=False)
    items = _items(menu)
    assert ("adb root", False, False) in items and ("adb unroot", False, True) in items
    assert (USER_BUILD, False, False) in items and ("Make files writable…", True, False) in items


def test_the_device_tab_runs_what_the_shield_asks(app):
    from nikshbridge.adb.gui.device import Device as DeviceTab
    done = []
    tab = types.SimpleNamespace(_adbd_action=lambda verb, fn: done.append(verb),
                                make_files_writable=lambda **kw: done.append("writable"))
    for what in ("root", "unroot", "writable"):
        DeviceTab._root_from_files(tab, what)
    assert done == ["root", "unroot", "writable"]


def test_adbd_that_did_not_come_back_is_a_warning_in_the_log(app):
    from nikshbridge.adb.core import NotBack
    from nikshbridge.adb.gui.device import Device as DeviceTab
    lines = []
    tab = types.SimpleNamespace(
        _adbd_can_restart=lambda: True, handler=object(), log=types.SimpleNamespace(emit=lines.append),
        _hold_terminals=lambda reason: None, _release_terminals=lambda: None,
        _run_action=lambda label, fn, on_ok, **kw: on_ok(NotBack("adbd did not come back as root within 20 s")))
    DeviceTab._adbd_action(tab, "root", lambda h: None)
    assert lines[-1] == "[WARNING] adb root: adbd did not come back as root within 20 s"


# ---- adb root over Wi-Fi, as the bench saw it (21.12. 17:22-17:24, a head unit at 169.254.33.95:5555) ----
# `adb root` printed "restarting adbd as root", then "timeout expired while waiting for device", exit 1 after 12 s: adbd had
# restarted as root, but the network device does not come back by itself (adb get-state: "no devices/emulators found") until
# `adb connect` is run again. NikShBridge took the exit 1 for a refusal: "[ERROR] adb root".
@pytest.fixture
def wifi_bench(engine, monkeypatch):
    def make(verb_text, uid_after):
        handler = engine(serial="169.254.33.95:5555")
        connected = []

        def run(args, **_kw):
            handler.calls.append(list(args))
            if args[:1] in (["root"], ["unroot"]):
                handler.uid = None                       # (the link is gone with the old adbd)
                return CommandResult(command="", exit_code=1, duration=12.0, stderr="",
                                     stdout=f"{verb_text}\ntimeout expired while waiting for device")
            if "id" in args:
                if handler.uid is None:
                    return CommandResult(command="", exit_code=1, stdout="", duration=0.0,
                                         stderr="error: no devices/emulators found")
                return _said(handler.uid)
            return _said("")

        def run_global(args, **_kw):
            handler.calls.append(["global", *args])
            connected.append(args[-1])
            handler.uid = uid_after                      # (connected again: the new adbd answers)
            return _said(f"connected to {args[-1]}")
        monkeypatch.setattr(handler, "_run", run)
        monkeypatch.setattr(handler, "_run_global", run_global)
        handler.connected = connected
        return handler
    return make


def test_adb_root_over_wifi_that_times_out_waiting_is_root_once_connected_again(wifi_bench):
    handler = wifi_bench("restarting adbd as root", "0")
    said = handler.root()
    assert not getattr(said, "warning", False), said
    assert handler.connected == ["169.254.33.95:5555"]


def test_adb_unroot_over_wifi_the_same(wifi_bench):
    handler = wifi_bench("restarting adbd as non root", "2000")
    said = handler.unroot()
    assert not getattr(said, "warning", False), said
    assert handler.connected


def test_adb_root_over_wifi_that_never_comes_back_says_so_and_is_no_error(wifi_bench):
    handler = wifi_bench("restarting adbd as root", None)
    said = handler.root()
    assert getattr(said, "warning", False) and str(said) == "adbd did not come back as root within 20 s"


def test_a_real_refusal_is_still_an_error(engine, monkeypatch):
    from nikshbridge.adb.exceptions import ADBCommandError
    handler = engine(serial="169.254.33.95:5555")
    monkeypatch.setattr(handler, "_run", lambda args, **kw: CommandResult(
        command="", exit_code=1, stdout="adbd cannot run as root in production builds", stderr="", duration=0.1))
    with pytest.raises(ADBCommandError):
        handler.root()


# ---- the independent review of 1.3.0 ----
def test_a_device_answer_of_already_connected_while_adbd_is_silent_is_disconnected_once(engine, monkeypatch):
    """adb keeps an offline transport, and `adb connect` then says "already connected" and does nothing: the link is dropped once
    (adb disconnect SERIAL) and made again."""
    handler = engine(serial="169.254.33.95:5555")
    calls, state = [], {"gone": False, "back": False}

    def run(args, **_kw):
        if args[:1] == ["root"]:
            return CommandResult(command="", exit_code=1, duration=12.0, stderr="",
                                 stdout="restarting adbd as root\ntimeout expired while waiting for device")
        if "id" in args:
            if not state["back"]:
                return CommandResult(command="", exit_code=1, stdout="", stderr="error: device offline", duration=0.0)
            return _said("0")
        return _said("")

    def run_global(args, **_kw):
        calls.append(list(args))
        if args[0] == "disconnect":
            state["gone"] = True
            return _said(f"disconnected {args[-1]}")
        if state["gone"]:
            state["back"] = True
            return _said(f"connected to {args[-1]}")
        return _said(f"already connected to {args[-1]}")
    monkeypatch.setattr(handler, "_run", run)
    monkeypatch.setattr(handler, "_run_global", run_global)
    said = handler.root()
    assert not getattr(said, "warning", False), said
    assert [c[0] for c in calls].count("disconnect") == 1 and calls[-1][0] == "connect"


def test_the_car_question_is_forgotten_with_the_device(engine):
    handler = engine(serial="X1234")
    handler._car_known = True
    handler._reset_device_caches()
    assert getattr(handler, "_car_known", None) is None
    import inspect
    from nikshbridge.adb.core import ADBHandler as Handler
    assert inspect.getsource(Handler).count("def _is_car(") == 1


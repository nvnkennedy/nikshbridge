"""The settings API for a host program that shows NikShBridge's settings on a
page of its own: the schema, reading, checked all-or-nothing writing, values for
this run only, the change signal, the action, the protocol, settings_entry."""

from __future__ import annotations

import json
import os
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")



@pytest.fixture()
def store(monkeypatch, tmp_path):
    """settings.py on a settings.json of this test's own, from the defaults."""
    from shellcentral.gui import settings
    monkeypatch.setattr(settings, "_FILE", str(tmp_path / "settings.json"))
    for name, value in (("_cache", None), ("_unsaved", {}), ("_run_only", {}),
                        ("_run_only_jump_password", None), ("load_problem", None),
                        ("save_problem", None)):
        monkeypatch.setattr(settings, name, value)
    yield settings
    settings.set_jump_password("")       # the vault (in memory) as it was


def on_disk(store):
    with open(store._FILE, encoding="utf-8") as fh:
        return json.load(fh)


# ------------------------------------------------------------------ the schema
def test_the_schema_describes_every_setting(store):
    from shellcentral import __version__
    from shellcentral.gui import settings_api
    schema = settings_api.schema()
    assert schema["schema_version"] == 1 and schema["tool_version"] == __version__
    fields = [f for s in schema["sections"] for f in s["fields"]]
    keys = [f["key"] for f in fields]
    assert len(keys) == len(set(keys))
    # every saved setting is in it, but what the window remembers by itself:
    # one added later cannot be left out of a host's page unnoticed
    assert set(store.DEFAULTS) - set(settings_api.NOT_SETTINGS) <= set(keys)
    assert not set(settings_api.NOT_SETTINGS) & set(keys)
    for f in fields:
        assert set(f) == {"key", "label", "help", "type", "choices", "min", "max", "step",
                          "unit", "default", "applies", "scope", "list_fields"}
        assert f["type"] in settings_api._TYPES and f["label"]
        assert f["applies"] in ("now", "next_start") and f["scope"] in ("user", "host")
        if f["key"] in store.DEFAULTS:
            assert f["default"] == store.DEFAULTS[f["key"]]
        if f["type"] == "choice":
            assert f["default"] in [c["value"] for c in f["choices"]]
    by_key = {f["key"]: f for f in fields}
    assert by_key["jump_password"]["type"] == "secret"
    assert by_key["theme"]["scope"] == by_key["compact_ribbon"]["scope"] == "host"
    assert [f["key"] for f in by_key["machines"]["list_fields"]] == [
        "name", "host", "user", "domain"]
    sections = {s["key"] for s in schema["sections"]}
    assert all(a["section"] in sections for a in schema["actions"])
    json.dumps(schema)                    # the protocol sends it as it is


def test_values_read_every_setting_and_never_a_password(store):
    from shellcentral.gui import settings_api
    store.save({"term_font_size": 13, "machines": [{"name": "rig", "host": "10.0.0.9"}]})
    assert store.set_shared_jump("jump", "me", "LAB", "pw-123") is None
    got = settings_api.values()
    keys = [f["key"] for s in settings_api.schema()["sections"] for f in s["fields"]]
    assert sorted(got) == sorted(keys)
    assert got["term_font_size"] == 13
    assert got["machines"] == [{"name": "rig", "host": "10.0.0.9", "user": "", "domain": ""}]
    assert (got["jump_host"], got["jump_user"], got["jump_domain"]) == ("jump", "me", "LAB")
    assert got["jump_password"] == {"set": True}
    assert "pw-123" not in json.dumps(got)


# ------------------------------------------------------------------ writing
def test_one_wrong_change_applies_none(store):
    from shellcentral.gui import settings_api
    result = settings_api.apply({"term_font_size": 99, "highlight_keywords": False,
                                 "theme": "neon", "nonsense": 1, "default_baud": "fast"})
    assert result["ok"] is False and result["applied"] == []
    assert set(result["errors"]) == {"term_font_size", "theme", "nonsense", "default_baud"}
    assert "at most 28" in result["errors"]["term_font_size"]
    assert store.get("highlight_keywords") is True      # the good one was not applied
    result = settings_api.apply({"highlight_keywords": 0})   # not a bool
    assert result["ok"] is False and "true or false" in result["errors"]["highlight_keywords"]


def test_changes_are_saved_together_and_reported(store):
    from shellcentral.gui import settings_api
    result = settings_api.apply({"term_font_size": 14, "highlight_keywords": False,
                                 "open_docs_first_run": False})
    assert result == {"ok": True, "errors": {}, "next_start": ["open_docs_first_run"],
                      "applied": ["highlight_keywords", "open_docs_first_run",
                                  "term_font_size"]}
    saved = on_disk(store)
    assert saved["term_font_size"] == 14 and saved["highlight_keywords"] is False
    assert settings_api.values()["term_font_size"] == 14


def test_machines_are_checked_entry_by_entry(store):
    from shellcentral.gui import settings_api
    bad = settings_api.apply({"machines": [{"name": "a", "host": " "}]})
    assert bad["ok"] is False and "entry 1 needs a host" in bad["errors"]["machines"]
    bad = settings_api.apply({"machines": [{"host": "h", "port": "22"}]})
    assert "no field port" in bad["errors"]["machines"]
    good = settings_api.apply({"machines": [{"name": " rig ", "host": "10.0.0.9"}]})
    assert good["ok"]
    assert on_disk(store)["machines"] == [{"name": "rig", "host": "10.0.0.9", "user": "",
                                           "domain": ""}]


def test_the_jump_password_goes_to_the_vault_with_its_host(store):
    from shellcentral.gui import settings_api
    result = settings_api.apply({"jump_host": "jump", "jump_user": "me",
                                 "jump_password": "s3cret"})
    assert result["ok"], result
    assert store.jump_password() == "s3cret"
    assert "s3cret" not in open(store._FILE, encoding="utf-8").read()
    # one of the four changed: the others stay as saved
    assert settings_api.apply({"jump_domain": "LAB"})["ok"]
    assert store.shared_jump() == {"host": "jump", "user": "me", "domain": "LAB",
                                   "password": "s3cret"}
    assert settings_api.apply({"jump_password": ""})["ok"]     # empty removes it
    assert settings_api.values()["jump_password"] == {"set": False}


def test_values_for_this_run_only_are_never_written(store):
    from shellcentral.gui import settings_api
    store.save({"term_font_size": 12})
    result = settings_api.apply({"term_font_size": 20, "jump_host": "tmp-jump",
                                 "jump_password": "run-only"}, persist=False)
    assert result["ok"], result
    assert store.get("term_font_size") == 20 and store.jump_password() == "run-only"
    assert settings_api.values()["jump_host"] == "tmp-jump"
    store.save({"default_baud": 9600})   # another setting saved: still not written
    saved = on_disk(store)
    assert saved["term_font_size"] == 12 and "jump_host" not in saved
    assert store.get("term_font_size") == 20
    settings_api.apply({"term_font_size": 16})               # saved for good: ends it
    assert on_disk(store)["term_font_size"] == 16 and store.get("term_font_size") == 16


def test_a_settings_file_that_cannot_be_read_is_reported_not_written(store):
    from shellcentral.gui import settings_api
    with open(store._FILE, "w", encoding="utf-8") as fh:
        fh.write('{"term_font_size": 12}')
    original = store._read_for_save
    store._read_for_save = lambda: (None, "settings.json could not be read (locked)")
    try:
        result = settings_api.apply({"term_font_size": 15})
    finally:
        store._read_for_save = original
    assert result["ok"] is False and result["applied"] == ["term_font_size"]
    assert "not saved" in result["errors"]["term_font_size"]
    assert on_disk(store) == {"term_font_size": 12}


# ------------------------------------------------------------------ the widget
def test_the_widget_offers_the_api_and_says_what_changed(qapp, store):
    from shellcentral.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget()
    heard = []
    widget.settings_changed.connect(heard.append)
    try:
        assert widget.settings_schema()["schema_version"] == 1
        assert widget.settings()["compact_ribbon"] is False
        result = widget.apply_settings({"compact_ribbon": True, "term_font_size": 13})
        assert result["ok"] and widget.main_window.compact_layout() is True
        assert heard == [["compact_ribbon", "term_font_size"]]
        # changed in NikShBridge's own UI: the host hears it too
        widget.main_window.set_compact_layout(False)
        store.save({"confirm_multiline_paste": False})
        store.save({"local_browser_dir": "C:/x"})            # not a setting: no signal
        assert heard[1:] == [["compact_ribbon"], ["confirm_multiline_paste"]]
    finally:
        widget.shutdown()
        widget.deleteLater()
    store.save({"term_font_size": 15})   # after shutdown: not to that widget any more
    assert len(heard) == 3


def test_the_widget_applies_the_theme_it_is_given(qapp, store):
    from shellcentral.gui import theme
    from shellcentral.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget()
    try:
        assert widget.apply_settings({"theme": "light"})["ok"]
        assert widget.current_theme() == "light" and on_disk(store)["theme"] == "light"
    finally:
        widget.shutdown()
        widget.deleteLater()
        theme.set_active(None)
        store.save({"theme": "dark"})


def test_settings_entry_false_leaves_the_menu_item_out(qapp, store):
    from shellcentral.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget(settings_entry=False)
    try:
        entry = widget.action("settings")
        assert not entry.isVisible()
        widget.set_chrome(settings_entry=True)
        assert entry.isVisible()
        widget.set_chrome(settings_entry=False)
        assert not entry.isVisible()
    finally:
        widget.shutdown()
        widget.deleteLater()
    shown = NikShBridgeWidget()
    try:
        assert shown.action("settings").isVisible()          # the default: as before
    finally:
        shown.shutdown()
        shown.deleteLater()


# ------------------------------------------------------------------ the action
def test_the_jump_host_test_logs_in_and_out(store, ssh_server, monkeypatch):
    from shellcentral.gui import settings_api
    assert settings_api.run_action("fly")["ok"] is False
    assert settings_api.run_action("test_jump_host") == {
        "ok": False, "message": "No jump host is set.", "values": {}}
    # the loopback server on its port: the test goes through the saved jump host
    import shellcentral.config as config
    real = config.SSHConfig

    def on_its_port(**kw):
        kw["port"] = ssh_server.port
        return real(**kw)
    monkeypatch.setattr(config, "SSHConfig", on_its_port)
    assert store.set_shared_jump("127.0.0.1", "u", "", "good") is None
    result = settings_api.run_action("test_jump_host")
    assert result["ok"] is True, result
    deadline = time.monotonic() + 10
    while any(t.is_active() for t in ssh_server.transports) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(t.is_active() for t in ssh_server.transports)    # logged out
    assert store.set_shared_jump("127.0.0.1", "u", "", "WRONG") is None
    assert settings_api.run_action("test_jump_host")["ok"] is False


# ------------------------------------------------------------------ the protocol
def test_the_protocol_has_the_same_calls_and_the_event(qapp, store):
    pytest.importorskip("pyte")
    from shellcentral.gui import qtutil
    from shellcentral.gui.control import ControlBridge
    from shellcentral.gui.embed import NikShBridgeWidget

    class Out:
        def __init__(self):
            self.lines = []

        def write(self, data):
            for line in bytes(data).decode("utf-8").splitlines():
                self.lines.append(json.loads(line))
            return len(data)

        def flush(self):
            pass

    widget = NikShBridgeWidget()
    out = Out()
    bridge = ControlBridge(widget, out)
    rids = iter(range(1, 100))

    def call(cmd, **args):
        rid = next(rids)
        bridge._on_line(json.dumps({"id": rid, "cmd": cmd, "args": args}).encode())
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            bridge._outbox.join()
            for line in out.lines:
                if line.get("id") == rid:
                    return line
            qt_pump(20)
        raise AssertionError(f"no answer to {cmd}")
    try:
        assert call("settings_schema")["result"]["schema_version"] == 1
        assert call("settings")["result"]["term_font_size"] == 11
        answer = call("apply_settings", changes={"term_font_size": 12, "default_baud": 9600})
        assert answer["result"]["ok"] is True
        events = [line for line in out.lines if line.get("event") == "settings_changed"]
        assert events and events[-1]["keys"] == ["default_baud", "term_font_size"]
        refused = call("apply_settings", changes={"term_font_size": 3})["result"]
        assert refused["ok"] is False and "term_font_size" in refused["errors"]
        assert call("apply_settings", changes=[1])["ok"] is False
        assert call("run_settings_action", key="fly")["result"]["ok"] is False
        assert call("set_chrome", settings_entry=False)["ok"] is True
        qt_pump(50)
        assert not widget.action("settings").isVisible()
    finally:
        widget.shutdown()
        assert qtutil.wait_for_teardowns(10)
        widget.deleteLater()


# ------------------------------------------------------------------ run-only, reviewed
def test_a_run_only_value_saved_for_good_is_written(store):
    from shellcentral.gui import settings_api
    store.save({"term_font_size": 12})
    assert settings_api.apply({"term_font_size": 20}, persist=False)["ok"]
    assert settings_api.apply({"term_font_size": 20})["ok"]    # now for good
    assert on_disk(store)["term_font_size"] == 20 and store.get("term_font_size") == 20


def test_a_run_only_value_passed_back_unchanged_stays_run_only(store):
    """The Settings dialog's OK saves every value it shows: one set for this run
    only was undone (or, the theme, written)."""
    from shellcentral.gui import settings_api
    store.save({"term_font_size": 12, "theme": "dark"})
    assert settings_api.apply({"term_font_size": 20, "theme": "light"}, persist=False)["ok"]
    store.save(store.load())                                   # OK, nothing touched
    assert store.get("term_font_size") == 20 and store.get("theme") == "light"
    saved = on_disk(store)
    assert saved["term_font_size"] == 12 and saved["theme"] == "dark"


def test_the_layout_for_this_run_only_is_not_written(qapp, store):
    from shellcentral.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget()
    try:
        assert widget.apply_settings({"compact_ribbon": True}, persist=False)["ok"]
        assert widget.main_window.compact_layout() is True
        assert widget.settings()["compact_ribbon"] is True
        assert "compact_ribbon" not in on_disk(store) if os.path.exists(store._FILE) \
            else True
    finally:
        widget.shutdown()
        widget.deleteLater()


def test_a_saved_jump_host_change_keeps_what_is_saved_not_the_runs(store):
    from shellcentral.gui import settings_api
    assert store.set_shared_jump("saved-host", "me", "", "savedpw") is None
    assert settings_api.apply({"jump_host": "temp-host", "jump_password": "temppw"},
                              persist=False)["ok"]
    assert settings_api.apply({"jump_domain": "LAB"})["ok"]     # for good: the domain
    saved = on_disk(store)
    assert (saved["jump_host"], saved["jump_domain"]) == ("saved-host", "LAB")
    assert store.saved_shared_jump()["password"] == "savedpw"


def test_the_hosts_theme_changes_only_once_everything_is_written(qapp, store):
    from shellcentral.gui import theme
    from shellcentral.gui.embed import NikShBridgeWidget
    widget = NikShBridgeWidget(theme="light")                    # the host decides it
    original = store._read_for_save
    store._read_for_save = lambda: (None, "settings.json could not be read (locked)")
    try:
        result = widget.apply_settings({"theme": "dark", "jump_host": "j"})
        assert result["ok"] is False and widget.current_theme() == "light"
    finally:
        store._read_for_save = original
        store.save_problem = None        # (the window would report it)
        widget.shutdown()
        widget.deleteLater()
        theme.set_active(None)


def test_a_save_inside_a_listener_does_not_hide_a_failed_save(store):
    from shellcentral.gui import settings_api
    calls = []
    original = store._read_for_save

    def locked_once():
        calls.append(1)
        if len(calls) == 1:
            return None, "settings.json could not be read (locked)"
        return original()
    store._read_for_save = locked_once
    nested = lambda keys: "default_baud" not in keys and store.save({"default_baud": 9600})  # noqa: E731
    store.add_listener(nested)
    try:
        result = settings_api.apply({"term_font_size": 15})
    finally:
        store.remove_listener(nested)
        store._read_for_save = original
    assert result["ok"] is False and "not saved" in result["errors"]["term_font_size"]

"""A host locks what NikShBridge offers by its actions (a flash holds new SSH
sessions, say): the start page's tiles and the Sessions panel's shell rows
follow their action's enabled state, as the New menu's rows already did."""
from __future__ import annotations

import pytest

pytest.importorskip("pyte")


@pytest.fixture()
def win(qapp):
    from shellcentral.gui import qtutil, settings
    from shellcentral.gui.embed import NikShBridgeWidget
    before = settings.load()
    widget = NikShBridgeWidget()
    try:
        yield widget.main_window
    finally:
        widget.shutdown()
        qtutil.wait_for_teardowns(5)
        settings.save(before)
        widget.deleteLater()


def test_the_start_pages_tiles_follow_their_actions(win):
    home = win._home
    for key, action in (("ssh", win._act_new_ssh), ("serial", win._act_new_serial),
                        ("server", win._act_ssh_server), ("local", win.named_actions["local"])):
        if key not in home.tiles:
            continue
        action.setEnabled(False)
        assert not home.tiles[key].isEnabled(), key
        action.setEnabled(True)
        assert home.tiles[key].isEnabled(), key


def test_the_sessions_panels_shell_rows_follow_their_actions(win):
    from PySide6.QtCore import Qt
    from shellcentral.gui.sessions_panel import ROLE_SHELL
    panel = win._sessions_panel
    if not panel.shells:
        pytest.skip("no shell on this machine")
    label = panel.shells[0][0]
    asked = []
    panel.open_shell.connect(lambda name, admin: asked.append(name))
    win.open_shell = lambda *a, **k: None    # (no real shell: it outlived the test)

    def row():
        lst = panel.session_list
        return next(lst.item(i) for i in range(lst.count())
                    if lst.item(i).data(ROLE_SHELL) == label)
    win.named_actions["local"].setEnabled(False)
    assert not row().flags() & Qt.ItemIsEnabled
    panel.shell_asked(label, False)
    assert asked == []
    win.named_actions["local"].setEnabled(True)
    assert row().flags() & Qt.ItemIsEnabled
    panel._shell_last = ("", False, 0.0)
    panel.shell_asked(label, False)
    assert asked == [label]


def test_a_shut_down_window_opens_nothing_asked_before(win):
    """A click queued just before the window shut down (a host closing it) opened
    a shell after it: nothing closed that shell, and its reader thread outlived
    the program (Qt ended the process with 0xC0000409 on the way out)."""
    win.shut_down()
    assert win.open_shell("anything") is None
    assert win.open_local_terminal() is None
    assert win.open_session_config({"name": "x", "type": "ssh", "host": "h"}) is None
    assert not win._all_sessions()

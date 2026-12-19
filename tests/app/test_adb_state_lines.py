"""The ADB terminal's reconnect lines (R5-D, the user's choice for all three tools, 18.12.): a grey rule with the time when the
connection goes, each new state once under it, a green rule with the time away when it is back, a red rule when the shell closed.
The words are ADB Central's for Android. Made-up device only."""
import re

import pytest  # noqa: F401  (the fixtures come from test_adb_session)

from test_adb_session import device, opened, qapp, wait  # noqa: F401  (the fixtures)

_TIME = r"\d\d:\d\d:\d\d"


def _lines(tab):
    return [line.strip() for line in tab.all_text().splitlines() if line.strip()]


def _count(tab, pattern):
    return sum(1 for line in _lines(tab) if re.search(pattern, line))


def test_lost_is_one_grey_rule_and_back_is_a_green_one_with_the_time_away(qapp, opened, device):  # noqa: F811
    tab = opened().ready()
    device.unplug()
    wait(qapp, lambda: _count(tab, rf"^──── connection lost {_TIME} · reconnects when the device is back ─+$") == 1,
         f"no lost rule: {_lines(tab)[-6:]}")
    tab.page.shell.pages[0].away()           # (told again: never a second line)
    assert _count(tab, r"connection lost") == 1
    device.plug()
    wait(qapp, lambda: _count(tab, rf"^──── reconnected {_TIME} · was away \d+:\d\d ─+$") == 1, f"no back rule: {_lines(tab)[-6:]}", 40)
    assert not any("[" in line and "connection lost" in line for line in _lines(tab))       # (the old bracket line is gone)


def test_a_new_state_while_away_is_one_grey_line_under_the_rule(qapp, opened):  # noqa: F811
    tab = opened().ready()
    page = tab.page.shell.pages[0]
    page.away()
    page.pause("the device restarts")
    page.pause("the device restarts")
    wait(qapp, lambda: _count(tab, r"^the device restarts$") == 1, f"{_lines(tab)[-6:]}")
    assert _count(tab, r"connection lost") == 1


def test_a_closed_shell_is_a_red_rule_naming_shift_r(qapp, opened):  # noqa: F811
    tab = opened().ready()
    page = tab.page.shell.pages[0]
    page.give_up("the device did not come back")
    wait(qapp, lambda: _count(tab, rf"^──── shell closed {_TIME} · Shift\+R reconnects ─+$") == 1, f"{_lines(tab)[-6:]}")
    assert _count(tab, r"^the device did not come back$") == 1 and tab.page.term.reconnect_armed


def test_a_session_that_never_connected_says_not_connected(qapp, opened, device, monkeypatch):  # noqa: F811
    tab = opened()
    page = tab.page.shell.pages[0]
    page.give_up("connect failed: no device")
    wait(qapp, lambda: _count(tab, rf"^──── not connected {_TIME} · Shift\+R tries again ─+$") == 1, f"{_lines(tab)[-6:]}")
    assert not any("shell closed" in line for line in _lines(tab))


def test_typing_into_a_closed_shell_is_said_once_in_the_log(qapp, opened):  # noqa: F811
    """(ADB Central 4e3638a) What is typed while the shell is closed or waits for the device goes nowhere: the log says so once per loss."""
    tab = opened().ready()
    page = tab.page.shell.pages[0]
    page.away()
    tab.page.term._send(b"ls\r")
    tab.page.term._send(b"pwd\r")
    wait(qapp, lambda: any("what is typed goes nowhere" in line for line in tab.lines), f"{tab.lines[-5:]}")
    assert sum("what is typed goes nowhere" in line for line in tab.lines) == 1
    assert any("waits for the device" in line for line in tab.lines if "goes nowhere" in line)

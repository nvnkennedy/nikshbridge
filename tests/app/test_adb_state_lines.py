"""The ADB terminal's reconnect lines (R5-D, the user's choice for all three tools, 18.12.): a grey rule with the time when the
connection goes, each new state once under it, a green rule with the time away when it is back, a red rule when the shell closed.
The words are ADB Central's for Android. Made-up device only."""
import re

import pytest  # noqa: F401  (the fixtures come from test_adb_session)

from test_adb_session import device, opened, qapp, spin, wait  # noqa: F401  (the fixtures)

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


def test_the_new_prompt_follows_the_back_rule_with_no_empty_lines(qapp, opened, device):  # noqa: F811
    """(A bench test, 21.12.) After the Wi-Fi device dropped and came back, some 48 empty lines stood between the green rule and
    the new prompt: the old console's screen went into the scrollback with the rows its clear had erased."""
    tab = opened().ready()
    device.unplug()
    wait(qapp, lambda: _count(tab, r"^──── connection lost ") == 1, f"no lost rule: {_lines(tab)[-6:]}")
    device.plug()

    def after_rule():
        lines = tab.all_text().splitlines()
        at = max((i for i, line in enumerate(lines) if line.startswith("──── reconnected ")), default=None)
        return None if at is None else lines[at + 1:]
    wait(qapp, lambda: any(line.strip() for line in after_rule() or []), f"no prompt after the back rule: {_lines(tab)[-6:]}", 40)
    tab.ready()
    after = after_rule() or []
    empty = next(i for i, line in enumerate(after) if line.strip())
    assert empty == 0, f"{empty} empty lines between the back rule and {after[empty]!r}"


def test_after_a_reconnect_the_lines_of_the_loss_stand_right_above_the_new_prompt(qapp, opened, device):  # noqa: F811
    """(A bench test of 1.2.1, 21.12.: "instead of showing reconnect it straight away goes to the first line after reconnect and
    I have to scroll up to see reconnect".) On Windows the new console's clean screen moved the lost and reconnected rules into
    the scrollback with the old screen: the new prompt stood alone at the top. They are on the screen now, right above the
    prompt, the old output above them in the scrollback, each line once."""
    tab = opened().ready()
    device.unplug()
    wait(qapp, lambda: _count(tab, r"^──── connection lost ") == 1, f"no lost rule: {_lines(tab)[-6:]}")
    device.plug()

    def shown():
        return [line.rstrip() for line in tab.page.term.screen.display]

    def prompt_under_back():
        rows = shown()
        at = [i for i, row in enumerate(rows) if row.startswith("──── reconnected ")]
        return bool(at) and at[-1] + 1 < len(rows) and re.match(r"^[\w.-]+:/\S* [$#]", rows[at[-1] + 1]) is not None
    assert spin(qapp, prompt_under_back, 40), (f"the reconnected rule is not right above the prompt on the screen: "
                                               f"{[ascii(row[:80]) for row in shown() if row]} | "
                                               f"all: {[ascii(line[:80]) for line in _lines(tab)[-12:]]}")
    rows = shown()
    back = max(i for i, row in enumerate(rows) if row.startswith("──── reconnected "))
    lost = [i for i, row in enumerate(rows) if row.startswith("──── connection lost ")]
    assert lost and lost[-1] < back and all(row.startswith("  ") for row in rows[lost[-1] + 1:back]), rows[:8]
    assert _count(tab, r"^──── connection lost ") == 1 and _count(tab, r"^──── reconnected ") == 1, _lines(tab)[-12:]


def test_a_rule_is_as_adb_centrals_four_lines_each_side(qapp, opened):  # noqa: F811
    """ADB Central's rules end in four lines, as they begin; NikShBridge's ran to the terminal's edge. Short, the device can print
    them again at the top of a new console (above)."""
    tab = opened().ready()
    tab.page.shell.pages[0].give_up("the device did not come back")
    wait(qapp, lambda: _count(tab, r"^──── shell closed ") == 1, f"{_lines(tab)[-6:]}")
    line = next(line for line in _lines(tab) if line.startswith("──── shell closed "))
    assert re.fullmatch(rf"──── shell closed {_TIME} · Shift\+R reconnects ────", line), line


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

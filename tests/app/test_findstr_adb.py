# ruff: noqa: F811 - the ADB session tests' fixtures, imported
"""findstr in the device's terminal (ADB Central cbc133a, the bench's finding 16.12.): ``ps -A | findstr word`` typed in NikShBridge's ADB
terminal works as after ``adb shell`` in PowerShell. A shell function of the device's shell, typed once at the start of each shell in a
line nobody sees (its echo stays hidden until its mark; no mark within 3 s: everything is shown, nothing is lost). Only the shell's
memory: no file is written on the device; another shell (su) does not have it."""
import os
import shutil
import subprocess

import pytest

pytest.importorskip("PySide6")

from nikshbridge.adb.gui import shell_page  # noqa: E402
from tests.app.test_adb_session import device, opened, qapp, spin, wait  # noqa: E402,F401,F811

LINES = "trace-icc one\nTRACE-ICC two\nother line\na.b\naxb\n"


def _shell(name):
    found = shutil.which(name)
    if os.name == "nt":  # (Git's, never Windows' own bash, which is WSL)
        found = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "usr", "bin", name + ".exe")
    if not found or not os.path.isfile(found):
        pytest.skip(f"no {name}")
    return found


@pytest.mark.parametrize("name", ["dash", "bash", "mksh"])      # (not ksh93, a Mac's ksh: it has no `local`; Android's shell is mksh)
@pytest.mark.parametrize("typed, shown", [
    ("findstr trace-icc", ["trace-icc one"]),
    ("findstr /I trace-icc", ["trace-icc one", "TRACE-ICC two"]),
    ("findstr /v /i trace", ["other line", "a.b", "axb"]),
    ("findstr /n other", ["3:other line"]),
    ("findstr 'one other'", ["trace-icc one", "other line"]),
    ("findstr /c:'other line'", ["other line"]),
    ("findstr /c:a.b", ["a.b"]),
    ("findstr a.b", ["a.b", "axb"]),
    ("findstr /x axb", ["axb"]),
    ("findstr '*'", []),
    ("findstr nothing", [])])
def test_it_finds_what_findstr_finds(name, typed, shown):
    shell = _shell(name)
    folder = os.path.dirname(shell)
    done = subprocess.run([shell, "-c", shell_page.FINDSTR + "; " + typed], input=LINES, text=True,
                          capture_output=True, timeout=30,
                          env={**os.environ, "PATH": folder + os.pathsep + "/usr/bin" + os.pathsep + "/bin"})
    assert not done.stderr
    assert done.stdout.splitlines() == shown and done.returncode == (0 if shown else 1)


def test_the_line_ends_with_its_mark_and_a_clean_screen():
    line = shell_page.setup_line()
    assert line.endswith(b"\r") and line.count(b"\r") == 1 and b"\n" not in line and len(line) < 2000
    assert b"findstr()" in line and shell_page.MARK not in line          # (its echo is not its mark)


def test_with_the_welcome_block_it_is_plain_letters_and_short_enough_to_type():
    """On Windows the device prints the welcome block (after its console's clean screen): it is typed as a printf format in plain
    letters, and a line of a usual block stays far below what a device's shell takes in a line (about 4000)."""
    from nikshbridge.gui import intro
    block = intro.build(intro.adb_chips({"name": "Bench"}, {"manufacturer": "Volkswagen", "model": "MIB3 head unit",
                                                             "android_version": "13", "abi": "arm64-v8a"}, "192.168.170.10:5555"),
                        200).encode("utf-8")
    line = shell_page.setup_line(clear=True, welcome=block)
    assert line.endswith(b"\r") and line.count(b"\r") == 1 and b"\n" not in line and b"\x1b" not in line
    assert all(32 <= byte < 127 for byte in line[:-1]), "a byte typed that is not a plain letter"
    assert len(line) < shell_page.LONGEST_LINE < 4000, len(line)
    assert shell_page.setup_line(clear=False, welcome=block) == shell_page.setup_line(clear=False)   # (elsewhere: shown here)


def test_the_terminal_gets_it_once_and_shows_none_of_it(qapp, opened, device):
    tab = opened().ready()
    assert "findstr" not in tab.all_text() and shell_page.MARK.decode() not in tab.all_text()
    # (the welcome block above it, then the prompt)
    assert "\n".join(row for row in tab.text().split("\n") if not row.startswith(("┌", "│", "└"))).startswith("fake:/ $"), tab.text()
    tab.type("echo typed after\r")
    tab.says("typed after")
    assert device.setups() == 1


def test_a_fresh_shell_gets_it_again(qapp, opened, device):
    tab = opened().ready()
    wait(qapp, lambda: device.setups() == 1, "no setup line")         # (it goes at the first prompt)
    tab.page.term_page.restart()
    wait(qapp, lambda: device.setups() == 2, "no second setup line")
    tab.ready()
    assert "findstr" not in tab.all_text()


def test_what_is_typed_early_comes_after_it(qapp, opened, device):
    tab = opened()
    wait(qapp, lambda: tab.page.term_page.opening or tab.page.term_page.live, f"it does not open: {tab.lines}")
    tab.type("echo early bird\r")          # (while the shell opens)
    tab.says("early bird")
    assert device.setups() == 1 and "findstr" not in tab.all_text()


def test_no_mark_within_3_s_everything_is_shown(qapp, opened, device):
    device.play(no_mark=True)
    tab = opened()
    wait(qapp, tab.page.term_page.at_prompt, f"no prompt: {tab.all_text()!r}", seconds=15)
    tab.type("echo still works\r")
    tab.says("still works")


# ---- (second reader, 19.12.) the setup line waits for the first prompt; what is typed keeps its order; nothing is lost ----
def _typed(device):
    return [line for line in device.lines() if "findstr()" not in line]


@pytest.fixture
def slow(monkeypatch, device):
    """The shell takes 1 s to start and shows its first prompt 2 s after; when each write to it went."""
    import time
    started = shell_page.DeviceShell.start
    writes = []

    def start(self):
        time.sleep(1.0)
        started(self)
        write = self.write
        self.write = lambda data: (writes.append((time.monotonic(), bytes(data))), write(data))[1]
    monkeypatch.setattr(shell_page.DeviceShell, "start", start)
    device.play(first_prompt_s=2.0)
    return writes


def test_it_waits_for_the_prompt_and_what_is_typed_meanwhile_goes_after_it_in_order(qapp, opened, device, slow):
    import time
    tab = opened()
    wait(qapp, lambda: tab.page.term_page.opening, "it does not open")
    tab.type("echo one\r")                                      # (while it opens)
    wait(qapp, lambda: tab.page.term_page.live, "the shell is not there")
    there = time.monotonic()
    tab.type("echo two\r")                                      # (there, before its prompt)
    tab.says("two")
    assert device.setups() == 1 and _typed(device) == ["echo one", "echo two"], device.lines()
    assert "findstr()" in device.lines()[0]
    assert slow and slow[0][0] - there > 1.0, [(round(t - there, 2), d[:20]) for t, d in slow]       # (nothing typed blind)


def test_ctrl_c_before_the_prompt_drops_what_waits(qapp, opened, device, slow):
    tab = opened()
    wait(qapp, lambda: tab.page.term_page.opening, "it does not open")
    tab.type("reboot\r")
    wait(qapp, lambda: tab.page.term_page.live, "the shell is not there")
    tab.type("\x03")
    tab.ready()
    tab.type("echo after\r")
    tab.says("after")
    assert "reboot" not in device.lines()


def test_typed_while_a_lost_shell_opens_again_is_not_sent_later(qapp, opened, device):
    tab = opened().ready()
    wait(qapp, lambda: device.setups() == 1, "no setup line")
    device.play(first_prompt_s=2.0)
    tab.page.term_page.reconnect()                 # (as after a loss: the device is back; not a Restart the user asked for)
    wait(qapp, lambda: tab.page.term_page.opening or not tab.page.term_page.live, "no reopen")
    tab.type("echo late\r")
    wait(qapp, lambda: device.setups() == 2, "no second setup line")
    tab.ready()
    spin(qapp, seconds=0.5)
    assert "echo late" not in device.lines()
    assert any("goes nowhere" in line for line in tab.lines), tab.lines


def test_no_prompt_no_setup_line(qapp, opened, device):
    device.play(prompt="login: ")
    tab = opened()
    tab.says("login:")
    spin(qapp, seconds=1.0)
    assert device.setups() == 0


def test_a_shell_that_ends_at_the_setup_line_shows_what_it_said(qapp, opened, device):
    device.play(setup_exits=True)
    tab = opened()
    tab.says("this shell refuses it", seconds=15)


def test_the_mark_and_a_clean_screen_in_one_piece_keeps_the_prompt(monkeypatch):
    """(The console sent ``nikshbridge-ready\\x1b[H...\\x1b[2J...fake:/ $`` with no line end after the mark: the prompt was cut.)"""
    # (no timers: a parentless stand-in kept alive only by its own timers' lambdas was deleted by them while one of its timers was
    #  being deleted - Qt ended the process in the next test that ran events, CI 19.12.)
    monkeypatch.setattr(shell_page.qtutil, "single_shot", lambda msec, owner, fn: None)
    page = type("P", (), {})()
    shell = type("S", (), {"hidden": [bytearray(), 1e18], "console": True})()
    got = shell_page.ShellPage._unhidden(page, b"echo... \x1b[?25lnikshbridge-ready\x1b[H\x1b[2J\x1b[?25lfake:/ $\x1b[K", shell)
    assert got.endswith(b"fake:/ $\x1b[K") and b"nikshbridge-ready" not in got and shell.hidden is None
    shell = type("S", (), {"hidden": [bytearray(), 1e18], "console": False})()
    got = shell_page.ShellPage._unhidden(page, b"echo...\r\nnikshbridge-ready\r\nfake:/ $ ", shell)
    assert got == b"\r\x1b[Kfake:/ $ "                       # (the prompt takes the first prompt's line again)

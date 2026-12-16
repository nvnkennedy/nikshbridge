"""PowerShell and Command Prompt as administrator: what the new window is told,
and the button that asks for it.  Windows' question is never put: the same
command line runs here without administrator rights and without a window."""
import os
import re
import subprocess

import pytest

from adbcentral.gui import admin_shell

windows = pytest.mark.skipif(os.name != "nt", reason="PowerShell and cmd")


@pytest.fixture(autouse=True)
def system(monkeypatch):
    if os.name != "nt":
        monkeypatch.setattr(admin_shell, "system_folder", lambda: r"C:\Windows\System32")


ENV = {"ANDROID_SERIAL": "adb-R5CT (2)._adb-tls-connect._tcp", "ANDROID_ADB_SERVER_PORT": "5037",
       "SECRET": "not passed on"}


def _run(shell, folder, env, adb, ask):
    """What the window's own command line leaves behind, asked over a pipe."""
    program, parameters = admin_shell.command(shell, str(folder), env, str(adb))
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("ANDROID_", "ADB"))}
    return subprocess.run(f'"{program}" {parameters}', input=ask + "\r\nexit\r\n", text=True,
                          capture_output=True, env=clean, timeout=90, encoding="oem",
                          creationflags=0x08000000).stdout


@windows
@pytest.mark.parametrize("shell", ["powershell", "cmd"])
@pytest.mark.parametrize("name", ["plain", "a & echo BROKEN & rem", "it's $(echo BROKEN) `b;c", "x^y (1) !z!"])
def test_the_window_starts_in_the_folder_with_the_device_and_adb(tmp_path, shell, name):
    folder, tools = tmp_path / name, tmp_path / "tools & more" / "platform-tools"
    folder.mkdir()
    tools.mkdir(parents=True)
    adb = tools / "adb.exe"
    ask = ('"at=$PWD"; "serial=$env:ANDROID_SERIAL"; "secret=$env:SECRET"; "path=$env:PATH"; '
           '"macro=$((Get-Command adb).Definition)"' if shell == "powershell" else
           'echo "at=%CD%"& echo "serial=%ANDROID_SERIAL%"& echo "secret=%SECRET%"& echo "path=%PATH%"& doskey /macros')
    said = _run(shell, folder, ENV, adb, ask)
    lines = [re.sub(r'^"(.*)"$', r"\1", line.strip()) for line in said.splitlines()]
    assert f"at={folder}" in lines, said
    assert f"serial={ENV['ANDROID_SERIAL']}" in lines
    assert "BROKEN" not in [line for line in lines if line]  # (no part of a name ran)
    assert any(line.startswith("path=") and line.endswith(f";{tools}") for line in lines)
    assert any(str(adb) in line and ("macro=" in line or line.startswith("adb=")) for line in lines)
    assert "not passed on" not in said


@pytest.mark.parametrize("shell", ["powershell", "cmd"])
def test_what_could_leave_its_quotes_is_left_out(shell):
    _exe, told = admin_shell.command(shell, 'C:\\a" & calc & "', {
        "ANDROID_SERIAL": 'x" & calc & "', "ANDROID_ADB_SERVER_PORT": "5037\ncalc"}, 'C:\\b" & calc\\adb.exe')
    assert "calc" not in told
    assert told.count('"') == 2


def test_a_quote_of_any_kind_stays_inside_powershells():
    _exe, told = admin_shell.command("powershell", "C:\\a\u2019; calc; \u2018b")
    assert "'C:\\a\u2019\u2019; calc; \u2018\u2018b'" in told


def test_cmd_never_gets_a_path_it_would_change():
    _exe, told = admin_shell.command("cmd", "C:\\100%PATH%", {}, "C:\\%X%\\adb.exe")
    assert "%" not in told


@windows
@pytest.mark.parametrize("shell, inner", [("powershell", r"WindowsPowerShell\v1.0\powershell.exe"),
                                          ("cmd", "cmd.exe")])
def test_a_false_windows_folder_is_never_offered_for_administrator_rights(monkeypatch, tmp_path, shell, inner):
    """Any program of the user can set these variables for NikShBridge."""
    true = admin_shell.command(shell)[0]
    assert os.path.isfile(true) and true.lower().endswith("\\system32\\" + inner.lower())
    wrong = tmp_path / "System32" / inner
    wrong.parent.mkdir(parents=True)
    wrong.write_text("not Windows' own")
    for name in ("SystemRoot", "windir", "SystemDrive", "ComSpec", "PATH"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.chdir(wrong.parent)
    assert admin_shell.command(shell)[0] == true


@windows
def test_without_an_answer_of_windows_nothing_is_offered(monkeypatch):
    import ctypes

    monkeypatch.setattr(ctypes.windll.kernel32, "GetSystemDirectoryW", lambda *_a: 0)
    with pytest.raises(OSError):
        admin_shell.command("cmd")


# ---- the button ------------------------------------------------------------------------
@pytest.fixture
def page(qapp, monkeypatch):
    pytest.importorskip("PySide6")
    from adbcentral.gui.device_tab import _LocalShellWidget

    monkeypatch.setattr(admin_shell, "is_admin", lambda: False)
    made = _LocalShellWidget("cmd", serial="SER1")
    made.said = []
    made.log.connect(made.said.append)
    yield made
    made.close_panel()
    made.deleteLater()


def _until(qapp, done):
    import time

    end = time.monotonic() + 10
    while not done() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    return done()


@pytest.mark.parametrize("error, said", [
    (None, "[OK] Command Prompt opened as administrator"),
    (admin_shell.Declined(), "[INFO] Command Prompt was not opened as administrator"),
    (OSError("blocked by a policy"), "blocked by a policy")])
def test_the_button_asks_once_and_says_what_came_of_it(qapp, page, monkeypatch, tmp_path, error, said):
    asked = []

    def ask(program, parameters):
        asked.append((program, parameters))
        if error is not None:
            raise error

    monkeypatch.setattr(admin_shell, "_ask_windows", ask)
    page._shell_cwd = str(tmp_path)
    page.btn_admin.click()
    assert not page.btn_admin.isEnabled()
    assert _until(qapp, lambda: page.btn_admin.isEnabled())
    assert len(asked) == 1 and str(tmp_path) in asked[0][1] and "SER1" in asked[0][1]
    assert len(page.said) == 1 and said in page.said[0]


def test_a_terminal_that_is_administrator_already_says_so(qapp, monkeypatch):
    from adbcentral.gui.device_tab import _LocalShellWidget

    monkeypatch.setattr(admin_shell, "is_admin", lambda: True)
    page = _LocalShellWidget("powershell")
    assert not page.btn_admin.isEnabled() and "runs as administrator" in page.btn_admin.toolTip()
    page.close_panel()
    page.deleteLater()


def test_the_button_keeps_its_word_and_costs_the_window_no_width(qapp, page):
    """It wraps to the next row: the page needs no more width than without it."""
    page.resize(300, 500)
    page.show()
    qapp.processEvents()
    toolbar = page.btn_admin.parentWidget()
    assert page.btn_admin.isVisible() and page.btn_admin.text() == "Admin"
    assert toolbar.rect().contains(page.btn_admin.geometry())
    with_it = toolbar.minimumSizeHint().width()
    page.btn_admin.hide()
    page._toolbar_row.invalidate()
    assert with_it <= max(toolbar.minimumSizeHint().width(), page.btn_admin.sizeHint().width() + 20)

"""Setting up an SSH server on a Windows PC: every end of the setup says what
happened, a broken install is repaired, and the remote one fits WinRM."""

import json
import os
import shutil
import subprocess
import types

import pytest

from shellcentral import SSHConfig, SSHHandler, cli
from shellcentral.exceptions import SSHConnectionError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETUP_PS1 = os.path.join(ROOT, "shellcentral", "setup_openssh_server.ps1")
POWERSHELL = shutil.which("powershell") if os.name == "nt" else None
needs_powershell = pytest.mark.skipif(not POWERSHELL, reason="needs Windows PowerShell")

# The script's functions run here for real; everything that would change the PC
# is replaced (a function shadows a cmdlet or program of its name), and the
# folders are the test's own.
_HARNESS = r"""
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
# set here: Windows resets %ProgramFiles% at every process start
$env:ProgramFiles = $env:SC_FILES; $env:ProgramData = $env:SC_DATA
if (-not $env:ProgramFiles.StartsWith($env:SC_OWN) -or -not $env:ProgramData.StartsWith($env:SC_OWN)) { throw 'not the test folders' }
$e = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:SC_PS1, [ref]$null, [ref]$e)
foreach ($f in $ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst]}, $false)) {
    Invoke-Expression $f.Extent.Text
}
$PSScriptRootForTest = Split-Path $env:SC_PS1
$script:Log = @(); $script:Result = $null; $script:Service = $env:SC_SERVICE
$Port = 22; $ZipPath = $env:SC_ZIP; $Force = $false; $InstallPip = $false
function Note($t) { $script:Log += $t }
function Write-SetupResult([string[]]$Lines) { $script:Result = $Lines }
function Get-SshdImagePath { if ($script:Service) { return $script:Service } }
function powershell { Note 'install-sshd'; $global:LASTEXITCODE = 1; 'running scripts is disabled on this system' }
function New-Service { param($Name, $DisplayName, $BinaryPathName, $Description, $StartupType)
    Note "New-Service $Name $BinaryPathName"; if ($Name -eq 'sshd') { $script:Service = $BinaryPathName } }
function Set-ServiceProgram($Name, $Exe) { Note "repoint $Name $Exe"; $script:Service = "`"$Exe`"" }
function Get-Service { param($Name) if ($Name -eq 'sshd' -and $script:Service) { [pscustomobject]@{Status = $env:SC_STATUS} } }
function Set-Service { param($Name, $StartupType) Note "Set-Service $StartupType"; if (-not $script:Service) { throw 'Service sshd was not found' } }
function Stop-Service { Note 'Stop-Service' }
function Restart-Service { if ($env:SC_STATUS -ne 'Running') { throw 'restart failed' } }
function Start-Service { throw "Windows could not start the service: logon failure" }
function sc.exe { $global:LASTEXITCODE = 0 }
function icacls.exe { $global:LASTEXITCODE = 0 }
function Add-MachinePath { }
function Get-NetFirewallRule { }
function New-NetFirewallRule { if ($env:SC_FIREWALL) { throw $env:SC_FIREWALL } }
function Test-NetConnection { [pscustomobject]@{TcpTestSucceeded = ($env:SC_STATUS -eq 'Running')} }
$ok = Invoke-SetupAndReport
if ($ok -isnot [bool]) { throw "not one answer: $ok" }
'JSON:' + (ConvertTo-Json -Compress @{result = $script:Result; log = $script:Log})
"""


def _module_path_of_powershell_7(folder) -> str:
    """What Windows PowerShell inherits when PowerShell 7 started it: folders whose
    modules are for version 7, ahead of its own. The commands in them (Get-FileHash,
    Expand-Archive) are then "not recognized"."""
    modules = folder / "PowerShell 7 Modules"
    for name, command in (("Microsoft.PowerShell.Utility", "Get-FileHash"),
                          ("Microsoft.PowerShell.Archive", "Expand-Archive")):
        (modules / name).mkdir(parents=True, exist_ok=True)
        (modules / name / f"{name}.psd1").write_text(
            "@{ ModuleVersion = '7.0.0.0'; PowerShellVersion = '7.0'; "
            f"GUID = '1da87e53-152b-403e-98dc-74d7b4d63d59'; FunctionsToExport = '{command}'; "
            f"CmdletsToExport = '{command}' }}", encoding="utf-8")
    return f"{modules};{os.environ.get('PSModulePath', '')}"


def _run_setup(tmp_path, service="", status="Running", firewall="", zip_path=None):
    """(the result file's fields, what was done) of one setup run."""
    import zipfile
    files = tmp_path / "Program Files"
    data = tmp_path / "ProgramData"
    files.mkdir(exist_ok=True)
    data.mkdir(exist_ok=True)
    if zip_path is None:
        zip_path = tmp_path / "openssh.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            z.writestr("OpenSSH-Win64/sshd.exe", "x")
            z.writestr("OpenSSH-Win64/install-sshd.ps1", "throw 'never run here'")
    harness = tmp_path / "harness.ps1"
    harness.write_text(_HARNESS, encoding="utf-8-sig")
    env = dict(os.environ, SC_PS1=SETUP_PS1, SC_ZIP=str(zip_path), SC_SERVICE=service,
               SC_STATUS=status, SC_FIREWALL=firewall, SC_FILES=str(files),
               SC_DATA=str(data), SC_OWN=str(tmp_path),
               PSModulePath=_module_path_of_powershell_7(tmp_path), TEMP=str(tmp_path), TMP=str(tmp_path))
    proc = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(harness)], capture_output=True, text=True, errors="replace",
        timeout=120, env=env, stdin=subprocess.DEVNULL)
    lines = [l for l in proc.stdout.splitlines() if l.startswith("JSON:")]
    assert lines, proc.stdout + proc.stderr
    got = json.loads(lines[-1][5:])
    return dict(l.split("=", 1) for l in got["result"] or []), got["log"] or []


# ------------------------------------------------------------------ the setup script
@needs_powershell
def test_a_setup_that_breaks_off_says_where_and_why(tmp_path):
    """An error in the install or the service steps ended the script before its
    result file: the window only said "no result yet"."""
    result, _ = _run_setup(tmp_path, zip_path=tmp_path / "missing.zip")
    assert result["status"] == "FAIL"
    assert result["step"] == "Installing OpenSSH Server"
    assert "missing.zip" in result["error"]


@needs_powershell
def test_the_service_is_registered_when_the_install_script_may_not_run(tmp_path):
    """install-sshd.ps1's output and exit code were thrown away; where company
    policy stops scripts there was no service, and no reason either."""
    result, log = _run_setup(tmp_path)
    exe = str(tmp_path / "Program Files" / "OpenSSH" / "sshd.exe")
    assert "install-sshd" in log
    assert any(l.startswith("New-Service sshd") and exe in l for l in log)
    assert result["status"] == "OK", result


@needs_powershell
def test_a_service_whose_program_is_gone_is_repaired(tmp_path):
    result, log = _run_setup(tmp_path, service=f'"{tmp_path}\\gone\\sshd.exe"')
    exe = str(tmp_path / "Program Files" / "OpenSSH" / "sshd.exe")
    assert any(l.startswith("repoint sshd") and exe in l for l in log)
    assert result["status"] == "OK", result


@needs_powershell
def test_a_working_service_is_kept_and_a_disabled_one_enabled(tmp_path):
    exe = tmp_path / "own" / "sshd.exe"
    exe.parent.mkdir()
    exe.write_text("x")
    result, log = _run_setup(tmp_path, service=f'"{exe}"')
    assert result["status"] == "OK" and "install-sshd" not in log
    assert "Set-Service Automatic" in log


@needs_powershell
def test_windows_own_words_are_in_the_result_when_the_service_does_not_start(tmp_path):
    result, _ = _run_setup(tmp_path, status="Stopped")
    assert result["status"] == "FAIL" and result["sshd"] == "Stopped"
    assert result["step"] == "Starting the sshd service"
    assert "logon failure" in result["error"]


@needs_powershell
def test_a_firewall_rule_that_could_not_be_made_is_a_warning(tmp_path):
    result, _ = _run_setup(tmp_path, firewall="rules are managed by your administrator")
    assert result["status"] == "OK"
    assert "managed by your administrator" in result["warning"]


# ------------------------------------------------------------------ starting it
@pytest.mark.parametrize("values, blocked", [
    ({}, ""), ({"EnableScripts": 1, "ExecutionPolicy": "RemoteSigned"}, ""),
    ({"EnableScripts": 1, "ExecutionPolicy": "AllSigned"}, "AllSigned"),
    ({"EnableScripts": 0}, "Restricted")])
def test_a_policy_that_stops_scripts_is_known_before_the_start(values, blocked):
    assert cli.blocking_policy(values) == blocked


@needs_powershell
def test_a_declined_administrator_prompt_is_reported(tmp_path, monkeypatch):
    import tempfile
    started = []
    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
        patch.setattr(tempfile, "tempdir", str(tmp_path))
        patch.setattr(shutil, "copytree", lambda *a, **kw: None)
        patch.setattr(cli.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
        assert cli.launch_setup_server() is True
    assert cli.setup_launch_error() == ""
    launcher = started[0][-1]
    stub = tmp_path / "declined.ps1"
    stub.write_text("function Start-Process { throw 'The operation was canceled by the user.' }\n"
                    + open(launcher, encoding="utf-8-sig").read(), encoding="utf-8-sig")
    subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                    "Bypass", "-File", str(stub)], capture_output=True, timeout=120)
    assert "canceled by the user" in cli.setup_launch_error()


def test_windows_powershell_gets_its_own_module_path(monkeypatch):
    """Started from PowerShell 7, Windows PowerShell inherits that one's modules
    and finds neither its firewall nor its network commands."""
    monkeypatch.setenv("PSModulePath", r"C:\Program Files\PowerShell\7\Modules")
    env = cli._windows_powershell_env()
    assert not [k for k in env if k.upper() == "PSMODULEPATH"] and len(env) > 3
    if os.name == "nt":
        seen = []
        monkeypatch.setattr(cli, "scripts_blocked_by_policy", lambda: "")
        monkeypatch.setattr(cli.subprocess, "call", lambda cmd, env: seen.append(env) or 0)
        assert cli.setup_server_main([]) == 0 and seen == [env]


# ------------------------------------------------------------------ over WinRM
class _LocalProtocol:
    """pywinrm's Protocol with this PC as the remote one: the command runs here
    and reads what is sent to it (only harmless scripts are given to it)."""

    def __init__(self, env=None):
        self.commands, self.sent, self._procs, self._env = [], [], {}, env

    def open_shell(self):
        return "S"

    def run_command(self, shell, command, console_mode_stdin=True):
        assert console_mode_stdin is False, "the input is a pipe, not a console"
        self.commands.append(command)
        self._procs[str(len(self.commands))] = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=self._env)
        return str(len(self.commands))

    def send_command_input(self, shell, cid, data, end=False):
        assert isinstance(data, bytes) and len(data) <= 110000   # WinRM's envelope
        self.sent.append(data)
        self._procs[cid].stdin.write(data)
        self._procs[cid].stdin.flush()
        if end:
            self._procs[cid].stdin.close()

    def get_command_output_raw(self, shell, cid):
        proc = self._procs[cid]
        out, err = proc.stdout.read(), proc.stderr.read()
        return out, err, proc.wait(60), True

    def cleanup_command(self, shell, cid):
        for stream in (self._procs[cid].stdin, self._procs[cid].stdout, self._procs[cid].stderr):
            stream.close()

    def close_shell(self, shell):
        pass


def _local_session(**kw):
    return types.SimpleNamespace(protocol=_LocalProtocol(**kw))


def test_no_remote_command_is_long_or_encoded():
    """WinRM hands the command to cmd.exe, which takes 8191 characters: the install
    was one encoded command of 8667 ("The command line is too long", after the
    whole upload). Antivirus programs also stop long encoded commands. The scripts
    go to PowerShell's standard input, as readable text."""
    from shellcentral import winrm_bootstrap as w
    for command in (w._READ_SCRIPT, w._RECEIVE_ZIP):
        assert len(command) < 600 and "encoded" not in command.lower()
        assert "%" not in command and "|" not in command         # cmd.exe's own
    source = open(w.__file__, encoding="utf-8").read().lower()
    assert "-encodedcommand" not in source and "frombase64string" not in source
    for what, script in w._install_steps(65535):
        script.encode("ascii")


@needs_powershell
def test_a_remote_script_runs_from_standard_input():
    from shellcentral import winrm_bootstrap as w
    session = _local_session()
    script = ("$ErrorActionPreference='Stop'\ntry {\n    if ($true) {\n\n        'DONE:' + (2 * 4)\n"
              "    }\n    throw 'on purpose'\n} catch { 'ERROR:' + $_.Exception.Message }")
    result = w._run_ps(session, script, 60, "A script")
    assert result.std_out.split() == [b"DONE:8", b"ERROR:on", b"purpose"]
    assert session.protocol.commands == [w._READ_SCRIPT]


@needs_powershell
def test_the_package_arrives_byte_for_byte(tmp_path):
    from shellcentral import winrm_bootstrap as w
    (tmp_path / "shellcentral_ossh").mkdir()
    source = tmp_path / "source.zip"
    source.write_bytes(os.urandom(250_000) + bytes(range(256)) + b"\r\n\x1a\x00")
    session = _local_session(env=dict(os.environ, TEMP=str(tmp_path), TMP=str(tmp_path),
                                      PSModulePath=_module_path_of_powershell_7(tmp_path)))
    w._upload_zip(session, "pc", str(source), 60, 96 * 1024, lambda m: None)
    got = tmp_path / "shellcentral_ossh" / "openssh.zip"
    assert got.read_bytes() == source.read_bytes()
    assert len(session.protocol.sent) == 3


def test_a_damaged_upload_and_a_silent_script_are_failures(monkeypatch, tmp_path):
    """A script the remote PC's antivirus stops prints its words to the error
    stream and no answer: they are shown, and the install ends there."""
    from shellcentral import winrm_bootstrap as w
    words = b"This script contains malicious content and has been blocked by your antivirus software."
    monkeypatch.setattr(w._SharedShell, "__init__", lambda self, session: None)
    monkeypatch.setattr(w._SharedShell, "close", lambda self: None)
    monkeypatch.setattr(w._SharedShell, "run", lambda self, *a, **kw: (b"", words, 1))
    source = tmp_path / "a.zip"
    source.write_bytes(b"x")
    with pytest.raises(w.WinRMError, match="blocked by your antivirus"):
        w._upload_zip(None, "pc", str(source), 60, 1000, lambda m: None)
    w, ran = _offline(monkeypatch, tmp_path, lambda *a: b"")
    monkeypatch.setattr(w, "_run_ps", lambda session, script, timeout, what:
                        w._Result(b"", words, 0))
    with pytest.raises(w.WinRMError, match="blocked by your antivirus"):
        w.enable_openssh_via_winrm_offline("pc", "u", "pw", str(tmp_path), transport="basic")


@needs_powershell
def test_every_remote_install_step_parses(tmp_path):
    from shellcentral import winrm_bootstrap as w
    for i, (what, script) in enumerate(w._install_steps(2222)):
        path = tmp_path / f"step{i}.ps1"
        path.write_text(script, encoding="utf-8-sig")
        count = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
             "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
             f"'{path}',[ref]$null,[ref]$e); $e.Count"],
            capture_output=True, text=True, timeout=120).stdout.strip()
        assert count == "0", what


def _offline(monkeypatch, tmp_path, reply, reachable=True):
    from shellcentral import winrm_bootstrap as w
    (tmp_path / "OpenSSH-Win64.zip").write_bytes(b"PK\x05\x06" + b"\0" * 18)
    monkeypatch.setattr(w, "winrm", types.SimpleNamespace(
        Session=lambda *a, **kw: types.SimpleNamespace()))
    monkeypatch.setattr(w, "_winrm_reachable", lambda *a, **kw: reachable)
    monkeypatch.setattr(w, "_smb_copy", lambda *a, **kw: True)
    ran = []

    def run(session, script, timeout, what):
        ran.append(what)
        return w._Result(reply(script, what), b"", 0)
    monkeypatch.setattr(w, "_run_ps", run)
    return w, ran


def test_a_remote_step_that_fails_is_named_and_ends_the_install(monkeypatch, tmp_path):
    def reply(script, what):
        if "Registering" in what:
            return b"ERROR:Access is denied\r\n"
        return b"c3RhZ2U=\r\nDONE:x\r\n" if "Unpacking" in what else b"c3RhZ2U=\r\n"
    w, ran = _offline(monkeypatch, tmp_path, reply)
    with pytest.raises(w.WinRMError) as caught:
        w.enable_openssh_via_winrm_offline("pc", "u", "pw", str(tmp_path), transport="basic")
    assert "Registering" in str(caught.value) and "Access is denied" in str(caught.value)
    assert "Registering" in ran[-1]


def test_a_pc_without_winrm_is_reported_at_once_with_the_way_that_works(monkeypatch, tmp_path):
    w, ran = _offline(monkeypatch, tmp_path, lambda *a: b"", reachable=False)
    with pytest.raises(w.WinRMUnreachableError) as caught:
        w.enable_openssh_via_winrm_offline("pc", "u", "pw", str(tmp_path), transport="basic")
    text = str(caught.value)
    assert "5985" in text and "Remote Desktop" in text and "shellcentral-setup" in text
    assert not ran


# ------------------------------------------------------------------ the failed connection
def _refused(config, open_ports=(3389,)):
    handler = SSHHandler(config, quiet=True)
    handler._port_open = lambda host, port, timeout=3.0: port in open_ports
    return handler


def test_the_hint_names_the_setup_that_needs_no_download():
    handler = _refused(SSHConfig(host="pc", username="u"))
    hint = handler._connection_hint(ConnectionRefusedError(10061, "refused"))
    assert "Add-WindowsCapability" not in hint
    assert "shellcentral-setup" in hint and "install-ssh-remote" in hint
    banner = _refused(SSHConfig(host="pc", username="u"), (22,))._connection_hint(
        OSError("Error reading SSH protocol banner"))
    assert "Add-WindowsCapability" not in banner and "shellcentral-setup" in banner


def test_the_error_says_which_pc_has_no_ssh_server(monkeypatch):
    """Through a jump host that refuses port 22: the PC that needs the SSH server
    is the jump host, and the target was never tried."""
    monkeypatch.setattr(SSHHandler, "_port_open",
                        staticmethod(lambda host, port, timeout=3.0: port == 3389))

    def refuse(self, opener, watch):
        if opener is not None:
            opener()
        raise ConnectionRefusedError(10061, "refused")
    monkeypatch.setattr(SSHHandler, "_attempt_strategies", refuse)
    jump = SSHConfig(host="pc", username="u", password="x", max_retries=1)
    target = SSHConfig(host="10.0.0.9", username="root", password="x", jump_host=jump,
                       max_retries=1)
    with pytest.raises(SSHConnectionError) as caught:
        SSHHandler(target, quiet=True).connect()
    assert caught.value.no_ssh_server_on == "pc"
    assert "jump host" in str(caught.value) and "10.0.0.9 was not tried" in str(caught.value)

    with pytest.raises(SSHConnectionError) as caught:
        SSHHandler(jump, quiet=True).connect()
    assert caught.value.no_ssh_server_on == "pc" and "jump host" not in str(caught.value)


def test_an_unreachable_pc_is_not_said_to_lack_an_ssh_server(monkeypatch):
    monkeypatch.setattr(SSHHandler, "_port_open",
                        staticmethod(lambda host, port, timeout=3.0: False))
    monkeypatch.setattr(SSHHandler, "_attempt_strategies",
                        lambda self, opener, watch: (_ for _ in ()).throw(OSError("no route")))
    with pytest.raises(SSHConnectionError) as caught:
        SSHHandler(SSHConfig(host="pc", username="u", max_retries=1), quiet=True).connect()
    assert caught.value.no_ssh_server_on == ""

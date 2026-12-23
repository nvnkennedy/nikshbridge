"""
WinRM bootstrap: enable an SSH server on a remote Windows host that currently
has *no* SSH (port 22 closed) but *does* have WinRM (port 5985/5986) reachable.

This solves the chicken-and-egg problem: you cannot start sshd over SSH when SSH
is down, but if WinRM is up the script can use it as the bootstrap channel —
install OpenSSH Server, start the service, open the firewall — after which the
normal SSHHandler connects.

Requirements
------------
    pip install pywinrm requests-ntlm     # required deps of shellcentral (NTLM transport)

The connecting account must be a **local administrator** on the target (installing
a Windows capability, creating a service, and adding a firewall rule all need
elevation). Domain accounts use NTLM by default, which works over plain WinRM
without Kerberos setup.
"""

from __future__ import annotations

import time
from typing import Callable, Optional

from .credentials import Secret, mask
from .exceptions import SSHError
from .results import size_and_bytes

# pywinrm is heavy to import (~0.4s, it pulls in its whole transport stack) and is
# only needed for the rare "install OpenSSH over WinRM" feature — so import it
# LAZILY on first use instead of at module load, keeping app startup fast.
winrm = None            # the pywinrm module once loaded, or False if unavailable


def _load_winrm():
    """Import pywinrm on first use. Returns the module, or None if not installed."""
    global winrm
    if winrm is None:
        try:
            import winrm as _w
            winrm = _w
        except Exception:
            winrm = False          # sentinel: tried once, not available
    return winrm or None


class WinRMError(SSHError):
    """A WinRM bootstrap operation failed."""


class WinRMUnreachableError(WinRMError):
    """Nothing answers on the host's WinRM port."""


class WinRMTimeoutError(WinRMError):
    """A remote command did not finish in time and was stopped."""


# How long one remote step may run. pywinrm itself waits for ever: its
# get_command_output() retries the WinRM operation timeout in a loop, so a
# command that never ends (Add-WindowsCapability with Windows Update blocked, a
# service stuck starting) blocked the caller for good — the GUI's install thread,
# or SSHHandler's connect lock during an auto-bootstrap.
# The offline install (unpack the uploaded ZIP, register the service):
COMMAND_TIMEOUT = 600.0
# The online install: Add-WindowsCapability downloads OpenSSH from Windows
# Update or the company's WSUS, which on a slow source takes well over ten
# minutes and still succeeds.
ONLINE_INSTALL_TIMEOUT = 2700.0
# the small steps (probe the architecture, make a folder) are quick when
# anything works at all
_STEP_TIMEOUT = 120.0


def _require_transport_deps(transport: str) -> None:
    """Fail with a clear message if the chosen WinRM transport's optional
    dependency is missing, instead of a confusing error from deep inside pywinrm.
    NTLM (the default) needs ``requests_ntlm``; CredSSP needs ``requests_credssp``."""
    mod = {"ntlm": "requests_ntlm", "credssp": "requests_credssp"}.get(transport)
    if not mod:
        return
    try:
        __import__(mod)
    except Exception:
        pip_name = mod.replace("_", "-")
        raise WinRMError(
            f"WinRM '{transport}' transport needs the '{mod}' package. "
            f"Install it with:  pip install {pip_name}")


# PowerShell that idempotently enables OpenSSH Server. {extra} is an optional
# block (e.g. setting the default shell). Designed to be safe to re-run.
_ENABLE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {{
    $cap = Get-WindowsCapability -Online | Where-Object {{ $_.Name -like 'OpenSSH.Server*' }}
    if ($cap -and $cap.State -ne 'Installed') {{
        Add-WindowsCapability -Online -Name $cap.Name | Out-Null
    }}
    $sshdCfg = Join-Path $env:ProgramData 'ssh\sshd_config'
    if (Test-Path $sshdCfg) {{
        # exactly ONE Port line, ahead of any Match block: drop every existing one
        # (commented or live) first, so re-running never leaves duplicates
        $cfgLines = @(Get-Content $sshdCfg | Where-Object {{ $_ -notmatch '^\s*#?\s*Port\s+\d+' }})
        Set-Content -Path $sshdCfg -Value (@('Port {ssh_port}') + $cfgLines) -Encoding ascii
    }}
    Set-Service -Name sshd -StartupType Automatic
    try {{ Restart-Service sshd -ErrorAction Stop }} catch {{ Start-Service sshd }}
    if (-not (Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue)) {{
        New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (sshd)' `
            -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort {ssh_port} | Out-Null
    }} else {{
        # the rule already exists (normally for 22): point it at the port sshd uses now
        Set-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -LocalPort {ssh_port} -Enabled True -ErrorAction SilentlyContinue
    }}
    {extra}
    'STATUS:' + (Get-Service sshd).Status
}} catch {{
    'ERROR:' + $_.Exception.Message
}}
"""

_SET_PS_DEFAULT = (
    r"New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell "
    r"-Value 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' "
    r"-PropertyType String -Force | Out-Null"
)


def enable_openssh_via_winrm(
    host: str,
    username: str,
    password,
    *,
    domain: Optional[str] = None,
    winrm_port: int = 5985,
    use_ssl: bool = False,
    verify_ssl: bool = True,
    transport: str = "ntlm",
    ssh_port: int = 22,
    set_powershell_default: bool = False,
    log: Optional[Callable[[str], None]] = None,
    command_timeout: float = ONLINE_INSTALL_TIMEOUT,
) -> dict:
    """
    Connect over WinRM and enable OpenSSH Server on *host*.

    With ``use_ssl`` the server certificate is validated unless ``verify_ssl``
    is False (only for a self-signed lab listener: without validation an
    attacker on the path can read the administrator credentials).

    The remote script is stopped if it runs longer than ``command_timeout``
    seconds, 45 minutes by default (Add-WindowsCapability can wait for ever for
    a blocked Windows Update, and takes a long time from a slow WSUS).

    :returns: dict with keys ``ok``, ``status``, ``stdout``, ``stderr``.
    :raises WinRMError: if pywinrm is missing or the WinRM call fails
        (:class:`WinRMTimeoutError` when it ran out of time).
    """
    if _load_winrm() is None:
        raise WinRMError(
            "WinRM bootstrap needs pywinrm. Install it with: pip install pywinrm"
        )
    _require_transport_deps(transport)

    raw_pw = password.reveal() if isinstance(password, Secret) else password
    login = f"{domain}\\{username}" if domain else username
    scheme = "https" if use_ssl else "http"
    endpoint = f"{scheme}://{host}:{winrm_port}/wsman"

    def _log(msg: str):
        if log:
            log(mask(msg, password if isinstance(password, Secret) else Secret(raw_pw)))

    _log(f"WinRM -> {endpoint} as {login} (transport={transport})")

    try:
        session = winrm.Session(
            endpoint,
            auth=(login, raw_pw),
            transport=transport,
            server_cert_validation="validate" if verify_ssl else "ignore",
        )
        extra = _SET_PS_DEFAULT if set_powershell_default else ""
        script = _ENABLE_SCRIPT.format(ssh_port=ssh_port, extra=extra)
        result = _run_ps(session, script, command_timeout,
                         f"Enabling OpenSSH Server on {host}")
    except WinRMTimeoutError as exc:
        _log(f"WinRM bootstrap FAILED: {exc}")
        raise WinRMTimeoutError(
            f"{exc} Add-WindowsCapability waits for Windows Update (or a "
            f"capability source), which locked-down networks block; the offline "
            f"install (nikshbridge ssh install-ssh-remote) needs neither. If the source "
            f"is only slow, give it longer: enable_openssh_via_winrm(..., "
            f"command_timeout=SECONDS).") from None
    except WinRMError:
        raise
    except Exception as exc:  # pragma: no cover - needs a live host
        raise WinRMError(f"WinRM connection/exec to {host} failed: {exc}") from exc

    out = (result.std_out or b"").decode("utf-8", errors="replace").strip()
    err = (result.std_err or b"").decode("utf-8", errors="replace").strip()
    ok = result.status_code == 0 and "STATUS:" in out and "ERROR:" not in out
    status = ""
    for line in out.splitlines():
        if line.startswith("STATUS:"):
            status = line.split(":", 1)[1].strip()
        if line.startswith("ERROR:"):
            err = (err + "\n" + line).strip()
            ok = False

    _log(f"WinRM bootstrap {'OK' if ok else 'FAILED'} (sshd status: {status or 'n/a'})")
    if not ok:
        raise WinRMError(
            f"OpenSSH Server enable on {host} did not succeed. "
            f"stdout: {out[:400]} stderr: {err[:400]} "
            f"(is the account a local admin? is the OpenSSH.Server capability "
            f"source/Windows Update reachable?)"
        )
    return {"ok": ok, "status": status, "stdout": out, "stderr": err}


def winrm_available() -> bool:
    return _load_winrm() is not None


# What runs on the remote PC. The scripts are not on the command line: WinRM
# hands that to cmd.exe, which takes 8191 characters, and encoded ones are
# unreadable to whoever looks at that PC's logs, and to its antivirus. They go
# to PowerShell's standard input as plain text, the package as plain bytes.
_READ_SCRIPT = "powershell -NoProfile -NonInteractive -Command -"
_RECEIVE_ZIP = (
    "powershell -NoProfile -NonInteractive -Command \"$ErrorActionPreference='Stop'; "
    "$p = Join-Path $env:TEMP 'shellcentral_ossh\\openssh.zip'; "
    "$f = [IO.File]::Create($p); "
    "try { [Console]::OpenStandardInput().CopyTo($f); $f.Position = 0; "
    "$h = [Security.Cryptography.SHA256]::Create().ComputeHash($f) } finally { $f.Close() }; "
    "'SHA256:' + [BitConverter]::ToString($h).Replace('-', '')\"")
# bytes per Send: in base64 they must fit pywinrm's envelope (150 KB)
_SEND_SIZE = 96 * 1024


class _SharedShell:
    """One WinRM shell for one or more commands that read their standard input."""

    def __init__(self, session):
        self._protocol = session.protocol
        self._shell_id = self._protocol.open_shell()

    def run_ps(self, script: str, *, timeout: Optional[float] = None,
               what: str = "The remote command"):
        """Run a PowerShell script; returns ``(stdout, stderr, status_code)``.
        With *timeout*, a script still running after that many seconds is
        stopped and :class:`WinRMTimeoutError` raised (*what* names it)."""
        # The blank line ends the last block: without it Windows PowerShell
        # runs nothing, and says nothing.
        text = (script.strip() + "\n\n").encode("ascii")
        return self.run(_READ_SCRIPT, [text], timeout=timeout, what=what)

    def run(self, command: str, pieces, *, timeout: Optional[float] = None,
            what: str = "The remote command"):
        """Run *command* with the byte strings *pieces* as its standard input."""
        command_id = self._protocol.run_command(self._shell_id, command,
                                                console_mode_stdin=False)
        try:
            held = None                     # the last one also closes the input
            for piece in pieces:
                if held is not None:
                    self._protocol.send_command_input(self._shell_id, command_id, held)
                held = piece
            self._protocol.send_command_input(self._shell_id, command_id, held or b"",
                                              end=True)
            if timeout is None:
                return self._protocol.get_command_output(self._shell_id, command_id)
            return _receive(self._protocol, self._shell_id, command_id,
                            timeout, what)
        finally:
            # signals "terminate", which also stops a command we gave up on
            try:
                self._protocol.cleanup_command(self._shell_id, command_id)
            except Exception:
                pass

    def close(self) -> None:
        try:
            self._protocol.close_shell(self._shell_id)
        except Exception:
            pass


def _receive(protocol, shell_id, command_id, timeout: float, what: str):
    """A command's ``(stdout, stderr, status_code)``, given up on after
    *timeout* seconds. One WinRM Receive waits at most the operation timeout
    (20 s by default) for output, so the deadline is checked at least that often."""
    receive = (getattr(protocol, "get_command_output_raw", None)       # pywinrm 0.5
               or getattr(protocol, "_raw_get_command_output", None))  # 0.4
    if receive is None:         # no single-Receive call to drive: wait as pywinrm does
        return protocol.get_command_output(shell_id, command_id)
    from winrm.exceptions import WinRMOperationTimeoutError
    deadline = time.monotonic() + timeout
    out, err = [], []
    while True:
        try:
            stdout, stderr, code, done = receive(shell_id, command_id)
        except WinRMOperationTimeoutError:
            stdout, stderr, code, done = b"", b"", -1, False    # still running
        out.append(stdout)
        err.append(stderr)
        if done:
            return b"".join(out), b"".join(err), code
        if time.monotonic() >= deadline:
            raise WinRMTimeoutError(
                f"{what} did not finish within {timeout:g} s, so it was stopped.")


class _Result:
    """A remote PowerShell call's outcome (the fields of pywinrm's Response)."""

    def __init__(self, std_out: bytes, std_err: bytes, status_code: int):
        self.std_out, self.std_err, self.status_code = std_out, std_err, status_code


def _run_ps(session, script: str, timeout: float, what: str) -> _Result:
    """``session.run_ps(script)`` with a deadline: the same open shell / run /
    receive / clean up / close shell, but a script that runs longer than
    *timeout* seconds is stopped (the shell is closed) and
    :class:`WinRMTimeoutError` raised instead of waiting for ever."""
    shell = _SharedShell(session)
    try:
        out, err, code = shell.run_ps(script, timeout=timeout, what=what)
    finally:
        shell.close()
    return _Result(out, _plain_error(session, err), code)


def _plain_error(session, err: bytes) -> bytes:
    """PowerShell's error stream as text (it may come as CLIXML)."""
    clean = getattr(session, "_clean_error_msg", None)
    if err and clean is not None:
        try:
            return clean(err)
        except Exception:
            pass
    return err


def _said(err: Optional[bytes], code) -> str:
    """The remote PC's own words for a command that gave no answer."""
    text = " ".join((err or b"").decode("utf-8", "replace").split())
    return text[:600] or f"The remote PC gave no answer (exit code {code})."


def _upload_zip(session, host: str, zip_path: str, timeout: float, size: int, log) -> None:
    """Send the package to the staging folder through WinRM, and compare it."""
    import hashlib
    with open(zip_path, "rb") as fh:
        data = fh.read()
    pieces = [data[i:i + size] for i in range(0, len(data), size)]

    def told():
        for n, piece in enumerate(pieces, 1):
            if n == 1 or n % 10 == 0 or n == len(pieces):
                log(f"  uploading {n}/{len(pieces)}")
            yield piece
    shell = _SharedShell(session)
    try:
        out, err, code = shell.run(_RECEIVE_ZIP, told(), timeout=timeout,
                                   what=f"Uploading OpenSSH to {host}")
    finally:
        shell.close()
    for line in (out or b"").decode("utf-8", "replace").split():
        if line.startswith("SHA256:"):
            if line[7:].upper() != hashlib.sha256(data).hexdigest().upper():
                raise WinRMError(f"The upload to {host} arrived damaged. Try again.")
            return
    raise WinRMError(f"The upload to {host} failed: {_said(_plain_error(session, err), code)}")


def _smb_copy(host, login, password, local_path, remote_winpath, log) -> bool:
    """Copy a file to the remote host's admin share (C$) over SMB, authenticating
    with `net use`. Much faster than the upload through WinRM. Returns True on success,
    False if SMB isn't usable (so the caller falls back). Windows only."""
    import os
    import shutil
    import subprocess
    if os.name != "nt":
        return False
    if not password:
        # no password -> can't authenticate to the admin share; let the caller
        # fall back to the (slower) WinRM upload instead of crashing.
        return False
    # remote_winpath is like 'C:\\Windows\\Temp\\shellcentral_ossh\\openssh.zip'
    drive, rest = remote_winpath.split(":", 1)
    unc = rf"\\{host}\{drive}${rest}"                      # \\host\C$\Windows\...
    ipc = rf"\\{host}\IPC$"
    creationflags = 0x08000000                             # CREATE_NO_WINDOW
    try:
        subprocess.run(["net", "use", ipc, "/delete", "/y"],
                       capture_output=True, creationflags=creationflags)
    except Exception:
        pass
    # Pass the password on STDIN (net use ... *) rather than on the command line,
    # so it never appears in a process listing. `*` makes net use prompt for it
    # and read the answer from our piped stdin.
    r = subprocess.run(["net", "use", ipc, "*", "/user:" + login],
                       input=password + "\r\n",
                       capture_output=True, text=True, timeout=30,
                       creationflags=creationflags)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "net use failed").strip()[:160])
    try:
        os.makedirs(os.path.dirname(unc), exist_ok=True)
        shutil.copyfile(local_path, unc)
        log("  copied OpenSSH to the remote host over SMB (fast path)")
        return True
    finally:
        try:
            subprocess.run(["net", "use", ipc, "/delete", "/y"],
                           capture_output=True, creationflags=creationflags)
        except Exception:
            pass


# Make the staging folder and say where it is. The path is sent as base64 of
# its UTF-8 bytes: WinRM returns console output in the remote OEM code page, so
# a plain path with a "Müller" in it came back as "M?ller".
_STAGE = (
    r"$d=Join-Path $env:TEMP 'shellcentral_ossh';"
    r"New-Item -ItemType Directory -Force -Path $d|Out-Null;"
    r"[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($d))")


def _stage_path(output: Optional[bytes]) -> Optional[str]:
    """The staging folder from _STAGE's output, or None if it cannot be read."""
    import base64
    import binascii
    lines = (output or b"").decode("ascii", "replace").split()
    try:
        return base64.b64decode(lines[-1], validate=True).decode("utf-8") or None
    except (IndexError, ValueError, binascii.Error):
        return None


# The offline install from the uploaded ZIP (no Add-WindowsCapability, no Windows
# Update), in steps, so that a failure names its step. Each answers "ERROR:<text>",
# or "DONE:" / "STATUS:" and what it did. Re-running repairs a half-finished install. The ZIP's path is
# built on the remote side, the same way the upload built it, so no path (with
# an account name in it) makes the round trip through Python.
_STEP_HEAD = r"""
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
function SshdExe {
    $p = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\sshd' -Name ImagePath -ErrorAction SilentlyContinue).ImagePath
    if ($p -match '^\s*"([^"]+)"') { $p = $Matches[1] } elseif ($p -match '^\s*(.+?\.exe)(\s|$)') { $p = $Matches[1] }
    if ($p) { $p = [Environment]::ExpandEnvironmentVariables($p); if (Test-Path -LiteralPath $p) { $p } }
}
function Run([scriptblock]$c) {
    $ErrorActionPreference='Continue'; ((& $c 2>&1 | ForEach-Object { "$_" }) -join ' ').Trim()
}
$dest = Join-Path $env:ProgramFiles 'OpenSSH'
try {
"""
_STEP_TAIL = r"""
} catch { 'ERROR:' + $_.Exception.Message }
"""

# a service alone is not enough: one whose program is gone is repaired
_UNPACK = r"""
    if (SshdExe) { 'DONE:already there' } else {
        $zip = Join-Path $env:TEMP 'shellcentral_ossh\openssh.zip'
        $ex = Join-Path $env:TEMP 'shellcentral_ossh_x'
        if (Test-Path $ex) { Remove-Item $ex -Recurse -Force }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $ex)
        $src = Get-ChildItem $ex -Directory | Select-Object -First 1
        if (-not $src) { $src = Get-Item $ex }
        Get-Service sshd, ssh-agent -ErrorAction SilentlyContinue | Stop-Service -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path $dest)) { New-Item -ItemType Directory -Path $dest | Out-Null }
        Copy-Item (Join-Path $src.FullName '*') $dest -Recurse -Force
        Remove-Item $ex -Recurse -Force -ErrorAction SilentlyContinue
        'DONE:unpacked'
    }
"""
# install-sshd.ps1 is a script file, which a company's policy may stop: the
# service is made here if it is missing afterwards
_REGISTER = r"""
    if (-not (SshdExe)) {
        $exe = Join-Path $dest 'sshd.exe'
        if (-not (Test-Path $exe)) { throw "sshd.exe is missing in $dest" }
        $inst = Join-Path $dest 'install-sshd.ps1'
        if (Test-Path $inst) {
            $said = Run { powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $inst }
            if ($LASTEXITCODE -ne 0) { 'NOTE:install-sshd.ps1: ' + $said }
        }
        if (-not (SshdExe)) {
            $svc = Get-CimInstance Win32_Service -Filter "Name='sshd'"
            if ($svc) {
                $r = Invoke-CimMethod -InputObject $svc -MethodName Change -Arguments @{PathName="`"$exe`""}
                if ($r.ReturnValue -ne 0) { throw "the sshd service could not be changed ($($r.ReturnValue))" }
            } else {
                New-Service -Name sshd -DisplayName 'OpenSSH SSH Server' -BinaryPathName "`"$exe`"" -StartupType Automatic | Out-Null
            }
            $null = Run { sc.exe privs sshd SeAssignPrimaryTokenPrivilege/SeTcbPrivilege/SeBackupPrivilege/SeRestorePrivilege/SeImpersonatePrivilege }
        }
    }
    'DONE:registered'
"""
# without host keys, and tight permissions on them, sshd refuses to start or
# drops the handshake; exactly ONE Port line, ahead of any Match block
_CONFIGURE = r"""
    $dest = Split-Path (SshdExe) -Parent
    $kg = Join-Path $dest 'ssh-keygen.exe'
    $data = Join-Path $env:ProgramData 'ssh'
    if ((-not (Test-Path (Join-Path $data 'ssh_host_ed25519_key'))) -and (Test-Path $kg)) {
        $said = Run { & $kg -A }
        if ($LASTEXITCODE -ne 0) { throw "ssh-keygen: $said" }
    }
    $fixed = $false
    $fp = Join-Path $dest 'FixHostFilePermissions.ps1'
    if (Test-Path $fp) { try { $ConfirmPreference='None'; & $fp -Confirm:$false | Out-Null; $fixed = $true } catch {} }
    if (-not $fixed) {
        foreach ($k in @(Get-ChildItem (Join-Path $data 'ssh_host_*_key') -ErrorAction SilentlyContinue)) {
            $f = $k.FullName
            $null = Run { icacls.exe $f /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' }
        }
    }
    $cfg = Join-Path $data 'sshd_config'
    if (Test-Path $cfg) {
        $cfgLines = @(Get-Content $cfg | Where-Object { $_ -notmatch '^\s*#?\s*Port\s+\d+' })
        Set-Content -Path $cfg -Value (@('Port @PORT@') + $cfgLines) -Encoding ascii
    }
    'DONE:configured'
"""
_OPEN_FIREWALL = r"""
    $n = 'OpenSSH-Server-In-TCP'
    if (-not (Get-NetFirewallRule -Name $n -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -Name $n -DisplayName 'OpenSSH Server (sshd)' `
            -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort @PORT@ -Profile Any | Out-Null
    } else {
        # also re-point an existing rule (normally for 22) at the chosen port
        Set-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -LocalPort @PORT@ -Enabled True -Profile Any
    }
    'DONE:firewall'
"""
_START = r"""
    Set-Service -Name sshd -StartupType Automatic
    # restart every run so a changed listen-Port (sshd_config above) takes effect
    try { Restart-Service sshd -ErrorAction Stop } catch {
        try { Start-Service sshd -ErrorAction Stop } catch {
            $why = $_.Exception.Message; $exe = SshdExe
            if ($exe) { $said = Run { & $exe -t }; if ($said) { $why += " sshd says: $said" } }
            throw $why
        }
    }
    Remove-Item (Join-Path $env:TEMP 'shellcentral_ossh') -Recurse -Force -ErrorAction SilentlyContinue
    'STATUS:' + (Get-Service sshd).Status
"""


def _install_steps(ssh_port: int) -> list:
    """``[(what it does, its PowerShell)]`` of the offline install, in order."""
    return [(what, _STEP_HEAD + body.replace("@PORT@", str(int(ssh_port))) + _STEP_TAIL)
            for what, body in (("Unpacking OpenSSH", _UNPACK),
                               ("Registering the sshd service", _REGISTER),
                               ("Preparing the host keys and the port", _CONFIGURE),
                               ("Opening the firewall", _OPEN_FIREWALL),
                               ("Starting the sshd service", _START))]


def _winrm_reachable(host: str, port: int, timeout: float = 5.0) -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def enable_openssh_via_winrm_offline(
    host: str,
    username: str,
    password,
    openssh_dir: str,
    *,
    domain: Optional[str] = None,
    winrm_port: int = 5985,
    use_ssl: bool = False,
    verify_ssl: bool = True,
    transport: str = "ntlm",
    ssh_port: int = 22,
    chunk: int = _SEND_SIZE,
    log: Optional[Callable[[str], None]] = None,
    command_timeout: float = COMMAND_TIMEOUT,
) -> dict:
    """
    Install OpenSSH Server on a remote Windows host **fully offline, over WinRM**,
    by uploading the bundled OpenSSH ZIP and extracting/installing it remotely. For locked-down networks where Add-WindowsCapability/Windows
    Update is blocked — the chicken-and-egg solved without any downloads.

    ``openssh_dir`` is the folder holding the bundled ZIPs (OpenSSH-ARM64.zip /
    -Win64 / -Win32); the matching one is chosen from the *remote* CPU arch.
    The connecting account must be a local admin on the target, and WinRM
    (5985/5986) must be reachable. Returns ``{ok, status, stdout, stderr}``.
    The install script is stopped after ``command_timeout`` seconds, each
    smaller step (a probe, the upload) after at most two minutes;
    :class:`WinRMTimeoutError` says which one ran out of time.
    """
    import os

    step = min(command_timeout, _STEP_TIMEOUT)

    if _load_winrm() is None:
        raise WinRMError("WinRM bootstrap needs pywinrm: pip install pywinrm")
    _require_transport_deps(transport)

    raw_pw = password.reveal() if isinstance(password, Secret) else password
    login = f"{domain}\\{username}" if domain else username
    scheme = "https" if use_ssl else "http"
    endpoint = f"{scheme}://{host}:{winrm_port}/wsman"

    # (pywinrm waits half a minute and more for a port nobody answers)
    if not _winrm_reachable(host, winrm_port):
        raise WinRMUnreachableError(
            f"WinRM is not reachable on {host} (port {winrm_port}), so the SSH server "
            f"cannot be installed from here. Connect to {host} with Remote Desktop and "
            f"run `nikshbridge ssh setup-server` there.")

    _secret = password if isinstance(password, Secret) else Secret(raw_pw)

    def _log(msg: str):
        if log:
            log(mask(msg, _secret))

    try:
        session = winrm.Session(
            endpoint, auth=(login, raw_pw), transport=transport,
            server_cert_validation="validate" if verify_ssl else "ignore")

        # pick the ZIP that matches the REMOTE machine's architecture
        ra = _run_ps(
            session,
            "[System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()",
            step, f"Asking {host} for its CPU architecture")
        arch = (ra.std_out or b"").decode("utf-8", "replace").strip()
        name = {"Arm64": "OpenSSH-ARM64.zip", "X64": "OpenSSH-Win64.zip",
                "X86": "OpenSSH-Win32.zip"}.get(arch, "OpenSSH-Win64.zip")
        zip_path = os.path.join(openssh_dir, name)
        if not os.path.exists(zip_path):
            raise WinRMError(f"Bundled OpenSSH ZIP not found: {zip_path}")
        _log(f"WinRM -> {endpoint} as {login}; remote arch {arch or '?'} -> {name}")

        # Prepare the staging folder (%TEMP%\shellcentral_ossh) and learn where it
        # is, for the admin-share copy.
        rt = _run_ps(session, _STAGE, step, f"Preparing a staging folder on {host}")
        remote_temp = _stage_path(rt.std_out)

        used_smb = False
        # --- fast path: copy the ZIP over the admin share (SMB) -------------- #
        if remote_temp is None:
            _log("  the remote staging folder was not reported; uploading over WinRM")
        else:
            try:
                used_smb = _smb_copy(host, login, raw_pw, zip_path,
                                     remote_temp + r"\openssh.zip", _log)
            except Exception as exc:
                _log(f"  SMB copy unavailable ({exc}); falling back to WinRM upload")

        if not used_smb:
            _log(f"Uploading OpenSSH over WinRM "
                 f"({size_and_bytes(os.path.getsize(zip_path))})…")
            _upload_zip(session, host, zip_path, step, chunk, _log)

        _log("Transfer done — extracting + installing on the remote host…")
        deadline = time.monotonic() + command_timeout
        for what, script in _install_steps(ssh_port):
            _log(f"  {what}…")
            try:
                result = _run_ps(session, script, max(deadline - time.monotonic(), 0.1),
                                 f"Installing OpenSSH Server on {host} ({what})")
            except WinRMTimeoutError as exc:
                raise WinRMTimeoutError(
                    f"{exc} To wait longer, pass command_timeout=SECONDS "
                    f"(nikshbridge ssh install-ssh-remote --timeout SECONDS).") from None
            said = (result.std_out or b"").decode("utf-8", "replace").strip()
            lines = said.splitlines()
            for line in lines:
                if line.startswith("NOTE:"):
                    _log("  " + line[5:])
            failed = [line[6:] for line in lines if line.startswith("ERROR:")]
            if not failed and not any(l.startswith(("DONE:", "STATUS:")) for l in lines):
                failed = [_said(result.std_err, result.status_code)]   # it never ran
            if failed and what == "Opening the firewall":
                # sshd works without it; other PCs may not reach it
                _log(f"  The firewall rule was not set: {failed[0][:300]}")
            elif failed:
                _log(f"Remote OpenSSH install FAILED: {what}")
                raise WinRMError(f"The install on {host} failed at: {what}. {failed[0][:600]}")
    except WinRMError:
        raise
    except Exception as exc:
        raise WinRMError(f"WinRM connection/exec to {host} failed: {exc}") from exc

    out = (result.std_out or b"").decode("utf-8", "replace").strip()
    err = (result.std_err or b"").decode("utf-8", "replace").strip()
    status = ""
    ok = False
    for line in out.splitlines():
        if line.startswith("STATUS:"):
            status = line.split(":", 1)[1].strip()
            ok = status.lower() == "running"
    _log(f"Remote OpenSSH install {'OK' if ok else 'FAILED'} (sshd: {status or 'n/a'})")
    if not ok:
        raise WinRMError(f"Remote install on {host} did not succeed. "
                         f"out: {out[:300]} err: {err[:300]}")
    return {"ok": ok, "status": status, "stdout": out, "stderr": err}

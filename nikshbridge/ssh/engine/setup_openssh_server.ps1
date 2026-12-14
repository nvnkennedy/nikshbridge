<#
.SYNOPSIS
    One-shot OpenSSH Server setup for a Windows machine, fully OFFLINE.
    Installs from the OpenSSH ZIP bundled with the shellcentral package
    (chosen by CPU architecture), starts sshd, opens the firewall, and
    optionally pip-installs the package. Self-elevates to Administrator.

.DESCRIPTION
    No Windows Update / Features-on-Demand and no internet required - this
    avoids the Add-WindowsCapability hang on locked-down corporate networks.
    The matching ZIP (ARM64 / Win64 / Win32) ships inside the package under
    .\openssh\ next to this script.

.PARAMETER InstallPip
    Also run `pip install -U shellcentral` (needs Python+pip on PATH).

.PARAMETER Port
    SSH port to open in the firewall (default 22).

.PARAMETER ZipPath
    Use a specific OpenSSH ZIP instead of the bundled one (override).

.PARAMETER Force
    Reinstall even if sshd already exists.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup_openssh_server.ps1
.EXAMPLE
    shellcentral-setup --InstallPip
#>

param(
    [switch]$InstallPip,
    [int]$Port = 22,
    [string]$ZipPath,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# Started from PowerShell 7, Windows PowerShell inherits that one's module folders
# and does not find its own firewall and network commands: take Windows' own.
if ($PSVersionTable.PSVersion.Major -le 5) {
    $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
}

# --- 1. Self-elevate to Administrator -------------------------------------- #
$isAdmin = ([Security.Principal.WindowsPrincipal]`
    [Security.Principal.WindowsIdentity]::GetCurrent()`
    ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    Write-Host "Elevating to Administrator..." -ForegroundColor Yellow
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Port $Port"
    if ($InstallPip) { $argList += " -InstallPip" }
    if ($Force)      { $argList += " -Force" }
    if ($ZipPath)    { $argList += " -ZipPath `"$ZipPath`"" }
    try { Start-Process powershell -Verb RunAs -ArgumentList $argList }
    catch { Write-Host "The setup did not start: $($_.Exception.Message)" -ForegroundColor Red; exit 1 }
    exit
}

Write-Host "=== OpenSSH Server setup (Administrator, offline) ===" -ForegroundColor Cyan

# What the result says: the step under way, and what went wrong in it.
$script:Step = 'Preparing'
$script:Problem = ''
$script:Warnings = @()

function Set-Step([string]$Name) {
    $script:Step = $Name
    Write-Host "$Name..."
}

function Add-SetupWarning([string]$Text) {
    $script:Warnings += $Text
    Write-Warning $Text
}

function Invoke-Program([scriptblock]$Command) {
    # A program's whole output as text; its exit code is in $LASTEXITCODE. Under
    # 'Stop' Windows PowerShell 5.1 turns a program's first stderr line into an
    # error that ends the script.
    $before = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { return ((& $Command 2>&1 | ForEach-Object { "$_" }) -join ' ').Trim() }
    finally { $ErrorActionPreference = $before }
}

# --- The sshd service ------------------------------------------------------ #
function Get-SshdImagePath {
    $key = 'HKLM:\SYSTEM\CurrentControlSet\Services\sshd'
    $item = Get-ItemProperty -LiteralPath $key -Name ImagePath -ErrorAction SilentlyContinue
    if ($item) { return [string]$item.ImagePath }
}

function Get-SshdExe {
    # The service's program, if there is a service and its program is there. A
    # service alone is no working server: its folder may be gone.
    $path = Get-SshdImagePath
    if (-not $path) { return $null }
    if ($path -match '^\s*"([^"]+)"') { $path = $Matches[1] }
    elseif ($path -match '^\s*(.+?\.exe)(\s|$)') { $path = $Matches[1] }
    $path = [Environment]::ExpandEnvironmentVariables($path)
    # (a 32-bit PowerShell sees Windows' own OpenSSH under Sysnative only)
    foreach ($exe in @($path, ($path -replace '\\system32\\', '\Sysnative\'))) {
        if (Test-Path -LiteralPath $exe) { return $exe }
    }
    return $null
}

function Set-ServiceProgram([string]$Name, [string]$Exe) {
    $svc = Get-CimInstance Win32_Service -Filter "Name='$Name'"
    $done = Invoke-CimMethod -InputObject $svc -MethodName Change -Arguments @{ PathName = "`"$Exe`"" }
    if ($done.ReturnValue -ne 0) {
        throw "the $Name service could not be pointed at $Exe (Win32_Service.Change: $($done.ReturnValue))"
    }
}

function Register-Sshd([string]$Dir) {
    # OpenSSH's own install script first: it also sets the event log and the
    # folder permissions. It is a script file, which a company's policy may stop,
    # so its outcome is looked at, and the service is made here if it is missing.
    $exe = Join-Path $Dir 'sshd.exe'
    if (-not (Test-Path -LiteralPath $exe)) { throw "sshd.exe is missing in $Dir" }
    $installer = Join-Path $Dir 'install-sshd.ps1'
    if (Test-Path -LiteralPath $installer) {
        $said = Invoke-Program { powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $installer }
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  install-sshd.ps1 did not finish ($said). Registering the service directly." -ForegroundColor Yellow
        }
    }
    if (Get-SshdExe) { return }
    if (Get-Service -Name sshd -ErrorAction SilentlyContinue) {
        Set-ServiceProgram 'sshd' $exe
    }
    else {
        New-Service -Name sshd -DisplayName 'OpenSSH SSH Server' -BinaryPathName "`"$exe`"" `
            -Description 'SSH protocol based service to provide secure encrypted communications between two untrusted hosts over an insecure network.' `
            -StartupType Automatic | Out-Null
    }
    $said = Invoke-Program { sc.exe privs sshd SeAssignPrimaryTokenPrivilege/SeTcbPrivilege/SeBackupPrivilege/SeRestorePrivilege/SeImpersonatePrivilege }
    if ($LASTEXITCODE -ne 0) { Add-SetupWarning "The sshd service's privileges were not set: $said" }
}

function Protect-HostKeys([string]$Dir) {
    # sshd refuses private keys that others can read.
    $script = Join-Path $Dir 'FixHostFilePermissions.ps1'
    if (Test-Path -LiteralPath $script) {
        try {
            # in-session: `powershell -File ... -Confirm:$false` passes "$false" as a STRING
            $ConfirmPreference = 'None'
            & $script -Confirm:$false | Out-Null
            return
        }
        catch { Write-Host "  FixHostFilePermissions.ps1 did not run ($($_.Exception.Message))." -ForegroundColor Yellow }
    }
    foreach ($key in @(Get-ChildItem (Join-Path $env:ProgramData 'ssh\ssh_host_*_key') -ErrorAction SilentlyContinue)) {
        $file = $key.FullName
        $said = Invoke-Program { icacls.exe $file /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' }
        if ($LASTEXITCODE -ne 0) { Add-SetupWarning "The permissions of $file were not set: $said" }
    }
}

# --- 2. Pick the right bundled ZIP by CPU architecture --------------------- #
function Get-OSArch {
    try {
        $a = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
        if ($a) { return $a }
    } catch {}
    $p = $env:PROCESSOR_ARCHITEW6432
    if (-not $p) { $p = $env:PROCESSOR_ARCHITECTURE }
    switch ($p) {
        'AMD64' { 'X64' } 'ARM64' { 'Arm64' } 'x86' { 'X86' } default { $p }
    }
}

function Resolve-BundledZip {
    $arch = Get-OSArch
    switch -Regex ($arch) {
        'Arm64' { $name = 'OpenSSH-ARM64.zip' }
        'X64'   { $name = 'OpenSSH-Win64.zip' }
        'X86'   { $name = 'OpenSSH-Win32.zip' }
        default { throw "Unsupported architecture: $arch" }
    }
    Write-Host ("  Detected architecture: {0} -> {1}" -f $arch, $name)
    return (Join-Path $PSScriptRoot ("openssh\" + $name))
}

function Send-EnvironmentChanged {
    # Tell running programs (Explorer, hence new consoles) that the environment
    # changed, as SetEnvironmentVariable does. Best effort.
    try {
        if (-not ('ShellCentral.EnvNotify' -as [type])) {
            Add-Type -Namespace ShellCentral -Name EnvNotify -MemberDefinition @'
[DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint msg, UIntPtr wParam,
    string lParam, uint flags, uint timeout, out UIntPtr result);
'@
        }
        $res = [UIntPtr]::Zero
        # HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG, 5 s
        [void][ShellCentral.EnvNotify]::SendMessageTimeout([IntPtr]0xffff, 0x1A,
            [UIntPtr]::Zero, 'Environment', 2, 5000, [ref]$res)
    } catch {}
}

function Add-MachinePath([string]$Dir) {
    # Read and write the registry value itself. [Environment]::GetEnvironmentVariable
    # returns PATH with every %VAR% already expanded and SetEnvironmentVariable
    # writes it back as REG_SZ: the system PATH lost its REG_EXPAND_SZ type and
    # entries like %SystemRoot%\system32 or %JAVA_HOME%\bin were frozen for good.
    $key = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey(
        'SYSTEM\CurrentControlSet\Control\Session Manager\Environment', $true)
    if (-not $key) { throw 'cannot open the system environment registry key' }
    try {
        $raw = [string]$key.GetValue('Path', '',
            [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $have = @($raw -split ';' | Where-Object { $_ } |
                  ForEach-Object { [Environment]::ExpandEnvironmentVariables($_).TrimEnd('\') })
        if ($have -contains $Dir.TrimEnd('\')) { return }       # already there
        $new = if ($raw.Trim()) { $raw.TrimEnd(';') + ';' + $Dir } else { $Dir }
        $key.SetValue('Path', $new, [Microsoft.Win32.RegistryValueKind]::ExpandString)
    }
    finally { $key.Close() }
    Send-EnvironmentChanged
}

# --- 3. Install OpenSSH Server from the ZIP -------------------------------- #
function Install-FromZip {
    $zip = if ($ZipPath) { $ZipPath } else { Resolve-BundledZip }
    if (-not (Test-Path $zip)) { throw "OpenSSH ZIP not found: $zip" }
    Write-Host "  From: $zip"

    $dest = Join-Path $env:ProgramFiles 'OpenSSH'
    $tmp  = Join-Path $env:TEMP ("openssh_" + [guid]::NewGuid().ToString('N'))
    try {
        # (.NET's, which every Windows PowerShell finds, Expand-Archive is a module's)
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory((Resolve-Path -LiteralPath $zip).ProviderPath, $tmp)
        # the archive nests a single OpenSSH-XXX folder
        $srcDir = Get-ChildItem $tmp -Directory | Select-Object -First 1
        if (-not $srcDir) { $srcDir = Get-Item $tmp }

        # a running service keeps its files locked: "being used by another process"
        foreach ($name in @('sshd', 'ssh-agent')) {
            if (Get-Service -Name $name -ErrorAction SilentlyContinue) {
                Stop-Service -Name $name -Force -ErrorAction SilentlyContinue
            }
        }
        if (-not (Test-Path $dest)) { New-Item -ItemType Directory -Path $dest | Out-Null }
        Copy-Item (Join-Path $srcDir.FullName '*') $dest -Recurse -Force
        Write-Host "  Files copied to $dest"
    }
    finally {
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
    }

    Set-Step 'Registering the sshd service'
    Register-Sshd $dest

    # add the install dir to the machine PATH so ssh/sshd are callable
    try { Add-MachinePath $dest }
    catch { Add-SetupWarning "Could not add $dest to the system PATH: $($_.Exception.Message)" }
}

# --- 4. Host keys, the service, the firewall ------------------------------- #
function Set-SshdPort {
    # Make sshd actually LISTEN on the requested port (patch sshd_config). The
    # firewall rule alone doesn't change what sshd binds to, so a non-default -Port
    # would otherwise still listen on 22 and the verification below would report FAIL.
    $sshdCfg = Join-Path $env:ProgramData 'ssh\sshd_config'
    if (Test-Path $sshdCfg) {
        $cfgLines = Get-Content $sshdCfg
        if ($cfgLines -match '^\s*#?\s*Port\s+\d+') {
            $cfgLines = $cfgLines -replace '^\s*#?\s*Port\s+\d+', "Port $Port"
        } else {
            $cfgLines += "Port $Port"
        }
        Set-Content -Path $sshdCfg -Value $cfgLines -Encoding ascii
        Write-Host "  sshd_config set to listen on port $Port." -ForegroundColor Green
    }
}

function Start-Sshd {
    Set-Service -Name sshd -StartupType Automatic       # (a disabled service is enabled)
    try { Restart-Service sshd -ErrorAction Stop; return } catch {}
    try { Start-Service sshd -ErrorAction Stop }
    catch {
        $why = $_.Exception.Message
        # sshd checks its settings and keys itself, and names what is wrong
        $exe = Get-SshdExe
        if ($exe) {
            $said = ''
            try { $said = Invoke-Program { & $exe -t } } catch {}
            if ($said) { $why += " sshd says: $said" }
        }
        throw $why
    }
}

function Open-Firewall {
    $ruleName = "OpenSSH-Server-In-TCP"
    $rule = Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue
    if (-not $rule) {
        New-NetFirewallRule -Name $ruleName -DisplayName 'OpenSSH Server (sshd)' `
            -Enabled True -Direction Inbound -Protocol TCP -Action Allow `
            -LocalPort $Port -Profile Any | Out-Null
        Write-Host "  Firewall rule added for TCP $Port (all profiles)." -ForegroundColor Green
    }
    else {
        Enable-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue
        Set-NetFirewallRule -Name $ruleName -Enabled True -Profile Any -ErrorAction SilentlyContinue
        try { $rule | Get-NetFirewallPortFilter |
                  Set-NetFirewallPortFilter -Protocol TCP -LocalPort $Port -ErrorAction SilentlyContinue } catch {}
        Write-Host "  Firewall rule ensured (enabled, all profiles, TCP $Port)." -ForegroundColor Green
    }
}

function Invoke-Setup {
    Set-Step 'Installing OpenSSH Server'
    if ((Get-SshdExe) -and -not $Force) {
        Write-Host "  Already there (use -Force to reinstall)." -ForegroundColor Green
    }
    else { Install-FromZip }

    # From here on EVERY time, so a half-finished earlier install (the usual
    # reason for "installed but not listening") is repaired without -Force.
    Set-Step 'Preparing the host keys'
    $dest = Split-Path (Get-SshdExe) -Parent
    $keygen = Join-Path $dest 'ssh-keygen.exe'
    $haveKey = Test-Path (Join-Path $env:ProgramData 'ssh\ssh_host_ed25519_key')
    if ((-not $haveKey) -and (Test-Path $keygen)) {
        # Without host keys sshd accepts the connection and then drops it:
        # "Error reading SSH protocol banner".
        $said = Invoke-Program { & $keygen -A }
        if ($LASTEXITCODE -ne 0) { throw "ssh-keygen could not make the host keys: $said" }
    }
    Protect-HostKeys $dest

    Set-Step "Setting port $Port"
    Set-SshdPort

    # This PC answers its own port check whatever the firewall says: a rule that
    # could not be made is told apart, or other PCs fail without a reason.
    Write-Host "Opening the firewall..."
    try { Open-Firewall }
    catch { Add-SetupWarning "The firewall rule for port $Port was not set: $($_.Exception.Message)" }

    Set-Step 'Starting the sshd service'
    Start-Sshd

    if ($InstallPip) {
        Write-Host "Installing shellcentral (pip)..."
        $said = ''
        try { $said = Invoke-Program { python -m pip install -U shellcentral }; $code = $LASTEXITCODE }
        catch { $said = $_.Exception.Message; $code = 1 }
        if ($code -ne 0) { Add-SetupWarning "pip install failed: $said" }
    }
    Set-Step "Checking port $Port"
}

# --- 5. The result --------------------------------------------------------- #
# Write a small result file the GUI polls (ProgramData is readable by all users,
# so it works even when this script runs elevated as a different account).
#
# But any user may also CREATE folders in ProgramData: one could make 'shellcentral'
# a junction, or plant a link inside it, and have this elevated script overwrite
# a file of their choosing. So the result only goes into a folder that is ours:
# a plain folder (no reparse point), owned by Administrators or SYSTEM, whose
# entries let nobody else change it. Anything else at that name is renamed aside
# (renaming moves a link itself, never its target) and the folder is created
# afresh with that ACL already in place. The file is then replaced, not written
# through: deleting a planted link deletes the link.
$script:Admins = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544'
$script:System = New-Object Security.Principal.SecurityIdentifier 'S-1-5-18'
$script:Users  = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-545'

function Test-AdminOnlyFolder([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if (-not $item -or -not $item.PSIsContainer) { return $false }
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    try { $sd = $item.GetAccessControl() } catch { return $false }   # its owner locked us out
    $owner = $sd.GetOwner([Security.Principal.SecurityIdentifier])
    if (-not ($owner.Equals($script:Admins) -or $owner.Equals($script:System))) { return $false }
    if (-not $sd.AreAccessRulesProtected) { return $false }
    # write data / append / attributes, delete (child), change permissions, take
    # ownership, and the generic all / write bits
    $writeMask = 0x500D0156
    foreach ($rule in $sd.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        $sid = $rule.IdentityReference
        if ($rule.AccessControlType -eq 'Allow' -and ([int64]$rule.FileSystemRights -band $writeMask) -and
            -not ($sid.Equals($script:Admins) -or $sid.Equals($script:System))) { return $false }
    }
    return $true
}

function Write-SetupResult([string[]]$Lines) {
    $dir = Join-Path $env:ProgramData 'shellcentral'
    if (-not (Test-AdminOnlyFolder $dir)) {
        if (Get-Item -LiteralPath $dir -Force -ErrorAction SilentlyContinue) {
            # an older NikShBridge's folder (Users could add files), or something planted
            $aside = $dir + '.old-' + (Get-Date -Format 'yyyyMMddHHmmss')
            Rename-Item -LiteralPath $dir -NewName (Split-Path $aside -Leaf) -Force
            Write-Host "  Moved the existing $dir aside to $aside." -ForegroundColor Yellow
        }
        $acl = New-Object Security.AccessControl.DirectorySecurity
        $acl.SetOwner($script:Admins)
        $acl.SetAccessRuleProtection($true, $false)
        $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
        $none = [Security.AccessControl.PropagationFlags]::None
        foreach ($entry in @(@($script:Admins, 'FullControl'), @($script:System, 'FullControl'),
                             @($script:Users, 'ReadAndExecute'))) {
            $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                $entry[0], [Security.AccessControl.FileSystemRights]$entry[1], $inherit, $none, 'Allow')))
        }
        # created with the ACL in place: there is no moment anyone else can write to it
        [void][IO.Directory]::CreateDirectory($dir, $acl)
        # if something else claimed the name in between, CreateDirectory just
        # returned it: check again rather than trust it
        if (-not (Test-AdminOnlyFolder $dir)) { throw "$dir is not a folder only Administrators control" }
    }
    $file = Join-Path $dir 'sshd-setup-result.txt'
    if (Test-Path -LiteralPath $file) { [IO.File]::Delete($file) }
    # CreateNew: never opens (and writes through) something that is already there.
    # No BOM: the GUI reads the file as plain UTF-8.
    $stream = New-Object IO.FileStream($file, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try {
        $writer = New-Object IO.StreamWriter($stream, (New-Object Text.UTF8Encoding($false)))
        foreach ($line in $Lines) { $writer.WriteLine($line) }
        $writer.Flush()
    }
    finally { $stream.Dispose() }
}


function ConvertTo-ResultText([string]$Text) {
    $line = ($Text -replace '\s+', ' ').Trim()             # one line per field
    if ($line.Length -gt 900) { $line = $line.Substring(0, 900) + '...' }
    return $line
}

function Invoke-SetupAndReport {
    # Every end writes the result: the program's window waits for it.
    try { Invoke-Setup | Out-Null } catch { $script:Problem = $_.Exception.Message }

    $svc = Get-Service -Name sshd -ErrorAction SilentlyContinue
    $svcStatus = if ($svc) { "$($svc.Status)" } else { 'Missing' }
    $listening = $false
    if ($svcStatus -eq 'Running') {
        try { $listening = [bool](Test-NetConnection localhost -Port $Port -WarningAction SilentlyContinue).TcpTestSucceeded }
        catch {}
    }
    $ok = ($svcStatus -eq 'Running' -and $listening -and -not $script:Problem)
    if (-not $ok -and -not $script:Problem) {
        $script:Problem = if ($listening) { "sshd is $svcStatus" } else { "sshd is $svcStatus and does not listen on port $Port" }
    }
    Write-Host ("`nsshd: {0}, listening on port {1}: {2}" -f $svcStatus, $Port, $listening)
    try {
        Write-SetupResult @(
            ("status="    + $(if ($ok) { 'OK' } else { 'FAIL' })),
            ("step="      + (ConvertTo-ResultText $script:Step)),
            ("error="     + (ConvertTo-ResultText $script:Problem)),
            ("warning="   + (ConvertTo-ResultText ($script:Warnings -join ' '))),
            ("sshd="      + $svcStatus),
            ("port="      + $Port),
            ("listening=" + $listening),
            ("time="      + (Get-Date -Format s))
        )
    }
    catch { Write-Warning "Could not write the result file for the GUI: $($_.Exception.Message)" }
    return $ok
}

if (Invoke-SetupAndReport) {
    Write-Host "`nDone. This machine now accepts SSH on port $Port." -ForegroundColor Green
    Write-Host "This window will close in 4 seconds..."
    Start-Sleep -Seconds 4
}
else {
    Write-Host "`nThe setup failed at: $script:Step" -ForegroundColor Red
    Write-Host $script:Problem -ForegroundColor Red
    Read-Host  "`nPress Enter to close this window"
    exit 1
}

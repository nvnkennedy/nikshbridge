"""
Standalone command-line entry point.

    nikshbridge ssh run   --host H --user U [--domain CORP] CMD...
    nikshbridge ssh push  --host H --user U LOCAL REMOTE [--recursive]
    nikshbridge ssh pull  --host H --user U REMOTE LOCAL [--recursive]
    nikshbridge ssh info  --host H --user U

Credentials (password never echoed, never stored in plaintext):
    --password           prompt interactively (hidden)
    --password-stdin     read it from standard input (scripts / CI)
    NIKSHBRIDGE_PASSWORD    environment variable, if neither flag is given
                         (Shell Central's SHELLCENTRAL_PASSWORD too)
    --use-stored         read from the OS credential vault
    store-credential     save to the OS vault, then exit
    --key FILE           use a private key instead of a password

Exit codes: 0 success · 1 the operation failed · 2 bad usage / missing
prerequisite · 130 interrupted (Ctrl+C) · `run` returns the remote exit code.
"""

from __future__ import annotations

import os
import re
import sys
import json
import argparse
import subprocess

from .. import __version__
from .engine.config import SSHConfig
from .engine.credentials import CredentialStore, prompt_password, Secret
from .engine.exceptions import SSHError
from ..results import CommandResult, TransferResult

# NB: .core (and with it paramiko, ~0.5 s to import) is imported inside
# _connect(), not here — this module also hosts the `nikshbridge ssh gui` entry point,
# which must not pay for paramiko before the window is on screen.

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_STAGE_MAX_AGE = 3600       # s: an SSH-server setup stage younger than this may be in use


class _UsageError(Exception):
    """A problem with how the command was invoked (exit code 2)."""


_PS_QUOTES = "\u0027\u2018\u2019\u201a\u201b"


def _ps_quote(value) -> str:
    """A PowerShell single-quoted literal (an embedded quote is doubled), so a
    path like C:\\Users\\O'Brien cannot break out of the string. PowerShell also
    ends such a string at the typographic quotes U+2018..U+201B, so those are
    doubled too (doubling only ' let a curly apostrophe break out)."""
    return "'" + "".join(c * 2 if c in _PS_QUOTES else c for c in str(value)) + "'"


def _setup_script_path() -> str:
    """Absolute path to the bundled OpenSSH setup PowerShell script."""
    return os.path.join(os.path.dirname(__file__), "engine", "setup_openssh_server.ps1")


def sshd_result_file() -> str:
    """Where the setup script writes its result (ProgramData = readable by all
    users, so the GUI can poll it even though setup runs elevated). The script
    only writes it into a folder that Administrators own and only they can
    change, so a user cannot redirect the elevated write with a planted link."""
    base = os.environ.get("ProgramData", r"C:\ProgramData")
    return os.path.join(base, "shellcentral", "sshd-setup-result.txt")


def _powershell_policy_values() -> dict:
    """What Group Policy says about PowerShell scripts (the machine's setting
    wins over the user's); {} when it says nothing."""
    import winreg
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        values = {}
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Policies\Microsoft\Windows\PowerShell",
                                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                for name in ("EnableScripts", "ExecutionPolicy"):
                    try:
                        values[name] = winreg.QueryValueEx(key, name)[0]
                    except OSError:
                        pass
        except OSError:
            continue
        if "EnableScripts" in values:
            return values
    return {}


def _windows_powershell_env() -> dict:
    """This environment for Windows PowerShell: without PSModulePath, which it then
    sets itself. The one PowerShell 7 leaves hides its own modules."""
    return {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}


def scripts_blocked_by_policy() -> str:
    """The execution policy ("AllSigned", "Restricted") that Group Policy sets on
    this PC, if it stops the setup script; else "". ``-ExecutionPolicy Bypass``
    has no effect against it: the setup's window would open and close again."""
    if os.name != "nt":
        return ""
    return blocking_policy(_powershell_policy_values())


def blocking_policy(values: dict) -> str:
    """The policy in *values* (see _powershell_policy_values) if it stops scripts."""
    if not values:
        return ""
    if not values.get("EnableScripts"):
        return "Restricted"
    policy = str(values.get("ExecutionPolicy", ""))
    return policy if policy.lower() in ("allsigned", "restricted") else ""


POLICY_BLOCKS_SETUP = (
    "A company policy on this PC ({policy}) stops PowerShell scripts, and the SSH "
    "server setup is one. Ask the PC's administrator to install OpenSSH Server.")

_launch_error_file = ""


def setup_launch_error() -> str:
    """Why the setup started last never began (the Administrator prompt was
    declined, for example), in Windows' words; "" while nothing is known."""
    try:
        with open(_launch_error_file, encoding="utf-8-sig") as fh:
            return " ".join(fh.read().split())
    except OSError:
        return ""


def _sweep_setup_stages(tmp: str) -> None:
    """Remove old SSH-server setup stages — only old ones: a setup launched a
    minute ago may still be running elevated from its stage (a second click while
    the first UAC prompt was hidden used to delete the folder under it)."""
    import shutil
    import time
    for old in os.listdir(tmp):
        if not old.startswith("shellcentral-sshd-setup"):
            continue
        path = os.path.join(tmp, old)
        try:
            stale = time.time() - os.path.getmtime(path) > _STAGE_MAX_AGE
        except OSError:
            continue
        if stale:
            shutil.rmtree(path, ignore_errors=True)


def launch_setup_server(install_pip: bool = False, port: int = 22) -> bool:
    """
    Launch the OpenSSH-Server setup (for the GUI's "Set up SSH server" button):
    the bundled script, with Microsoft's OpenSSH that openssh.fetch downloaded
    before; the setup itself needs no network. Triggers the UAC prompt and
    opens a visible window that shows progress and the final verification.

    The script + the OpenSSH ZIPs are first copied to a stable temp folder so
    the elevated process (and the install) survive even if the GUI — or, when
    frozen, its PyInstaller temp dir — goes away. Windows only.

    NB: we elevate *explicitly* here (Start-Process -Verb RunAs from a normal,
    interactive powershell) rather than relying on the script's own self-elevation
    via a detached process — a detached/console-less process can't display the
    UAC consent UI, which is why "nothing happened" before.
    """
    if os.name != "nt":
        return False
    global _launch_error_file
    import shutil
    import tempfile
    src_script = _setup_script_path()
    from .openssh import folder
    src_openssh = folder()                      # (fetched and checked before: openssh.fetch)
    try:
        # A fresh, unpredictable folder per run: the script in it is about to be
        # executed elevated, so it must not sit at a fixed, guessable path that
        # something else could have populated first. Older stages are swept.
        _sweep_setup_stages(tempfile.gettempdir())
        stage = tempfile.mkdtemp(prefix="shellcentral-sshd-setup-")
        dst_script = os.path.join(stage, "setup_openssh_server.ps1")
        shutil.copy2(src_script, dst_script)
        if os.path.isdir(src_openssh):
            dst_openssh = os.path.join(stage, "openssh")
            if os.path.isdir(dst_openssh):
                shutil.rmtree(dst_openssh, ignore_errors=True)
            shutil.copytree(src_openssh, dst_openssh)
    except Exception:
        return False

    if not os.path.exists(dst_script):
        return False

    # Inner args for the ELEVATED powershell that runs the setup. No -NoExit:
    # the script closes its own window on success and pauses only on failure,
    # and writes a result file the GUI polls.
    inner = ('-NoProfile -ExecutionPolicy Bypass -File '
             f'"{dst_script}" -Port {int(port)}')
    if install_pip:
        inner += " -InstallPip"
    # Write a tiny launcher .ps1 that fires the UAC prompt — running it via
    # `-File` avoids all the Windows quoting pitfalls of passing a complex
    # `-Command` string through subprocess. With a BOM: Windows PowerShell 5.1
    # reads a .ps1 without one in the ANSI code page, which garbled a stage
    # path with a non-ASCII character (C:\Users\Müller\...) and the elevated
    # setup never started.
    elevate_ps = os.path.join(stage, "elevate.ps1")
    _launch_error_file = os.path.join(stage, "launch-error.txt")
    try:
        with open(elevate_ps, "w", encoding="utf-8-sig") as fh:
            fh.write(
                "$ErrorActionPreference='Stop'\n"
                "try { Start-Process -FilePath 'powershell.exe' -Verb RunAs "
                f"-ArgumentList {_ps_quote(inner)} }}\n"
                "catch { [IO.File]::WriteAllText("
                f"{_ps_quote(_launch_error_file)}, $_.Exception.Message) }}\n")
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", elevate_ps],
            creationflags=_NO_WINDOW, env=_windows_powershell_env())
        return True
    except Exception:
        return False


DOCS_URL = "https://pypi.org/project/nikshbridge/"


def _readme_file() -> str:
    """The README an installed NikShBridge carries (a wheel has it as the
    package's description), written to a file to open; "" without one."""
    import tempfile
    from importlib import metadata
    try:
        found = metadata.metadata("nikshbridge")
        text = found.get_payload() or found.get("Description") or ""
    except Exception:
        return ""
    if not text.strip():
        return ""
    path = os.path.join(tempfile.gettempdir(), "nikshbridge-README.md")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        return ""
    return path


def open_docs(argv=None) -> int:
    """Console entry point (`nikshbridge ssh docs`): open the rendered docs in a
    browser, falling back to the README the installed package carries."""
    import webbrowser
    try:
        if webbrowser.open(DOCS_URL):
            print(f"Opened docs: {DOCS_URL}")
            return 0
    except Exception:
        pass
    readme = _readme_file()
    if readme:
        from pathlib import Path
        webbrowser.open(Path(readme).resolve().as_uri())
        print(f"Opened the README: {readme}")
    else:
        print(f"Docs: {DOCS_URL}")
    return 0


def _gui_exe_path() -> str:
    """The bundled Windows app's program file, unpacked for this version first
    if need be (see bundled.py); "" without one."""
    from .. import bundled
    return bundled.ensure_app() or ""


def _store_rdp_credential(host: str, login: str, password: str) -> bool:
    """Store a TERMSRV/<host> generic credential via the Win32 CredWrite API, so
    the password is NOT passed on a command line (as `cmdkey /pass:` would be,
    exposing it to any process listing). Persists for the session only."""
    import ctypes
    from ctypes import wintypes

    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_SESSION = 1

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD),
                    ("dwHighDateTime", wintypes.DWORD)]

    class _CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
            ("LastWritten", _FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
            ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    blob = password.encode("utf-16-le")
    buf = (ctypes.c_byte * len(blob)).from_buffer_copy(blob)
    cred = _CREDENTIAL()
    cred.Flags = 0
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = f"TERMSRV/{host}"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))
    cred.Persist = CRED_PERSIST_SESSION
    cred.UserName = login
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wintypes.DWORD]
    advapi.CredWriteW.restype = wintypes.BOOL
    return bool(advapi.CredWriteW(ctypes.byref(cred), 0))


def launch_rdp(host: str, user: str = None, domain: str = None,
               password: str = None) -> bool:
    """Open the native Windows Remote Desktop client (mstsc) for *host*,
    pre-seeding credentials so it doesn't prompt. Windows only. The password is
    stored via the CredWrite API rather than on a command line."""
    if os.name != "nt":
        return False
    try:
        if user and password:
            full = f"{domain}\\{user}" if domain else user
            try:
                _store_rdp_credential(host, full, password)
            except Exception:
                pass                    # mstsc will just prompt for the password
        subprocess.Popen(["mstsc", f"/v:{host}"])
        return True
    except Exception:
        return False


def _icon_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "icon.ico")


def _known_folder(csidl: int, fallback: str) -> str:
    """A Windows shell folder by CSIDL — its REAL location. OneDrive's "known
    folder move" relocates Desktop under the OneDrive folder, so ``~/Desktop``
    is simply wrong on many corporate machines."""
    try:
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 \
                and buf.value:
            return buf.value
    except Exception:
        pass
    return fallback


def shortcut_paths(name: str = "NikShBridge") -> list:
    """Where the Desktop and Start-Menu shortcuts live for this user."""
    desktop = _known_folder(0x0010, os.path.join(os.path.expanduser("~"), "Desktop"))
    programs = _known_folder(0x0002, os.path.join(
        os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu",
        "Programs"))
    return [os.path.join(desktop, f"{name}.lnk"),
            os.path.join(programs, f"{name}.lnk")]


_SHORTCUT_NOTE = "NikShBridge - SSH / Serial / SFTP toolkit"


def shortcut_spec() -> dict:
    """What the Desktop and Start-menu shortcuts run and show, for this install:
    ``target``, ``args``, ``workdir``, ``icon`` — every one a file that outlasts
    this process and an update.

    * a pip install: ``pythonw -m nikshbridge``, which starts the bundled
      app (a program of its own, its icon in Task Manager) of whatever version
      is installed then, or the GUI from source where there is no bundled app;
      the icon is the package's;
    * the bundled app, unpacked by a pip install: the same, from the Python that
      unpacked it;
    * a single-file exe on its own (the GitHub download): that exe, its own icon.
      Never anything in its temporary folder: that goes when it ends, and a
      shortcut showing an icon from there showed none.
    """
    from .. import bundled
    if getattr(sys, "frozen", False):
        source = bundled.source_of_running_app()
        if source is None:
            exe = os.path.abspath(sys.executable)
            return {"target": exe, "args": "", "workdir": os.path.dirname(exe), "icon": exe}
        pyw = source["pythonw"]
        icon = os.path.join(source["package"], "assets", "icon.ico")
        if not os.path.isfile(icon):
            icon = os.path.abspath(sys.executable)
        return {"target": pyw, "args": "-m nikshbridge",
                "workdir": os.path.dirname(pyw), "icon": icon}
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pyw):
        pyw = sys.executable
    # a source checkout that is not installed: started in the folder that holds
    # the package, so -m finds it (the app moves on to Documents). Never in
    # site-packages: -m would take a module there over the standard library's.
    holder = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    installed = os.path.basename(holder).lower() in ("site-packages", "dist-packages")
    return {"target": pyw, "args": "-m nikshbridge",
            "workdir": os.path.dirname(pyw) if installed else holder, "icon": _icon_path()}


def _write_shortcut(path: str, spec: dict) -> bool:
    from .. import bundled, winlink
    try:
        winlink.write(path, spec["target"], spec["args"], spec["workdir"], spec["icon"],
                      _SHORTCUT_NOTE, app_id=bundled.APP_ID)
        return True
    except OSError:
        return False


def create_desktop_shortcut(name: str = "NikShBridge") -> bool:
    """
    Create shortcuts to the GUI on the **Desktop and the Start Menu** (Windows
    only): see :func:`shortcut_spec` for what they run and show. Each carries
    the app's AppUserModelID, so the taskbar takes the running window, the
    shortcut and a pin of it for one app, with its icon and name. Idempotent.
    """
    if os.name != "nt":
        return False
    spec = shortcut_spec()
    written = [_write_shortcut(path, spec) for path in shortcut_paths(name)
               if os.path.isdir(os.path.dirname(path))]
    return bool(written) and all(written)


def _shortcut_broken(info: dict) -> bool:
    """Is the NikShBridge shortcut *info* (see winlink.read) broken? Its program
    or its icon gone (the icon of a single-file exe's temporary folder, the exe
    an update replaced), or a program file given Python's arguments."""
    target, icon = info.get("target") or "", info.get("icon") or ""
    if not os.path.isfile(target) or not os.path.isfile(icon):
        return True
    return ("-m" in (info.get("args") or "").split()
            and not os.path.basename(target).lower().startswith("python"))


def _module_and_rest(args) -> tuple:
    """A shortcut's arguments as ("-m module", the rest): '-m nikshbridge
    --theme light' -> ('-m nikshbridge', '--theme light')."""
    words = (args or "").split(None, 2)
    if len(words) >= 2 and words[0] == "-m":
        return " ".join(words[:2]), (words[2] if len(words) > 2 else "")
    return (args or ""), ""


def _is_ours(info: dict) -> bool:
    from .. import bundled
    target = info.get("target") or ""
    base = os.path.basename(target).lower()
    return (info.get("app_id") == bundled.APP_ID or base == bundled.EXE_NAME
            or (base.startswith("python") and "nikshbridge" in (info.get("args") or "")))


def refresh_shortcuts(name: str = "NikShBridge") -> list:
    """Mend the NikShBridge shortcuts that are there: a broken one (see
    _shortcut_broken), or this Python's GUI from source where the bundled app
    is there to start (Task Manager shows Python's icon for pythonw), is
    written again as this install makes them; another working one without the
    app's ID (the taskbar then took the window and the shortcut, or a pin of
    it, for two apps) gets the ID and keeps the rest - another install's stays
    that install's. A shortcut the user deleted stays deleted. Returns the
    paths written."""
    if os.name != "nt":
        return []
    from .. import bundled, winlink
    spec = shortcut_spec()
    done = []
    for path in shortcut_paths(name):
        info = winlink.read(path)
        if not info or not _is_ours(info):
            continue
        same_python = os.path.normcase(info.get("target") or "") == os.path.normcase(
            spec["target"])
        # (the module only: options the user added to a shortcut stay on it)
        module, rest = _module_and_rest(info.get("args"))
        if _shortcut_broken(info):
            wrote = _write_shortcut(path, spec)
        elif same_python and module != spec["args"] and spec["args"] == "-m nikshbridge":
            wrote = _write_shortcut(path, dict(spec, args=f"{spec['args']} {rest}".strip()))
        elif info.get("app_id") != bundled.APP_ID:
            wrote = _write_shortcut(path, {key: info.get(key) or ""
                                           for key in ("target", "args", "workdir", "icon")})
        else:
            continue
        if wrote:
            done.append(path)
    return done


def ensure_shortcuts(name: str = "NikShBridge") -> bool:
    """Create the Desktop / Start-Menu shortcuts if they're missing. Cheap to
    call on every launch (only shells out to PowerShell when one is absent)."""
    if os.name != "nt":
        return False
    try:
        if all(os.path.exists(p) for p in shortcut_paths(name)):
            return True
    except Exception:
        pass
    return create_desktop_shortcut(name)


def create_shortcut(argv=None) -> int:
    """Console entry point (`nikshbridge ssh shortcut`)."""
    if os.name != "nt":
        print("Shortcut creation is Windows-only.", file=sys.stderr)
        return 2
    if create_desktop_shortcut():
        print("Created 'NikShBridge' shortcuts on your Desktop and Start Menu.")
        return 0
    print("Could not create the shortcut.", file=sys.stderr)
    return 1


def launch_gui(argv=None, bundled_app=True) -> int:
    """
    Console entry point (`nikshbridge ssh gui`): launch the Qt (PySide6) application.

    Runs from SOURCE when PySide6 is importable (on Windows pip installs it with
    the package). Without it (a Windows with no PySide6 wheels: 32-bit Python,
    ARM64 with Python 3.8) it runs the bundled app, unpacked once per version
    (bundled.py) — not a single-file exe that unpacked itself on every start.
    The desktop app is started on its own and this returns; a run for another
    program (--embed / --control) is waited for, as it talks over our stdio.
    *bundled_app*: False when the bundled app has just failed to start.
    """
    try:
        import PySide6  # noqa: F401  (just probing availability)
        have_qt = True
    except ImportError:
        have_qt = False
    if have_qt:
        # outside the try: a missing module INSIDE the GUI is a real error to
        # show, not a reason to fall through to "the GUI needs PySide6"
        from ..gui.app import main as gui_main
        return gui_main(argv)
    exe = _gui_exe_path() if os.name == "nt" and bundled_app else ""
    if exe:
        from .. import bundled
        try:
            return bundled.run_app(exe, list(argv) if argv is not None else sys.argv[1:])
        except OSError as exc:
            bundled.note_not_started(exe, exc)
            print(f"The bundled app could not be started: {exc}", file=sys.stderr)
            return 1
    print("The GUI needs PySide6 (or the bundled Windows app). On a platform "
          "with PySide6 wheels: pip install \"nikshbridge\".", file=sys.stderr)
    return 1


def setup_server_main(argv=None) -> int:
    """
    Console entry point (`nikshbridge ssh setup`): run the bundled PowerShell script
    that installs & starts OpenSSH Server, opens the firewall, and optionally
    pip-installs the package. Self-elevates to Administrator. Windows only.

    Any extra args are forwarded to the script, e.g.:
        nikshbridge ssh setup-server --InstallPip --Port 22
    """
    if os.name != "nt":
        print("It only runs on Windows (it sets up OpenSSH Server).",
              file=sys.stderr)
        return 2
    script = _setup_script_path()
    if not os.path.exists(script):
        print(f"Bundled setup script not found: {script}", file=sys.stderr)
        return 1
    policy = scripts_blocked_by_policy()
    if policy:
        print(POLICY_BLOCKS_SETUP.format(policy=policy), file=sys.stderr)
        return 1
    extra = list(argv) if argv is not None else sys.argv[1:]
    if not any(a.lower() == "-zippath" or a.lower() == "--zippath" for a in extra):
        from . import openssh
        try:
            found = openssh.fetch(print)
        except OSError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        extra = ["-ZipPath", os.path.join(found, openssh.for_this_pc()), *extra]
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", script] + extra
    print("Launching OpenSSH Server setup (will prompt for Administrator)...")
    return subprocess.call(cmd, env=_windows_powershell_env())


def _add_conn_args(p: argparse.ArgumentParser) -> None:
    """The options every command that connects takes. The target is checked in
    _build_config, because --session can supply the host."""
    g = p.add_argument_group("connection")
    g.add_argument("-s", "--session", default=None, metavar="NAME",
                   help="use a session saved in the GUI: its host, user, key, jump "
                        "host and stored passwords (flags given here override it)")
    g.add_argument("--host", default=None, help="host name or address")
    g.add_argument("--port", type=int, default=None, help="SSH port (default 22)")
    g.add_argument("--user", default=None, help="login user")
    g.add_argument("--domain", default=None, help="e.g. CORP for CORP\\user logins")
    g.add_argument("--key", default=None, help="private key file")
    g.add_argument("--password", action="store_true",
                   help="prompt for password (hidden input)")
    g.add_argument("--password-stdin", action="store_true",
                   help="read the password from standard input (for scripts; "
                        "NIKSHBRIDGE_PASSWORD in the environment also works)")
    g.add_argument("--use-stored", action="store_true",
                   help="read password from the OS credential vault")
    g.add_argument("--service", default="nikshbridge",
                   help="credential-vault namespace")
    g.add_argument("--passwordless", action="store_true",
                   help="keys / agent only; never send a password")
    g.add_argument("--jump-host", default=None,
                   help="connect through this jump host (bastion); its password "
                        "comes from NIKSHBRIDGE_JUMP_PASSWORD or, with --session, the "
                        "saved session or the GUI's shared jump password")
    g.add_argument("--jump-user", default=None, help="user on the jump host")
    g.add_argument("--jump-port", type=int, default=None,
                   help="SSH port of the jump host (default 22)")
    g.add_argument("--host-key-policy", default=None,
                   choices=("auto", "reject", "warn", "ignore"),
                   help="auto: accept new keys, reject changed ones (default); "
                        "reject: known hosts only; ignore: lab devices")
    g.add_argument("--legacy", action="store_true",
                   help="also offer old key-exchange / cipher algorithms (old ECUs)")
    g.add_argument("--timeout", type=float, default=None,
                   help="seconds a remote command may run")
    g.add_argument("--no-fast-auth", action="store_true",
                   help="probe keys / agent even when a password is given")
    g.add_argument("--json", action="store_true", help="emit machine-readable JSON")


def _vault_key(login_user: str, host: str | None) -> str:
    """Vault entry name. Host-specific, because `root` on two machines is two
    different passwords."""
    return f"{login_user}@{host}" if host else login_user


def _resolve_password(args, login_user: str, host: str | None) -> Secret | None:
    if args.use_stored:
        store = CredentialStore(args.service)
        # per-host entry first, then the legacy user-only entry
        sec = store.get(_vault_key(login_user, host)) or store.get(login_user)
        if sec is None:
            raise _UsageError(
                f"No stored credential for {login_user!r} on {host!r} in "
                f"service {args.service!r}. Save one with: nikshbridge ssh "
                f"store-credential --user {login_user} --host {host}")
        return sec
    if args.password:
        return prompt_password(f"Password for {login_user}: ")
    if getattr(args, "password_stdin", False):
        return Secret(sys.stdin.readline().rstrip("\r\n"))
    env = _env("PASSWORD")
    if env is not None:
        return Secret(env)
    return None


def _env_name(name: str):
    """Which variable gives *name*: NIKSHBRIDGE_<name>, else Shell Central's
    SHELLCENTRAL_<name> (scripts written for it still work); None without one."""
    return next((v for v in ("NIKSHBRIDGE_" + name, "SHELLCENTRAL_" + name)
                 if v in os.environ), None)


def _env(name: str):
    """The value of :func:`_env_name`'s variable; None without one."""
    found = _env_name(name)
    return os.environ[found] if found else None


def _stdin_is_console() -> bool:
    """Whether standard input is a terminal someone types at. On Windows
    isatty() is also True for NUL, a character device — what a script that
    runs us with stdin=DEVNULL hands over — so the console API decides there."""
    stream = sys.stdin
    try:
        if stream is None or not stream.isatty():
            return False
    except (AttributeError, ValueError, OSError):
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = wintypes.DWORD()
        return bool(ctypes.windll.kernel32.GetConsoleMode(
            wintypes.HANDLE(handle), ctypes.byref(mode)))
    except Exception:
        return True


def _winrm_password(args, login_user: str) -> Secret:
    """The password for install-ssh-remote's WinRM login, saying on standard
    error where it came from.

    An explicit choice (--use-stored, --password, --password-stdin) wins.
    NIKSHBRIDGE_PASSWORD (or Shell Central's name) is used only when there is
    nobody to ask: it is usually set for the SSH targets, and a wrong password
    sent to a domain account counts toward locking it, so at a terminal the
    password is asked for."""
    interactive = _stdin_is_console()
    from_env = _env_name("PASSWORD")
    if args.use_stored:
        source = "the OS credential vault (--use-stored)"
    elif args.password:
        source = None                   # the prompt itself says so
    elif args.password_stdin:
        source = "standard input (--password-stdin)"
    elif from_env and not interactive:
        source = from_env
    elif interactive:
        if from_env:
            print(f"{from_env} is set, but at a terminal the WinRM password "
                  "is asked for (a wrong one counts toward locking the account); "
                  "--password-stdin passes it on purpose.", file=sys.stderr)
        return prompt_password(f"Password for {login_user}@{args.host}: ")
    else:
        # getpass reads the CONSOLE, not stdin, so a script with nobody at the
        # keyboard would wait for ever
        raise _UsageError(
            "no password for the WinRM login: use --password-stdin, "
            "NIKSHBRIDGE_PASSWORD or --use-stored (there is no terminal to ask on).")
    pw = _resolve_password(args, login_user, args.host)
    if source:
        print(f"WinRM login as {login_user}: the password comes from {source}.",
              file=sys.stderr)
    return pw


def _saved_session(name: str) -> dict:
    """A session saved in the GUI, by name."""
    from ..gui.sessions import SessionStore      # no Qt in there
    session = SessionStore().get(name)
    if session is None:
        raise _UsageError(f"No saved session named {name!r}. "
                          f"`nikshbridge ssh sessions` lists them.")
    if session.get("type") == "serial" and not session.get("via_ssh"):
        raise _UsageError(f"{name!r} is a local serial session, not an SSH one.")
    return session


def _connect(args):
    """An SSHHandler for the parsed connection arguments. Imports paramiko only
    now, so commands that need no connection start instantly."""
    from .engine.core import SSHHandler
    config = _build_config(args)
    args.host = config.host             # so messages can name it with --session
    return SSHHandler(config)


def _build_config(args) -> SSHConfig:
    """SSHConfig from the flags, on top of the saved session if one is named."""
    base, name = {}, getattr(args, "session", None)
    if name:
        base = _saved_session(name)
    host = args.host or base.get("host")
    if not host:
        raise _UsageError("no target: give --host (or --session NAME).")
    user = args.user or base.get("user") or None
    domain = args.domain or base.get("domain") or None
    login_user = f"{domain}\\{user}" if domain else user
    password = _resolve_password(args, login_user, host)
    jump_password = _env("JUMP_PASSWORD") or None
    if name:
        from ..gui.sessions import SessionStore
        if password is None and not args.passwordless:
            stored = SessionStore.password(name)
            password = Secret(stored) if stored else None
        # its own jump password (2.0.0 used it, also for a jump host named
        # here), else the shared one from Settings — but only when the jump
        # host and user it goes through ARE the ones in Settings
        from ..gui.sessions import effective_jump_password
        via = dict(base)
        if args.jump_host:
            via.update(use_jump=True, jhost=args.jump_host,
                       juser=args.jump_user or base.get("juser") or "")
        elif args.jump_user and base.get("use_jump"):
            via["juser"] = args.jump_user
        if jump_password is None and via.get("use_jump"):
            jump_password = effective_jump_password(
                via, SessionStore.jump_password(name) or "") or None
    policy = args.host_key_policy or (
        ("ignore" if base.get("ignore_hostkey", True) else "auto") if name else "auto")
    legacy = bool(args.legacy or base.get("legacy"))
    jump = None
    jump_host = args.jump_host or (base.get("jhost") if base.get("use_jump") else None)
    if jump_host:
        jump = SSHConfig(
            host=jump_host, port=args.jump_port or base.get("jport") or 22,
            username=args.jump_user or base.get("juser") or None,
            domain=base.get("jdomain") or None, password=jump_password,
            host_key_policy=policy, enable_legacy_algorithms=legacy)
    return SSHConfig(
        host=host, port=args.port or base.get("port") or 22, username=user,
        domain=domain, password=password,
        key_filename=args.key or base.get("key_file") or None,
        command_timeout=args.timeout, fast_auth=not args.no_fast_auth,
        passwordless=args.passwordless, jump_host=jump, host_key_policy=policy,
        enable_legacy_algorithms=legacy,
    )


def _command_line(words) -> str:
    """The remote command from a REMAINDER argument. argparse keeps the "--" that
    ends the options (`nikshbridge ssh run --host h -- ls -la`), which would otherwise
    be sent to the remote host as part of the command."""
    words = list(words or [])
    if words[:1] == ["--"]:
        words = words[1:]
    return " ".join(words).strip()


def _tolerant_output() -> None:
    """Make printing unable to fail on a character the output encoding lacks.

    On Windows a redirected or piped stdout uses the ANSI code page (cp1252), so
    the first "●" of `systemctl status`, or the U+FFFD a serial port yields for a
    garbled byte, raised UnicodeEncodeError: `run` lost the command's output and
    a monitor stopped. Such characters now become "?". The encoding itself is
    kept, so a program reading our output decodes it exactly as before
    (PYTHONUTF8=1 or PYTHONIOENCODING=utf-8 give the characters themselves), and
    an error handler the user chose (anything but the default "strict") stays."""
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "errors", None) != "strict":
            continue                    # None (pythonw), or already tolerant
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass                        # a replaced stream without reconfigure()


def _expected_failure(exc: BaseException) -> bool:
    """Errors that are a failed operation, not a bug: they get an ERROR line,
    not a traceback. paramiko's own exceptions (a banner timeout, a failed key
    exchange) can escape raw; paramiko is imported lazily, so an exception can
    only be one of them when paramiko is loaded."""
    if isinstance(exc, (OSError, ValueError, re.error, EOFError,
                        subprocess.SubprocessError)):
        return True
    ssh_exception = getattr(sys.modules.get("paramiko"), "SSHException", None)
    return ssh_exception is not None and isinstance(exc, ssh_exception)


def _output(args, obj) -> None:
    if args.json:
        if isinstance(obj, (CommandResult, TransferResult)):
            print(json.dumps(obj.as_dict(), default=str, indent=2))
        else:
            print(json.dumps(obj, default=str, indent=2))
    else:
        print(obj)


def main(argv=None) -> int:
    """CLI entry point. Never ends in a traceback for an expected failure."""
    _tolerant_output()
    try:
        return _main(argv)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except _UsageError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except SSHError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        # a bad --match regex, an unwritable --save path, a local program that
        # hangs, standard input closed under a prompt, a raw paramiko error …
        if not _expected_failure(exc):
            raise
        detail = str(exc) or ("standard input ended" if isinstance(exc, EOFError)
                              else "no details")
        print(f"ERROR: {type(exc).__name__}: {detail}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    """The whole command line. CLI.md documents exactly this (a test compares
    the two), so a new command or flag belongs in both."""
    parser = argparse.ArgumentParser(
        prog="nikshbridge ssh", description="Extensive SSH/SFTP/SCP handler CLI",
        epilog="Exit codes: 0 ok, 1 failed, 2 usage, 130 interrupted; `run` "
               "returns the remote command's exit code.")
    parser.add_argument("-V", "--version", action="version",
                        version=f"nikshbridge {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # store-credential (no connection)
    sc = sub.add_parser("store-credential", help="save a password to the OS vault")
    sc.add_argument("--user", required=True)
    sc.add_argument("--domain", default=None)
    sc.add_argument("--host", default=None,
                    help="store it for this host only (recommended); without it "
                         "the entry is shared by every host for that user")
    sc.add_argument("--service", default="nikshbridge")

    p_run = sub.add_parser(
        "run", help="execute a remote command (arguments are joined with "
                    "spaces, as ssh does - quote the whole command to keep "
                    "its spacing)")
    _add_conn_args(p_run)
    p_run.add_argument("command", nargs=argparse.REMAINDER)

    p_push = sub.add_parser("push", help="upload a file/dir (SFTP)")
    _add_conn_args(p_push)
    p_push.add_argument("local")
    p_push.add_argument("remote")
    p_push.add_argument("--recursive", action="store_true")

    p_pull = sub.add_parser("pull", help="download a file/dir (SFTP)")
    _add_conn_args(p_pull)
    p_pull.add_argument("remote")
    p_pull.add_argument("local")
    p_pull.add_argument("--recursive", action="store_true")

    p_info = sub.add_parser("info", help="connect and report remote OS")
    _add_conn_args(p_info)

    p_stream = sub.add_parser("stream",
                              help="run a continuous command (tail -f / slog2info) "
                                   "and print lines live, with optional match + save")
    _add_conn_args(p_stream)
    p_stream.add_argument("command", nargs=argparse.REMAINDER)
    p_stream.add_argument("--match", default=None, help="regex to flag matching lines")
    p_stream.add_argument("--save", default=None, help="tee output to this local file")
    p_stream.add_argument("--stop-on-match", action="store_true")

    p_ls = sub.add_parser("list-serial", help="list available serial/COM ports")
    p_ls.add_argument("--json", action="store_true",
                      help="emit machine-readable JSON")

    p_ser = sub.add_parser("serial-monitor",
                           help="monitor a serial/COM port live, with match + save")
    p_ser.add_argument("--port", required=True, help="e.g. COM5 or /dev/ttyUSB0")
    p_ser.add_argument("--baud", type=int, default=115200)
    p_ser.add_argument("--match", default=None, help="regex to flag matching lines")
    p_ser.add_argument("--save", default=None, help="tee output to this local file")
    p_ser.add_argument("--stop-on-match", action="store_true")
    p_ser.add_argument("--timeout", type=float, default=None)

    # --- monitor a serial port on the REMOTE host (over SSH / jump) ---
    p_rser = sub.add_parser("serial-ssh",
                            help="monitor a serial port on the REMOTE host over SSH")
    _add_conn_args(p_rser)
    p_rser.add_argument("--device", required=True,
                        help="remote port, e.g. COM4 or /dev/ser1")
    p_rser.add_argument("--baud", type=int, default=115200)
    p_rser.add_argument("--match", default=None, help="regex to flag matching lines")
    p_rser.add_argument("--save", default=None, help="tee output to this local file")
    p_rser.add_argument("--stop-on-match", action="store_true")
    p_rser.add_argument("--send", default=None,
                        help="write this line to the port before monitoring")
    p_rser.add_argument("--force", action="store_true",
                        help="first stop a stale NikShBridge reader holding the "
                             "port (Windows; never another program)")

    # --- scan serial ports on the REMOTE host ---
    p_scan = sub.add_parser("scan-ports",
                            help="list serial ports on the REMOTE host (over SSH)")
    _add_conn_args(p_scan)

    # --- install OpenSSH Server on a REMOTE Windows host over WinRM (offline) ---
    p_inst = sub.add_parser(
        "install-ssh-remote",
        help="install OpenSSH Server on a remote Windows host over WinRM")
    p_inst.add_argument("--host", required=True)
    p_inst.add_argument("--user", required=True, help="a local-admin user on the target")
    p_inst.add_argument("--domain", default=None)
    p_inst.add_argument("--ssh-port", type=int, default=22)
    p_inst.add_argument("--winrm-port", type=int, default=5985)
    # the password comes from where every other command takes it (_resolve_password)
    p_inst.add_argument("--password", action="store_true",
                        help="prompt for the password (hidden input; also what "
                             "happens when no other source is given)")
    p_inst.add_argument("--password-stdin", action="store_true",
                        help="read the password from standard input (for scripts; "
                             "NIKSHBRIDGE_PASSWORD in the environment also works)")
    p_inst.add_argument("--use-stored", action="store_true",
                        help="read the password from the OS credential vault")
    p_inst.add_argument("--service", default="nikshbridge",
                        help="credential-vault namespace")
    p_inst.add_argument("--timeout", type=float, default=None, metavar="SECONDS",
                        help="how long the remote install step may run "
                             "(default 600)")

    # --- local port forward (ssh -L) through this connection / jump ---
    p_fwd = sub.add_parser("forward",
                           help="local port-forward (ssh -L) through this connection")
    _add_conn_args(p_fwd)
    p_fwd.add_argument("--local-port", type=int, required=True,
                       help="port to open on this machine")
    p_fwd.add_argument("--to-host", required=True,
                       help="host reachable from the SSH server")
    p_fwd.add_argument("--to-port", type=int, required=True)

    p_setup = sub.add_parser("setup-server",
                             help="install & start OpenSSH Server on THIS Windows "
                                  "machine (self-elevates to Administrator)")
    p_setup.add_argument("--install-pip", action="store_true",
                         help="also pip-install nikshbridge[ssh]")
    p_setup.add_argument("--port", type=int, default=22)

    # --- more remote commands ---
    p_sudo = sub.add_parser("sudo", help="execute a remote command through sudo "
                                         "(the password is sent only if sudo asks)")
    _add_conn_args(p_sudo)
    p_sudo.add_argument("--pty", action="store_true",
                        help="allocate a terminal (hosts whose sudoers has requiretty)")
    p_sudo.add_argument("command", nargs=argparse.REMAINDER)

    p_rls = sub.add_parser("ls", help="list a remote folder (SFTP)")
    _add_conn_args(p_rls)
    p_rls.add_argument("path", nargs="?", default=".")

    p_cid = sub.add_parser("copy-id", help="install a public key on the remote "
                                           "host for password-less logins")
    _add_conn_args(p_cid)
    p_cid.add_argument("--public-key", default=None, metavar="FILE",
                       help="the .pub file (default: ~/.ssh/id_ed25519.pub, "
                            "then ~/.ssh/id_rsa.pub)")

    # --- no connection needed ---
    p_diag = sub.add_parser("diagnose", help="check whether a host's SSH port is "
                                             "reachable, without logging in")
    p_diag.add_argument("--host", required=True)
    p_diag.add_argument("--port", type=int, default=22)
    p_diag.add_argument("--json", action="store_true",
                        help="emit machine-readable JSON")

    p_sess = sub.add_parser("sessions", help="list the sessions saved in the GUI "
                                             "(usable with --session NAME)")
    p_sess.add_argument("--json", action="store_true",
                        help="emit machine-readable JSON")

    p_set = sub.add_parser("settings", help="list, read or change the GUI's settings "
                                            "(the GUI need not run)")
    actions = p_set.add_subparsers(dest="action")
    p_set.set_defaults(json=False)
    p_list = actions.add_parser("list", help="every setting and its value (the default)")
    p_get = actions.add_parser("get", help="print one setting's value")
    p_get.add_argument("key")
    p_put = actions.add_parser("set", help="check and save one setting")
    p_put.add_argument("key")
    p_put.add_argument("value", nargs="?",
                       help="the new value: true / false, a number, text, one of the "
                            "setting's choices, or JSON for a list. Left out for a "
                            "password, which is asked for")
    p_put.add_argument("--password-stdin", action="store_true",
                       help="read the password from standard input instead of asking")
    for p_one in (p_list, p_get, p_put):
        p_one.add_argument("--json", action="store_true",
                           help="emit machine-readable JSON")

    p_key = sub.add_parser("keygen", help="generate an RSA key pair (FILE and FILE.pub)")
    p_key.add_argument("path", help="private-key file to write")
    p_key.add_argument("--bits", type=int, default=3072)
    p_key.add_argument("--comment", default="nikshbridge")
    p_key.add_argument("--passphrase-stdin", action="store_true",
                       help="read a passphrase for the key from standard input")
    p_key.add_argument("--force", action="store_true",
                       help="overwrite an existing key file")

    p_upd = sub.add_parser("check-update", help="compare the installed version "
                                                "with the latest on PyPI")
    p_upd.add_argument("--json", action="store_true",
                       help="emit machine-readable JSON")

    from ..gui.options import add_gui_options
    add_gui_options(sub.add_parser(
        "gui", help="open the graphical app (same as nikshbridge ssh gui), or run it "
                    "inside another application with --embed / --control"))
    sub.add_parser("docs", help="open the documentation (same as nikshbridge ssh docs)")
    sub.add_parser("shortcut", help="create Desktop / Start-Menu shortcuts "
                                    "(same as nikshbridge ssh shortcut; Windows)")
    sub.add_parser("version", help="print the version (same as --version)")
    return parser


def _setting_value(field: dict, text: str):
    """*text* from the command line as the value *field* takes (checked after
    that by settings_api.apply, as a host program's is)."""
    kind = field["type"]
    if kind == "bool":
        words = {"true": True, "yes": True, "on": True, "1": True,
                 "false": False, "no": False, "off": False, "0": False}
        if text.strip().lower() not in words:
            raise _UsageError(f"{field['key']} must be true or false, not {text!r}.")
        return words[text.strip().lower()]
    if kind in ("int", "float"):
        try:
            return int(text) if kind == "int" else float(text)
        except ValueError:
            raise _UsageError(f"{field['key']} must be a number, not {text!r}.") from None
    if kind == "choices":                    # "adb,ssh", "" for none of them, "null" for not chosen
        return None if text.strip().lower() in ("null", "none") else [word.strip() for word in text.split(",") if word.strip()]
    if kind == "list":
        try:
            return json.loads(text)
        except ValueError as exc:
            raise _UsageError(f"{field['key']} must be a JSON list: {exc}") from None
    return text


def _settings(args) -> int:
    """`nikshbridge ssh settings`: the GUI's settings without the GUI (no Qt needed).
    A password is never printed, only whether one is set."""
    from ..gui import settings_api
    fields = {f["key"]: f for s in settings_api.schema()["sections"] for f in s["fields"]}
    action = args.action or "list"
    if action != "list" and args.key not in fields:
        raise _UsageError(f"no setting {args.key!r}. There are: {', '.join(fields)}")

    def shown(value) -> str:
        if isinstance(value, dict) and "set" in value:
            return "(set)" if value["set"] else "(not set)"
        return value if isinstance(value, str) else json.dumps(value)
    if action == "list":
        values = settings_api.values()
        if args.json:
            print(json.dumps(values, indent=2))
        else:
            for key, value in values.items():
                print(f"{key:26} {shown(value)}")
        return 0
    if action == "get":
        value = settings_api.values()[args.key]
        print(json.dumps(value) if args.json else shown(value))
        return 0
    field = fields[args.key]
    if field["type"] == "secret":
        if args.value is not None:
            raise _UsageError("a password is not taken from the command line, where other "
                              "programs can read it: leave the value out, or use "
                              "--password-stdin.")
        value = (sys.stdin.readline().rstrip("\r\n") if args.password_stdin
                 else prompt_password(f"{field['label']} (empty removes it): ").reveal() or "")
    elif args.value is None or args.password_stdin:
        raise _UsageError(f"{args.key} needs a value.")
    else:
        value = _setting_value(field, args.value)
    result = settings_api.apply({args.key: value})
    if field["type"] == "secret" and value and result["ok"] \
            and not settings_api.values()[args.key]["set"]:
        result.update(ok=False, applied=[],
                      errors={args.key: "this system has no password vault that keeps it"})
    if args.json:
        print(json.dumps(result, indent=2))
    elif result["ok"]:
        print(f"{args.key} = {shown(settings_api.values()[args.key])}")
    if not result["ok"]:
        if not args.json:
            print(f"ERROR: {result['errors'].get(args.key)}", file=sys.stderr)
        return 2
    return 0


def _main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    if args.cmd == "version":
        print(f"nikshbridge {__version__}")
        return 0
    if args.cmd == "gui":
        from ..gui import options as gui_options
        gui_options.validate(build_parser(), args)
        return launch_gui(gui_options.to_argv(args))
    if args.cmd == "docs":
        return open_docs([])
    if args.cmd == "shortcut":
        return create_shortcut([])

    if args.cmd == "sessions":
        from ..gui.sessions import SessionStore
        rows = [{"name": s.get("name"), "type": s.get("type", "ssh"),
                 "host": s.get("host") or "", "port": s.get("port", 22),
                 "user": s.get("user") or "",
                 "jump_host": s.get("jhost") if s.get("use_jump") else "",
                 "device": s.get("device") if s.get("type") == "serial" else ""}
                for s in SessionStore().sessions]
        if args.json:
            print(json.dumps(rows, indent=2))
        elif not rows:
            print("No saved sessions. Create one in the GUI (nikshbridge).",
                  file=sys.stderr)
        else:
            for r in rows:
                target = (f"{r['user']}@{r['host']}:{r['port']}" if r["host"]
                          else r["device"])
                via = f"  via {r['jump_host']}" if r["jump_host"] else ""
                print(f"{r['name']:24} {r['type']:7} {target}{via}")
        return 0

    if args.cmd == "settings":
        return _settings(args)

    if args.cmd == "diagnose":
        from .engine.core import SSHHandler
        report = SSHHandler(SSHConfig(host=args.host, port=args.port),
                            quiet=True).diagnose()
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(report["verdict"])
        return 0 if report["reachable"] else 1

    if args.cmd == "keygen":
        target = os.path.expanduser(args.path)
        if os.path.exists(target) and not args.force:
            raise _UsageError(f"{target} already exists (pass --force to replace it).")
        passphrase = (sys.stdin.readline().rstrip("\r\n") or None) \
            if args.passphrase_stdin else None
        from .engine.tunnel import generate_keypair
        public = generate_keypair(target, bits=args.bits, passphrase=passphrase,
                                  comment=args.comment)
        print(f"Wrote {target} and {target}.pub", file=sys.stderr)
        print(public)
        return 0

    if args.cmd == "check-update":
        from .. import update
        latest = update.latest_version()
        newer = update.is_newer(latest)
        if args.json:
            print(json.dumps({"installed": __version__, "latest": latest,
                              "update_available": newer}, indent=2))
        elif latest is None:
            print("Could not reach PyPI to check for updates.", file=sys.stderr)
        elif newer:
            print(f"nikshbridge {latest} is available (installed: {__version__}). "
                  f"Update with: pip install -U nikshbridge")
        else:
            print(f"nikshbridge {__version__} is the latest version.")
        return 1 if latest is None else 0

    # setup-server takes no connection args and runs the bundled PowerShell script
    if args.cmd == "setup-server":
        forward = ["-Port", str(args.port)]
        if args.install_pip:
            forward.append("-InstallPip")
        return setup_server_main(forward)

    # store-credential is handled without a connection
    if args.cmd == "store-credential":
        login_user = f"{args.domain}\\{args.user}" if args.domain else args.user
        key = _vault_key(login_user, args.host)
        store = CredentialStore(args.service)
        store.set(key, prompt_password(f"Password to store for {key}: "))
        print(f"Stored credential for {key!r} in service {args.service!r}.")
        return 0

    # serial commands need no SSH connection
    if args.cmd == "list-serial":
        from .engine.serial_handler import list_serial_ports
        ports = list_serial_ports()
        if args.json:
            print(json.dumps(ports, indent=2))
        else:
            for p in ports:
                print(f"{p['device']:12} {p['description']}")
        return 0

    if args.cmd == "serial-monitor":
        from .engine.serial_handler import SerialHandler
        print(f"Monitoring {args.port} @ {args.baud} (Ctrl+C to stop)...",
              file=sys.stderr)
        try:
            with SerialHandler(args.port, baudrate=args.baud, quiet=True) as ser:
                res = ser.stream(on_line=print, match=args.match,
                                 stop_on_match=args.stop_on_match,
                                 save_to=args.save, timeout=args.timeout)
            if args.match:
                print(f"\n[{len(res['matches'])} matched lines]", file=sys.stderr)
            return 0
        except KeyboardInterrupt:
            return 130

    # install-ssh-remote uses WinRM (not SSH) — handle before the SSH connection
    if args.cmd == "install-ssh-remote":
        from .engine.winrm_bootstrap import enable_openssh_via_winrm_offline
        login_user = f"{args.domain}\\{args.user}" if args.domain else args.user
        if args.timeout is not None and not args.timeout > 0:
            raise _UsageError("--timeout must be a number of seconds above 0.")
        pw = _winrm_password(args, login_user)
        from . import openssh
        try:
            openssh_dir = openssh.fetch(lambda m: print(m, file=sys.stderr))
        except OSError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        extra = {} if args.timeout is None else {"command_timeout": args.timeout}
        try:
            res = enable_openssh_via_winrm_offline(
                args.host, args.user, pw.reveal(), openssh_dir,
                domain=args.domain, ssh_port=args.ssh_port,
                winrm_port=args.winrm_port,
                log=lambda m: print(m, file=sys.stderr), **extra)
            print(f"OpenSSH installed on {args.host} (sshd: {res.get('status')}).")
            return 0
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    rc = 0
    with _connect(args) as ssh:
        if args.cmd == "run":
            cmd = _command_line(args.command)
            if not cmd:
                print("No command given.", file=sys.stderr)
                return 2
            res = ssh.run(cmd, timeout=args.timeout)
            if not args.json:
                if res.stdout:
                    sys.stdout.write(res.stdout)
                if res.stderr:
                    sys.stderr.write(res.stderr)
                return res.exit_code
            _output(args, res)
            return res.exit_code
        elif args.cmd == "push":
            _output(args, ssh.push(args.local, args.remote,
                                   recursive=args.recursive))
        elif args.cmd == "pull":
            _output(args, ssh.pull(args.remote, args.local,
                                   recursive=args.recursive))
        elif args.cmd == "info":
            _output(args, {"host": args.host, "remote_os": ssh.detect_os(),
                           "connected": ssh.is_connected})
        elif args.cmd == "stream":
            cmd = _command_line(args.command)
            if not cmd:
                print("No command given.", file=sys.stderr)
                return 2
            print(f"Streaming '{cmd}' (Ctrl+C to stop)...", file=sys.stderr)
            try:
                res = ssh.stream(cmd, on_line=print, match=args.match,
                                 stop_on_match=args.stop_on_match,
                                 save_to=args.save)
                if args.match:
                    print(f"\n[{len(res['matches'])} matched lines]",
                          file=sys.stderr)
            except KeyboardInterrupt:
                rc = 130
        elif args.cmd == "scan-ports":
            ports = ssh.remote_serial_ports()
            if args.json:
                print(json.dumps(ports, indent=2))
            else:
                if not ports:
                    print("No serial ports found on the remote host.",
                          file=sys.stderr)
                for p in ports:
                    print(f"{p['device']:10} {p.get('description', '')}")
        elif args.cmd == "serial-ssh":
            if args.send:
                ssh.serial_write(args.device, args.send, baudrate=args.baud)
            print(f"Monitoring {args.device} @ {args.baud} on {args.host} "
                  f"(Ctrl+C to stop)...", file=sys.stderr)
            try:
                # serial_stream stops its own remote reader when it ends (also
                # on Ctrl+C). No serial_release here: that stops the port's
                # tracked holder, which may be the GUI's live session on it.
                res = ssh.serial_stream(args.device, baudrate=args.baud,
                                        on_line=print, match=args.match,
                                        stop_on_match=args.stop_on_match,
                                        save_to=args.save, force=args.force)
                if args.match:
                    print(f"\n[{len(res['matches'])} matched lines]",
                          file=sys.stderr)
            except KeyboardInterrupt:
                rc = 130
        elif args.cmd == "forward":
            import time as _time
            fwd = ssh.forward_local(args.to_host, args.to_port,
                                    local_port=args.local_port)
            lp = getattr(fwd, "local_port", args.local_port)
            print(f"Forwarding localhost:{lp} -> {args.to_host}:{args.to_port} "
                  f"via {args.host}  (Ctrl+C to stop)...", file=sys.stderr)
            try:
                while ssh.is_connected:
                    _time.sleep(1)
                print(f"The SSH connection to {args.host} dropped; forward "
                      f"closed.", file=sys.stderr)
                rc = 1
            except KeyboardInterrupt:
                rc = 130
            finally:
                try:
                    fwd.close()
                except Exception:
                    pass
        elif args.cmd == "sudo":
            cmd = _command_line(args.command)
            if not cmd:
                print("No command given.", file=sys.stderr)
                return 2
            res = ssh.sudo(cmd, timeout=args.timeout, get_pty=args.pty)
            if args.json:
                _output(args, res)
            else:
                if res.stdout:
                    sys.stdout.write(res.stdout)
                if res.stderr:
                    sys.stderr.write(res.stderr)
            return res.exit_code
        elif args.cmd == "ls":
            import stat as _stat
            import time as _time
            rows = []
            for entry in ssh.listdir_attr(args.path):
                mode = entry.st_mode or 0
                rows.append({"name": entry.filename, "is_dir": _stat.S_ISDIR(mode),
                             "size": entry.st_size or 0, "mtime": entry.st_mtime or 0,
                             "mode": _stat.filemode(mode) if mode else ""})
            rows.sort(key=lambda r: (not r["is_dir"], r["name"].lower()))
            if args.json:
                print(json.dumps(rows, indent=2))
            else:
                for r in rows:
                    when = _time.strftime("%Y-%m-%d %H:%M", _time.localtime(r["mtime"]))
                    print(f"{r['mode']:10} {r['size']:>12} {when}  "
                          f"{r['name']}{'/' if r['is_dir'] else ''}")
        elif args.cmd == "copy-id":
            public = args.public_key
            if not public:
                for candidate in ("~/.ssh/id_ed25519.pub", "~/.ssh/id_rsa.pub"):
                    if os.path.exists(os.path.expanduser(candidate)):
                        public = candidate
                        break
            if not public:
                raise _UsageError("no public key found; pass --public-key FILE "
                                  "(create one with: nikshbridge ssh keygen FILE).")
            if not ssh.copy_id(public_key_file=public):
                print("The remote host did not accept the key install.",
                      file=sys.stderr)
                return 1
            print(f"Installed {os.path.expanduser(public)} on {args.host}.")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

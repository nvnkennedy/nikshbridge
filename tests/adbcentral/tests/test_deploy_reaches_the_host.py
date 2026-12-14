"""What stood between a remote deploy and a lab PC.

The Microsoft Store's stand-in for Python was taken for Python, a PC without
internet access was left without NikShBridge, the script travelled on a
command line that has room for 8191 characters, a network Windows calls
Public was cut off the log, and WinRM that is off took minutes to show.
"""
import hashlib
import io
import os
import socket
import subprocess
import sys
import time
import zipfile

import pytest

from adbcentral import remote_deploy as rd
from test_deploy_missing_adb import _calls, host, windows_only  # noqa: F401

_REAL_NO_ANSWER = rd._no_answer
_REAL_OWN_WHEEL = rd._own_wheel


# ---- Python on the host ----
@windows_only
def test_the_store_stub_is_passed_over(host, monkeypatch):  # noqa: F811
    folder, deploy = host
    (folder / "adb").write_text("")
    stub = folder / "WindowsApps"
    stub.mkdir()
    (stub / "python.cmd").write_text(
        "@echo Python was not found; run without arguments to install from the Microsoft Store\r\n"
        "@exit /b 9009\r\n", encoding="ascii")
    monkeypatch.setenv("PATH", str(stub) + os.pathsep + os.environ["PATH"])
    ok, lines = deploy()
    assert ok, "\n".join(lines)


@windows_only
def test_py_is_tried_when_python_is_only_the_stub(host):  # noqa: F811
    folder, deploy = host
    (folder / "adb").write_text("")
    (folder / "python.cmd").rename(folder / "py.cmd")
    (folder / "python.cmd").write_text("@exit /b 9009\r\n", encoding="ascii")
    ok, lines = deploy()
    assert ok, "\n".join(lines)


@windows_only
def test_no_python_at_all_is_said(host):  # noqa: F811
    folder, deploy = host
    (folder / "python.cmd").unlink()
    ok, lines = deploy()
    assert not ok and lines[-1].startswith("[ERROR] lab-pc: Python ")
    assert "for all users" in lines[-1]
    assert not (folder / "calls.log").exists()


@windows_only
def test_a_python_that_is_only_in_the_registry_is_found(tmp_path, monkeypatch):
    """Only looks: it runs the Python it finds with one harmless line."""
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    monkeypatch.setenv("PATH", system + os.pathsep
                       + os.path.join(system, "WindowsPowerShell", "v1.0"))
    script = rd._find_python_ps() + "\n'FOUND:' + (Find-Python)\n\n"
    said = subprocess.run(rd._READ_SCRIPT, input=script.encode("ascii"), capture_output=True,
                          timeout=120, cwd=str(tmp_path)).stdout.decode("utf-8", "replace")
    found = said.split("FOUND:", 1)[1].strip()
    if not found:
        pytest.skip("no python.org Python registered on this PC")
    assert os.path.basename(found).lower() == "python.exe" and os.path.exists(found)


# ---- a host without internet access ----
@windows_only
@pytest.mark.parametrize("had_one", [False, True])
def test_a_host_that_cannot_download_gets_the_wheel_from_here(host, monkeypatch, had_one):  # noqa: F811
    folder, deploy = host
    monkeypatch.setattr(rd, "current_version", lambda: "6.1.0")
    (folder / "adb").write_text("")
    (folder / "offline").write_text("")
    if not had_one:
        (folder / "no-adbcentral").write_text("")
    ok, lines = deploy(update=True)
    assert ok, "\n".join(lines)
    assert (folder / "installed").read_bytes() == rd._own_wheel("6.1.0")
    assert any(line.startswith("[INFO] lab-pc: ") and "sent from this PC" in line for line in lines)
    installs = [call for call in _calls(folder) if call.startswith("-m pip install")]
    assert len(installs) == 2 and "--no-index" in installs[1]
    assert not (folder / "nikshbridge_deploy").exists()  # nothing is left behind


@windows_only
def test_without_a_wheel_to_send_the_host_is_told_plainly(host, monkeypatch):  # noqa: F811
    folder, deploy = host

    def none(version):
        raise OSError("getaddrinfo failed")

    monkeypatch.setattr(rd, "_own_wheel", none)
    for name in ("adb", "offline", "no-adbcentral"):
        (folder / name).write_text("")
    ok, lines = deploy(update=True)
    assert not ok
    assert "NikShBridge is not on that PC" in lines[-1] and "pip install nikshbridge" in lines[-1]
    assert not any("serve" in call for call in _calls(folder))


@windows_only
def test_without_a_wheel_to_send_an_older_one_there_still_serves(host, monkeypatch):  # noqa: F811
    folder, deploy = host
    monkeypatch.setattr(rd, "_own_wheel", lambda version: (_ for _ in ()).throw(OSError("offline")))
    for name in ("adb", "offline"):
        (folder / name).write_text("")
    ok, lines = deploy(update=True)
    assert ok, "\n".join(lines)
    assert any(line.startswith("[WARNING] lab-pc: ") and "0.9" in line for line in lines)


@windows_only
def test_no_update_on_a_host_without_nikshbridge_is_said(host):  # noqa: F811
    folder, deploy = host
    (folder / "no-adbcentral").write_text("")
    ok, lines = deploy(update=False)
    assert not ok and "NikShBridge is not on that PC" in lines[-1]


def test_this_pcs_own_copy_is_packed_as_a_wheel(tmp_path, monkeypatch):
    """An installed NikShBridge needs no internet to hand itself on."""
    package = tmp_path / "site"
    (package / "nikshbridge" / "__pycache__").mkdir(parents=True)
    (package / "nikshbridge" / "__init__.py").write_text('__version__ = "6.1.0"\n')
    (package / "nikshbridge" / "__pycache__" / "x.pyc").write_bytes(b"x")
    info = package / "nikshbridge-6.1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: nikshbridge\nVersion: 6.1.0\n")
    (info / "WHEEL").write_text("Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
    (info / "INSTALLER").write_text("pip\n")
    (info / "direct_url.json").write_text("{}")
    names = ["nikshbridge/__init__.py", "nikshbridge/__pycache__/x.pyc", "../Scripts/nikshbridge.exe",
             *(f"{info.name}/{n}" for n in ("METADATA", "WHEEL", "INSTALLER", "direct_url.json", "RECORD"))]
    (info / "RECORD").write_text("".join(f"{n},,\n" for n in names))
    monkeypatch.syspath_prepend(str(package))
    monkeypatch.setattr(rd, "_download_wheel", lambda version: pytest.fail("downloaded"))
    data = _REAL_OWN_WHEEL("6.1.0")
    with zipfile.ZipFile(io.BytesIO(data)) as wheel:
        assert sorted(wheel.namelist()) == [
            "nikshbridge-6.1.0.dist-info/METADATA", "nikshbridge-6.1.0.dist-info/RECORD",
            "nikshbridge-6.1.0.dist-info/WHEEL", "nikshbridge/__init__.py"]
        assert "nikshbridge/__init__.py,sha256=" in wheel.read("nikshbridge-6.1.0.dist-info/RECORD").decode()
    wheel = tmp_path / "nikshbridge-6.1.0-py3-none-any.whl"
    wheel.write_bytes(data)
    target = tmp_path / "there"
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-index", "--no-deps",
                    "--disable-pip-version-check", "--target", str(target), str(wheel)],
                   check=True, timeout=120)
    assert (target / "nikshbridge" / "__init__.py").read_text() == '__version__ = "6.1.0"\n'


def test_a_copy_that_is_no_installed_package_downloads_the_wheel(monkeypatch):
    monkeypatch.setattr(rd, "_download_wheel", lambda version: b"wheel of " + version.encode())
    assert _REAL_OWN_WHEEL("0.0.1") == b"wheel of 0.0.1"


# ---- the script ----
def test_no_command_line_grows_with_the_script():
    script = rd._deploy_script(update=True, port=65535, wheel="https://example.com/" + "x" * 4000,
                               sent=hashlib.sha256(b"").hexdigest())
    assert "65535" in script
    script.encode("ascii")  # standard input has no encoding of its own
    assert max(len(rd._READ_SCRIPT), len(rd._RECEIVE_WHEEL)) < 1000


@pytest.mark.parametrize("command", [
    "Get-FileHash", "New-Guid", "New-TemporaryFile", "Format-Hex", "Import-PowerShellDataFile",
    "Expand-Archive", "Compress-Archive"])
def test_no_script_uses_what_powershell_7_hides(command):
    """Started from PowerShell 7, Windows PowerShell inherits its module path
    and does not find the commands it keeps in script modules: the wheel that
    was sent "arrived damaged" there, as its hash could not be read."""
    package = os.path.dirname(rd.__file__)
    for folder, _dirs, names in os.walk(package):
        for name in names:
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    used = [line for line in fh
                            if command in line and not line.lstrip().startswith("#")]
                assert used == [], name


# ---- a network Windows calls Public ----
@windows_only
def test_a_public_network_is_a_warning_of_its_own(host):  # noqa: F811
    """It stood behind the first 220 characters of the status line."""
    folder, deploy = host
    for name in ("adb", "public"):
        (folder / name).write_text("")
    ok, lines = deploy()
    assert ok, "\n".join(lines)
    warning = next(line for line in lines if line.startswith("[WARNING]"))
    assert "that PC is on 'Labor M\u00fcnchen', a Public network" in warning
    assert warning.endswith("for other PCs there to connect")


# ---- WinRM that is off ----
def test_a_closed_winrm_port_is_said_at_once(monkeypatch):
    with socket.socket() as taken:  # a port nobody listens on
        taken.bind(("127.0.0.1", 0))
        port = taken.getsockname()[1]
        monkeypatch.setattr(rd, "_no_answer", _REAL_NO_ANSWER)
        monkeypatch.setattr(rd, "_run_ps", lambda *a, **k: pytest.fail("tried WinRM"))
        started = time.monotonic()
        ok, lines = rd._deploy_one("127.0.0.1", "LAB\\admin", "pw", update=True, port=5037,
                                   test_only=True, winrm_port=port, use_ssl=False, host_timeout=60)
    assert not ok and time.monotonic() - started < rd.PORT_TIMEOUT + 3
    assert f"port {port}" in lines[-1] and "Enable-PSRemoting -Force" in lines[-1]
    assert "Remote Desktop" in lines[-1]


def test_a_name_nobody_knows_is_said_as_such(monkeypatch):
    def unknown(*a, **k):
        raise socket.gaierror(11001, "getaddrinfo failed")

    monkeypatch.setattr(rd.socket, "create_connection", unknown)
    assert "no PC with that name" in _REAL_NO_ANSWER("lab-pcc", 5985)


def test_the_wheel_is_fetched_as_the_tools_are(monkeypatch):
    """Behind a company's proxy script only Windows' own way goes out, and
    the Windows app has no installed copy to send."""
    from adbcentral import toolsdl

    asked = []

    def download(url, dest, **_kw):
        asked.append(url)
        with open(dest, "wb") as fh:
            fh.write(b"the wheel")

    monkeypatch.setattr(toolsdl, "_download", download)
    assert rd._download_wheel("6.1.0") == b"the wheel"
    assert asked == [rd.wheel_url("6.1.0")]

"""The WinRM session behind "Deploy serve".

The endpoint was built as ``http://HOST:PORT/wsman``, so an IPv6 host's colons
ran into the port's; it goes in brackets now.  The runner strips what the remote
printed, or keeps it as printed for output read line by line.
"""
import sys
import types

import pytest

from adbcentral import remote_deploy


@pytest.fixture
def fake_winrm(monkeypatch):
    """A pywinrm stand-in that records the endpoint of every session."""
    endpoints = []

    class Session:
        def __init__(self, endpoint, **_kwargs):
            endpoints.append(endpoint)

    monkeypatch.setitem(sys.modules, "winrm", types.SimpleNamespace(Session=Session))
    return endpoints


@pytest.mark.parametrize("host, ssl, endpoint", [
    ("10.0.0.5", False, "http://10.0.0.5:5985/wsman"),
    ("lab-pc.corp.local", True, "https://lab-pc.corp.local:5986/wsman"),
    ("fd00::5", False, "http://[fd00::5]:5985/wsman"),
    ("[fd00::5]", True, "https://[fd00::5]:5986/wsman"),
])
def test_the_endpoint_keeps_an_ipv6_host_in_brackets(fake_winrm, host, ssl, endpoint):
    remote_deploy._session(host, "DOMAIN\\user", "pw", winrm_port=5986 if ssl else 5985,
                           use_ssl=ssl)
    assert fake_winrm == [endpoint]


@pytest.fixture
def replies(monkeypatch):
    """Every WinRM session answers with padded output."""
    ran = []

    class Protocol:
        def open_shell(self):
            return "shell"

        def run_command(self, shell, command, *, console_mode_stdin=True):
            ran.append((command, console_mode_stdin))
            return "command"

        def send_command_input(self, shell, command, data, end=False):
            ran.append((data, end))

        def get_command_output(self, shell, command):
            return b"  FFMPEG:C:\\ff.exe\r\n\r\n", b" warning \n", 0

        def cleanup_command(self, shell, command):
            ran.append("cleaned up")

        def close_shell(self, shell):
            ran.append("closed")

    session = types.SimpleNamespace(protocol=Protocol())
    monkeypatch.setattr(remote_deploy, "_session", lambda *a, **k: session)
    return ran


def test_the_deploy_strips_what_the_remote_printed(replies):
    code, out, err = remote_deploy._run_ps("pc", "u", "p", "'x'", winrm_port=5985)
    assert (code, out, err) == (0, "FFMPEG:C:\\ff.exe", "warning")


def test_output_read_line_by_line_is_kept_as_printed(replies):
    code, out, err = remote_deploy._run_ps("pc", "u", "p", "Get-Command ffmpeg",
                                           winrm_port=5985, strip=False)
    # the script goes to standard input: a command line has room for 8191
    # characters, and encoded ones are stopped by virus scanners
    command, sent = replies[0], replies[1]
    assert command == ("powershell -NoProfile -NonInteractive -Command -", False)
    assert sent == (b"Get-Command ffmpeg\n\n", True)
    assert replies[2:] == ["cleaned up", "closed"]
    assert (code, out, err) == (0, "  FFMPEG:C:\\ff.exe\r\n\r\n", " warning \n")

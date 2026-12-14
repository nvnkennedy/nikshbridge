"""One adb for everything: a program that holds NikShBridge reads which adb and
scrcpy NikShBridge runs (path and release), also while no NikShBridge window
runs, in the GUI's order: ``tools.resolved()`` and ``nikshbridge adb tools
--json``.  Reading the releases runs ``adb version`` and ``scrcpy --version``
only, never anything that starts an adb server.  Fake files only."""
import json
import os
import subprocess

import pytest

from adbcentral import cli, tools
from adbcentral.gui import settings

EXE = ".exe" if os.name == "nt" else ""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """A settings file and a tools folder of this test's own, nothing on PATH
    or in an SDK, and no cached choice or release."""
    monkeypatch.setattr(settings, "_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings, "_cache", None)
    monkeypatch.setattr(settings, "_unreadable", None)
    monkeypatch.setattr(tools, "managed_tools_dir", lambda: str(tmp_path / "tools"))
    monkeypatch.setattr(tools, "_bundled_candidates", lambda name: [])
    monkeypatch.setattr(tools, "_on_path", lambda name: None)
    monkeypatch.setattr(tools, "_sdk_candidates", lambda name: [])
    monkeypatch.delenv("NIKSHBRIDGE_ADB", raising=False)
    monkeypatch.delenv("NIKSHBRIDGE_SCRCPY", raising=False)
    monkeypatch.setattr(tools, "_VERSIONS", {})
    tools.clear_tools_cache()
    yield
    tools.clear_tools_cache()


@pytest.fixture
def runs(monkeypatch):
    """What each fake tool says when asked its release; every command run."""
    asked = []
    releases = {}

    def adb_version(exe, timeout=15.0):
        asked.append([exe, "version"])
        return f"Android Debug Bridge version 1.0.41\nVersion {releases[exe]}-13206524\n"

    def run(cmd, **kwargs):
        asked.append(list(cmd))
        said = f"scrcpy {releases[cmd[0]]} <https://github.com/Genymobile/scrcpy>\n"
        return subprocess.CompletedProcess(cmd, 0, said.encode(), b"")

    monkeypatch.setattr(tools, "_adb_version_output", adb_version)
    monkeypatch.setattr(tools.subprocess, "run", run)
    return asked, releases


def _tool(folder, name, release, releases):
    path = folder / f"{name}{EXE}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    releases[str(path)] = release
    return str(path)


def test_the_copies_adb_central_runs_with_their_releases(tmp_path, runs):
    asked, releases = runs
    adb = _tool(tmp_path / "tools" / "platform-tools", "adb", "36.0.0", releases)
    scrcpy = _tool(tmp_path / "tools" / "scrcpy", "scrcpy", "3.3.1", releases)
    assert tools.resolved() == {
        "adb": {"path": adb, "version": "36.0.0", "source": "nikshbridge", "error": None},
        "scrcpy": {"path": scrcpy, "version": "3.3.1", "source": "nikshbridge", "error": None},
    }
    # a release is read from the executable itself; nothing starts a server
    assert asked == [[adb, "version"], [scrcpy, "--version"]]
    assert not any(word in ("start-server", "fork-server", "devices") for argv in asked
                   for word in argv)


def test_the_settings_copy_when_it_is_pinned(tmp_path, runs):
    _asked, releases = runs
    _tool(tmp_path / "tools" / "platform-tools", "adb", "36.0.0", releases)
    mine = _tool(tmp_path / "sdk" / "platform-tools", "adb", "34.0.5", releases)
    settings.update({"adb_path": mine})
    # not pinned: the newest of the two runs, as in the window
    assert tools.resolved()["adb"]["version"] == "36.0.0"
    settings.update({"adb_path_pinned": True})
    assert tools.resolved()["adb"] == {"path": mine, "version": "34.0.5", "source": "setting",
                                       "error": None}


def test_the_environment_wins_and_a_wrong_one_says_why(tmp_path, runs, monkeypatch):
    _asked, releases = runs
    _tool(tmp_path / "tools" / "platform-tools", "adb", "36.0.0", releases)
    chosen = _tool(tmp_path / "chosen", "adb", "35.0.2", releases)
    monkeypatch.setenv("NIKSHBRIDGE_ADB", chosen)
    assert tools.resolved()["adb"] == {"path": chosen, "version": "35.0.2", "source": "env",
                                       "error": None}
    monkeypatch.setenv("NIKSHBRIDGE_ADB", str(tmp_path / "gone" / f"adb{EXE}"))
    found = tools.resolved()["adb"]
    assert found["path"] is None and found["version"] is None and "NIKSHBRIDGE_ADB=" in found["error"]


def test_none_found_is_none(runs):
    assert tools.resolved() == {
        "adb": {"path": None, "version": None, "source": None, "error": None},
        "scrcpy": {"path": None, "version": None, "source": None, "error": None},
    }


def test_the_release_is_read_by_adb_version_only(fake_adb, monkeypatch):
    """The real way a release is read (adbproc, as every adb client): the
    one command is ``adb version``, which starts no server."""
    fake_adb.add("version", "Android Debug Bridge version 1.0.41\nVersion 36.0.0-13206524\n")
    found = tools.resolved()["adb"]
    assert found["path"] == os.environ["NIKSHBRIDGE_ADB"] and found["version"] == "36.0.0"
    assert fake_adb.calls == [[found["path"], "version"]]


def test_tools_json_prints_the_same(tmp_path, runs, capsys):
    _asked, releases = runs
    _tool(tmp_path / "tools" / "platform-tools", "adb", "36.0.0", releases)
    _tool(tmp_path / "tools" / "scrcpy", "scrcpy", "3.3.1", releases)
    expected = tools.resolved()
    capsys.readouterr()
    assert cli.main(["tools", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == expected
    assert cli.main(["--json", "tools"]) == 0  # --json before the command too
    assert json.loads(capsys.readouterr().out) == expected


def test_tools_json_exits_3_when_one_is_missing(tmp_path, runs, capsys):
    _asked, releases = runs
    _tool(tmp_path / "tools" / "platform-tools", "adb", "36.0.0", releases)
    assert cli.main(["tools", "--json"]) == 3
    found = json.loads(capsys.readouterr().out)
    assert found["adb"]["version"] == "36.0.0" and found["scrcpy"]["path"] is None


def test_tools_without_json_still_asks_for_a_subcommand(capsys):
    """Unchanged: only --json goes without one."""
    with pytest.raises(SystemExit) as ended:
        cli.main(["tools"])
    assert ended.value.code == 2
    err = capsys.readouterr().err
    assert err.splitlines() == [
        "usage: nikshbridge adb tools [-h] [--json] {status,doctor} ...",
        "nikshbridge adb tools: error: the following arguments are required: tools_cmd",
    ]

"""No test process may reach the real settings, the password store, an adb server or a phone; and no kind knows another."""

import ast
import os
from pathlib import Path

from conftest import ROOT

PACKAGE = Path(ROOT) / "nikshbridge"


def test_the_profile_is_not_a_persons():
    home = os.path.expanduser("~")
    assert "nikshbridge-" in home, home
    for name in ("APPDATA", "LOCALAPPDATA", "NIKSHBRIDGE_HOME", "TEMP"):
        assert os.environ[name].startswith(home), name
    assert os.environ["ANDROID_ADB_SERVER_PORT"] != "5037"


def test_no_password_store_is_open():
    import keyring
    assert "null" in type(keyring.get_keyring()).__module__


def test_the_state_is_in_that_profile():
    from nikshbridge import paths
    assert paths.state_path("settings.json").startswith(os.path.expanduser("~"))


def test_no_real_adb_is_within_reach():
    import pytest

    from nikshbridge.adb import exceptions, tools
    for find in (tools.find_adb, tools.find_scrcpy):
        with pytest.raises(exceptions.ADBNotFoundError):
            find()


def _imports(path):
    """The parts of nikshbridge a file imports, as dotted names below the package."""
    here = path.relative_to(PACKAGE).parent.parts
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = ".".join([*here[:len(here) - node.level + 1], *(node.module or "").split(".")]).strip(".")
            elif (node.module or "").startswith("nikshbridge"):
                base = node.module[len("nikshbridge"):].strip(".")
            else:
                continue
            yield from ((f"{base}.{a.name}".strip("."), node.lineno) for a in node.names)


def _knows(folder, *others):
    found = []
    for path in (PACKAGE / folder).rglob("*.py"):
        for name, line in _imports(path):
            if any(name == o or name.startswith(o + ".") for o in others):
                found.append(f"{path.relative_to(PACKAGE).as_posix()}:{line} imports {name}")
    return found


def test_one_kind_never_imports_another():
    assert _knows("adb", "ssh") == []
    assert _knows("ssh", "adb") == []


def test_the_worker_and_the_engines_know_no_window():
    assert _knows("worker", "gui", "adb", "ssh") == []
    assert _knows("ssh/engine", "gui") == []
    assert [x for x in _knows("adb", "gui", "ssh") if not x.startswith("adb/gui/")] == []

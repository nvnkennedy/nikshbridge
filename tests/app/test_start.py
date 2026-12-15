"""How the program is started: commands, shortcuts."""

import os
import subprocess
import sys

import pytest

from conftest import ROOT

from nikshbridge.ssh import cli


def run(*args):
    return subprocess.run([sys.executable, "-m", "nikshbridge", *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding="utf-8", timeout=60)


def test_version_and_help():
    from nikshbridge import __version__
    assert run("--version").stdout.strip() == f"nikshbridge {__version__}"
    done = run("--help")
    assert done.returncode == 0 and "nikshbridge ssh" in done.stdout and "nikshbridge adb" in done.stdout


def test_the_ssh_command_says_how_it_is_called():
    done = run("ssh", "--help")
    assert done.returncode == 0 and "nikshbridge ssh" in done.stdout and "shellcentral" not in done.stdout.lower()


def test_shortcuts_start_the_package_outside_site_packages(tmp_path, monkeypatch):
    """python -m puts the folder it starts in before the standard library: never site-packages."""
    folder = os.path.dirname(sys.executable)
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "Lib" / "site-packages" / "nikshbridge" / "ssh" / "cli.py"))
    spec = cli.shortcut_spec()
    assert (spec["workdir"], spec["args"]) == (folder, "-m nikshbridge")
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "src" / "nikshbridge" / "ssh" / "cli.py"))
    assert cli.shortcut_spec()["workdir"] == str(tmp_path / "src")


def test_passwords_of_the_command_line_have_a_name_of_their_own(monkeypatch):
    import keyring
    vault = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, name: vault.get((service, name)))
    monkeypatch.setattr(keyring, "set_password", lambda service, name, value: vault.__setitem__((service, name), value))
    monkeypatch.setattr(cli, "prompt_password", lambda _prompt: cli.Secret("good"))
    assert cli.main(["store-credential", "--user", "u", "--host", "h"]) == 0
    assert vault == {("nikshbridge", "u@h"): "good"}


def test_no_text_or_command_names_an_old_tool():
    """Outside the engines (and the list of what they left on a PC) no string says the old tools' names: they would be shown or run."""
    import ast
    import re
    from pathlib import Path
    inner = re.compile(r"shellcentral[.-](127|indicator|logs|target|no-such|sshd|\\w+$)|^[\\w.-]*shellcentral[\\w.-]*$|_shellcentral|shellcentral_", re.I)
    found = []
    package = Path(ROOT) / "nikshbridge"
    for path in package.rglob("*.py"):
        name = path.relative_to(package).as_posix()
        if name.startswith(("ssh/engine/", "adb/")) or name in ("old_tools.py", "embed_client.py", "embed_qt.py", "bundled.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body
                and isinstance(n.body[0], ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                if re.search("shellcentral|shell central|adbcentral|adb central", node.value, re.I) and not inner.search(node.value) \
                        and not re.search("ADB Central (/|or) Shell Central", node.value):      # (taking over from both, by their names)
                    found.append(f"{name}:{node.lineno} {node.value[:60]!r}")
    assert not found, "\n".join(found)


def test_an_unknown_word_opens_no_window(capsys):
    """Who forgets "adb" gets told, not a window."""
    from nikshbridge.__main__ import main
    assert main(["devices"]) == 2 and "nikshbridge adb devices" in capsys.readouterr().err
    assert main(["copy-id"]) == 2 and "nikshbridge ssh copy-id" in capsys.readouterr().err
    assert main(["nonsense"]) == 2


def test_the_parts_can_be_set_by_a_host_and_by_command():
    from nikshbridge.gui import settings, settings_api
    before = settings.get("parts")
    try:
        parts = next(f for group in settings_api.schema()["sections"] for f in group["fields"] if f["key"] == "parts")
        assert [c["value"] for c in parts["choices"]] == ["adb", "ssh"]
        assert settings_api.apply({"parts": ["ssh", "adb"]})["ok"] and settings.get("parts") == ["adb", "ssh"]
        assert not settings_api.apply({"parts": ["what"]})["ok"] and settings.get("parts") == ["adb", "ssh"]
        assert settings_api.apply({"parts": None})["ok"] and settings.get("parts") is None
    finally:
        settings.save({"parts": before})


def test_the_advice_of_the_ssh_engine_names_commands_that_exist():
    import re
    from pathlib import Path

    import nikshbridge.ssh.engine as engine
    for path in Path(engine.__file__).parent.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.findall(r"shellcentral[- ](?:setup\b|install-ssh-remote|gui)", text), path.name
        assert "without a download" not in text and "no download" not in text, path.name


def test_the_window_comes_back_where_it_was(app):
    from PySide6.QtWidgets import QWidget

    from nikshbridge.gui.app import _place_file, remember_place, restore_place
    if os.path.exists(_place_file()):
        os.remove(_place_file())
    window, again = QWidget(), QWidget()
    assert not restore_place(again)                       # the first start
    window.setGeometry(60, 70, 640, 420)
    window.show()
    remember_place(window)
    assert restore_place(again) and again.geometry().size() == window.geometry().size() and not again.isMaximized()
    with open(_place_file(), "w", encoding="utf-8") as fh:
        fh.write('{"x": 90000, "y": 90000, "width": 640, "height": 420, "maximized": false}')
    assert not restore_place(QWidget())                   # that screen is gone
    with open(_place_file(), "w", encoding="utf-8") as fh:
        fh.write("broken")
    assert not restore_place(QWidget())
    for made in (window, again):
        made.deleteLater()


@pytest.mark.parametrize("follows", [False, True])
@pytest.mark.parametrize("parts", [[], ["ssh"], ["adb"], ["adb", "ssh"]])
def test_the_window_opens_and_closes_with_any_parts_on(app, parts, follows, monkeypatch):
    from nikshbridge.gui import settings
    from nikshbridge.gui.main_window import MainWindow
    before = settings.get("parts")
    settings.set_for_this_run({"parts": parts})
    monkeypatch.setattr(MainWindow, "_follows_devices", follows)
    monkeypatch.setattr(MainWindow, "watch_devices", (lambda self, on: None) if "adb" in parts else MainWindow.watch_devices)
    try:
        window = MainWindow()
        window.show()
        app.processEvents()
        assert window._act_kinds["adb"].isVisible() is ("adb" in parts) and window._act_kinds["ssh"].isVisible() is ("ssh" in parts)
        window._follow_parts()
        window.close()
        window.deleteLater()
    finally:
        settings.set_for_this_run({"parts": before})


def test_nothing_flashes_up_before_the_window(app, monkeypatch):
    """A widget shown before it is in its page is a window of its own for a moment."""
    import traceback

    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QWidget

    from nikshbridge.gui import settings
    from nikshbridge.gui.main_window import MainWindow
    from nikshbridge.gui.session_dialog import SessionDialog
    flashed = []

    class Look(QObject):
        def eventFilter(self, obj, event):  # noqa: N802 - Qt API
            if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow() and not isinstance(obj, (MainWindow, SessionDialog)):
                flashed.append((type(obj).__name__, obj.objectName(), "".join(traceback.format_stack(limit=5)[:-1])))
            return False
    look, before = Look(), settings.get("parts")
    settings.set_for_this_run({"parts": ["ssh"]})
    app.installEventFilter(look)
    try:
        window = MainWindow()
        window._follow_parts()
        window.show()
        app.processEvents()
        window.open_local_terminal()
        dialog = SessionDialog(window)
        dialog.show()
        app.processEvents()
        dialog.done(0)
    finally:
        app.removeEventFilter(look)
        settings.set_for_this_run({"parts": before})
    for session in window._all_sessions():
        window._close_session_widget(session)
    window.close()
    window.deleteLater()
    assert not flashed, "\n".join(map(str, flashed[0]))

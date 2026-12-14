"""The Desktop and Start-menu shortcuts: an icon that is still there after the
program that made them has ended, the app's AppUserModelID (the taskbar then
takes the running window and the shortcut for one app), a target that survives
an update; broken ones written again, deleted ones left deleted. And the
window's own icons and ID on a real window handle.

Windows finds the Desktop and the Start menu through the registry, not
USERPROFILE: every test here points them at a temporary folder, and replaces
subprocess.run (the PowerShell the shortcuts were once made with), so nothing
can write the real ones."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import zipfile

import pytest

from shellcentral import bundled, cli, winlink

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows shortcuts")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE_ICON = os.path.join(ROOT, "shellcentral", "assets", "icon.ico")


@pytest.fixture()
def folders(tmp_path, monkeypatch):
    """Desktop and Start menu in a temporary folder; no PowerShell."""
    desktop, programs = tmp_path / "Desktop", tmp_path / "Programs"
    desktop.mkdir()
    programs.mkdir()
    paths = [str(desktop / "NikShBridge.lnk"), str(programs / "NikShBridge.lnk")]
    monkeypatch.setattr(cli, "shortcut_paths", lambda name="NikShBridge": list(paths))
    ran = []

    def no_powershell(cmd, *args, **kwargs):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(subprocess, "run", no_powershell)
    return paths


def read(path):
    info = winlink.read(path)
    assert info is not None, f"no shortcut at {path}"
    return info


@pytest.fixture()
def single_file_exe(tmp_path, monkeypatch):
    """This process as the single-file exe: frozen, the package in its
    temporary _MEI folder, which goes when it ends."""
    exe = tmp_path / "Downloads" / "shellcentral-gui.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    mei = tmp_path / "Temp" / "_MEI00001a442"
    (mei / "shellcentral" / "assets").mkdir(parents=True)
    (mei / "shellcentral" / "assets" / "icon.ico").write_bytes(b"\0\0\1\0")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(mei), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(cli, "__file__", str(mei / "shellcentral" / "cli.py"))
    monkeypatch.setattr(bundled, "source_of_running_app", lambda: None)
    return exe, mei


def test_a_single_file_exe_makes_shortcuts_with_an_icon_that_lasts(folders, single_file_exe):
    """The user's shortcuts showed no icon: the single-file exe made them with
    the icon of its temporary folder (deleted when it ended), and gave the exe
    Python's arguments (-m shellcentral.gui)."""
    exe, mei = single_file_exe
    assert cli.create_desktop_shortcut()
    for path in folders:
        info = read(path)
        assert os.path.normcase(info["target"]) == os.path.normcase(str(exe))
        assert info["args"] == ""
        assert os.path.normcase(info["icon"]) == os.path.normcase(str(exe))  # its own icon
        assert not os.path.normcase(info["icon"]).startswith(os.path.normcase(str(mei)))
        assert info["app_id"] == bundled.APP_ID


def test_a_pip_install_makes_shortcuts_to_the_bundled_app_that_outlive_updates(
        folders, tmp_path, monkeypatch):
    app_zip = tmp_path / "shellcentral-gui.zip"
    with zipfile.ZipFile(app_zip, "w") as archive:
        archive.writestr("shellcentral-gui.exe", b"MZ")
    monkeypatch.setattr(bundled, "zip_path", lambda: str(app_zip))
    assert cli.create_desktop_shortcut()
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    for path in folders:
        info = read(path)
        assert os.path.normcase(info["target"]) == os.path.normcase(pyw)
        assert info["args"] == "-m shellcentral.bundled"         # whichever version is installed
        assert os.path.normcase(info["icon"]) == os.path.normcase(PACKAGE_ICON)
        assert info["app_id"] == bundled.APP_ID
    # a source checkout without the zip: the GUI from source
    monkeypatch.setattr(bundled, "zip_path", lambda: str(tmp_path / "none.zip"))
    assert cli.shortcut_spec()["args"] == "-m shellcentral.gui"


def test_shortcuts_start_outside_site_packages(tmp_path, monkeypatch):
    """python -m puts the folder it starts in ahead of the standard library: in
    site-packages, an old backport there (enum34, typing) broke the start. A
    source checkout that is not installed starts beside its package."""
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    site = tmp_path / "Lib" / "site-packages" / "shellcentral" / "cli.py"
    monkeypatch.setattr(cli, "__file__", str(site))
    assert cli.shortcut_spec()["workdir"] == os.path.dirname(pyw)
    checkout = tmp_path / "src" / "shellcentral" / "cli.py"
    monkeypatch.setattr(cli, "__file__", str(checkout))
    assert cli.shortcut_spec()["workdir"] == str(tmp_path / "src")


def test_the_bundled_app_makes_shortcuts_through_the_python_that_unpacked_it(
        folders, tmp_path, monkeypatch):
    """Not to its own folder: app-<version> is gone after the next update."""
    pyw = tmp_path / "Python311" / "pythonw.exe"
    package = tmp_path / "Python311" / "Lib" / "site-packages" / "shellcentral"
    (package / "assets").mkdir(parents=True)
    pyw.write_bytes(b"MZ")
    (package / "assets" / "icon.ico").write_bytes(b"\0\0\1\0")
    app_exe = tmp_path / "LocalAppData" / "NikShBridge" / "app-1.0.1" / "shellcentral-gui.exe"
    app_exe.parent.mkdir(parents=True)
    app_exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app_exe))
    monkeypatch.setattr(bundled, "source_of_running_app",
                        lambda: {"pythonw": str(pyw), "package": str(package)})
    assert cli.create_desktop_shortcut()
    info = read(folders[0])
    assert (info["target"], info["args"]) == (str(pyw), "-m shellcentral.bundled")
    assert info["icon"] == str(package / "assets" / "icon.ico")


def test_the_source_of_the_running_bundled_app(tmp_path, monkeypatch):
    app = tmp_path / "app-1.0.1"
    app.mkdir()
    (app / "shellcentral-gui.exe").write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "shellcentral-gui.exe"))
    assert bundled.source_of_running_app() is None          # not unpacked by us
    (app / bundled.STAMP).write_text("{}")
    pyw, package = tmp_path / "pythonw.exe", tmp_path / "shellcentral"
    (app / bundled.SOURCE).write_text(json.dumps({"pythonw": str(pyw), "package": str(package)}))
    assert bundled.source_of_running_app() is None          # that Python is gone
    pyw.write_bytes(b"MZ")
    package.mkdir()
    (package / "__init__.py").write_text("")
    assert bundled.source_of_running_app()["pythonw"] == str(pyw)


def test_broken_shortcuts_are_written_again_and_deleted_ones_stay_deleted(
        folders, tmp_path, monkeypatch):
    """The user's: the program an update took away, the icon in a deleted
    temporary folder, Python's arguments for an exe, no app ID."""
    desktop, programs = folders
    gone = tmp_path / "site-packages" / "shellcentral" / "bin" / "shellcentral-gui.exe"
    winlink.write(desktop, str(gone), "-m shellcentral.gui", str(gone.parent),
                  str(tmp_path / "Temp" / "_MEI00001a442" / "shellcentral" / "assets" / "icon.ico"))
    assert cli.refresh_shortcuts() == [desktop]
    info = read(desktop)
    assert info["args"] == cli.shortcut_spec()["args"] and info["app_id"] == bundled.APP_ID
    assert os.path.isfile(info["target"]) and os.path.isfile(info["icon"])
    assert not os.path.exists(programs)                    # the user had deleted it
    # a working one is left as it is
    before = os.stat(desktop).st_mtime_ns
    assert cli.refresh_shortcuts() == [] and os.stat(desktop).st_mtime_ns == before


def test_a_working_shortcut_without_the_app_id_gets_it_and_keeps_the_rest(folders, tmp_path):
    """Without it the taskbar took the window and the shortcut (or a pin of it)
    for two apps. Another install's shortcut stays that install's: a single-file
    exe run once from Downloads does not take it over."""
    other = tmp_path / "Python312" / "pythonw.exe"
    other.parent.mkdir()
    other.write_bytes(b"MZ")
    winlink.write(folders[1], str(other), "-m shellcentral.gui", str(other.parent), PACKAGE_ICON)
    assert cli.refresh_shortcuts() == [folders[1]]
    info = read(folders[1])
    assert info["app_id"] == bundled.APP_ID
    assert (info["target"], info["args"], info["workdir"], info["icon"]) == (
        str(other), "-m shellcentral.gui", str(other.parent), PACKAGE_ICON)


def test_this_pythons_gui_from_source_moves_to_the_bundled_app(folders, tmp_path, monkeypatch):
    """Task Manager shows Python's icon for a GUI in pythonw.exe; the bundled
    app shows its own."""
    app_zip = tmp_path / "shellcentral-gui.zip"
    app_zip.write_bytes(b"PK")
    monkeypatch.setattr(bundled, "zip_path", lambda: str(app_zip))
    pyw = cli.shortcut_spec()["target"]
    winlink.write(folders[0], pyw, "-m shellcentral.gui", os.path.dirname(pyw), PACKAGE_ICON,
                  app_id=bundled.APP_ID)
    assert cli.refresh_shortcuts() == [folders[0]]
    assert read(folders[0])["args"] == "-m shellcentral.bundled"
    assert cli.refresh_shortcuts() == []


def test_someone_elses_shortcut_of_that_name_is_left_alone(folders):
    notepad = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "notepad.exe")
    winlink.write(folders[0], notepad, "", "", r"C:\nowhere\x.ico")
    assert cli.refresh_shortcuts() == []
    assert read(folders[0])["target"].lower() == notepad.lower()


def test_a_shortcut_reads_back_as_written(tmp_path):
    path = str(tmp_path / "Ünïcode folder" / "NikShBridge.lnk")
    os.makedirs(os.path.dirname(path))
    winlink.write(path, sys.executable, '-m shellcentral.bundled --x "a b"', str(tmp_path),
                  PACKAGE_ICON, "note", app_id="Some.App.1")
    assert read(path) == {"target": sys.executable, "args": '-m shellcentral.bundled --x "a b"',
                          "workdir": str(tmp_path), "icon": PACKAGE_ICON,
                          "app_id": "Some.App.1"}
    assert winlink.read(str(tmp_path / "missing.lnk")) is None


# --------------------------------------------------------------- the real window
def test_the_window_has_the_apps_icons_and_id_on_its_real_handle(tmp_path):
    """On a native window (Qt's windows platform; never shown): WM_GETICON small
    and big, the class icons, and the process's AppUserModelID, the one the
    shortcuts carry."""
    pytest.importorskip("PySide6")
    from test_process_exit import child_env
    env = child_env(tmp_path)
    env["QT_QPA_PLATFORM"] = "windows"
    code = textwrap.dedent("""
        import ctypes, json, sys
        from ctypes import wintypes
        from PySide6.QtCore import Qt, QTimer
        from shellcentral.gui import app, main_window

        shown = main_window.MainWindow.show

        def hidden_show(self):          # a native window that never shows
            self.setAttribute(Qt.WA_DontShowOnScreen, True)
            shown(self)
            self.winId()
        main_window.MainWindow.show = hidden_show

        def look():
            user32 = ctypes.WinDLL("user32")
            user32.SendMessageW.restype = ctypes.c_void_p
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                            wintypes.WPARAM, wintypes.LPARAM]
            user32.GetClassLongPtrW.restype = ctypes.c_void_p
            user32.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            hwnd = int(app._window.winId())
            buf = ctypes.c_wchar_p()
            shell32 = ctypes.WinDLL("shell32")
            shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(buf))
            facts = {"small": bool(user32.SendMessageW(hwnd, 0x7F, 0, 0)),
                     "big": bool(user32.SendMessageW(hwnd, 0x7F, 1, 0)),
                     "class": bool(user32.GetClassLongPtrW(hwnd, -14)),
                     "class_small": bool(user32.GetClassLongPtrW(hwnd, -34)),
                     "app_id": buf.value,
                     "sizes": sorted({s.width() for s in app._window.windowIcon().availableSizes()})}
            print("FACTS" + json.dumps(facts), flush=True)
            app._window.close()

        hook = app._install_excepthook

        def hooked():
            hook()
            QTimer.singleShot(1500, look)
        app._install_excepthook = hooked
        sys.exit(app.main([]))
        """)
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    lines = [line for line in done.stdout.splitlines() if line.startswith("FACTS")]
    assert lines, f"{done.stdout[-1500:]}\n{done.stderr[-3000:]}"
    facts = json.loads(lines[-1][len("FACTS"):])
    assert facts["app_id"] == bundled.APP_ID
    assert facts["small"] and facts["big"] and facts["class"] and facts["class_small"], facts
    assert {16, 32, 48, 256} <= set(facts["sizes"]), facts


def test_options_the_user_added_to_a_shortcut_stay_on_it(folders, tmp_path, monkeypatch):
    """Arguments compared as a whole: '-m shellcentral.bundled --theme light' was
    written again on every start, without the user's option."""
    app_zip = tmp_path / "shellcentral-gui.zip"
    app_zip.write_bytes(b"PK")
    monkeypatch.setattr(bundled, "zip_path", lambda: str(app_zip))
    pyw = cli.shortcut_spec()["target"]
    winlink.write(folders[0], pyw, "-m shellcentral.bundled --theme light", os.path.dirname(pyw),
                  PACKAGE_ICON, app_id=bundled.APP_ID)
    assert cli.refresh_shortcuts() == []
    assert read(folders[0])["args"] == "-m shellcentral.bundled --theme light"
    winlink.write(folders[0], pyw, "-m shellcentral.gui --theme dark", os.path.dirname(pyw),
                  PACKAGE_ICON, app_id=bundled.APP_ID)
    assert cli.refresh_shortcuts() == [folders[0]]
    assert read(folders[0])["args"] == "-m shellcentral.bundled --theme dark"

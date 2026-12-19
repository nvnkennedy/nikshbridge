"""Asking Windows for a file's icon brings no other program's code into this
process. Icon overlays (a sync client's ticks, a version control's badges) are
drawn by their own DLLs, and Qt's icon provider always asks for them: the first
picture in the Files tab loaded OneDrive's, a storage driver's and with that one
the whole .NET runtime into NikShBridge, and so into a host program that embeds
it. A fault in one of them ends the process."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")

from PySide6.QtCore import QFile, QFileInfo  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OVERLAY_FLAGS = 0x20 | 0x40 | 0x8000     # SHGFI_ADDOVERLAYS, _OVERLAYINDEX, _LINKOVERLAY
_BY_TYPE = 0x10                           # SHGFI_USEFILEATTRIBUTES


def solid(colour):
    image = QImage(32, 32, QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor(colour))
    return image


@pytest.fixture()
def shell():
    """Stands in for Windows' shell: what it was asked, in order."""
    class Shell:
        asked = []

        def __call__(self, path, attributes, flags):
            self.asked.append((os.path.basename(path), flags))
            return [solid("#336699")]
    Shell.asked = []
    return Shell()


def test_the_local_panes_icons_are_asked_for_without_overlays(qapp, tmp_path, shell):
    from shellcentral.gui.file_icons import PlainIcons
    icons = PlainIcons(shell)
    (tmp_path / "folder").mkdir()
    for name in ("tool.exe", "notes.txt", "page.url"):
        (tmp_path / name).write_text("x")
    for name in ("folder", "tool.exe", "notes.txt", "page.url"):
        assert not icons.icon(QFileInfo(str(tmp_path / name))).isNull(), name
    assert shell.asked == [("folder", 0), ("tool.exe", 0), ("x.txt", _BY_TYPE),
                           ("x.html", _BY_TYPE)]


@pytest.mark.skipif(os.name != "nt", reason="Windows' shortcuts")
def test_a_shortcut_shows_its_target_with_the_link_mark(qapp, tmp_path, shell):
    """The shell is not asked for the shortcut itself: its answer has the arrow,
    an overlay, on."""
    from shellcentral.gui.file_icons import PlainIcons
    icons = PlainIcons(shell)
    (tmp_path / "tool.exe").write_text("x")
    link = str(tmp_path / "tool.lnk")
    assert QFile.link(str(tmp_path / "tool.exe"), link)
    picture = icons.icon(QFileInfo(link)).pixmap(32, 32).toImage()
    assert shell.asked == [("tool.exe", 0)]
    assert picture.pixelColor(28, 4).name() == "#336699"          # the target's picture
    assert picture.pixelColor(6, 26).name() != "#336699"          # the mark, bottom left
    os.remove(tmp_path / "tool.exe")                              # a broken one
    shell.asked.clear()
    assert not icons.icon(QFileInfo(link)).isNull()
    assert shell.asked == [("x", _BY_TYPE)]


def test_the_remote_panes_icons_are_asked_for_without_overlays(qapp, shell):
    from shellcentral.gui.shell_icons import ShellIcons
    # (a child of the application, as in the program: without a parent its last
    # reference, and with it the QObject, may go on the worker thread)
    icons = ShellIcons(qapp, lookup=shell)
    try:
        icons.folder()
        for ext in (".txt", ".lnk", ".url"):
            icons.type_icon(ext)
        for _ in range(200):
            if len(shell.asked) == 3:
                break
            qt_pump(20)
    finally:
        icons.stop()
    assert sorted(shell.asked) == [("folder", _BY_TYPE), ("x", _BY_TYPE), ("x.txt", _BY_TYPE)]


@pytest.mark.skipif(os.name != "nt", reason="Windows' shell")
def test_no_foreign_dll_is_loaded_by_the_files_tabs_icons():
    """In a process of its own, with the real shell."""
    code = r"""
import ctypes, os, sys
from ctypes import wintypes
from PySide6.QtCore import QFileInfo
from PySide6.QtWidgets import QApplication
app = QApplication([])
from shellcentral.gui.file_icons import PlainIcons
from shellcentral.gui import shell_icons
kernel, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
kernel.GetCurrentProcess.restype = wintypes.HANDLE
me = wintypes.HANDLE(kernel.GetCurrentProcess())
def modules():
    handles, size = (wintypes.HMODULE * 4096)(), wintypes.DWORD()
    psapi.EnumProcessModules(me, handles, ctypes.sizeof(handles), ctypes.byref(size))
    names = set()
    for handle in handles[:size.value // ctypes.sizeof(wintypes.HMODULE)]:
        name = ctypes.create_unicode_buffer(1024)
        psapi.GetModuleFileNameExW(me, wintypes.HMODULE(handle), name, 1024)
        names.add(name.value.lower())
    return names
w32 = shell_icons._win32()
w32.ole32.CoInitializeEx(None, 2)
before, windows = modules(), os.environ["SystemRoot"].lower()
icons = PlainIcons()
start_menu = os.path.join(os.environ["ProgramData"], "Microsoft", "Windows", "Start Menu")
shortcuts = [os.path.join(folder, name) for folder, _, names in os.walk(start_menu)
             for name in names if name.endswith(".lnk")][:5]
for path in [os.path.expanduser("~"), windows, sys.executable, "C:/x.txt", "C:/x.url", *shortcuts]:
    assert not icons.icon(QFileInfo(path)).pixmap(16, 16).isNull(), path
for name in sorted(modules() - before):
    if (not name.startswith(windows) or "\\assembly\\" in name or "microsoft.net" in name):
        print(name)
"""
    env = dict(os.environ, PYTHONPATH=ROOT, QT_QPA_PLATFORM="offscreen")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         env=env, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == [], out.stdout

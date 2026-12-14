"""File icons come from Windows alone: no other program's DLL is loaded for them."""
import pytest

pytest.importorskip("PySide6")

from adbcentral.gui import shell_icons

ADDOVERLAYS = 0x20  # SHGFI: loads every icon overlay DLL of the PC (a sync client's, .NET)
LINKOVERLAY = 0x8000  # the arrow of a shortcut, Windows' own


@pytest.mark.parametrize("path, is_dir, arrow", [
    (r"C:\Users\me\Downloads", True, 0), (r"C:\Tools\tool.exe", False, 0),
    (r"C:\Users\me\Desktop\Tool.lnk", False, LINKOVERLAY),
    (r"C:\Users\me\Folder.lnk", True, 0),
])
def test_no_overlay_is_asked_for_and_a_shortcut_keeps_its_arrow(path, is_dir, arrow):
    asked = []

    class Icons:
        type_icon = None

        def _icon(self, key, name, attributes, flags, ask):
            asked.append(flags)

    shell_icons.ShellIcons.path_icon(Icons(), path, is_dir)
    assert asked == [arrow]
    assert not any(flags & ADDOVERLAYS for flags in asked)

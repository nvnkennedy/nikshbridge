"""PySide6 ignores the context of a QShortcut whose slot is passed by position
(``QShortcut(key, parent, slot, context=...)``): the shortcut is then the whole
window's.  Delete in the transfer list took the Files lists' Delete, and
Ctrl+Shift+T of two Files tabs side by side did nothing."""
import ast
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent / "nikshbridge"


def test_no_shortcut_passes_its_slot_by_position():
    found = []
    for path in ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
                    == "QShortcut" and len(node.args) >= 3):
                found.append(f"{path.relative_to(ROOT.parent)}:{node.lineno}")
    assert found == [], "pass the slot as activated=: " + ", ".join(found)


def test_the_transfer_lists_delete_is_its_own(qapp):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QShortcut

    from adbcentral.gui.transfer_log import TransferLog
    from adbcentral.gui.transfer_panel import TransferPanel

    panel = TransferPanel(TransferLog())
    try:
        shortcuts = panel.table.findChildren(QShortcut)
        assert shortcuts and all(s.context() == Qt.WidgetShortcut for s in shortcuts)
    finally:
        panel.deleteLater()

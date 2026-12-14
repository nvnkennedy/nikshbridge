"""What changed with PySide6 (1.0.0) and would fail quietly if it came back.

PySide6 differs from PyQt5 in ways no error points at: ``QMenu.exec(menu, pos)``
takes PySide6's static overload and raises, so a menu called that way never
opened; ``QObject.receivers`` takes a signature string; a test's stand-in on
``QMenu.exec`` is not used for ``menu.exec(pos)``.
"""
import os
import re

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, QPoint, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from adbcentral.gui.qtutil import exec_menu, receiver_count  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_a_menu_opens_and_its_choice_runs(qapp):
    menu = QMenu()
    menu.addAction("First")
    second = menu.addAction("Second")
    seen, fired = [], []
    second.triggered.connect(lambda: fired.append(True))

    def choose():
        for top in QApplication.topLevelWidgets():
            if isinstance(top, QMenu) and top.isVisible():
                seen.append([a.text() for a in top.actions()])
                second.trigger()
                top.close()

    QTimer.singleShot(30, choose)
    exec_menu(menu, QPoint(10, 10))  # (returns once the menu has closed)
    assert seen == [["First", "Second"]] and fired == [True]
    menu.deleteLater()


def test_a_stand_in_for_menus_is_used(qapp, monkeypatch):
    """Also when it is in place for the first menu the process shows."""
    shown = []
    monkeypatch.setattr(QMenu, "exec", lambda self, *args: shown.append((self, args)) or "picked")
    menu = QMenu()
    assert exec_menu(menu, QPoint(1, 2)) == "picked"
    assert shown == [(menu, (QPoint(1, 2),))]
    menu.deleteLater()


def test_no_menu_is_opened_through_the_static_overload():
    calls = []
    for base, _dirs, files in os.walk(os.path.join(ROOT, "nikshbridge")):
        for name in files:
            if name.endswith(".py"):
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as fh:
                    for number, line in enumerate(fh, 1):
                        if re.search(r"\bQMenu\.exec_?\(\s*[a-z_]", line) and "``" not in line:
                            calls.append(f"{os.path.relpath(path, ROOT)}:{number}")
    assert calls == []


def test_receivers_are_counted_for_python_slots(qapp):
    class Source(QObject):
        changed = Signal(object)

    source = Source()
    assert receiver_count(source, source.changed) == 0
    source.changed.connect(lambda *_: None)
    source.changed.connect(print)
    assert receiver_count(source, source.changed) == 2

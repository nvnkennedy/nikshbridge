"""The Quick row: one-click commands above the Android terminal.

A slim row of buttons, each running one command in the device's shell as if it
had been typed there.  The user edits the list (Edit…), hides the row or shows it
again (Quick commands in the terminal's toolbar, which lists the same commands
at any size).  Both are settings: ``terminal_quick_commands`` (rows of ``name``
and ``command``) and ``terminal_quick_row``.

The row takes nothing from a small window: it asks for no minimum height,
the terminal hides it where it is too low (device_tab.py), and commands that do
not fit its width are in the menu at its end.
"""

from __future__ import annotations

import weakref

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QMenu,
                               QPushButton, QTableWidget, QTableWidgetItem, QToolButton,
                               QVBoxLayout, QWidget)

from . import settings as settings_mod
from .icons import icon
from .settings_api import quick_command_problem

COMMANDS_KEY, SHOWN_KEY = "terminal_quick_commands", "terminal_quick_row"
NAME_MAX = 28  # characters of a button's text; the tooltip has the whole command

_rows = weakref.WeakSet()  # every open terminal's row


def clean(rows) -> list:
    """*rows* (as stored) as ``{"name", "command"}`` of text.  A row that is no
    single command (see :func:`settings_api.quick_command_problem`) is left out."""
    out = []
    for row in rows if isinstance(rows, list) else ():
        if not (isinstance(row, dict) and isinstance(row.get("command"), str)) \
                or quick_command_problem(row):
            continue
        out.append({"name": " ".join(str(row.get("name") or "").split()),
                    "command": row["command"].strip()})
    return out


def commands() -> list:
    return clean(settings_mod.get(COMMANDS_KEY, []))


def label_of(row: dict) -> str:
    text = row["name"] or row["command"]
    return text if len(text) <= NAME_MAX else text[:NAME_MAX - 1].rstrip() + "…"


def shown() -> bool:
    return bool(settings_mod.get(SHOWN_KEY, True))


def save(changes: dict) -> None:
    """Keep *changes* (the two settings) and show them in every open terminal."""
    settings_mod.update(changes)
    show_live(changes)


def show_live(changes: dict) -> None:
    """Show *changes* in every open terminal (a host's change comes this way)."""
    for row in list(_rows):
        try:
            if COMMANDS_KEY in changes:
                row.set_commands(clean(changes[COMMANDS_KEY]))
            if SHOWN_KEY in changes:
                row.set_wanted(bool(changes[SHOWN_KEY]))
        except RuntimeError:  # (its terminal is closing)
            pass


def _button_text(text: str) -> str:
    return text.replace("&", "&&")  # (a lone "&" marks a key)


class QuickRow(QWidget):
    """The row itself; :attr:`run` says which command was clicked."""

    run = Signal(str)
    wanted_changed = Signal()

    HEIGHT = 32

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("quickRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAccessibleName("Quick commands")
        self.serial = ""  # the terminal's device (its dialog says what runs)
        self._wanted = shown()
        self._commands = []
        self._buttons = []
        line = QHBoxLayout(self)
        line.setContentsMargins(10, 0, 8, 0)
        line.setSpacing(self.GAP)
        # (the buttons that do not fit are put away: they are no minimum width)
        line.setSizeConstraint(QHBoxLayout.SetNoConstraint)
        self._line = line
        self.title = QLabel("Quick")
        self.title.setObjectName("quickTitle")
        line.addWidget(self.title)
        self.btn_rest = self._tool("chevrons-right", "text", "More quick commands")
        self.btn_rest.setPopupMode(QToolButton.InstantPopup)
        self._rest_menu = QMenu(self.btn_rest)
        self.btn_rest.setMenu(self._rest_menu)
        line.addWidget(self.btn_rest)
        line.addStretch(1)
        self.btn_edit = self._tool("edit", "blue", "Edit the quick commands…")
        self.btn_edit.clicked.connect(lambda _checked=False: edit(self, serial=self.serial))
        line.addWidget(self.btn_edit)
        self.btn_hide = self._tool(
            "x", "dim", "Hide this row (Quick commands in the toolbar shows it again)")
        self.btn_hide.clicked.connect(lambda _checked=False: save({SHOWN_KEY: False}))
        line.addWidget(self.btn_hide)
        self.set_commands(commands())
        _rows.add(self)

    GAP = 6

    @staticmethod
    def _tool(glyph, tone, tip) -> QToolButton:
        button = QToolButton()
        button.setObjectName("iconButton")
        button.setProperty("flush", "true")
        button.setIcon(icon(glyph, tone))
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(26, 24)
        button.setToolTip(tip)
        button.setAccessibleName(tip.split(" (")[0].rstrip("…"))
        button.setFocusPolicy(Qt.TabFocus)
        return button

    # ---- what it holds ----
    def wanted(self) -> bool:
        """Whether the user wants the row (it shows only where there is room)."""
        return self._wanted

    def set_wanted(self, wanted: bool) -> None:
        if wanted != self._wanted:
            self._wanted = wanted
            self.wanted_changed.emit()

    def set_commands(self, rows) -> None:
        self._commands = list(rows)
        for button in self._buttons:
            self._line.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._buttons = []
        for at, row in enumerate(self._commands):
            button = QToolButton(self)
            button.setObjectName("quickCommand")
            button.setText(_button_text(label_of(row)))
            button.setToolTip(f"Run: {row['command']}")
            button.setAccessibleName(f"Run {row['name'] or row['command']}")
            button.setFocusPolicy(Qt.TabFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setFixedHeight(24)
            button.clicked.connect(lambda _checked=False, c=row["command"]: self.run.emit(c))
            self._line.insertWidget(1 + at, button)
            self._buttons.append(button)
        self._fit()

    def fill_menu(self, menu, rows=None) -> None:
        """The commands (all of them, or *rows*) as rows of *menu*."""
        for row in self._commands if rows is None else rows:
            action = menu.addAction(_button_text(label_of(row)),
                                    lambda c=row["command"]: self.run.emit(c))
            action.setToolTip(row["command"])

    # ---- its room ----
    def sizeHint(self):  # noqa: N802 (Qt's name)
        return QSize(200, self.HEIGHT)

    def minimumSizeHint(self):  # noqa: N802 (Qt's name)
        return QSize(0, 0)  # (the terminal's minimum is the terminal's alone)

    def resizeEvent(self, event):  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        self._fit()

    def showEvent(self, event):  # noqa: N802 (Qt's name)
        super().showEvent(event)
        self._fit()  # (with the stylesheet's font)

    def _fit(self) -> None:
        """Show the buttons that fit; the rest are in the menu after them."""
        gap = self._line.spacing()
        margins = self._line.contentsMargins()

        def width(widget):
            widget.ensurePolished()
            return widget.sizeHint().width()

        room = (self.width() - margins.left() - margins.right() - width(self.title)
                - 2 * (self.btn_edit.width() + gap) - gap)
        widths = [width(button) + gap for button in self._buttons]
        fits = len(widths)
        if sum(widths) > room:
            room -= self.btn_rest.width() + gap
            while fits and sum(widths[:fits]) > room:
                fits -= 1
        for at, button in enumerate(self._buttons):
            button.setVisible(at < fits)
        rest = self._commands[fits:]
        self.btn_rest.setVisible(bool(rest))
        self._rest_menu.clear()
        self.fill_menu(self._rest_menu, rest)


def edit(parent, serial: str = "") -> bool:
    """The dialog that edits the list; True when it was saved.  *serial*:
    the device whose terminal it came from (the dialog says what runs)."""
    from .looks import dress

    dialog = dress(QuickCommandsDialog(commands(), parent.window(), serial=serial))
    try:
        if dialog.exec() != QDialog.Accepted:
            return False
        save({COMMANDS_KEY: dialog.commands()})
        return True
    finally:
        dialog.deleteLater()


class QuickCommandsDialog(QDialog):
    """The commands in a table: what the button says and what it runs."""

    def __init__(self, rows, parent=None, serial: str = ""):
        super().__init__(parent)
        from . import dialog_parts

        self._serial = serial
        self.setWindowTitle("Quick commands")
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 16, 18, 14)
        column.setSpacing(12)
        column.addWidget(dialog_parts.header(
            "Quick commands",
            "One click runs the command in the Android terminal. A button without a name shows "
            "its command. \"adb shell …\" runs in the terminal too; \"adb root\" or \"root\" "
            "runs on this PC.", "zap", "amber"))
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Name", "Command"])
        self.table.setAccessibleName("Quick commands")
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setTabKeyNavigation(False)  # (Tab goes on to the buttons)
        head = self.table.horizontalHeader()
        head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        head.setHighlightSections(False)
        head.setSectionResizeMode(0, QHeaderView.Interactive)
        head.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 150)
        column.addWidget(self.table, 1)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.btn_add = self._tool("plus", "green", "Add", self._add)
        self.btn_remove = self._tool("trash", "red", "Remove", self._remove)
        self.btn_up = self._tool("arrow-up", "blue", "Up", lambda: self._move(-1))
        self.btn_down = self._tool("arrow-down", "blue", "Down", lambda: self._move(1))
        self.btn_defaults = self._tool(
            "rotate", "purple", "Defaults",
            lambda: self._fill(settings_mod.DEFAULTS[COMMANDS_KEY]))
        for button in (self.btn_add, self.btn_remove, self.btn_up, self.btn_down):
            tools.addWidget(button)
        tools.addStretch(1)
        tools.addWidget(self.btn_defaults)
        column.addLayout(tools)

        # what the selected command runs, as adb runs it (typed_command)
        self.runs = QLabel()
        self.runs.setObjectName("mutedHint")
        self.runs.setWordWrap(True)
        self.runs.setTextInteractionFlags(Qt.TextSelectableByMouse)
        column.addWidget(self.runs)

        self.error = QLabel()
        self.error.setObjectName("dialogError")
        self.error.setWordWrap(True)
        self.error.hide()
        column.addWidget(self.error)

        foot = QHBoxLayout()
        box, action, _cancel = dialog_parts.buttons(foot, "Save")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        column.addLayout(foot)
        dialog_parts.enter_presses(self, action)
        self.table.itemSelectionChanged.connect(self._sync)
        self.table.itemChanged.connect(lambda _item: self._show_runs())
        self._fill(rows)
        self.setMinimumSize(420, 300)
        self.resize(560, 420)

    def _tool(self, glyph, tone, text, slot) -> QPushButton:
        button = QPushButton(text)
        button.setIcon(icon(glyph, tone))
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _fill(self, rows) -> None:
        self.table.setRowCount(0)
        for row in clean(rows):
            self._insert(self.table.rowCount(), row)
        if self.table.rowCount():
            self.table.selectRow(0)
        self._sync()

    def _insert(self, at: int, row: dict) -> None:
        self.table.insertRow(at)
        for column, key in enumerate(("name", "command")):
            self.table.setItem(at, column, QTableWidgetItem(row[key]))

    def _add(self) -> None:
        at = self.table.currentRow() + 1 or self.table.rowCount()
        self._insert(at, {"name": "", "command": ""})
        self.table.setCurrentCell(at, 1)
        self.table.editItem(self.table.item(at, 1))

    def _remove(self) -> None:
        at = self.table.currentRow()
        if at >= 0:
            self.table.removeRow(at)
            if self.table.rowCount():
                self.table.selectRow(min(at, self.table.rowCount() - 1))
        self._sync()

    def _move(self, step: int) -> None:
        at, to = self.table.currentRow(), self.table.currentRow() + step
        if at < 0 or not 0 <= to < self.table.rowCount():
            return
        cells = [self.table.takeItem(at, column) for column in (0, 1)]
        self.table.removeRow(at)
        self.table.insertRow(to)
        for column, cell in enumerate(cells):
            self.table.setItem(to, column, cell)
        self.table.selectRow(to)

    def _sync(self) -> None:
        at, count = self.table.currentRow(), self.table.rowCount()
        self.btn_remove.setEnabled(at >= 0)
        self.btn_up.setEnabled(at > 0)
        self.btn_down.setEnabled(0 <= at < count - 1)
        self._show_runs()

    def _show_runs(self) -> None:
        """"Runs: adb -s SERIAL shell …" for the selected command, and why
        it runs that way when it is not as typed."""
        from ..typed_command import read

        at = self.table.currentRow()
        item = self.table.item(at, 1) if at >= 0 else None
        text = item.text() if item is not None else ""
        if not text.strip():
            self.runs.setText("")
            return
        typed = read(text, self._serial)
        said = f"Runs: {typed.runs()}"
        if typed.note:
            said += f"\n{typed.note[:1].upper()}{typed.note[1:]}."
        self.runs.setText(said)

    def _typed(self) -> list:
        """Every row as it was typed."""
        def text(at, column):
            item = self.table.item(at, column)
            return item.text() if item is not None else ""

        return [{"name": text(at, 0), "command": text(at, 1)}
                for at in range(self.table.rowCount())]

    def commands(self) -> list:
        return clean(self._typed())

    def accept(self):
        # a cell still being edited: its text counts (Save clicked or Enter)
        self.table.setFocus()
        for at, row in enumerate(self._typed()):
            problem = quick_command_problem(row)
            if problem and (row["name"].strip() or row["command"].strip()):
                self.error.setText(f"Row {at + 1}: the {problem}.")
                self.error.show()
                self.table.setCurrentCell(at, 0 if problem.startswith("name") else 1)
                return
        super().accept()

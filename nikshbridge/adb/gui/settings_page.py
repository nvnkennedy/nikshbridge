"""The ADB page of the program's Settings: ``SettingsPage()``, and :meth:`SettingsPage.save` when they end with OK."""

from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from . import looks, settings
from .scrollback import Scrollback

_LOG_FORMATS = ("threadtime", "time", "brief", "tag", "process", "long", "raw")


def _hint(text):
    label = QLabel(text)
    label.setObjectName("mutedHint")
    label.setWordWrap(True)
    return label


class SettingsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("startPart")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        self._fields = {}                       # key -> what the field holds now
        self._tools = None
        now = settings.load()

        def tick(form, key, text, label=""):
            box = QCheckBox(text)
            box.setChecked(bool(now[key]))
            form.addRow(label, box)
            self._fields[key] = box.isChecked

        def group(title):
            box = QGroupBox(title)
            form = QFormLayout(box)
            column.addWidget(box)
            return form

        form = group("adb and scrcpy")
        button = QPushButton("Copies in use, updates…")
        button.setProperty("role", "ghost")
        button.clicked.connect(self._show_tools)
        form.addRow("", button)
        for tool in ("adb", "scrcpy"):
            path = QLineEdit(now[f"{tool}_path"])
            path.setPlaceholderText("found by itself")
            path.setToolTip(f"A copy of {tool} of your own; the newest one on this PC runs unless it is pinned")
            browse = QPushButton("Browse…")
            browse.setProperty("role", "ghost")
            browse.clicked.connect(lambda _=False, p=path, t=tool: self._browse(p, t))
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(path, 1)
            row.addWidget(browse)
            holder = QWidget()
            holder.setObjectName("startPart")
            holder.setLayout(row)
            form.addRow(tool, holder)
            self._fields[f"{tool}_path"] = lambda p=path: p.text().strip()
            tick(form, f"{tool}_path_pinned", "Use exactly this copy")
        tick(form, "auto_update_tools", "Keep both at their newest release")
        tick(form, "stop_adb_on_exit", "Close adb and scrcpy when the program closes")
        tick(form, "keep_adb_server", "Keep the adb server running for the next start")
        tick(form, "auto_save_targets", "Save a device that was opened")

        form = group("Screen")
        renderer = QComboBox()
        renderer.addItem("scrcpy, with its own defaults", "scrcpy")
        renderer.addItem("adb screencap, where scrcpy does not run", "screencap")
        renderer.setCurrentIndex(max(0, renderer.findData(now["screen_backend"])))
        form.addRow("Picture by", renderer)
        self._fields["screen_backend"] = renderer.currentData
        tick(form, "scrcpy_audio", "Play the device's sound on this PC")
        tick(form, "scrcpy_stay_awake", "Keep the device awake meanwhile")
        tick(form, "scrcpy_turn_screen_off", "Turn the device's own screen off meanwhile")
        most = QSpinBox()
        most.setRange(1, 12)
        most.setValue(int(now["max_live_screens"]))
        form.addRow("Screens at once", most)
        self._fields["max_live_screens"] = most.value
        tick(form, "lighter_screens", "Lighter video from the third screen on")

        form = group("Logs and terminal")
        logs = QComboBox()
        logs.addItems(_LOG_FORMATS)
        logs.setCurrentText(now["logcat_format"])
        form.addRow("Logcat format", logs)
        self._fields["logcat_format"] = logs.currentText
        tick(form, "terminal_quick_row", "One-click commands above the terminal")
        history = QSpinBox()
        history.setRange(0, 100_000)
        history.setSpecialValueText("no limit")
        history.setSuffix(" MB")
        history.setToolTip("How much of a device terminal's whole output is kept for Save and Copy all")
        history.setValue(int(now.get("history_limit_mb", Scrollback.HISTORY_LIMIT_MB)))
        form.addRow("Output kept", history)
        self._fields["history_limit_mb"] = history.value
        tick(form, "phone_page_on_head_units", "Phone page for head units, too")
        column.addWidget(_hint("They apply to screens, logs and terminals opened from now on."))
        self._before = {key: read() for key, read in self._fields.items()}

    def _browse(self, field, tool):
        path, _ = QFileDialog.getOpenFileName(self, f"Where is {tool}?", field.text())
        if path:
            field.setText(path)

    def _show_tools(self):
        window = self.window().parent()          # (the main window's: it stays when Settings closes, in the middle of an update, too)
        if hasattr(window, "device_actions"):
            window.device_actions().show_tools()
            return
        from .tools_window import ToolsWindow
        if self._tools is None:
            self._tools = looks.dress(ToolsWindow(self))
        self._tools.show()
        self._tools.raise_()

    def save(self) -> None:
        """Write what was changed here."""
        changed = {key: value for key, value in ((k, read()) for k, read in self._fields.items()) if value != self._before[key]}
        if changed:
            settings.update(changed)
            self._take_effect(changed)

    def _take_effect(self, changed) -> None:
        """Screens that run take another renderer or sound at once; another adb is offered a restart of its server."""
        import sys
        window = self.window().parent() if self.window().parent() is not None else self.window()
        panels = sys.modules.get("nikshbridge.adb.gui.mirror_panel")
        if panels is not None and hasattr(window, "findChildren"):
            if "screen_backend" in changed:
                panels.MirrorPanel.apply_default_backend(window, self._before["screen_backend"])
            if "scrcpy_audio" in changed:
                panels.MirrorPanel.apply_audio_setting(window, changed["scrcpy_audio"])
        if not {"adb_path", "adb_path_pinned"} & set(changed):
            return
        from .. import tools
        from . import devices
        note, watch = tools.stale_setting_note("adb"), devices.watch()
        if note:
            QMessageBox.warning(self, "adb", note)
        elif watch is not None and not watch.busy() and QMessageBox.question(
                self, "adb", "Another adb is in use now. Restart its server, so that both do not take turns?\n\nOpen devices come back by themselves.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
            watch.restart_server()

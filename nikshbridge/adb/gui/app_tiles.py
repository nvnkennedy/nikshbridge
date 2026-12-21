"""What the Device controls' app tiles open, as the user said it.

An app tile (Browser, YouTube, Spotify, Maps, App store) opens the device's
own app for it (``ADBHandler.open_shortcut``).  A device that has none, a head
unit whose app store has another name, is asked about once: the user picks
the app in :class:`ChooseAppDialog`, and that choice is kept for the device
model (``app_tile_choices`` in settings.json) until a right-click on the tile
changes or forgets it.

The user's own shortcuts (``own_shortcuts``) are a name with an app of the
device or a web address, made and changed in :class:`ShortcutDialog`; they
show for every device.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QRadioButton,
                               QVBoxLayout)

from . import dialog_parts, settings as settings_mod

WEB = "web"
SETTINGS_APPS = "settings:apps"  # (ADBHandler.SETTINGS_APPS)


# ---- the choices, per device model ----------------------------------------------------------
def tile_choice(model: str, tile: str) -> str:
    """What the user chose for *tile* on *model*, or ""."""
    for row in settings_mod.get("app_tile_choices", []) or []:
        if row.get("model") == model and row.get("tile") == tile:
            return str(row.get("app") or "")
    return ""


def set_tile_choice(model: str, tile: str, app: str) -> None:
    """Keep *app* for *tile* on *model* ("" forgets the choice)."""
    rows = [row for row in settings_mod.get("app_tile_choices", []) or []
            if not (row.get("model") == model and row.get("tile") == tile)]
    if app:
        rows.append({"model": model, "tile": tile, "app": app})
    settings_mod.set("app_tile_choices", rows)


def describe(app: str, browser: str = "") -> str:
    """A choice as the user reads it."""
    if app == WEB:
        return f"the web (in {browser})" if browser else "the web (in the browser)"
    if app == SETTINGS_APPS:
        return "Settings › Apps"
    return app


# ---- the user's own shortcuts ---------------------------------------------------------------
def own_shortcuts() -> list:
    """``[{"name": …, "app": "package[/activity]"} or {"name": …, "url": …}, …]``"""
    rows = []
    for row in settings_mod.get("own_shortcuts", []) or []:
        name = str(row.get("name") or "").strip()
        app, url = str(row.get("app") or "").strip(), str(row.get("url") or "").strip()
        if name and (app or url):
            rows.append({"name": name, "app": app} if app else {"name": name, "url": url})
    return rows


def save_own_shortcuts(rows) -> None:
    settings_mod.set("own_shortcuts", [dict(row) for row in rows])


# ---- choosing an app ------------------------------------------------------------------------
class ChooseAppDialog(QDialog):
    """Which app a tile opens on this device model: the device's launchable
    apps, with *extras* (``[(choice, text), …]``: the web, Settings › Apps)
    above them; a search narrows the list."""

    def __init__(self, title: str, text: str, apps, extras=(), current: str = "",
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(dialog_parts.header(title, text, "apps", "orange"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the device's apps…")
        self.search.setClearButtonEnabled(True)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setMinimumHeight(260)
        self.list.setTextElideMode(Qt.ElideNone)
        for choice, label in extras:
            self._add(choice, label, bold=True)
        for app in apps:
            self._add(app, app)
        lay.addWidget(self.list, 1)
        footer = QHBoxLayout()
        self._box, self.ok, _cancel = dialog_parts.buttons(footer, "Use this app")
        lay.addLayout(footer)
        self._box.accepted.connect(self.accept)
        self._box.rejected.connect(self.reject)
        self.search.textChanged.connect(self._filter)
        self.list.currentItemChanged.connect(lambda *_: self._update_ok())
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        for row in range(self.list.count()):
            if self.list.item(row).data(Qt.UserRole) == current:
                self.list.setCurrentRow(row)
        self._update_ok()
        dialog_parts.keep_text_whole(self)

    def _add(self, choice, label, *, bold=False):
        item = QListWidgetItem(label)
        item.setData(Qt.UserRole, choice)
        item.setToolTip(label)
        if bold:
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        self.list.addItem(item)

    def _filter(self, text):
        words = text.lower().split()
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(not all(w in item.text().lower() for w in words))
        current = self.list.currentItem()
        if current is None or current.isHidden():
            shown = [self.list.item(r) for r in range(self.list.count())
                     if not self.list.item(r).isHidden()]
            if shown:
                self.list.setCurrentItem(shown[0])
            else:
                self.list.setCurrentRow(-1)
        self._update_ok()

    def _update_ok(self):
        item = self.list.currentItem()
        self.ok.setEnabled(item is not None and not item.isHidden())

    def choice(self) -> str:
        item = self.list.currentItem()
        return "" if item is None else str(item.data(Qt.UserRole) or "")


def choose_app(parent, title: str, text: str, apps, extras=(), current: str = "") -> Optional[str]:
    """Ask which app it is; None when the user cancelled.  (Tests replace it.)"""
    dialog = ChooseAppDialog(title, text, apps, extras, current, parent)
    try:
        return dialog.choice() if dialog.exec() == QDialog.Accepted else None
    finally:
        dialog.deleteLater()


# ---- an own shortcut ------------------------------------------------------------------------
class ShortcutDialog(QDialog):
    """Make or change an own shortcut: a name, and an app of the device (one
    of *apps*, or a typed package or ``package/activity``) or a web address."""

    def __init__(self, shortcut: Optional[dict] = None, apps=(), parent=None):
        super().__init__(parent)
        shortcut = dict(shortcut or {})
        title = "Edit shortcut" if shortcut else "Add a shortcut"
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(dialog_parts.header(
            title, "A tile of your own in Apps & web: it opens an app of the device or a "
                   "web address, on every device.", "apps", "orange"))
        fields = dialog_parts.form()
        self.name = QLineEdit(shortcut.get("name", ""))
        self.name.setPlaceholderText("What the tile says")
        fields.addRow("Name", self.name)
        self.as_app = QRadioButton("An app")
        self.as_url = QRadioButton("A web address")
        kinds = QButtonGroup(self)
        kinds.addButton(self.as_app)
        kinds.addButton(self.as_url)
        row = QHBoxLayout()
        row.setSpacing(18)  # (the two choices touched)
        row.addWidget(self.as_app)
        row.addWidget(self.as_url)
        row.addStretch(1)
        fields.addRow("Opens", row)
        self.app = QLineEdit(shortcut.get("app", ""))
        self.app.setPlaceholderText("package, or package/activity")
        pick = QPushButton("Choose…")
        pick.setEnabled(bool(apps))
        pick.setToolTip("Pick one of the device's apps" if apps
                        else "Connect a device to pick one of its apps")
        app_row = QHBoxLayout()
        app_row.addWidget(self.app, 1)
        app_row.addWidget(pick)
        fields.addRow("App", app_row)
        self.url = QLineEdit(shortcut.get("url", ""))
        self.url.setPlaceholderText("https://…")
        fields.addRow("Address", self.url)
        lay.addLayout(fields)
        self.problem = QLabel("")
        self.problem.setObjectName("mutedHint")
        self.problem.setWordWrap(True)
        lay.addWidget(self.problem)
        footer = QHBoxLayout()
        self._box, self.ok, _cancel = dialog_parts.buttons(footer, "Save")
        lay.addLayout(footer)
        self._apps = list(apps)
        pick.clicked.connect(self._pick)
        self._box.accepted.connect(self._save)
        self._box.rejected.connect(self.reject)
        (self.as_url if shortcut.get("url") else self.as_app).setChecked(True)
        for widget in (self.as_app, self.as_url):
            widget.toggled.connect(lambda *_: self._kind_changed())
        self._kind_changed()
        dialog_parts.keep_text_whole(self)

    def _kind_changed(self):
        app = self.as_app.isChecked()
        self.app.setEnabled(app)
        self.url.setEnabled(not app)

    def _pick(self):
        chosen = choose_app(self, "Choose the app", "The device's apps that start from its "
                            "launcher.", self._apps, current=self.app.text().strip())
        if chosen:
            self.app.setText(chosen)
            self.as_app.setChecked(True)

    def shortcut(self) -> dict:
        name = self.name.text().strip()
        if self.as_app.isChecked():
            return {"name": name, "app": self.app.text().strip()}
        return {"name": name, "url": self.url.text().strip()}

    def _save(self):
        made = self.shortcut()
        if not made["name"]:
            self.problem.setText("Give the shortcut a name.")
        elif not (made.get("app") or made.get("url")):
            self.problem.setText("Say which app or web address it opens.")
        else:
            self.accept()


def edit_shortcut(parent, shortcut: Optional[dict] = None, apps=()) -> Optional[dict]:
    """Make or change an own shortcut; None when the user cancelled.  (Tests
    replace it.)"""
    dialog = ShortcutDialog(shortcut, apps, parent)
    try:
        return dialog.shortcut() if dialog.exec() == QDialog.Accepted else None
    finally:
        dialog.deleteLater()

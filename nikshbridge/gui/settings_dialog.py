"""Settings dialog — categorised (sidebar + pages), like a proper preferences
window. The theme applies LIVE the moment you pick it. The wide 'Saved machines'
table lives in its own MachinesDialog opened from a button.
"""

from __future__ import annotations

from PySide6.QtWidgets import (QMessageBox, QDialog, QGroupBox, QScrollArea, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QComboBox, QSpinBox, QFontComboBox, QCheckBox,
                               QDialogButtonBox, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QHeaderView, QWidget,
                               QListWidget, QListWidgetItem, QStackedWidget,
                               QApplication)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QFontInfo

from .. import kinds
from . import settings as settings_mod
from . import theme

_LIVE_THEME_MS = 200     # the theme list applies once it rests, not on every step


def _wrap(text: str) -> QLabel:
    lab = QLabel(text); lab.setWordWrap(True)
    lab.setObjectName("mutedHint")      # the theme's secondary text (readable on all)
    return lab


class MachinesDialog(QDialog):
    """Edit the saved-machine list (its own dialog so Settings stays compact)."""

    def __init__(self, machines, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NikShBridge — Saved machines")
        self.resize(580, 380)
        lay = QVBoxLayout(self)
        lay.addWidget(_wrap("The RDP / Windows machines you use often. Only Host is "
                            "required; Name / User / Domain are optional and auto-fill "
                            "where they can. They appear as host drop-downs in the "
                            "SSH / Serial dialog."))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Host / IP", "User", "Domain"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        for m in (machines or []):
            self._add_row(m)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("＋ Add"); add.setProperty("role", "ghost")
        rem = QPushButton("－ Remove selected"); rem.setProperty("role", "ghost")
        add.clicked.connect(lambda: self._add_row({}))
        rem.clicked.connect(self._remove_row)
        row.addWidget(add); row.addWidget(rem); row.addStretch(1)
        lay.addLayout(row)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _add_row(self, m):
        r = self.table.rowCount(); self.table.insertRow(r)
        for c, key in enumerate(("name", "host", "user", "domain")):
            self.table.setItem(r, c, QTableWidgetItem(str(m.get(key, "") or "")))

    def _remove_row(self):
        for r in sorted({i.row() for i in self.table.selectedItems()}, reverse=True):
            self.table.removeRow(r)

    def result_machines(self) -> list:
        out = []
        for r in range(self.table.rowCount()):
            def cell(c):
                it = self.table.item(r, c)
                return it.text().strip() if it is not None else ""
            host = cell(1)
            if host:
                out.append({"name": cell(0), "host": host,
                            "user": cell(2), "domain": cell(3)})
        return out


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NikShBridge — Settings")
        self.resize(660, 480)
        # as saved now: machines, jump host … another NikShBridge process saved since
        # this one read the file are shown (and kept on OK). This window's own
        # theme stays what it shows (settings.LIVE).
        self.cfg = settings_mod.refresh()
        # what the Jump host page shows: the file and the vault as they are now
        self._jump_before = settings_mod.shared_jump()
        self._machines = list(self.cfg.get("machines") or [])
        self._orig_theme = self.cfg.get("theme", "dark")
        self._win = parent
        # what the application embedding us has decided, or does not apply there
        self._embedded = getattr(parent, "embedded", False)
        self._theme_locked = getattr(parent, "theme_locked", False)

        outer = QVBoxLayout(self)
        body = QHBoxLayout(); outer.addLayout(body, 1)
        self.nav = QListWidget()
        self.nav.setFixedWidth(168)
        body.addWidget(self.nav)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)

        self._add_page("Parts", self._page_parts())
        look, terminal = self._page_appearance()
        self._add_page("Look", look)
        self._add_page("Terminal", terminal)
        self._own_pages = kinds.settings_pages()
        for title, page in self._own_pages:
            self._add_page(title, page)
        # (built in any case: OK saves what they hold)
        ssh = QWidget()
        column = QVBoxLayout(ssh)
        column.setContentsMargins(0, 0, 0, 0)
        for title, content in (("Sessions", self._page_defaults()), ("Jump host", self._page_jump()), ("Saved machines", self._page_machines())):
            box = QGroupBox(title)
            inner = QVBoxLayout(box)
            content.setObjectName("startPart")       # (the box shows through)
            inner.addWidget(content)
            column.addWidget(box)
        with_ssh = "ssh" in kinds.parts_on()
        self._add_page("SSH and Serial" if with_ssh else "Sessions", ssh)
        if not with_ssh:                         # (how logs are saved and sessions opened is for every kind)
            for box in ssh.findChildren(QGroupBox):
                if box.title() in ("Jump host", "Saved machines"):
                    box.hide()
        if not self._embedded:          # first-run shortcuts / docs are the app's own
            self._add_page("Startup", self._page_startup())
        from .about import about_html
        about = QLabel(about_html())
        about.setWordWrap(True)
        about.setOpenExternalLinks(True)
        self._add_page("About", about)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        outer.addWidget(btns)

    def _add_page(self, name, content):
        self.nav.addItem(QListWidgetItem(name))
        page = QWidget(); v = QVBoxLayout(page)
        v.setContentsMargins(16, 6, 8, 8)
        title = QLabel(name)
        title.setObjectName("dialogTitle")        # (the theme's: 14 pt semibold)
        v.addWidget(title)
        v.addWidget(content)
        v.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        scroll.setMinimumWidth(page.minimumSizeHint().width() + 20)
        self.pages.addWidget(scroll)

    # ---- pages ----
    def _page_parts(self):
        w = QWidget(); v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        on = kinds.parts_on()
        self.parts = {}
        for part in kinds.PARTS:
            box = QCheckBox(part.name)
            box.setChecked(part.key in on)
            absent = kinds.missing(part)
            box.setEnabled(not absent)
            v.addWidget(box)
            v.addWidget(_wrap(part.line if not absent else f"{part.line}. Not installed yet: pip install {part.extra}"))
            self.parts[part.key] = box
        v.addWidget(_wrap("Console is always there. A part that is off is offered nowhere; its saved sessions are kept."))
        return w

    def _page_appearance(self):
        """(look, terminal)"""
        w = QWidget(); f = QFormLayout(w)
        self.theme = QComboBox()
        for name in theme.THEME_NAMES:
            self.theme.addItem(theme.THEME_LABELS[name], name)
        self.theme.setCurrentIndex(max(0, self.theme.findData(theme.current_name())))
        # LIVE, but arrowing through the list restyled the whole window and
        # re-drew the log once per step: apply when the choice rests
        self._theme_timer = QTimer(self)
        self._theme_timer.setSingleShot(True)
        self._theme_timer.setInterval(_LIVE_THEME_MS)
        self._theme_timer.timeout.connect(
            lambda: self._apply_theme_live(self.theme.currentData()))
        self.theme.currentTextChanged.connect(lambda _name: self._theme_timer.start())
        if self._theme_locked:
            self.theme.setEnabled(False)
            self.theme.setToolTip("Set by the application NikShBridge is embedded in.")
        self.font = QFontComboBox()
        # a terminal draws on a grid of equal cells: monospaced fonts only
        self.font.setFontFilters(QFontComboBox.MonospacedFonts)
        # Shown: the font the terminal really draws with — the one in the
        # settings, or (not installed here, or not monospaced) its fallback.
        # The picker used to land on some other font then (the first it had),
        # and OK saved that: a proportional one put the text off the cell grid,
        # far from the cursor. The setting changes only if another is picked.
        from .vt100 import terminal_font
        self._font_setting = self.cfg.get("term_font") or "Cascadia Mono"
        self.font.setCurrentFont(QFont(
            QFontInfo(terminal_font(self._font_setting, 11)).family()))
        self._font_shown = self.font.currentFont().family()
        self.font_size = QSpinBox(); self.font_size.setRange(7, 28)
        self.font_size.setValue(settings_mod.term_font_size())
        self.scrollback = QSpinBox(); self.scrollback.setRange(2000, 50000)
        self.scrollback.setSingleStep(1000)
        self.scrollback.setValue(self.cfg.get("term_scrollback", 10000))
        self.highlight = QCheckBox("Highlight keywords (error / warning / success)")
        self.highlight.setChecked(self.cfg.get("highlight_keywords", True))
        self.sessions_layout = QComboBox()
        for (value, label), what in zip(settings_mod.SESSIONS_LAYOUTS, (
                "side by side when there is room", "always tabs", "always side by side")):
            self.sessions_layout.addItem(f"{label}: {what}", value)
        self.sessions_layout.setCurrentIndex(max(0, self.sessions_layout.findData(
            self.cfg.get("sessions_layout"))))
        self.sessions_layout.setToolTip(
            "How pinned sessions (up to four) show. Auto: side by side from 1600 x 900 of "
            "room up, else as tabs")
        f.addRow("Theme", self.theme)
        f.addRow("Sessions", self.sessions_layout)
        look = w
        w = QWidget(); f = QFormLayout(w)
        f.addRow("Terminal font", self.font)
        f.addRow("Terminal font size", self.font_size)
        f.addRow("Terminal scrollback (lines)", self.scrollback)
        f.addRow("Keyword colouring", self.highlight)
        f.addRow("", _wrap("Tints plain words like 'error', 'warning' and "
                           "'success' in the terminal — on top of the server's "
                           "own colours, never replacing them. The size applies to "
                           "every terminal (Ctrl + mouse wheel changes it there "
                           "too); font, scrollback and colouring apply to "
                           "sessions opened from now on."))
        return look, w

    def _page_defaults(self):
        w = QWidget(); f = QFormLayout(w)
        self.baud = QSpinBox(); self.baud.setRange(300, 4000000)
        self.baud.setValue(self.cfg.get("default_baud", 115200))
        f.addRow("Default serial baud", self.baud)
        from . import log_export
        self.save_format = QComboBox()
        for fmt in log_export.FORMATS:
            self.save_format.addItem(f"{log_export.LABELS[fmt]} "
                                     f"({log_export.EXTENSIONS[fmt]})", fmt)
        chosen = self.cfg.get("save_format") or log_export.DEFAULT_FORMAT
        self.save_format.setCurrentIndex(max(0, self.save_format.findData(chosen)))
        self.save_format.setToolTip("The type Save output and the other log saves "
                                    "offer first; the save dialog still lists all six")
        f.addRow("Save logs as", self.save_format)
        self.duplicate = QComboBox()
        self.duplicate.addItem("Open another (its tab numbered)", "new")
        self.duplicate.addItem("A terminal in the open tab", "terminal")
        self.duplicate.addItem("Go to the open tab", "switch")
        self.duplicate.setCurrentIndex(max(0, self.duplicate.findData(
            self.cfg.get("duplicate_session_action") or "new")))
        f.addRow("A saved session that is open", self.duplicate)
        self.ls_colors = QCheckBox("Colour ls on targets whose shell does not "
                                   "(busybox, toybox)")
        self.ls_colors.setChecked(bool(self.cfg.get("ls_colors", True)))
        f.addRow("Listings", self.ls_colors)
        self.tab_mode = QComboBox()
        for value, label in settings_mod.TAB_COMPLETION_MODES:
            self.tab_mode.addItem(label, value)
        self.tab_mode.setCurrentIndex(
            max(0, self.tab_mode.findData(self.cfg.get("tab_completion", "auto"))))
        f.addRow("Tab completion (SSH)", self.tab_mode)
        f.addRow("", _wrap("Automatic: NikShBridge's list of folders, files and programs "
                           "on shells whose own Tab is poor (BusyBox ash, ksh, dash), "
                           "the shell's own on bash and zsh (on bash with the current "
                           "folder's programs added as ./name on the first word). For "
                           "SSH sessions opened "
                           "from now on; serial, local and Windows terminals keep "
                           "the shell's own Tab."))
        return w

    def _page_jump(self):
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(_wrap("The RDP / Windows machine NikShBridge hops through. Entered "
                          "once here, reused by every session that uses 'via jump host'."))
        f = QFormLayout(); v.addLayout(f)
        self.jhost = QLineEdit(self._jump_before["host"])
        self.juser = QLineEdit(self._jump_before["user"])
        self.jdomain = QLineEdit(self._jump_before["domain"])
        self.jpass = QLineEdit(self._jump_before["password"])
        self.jpass.setEchoMode(QLineEdit.Password); theme.attach_eye(self.jpass)
        f.addRow("Host", self.jhost); f.addRow("User", self.juser)
        f.addRow("Domain", self.jdomain); f.addRow("Password", self.jpass)
        return w

    def _page_machines(self):
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(_wrap("Saved RDP / Windows machines — host drop-downs in the "
                          "SSH / Serial dialog."))
        self.manage_btn = QPushButton(); self.manage_btn.setProperty("role", "ghost")
        self.manage_btn.clicked.connect(self._manage_machines)
        self._update_manage_label()
        v.addWidget(self.manage_btn)
        return w

    def _page_startup(self):
        w = QWidget(); v = QVBoxLayout(w)
        self.docs = QCheckBox("Open docs on first run")
        self.docs.setChecked(self.cfg.get("open_docs_first_run", True))
        self.shortcut = QCheckBox("Keep the Desktop and Start-menu shortcuts")
        self.shortcut.setChecked(self.cfg.get("make_shortcut_first_run", True))
        v.addWidget(self.docs); v.addWidget(self.shortcut)
        return w

    # ---- live theme: applies AND persists the instant you pick it (so it sticks
    #      without OK, and Cancel doesn't undo it — theme is an immediate setting) ----
    def done(self, result):
        # a theme picked just before OK / Cancel still applies (and sticks)
        if self._theme_timer.isActive():
            self._theme_timer.stop()
            self._apply_theme_live(self.theme.currentData())
        super().done(result)

    def _apply_theme_live(self, name):
        # persist immediately so the choice survives Cancel / closing the dialog
        settings_mod.save({"theme": name})
        if self._win is not None and hasattr(self._win, "apply_theme"):
            try:
                self._win.apply_theme(name)        # styles + log + icons everywhere
                return
            except Exception:
                pass
        if not self._embedded:          # hosted, the application's look is the host's
            QApplication.instance().setStyleSheet(theme.stylesheet(name))

    # ---- machines ----
    def _update_manage_label(self):
        self.manage_btn.setText(f"Manage machines…   ({len(self._machines)} saved)")

    def _manage_machines(self):
        dlg = MachinesDialog(self._machines, self)
        if dlg.exec() == QDialog.Accepted:
            self._machines = dlg.result_machines()
            self._update_manage_label()

    def _chosen_font(self) -> str:
        """The terminal font to save: the one picked, or — none picked — the
        setting as it was (not the stand-in shown for a font this machine
        lacks: the setting still works on a machine that has it)."""
        family = self.font.currentFont().family()
        return self._font_setting if family == self._font_shown else family

    def accept(self):
        for title, page in self._own_pages:
            try:
                page.save()
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Settings", f"The page {title} could not be saved: the settings file is in use or cannot be written."
                                                      f"\n\n{exc}")
                return
        super().accept()

    def result_settings(self) -> dict:
        return dict(self._result(), parts=self._chosen_parts())

    def _chosen_parts(self):
        """The parts as ticked; one that is not installed keeps what was chosen for it."""
        before = self.cfg.get("parts")
        chosen = [k for k, box in self.parts.items() if (box.isChecked() if box.isEnabled() else before is None or k in before)]
        return None if before is None and len(chosen) == len(self.parts) else chosen

    def _result(self) -> dict:
        """The settings to save. The shared jump host is saved here already, and
        only if it was changed in this dialog: its host, user, domain and
        password together (see settings.set_shared_jump). Pressing OK with the
        jump page untouched wrote this dialog's password next to whatever jump
        host another process had saved meanwhile. ``jump_problem`` says why a
        changed jump host could not be saved (None: it was, or was unchanged)."""
        self.jump_problem, self.jump_notes = None, []
        new = {"host": self.jhost.text().strip(), "user": self.juser.text().strip(),
               "domain": self.jdomain.text().strip(), "password": self.jpass.text()}
        fields = ("host", "user", "domain", "password")
        if tuple(new[f] for f in fields) != tuple(self._jump_before[f] for f in fields):
            old = settings_mod.shared_jump()     # another process may have saved one
            problem = settings_mod.set_shared_jump(
                new["host"], new["user"], new["domain"], new["password"])
            if problem is not None:
                self.jump_problem = problem
            elif (old["host"], old["user"], old["password"]) != \
                    (new["host"], new["user"], new["password"]):
                # Sessions through the old jump host keep ITS password: a stale
                # copy of a changed one is dropped (2.0.0 stored one per session,
                # and it locked the account), and one that took the shared
                # password keeps it when Settings moves to another jump host.
                # Sessions through any other jump host are left alone.
                from .sessions import SessionStore
                self.jump_notes = SessionStore().shared_jump_changing(old, new) or []
        result = {
            "machines": self._machines,
            "sessions_layout": self.sessions_layout.currentData(),
            "term_font": self._chosen_font(),
            "term_font_size": self.font_size.value(),
            "term_scrollback": self.scrollback.value(),
            "highlight_keywords": self.highlight.isChecked(),
            "default_baud": self.baud.value(),
            "save_format": self.save_format.currentData(),
            "duplicate_session_action": self.duplicate.currentData(),
            "ls_colors": self.ls_colors.isChecked(),
            "tab_completion": self.tab_mode.currentData() or "auto",
        }
        if not self._theme_locked:
            result["theme"] = self.theme.currentData()
        if not self._embedded:
            result["open_docs_first_run"] = self.docs.isChecked()
            result["make_shortcut_first_run"] = self.shortcut.isChecked()
        return result

"""The tabbed multi-session main window.

Under the menu bar, one tab row: the Sessions icon (its panel floats over the
page, or is pinned beside it), the session tabs, New, Quick connect and the
work area button. Each session tab has its pages (an SSH session's Terminal,
SFTP and Logs) on a bar down its left edge; the Split tab shows pages of
several sessions side by side (see :mod:`shellcentral.gui.split_view`), the
Pinned tab whole sessions (:mod:`shellcentral.gui.pinned_grid`). The log
docks at the bottom, shown on demand; the status bar's chips say what is
going on.

The same window runs as the desktop app or, with ``WindowOptions(embedded=True)``,
as a child widget of another application (see :mod:`shellcentral.gui.embed`)."""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt, QEvent, QPoint, QSize, QTimer, QThread, Signal
from PySide6.QtGui import QIcon, QKeySequence
from PySide6.QtWidgets import (QMainWindow, QSizePolicy, QWidget, QVBoxLayout, QHBoxLayout, QDockWidget,
                               QLabel, QLineEdit, QMessageBox, QToolButton,
                               QApplication, QDialog, QFormLayout, QSpinBox,
                               QDialogButtonBox, QWidgetAction)
from PySide6.QtGui import QAction, QShortcut

from . import glyphs, side_by_side, theme, qtutil
from .. import kinds
from .log_panel import LogPanel
from .sessions import SessionStore, jump_password_for, jump_secret_to_store
from .session_dialog import SessionDialog
from .settings_dialog import SettingsDialog
# NB: session_widgets pulls in paramiko (via ..core) — import it lazily, inside
# open_session_named, so building the window doesn't load paramiko up front.

ICON_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                         "assets", "icon.ico")

INHERIT_THEME = "inherit"       # WindowOptions.theme: keep the host's own styling


def unsaved_editor_count() -> int:
    """Remote-file editors whose changes are not saved anywhere. They outlive a
    closed session tab (offline), but not the window that owns them."""
    import sys
    remote_edit = sys.modules.get(__package__ + ".remote_edit")
    if remote_edit is None:                 # no editor was ever opened
        return 0
    return len(remote_edit.unsaved_editors())


def confirm_unsaved_editors(parent) -> bool:
    """True when no editor has unsaved changes, or the user agrees to lose them."""
    count = unsaved_editor_count()
    if not count:
        return True
    return QMessageBox.question(
        parent, "Unsaved remote files",
        f"{count} remote file editor(s) have unsaved changes, which will be lost."
        f"\n\nSave them first (or use \"Save a copy…\" if their session has "
        f"closed). Quit anyway?",
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes


_KIND_WORDS = {"ssh": "SSH", "serial": "Serial", "serial-ssh": "Serial over SSH", "adb": "ADB"}
_DEVICE_WORK = {"recording": "a recording runs", "transfer": "a file copy runs", "install": "an app install runs",
                "save": "a save runs"}
_STATE_TONE = {"connected": "ok", "open": "ok", "connecting": "busy", "reconnecting": "busy",
               "disconnected": "down"}


def unsaved_editor_paths() -> list:
    """The remote files whose editors have unsaved changes."""
    import sys
    remote_edit = sys.modules.get(__package__ + ".remote_edit")
    if remote_edit is None:
        return []
    return [getattr(editor, "_path", "") or "?" for editor in remote_edit.unsaved_editors()]


def _close_box(parent, title, rows, unsaved):
    """The question before closing: *rows* (MainWindow.session_rows) as a table,
    then what ends with them (running copies, running commands, *unsaved*
    remote files). (box,
    the button that closes, Cancel); Cancel is the default."""
    from html import escape
    count = len(rows)
    doing = "Quitting" if title.startswith("Quit") else "Closing"
    head = (f"These {count} sessions are open. {doing} disconnects and closes them."
            if count != 1 else f"This session is open. {doing} disconnects and closes it.")
    cells = "".join(
        f"<tr><td>{escape(r['name'])}</td><td>{escape(r['kind'])}</td>"
        f"<td>{escape(r['address'])}</td><td style='color:"
        f"{glyphs.STATE_COLORS.get(_STATE_TONE.get(r['now'], ''), '')}'>{escape(r['now'])}</td></tr>"
        for r in rows)
    table = ("<table cellspacing='0' cellpadding='4'><tr><th align='left'>Session</th>"
             "<th align='left'>Kind</th><th align='left'>Address</th><th align='left'>Now</th>"
             f"</tr>{cells}</table>") if rows else ""
    copies = [line for r in rows for line in r.get("copies", r["busy"])]
    commands = [line for r in rows for line in r.get("commands", [])]
    ending = []
    if copies:
        word = "copy" if len(copies) == 1 else "copies"
        ending.append(f"{len(copies)} {word} still running: " + "; ".join(copies))
    if commands:
        word = "command" if len(commands) == 1 else "commands"
        ending.append(f"{len(commands)} {word} still running: " + "; ".join(commands))
    if unsaved:
        word = "file" if len(unsaved) == 1 else "files"
        ending.append(f"{len(unsaved)} {word} not saved: " + "; ".join(unsaved))
    after = ("<p>Ended with them:<br>" + "<br>".join(escape(e) for e in ending) + "</p>"
             if ending else "")
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Question)
    box.setTextFormat(Qt.RichText)
    box.setText(f"<p>{escape(head)}</p>{table}{after}")
    # (Cancel first, the closing button last: as in the agreed picture; the
    # roles only place them)
    cancel = box.addButton("Cancel", QMessageBox.AcceptRole)
    close = box.addButton("Quit and close them" if doing == "Quitting" else "Close them",
                          QMessageBox.DestructiveRole)
    close.setProperty("role", "danger")
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, close, cancel


def ask_before_closing(parent, title, rows) -> bool:
    """True when nothing is open or the user agreed to close what is."""
    unsaved = unsaved_editor_paths()
    if not rows and not unsaved:
        return True
    box, close, _cancel = _close_box(parent, title, rows, unsaved)
    agreed = _ask(box, close)
    box.deleteLater()
    return agreed


def _ask(box, close) -> bool:
    """Show *box* and wait: True when *close* was the answer."""
    box.exec()
    return box.clickedButton() is close


class _SessionsPopup(QWidget):
    """The Sessions panel over the page in a narrow window (M3): a popup, so it is a window of its own above a running
    screen, Windows draws its shadow, and a click elsewhere or Esc closes it."""
    folded = Signal()

    def __init__(self, window):
        super().__init__(window, Qt.Popup)
        self.setObjectName("sessionsPopup")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

    def take(self, panel) -> None:
        if panel.parentWidget() is not self:
            self.layout().addWidget(panel)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.folded.emit()


@dataclass(frozen=True)
class WindowOptions:
    """How a :class:`MainWindow` is hosted. The defaults are the desktop app.

    ``embedded`` makes it a child widget that leaves the application alone: the
    stylesheet, window icon and keyboard shortcuts stay inside it, closing it
    never quits, and it offers neither Exit nor a self-update.
    """
    embedded: bool = False
    menu_bar: bool = True
    ribbon: bool = True
    sidebar: bool = True
    log_dock: bool = True
    status_bar: bool = True
    home: bool = True               # the start page while no session is open
    settings_entry: bool = True     # File › Settings… (a host may show them itself)
    toasts: bool = True             # the cards in the corner (a host may show them itself)
    theme: Optional[str] = None     # None: the saved theme; a name; INHERIT_THEME
    layout: Optional[str] = None    # None: the saved layout; "standard" / "compact"


class _DockTitle(QWidget):
    """A dock's title with a close button that shows on any ground, also in a
    host's own look (Qt's is a black mark on a dark title). The dock is still
    dragged by it: the mouse is left to the dock."""

    def __init__(self, text, dock):
        super().__init__(dock)
        self.setObjectName("dockTitle")
        self.setAttribute(Qt.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 3, 5, 3)
        row.setSpacing(6)
        label = QLabel(text)
        label.setObjectName("dockTitleText")
        row.addWidget(label, 1)
        self.close_button = QToolButton()
        self.close_button.setObjectName("innerTabClose")
        self.close_button.setIcon(glyphs.close_icon())
        self.close_button.setIconSize(QSize(16, 16))
        self.close_button.setFixedSize(24, 22)
        self.close_button.setAutoRaise(True)
        self.close_button.setFocusPolicy(Qt.NoFocus)
        self.close_button.setToolTip(f"Close the {text.lower()}")
        self.close_button.setAccessibleName(f"Close the {text.lower()}")
        self.close_button.clicked.connect(dock.close)
        row.addWidget(self.close_button)


class _RemoteInstallDialog(QDialog):
    """Collects the WinRM details for installing OpenSSH on a remote machine."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Install SSH server on a remote machine")
        self.setMinimumWidth(460)
        from . import theme
        lay = QVBoxLayout(self)
        msg = QLabel("Install OpenSSH Server on another Windows machine over "
                     "WinRM. This PC fetches OpenSSH from Microsoft once and sends it "
                     "there. Needs WinRM (port 5985) reachable and a "
                     "local-admin account on that machine.")
        msg.setWordWrap(True); lay.addWidget(msg)
        form = QFormLayout(); lay.addLayout(form)
        self.host = QLineEdit(); self.host.setPlaceholderText("RDP machine IP, e.g. 10.0.0.20")
        self.user = QLineEdit(); self.user.setPlaceholderText("a local-admin user on that machine")
        self.domain = QLineEdit(); self.domain.setPlaceholderText("Windows domain (optional)")
        self.password = QLineEdit(); self.password.setEchoMode(QLineEdit.Password)
        theme.attach_eye(self.password)
        self.port = QSpinBox(); self.port.setRange(1, 65535); self.port.setValue(22)
        self.port.setToolTip("SSH port to open on the remote machine.")
        form.addRow("Host", self.host)
        form.addRow("User", self.user)
        form.addRow("Domain", self.domain)
        form.addRow("Password", self.password)
        form.addRow("SSH port", self.port)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText("Install")
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def values(self) -> dict:
        return {"host": self.host.text().strip(), "user": self.user.text().strip(),
                "domain": self.domain.text().strip(),
                "password": self.password.text(), "port": self.port.value()}


class _RemoteInstallThread(QThread):
    progress = Signal(str)
    done = Signal(bool, str)

    def __init__(self, params):
        super().__init__()
        self.p = params

    def run(self):
        from ..ssh import openssh
        from ..ssh.engine.winrm_bootstrap import enable_openssh_via_winrm_offline
        try:
            openssh_dir = openssh.fetch(self.progress.emit)
            res = enable_openssh_via_winrm_offline(
                self.p["host"], self.p["user"], self.p["password"], openssh_dir,
                domain=self.p.get("domain") or None, ssh_port=self.p.get("port", 22),
                log=self.progress.emit)
            self.done.emit(True, res.get("status", "Running"))
        except Exception as exc:
            self.done.emit(False, f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    # for an embedding application (see embed.py)
    session_opened = Signal(object, str)    # page widget, name
    session_closed = Signal(object)         # page widget
    current_page_changed = Signal(object)   # the tab now in front (None: no tab)
    theme_changed = Signal(str)
    sessions_panel_shown = Signal(bool)     # opened (True) or closed

    def __init__(self, parent=None, options: Optional[WindowOptions] = None):
        super().__init__(parent)
        self.options = options or WindowOptions()
        self.embedded = self.options.embedded
        if self.embedded:
            # QMainWindow's constructor forces Qt.Window; this makes it an
            # ordinary child of whatever the host puts it in.
            self.setWindowFlags(Qt.Widget)
        else:
            self.setWindowTitle("NikShBridge")
            if os.path.exists(ICON_PATH):
                self.setWindowIcon(QIcon(ICON_PATH))
            self.resize(1200, 780)
        self._set_theme_mode(self.options.theme)
        # theme is applied app-wide in app.main(); set here too for safety
        self._apply_stylesheet(theme.current_name())

        self.store = SessionStore()
        from ..worker import wire
        wire.window_thread = threading.get_ident()      # from here on this thread never waits for a worker for long
        # sessions.json in use by another program at start-up: read it again until
        # it can be (see reload_saved_sessions)
        self._store_retry = QTimer(self)
        self._store_retry.timeout.connect(self.reload_saved_sessions)
        if self.store.unread:
            self._store_retry.start(self._STORE_RETRY_MS)
        self._states = {}                # page -> "ok" / "busy" / "down" (its dot)
        self._title_numbers = {}         # session name -> the last "(n)" its tabs got
        # more of what still runs in a session (page -> what, a line each), for
        # session_rows: a host's own `run` (control.py)
        self.command_sources: list = []
        self._work_area_saved = None     # what F11 hid, to bring back
        self._pins = []                  # the pinned sessions, in the order of the grid
        self._pins_said = ""             # what the status bar said of them last
        self._grid = None                # the Pinned tab, while they are side by side
        self._watched_window = None      # whose screenChanged, and the screen whose
        self._watched_screen = None      # signals, _room_may_have_changed hears
        self._jobs = set()
        self._room_timer = QTimer(self)
        self._room_timer.setSingleShot(True)
        self._room_timer.setInterval(self._ROOM_SETTLE_MS)
        self._room_timer.timeout.connect(self._sync_pins)
        from . import settings as _s
        # View › Layout: Compact. Chosen by the host: for this run only, not saved
        self.layout_locked = self.options.layout is not None
        self._compact_ribbon = (self.options.layout == "compact" if self.layout_locked
                                else bool(_s.get("compact_ribbon")))
        self.named_actions = {}          # stable name -> QAction, for embedders
        self._build_actions()
        self._build_menubar()
        self._build_center()
        self._build_sidebar()
        self._build_log_dock()
        if self.embedded:
            self._scope_menu_shortcuts()
            for dock in (self._sidebar_dock, self._log_dock):
                # a dock floating off on its own would leave the host's window
                dock.setFeatures(dock.features() & ~QDockWidget.DockWidgetFloatable)

        from .status_bar import StatusBar
        self.setStatusBar(StatusBar())
        self.statusBar().showMessage("Ready")
        self._build_status_chips()
        self._install_shortcuts()
        from .toast import ToastHost
        self._toasts = ToastHost(self, show_log=self._show_log)
        self.log_panel.silent.setVisible(not self.embedded)      # (a host says it with its toasts option)
        if not self.embedded:
            from . import settings as _s
            self.log_panel.silent.setChecked(bool(_s.get("mute_popups_with_log")))
            self.log_panel.silent.toggled.connect(
                lambda on: (_s.save({"mute_popups_with_log": bool(on)}), self._sync_silent()))
            self._log_dock.visibilityChanged.connect(lambda _shown: self._sync_silent())
            self._sync_silent()
        self._home = None
        self._start_tab = None           # File › Start page while sessions are open
        if self.options.home:
            from .start_page import StartPage
            self._home = StartPage(self)
            self._content.addWidget(self._home)
        self.refresh_sessions()
        self._sync_content()
        self._apply_layout()
        if self.embedded:
            o = self.options
            self.set_chrome(menu_bar=o.menu_bar, ribbon=o.ribbon, sidebar=o.sidebar,
                            status_bar=o.status_bar, settings_entry=o.settings_entry,
                            toasts=o.toasts)
            # the log is one click away (its chip) unless the host does not want it
            self._log_chip.setVisible(bool(o.log_dock))
            if not o.log_dock:
                self._toasts.show_log = None     # (the cards offer no Show log)
        # with the window as context: deleted first (a host that dropped it at
        # once), the report does not run on a deleted window
        qtutil.single_shot(0, self, self._report_store_problems)

    def _set_theme_mode(self, choice):
        """``None``: the user's saved theme. A name: that theme, chosen by the
        embedding application for this run only (theme_locked). INHERIT_THEME: no
        stylesheet of ours; icon / log colours follow the host's palette."""
        self.theme_locked = choice is not None
        self._inherit_style = choice == INHERIT_THEME
        if self._inherit_style:
            theme.set_active(theme.closest_to_palette(self.palette()))
        elif choice:
            theme.set_active(choice)

    def current_theme(self) -> str:
        return INHERIT_THEME if self._inherit_style else theme.current_name()

    def set_theme(self, name):
        """Switch theme now: a theme name or INHERIT_THEME. Saved as the user's
        choice unless the embedding application decides the theme."""
        if name != INHERIT_THEME:
            if theme.resolve_name(name, None) is None:
                raise ValueError(f"unknown theme {name!r}")
            name = theme.resolve_name(name)      # a retired one: the one of its kind
        if self.theme_locked or name == INHERIT_THEME:
            self._set_theme_mode(name)
        else:
            from . import settings as _s
            _s.save({"theme": name})
        if self._inherit_style:
            self.setStyleSheet("")
        self._sync_theme_menu()
        self.apply_theme(theme.current_name())
        self._tab_row.set_own_look(not self._inherit_style)

    def _apply_stylesheet(self, name):
        """App-wide when this window IS the application. Hosted, only this widget
        tree (dialogs and menus inherit it from their parent), or nothing at all
        when the host's own styling is to be kept — then only the check boxes'
        boxes and radio buttons' rings are NikShBridge's (see indicators.py): some
        styles draw them from a dark palette in a colour that does not show.

        The font: NikShBridge's own (theme.ui_font, Segoe UI on Windows) on this
        window, unless the host's look is kept — then the host's."""
        from . import indicators
        from PySide6.QtGui import QFont
        # (with the host's look kept, a font it asked for itself still counts)
        font = None if self._inherit_style and not theme.host_font_set() \
            else theme.ui_font()
        # QFont(): nothing of its own, the host's font comes through again
        self.setFont(font if font is not None else QFont())
        if not self.embedded:
            QApplication.instance().setStyleSheet(theme.stylesheet(name))
        elif self._inherit_style:
            indicators.follow(self)
        else:
            indicators.leave(self)
            self.setStyleSheet(theme.stylesheet(name))

    def _scope_menu_shortcuts(self):
        """Hosted, a shortcut must only work while the keyboard is inside NikShBridge;
        the default (window) context would steal the host's Ctrl+S and friends, and
        where both define a key Qt fires neither. That context needs the action on
        a widget holding the focus, and a menu's own widgets never do."""
        for entry in self.menuBar().actions():
            menu = qtutil.menu_of(entry)
            for action in menu.actions() if menu is not None else ():
                if not action.shortcut().isEmpty():
                    action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
                    self.addAction(action)

    def set_chrome(self, *, menu_bar=None, ribbon=None, sidebar=None, log_dock=None,
                   status_bar=None, settings_entry=None, toasts=None):
        """Show or hide the parts around the tabs; ``None`` leaves one as it is.

        ``ribbon``: the tab row's tools (New, Quick connect, the work area
        button). ``sidebar``: the Sessions panel and its handle (shown: open
        or closed, as the user left it). ``log_dock``: the log and its chip.
        ``toasts``: the cards in the corner (a host
        that gets them as events shows its own). ``settings_entry``: File › Settings… (a host that shows NikShBridge's
        settings on a page of its own hides it; show_settings() still opens
        the dialog)."""
        if toasts is not None:
            self._toasts.silent = not toasts
        if settings_entry is not None:
            self.named_actions["settings"].setVisible(bool(settings_entry))
        if sidebar is not None:
            self._sidebar_by_host = not sidebar
            self._sidebar_dock.setVisible(bool(sidebar) and not self.in_work_area())
        if ribbon is not None:
            self._ribbon.setVisible(bool(ribbon))
            self._new_button.setVisible(bool(ribbon))
        if log_dock is not None:
            self._log_dock.setVisible(bool(log_dock))
            self._log_chip.setVisible(bool(log_dock))
            # the cards' Show log: not while the host keeps the log out
            self._toasts.show_log = self._show_log if log_dock else None
        for value, part in ((menu_bar, self.menuBar()), (status_bar, self.statusBar())):
            if value is not None:
                part.setVisible(bool(value))
        self._sync_sidebar()

    def shown_parts(self) -> dict:
        """The parts set_chrome() decides, as they are: ``{part: shown}`` (the
        sidebar: its handle is offered; the log: open, or its chip there)."""
        return {"menu_bar": not self.menuBar().isHidden(),
                "ribbon": not self._ribbon.isHidden(),
                "sidebar": not self._sidebar_by_host,
                "log_dock": not (self._log_dock.isHidden() and self._log_chip.isHidden()),
                "status_bar": not self.statusBar().isHidden(),
                "settings_entry": self.named_actions["settings"].isVisible(),
                "toasts": not self._toasts.silent}

    def _report_store_problems(self):
        """Say so when sessions.json / settings.json could not be read. Staying
        silent would look like the sessions just vanished. A damaged file was
        copied aside; one that another program held open (a passing lock) was
        not, and is read again (sessions: see reload_saved_sessions)."""
        from . import settings as settings_mod
        problems = [m for m in (self.store.load_problem, settings_mod.load_problem,
                                settings_mod.save_problem) if m]
        if not problems:
            return
        for message in problems:
            self.log_panel.append(f"[ERROR] {message}")
        notes = []
        if any(getattr(m, "backup", None) for m in problems):
            notes.append("NikShBridge is starting without it. Nothing was deleted: fix or "
                         "restore the copy named above if you need what was in it.")
        if any(getattr(m, "transient", False) for m in problems):
            note = ("Nothing was copied or changed: another program (an antivirus "
                    "scan, a backup or sync tool) had the file open, and NikShBridge "
                    "does not write over a file it cannot read.")
            if self.store.unread:
                note += (" It reads the saved sessions again by itself and lists "
                         "them as soon as it can.")
            notes.append(note)
        if not notes:
            notes.append("NikShBridge is starting without it.")
        QMessageBox.warning(self, "Saved data could not be read",
                            "\n\n".join(problems + notes))

    # ---- actions: the menus', the New menu's and the embedders' (named) ----
    def _action(self, glyph, tone, text, slot, key=None, name=None, tip=None):
        """A QAction with a glyph icon. *name*: its stable public name
        (embed.py's action()); *key*: a shortcut or a list of them."""
        icon = glyphs.icon(glyph, tone) if glyph else QIcon()
        act = QAction(icon, text, self)
        act.triggered.connect(lambda _checked=False: slot())
        if key:
            keys = key if isinstance(key, (list, tuple)) else [key]
            act.setShortcuts([QKeySequence(k) for k in keys])
        if tip:
            act.setToolTip(tip)
            act.setStatusTip(tip)
        if name:
            self.named_actions[name] = act
        return act

    def _build_actions(self):
        a = self._action
        self._act_kinds = {}
        for kind in kinds.ALL:
            if kind.key == "local":
                self._build_shell_actions()
            else:
                self._act_kinds[kind.key] = a(kind.glyph, kind.tone, f"{kind.name}…", lambda k=kind.key: self.new_session(prefer_type=k),
                                              name="session" if kind.key == "ssh" else None, tip=kind.line)
        self._act_new_ssh, self._act_new_serial = self._act_kinds["ssh"], self._act_kinds["serial"]
        self._act_save_session = a("bookmark", "blue", "Save a session…",
                                   lambda: self.new_session(connect=False), key="Ctrl+N",
                                   tip="Saved in the Sessions panel; connect when you like")
        self._act_ssh_server = a("server", "teal", "Set up SSH server on this PC…",
                                 self.setup_ssh_server, name="ssh_server",
                                 tip="OpenSSH, for remote use of this PC")
        a("folder", "blue", "Files", lambda: self._show_inner("Files"),
          name="sftp", tip="The open session's Files page")
        a("logs", "amber", "Logs", lambda: self._show_inner("Logs"), name="logs",
          tip="The open session's Logs page")
        a("split", "blue", "Split / unsplit", self.toggle_split, name="split",
          tip="A Split tab with every open session's terminal side by side, "
              "or back to tabs")
        a("logs", "dim", "Show / hide the log", self.toggle_log, name="log_dock",
          tip="NikShBridge's own log")
        a("gear", "dim", "Settings…", self.show_settings, name="settings",
          tip="Theme, terminal, jump host, machines")
        if not self.embedded:           # updating would close and relaunch the host
            a("update", "blue", "Check for updates…", self.check_updates, name="updates")
        a("book", "purple", "Documentation", self._open_docs, name="help")
        a("bookmark", "accent", "About NikShBridge", self.show_about, name="about")

    def _build_shell_actions(self):
        """The Console, one click away: each shell of this PC in a tab, and (Windows) as administrator."""
        from . import localshell
        names = localshell.available_shells()
        self._act_shells = [self._action("terminal", "blue", label, lambda n=label: self.open_shell(n), key="" if i else "Ctrl+Shift+L",
                                         name="local_cmd" if i else "local", tip="A Console: this shell of this PC in a tab")
                            for i, label in enumerate(names)]
        self._act_local = self._act_kinds["local"] = self._act_shells[0]
        self._act_admin = [] if os.name != "nt" or localshell.is_admin() else [
            self._action("shield", "amber", f"{label} as administrator", lambda n=label: self.open_shell(n, True),
                         name="local_cmd_admin" if i else "local_admin", tip="In a window of its own; Windows asks first")
            for i, label in enumerate(names)]
        self._act_shells += self._act_admin
        # label -> [its action, its administrator one]: the Sessions panel's rows follow them (a host locks a shell by its action)
        self._shell_actions = {label: [self._act_shells[i], self._act_admin[i] if i < len(self._act_admin) else None]
                               for i, label in enumerate(names)}
        for action in self._act_shells:
            action.changed.connect(self._shell_actions_changed)

    # ---- menu bar ----
    def _build_menubar(self):
        mb = self.menuBar()
        ic = theme.emoji_icon
        named = self.named_actions

        m_file = mb.addMenu("&File")
        self._kind_menu = m_file.addMenu(glyphs.icon("plus", "accent"), "New session")
        for act in self._new_actions():
            self._kind_menu.addAction(act)
        m_file.addAction(self._act_save_session)
        m_file.addAction(glyphs.icon("house", "accent"), "Start page", self.open_home)
        m_file.addSeparator()
        m_file.addAction(glyphs.icon("save", "teal"), "Save terminal output…",
                         self._save_current_output, QKeySequence("Ctrl+S"))
        if not self.embedded:           # leaving is the host's business
            m_file.addSeparator()
            m_file.addAction(ic("⏻", "#f06e60"), "Exit", self.close,
                             QKeySequence("Ctrl+Q"))

        m_view = mb.addMenu("&View")
        m_view.addAction(named["sftp"])
        m_view.addAction(named["logs"])
        m_view.addSeparator()
        m_view.addAction(named["split"])
        m_view.addAction(named["log_dock"])
        # Ctrl+Shift+B works everywhere; Ctrl+B outside a
        # terminal, which keeps it for the shell (tmux's prefix, for one).
        # Hosted, only the Ctrl+Shift one: the host may have a Ctrl+B of its
        # own, and two on one key make Qt fire neither.
        self._sidebar_act = m_view.addAction(glyphs.icon("bookmark", "blue"), "Sessions")
        self._sidebar_act.setCheckable(True)
        keys = ["Ctrl+Shift+B"] if self.embedded else ["Ctrl+Shift+B", "Ctrl+B"]
        self._sidebar_act.setShortcuts([QKeySequence(k) for k in keys])
        self._sidebar_act.setToolTip("Open or close the Sessions panel (Ctrl+Shift+B)")
        self._sidebar_act.triggered.connect(self._sessions_by_key)
        layout = m_view.addMenu("Layout")
        from PySide6.QtGui import QActionGroup
        group = QActionGroup(self)
        group.setExclusive(True)
        self._standard_act = layout.addAction("Standard: names beside the icons")
        self._density_act = layout.addAction("Compact: icons only, slimmer rows")
        for act, compact in ((self._standard_act, False), (self._density_act, True)):
            act.setCheckable(True)
            group.addAction(act)
            act.triggered.connect(lambda _=False, c=compact: self.set_compact_layout(c))
        self._work_act = m_view.addAction(glyphs.icon("expand", "blue"), "Work area")
        self._work_act.setCheckable(True)
        self._work_act.setShortcut(QKeySequence("F11"))
        self._work_act.setToolTip("Only the tabs and the page (F11)")
        self._work_act.triggered.connect(lambda checked: self.toggle_work_area(checked))
        # Split and the log: their box says whether they are open now
        for act in (named["split"], named["log_dock"]):
            act.setCheckable(True)
            act.triggered.connect(lambda _checked=False: self._sync_view_marks())
        m_view.aboutToShow.connect(self._sync_view_marks)
        for act in (self._sidebar_act, self._work_act, named["split"], named["log_dock"]):
            act.setIconVisibleInMenu(False)      # (an icon takes the check box's place)

        m_view.addSeparator()
        self._theme_group = QActionGroup(self)
        self._theme_group.setExclusive(True)
        for name in theme.THEME_NAMES:
            act = m_view.addAction(theme.THEME_LABELS[name])
            act.setCheckable(True)
            act.setData(name)
            act.triggered.connect(lambda _=False, n=name: self.set_theme(n))
            self._theme_group.addAction(act)
        self._theme_act = m_view.addAction(self._theme_icon(), "Switch Black / White")
        self._theme_act.setToolTip("Switch between the Black and the White theme")
        self._theme_act.triggered.connect(self._toggle_theme)
        self._sync_theme_menu()

        self._device_menu = mb.addMenu("&Device")
        self._device_menu.setToolTipsVisible(True)
        self._device_menu.menuAction().setVisible(False)         # (there while the ADB part is on)

        m_session = mb.addMenu("&Session")
        m_session.addAction(glyphs.icon("copy", "blue"), "Copy", self._term_copy,
                            QKeySequence("Ctrl+Shift+C"))
        m_session.addAction(glyphs.icon("paste", "blue"), "Paste", self._term_paste,
                            QKeySequence("Ctrl+Shift+V"))
        m_session.addAction(ic("⤓"), "Scroll to bottom (live)", self._term_to_bottom)
        m_session.addAction(glyphs.icon("eraser", "amber"), "Clear screen", self._term_clear)
        m_session.addSeparator()
        m_session.addAction(ic("▶"), "Open the selected one", self.open_selected)
        m_session.addAction(glyphs.icon("edit", "purple"), "Edit…", self.edit_session)
        m_session.addAction(glyphs.icon("copy", "blue"), "Duplicate", self._duplicate_session)
        m_session.addAction(glyphs.icon("trash", "red"), "Delete", self.delete_session)

        m_tools = mb.addMenu("&Tools")
        m_tools.addAction(self._act_ssh_server)
        m_tools.addAction(glyphs.icon("download", "blue"), "Take over from ADB Central / Shell Central…", self.take_over)
        m_tools.addAction(glyphs.icon("arrow-up", "blue"), "Export saved sessions…", self.export_sessions)
        m_tools.addAction(glyphs.icon("arrow-right", "blue"), "Import saved sessions…", self.import_sessions)
        if os.name == "nt" and not self.embedded:
            m_tools.addAction(glyphs.icon("external", "blue"), "Make Desktop and Start menu shortcuts", self.make_shortcuts)
        m_tools.addSeparator()
        m_tools.addAction(named["settings"])

        m_help = mb.addMenu("&Help")
        if "updates" in named:
            m_help.addAction(named["updates"])
            named["updates"].setVisible(not self.embedded)       # (inside a host the host updates its tools)
        m_help.addAction(named["help"])
        m_help.addSeparator()
        m_help.addAction(named["about"])
        self._build_new_menu()
        if not self.embedded:                # in the work area the menu bar is hidden, and Qt then drops the keys of its menus
            for entry in mb.actions():
                menu = qtutil.menu_of(entry)
                for action in menu.actions() if menu is not None else ():
                    if not action.shortcut().isEmpty():
                        self.addAction(action)

    def _sync_theme_menu(self):
        """View's themes: the one in force ticked; gone while the embedding application decides the theme."""
        if not hasattr(self, "_theme_act"):
            return
        self._theme_act.setVisible(not self.theme_locked)
        current = theme.current_name()
        for act in self._theme_group.actions():
            act.setVisible(not self.theme_locked)
            act.setChecked(act.data() == current)

    def _new_actions(self) -> tuple:
        """The shells in the Console's place, then the other kinds."""
        return (*[act for act in self._act_shells if act not in self._act_admin],
                *[act for key, act in self._act_kinds.items() if key != "local"], *self._act_admin)

    def _build_new_menu(self):
        """New ▾, right after the tabs: a row per way to start something, each
        with a line saying what it is."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setObjectName("newMenu")
        self._act_start = QAction(glyphs.icon("house", "accent"), "Start page", self)
        self._act_start.setToolTip("All kinds and the pinned sessions")
        self._act_start.triggered.connect(self.open_home)
        new = self._new_actions()
        groups = (new[:len(new) - len(self._act_admin)], tuple(self._act_admin), (self._act_save_session, self._act_start))
        self._new_rows = []
        for i, group in enumerate(group for group in groups if group):
            if i:
                menu.addSeparator()
            for act in group:
                row = _MenuRow(act, menu)
                holder = _RowAction(act, row, menu)
                menu.addAction(holder)
                self._new_rows.append(holder)
        self._new_menu = menu
        self._follow_parts()

    def take_over(self):
        """Sessions, quick commands and settings of the two other programs, at any time."""
        from .. import old_tools
        from . import settings as settings_mod
        tools = old_tools.found()
        if not tools:
            QMessageBox.information(self, "Take over", "There are no saved sessions or settings of ADB Central or Shell Central in this account.")
            return
        box = QMessageBox(QMessageBox.Question, "Take over", f"Take over the saved sessions, quick commands and settings of {' and '.join(tools)}?\n\n"
                          "What is here stays as it is, and so does what is there.", QMessageBox.Yes | QMessageBox.Cancel, self)
        box.setDefaultButton(QMessageBox.Yes)
        if old_tools.SHELL in tools:
            from PySide6.QtWidgets import QCheckBox
            box.setCheckBox(QCheckBox("and the passwords saved with them"))
        if box.exec() != QMessageBox.Yes:
            return
        taken = old_tools.take(self.store, settings_mod, tools, box.checkBox() is not None and box.checkBox().isChecked())
        self.refresh_sessions()
        self.notify(str(taken), "warn" if taken.failed else "ok")

    def export_sessions(self):
        from PySide6.QtWidgets import QFileDialog

        from . import carry
        if not self.store.sessions:
            self.notify("There are no saved sessions yet", "warn")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export saved sessions", "nikshbridge-sessions.json", "Sessions (*.json)")
        if not path:
            return
        try:
            count = carry.write(self.store, path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Export saved sessions", f"The file could not be written.\n\n{exc}")
            return
        self.notify(f"{count} session{'s' if count != 1 else ''} exported, without their passwords", "ok")

    def import_sessions(self):
        from PySide6.QtWidgets import QFileDialog

        from . import carry
        path, _ = QFileDialog.getOpenFileName(self, "Import saved sessions", "", "Sessions (*.json);;All files (*)")
        if not path:
            return
        try:
            added, left = carry.read(self.store, path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import saved sessions", f"Nothing was imported.\n\n{exc}")
            return
        self.refresh_sessions()
        for line in left:
            self.log_panel.append(f"[WARN] not imported: {line}")
        self.notify(f"{added} session{'s' if added != 1 else ''} imported" + (f", {len(left)} not: see the log" if left else ""), "warn" if left else "ok")

    def make_shortcuts(self):
        from ..ssh.cli import create_desktop_shortcut
        qtutil.run_job(self._jobs, create_desktop_shortcut, on_done=lambda _done: self.notify("The shortcuts are on the Desktop and in the Start menu", "ok"),
                       on_fail=lambda why: self.notify(f"No shortcuts: {why}", "error"))

    # ---- devices ----
    def device_actions(self):
        """What the ADB part offers beside its sessions (adb/gui/actions.py)."""
        if getattr(self, "_device_actions", None) is None:
            from ..adb.gui.actions import DeviceActions
            self._device_actions = DeviceActions(self)
        return self._device_actions

    def open_device(self, serial):
        """A connected device, by one click: its saved session if it has one, else one that is not saved."""
        for w in self._all_sessions():
            if _is_device(getattr(w, "session", None) or {}, serial):
                self.activate_session_widget(w)
                return w
        saved = next((s for s in self.store.sessions if _is_device(s, serial)), None)
        if saved is not None:
            return self.open_session_named(saved["name"])
        found = {d.serial: d for d in self._devices.all_devices()} if getattr(self, "_devices", None) is not None else {}
        device = found.get(serial)
        if device is not None and not device.ready:
            self.notify(f"{device.name}: {device.hint}", "warn")
            return None
        return self.open_session_config(dict(self._device_session(serial), unsaved=True))

    def _device_session(self, serial) -> dict:
        """A session for the connected device *serial*: by its address where it is there over the network."""
        from ..adb.gui.devices import address_of
        found = next((d for d in self._devices.all_devices() if d.serial == serial), None) if getattr(self, "_devices", None) is not None else None
        host, port = address_of(serial)
        where = {"host": host, "port": port, "serial": ""} if host else {"serial": serial}
        return dict({"name": self.store.unique_name(found.name if found is not None else serial), "type": "adb"}, **where)

    def device_has_new_port(self, host, port) -> Optional[str]:
        """Wireless debugging was switched off and on and answers on another port: the saved device takes it. Its name, or None."""
        mine = [s for s in self.store.sessions if s.get("type") == "adb" and s.get("host") == host and not s.get("server_host")]
        if len(mine) != 1:
            return None                          # (not saved, or several behind one address: nobody can tell which)
        name = mine[0]["name"]
        if int(mine[0].get("port") or 5555) != int(port):
            if not self._change_store("Saving the session", self.store.save_without_secrets, dict(mine[0], port=int(port)), True):
                return None
            self.log_panel.append(f"[OK] {name}: on port {port} since Wireless debugging was switched on again")
            self.refresh_sessions()
        return name

    def _device_is_there(self, page) -> None:
        """An opened device that answers joins the saved ones (Settings › ADB): there when it is unplugged, too."""
        from ..adb.gui import settings as adb_settings
        session = page.session
        if session.get("host"):
            self.device_actions().port_works(session["host"])
        if self.embedded or not session.get("unsaved") or not adb_settings.get("auto_save_targets"):
            return
        serial = session.get("serial") or (_address(session) if session.get("host") else "")
        if not serial or any(_is_device(s, serial) for s in self.store.sessions):
            return
        saved = {k: v for k, v in session.items() if k != "unsaved"}
        saved["name"] = self.store.unique_name(saved.get("name") or serial)
        if self._change_store("Saving the session", self.store.save_without_secrets, saved):
            session["name"] = saved["name"]
            session.pop("unsaved", None)
            self.refresh_sessions()

    def save_device(self, serial, pinned=False) -> None:
        session = self._device_session(serial)
        if pinned:
            session["pinned"] = True
        self._save_session_of(session)

    def save_open_session(self, page) -> None:
        """A session that was opened without being saved joins the saved ones (no password is stored)."""
        session = {k: v for k, v in (getattr(page, "session", None) or {}).items() if k != "unsaved"}
        if self._save_session_of(session):
            page.session["name"] = session["name"]
            page.session.pop("unsaved", None)
            self.refresh_sessions()

    def _save_session_of(self, session) -> bool:
        there = self.store.same_device(session)
        if there is not None:                # one device is one entry
            if session.get("pinned"):
                self.set_session_pinned(there["name"], True)
            self.notify(f"It is saved already, as {there['name']}", "info")
            return False
        session["name"] = self.store.unique_name(session.get("name") or "session")
        if not self._change_store("Saving the session", self.store.save_without_secrets, session):
            return False
        self.refresh_sessions()
        self.notify(f"{session['name']} is saved", "ok")
        return True

    def _open_found(self, kind, what):
        """A click on a row of Connected, Recent or Pinned."""
        if kind == "pinned":
            own = next((w for w in self._all_sessions() if (getattr(w, "session", None) or {}).get("name") == what), None)
            if own is not None:
                self.activate_session_widget(own)
            else:
                self.open_session_named(what)
        elif kind == "device":
            self.open_device(what)
        elif what.get("type") == "adb" and what.get("serial"):
            self.open_device(what["serial"])
        else:
            self.open_session_config(dict(what, unsaved=True))
        self._typing_to_page()

    def _found_rows(self):
        """Connected: adb's devices without an open session. Recent: opened lately, not saved, not open."""
        from . import carry
        sessions = [getattr(w, "session", None) or {} for w in self._all_sessions()]
        busy = {s.get("serial") or (_address(s) if s.get("host") else "") for s in sessions if s.get("type") == "adb"}
        watch = getattr(self, "_devices", None)
        # (one that is saved says it in its saved row)
        found = [d for d in watch.devices() if not ({d.serial, *d.also} & busy)
                 and not any(_is_device(s, w) for s in self.store.sessions for w in (d.serial, *d.also))] if watch is not None else []
        icon = glyphs.kind_icon("adb")
        waiting = [(d["serial"], d["name"], icon, f"{d['serial']} · adb starts…", f"{d['name']} ({d['serial']})\nIt was connected the last time; adb is looking")
                   for d in (watch.last_time() if watch is not None else ())
                   if d["serial"] not in busy and not any(_is_device(s, d["serial"]) for s in self.store.sessions)]
        devices = waiting + [(d.serial, d.name, icon, f"{d.serial} · {d.how}" if d.ready else d.state, f"{d.name} ({d.serial})\n{d.hint or 'Click to open it'}")
                   for d in found]
        shown, known = {k.key for k in kinds.shown()}, {carry._key(s) for s in [*self.store.sessions, *sessions]}
        there = ({d.serial for d in found} | busy) - {"", None}
        recent = [(s, s["name"], glyphs.kind_icon(glyphs.kind_of(s)), self._where(s), f"{s['name']}\nClick to open it again")
                  for s in carry.recent() if s["type"] in shown and carry._key(s) not in known and s.get("serial") not in there]
        return devices, recent

    def first_start(self):
        """The page that asks for the parts, until they are chosen."""
        from .first_start import FirstStart
        page = FirstStart(self.store)

        def chosen(words):
            self._content.removeWidget(page)
            page.deleteLater()
            self._follow_parts()
            self.refresh_sessions()
            self._sync_content()
            if words:
                self.notify(words, "ok")
        page.chosen.connect(chosen)
        self._content.addWidget(page)
        self._content.setCurrentWidget(page)
        return page

    def watch_devices(self, on: bool) -> None:
        """Follow adb's devices while the ADB part is on: the status bar says whether adb is ready."""
        if not hasattr(self, "_adb_chip"):
            return                           # (the window is being built)
        if not on:
            watch, self._devices = getattr(self, "_devices", None), None
            if watch is not None:
                watch.stop()
                watch.deleteLater()
            self._adb_chip.hide()
            self._devices_chip.hide()
            self._device_menu.menuAction().setVisible(False)
            if getattr(self, "_device_actions", None) is not None:
                self._device_actions.stop()
            return
        if getattr(self, "_devices", None) is not None:
            return
        self._device_menu.clear()
        self.device_actions().fill(self._device_menu)
        self._device_menu.menuAction().setVisible(True)
        from ..adb.gui.devices import DeviceWatch
        watch = self._devices = DeviceWatch(self, fetch=False)     # (fetching adb waits for the first ADB session)
        watch.log.connect(self.log_panel.append)
        watch.server.connect(self._show_adb)
        watch.changed.connect(lambda found: self._adb_chip.setToolTip(
            "Devices: " + ", ".join(f"{d.name or d.serial} ({d.how if d.state == 'device' else d.state})" for d in found) if found else "No device"))
        watch.changed.connect(lambda _found: self.refresh_sessions())
        watch.changed.connect(self._show_devices_chip)
        self._adb_chip.show()
        self._devices_chip.show()
        self._show_devices_chip([])
        self._show_adb("starting", "adb starts")
        watch.start()
        if not self.embedded:                # (a host program sees to adb itself)
            qtutil.single_shot(500, self, self._offer_adb)
        from ..adb.gui.devices import sweep_histories
        qtutil.run_job(self._jobs, sweep_histories)

    def _show_adb(self, state, text):
        self._adb_chip.set_state({"ready": "ADB ready", "starting": "ADB starts"}.get(state, "ADB off"),
                                 {"ready": "ok", "starting": "busy"}.get(state, "dim"))
        self._adb_chip.setToolTip(text)

    def _show_devices_chip(self, found) -> None:
        """The devices chip, as ADB Central's: how many devices are ready, which are not and why; a click shows the list."""
        found = list(found or [])
        ready = sum(1 for d in found if d.state == "device")
        if not found:
            text, tone = "No devices", "dim"
        elif ready == len(found):
            text, tone = f"{ready} device{'' if ready == 1 else 's'} online", "ok"
        else:
            text, tone = f"{ready} of {len(found)} online", "warn"
        self._devices_chip.set_state(text, tone)
        waiting = [f"{d.serial}: {d.state}" for d in found if d.state != "device"]
        tip = "Click to show the devices."
        self._devices_chip.setToolTip(("Not ready:\n" + "\n".join(waiting) + "\n\n" + tip) if waiting else tip)

    def _adb_menu(self):
        """The ADB chip's menu: a new ADB session, sharing this PC's devices, the server and its tools (ADB Central's chip
        opened the server's options; NikShBridge's opened a new session only)."""
        from PySide6.QtWidgets import QMenu

        from ..adb.gui import icons
        actions = self.device_actions()
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction(icons.icon("plus", "blue"), "New ADB session…", lambda: self.new_session(prefer_type="adb"))
        menu.addSeparator()
        menu.addAction(icons.icon("broadcast", "purple"), "Share this PC's devices…", actions.share)
        menu.addAction(icons.icon("x", "danger"), "Stop sharing", actions.stop_sharing)
        if os.name == "nt":
            menu.addAction(icons.icon("server", "blue"), "Set up sharing on other PCs…", actions.deploy)
        menu.addSeparator()
        menu.addAction(icons.icon("refresh", "green"), "Restart the adb server", actions.restart_server)
        menu.addAction(icons.icon("download", "blue"), "adb and scrcpy…", actions.show_tools)
        return menu

    def _show_adb_menu(self) -> None:
        menu = self._adb_menu()
        menu.exec(self._adb_chip.mapToGlobal(self._adb_chip.rect().topLeft()) - QPoint(0, menu.sizeHint().height()))

    def _offer_adb(self) -> None:
        """No adb on this PC: it is installed at once where NikShBridge fetches its tools itself, else the user is asked (as
        ADB Central did at its start; before, NikShBridge only said "adb is not installed" until a device's session opened).
        Only while the devices are watched: the install needs the watching, and a window closed before the question was due asked
        it, then was deleted inside its own question (a closed window is deleted later; Qt ended the program there)."""
        if getattr(self, "_devices", None) is None:
            return
        from ..adb import tools, toolsdl
        from ..adb.gui.adb_path import gui_adb_path
        try:
            if tools.adb_available(gui_adb_path()):
                return
        except Exception:
            return
        if toolsdl.auto_fetch_enabled():
            self._install_adb()
            return
        if QMessageBox.question(self, "Install tools", "adb (Android platform-tools) wasn't found.\n\n"
                                "Install adb and scrcpy now?") == QMessageBox.Yes:
            self._install_adb()

    def _install_adb(self) -> None:
        watch = getattr(self, "_devices", None)
        if watch is None:
            return
        from ..adb import toolsdl
        self.notify("Installing adb and scrcpy (only once)…", "info")
        if toolsdl.auto_fetch_enabled():
            watch._fetch = True              # (the server's start fetches them first)
            watch.restart_server()
            return

        # (the review: asked for while NikShBridge fetches nothing by itself, the server's start fetched nothing either -
        #  the user's yes is the go-ahead: fetched here, then the server starts)
        def fetch():
            toolsdl.download_platform_tools()
            try:
                toolsdl.install_missing_scrcpy()
            except Exception:                # noqa: BLE001 - (scrcpy only shows screens: adb is what was asked for)
                pass
        qtutil.run_job(self._jobs, fetch, on_done=lambda _done: watch.restart_server(),
                       on_fail=lambda why: self.notify(f"adb could not be installed: {why}", "error"))

    def _follow_parts(self):
        """Only the kinds whose part is on are offered, here and on the start page."""
        shown = {k.key for k in kinds.shown()}
        for key, act in self._act_kinds.items():
            act.setVisible(key in shown)
        self._act_ssh_server.setVisible("ssh" in shown)
        if self._follows_devices:
            self.watch_devices("adb" in shown)
        elif "adb" not in shown and getattr(self, "_devices", None) is not None:
            self.watch_devices(False)        # (a host's window follows them from the first device on)

    _follows_devices = False         # the program's window does (gui.app); one in a host, or in a test, when it is told to

    # --- menu helpers that act on the current session's terminal ---
    def _current_session_widget(self):
        """The session the user is working in: the current tab's — or, on the
        Split tab, the session whose pane holds the keyboard focus, else the
        first pane's, and on the Pinned tab the one whose cell is in use (so
        the menus' actions act on a session there too)."""
        return self._session_in(self.tabs.currentWidget() if hasattr(self, "tabs") else None)

    @staticmethod
    def _holds_sessions(page) -> bool:
        """Whether *page* is a tab with several sessions in it: Split, Pinned."""
        return getattr(page, "is_split_tab", False) or getattr(page, "is_pinned_tab", False)

    def _session_in(self, page):
        """*page*, or the session worked in there when it holds several."""
        return page.current_session() if self._holds_sessions(page) else page

    def _current_term(self):
        return getattr(self._current_session_widget(), "term", None)

    def _save_current_output(self):
        page = self._current_session_widget()        # the log on screen, where one is
        inner = getattr(page, "inner", None)
        shown = inner.currentWidget() if inner is not None else None
        logs = getattr(shown, "page", None) or shown
        if hasattr(logs, "_save") and (hasattr(logs, "btn_start") or logs is getattr(page, "logs_tab", None)):
            logs._save()
            return
        t = self._current_term()
        if t is not None and hasattr(t, "_save_output"):
            t._save_output()
        else:
            QMessageBox.information(self, "Save output",
                                    "Open a session terminal first.")

    def _term_copy(self):
        t = self._current_term()
        if t is not None:
            t._copy()

    def _term_paste(self):
        t = self._current_term()
        if t is not None:
            t._paste()

    def _term_clear(self):
        t = self._current_term()
        if t is not None:
            t.clear()

    def _term_to_bottom(self):
        t = self._current_term()
        if t is not None and hasattr(t, "_to_bottom_update"):
            t._to_bottom_update()

    def setup_ssh_server(self):
        """Offer to install OpenSSH Server either on THIS machine (offline,
        self-elevating) or on a REMOTE machine over WinRM (offline upload)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Set up SSH server")
        box.setText("Install Microsoft's OpenSSH Server so "
                    "the machine accepts SSH — e.g. an RDP machine whose COM ports "
                    "you want to reach.\n\nWhere should it be installed?")
        this_btn = box.addButton("This PC", QMessageBox.AcceptRole)
        remote_btn = box.addButton("A remote machine (WinRM)…", QMessageBox.ActionRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(this_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is remote_btn:
            self._setup_ssh_server_remote()
            return
        if clicked is not this_btn:
            return
        self._setup_ssh_server_local()

    def _setup_ssh_server_remote(self):
        """Install OpenSSH on another machine over WinRM (offline upload)."""
        dlg = _RemoteInstallDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        vals = dlg.values()
        if not vals["host"] or not vals["user"]:
            QMessageBox.warning(self, "Missing details",
                                "Enter at least the remote Host and a local-admin User.")
            return
        self._install_ssh_on(vals)

    def setup_ssh_on(self, host, user="", domain="", page=None):
        """Set up an SSH server on the PC *host*, which refused a connection of
        the session *page*: from here over WinRM, or what to do on the PC."""
        from ..ssh.gui import ssh_setup
        again = getattr(page, "_manual_reconnect", None)
        dlg = ssh_setup.SetupSshDialog(host, self, user=user, domain=domain,
                                       can_reconnect=again is not None)
        try:
            chosen = dlg.exec()
            if chosen == dlg.INSTALL:
                self._install_ssh_on(dlg.values(), page)
            elif chosen == dlg.RECONNECT and page in self._all_sessions():
                again()
        finally:
            dlg.deleteLater()

    def _install_ssh_on(self, vals, page=None):
        """Install over WinRM in the background; the session *page* connects
        again once it is done."""
        self.log_panel.append(f"[..] Installing OpenSSH on {vals['host']} over WinRM "
                              f"(this can take a few minutes)…")
        self.statusBar().showMessage(f"Installing OpenSSH on {vals['host']} over WinRM…")
        thread = _RemoteInstallThread(vals)
        thread.progress.connect(lambda m: self.log_panel.append(f"    {m}"))
        thread.done.connect(
            lambda ok, msg: self._on_remote_install_done(ok, msg, vals["host"], page))
        # every install is held until it ends: a second one used to replace the
        # only reference to a first still running, and Qt aborts the process
        # when a running QThread is destroyed
        if not hasattr(self, "_remote_installs"):
            self._remote_installs = set()
        self._remote_installs.add(thread)
        thread.finished.connect(lambda t=thread: self._remote_installs.discard(t))
        self._remote_install = thread
        thread.start()

    def _on_remote_install_done(self, ok, msg, host, page=None):
        if ok:
            self.log_panel.append(f"[OK] OpenSSH installed on {host} (sshd: {msg}).")
            self.statusBar().showMessage(f"OpenSSH installed on {host}", 8000)
            QMessageBox.information(
                self, "Remote SSH server ready",
                f"✓ OpenSSH Server is installed and running on {host}.\n\n"
                + ("You can now create an SSH (or serial-via-RDP) session to it."
                   if page is None else "The session connects to it now."
                   if hasattr(page, "_manual_reconnect") else "Open the session again."))
            if hasattr(page, "_manual_reconnect") and page in self._all_sessions():
                page._manual_reconnect()               # (not closed meanwhile)
        else:
            self.log_panel.append(f"[ERROR] Remote OpenSSH install on {host} failed: {msg}")
            QMessageBox.warning(
                self, "Remote install failed",
                f"Couldn't install OpenSSH on {host} over WinRM:\n\n{msg}\n\n"
                f"Check that WinRM (port 5985) is enabled on it and the account is a "
                f"local admin. If WinRM isn't available, run NikShBridge (or "
                f"'nikshbridge ssh setup-server') directly on that machine instead.")

    _SSHD_POLL_MS = 2000        # how often the setup's result file is looked for
    _SSHD_POLLS = 90            # … and for how long (~3 min)

    def _setup_ssh_server_local(self):
        """Install + start OpenSSH Server on THIS machine, offline, from the
        bundled package. Self-elevates to Administrator."""
        if os.name != "nt":
            QMessageBox.information(self, "SSH server setup",
                                    "This sets up OpenSSH Server and is Windows-only.")
            return
        from ..ssh import cli
        policy = cli.scripts_blocked_by_policy()
        if policy:
            QMessageBox.warning(self, "SSH server setup",
                                cli.POLICY_BLOCKS_SETUP.format(policy=policy))
            return
        import time
        if self._sshd_pending():
            # a second launch used to start a second poll next to the first: the
            # old one re-showed "SSH server ready" every few seconds for minutes
            waited = int(time.time() - self._sshd_launch_t)
            if QMessageBox.question(
                    self, "Set up SSH server on this PC",
                    f"The setup started {waited} s ago is still running: NikShBridge "
                    f"is waiting for its result.\n\nStart it again? Only if you "
                    f"closed or declined the Administrator prompt.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        else:
            r = QMessageBox.question(
                self, "Set up SSH server on this PC",
                "This installs and starts OpenSSH Server on THIS Windows machine "
                "and opens the firewall on port 22. NikShBridge fetches it once from "
                "Microsoft's release page and checks it.\n\n"
                "Use this on the RDP machine so NikShBridge can reach its COM ports.\n\n"
                "Windows will prompt for Administrator. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if r != QMessageBox.Yes:
                return
        from ..ssh import openssh
        if openssh.missing():
            self.statusBar().showMessage("Fetching OpenSSH…")
            qtutil.run_job(self._jobs, openssh.fetch, on_done=lambda _folder: self._launch_sshd_setup(),
                           on_fail=lambda why: QMessageBox.warning(self, "SSH server setup", str(why)))
        else:
            self._launch_sshd_setup()

    def _launch_sshd_setup(self):
        try:
            from ..ssh.cli import launch_setup_server, sshd_result_file
            if launch_setup_server():
                self.log_panel.append("[..] OpenSSH Server setup launched — "
                                      "approve the Administrator prompt.")
                self.statusBar().showMessage("Setting up OpenSSH Server… "
                                             "(approve the Administrator prompt)")
                self._watch_sshd_setup(sshd_result_file())
            else:
                QMessageBox.warning(self, "SSH server setup",
                                    "Couldn't launch the setup. Run "
                                    "'nikshbridge ssh setup-server' from a terminal instead.")
        except Exception as exc:
            QMessageBox.warning(self, "SSH server setup", f"Setup failed: {exc}")

    def _sshd_pending(self) -> bool:
        timer = getattr(self, "_sshd_timer", None)
        return timer is not None and timer.isActive()

    def _watch_sshd_setup(self, result_path):
        """Poll the result file the elevated script writes when it finishes. One
        poll at a time: the window owns a single timer for it."""
        import time
        self._stop_sshd_poll()
        self._sshd_result_path = result_path
        self._sshd_launch_t = time.time()
        self._sshd_polls = 0
        self._sshd_timer = QTimer(self)
        self._sshd_timer.timeout.connect(self._poll_sshd_result)
        self._sshd_timer.start(self._SSHD_POLL_MS)

    def _stop_sshd_poll(self):
        timer, self._sshd_timer = getattr(self, "_sshd_timer", None), None
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _poll_sshd_result(self):
        """Watch for the result file the (elevated) setup writes, then report
        the outcome in the GUI. Times out after ~3 minutes."""
        import os as _os
        self._sshd_polls += 1
        if self._sshd_polls > self._SSHD_POLLS:
            self._stop_sshd_poll()
            self.statusBar().showMessage("SSH server setup: no result yet — "
                                         "check the setup window.", 8000)
            return
        from ..ssh.cli import setup_launch_error
        why = setup_launch_error()
        if why:                          # it never began: no result will come
            self._stop_sshd_poll()
            self.log_panel.append(f"[ERROR] The SSH server setup did not start: {why}")
            QMessageBox.warning(self, "SSH server setup",
                                f"The setup did not start:\n\n{why}")
            return
        path = getattr(self, "_sshd_result_path", "")
        try:
            if not path or not _os.path.exists(path):
                return
            if _os.path.getmtime(path) < self._sshd_launch_t - 2:
                return                                 # stale result from before
            # utf-8-sig: Windows PowerShell 5.1 wrote it with a BOM, which made
            # the first key "﻿status" — success was reported as a failure
            with open(path, "r", encoding="utf-8-sig") as fh:
                info = dict(l.strip().split("=", 1) for l in fh
                            if "=" in l)
            if not info.get("status"):
                return                                 # still being written
        except Exception:
            return
        self._stop_sshd_poll()           # before the modal box: no second report
        ok = info.get("status") == "OK"
        port = info.get("port", "22")
        warning = info.get("warning", "")
        if warning:
            self.log_panel.append(f"[WARN] OpenSSH setup: {warning}")
        if ok:
            self.log_panel.append(f"[OK] OpenSSH Server is running and listening "
                                  f"on port {port}.")
            self.statusBar().showMessage(f"SSH server ready — listening on port {port}",
                                         8000)
            QMessageBox.information(
                self, "SSH server ready",
                f"✓ OpenSSH Server is installed, running, and listening on port "
                f"{port} on this machine.\n\nNikShBridge (and other machines) can now "
                f"SSH in — including to reach its COM ports."
                + (f"\n\nPlease check: {warning}" if warning else ""))
        else:
            sshd = info.get("sshd", "?")
            step, error = info.get("step", ""), info.get("error", "")
            reason = ": ".join(x for x in (step, error) if x) \
                or f"port {port} is not listening"
            self.log_panel.append(f"[ERROR] OpenSSH setup failed (sshd={sshd}, "
                                  f"port={port}). {reason}")
            QMessageBox.warning(
                self, "SSH server setup failed",
                (f"The setup failed at: {step}\n\n{error}" if error else
                 f"Port {port} is not listening.")
                + f"\n\nsshd service: {sshd}, port {port}."
                + (f"\n{warning}" if warning else "")
                + "\n\nTo install it again from scratch, run in a terminal:  "
                  "nikshbridge ssh setup-server -Force")

    # ---- View › Layout: Standard / Compact ----
    def compact_layout(self) -> bool:
        return self._compact_ribbon

    def set_compact_layout(self, compact: bool, save: bool = True) -> None:
        """Compact: the page bars 40 px with icons only, slimmer rows, the
        pages' buttons as icons. Remembered (unless it is already so, the host
        chose the layout of this run, or *save* is False: the setting was
        written already, or is for this run)."""
        from . import settings as _s
        compact = bool(compact)
        changed = compact != self._compact_ribbon
        self._compact_ribbon = compact
        self._apply_layout()
        if changed and save and not self.layout_locked:
            _s.save({"compact_ribbon": compact})

    def _toggle_ribbon_density(self):
        self.set_compact_layout(not self._compact_ribbon)

    def _apply_layout(self):
        compact = self._compact_ribbon
        self._standard_act.setChecked(not compact)
        self._density_act.setChecked(compact)
        self._tab_row.set_compact(compact)
        self._sessions_panel.set_compact(compact)
        self._sync_sidebar()
        for widget in (self.menuBar(), self.statusBar()):
            if widget is None:
                continue
            widget.setProperty("compact", "true" if compact else "false")
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.statusBar().setFixedHeight(theme.room(22 if compact else 24))
        for chip in self._chips():
            chip.setFixedHeight(theme.room(16 if compact else 18))
        for page in self._all_pages():
            setter = getattr(page, "set_compact", None)
            if callable(setter):
                setter(compact)

    def _all_pages(self):
        """Every tab's page widget (sessions, the Start tab, the Split tab)."""
        pages = [self.tabs.widget(i) for i in range(self.tabs.count())]
        return [w for w in pages if w is not None]

    # ---- F11: the work area ----
    def toggle_work_area(self, on=None) -> None:
        """F11 / the ⛶ button: only the tabs and the page (the menus, the
        Sessions panel, the status bar and the log go), or what showed before."""
        saved = self._work_area_saved
        if on is None:
            on = saved is None
        on = bool(on)
        if on and saved is None:
            self._work_area_saved = {
                "menu": not self.menuBar().isHidden(),
                "status": not self.statusBar().isHidden(),
                "log": not self._log_dock.isHidden(),
                "sessions": not self._sessions_panel.isHidden(),
            }
            self._sidebar_dock.hide()
            for widget in (self.menuBar(), self.statusBar(), self._log_dock):
                widget.hide()
        elif not on and saved is not None:
            self._work_area_saved = None
            self.menuBar().setVisible(saved["menu"])
            self.statusBar().setVisible(saved["status"])
            self._log_dock.setVisible(saved["log"])
            self._sidebar_dock.setVisible(not self._sidebar_by_host)
            self._sessions_panel.setVisible(saved["sessions"])
            self._sync_sidebar()
        for control in (self._work_act, self._tab_row.work_button):
            if control.isChecked() != on:
                control.blockSignals(True)
                control.setChecked(on)
                control.blockSignals(False)

    def in_work_area(self) -> bool:
        return self._work_area_saved is not None

    def _theme_icon(self):
        return theme.emoji_icon("☀" if theme.is_light(theme.current_name()) else "🌙")

    def _toggle_theme(self):
        """Ribbon one-click theme switch — persists + applies everywhere instantly."""
        from . import settings as _s
        new = theme.counterpart(theme.current_name())
        _s.save({"theme": new})
        self.apply_theme(new)
        self.log_panel.append(f"[OK] theme switched to {new}")

    def apply_theme(self, name):
        """Apply a theme everywhere IMMEDIATELY: stylesheet, log colours, the
        window/taskbar icon. (The glyph icons take the new colours by
        themselves, as they repaint.)"""
        self._apply_stylesheet(name)
        try:
            self.log_panel.set_theme(name)
        except Exception:
            pass
        self._apply_app_icon(name)
        self._sync_theme_menu()
        self._refresh_tab_icons()
        self._refresh_home()
        from . import title_bars
        title_bars.theme_changed(name)       # (the title bars of the windows open now; in our own process only)
        self.theme_changed.emit(name)

    _icon_mode = None                    # "light" / "dark": the taskbar's mode the icon was set for (hosted: none)
    TASKBAR_LOOK_MS = 3000               # how often the taskbar's mode is looked at (a registry read)

    def _apply_app_icon(self, name=None):
        """Set the window + taskbar icon by Windows' taskbar mode: the light tile on a light taskbar, the dark one
        on a dark taskbar (not by NikShBridge's own theme). It follows a change while NikShBridge runs. Hosted,
        those icons are the host's."""
        if not self.embedded:
            self._follow_taskbar(force=True)
            timer = getattr(self, "_taskbar_timer", None)
            if timer is None:
                timer = self._taskbar_timer = QTimer(self)
                timer.setInterval(self.TASKBAR_LOOK_MS)
                timer.timeout.connect(self._follow_taskbar)
                timer.start()
        if hasattr(self, "_theme_act"):
            self._theme_act.setIcon(self._theme_icon())

    def _follow_taskbar(self, force=False) -> None:
        mode = "light" if theme.taskbar_is_light() else "dark"
        if self.embedded or (mode == self._icon_mode and not force):
            return
        ic = theme.app_icon(mode)
        if ic is not None and not ic.isNull():
            self.setWindowIcon(ic)
            QApplication.instance().setWindowIcon(ic)
        self._icon_mode = mode

    def check_updates(self):
        """Manually check PyPI for a newer version (Help menu). Runs the
        network call off the UI thread and reports the version outcome. It does
        NOT probe or offer OpenSSH installs on your machines — that's on-demand
        only, via the "Set up SSH server" button."""
        if self.embedded:
            return                       # (inside a host the host updates its tools)
        from . import updater
        updater.check_now(self)

    def _show_inner(self, name):
        """Switch the CURRENT session to its Terminal/Files/Logs page: in
        its tab, or the Split tab's pane while the page is there ("SFTP", the
        page's old name, still finds it)."""
        from . import split_view
        from .page_bar import LOG_PAGES, page_name
        name = page_name(name)
        w = self._current_session_widget()
        if w is not None and hasattr(w, "inner"):
            names = [w.inner.tabText(i) for i in range(w.inner.count())]
            if name not in names and LOG_PAGES.get(name) in names:
                name = LOG_PAGES[name]            # (a device's "Logcat" for "Logs", and the other way)
            for i in range(w.inner.count()):
                if w.inner.tabText(i) == name:
                    holder = split_view.lent_to(w, name)
                    if holder is not None:
                        holder.reveal(w, name)
                        return
                    w.inner.setCurrentIndex(i)
                    if self.tabs.indexOf(w) >= 0:    # (from the Split tab: to its tab)
                        self.tabs.setCurrentWidget(w)
                    return
        self.notify(f"{name}: open an SSH session first — its tab has the {name} page.",
                    "info")

    # ---- the Sessions panel beside the page, with the handle that hides and shows it ----
    def _build_sidebar(self):
        from . import settings as _s
        from .sessions_panel import SessionsHandle, SessionsPanel
        panel = SessionsPanel()
        self._sessions_panel = panel
        self.session_list = panel.session_list
        # a double-click and Enter both activate a row: one signal, one open (with
        # itemDoubleClicked too, a double-click opened it, rebuilt the list, then
        # came again with the deleted row)
        self.session_list.itemActivated.connect(self._on_session_activated)
        self.session_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.session_list.customContextMenuRequested.connect(self._session_menu)
        panel.open_page.connect(self._on_open_row)
        panel.open_found.connect(self._open_found)
        panel.escape.connect(self._keyboard_to_page)
        from . import localshell
        admin = bool(self._act_admin)        # (with these rights already, every shell here has them)
        panel.shells = [(label, admin) for label in localshell.available_shells()]
        panel.shell_enabled = self.shell_enabled
        # (later: opening one rebuilds the list, and the click still runs in it)
        panel.open_shell.connect(lambda label, as_admin: qtutil.single_shot(0, self, lambda: self._open_shell_asked(label, as_admin)))
        # (later: the list is rebuilt, and the click still runs in it)
        panel.pin_clicked.connect(lambda name, on: qtutil.single_shot(
            0, self, lambda: self.set_session_pinned(name, on)))
        panel.save_first.connect(lambda: self.new_session(connect=False))
        panel.folder_toggled.connect(self._folder_toggled)
        panel.moved_to_folder.connect(lambda names, folder: self.move_to_folder(names, folder))
        handle = self._sessions_handle = SessionsHandle(
            "Ctrl+Shift+B" if self.embedded else "Ctrl+B")
        handle.clicked.connect(lambda: self.toggle_sidebar())
        drawer = QWidget()
        row = QHBoxLayout(drawer)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(panel)
        row.addWidget(handle)
        # a dock on the left: from under the menu bar to the status bar
        dock = QDockWidget("Sessions", self)
        dock.setObjectName("sidebarDock")
        dock.setAllowedAreas(Qt.LeftDockWidgetArea)
        dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        dock.setTitleBarWidget(QWidget())
        dock.toggleViewAction().setVisible(False)   # View › Sessions is its entry
        dock.setWidget(drawer)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self._sidebar_dock = dock
        self._sidebar_by_host = False    # the embedding application hid it
        panel.setVisible(bool(_s.get("sessions_shown")))
        self._sync_sidebar()

    def toggle_sidebar(self, show=None) -> None:
        """Open, close or (``None``) flip the Sessions panel. It stays so, also
        the next time NikShBridge starts."""
        if self._sidebar_by_host:
            self._sync_sidebar()
            return
        pop = getattr(self, "_sessions_pop", None)
        if show is None:
            show = not (self.sidebar_shown() or (pop is not None and pop.isVisible()))
        show = bool(show)
        if show and not self.embedded and self._narrow():
            self._sessions_over_page()   # (too narrow for both side by side: over the page; nothing is remembered)
            return
        if not show and pop is not None and pop.isVisible():
            pop.hide()
            return
        panel = self._sessions_panel
        changed = show == panel.isHidden()
        self.show_sessions(show)
        if changed:
            from . import settings as _s
            _s.save({"sessions_shown": show})

    def _narrow(self) -> bool:
        """Too narrow for the Sessions panel and the page side by side: the window is narrower than the handle, the
        panel's least width and the page's least width together (as decided: their least widths, no fixed number; the
        page's preferred width folded the panel at 1024 px in the built program)."""
        handle = getattr(self, "_sessions_handle", None)
        page = self.centralWidget()
        least_page = page.minimumSizeHint().width() if page is not None else 0
        need = (handle.width() if handle is not None else 0) + self._sessions_panel.minimumWidth() + max(least_page, 1)
        return self.width() < need

    def _sessions_over_page(self) -> None:
        """M3: the panel over the page, in a popup beside the handle (a window of its own: above a running screen,
        with Windows' shadow); picking a session, a click elsewhere or Esc folds it. The page does not move."""
        from PySide6.QtCore import QPoint
        pop = getattr(self, "_sessions_pop", None)
        if pop is None:
            pop = self._sessions_pop = _SessionsPopup(self)
            pop.folded.connect(self._sessions_folded)
        panel, handle, dock = self._sessions_panel, self._sessions_handle, self._sidebar_dock
        pop.take(panel)
        panel.show()
        top_left = handle.mapToGlobal(QPoint(handle.width(), 0))
        width = max(panel.minimumWidth(), panel.sizeHint().width())
        pop.setGeometry(top_left.x(), dock.mapToGlobal(QPoint(0, 0)).y(), width, dock.height())
        pop.show()
        pop.raise_()
        self.session_list.setFocus()

    def _sessions_folded(self) -> None:
        """The popup closed: the panel goes back beside the handle, folded; the keyboard back to the page."""
        panel = self._sessions_panel
        drawer = self._sessions_handle.parentWidget()
        panel.hide()
        drawer.layout().insertWidget(0, panel)
        self._sync_sidebar()
        self._keyboard_to_page()

    def _fold_sessions_pop(self) -> None:
        pop = getattr(self, "_sessions_pop", None)
        if pop is not None and pop.isVisible():
            pop.hide()

    def show_sessions(self, show) -> None:
        """Show or hide the panel without remembering it (a setting a host
        changed, perhaps for this run only)."""
        show, panel = bool(show), self._sessions_panel
        changed = show == panel.isHidden()
        if not show and panel.isAncestorOf(QApplication.focusWidget() or self):
            self._keyboard_to_page()
        panel.setVisible(show)
        self._sync_sidebar()
        if changed:
            self.sessions_panel_shown.emit(show)

    def _sessions_by_key(self, show=None) -> None:
        """Open or close the panel for someone at the keyboard (a shortcut, the
        menu): opened, its list takes the keyboard."""
        if self.in_work_area() and not self._sidebar_by_host:
            # for this look only: the work area ends with what was there before
            show = self._sidebar_dock.isHidden()
            self._sessions_panel.show()
            self._sidebar_dock.setVisible(show)
            self._sync_sidebar()
        else:
            self.toggle_sidebar(show)
        if self.sidebar_shown() and not self._sidebar_dock.isHidden():
            self._sessions_panel.session_list.setFocus()

    def sidebar_shown(self) -> bool:
        """Whether the Sessions panel is open (hidden by the host, it is not)."""
        return not self._sidebar_by_host and not self._sessions_panel.isHidden()

    def _keyboard_to_page(self) -> None:
        """The keyboard to the open tab: its terminal, or the page that shows (what had it there keeps it)."""
        page = self._content.currentWidget()
        if page is self.tabs:
            page = self.tabs.currentWidget()
        if page is None:
            return
        if page is self._grid and page is not None:
            page.focus_session(page.current_session())
            return
        strip, term = getattr(page, "inner", None), getattr(page, "term", None)
        shown = strip.currentWidget() if strip is not None else None
        if term is not None and (shown is None or shown is term or shown.isAncestorOf(term)):
            term.setFocus()
            return
        shown, has = shown or page, self.focusWidget()
        if has is None or not shown.isAncestorOf(has):
            shown.setFocus()

    def _typing_to_page(self) -> None:
        """After a session was opened from the list, by its name, or by a click on its tab: typing goes to it. (Once the click is over.)"""
        qtutil.single_shot(0, self, lambda: None if QApplication.activeModalWidget() is not None else self._keyboard_to_page())

    def _sync_sidebar(self):
        """The handle's arrow and words, and View › Sessions' check mark."""
        handle = getattr(self, "_sessions_handle", None)
        if handle is None:
            return
        shown = self.sidebar_shown()
        handle.set_open(shown)
        # the dock is exactly as wide as what is in it (it would keep its width)
        panel = self._sessions_panel
        self._sidebar_dock.setFixedWidth(
            handle.width() + (0 if panel.isHidden() else panel.minimumWidth()))
        action = getattr(self, "_sidebar_act", None)
        if action is not None:
            if action.isChecked() != shown:
                action.setChecked(shown)
            # hidden by the host: neither the menu nor its keys bring it back
            action.setEnabled(not self._sidebar_by_host)
        self._refresh_home()             # (it lists the keys that work)

    def _on_session_activated(self, item):
        from .sessions_panel import ROLE_KIND, ROLE_PINNED
        qtutil.single_shot(0, self, self._fold_sessions_pop)      # (over the page: picking a session folds it)
        try:
            kind = item.data(ROLE_KIND) if item is not None else None
        except RuntimeError:             # the row is gone: the list was rebuilt
            return
        if kind == "saved":
            self.session_list.setCurrentItem(item)
            key = ("saved", item.data(Qt.UserRole))       # (read now: the list may be built anew by the opening)
            if self._asked_again(key):
                self._keyboard_to_page()     # (Enter held down or pressed again: the one that opens)
                return
            if item.data(ROLE_PINNED):       # (a click on it opened it already)
                self._open_found("pinned", item.data(Qt.UserRole))
            else:
                self.open_selected()
                self._keyboard_to_page()     # (typing goes to the session, not the list)
            self._last_ask = (key, time.monotonic())     # (its 2 s count from now: opening takes a while)
        elif kind == "open":
            from .sessions_panel import ROLE_PAGE
            self._on_open_row(item.data(ROLE_PAGE))
        elif kind == "shell":                # Enter (a double-click's first click opened it)
            from .sessions_panel import ROLE_SHELL
            self._sessions_panel.shell_asked(item.data(ROLE_SHELL), False)
        # (a click opens a row of Connected or Recent: SessionsPanel._on_clicked)

    def _asked_again(self, key) -> bool:
        """The same row asked for again within 2 s (Enter held down or pressed
        again, a double-click): it opens once. Each ask moves the 2 s on."""
        from .sessions_panel import SessionsPanel
        now = time.monotonic()
        last, self._last_ask = getattr(self, "_last_ask", None), (key, now)
        return last is not None and last[0] == key and now - last[1] < SessionsPanel.TWIN_S

    def _on_open_row(self, page):
        """An open session's row: its tab to the front (or the Split tab, while
        the page it shows is there)."""
        if page is None:
            return
        self.activate_session_widget(page)

    # ---- the tab row and the pages under it ----
    def _build_center(self):
        from .session_tabs import SessionTabs, TabRow
        from PySide6.QtWidgets import QStackedWidget
        self.tabs = SessionTabs()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self._front_tab = None           # the tab _on_tab_changed heard of last
        self._hosting = None             # a page being added: announced once registered
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.countChanged.connect(lambda _n: (self._sync_content(), self._sync_tab_inset()))
        self.tabs.countChanged.connect(lambda _n: self._sync_view_marks())
        bar = self.tabs.tabBar()
        bar.setContextMenuPolicy(Qt.CustomContextMenu)
        bar.customContextMenuRequested.connect(self._tab_menu)
        bar.tabBarClicked.connect(lambda index: self._typing_to_page() if index >= 0 else None)

        central = QWidget()
        central.setObjectName("centralHost")
        self._central = central
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._tab_row = TabRow(bar)
        self._tab_row.work_button.clicked.connect(lambda checked: self.toggle_work_area(checked))
        self._new_button = self._tab_row.new_button
        self._new_button.setMenu(self._new_menu)
        self._tab_row.set_own_look(not self._inherit_style)
        self._ribbon = self._tab_row.tools     # the tab row's tools (WindowOptions.ribbon)
        self.quick = self._tab_row.quick
        self.quick.textChanged.connect(self._filter_sessions)
        self.quick.returnPressed.connect(self._quick_enter)
        column.addWidget(self._tab_row)
        # the pages: the open tab's (the Split tab is a tab too), or the start
        # page while no session is open
        self._content = QStackedWidget()
        self._content.setObjectName("contentStack")
        self._content.addWidget(self.tabs)
        column.addWidget(self._content, 1)
        self.setCentralWidget(central)

    def _sync_tab_inset(self):
        """The tabs begin where the open session's page does, right of its strip (Pages, Actions); New session stands over that. A tab
        without a strip leaves them where they are."""
        row, page = getattr(self, "_tab_row", None), self.tabs.currentWidget()
        bar = getattr(page, "page_bar", None)
        if row is None:
            return
        if page is None:
            row.set_inset(0)
        elif bar is not None and not bar.isHidden():
            row.set_inset(bar.width())

    def _sync_content(self):
        """Which of the tabs and the start page shows."""
        content = getattr(self, "_content", None)
        if content is None:
            return
        if self.tabs.count() == 0 and self._home is not None:
            want = self._home
            self._refresh_home()         # (safe in a window a host is deleting)
        else:
            want = self.tabs
        if content.currentWidget() is not want:
            content.setCurrentWidget(want)
        self._update_summary()

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if self.embedded:                # (the desktop window's room is its screen)
            self._room_may_have_changed()
        if hasattr(self, "_sessions_panel"):
            self._follow_width()

    def _follow_width(self) -> None:
        """M3: made narrow, the panel beside the page folds to its handle (still wanted: wide again, it comes back);
        the popup over the page folds when the window gets wide."""
        if self.embedded or getattr(self, "_sidebar_by_host", False):
            return                       # (in a host the host owns the room and has its own setting for the panel)
        from . import settings as _s
        narrow, panel = self._narrow(), self._sessions_panel
        pop = getattr(self, "_sessions_pop", None)
        over_page = pop is not None and pop.isVisible()
        if narrow and not over_page and not panel.isHidden():
            self.show_sessions(False)    # (not remembered: the setting still says shown)
        elif not narrow:
            if over_page:
                pop.hide()
            if panel.isHidden() and _s.get("sessions_shown") and not over_page:
                self.show_sessions(True)

    def _host_session_widget(self, w, title, make_current=True, name=None, icon=None,
                             tone="accent"):
        """Add a session's page widget to the tabs (also while a Split tab is
        open: a new session gets a tab of its own; Add to split puts its pages
        beside the others)."""
        before = self.tabs.currentWidget()
        self._wire_page(w, name or title)
        # The new tab is current before session_opened has registered it (the
        # first tab is current as soon as it is added): announced then, it was
        # "no session" for every embedder, and the new one never came.
        self._hosting = w
        try:
            idx = self.tabs.addTab(w, icon or QIcon(), title)
            self.tabs.set_tone(w, tone)
            if make_current:
                self.tabs.setCurrentIndex(idx)
        finally:
            self._hosting = None
        self._sync_pin_buttons()         # (only a session with a tab can be pinned)
        self._refresh_tab_icons()
        self._update_summary()
        self.refresh_sessions()          # its row under Open now
        self.session_opened.emit(w, name or title)
        if self.tabs.currentWidget() is not before:
            self._announce(self.tabs.currentWidget())

    def _wire_page(self, w, name):
        """A new page's strip: its Split and More, the layout in force."""
        bar = getattr(w, "page_bar", None)
        if bar is not None:
            bar.resized.connect(lambda _w: self._sync_tab_inset())
            bar.split_clicked.connect(lambda pos, page=w: self._page_split_menu(page, pos))
            bar.more_clicked.connect(lambda pos, page=w: self._page_more_menu(page, pos))
            # a Pin button on it (and its look: _sync_pin_buttons), if it has one
            pin = getattr(bar, "pin_clicked", None)
            if pin is not None:
                pin.connect(lambda *_args, page=w: self.toggle_pin(page))
        setter = getattr(w, "set_compact", None)
        if callable(setter):
            setter(self._compact_ribbon)

    def _page_split_menu(self, page, pos):
        """Split, in a session's strip: every open session side by side (or back
        to tabs), or one page of this session into the split."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction(glyphs.icon("split", "blue"), "Split / unsplit all open sessions",
                       self.toggle_split)
        menu.addSeparator()
        self._fill_split_pages(menu, page, "Add {} to the split")
        menu.exec(pos)

    def _page_more_menu(self, page, pos):
        """More, in a session's strip: what can be done with this tab."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        self.fill_page_menu(menu, page)
        menu.exec(pos)

    def fill_page_menu(self, menu, page):
        """What More offers for the session (or other tab) *page*, added to
        *menu*: the page bar's, and that of its cell in the Pinned tab."""
        index = self.tabs.indexOf(page)
        term = getattr(page, "term", None)
        if term is not None:
            menu.addAction(glyphs.icon("save", "teal"), "Save terminal output…",
                           term._save_output)
        if hasattr(page, "add_files_tab"):
            act = menu.addAction(glyphs.icon("folder-plus", "blue"), "New Files page",
                                 lambda: page.add_files_tab())
            act.setEnabled(getattr(page, "handler", None) is not None)
        if hasattr(page, "fill_more"):      # what only its kind has
            page.fill_more(menu)
            menu.addSeparator()
        bar = getattr(page, "page_bar", None)
        reconnect = getattr(page, "_manual_reconnect", None)
        if callable(reconnect):
            act = menu.addAction(glyphs.icon("refresh", "green"), "Reconnect", reconnect)
            act.setEnabled(bar is None or bar.reconnect_button.isEnabled())
        if bar is not None and bar.pin_state()[0]:
            menu.addAction(bar.pin_button.icon(), bar.pin_button.text(), bar.pin_clicked.emit)
        name = (getattr(page, "session", None) or {}).get("name")
        if name and self.store.exists(name):
            menu.addAction(glyphs.icon("edit", "purple"), "Edit this session…",
                           lambda: self._edit_named(name))
        if not menu.isEmpty():
            menu.addSeparator()
        self._add_pin_action(menu, page)
        self._add_to_split_menu(menu, page)
        if self._in_grid(page):
            menu.addAction("Same size for all", self._grid.even_out)
            menu.addAction(glyphs.close_icon(), "Close this session",
                           lambda: self._close_session_widget(page, force=False))
        elif index >= 0:
            menu.addAction(glyphs.close_icon(), "Close this tab", lambda: self._close_tab(index))
            menu.addAction("Close other tabs", lambda: self._close_others(index))
        menu.addAction(glyphs.icon("split", "blue"), "Split / unsplit all", self.toggle_split)

    def _add_to_split_menu(self, menu, session):
        """Add to split ▸ with *session*'s pages: the one chosen goes into a
        pane of the Split tab (opened if there is none)."""
        from . import split_view
        if not hasattr(session, "close_session") or not split_view.page_names(session):
            return None
        sub = menu.addMenu(glyphs.icon("split", "blue"), "Add to split")
        sub.setToolTipsVisible(True)
        self._fill_split_pages(sub, session)
        return sub

    def _fill_split_pages(self, menu, session, words="{}"):
        """An entry in *menu* for each of *session*'s pages that puts it into the
        split; *words* is the entry's text around the page's name."""
        from . import split_view
        from .page_bar import page_look
        names = split_view.page_names(session) if hasattr(session, "close_session") else []
        split = self._split_tab()
        for page in names:
            held = split is not None and split.holds(session, page)
            ok = split_view.ready(session, page)
            text = words.format(page) + ("  (in the split)" if held
                                         else "" if ok else "  (connecting…)")
            act = menu.addAction(glyphs.icon(*page_look(page)), text,
                                 lambda p=page: self.add_to_split(session, p))
            act.setEnabled(ok and not held)

    def _edit_named(self, name):
        self.edit_session(name)                  # (an open one is under Open now, not among the saved rows)

    def _on_tab_changed(self, index):
        page = self.tabs.widget(index)
        self._sync_tab_inset()
        self._follow_split_focus(self._holds_sessions(page))
        # the tab in front gets another index when one before it closes
        same, self._front_tab = page is self._front_tab, page
        if self._hosting is None:        # else _host_session_widget announces it
            page = self._session_in(page)
            if not same or page is not getattr(self, "_announced", None):
                self._announce(page)

    def _announce(self, page) -> None:
        """Say which page (session) is now in front: current_page_changed."""
        self._announced = page
        self._sessions_panel.mark_front(page)
        self._show_where()
        self.current_page_changed.emit(page)

    def _show_where(self) -> None:
        """The status bar's words on the session in front: whether it is connected, and to what."""
        label = getattr(self, "_where_label", None)
        if label is None:
            return
        page = self._current_session_widget()
        session = getattr(page, "session", None) or {}
        state = self._states.get(page) if session.get("type") in ("adb", "ssh", "serial") else None
        label.set_state({"ok": "Connected", "busy": "Connecting", "down": "Not connected"}.get(state, ""), session.get("name") or "",
                        self._where(session) if state else "", state or "dim")

    def _announce_if_changed(self) -> None:
        """Announce the page in front if it is not the one announced last: after
        a session closed under the Split tab (its panes rearranged), or the
        keyboard moved to another session's pane there."""
        tabs = getattr(self, "tabs", None)
        if tabs is None or self._hosting is not None:
            return
        page = self._session_in(tabs.currentWidget())
        if page is not getattr(self, "_announced", None):
            self._announce(page)

    def _follow_split_focus(self, on: bool) -> None:
        """While the Split or the Pinned tab is in front, the keyboard moving to
        another session there changes the current session: listen for it then only."""
        app = QApplication.instance()
        if app is None or on == getattr(self, "_split_focus_hooked", False):
            return
        self._split_focus_hooked = on
        if on:
            app.focusChanged.connect(self._on_focus_changed)
        else:
            try:
                app.focusChanged.disconnect(self._on_focus_changed)
            except (RuntimeError, TypeError):
                pass

    def _on_focus_changed(self, _old, _new) -> None:
        try:
            if self._holds_sessions(self.tabs.currentWidget()):
                self._announce_if_changed()
        except RuntimeError:             # (the window is going)
            pass

    def activate_session_widget(self, w):
        """Bring a session to the front and give it the keyboard: its tab, the
        Split tab while the page it shows is in a pane there, or its cell in the
        Pinned tab."""
        from . import split_view
        shown = split_view.where_shown(w)
        if shown is not None:
            split, name = shown
            split.reveal(w, name)
            return
        if self._in_grid(w):
            self._grid.reveal(w)
            return
        index = self.tabs.indexOf(w)
        if index >= 0:
            self.tabs.setCurrentIndex(index)
        term = getattr(w, "term", None)
        if term is not None:
            term.setFocus()

    def open_home(self):
        """The start page: what shows while no session is open; with sessions
        open, a Start tab of its own (focused if there is one already)."""
        if self.tabs.count() == 0:
            self._sync_content()
            return
        from .start_page import StartPage
        tab = self._start_tab
        if tab is None or self.tabs.indexOf(tab) < 0:
            tab = self._start_tab = StartPage(self)
            self._hosting = tab
            try:
                self.tabs.insertTab(0, tab, glyphs.kind_icon("start"), "Start")
                self.tabs.set_tone(tab, "accent")
            finally:
                self._hosting = None
        tab.refresh()
        self.tabs.setCurrentWidget(tab)

    def _refresh_home(self):
        for page in (getattr(self, "_home", None), getattr(self, "_start_tab", None)):
            if page is not None:
                try:
                    page.refresh()
                except RuntimeError:     # a closed Start tab or the window, already deleted
                    pass

    # ---- the tabs' icons: the session's kind and its state ----
    def _page_kind(self, w):
        kind = getattr(w, "session_kind", None)
        if kind == "serial":
            return "serial-ssh" if getattr(w, "via_ssh", False) else "serial"
        return kind if kind in glyphs.KINDS else None

    def _page_icon(self, w, ring="ribbon"):
        if getattr(w, "is_split_tab", False):
            return glyphs.icon("split", "blue")
        if getattr(w, "is_pinned_tab", False):
            return glyphs.icon("pin", "blue")
        kind = self._page_kind(w)
        if kind is None:
            return glyphs.kind_icon("start")
        emoji = (getattr(w, "session", None) or {}).get("icon")
        return glyphs.kind_icon(kind, self._states.get(w, "ok"), emoji=emoji, ring=ring)

    def _set_state(self, w, state):
        """A session's dot: "busy" (connecting), "ok", "down"."""
        if w is None:
            return
        self._states[w] = state
        self._show_where()
        self._refresh_tab_icons()
        self.refresh_sessions()

    def _refresh_tab_icons(self):
        tabs = getattr(self, "tabs", None)
        if tabs is None:
            return
        for i in range(tabs.count()):
            w = tabs.widget(i)
            tabs.setTabIcon(i, self._page_icon(w))
            bar = getattr(w, "page_bar", None)
            if bar is not None:
                # the tab's title ("name (2)" for a session opened twice)
                name = (tabs.tabText(i).strip()
                        or (getattr(w, "session", None) or {}).get("name") or "")
                bar.set_session(name)
        for split in self._split_tabs():
            split.refresh()              # its panes' icons: the sessions' state dots
        if self._grid is not None:
            self._grid.refresh()         # and its cells' names and dots

    def _tab_menu(self, pos, idx=None):
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QCursor
        bar = self.tabs.tabBar()
        if idx is None and pos is not None:
            idx = bar.tabAt(pos)
        if idx is None or idx < 0:
            idx = self.tabs.currentIndex()
        if idx < 0:
            return
        self.tabs.setCurrentIndex(idx)
        ic = theme.emoji_icon
        m = QMenu(self)
        header = m.addAction(self.tabs.tabText(idx).strip() or "This tab")
        header.setEnabled(False)
        m.addSeparator()
        page = self.tabs.widget(idx)
        if getattr(page, "is_split_tab", False):
            m.addAction(ic("✖"), "Close the split (pages back to their tabs)",
                        lambda: self._close_tab(idx))
        elif getattr(page, "is_pinned_tab", False):
            m.addAction(glyphs.icon("pin", "amber"), "Unpin all (sessions back to their tabs)",
                        lambda: self._close_tab(idx))
            m.addAction(glyphs.icon("split", "blue"), "Same size for all", page.even_out)
        else:
            self._add_pin_action(m, page)
            m.addAction(ic("✖"), "Close this tab", lambda: self._close_tab(idx))
        m.addAction(ic("⬅"), "Close tabs to the left", lambda: self._close_side(idx, "left"))
        m.addAction(ic("➡"), "Close tabs to the right", lambda: self._close_side(idx, "right"))
        m.addAction(ic("🗂"), "Close other tabs", lambda: self._close_others(idx))
        m.addSeparator()
        self._add_to_split_menu(m, page)
        m.addAction(ic("🔲"), "Split / unsplit all", self.toggle_split)
        m.addAction(ic("🗑"), "Close ALL tabs", self._close_all_tabs)
        gp = bar.mapToGlobal(pos) if pos is not None else QCursor.pos()
        m.exec(gp)

    # Closing several tabs goes by page, not by index: closing a session can
    # close the Split tab too (its last pane but one went), which moves the
    # indexes of the tabs after it.
    def _close_pages(self, pages):
        for page in pages:
            index = self.tabs.indexOf(page)
            if index >= 0:
                self._close_tab(index)

    def _close_others(self, keep_idx):
        keep = self.tabs.widget(keep_idx)
        self._close_pages([w for w in reversed(self._loose_pages()) if w is not keep])

    def _close_side(self, idx, side):
        pages = self._all_pages()
        loose = self._loose_pages()
        self._close_pages([w for w in reversed(pages[:idx] if side == "left"
                                               else pages[idx + 1:]) if w in loose])

    def _loose_pages(self):
        """The tabs "Close other tabs" and its kin may close: not the pinned
        sessions (nor their tab). Close ALL tabs closes those too."""
        return [w for w in self._all_pages()
                if w not in self._pins and not getattr(w, "is_pinned_tab", False)]

    def _close_all_tabs(self):
        self._close_pages([w for w in reversed(self._all_pages())
                           if not getattr(w, "is_pinned_tab", False)])

    def _build_log_dock(self):
        """NikShBridge's own log, at the bottom: hidden until it is wanted (its chip
        in the status bar, View › Show / hide the log)."""
        self.log_panel = LogPanel()
        self.log_panel.appended.connect(self._count_log_line)
        dock = QDockWidget("Log", self)
        dock.setObjectName("logDock")
        dock.setWidget(self.log_panel)
        dock.setTitleBarWidget(_DockTitle("Log", dock))
        self.addDockWidget(Qt.BottomDockWidgetArea, dock)
        dock.hide()
        dock.visibilityChanged.connect(self._on_log_shown)
        self._log_dock = dock
        self._log_errors = 0

    # ---- the status bar's chips: the log, what is open, the version ----
    def _build_status_chips(self):
        bar = self.statusBar()
        self._where_label = _Where()
        bar.addWidget(self._where_label)
        self._adb_chip = _Chip("ADB off", "dim", "adb, for phones and head units")
        self._adb_chip.clicked.connect(self._show_adb_menu)          # (the server's menu, as ADB Central's chip had it)
        self._adb_chip.hide()
        self._devices_chip = _Chip("No devices", "dim", "The devices adb sees", gives_way=True)
        self._devices_chip.clicked.connect(lambda: self._sessions_by_key(True))
        self._devices_chip.hide()
        self._log_chip = _Chip("Log", "dim", "Show or hide the log")
        self._log_chip.clicked.connect(self.toggle_log)
        self._summary = _Chip("0 sessions open", "dim", "Open sessions")
        self._summary.clicked.connect(lambda: self._sessions_by_key(True))
        from .. import __version__
        self._version_chip = _Chip(f"NikShBridge {__version__}", "dim", "NikShBridge's version - About", gives_way=True)
        self._version_chip.clicked.connect(self.show_about)
        for chip in (self._adb_chip, self._devices_chip, *self._chips()):
            bar.addPermanentWidget(chip)
        if not self.embedded:            # (a host updates its tools: no note there)
            from .version_note import VersionNote
            self._version_note = VersionNote(self)
            bar.addPermanentWidget(self._version_note)

    def _chips(self):
        adb = getattr(self, "_adb_chip", None)
        devices = getattr(self, "_devices_chip", None)
        return [c for c in (adb if adb is not None and not adb.isHidden() else None,       # (there while adb is followed)
                            devices if devices is not None and not devices.isHidden() else None,
                            getattr(self, "_summary", None), getattr(self, "_log_chip", None),
                            getattr(self, "_version_chip", None)) if c is not None]

    def _count_log_line(self, text):
        """An error while the log is hidden: the chip counts it, in red."""
        if "[ERROR]" in (text or "").upper() and self._log_dock.isHidden():
            self._log_errors += 1
            self._sync_log_chip()

    def _sync_view_marks(self) -> None:
        """Whether the split view and the log are open, as their menu entries' check
        boxes (a click alone does not say so: there may be nothing to split)."""
        dock = getattr(self, "_log_dock", None)
        for name, on in (("split", self._split_tab() is not None),
                         ("log_dock", dock is not None and not dock.isHidden())):
            act = self.named_actions[name]
            if act.isChecked() != on:
                act.setChecked(on)

    def _on_log_shown(self, visible):
        self._sync_view_marks()
        if visible:
            self._log_errors = 0
        self._sync_log_chip()

    def _sync_log_chip(self):
        chip = getattr(self, "_log_chip", None)
        if chip is None:
            return
        n = self._log_errors
        chip.set_state(f"Log · {n} error{'s' if n != 1 else ''}" if n else "Log",
                       "down" if n else "dim")

    def _install_shortcuts(self):
        # Ctrl+N is NOT here: it is the File menu action's shortcut, and
        # registering the same key twice makes it ambiguous — Qt then fires
        # neither. The Ctrl+Shift variants are the ones that work while a
        # terminal has the keyboard: it keeps plain Ctrl+W / Ctrl+T / Ctrl+N /
        # Ctrl+S / Ctrl+Q for the shell (see Vt100Terminal.event).
        context = Qt.WidgetWithChildrenShortcut if self.embedded else Qt.WindowShortcut
        for seq, slot in (("Ctrl+T", self.new_session),
                          ("Ctrl+Shift+T", self.new_session),
                          ("Ctrl+W", self._close_current_tab),
                          ("Ctrl+Shift+W", self._close_current_tab),
                          ("Ctrl+Return", self.open_selected), ("F1", self._open_docs)):
            key = QShortcut(QKeySequence(seq), self, activated=slot, context=context)
            if seq == "Ctrl+Shift+T":
                key.activatedAmbiguously.connect(self._new_or_files)
            if seq == "Ctrl+T":
                self._new_session_key = key      # (the start page shows it)
        for number in range(1, 5):
            QShortcut(QKeySequence(f"Ctrl+{number}"), self, activated=lambda n=number: self._pinned_by_key(n), context=context)
        for seq, step in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
            key = QShortcut(QKeySequence(seq), self, activated=lambda n=step: self._step_tab(n), context=context)
            if step == 1:
                self._next_tab_key = key

    def _new_or_files(self):
        """Ctrl+Shift+T is a Files page's key as well (another Files page), and Qt runs neither of two: the page in use has it first."""
        widget = QApplication.focusWidget()
        while widget is not None and widget is not self:
            for key in widget.findChildren(QShortcut, options=Qt.FindDirectChildrenOnly):
                if key.key() == QKeySequence("Ctrl+Shift+T") and key.isEnabled():
                    key.activated.emit()
                    return
            widget = widget.parentWidget()
        self.new_session()

    def _pinned_by_key(self, number):
        """Ctrl+1 to Ctrl+4: that session of the Pinned tab, else that tab."""
        if self._grid is not None and self._holds_sessions(self.tabs.currentWidget()):
            sessions = self._grid.sessions()
            if number <= len(sessions):
                self._grid.use(sessions[number - 1])
        elif number <= self.tabs.count():
            self.tabs.setCurrentIndex(number - 1)

    def _step_tab(self, step):
        """The next tab of the row, the one before with -1, round its ends."""
        count = self.tabs.count()
        if count:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % count)

    # ---- sessions ----
    _STORE_RETRY_MS = 1500      # how soon a sessions.json in use is read again
    _STORE_RETRY_MAX_MS = 60000  # … and at most this far apart, as it stays in use

    def reload_saved_sessions(self) -> bool:
        """Re-read sessions.json if it changed since it was read, or could not be
        read then, and rebuild the lists if so: True when it did. Runs when the
        window is activated (sessions another NikShBridge saved meanwhile show up)
        and, while the file stays in use by another program, on a timer: a lock
        at start-up (an antivirus scan) left the Sessions panel empty for the
        whole run."""
        was_unread = self.store.unread
        changed = self.store.reload_if_changed()
        if self.store.unread:
            # each try can cost the GUI thread half a second (the read rides out
            # short locks), so the tries thin out while it stays unreadable
            wait = (self._store_retry.interval() * 2 if self._store_retry.isActive()
                    else self._STORE_RETRY_MS)
            self._store_retry.start(min(wait, self._STORE_RETRY_MAX_MS))
            return False
        self._store_retry.stop()
        if changed:
            self.refresh_sessions()
            if was_unread:
                self.log_panel.append(f"[OK] sessions.json could be read now: "
                                      f"{len(self.store.sessions)} saved session(s)")
        return changed

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() \
                and hasattr(self, "_store_retry"):
            self.reload_saved_sessions()

    @staticmethod
    def _where(s) -> str:
        """The grey text of a session's row: its address."""
        return kinds.where(s)

    def refresh_sessions(self):
        """Rebuild the Sessions panel: Open now (the tabs and split panes) and
        Saved (sessions.json), keeping the user's selection."""
        keep = self._selected_name()    # a rebuild must not lose the user's selection
        open_rows = []
        for w in self._all_sessions():
            s = getattr(w, "session", None) or {}
            if getattr(w, "session_kind", None) == "local":
                name, where = s.get("name") or "Console", "this PC"
            else:
                # the tab's title: a session opened twice reads "name (2)" there
                index = self.tabs.indexOf(w)
                title = self.tabs.tabText(index).strip() if index >= 0 else ""
                name, where = title or s.get("name") or "session", self._where(s)
            open_rows.append((w, name, self._page_icon(w, ring="raised"), where))
        # an open session is under Open now, not a second time below it
        open_names = {s.get("name") for s in ((getattr(w, "session", None) or {}) for w in self._all_sessions()) if not s.get("unsaved")}
        watch = getattr(self, "_devices", None)
        here = {d.serial for d in watch.devices() if d.ready} if watch is not None else set()

        def there(s):                   # a saved device that is connected right now
            return any(_is_device(s, serial) for serial in here)
        saved_rows = [(s.get("name"),
                       glyphs.kind_icon(glyphs.kind_of(s), "ok" if there(s) else None, emoji=s.get("icon"), ring="raised"),
                       self._where(s) + (" · connected" if there(s) else ""), bool(s.get("pinned")),
                       str(s.get("folder") or "").strip())
                      for s in self.store.sessions if s.get("name") not in open_names]
        devices, recent = self._found_rows()
        from . import settings as _s
        self._sessions_panel.fill(open_rows, saved_rows, keep=keep, nothing_saved=not self.store.sessions, devices=devices, recent=recent,
                                  folders_folded=list(_s.get("folders_folded") or []))
        self._filter_sessions(self.quick.text())
        for page in (getattr(self, "_home", None), getattr(self, "_start_tab", None)):
            if page is not None:
                page.refresh()
        for split in self._split_tabs():
            split.refresh()         # what its chooser offers
        if self._grid is not None:
            self._grid.refresh()    # a renamed session's cell

    # ---- what the start page shows of it ----
    def pinned_sessions(self) -> list:
        """The pinned sessions whose kind is in use: [(session, where it is)]."""
        shown = {k.key for k in kinds.shown()}
        return [(s, kinds.where(s)) for s in self.store.sessions if s.get("pinned") and s.get("type", "ssh") in shown]

    # ---- folders of saved sessions (M2) ----
    def move_to_folder(self, names, folder) -> None:
        """Put the saved sessions *names* into *folder* ("" = No folder)."""
        folder = (folder or "").strip()
        if self._change_store("Moving the session", self.store.set_folder, list(names), folder):
            self.log_panel.append(f"[OK] {', '.join(repr(n) for n in names)} " + (f"in the folder '{folder}'" if folder else "in no folder"))
        self.refresh_sessions()

    def _folder_menu(self, name, parent=None):
        """Move to folder ›: the folders (a tick at the session's own), No folder, New folder…"""
        from PySide6.QtWidgets import QMenu
        menu = QMenu("Move to folder", parent or self)
        menu.setIcon(glyphs.icon("folder", "amber"))
        here = self.store.folder_of(name)
        for folder in self.store.folders():
            act = menu.addAction(folder, lambda f=folder: self.move_to_folder([name], f))
            act.setCheckable(True)
            act.setChecked(folder == here)
        menu.addSeparator()
        act = menu.addAction("No folder", lambda: self.move_to_folder([name], ""))
        act.setCheckable(True)
        act.setChecked(not here)
        menu.addAction(glyphs.icon("folder-plus", "amber"), "New folder…", lambda: self._new_folder_for(name))
        return menu

    def _new_folder_for(self, name) -> None:
        from PySide6.QtWidgets import QInputDialog
        folder, ok = QInputDialog.getText(self, "New folder", f"A folder for '{name}':")
        folder = " ".join((folder or "").split())
        if ok and folder:
            self.move_to_folder([name], folder)

    def delete_folder(self, folder) -> None:
        """Asks; then the folder goes and its sessions stay, in No folder."""
        inside = [s.get("name") for s in self.store.sessions if str(s.get("folder") or "").strip() == folder]
        box = QMessageBox(self)
        box.setWindowTitle("Delete the folder")
        box.setIcon(QMessageBox.Question)
        box.setText(f"Delete the folder '{folder}'?\n\nIts {len(inside)} session{'' if len(inside) == 1 else 's'} "
                    f"go to No folder; no session is deleted.")
        cancel = box.addButton("Cancel", QMessageBox.RejectRole)
        delete = box.addButton("Delete the folder", QMessageBox.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        agreed = _ask(box, delete)
        box.deleteLater()
        if not agreed:
            return
        if self._change_store("Deleting the folder", self.store.delete_folder, folder):
            self.log_panel.append(f"[OK] The folder '{folder}' is deleted; its sessions are in no folder")
            self._folder_toggled(folder, False)
        self.refresh_sessions()

    def rename_folder(self, folder) -> None:
        """Asks for the new name; the folder's sessions go along, and it stays open or closed as it was (ADB Central's
        "Rename folder…"). A name another folder has is refused."""
        from PySide6.QtWidgets import QInputDialog
        new, ok = QInputDialog.getText(self, "Rename the folder", f"New name for the folder '{folder}':", text=folder)
        new = (new or "").strip()
        if not ok or not new or new == folder:
            return
        if new in self.store.folders():
            self.notify(f"There is a folder '{new}' already: pick another name", "warn")
            return
        from . import settings as _s
        inside = [s.get("name") for s in self.store.sessions if str(s.get("folder") or "").strip() == folder]
        if self._change_store("Renaming the folder", self.store.set_folder, inside, new):
            self.log_panel.append(f"[OK] The folder '{folder}' is called '{new}'")
            folded = folder in (_s.get("folders_folded") or [])
            self._folder_toggled(folder, False)
            if folded:
                self._folder_toggled(new, True)
        self.refresh_sessions()

    def _folder_toggled(self, folder, folded) -> None:
        """A folder opened or closed: it stays so (settings)."""
        from . import settings as _s
        closed = [f for f in (_s.get("folders_folded") or []) if f != folder]
        _s.save({"folders_folded": closed + ([folder] if folded else [])})

    def set_session_pinned(self, name, pinned) -> None:
        """Pin a saved session (the Sessions panel lists it first), or take the
        pin away."""
        self._change_store("Pinning the session", self.store.set_pinned, name, pinned)
        self.refresh_sessions()

    def shortcut_hints(self) -> list:
        """``(keys, what they do)`` for the start page, from the actions as they
        are; one without a key, or that the host took away, is left out."""
        hints = []
        for action, text in ((self._new_session_key, "New session"), (self._sidebar_act, "Sessions"),
                             (self._next_tab_key, "Next tab"), (self._work_act, "Work area")):
            keys = [action.key()] if isinstance(action, QShortcut) else action.shortcuts()
            keys = [k.toString(QKeySequence.NativeText) for k in keys if not k.isEmpty()]
            if keys and action.isEnabled():
                hints.append((min(keys, key=len), text))     # Ctrl+B of Ctrl+Shift+B, Ctrl+B
        return hints

    def _filter_sessions(self, text):
        self._sessions_panel.apply_filter(text)

    def _quick_enter(self):
        """Quick connect's Enter: a saved session's name opens it; else the
        first saved session the text matches; else a new session made from
        what was typed — user@host[:port], or a COM port (COM3, /dev/ttyUSB0)."""
        text = self.quick.text().strip()
        if not text:
            self._sessions_by_key(True)
            return
        from .sessions_panel import ROLE_KIND, ROLE_PAGE
        exact = self.store.get(text)
        if exact:
            self.open_session_named(text)
            self.quick.clear()
            self._typing_to_page()
            return
        for item in self._sessions_panel.saved_items():
            if not item.isHidden():
                self.session_list.setCurrentItem(item)
                self.open_selected()
                self.quick.clear()
                self._typing_to_page()
                return
        for item in (self.session_list.item(i) for i in range(self.session_list.count())):
            if not item.isHidden() and item.data(ROLE_KIND) in ("device", "recent"):
                kind, what = item.data(ROLE_KIND), item.data(ROLE_PAGE)
                self.quick.clear()
                self._open_found(kind, what)
                return
        self.new_session(**quick_connect_fields(text, {k.key for k in kinds.shown()}))

    def _session_menu(self, pos):
        from PySide6.QtWidgets import QMenu
        from .sessions_panel import ROLE_KIND, ROLE_PAGE, ROLE_PINNED
        menu = QMenu(self)
        item = self.session_list.itemAt(pos)
        kind = item.data(ROLE_KIND) if item is not None else None
        if kind == "open":
            page = item.data(ROLE_PAGE)
            menu.addAction(glyphs.icon("arrow-right", "blue"), "Bring its tab to the front",
                           lambda: self._on_open_row(page))
            menu.addAction(glyphs.close_icon(), "Close it",
                           lambda: self._close_session_widget(page, force=False))
            own = getattr(page, "session", None) or {}
            if own.get("type") in ("adb", "ssh", "serial"):
                menu.addSeparator()
                if own.get("unsaved") or not self.store.exists(own.get("name") or ""):
                    menu.addAction(glyphs.icon("bookmark", "blue"), "Save this session", lambda: self.save_open_session(page))
                else:
                    name, pinned = own["name"], self.store.is_pinned(own["name"])
                    menu.addAction(glyphs.icon("edit", "purple"), "Edit…", lambda: self.edit_session(name))
                    menu.addAction(glyphs.icon("pin", "blue"), "Unpin" if pinned else "Pin to the top",
                                   lambda: self.set_session_pinned(name, not pinned))
        elif kind == "device":
            serial = item.data(ROLE_PAGE)
            menu.addAction(theme.emoji_icon("▶"), "Open", lambda: self.open_device(serial))
            menu.addAction(glyphs.icon("bookmark", "blue"), "Save it", lambda: self.save_device(serial))
            menu.addAction(glyphs.icon("pin", "blue"), "Save and pin it", lambda: self.save_device(serial, pinned=True))
        elif kind == "recent":
            what = {k: v for k, v in item.data(ROLE_PAGE).items() if k not in ("opened", "unsaved")}
            menu.addAction(theme.emoji_icon("▶"), "Open", lambda: self._open_found("recent", what))
            menu.addAction(glyphs.icon("bookmark", "blue"), "Save it", lambda: self._save_session_of(dict(what)))
        elif kind == "saved":
            self.session_list.setCurrentItem(item)
            menu.addAction(theme.emoji_icon("▶"), "Open / Connect", self.open_selected)
            menu.addAction(glyphs.icon("edit", "purple"), "Edit…", self.edit_session)
            menu.addAction(glyphs.icon("copy", "blue"), "Duplicate", self._duplicate_session)
            name, pinned = item.data(Qt.UserRole), bool(item.data(ROLE_PINNED))
            menu.addAction(glyphs.icon("pin", "blue"), "Unpin" if pinned else "Pin to the top",
                           lambda: self.set_session_pinned(name, not pinned))
            menu.addMenu(self._folder_menu(name, menu))
            menu.addSeparator()
            menu.addAction(glyphs.icon("trash", "red"), "Delete", self.delete_session)
        elif kind == "folder":
            from .sessions_panel import ROLE_FOLDER
            folder = item.data(ROLE_FOLDER)
            menu.addAction(glyphs.icon("edit", "blue"), "Rename the folder…", lambda: self.rename_folder(folder))
            menu.addAction(glyphs.icon("trash", "red"), "Delete the folder…", lambda: self.delete_folder(folder))
        if not menu.isEmpty():
            menu.addSeparator()
        menu.addAction(self._act_new_ssh)
        menu.addAction(self._act_new_serial)
        menu.addAction(self._act_save_session)
        menu.exec(self.session_list.viewport().mapToGlobal(pos))

    def _duplicate_session(self):
        name = self._selected_name()
        if not name:
            return
        s = dict(self.store.get(name) or {})
        if not s:
            return
        s["name"] = self.store.unique_name(s.get("name", "session") + " (copy)")
        s.pop("pinned", None)            # (the copy is not pinned by itself)
        if s.get("type") == "adb":       # one device is one entry: the copy is for another one
            dlg = SessionDialog(self, existing=s)
            accepted, changed = dlg.exec() == QDialog.Accepted, dlg.result_session()
            dlg.deleteLater()
            if not accepted:
                return
            s = dict(s, **changed)
        if not self._change_store(
                "Duplicating the session", self.store.save, s,
                SessionStore.password(name) or "",
                jump_secret_to_store(s, SessionStore.jump_password(name) or "")):
            return
        self.refresh_sessions()
        self.log_panel.append(f"[OK] Duplicated '{name}'")

    def _selected_name(self):
        """The saved session selected in the Sessions panel (None: none is)."""
        lst = getattr(self, "session_list", None)
        it = lst.currentItem() if lst is not None else None
        return it.data(Qt.UserRole) if it else None

    def _change_store(self, what, change, *args) -> bool:
        """Change the saved sessions, or say why it did not happen: sessions.json
        in use by another program is not written over (SessionStoreError), and a
        full or read-only disk is no "unexpected error" either."""
        try:
            change(*args)
            return True
        except OSError as exc:
            self.log_panel.append(f"[ERROR] {what} failed: {exc}")
            QMessageBox.warning(self, "Saved sessions", f"{what} failed:\n\n{exc}")
            return False

    def new_session(self, *_, prefill_host=None, prefer_type=None, prefill_user=None,
                    prefill_port=None, prefill_device=None, connect=True, prefill_pairing=None):
        """The session dialog: the session is saved, then (unless *connect* is
        False: Save a session) connected."""
        from .holds import HOLDS
        if HOLDS.watch:                  # (a test runs: no new session, not even the dialog)
            self.notify(f"No new session now: watch only: {HOLDS.watch}", "warn")
            return None
        dlg = SessionDialog(self)
        if prefill_host:
            dlg.host.setText(prefill_host)
        if prefill_user:
            dlg.user.setText(prefill_user)
        if prefill_port:
            dlg.port.setValue(int(prefill_port))
        if prefill_device:
            dlg.device.setCurrentText(prefill_device)
        if prefer_type in dlg._offered:
            dlg.rb[prefer_type].setChecked(True)
        if prefer_type == "adb" and prefill_host:
            dlg.adb_form.address.setText(f"{prefill_host}:{prefill_port or 5555}")
        if prefill_pairing is not None:
            dlg.adb_form.ask_to_pair(prefill_pairing)
        if not connect:
            dlg.save_only.setDefault(True)
        accepted = dlg.exec() == QDialog.Accepted
        dlg.deleteLater()               # a parented dialog is otherwise kept forever
        if accepted:
            s = dlg.result_session()
            dlg_opens = dlg.opens
            pairing = dlg.adb_form.pairing() if s["type"] == "adb" else None
            if s["type"] == "adb":
                dlg.adb_form.remember()
            if not s["name"]:
                QMessageBox.warning(self, "Session", "Give the session a name.")
                return
            there = self.store.same_device(s)
            if there is not None and there["name"] != s["name"]:
                if QMessageBox.question(self, "Device saved already", f"This device is saved as '{there['name']}'.\n\nGive it the new name "
                                        f"'{s['name']}'? No keeps the old one.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    self._change_store("Renaming the session", self.store.rename, there["name"], self.store.unique_name(s["name"]))
                    s["name"] = self.store.same_device(s)["name"]
                else:
                    s["name"] = there["name"]
            if there is not None:                # what the dialog left as it comes keeps what the saved one has: its pin, icon, commands
                kept = {k: v for k, v in s.items() if v not in ("", None, False, [], {}) and (k, v) != ("first_page", "Terminal")}
                s = dict(there, **kept)
            elif self.store.exists(s["name"]):
                # saving used to replace the existing session without a word
                # (the auto-derived name user@host collides easily)
                other = self.store.unique_name(s["name"])
                answer = QMessageBox.question(
                    self, "Session name in use",
                    f"A session named '{s['name']}' already exists.\n\n"
                    f"Yes replaces it. No keeps both and saves this one as "
                    f"'{other}'.",
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                    QMessageBox.No)
                if answer == QMessageBox.Cancel:
                    return
                if answer == QMessageBox.No:
                    s["name"] = other
            if not self._change_store(
                    "Saving the session", self.store.save, s, dlg.password_value(),
                    jump_secret_to_store(s, dlg.jump_password_value())):
                if dlg_opens and pairing is None:        # (it was said why; what was typed is of use all the same)
                    self.open_session_config(dict(s, unsaved=True), dlg.password_value(), dlg.jump_password_value() or "")
                return
            self.refresh_sessions()
            self.log_panel.append(f"[OK] Saved session '{s['name']}'")
            # select it in the list and (unless only saving) connect
            for item in self._sessions_panel.saved_items():
                if item.data(Qt.UserRole) == s["name"]:
                    self.session_list.setCurrentItem(item)
                    break
            if dlg_opens:
                self._open_new(s, pairing)
            else:
                self.notify(f"Saved '{s['name']}' — it is in the Sessions panel (Ctrl+B).",
                            "ok", log=False)

    def _open_new(self, session, pairing):
        """Open the session just made; a new ADB device is paired first, off the window's thread."""
        if pairing is None:
            self.open_session_named(session["name"])
            return
        from ..adb.gui.devices import pair
        self.statusBar().showMessage(f"Pairing with {pairing[0]}…")

        def paired(result):
            if result[0]:
                self.notify(f"Paired with {pairing[0]}", "ok")
                self.open_session_named(session["name"])
            else:
                self.notify(f"Not paired: {result[1]}", "error")
        qtutil.run_job(self._jobs, lambda: pair(*pairing, server=(session["server_host"], session["server_port"])), on_done=paired,
                       on_fail=lambda why: self.notify(f"Not paired: {why}", "error"))

    def _open_shell_asked(self, label, as_admin) -> None:
        """A row of This PC asked for *label*: it opens, and the 2 s in which the same row opens nothing more count from now."""
        try:
            self.open_shell(label, as_admin)
        finally:
            self._sessions_panel.opened(label)

    def open_shell(self, label, as_admin=False):
        """*label* (localshell.available_shells) in a tab, or *as_admin* in a window of its own with administrator rights: Windows asks
        the user first."""
        if getattr(self, "_is_shut", False):
            return None
        if not as_admin:
            return self.open_local_terminal(shell=label)
        from . import localshell
        self.statusBar().showMessage(f"{label} as administrator: Windows asks first…")
        qtutil.run_job(self._jobs, lambda: localshell.start_as_admin(label), on_done=lambda why: self.notify(
            f"{label} as administrator did not open: {why}" if why else f"{label} opened as administrator in a window of its own",
            "warn" if why else "ok"))
        return None

    def _shell_title(self, label, but=None) -> str:
        """*label*, or "label (2)" ...: no two tabs have one name."""
        taken = {self.tabs.tabText(i).strip() for i in range(self.tabs.count()) if self.tabs.widget(i) is not but}
        title, number = label, 2
        while title in taken:
            title, number = f"{label} ({number})", number + 1
        return title

    def _shell_changed(self, page, label):
        """Another shell was chosen in its tab: the tab is called so (unless the user gave it a name)."""
        from . import localshell
        own = page.session.get("name") or ""
        if own.split(" (")[0] in localshell.available_shells():
            title = self._shell_title(label, but=page)
            page.session["name"] = title
            self.rename_page(page, title)

    def open_local_terminal(self, *_, device=None, shell=""):
        """A shell on THIS machine in its own tab (PowerShell / cmd, or $SHELL). *device*: the one its adb commands are for."""
        if getattr(self, "_is_shut", False):
            return None                  # (asked before the window was shut down: it opens nothing)
        from .local_terminal import LocalTerminalWidget
        panel = LocalTerminalWidget(session={"name": "", "type": "local", "for_device": device, "shell": shell})
        panel.shell_changed.connect(lambda label, page=panel: self._shell_changed(page, label))
        panel.log.connect(self.log_panel.append)
        title = self._shell_title(panel.shell_name or "Console")
        panel.session.update(name=title, unsaved=True)      # (a name of its own, never that of a saved one)
        self._host_session_widget(panel, title, name=title, tone="blue")
        return panel

    def hidden_home_cards(self) -> set:
        """What the start page leaves out right now (hosted: the self-update)."""
        return {"updates"} if self.embedded else set()

    def edit_session(self, name=None):
        name = name or self._selected_name()
        if not name or not self.store.exists(name):
            return
        dlg = SessionDialog(self, existing=self.store.get(name))
        accepted = dlg.exec() == QDialog.Accepted
        dlg.deleteLater()
        if accepted:
            s = dlg.result_session()
            there = self.store.same_device(s)
            if there is not None and there["name"] != name and self.store.same_device(self.store.get(name) or {}) != there:
                QMessageBox.warning(self, "Device saved already", f"That device is saved as '{there['name']}'. '{name}' stays as it was.")
                return
            if s["name"] != name:
                # a rename: move the entry and its stored passwords. Saving under
                # the new name alone left the old session (and its secret) behind.
                if self.store.exists(s["name"]):
                    QMessageBox.warning(
                        self, "Session name in use",
                        f"A session named '{s['name']}' already exists — pick "
                        f"another name.")
                    return
                if not self._change_store("Renaming the session", self.store.rename,
                                          name, s["name"]):
                    return
                for page in self._all_sessions():        # (the open one goes on under its new name)
                    own = getattr(page, "session", None) or {}
                    if own.get("name") == name and not own.get("unsaved"):
                        own["name"] = s["name"]
                        self.rename_page(page, s["name"])
            self._change_store("Saving the session", self.store.save, s,
                               dlg.password_value(),
                               jump_secret_to_store(s, dlg.jump_password_value()))
            self.refresh_sessions()

    def delete_session(self):
        name = self._selected_name()
        if name and QMessageBox.question(self, "Delete", f"Delete '{name}'?") == QMessageBox.Yes:
            self._change_store("Deleting the session", self.store.delete, name)
            self.refresh_sessions()

    def open_selected(self):
        name = self._selected_name()
        if not name:
            QMessageBox.information(self, "Connect", "Select a session first.")
            return
        self.open_session_named(name)

    def open_session_named(self, name):
        """Open a saved session by name (the Sessions panel, the start page, Quick connect)."""
        s = self.store.get(name)
        if not s:
            return None
        open_one = self.open_page_to_go_to(name)
        if open_one is not None:
            self.activate_session_widget(open_one)
            from . import settings as _s
            if _s.get("duplicate_session_action") == "terminal" and hasattr(open_one, "add_terminal_page"):
                open_one.add_terminal_page()     # (after: the keyboard goes to the new terminal, not the one hidden behind it)
            return open_one
        # its own jump password, else the shared one from Settings
        return self.open_session_config(s, SessionStore.password(name) or "",
                                        jump_password_for(name, s))

    def open_session_config(self, s, pw="", jpw=""):
        """Open a session from its description, saved or not. Returns its page, or
        None when the user chose not to take over a serial port already open."""
        if getattr(self, "_is_shut", False):
            return None
        name = s.get("name")
        from .holds import HOLDS
        why = HOLDS.refusal(s)
        if why:                          # (the host holds it: a flash, a test, a reserved port)
            self.notify(f"{name or 'The session'} is not opened: {why}", "warn")
            return None
        # lazy import (loads paramiko on first connect, not at window startup)
        kind = s.get("type")
        # a serial port can't be shared — if it's already open, offer to reopen
        if kind == "serial":
            dev = s.get("device")
            for tw in self._all_sessions():
                if getattr(tw, "session_kind", None) == "serial" and tw.session.get("device") == dev:
                    resp = QMessageBox.question(
                        self, "Serial port in use",
                        f"A serial session for {dev} is already open.\n\n"
                        "Close it and open this one?",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                    if resp != QMessageBox.Yes:
                        return None
                    self._close_session_widget(tw)
                    break
        w = kinds.widget(s, pw, jpw)
        if hasattr(w, "trace"):
            w.trace.connect(self.log_panel.append)
        w.log.connect(self.log_panel.append)
        # connection popups / status (SSH sessions emit connected/failed), and
        # the dot on the session's icon: amber while it connects
        if kind != "local":
            self._states[w] = "busy"
        if hasattr(w, "failed"):
            w.failed.connect(lambda msg, page=w: self._on_session_failed(msg, page))
            w.failed.connect(lambda _msg, page=w: self._set_state(page, "down"))
        if hasattr(w, "connected"):
            w.connected.connect(self._on_session_connected)
            w.connected.connect(
                lambda ok, _msg, page=w: self._set_state(page, "ok" if ok else "down"))
        if kind == "adb":
            w.connected.connect(lambda ok, _msg, page=w: self._device_is_there(page) if ok else None)
            if s.get("host") and not s.get("server_host"):
                w.failed.connect(lambda _msg, page=w: self.device_actions().look_for_new_port(page))
        if hasattr(w, "ssh_setup_asked"):
            w.ssh_setup_asked.connect(
                lambda host, login, page=w: self.setup_ssh_on(host, page=page, **login))
        if hasattr(w, "notify"):
            # e.g. the file browser's "download finished" (it logs it itself)
            w.notify.connect(lambda text, kind: self.notify(text, kind, log=False))
        tone = glyphs.KINDS[glyphs.kind_of(s)][1]
        w.opened_at = time.strftime("%H:%M")       # (its tab's hover)
        self._host_session_widget(w, self._numbered_title(name, w), name=name,
                                  icon=self._page_icon(w), tone=tone)
        self.log_panel.append(f"Opening '{name}'…")
        if self._remembers_pins:
            self._back_to_its_place(w)
        if s.get("unsaved") and kind != "local" and not self.embedded:
            from . import carry
            carry.remember(s)
        # a local serial port has no host (this used to say "Connecting to …")
        if kind != "local":
            self.statusBar().showMessage(f"Connecting to {kinds.where(s)}…")
        return w

    def _sync_silent(self) -> None:
        """Silent and the log on screen: no error or warning cards (the log has them); the log hidden: they show again (ADB
        Central's "no error popups while the log shows"). A card with something to do (Cancel, Open) always shows."""
        if self.embedded:
            return
        self._toasts.quiet_errors = self.log_panel.silent.isChecked() and not self._log_dock.isHidden()

    def open_page_to_go_to(self, name):
        """The open page of the saved session *name* that opening it again
        brings to the front instead (Settings › Defaults › "A saved session
        that is open": go to it; "A terminal in the open tab": a device's
        second terminal there, ADB Central's "Terminal only"), or None: a new
        session opens."""
        s = self.store.get(name)
        if not s or s.get("type") == "serial":   # (a serial port asks itself)
            return None
        from . import settings as _s
        how = _s.get("duplicate_session_action")
        if how not in ("switch", "terminal"):
            return None
        return self._open_named(name)       # (only found here: open_session_named opens the terminal, once)

    def _open_named(self, name, but=None):
        """The open session page of the saved session *name* (the first one),
        other than *but*; None when none is open."""
        for page in self._all_sessions():
            session = getattr(page, "session", None) or {}
            if page is not but and session.get("name") == name and not session.get("unsaved"):
                return page
        return None

    def _numbered_title(self, name, page) -> str:
        """The tab title of another session of *name*: "name" while it is the
        only one open, then "name (2)", "name (3)" … A number is not given
        again until every tab of that name has closed (two tabs never share
        one, and a tab's number does not change under the user)."""
        if name is None or self._open_named(name, but=page) is None:
            self._title_numbers[name] = 1
            return name
        number = self._title_numbers.get(name, 1) + 1
        self._title_numbers[name] = number
        return f"{name} ({number})"

    def rename_page(self, page, name: str) -> None:
        """Another title for an open session's tab, everywhere it shows. The
        saved session it came from keeps its name."""
        index = self.tabs.indexOf(page)
        if index >= 0:
            self.tabs.setTabText(index, name)
            self.refresh_sessions()

    def notify(self, text, kind="info", log=True):
        """Tell the user something that needs no answer: a toast in the corner,
        the status bar, and (unless the caller already logged it) the log dock."""
        if log:
            tag = {"ok": "[OK]", "warn": "[WARN]", "error": "[ERROR]"}.get(kind, "[i]")
            self.log_panel.append(f"{tag} {text}")
        self.statusBar().showMessage(" · ".join(text.splitlines()), 15000 if kind in ("warn", "error") else 6000)
        self._toasts.show(text, kind)

    def _update_summary(self):
        """The status bar's chip of what is open."""
        chip = getattr(self, "_summary", None)
        if chip is None:
            return
        count = len(self._all_sessions())
        chip.set_state(f"{count} session{'s' if count != 1 else ''} open",
                       "ok" if count else "dim")

    # Connection news is a toast + the status bar (and the tab's own terminal, and
    # the log) — not a modal box. With several sessions open, a dropped VPN used
    # to stack one dialog per tab, and a second round when the reconnect window
    # ran out.
    def _on_session_failed(self, msg, page=None):
        host = getattr(getattr(page, "setup_bar", None), "host", "")
        if host:          # the bar and the terminal say it all: do not cover them
            msg = f"{page.session.get('name')}: no SSH server is running on {host}."
        self.notify(f"Connection failed — {msg}", "error", log=False)

    def _on_session_connected(self, ok, msg):
        page = self.sender()
        if not ok and getattr(page, "quiet_drop", False):
            return                       # (lost while the host holds it, or its target is asleep: its terminal says so)
        self.notify(msg, "ok" if ok else "warn", log=False)

    def toggle_log(self):
        self._log_dock.setVisible(self._log_dock.isHidden())

    # ---- the split view: a Split tab with pages of several sessions ----
    def _split_tabs(self):
        tabs = getattr(self, "tabs", None)
        if tabs is None:
            return []
        return [tabs.widget(i) for i in range(tabs.count())
                if getattr(tabs.widget(i), "is_split_tab", False)]

    def _split_tab(self):
        """The Split tab, or None."""
        found = self._split_tabs()
        return found[0] if found else None

    def add_to_split(self, session, page="Terminal"):
        """Put *session*'s page *page* ("Terminal", "Files", "Logs", …) into a
        pane of the Split tab (opened if there is none, with a chooser beside
        it for the next one) and show it. Returns the Split tab, or None when
        that page cannot go there now (a Files page still connecting)."""
        from .page_bar import page_name
        page = page_name(page)
        from . import split_view
        if not split_view.ready(session, page):
            return None
        split = self._split_tab()
        if split is None:
            return self._open_split([(session, page)])
        if not split.add(session, page):
            return None
        split.reveal(session, page)
        return split

    def _open_split(self, entries):
        """A Split tab showing *entries* (``(session, page)``, reading order)."""
        from .split_view import SplitTab
        split = SplitTab(self)
        if not split.set_entries(entries):
            split.deleteLater()
            return None
        index = self.tabs.addTab(split, self._page_icon(split), split.title())
        self.tabs.set_tone(split, "blue")
        self.tabs.setTabToolTip(index, split.tooltip())
        self.tabs.setCurrentWidget(split)
        split.reveal(*entries[0])
        return split

    def _close_split_tab(self, split, home=None):
        """Close the Split tab (every page goes back to its tab); *home*: the
        session to show after, if the Split tab was in front."""
        index = self.tabs.indexOf(split)
        was_current = index >= 0 and self.tabs.currentWidget() is split
        # *home* in front first: removing the tab in front brings its neighbour
        # to the front, and that may be the session that is closing (it was
        # announced as current just before it closed)
        if was_current and home is not None and self.tabs.indexOf(home) >= 0:
            self.tabs.setCurrentWidget(home)
        if index >= 0:
            self._close_tab(self.tabs.indexOf(split))
        else:
            self._dispose(split)

    # ---- pinned sessions: side by side in the Pinned tab, or tabs ----
    # (Settings › Appearance › Sessions: "auto", "compact", "pinned")
    _ROOM = QSize(1600, 900)    # Auto: the grid from this much room up, in logical pixels
    _ROOM_SLACK = 48            # … and, once there, until it is this much less (a slot
    #                             dragged around the limit does not flip back and forth)
    _ROOM_SETTLE_MS = 300       # how long a change of the room must have settled

    def is_pinned(self, session) -> bool:
        """Whether *session* (a page widget) is pinned: in the Pinned tab, or, while
        there is no room for it, a tab that goes there when there is."""
        return any(session is pinned for pinned in self._pins)

    def can_pin(self, session) -> bool:
        """Whether toggle_pin(session) does something: it is an open session,
        and pinned already or one of at most four."""
        from .pinned_grid import MOST
        return self._can_be_pinned(session) and (self.is_pinned(session)
                                                 or len(self._pins) < MOST)

    def _can_be_pinned(self, page) -> bool:
        return (page is not None and hasattr(page, "close_session")
                and self.tabs.indexOf(page) >= 0 and not getattr(page, "_closed", False))

    def toggle_pin(self, session) -> bool:
        """Pin *session* (it joins the Pinned tab, or is remembered for when
        there is room for it), or unpin it (back to a tab of its own). A fifth
        one is refused, and why is said. Whether it is pinned after."""
        from . import split_view
        from .pinned_grid import MOST
        if not self._can_be_pinned(session):
            return False
        name = split_view.session_name(self, session)
        if self.is_pinned(session):
            self._pins.remove(session)
            if self._remembers_pins:
                side_by_side.forget([session])
            self._sync_pins()
            self._pins_changed(asked=True)
            self.log_panel.append(f"[OK] Unpinned '{name}'")
            return False
        if not self.can_pin(session):
            self.notify(f"'{name}' is not pinned: the Pinned tab holds {MOST} sessions, and "
                        f"{MOST} are pinned. Unpin one of them first.", "warn")
            return False
        self._pins.append(session)
        if self._remembers_pins:
            side_by_side.remember(session)
        if self._pins_side_by_side():
            # its pages are in its cell, not in the Split tab as well
            split_view.release_session(session)
            self._sync_pins()
            self._grid.reveal(session)
            self.log_panel.append(f"[OK] Pinned '{name}'")
        else:
            where = "NikShBridge's area here" if self.embedded else "the screen"
            why = ("Settings › Appearance › Sessions is Compact: pinned sessions are tabs."
                   if self._sessions_layout() == "compact" else
                   f"Pinned sessions are side by side when {where} has {self._ROOM.width()} × "
                   f"{self._ROOM.height()} of room; until then they are tabs.")
            self.notify(f"Pinned '{name}'. {why}", "info")
        self._pins_changed(asked=True)
        return True

    _remembers_pins = False              # the program's own window does (gui.app)

    def _back_to_its_place(self, session) -> None:
        """A session that was side by side with others when it was closed goes back there, in the order they had."""
        from .pinned_grid import MOST
        known, own = side_by_side.remembered(), side_by_side.key(session)
        if not own or own not in known or len(self._pins) >= MOST or not self._can_be_pinned(session) \
                or own in map(side_by_side.key, self._pins):
            return
        place = {key: at for at, key in enumerate(known)}
        self._pins.append(session)
        self._pins.sort(key=lambda page: place.get(side_by_side.key(page), len(place)))
        self._sync_pins()
        if self._in_grid(session):
            self._grid.reveal(session)
        self._pins_changed()

    def apply_sessions_layout(self) -> None:
        """Settings › Appearance › Sessions changed: follow it at once."""
        self._sync_pins()
        self._pins_changed()             # (the status bar names the setting)

    @staticmethod
    def _sessions_layout() -> str:
        from . import settings as _s
        value = _s.get("sessions_layout")
        return value if value in [v for v, _label in _s.SESSIONS_LAYOUTS] else "auto"

    def _in_grid(self, session) -> bool:
        return self._grid is not None and self._grid.cell(session) is not None

    def _room(self) -> QSize:
        """The room for sessions side by side, in logical pixels: the window's
        screen without its task bar, or, inside a host program, our own area."""
        if self.embedded:
            return self.size()
        screen = self.screen()
        return screen.availableGeometry().size() if screen is not None else self.size()

    def _pins_side_by_side(self) -> bool:
        """Whether pinned sessions show in the grid (else as tabs)."""
        layout = self._sessions_layout()
        if layout != "auto":
            return layout == "pinned"
        room, slack = self._room(), self._ROOM_SLACK if self._grid is not None else 0
        return (room.width() >= self._ROOM.width() - slack
                and room.height() >= self._ROOM.height() - slack)

    def _sync_pins(self, announce=True) -> None:
        """The pinned sessions in the Pinned tab, or in tabs of their own, as the
        setting and the room say. The session in front stays in front, and the
        keyboard where it was. *announce* False: the caller says what is in
        front (a session is closing)."""
        want = list(self._pins) if self._pins_side_by_side() else []
        grid = self._grid
        if (grid.sessions() if grid is not None else []) == want:
            return
        front = self.tabs.currentWidget()
        if not getattr(front, "is_split_tab", False):    # (the Split tab stays itself)
            front = self._session_in(front)
        stay = bool(want) and grid is not None and self.tabs.currentWidget() is grid
        focus = QApplication.focusWidget() or self.window().focusWidget()
        ours = focus is not None and self.isAncestorOf(focus)
        self._hosting, before = self, self._hosting      # what is in front is said once, after
        try:
            if want:
                if grid is None:
                    from .pinned_grid import PinnedGrid
                    grid = self._grid = PinnedGrid(self)
                    grid.set_compact(self._compact_ribbon)
                    self.tabs.insertTab(0, grid, self._page_icon(grid), grid.title())
                    self.tabs.set_tone(grid, "blue")
                grid.show_sessions(want)
            else:
                self._grid = None
                grid.show_sessions([])
            if self.tabs.indexOf(front) >= 0 and not stay:
                self.tabs.setCurrentWidget(front)
            if not want:
                self.tabs.removeTab(self.tabs.indexOf(grid))
                grid.setParent(None)
                grid.deleteLater()
        finally:
            self._hosting = before
        self._keep_focus(focus, ours)
        if announce:
            self._announce_if_changed()
        self._refresh_tab_icons()
        self._pins_changed()

    def _keep_focus(self, widget, ours) -> None:
        """The keyboard back to *widget*, which had it before sessions moved
        (terminals take it as they show), or, when that one was *ours* and does
        not show any more, to the session in front."""
        try:
            shows = widget is not None and widget.isVisible()
        except RuntimeError:             # (it is gone)
            shows = False
        if shows:
            widget.setFocus()
            return
        session = self._current_session_widget()
        if not ours or session is None:
            return
        if self._in_grid(session):
            self._grid.focus_session(session)
        else:
            (getattr(session, "term", None) or session).setFocus()

    def _drop_pin(self, session) -> None:
        """*session* is closing: its cell goes, and the others rearrange."""
        if self.is_pinned(session):
            self._pins.remove(session)
            self._sync_pins(announce=False)

    def _pins_changed(self, asked=False) -> None:
        """Say what is pinned: the status bar, the tabs' tooltips, the Pin buttons.
        *asked*: the user has just pinned or unpinned something."""
        count = len(self._pins)
        bar, said = self.statusBar(), self._pins_said
        if count and self._grid is not None:
            from . import settings as _s
            label = dict(_s.SESSIONS_LAYOUTS)[self._sessions_layout()]
            self._pins_said = (f"{count} session{'s' if count != 1 else ''} pinned · "
                               f"Settings › Appearance › Sessions: {label}")
            # over what it said before, or nothing: other news stays for its time
            if asked or bar.currentMessage() in ("", said):
                bar.showMessage(self._pins_said)
        elif said and bar.currentMessage() == said:
            bar.clearMessage()
        self._sync_pin_buttons()

    def shell_enabled(self, label: str, admin: bool = False) -> bool:
        """Whether *label* may be opened (as administrator): its action is enabled
        (a host locks the shells by their actions)."""
        actions = getattr(self, "_shell_actions", {}).get(label)
        if not actions:
            return True
        action = actions[1] if admin else actions[0]
        return action is not None and action.isEnabled()

    def _shell_actions_changed(self) -> None:
        if getattr(self, "_sessions_panel", None) is not None:
            self.refresh_sessions()

    def _sync_pin_buttons(self) -> None:
        """Each session's Pin button, where its page bar has one, and the
        tooltip of its tab: the unit, where it goes and when it opened (see
        labels.py), and for a pinned session while it is a tab, that."""
        from . import labels
        for session in self._all_sessions():
            pinned = self.is_pinned(session)
            setter = getattr(getattr(session, "page_bar", None), "set_pin_state", None)
            if callable(setter):
                # available with four pinned too: a click then says why not
                setter(self._can_be_pinned(session), pinned)
            described = getattr(session, "session", None)
            tip = [labels.hover(described, getattr(session, "opened_at", ""))
                   if isinstance(described, dict) else "",
                   "Pinned: side by side with the others when there is room"
                   if pinned and not self._in_grid(session) else ""]
            self.tabs.setTabToolTip(self.tabs.indexOf(session),
                                    "\n".join(part for part in tip if part))

    def _add_pin_action(self, menu, session) -> None:
        if not self._can_be_pinned(session):
            return
        if self.is_pinned(session):
            act = menu.addAction(glyphs.icon("pin", "amber"), "Unpin",
                                 lambda: self.toggle_pin(session))
            act.setToolTip("Back to a tab of its own")
        else:
            act = menu.addAction(glyphs.icon("pin", "amber"), "Pin",
                                 lambda: self.toggle_pin(session))
            act.setToolTip("Side by side with the other pinned sessions, up to four")

    # ---- the room for them: the screen, or a host's slot ----
    def _room_may_have_changed(self, *_args) -> None:
        """A resize, another screen, another resolution or scaling: look at the
        room again once it has settled."""
        if self._pins:
            self._room_timer.start()     # (again: from now)

    def _watch_room(self) -> None:
        """Hear of the window's screen changing, and of that screen's changes."""
        handle = self.windowHandle()
        if self.embedded or handle is None or handle is self._watched_window:
            return
        self._watched_window = handle
        handle.screenChanged.connect(self._on_screen_changed)
        self._watch_screen(handle.screen())

    def _on_screen_changed(self, screen) -> None:
        self._watch_screen(screen)
        self._room_may_have_changed()

    def _watch_screen(self, screen) -> None:
        names = ("availableGeometryChanged", "geometryChanged", "logicalDotsPerInchChanged")
        old, self._watched_screen = self._watched_screen, screen
        if old is screen:
            return
        for name in names:
            try:
                if old is not None:
                    getattr(old, name).disconnect(self._room_may_have_changed)
            except (RuntimeError, TypeError):    # (that screen was unplugged)
                pass
            if screen is not None:
                getattr(screen, name).connect(self._room_may_have_changed)

    def _show_log(self):
        """The toasts' Show log: the log dock, in front."""
        self._log_dock.show()
        self._log_dock.raise_()

    def toggle_split(self):
        """Split / unsplit: a Split tab with every open session's terminal side
        by side; with a Split tab open, it closes and every page goes back to
        its tab. The Start tab stays a tab, and the sessions in the Pinned tab
        stay there: they are side by side already (Add to split can still take
        a page of theirs)."""
        from . import split_view
        split = self._split_tab()
        if split is not None:
            self._close_split_tab(split)
            self.log_panel.append("[OK] Back to tabs: every page of the split is in its "
                                  "own tab again.")
            return
        entries = [(w, "Terminal") for w in self._all_sessions()
                   if split_view.ready(w, "Terminal") and not self._in_grid(w)]
        if not entries and self._grid is not None:
            self._grid.reveal(self._grid.current_session())
            self.notify("The open sessions are side by side in the Pinned tab. Add to split "
                        "(in a session's More) puts single pages of theirs in a Split tab.",
                        "info")
            return
        if not entries:
            QMessageBox.information(self, "Split", "Open one or more sessions first.")
            return
        self._open_split(entries)
        self.log_panel.append(f"[OK] Split: {len(entries)} session(s) side by side. "
                              f"✕ on a pane, or closing the Split tab, gives it back "
                              f"to its tab.")

    def show_settings(self):
        dlg = SettingsDialog(self)
        accepted = dlg.exec() == QDialog.Accepted
        dlg.deleteLater()               # a parented dialog is otherwise kept forever
        if accepted:
            from . import settings as settings_mod
            cfg = dlg.result_settings()
            settings_mod.save(cfg)              # what the dialog showed: written if changed
            problem = getattr(dlg, "jump_problem", None)
            if problem:
                self.log_panel.append(f"[WARN] The jump host was not changed: {problem}")
            kept = getattr(dlg, "jump_notes", None)
            if kept:
                self.log_panel.append(
                    "[WARN] These sessions keep the old jump password with a jump "
                    "host written differently from the one in Settings — edit them "
                    "if it is the same machine: " + ", ".join(kept))
            name = theme.current_name()
            self.apply_theme(name)              # full immediate update everywhere
            self.apply_sessions_layout()
            self._follow_parts()
            self.refresh_sessions()
            self.log_panel.append(f"[OK] Settings saved — theme: {name}")

    def _dispose(self, w):
        """Shut a tab's widget down and DELETE it. Removing the tab only hides the
        page: every session ever closed used to stay alive until exit, with its
        whole scrollback (16 KB a line) and its timers."""
        if w is None:
            return
        if getattr(w, "is_split_tab", False):
            w.give_back_all()            # every page back to its tab; no session closes
            w.setParent(None)
            w.deleteLater()
            return
        try:
            if hasattr(w, "close_session"):
                from . import split_view
                split_view.release_session(w)    # its panes go: the split rearranges
                w.close_session()
        except Exception as exc:
            self.log_panel.append(f"[WARN] closing a tab: {type(exc).__name__}: {exc}")
        if w is self._start_tab:
            self._start_tab = None
        self._states.pop(w, None)
        w.setParent(None)
        w.deleteLater()
        self._update_summary()
        if hasattr(w, "close_session"):
            self.session_closed.emit(w)
            self.refresh_sessions()      # off Open now

    def _close_tab(self, index, force=False):
        """Close the tab at *index*. While the host has the window watch only (a test runs) the user closes no session
        (*force*: the window or the host closes it)."""
        w = self.tabs.widget(index)
        if getattr(w, "is_pinned_tab", False):
            self._unpin_all()
            return
        if not force and hasattr(w, "close_session"):
            from .holds import HOLDS
            why = HOLDS.closing_refusal()
            if why:
                self.notify(f"Not closed: {why}", "warn")
                return
        if hasattr(w, "close_session"):
            # its panes leave the Split tab first: removing the tab could bring
            # the Split tab to the front still showing them (announced as current)
            from . import split_view
            split_view.release_session(w)
            self._drop_pin(w)            # and it leaves the Pinned tab
            index = self.tabs.indexOf(w)
        if index >= 0:
            self.tabs.removeTab(index)
        self._dispose(w)
        self._announce_if_changed()

    def _unpin_all(self):
        """The Pinned tab closes: every session is in a tab of its own again."""
        if self._remembers_pins:
            side_by_side.forget(self._pins)
        self._pins = []
        self._sync_pins()
        self._pins_changed()
        self.log_panel.append("[OK] Unpinned: every session is in its own tab again.")

    def _close_session_widget(self, w, force=True):
        """Close a session (its pages in the Split tab go with it). *force* False: as the user asks it (see _close_tab)."""
        index = self.tabs.indexOf(w)
        if index >= 0:
            self._close_tab(index, force=force)

    def _close_current_tab(self):
        """Ctrl+W: the tab in front (the Split or the Pinned tab: it closes, its
        sessions stay open in their tabs)."""
        i = self.tabs.currentIndex()
        if i >= 0:
            self._close_tab(i)

    def show_about(self):
        from .about import about_box
        box = about_box(self)
        try:
            box.exec()
        finally:
            box.deleteLater()

    def _open_docs(self):
        import webbrowser
        webbrowser.open("https://pypi.org/project/nikshbridge/")

    def showEvent(self, event):
        super().showEvent(event)
        self._watch_room()
        self._room_may_have_changed()
        # Re-assert the icon after the window is shown so the Windows TASKBAR uses
        # it (when launched from source via pythonw there's no embedded exe icon,
        # and the taskbar otherwise falls back to the python feather).
        if not getattr(self, "_taskbar_icon_set", False):
            self._taskbar_icon_set = True
            note = getattr(self, "_version_note", None)
            if note is not None:         # (a moment after the start: the window is there first)
                qtutil.single_shot(3000, self, note.start)
            try:
                self._apply_app_icon()       # current theme's icon variant
            except Exception:
                pass

    def _all_sessions(self):
        """Every live session widget, in the order of their tabs. A session whose
        pages are in the Split tab keeps its own tab, so it is here too."""
        widgets = [self.tabs.widget(i) for i in range(self.tabs.count())]
        # only real sessions (the Start and Split tabs have no close_session)
        return [w for w in widgets if w is not None and hasattr(w, "close_session")]

    def stop_background_work(self):
        """Workers this window started must not be destroyed while running, and
        its polling timer must not outlive the window."""
        self.watch_devices(False)
        qtutil.close_jobs(self._jobs)
        for thread in list(getattr(self, "_remote_installs", ())) + [
                getattr(self, "_update_thread", None)]:
            qtutil.park_thread(thread)
        self._stop_sshd_poll()
        self._room_timer.stop()
        retry = getattr(self, "_store_retry", None)
        if retry is not None:
            retry.stop()

    def adb_pause(self):
        """The pause of the ADB part for a host program (adb.gui.host_pause), made at the first ask."""
        pauser = getattr(self, "_adb_pause", None)
        if pauser is None:
            from ..adb.gui.host_pause import AdbPause
            pauser = self._adb_pause = AdbPause(self, watch_of=lambda: getattr(self, "_devices", None),
                                                log=self.log_panel.append)
        return pauser

    def shut_down(self):
        """Close every session and stop all background work: no questions, no
        waiting, and the application keeps running. Safe to call twice. What was
        asked before and comes after (a click queued for later) opens nothing."""
        self._is_shut = True
        pop = getattr(self, "_sessions_pop", None)
        if pop is not None:                      # (its hiding while the window goes must not call the window back)
            try:
                pop.folded.disconnect()
            except (RuntimeError, TypeError):
                pass
            pop.hide()
        note = getattr(self, "_version_note", None)
        if note is not None:
            note.close_jobs()
        pauser = getattr(self, "_adb_pause", None)
        if pauser is not None:
            pauser.close()               # (the gate opens: nothing stays paused after the window)
        for w in self._all_sessions():
            self._close_session_widget(w)
        for split in self._split_tabs():     # (one that held no session's page)
            self._close_split_tab(split)
        self._follow_split_focus(False)
        self.stop_background_work()

    @staticmethod
    def _device_serial(page, described) -> str:
        handler = getattr(page, "handler", None)
        return (getattr(handler, "serial", None) if handler is not None else None) or described.get("serial") or ""

    def _device_address(self, page, described) -> str:
        """An ADB session's device: its serial, or its address in the network (and the PC that shares it)."""
        address = self._device_serial(page, described)
        if not address and described.get("host"):
            address = f"{described['host']}:{described.get('port') or 5555}"
        if described.get("server_host"):
            address += f" via {described['server_host']}"
        return address or "the only device"

    def _device_work(self, page, name) -> list:
        """What still runs for an ADB session's device (adb.gui.busy): a recording, a file copy, an app install."""
        import sys
        busy = sys.modules.get("nikshbridge.adb.gui.busy")
        if busy is None:
            return []
        serial = self._device_serial(page, getattr(page, "session", None) or {})
        try:
            found = busy.current()
        except Exception:
            return []
        return [f"{name}, {_DEVICE_WORK.get(entry.get('kind'), str(entry.get('kind')) + ' runs')}"
                for entry in found if serial and entry.get("serial") == serial]

    def session_rows(self) -> list:
        """Each open session as the close question names it: its tab's name,
        kind, address, state now and what still runs in it, a line each:
        ``copies`` (an ADB device's work - a recording, a file copy, an app install - and the Files pages' copies),
        ``commands`` (a program its local shell started; what a source in ``command_sources`` names, such as a host's
        ``run``) and ``busy``, both together. A command typed into an SSH, serial or ADB terminal cannot be known and is
        not named."""
        rows = []
        for page in self._all_sessions():
            described = getattr(page, "session", None) or {}
            index = self.tabs.indexOf(page)
            name = self.tabs.tabText(index) if index >= 0 else described.get("name", "")
            kind = self._page_kind(page)
            if kind in ("ssh", "serial-ssh", "adb") or (kind == "serial" and described):
                state = {"ok": "connected", "busy": "connecting",
                         "down": "disconnected"}.get(self._states.get(page), "connecting")
                if getattr(page, "_reconnecting", False):
                    state = "waiting for the device" if kind == "adb" else "reconnecting"
                elif kind == "serial" and state == "connected":
                    state = "open"
            else:
                state = "open"
            if kind == "ssh":
                port = described.get("port") or 22
                where = described.get("host", "")
                if described.get("user"):
                    where = f"{described['user']}@{where}"
                address = where if int(port) == 22 else f"{where}:{port}"
            elif kind in ("serial", "serial-ssh"):
                address = f"{described.get('device', '')} · {described.get('baud', '')} baud"
                if kind == "serial-ssh":
                    address += f" on {described.get('host', '')}"
            elif kind == "adb":
                address = self._device_address(page, described)
            else:
                address = "this PC"
            copies = self._device_work(page, name) if kind == "adb" else []
            for browser in [getattr(page, "sftp_page", None)] + list(getattr(page, "_more_files", [])):
                lines = getattr(browser, "transfers_now", None)
                if callable(lines):
                    copies += [f"{name}, Files: {line}" for line in lines()]
            commands = []
            programs = getattr(page, "programs_now", None)
            if callable(programs):
                commands += [f"{name}, {program}" for program in programs()]
            for source in self.command_sources:
                try:
                    commands += [f"{name}, {what}" for what in source(page)]
                except Exception:        # (one source's fault leaves the rest)
                    pass
            rows.append({"name": name, "kind": _KIND_WORDS.get(kind, "Local shell"),
                         "address": address, "now": state, "busy": copies + commands,
                         "copies": copies, "commands": commands, "page": page})
        return rows

    def closeEvent(self, event):
        if self.embedded:               # the host owns the process and the decision
            self.shut_down()
            event.accept()
            return
        sessions = self._all_sessions()
        if not ask_before_closing(self, "Quit NikShBridge", self.session_rows()):
            event.ignore()
            return
        # close EVERY session (serial / ssh / local each release their own port,
        # connection or shell and stop their reader/worker threads in close_session).
        for w in sessions:
            try:
                if hasattr(w, "close_session"):
                    w.close_session()
            except Exception:
                pass
        self.stop_background_work()
        if "nikshbridge.adb.gui.session" in sys.modules:
            from ..adb.gui.session import finish
            finish(self)                    # recordings on their way here, and adb's server if the settings say so
        # close_session hands the slow part (releasing a remote COM port,
        # disconnecting) to background threads so tabs close instantly;
        # give those a moment to finish, or the remote port stays locked.
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            qtutil.wait_for_work()           # (a long session that is being saved)
            qtutil.wait_for_teardowns(6.0)
        finally:
            QApplication.restoreOverrideCursor()
        super().closeEvent(event)
        # make sure nothing keeps the process alive (orphaned Qt threads, etc.)
        try:
            QApplication.quit()
        except Exception:
            pass


def _address(session) -> str:
    """A network device's address as adb lists it."""
    host, port = session["host"], session.get("port") or 5555
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _is_device(session, serial) -> bool:
    """Whether the ADB session *session* is the device adb lists here as *serial* (its serial number, or its address)."""
    if session.get("type") != "adb" or session.get("server_host") or not serial:
        return False
    if session.get("host"):
        return serial == _address(session)
    return session.get("serial") == serial


def quick_connect_fields(text: str, offered=("local", "adb", "ssh", "serial")) -> dict:
    """What Quick connect's text says, as new_session()'s arguments: a COM port
    (COM3, /dev/ttyUSB0) is a serial session; anything else user@host[:port]."""
    import re
    t = (text or "").strip()
    if re.fullmatch(r"(?i)com\d+", t):
        return {"prefer_type": "serial", "prefill_device": t.upper()}
    if t.startswith("/dev/"):
        return {"prefer_type": "serial", "prefill_device": t}
    device = re.fullmatch(r"(\d{1,3}(?:\.\d{1,3}){3}):(\d{4,5})", t)
    if device and (5555 <= int(device[2]) <= 5585 or 30000 <= int(device[2]) < 65536):      # the ports of adb over a network
        return {"prefer_type": "adb", "prefill_host": device[1], "prefill_port": int(device[2])}
    if "ssh" not in offered and "adb" in offered:        # (an address can only be a device's then)
        host, _, port = t.partition(":")
        return dict({"prefer_type": "adb", "prefill_host": host}, **({"prefill_port": int(port)} if port.isdigit() else {}))
    fields = {"prefer_type": "ssh"}
    if "@" in t:
        user, t = t.rsplit("@", 1)
        if user:
            fields["prefill_user"] = user
    match = re.fullmatch(r"([^:\s]+):(\d{1,5})", t)
    if match and 0 < int(match.group(2)) < 65536:
        t = match.group(1)
        fields["prefill_port"] = int(match.group(2))
    if t:
        fields["prefill_host"] = t
    return fields


class _Where(QLabel):
    """The status bar's left: "Connected", the session's name and its address. A message of the status bar covers it while it shows."""

    def set_state(self, words, name, address, state):
        from html import escape
        colour = glyphs.tone_color({"ok": "green", "busy": "amber", "down": "red"}.get(state, "dim"))
        self.setContentsMargins(6, 0, 0, 0)
        self.setText(f'<span style="color:{colour}">{words}</span>&nbsp; {escape(name)}' + (f" · {escape(address)}" if address and address != name else "")
                     if words else "")
        self.setVisible(bool(words))


class _Chip(QToolButton):
    """A chip in the status bar: a coloured dot and a few words. *gives_way*: it never holds the window wide (the version, the
    devices): in a narrow window its words are shortened, then left out; wide again, they are whole."""

    def __init__(self, text, state="dim", tip="", parent=None, gives_way=False):
        super().__init__(parent)
        self.setObjectName("statusChip")
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(8, 8))
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setFixedHeight(18)
        self.gives_way = gives_way
        self.full_text, self._whole = "", None
        if gives_way:                        # (a tool button is Fixed: its layout would take the whole width as the least)
            self.setSizePolicy(QSizePolicy.Preferred, self.sizePolicy().verticalPolicy())
        self.set_state(text, state)

    def set_state(self, text, state="dim"):
        self.full_text = text
        self.setText(text)
        self.setIcon(_dot_icon(state))
        self.setProperty("state", state)
        if self.gives_way:
            self._whole = None
            self.updateGeometry()
            self._fit()

    def sizeHint(self):
        if not self.gives_way:
            return super().sizeHint()
        if self._whole is None:              # (measured with the whole words, not the shortened ones shown)
            shown = self.text()
            self.blockSignals(True)
            QToolButton.setText(self, self.full_text)
            self._whole = super().sizeHint()
            QToolButton.setText(self, shown)
            self.blockSignals(False)
        return self._whole

    def minimumSizeHint(self):
        return QSize(0, self.sizeHint().height()) if self.gives_way else super().minimumSizeHint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.gives_way:
            self._fit()

    def _fit(self) -> None:
        whole = self.sizeHint().width()
        if self.width() >= whole:
            text = self.full_text
        else:
            room = self.width() - (whole - self.fontMetrics().horizontalAdvance(self.full_text))
            text = self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, room) if room > 12 else ""
        if text != self.text():
            QToolButton.setText(self, text)


def _dot_icon(state):
    from PySide6.QtGui import QColor, QPainter, QPixmap
    pix = QPixmap(16, 16)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    color = glyphs.STATE_COLORS.get(state) or glyphs.tone_color("dim")
    painter.setBrush(QColor(color))
    painter.drawEllipse(1, 1, 14, 14)
    painter.end()
    return QIcon(pix)


class _MenuRow(QWidget):
    """A row of the New menu: the action's icon, its name and, under it in
    grey, what it is; its shortcut on the right. Click, Enter or Space runs it."""

    def __init__(self, action, menu):
        super().__init__()
        self.setObjectName("menuRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self._action, self._menu = action, menu
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 5, 12, 5)
        row.setSpacing(10)
        icon = QToolButton()
        icon.setObjectName("menuRowIcon")
        icon.setIcon(action.icon())
        icon.setIconSize(QSize(17, 17))
        icon.setAutoRaise(True)
        icon.setAttribute(Qt.WA_TransparentForMouseEvents)
        icon.setFocusPolicy(Qt.NoFocus)
        row.addWidget(icon)
        words = QVBoxLayout()
        words.setSpacing(0)
        title = QLabel(action.text())
        title.setObjectName("menuRowTitle")
        words.addWidget(title)
        if action.toolTip() and action.toolTip() != action.text():
            line = QLabel(action.toolTip())
            line.setObjectName("menuRowText")
            words.addWidget(line)
        row.addLayout(words, 1)
        keys = action.shortcut().toString(QKeySequence.NativeText)
        if keys:
            key = QLabel(keys)
            key.setObjectName("menuRowKey")
            row.addWidget(key)
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setMinimumWidth(360)

    def _run(self):
        self._menu.hide()
        self._action.trigger()

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt API
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self._run()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self._run()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event):  # noqa: N802 - Qt API
        self.setFocus(Qt.MouseFocusReason)   # mouse and keyboard mark the same row
        super().enterEvent(event)


class _RowAction(QWidgetAction):
    """Holds a _MenuRow in the New menu, shown and enabled as its action is."""

    def __init__(self, action, row, parent):
        super().__init__(parent)
        self.source = action
        self.setDefaultWidget(row)
        action.changed.connect(self._follow)
        self._follow()

    def _follow(self):
        self.setVisible(self.source.isVisible())
        self.setEnabled(self.source.isEnabled())

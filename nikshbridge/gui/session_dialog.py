"""Dialog to create / edit a saved session (SSH / Serial).

Designed to be self-explanatory: every field has a tooltip and each group has a
one-line description so a first-time user knows exactly what to type and when.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLineEdit, QSpinBox, QComboBox, QCheckBox,
                               QDialogButtonBox, QGroupBox, QLabel, QRadioButton,
                               QButtonGroup, QCompleter, QScrollArea, QWidget,
                               QPushButton, QMessageBox, QFileDialog, QToolButton)

from . import glyphs, qtutil
from .sessions import SessionStore
from .. import kinds
from ..kinds.forms import AdbForm, ConsoleForm
from .widgets import HostCombo


class _PortScanThread(QThread):
    """Connect over SSH and list the remote host's serial ports (off the UI
    thread so the dialog never freezes during the scan)."""
    done = Signal(list)
    fail = Signal(str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def run(self):
        from ..ssh.core import SSHHandler
        from ..results import OperationResult
        h = None
        try:
            h = SSHHandler(self.cfg, safe=True)
            res = h.connect()
            if isinstance(res, OperationResult) and not res.success:
                self.fail.emit(str(res.error)); return
            r = h.remote_serial_ports()
            ports = r.value if isinstance(r, OperationResult) else r
            self.done.emit(list(ports or []))
        except Exception as exc:
            self.fail.emit(f"{type(exc).__name__}: {exc}")
        finally:
            if h is not None:
                try:
                    h.disconnect()
                except Exception:
                    pass


def _hint(text: str) -> QLabel:
    """A description line under a group title, in the theme's secondary text
    (QLabel#mutedHint: readable on every theme, and the host's own label
    colour when the host's look is kept)."""
    lab = QLabel(text)
    lab.setObjectName("mutedHint")
    lab.setWordWrap(True)
    return lab


# The icons a session can have, with a name each (the list shows both)
_ICONS = (("🖥", "Computer"), ("🐧", "Linux"), ("🪟", "Windows"), ("🖧", "Network"),
          ("🔌", "Plug"), ("📟", "Device"), ("🤖", "Robot"), ("🚗", "Car"),
          ("🛰", "Satellite"), ("📡", "Antenna"), ("⚙", "Gear"), ("🔧", "Tool"),
          ("🧪", "Test"), ("🟢", "Green"), ("🔵", "Blue"), ("🟣", "Purple"),
          ("🟠", "Orange"), ("🔴", "Red"))


class _IconChoice(QComboBox):
    """The session's icon: each emoji large, with its name in the list."""

    def __init__(self):
        super().__init__()
        self.setObjectName("iconChoice")
        self.addItem(glyphs.icon("palette", "dim"), "")
        self.setItemData(0, "The icon of its kind", Qt.ToolTipRole)
        for emo, name in _ICONS:
            self.addItem(emo, emo)
            self.setItemData(self.count() - 1, name, Qt.ToolTipRole)
        font = self.font()               # (a host's look kept: no stylesheet)
        font.setPointSizeF(max(font.pointSizeF(), 9.0) * 1.5)
        self.setFont(font)
        self.setMinimumWidth(84)


class SessionDialog(QDialog):
    def __init__(self, parent=None, existing: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit session" if existing else "New session")
        self.setMinimumWidth(720)

        # The body scrolls ONLY if the dialog gets capped by the screen height
        # (e.g. RDP fields shown on a short screen). Normally it fits and shows
        # no scrollbar. The OK/Cancel buttons live OUTSIDE the scroll area, so
        # they're always visible at the bottom — never pushed off-screen.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._head = self._header(bool(existing))
        outer.addWidget(self._head)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._body = QWidget()
        lay = QVBoxLayout(self._body)
        lay.setContentsMargins(16, 12, 16, 8)
        lay.setSpacing(10)
        self._scroll.setWidget(self._body)
        middle = QHBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        column = QWidget()
        column.setObjectName("kindColumn")
        column.setAttribute(Qt.WA_StyledBackground, True)
        self._kinds = QVBoxLayout(column)
        self._kinds.setContentsMargins(8, 10, 8, 10)
        self._kinds.setSpacing(3)
        middle.addWidget(column)
        middle.addWidget(self._scroll, 1)
        outer.addLayout(middle, 1)

        from . import theme

        # --- name + icon + quick commands (the "Session" group, last) ---
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("named after what it opens")
        self.name.setToolTip("A label for this saved session — shown in the Sessions panel. "
                             "Leave blank and it's named after the host (or COM port).")
        self.icon = _IconChoice()
        self.icon.setToolTip("Pick an icon for this session (shown in the Sessions panel and on its tab).")
        name_row = QHBoxLayout(); name_row.setContentsMargins(0, 0, 0, 0)
        name_row.addWidget(self.name, 1); name_row.addWidget(self.icon)
        name_w = QWidget(); name_w.setLayout(name_row)
        form.addRow("Name and icon", name_w)
        self.quick_cmds = QLineEdit()
        self.quick_cmds.setPlaceholderText("comma-separated, e.g.  mount -uw /mnt, reset, ls -l")
        self.quick_cmds.setToolTip("One-click command buttons shown above the terminal "
                                   "(SSH and serial). Comma-separated. Leave blank for "
                                   "the SSH defaults (slog2info, journalctl, dmesg, ls, ps).")
        form.addRow("Quick commands", self.quick_cmds)
        self.log_cmd = QLineEdit()
        self.log_cmd.setPlaceholderText("optional, e.g.  tail -F /var/log/app.log")
        self.log_cmd.setToolTip("This session's own command for the Logs page, offered "
                                "first there. Leave blank to pick one of the target's "
                                "logs on the page.")
        form.addRow("Log command", self.log_cmd)
        self._session_form = form
        session_box = QGroupBox("Session")
        QVBoxLayout(session_box).addLayout(form)

        # --- the kinds, down the left side ---
        self.rb = {}
        self._grp = QButtonGroup(self)
        wanted = (existing or {}).get("type", "ssh") if existing else None
        for kind in kinds.ALL:
            button = QRadioButton(kind.name, self)       # (shown without a parent it is a window of its own for a moment)
            button.setObjectName("kindRow")
            button.setIcon(glyphs.icon(kind.glyph, kind.tone))
            button.setIconSize(QSize(22, 22))
            button.setAccessibleName(kind.name)
            button.setAccessibleDescription(kind.line)
            button.setToolTip(kind.line)
            button.setCursor(Qt.PointingHandCursor)
            # a saved session keeps its kind; a kind whose part is off is not offered
            offered = kind.key == wanted if existing else kind in kinds.shown()
            button.setVisible(offered)
            self.rb[kind.key] = button
            self._grp.addButton(button)
            self._kinds.addWidget(button)    # connected and checked AFTER the field groups exist
        self._kinds.addStretch(1)
        self._offered = [k for k in self.rb if not self.rb[k].isHidden()]

        self.console_form = ConsoleForm()
        lay.addWidget(self.console_form)
        self.adb_form = AdbForm()
        self.adb_form.changed.connect(self._refit_later)
        self.adb_form.opened.connect(self.accept)            # (a device double-clicked in its list)
        lay.addWidget(self.adb_form)

        # --- SSH group ---
        self.ssh_box = QGroupBox("SSH")
        sv = QVBoxLayout(self.ssh_box)
        self.ssh_hint = _hint("The machine you want a shell on. For a QNX/Linux "
                              "target reached directly from your laptop, fill this in.")
        sv.addWidget(self.ssh_hint)
        sf = QFormLayout()
        self._ssh_form = sf
        sv.addLayout(sf)
        self.host = HostCombo(); self.host.setPlaceholderText("IP address, e.g. 192.168.1.50")
        self.host.setToolTip("IP address of the target machine — or pick a saved machine.")
        self.port = QSpinBox(); self.port.setRange(1, 65535); self.port.setValue(22)
        self.port.setToolTip("SSH port (22 unless changed).")
        self.user = QLineEdit(); self.user.setPlaceholderText("login user, e.g. root")
        self.user.setToolTip("Username to log in as.")
        self.domain = QLineEdit()        # kept (hidden) for storage compatibility
        self.password = QLineEdit(); self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("leave blank if the target needs no password / uses keys")
        self.password.setToolTip("Password for the target. Leave it blank to log in "
                                 "with an SSH key (the key file below, your SSH agent, "
                                 "or the keys in ~/.ssh) or to a no-password lab "
                                 "target. For an encrypted key file, put the key's "
                                 "passphrase here.")
        theme.attach_eye(self.password)
        # private key (optional). Without one, a blank password still tries the
        # SSH agent and the default keys in ~/.ssh.
        self.key_file = QLineEdit()
        self.key_file.setPlaceholderText("optional — private key file, e.g. ~/.ssh/id_ed25519")
        self.key_file.setToolTip("Private key to log in with. Leave blank to use "
                                 "your SSH agent / the default keys in ~/.ssh.")
        key_browse = QPushButton("Browse…"); key_browse.setProperty("role", "ghost")
        key_browse.clicked.connect(self._browse_key)
        key_row = QHBoxLayout(); key_row.setContentsMargins(0, 0, 0, 0)
        key_row.addWidget(self.key_file, 1); key_row.addWidget(key_browse)
        key_w = QWidget(); key_w.setLayout(key_row)
        for label, w in (("Host", self.host), ("Port", self.port),
                         ("User", self.user), ("Password", self.password),
                         ("Key file", key_w)):
            sf.addRow(label, w)

        self.ignore = QCheckBox("Ignore host key (lab / embedded)")
        self.ignore.setToolTip("Don't verify the SSH host key. Convenient for devices "
                               "that get re-imaged often.")
        self.ignore.setChecked(True)
        self.legacy = QCheckBox("Enable legacy algorithms (old ECUs)")
        self.legacy.setToolTip("Allow old ciphers/kex some embedded SSH servers need.")
        sv.addWidget(self.ignore); sv.addWidget(self.legacy)

        # jump host: ticking the box reveals the RDP details group right below.
        self.use_jump = QCheckBox("Connect through a jump host (RDP machine)")
        self.use_jump.setToolTip("Tunnel through an intermediate machine first — e.g. your "
                                 "laptop → RDP Windows box → the target. Defaults come from Settings.")
        self.use_jump.toggled.connect(self._sync_jump)
        sv.addWidget(self.use_jump)
        lay.addWidget(self.ssh_box)

        # --- RDP / jump-host details (hidden until 'use jump host' is ticked) ---
        self.jump_group = QGroupBox("RDP / jump host")
        jv = QVBoxLayout(self.jump_group)
        jv.addWidget(_hint("The intermediate machine NikShBridge logs into first, then "
                           "hops to the target from there. Pre-filled from "
                           "Settings → Jump host."))
        jf = QFormLayout(); jv.addLayout(jf)
        self.jhost = HostCombo(); self.jhost.setPlaceholderText("jump host / RDP machine name or IP")
        self.jport = QSpinBox(); self.jport.setRange(1, 65535); self.jport.setValue(22)
        self.jport.setToolTip("SSH port of the jump host (22 unless changed).")
        self.juser = QLineEdit(); self.juser.setPlaceholderText("jump user (e.g. your Windows login)")
        self.jdomain = QLineEdit(); self.jdomain.setPlaceholderText("Windows domain (optional)")
        self.jpass = QLineEdit(); self.jpass.setEchoMode(QLineEdit.Password)
        theme.attach_eye(self.jpass)
        for label, w in (("Jump host", self.jhost), ("Jump port", self.jport),
                         ("Jump user", self.juser),
                         ("Jump domain", self.jdomain), ("Jump password", self.jpass)):
            jf.addRow(label, w)
        self.jump_group.setVisible(False)
        lay.addWidget(self.jump_group)

        # --- Serial group ---
        self.ser_box = QGroupBox("Serial")
        rv = QVBoxLayout(self.ser_box)
        rv.addWidget(_hint("Pick the port and baud rate of the debug board.\n"
                           "Console output streams into the terminal; click in it "
                           "and type to write to the port."))
        rf = QFormLayout(); rv.addLayout(rf)
        self.device = QComboBox(); self.device.setEditable(True)
        self.device.setToolTip("Serial device — e.g. COM6 on Windows or /dev/ser1 on QNX/Linux.")
        try:
            from ..ssh.engine.serial_handler import list_serial_ports
            ports = [p["device"] for p in list_serial_ports()]
        except Exception:
            ports = []
        self.device.addItems(ports or ["COM1", "COM3", "COM5", "COM6", "/dev/ser1", "/dev/ttyUSB0"])
        # device dropdown + a "Scan" button that lists the available ports
        self.scan_btn = QPushButton("🔍 Scan ports")
        self.scan_btn.setProperty("role", "ghost")
        self.scan_btn.setToolTip("List the serial ports that actually exist. With "
                                 "'reach it over SSH' ticked this scans the REMOTE "
                                 "(RDP) machine; otherwise it scans this PC.")
        self.scan_btn.clicked.connect(self._scan_ports)
        dev_row = QHBoxLayout(); dev_row.setContentsMargins(0, 0, 0, 0)
        dev_row.addWidget(self.device, 1); dev_row.addWidget(self.scan_btn)
        dev_w = QWidget(); dev_w.setLayout(dev_row)
        self.baud = QComboBox(); self.baud.setEditable(True)
        self.baud.setToolTip("Baud rate the board uses (115200 is the common default).")
        self.baud.addItems(["9600", "19200", "38400", "57600", "115200",
                            "230400", "460800", "921600"])
        try:
            from . import settings as _s
            self.baud.setCurrentText(str(_s.get("default_baud") or 115200))
        except Exception:
            self.baud.setCurrentText("115200")
        rf.addRow("Device / port", dev_w)
        rf.addRow("Baud", self.baud)
        self.scan_status = QLabel("")
        self.scan_status.setWordWrap(True)
        self.scan_status.setObjectName("mutedHint")
        rv.addWidget(self.scan_status)
        self.ser_via_ssh = QCheckBox("Port is on the RDP machine (connect to it remotely)")
        self.ser_via_ssh.setToolTip("Tick this when the COM port is plugged into the "
                                    "Windows RDP machine. Fill the RDP machine's details "
                                    "above; NikShBridge reaches its port over SSH.")
        self.ser_via_ssh.toggled.connect(lambda *_: self._toggle(self._type()))
        rv.addWidget(self.ser_via_ssh)
        self.ser_ssh_hint = _hint("With this on, the section above asks for the RDP "
                                  "machine — NikShBridge logs into it over SSH and reads "
                                  "the COM port there. Use ‘Scan remote’ to list its ports.")
        rv.addWidget(self.ser_ssh_hint)
        lay.addWidget(self.ser_box)
        lay.addWidget(session_box)
        lay.addStretch(1)

        self.pin = QCheckBox("Pin it to the start page")
        self.pin.setToolTip("Pinned sessions are on the start page and first in the list")
        form.addRow("", self.pin)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.opens = not existing            # whether the session is opened when the dialog ends well
        btns.button(QDialogButtonBox.Ok).setText("Save" if existing else "Open")
        self.save_only = None
        if not existing:
            self.save_only = btns.addButton("Save only", QDialogButtonBox.ActionRole)
            self.save_only.setToolTip("Into the list, without opening it")
            self.save_only.setProperty("role", "ghost")
            self.save_only.clicked.connect(self._accept_saved_only)
        btns.button(QDialogButtonBox.Cancel).setProperty("role", "ghost")
        btns.setStyleSheet("QDialogButtonBox { button-layout: 3; }")     # Cancel, Save only, Open
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        btns.setContentsMargins(16, 10, 16, 14)
        self._btns = btns
        outer.addWidget(btns)            # outside the scroll area → always visible

        # now the field groups exist — safe to react to type changes
        for b in self.rb.values():
            b.toggled.connect(lambda on: on and self._toggle(self._type()))

        self._add_completers()
        if existing:
            self._load(existing)
        else:
            first = next((k for k in ("ssh", "adb", "local") if k in self._offered), "local")
            self.rb[first].setChecked(True)
        self._prefill_jump_defaults()
        self._toggle(self._type())

    def _prefill_jump_defaults(self):
        """Fill jump fields from the shared Settings values if empty."""
        from . import settings as s
        shared = s.shared_jump()         # as saved now, like its password
        if not self.jhost.text():
            self.jhost.setText(shared["host"])
        if not self.juser.text():
            self.juser.setText(shared["user"])
        if not self.jdomain.text():
            self.jdomain.setText(shared["domain"])
        # Not the password itself: put in the field, it was saved as this
        # session's own copy (even with the jump host off), and those copies went
        # stale when the shared one changed. Empty means "the one in Settings" —
        # for the jump host and user in Settings only: any other has its own.
        self._shared_jump = shared
        self.jhost.editTextChanged.connect(self._sync_jump_hint)
        self.juser.textChanged.connect(self._sync_jump_hint)
        self._sync_jump_hint()

    def _sync_jump_hint(self, *_):
        from .sessions import uses_shared_jump
        shared = self._shared_jump
        if shared["password"] and uses_shared_jump(
                {"jhost": self.jhost.text(), "juser": self.juser.text()}, shared):
            self.jpass.setPlaceholderText("the jump password from Settings")
            self.jpass.setToolTip("Leave empty to use the jump password from Settings "
                                  "(it follows when that one changes). Type one only "
                                  "if this session needs a different one.")
        else:
            self.jpass.setPlaceholderText("none: a key or agent login")
            self.jpass.setToolTip("This jump host and user are not the ones in Settings, "
                                  "so its password is not used here: type this jump "
                                  "host's own, or leave it empty for a key or agent login.")

    def _browse_key(self):
        start = os.path.join(os.path.expanduser("~"), ".ssh")
        path, _ = QFileDialog.getOpenFileName(
            self, "Private key file", start if os.path.isdir(start) else "")
        if path:
            self.key_file.setText(path)

    def _accept_saved_only(self):
        self.opens = False
        self.accept()
        self.opens = self.result() != QDialog.Accepted      # refused: the next try is Open's again

    def _refit_later(self):
        qtutil.single_shot(0, self, self._refit)

    def done(self, result):
        self.adb_form.end()
        # A remote port scan may still be running. Park it so closing the dialog
        # neither waits for it nor destroys its thread mid-run, and its late
        # result is not delivered to a dialog that is gone.
        qtutil.park_thread(getattr(self, "_scan", None))
        super().done(result)

    def accept(self):
        # warn if "via jump host" is on but no jump host is configured anywhere.
        # Jump host is offered for plain SSH sessions only (the checkbox is hidden
        # otherwise), so don't warn for serial sessions where it isn't shown.
        form = {"local": self.console_form, "adb": self.adb_form}.get(self._type())
        problem = form.problem() if form is not None else ""
        if self._type() == "ssh" and not self.host.text().strip():
            problem = "Enter the machine's name or address."
        if problem:
            QMessageBox.warning(self, "Something is missing", problem)
            return
        uses_jump = self._type() == "ssh"
        if uses_jump and self.use_jump.isChecked() and not self.jhost.text().strip():

            QMessageBox.warning(
                self, "Jump host not set",
                "‘Connect through a jump host’ is enabled but no jump host is "
                "configured.\n\nFill the jump fields here, or set them once in "
                "Settings → Jump host (RDP machine).")
            return
        # gentle nudge if a serial-over-SSH session has no target host
        if (self._type() == "serial" and self.ser_via_ssh.isChecked()
                and not self.host.text().strip()):

            QMessageBox.warning(
                self, "RDP host required",
                "This port is marked as being on the RDP machine, so set ‘RDP host’ "
                "above to that machine's IP (it's where the port is plugged in).")
            return
        super().accept()

    # remembered values from previously-saved sessions
    def _add_completers(self):
        try:
            store = SessionStore()
            hosts = sorted({s.get("host", "") for s in store.sessions if s.get("host")})
            users = sorted({s.get("user", "") for s in store.sessions if s.get("user")})
            jhosts = sorted({s.get("jhost", "") for s in store.sessions if s.get("jhost")})
            # host/jhost are HostCombos already listing saved machines — also offer
            # hosts seen in previously-saved sessions.
            self.host.add_extra(hosts)
            self.jhost.add_extra(jhosts)
            self.user.setCompleter(QCompleter(users, self))
            self.juser.setCompleter(QCompleter(users, self))
        except Exception:
            pass

    def _type(self) -> str:
        for k, b in self.rb.items():
            if b.isChecked():
                return k
        return "ssh"

    # what the header says for each type (and for serial over the RDP machine)
    _HEADS = {"local": "PowerShell or cmd on this PC." if os.name == "nt" else "A shell on this computer.",
              "adb": "A phone or head unit: its terminal, screen, files, logs and apps.",
              "ssh": "A shell on a Linux or QNX target, with file transfer and logs.",
              "serial": "A COM port or debug board on this PC.",
              "serial-ssh": "A COM port on the RDP machine, reached over SSH."}

    def _header(self, editing: bool) -> QWidget:
        """The band at the top: the type's icon, what the dialog does, and a
        line on the type chosen (follows the type)."""
        head = QWidget()
        head.setObjectName("dialogHead")
        row = QHBoxLayout(head)
        row.setContentsMargins(18, 14, 18, 12)
        row.setSpacing(12)
        badge = self._head_badge = QToolButton()
        badge.setObjectName("startTileIcon")             # the start page's tiles' look
        badge.setIconSize(QSize(24, 24))
        badge.setFixedSize(44, 44)
        badge.setFocusPolicy(Qt.NoFocus)
        badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(badge, 0, Qt.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        title = QLabel("Edit session" if editing else "New session")
        title.setObjectName("dialogTitle")
        font = title.font()              # (a host's look kept: no stylesheet)
        font.setPointSizeF(max(font.pointSizeF(), 9.0) * 1.45)
        font.setWeight(QFont.DemiBold)
        title.setFont(font)
        self._head_text = QLabel()
        self._head_text.setObjectName("mutedHint")
        words.addWidget(title)
        words.addWidget(self._head_text)
        row.addLayout(words, 1)
        self._show_head("ssh")
        return head

    def _show_head(self, kind: str) -> None:
        glyph, tone = glyphs.KINDS[kind]
        text = self._HEADS[kind]
        badge = self._head_badge
        badge.setProperty("tone", tone)
        badge.setIcon(glyphs.icon(glyph, tone))
        badge.style().unpolish(badge)
        badge.style().polish(badge)
        self._head_text.setText(text)

    def _toggle(self, kind):
        if not hasattr(self, "ssh_box"):
            return
        self._show_head("serial-ssh" if kind == "serial" and self.ser_via_ssh.isChecked()
                        else kind)
        # Serial-over-RDP talks to the RDP machine, so the shared connection box
        # re-brands as "RDP machine" in that mode.
        rdp_mode = (kind == "serial" and self.ser_via_ssh.isChecked())
        self.console_form.setVisible(kind == "local")
        self.adb_form.setVisible(kind == "adb")
        if kind == "adb":
            self.adb_form.watch()
        self._session_form.setRowVisible(self.quick_cmds, kind != "local")
        self.ssh_box.setVisible(kind == "ssh" or rdp_mode)
        self.ssh_box.setTitle(
            "RDP machine (the COM port is plugged into it)" if rdp_mode else "SSH")
        self.ssh_hint.setVisible(not rdp_mode)
        self._relabel_conn_fields(rdp_mode)
        self.ser_box.setVisible(kind == "serial")
        self.ser_ssh_hint.setVisible(rdp_mode)
        if hasattr(self, "scan_btn"):
            self.scan_btn.setText("🔍 Scan remote" if rdp_mode else "🔍 Scan ports")
        # Jump host is only for a *plain SSH* session (laptop → jump → target).
        self.use_jump.setVisible(kind == "ssh")
        # (a serial session has no Logs page)
        self._session_form.setRowVisible(self.log_cmd, kind == "ssh")
        self._sync_jump()

    def _relabel_conn_fields(self, rdp: bool):
        """Re-label the shared connection fields as the RDP machine's details
        when scanning/streaming a COM port that lives on it."""
        f = self._ssh_form
        pairs = ((self.host, "RDP host", "Host"),
                 (self.port, "SSH port", "Port"),
                 (self.user, "RDP user", "User"),
                 (self.password, "RDP password", "Password"))
        for w, rdp_label, ssh_label in pairs:
            lab = f.labelForField(w)
            if lab is not None:
                lab.setText(rdp_label if rdp else ssh_label)
        # clarify the port is the SSH port to the RDP machine, NOT the COM port
        self.port.setToolTip("SSH port to reach the RDP machine (22 unless changed). "
                             "This is NOT the serial/COM port." if rdp
                             else "SSH port (22 unless changed).")
        if rdp:
            self.host.setPlaceholderText("RDP machine IP, e.g. 192.168.1.50")
            self.host.setToolTip("IP of the Windows RDP machine the COM port is plugged into.")
            self.user.setPlaceholderText("your Windows login on the RDP machine")
            self.password.setPlaceholderText("that Windows login's password (blank if key-based)")
        else:
            self.host.setPlaceholderText("IP address, e.g. 192.168.1.50")
            self.host.setToolTip("IP address of the target machine.")
            self.user.setPlaceholderText("login user, e.g. root")
            self.password.setPlaceholderText("leave blank if the target needs no password / uses keys")

    def _sync_jump(self, *_):
        # jump host applies to a plain SSH session only (not serial-via-RDP)
        show = (self._type() == "ssh") and self.use_jump.isChecked()
        if hasattr(self, "jump_group"):
            self.jump_group.setVisible(show)
        self._refit()

    def _refit(self):
        """Size the dialog to its content height, but never taller than the
        screen. When it fits, the scroll area shows no scrollbar; when capped,
        the body scrolls and the OK/Cancel buttons (outside it) stay visible."""
        self._body.layout().activate()
        body_h = self._body.sizeHint().height()
        btn_h = self._btns.sizeHint().height()
        desired = self._head.sizeHint().height() + max(body_h, 240) + btn_h + 4
        cap = desired
        scr = self._screen()
        if scr is not None:
            cap = max(360, scr.availableGeometry().height() - 56)
        h = min(desired, cap)
        w = max(self.minimumWidth(), self._body.sizeHint().width() + self._kinds.parentWidget().sizeHint().width() + 4)
        self.resize(w, h)
        if self.isVisible():
            self._keep_on_screen()

    # ---- scan serial ports (remote over SSH, or local) ----
    def _scan_ports(self):
        remote = self.ser_via_ssh.isChecked()
        if remote:
            if not self.host.text().strip():
                QMessageBox.warning(
                    self, "RDP host needed",
                    "To scan the RDP machine's ports, first enter its ‘RDP host’ (IP) "
                    "and login above — then press Scan remote.")
                return
            from ..ssh.gui.session_widgets import config_from_session
            from .sessions import effective_jump_password
            session = self.result_session()
            cfg = config_from_session(session, self.password_value(),
                                      effective_jump_password(
                                          session, self.jump_password_value()))
            self.scan_btn.setEnabled(False)
            self.scan_status.setText("⏳ Scanning the remote machine's serial ports…")
            self._scan = _PortScanThread(cfg)
            self._scan.done.connect(self._scan_done)
            self._scan.fail.connect(self._scan_fail)
            self._scan.start()
        else:
            try:
                from ..ssh.engine.serial_handler import list_serial_ports
                ports = [{"device": p["device"],
                          "description": p.get("description") or p["device"]}
                         for p in list_serial_ports()]
            except Exception as exc:
                self._scan_fail(f"{type(exc).__name__}: {exc}"); return
            self._scan_done(ports)

    def _scan_done(self, ports):
        self.scan_btn.setEnabled(True)
        keep = self.device.currentText().strip()
        self.device.clear()
        for p in ports:
            dev = p.get("device", "") if isinstance(p, dict) else str(p)
            if not dev:
                continue
            self.device.addItem(dev)
            desc = p.get("description", dev) if isinstance(p, dict) else dev
            self.device.setItemData(self.device.count() - 1, desc, Qt.ToolTipRole)
        if ports:
            devs = [self.device.itemText(i) for i in range(self.device.count())]
            self.device.setCurrentText(keep if keep in devs else devs[0])
            self.scan_status.setText(f"✓ Found {len(devs)} port(s): "
                                     f"{', '.join(devs)} — pick one above.")
        else:
            if keep:
                self.device.setEditText(keep)
            self.scan_status.setText("No serial ports found on that machine.")
        self._refit()

    def _scan_fail(self, msg):
        self.scan_btn.setEnabled(True)
        self.scan_status.setText("✗ Scan failed (see popup).")
        QMessageBox.warning(
            self, "Couldn't scan ports",
            "Could not list the serial ports:\n\n" + msg +
            "\n\nCheck the Host / User / Password (and jump host, if used) are "
            "correct, then try again.")

    def _screen(self):
        from PySide6.QtWidgets import QApplication
        par = self.parentWidget()
        if par is not None and par.screen() is not None:
            return par.screen()
        return (QApplication.screenAt(self.frameGeometry().center())
                or QApplication.primaryScreen())

    def _keep_on_screen(self):
        """Clamp the window so its whole frame stays inside the visible screen."""
        scr = self._screen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        g = self.frameGeometry()    # includes the title bar / window frame
        x = min(max(g.x(), avail.left()), max(avail.left(), avail.right() - g.width() + 1))
        y = min(max(g.y(), avail.top()), max(avail.top(), avail.bottom() - g.height() + 1))
        dx, dy = x - g.x(), y - g.y()
        if dx or dy:                # move by the delta so the frame offset is kept
            self.move(self.x() + dx, self.y() + dy)

    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_centered", False):
            self._centered = True
            self._refit()
            scr = self._screen()
            par = self.parentWidget()
            center = (par.frameGeometry().center() if par is not None and par.isVisible()
                      else (scr.availableGeometry().center() if scr else None))
            if center is not None:
                g = self.frameGeometry(); g.moveCenter(center); self.move(g.topLeft())
            self._keep_on_screen()

    def _load(self, s):
        self.name.setText(s.get("name", ""))
        if s.get("icon"):
            self.icon.setCurrentText(s["icon"])
        self.quick_cmds.setText(s.get("quick_cmds", "") or "")
        self.log_cmd.setText(s.get("log_cmd", "") or "")
        self.rb.get(s.get("type", "ssh"), self.rb["ssh"]).setChecked(True)
        self.pin.setChecked(bool(s.get("pinned")))
        if s.get("type") in ("local", "adb"):
            (self.console_form if s["type"] == "local" else self.adb_form).load(s)
            return
        self.host.setText(s.get("host", "")); self.port.setValue(s.get("port", 22))
        self.user.setText(s.get("user", "")); self.domain.setText(s.get("domain", ""))
        self.key_file.setText(s.get("key_file", "") or "")
        self.ignore.setChecked(s.get("ignore_hostkey", True))
        self.legacy.setChecked(s.get("legacy", False))
        self.use_jump.setChecked(s.get("use_jump", False))
        self.jhost.setText(s.get("jhost", "")); self.jport.setValue(s.get("jport", 22))
        self.juser.setText(s.get("juser", ""))
        self.jdomain.setText(s.get("jdomain", ""))
        self.device.setCurrentText(s.get("device", "COM5"))
        self.baud.setCurrentText(str(s.get("baud", 115200)))
        self.ser_via_ssh.setChecked(s.get("via_ssh", False))
        self.password.setText(SessionStore.password(s.get("name", "")) or "")
        from . import settings as settings_mod
        from .sessions import uses_shared_jump
        own = SessionStore.jump_password(s.get("name", "")) or ""
        # A copy of the shared one is shown as what it is, "use the one in
        # Settings" — when this session goes through that jump host and user.
        # Another jump host's password is its own, even when it is the same text.
        shared = settings_mod.shared_jump()
        is_copy = bool(own) and own == shared["password"] and uses_shared_jump(s, shared)
        self.jpass.setText("" if is_copy else own)

    def result_session(self) -> dict:
        try:
            baud = int(self.baud.currentText())
        except ValueError:
            baud = 115200
        # Name is optional — if left blank, derive a sensible label so the
        # session is never nameless in the Sessions panel.
        name = self.name.text().strip()
        kind = self._type()
        if not name:
            if kind == "local":
                name = self.console_form.name()
            elif kind == "adb":
                name = self.adb_form.name()
            elif kind == "serial":
                name = self.device.currentText().strip() or "serial"
            else:
                host = self.host.text().strip()
                user = self.user.text().strip()
                name = (f"{user}@{host}" if user and host else host) or "ssh session"
        if kind in ("local", "adb"):
            form = self.console_form if kind == "local" else self.adb_form
            return {"name": name, "type": kind, "icon": self.icon.currentText(), "quick_cmds": self.quick_cmds.text().strip(),
                    "pinned": self.pin.isChecked(), **form.values()}
        return {
            "name": name,
            "type": kind,
            "pinned": self.pin.isChecked(),
            "icon": self.icon.currentText(),
            "quick_cmds": self.quick_cmds.text().strip(),
            "log_cmd": self.log_cmd.text().strip(),
            "host": self.host.text().strip(), "port": self.port.value(),
            "user": self.user.text().strip(), "domain": self.domain.text().strip(),
            "key_file": self.key_file.text().strip(),
            "ignore_hostkey": self.ignore.isChecked(),
            "legacy": self.legacy.isChecked(),
            # jump host is offered for plain SSH sessions only
            "use_jump": self.use_jump.isChecked() and kind == "ssh",
            "jhost": self.jhost.text().strip(), "jport": self.jport.value(),
            "juser": self.juser.text().strip(),
            "jdomain": self.jdomain.text().strip(),
            "device": self.device.currentText().strip(), "baud": baud,
            "via_ssh": self.ser_via_ssh.isChecked(),
        }

    def password_value(self) -> str:
        return self.password.text()

    def jump_password_value(self) -> str:
        """What was typed for the jump password: "" means the one in Settings for
        its jump host and user, none for any other."""
        return self.jpass.text()

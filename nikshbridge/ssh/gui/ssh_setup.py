"""The way out of a connection that fails because a Windows PC has no SSH
server: a bar above the session's terminal, and the dialog it opens."""

from __future__ import annotations

import html
import os
import subprocess

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QApplication, QDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from ...gui import glyphs, qtutil, theme

WINRM_PORT = 5985
# what to run on the PC itself, in PowerShell
SETUP_COMMANDS = ("python -m pip install -U nikshbridge\n"
                  "python -m nikshbridge ssh setup-server")


def winrm_answers(host: str) -> bool:
    from ..engine.winrm_bootstrap import _winrm_reachable
    return _winrm_reachable(host, WINRM_PORT, 4.0)


def open_remote_desktop(host: str) -> None:
    """Windows' Remote Desktop client, connecting to *host*."""
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    subprocess.Popen([os.path.join(system, "mstsc.exe"), f"/v:{host}"])


def _copy(text: str) -> None:
    QApplication.clipboard().setText(text)


def _short(host: str, limit: int = 28) -> str:
    return host if len(host) <= limit else host[:limit - 1] + "…"


def _wrapped(text: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


class SetupBar(QFrame):
    """"<PC> is on, but no SSH server is running there", with the button that
    opens the dialog. Hidden until :meth:`offer` names a PC."""
    asked = Signal(str)              # the PC's name

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sshSetupBar")
        self.setFrameShape(QFrame.StyledPanel)
        self.host = ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 8, 6)
        lay.setSpacing(10)
        self.text = _wrapped("")
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.text.setSizePolicy(policy)
        lay.addWidget(self.text, 1)
        self.button = QPushButton()
        self.button.setProperty("role", "ok")
        self.button.clicked.connect(lambda: self.asked.emit(self.host))
        lay.addWidget(self.button, 0, Qt.AlignVCenter)
        self.hide()

    def offer(self, host: str) -> None:
        """Show the bar for *host*; "" hides it."""
        self.host = host or ""
        self.text.setTextFormat(Qt.RichText)
        self.text.setText(f"<b>{html.escape(self.host)} is on, but no SSH server is running "
                          f"there.</b> NikShBridge can install one: Microsoft's OpenSSH, "
                          "downloaded the first time (15 MB).")
        # (the text beside it has the whole name)
        self.button.setText(f"Set up SSH on {self.host}…" if len(self.host) <= 20
                            else "Set up SSH there…")
        self.button.setToolTip(f"Set up an SSH server on {self.host}")
        self.setVisible(bool(self.host))


class SetupSshDialog(QDialog):
    """Looks whether *host* can be set up from here (WinRM answers): then it
    asks for the administrator's login, else it shows what to do on the PC."""
    INSTALL, RECONNECT = 1, 2

    def __init__(self, host: str, parent=None, user: str = "", domain: str = "",
                 can_reconnect: bool = False):
        super().__init__(parent)
        self._host = host
        self._jobs: set = set()
        self.setWindowTitle(f"Set up SSH on {_short(host, 60)}")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        title = _wrapped(f"Set up SSH on {host}")
        title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        lay.addWidget(title)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        self.checking = QWidget()
        v = QVBoxLayout(self.checking)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(_wrapped(f"Looking whether {host} can be set up from here…"))
        v.addStretch(1)
        self._buttons(v, "Cancel")
        self.form = self._form_page(user, domain)
        self.by_hand = self._by_hand_page(can_reconnect)
        for page in (self.checking, self.form, self.by_hand):
            self.stack.addWidget(page)
        self._show_page(self.checking)
        qtutil.run_job(self._jobs, lambda: winrm_answers(host), on_done=self._checked,
                       on_fail=lambda _msg: self._checked(False))

    def _buttons(self, lay, close: str, first: QPushButton = None) -> None:
        row = QHBoxLayout()
        row.addStretch(1)
        if first is not None:
            row.addWidget(first)
        button = QPushButton(close)
        button.setAutoDefault(False)
        button.clicked.connect(self.reject)
        row.addWidget(button)
        lay.addLayout(row)

    def _form_page(self, user: str, domain: str) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        row = QHBoxLayout()
        tick = QLabel()
        tick.setPixmap(glyphs.icon("check", "green").pixmap(18, 18))
        row.addWidget(tick)
        row.addWidget(_wrapped(f"{self._host} can be set up from here (WinRM answers)."), 1)
        v.addLayout(row)
        form = QFormLayout()
        v.addLayout(form)
        self.host = QLineEdit(self._host)
        self.host.setReadOnly(True)            # it is the one that was looked at
        self.user = QLineEdit(user)
        self.domain = QLineEdit(domain)
        self.domain.setPlaceholderText("Windows domain (optional)")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        theme.attach_eye(self.password)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(22)
        self.port.setToolTip("The port its SSH server listens on.")
        for label, field in (("Host", self.host), ("User", self.user), ("Domain", self.domain),
                             ("Password", self.password), ("SSH port", self.port)):
            form.addRow(label, field)
        v.addWidget(_wrapped(f"The account must be an administrator on {self._host}."))
        v.addStretch(1)
        self.install = QPushButton("Install")
        self.install.setDefault(True)
        self.install.clicked.connect(lambda: self.done(self.INSTALL))
        for field in (self.user, self.password):
            field.textChanged.connect(self._sync)
        self._sync()
        self._buttons(v, "Cancel", self.install)
        return page

    def _sync(self) -> None:
        self.install.setEnabled(bool(self.user.text().strip() and self.password.text()))

    def _by_hand_page(self, can_reconnect: bool) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        v.addWidget(_wrapped(f"{self._host} does not accept a setup from here (WinRM, port "
                             f"{WINRM_PORT}, does not answer). Do it on the PC itself:"))
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(10)
        v.addLayout(grid)
        for row, number in ((0, "1"), (1, "2"), (3, "3")):
            grid.addWidget(QLabel(f"<b>{number}</b>"), row, 0)
        grid.addWidget(_wrapped(f"Open {self._host} with Remote Desktop"), 0, 1)
        self.remote_desktop = QPushButton("Open Remote Desktop")
        self.remote_desktop.setProperty("role", "ok")
        self.remote_desktop.clicked.connect(self._open_remote_desktop)
        self.remote_desktop.setVisible(os.name == "nt")
        grid.addWidget(self.remote_desktop, 0, 2)
        grid.addWidget(_wrapped("Run this there, in PowerShell:"), 1, 1, 1, 2)
        self.command = QPlainTextEdit(SETUP_COMMANDS)
        self.command.setReadOnly(True)
        self.command.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.command.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.command.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        grid.addWidget(self.command, 2, 1)
        self.copy = QPushButton("Copy")
        self.copy.clicked.connect(lambda: _copy(SETUP_COMMANDS))
        grid.addWidget(self.copy, 2, 2, Qt.AlignTop)
        grid.addWidget(_wrapped("Connect again from here" if can_reconnect
                                else "Open the session again from here"), 3, 1)
        self.reconnect = QPushButton("Reconnect")
        self.reconnect.clicked.connect(lambda: self.done(self.RECONNECT))
        self.reconnect.setVisible(can_reconnect)
        grid.addWidget(self.reconnect, 3, 2)
        v.addWidget(_wrapped("Without Python on that PC: start the NikShBridge app there and "
                             "choose Set up SSH server › This PC."))
        v.addStretch(1)
        self._buttons(v, "Close")
        return page

    def showEvent(self, event):
        super().showEvent(event)
        # two lines and the frame, in the font the style gives it
        self.command.ensurePolished()
        self.command.setFixedHeight(self.command.fontMetrics().lineSpacing() * 2
                                    + int(self.command.document().documentMargin() * 2) + 6)
        self._fit()

    def _show_page(self, page: QWidget) -> None:
        """Show *page* and give the dialog its height (a stack is as high as
        its highest page, shown or not)."""
        for i in range(self.stack.count()):
            other = self.stack.widget(i)
            other.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred
                                if other is page else QSizePolicy.Ignored)
        self.stack.setCurrentWidget(page)
        if self.isVisible():
            self._fit()

    def _fit(self) -> None:
        self.layout().activate()
        width = max(self.width(), self.minimumWidth())
        needed = self.layout().totalHeightForWidth(width)
        self.resize(width, needed if needed > 0 else self.sizeHint().height())

    def _checked(self, reachable) -> None:
        self._show_page(self.form if reachable else self.by_hand)
        if reachable:
            (self.password if self.user.text() else self.user).setFocus()
        else:
            self.remote_desktop.setFocus()

    def _open_remote_desktop(self) -> None:
        try:
            open_remote_desktop(self._host)
        except OSError as exc:
            self.remote_desktop.setToolTip(str(exc))
            self.remote_desktop.setText("Did not start")

    def done(self, result: int) -> None:
        qtutil.close_jobs(self._jobs)
        super().done(result)

    def values(self) -> dict:
        return {"host": self._host, "user": self.user.text().strip(),
                "domain": self.domain.text().strip(),
                "password": self.password.text(), "port": self.port.value()}


def login_for(config, host: str) -> dict:
    """The user and domain a session's SSHConfig uses on *host*: the jump host's
    when that is the PC in question."""
    jump = config.jump_host
    used = jump if jump is not None and jump.host == host else config
    return {"user": used.username or "", "domain": used.domain or ""}

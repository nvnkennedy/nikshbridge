"""Session tab widgets: an SSH tab (interactive terminal + SFTP browser + logs)
and a Serial tab (interactive serial console). Everything that touches the
network or a port — connecting, probing, opening the serial bridge, releasing it,
disconnecting, and every keystroke, paste and window-size change — runs off the
GUI thread, so the window never blocks."""

from __future__ import annotations

import os
import re
import socket
import threading
import time

from PySide6.QtCore import QThread, Signal, QTimer, Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTabBar,
                               QToolButton, QMessageBox)

from ..engine.config import SSHConfig
from ..core import SerialHandler, SSHHandler
from ..engine.serial_handler import list_serial_ports
from ...results import OperationResult
from ...gui.latest import LatestButton
from ...gui import glyphs, holds, intro, labels, port_holder, qtutil, split_view
from ...gui.page_bar import (FILES_PAGE, PageBar, PageTabs, StripPage, page_row, quick_button, row_button, row_label,
                       row_separator, set_row_compact)
from .ssh_setup import SetupBar, login_for
from ...gui.terminal import ReaderThread, Writer
from ...gui.vt100 import Vt100Terminal
from ...gui.file_browser import FileBrowser
from ...gui.logs_tab import LogsTab
from ...worker import beside

# a connection that dies sooner than this after it opened is reconnected only
# after a growing pause (2, 4, 8 … 30 s), not in a tight loop
_QUICK_DROP = 5.0
_MAX_BACKOFF = 30.0


def _channel_reader(chan):
    """``read_fn`` for a :class:`ReaderThread` on a paramiko channel (whose
    timeout is short, so the reader notices being stopped). EOF is reported
    only once everything already received has been read: checking
    ``eof_received`` / ``closed`` first lost the last output — logout and
    reboot messages, the serial bridge's BUSY line."""
    def read():
        try:
            data = chan.recv(65536)
        except socket.timeout:
            # nothing yet — or a channel closed under us with nothing left
            return None if chan.closed and not chan.recv_ready() else b""
        except Exception:
            return None
        return data or None              # b"": closed / EOF, and drained
    return read


def _channel_writer(chan):
    """``write_fn`` for a :class:`Writer` on a paramiko channel. The channel's
    timeout is the reader's 0.1 s (paramiko has one for both directions), and
    ``sendall`` raised socket.timeout mid-paste whenever the window was full
    that long — a paste to a small-window server (Dropbear: 24 KB) over a slow
    VPN lost its rest. Here a full window just means "try again"; the Writer
    gives up only when nothing at all is taken for a minute."""
    def write(data: bytes):
        if chan.closed:
            raise OSError("the connection is closed")
        try:
            return chan.send(data)
        except socket.timeout:
            return 0
    return write


def config_from_session(s: dict, password: str, jump_password: str) -> SSHConfig:
    policy = "ignore" if s.get("ignore_hostkey", True) else "auto"
    # A blank password field means "no password" — pass None, not "". With None
    # the handler tries the key file, the agent and the default keys, and only
    # then a blank-password login. Passing "" told it to send an empty password
    # and switched key lookup OFF, although the dialog says to leave the field
    # blank for key logins — so key-based login from the GUI could never work.
    jump = None
    if s.get("use_jump") and s.get("jhost"):
        jump = SSHConfig(host=s["jhost"], port=s.get("jport", 22),
                         username=s.get("juser") or None,
                         domain=s.get("jdomain") or None,
                         password=jump_password or None,
                         host_key_policy=policy,
                         enable_legacy_algorithms=s.get("legacy", False))
    return SSHConfig(
        host=s.get("host", ""), port=s.get("port", 22),
        username=s.get("user") or None, domain=s.get("domain") or None,
        password=password or None, key_filename=s.get("key_file") or None,
        jump_host=jump, host_key_policy=policy,
        enable_legacy_algorithms=s.get("legacy", False),
    )


class _EngineLog:
    """A log_callback that forwards the handler's own log lines (connect, each
    command, errors) to the GUI log. They used to go to stderr only, which a
    windowed app does not have. DEBUG chatter is left out.

    The handler logs from other threads, and still logs while it is disconnected
    on a teardown thread after its tab is gone; ``close()`` (from close_session)
    stops that before the widget is deleted — emitting into it then crashed."""

    def __init__(self, signal, name: str):
        self._gate = qtutil.SignalGate(signal)
        self._name = name

    def __call__(self, message: str) -> None:
        if not message.startswith("[DEBUG]"):
            self._gate.emit(f"{message}  ({self._name})")

    def close(self) -> None:
        self._gate.close()


_SHELL_WAIT = 60.0           # s a target that signs in but opens no shell is tried again
# Typed, and nothing at all came back for this long: the link is checked (a target
# that lost power leaves its TCP connection open here, and keys went nowhere)
_NO_ANSWER_S = 3.0
_LINK_CHECK_S = None         # ... and how long it has to show it is alive (None: the
                             # handler's own, as for an explicit connect: 10 s at least)
_NOT_SENT = ("\x1b[90m  not sent - no connection now; type again once it is "
             "reconnected\x1b[0m\r\n").encode("utf-8")
_GREY, _GREEN, _RED = "90", "32", "31"      # (the terminal's own colours)


def _state_line(cols, text, colour) -> bytes:
    """One line for a new state of the connection (the agreed picture): a rule,
    the words with the time, a rule on to the terminal's width. A state is
    written once; only a new one adds a line."""
    head = f"──── {text} "
    line = head + "─" * max(4, (cols or 80) - 1 - len(head))
    return f"\x1b[{colour}m{line}\x1b[0m\r\n".encode("utf-8")


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _away(seconds) -> str:
    whole = int(max(0, seconds))
    return f"{whole // 60}:{whole % 60:02d}"
_SHELL_RETRY_MS = 4000       # ... and how long after each try
_LOG_END_WAIT = 4.0          # s the log commands get to end before the connection goes


def _close_handler(handler, logs=()):
    """Close a handler nobody is waiting for any more, off the GUI thread:
    once the Logs page's workers have ended their commands on the target, which
    they do over this connection (*logs*: LogsTab.end_stream's Events)."""
    if handler is not None:
        # (asked there, never here: the question goes to the worker, and this may be the window's thread)
        closer = ((lambda: handler.disconnect(sticky=True)) if isinstance(handler, SSHHandler) else lambda: handler.close())
        if closer is not None:
            def close():
                deadline = time.monotonic() + _LOG_END_WAIT
                for over in logs:
                    over.wait(max(0.0, deadline - time.monotonic()))
                closer()
            qtutil.run_teardown(close, "close-orphan")


# ls colours on a target whose shell does not colour a listing by itself
# (busybox, toybox, QNX): after the connect, the target is asked once, over a
# channel of its own and without a log line, for its login shell and whether
# its ls takes --color=auto. Only a minimal shell gets the line: bash and zsh
# systems set an alias of their own, and keep a history the line would land
# in. It is typed only on the first prompt, once the output has gone quiet and
# while nothing else has been typed or sent (a command typed at once, a host
# program's first line, a password prompt are never mixed with it); otherwise
# not at all. Its echo is not shown: the output after it is held back until
# the mark it prints, and only the echo is dropped. A shell that already has
# an ls alias keeps it; the leading space keeps it out of a history that
# honours that.
_LS_PROBE = ('echo "$SHELL"; ls --color=auto -d / >/dev/null 2>&1 && echo ls-colour-ok; '
             'uname -s')
_LS_SHELLS = frozenset(("sh", "ash", "dash", "ksh", "mksh", "pdksh", "busybox", "hush"))
_LS_MARK = b"\x1b]7719;shc\x07"     # (short: the ksh line on QNX must stay under 250)
# The one line typed at a session's start: the ls alias and/or the Tab list's
# prompt set-up (tab_completion.setup_part; on bash its first-word rule),
# then the mark that ends what is not shown. Under 250 characters (a shell
# without a line editor reads a line through the terminal's own input buffer:
# 255 on QNX), but where the kernel is Linux (its terminal takes 4095) and on
# bash (it reads the line with its line editor, and its rule alone is longer).
# Over it, the line is the Tab list's set-up alone: under 250 by itself.
_LS_PART = "alias ls >/dev/null 2>&1 || alias ls='ls --color=auto'"
_LS_END = "printf '\\033]7719;shc\\007'"
# ksh's own print (-n: no new line after the mark): QNX's sh is a ksh without
# printf ("sh: printf: cannot execute"), and with no mark the line's echo used
# to be shown after the hold's 3 s. Its error goes nowhere: a login whose
# profile starts another shell (no print there) shows none.
_LS_END_KSH = "print -n '\\033]7719;shc\\007' 2>/dev/null"
_LINE_MAX = 250
_ECHO_LEN = 10               # how much of the line's echo identifies it
# a terminal's own answers to the shell (cursor position, who it is): not typing
_TERMINAL_REPLY = re.compile(rb"\x1b\[[\d;?>]*[Rcn]")
_LS_POLL_MS = 150            # how often the first prompt is looked for
_LS_QUIET_S = 0.3            # no output for this long: the prompt is complete
_LS_GIVE_UP_S = 10.0         # no quiet prompt by then: no line for this session
_LS_PROMPT_END = ("$", "#", ">", "%")
_LS_HOLD_MS = 3000           # the most the output after the line is held back
_LS_HOLD_MAX = 64 * 1024     # ... and the most of it


def _echo_at(held: bytes, echo: bytes) -> int:
    """Where the start line's echo begins in *held* (-1: not there), also when
    only its first few bytes (5 or more) have come, at the end of *held*."""
    if not echo:
        return -1
    at = held.find(echo)
    if at >= 0:
        return at
    for size in range(min(len(echo) - 1, len(held)), 4, -1):     # 5 bytes at least
        if held.endswith(echo[:size]):
            return len(held) - size
    return -1


def _echo_begun(data: bytes, echo: bytes) -> int:
    """How many bytes at the end of *data* may be the first ones of *echo*."""
    return next((size for size in range(min(len(echo) - 1, len(data)), 0, -1)
                 if data.endswith(echo[:size])), 0)


def _without_echo(held: bytes, echo: bytes) -> bytes:
    """*held* without the start line's echo (from where *echo* begins to the
    end of that line), for output released with no mark: the line typed at
    the session's start is never shown. The prompt line it was typed on is
    cleared, drawn anew by what follows (the shell's next prompt)."""
    at = _echo_at(held, echo)
    if at < 0:
        return held
    end = held.find(b"\n", at)
    if end < 0:                      # the echo has not ended: none of it is shown
        return held[:at] + b"\r\x1b[K"
    return held[:at] + b"\r\x1b[K" + held[end + 1:]


# The server's own line at a login whose home folder does not exist (sshd's
# "Could not chdir to home directory /root: No such file or directory", a
# head unit's root): looked for only in a connection's first output, it goes
# to the log instead of the terminal.
_START_NOISE = re.compile(rb"(?:^|(?<=\n))Could not chdir to home directory [^\r\n]*\r*\n")
_START_NOISE_BYTES = 4096
_LATE_ECHO_S = 30.0          # an echo that comes after the hold is left out this long
_LATE_TAIL_MS = 1000         # its first letters, alone at the end of the output, are
                             # shown after this long with nothing more (a prompt's space)
_LATE_ECHO_SLACK = 256       # ... and no more of the output than the line and this


def _ls_colours_wanted(handler) -> bool:
    """Whether the line typed at the session's start sets the ls alias."""
    return _ls_probe(handler)[0]


def _ls_probe(handler) -> tuple:
    """(whether the line typed at the session's start sets the ls alias,
    whether the target's kernel is Linux). known_os says "linux" for any
    Unix (QNX too), whose terminal may read a line of only 255 characters."""
    from ...gui import settings as _s
    if not _s.get("ls_colors") or handler.known_os != "linux":
        return False, False
    if getattr(handler, "command_way", None) == "login":
        return False, False              # no exec channel: a login shell per probe
    handler._emit = lambda level, msg: None      # a check: no lines in the log
    try:
        result = handler.run(_LS_PROBE, timeout=4)
    finally:
        try:
            del handler._emit
        except AttributeError:
            pass
    value = getattr(result, "value", result)
    lines = (getattr(value, "stdout", "") or "").splitlines()
    shell = os.path.basename(lines[0].strip()) if lines else ""
    wanted = "ls-colour-ok" in lines[1:] and (not shell or shell in _LS_SHELLS)
    return wanted, any(line.strip() == "Linux" for line in lines[1:])


class _SshConnectThread(QThread):
    ok = Signal(object, object)     # handler, shell
    fail = Signal(str)

    def __init__(self, cfg, log_callback=None):
        super().__init__()
        self.cfg = cfg
        self._log = log_callback
        self._cancel = threading.Event()
        self._handler = None             # ours until it is handed over (ok)
        self.no_ssh_server_on = ""       # (see SSHConnectionError), set before fail
        self.ls_colours = False          # the start line sets the ls alias (_LS_PART)
        self.shell_refused = False       # the server said no to a shell (not: no answer)
        self.linux = False               # ... and the target's kernel is Linux
        self.timings = []                # (step, seconds) of this connect, for the log

    def cancel(self):
        """The tab closed: stop connecting (within a fraction of a second), and
        what is asked of the target after the login."""
        self._cancel.set()
        handler = self._handler
        if handler is not None and self.isRunning():
            qtutil.run_teardown(lambda: handler.disconnect(sticky=True), "stop-connect")

    def run(self):
        h = None
        last = time.monotonic()

        def step(name):
            nonlocal last
            now = time.monotonic()
            self.timings.append((name, now - last))
            last = now
        try:
            h = self._handler = SSHHandler(self.cfg, safe=True, quiet=True,
                                           log_callback=self._log)
            res = h.connect(cancel=self._cancel)
            if isinstance(res, OperationResult) and not res.success:
                self.no_ssh_server_on = getattr(res.error, "no_ssh_server_on", "")
                self.fail.emit(str(res.error)); return
            detail = list(getattr(h, "last_connect_steps", None) or [])
            if detail:                       # (tcp, ssh hello, keys, password / key)
                self.timings.extend(detail)
                last = time.monotonic()
            else:
                step("sign-in")
            sh = h.open_shell()
            shell = sh.value if isinstance(sh, OperationResult) else sh
            step("shell")
            if shell is None:                # (nothing more is asked of a target like that)
                # 1: administratively prohibited, 3: no such channel
                self.shell_refused = getattr(getattr(sh, "error", None), "code", 0) in (1, 3)
                self._handler = None
                self.ok.emit(h, None)
                return
            # Probe the remote OS HERE: it costs one or two round trips, and the
            # welcome banner and the Logs tab then read the cached answer instead
            # of running commands on the GUI thread.
            try:
                h.detect_os()
            except Exception:
                pass
            step("system check")
            try:
                self.ls_colours, self.linux = _ls_probe(h)
            except Exception:
                self.ls_colours = self.linux = False
            step("ls check")
            self._handler = None
            self.ok.emit(h, shell)
        except Exception as exc:
            self.fail.emit(f"{type(exc).__name__}: {exc}")
        finally:
            if self._handler is not None:    # not handed over: nobody else closes it, nor its worker
                self._handler = None
                try:
                    h.disconnect(sticky=True)
                except Exception:
                    pass


def _stop_connect(thread) -> None:
    """Ask a connect thread whose tab is closing to stop (a serial port's open
    has no such thing: it is quick)."""
    cancel = getattr(thread, "cancel", None)
    if cancel is not None:
        try:
            cancel()
        except RuntimeError:             # its C++ side is gone: it has ended
            pass


def _address(session: dict) -> str:
    """user@host:port of an SSH session (or of the machine a serial port is on)."""
    s = session or {}
    host = s.get("host") or ""
    user = s.get("user") or ""
    where = f"{host}:{s.get('port', 22)}"
    return f"{user}@{where}" if user else where


class SshSessionWidget(StripPage):
    session_kind = "ssh"
    log = Signal(str)
    connected = Signal(bool, str)        # ok, message  -> main window status
    ssh_setup_asked = Signal(str, dict)  # a PC without an SSH server, its login
    failed = Signal(str)                 # error message -> main window status
    notify = Signal(str, str)            # text, kind   -> main window toast
    _link_checked = Signal(object, bool)  # handler, alive (from the check's thread)

    def __init__(self, session: dict, password: str, jump_password: str, parent=None):
        super().__init__(parent)
        self.session = session
        self.handler = None
        self.shell = None
        self.reader = None
        self._ct = None
        self._closed = False

        # the pages (Terminal | Files | Logs, and more Files pages) down the page
        # bar on the left; the pages' own tab bar is hidden
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        self.inner = PageTabs()
        self.inner.currentChanged.connect(self._on_inner_tab)
        self.page_bar = PageBar(self.inner)
        self.page_bar.page_middle_clicked.connect(self._close_page_at)
        self.page_bar.page_context_menu.connect(self._page_menu)
        self.page_bar.reconnect_clicked.connect(self._manual_reconnect)
        lay.addWidget(self.page_bar)
        lay.addWidget(self.inner, 1)
        self.status = QLabel(f"{_address(session)}  ·  connecting…")
        self.status.setObjectName("pageStatus")

        # --- Terminal page (its row of buttons + VT100) ---
        term_page = self.term_page = QWidget()
        tlay = QVBoxLayout(term_page); tlay.setContentsMargins(0, 0, 0, 0)
        tlay.setSpacing(0)
        self.toolbar, quick = page_row()
        quick.addWidget(row_label("Quick"))
        cmds = [c.strip() for c in (session.get("quick_cmds") or "").split(",")
                if c.strip()] or ["slog2info", "journalctl", "dmesg", "ls", "ps"]
        for cmd in cmds:
            b = quick_button(cmd, f"Send: {cmd}")
            b.clicked.connect(lambda _=False, c=cmd: self._send_cmd(c))
            quick.addWidget(b)
        quick.addWidget(row_separator())
        ctrlc = row_button("Ctrl-C", "stop", "on-danger", role="danger",
                           tip="Send Ctrl-C (interrupt the running command)")
        ctrlc.clicked.connect(self._interrupt)
        quick.addWidget(ctrlc)
        quick.addWidget(row_separator())
        paste = row_button("Paste", "paste", "blue", "Paste the clipboard into the terminal")
        paste.clicked.connect(lambda: (self.term.paste_clipboard(), self.term.setFocus()))
        clr = row_button("Clear", "eraser", "amber",
                         "Clear the screen (what was on it stays in the scrollback)")
        clr.clicked.connect(lambda: (self.term.clear(), self.term.setFocus()))
        copy_all = row_button("Copy all", "copy", "blue",
                              "Copy all of this terminal's output to the clipboard")
        copy_all.clicked.connect(lambda: self.term.copy_all())
        save = row_button("Save output", "save", "teal", "Save all of this terminal's output…")
        save.clicked.connect(lambda: self.term._save_output())
        quick.addWidget(paste); quick.addWidget(clr); quick.addWidget(copy_all)
        quick.addWidget(save)
        self.latest = LatestButton()
        quick.addWidget(self.latest)
        quick.addStretch(1)
        quick.addWidget(self.status)
        tlay.addWidget(self.toolbar)
        self.setup_bar = SetupBar()
        self.setup_bar.asked.connect(self._ask_ssh_setup)
        tlay.addWidget(self.setup_bar)
        # A real, native VT100 terminal: click in it and type — keystrokes,
        # arrows, Tab-completion, Ctrl-C, paste etc. all go straight to the PTY.
        self.term = Vt100Terminal(send_fn=self._send)
        self.term.resized.connect(self._on_term_resize)
        self.latest.follow_terminal(self.term)
        tlay.addWidget(self.term, 1)
        self.inner.addTab(term_page, "Terminal")

        # --- SFTP tab (filled after connect) ---
        # more file browsers on the connection, opened by "New tab" (closable)
        self._more_files = []
        self._files_opened = 1
        self.sftp_page = QWidget()
        QVBoxLayout(self.sftp_page).addWidget(QLabel("Connecting…"))
        self.inner.addTab(self.sftp_page, FILES_PAGE)

        # --- Logs tab ---
        self.logs_tab = LogsTab(session.get("log_cmd") or "")
        self.term.save_base = self.logs_tab.save_base = lambda: labels.save_name(self.session)
        self.inner.addTab(self.logs_tab, "Logs")

        self._cfg = config_from_session(session, password, jump_password)
        self._engine_log = _EngineLog(self.log, session.get("name", ""))
        self._write_gate = qtutil.SignalGate(self.log)   # the writer thread's errors
        self._link_gate = qtutil.SignalGate(self._link_checked)
        self._link_checked.connect(self._on_link_checked)
        self._lost_at = None               # time.monotonic() the connection was lost
        self._typed_seq = None             # typed: _output_seq then (see _check_link)
        self._output_seq = 0               # how many times output came
        self._had_shell = False            # a shell was open once (the "not sent" line)
        self._not_sent_said = False        # the "not sent" line, once per lost shell
        self._writer = None
        self._user_closed = False          # set in close_session -> no auto-reconnect
        self._reconnecting = False
        self._reconnect_until = 0.0
        self._shell_until = 0.0          # > 0: no shell opened yet, tried again until then
        self._connected_at = 0.0           # time.monotonic() of the last connect
        self._quick_drops = 0              # connections in a row that died at once
        self._ls_hold = None               # output held back after the start line
        self._ls_wanted = False            # the start line sets the ls alias (_LS_PART)
        self._ls_linux = False             # the target's kernel is Linux (a long line fits)
        self._line_echo = b""              # how the start line's echo begins
        self._ls_input_seen = False        # typed or sent since this connection opened
        self._home_said = False            # the missing home folder is in the log
        self._start_noise = 0              # bytes of the first output still looked at
        self._late_echo = None             # (echo, until, dropping, budget): _drop_late_echo
        self._late_tail = b""              # its first letters, kept back until more comes
        self._line_len = 0                 # the start line's length
        self._opened_at = None             # time.monotonic() the connect started
        self._ls_last_output = 0.0
        self._ls_waiting_since = None      # looking for the first prompt since
        self._tabs = None                  # Tab completion (see tab_completion.py)
        self.term.on_reconnect = self._manual_reconnect   # Shift+R when disconnected
        self._connecting = True            # the first connect: until it is through or failed
        self._early = b""                  # typed before the first shell is there: it goes to it then
        self._hold_waits = ""              # a lost connection waits for this hold to end (holds.py): "ssh", "asleep" or ""
        self.quiet_drop = False            # lost while held: the window shows no card for it
        self._asked_asleep = False         # Shift+R while the target is asleep: that one reconnect goes its way
        holds.HOLDS.changed.connect(self._holds_changed)
        self._sync_reconnect()
        self._connect()

    def _log_timings(self, timings):
        """One line in the log: where the time to open the session went."""
        if not timings or self._opened_at is None:
            return
        total = time.monotonic() - self._opened_at
        steps = ", ".join(f"{name} {seconds:.2f} s" for name, seconds in timings)
        self.log.emit(f"[INFO] {self.session.get('name', '')}: open in {total:.2f} s "
                      f"({steps})")

    def _ask_ssh_setup(self, host):
        self.ssh_setup_asked.emit(host, login_for(self._cfg, host))

    def _connect(self):
        self._opened_at = time.monotonic()
        self.setup_bar.offer("")
        # (the previous attempt has finished; parking is only a safety net)
        qtutil.park_thread(self._ct, orphan={"ok": lambda h, _shell: _close_handler(h)})
        self._ct = _SshConnectThread(self._cfg, self._engine_log)
        self._ct.ok.connect(self._on_connected)
        self._ct.fail.connect(self._on_reconnect_fail if self._reconnecting
                              else self._on_fail)
        self._ct.start()

    def _sync_reconnect(self):
        """Reconnect in the strip: not while a connect is under way."""
        self.page_bar.set_reconnect_state(True, not (self._connecting or self._reconnecting
                                                     or self._user_closed))

    # ---- the line typed at the session's start (see _LS_MARK) ----
    def _start_ls_line(self):
        """Look for the first prompt; the line goes out on it, or never."""
        self._ls_waiting_since = time.monotonic()
        timer = getattr(self, "_ls_timer", None)
        if timer is None:
            timer = self._ls_timer = QTimer(self)
            timer.setInterval(_LS_POLL_MS)
            timer.timeout.connect(self._ls_try_send)
        timer.start()

    def _stop_ls_line(self):
        timer = getattr(self, "_ls_timer", None)
        if timer is not None:
            timer.stop()
        self._ls_waiting_since = None

    def _ls_try_send(self):
        since = getattr(self, "_ls_waiting_since", None)
        now = time.monotonic()
        if (since is None or self._closed or self._writer is None or self.reader is None
                or self._ls_input_seen or now - since > _LS_GIVE_UP_S):
            self._stop_ls_line()
            return
        if now - self._ls_last_output < _LS_QUIET_S or not self._at_first_prompt():
            return
        if self._opened_at is not None:      # (once per connection: the log's timings)
            self.log.emit(f"[INFO] {self.session.get('name', '')}: first prompt "
                          f"{self._ls_last_output - self._opened_at:.2f} s after the start")
            self._opened_at = None
        tabs = self._tabs
        tab_part = tabs.setup_part() if tabs is not None else ""
        if tab_part is None:
            return                       # the Tab list's probe has not answered yet
        parts = [part for part in ((_LS_PART if self._ls_wanted else ""), tab_part) if part]
        end = _LS_END_KSH if getattr(tabs, "kind", None) == "ksh" else _LS_END
        if (len(" " + "; ".join(parts + [end]) + "\r") > _LINE_MAX and len(parts) > 1
                and not self._ls_linux and getattr(tabs, "kind", None) != "bash"):
            parts = [tab_part]           # (the shorter line: the Tab list's set-up)
        self._stop_ls_line()
        if not parts:
            return
        # a leading space: shells that honour it keep the line out of their history
        line = (" " + "; ".join(parts + [end]) + "\r").encode()
        self._line_echo = line[:_ECHO_LEN]
        self._line_len = len(line)
        hold = self._ls_hold = (bytearray(), time.monotonic())
        self._writer.send(line)                  # (not _send: that is the user's input)
        if tabs is not None and tab_part:
            tabs.setup_sent()
        # (this hold's own: after a reconnect, another hold may be running)
        qtutil.single_shot(_LS_HOLD_MS, self, lambda: self._release_ls_hold(hold))

    def _at_first_prompt(self) -> bool:
        """The cursor sits right after a prompt on the main screen."""
        screen = self.term.screen
        try:
            if screen.in_alt_screen:
                return False
            cursor = screen.cursor
            row = screen.row_text(len(screen.history.top) + cursor.y)
        except Exception:
            return False
        before, after = row[:cursor.x].rstrip(), row[cursor.x:]
        return bool(before) and before.endswith(_LS_PROMPT_END) and not after.strip()

    def _shown_output(self, reader):
        """*reader*'s output as the terminal shows it: while the ls line runs,
        held back until its mark, which ends what is not shown."""
        def pull(maxn=262144):
            data = reader.pull(maxn)
            if data:
                self._ls_last_output = time.monotonic()
                self._output_seq += 1
                if self._start_noise > 0 and reader is self.reader:
                    data = self._drop_start_noise(data)
            if self._ls_hold is None or reader is not self.reader:
                if self._late_echo is not None and data and reader is self.reader:
                    data = self._drop_late_echo(data)
                return data
            held, _since = self._ls_hold
            held += data
            mark = held.find(_LS_MARK)
            if mark >= 0:
                self._ls_hold = None
                after = bytes(held[mark + len(_LS_MARK):])
                echo = held.find(self._line_echo, 0, mark) if self._line_echo else -1
                if echo < 0:                 # no echo to drop: all but the mark
                    return bytes(held[:mark]) + after
                # only the echo goes (what came before it is shown); the prompt
                # line it was typed on is drawn anew by the shell's next
                # prompt, which follows the mark
                return bytes(held[:echo]) + b"\r\x1b[K" + after
            if len(held) > _LS_HOLD_MAX:
                self._ls_hold = None
                return bytes(held)
            return b""
        return pull

    def _drop_start_noise(self, data: bytes) -> bytes:
        """*data*, from a connection's first output, without the server's
        "Could not chdir to home directory" line (see _START_NOISE)."""
        self._start_noise -= len(data)
        found = _START_NOISE.search(data)
        if found is None:
            return data
        self._start_noise = 0            # (once per connection)
        if not self._home_said:          # (once per session: it comes at every connect)
            self._home_said = True
            said = found.group().decode("utf-8", "replace").strip()
            home = said[len("Could not chdir to home directory "):].split(":")[0]
            self.log.emit(f"[INFO] {self.session.get('name', '')}: the user has no home "
                          f"folder there ({home}); normal on many embedded targets")
        return data[:found.start()] + data[found.end():]

    def _show_held_output(self):
        """The connection ends or is replaced: what the start line held back is
        shown once the output still on its way has gone through the hold (in
        order, the line's echo still dropped if its mark comes), and before
        any notice that follows."""
        hold = self._ls_hold
        if hold is not None:
            self.term.after_output(lambda: self._release_ls_hold(hold))

    def _release_ls_hold(self, hold=None):
        """No mark in time (a shell that ran the line otherwise), or the
        connection ended: what was held is shown as it came. *hold*: only that
        hold (the timer of a line typed on an earlier connection does nothing)."""
        if hold is not None and self._ls_hold is not hold:
            return
        hold, self._ls_hold = self._ls_hold, None
        if hold is None or self._closed:
            return
        held, echo = bytes(hold[0]), self._line_echo
        at = _echo_at(held, echo)
        if echo and (at < 0 or held.find(b"\n", at) < 0):
            # the echo has not come (a slow target), or not to its end: it is
            # still left out when it comes, for a while (see _drop_late_echo)
            budget = self._line_len + _LATE_ECHO_SLACK - (len(held) - at if at >= 0 else 0)
            self._late_echo = (echo, time.monotonic() + _LATE_ECHO_S, at >= 0, budget)
            begun = _echo_begun(held, echo) if at < 0 else 0
            if begun:                    # (it comes letter by letter)
                held = held[:-begun] + self._keep_late_tail(held[-begun:])
        if held:
            # (through the Tab list's filter; the line's echo is never shown)
            self.term.feed_output(_without_echo(held, echo))

    def _keep_late_tail(self, tail: bytes) -> bytes:
        """*tail* may be the first letters of the echo: kept until more comes, shown
        when nothing does."""
        self._late_tail = tail
        qtutil.single_shot(_LATE_TAIL_MS, self, lambda: self._show_late_tail(tail))
        return b""

    def _show_late_tail(self, tail: bytes):
        if self._late_tail is tail and tail and not self._closed:
            self._late_tail = b""
            self.term.feed_output(tail)

    def _drop_late_echo(self, data: bytes) -> bytes:
        """*data* without the start line's echo that came after its hold
        ended: from where it begins to the end of its line (no more than the
        line's own length and a little: output that never ends a line, a
        program in raw mode, is shown)."""
        echo, until, dropping, budget = self._late_echo
        data, self._late_tail = self._late_tail + data, b""
        if time.monotonic() > until:
            self._late_echo = None
            return data
        head = b""
        if not dropping:
            at = data.find(echo)
            if at < 0:
                begun = _echo_begun(data, echo)
                return data[:-begun] + self._keep_late_tail(data[-begun:]) if begun else data
            head, data = data[:at] + b"\r\x1b[K", data[at:]
        end = data.find(b"\n")
        if (len(data) if end < 0 else end) > budget:
            self._late_echo = None       # too long for the echo: not the echo
            return head + data
        if end < 0:                      # its line goes on in the next output
            self._late_echo = (echo, until, True, budget - len(data))
            return head
        self._late_echo = None
        return head + data[end + 1:]

    def _drop_reader(self):
        """Stop the current reader without waiting on the GUI thread. It is
        parked, so it can finish on its own and is never destroyed mid-run."""
        reader, self.reader = self.reader, None
        if reader is not None:
            reader.stop()
            qtutil.park_thread(reader)

    def _drop_writer(self):
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()

    def _on_write_error(self, exc):
        self._write_gate.emit(f"[ERROR] send: {exc}")    # (on the writer thread)

    def _on_connected(self, handler, shell):
        if self._closed:                   # the tab was closed while connecting
            _close_handler(handler)
            return
        # re-entrant: this also runs on a successful auto/Shift+R reconnect, so
        # tear down the previous connection's pieces first.
        was_reconnect = self._reconnecting
        self._reconnecting = self._connecting = False
        self._hold_waits, self.quiet_drop, self._asked_asleep = "", False, False
        self._sync_reconnect()
        self._reconnect_until = 0.0
        self._connected_at = time.monotonic()
        self.term.reconnect_armed = False
        self._release_ls_hold()          # (the previous connection's: before its end)
        self._drop_reader()
        self._drop_writer()
        previous = self.handler
        self.handler = handler
        self.shell = shell
        if previous is not None and previous is not handler:
            # a reconnect made a NEW handler; the old one (and its jump host
            # connection) used to be left open for the life of the app
            _close_handler(previous, self.logs_tab.end_stream())
        if shell is None:
            self._on_no_shell()
            return
        self._shell_until = 0.0
        host = self.session.get("host")
        os_name = getattr(handler, "known_os", "") or ""
        self.status.setText("  ·  ".join(x for x in (
            _address(self.session), os_name, f"connected {time.strftime('%H:%M')}") if x))
        self.log.emit(f"[OK] {self.session['name']}: "
                      f"{'reconnected' if was_reconnect else 'connected'}")
        lost, self._lost_at = self._lost_at, None
        if was_reconnect:
            away = f" · was away {_away(time.monotonic() - lost)}" if lost is not None else ""
            self.term.notice(_state_line(self.term.cols, f"reconnected {_now()}{away}", _GREEN),
                             line=True)
        else:
            self._welcome_banner()
        chan = shell.channel
        chan.settimeout(0.1)               # the reader's; the writer copes with it
        # keystrokes, pastes and resizes go out on a thread of their own
        self._writer = Writer(_channel_writer(chan), on_error=self._on_write_error,
                              name="ssh-input")
        self._typed_seq, self._had_shell, self._not_sent_said = None, True, False
        self.reader = ReaderThread(_channel_reader(chan))
        self.reader.closed.connect(self._on_disconnected)
        self.reader.start()
        # the GUI drains on a timer, and is told when output had to be skipped
        self._ls_input_seen = False
        self._ls_last_output = time.monotonic()
        self._start_noise = _START_NOISE_BYTES
        self._late_echo, self._late_tail = None, b""
        self._stop_ls_line()
        self.term.set_source(self._shown_output(self.reader), self.reader.take_dropped)
        probe = self.sender() if hasattr(self.sender(), "ls_colours") else self._ct
        self._ls_wanted = bool(getattr(probe, "ls_colours", False))
        self._ls_linux = bool(getattr(probe, "linux", False))
        self._log_timings(getattr(probe, "timings", None))
        self._start_ls_line()            # (the ls alias, the Tab list's set-up, or nothing)
        # (before connected: what a host sends from that signal counts as typed,
        # and no setup line goes in after it)
        self._start_tab_completion(handler)
        # what was typed before the first shell was there goes to it now
        early, self._early = self._early, b""
        if early and not was_reconnect:
            self._send(early)
        # only now: a host that sends its first line from this signal (as
        # EMBEDDING.md shows) had it dropped while there was no writer yet
        self.connected.emit(True, f"{'Reconnected' if was_reconnect else 'Connected'} to {host}")
        # keyboard Ctrl-C should also drop the buffered flood, not just the button
        self.term.on_interrupt = lambda: self.reader.flush() if self.reader else None
        self._on_term_resize(self.term.cols, self.term.rows)

        # focus the working terminal FIRST so an SFTP hiccup can't steal it
        self.logs_tab.set_handler(handler)
        self.inner.setCurrentIndex(0)
        split_view.focus_terminal(self)

        # populate the SFTP tab — never let an SFTP error break the session
        rebind = getattr(self.sftp_page, "rebind", None)
        if callable(rebind):
            # a reconnect: the browsers keep their queues, transfer history and
            # open editors, and just carry on over the new connection
            for page in [self.sftp_page, *self._more_files]:
                try:
                    page.rebind(handler)
                except Exception as exc:
                    self.log.emit(f"[ERROR] SFTP browser: {exc}")
            return
        try:
            browser = FileBrowser(handler)        # local | remote + transfers
            browser.log.connect(self.log)
            browser.notify.connect(self.notify)
            browser.new_tab_requested.connect(self.add_files_tab)
            idx = self.inner.indexOf(self.sftp_page)
            self.inner.removeTab(idx)
            self._discard_sftp_page()
            self.sftp_page = browser
            self.inner.insertTab(idx, browser, FILES_PAGE)
            self._hold_files()
        except Exception as exc:
            self.log.emit(f"[ERROR] SFTP browser unavailable: {exc}")

    def add_files_tab(self, remote_dir=".", local_dir=None):
        """Another file browser on this connection (its New tab button), in
        *remote_dir* and *local_dir*, as a tab of its own with a close button.
        Returns it (None if there is no connection)."""
        if self._closed or self.handler is None:
            return None
        try:
            browser = FileBrowser(self.handler, local_start=local_dir or "",
                                  remote_start=remote_dir or ".", save_start=False)
        except Exception as exc:
            self.log.emit(f"[ERROR] SFTP browser unavailable: {exc}")
            return None
        browser.log.connect(self.log)
        browser.notify.connect(self.notify)
        browser.new_tab_requested.connect(self.add_files_tab)
        self._more_files.append(browser)
        self._files_opened += 1
        self._hold_files()
        # before Logs (its stand-in while Logs is in a split keeps its place)
        at = next((i for i in range(self.inner.count()) if self.inner.tabText(i) == "Logs"),
                  self.inner.indexOf(self.logs_tab))
        index = self.inner.insertTab(at if at >= 0 else self.inner.count(), browser,
                                     f"{FILES_PAGE} {self._files_opened}")
        close = QToolButton()
        close.setObjectName("innerTabClose")
        close.setIcon(glyphs.close_icon())
        close.setAutoRaise(True)
        close.setFixedSize(18, 18)
        close.setFocusPolicy(Qt.NoFocus)
        close.setToolTip("Close this file browser")
        close.clicked.connect(lambda: self.close_files_tab(browser))
        self.inner.tabBar().setTabButton(index, QTabBar.RightSide, close)
        self.inner.setCurrentIndex(index)
        return browser

    def close_files_tab(self, browser, ask=True) -> bool:
        """Close a file browser opened by New tab — asking first while it still
        has transfers to finish (closing cancels them)."""
        if browser not in self._more_files:
            return False
        if ask and browser.transferring and QMessageBox.question(
                self, "Close file browser",
                "This file browser is still transferring files.\n\n"
                "Close it and cancel the transfers?") != QMessageBox.Yes:
            return False
        if browser not in self._more_files:      # the session closed meanwhile
            return False
        split_view.give_back(self, browser)      # out of the Split tab first
        self._more_files.remove(browser)
        try:
            browser.close_browser()
        except Exception:
            pass
        index = self.inner.indexOf(browser)
        if index >= 0:
            self.inner.removeTab(index)
        browser.setParent(None)
        browser.deleteLater()
        return True

    def _discard_sftp_page(self):
        """Close and delete the page that is being replaced (removeTab only
        hides it — on every reconnect one more browser used to be left behind)."""
        old = self.sftp_page
        closer = getattr(old, "close_browser", None)
        if closer is not None:
            try:
                closer()
            except Exception:
                pass
        old.setParent(None)
        old.deleteLater()

    def _on_disconnected(self):
        # the reader signals this when the channel ends: either the remote shell
        # ended (exit / logout, or an account whose shell quits at once) — then
        # it stays down until Shift+R — or the link died, and it reconnects
        # automatically for ~30 s
        sender = self.sender()
        if isinstance(sender, ReaderThread) and sender is not self.reader:
            return                       # a replaced reader's end, late: not this connection's
        if self._user_closed:
            return
        self._drop_writer()              # (what is typed from now on is not sent: _send)
        if self._reconnecting:
            return
        self._show_held_output()         # (what came before the end, shown first)
        status = self._exit_status()
        if status is not None:
            self._on_shell_ended(status)
            return
        held = self._held_now()
        if held:
            self._wait_held(*held)
            self.connected.emit(False, f"Disconnected from {self.session.get('host')}")
            return
        self.connected.emit(False, f"Disconnected from {self.session.get('host')}")
        # a connection that dies right after it opened would otherwise be
        # retried in a tight connect / drop loop
        lived = time.monotonic() - self._connected_at
        self._quick_drops = self._quick_drops + 1 if lived < _QUICK_DROP else 0
        delay = min(_MAX_BACKOFF, 2.0 ** self._quick_drops) if self._quick_drops else 0.0
        self._start_reconnect(delay=delay)

    def _on_no_shell(self):
        """Signed in, but no shell opened. Right after a restart an embedded target
        takes the login before it can start one: the connection is made again for
        a minute. A server that says no to a shell is not asked again."""
        now = time.monotonic()
        waiting = self._shell_until > 0.0
        if not waiting:
            self._shell_until = now + _SHELL_WAIT
        left = self._shell_until - now
        if left <= 0 or getattr(self._ct, "shell_refused", False):
            self._shell_until = 0.0
            self._on_fail("Connected, but the interactive shell could not open.")
            return
        if not waiting:
            self.log.emit(f"[WARN] {self.session['name']}: connected, but no shell opened (the "
                          f"target may still be starting); trying again for "
                          f"{_SHELL_WAIT:.0f} s")
            self.term.notice("\x1b[90m  connected, no shell yet: the target may still be "
                             "starting · trying again\x1b[0m\r\n".encode("utf-8"), line=True)
        self._reconnecting = True
        self._sync_reconnect()
        self.term.reconnect_armed = False
        self._reconnect_until = time.time() + left
        self.status.setText("Waiting for the target's shell…")
        qtutil.single_shot(_SHELL_RETRY_MS, self, self._try_reconnect)

    def _exit_status(self):
        """The shell's exit status (-1 if none came) when the remote shell ended
        on its own, or None when the link died and it should reconnect.

        Decided on the TRANSPORT, not the channel: when the connection dies,
        paramiko closes every channel and sets its exit status event too (with
        status -1), so "the channel has an exit status" was true for a VPN drop
        or a reboot as well, and nothing reconnected. With the transport still
        up, the shell itself ended (exit, logout, an account whose shell quits)."""
        chan = getattr(self.shell, "channel", None)
        if chan is None:
            return None
        if hasattr(type(chan), "how_it_ended"):
            return chan.ended                # (asked by the reader at the end: this is the window's thread)
        try:
            transport = chan.get_transport()
            alive = transport is not None and transport.is_active()
        except Exception:
            alive = False
        if not alive:
            return None
        try:
            return chan.exit_status if chan.exit_status_ready() else -1
        except Exception:
            return -1

    def _on_shell_ended(self, status):
        host = self.session.get("host")
        self._quick_drops = 0
        self.status.setText(f"Session ended — {host}")
        how = f" (exit status {status})" if status not in (None, -1) else ""
        if self._lost_at is None:
            self._lost_at = time.monotonic()
        self.term.notice(_state_line(self.term.cols, f"the remote shell ended {_now()}{how} · "
                                     f"Shift+R reconnects", _RED), line=True)
        self.term.reconnect_armed = True
        self.log.emit(f"[INFO] {self.session.get('name')}: the remote shell ended{how}")
        self.connected.emit(False, f"Session ended on {host}")

    def _start_reconnect(self, window: float = 30.0, delay: float = 0.0, asked: bool = False):
        self._drop_writer()
        if self._lost_at is None:
            self._lost_at = time.monotonic()
        self._show_held_output()         # (before the notice; once only)
        self._reconnecting = True
        self._sync_reconnect()
        self.term.reconnect_armed = False
        self._reconnect_until = time.time() + delay + window
        self.status.setText("Connection lost — reconnecting…")
        wait = f" in {delay:.0f} s, then" if delay else ""
        what = (f"reconnecting {_now()} · for {window:.0f} s" if asked else
                f"connection lost {_now()} · reconnecting{wait} for {window:.0f} s")
        self.term.notice(_state_line(self.term.cols, what, _GREY), line=True)
        if delay:
            # the tab as context: closed and deleted meanwhile, it does not run
            qtutil.single_shot(int(delay * 1000), self, self._try_reconnect)
        else:
            self._try_reconnect()

    def _try_reconnect(self):
        if self._reconnecting and not self._user_closed:
            held = self._held_now()
            if held:                     # (a hold came meanwhile: the connection waits for it)
                self._wait_held(*held)
                return
            self._connect()      # fail routes to _on_reconnect_fail while reconnecting

    def _on_reconnect_fail(self, msg):
        if self._user_closed:
            return
        held = self._held_now()
        if held:
            self._wait_held(*held)
            return
        if time.time() < self._reconnect_until:
            qtutil.single_shot(3000, self, self._try_reconnect)   # (no line: no new state)
            return
        # window elapsed -> stop and let the user retry with Shift+R
        self.setup_bar.offer(getattr(self._ct, "no_ssh_server_on", ""))
        self._reconnecting = False
        self._sync_reconnect()
        self.status.setText("SSH connection closed")
        self.term.notice(_state_line(self.term.cols, f"SSH closed {_now()} · Shift+R reconnects",
                                     _RED), line=True)
        self.term.reconnect_armed = True
        split_view.focus_terminal(self)
        self.quiet_drop = bool(holds.HOLDS.asleep_reason(self.session.get("host")))   # (the target is known to be off: no card)
        self._asked_asleep = False       # (the next loss while it sleeps waits again)
        self.connected.emit(False, f"SSH connection closed: {self.session.get('host')}")

    def reconnect_for(self, window: float, delay: float = 0.0) -> bool:
        """A host's `reconnect`: it powered the target off and on, which boots for longer
        than a lost connection is tried by itself. Connects again after *delay* s and goes
        on trying for *window* s; a reconnect under way goes on at least that long. A
        connection still open is made anew (the old one is closed when the new one is
        there). False, and nothing done, when the user has closed the session."""
        if self._user_closed or self._closed or holds.HOLDS.ssh_waits(self.session):
            return False
        if self._reconnecting:
            self._reconnect_until = max(self._reconnect_until, time.time() + delay + window)
            return True
        self._quick_drops = 0
        self._asked_asleep = True        # (the host knows: it is up again)
        self._start_reconnect(window=window, delay=delay, asked=True)
        return True

    def _held_now(self):
        """What a lost connection waits for now: ("ssh", why) while SSH waits, ("asleep", why) while the target is asleep and
        no one asked for a reconnect; None: it is tried again as usual."""
        why = holds.HOLDS.ssh_waits(self.session)
        if why:
            return "ssh", why
        why = holds.HOLDS.asleep_reason(self.session.get("host"))
        if why and not self._asked_asleep:
            return "asleep", why
        return None

    def _hold_files(self) -> None:
        """While SSH waits or the window is watch only, the Files pages take nothing (greyed; a copy under way goes on)."""
        held = holds.HOLDS.input_refusal(self.session)
        for page in [getattr(self, "sftp_page", None), *getattr(self, "_more_files", [])]:
            if isinstance(page, FileBrowser):
                page.setEnabled(not held)
                page.setToolTip(held)

    def _wait_held(self, kind: str, why: str) -> None:
        """The connection is lost and waits: not tried again, one calm line, no card (``quiet_drop``)."""
        self._drop_writer()
        if self._lost_at is None:
            self._lost_at = time.monotonic()
        self._show_held_output()
        self._reconnecting = False
        self._sync_reconnect()
        self.quiet_drop = True
        self.term.reconnect_armed = True     # Shift+R: one reconnect (while SSH waits it says so instead)
        if self._hold_waits != kind:
            self._hold_waits = kind
            text = f"SSH waits: {why} · it connects again when that ends" if kind == "ssh" else f"{why} · Shift+R reconnects now"
            self.term.notice(_state_line(self.term.cols, text, _GREY), line=True)
            self.log.emit(f"[INFO] {self.session.get('name')}: the connection waits ({why})")
        self.status.setText("Waiting — " + why)

    def _holds_changed(self) -> None:
        """A hold began or ended: a reconnect under way stops while SSH waits; a connection that waited for SSH connects again
        once that ends (for a target that slept, the host's `reconnect` or Shift+R brings it back)."""
        if self._closed or self._user_closed:
            return
        self._hold_files()
        if holds.HOLDS.ssh_waits(self.session):
            if self._reconnecting:
                self._wait_held("ssh", holds.HOLDS.ssh)
            return
        if self._hold_waits == "ssh" and self._writer is None:
            self._hold_waits = ""
            self._quick_drops = 0
            self._start_reconnect(window=60.0, asked=True)
        elif self._hold_waits == "asleep" and not holds.HOLDS.asleep_reason(self.session.get("host")):
            self._hold_waits = ""

    def _manual_reconnect(self):
        if self._user_closed or self._reconnecting:
            return
        why = holds.HOLDS.ssh_waits(self.session)
        if why:                          # (Shift+R while SSH waits: it still waits)
            self.term.notice(_state_line(self.term.cols, f"SSH waits: {why} · it connects again when that ends", _GREY),
                             line=True)
            return
        self._asked_asleep = True        # (asleep: this one reconnect goes its way)
        self.connected.emit(False, f"Reconnecting to {self.session.get('host')}")
        self.term.reconnect_armed = False
        self._quick_drops = 0              # asked for: no back-off
        self._start_reconnect(asked=True)

    def _check_link(self):
        """Typed, and nothing at all came back since: is the connection alive?
        A target that lost power leaves its TCP connection open here, and what
        was typed went nowhere until TCP gave up. Asked on a thread of its own
        (a session channel opened and closed, see SSHHandler._link_alive); a
        dead link is closed there, and the session reconnects as after any drop."""
        typed, self._typed_seq = self._typed_seq, None
        handler = self.handler
        if (typed is None or self._closed or self._reconnecting or self._writer is None
                or handler is None or self._output_seq != typed):
            return
        gate = self._link_gate
        wait = _LINK_CHECK_S                     # (None: the engine's own)

        def check():
            # where the connection lives: the session's worker (or this process); a dead one is closed there
            from .. import far
            try:
                alive = beside(handler, far.link_alive, handler, wait)
            except Exception:                    # (a worker that has ended: its session hears so by itself)
                return
            gate.emit(handler, alive)
        threading.Thread(target=check, name="nikshbridge-link-check", daemon=True).start()

    def _on_link_checked(self, handler, alive):
        if not alive and handler is self.handler and not self._closed:
            self.log.emit(f"[WARN] {self.session.get('name', '')}: typed, and nothing came "
                          f"back; the connection does not answer: reconnecting")

    def _on_fail(self, msg):
        self._connecting = False
        self._early = b""                  # (never sent later to a shell that opens another time)
        self.setup_bar.offer(getattr(self._ct, "no_ssh_server_on", ""))
        self._sync_reconnect()
        self.status.setText("Connect failed")
        self.term.notice(f"\r\n\x1b[31m[connect failed]\x1b[0m {msg}\r\n".encode())
        self.log.emit(f"[ERROR] {self.session['name']}: {msg}")
        self.failed.emit(f"{self.session.get('name')}: {msg}")

    def _start_tab_completion(self, handler):
        """NikShBridge's Tab list for this shell (a new one on a reconnect);
        never on a Windows target, whose shells keep their own Tab."""
        self._stop_tab_completion()
        if (getattr(handler, "known_os", "") or "") == "windows":
            return
        from .tab_completion import TabCompleter
        # (its prompt set-up goes out in the line typed at the session's start)
        self._tabs = TabCompleter(self.term, handler, self._send)

    def _stop_tab_completion(self):
        tabs, self._tabs = self._tabs, None
        if tabs is not None:
            tabs.close()

    def _send(self, data: bytes):
        """Queue input for the shell; never blocks. Ctrl-C is an interrupt: what
        is still queued (the rest of a paste) is dropped and it goes first.
        Before the first shell is there what is typed waits for it (Ctrl-C drops
        it); with the connection lost, what is typed is not sent, then or later,
        and the terminal says so once."""
        writer = self._writer
        typed = not _TERMINAL_REPLY.fullmatch(data)
        if typed and holds.held_input(self, self.term, self.session, data):
            return                       # (SSH waits, or watch only: not sent)
        if writer is None:
            if typed and self._connecting:
                self._early = b"" if data == b"\x03" else (self._early + data)[:4096]
            elif typed and self._had_shell and not self._closed and not self._not_sent_said:
                self._not_sent_said = True
                self.term.notice(_NOT_SENT, line=True)
            return
        if typed:
            self._ls_input_seen = True       # typed: the start line is not typed now
            self.term.user_sent(data)
            if self._typed_seq is None:
                self._typed_seq = self._output_seq
                qtutil.single_shot(int(_NO_ANSWER_S * 1000), self, self._check_link)
        if self._tabs is not None:
            self._tabs.sent(data)
        if data == b"\x03":
            writer.interrupt(data)
        else:
            writer.send(data)

    def _send_cmd(self, command: str):
        """Used by the one-click Quick buttons (slog2info/journalctl/…)."""
        self._send((command + "\n").encode("utf-8"))
        self.term.setFocus()

    def _welcome_banner(self):
        """The intro, in the terminal on first connect: three lines, a frame
        with the session's kind, name, address, OS and jump host (see intro.py)."""
        # the connect thread already probed the OS; this never hits the network
        osname = getattr(self.handler, "known_os", "") or ""
        self.term.notice(intro.build(intro.ssh_chips(self.session, osname),
                                     self.term.cols).encode("utf-8"))

    # ---- the page bar ----
    def _close_page_at(self, index):
        """A middle click on a page: closes it if it is a file browser opened
        by New tab (the others stay)."""
        page = split_view.real_page(self, self.inner.widget(index))
        if page in self._more_files:
            self.close_files_tab(page)

    def _page_menu(self, index, pos):
        page = split_view.real_page(self, self.inner.widget(index))
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.addAction(glyphs.icon("plus", "blue"), "New file transfer page",
                       lambda: self.add_files_tab()).setEnabled(self.handler is not None)
        if page in self._more_files:
            menu.addAction(glyphs.close_icon(), "Close this file browser",
                           lambda: self.close_files_tab(page))
        menu.exec(pos)

    def set_compact(self, compact: bool) -> None:
        """View › Layout: Compact (icons only, slimmer rows) or Standard."""
        self.page_bar.set_compact(compact)
        set_row_compact(self.toolbar, compact)
        for page in [self.sftp_page, *self._more_files]:
            setter = getattr(page, "set_compact", None)
            if callable(setter):
                setter(compact)

    def _interrupt(self):
        """Send Ctrl-C to the shell and immediately drop the buffered backlog, so
        a flood (slog2info -w / journalctl -f) stops on screen at once instead of
        trickling for seconds. Then refocus so the prompt + keyboard return."""
        self._send(b"\x03")
        try:
            if self.reader:
                self.reader.flush()        # discard not-yet-shown flood
        except Exception:
            pass
        self.term.setFocus()

    def _on_term_resize(self, cols, rows):
        # a window-change request is an SSH message like any other: it waits for
        # a rekey just the same, so it goes through the writer (latest size only)
        shell, writer = self.shell, self._writer
        if shell is not None and writer is not None:
            writer.call(lambda: shell.resize(cols, rows), key="resize")

    def _on_inner_tab(self, index):
        # keep the terminal focused so keystrokes reach the shell
        if self.inner.tabText(index) == "Terminal":
            split_view.focus_terminal(self)

    def close_session(self):
        """Shut the session down. Never waits on the GUI thread, and leaves
        nothing that could call back into this widget (it is deleted next)."""
        if self._closed:
            return
        self._closed = True
        self._engine_log.close()          # the handler outlives us on a teardown thread
        self._write_gate.close()
        self._link_gate.close()
        self._user_closed = True          # stop any auto-reconnect
        self._reconnecting = False
        # a connect still in flight is stopped (to a machine that does not
        # answer it went on for its whole timeout, every retry, and a host
        # program that quit meanwhile was aborted by Qt); if it got through
        # anyway, what it opened is closed
        _stop_connect(self._ct)
        qtutil.park_thread(self._ct, orphan={"ok": lambda h, _shell: _close_handler(h)})
        logs = ()
        try:
            logs = self.logs_tab.close_tab()
        except Exception:
            pass
        self._stop_tab_completion()
        self._drop_reader()
        self._drop_writer()
        closer = getattr(self.sftp_page, "close_browser", None)
        if closer is not None:
            try:
                closer()
            except Exception:
                pass
        for page in self._more_files:
            try:
                page.close_browser()
            except Exception:
                pass
        self._more_files = []
        try:
            self.term.cleanup()
        except Exception:
            pass
        handler, self.handler, self.shell = self.handler, None, None
        _close_handler(handler, logs)


_CLOSE_WAIT_S = 10.0         # s a program asked to close has before the port is tried
_END_LINE = "End {name} ends that one program at once (PID {pid}), as Task Manager does: what it has open there is lost."


def _port_in_use_box(parent, dev, holder, why=None):
    """The question when *dev* is in use: by *holder* (port_holder.Holder), or by
    a program Windows does not name. (box, Close-and-connect or None, Try again,
    Cancel); Cancel is the default. *why*: (headline, what to do) when asking the
    holder to close did not work: then End {name} (PID n) in Close's place."""
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle("Serial port in use")
    box.setTextFormat(Qt.PlainText)
    close = None
    if holder is not None and why:
        headline, info = why
        box.setText(headline)
        if holder.created:                       # (without its start, the number cannot be told to be still that program)
            box.setInformativeText(f"{info}\n\n" + _END_LINE.format(name=holder.name, pid=holder.pid))
            close = box.addButton(f"End {holder.name} (PID {holder.pid})", QMessageBox.DestructiveRole)
        else:
            box.setInformativeText(info)
    elif holder is not None:
        box.setText(f"{dev} is in use by {holder.name}")
        when = f" · started {holder.started} by you" if holder.started else " · yours"
        box.setInformativeText(
            f"{holder.exe} · PID {holder.pid}{when}\n\nClose it to use {dev} here. "
            f"{holder.name} is asked to close like a normal close; only this one program.")
        close = box.addButton(f"Close {holder.name} and connect", QMessageBox.AcceptRole)
    else:
        box.setText(f"{dev} is in use by another program - NikShBridge cannot see which")
        box.setInformativeText("It may run as administrator or as another user. Close it "
                               "there, then try again.")
    retry = box.addButton("Try again", QMessageBox.ActionRole)
    cancel = box.addButton(QMessageBox.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, close, retry, cancel


def _ask_port_in_use(parent, dev, holder, why=None) -> str:
    """"close" ("end" when *why* is given), "retry" or "cancel"."""
    box, close, retry, _cancel = _port_in_use_box(parent, dev, holder, why=why)
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    if close is not None and clicked is close:
        return "end" if why else "close"
    return "retry" if clicked is retry else "cancel"


class _SerialConnectThread(QThread):
    ok = Signal(object)
    fail = Signal(str)

    def __init__(self, device, baud):
        super().__init__()
        self.device, self.baud = device, baud
        self.fail_kind = ""            # the engine's answer: "busy", "missing" or "error"
        self.ports_now = None          # missing: the serial ports there are now

    def run(self):
        try:
            # a short read timeout: the reader asks for whatever has arrived, and
            # this bounds how long it takes to notice the tab was closed
            h = SerialHandler(self.device, baudrate=self.baud, safe=True,
                              quiet=True, timeout=0.1)
            res = h.open()
            if isinstance(res, OperationResult) and not res.success:
                self._failed(res.error, str(res.error)); return
            self.ok.emit(h)
        except Exception as exc:
            self._failed(exc, f"{type(exc).__name__}: {exc}")

    def _failed(self, exc, text):
        # what the engine says it was (not guessed from the words, which a port
        # in use and one that is not there share: "could not open")
        self.fail_kind = getattr(exc, "kind", "") or ""
        if self.fail_kind == "missing":
            try:
                self.ports_now = [port["device"] for port in list_serial_ports()]
            except Exception:
                self.ports_now = None
        self.fail.emit(text)


class _SerialSshConnectThread(QThread):
    """Connect the SSH handler and check whether the target serial port is busy
    (so the GUI can ask before forcibly taking it). Serial-over-SSH then runs a
    native bridge channel via handler.serial_bridge()."""
    ok = Signal(object, bool)       # handler, busy
    fail = Signal(str)

    def __init__(self, cfg, device, log_callback=None):
        super().__init__()
        self.cfg = cfg
        self.device = device
        self._log = log_callback
        self._cancel = threading.Event()
        self._handler = None             # ours until it is handed over (ok)
        self.no_ssh_server_on = ""       # (see SSHConnectionError), set before fail

    def cancel(self):
        """The tab closed: stop connecting (within a fraction of a second), and
        what is asked of the target after the login."""
        self._cancel.set()
        handler = self._handler
        if handler is not None and self.isRunning():
            qtutil.run_teardown(lambda: handler.disconnect(sticky=True), "stop-connect")

    def run(self):
        h = None
        try:
            h = self._handler = SSHHandler(self.cfg, safe=True, quiet=True,
                                           log_callback=self._log)
            res = h.connect(cancel=self._cancel)
            if isinstance(res, OperationResult) and not res.success:
                self.no_ssh_server_on = getattr(res.error, "no_ssh_server_on", "")
                self.fail.emit(str(res.error)); return
            busy = False
            try:
                busy = bool(h.serial_in_use(self.device, mode="auto"))
            except Exception:
                busy = False
            self._handler = None
            self.ok.emit(h, busy)
        except Exception as exc:
            self.fail.emit(f"{type(exc).__name__}: {exc}")
        finally:
            if self._handler is not None:    # not handed over: nobody else closes it, nor its worker
                self._handler = None
                try:
                    h.disconnect(sticky=True)
                except Exception:
                    pass


class SerialSessionWidget(StripPage):
    session_kind = "serial"
    log = Signal(str)
    connected = Signal(bool, str)
    failed = Signal(str)
    ssh_setup_asked = Signal(str, dict)

    def __init__(self, session: dict, password: str = "", jump_password: str = "",
                 parent=None):
        super().__init__(parent)
        self.session = session
        self.password = password
        self.jump_password = jump_password
        self.via_ssh = bool(session.get("via_ssh"))
        self.handler = None
        self.shell = None
        self.reader = None
        self.bridge_chan = None        # raw SSH channel for native serial-over-SSH
        self._jobs: set = set()        # worker threads (bridge open)
        self._closed = False
        self._released = False         # its port is another program's for now (release_port)
        self._freeing = []             # … and still being closed: who waits for that
        self._reopen = False           # … and wanted back as soon as that is done
        self._engine_log = _EngineLog(self.log, session.get("name", ""))
        self._write_gate = qtutil.SignalGate(self.log)   # the writer thread's errors
        self._writer = None            # sends keystrokes / pastes off the GUI thread
        self._early = b""              # typed before the port first opened: it goes there then
        self._never_open = True

        # its one page, Terminal, on the page bar at the left
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        self.page_bar = PageBar(page=("Terminal", "terminal", "teal"))
        lay.addWidget(self.page_bar)
        # the page: its row of buttons over the terminal (a split view lends it)
        self.term_page = QWidget()
        body = QVBoxLayout(self.term_page); body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        lay.addWidget(self.term_page, 1)
        dev = session.get("device") or ("/dev/ser1" if self.via_ssh else "COM5")
        self.status = QLabel(f"{dev}  ·  opening…")
        self.status.setObjectName("pageStatus")
        # its row of buttons (NO input box) — this is a native terminal: click
        # in it and type directly; keystrokes go straight to the port.
        self.toolbar, crow = page_row()
        ctrlc = row_button("Ctrl-C", "stop", "on-danger", role="danger",
                           tip="Send Ctrl-C (0x03) to the port to interrupt a running command")
        ctrlc.clicked.connect(self._interrupt)
        crow.addWidget(ctrlc)
        crow.addWidget(row_separator())
        paste = row_button("Paste", "paste", "blue", "Paste the clipboard to the port")
        paste.clicked.connect(lambda: (self.term.paste_clipboard(), self.term.setFocus()))
        clr = row_button("Clear", "eraser", "amber",
                         "Clear the screen (what was on it stays in the scrollback)")
        clr.clicked.connect(lambda: (self.term.clear(), self.term.setFocus()))
        copy_all = row_button("Copy all", "copy", "blue",
                              "Copy all of this terminal's output to the clipboard")
        copy_all.clicked.connect(lambda: self.term.copy_all())
        save = row_button("Save output", "save", "teal", "Save all of this terminal's output…")
        save.clicked.connect(lambda: self.term._save_output())
        crow.addWidget(paste); crow.addWidget(clr); crow.addWidget(copy_all)
        crow.addWidget(save)
        self.latest = LatestButton()
        crow.addWidget(self.latest)
        cmds = [c.strip() for c in (session.get("quick_cmds") or "").split(",") if c.strip()]
        if cmds:
            crow.addWidget(row_separator())
            crow.addWidget(row_label("Quick"))
        for cmd in cmds:
            b = quick_button(cmd, f"Send to the port: {cmd}")
            b.clicked.connect(lambda _=False, c=cmd: self._send_quick(c))
            crow.addWidget(b)
        crow.addStretch(1)
        crow.addWidget(self.status)
        self.term = Vt100Terminal(send_fn=self._send)
        self.term.save_base = lambda: labels.save_name(self.session)
        self.term.resized.connect(self._on_term_resize)
        self.latest.follow_terminal(self.term)
        body.addWidget(self.toolbar)
        self.setup_bar = SetupBar()
        self.setup_bar.asked.connect(self._ask_ssh_setup)
        body.addWidget(self.setup_bar)
        body.addWidget(self.term, 1)

        if self.via_ssh:
            cfg = self._cfg = config_from_session(session, password, jump_password)
            self._ct = _SerialSshConnectThread(
                cfg, session.get("device", "/dev/ser1"), self._engine_log)
            self._ct.ok.connect(self._on_ssh_ok)
            self._ct.fail.connect(self._on_fail)
            self._ct.start()
        else:
            self._ct = _SerialConnectThread(session.get("device", "COM5"),
                                            session.get("baud", 115200))
            self._ct.ok.connect(self._on_open_local)
            self._ct.fail.connect(self._on_fail)
            self._ct.start()

    def _ask_ssh_setup(self, host):
        self.ssh_setup_asked.emit(host, login_for(self._cfg, host))

    def _send_early(self):
        """The port is open: what was typed before it first opened goes there."""
        first, self._never_open = self._never_open, False
        early, self._early = self._early, b""
        if first and early:
            self._send(early)

    def _start_reader(self, read_fn):
        self.reader = ReaderThread(read_fn)
        # the port going away (unplugged, bridge ended, link dropped) used to
        # leave the tab silently showing "Open"
        self.reader.closed.connect(self._on_port_closed)
        self.reader.start()
        self.term.set_source(self.reader.pull, self.reader.take_dropped)
        split_view.focus_terminal(self)

    def _on_port_closed(self):
        if self._closed:
            return
        dev = self.session.get("device", "the port")
        self.status.setText(f"{dev} — closed")
        self.term.notice(f"\r\n\x1b[31m[{dev} closed — the port was unplugged or the "
                         f"link dropped; reopen the session to continue]\x1b[0m\r\n"
                         .encode("utf-8"))
        self.log.emit(f"[WARN] serial {dev} closed")
        self.connected.emit(False, f"Serial {dev} closed")

    # --- local serial (native interactive) ---
    def _on_open_local(self, handler):
        if self._closed or self._released:
            _close_handler(handler)
            return
        self.handler = handler
        dev = self.session.get("device")
        self.status.setText(f"{dev}  ·  {self.session.get('baud')} baud  ·  open")
        self.log.emit(f"[OK] serial {dev} open")
        self._serial_banner(dev, self.session.get("baud"), False)

        def read_fn():
            # read_available returns what has arrived as soon as it arrives.
            # (ser.read(4096) waited for 4096 bytes or the whole timeout, so
            # every keystroke echoed up to a second late.)
            try:
                return handler.read_available()
            except Exception:
                return None

        # pyserial blocks until every byte is out: 4 KB at 9600 baud is 4 s.
        # Small chunks, so a Ctrl-C waits for at most ~0.5 s of a paste.
        self._writer = Writer(lambda data: handler.write_bytes(data, safe=False),
                              on_error=self._on_write_error, chunk=512,
                              name="serial-input")
        self._start_reader(read_fn)
        self._send_early()
        # only now: what a host sends from this signal reaches the port
        self.connected.emit(True, f"Serial {dev} open")

    # --- the port to another program for a while; the tab and its text stay ---
    def release_port(self, note: str = "", done=None) -> None:
        """Close this PC's serial port and keep the tab. *done()* is called on the
        GUI thread once the port is free. *note* (why) shows in the terminal."""
        if self.via_ssh:
            raise TypeError("release_port is for a serial port of this PC, not one over SSH")
        if self._closed:
            raise RuntimeError("the session is closed")
        done = done or (lambda: None)
        if self._released:
            self._reopen = False
            if self._freeing:
                self._freeing.append(done)
            else:
                done()
            return
        self._released = True
        self._early, self._never_open = b"", False      # (second reader: nothing typed meanwhile is sent when it opens again)
        dev = self.session.get("device", "the port")
        qtutil.park_thread(self._ct, orphan={"ok": lambda h, *_: _close_handler(h)})
        reader, self.reader = self.reader, None
        if reader is not None:
            reader.closed.disconnect(self._on_port_closed)      # (it was not unplugged)
            reader.stop()
            qtutil.park_thread(reader)
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
        handler, self.handler = self.handler, None
        self.status.setText(f"{dev}  ·  released")
        why = f": {note}" if note else ""
        self.term.notice(f"\r\n\x1b[33m[{dev} is released{why}]\x1b[0m\r\n".encode("utf-8"))
        self.log.emit(f"[INFO] serial {dev} released{why}")
        self._freeing.append(done)
        self.connected.emit(False, f"Serial {dev} released{why}")
        qtutil.run_job(self._jobs, (lambda: None) if handler is None else handler.close,
                       on_done=self._port_freed, on_fail=self._port_freed)

    def hold_port(self, why: str, done=None) -> bool:
        """The host reserves this port (``reserve_ports``): let it go, as release_port does, and keep it closed until
        :meth:`let_port_go_back`. False when it was let go already (by the host)."""
        if self.via_ssh or self._closed:
            return False
        if self._released:
            if done is not None:
                done()
            return False
        self._held_for_reservation = True
        self.release_port(f"reserved: {why}", done)
        return True

    def let_port_go_back(self) -> None:
        """The reservation ended: the port opens again, as reopen_port does."""
        if getattr(self, "_held_for_reservation", False):
            self._held_for_reservation = False
            if not self._closed:
                self.reopen_port()

    def _stays_reserved(self) -> bool:
        """A reserved port stays closed (the user's reconnect, a host's reopen_port): one line says why."""
        why = "" if self.via_ssh else holds.HOLDS.port_reason(self.session.get("device"))
        if why:
            dev = self.session.get("device", "the port")
            self._released = True
            self.status.setText(f"{dev}  ·  reserved")
            self.term.notice(f"\r\n\x1b[90m[{dev} stays closed: it is reserved: {why}]\x1b[0m\r\n".encode("utf-8"))
        return bool(why)

    def _port_freed(self, _result=None) -> None:
        waiting, self._freeing = self._freeing, []
        for done in waiting:
            done()
        if self._reopen:
            self._open_released()

    def reopen_port(self) -> None:
        """Open the released port again: ``connected`` follows, or ``failed`` (no
        question is asked; ask again when the other program is done)."""
        if self._closed:
            raise RuntimeError("the session is closed")
        if not self._released:
            return
        if self._stays_reserved():
            self._reopen = False
            return
        if self._freeing:
            self._reopen = True              # (as soon as it is closed)
        else:
            self._open_released()

    def _open_released(self) -> None:
        if self._stays_reserved():
            self._reopen = False
            return
        self._released = self._reopen = False
        dev = self.session.get("device", "COM5")
        self.status.setText(f"{dev}  ·  opening…")
        self._ct = _SerialConnectThread(dev, self.session.get("baud", 115200))
        self._ct.ok.connect(self._on_open_local)
        self._ct.fail.connect(self._on_reopen_fail)
        self._ct.start()

    def _on_reopen_fail(self, msg) -> None:
        if self._closed or self._released:
            return
        self._released = True                # reopen_port() tries again
        dev = self.session.get("device", "the port")
        self.status.setText(f"{dev}  ·  not open")
        self.term.notice(f"\r\n\x1b[31m[{dev} could not be opened again]\x1b[0m {msg}\r\n"
                         .encode("utf-8"))
        self.log.emit(f"[WARN] serial {dev} could not be opened again: {msg}")
        self.failed.emit(f"{self.session.get('name')}: {msg}")

    # --- serial over SSH: a NATIVE, bidirectional bridge (char-by-char, Tab
    #     completion, Ctrl-C all work). Keystrokes -> raw SSH channel -> port;
    #     port -> channel -> terminal. Closing the channel releases the port.
    def _on_ssh_ok(self, handler, busy=False):
        if self._closed:
            _close_handler(handler)
            return
        self.handler = handler
        dev = self.session.get("device", "/dev/ser1")
        baud = self.session.get("baud", 115200)
        force = False
        if busy:
            from PySide6.QtWidgets import QMessageBox
            r = QMessageBox.question(
                self, "Port already in use",
                f"{dev} is already in use on {self.session.get('host')}.\n\n"
                f"Open it anyway (this will take the port from whatever is "
                f"holding it)?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                self.status.setText(f"{dev} is in use — not opened")
                self.term.notice(f"--- {dev} is in use; not opened ---\r\n".encode())
                self.failed.emit(f"{self.session.get('name')}: {dev} in use")
                return
            force = True
        self.status.setText(f"Opening {dev} on {self.session.get('host')}…")
        # opening the bridge is an SSH round trip (plus up to several seconds of
        # retries on the remote when forcing) — not on the GUI thread
        qtutil.run_job(
            self._jobs,
            lambda: handler.serial_bridge(dev, baudrate=int(baud), mode="auto",
                                          force=force),
            on_done=self._on_bridge,
            on_fail=lambda msg: self._on_fail(f"could not open serial bridge: {msg}"))

    def _on_bridge(self, chan):
        if self._closed:
            try:
                chan.close()
            except Exception:
                pass
            return
        dev = self.session.get("device", "/dev/ser1")
        baud = self.session.get("baud", 115200)
        self.bridge_chan = chan
        chan.settimeout(0.1)               # the reader's; the writer copes with it
        self.status.setText(f"{dev}  ·  {baud} baud  ·  on {_address(self.session)}  ·  open")
        self.log.emit(f"[OK] serial-over-SSH {dev} (native bridge)")
        self._serial_banner(dev, baud, True)
        self._writer = Writer(_channel_writer(chan), on_error=self._on_write_error,
                              name="serial-bridge-input")
        self._start_reader(_channel_reader(chan))
        self._send_early()
        # only now: what a host sends from this signal reaches the port
        self.connected.emit(True, f"Serial over SSH: {dev}")
        # match the remote PTY to our terminal so the conpty doesn't pad the
        # output with stray blank lines.
        self._on_term_resize(self.term.cols, self.term.rows)

    def _on_write_error(self, exc):
        self._write_gate.emit(f"[ERROR] serial write: {exc}")   # (writer thread)

    def _on_term_resize(self, cols, rows):
        # keep the remote bridge's PTY the SAME size as our terminal — an oversized
        # (250x50) conpty was repositioning output across a taller screen, which is
        # what produced the stray blank lines in serial-over-SSH. (Through the
        # writer: an SSH request can wait seconds on a slow or rekeying link.)
        chan, writer = self.bridge_chan, self._writer
        if chan is None or writer is None:
            return

        def resize():
            if not chan.closed:
                chan.resize_pty(width=int(cols), height=int(rows))
        writer.call(resize, key="resize")

    def _retry_open(self):
        if self._stays_reserved():
            return
        self.status.setText("Retrying…")
        dev = self.session.get("device", "COM5")
        self._ct = _SerialConnectThread(dev, self.session.get("baud", 115200))
        self._ct.ok.connect(self._on_open_local)
        self._ct.fail.connect(self._on_fail)
        self._ct.start()

    def _on_fail(self, msg):
        if self._closed:
            return
        self._early, self._never_open = b"", False      # (never sent later, when it opens another time)
        self.status.setText("Open failed")
        self.setup_bar.offer(getattr(self._ct, "no_ssh_server_on", ""))
        dev = self.session.get("device", "the port")
        # a local port: the engine says whether it is in use or not there at
        # all; only without that answer are the words looked at
        kind = "" if self.via_ssh else getattr(self._ct, "fail_kind", "")
        if kind == "missing":
            self._port_missing(dev, getattr(self._ct, "ports_now", None), msg)
            return
        low = (msg or "").lower()
        busy = kind == "busy" or (not kind and any(
            k in low for k in ("access is denied", "permission", "in use", "denied",
                               "being used", "cannot open", "could not open")))
        if busy and not self.via_ssh:
            self.term.notice(f"\r\n\x1b[31m[{dev} is in use by another "
                             f"application]\x1b[0m\r\n".encode())
            self.status.setText(f"{dev} is in use")
            # (which program: the PC's open handles, off the GUI thread)
            qtutil.run_job(self._jobs, lambda: port_holder.find_holder(dev),
                           on_done=lambda holder: self._port_in_use(dev, holder),
                           on_fail=lambda _error: self._port_in_use(dev, None))
            return
        self.term.notice(f"\r\n\x1b[31m[serial open failed]\x1b[0m {msg}\r\n".encode())
        self.log.emit(f"[ERROR] serial: {msg}")
        self.failed.emit(f"{self.session.get('name')}: {msg}")

    def _port_missing(self, dev, ports, error=""):
        """*dev* is not on this PC (unplugged, the board off, another number
        now): said so, with the serial ports there are (*ports*; None: not known).
        The log keeps the OS's own words (*error*) too."""
        line = (f"{dev} is not on this PC: plug in the adapter (or switch on the board), "
                f"or it has another number now")
        if ports is not None:
            line += f" - serial ports here now: {', '.join(ports) if ports else 'none'}"
        line += "; then open the session again"
        self.term.notice(f"\r\n\x1b[31m[{line}]\x1b[0m\r\n".encode("utf-8"))
        self.status.setText(f"{dev} not found")
        self.log.emit(f"[ERROR] serial: {line}" + (f" ({error})" if error else ""))
        self.failed.emit(f"{self.session.get('name')}: {dev} not found")

    def _port_in_use(self, dev, holder, why=None):
        """Asked what to do about *dev* in use by *holder* (None: not known). *why*: (headline, what to do) when asking it to
        close did not work; kept for that program (its number and start), so Try again asks the same."""
        if self._closed:
            return
        # (asked to close before and it did not: the reason, and End in Close's place - a bench test, 21.12.: MoTTY inside
        #  MobaXterm has no window of its own, so nothing was asked, and the port was tried again and again with no reason)
        if why is None and holder is not None and holder.created:
            why = getattr(self, "_close_failed", {}).get((holder.pid, holder.created))
        choice = _ask_port_in_use(self, dev, holder, why=why)
        if self._closed:
            return
        if choice == "close" and holder is not None:
            pid, name = holder.pid, holder.name
            self.term.notice(f"\r\n\x1b[90m  {name} (PID {pid}) is asked to close; {dev} "
                             f"opens once it has\x1b[0m\r\n".encode("utf-8"))
            self.log.emit(f"[INFO] serial: {dev} in use by {name} (PID {pid}): asked to close")

            def close_and_wait():
                if not port_holder.ask_to_close(pid):
                    try:
                        return "no window", port_holder.host_of(holder)
                    except Exception:            # noqa: BLE001 - (who it runs in is only a help)
                        return "no window", None
                end = time.monotonic() + _CLOSE_WAIT_S
                while time.monotonic() < end and port_holder.is_running(pid):
                    time.sleep(0.2)
                return ("running" if port_holder.is_running(pid) else "closed"), None
            qtutil.run_job(self._jobs, close_and_wait, on_done=lambda result: self._after_close(dev, holder, *result),
                           on_fail=lambda _error: self._after_close(dev, holder, "running", None))
            return
        if choice == "end" and holder is not None:
            pid, name = holder.pid, holder.name
            self.term.notice(f"\r\n\x1b[90m[{name} (PID {pid}) is ended; {dev} opens once it is gone]\x1b[0m\r\n".encode("utf-8"))
            self.log.emit(f"[WARNING] serial: {dev}: {name} (PID {pid}) is ended, the user's choice")
            qtutil.run_job(self._jobs, lambda: port_holder.end(holder), on_done=lambda why: self._after_end(dev, holder, why),
                           on_fail=lambda error: self._after_end(dev, holder, str(error) or "it could not be ended"))
            return
        if choice == "retry":
            self._retry_open()
            return
        self.failed.emit(f"{self.session.get('name')}: {dev} in use")
        self.log.emit(f"[ERROR] serial: {dev} in use"
                      + (f" by {holder.name} (PID {holder.pid})" if holder else ""))

    def _after_close(self, dev, holder, outcome, host) -> None:
        """*holder* was asked to close: gone, the port opens; else why not is said and asked about again (End in Close's
        place), never tried blindly."""
        if self._closed:
            return
        if outcome == "closed":
            self._retry_open()
            return
        name, pid = holder.name, holder.pid
        if outcome == "no window":
            headline = f"{name} has no window that NikShBridge can close"
            info = (f"It runs inside {host.name} ({host.exe} · PID {host.pid}): close {dev} there, then Try again."
                    if host is not None else "Close it yourself, then Try again.")
            line, front = f"[{name} (PID {pid}) has no window to close: {info}]", host.pid if host is not None else 0
        else:
            headline = f"{name} did not close in {_CLOSE_WAIT_S:g} s"
            info = "It may be asking something in its own window (brought to the front): answer it there, then Try again."
            line, front = f"[{name} (PID {pid}) did not close in {_CLOSE_WAIT_S:g} s]", pid
        self.term.notice(f"\r\n\x1b[33m{line}\x1b[0m\r\n".encode("utf-8"))
        self.log.emit(f"[WARNING] serial: {dev}: {headline}. {info}")
        self.status.setText(f"{dev} is in use")
        if front:
            try:
                port_holder.bring_to_front(front)
            except Exception:                    # noqa: BLE001 - (only a help: the question says what to do)
                pass
        if holder.created:                       # (a program whose start is not known is never kept: its number may be another's)
            self._close_failed = dict(getattr(self, "_close_failed", {}))
            self._close_failed[(pid, holder.created)] = (headline, info)
        self._port_in_use(dev, holder, why=(headline, info))

    def _after_end(self, dev, holder, why: str) -> None:
        """End *holder* was chosen: gone, the port opens; else the reason, and nothing is tried again."""
        if self._closed:
            return
        if not why:
            self._retry_open()
            return
        self.term.notice(f"\r\n\x1b[31m[could not end {holder.name} (PID {holder.pid}): {why}]\x1b[0m\r\n".encode("utf-8"))
        self.log.emit(f"[ERROR] serial: could not end {holder.name} (PID {holder.pid}): {why}")
        self.status.setText(f"{dev} is in use")
        self.failed.emit(f"{self.session.get('name')}: {dev} in use")

    def _send(self, data: bytes):
        """Native input (via_ssh -> raw SSH bridge channel; local -> the port),
        queued for the writer thread: never blocks. Ctrl-C drops what is still
        queued and goes first. Before the port first opened what is typed waits
        for it (Ctrl-C drops it)."""
        writer = self._writer
        if not _TERMINAL_REPLY.fullmatch(data) and holds.held_input(self, self.term, self.session, data):
            return                       # (watch only, or SSH waits for a port over SSH: not sent)
        if writer is None:
            if self._never_open and not _TERMINAL_REPLY.fullmatch(data):
                self._early = b"" if data == b"\x03" else (self._early + data)[:4096]
            return
        if not _TERMINAL_REPLY.fullmatch(data):
            self.term.user_sent(data)
        if data == b"\x03":
            writer.interrupt(data)
        else:
            writer.send(data)

    def showEvent(self, event):
        super().showEvent(event)
        # when this session tab is shown, put the cursor in the terminal so the
        # user can type immediately (native terminal — no separate input box)
        self.term.setFocus()

    def _interrupt(self):
        """Send Ctrl-C (0x03) to the port to interrupt a running command."""
        self._send(b"\x03")
        self.term.setFocus()

    def _send_quick(self, cmd: str):
        """One-click Quick command -> send to the port with a carriage return."""
        self._send((cmd + "\r").encode("utf-8"))
        self.term.setFocus()

    def _serial_banner(self, dev, baud, via_ssh):
        """The intro (three lines, see intro.py): the port, its speed, and the
        machine it is on or the USB adapter's name."""
        adapter = "" if via_ssh else intro.usb_adapter(dev)
        self.term.notice(intro.build(intro.serial_chips(self.session, dev, baud, via_ssh, adapter),
                                     self.term.cols).encode("utf-8"))

    def set_compact(self, compact: bool) -> None:
        """View › Layout: Compact (icons only, slimmer rows) or Standard."""
        self.page_bar.set_compact(compact)
        set_row_compact(self.toolbar, compact)

    def close_session(self):
        """Release the port and close the connection — on a background thread,
        because the release is a remote command (seconds on Windows) and used to
        freeze the window on every tab close and once per tab at exit. The main
        window joins these teardowns before the process ends."""
        if self._closed:
            return
        self._closed = True
        self._engine_log.close()          # the handler outlives us on a teardown thread
        self._write_gate.close()
        # an open still in flight: stopped if it is a connect (see
        # SshSessionWidget.close_session); what it opened anyway is closed
        _stop_connect(self._ct)
        qtutil.park_thread(self._ct, orphan={"ok": lambda h, *_: _close_handler(h)})
        qtutil.close_jobs(self._jobs)
        reader, self.reader = self.reader, None
        if reader is not None:
            reader.stop()
            qtutil.park_thread(reader)
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()                # a write still blocked ends with the port
        try:
            self.term.cleanup()
        except Exception:
            pass
        handler, chan = self.handler, self.bridge_chan
        self.handler, self.bridge_chan = None, None
        device, via_ssh = self.session.get("device", ""), self.via_ssh

        def teardown():
            # Release the COM port reliably: EOF alone can leave the remote bridge
            # orphaned (Windows OpenSSH), so EXPLICITLY kill it by PID over the
            # still-open SSH connection, THEN tear the channel down. Otherwise the
            # port stays locked ("access denied") next time. This also covers a
            # bridge whose open was still in flight when the tab closed.
            if chan is not None:
                try:
                    chan.shutdown_write()          # ask it to stop (EOF)
                except Exception:
                    pass
            if via_ssh and handler is not None:
                try:
                    handler.serial_release(device, mode="auto", safe=True)
                except Exception:
                    pass
            if chan is not None:
                try:
                    chan.close()
                except Exception:
                    pass
            if handler is not None:
                closer = ((lambda: handler.disconnect(sticky=True)) if isinstance(
                    handler, SSHHandler) else lambda: handler.close())
                try:
                    closer()
                except Exception:
                    pass

        if handler is not None or chan is not None:
            qtutil.run_teardown(teardown, "serial-teardown")

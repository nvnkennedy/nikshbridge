"""The Terminal of an ADB session: the device's own ``adb shell`` in a real console (a Windows pseudo console, a pty elsewhere).

adb sees a console, so the device's shell has its line editing, Tab, colours, Ctrl+C and full-screen programs as in any terminal, at the
size of this one. Above it: Restart (the shell) and Restart ADB (the adb server), Stop, Clear, Copy, Copy all, Paste, Save output,
Follow output, the text size, and the Quick commands.

adb is started, and ended, on threads of their own; the window never waits for it.
"""

from __future__ import annotations

import os
import re
import time

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QLabel, QMenu, QVBoxLayout, QWidget

from ...gui import qtutil, vt100
from ...gui.localshell import LocalShell
from ...gui.page_bar import page_row, row_button, row_separator, set_row_compact
from ...gui.terminal import ReaderThread, Writer
from ...gui.vt100 import Vt100Terminal
from ..results import strip_ansi
from . import devices, icons, looks
from . import settings as settings_mod
from .device_access import refusal_line

# a line that leaves the shell, at the end of the line the cursor was on
_LEAVES = re.compile(r"(?:^|[$#>%;&|]\s*|\s)(?:exit|logout)(?:\s+\d+)?\s*;?\s*$")


# "127|vivo:/sdcard $ ": the exit status of the last command, the device (who@device as well), the folder
_PROMPT = re.compile(r"(?:(\d+)\|)?([\w.-]+(?:@[\w.-]+)?):(/(?!/)\S*|~\S*) [$#](?:\s|$)")


# ``| findstr word`` as in a Windows shell, where the pipe runs on this PC: here it runs on the device, which has grep (ADB Central
# cbc133a). /i /v /n /x /r, /c:"text" (as it is), several words: any of them. A function of the device's shell, in its memory only
# (no file on the device); another shell (su) does not have it.
FINDSTR = (
    "command -v findstr >/dev/null 2>&1 || findstr() { "
    "local o= p= c= r= w= l=\"$(printf '\\nx')\"; l=\"${l%x}\"; "
    "while [ $# -gt 0 ]; do case \"$1\" in /[iI]) o=\"$o -i\";; /[vV]) o=\"$o -v\";; "
    "/[nN]) o=\"$o -n\";; /[xX]) o=\"$o -x\";; /[rR]) r=1;; "
    "/[cC]:*) p=\"$p${p:+$l}${1#/?:}\"; c=1;; /[a-zA-Z]) ;; *) break;; esac; shift; done; "
    "if [ -z \"$p\" ]; then [ $# -gt 0 ] || "
    "{ echo 'findstr [/i] [/v] [/n] [/x] [/c:\"text\"] words [files]' >&2; return 2; }; "
    "set -f; for w in $1; do p=\"$p${p:+$l}$w\"; done; set +f; shift; fi; "
    "[ -n \"$c\" ] && [ -z \"$r\" ] && o=\"$o -F\"; grep $o -e \"$p\" \"$@\"; }"
)
MARK = b"nikshbridge-ready"          # the setup line's mark; typed, it reads nikshbridge''-ready, so its echo is not it
HIDE_S = 3.0                         # no mark within this: what came is shown as it is (nothing is lost)
LONGEST_LINE = 3000                  # the setup line with the welcome block at most (a device's shell takes about 4000 in a line)


def setup_line(clear: bool = True, welcome: bytes = b"") -> bytes:
    """The line typed at a fresh shell's first prompt: findstr, then the mark, then (*clear*: a console of Windows) a clean screen,
    so that the console and the terminal start from the same place after what was hidden, and the *welcome* block printed by the
    device itself: a console draws its screen from the top, and the block written before it went into the scrollback (the user,
    20.12.: "it scrolled to the last so they stayed hidden")."""
    line = " " + FINDSTR + "; echo nikshbridge''-ready"
    if clear:
        line += "; printf '\\033[H\\033[2J'"
        if welcome:
            line += "; printf '" + printf_format(welcome) + "'"
    return (line + "\r").encode("utf-8")


def printf_format(data: bytes) -> str:
    """*data* as a printf format that prints it as it is, in plain letters only (what is typed at the shell is never an escape
    or a letter its line editor or the console could take for something else): \\NNN for the rest, %% for %."""
    out = []
    for byte in data:
        char = chr(byte)
        if char == "%":
            out.append("%%")
        elif 32 <= byte < 127 and char not in "\\'":
            out.append(char)
        else:
            out.append("\\%03o" % byte)
    return "".join(out)


class DeviceShell(LocalShell):
    """``adb [-H -P] -s SERIAL shell`` as a process with a console of its own. What a shell on this PC started ends with it; here that could
    be adb's server, so only the adb client is ended."""

    hidden = None                        # [what came, until when] while its setup line's echo is hidden (each shell its own)

    def __init__(self, handler, cols: int, rows: int):
        super().__init__()
        self.handler, self._size = handler, (cols, rows)
        self.exit_code = None

    def start(self) -> None:
        from .. import adbproc
        self._serve()
        argv = [*self.handler._base(target=True), "shell"]
        with adbproc.starting():                 # (raises while NikShBridge is paused)
            self._started_at = (time.monotonic(), time.time())
            if os.name != "nt":
                self._start_posix(argv)
            else:
                from ...gui.conpty import PseudoConsole
                self._console = self._proc = PseudoConsole(argv, cols=self._size[0], rows=self._size[1])
                _admit(self._console)
            adbproc.track(self._proc)
        self.uses_pty, self.echoes_input = True, False

    def _serve(self) -> None:
        """With no server adb starts one by itself, as a child of this console: it would end with it."""
        from .. import tools
        config = self.handler.config
        if not config.adb_server_host and not tools.is_adb_server_alive(port=config.adb_server_port):
            tools.ensure_adb_server(self.handler.adb_path, timeout=12.0, port=config.adb_server_port)

    def _start_posix(self, argv) -> None:
        import fcntl
        import pty
        import struct
        import subprocess
        import termios
        master, slave = pty.openpty()
        try:
            self._slave_name = os.ttyname(slave)
        except OSError:
            self._slave_name = None
        cols, rows = self._size
        try:
            fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            # (its own session with the pty as its terminal: adb asks /dev/tty nothing, but Ctrl+C and the size come through it)
            self._proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, start_new_session=True, close_fds=True,
                                          env=dict(os.environ, TERM="xterm-256color"))
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        self._master = master

    def wait(self, timeout: float = 2.0):
        """adb's exit code once its output has ended; None if it does not say."""
        proc = self._proc
        try:
            self.exit_code = proc.wait(timeout=timeout) if proc is not None else None
        except Exception:
            self.exit_code = None
        return self.exit_code

    def close(self) -> None:
        console = self._console
        if console is None:
            super().close()
            return
        self._proc = self._console = None        # (a write in between finds neither)
        console.close()
        try:
            console.wait(timeout=5)
        except Exception:
            pass


def _admit(console) -> None:
    """Into the job every adb client is in: it ends with this process, however that ends."""
    from ..adbproc import _Job
    job = _Job.handle()
    if job is None:
        return
    api = _Job.api()
    process = api.OpenProcess(0x0100 | 0x0001, False, console.pid)       # SET_QUOTA | TERMINATE
    if process:
        try:
            api.AssignProcessToJobObject(job, process)
        finally:
            api.CloseHandle(process)


class _OpenThread(QThread):
    ok = Signal(object)
    fail = Signal(str)

    def __init__(self, shell):
        super().__init__()
        self.shell = shell

    def run(self):
        try:
            self.shell.start()
        except Exception as exc:
            self.fail.emit(" ".join(str(exc).split()) or type(exc).__name__)
        else:
            self.ok.emit(self.shell)


_AWAY = "connection lost: waiting for the device"


class ShellPage(QWidget):
    """A Terminal page. It opens its shell once the device is there (:meth:`set_handler`) and the page shows for the first time.

    ``lost``: the shell ended by itself (not by ``exit``): the session asks what became of the device."""

    log = Signal(str)
    lost = Signal()
    access_refused = Signal(str)
    # a typed_command.Typed to run on this PC ("adb root" or "root" among the quick commands, or one for another device), and
    # one that was typed at the device prompt (the session offers to run it on this PC)
    pc_command = Signal(object)
    adb_typed = Signal(object)
    ACCESS_NOTICE_S = 60.0
    QUICK_TERMINAL_MIN = 240         # the least height the terminal keeps with the Quick row above it

    def __init__(self, status: QLabel = None, parent=None, quick: str = ""):
        super().__init__(parent)
        self.handler = None
        self.shell = self.reader = self.writer = None
        self._opening = None
        self._wanted = False         # the page was shown: its shell is wanted
        self._paused = ""            # why no shell may open now
        self._lost_at = None         # when the connection went (R5-D: its rule is written once)
        self._lost_states = []       # the states told under that rule, each once
        self._was_open = False       # a shell was open here once (else nothing was lost: it waits)
        self._nowhere_said = False   # what is typed while there is no shell: said once per loss
        self._shut = False           # closed, and nothing brings it back by itself (the red rule)
        self._closed = False
        self._typed = ("", 0.0)      # the line the last Enter was pressed on, and when
        self._refused_at = 0.0
        self._log_gate = qtutil.SignalGate(self.log)
        self._refusal_gate = qtutil.SignalGate(self.access_refused)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.toolbar, row = page_row()
        self.btn_restart = row_button("Restart", "refresh", "green", "Close this shell and open a fresh one")
        self.btn_restart.clicked.connect(lambda: self.restart())
        self.btn_restart_adb = row_button("Restart ADB", "server", "purple", "Restart the adb server, for a device that does not show "
                                          "or answer (as More › Restart the adb server)")
        self.btn_restart_adb.clicked.connect(lambda: self.restart_adb())
        self.btn_stop = row_button("Stop", "stop", "on-danger", role="danger", tip="Stop the running command (Ctrl+C)")
        self.btn_stop.clicked.connect(lambda: self.interrupt())
        clear = row_button("Clear", "eraser", "amber", "Clear the screen (what was on it stays in the scrollback)")
        clear.clicked.connect(lambda: self.clear())
        copy = row_button("Copy", "copy", "blue", "Copy the selected text; with nothing selected, what is on screen (Ctrl+Shift+C)")
        copy.clicked.connect(lambda: self.term.copy_selection())
        copy_all = row_button("Copy all", "copy", "blue", "Copy all of this terminal's output to the clipboard")
        copy_all.setIcon(icons.icon("copy-all", "blue"))         # (Copy has the plain one)
        copy_all.clicked.connect(lambda: self.term.copy_all())
        save = row_button("Save output", "save", "teal", "Save all of this terminal's output…")
        save.clicked.connect(lambda: self.term._save_output())
        smaller = row_button("A−", None, tip="Smaller text in every terminal (Ctrl+Minus)")
        larger = row_button("A+", None, tip="Larger text in every terminal (Ctrl+Plus)")
        smaller.clicked.connect(lambda: self._zoom(-1))
        larger.clicked.connect(lambda: self._zoom(1))
        row.addWidget(self.btn_restart)
        row.addWidget(self.btn_restart_adb)
        row.addWidget(row_separator())
        row.addWidget(self.btn_stop)
        row.addWidget(row_separator())
        paste = row_button("Paste", "paste", "blue", "Paste from the clipboard (Ctrl+Shift+V)")
        paste.clicked.connect(lambda: self.term._paste())
        for button in (clear, copy, copy_all, paste, save):
            row.addWidget(button)
        row.addWidget(row_separator())
        # "↓ Latest" (a bench test, 21.12.: "Logs shud always go to latest or have latest button enabled or disabled"): the view
        # follows at its end; scrolled up it stays, and this says so and brings it back. One control: "Follow output" before.
        from ...gui.latest import LatestButton
        self.btn_latest = LatestButton()        # (the SSH, serial and local terminals' own: gui/latest.py)
        row.addWidget(self.btn_latest)
        self.size_label = QLabel()
        self.size_label.setObjectName("mutedHint")
        self.size_label.setToolTip("The terminals' text size (Ctrl+0: the usual one)")
        row.addWidget(smaller)
        row.addWidget(self.size_label)
        row.addWidget(larger)
        self.btn_quick = row_button("Quick", "more", "text", "Quick commands: run one, edit them, show or hide their row")
        self.btn_quick.setIcon(icons.icon("zap", "amber"))
        self._quick_menu = QMenu(self)
        self._quick_menu.setToolTipsVisible(True)
        self.btn_quick.clicked.connect(self._show_quick_menu)
        row.addWidget(self.btn_quick)
        row.addStretch(1)
        if status is not None:
            row.addWidget(status)
        column.addWidget(self.toolbar)

        from .quick_commands import QuickRow
        own = [{"name": "", "command": text.strip()} for text in (quick or "").split(",") if text.strip()]

        class SessionRow(QuickRow):
            def set_commands(self, rows):        # (the session's own first)
                super().set_commands(own + list(rows))

        self.quick_row = looks.dress(SessionRow())
        self.quick_row.run.connect(self.run_quick_command)
        self.quick_row.wanted_changed.connect(self._place_quick_row)
        self.quick_row.hide()        # (until its room is known)
        column.addWidget(self.quick_row)

        self.term = Vt100Terminal(send_fn=self._send)
        self.term.prompt = _PROMPT
        self.term.enter_copies = True
        self.btn_latest.follow_terminal(self.term)
        keeps = settings_mod.get("history_limit_mb")
        if isinstance(keeps, int) and not isinstance(keeps, bool):
            self.term.keeps = keeps * 1024 * 1024 or 1 << 50
        self._early = b""                       # typed while the first shell opens
        self._pending = None                    # typed since, until its setup line is done: goes after it, in order
        self._fresh_asked = False               # a fresh shell the user asked for (Restart, Stop): what is typed meanwhile goes to it
        self._folder = self._back_to = ""       # the last prompt's folder; the one a fresh shell is to go to
        self.term.resized.connect(self._on_resize)
        self.term.on_reconnect = self._reconnect_key
        self.term.on_interrupt = lambda: self.reader.flush() if self.reader is not None else None
        column.addWidget(self.term, 1)
        self.reconnect_asked = None  # Shift+R while nothing runs: the session decides (the device may be away)

    # ---- the shell ----
    @property
    def live(self) -> bool:
        return self.shell is not None and self.reader is not None

    @property
    def opening(self) -> bool:
        return self._opening is not None

    def set_handler(self, handler) -> None:
        """The device is there."""
        self.handler = handler
        if self._wanted:
            self._open()

    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        self._wanted = True
        if self.handler is not None and self.shell is None:
            # on the next turn: the page has its size by then
            qtutil.single_shot(0, self, lambda: self._open() if self.shell is None else None)

    def _open(self) -> None:
        if self._closed or self._paused or self._opening is not None or self.handler is None:
            return
        self._end_shell()
        self.term.reconnect_armed = False
        shell = DeviceShell(self.handler, self.term.cols, self.term.rows)
        thread = self._opening = _OpenThread(shell)
        thread.ok.connect(self._on_open)
        thread.fail.connect(self._on_open_failed)
        thread.start()

    def _on_open(self, shell) -> None:
        thread, self._opening = self._opening, None
        qtutil.park_thread(thread)
        if self._closed or self._paused:
            qtutil.run_teardown(shell.close, "adb-shell-close")
            return
        self.shell = shell
        self._was_open = True
        self._nowhere_said = self._shut = False
        gate = self._log_gate
        self.writer = Writer(shell.write, name="adb-shell-input", chunk=1024,
                             on_error=lambda exc: gate.emit(f"[ERROR] adb shell input: {exc}"))
        if shell.console:
            self._fresh_console()
        else:
            self._back()                 # (after a loss: the green rule, with the time away)
        reader = self.reader = ReaderThread(shell.read)
        reader.closed.connect(lambda r=reader: self._on_end(r))
        reader.start()
        self.term.set_source(lambda maxn=262144, sh=shell: self._watched(reader.pull(maxn), sh), reader.take_dropped)
        self._on_resize(self.term.cols, self.term.rows)
        folder, self._back_to = self._back_to, ""
        early, self._early = self._early, b""
        self._fresh_asked = False
        if folder and folder not in ("/", "~"):
            import shlex
            early = f"cd {shlex.quote(folder)}\r".encode() + early
        self._pending = bytearray(early)
        self._at_first_prompt(shell, 80)

    FIRST_PROMPT_TRIES = 80              # x 150 ms: what waits for the first prompt waits this long at most

    def _at_first_prompt(self, shell, tries) -> None:
        """At the fresh shell's first prompt: the setup line (findstr), then what was typed meanwhile, in order. Nothing is typed
        blind: no prompt of a shell (a login, a menu), no setup line, and what waited is not sent (the log says so)."""
        if shell is not self.shell:
            return
        if self._prompt_shown():
            shell.hidden = [bytearray(), time.monotonic() + HIDE_S]
            welcome = self._take_reprint() + self._take_welcome()
            if shell.console:                    # (the device prints it, after the console's clean screen)
                line = setup_line(clear=True, welcome=welcome)
                if len(line) > LONGEST_LINE:     # (too long to type: shown here, above, as before)
                    line = setup_line(clear=True)
                    if welcome:
                        self.term.notice(welcome)
                self.writer.send(line)
            else:                                # (shown here in place of the first prompt, the mark come)
                self._after_mark = welcome
                self.writer.send(setup_line(clear=False))
            return                               # (what waits goes once its mark is seen: its echo is never cut)
        if tries <= 0:
            dropped, self._pending = self._pending, None
            if dropped:
                self.log.emit("[WARNING] adb shell: no prompt came; what was typed before it was not sent")
            welcome = self._take_reprint() + self._take_welcome()
            if welcome:
                self.term.notice(welcome)
            return
        qtutil.single_shot(150, self, lambda: self._at_first_prompt(shell, tries - 1))

    def _fresh_console(self) -> None:
        """A new console starts by wiping the screen: what is there goes into the scrollback first, but for the lines of the
        loss and the green rule, which the device prints at the top of its clean screen (with the setup line)."""
        block, back = self._back(write=False)

        def fresh():
            row, whole = self._block_row(block)
            # (what waits from a shell replaced before its first prompt stays: this adds to it - the independent review)
            self._reprint += (b"".join(block) if whole else b"") + back
            self.term.for_new_shell(drop_from=row)
        self.term.after_output(fresh)

    def _on_open_failed(self, why: str) -> None:
        thread, self._opening = self._opening, None
        qtutil.park_thread(thread)
        if self._closed or self._paused:
            return
        self._closed_rule("the shell could not open", why)
        self.log.emit(f"[ERROR] adb shell: {why}")
        self.lost.emit()

    def _on_end(self, reader) -> None:
        """The shell's output has ended (the reader says so on its last breath)."""
        if reader is not self.reader or self._closed:
            return
        code = self.shell.wait(0) if self.shell is not None else None
        line, when = self._typed
        # (an `exit` long ago left another shell, inside this one)
        left = time.monotonic() - when < 5.0 and (bool(_LEAVES.search(line)) or line.endswith("\x04"))
        self._typed = ("", 0.0)
        self._end_shell()
        if not left:
            self.lost.emit()
            return
        how = f" (exit status {code})" if code else ""
        self._closed_rule(f"the shell ended{how}")
        self.log.emit(f"[INFO] the shell ended{how}")

    def _end_shell(self) -> None:
        reader, self.reader = self.reader, None
        writer, self.writer = self.writer, None
        shell, self.shell = self.shell, None
        self._pending = None
        if shell is not None and shell.hidden is not None:
            shell.hidden[1] = 0.0                # (what it held is shown: its source is drained to the end)
        if reader is not None:
            reader.stop()
            qtutil.park_thread(reader)
        if writer is not None:
            writer.close()
        if shell is not None:
            qtutil.run_teardown(shell.close, "adb-shell-close")

    # ---- the lines of a connection's states (R5-D): a rule with the time, each state once ----
    _GREY, _GREEN, _RED = "90", "32", "31"
    # The lines written while the device is away (its block). A new console's clean screen leaves them out of the scrollback, and
    # the device prints them again at the top of its screen, right above the new prompt (a bench test of 1.2.1, 21.12.: "I have to
    # scroll up to see reconnect").
    _block = None
    _reprint = b""

    @staticmethod
    def _rule_line(text: str, colour: str) -> bytes:
        """ADB Central's rule: four lines each side (it ran to the terminal's edge: too long for the device to print again)."""
        return f"\x1b[{colour}m──── {text} ────\x1b[0m\r\n".encode("utf-8")

    def _rule(self, text: str, colour: str) -> None:
        self._line(self._rule_line(text, colour))

    def _note(self, text: str) -> None:
        self._line(f"\x1b[{self._GREY}m  {text}\x1b[0m\r\n".encode("utf-8"))

    def _line(self, data: bytes) -> None:
        self.term.notice(data, line=True)
        if self._block is not None:
            self._block.append(data)

    def _start_block(self) -> None:
        """The device went: the lines from here on are its block. One the device never printed (the new shell went before its first
        prompt) is shown here first: nothing is lost."""
        reprint, self._reprint = self._reprint, b""
        if reprint:
            self.term.notice(reprint, line=True)
        self._block = []

    def _block_row(self, block):
        """(the screen row *block*'s first line is on now, whether the device prints the whole block again). Found by its text
        (its rule has the time to the second): a row kept from when it was written moved with a resize (the independent review:
        output above it was dropped). On a full-screen program's screen (gone with the new shell) it is printed again whole; not
        on the screen (Clear, scrolled off) it stays in the scrollback."""
        screen = self.term.screen
        if not block:
            return None, False
        if screen.in_alt_screen:
            return None, True
        first = strip_ansi(block[0].decode("utf-8", "replace")).strip()
        top = len(screen.history.top)
        for y in range(screen.lines - 1, -1, -1):
            if screen.row_text(top + y).strip() == first:
                return y, True
        return None, False

    def _take_reprint(self) -> bytes:
        reprint, self._reprint = self._reprint, b""
        return reprint

    def _lost(self, state: str = "") -> None:
        """The connection went: one grey rule with the time, then each new *state* once, in grey under it."""
        if self._lost_at is None:
            self._lost_at, self._lost_states = time.time(), []
            self._start_block()
            if self._was_open:
                self._rule(f"connection lost {time.strftime('%H:%M:%S')} · reconnects when the device is back", self._GREY)
            else:
                self._rule(f"waiting {time.strftime('%H:%M:%S')} · the shell opens when the device is back", self._GREY)
        if state and state not in self._lost_states:
            self._lost_states.append(state)
            self._note(state)

    def _closed_rule(self, what: str, why: str = "") -> None:
        """The shell closed and nothing brings it back by itself: a red rule with the time and Shift+R, the reason under it.
        Never open here yet: it says "not connected", and Shift+R tries again."""
        self._shut = True
        first = self._lost_at is None
        if first:
            self._lost_at, self._lost_states = time.time(), []
            self._start_block()
        if self._was_open:
            self._rule(f"{what} {time.strftime('%H:%M:%S')} · Shift+R reconnects", self._RED)
        else:
            self._rule(f"not connected {time.strftime('%H:%M:%S')} · Shift+R tries again", self._RED)
        if why and why not in self._lost_states:
            self._lost_states.append(why)
            self._note(why)
        self.term.reconnect_armed = True

    def _back(self, write: bool = True):
        """The shell is open again after a loss: a green rule with the time and how long it was away. *write* False (a console,
        whose clean screen is coming): not written here; (the block's lines, the rule) are returned for the device to print."""
        block, self._block = self._block or [], None
        if self._lost_at is None:
            return [], b""
        away = max(0, int(time.time() - self._lost_at))
        self._lost_at, self._lost_states = None, []
        line = self._rule_line(f"reconnected {time.strftime('%H:%M:%S')} · was away {away // 60}:{away % 60:02d}", self._GREEN)
        if not write:
            return block, line
        self.term.notice(line, line=True)
        return [], b""

    def _say(self, text: str, colour: str, armed: bool = False) -> None:
        gap = "  " if len(text) + 30 < self.term.cols else "\r\n"
        tail = f"{gap}press \x1b[1mShift+R\x1b[0m to reconnect" if armed else ""
        self.term.notice(f"\r\n\x1b[{colour}m[{text}]\x1b[0m{tail}\r\n".encode("utf-8"))
        self.term.reconnect_armed = armed

    def _watched(self, data: bytes, shell=None) -> bytes:
        """Output on its way to the terminal: a line in which the device refuses a change is offered help (at most once a minute).
        At the start of a shell, what comes up to the setup line's mark is not shown."""
        if shell is not None and shell.hidden is not None:
            data = self._unhidden(data, shell)
        if data and time.monotonic() - self._refused_at >= self.ACCESS_NOTICE_S:
            line = refusal_line(strip_ansi(data[-8192:].decode("utf-8", "replace")))
            if line:
                self._refused_at = time.monotonic()
                self._refusal_gate.emit(line)
        return data

    def _after_setup(self, shell, tries: int = 30) -> None:
        """The setup line is done (its mark came, or 3 s passed, or the shell ended): what was typed meanwhile goes now, in order.
        A console waits for the prompt after it first (up to 3 s): the device still prints its clean screen and the welcome
        block, and keys sent into that came out in the middle of the block (the review)."""
        if shell is not self.shell:
            return
        if shell.console and self._pending and tries > 0 and not self._prompt_shown():
            qtutil.single_shot(100, self, lambda: self._after_setup(shell, tries - 1))
            return
        data, self._pending = bytes(self._pending or b""), None
        if data:
            self._send(data)

    def set_welcome(self, make) -> None:
        """*make()*: the welcome block (bytes), asked for once, when the first shell's first prompt is there."""
        self._welcome = make

    def _take_welcome(self) -> bytes:
        make, self._welcome = getattr(self, "_welcome", None), None
        try:
            return bytes(make() or b"") if make is not None else b""
        except Exception:
            return b""

    def _unhidden(self, data: bytes, shell) -> bytes:
        """What *shell* sent since its setup line is held until its mark; then the mark is left out and all after it is shown.
        A Windows console sends the mark and the clean screen in one piece, with no line end between them."""
        held, until = shell.hidden
        held += data
        k = held.find(MARK)
        if k >= 0:
            shell.hidden = None
            qtutil.single_shot(0, self, lambda: self._after_setup(shell))
            rest = bytes(held[k + len(MARK):])
            if shell.console:
                return rest
            rest = rest[2:] if rest.startswith(b"\r\n") else rest[1:] if rest.startswith(b"\n") else rest
            welcome, self._after_mark = getattr(self, "_after_mark", b""), b""
            return b"\r\x1b[K" + welcome + rest    # (no clean screen here: the prompt takes the first prompt's line again)
        if time.monotonic() >= until or len(held) > 65536:
            shell.hidden = None                 # (no mark, or the shell ended: what came is shown as it came)
            qtutil.single_shot(0, self, lambda: self._after_setup(shell))
            welcome, self._after_mark = getattr(self, "_after_mark", b""), b""
            return welcome + bytes(held)
        return b""

    # ---- what the session tells it ----
    def reconnect(self, text: str = "reconnected") -> None:
        """A fresh shell (the device is back, or the old shell dropped)."""
        self._paused = ""
        if self._closed or not (self._wanted or self.shell is not None):
            return
        self._open()

    def restart(self) -> None:
        """Restart: a fresh shell, whatever runs in this one."""
        if self._paused or self.handler is None:
            self._reconnect_key()
            return
        if self._opening is None:
            self.term.notice(b"\r\n")
            self._fresh_asked = True
            self._open()
        self.term.setFocus()

    def restart_adb(self) -> None:
        """Restart ADB: the adb server starts again, as More › Restart the adb server has it; the sessions wait for it."""
        watch = devices.watch()
        if watch is None:
            self.log.emit("[WARNING] Nothing watches the adb server here: it is not restarted")
            return
        watch.restart_server()

    def pause(self, why: str) -> None:
        """No shell until :meth:`reconnect`: the device, or adb, restarts."""
        self._paused, self._shut = why, False
        self._end_shell()
        if self._wanted:
            self._lost("" if why == _AWAY else why)

    def pause_for_device_reboot(self) -> None:
        self.pause("the device restarts")

    def pause_for_adb_restart(self, why: str = "") -> None:
        self.pause(why or "the adb server restarts")

    def hold_for_adbd_restart(self, reason: str) -> None:
        self.pause(reason)

    def adb_restart_failed(self) -> None:
        self.give_up("the adb server did not start")

    def away(self) -> None:
        """The device is gone; the session waits for it. Shift+R asks it at once."""
        self.pause(_AWAY)
        self.term.reconnect_armed = self.reconnect_asked is not None

    def give_up(self, why: str) -> None:
        """Nothing brings the shell back by itself."""
        self._paused = why
        self._closed_rule("shell closed", why)

    def _reconnect_key(self) -> None:
        if self.reconnect_asked is not None:
            self.reconnect_asked()
        elif self.handler is not None:
            self.reconnect()

    # ---- input ----
    def _send(self, data: bytes) -> None:
        """Queue input for the shell; never blocks."""
        from ...gui import holds
        if holds.held_input(self, self.term, {"type": "adb"}, data):
            return                       # (watch only: not sent)
        writer, shell = self.writer, self.shell
        if writer is not None and self._pending is not None:      # (the first prompt is not there yet: after the setup line, in order)
            if data != b"\x03":
                self._pending = (self._pending + data)[:4096]
                return
            self._pending = bytearray()          # (Ctrl+C drops what waits, and goes to the shell as ever)
        if writer is None or shell is None:
            if self._opening is not None and not self._paused and (not self._was_open or self._fresh_asked):
                self._early = b"" if data == b"\x03" else (self._early + data)[:4096]        # (goes to the shell with its first prompt)
            elif not self._nowhere_said and not self._closed:
                self._nowhere_said = True          # (once per loss: a new shell says it again; nothing typed meanwhile is sent later)
                why = ("the shell opens again" if self._opening is not None and not self._paused
                       else "the shell is closed" if self._shut or not self._paused else "it waits for the device")
                self.log.emit(f"[WARNING] adb shell: what is typed goes nowhere - {why}; Shift+R reconnects")
            return
        if b"\r" in data or b"\n" in data or b"\x04" in data:
            text = self._line_head() + data.decode("utf-8", "replace")
            lines = [x for x in re.split(r"[\r\n]+", text) if x.strip()]
            prompt = _PROMPT.match(self._line_head())
            if prompt is not None:
                self._folder = prompt.group(3)
            self._typed = (lines[-1] if lines else "", time.monotonic())
            self._note_adb_typed(lines[-1] if lines else "")
        if data == b"\x03":
            signalled = not shell.write_ready() and shell.signal_interrupt()
            writer.interrupt(lambda: shell.send_interrupt(signalled))
        else:
            self._typed_since_stop = True
            writer.send(data)

    _typed_since_stop = True

    def interrupt(self) -> None:
        """Stop: Ctrl+C, and what is not on the screen yet of a flood is dropped."""
        self._send(b"\x03")
        self._typed_since_stop = False
        if self.reader is not None:
            self.reader.flush()
        self.term.setFocus()
        shell = self.shell
        if shell is not None and not self.term.screen.in_alt_screen:
            state = []
            qtutil.single_shot(self.STOPS_WITHIN_MS * 3 // 4, self, lambda: state.append(self._standing()))
            qtutil.single_shot(self.STOPS_WITHIN_MS, self, lambda: self._stop_for_sure(shell, state))

    STOPS_WITHIN_MS = 4000

    def _standing(self):
        """Where the output stands: the same twice, nothing came in between."""
        screen = self.term.screen
        return screen.history.pushed, screen.cursor.y, self._line_head()

    def _stop_for_sure(self, shell, state=()) -> None:
        """What ran did not take the Ctrl+C: a fresh shell, in the folder the last prompt named. Not once something was typed (whatever runs
        now is new), nor in a shell whose prompt nobody here knows."""
        if self._typed_since_stop or not self._folder:
            return
        if shell is not self.shell or self._paused or not self.live or self.at_prompt() or self.term.screen.in_alt_screen:
            return
        head = self._line_head().strip()
        if head and not head.endswith("^C") and self._standing() in state:
            return                       # it answered, and asks something now: "(gdb)", "Quit? (y/n)"
        self._say("it did not end on Ctrl+C: a fresh shell opens", "33")
        self._back_to = self._folder
        self._fresh_asked = True
        self._open()

    def clear(self) -> None:
        """The screen goes into the scrollback. A console draws with absolute positions, so it starts afresh from the cursor's line
        as well (shrunk to one row and grown back, it keeps just that one)."""
        shell = self.shell
        if shell is not None and shell.console and not self.term.screen.in_alt_screen:
            self.term.clear()
            shell.resize(self.term.cols, 1)
            shell.resize(self.term.cols, self.term.rows)
        else:
            self.term.clear()
        self.term.setFocus()

    def _on_resize(self, cols: int, rows: int) -> None:
        self.size_label.setText(f"{self._text_size()} pt")
        writer, shell = self.writer, self.shell
        if writer is not None and shell is not None:
            writer.call(lambda: shell.resize(cols, rows), key="resize")

    def _line_head(self) -> str:
        """The text before the cursor on its line."""
        screen = self.term.screen
        try:
            return screen.row_text(len(screen.history.top) + screen.cursor.y)[:screen.cursor.x]
        except Exception:
            return ""

    def at_prompt(self) -> bool:
        """Whether the shell waits for a command: its setup line is done and the cursor sits right after something that ends as a
        prompt does."""
        return self._prompt_shown() and self._pending is None and (self.shell is None or self.shell.hidden is None)

    def _prompt_shown(self) -> bool:
        """A prompt on the screen (its setup line may still be on its way)."""
        return (self.live and not self.term.screen.in_alt_screen
                and self._line_head().rstrip().endswith(("$", "#")))       # (">" is sqlite, or a line not finished; "%" a progress)

    # ---- quick commands ----
    def _serial_text(self) -> str:
        return str(getattr(self.handler, "serial", "") or "")

    def _note_adb_typed(self, line: str) -> None:
        """A line typed at the device prompt that starts with "adb": the device has no adb (it says so), so the session offers to
        run it on this PC. The line goes to the device as typed: typing is never held (the user, 21.12.)."""
        from ..typed_command import names_adb, read
        prompt = _PROMPT.match(line)
        text = (line[prompt.end():] if prompt is not None else line).strip()
        if names_adb(text):
            self.adb_typed.emit(read(text, self._serial_text()))

    def run_quick_command(self, command: str) -> bool:
        """Run *command* at the shell's prompt; a message says why not while there is none. "adb shell X" runs X; an adb command
        ("adb root", "root") or one for another device (adb -s OTHER) goes to the session, which runs it on this PC (typed_command)."""
        from . import fileutil
        from ..typed_command import read
        typed = read(command, self._serial_text())
        if typed.kind == "adb" or typed.serial != self._serial_text():
            self.pc_command.emit(typed)
            return True
        if not typed.command:
            fileutil.activity_toast(self.window(), "Nothing to run", detail=f"{typed.note[:1].upper()}{typed.note[1:]}",
                                    level="warning")
            return False
        command = typed.command
        if self.at_prompt():
            self._send(command.encode("utf-8") + b"\r")
            self.term.setFocus()
            return True
        if self._opening is not None or (self._paused and not self.term.reconnect_armed) or self.handler is None:
            title, detail = "Still connecting", "The terminal opens by itself"
        elif not self.live:
            title, detail = "This terminal is closed", "Press Shift+R to reconnect"
        else:
            title, detail = "The terminal is busy", "Quick commands run at the shell's prompt: stop what runs (Ctrl+C) first"
        fileutil.activity_toast(self.window(), title, detail=detail, level="warning")
        return False

    def _show_quick_menu(self) -> None:
        from . import quick_commands
        menu = self._quick_menu
        menu.clear()
        self.quick_row.fill_menu(menu)
        if menu.actions():
            menu.addSeparator()
        row = menu.addAction("Show as a row above the terminal")
        row.setCheckable(True)
        row.setChecked(self.quick_row.wanted())
        if self.quick_row.wanted() and self.quick_row.isHidden():
            row.setToolTip("The row shows where the terminal is high enough for it")
        row.toggled.connect(lambda on: quick_commands.save({quick_commands.SHOWN_KEY: on}))
        self.quick_row.serial = self._serial_text()          # (its dialog says what runs)
        menu.addAction(icons.icon("edit", "blue"), "Edit the quick commands…",
                       lambda: quick_commands.edit(self.quick_row, serial=self._serial_text()))
        menu.popup(self.btn_quick.mapToGlobal(self.btn_quick.rect().bottomLeft()))

    def _place_quick_row(self) -> None:
        """The Quick row shows where the terminal stays high enough under it."""
        rest = self.height() - self.toolbar.sizeHint().height() - self.quick_row.HEIGHT
        shown = self.quick_row.wanted() and rest >= self.QUICK_TERMINAL_MIN
        if shown == self.quick_row.isHidden():
            self.quick_row.setVisible(shown)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._place_quick_row()

    @staticmethod
    def _text_size() -> int:
        size = vt100._pump()._size
        return size if size is not None else vt100.settings.term_font_size()

    def _zoom(self, step: int) -> None:
        vt100._pump().zoom(self._text_size() + step)
        self.size_label.setText(f"{self._text_size()} pt")

    # ---- the tab ----
    def set_compact(self, compact: bool) -> None:
        set_row_compact(self.toolbar, compact)

    def focus_terminal(self) -> None:
        self.term.setFocus()

    def close_panel(self) -> None:
        """End it; never waits."""
        if self._closed:
            return
        self._closed = True
        self._log_gate.close()
        self._refusal_gate.close()
        thread, self._opening = self._opening, None
        qtutil.park_thread(thread, orphan={"ok": lambda shell: qtutil.run_teardown(shell.close, "adb-shell-close")})
        if thread is not None and thread not in qtutil._PARKED:
            # it had opened its shell already (or did while it was parked): its "ok" waited in the event queue, and parking
            # drops that - the adb shell ran on (Linux and macOS, CI 19.12.). Ending it again, or one that never opened, does nothing.
            qtutil.run_teardown(thread.shell.close, "adb-shell-close")
        self._end_shell()
        try:
            self.term.cleanup()
        except Exception:
            pass

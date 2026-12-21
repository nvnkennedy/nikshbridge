"""A dedicated live-log viewer tab (journalctl / syslog / dmesg / slog2info):
pick or type a follow command, filter by regex, pause, clear, save."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import deque

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import (QColor, QKeySequence, QSyntaxHighlighter,
                           QTextCharFormat, QTextCursor, QTextDocument)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QLineEdit,
                               QPushButton, QPlainTextEdit, QCheckBox,
                               QStyledItemDelegate)
from PySide6.QtGui import QShortcut

from ..results import strip_ansi
from ..ssh.gui import log_sources
from . import qtutil, settings, vt100
from .latest import LatestButton, TextFollower

# The server's own line at a login whose home folder does not exist (a head
# unit's root), before the command's output: it goes to the session's log
_HOME_NOISE = "Could not chdir to home directory "
_MISSING_ROLE = int(Qt.UserRole) + 1    # why a source is not on the target ("": it is)
# every line received is kept (unfiltered) up to this many, so changing the
# filter re-filters what already arrived instead of only what comes next, and
# Save writes them all
_KEEP_LINES = 200000
# ...but the view holds the latest this many: a line in a QPlainTextEdit costs
# ~0.6 KB (the view's old 500k-line cap was ~315 MB per tab) and ~25 us to lay
# out and colour, so the view is built a timed step at a time (_STEP_BUDGET of
# GUI time per tick), never all at once
_VIEW_LINES = 50000
_PULL_LINES = 20000         # lines taken from the worker per tick (filtering is cheap)
_SCAN_LINES = 20000         # stored lines re-filtered per step
_CHUNK = 500                # lines added to the view per call
_STEP_BUDGET = 0.015
_TICK_MS = 50
# Qt lays a line without spaces out in quadratic time (100 KB: 2 s, 1 MB: minutes,
# on the GUI thread): the view shows this much of one, Save writes it whole
_SHOWN_CHARS = 10000
_CHUNK_CHARS = 100000       # text added to the view per call
# how long a Save result stays in the status row before the live line count may
# take it back (it was re-set every tick, so the result showed for < 50 ms)
_NOTE_SECONDS = 6.0
_SAID_LINES = 3             # lines of a failed command's output repeated under it


# Level colouring: the first rule that matches a line decides its colour. The
# view is always dark (like the terminal), so one palette serves every theme.
_LEVEL_RULES = (
    (re.compile(r"\b(fatal|panic|critical|emerg|alert|error|err|fail(ed|ure)?|"
                r"exception|traceback|denied|refused|segfault)\b", re.I), "#ff7a6e"),
    (re.compile(r"\b(warn(ing)?|deprecated|timeout|timed out|retry(ing)?)\b",
                re.I), "#ffc34d"),
    (re.compile(r"\b(debug|trace|verbose)\b", re.I), "#7d8794"),
    (re.compile(r"\b(success(ful)?|passed|started|connected|ready|ok)\b", re.I),
     "#5be39a"),
)


def _level_style(line: str):
    """The look the view gives *line* (the first level rule that matches it)."""
    for rx, colour in _LEVEL_RULES:
        if rx.search(line):
            return (colour, None, False)
    return None


def _shown(line: str) -> str:
    """*line* as the view shows it."""
    more = len(line) - _SHOWN_CHARS
    if more <= 0:
        return line
    return f"{line[:_SHOWN_CHARS]} [… {more:,} more characters: Save writes them …]"


class _Marker(str):
    """A line NikShBridge adds itself (output was skipped): shown under any filter."""


def _counted(lines) -> int:
    """How many of *lines* are the log's own (the status counts those)."""
    return sum(type(line) is not _Marker for line in lines)


class _SourceDelegate(QStyledItemDelegate):
    """A row of the command list: the command, and why it cannot be picked.
    Painted only: the item's own text stays the command (what is typed is
    completed from it)."""

    def initStyleOption(self, option, index):  # noqa: N802 - Qt API
        super().initStyleOption(option, index)
        why = index.data(_MISSING_ROLE)
        if why:
            option.text = f"{option.text}   ({why})"
        elif log_sources.prints_once(option.text):
            option.text = f"{option.text}   (prints once)"


class _LogView(QPlainTextEdit):
    """The log's text, in the terminals' font and at their one size: Ctrl+wheel
    here changes it for them all, as in a terminal."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.size_pt = 0
        self.set_font_size(settings.term_font_size())
        vt100.follow_text_size(self)

    def set_font_size(self, size: int):
        self.size_pt = size
        self.setFont(vt100.terminal_font(settings.get("term_font"), size))
        # (the theme gives every widget a font size, which beats setFont's)
        self.setStyleSheet(f"background:#000000; color:#cfe3f7; font-size:{size}pt;")

    def wheelEvent(self, event):  # noqa: N802 - Qt API
        if not vt100.zoom_by_wheel(event, self.size_pt):
            super().wheelEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        if not vt100.zoom_by_key(event, self.size_pt):
            super().keyPressEvent(event)


class _LevelHighlighter(QSyntaxHighlighter):
    """Colours each log line by its level. Qt only re-runs it for lines that
    change, so appending to a long log costs one line's worth of work."""

    def __init__(self, document):
        super().__init__(document)
        self._formats = []
        for rx, colour in _LEVEL_RULES:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(colour))
            self._formats.append((rx, fmt))

    def highlightBlock(self, text):  # noqa: N802 - Qt API
        for rx, fmt in self._formats:
            if rx.search(text):
                self.setFormat(0, len(text), fmt)
                return


class _LogThread(QThread):
    """Buffers log lines; the GUI pulls them on a timer so a flood never freezes
    the UI thread. Past *cap* undrained lines the oldest are dropped — and
    counted, so the view says so instead of silently leaving a gap."""
    stopped = Signal()

    def __init__(self, handler, command, stop_event, get_pty=True, cap=200000,
                 target=None, own=False):
        """*target* (a log_sources.LogTarget): *command* is for a POSIX shell.
        It is looked up there and sent in the login's environment; a source the
        target does not have is stood in for by one it has, but for the user's
        *own* command (the session's, or a typed one). None: *command* is sent as it is."""
        super().__init__()
        self.handler, self.command, self.stop_event = handler, command, stop_event
        self._get_pty = get_pty
        self._target, self._own = target, own
        self._tag = "-" + os.urandom(4).hex()
        self.ended = ""                  # how it ended, unless Stop did it
        self.over = threading.Event()    # nothing more is done on the connection
        self._said: deque = deque(maxlen=_SAID_LINES)    # the latest output
        self._lines: deque = deque()
        self._lock = threading.Lock()
        self._cap = cap
        self._dropped = 0

    def _add(self, line: str):
        with self._lock:
            if len(self._lines) >= self._cap:
                self._lines.popleft()
                self._dropped += 1
            self._lines.append(line)

    def _prepare(self) -> str:
        """The exec string; ``command`` becomes what the user sees as run."""
        if self._target is None:
            return self.command
        found = self._target.ask()
        if not self._own:
            other = log_sources.stand_in(self.command, found)
            if other != self.command:
                why = log_sources.offers(found)[self.command]
                self._add(_Marker(f"[{self.command}: {why}. Showing {other}]"))
                self.command = other
        self.command = log_sources.resolve(self.command, found)
        return self._target.command(self.command, self._tag)

    def _take(self, line: str, status: dict):
        """A line of output; the two that are not the command's are left out."""
        if self._target is not None and "pid" not in status:
            pid = log_sources.pid_of(line.rstrip("\r"), self._tag)
            if pid is not None:
                status["pid"] = pid
                line = log_sources.before_pid(line)
                if not line.strip():
                    return
            if line.startswith(_HOME_NOISE):
                emit = getattr(self.handler, "_emit", None)
                if emit is not None:
                    emit(logging.INFO, f"The server said: {line}")
                return
        if line.strip():
            self._said.append(line.strip())
        self._add(line)

    def _report(self, status: dict):
        """The command failed: what ran, its exit code and what it said last
        (its stderr comes in with its output). Stop is no failure."""
        code = status["exit_code"]
        if self.stop_event.is_set():
            return
        known = log_sources.known(self.command)
        self.ended = ("finished: printed once" if log_sources.prints_once(self.command)
                      else "ended by itself" if known else "finished")
        if code in (0, None):
            if known:
                self._add(_Marker(f"[{self.command}: {self.ended}]"))
            return
        self.ended = "failed"
        if code < 0:
            how = "ended without an exit code (stopped by a signal, or the connection closed)"
        else:
            how = f"failed with exit code {code}"
        self._add(_Marker(f"[{self.command}: {how}]"))
        for line in self._said:
            self._add(_Marker(f"[it said: {line}]"))
        found = self._target.found if self._target is not None else None
        if code == 127 and found is not None:
            there = [cmd for cmd, why in log_sources.offers(found).items() if not why]
            if there:
                self._add(_Marker(f"[on this target: {', '.join(there)}]"))

    def run(self):
        # (see SSHHandler.iter_lines: Stop ends the command on the target too)
        status = {"interrupt": self._get_pty, "exit_code": None}
        try:
            text = self._prepare()
            # get_pty=True: tools like slog2info line-buffer on a TTY but
            # FULLY buffer on a pipe (so nothing shows until ~4 KB fills). A PTY
            # makes them stream line-by-line. Pagers are disabled in the command
            # (SYSTEMD_PAGER/PAGER=cat) so journalctl doesn't wait on `less`.
            if self.stop_event.is_set():           # (Stop while the target was asked)
                pass
            elif self._target is not None and self._target.login:
                status["exit_code"] = self.handler._login_exec(
                    text, timeout=None, encoding="utf-8", stop_event=self.stop_event,
                    on_line=lambda ln: self._take(strip_ansi(ln), status),
                    status=status).exit_code
                self._report(status)
            else:
                for ln in self.handler.iter_lines(text, stop_event=self.stop_event,
                                                  get_pty=self._get_pty, _status=status):
                    self._take(strip_ansi(ln), status)
                self._report(status)
        except Exception as exc:
            self._add(_Marker(f"[ERROR] {self.command}: {exc}"))
        finally:
            self.over.set()
        self.stopped.emit()

    def pull(self, maxn=3000) -> list:
        """Up to *maxn* buffered lines (removed), led by a marker line if lines
        were dropped since the last pull."""
        with self._lock:
            out = []
            if self._dropped:
                out.append(_Marker(f"[… {self._dropped} lines skipped: they arrived "
                                   f"faster than this tab could take them …]"))
                self._dropped = 0
            for _ in range(min(maxn, len(self._lines))):
                out.append(self._lines.popleft())
            return out


class LogsTab(QWidget):
    title = "Logs"
    save_base = None                    # callable: the name a saved log is offered under
    _save_done = Signal(str, str)       # status text, the file ("": not saved); from the worker
    _find_done = Signal(int, int)       # search id, matches: from the find worker
    _target_known = Signal(object)      # a LogTarget that has its answer

    def __init__(self, own_command: str = "", parent=None):
        """*own_command*: the session's own log command, offered first."""
        super().__init__(parent)
        self.handler = None
        self._own_command = (own_command or "").replace("\r", "").strip()
        self._target = None            # log_sources.LogTarget of this connection
        self._chosen = False           # the user picked or typed a command
        self._typed = ""               # what they typed last
        self._ended = ""               # how the last log ended ("": Stop)
        self._stopping: list = []      # stopped workers, maybe still ending their command
        self._thread = None            # NB: not `thread` — that is QObject.thread()
        self._sources: list = []       # stopped workers still holding lines, oldest first
        self.stop_event = threading.Event()
        self._paused = False
        self._lines: deque = deque(maxlen=_KEEP_LINES)   # everything received
        # the view is fed from these, a step per tick: new lines go below what is
        # shown, a re-filter's older lines above it (newest first)
        self._pending: deque = deque(maxlen=_VIEW_LINES)
        self._older: deque = deque()   # lists of lines, the newest list first
        self._older_count = 0
        self._scan = None              # re-filter in progress: [snapshot, end index]
        self._view_reset = False       # the pending lines replace the whole view
        self._rx = None                # compiled filter, or None = show everything
        self._rx_note = ""

        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.cmd = QComboBox(); self.cmd.setEditable(True)
        self.cmd.setItemDelegate(_SourceDelegate(self.cmd))
        if self._own_command:
            self.cmd.addItem(self._own_command)
            self.cmd.setItemData(0, "This session's own log command", Qt.ToolTipRole)
        self.cmd.addItems([c for c in log_sources.PRESETS if c != self._own_command])
        self.cmd.setMaxVisibleItems(self.cmd.count() + 2)
        self.cmd.setToolTip("The log command to run: one from the list, or type your own")
        self.cmd.lineEdit().textEdited.connect(self._on_typed)
        self.cmd.activated.connect(self._on_chosen)
        self._target_known.connect(self._on_target_known)
        self._target_gate = qtutil.SignalGate(self._target_known)
        self.filter = QLineEdit(); self.filter.setPlaceholderText("filter (regex, optional)")
        self.start = QPushButton("Start"); self.start.setProperty("role", "ok")
        self.stop = QPushButton("Stop"); self.stop.setProperty("role", "danger")
        self.pause = QPushButton("Pause"); self.pause.setProperty("role", "ghost")
        self.latest = LatestButton(ghost=True)
        self.clear = QPushButton("Clear"); self.clear.setProperty("role", "ghost")
        self.save = QPushButton("Save…"); self.save.setProperty("role", "ghost")
        self.start.clicked.connect(self._start)
        self.stop.clicked.connect(self._stop)
        self.pause.clicked.connect(self._toggle_pause)
        self.clear.clicked.connect(self._clear)
        self.save.clicked.connect(self._save)
        row.addWidget(QLabel("Cmd")); row.addWidget(self.cmd, 2)
        row.addWidget(self.filter, 2)
        row.addWidget(self.start); row.addWidget(self.stop)
        row.addWidget(self.pause); row.addWidget(self.latest)
        row.addWidget(self.clear); row.addWidget(self.save)

        self.statusrow = QLabel("○ stopped")
        self._count = 0
        self._save_done.connect(self._on_saved)
        self._save_gate = qtutil.SignalGate(self._save_done)
        # while a note (a Save result) is up, the automatic status updates wait
        self._note_timer = QTimer(self); self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._note_expired)
        self._status_stale = False      # an update waited: show it when the note goes

        self.view = _LogView()
        self.follower = TextFollower(self.view, self.latest)
        self.view.setMaximumBlockCount(_VIEW_LINES)
        self._highlighter = _LevelHighlighter(self.view.document())

        # find-in-log (Ctrl+F): Enter / F3 = next, Shift+Enter / Shift+F3 = previous
        find_row = QHBoxLayout()
        self.find = QLineEdit(); self.find.setPlaceholderText("find in the log (Ctrl+F)")
        self.find.returnPressed.connect(self.find_next)
        self.find.textChanged.connect(lambda _t: self._reset_find())
        self.find_case = QCheckBox("Match case")
        self.find_case.toggled.connect(lambda _on: self._reset_find())
        prev_btn = QPushButton("◀"); prev_btn.setProperty("role", "ghost")
        prev_btn.setToolTip("Previous match (Shift+F3)")
        prev_btn.clicked.connect(self.find_previous)
        next_btn = QPushButton("▶"); next_btn.setProperty("role", "ghost")
        next_btn.setToolTip("Next match (F3)")
        next_btn.clicked.connect(self.find_next)
        self._find_status = QLabel("")
        self._find_status.setToolTip(
            f"Find searches the view, which holds the latest {_VIEW_LINES:,} lines; "
            f"without a match there it looks in the older lines kept (up to "
            f"{_KEEP_LINES:,}, what Save writes)")
        # Find searches the view (the latest _VIEW_LINES lines); a miss there is
        # looked for in the older lines kept, and this shows them
        self._find_show = QPushButton("Filter for it"); self._find_show.setProperty("role", "ghost")
        self._find_show.setToolTip("Show only the lines with it (replaces the filter)")
        self._find_show.clicked.connect(self._filter_for_find)
        self._find_show.hide()
        self._find_seq = 0              # bumped per search: a late answer is dropped
        self._find_done.connect(self._on_find_done)
        self._find_gate = qtutil.SignalGate(self._find_done)
        find_row.addWidget(QLabel("Find")); find_row.addWidget(self.find, 1)
        find_row.addWidget(prev_btn); find_row.addWidget(next_btn)
        find_row.addWidget(self.find_case); find_row.addWidget(self._find_status)
        find_row.addWidget(self._find_show)

        lay.addLayout(row); lay.addWidget(self.statusrow); lay.addWidget(self.view, 1)
        lay.addLayout(find_row)

        # Scoped to THIS tab. The default (window) context made them fire while
        # typing in another pane's terminal in split view, and Ctrl+S clashed
        # with the File menu's shortcut so neither one fired.
        for seq, slot in (("Ctrl+S", self._save), ("Ctrl+L", self._clear),
                          ("Ctrl+R", self._start), ("Ctrl+F", self._focus_find),
                          ("F3", self.find_next), ("Shift+F3", self.find_previous),
                          ("Shift+Return", self.find_previous)):
            shortcut = QShortcut(QKeySequence(seq), self, activated=slot)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)

        # drain buffered lines and build the view on a timer (bounded work ->
        # never freezes). It only runs while there is something to do — not for
        # every tab ever opened.
        self._timer = QTimer(self); self._timer.timeout.connect(self._on_timer)
        # re-filter a moment after the user stops typing, not on every keystroke
        self._filter_timer = QTimer(self); self._filter_timer.setSingleShot(True)
        self._filter_timer.timeout.connect(self._apply_filter)
        self.filter.textChanged.connect(lambda _t: self._filter_timer.start(300))

    def set_handler(self, handler):
        """A new connection (also a reconnect): what the last one's target had
        is forgotten. The target is asked when the page shows or Start is
        pressed, never for the connect's sake."""
        self.handler = handler
        if self._target is not None:
            self._target.forget()
        windows = getattr(handler, "known_os", None) == "windows"
        self._target = None if handler is None or windows else log_sources.LogTarget(handler)
        self._show_offers(None)
        # (later: a reconnect turns to the Terminal page right after this)
        qtutil.single_shot(0, self, self._ask_if_shown)

    # ---- what the target has ----
    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        self._ask_if_shown()

    def _ask_if_shown(self):
        if self.isVisible():
            self._ask(self._target)

    def _ask(self, target):
        """Ask *target* what it has, on a thread of its own (it asks once)."""
        if target is None or target.settled:
            return
        gate = self._target_gate

        def work():
            target.ask()
            gate.emit(target)
        threading.Thread(target=work, name="logs-target", daemon=True).start()

    def _on_target_known(self, target):
        if target is self._target:                    # (not an earlier connection's)
            self._show_offers(target.found)

    def _show_offers(self, found):
        """Grey the sources the target does not have, with the reason; with
        nothing known (None) every one can be picked."""
        model = self.cmd.model()
        for command, why in log_sources.offers(found).items():
            if command == self._own_command:
                continue
            item = model.item(self.cmd.findText(
                command, Qt.MatchExactly | Qt.MatchCaseSensitive))
            item.setEnabled(not why)
            item.setData(why, _MISSING_ROLE)
            item.setToolTip(why[:1].upper() + why[1:])
        view = self.cmd.view()                        # (wide enough for the reasons)
        view.setMinimumWidth(view.sizeHintForColumn(0) + 2 * view.frameWidth()
                             + view.verticalScrollBar().sizeHint().width())
        text = self.cmd.currentText()
        if not self._chosen and text != self._own_command:
            other = log_sources.stand_in(text, found)
            if other != text:
                # (by its index: with only the text set, the box emits activated,
                # as if the user had picked it, once it loses the focus)
                self.cmd.setCurrentIndex(self.cmd.findText(
                    other, Qt.MatchExactly | Qt.MatchCaseSensitive))

    def _on_chosen(self, *_):
        self._chosen = True

    def _on_typed(self, text):
        self._chosen, self._typed = True, text.replace("\r", "").strip()

    # ---- stream control ----
    def _start(self):
        if not self.handler:
            self.statusrow.setText("○ not connected")
            return
        self._stop()
        self._reset_find()
        self._count, self._ended = 0, ""
        self.stop_event = threading.Event()
        raw = self.cmd.currentText().replace("\r", "").strip()
        # cmd.exe / PowerShell: run the command as typed, with no pty. (What a
        # POSIX shell is sent is a syntax error there.) Any other target is
        # asked what it has first, for the list or by the log's own worker,
        # whichever comes first: one round trip.
        windows = getattr(self.handler, "known_os", None) == "windows"
        target = None if windows else self._target
        self._ask(target)
        self._thread = _LogThread(self.handler, raw, self.stop_event, not windows,
                                  target=target, own=raw in (self._own_command, self._typed))
        self._thread.stopped.connect(self._on_stream_ended)
        self._thread.start()
        self._timer.start(_TICK_MS)
        self.statusrow.setText(f"{self._running_words(raw)} — {raw}")

    def _stop(self):
        """Stop the stream WITHOUT waiting for the worker on the GUI thread. It is
        parked: a worker stuck on a dead link finishes on its own later, and its
        QThread is never dropped while still running (which aborts the app).
        What it had already buffered is still taken, a step per tick."""
        self.stop_event.set()
        self._retire_thread()
        self._show_status()

    def _on_stream_ended(self):
        # The command ended on its own (or failed). run() emits `stopped` as its
        # LAST step, so the thread is usually still running here: dropping the
        # only reference to it then destroyed a running QThread, and Qt aborted
        # the whole app — after every one-shot preset (journalctl, dmesg …).
        if self._thread is not None and not self._thread.over.is_set():
            return                 # (an earlier stream's signal, on its way at Start)
        self._ended = getattr(self._thread, "ended", "") or self._ended
        self._retire_thread()
        self._show_status(auto=True)

    def _retire_thread(self):
        thread, self._thread = self._thread, None
        if thread is not None:
            qtutil.park_thread(thread)      # kept alive until it really ends
            self._stopping = [*self._running(self._stopping), thread]
            self._sources.append(thread)    # its buffered tail is still taken
            self._on_timer()
            self._kick()

    @staticmethod
    def _running(threads) -> list:
        return [t for t in threads if t is not None and t.isRunning()]

    def _toggle_pause(self):
        self._paused = not self._paused
        self.pause.setText("Resume" if self._paused else "Pause")
        if not self._paused:
            self._render_all()              # show what arrived while paused

    # ---- lines ----
    def _on_timer(self):
        self._drain()
        self._work()
        if self._thread is None and not self._busy():
            self._timer.stop()

    def _drain(self):
        """Take what the workers buffered (bounded per tick), oldest first."""
        budget = _PULL_LINES
        shown = self._count
        sources = self._sources + ([self._thread] if self._thread is not None else [])
        for source in sources:
            lines = source.pull(budget)
            if lines:
                self._store(lines)
            if len(lines) < budget and source is not self._thread:
                self._sources.remove(source)   # a stopped worker, now emptied
            budget -= len(lines)
            if budget <= 0:
                break
        # only when lines were shown: re-set every tick, it wiped a Save result.
        # Also once the worker has stopped: what it had left (a one-shot
        # command's backlog) is drained after that and must be counted too.
        if self._count != shown:
            self._show_status(auto=True)

    def _accept(self, lines):
        """Take *lines* as if they had just arrived."""
        self._store(lines)
        self._work()
        self._kick()

    def _store(self, lines):
        self._lines.extend(lines)           # kept even when filtered out / paused
        if self._paused:
            return
        shown = self._matching(lines)
        if shown:
            self._count += _counted(shown)
            if len(self._pending) + len(shown) >= _VIEW_LINES:
                # these alone push everything shown now out of the view: start
                # it afresh rather than lay out lines that are dropped at once
                self._view_reset = True
                self._older.clear()
                self._older_count = 0
            self._pending.extend(shown)     # (bounded: the oldest fall off)

    def _matching(self, lines):
        rx = self._rx
        if rx is None:
            return list(lines)
        return [ln for ln in lines if type(ln) is _Marker or rx.search(ln)]

    def _busy(self) -> bool:
        return bool(self._sources or self._pending or self._older
                    or self._scan is not None or self._view_reset)

    def _kick(self):
        if not self._timer.isActive() and (self._thread is not None or self._busy()):
            self._timer.start(_TICK_MS)

    def _apply_filter(self):
        pattern = self.filter.text().strip()
        self._reset_find()                   # a search still running is for the old view
        self._rx, self._rx_note = None, ""
        if pattern:
            try:
                self._rx = re.compile(pattern)
            except re.error as exc:
                # say so — silently showing everything looked like "no matches
                # were filtered out"
                self._rx_note = f"   ⚠ filter ignored: not a valid regex ({exc})"
        self._render_all()

    def _render_all(self):
        """Re-show the stored lines under the current filter. Re-filtering and
        laying out up to 200k lines at once froze the window for 6-12 s, so it
        is done in timed steps: the newest lines first (the bottom of the view,
        where the user looks), then older ones above them."""
        with self.follower.held():
            self.view.clear()
        self._pending.clear()
        self._older.clear()
        self._older_count = 0
        self._view_reset = False
        self._count = 0
        self._scan = [list(self._lines), len(self._lines)] if self._lines else None
        self._work()
        self._kick()
        self._show_status()

    def _show_status(self, auto: bool = False):
        """Live / stopped and the line count. *auto*: an update nobody asked for
        (lines came in, the stream ended, a re-filter finished) — it waits while
        a note is up, and is shown when the note goes."""
        if auto and self._note_timer.isActive():
            self._status_stale = True
            return
        self._note_timer.stop()
        self._status_stale = False
        if self._thread is not None:
            state = self._running_words(self._thread.command)
        else:
            state = f"○ {self._ended or 'stopped'}"
        self.statusrow.setText(f"{state} — "
                               f"{self._count} lines{self._rx_note}")

    @staticmethod
    def _running_words(command: str) -> str:
        return "● printing once" if log_sources.prints_once(command) else "● live"

    def _show_note(self, text: str):
        """A Save result: it stays up _NOTE_SECONDS, and after that until the
        status has something new to say — a failed save is not wiped unseen."""
        self.statusrow.setText(text)
        self._status_stale = False
        self._note_timer.start(int(_NOTE_SECONDS * 1000))

    def _note_expired(self):
        if self._status_stale:
            self._show_status()

    def _work(self):
        """One step of view work, within _STEP_BUDGET of GUI time: new lines
        first, then a re-filter's older lines, then more re-filtering — so the
        newest matches show at once and the rest fills in above them."""
        deadline = time.perf_counter() + _STEP_BUDGET
        if self._view_reset:
            with self.follower.held():
                self.view.clear()
            self._view_reset = False
        while time.perf_counter() < deadline:
            if self._pending:
                lines, size = [], 0
                while self._pending and len(lines) < _CHUNK and size < _CHUNK_CHARS:
                    lines.append(_shown(self._pending.popleft()))
                    size += len(lines[-1])
                with self.follower.appending():
                    self.view.appendPlainText("\n".join(lines))
                self.follower.added(len(lines))
            elif self._older:
                self._insert_older()
            elif self._scan is not None:
                self._scan_step()
            else:
                break

    def _scan_step(self):
        snapshot, end = self._scan
        start = max(0, end - _SCAN_LINES)
        matched = self._matching(snapshot[start:end])
        self._count += _counted(matched)
        room = _VIEW_LINES - self._older_count - len(self._pending)
        if matched and room > 0:
            matched = matched[-room:]
            self._older.append(matched)           # older than all before it
            self._older_count += len(matched)
        self._scan[1] = start
        if start == 0:
            self._scan = None
            self._show_status(auto=True)

    def _insert_older(self):
        room = _VIEW_LINES - self.view.document().blockCount()
        if room <= 0:                             # the view is full: drop the rest
            self._older.clear()
            self._older_count = 0
            return
        newest = self._older[0]
        n = most = min(_CHUNK, len(newest), room)
        piece = [_shown(line) for line in newest[-most:]]
        size = 0
        for n in range(1, most + 1):
            size += len(piece[-n])
            if size >= _CHUNK_CHARS:
                break
        piece = piece[-n:]
        del newest[-n:]
        if not newest:
            self._older.popleft()
        self._older_count -= n
        self._insert_above(piece)

    def _insert_above(self, lines):
        doc = self.view.document()
        if doc.isEmpty():
            self.view.appendPlainText("\n".join(lines))
            return
        bar = self.view.verticalScrollBar()
        following = bar.value() >= bar.maximum()
        value = bar.value()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.Start)
        cursor.insertText("\n".join(lines) + "\n")
        # stay at the bottom, or keep the lines the user scrolled to in view
        bar.setValue(bar.maximum() if following else value + len(lines))

    # ---- find ----
    def _focus_find(self):
        self.find.setFocus()
        self.find.selectAll()

    def _find(self, backward: bool) -> bool:
        """Select the next / previous occurrence, wrapping round at the ends."""
        needle = self.find.text()
        if not needle:
            return False
        flags = QTextDocument.FindFlags()
        if backward:
            flags |= QTextDocument.FindBackward
        if self.find_case.isChecked():
            flags |= QTextDocument.FindCaseSensitively
        self._reset_find()
        if self.view.find(needle, flags):
            return True
        # not found from here: wrap round once
        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.End if backward else QTextCursor.Start)
        self.view.setTextCursor(cursor)
        if self.view.find(needle, flags):
            self._find_status.setText("wrapped")
            return True
        self._find_older(needle, self.find_case.isChecked())
        return False

    def _find_older(self, needle: str, case: bool):
        """Not in the view, which holds only the latest _VIEW_LINES lines: look
        in every stored line that passes the filter (what Save writes) — an
        error 60k lines back was "not found" although Save had it. On a worker:
        that is up to 200k lines."""
        lines = self._lines
        if len(lines) <= self.view.document().blockCount():
            self._find_status.setText("not found")    # the view has every line
            return
        self._find_status.setText("searching older lines…")
        seq, snapshot, rx, gate = self._find_seq, list(lines), self._rx, self._find_gate

        def work():
            want = needle if case else needle.lower()
            hits = 0
            for line in snapshot:
                if (want in (line if case else line.lower())
                        and (rx is None or type(line) is _Marker or rx.search(line))):
                    hits += 1
            gate.emit(seq, hits)

        threading.Thread(target=work, name="logs-find", daemon=True).start()

    def _on_find_done(self, seq: int, hits: int):
        if seq != self._find_seq:
            return                                    # searched for something else since
        if hits:
            self._find_status.setText(f"found in {hits:,} older line"
                                      f"{'s' if hits > 1 else ''} (not shown)")
            self._find_show.show()
        else:
            self._find_status.setText("not found")

    def _filter_for_find(self):
        """Show the lines with what was found: the find text becomes the filter."""
        needle = self.find.text()
        if not needle:
            return
        # grouped: the filter text is stripped, and an escaped trailing space
        # ("error\ ") would end the pattern with a lone backslash
        pattern = "(?:" + re.escape(needle) + ")"
        if not self.find_case.isChecked():
            pattern = "(?i)" + pattern
        self.filter.setText(pattern)
        self._filter_timer.stop()                     # (setText started it)
        self._apply_filter()
        self._reset_find()

    def _reset_find(self):
        self._find_seq += 1
        self._find_status.setText("")
        self._find_show.hide()

    def find_next(self) -> bool:
        return self._find(False)

    def find_previous(self) -> bool:
        return self._find(True)

    def _clear(self):
        self._reset_find()
        self._lines.clear()
        self._pending.clear()
        self._older.clear()
        self._older_count = 0
        self._scan = None
        self._view_reset = False
        self._count = 0
        with self.follower.held():
            self.view.clear()

    def _save(self):
        from . import log_export
        base = (self.save_base() if callable(self.save_base) else None) or "log"
        path, fmt = log_export.ask_save_path(self, "Save log", base)
        if path:
            self._save_to(path, fmt)

    def _save_to(self, path: str, fmt: str = None) -> threading.Thread:
        """Write every stored line that passes the filter (not just the view's
        latest ones) to *path*, on a worker thread: as plain text, or in a
        format with the colours the view gives each level (log_export;
        *fmt* None: the one *path*'s extension names)."""
        from . import log_export
        lines, rx, gate = list(self._lines), self._rx, self._save_gate
        if fmt is None:
            fmt = log_export.format_for_path(path)

        def kept():
            for line in lines:
                if rx is None or type(line) is _Marker or rx.search(line):
                    yield line

        def work():
            try:
                count = 0
                if fmt in ("txt", "log"):
                    with open(path, "w", encoding="utf-8") as fh:
                        for line in kept():
                            fh.write(line + "\n")
                            count += 1
                else:
                    counted = []

                    def items():
                        for line in kept():
                            counted.append(1)
                            yield [(line, _level_style(line))], "\n"
                    log_export.export(path, fmt, items(),
                                      log_export.Page("#cfe3f7", "#000000", "Consolas", 10))
                    count = len(counted)
                gate.emit(f"saved {count} lines to {path}", path)
            except OSError as exc:
                gate.emit(f"⚠ could not save: {exc}", "")

        worker = threading.Thread(target=work, name="logs-save", daemon=True)
        worker.start()
        return worker

    def _on_saved(self, note: str, path: str) -> None:
        """The save is over: the card with Open and Show in folder (as the
        terminal's Save output), or the error; the status row has it too."""
        from . import toast
        self._show_note(note)
        if path:
            toast.saved_toast(self, path, "Log")
        else:
            toast.error_toast(self, note.lstrip("⚠ "), title="Save log", action_text="")

    def end_stream(self) -> list:
        """Stop what runs on this connection. Returns an Event for each worker
        that still ends its command on the target, over the connection: it is
        set once that is done. (Not the QThreads: whoever waits elsewhere could
        be the last to hold one, and destroy it on its own thread.)"""
        if self._thread is not None:
            self._stop()
        self.stop_event.set()
        if self._target is not None:
            self._target.forget()
        return [thread.over for thread in self._running(self._stopping)]

    def close_tab(self) -> list:
        """Stop the stream and drop the backlog — rendering it into a view about
        to be deleted froze the window for seconds. Returns what end_stream
        does."""
        self.stop_event.set()
        self._target_gate.close()
        if self._target is not None:
            self._target.forget()
        self._save_gate.close()
        self._find_gate.close()
        self._note_timer.stop()
        thread, self._thread = self._thread, None
        qtutil.park_thread(thread)
        workers = [t.over for t in self._running([*self._stopping, thread])]
        self._stopping = []
        self._sources.clear()
        self._timer.stop()
        self._filter_timer.stop()
        self._clear()
        return workers

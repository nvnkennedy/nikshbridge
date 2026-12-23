"""Rich, structured result objects returned by every action."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, asdict
from typing import Optional


# ANSI/VT escape sequences (CSI like ESC[23;80H, OSC like ESC]0;title BEL, etc.)
# NB: the CSI (\[…) and OSC (\]…) branches come BEFORE the single-char C1 branch
# (`[@-Z\\-_]`) — that class also covers `]` (0x5D), so if it came first it would
# swallow the ESC] introducer and leave the OSC title text (e.g. "0;title") behind.
# The same goes for the string sequences (DCS/SOS/PM/APC … ST). Sequences with an
# intermediate byte (ESC ( B — the charset designation ncurses emits for sgr0)
# need their own branch too, or "(B" is left behind in the text.
_ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]"                  # CSI
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"              # OSC … BEL / ST
    r"|[PX^_][^\x1b]*\x1b\\"                       # DCS / SOS / PM / APC … ST
    r"|[ -/]+[0-~]"                                # intermediate(s) + final: ESC ( B
    r"|[0-~])")                                    # two-character escapes: ESC 7, ESC M
# control chars except tab(09), newline(0a), carriage-return(0d handled separately)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def strip_ansi(text: str) -> str:
    """Remove ANSI/VT escape codes, carriage returns, and other control chars,
    so streamed console output is clean to save, match, and read."""
    if not text:
        return text
    text = _ANSI_RE.sub("", text)
    text = text.replace("\r", "")
    return _CTRL_RE.sub("", text)


# The edits a shell makes to the line being typed (Tab completion, history,
# backspace): a backspace, a carriage return that does not end the line, and
# cursor moves and erases within the line.
_EDIT_RE = re.compile(r"\x08|\r(?!\r*\n|\r*$)|\x1b\[[0-?]*[ -/]*[@CDGKPXJ`]")
_CSI_RE = re.compile(r"\x1b\[([0-?]*)[ -/]*([@-~])")


def terminal_text(text: str, tab_size: int = 8) -> str:
    """*text* as a terminal shows it, line by line: the escape codes removed (as
    :func:`strip_ansi` does) and the edits made to a line applied. A backspace
    or a carriage return moves back and what comes next overwrites; a Tab moves
    to the next tab stop; cursor moves and erases act within the line.

    Without them, a line where a shell redrew what was typed (Tab completion,
    for one) was saved with what the screen had overwritten, a Tab where the
    completion was. A line with no such edit comes out as strip_ansi gives it,
    so a Tab in a program's output stays a Tab. Moves to other lines (a
    full-screen program) cannot be shown in plain text and are left out."""
    if not text or not _EDIT_RE.search(text):
        return strip_ansi(text)
    return "\n".join(_edited_line(line, tab_size) if _EDIT_RE.search(line)
                     else strip_ansi(line) for line in text.split("\n"))


def _edited_line(line: str, tab_size: int) -> str:
    """One line (no newline in it) with its edits applied; see terminal_text."""
    # each cell is [character, kind]: kind 0 is a character written there, -1
    # a blank nothing wrote (padding, erased), and a positive number the id of
    # the Tab whose gap the cell is part of. A Tab's gap that nothing touched
    # is written back as a Tab; one written over, cut or moved is spaces.
    # Blanks at the end of the line show nothing on screen: they are dropped.
    cells: list = []
    gaps: dict = {}              # tab id -> width, while that gap is untouched
    cur = 0
    next_id = 1

    def spoil(lo, hi=None):
        for cell in cells[lo:hi]:
            if cell[1] > 0:
                gaps.pop(cell[1], None)

    def blank():
        return [" ", -1]

    i, end = 0, len(line)
    while i < end:
        ch = line[i]
        if ch == "\x1b":
            csi = _CSI_RE.match(line, i)
            if csi is None:
                other = _ANSI_RE.match(line, i)
                i = other.end() if other else i + 1
                continue
            i = csi.end()
            params, final = csi.group(1), csi.group(2)
            try:
                count = int(params.lstrip("?").split(";")[0] or 0)
            except ValueError:
                count = 0
            step = max(1, count)
            if final == "D":
                cur = max(0, cur - step)
            elif final == "C":
                cur += step
            elif final in "G`":
                cur = step - 1
            elif final in "KJ":
                if count == 0:                       # to the end of the line
                    spoil(cur)
                    del cells[cur:]
                elif count == 1:                     # from the start to the cursor
                    spoil(0, cur + 1)
                    for k in range(min(cur + 1, len(cells))):
                        cells[k] = blank()
                else:                                # the whole line
                    cells.clear()
                    gaps.clear()
            elif final == "P":                       # delete characters
                spoil(cur)
                del cells[cur:cur + step]
            elif final == "@":                       # insert blanks
                if cur < len(cells):
                    spoil(cur)
                    cells[cur:cur] = [blank() for _ in range(step)]
            elif final == "X":                       # erase characters
                spoil(cur, cur + step)
                for k in range(cur, min(cur + step, len(cells))):
                    cells[k] = blank()
            # colours, and moves to other lines: nothing to show here
            continue
        if ch == "\r":
            cur = 0
        elif ch == "\x08":
            cur = max(0, cur - 1)
        elif ch == "\t":
            stop = (cur // tab_size + 1) * tab_size
            if cur >= len(cells):                    # past the text: a real gap
                cells.extend(blank() for _ in range(cur - len(cells)))
                cells.extend([" ", next_id] for _ in range(stop - cur))
                gaps[next_id] = stop - cur
                next_id += 1
            cur = stop
        elif ch >= " " and ch != "\x7f":
            if cur > len(cells):
                cells.extend(blank() for _ in range(cur - len(cells)))
            if cur == len(cells):
                cells.append([ch, 0])
            else:
                spoil(cur, cur + 1)
                cells[cur] = [ch, 0]
            cur += 1
        i += 1
    last = len(cells)
    while last and (cells[last - 1][1] < 0
                    or (cells[last - 1][1] > 0 and cells[last - 1][1] not in gaps)):
        last -= 1
    out, k = [], 0
    while k < last:
        ch, kind = cells[k]
        if kind > 0 and kind in gaps:
            out.append("\t")
            k += gaps[kind]
        else:
            out.append(ch)
            k += 1
    return "".join(out)


# ---- the same, with the colours: (text, style) runs ---------------------------
_SGR_RE = re.compile(r"\x1b\[([0-9;:]*)m")


def _xterm_256(index: int, normal, bright) -> str:
    if index < 8:
        return normal[index]
    if index < 16:
        return bright[index - 8]
    if index < 232:
        index -= 16
        steps = (0, 95, 135, 175, 215, 255)
        return "#%02x%02x%02x" % (steps[index // 36], steps[index // 6 % 6], steps[index % 6])
    level = 8 + 10 * (index - 232)
    return "#%02x%02x%02x" % (level, level, level)


class Sgr:
    """The colours a terminal writes in (its SGR state), carried from one line
    to the next as a terminal does. *normal* and *bright* are the 8 colours
    (black, red, green, yellow, blue, magenta, cyan, white) as ``#rrggbb``;
    *fg* and *bg* the view's own, for reverse video; *bold_fg* the view's own
    text colour in bold. :meth:`style` is the current look as NikShBridge's
    terminal draws it: ``(foreground, background, False)``, a colour None
    where it is the view's own, None as a whole for the view's default look.
    Bold is drawn as the bright colour, not in a bolder weight, as the
    terminal does (256 and true colours stay as they are)."""

    def __init__(self, normal, bright, fg: str, bg: str, bold_fg: str = None):
        self.normal, self.bright, self.view_fg, self.view_bg = normal, bright, fg, bg
        self.bold_fg = bold_fg or fg
        self.reset()

    def reset(self) -> None:
        self.fg = self.bg = None         # fg: None, an int (one of the 8) or "#rrggbb"
        self.bold = self.inverse = False

    def _colour(self, parts):
        """A 38/48 colour from *parts* after the 38/48 (``5;n`` or ``2;r;g;b``;
        the colon form may hold a colour-space id before r:g:b): ``(colour,
        how many parts it took)``, colour None when it is not one."""
        if not parts or parts[0] is None:
            return None, 0
        if parts[0] == 5 and len(parts) >= 2 and parts[1] is not None:
            return _xterm_256(min(255, parts[1]), self.normal, self.bright), 2
        if parts[0] == 2 and len(parts) >= 4:
            rgb = parts[1:4]
            if None in rgb:
                return None, 4
            return "#%02x%02x%02x" % tuple(min(255, c) for c in rgb), 4
        return None, 1

    def apply(self, params: str) -> None:
        tokens = []
        for group in params.split(";"):
            if ":" in group:              # one colon group is one unit (38:2::r:g:b)
                tokens.append([int(p) if p.isdigit() else None for p in group.split(":")])
            else:
                tokens.append(int(group) if group.isdigit() else 0)
        i = 0
        while i < len(tokens):
            token = tokens[i]
            if isinstance(token, list):
                if token[0] in (38, 48):
                    rest = token[1:]
                    if len(rest) >= 5 and rest[0] == 2:      # 2:colour-space:r:g:b
                        rest = [2] + rest[2:5]
                    colour, _used = self._colour(rest)
                    if colour is not None:
                        if token[0] == 38:
                            self.fg = colour
                        else:
                            self.bg = colour
                i += 1                     # any other colon group (4:3 ...) is ignored
                continue
            code = token
            if code == 0:
                self.reset()
            elif code == 1:
                self.bold = True
            elif code == 22:
                self.bold = False
            elif code == 7:
                self.inverse = True
            elif code == 27:
                self.inverse = False
            elif 30 <= code <= 37:
                self.fg = code - 30
            elif code == 39:
                self.fg = None
            elif 40 <= code <= 47:
                self.bg = self.normal[code - 40]
            elif code == 49:
                self.bg = None
            elif 90 <= code <= 97:
                self.fg = self.bright[code - 90]
            elif 100 <= code <= 107:
                self.bg = self.bright[code - 100]
            elif code in (38, 48):
                rest = [t if isinstance(t, int) else None for t in tokens[i + 1:i + 5]]
                colour, used = self._colour(rest)
                if colour is not None:
                    if code == 38:
                        self.fg = colour
                    else:
                        self.bg = colour
                i += used
            i += 1

    def style(self):
        fg, bg = self.fg, self.bg
        if isinstance(fg, int):
            fg = (self.bright if self.bold else self.normal)[fg]
        elif fg is None and self.bold:
            fg = self.bold_fg
        if self.inverse:
            fg, bg = (bg or self.view_bg), (fg or self.view_fg)
        if fg is None and bg is None:
            return None
        return (fg, bg, False)


def styled_line(line: str, sgr: Sgr, tab_size: int = 8) -> list:
    """One line (no newline in it) as :func:`terminal_text` shows it, in
    ``(text, style)`` runs with the colours it was written in (*sgr*, the
    state the previous lines left, is updated). Joined, the runs' text is
    exactly what terminal_text gives for the line."""
    if not _EDIT_RE.search(line):
        runs, pos = [], 0
        for match in _SGR_RE.finditer(line):
            piece = strip_ansi(line[pos:match.start()])
            if piece:
                runs.append((piece, sgr.style()))
            sgr.apply(match.group(1))
            pos = match.end()
        piece = strip_ansi(line[pos:])
        if piece:
            runs.append((piece, sgr.style()))
        return runs
    return _edited_runs(line, sgr, tab_size)


def _edited_runs(line: str, sgr: Sgr, tab_size: int) -> list:
    """:func:`_edited_line`, each cell with the look it was written in."""
    cells: list = []                     # [character, kind, style]
    gaps: dict = {}
    cur = 0
    next_id = 1

    def spoil(lo, hi=None):
        for cell in cells[lo:hi]:
            if cell[1] > 0:
                gaps.pop(cell[1], None)

    def blank():
        return [" ", -1, None]

    i, end = 0, len(line)
    while i < end:
        ch = line[i]
        if ch == "\x1b":
            csi = _CSI_RE.match(line, i)
            if csi is None:
                other = _ANSI_RE.match(line, i)
                i = other.end() if other else i + 1
                continue
            i = csi.end()
            params, final = csi.group(1), csi.group(2)
            if final == "m":
                # (ESC[>4;2m and the like set a mode, not a colour)
                if not params or params[0] not in "<=>?":
                    sgr.apply(params)
                continue
            try:
                count = int(params.lstrip("?").split(";")[0] or 0)
            except ValueError:
                count = 0
            step = max(1, count)
            if final == "D":
                cur = max(0, cur - step)
            elif final == "C":
                cur += step
            elif final in "G`":
                cur = step - 1
            elif final in "KJ":
                if count == 0:
                    spoil(cur)
                    del cells[cur:]
                elif count == 1:
                    spoil(0, cur + 1)
                    for k in range(min(cur + 1, len(cells))):
                        cells[k] = blank()
                else:
                    cells.clear()
                    gaps.clear()
            elif final == "P":
                spoil(cur)
                del cells[cur:cur + step]
            elif final == "@":
                if cur < len(cells):
                    spoil(cur)
                    cells[cur:cur] = [blank() for _ in range(step)]
            elif final == "X":
                spoil(cur, cur + step)
                for k in range(cur, min(cur + step, len(cells))):
                    cells[k] = blank()
            continue
        if ch == "\r":
            cur = 0
        elif ch == "\x08":
            cur = max(0, cur - 1)
        elif ch == "\t":
            stop = (cur // tab_size + 1) * tab_size
            if cur >= len(cells):
                cells.extend(blank() for _ in range(cur - len(cells)))
                look = sgr.style()
                cells.extend([" ", next_id, look] for _ in range(stop - cur))
                gaps[next_id] = stop - cur
                next_id += 1
            cur = stop
        elif ch >= " " and ch != "\x7f":
            if cur > len(cells):
                cells.extend(blank() for _ in range(cur - len(cells)))
            if cur == len(cells):
                cells.append([ch, 0, sgr.style()])
            else:
                spoil(cur, cur + 1)
                cells[cur] = [ch, 0, sgr.style()]
            cur += 1
        i += 1
    last = len(cells)
    while last and (cells[last - 1][1] < 0
                    or (cells[last - 1][1] > 0 and cells[last - 1][1] not in gaps)):
        last -= 1
    runs: list = []
    k = 0
    while k < last:
        ch, kind, look = cells[k]
        if kind > 0 and kind in gaps:
            ch, k = "\t", k + gaps[kind]
        else:
            k += 1
        if runs and runs[-1][1] == look:
            runs[-1][0].append(ch)
        else:
            runs.append(([ch], look))
    return [("".join(chars), look) for chars, look in runs]


# Sizes are counted in 1024s, as Windows Explorer and ``ls -lh`` do: a
# 501,234,567-byte file is 478.0 MB here (a phone or a website, counting in
# 1000s, says "501 MB"). One counting for every size NikShBridge shows.
SIZE_COUNTING = "1 MB = 1,048,576 bytes, as Windows Explorer and ls -lh count"


def _size_parts(num) -> tuple:
    """(value, unit) of *num* bytes, counted in 1024s: (478.02, "MB")."""
    n = float(num)
    if abs(n) < 1024.0:
        return n, "B"
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        n /= 1024.0
        if abs(n) < 1024.0 or unit == "PB":
            return n, unit
    return n, "PB"                       # (not reached)


def _human_size(num: float) -> str:
    """The library's compact spelling: "478.0MB", "500.0B"."""
    value, unit = _size_parts(num)
    return f"{value:.1f}{unit}"


def size_text(num) -> str:
    """A size as the window shows it: "478.0 MB", "500 B"; "" when there is
    none (None, or not a number)."""
    try:
        n = float(num)
    except (TypeError, ValueError):
        return ""
    if -1024.0 < n < 1024.0:             # (the common case first: a list has many)
        return f"{n:.0f} B"
    value, unit = _size_parts(n)
    return f"{value:.1f} {unit}"


def _whole(num):
    """*num* as a whole number of bytes; None when it is none."""
    try:
        return int(num)
    except (TypeError, ValueError, OverflowError):
        return None


def exact_bytes(num) -> str:
    """"501,234,567 bytes" ("1 byte"); "" when there is no size."""
    n = _whole(num)
    if n is None:
        return ""
    return "1 byte" if n == 1 else f"{n:,} bytes"


def size_tip(num) -> str:
    """A size's tooltip: its exact bytes ("501,234,567 bytes") from 1 KB up;
    "" under 1 KB (its "15 B" is exact already) and when there is no size. How
    sizes are counted (SIZE_COUNTING) is said once, on the Size column's header."""
    n = _whole(num)
    return exact_bytes(n) if n is not None and abs(n) >= 1024 else ""


def size_and_bytes(num) -> str:
    """A finished size in a line: "478.0 MB · 501,234,567 bytes"; under 1 KB only
    the exact bytes ("15 bytes"); "" when there is no size."""
    n = _whole(num)
    if n is None:
        return ""
    return f"{size_text(n)} · {exact_bytes(n)}" if abs(n) >= 1024 else exact_bytes(n)


@dataclass
class CommandResult:
    """Result of a remote command execution."""

    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration: float
    host: str = ""
    started_at: float = field(default_factory=time.time)
    # True when the call was stopped through its ``cancel`` (exit_code is -1,
    # stdout / stderr hold what had arrived by then)
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.cancelled

    @property
    def text(self) -> str:
        """stdout with surrounding whitespace/newlines stripped - print-ready."""
        return self.stdout.strip()

    def __bool__(self) -> bool:
        return self.ok

    def as_dict(self) -> dict:
        return asdict(self)

    def __str__(self) -> str:
        status = ("cancelled" if self.cancelled
                  else "ok" if self.ok else f"FAILED (exit {self.exit_code})")
        return f"$ {self.command}  [{status}, {self.duration:.2f}s]"


@dataclass
class TransferResult:
    """Result of a file/dir transfer (push/pull via SFTP or SCP)."""

    source: str
    dest: str
    direction: str           # "push" or "pull"
    protocol: str            # "sftp" or "scp"
    size_bytes: int
    duration: float
    files: int = 1
    eject: str = ""          # a removable drive it was downloaded to ("F:"): to be
                             # ejected before it is unplugged

    @property
    def speed_bps(self) -> float:
        return self.size_bytes / self.duration if self.duration > 0 else 0.0

    @property
    def human_speed(self) -> str:
        return f"{_human_size(self.speed_bps)}/s"

    @property
    def human_size(self) -> str:
        return _human_size(self.size_bytes)

    def as_dict(self) -> dict:
        d = asdict(self)
        d.update(speed_bps=self.speed_bps, human_speed=self.human_speed)
        return d

    def __str__(self) -> str:
        verb = "Uploaded" if self.direction == "push" else "Downloaded"
        files = f"{self.files} files, " if self.files != 1 else ""
        # the size as the window writes it, with its exact bytes; the speed in
        # the same spelling (human_speed keeps its own, for --json)
        return (f"{verb} {self.source} -> {self.dest}  "
                f"({files}{size_and_bytes(self.size_bytes)} "
                f"in {self.duration:.2f}s, {size_text(self.speed_bps)}/s)"
                + (f". Eject {self.eject} before you unplug it" if self.eject else ""))


@dataclass
class ShellResult:
    """Result of an interactive shell read/expect operation."""

    output: str
    matched: Optional[str]
    timed_out: bool
    duration: float
    cancelled: bool = False         # stopped through ``cancel`` (channel closed)

    def __bool__(self) -> bool:
        return not self.timed_out and not self.cancelled

    def __str__(self) -> str:
        return (
            f"<ShellResult matched={self.matched!r} "
            f"timed_out={self.timed_out} cancelled={self.cancelled} "
            f"dur={self.duration:.2f}s>"
        )


@dataclass
class OperationResult:
    """
    Returned by safe-mode operations. Wraps a value or an error so GUI handlers
    never have to try/except. Falsy on failure.
    """

    success: bool
    action: str = ""
    value: object = None
    error: Optional[Exception] = None

    def __bool__(self) -> bool:
        return self.success

    def unwrap(self):
        """Return value on success, else re-raise the captured error."""
        if self.success:
            return self.value
        raise self.error if self.error else RuntimeError(f"{self.action} failed")

    def __str__(self) -> str:
        if self.success:
            return f"<OperationResult {self.action} ok value={self.value!r}>"
        return f"<OperationResult {self.action} error={self.error!r}>"

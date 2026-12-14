"""Tab in an SSH tab: NikShBridge's own list of what the word can become.

A shell on a small target (BusyBox ash, QNX's ksh, dash) completes poorly or
not at all. There Tab opens a list of the folders, files and programs that
match the word before the cursor, each with a coloured mark of its type, and
picking one types the rest of it into the shell. On the first word of a line
the list offers commands (the PATH's, the shell's built-ins) and the programs
in the current folder as ``./name``. Bash and zsh keep their own Tab (setting
``tab_completion``: "auto"; "list" always uses the list, "shell" never).

How it knows the line and the folder: at the session's start, the one line
NikShBridge types on the first prompt (see ``session_widgets``: only on a
quiet prompt, only while nothing has been typed, its echo not shown) also
appends an invisible OSC 7 (``ESC ] 7 ; file://host/path BEL``) to the end of
the shell's prompt (:func:`setup_part`). Where the terminal's cursor stands
when that sequence arrives is where the typed line begins, and the path is
the shell's folder; the sequence itself never reaches the screen
(:class:`PromptTracker`). Bash takes the line out of its history again; ash,
ksh and dash keep it there.

What it costs: the list is read with one ``ls -AF`` of the folder over the
connection that is already open (a channel of its own, never a new login),
off the GUI thread, kept for a few seconds per folder; the PATH's commands are
read once a minute at most. A target that has not answered within 2 s gets the
Tab itself (the shell's own completion). Windows targets, serial tabs and
local terminals are never touched.
"""

from __future__ import annotations

import os
import posixpath
import re
import socket
import threading
import time
from collections import namedtuple
from urllib.parse import unquote

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QKeyEvent, QPixmap
from PySide6.QtWidgets import (QApplication, QFrame, QLabel, QListWidget,
                               QListWidgetItem, QVBoxLayout)

from ...gui import settings
from ...gui.qtutil import SignalGate

# ---------------------------------------------------------------- the marks
# The mark the list puts before an option: a folder, a link, a program that
# runs (one with no type of its own below), or a file by its type.
COMPLETION_MARKS = {"dir": "📁", "link": "🔗", "exec": "🚀", "file": "📄"}
_TYPE_MARKS = {}
for _mark, _types in (
    ("📜", "sh bash zsh ksh csh fish"), ("🐍", "py pyc pyw pyz"),
    ("📦", "deb rpm ipk opk apk aab apex xapk whl snap flatpak"),
    ("🪟", "exe bat cmd ps1 msi com"), ("🧩", "so jar dex odex vdex oat ko a dll"),
    ("🖼", "png jpg jpeg gif webp bmp svg heic ico tif tiff"),
    ("🎬", "mp4 mkv avi mov webm 3gp ts h264 h265"),
    ("🎵", "mp3 wav ogg m4a flac aac opus amr"),
    ("🗜", "zip tar gz tgz 7z rar xz bz2 zst img lz4 cpio"),
    ("🧾", "json xml yaml yml csv db sqlite toml"), ("📕", "pdf"),
    ("📄", "txt log md rc prop conf cfg ini"),
):
    for _type in _types.split():
        _TYPE_MARKS[_type] = _mark


class Completion(str):
    """One option: the text that goes on the line for the word (the string
    itself, quoted as the shell reads it back), what the list shows
    (*display*), where on the line the word begins (*start*), what it is
    (*kind*: "dir", "link", "exec" for a program here, "file", or "cmd" for a
    command), and its bare *name* (what typing in the list narrows on)."""

    def __new__(cls, text, display=None, start=None, kind="", name=None):
        option = super().__new__(cls, text)
        option.display = text if display is None else display
        option.start = start
        option.kind = kind
        option.name = option.display if name is None else name
        return option


def completion_mark(option) -> str:
    """The mark the list shows before *option* ("" for a command)."""
    kind = getattr(option, "kind", "")
    if kind in ("dir", "link"):
        return COMPLETION_MARKS[kind]
    if kind in ("exec", "file"):
        name = getattr(option, "name", str(option)).strip("'\"/")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name.lstrip(".") else ""
        return _TYPE_MARKS.get(ext) or COMPLETION_MARKS[kind]
    return ""


# ------------------------------------------- reading the line as a shell does
# What the shell runs with no file in a PATH folder (POSIX, ksh and bash).
SHELL_BUILTINS = frozenset((
    "alias", "bg", "bind", "break", "builtin", "cd", "chdir", "command", "continue", "echo",
    "eval", "exec", "exit", "export", "false", "fc", "fg", "getopts", "hash", "jobs", "kill",
    "let", "print", "printf", "pwd", "read", "readonly", "return", "set", "shift", "source",
    "test", "time", "times", "trap", "true", "type", "typeset", "ulimit", "umask", "unalias",
    "unset", "wait", "whence",
))
# After one of these the next word is a command again.
_SHELL_COMMAND_ENDS = ";|&("
# After one of these the next word is a file.
_SHELL_REDIRECTS = "<>"
# What a backslash has to protect when a name goes on the line.
_SHELL_SPECIAL = frozenset(" \t\\'\"$`&;|()<>*?[]#!{}")
# start: where the word begins on the line; text: the word with its quoting
# taken off; command: it names a command; quote: the quote still open, if any.
ShellWord = namedtuple("ShellWord", "start text command quote")


def last_shell_word(line: str) -> ShellWord:
    """The word being typed at the end of *line*, read as the shell reads it:
    an escaped or quoted space is part of a word, and ``;``, ``|`` or ``&&``
    end a command although no space need surround them. A line that ends in
    a separator ends in an empty word."""
    start, text, quote = None, [], None
    at_command, after_redirect = True, False

    def end_word():
        nonlocal start, text, at_command, after_redirect
        if start is None:
            return
        if after_redirect:
            after_redirect = False
        elif not re.match(r"[A-Za-z_]\w*=", "".join(text)):  # FOO=1 cmd: cmd is the command
            at_command = False
        start, text = None, []

    index = 0
    while index < len(line):
        ch = line[index]
        if quote:
            following = line[index + 1:index + 2]
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and following and following in '"\\$`':
                index += 1
                text.append(following)
            else:
                text.append(ch)
        elif ch.isspace() or ch in _SHELL_COMMAND_ENDS or ch in _SHELL_REDIRECTS:
            end_word()
            if ch in _SHELL_COMMAND_ENDS:
                at_command, after_redirect = True, False
            elif ch in _SHELL_REDIRECTS:
                after_redirect = True
        else:
            start = index if start is None else start
            if ch == "\\":
                index += 1
                text.append(line[index:index + 1])
            elif ch in "'\"":
                quote = ch
            else:
                text.append(ch)
        index += 1
    word = "".join(text)
    return ShellWord(
        len(line) if start is None else start,
        word,
        at_command and not after_redirect and "/" not in word,
        quote,
    )


def shell_literal(value: str) -> str:
    """*value* in single quotes: the shell takes every character as it is."""
    return "'" + value.replace("'", "'\\''") + "'"


def word_for_line(text: str, quote: str = None, *, closed: bool = False) -> str:
    """*text* as it goes on the line: inside the quote the user opened (*closed*
    ends it too), else with backslashes before what the shell would act on."""
    if quote == "'":
        body = text.replace("'", "'\\''")
    elif quote == '"':
        body = re.sub(r'(["\\$`])', r"\\\1", text)
    else:
        return "".join("\\" + ch if ch in _SHELL_SPECIAL else ch for ch in text)
    return quote + body + (quote if closed else "")


def keystrokes(current: str, wanted: str) -> str:
    """What to type so that the line *current* reads *wanted*: the rest of it
    when it only grows, else a Backspace (DEL) for each character that differs
    and then the new text."""
    common = len(os.path.commonprefix([current, wanted]))
    return "\x7f" * (len(current) - common) + wanted[common:]


# ------------------------------------------------------------ the shell side
# The probe, run once over its own channel: which shell the target's login
# shell is (an exec runs it as ``$SHELL -c``). A shell that is not POSIX
# (csh, fish) prints no answer and is left alone.
_ANSWER = "@@sshc-tab@@"
PROBE = ('k=none; [ -n "$BASH_VERSION" ] && k=bash; [ -n "$ZSH_VERSION" ] && k=zsh; '
         '[ -n "$KSH_VERSION" ] && k=ksh; [ "$k" = none ] && '
         'case $(readlink /proc/$$/exe 2>/dev/null) in *busybox*) k=ash;; *dash) k=dash;; '
         'esac; echo "' + _ANSWER + '$k:$PATH"')
# shells whose own Tab is good: "auto" leaves them alone
OWN_TAB_SHELLS = ("bash", "zsh")
SETUP_SHELLS = ("bash", "zsh", "ksh", "ash", "dash")

# The line typed once into the shell: it appends the OSC 7 to the prompt the
# way that shell's line editor counts as taking no room (bash and BusyBox
# \[ \], zsh %{ %}, ksh the delimiter after which a CR starts PS1; dash has no
# line editor), and prints the marker with the shell's PATH. It starts with a
# space (bash keeps it out of its history with ignorespace; otherwise it is
# taken out again). A shell that is not the one probed says "none".
_POSIX_ONLY = '[ -z "$BASH_VERSION$ZSH_VERSION$KSH_VERSION" ]'
_SETUP = {
    "bash": ('[ -n "$BASH_VERSION" ] && { PS1="$PS1"\'\\[\\033]7;file://${PWD}\\007\\]\'; '
             'case $(history 1) in *7719*) history -d $HISTCMD;; esac; }'),
    "zsh": ('[ -n "$ZSH_VERSION" ] && { PS1="$PS1"$\'%{\\e]7;file://%d\\a%}\'; '
            + "}"),
    # (kept under 255 characters: a shell without its line editor reads a
    # line through the terminal's own input buffer, as small as that on QNX)
    "ksh": ('[ -n "$KSH_VERSION" ]&&{ _d=$(print \'\\001\\r\');case $PS1 in '
            '?"${_d#?}"*)_d=${PS1%"${PS1#?}"};;*)PS1=$_d$PS1;_d=${_d%?};;esac;'
            'PS1="$PS1$_d$(print \'\\033]7;file://\')\\${PWD}$(print \'\\007\')$_d";'
            "unset _d;}"),
    "ash": (_POSIX_ONLY + ' && { PS1="$PS1"\'\\[\\033]7;file://${PWD}\\007\\]\'; '
            + "}"),
    "dash": (_POSIX_ONLY + ' && { PS1="$PS1$(printf \'\\033]7;file://\')\\${PWD}'
             '$(printf \'\\007\')"; ' + "}"),
}


# bash keeps its own Tab ("auto"), with one thing added on the first word of
# a line: the current folder's programs as ./name (a program there runs only
# so; bash itself offers them only once ./ is typed). A completion rule for
# the first word (complete -I, bash 5.0 and later), set only where bash has no
# such rule of its own; with nothing to add, bash completes as it always does.
# A word with a / in it is bash's alone. No process substitution: bash running
# as sh (POSIX mode) cannot parse it before 5.1, and the whole line would fail.
# The names are split on new lines with globbing off for the moment; `local -`
# (bash 4.4, and the rule runs only on 5.0 and later) gives the shell its own
# options back when the function ends, also when a Ctrl+C ends it.
BASH_FIRST_WORD = (
    '[ -n "$BASH_VERSION" ] && { _sshc_i(){ local - w=${COMP_WORDS[COMP_CWORD]} f '
    "IFS=$'\\n';COMPREPLY=();case $w in */*)return;;esac;set -f;COMPREPLY=($(compgen "
    '-c -- "$w";compgen -d -- "$w"));set +f;for f in ./"$w"*;'
    'do [ -x "$f" ]&&[ ! -d "$f" ]&&COMPREPLY+=("$f");done;};complete -p -I >/dev/null '
    '2>&1||complete -I -o bashdefault -o default -o filenames -F _sshc_i 2>/dev/null;'
    'case $(history 1) in *7719*) history -d $HISTCMD;; esac; }')


def setup_part(kind: str) -> str:
    """The command that makes the *kind* shell's prompt report its folder, for
    the line typed at the session's start; "" for a shell not set up."""
    return _SETUP.get(kind, "")


def probe_answer(text) -> str:
    """The shell the probe found ("none" if none it knows)."""
    match = re.search(re.escape(_ANSWER) + r"(\w+)", text or "")
    kind = match.group(1) if match else "none"
    return kind if kind in SETUP_SHELLS else "none"


def probe_path(text):
    """The PATH the probe found (for the commands a first word can be), or None."""
    match = re.search(re.escape(_ANSWER) + r"\w+:([^\r\n]*)", text or "")
    return match.group(1) if match and match.group(1) else None


# ------------------------------------------------------------ the prompt
_OSC7_START = b"\x1b]7;"
_OSC7 = re.compile(rb"\x1b\]7;([^\x07\x1b]*)(?:\x07|\x1b\\)")
_OSC7_LONGEST = 4096          # an OSC 7 longer than this is not one
_SOH = b"\x01"                # ksh's delimiter of what takes no room in PS1


def osc7_path(payload: bytes):
    """The folder an OSC 7 names (``file://host/path``), or None."""
    text = payload.decode("utf-8", "replace")
    if not text.startswith("file://"):
        return None
    rest = text[len("file://"):]
    slash = rest.find("/")
    if slash < 0:
        return None
    path = unquote(rest[slash:])
    return path if path.startswith("/") else None


class PromptTracker:
    """Reads the shell's output on its way to the screen (the terminal's
    ``feed_filter``): every OSC 7 is taken out, and where the cursor stands
    when one arrives is remembered as the start of the typed line (*mark*),
    its path as the shell's folder (*cwd*). (The line that sets the prompt up
    is hidden by the session that types it.)"""

    def __init__(self, screen):
        self.screen = screen
        self.cwd = None
        self.mark = None             # (row id, column, columns, lines)
        self.path = None             # the shell's PATH, from the probe
        self.last_output = 0.0       # time.monotonic() of the last output
        self._tail = b""             # an OSC 7 still arriving
        self._soh_next = False       # a ^A may follow the last OSC 7

    # ---- the terminal's feed_filter
    def filter(self, data: bytes, feed) -> None:
        self.last_output = time.monotonic()
        self._show(data, feed)

    def _show(self, data: bytes, feed) -> None:
        if self._tail:
            data, self._tail = self._tail + data, b""
        pos = 0
        if self._soh_next:
            # ksh's delimiter (a ^A) right after an OSC 7 came in the next
            # piece: the screen would drop the text after it in its run
            self._soh_next = False
            if data[:1] == _SOH:
                pos = 1
        while True:
            start = data.find(_OSC7_START, pos)
            if start < 0:
                break
            match = _OSC7.match(data, start)
            if match is None:
                # an ESC with something after it ends it badly (an ST, ESC \,
                # would have matched): not an OSC 7 after all, shown as it is
                esc = data.find(b"\x1b", start + 1)
                if len(data) - start > _OSC7_LONGEST or 0 <= esc < len(data) - 1:
                    break
                if start > pos:
                    feed(data[pos:start])
                self._tail = data[start:]
                return
            # the ^A of ksh's prompt around it go too (see setup_part)
            lead = start - 1 if start > pos and data[start - 1:start] == _SOH else start
            if lead > pos:
                feed(data[pos:lead])
            self._found(match.group(1))
            pos = match.end()
            if pos == len(data):
                self._soh_next = True
            elif data[pos:pos + 1] == _SOH:
                pos += 1
        rest = data[pos:]
        # the start of an OSC 7 at the very end waits for the rest of it
        cut = next((n for n in (3, 2, 1) if rest.endswith(_OSC7_START[:n])), 0)
        if cut:
            if len(rest) > cut:
                feed(rest[:-cut])
            self._tail = rest[-cut:]
        elif rest:
            feed(rest)

    def _found(self, payload: bytes) -> None:
        path = osc7_path(payload)
        if path is None:
            return
        try:
            screen = self.screen
            self.mark = (screen.history.pushed + screen.cursor.y, screen.cursor.x,
                         screen.columns, screen.lines)
            self.cwd = path
        except Exception:            # (output is never lost over it)
            self.mark = None

    # ---- the typed line
    def typed_line(self):
        """The text between the end of the shell's prompt and the cursor, or
        None when that is not known: no prompt reported its end since the last
        Enter, a full-screen program is up, the window changed size, or the
        rows between are not one wrapped line."""
        mark, screen = self.mark, self.screen
        if mark is None or screen.in_alt_screen:
            return None
        row_id, column, columns, lines = mark
        if (columns, lines) != (screen.columns, screen.lines):
            return None
        top = len(screen.history.top)
        start = row_id - (screen.history.pushed - top)
        cursor = top + screen.cursor.y
        x = min(screen.cursor.x, screen.columns)
        if start < 0 or cursor < start or cursor - start > 16:
            return None
        if cursor == start and x < column:
            return None
        parts = []
        for row in range(start, cursor + 1):
            if row < cursor and not screen.row_text(row, columns - 1, columns).strip():
                return None          # a row that was not filled: not one line
            parts.append(screen.row_text(row, column if row == start else 0,
                                         x if row == cursor else columns))
        return "".join(parts)


# ------------------------------------------------------------ the listing
_SECTION = "@@sshc-tab@@"
_MAX_OUTPUT = 2 * 1024 * 1024
_Plan = namedtuple("_Plan", "word folder base dirpart commands")


def plan_for(line: str, cwd):
    """What a Tab at the end of *line* needs: the word, the folder to list
    (relative to *cwd*), the part of the name typed (*base*), the folder part
    as typed (*dirpart*) and whether commands are wanted. None for what the
    list does not complete (a variable, ``~user``): the shell's Tab then."""
    word = last_shell_word(line)
    text = word.text
    if "$" in text or "`" in text:
        return None
    if word.command and "/" not in text:
        return _Plan(word, cwd, text, "", True) if cwd else None
    if "/" in text:
        dirpart, base = text.rsplit("/", 1)
        dirpart += "/"
    else:
        dirpart, base = "", text
    if dirpart.startswith("~"):
        if not dirpart.startswith("~/"):
            return None
        rest = posixpath.normpath(dirpart[2:]) if dirpart[2:] else "."
        folder = "~/" if rest == "." else "~/" + rest
    elif dirpart.startswith("/"):
        folder = posixpath.normpath(dirpart)
    elif cwd:
        folder = posixpath.normpath(posixpath.join(cwd, dirpart or "."))
    else:
        return None
    return _Plan(word, folder, base, dirpart, False)


def _ls(folder: str) -> str:
    """``ls -AF`` of *folder* (a link to a folder is followed: the trailing
    slash), with ``-aF`` where an old ls has no -A."""
    if folder.startswith("~/"):
        rest = folder[2:].rstrip("/")
        arg = "~/" + (shell_literal(rest + "/") if rest else "")
    else:
        arg = shell_literal(folder.rstrip("/") + "/")
    return f"ls -AF {arg} 2>/dev/null || ls -aF {arg} 2>/dev/null"


def listing_script(folders, path=None, want_path=False) -> str:
    """One command listing each of *folders* and, with *want_path*, every
    folder of *path* (the shell's PATH; the exec's own when None), each part
    after a line of its own (``@@sshc-tab@@<index>`` / ``…P``)."""
    parts = [f"echo '{_SECTION}{index}'; {_ls(folder)}" for index, folder in enumerate(folders)]
    if want_path:
        value = shell_literal(path) if path else '"$PATH"'
        parts.append(f"echo '{_SECTION}P'; p={value}; IFS=:; "
                     'for d in $p; do [ -n "$d" ] && ls -F "$d/" 2>/dev/null; done')
    return "; ".join(parts)


def parse_sections(text: str) -> dict:
    """``{"0": [lines], "1": …, "P": [lines]}`` from a listing's output."""
    sections, current = {}, None
    for line in (text or "").split("\n"):
        line = line.rstrip("\r")
        if line.startswith(_SECTION):
            current = line[len(_SECTION):]
            sections[current] = []
        elif current is not None and line:
            sections[current].append(line)
    return sections


# a character no name in the list may hold: typed into the shell, a carriage
# return (or another control character) in a file name would run what follows
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# a command name offered for the first word: plain ones only (typed as it is)
_PLAIN_COMMAND = re.compile(r"[A-Za-z0-9_.+@%,:=-]+\Z")


def parse_ls(lines) -> list:
    """``[(name, kind)]`` from ``ls -F`` lines: dir/ program* link@ (a fifo |,
    a socket = and a door > are files)."""
    entries = []
    for line in lines:
        if line in ("./", "../", ".", ".."):
            continue
        tail = line[-1:]
        if tail == "/":
            entries.append((line[:-1], "dir"))
        elif tail == "*":
            entries.append((line[:-1], "exec"))
        elif tail == "@":
            entries.append((line[:-1], "link"))
        elif tail in ("|", "=", ">"):
            entries.append((line[:-1], "file"))
        else:
            entries.append((line, "file"))
    return [(name, kind) for name, kind in entries if name and not _CONTROL.search(name)]


def run_remote(handler, command: str, timeout: float):
    """*command*'s output over a channel of its own on *handler*'s open
    connection (never a new login: no connection, no answer), or None if it
    did not finish within *timeout* seconds."""
    client = getattr(handler, "_client", None)
    transport = client.get_transport() if client is not None else None
    if transport is None or not transport.is_active():
        return None
    deadline = time.monotonic() + timeout
    chan = transport.open_session(timeout=timeout)
    try:
        request = getattr(type(handler), "_request", None)
        try:
            if request is not None:
                request(chan, timeout, chan.exec_command, command)
            else:
                chan.exec_command(command)
        except Exception:
            # a server whose answer and close overtook its reply to the
            # request: what it sent is still there to read
            if not chan.recv_ready():
                raise
        chan.settimeout(0.2)
        out = bytearray()
        while len(out) < _MAX_OUTPUT:
            if time.monotonic() > deadline:
                return None
            try:
                piece = chan.recv(65536)
            except socket.timeout:
                continue
            if not piece:
                break
            out += piece
        return out.decode("utf-8", "replace")
    finally:
        chan.close()


class ListingCache:
    """What the listings said, for a few seconds per folder (the PATH's
    commands for a minute): Tab after Tab in one folder lists it once."""

    TTL = 5.0
    PATH_TTL = 60.0
    _MOST = 64

    def __init__(self):
        self._folders = {}
        self._commands = None        # (time, set of names)

    def folder(self, key):
        entry = self._folders.get(key)
        if entry is None or time.monotonic() - entry[0] > self.TTL:
            return None
        return entry[1]

    def put_folder(self, key, entries) -> None:
        now = time.monotonic()
        if len(self._folders) >= self._MOST:
            self._folders = {k: v for k, v in self._folders.items()
                             if now - v[0] <= self.TTL}
        self._folders[key] = (now, list(entries))

    def commands(self):
        entry = self._commands
        if entry is None or time.monotonic() - entry[0] > self.PATH_TTL:
            return None
        return entry[1]

    def put_commands(self, names) -> None:
        self._commands = (time.monotonic(), set(names))


def build_options(plan, entries, commands=None) -> list:
    """The options for *plan*: from *entries* (the folder's ``[(name,
    kind)]``) and, for a command, *commands* (the PATH's names)."""
    word = plan.word
    base = plan.base
    hidden = base.startswith(".")
    if plan.commands:
        names = {name for name in (commands or ())
                 if name.startswith(base) and _PLAIN_COMMAND.match(name)}
        names |= {name for name in SHELL_BUILTINS if name.startswith(base)}
        options = [Completion(name, name, word.start, "cmd") for name in sorted(names)]
        for name, kind in sorted(entries or ()):
            if kind == "exec" and name.startswith(base) and (hidden or not name.startswith(".")):
                options.append(Completion(word_for_line("./" + name, word.quote, closed=True),
                                          "./" + name, word.start, "exec", name))
        return options
    options = []
    for name, kind in sorted(entries or (), key=lambda e: (e[1] != "dir", e[0])):
        if not name.startswith(base) or (name.startswith(".") and not hidden):
            continue
        whole = plan.dirpart + name + ("/" if kind == "dir" else "")
        text = word_for_line(whole, word.quote, closed=kind != "dir")
        options.append(Completion(text, name + ("/" if kind == "dir" else ""),
                                  word.start, kind, name))
    return options


# ------------------------------------------------------------ the list
_POPUP_STYLE = (
    "QFrame#tabList{background:#1b1f24;border:1px solid #3a3f47;border-radius:6px;}"
    "QListWidget{background:transparent;border:none;color:#cfd8e3;outline:none;}"
    "QListWidget::item{padding:1px 6px;border-radius:4px;}"
    "QListWidget::item:selected{background:#264f78;color:#ffffff;}"
    "QLabel{color:#8a93a0;background:transparent;padding:2px 8px;}"
    "QScrollBar:vertical{background:transparent;width:10px;margin:0;}"
    "QScrollBar::handle:vertical{background:#3a3f47;border-radius:5px;min-height:24px;}"
    "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
    "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}"
)
_HINT = "↑↓ choose · Enter or Tab inserts · type to narrow · Esc closes"
# what typing in the list may add to the word (anything else ends the word)
_NAME_CHARS = re.compile(r"[\w.+\-@%,=:~]")


def _blank_icon() -> QIcon:
    pixmap = QPixmap(28, 28)
    pixmap.fill(Qt.transparent)
    return QIcon(pixmap)


class CompletionPopup(QFrame):
    """The list: marks by type, the arrows choose, Enter or Tab inserts,
    typing narrows it (and goes to the shell too), Esc closes."""

    def __init__(self, owner, term):
        super().__init__(term, Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("tabList")
        self.setStyleSheet(_POPUP_STYLE)
        self._owner = owner
        self._term = term
        self.line = ""
        self.plan = None
        self.options = []
        self.shown = []
        self.typed = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(2)
        self.head = QLabel()
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.list.setIconSize(QSize(18, 18))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.installEventFilter(self)
        self.list.itemClicked.connect(lambda _item: self._pick())
        self.foot = QLabel(_HINT)
        small = QFont(self.foot.font())
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1))
        self.head.setFont(small)
        self.foot.setFont(small)
        lay.addWidget(self.head)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.foot)

    def open(self, line, plan, options, folder) -> None:
        self.line, self.plan, self.options, self.typed = line, plan, list(options), ""
        font = QFont(getattr(self._term, "_font", self.list.font()))
        self.list.setFont(font)
        where = "commands and programs" if plan.commands else (folder or "")
        self.head.setText(f"{len(self.options)} in {where}" if where else "")
        self._fill()
        self._place()
        self.show()
        self.list.setFocus()

    def visible_options(self) -> list:
        want = self.plan.base + self.typed if self.plan else ""
        return [o for o in self.options if o.name.startswith(want)]

    def _fill(self) -> None:
        from ...gui import theme
        self.list.clear()
        # (by row: Qt hands a str subclass back as a plain str)
        self.shown = self.visible_options()
        blank = None
        for option in self.shown:
            mark = completion_mark(option)
            if mark:
                icon = theme.emoji_icon(mark)
            else:
                blank = blank or _blank_icon()
                icon = blank
            item = QListWidgetItem(icon, option.display)
            if option.kind == "dir":
                item.setForeground(QColor("#6fb3ff"))
            elif option.kind == "exec":
                item.setForeground(QColor("#7ee2a4"))
            elif option.kind == "link":
                item.setForeground(QColor("#74dbe6"))
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _place(self) -> None:
        term = self._term
        rows = min(12, max(1, self.list.count()))
        row_h = max(self.list.sizeHintForRow(0), 16) if self.list.count() else 18
        widest = max([self.list.fontMetrics().horizontalAdvance(o.display)
                      for o in self.options] + [self.foot.sizeHint().width() - 40, 160])
        width = min(widest + 70, max(240, int(term.width() * 0.7)))
        height = (rows * row_h + self.head.sizeHint().height()
                  + self.foot.sizeHint().height() + 18)
        self.resize(width, height)
        cell = term._cursor_cell() if hasattr(term, "_cursor_cell") else term.rect()
        below = term.mapToGlobal(cell.bottomLeft() + QPoint(0, 2))
        # (the terminal's own ``screen`` is its character grid, not Qt's)
        screen = QGuiApplication.screenAt(below) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        pos = below
        if area is not None:
            if pos.y() + height > area.bottom():
                pos = term.mapToGlobal(cell.topLeft()) - QPoint(0, height + 2)
            pos.setX(max(area.left(), min(pos.x(), area.right() - width)))
        self.move(pos)

    def _pick(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.shown):
            return
        option = self.shown[row]
        line = self.line + self.typed
        self._owner._popup_done(self)
        self.hide()
        self._owner._insert(line, option)

    def eventFilter(self, obj, event):
        if obj is self.list and event.type() == QEvent.KeyPress:
            self.key(event)
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        self.key(event)

    def key(self, event) -> None:
        key, mods = event.key(), event.modifiers()
        text = event.text()
        plain = not (mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))
        if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Tab) and plain:
            self._pick()
        elif key == Qt.Key_Escape:
            self.close()
        elif key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown,
                     Qt.Key_Home, Qt.Key_End, Qt.Key_Backtab):
            count = self.list.count()
            if not count:
                return
            row = self.list.currentRow()
            step = {Qt.Key_Up: -1, Qt.Key_Down: 1, Qt.Key_Backtab: -1,
                    Qt.Key_PageUp: -10, Qt.Key_PageDown: 10}.get(key)
            if key == Qt.Key_Home:
                row = 0
            elif key == Qt.Key_End:
                row = count - 1
            else:
                row = max(0, min(count - 1, row + step))
            self.list.setCurrentRow(row)
        elif key == Qt.Key_Backspace and plain:
            self._owner._own_send(b"\x7f")
            if not self.typed:
                self.close()
                return
            self.typed = self.typed[:-1]
            self._fill()
        elif plain and text and len(text) == 1 and _NAME_CHARS.match(text):
            self._owner._own_send(text.encode("utf-8"))
            self.typed += text
            self._fill()
            if not self.list.count():
                self.close()
        else:
            # anything else is the terminal's (Ctrl+C, a space, the arrows
            # left and right): the list closes and the key goes on
            self.close()
            QApplication.sendEvent(self._term, QKeyEvent(
                event.type(), key, mods, text, event.isAutoRepeat(), event.count()))

    def hideEvent(self, event):
        self._owner._popup_done(self)
        super().hideEvent(event)


# ------------------------------------------------------------ the controller
# a terminal's own answers to the program (cursor position, who it is): not typing
_REPLY = re.compile(rb"\x1b\[[\d;?>]*[Rcn]")


class TabCompleter(QObject):
    """Tab completion for one SSH tab's terminal over its *handler*'s open
    connection; *send* writes to the shell (the tab's ``_send``). The tab
    calls :meth:`sent` with everything it sends and :meth:`close` when the
    shell goes. The prompt's set-up goes out in the line the tab types at the
    session's start: :meth:`setup_part` says what it is, :meth:`setup_sent`
    that it went."""

    FALLBACK_S = 2.0          # a Tab not answered by then is the shell's
    LOOKUP_S = 3.0            # a listing is given up after this
    PROBE_S = 10.0            # the probe of the shell, once, in the background
    START_WAIT_S = 15.0       # no answer from the probe by then: no set-up
    _done = Signal(object, object)

    def __init__(self, term, handler, send):
        super().__init__(term)
        self.term = term
        self.handler = handler
        self._send = send
        self.tracker = PromptTracker(term.screen)
        self.cache = ListingCache()
        self.kind = None
        self.last_lookup_s = None     # how long the last listing took
        self.probe_error = None       # why the probe of the shell failed, if it did
        self._closed = False
        self._own = False             # sending what a completion types
        self._typed = False
        self._job = None
        self._popup = None
        self._state = "probe"
        self._started = time.monotonic()
        self._gate = SignalGate(self._done)
        self._done.connect(self._on_done)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)
        self._fallback = QTimer(self)
        self._fallback.setSingleShot(True)
        self._fallback.timeout.connect(self._on_fallback)
        term.feed_filter = self.tracker.filter
        term.installEventFilter(self)
        if self._mode() == "shell":
            self._state = "off"
        else:
            self._start(self._probe_worker)
            self._timer.start()

    # ---- the setting
    @staticmethod
    def _mode() -> str:
        mode = settings.get("tab_completion")
        return mode if mode in ("auto", "list", "shell") else "auto"

    def wanted(self) -> bool:
        """Whether Tab opens the list now (the setting and the shell)."""
        mode = self._mode()
        if mode == "shell" or self.tracker.cwd is None:
            return False
        return mode == "list" or (self.kind or "none") not in OWN_TAB_SHELLS + ("none",)

    # ---- the session's start
    def _start(self, target, *args) -> None:
        threading.Thread(target=target, args=args, name="tab-completion",
                         daemon=True).start()

    def _probe_worker(self) -> None:
        started = time.monotonic()
        try:
            text = run_remote(self.handler, PROBE, self.PROBE_S)
        except Exception as exc:
            text = None
            self.probe_error = f"{type(exc).__name__}: {exc}"
        self._gate.emit("probe", (text, time.monotonic() - started))

    def _on_probe(self, text) -> None:
        kind = probe_answer(text)
        self.kind = kind
        self.tracker.path = probe_path(text)
        mode = self._mode()
        if kind in SETUP_SHELLS and mode != "shell" and (
                mode == "list" or kind not in OWN_TAB_SHELLS):
            self._state = "ready"            # the session's start line sets it up
        elif kind == "bash" and mode == "auto":
            self._state = "assist"           # bash's own Tab, plus ./programs
        else:
            self._state = "off"
        self._timer.stop()

    # ---- the prompt's set-up, in the line the session types at its start
    def setup_part(self):
        """The command for that line, "" when none is wanted, None while the
        probe has not answered yet (the line waits for it)."""
        if self._state == "probe":
            return None
        if self._state == "assist":
            return BASH_FIRST_WORD
        return setup_part(self.kind) if self._state == "ready" else ""

    def setup_sent(self) -> None:
        if self._state in ("ready", "assist"):
            self._state = "done"

    def _tick(self) -> None:
        if self._closed:
            return
        if self._state == "probe" and time.monotonic() - self._started > self.START_WAIT_S:
            self._state = "off"              # no answer from the probe: no set-up
            self._timer.stop()

    # ---- what the tab sends
    def sent(self, data: bytes) -> None:
        """Everything the tab sends to the shell: an Enter (or Ctrl+C, Ctrl+D)
        ends the typed line."""
        if self._own:
            return
        if any(ch in data for ch in (b"\r", b"\n", b"\x03", b"\x04")):
            self.tracker.mark = None
        if not _REPLY.fullmatch(data):
            self._typed = True

    def _own_send(self, data: bytes) -> None:
        """Type into the shell for the user (a completion, the Tab passed on)."""
        self._own = True
        try:
            self._send(data)
        finally:
            self._own = False

    # ---- Tab
    def eventFilter(self, obj, event):
        if obj is self.term and event.type() == QEvent.KeyPress and not self._closed:
            from ...gui.vt100 import _MODIFIER_KEYS
            if event.key() in _MODIFIER_KEYS:
                return False
            mods = event.modifiers() & (Qt.ControlModifier | Qt.AltModifier
                                        | Qt.ShiftModifier | Qt.MetaModifier)
            if event.key() == Qt.Key_Tab and not mods:
                return self.tab()
        return False

    def tab(self) -> bool:
        """A Tab in the terminal: True if the list takes it (it opens now or
        once the listing is in), False if it goes to the shell."""
        if self._closed or not self.wanted():
            return False
        line = self.tracker.typed_line()
        plan = plan_for(line, self.tracker.cwd) if line is not None else None
        if plan is None:
            return False
        if self._job is not None:
            # still listing for the last one: this Tab is the shell's
            self._job["abandoned"] = True
            self._fallback.stop()
            return False
        entries = self.cache.folder(plan.folder)
        commands = self.cache.commands() if plan.commands else set()
        if entries is not None and commands is not None:
            self._complete(line, plan, entries, commands)
            return True
        job = {"line": line, "plan": plan, "abandoned": False,
               "folders": [] if entries is not None else [plan.folder],
               "path": commands is None, "started": time.monotonic()}
        self._job = job
        self._start(self._lookup_worker, job)
        self._fallback.start(int(self.FALLBACK_S * 1000))
        return True

    def _lookup_worker(self, job) -> None:
        script = listing_script(job["folders"], self.tracker.path, job["path"])
        try:
            text = run_remote(self.handler, script, self.LOOKUP_S)
        except Exception:
            text = None
        self._gate.emit(job, None if text is None else parse_sections(text))

    def _on_done(self, job, result) -> None:
        if self._closed:
            return
        if job == "probe":
            self._on_probe(result[0])
            return
        if result is not None:
            for index, folder in enumerate(job["folders"]):
                self.cache.put_folder(folder, parse_ls(result.get(str(index), ())))
            if job["path"]:
                self.cache.put_commands(
                    name for name, kind in parse_ls(result.get("P", ()))
                    if kind in ("exec", "link"))
        if job is not self._job:
            return
        self._job = None
        self._fallback.stop()
        self.last_lookup_s = time.monotonic() - job["started"]
        if job["abandoned"]:
            return
        if self.tracker.typed_line() != job["line"]:
            return                   # typed on meanwhile: the Tab is moot
        if result is None:
            self._own_send(b"\t")    # no answer: the shell's own Tab
            return
        plan = job["plan"]
        entries = self.cache.folder(plan.folder) or []
        commands = self.cache.commands() or set()
        self._complete(job["line"], plan, entries, commands)

    def _on_fallback(self) -> None:
        job = self._job
        if job is None or job["abandoned"] or self._closed:
            return
        job["abandoned"] = True
        if self.tracker.typed_line() == job["line"]:
            self._own_send(b"\t")

    def _complete(self, line, plan, entries, commands) -> None:
        options = build_options(plan, entries, commands)
        if not options:
            self._own_send(b"\t")    # nothing here: the shell's own Tab
        elif len(options) == 1:
            self._insert(line, options[0])
        else:
            self._show_popup(line, plan, options)

    def _insert(self, line: str, option) -> None:
        """Type what makes *line*'s last word read *option*."""
        start = option.start if option.start is not None else len(line)
        tail = "" if option.kind in ("dir", "link") else " "
        wanted = line[:start] + str(option) + tail
        self._own_send(keystrokes(line, wanted).encode("utf-8"))
        self.term.setFocus()

    def _show_popup(self, line, plan, options) -> None:
        popup = self._popup
        if popup is None:
            popup = self._popup = CompletionPopup(self, self.term)
        popup.open(line, plan, options, plan.folder)

    def _popup_done(self, popup) -> None:
        if not self._closed:
            try:
                self.term.setFocus()
            except RuntimeError:
                pass

    @property
    def popup(self):
        return self._popup

    # ---- the end
    def close(self) -> None:
        """The shell is gone (the tab closes, or a reconnect opened a new one):
        nothing more is sent, and what was held back is shown."""
        if self._closed:
            return
        self._closed = True
        self._gate.close()
        self._timer.stop()
        self._fallback.stop()
        if self._popup is not None:
            try:
                self._popup.hide()
                self._popup.deleteLater()
            except RuntimeError:
                pass
            self._popup = None
        try:
            self.term.removeEventFilter(self)
            if self.term.feed_filter == self.tracker.filter:
                self.term.feed_filter = None
        except RuntimeError:
            pass

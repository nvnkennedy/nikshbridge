"""What the Logs page can show on a target, and the command that shows it.

No Qt here. :class:`LogTarget` asks a connection for its system and its log tools,
in one exec, and keeps the answer; :func:`offers` says which of :data:`SOURCES` exist there and
why the others do not; :func:`build_command` is the exec string a log command
is sent as.
"""

from __future__ import annotations

import logging
import re
import shlex
import threading
from typing import Dict, NamedTuple, Optional, Tuple

# A log runs over a NON-login exec channel with a bare PATH, so a QNX target's
# tools (slog2info) are not found there: the usual folders are added to it.
_DIRS = ("/ifs/bin", "/ifs/usr/bin", "/ifs/usr/sbin", "/ifs/sbin", "/proc/boot",
         "/system/bin", "/system/xbin", "/usr/bin", "/usr/sbin", "/bin", "/sbin")


def _login_file(path: str) -> str:
    """Read the profile *path* (quoted for the shell) into this shell.

    ``.`` is a special builtin: in a POSIX sh (dash, bash as sh) a file it
    cannot read ENDS a shell that is not interactive, and so does a syntax
    error or an ``exit`` in the file. A login without a home folder (a head
    unit's root) has no ~/.profile, so the log command never ran. The file is
    looked for first, then read in a subshell, and only one that gets to its
    end there (it says so by its exit code: a $(...) would wait for a job the
    file leaves in the background) is read here."""
    quiet = "</dev/null >/dev/null 2>&1"
    return (f'if [ -r {path} ] && {{ (. {path}; exit 42) {quiet}; [ $? = 42 ]; }}; '
            f'then . {path} {quiet}; fi; ')


def _environment(login: bool) -> str:
    """The login's environment, the PATH with the folders above, and no pagers
    (journalctl on a terminal would wait in `less`). *login*: for a login
    shell, which has read the profiles itself; its terminal may take lines of
    at most 255 characters (QNX), so there each step is a line."""
    path = f'export PATH="$PATH:{":".join(_DIRS)}"'
    pagers = "export SYSTEMD_PAGER=cat PAGER=cat GIT_PAGER=cat"
    if login:
        return f"{path}\n{pagers}\n"
    return (_login_file("/etc/profile") + _login_file('"$HOME/.profile"')
            + f"{path}; {pagers}; ")


# the first line a log command prints: the process it runs in (Stop ends it)
_PID_LINE = "#shellcentral-logs"


class Source(NamedTuple):
    command: str
    system: str             # the only system that has it ("" = any may)


_MESSAGES, _SYSLOG = "/var/log/messages", "/var/log/syslog"
_LINUX, _QNX = "Linux", "QNX"
SOURCES = (                     # those that follow first: the first one is the start
    Source("journalctl -f", _LINUX), Source("slog2info -w", _QNX), Source("dmesg -w", _LINUX),
    Source("logread -f", _LINUX), Source("sloginfo -w", _QNX),
    Source(f"tail -F {_MESSAGES}", ""), Source(f"tail -F {_SYSLOG}", ""),
    Source("journalctl", _LINUX), Source("slog2info", _QNX), Source("dmesg", _LINUX),
    Source("logread", _LINUX), Source("sloginfo", _QNX))
PRESETS = tuple(source.command for source in SOURCES)
_TOOLS = tuple(dict.fromkeys(command.split()[0] for command in PRESETS))
# what stands in for a source that is not there: the first of these that is
_ONCE = ("slog2info", "sloginfo", "journalctl", "logread", "dmesg")
_FOLLOW = ("slog2info -w", "sloginfo -w", "journalctl -f", "logread -f", "dmesg -w",
           f"tail -F {_MESSAGES}", f"tail -F {_SYSLOG}")

_BEGIN, _END = "shellcentral-target-begin", "shellcentral-target-end"


def probe_command(login: bool = False) -> str:
    """The script that prints the system, whether uname started, where each
    tool is, which log files there are, and whether dmesg can follow. Only
    what the shell has built in, uname and dmesg's own help. *login*: for a
    login shell's terminal (see :func:`_environment`)."""
    return _environment(login) + "\n".join((
        f"echo {_BEGIN}",
        "u=$(uname -s 2>/dev/null)",
        'echo "uname $?"; echo "os $u"',
        "if [ -d /proc/boot ]; then echo procboot; fi",
        f'for t in {" ".join(_TOOLS)}; do',
        "p=$(command -v $t 2>/dev/null)",
        # no path: a builtin or an alias, or no `command` in this shell
        'case "$p" in /*) ;; *) q=$p; p=',
        f'for d in {" ".join(_DIRS)}; do',
        "if [ -x $d/$t ]; then p=$d/$t; break; fi; done",
        'if [ -z "$p" ] && [ -n "$q" ]; then p=$t; fi ;; esac',
        'if [ -n "$p" ]; then echo "tool $t $p"; fi; done',
        f'for f in {_MESSAGES} {_SYSLOG}; do if [ -e $f ]; then echo "file $f"; fi',
        'if [ -r $f ]; then echo "read $f"; fi; done',
        # (busybox has a dmesg without -w)
        'case "$(dmesg --help </dev/null 2>&1)" in *-w*) echo "follow dmesg" ;; esac',
        f"echo {_END}"))


class Found(NamedTuple):
    """What a target has."""
    system: str                     # "QNX", "Linux", … ("" = it did not say)
    tools: Dict[str, str]           # name -> its path
    files: Tuple[str, ...]
    readable: Tuple[str, ...]
    dmesg_follows: bool
    starts: bool = True             # an exec session there can start programs


def parse(output: str) -> Optional[Found]:
    """What the probe printed; None when it is not its whole answer."""
    lines = [line.strip() for line in output.replace("\r", "").split("\n")]
    if _BEGIN not in lines or _END not in lines:
        return None
    system, boot, tools = "", False, {}
    files, readable, follows, starts = [], [], False, True
    for line in lines[lines.index(_BEGIN) + 1:lines.index(_END)]:
        kind, _, rest = line.partition(" ")
        if kind == "os":
            system = rest
        elif kind == "uname":
            starts = rest not in ("126", "127")      # (cannot execute / not found)
        elif kind == "procboot":
            boot = True
        elif kind == "tool":
            name, _, path = rest.partition(" ")
            tools[name] = path
        elif kind == "file":
            files.append(rest)
        elif kind == "read":
            readable.append(rest)
        elif line == "follow dmesg":
            follows = True
    if not system and boot:          # (a QNX whose exec sessions start no uname)
        system = _QNX
    return Found(system, tools, tuple(files), tuple(readable), follows, starts)


def offers(found: Optional[Found]) -> Dict[str, str]:
    """Each source's command -> "" when the target has it, else why not.
    Nothing is known (None): every one is offered."""
    return {source.command: _missing(source, found) if found is not None else ""
            for source in SOURCES}


def _missing(source: Source, found: Found) -> str:
    words = source.command.split()
    tool = words[0]
    if tool not in found.tools:
        if found.system in (_QNX, _LINUX) and source.system not in ("", found.system):
            return f"not on a {found.system} target"
        return f"{tool} not found on this target"
    if tool == "tail":
        file = words[-1]
        if file not in found.files:
            return f"{file} not found on this target"
        if file not in found.readable:
            return f"this login may not read {file}"
    if source.command == "dmesg -w" and not found.dmesg_follows:
        return "this target's dmesg cannot follow"
    return ""


# what makes each tool go on with what comes after it has printed what is there
_FOLLOWS = {"journalctl": "f", "logread": "f", "tail": "fF", "slog2info": "wW",
            "sloginfo": "w", "dmesg": "wW"}


def _tool(command: str):
    """``(the log tool's name, its options)`` of a command; "" for none we know."""
    words = re.split(r"[|;&]", command, maxsplit=1)[0].split()
    tool = words[0].strip("'\"").rsplit("/", 1)[-1] if words else ""
    return (tool if tool in _FOLLOWS else ""), words


def known(command: str) -> bool:
    """Is *command* one of the log tools (and not a command of the user's own)?"""
    return bool(_tool(command)[0])


def prints_once(command: str) -> bool:
    """Does the log *command* print what is there and end? (A command of the
    user's that is none of the known tools: False, nobody knows.)"""
    tool, words = _tool(command)
    letters = _FOLLOWS.get(tool)
    if letters is None:
        return False
    return not any(word.startswith(("--follow", "--retry")) or
                   (re.match(r"-[A-Za-z]", word) and set(letters) & set(word))
                   for word in words[1:])


def stand_in(command: str, found: Optional[Found]) -> str:
    """The source to show when the source *command* is not on the target: the
    first of its kind (one that follows, for one that follows) that is, then
    of the other kind; *command* itself when it is there or nothing is."""
    missing = offers(found)
    if not missing.get(command):
        return command
    kinds = (_FOLLOW, _ONCE) if command in _FOLLOW else (_ONCE, _FOLLOW)
    return next((other for kind in kinds for other in kind if not missing[other]), command)


_FIRST_WORD = re.compile(r"\s*([\w.+-]+)(?=\s|$)")


def resolve(command: str, found: Optional[Found]) -> str:
    """*command* with its first word as the path found for it (a log tool's;
    any other command stays as typed)."""
    command = command.replace("\r", "").strip()
    word = _FIRST_WORD.match(command)
    path = found.tools.get(word.group(1), "") if word and found is not None else ""
    return shlex.quote(path) + command[word.end(1):] if path.startswith("/") else command


def build_command(command: str, login: bool = False, tag: str = "") -> str:
    """The exec string *command* is sent as: the login's environment, a line
    that names the process (:func:`pid_of`), and the command, last: its exit
    code is the shell's. *login*: what a login shell evaluates instead, in a
    subshell. That one is the process to name there (its child's parent: $$ is
    the login shell, whose other jobs have process groups of their own).
    *tag* makes the line this start's own: a log that holds such a line does
    not name the process Stop kills."""
    name = (f'sh -c "echo \\{_PID_LINE}{tag} \\$PPID"\n' if login else
            f'echo "{_PID_LINE}{tag} $$"; ')
    return f"{_environment(login)}{name}{command}"


def pid_of(line: str, tag: str = "") -> Optional[int]:
    """The process a log command runs in, when *line* ends with what names it
    (a start-up file may have printed something before it)."""
    match = re.search(rf"{_PID_LINE}{re.escape(tag)} ([0-9]{{1,10}})\Z", line)
    return int(match.group(1)) if match else None


def before_pid(line: str) -> str:
    """What else the line that names the process holds."""
    return line[:line.rindex(_PID_LINE)]


def in_sh(text: str) -> str:
    """*text* for an sh, as a line that fish takes as a POSIX shell does. (A
    backslash goes between double quotes: fish reads \\' in single ones as a
    quote.)"""
    inner = text.replace("'", "\0").replace("\\", "'\"\\\\\"'").replace("\0", "'\"'\"'")
    return f"exec sh -c '{inner}'"


class LogTarget:
    """What one connection's target has, asked on a worker thread, and how a
    log command starts there: by exec, (*sh*) by exec in an sh, for a login
    whose shell is not a POSIX one (fish), or (*login*) in a login shell of its
    own, on a QNX head unit whose exec sessions cannot start programs."""

    _TIMEOUT = 10.0
    _TRIES = 3                  # a target that never answers holds no more Starts up

    def __init__(self, handler):
        self._handler = handler
        self._lock = threading.Lock()
        self._asks = 0
        self._failed = False            # a look got no answer (a slow link, a busy unit)
        self._refused = False           # the last look: the shell could not start it (126)
        self._found: Optional[Found] = None
        self.settled = False            # what is known stays: no more looks
        self.login = self.sh = False
        self._cancel = threading.Event()

    @property
    def found(self) -> Optional[Found]:
        """What is known so far (None: not asked, or no answer). Never waits."""
        return self._found

    def ask(self) -> Optional[Found]:
        """What the target has: the first call asks, one that comes meanwhile
        waits for its answer. None when it gave none. A look that failed is
        taken again by the next call. Not on the GUI thread."""
        asks = self._asks
        with self._lock:
            if asks == self._asks and not self.settled and not self._cancel.is_set():
                self._failed = False
                try:
                    self._found = self._ask()
                except Exception:            # (it is not needed to show a log)
                    self._found = None
                found = self._found
                self._asks += 1
                self.settled = (not self._failed or self._asks >= self._TRIES
                                or (found is not None and found.starts))
            return self._found

    def _ask(self) -> Optional[Found]:
        handler, found = self._handler, None
        if not self.login and getattr(handler, "command_way", None) != "login":
            found = self._look(handler.run, probe_command())
            if found is None and not self._failed and not self._cancel.is_set():
                found = self._look(handler.run, in_sh(probe_command()))
                self.sh = found is not None
        run_login = getattr(handler, "run_login", None)
        if found is None and self._refused and run_login is not None:
            self.login = True            # whatever the look there says: exec is no way
        if (found is None or not found.starts) and run_login is not None \
                and not self._cancel.is_set():
            again = self._look(run_login, probe_command(login=True))
            if again is not None and (found is None or again.starts):
                found, self.login = again, True
        note = ("no answer on the log tools" if found is None else
                f"{found.system or 'unknown system'}; "
                + (", ".join([*found.tools.values(), *found.readable]) or "no log tools")
                + ("; programs start in a login shell only" if self.login else ""))
        emit = getattr(handler, "_emit", None)
        if emit is not None:
            emit(logging.INFO, f"Logs page: {note}")
        return found

    def _look(self, run, script: str) -> Optional[Found]:
        try:
            result = run(script, timeout=self._TIMEOUT, cancel=self._cancel)
            result = getattr(result, "value", result)      # (a safe handler's)
        except Exception as exc:
            # (cut off, it may be whole: a profile's job can hold the output open)
            result, self._failed = getattr(exc, "result", None), True
        self._refused = getattr(result, "exit_code", None) == 126
        found = parse(getattr(result, "stdout", "") or "")
        if found is not None:
            self._failed = False
        elif result is None:
            self._failed = True
        return found

    def command(self, command: str, tag: str = "") -> str:
        """What the log *command* is sent as to this target."""
        text = build_command(command, self.login, tag)
        return in_sh(text) if self.sh and not self.login else text

    def forget(self) -> None:
        """The connection is gone or the page closes: stop asking."""
        self._cancel.set()

"""A device command as a person types it.

People write "adb root" or just "root", "adb devices" or "devices", "adb shell
cmd wifi status" or "cmd wifi status".  :func:`read` takes any of these and
says what runs: a command in the device's shell, or a command of adb itself
on this PC (``adb -s SERIAL root``).  Never "adb" or "shell" twice, never
``adb shell devices``; a serial the person typed (``adb -s OTHER …``) wins.
What is kept (a quick command) stays as typed: only the run reads it.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

# adb's own commands that are no command of the device's shell: typed alone
# where a shell command is expected, they run as adb commands on this PC
PC_ONLY = frozenset((
    "devices", "root", "unroot", "remount", "disable-verity", "enable-verity", "sideload",
    "tcpip", "usb", "connect", "disconnect", "get-state", "get-serialno", "wait-for-device",
    "kill-server", "start-server", "push", "pull", "uninstall", "install-multiple",
))

_ADB_PREFIX = re.compile(r"^\s*adb(?:\.exe)?(?:\s|$)", re.I)
# "adb [-s SERIAL] shell REST": REST as typed
_SHELL_REST = re.compile(r"^\s*adb(?:\.exe)?(?:\s+-s\s+\S+)*\s+shell(?:\s+(.*))?$",
                         re.I | re.S)


@dataclass(frozen=True)
class Typed:
    """What a typed line runs.  *kind*: ``"shell"`` (*command* in the device's
    shell) or ``"adb"`` (*args* to adb on this PC); *serial*: the device;
    *note*: why it runs that way, or ""; *typed*: the line as typed."""

    kind: str
    serial: str
    command: str = ""
    args: tuple = field(default_factory=tuple)
    note: str = ""
    typed: str = ""

    def runs(self) -> str:
        """The exact line that runs: ``adb -s SERIAL shell …`` or ``adb -s SERIAL …``."""
        head = f"adb -s {self.serial or 'SERIAL'}"
        if self.kind == "shell":
            return f"{head} shell {self.command}".rstrip()
        return f"{head} {' '.join(shlex.quote(a) for a in self.args)}".rstrip()

    @property
    def verb(self) -> str:
        return self.args[0] if self.kind == "adb" and self.args else ""


def _shell_part(line: str, rest) -> str:
    """The command after "adb [-s S] shell", as typed: its own quotes stay
    ("setprop p 'a b'", a URL in quotes); a command wrapped whole in one
    pair of quotes, as documents write it (adb shell "cmd wifi status"), is
    unwrapped, as a shell on this PC would hand it to adb."""
    found = _SHELL_REST.match(line)
    if found is None:  # (a serial in quotes: the words, as adb joins them)
        return " ".join(rest[1:])
    command = (found.group(1) or "").strip()
    if len(command) >= 2 and command[0] == command[-1] and command[0] in "\"'":
        words = _words(command)
        if words is not None and len(words) == 1:  # (one quoted word: the whole command)
            command = words[0].strip()
    return command


def names_adb(text: str) -> bool:
    """Whether *text* starts with "adb" (a command for adb, not for the device)."""
    return bool(_ADB_PREFIX.match(str(text or "")))


def _words(text: str):
    """*text* split as a shell on this PC splits it; None when it can't be (a quote left open)."""
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return None


def read(text: str, serial: str = "") -> Typed:
    """What *text*, typed where a device command is expected, runs on the
    device *serial*."""
    typed = str(text or "")
    line = typed.strip()
    if _ADB_PREFIX.match(line):
        words = _words(line)
        if words is None:  # (a quote left open: adb would refuse it too)
            return Typed("shell", serial, line, note="a quote is not closed", typed=typed)
        rest, target = words[1:], serial
        while len(rest) >= 2 and rest[0] == "-s":
            target, rest = rest[1], rest[2:]
        elsewhere = f"runs on {target}, the device the command names" if target != serial else ""
        if not rest:
            return Typed("adb", target, args=(), note="say what adb is to do after adb",
                         typed=typed)
        if rest[0] == "shell":
            command = _shell_part(line, rest)
            note = elsewhere if command else ("adb shell alone opens a shell: say the "
                                              "command to run in it")
            return Typed("shell", target, command, note=note, typed=typed)
        return Typed("adb", target, args=tuple(rest), note=elsewhere, typed=typed)
    first = line.split(maxsplit=1)[0] if line else ""
    # ("install" is also the device's own file copier: with an .apk it is adb's)
    if first in PC_ONLY or (first == "install" and ".apk" in line.lower()):
        words = _words(line) or line.split()
        return Typed("adb", serial, args=tuple(words), typed=typed,
                     note=f"'{first}' is a command of adb on this PC: it runs as "
                          f"adb -s {serial or 'SERIAL'} {first}")
    return Typed("shell", serial, line, typed=typed)

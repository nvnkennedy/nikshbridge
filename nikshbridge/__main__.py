"""``nikshbridge``: the window, and the commands of its parts.

    nikshbridge                 open the window
    nikshbridge ssh ...         SSH, files, serial (nikshbridge ssh --help)
    nikshbridge adb ...         phones and head units (nikshbridge adb --help)
"""

import os
import sys

from . import __version__


def _commands(parser) -> set:
    import argparse
    return {name for action in parser._actions if isinstance(action, argparse._SubParsersAction) for name in action.choices}


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    sys._nikshbridge_program = True            # (a built program: its workers are started with the same file)
    if args[:1] == ["--nikshbridge-worker"]:
        from .worker.host import main as work
        work()
        return 0
    if args[:1] in (["-V"], ["--version"]):
        print(f"nikshbridge {__version__}")
        return 0
    if args[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if args[:1] == ["ssh"]:
        from .ssh.cli import main as command
        return command(args[1:]) or 0
    if args[:1] == ["adb"]:
        from .adb.cli import main as command
        return command(args[1:]) or 0
    word = args[0] if args else ""
    if word and not word.startswith("-") and not os.path.exists(word):
        from difflib import get_close_matches

        from .adb.cli import build_parser as adb
        from .ssh.cli import build_parser as ssh
        parts = [name for name, parser in (("adb", adb), ("ssh", ssh)) if word in _commands(parser())]
        near = [f"nikshbridge {part} {word}" for part in parts] or [f"nikshbridge {n}" for n in get_close_matches(word, ("adb", "ssh"))]
        print(f"nikshbridge: there is no command {word!r}" + (f". Did you mean: {' or '.join(near)}?" if near else ""), file=sys.stderr)
        print("nikshbridge --help says what there is.", file=sys.stderr)
        return 2
    from .gui.app import main as window
    return window(args) or 0


if __name__ == "__main__":
    sys.exit(main())

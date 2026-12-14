"""``nikshbridge``: the window, and the commands of its parts.

    nikshbridge                 open the window
    nikshbridge ssh ...         SSH, files, serial (nikshbridge ssh --help)
    nikshbridge adb ...         phones and head units (nikshbridge adb --help)
"""

import sys

from . import __version__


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
    from .gui.app import main as window
    return window(args) or 0


if __name__ == "__main__":
    sys.exit(main())

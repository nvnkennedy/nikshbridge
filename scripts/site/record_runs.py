"""Record what NikShBridge really prints, for the sketches of the website.

    python scripts/site/record_runs.py [--pip-log FILE]

Run it with the Python that has the released NikShBridge installed (a fresh
virtual environment with ``pip install "nikshbridge[all]"`` is best). It writes

* docs/runs.js      a few runs that need no device, host or serial port
                    (version, help, doctor, check-update ...), and
* docs/cli-help.js  the ``--help`` of every command the two references name.

Only these commands run; none of them connects to anything or changes anything.
They run in an empty folder, with an empty state folder (``NIKSHBRIDGE_HOME``) and
without fetching adb or scrcpy (``NIKSHBRIDGE_AUTO_FETCH=0``).

In the output the user's own folder becomes ``C:\\Users\\you`` (``/home/you``
elsewhere) and the folder of the Python environment ``C:\\Users\\you\\venv``. The
script stops when the user's name is still in what it would write.

``--pip-log FILE`` names a file that holds what ``pip install "nikshbridge[all]"``
printed; its "Successfully installed" line is kept for the first session the
install page replays. Without it that line is left out.
"""
import argparse
import getpass
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "docs")
WINDOWS = os.name == "nt"
YOU = "C:\\Users\\you" if WINDOWS else "/home/you"

# what is recorded as a real run: the key the pages use, and the arguments
REAL = (("version", ["--version"]),
        ("help", ["--help"]),
        ("nocommand", ["devices"]),
        ("adb version", ["adb", "version"]),
        ("adb doctor", ["adb", "doctor"]),
        ("adb targets", ["adb", "targets", "list"]),
        ("ssh version", ["ssh", "version"]),
        ("ssh check-update", ["ssh", "check-update"]),
        ("ssh sessions", ["ssh", "sessions"]),
        ("ssh run", ["ssh", "run", "uname", "-a"]))


def program():
    """The installed ``nikshbridge`` command of this Python, else ``python -m nikshbridge``."""
    folder = os.path.dirname(sys.executable)
    for name in ("nikshbridge.exe", "nikshbridge"):
        for where in (folder, os.path.join(folder, "Scripts"), os.path.join(folder, "bin")):
            if os.path.isfile(os.path.join(where, name)):
                return [os.path.join(where, name)]
    return [sys.executable, "-m", "nikshbridge"]


def commands():
    """Every command the references name: [("adb", "devices"), ...]."""
    found = []
    for kind, name in (("adb", "COMMANDS_ADB.md"), ("ssh", "COMMANDS_SSH.md")):
        with io.open(os.path.join(DOCS, name), encoding="utf-8") as fh:
            found += [(kind, word) for word in re.findall(r"(?m)^### `nikshbridge %s ([a-z-]+)`" % kind, fh.read())]
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--pip-log", help='what pip install "nikshbridge[all]" printed')
    args = parser.parse_args()

    base = tempfile.mkdtemp(prefix="nikshbridge-record-")
    home = os.path.join(base, "Users", "you") if WINDOWS else os.path.join(base, "home", "you")
    work = os.path.join(base, "work")
    os.makedirs(home)
    os.makedirs(work)
    env = dict(os.environ, NIKSHBRIDGE_HOME=os.path.join(home, ".nikshbridge"), NIKSHBRIDGE_AUTO_FETCH="0",
               PYTHONUTF8="1", COLUMNS="80")
    start = program()

    own = os.path.expanduser("~")
    swaps = [(os.path.join(base, "Users") if WINDOWS else os.path.join(base, "home"), os.path.dirname(YOU))]
    if os.path.normcase(sys.prefix).startswith((os.path.normcase(own), os.path.normcase(tempfile.gettempdir()))):
        swaps.append((sys.prefix, os.path.join(YOU, "venv")))
    swaps.append((own, YOU))

    def clean(text):
        text = text.replace("\r\n", "\n")
        for old, new in swaps:
            for form in {old, old.replace("\\", "/"), os.path.realpath(old)}:
                text = re.sub(re.escape(form), lambda _: new, text, flags=re.I if WINDOWS else 0)
        return text.rstrip("\n")

    def run(arguments):
        done = subprocess.run(start + arguments, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=120)
        return clean(done.stdout.decode("utf-8", "replace")), clean(done.stderr.decode("utf-8", "replace")), done.returncode

    try:
        real = {}
        for key, arguments in REAL:
            out, err, code = run(arguments)
            real[key] = {"cmd": "nikshbridge " + " ".join(arguments), "out": out, "err": err, "code": code}
            print("%-18s exit %d" % (key, code))
        version = real["version"]["out"].split()[-1]
        runs = {"version": version, "real": real}
        if args.pip_log:
            with io.open(args.pip_log, encoding="utf-8", errors="replace") as fh:
                lines = [line.strip() for line in fh if line.startswith("Successfully installed")]
            if not lines or ("nikshbridge-" + version) not in lines[-1]:
                raise SystemExit("%s: no line that says nikshbridge-%s was installed" % (args.pip_log, version))
            runs["pip"] = lines[-1]

        helps = {}
        for kind, word in commands():
            out, err, code = run([kind, word, "--help"])
            if code or not out.startswith("usage: nikshbridge %s %s" % (kind, word)):
                raise SystemExit("nikshbridge %s %s --help: exit %d\n%s%s" % (kind, word, code, out, err))
            helps["%s %s" % (kind, word)] = out
        print("%d commands' --help" % len(helps))
    finally:
        shutil.rmtree(base, ignore_errors=True)

    written = (("runs.js", "nikbRuns", runs), ("cli-help.js", "nikbHelp", helps))
    name = getpass.getuser().lower()
    for file, variable, data in written:
        text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True)
        if len(name) > 2 and name != "you" and name in text.lower():
            raise SystemExit("%s would still hold the user's name: nothing written" % file)
        with io.open(os.path.join(DOCS, file), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("/* Recorded from NikShBridge %s by scripts/site/record_runs.py. Not written by hand. */\n" % version)
            fh.write("window.%s = %s;\n" % (variable, text))
        print("docs/" + file)


if __name__ == "__main__":
    main()

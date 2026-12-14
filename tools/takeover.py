"""Takes changes of ADB Central and Shell Central over into the same files here. Standard library and git only.

    python tools/takeover.py list   <tool> <clone>             where each file of the old tool goes
    python tools/takeover.py take   <tool> <clone>             copy files that are not here yet (at the noted commit)
    python tools/takeover.py update <tool> <clone> <commit>    merge everything from the noted commit up to <commit>

docs/upstream.json holds, for each tool, the commit that is contained here and the map: the first pattern that fits a file
says the folder it belongs to; null = NikShBridge has its own, a change there is reported for a person to look at; false = of no
interest here. A place that does not end with "/" is the file itself. "words" are replaced in every text taken over, the program's name
above all; a third entry in a line of the map names one more list of words for the files it fits.

"update" is a three-way merge of each file: the old tool's version then, its version now, and ours. Exit 0 = everything that has
a place went in, 10 = something does not fit (the report says what; those files are left as they were), 1 = it could not run.
The report goes to the screen and to the file named in --report.
"""
import argparse
import fnmatch
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "docs" / "upstream.json"
TEXT = (".py", ".md", ".ps1", ".txt", ".toml", ".yml", ".json", ".sh", ".html", ".css", ".cs")


def git(clone, *args, check=True):
    done = subprocess.run(["git", "-C", str(clone), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and done.returncode:
        raise RuntimeError(done.stderr.decode("utf-8", "replace").strip())
    return done.stdout


def target(tool, name):
    """The path here of the old tool's file *name*, None = our own, False = of no interest."""
    place = _entry(tool, name)[1]
    return place + name.rsplit("/", 1)[-1] if place and place.endswith("/") else place


def _entry(tool, name):
    return next((entry for entry in tool["map"] if fnmatch.fnmatchcase(name, entry[0])), [name, None])


def content(tool, clone, commit, name):
    """The file at that commit as it is taken over, or None where it does not exist."""
    if not git(clone, "ls-tree", commit, "--", name):
        return None
    data = git(clone, "show", f"{commit}:{name}")
    if name.endswith(TEXT):
        text = data.decode("utf-8").replace("\r\n", "\n")
        more = _entry(tool, name)[2:]
        for old, new in [*(tool[more[0]] if more else []), *tool["words"]]:
            text = text.replace(old, new)
        data = text.encode("utf-8")
    return data


def files(clone, commit):
    return git(clone, "ls-tree", "-r", "-z", "--name-only", commit).decode("utf-8").split("\0")[:-1]


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def take(tool, clone):
    count = 0
    for name in files(clone, tool["commit"]):
        place = target(tool, name)
        if place and not (ROOT / place).exists():
            put(ROOT / place, content(tool, clone, tool["commit"], name))
            print(f"{name} -> {place}")
            count += 1
    print(f"{count} files taken")


def merge(ours, base, theirs):
    """(merged bytes, number of conflicts)"""
    with tempfile.TemporaryDirectory(prefix="takeover-") as folder:
        paths = []
        for label, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            path = os.path.join(folder, label)
            with open(path, "wb") as fh:
                fh.write(data)
            paths.append(path)
        done = subprocess.run(["git", "merge-file", "-p", *paths], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode < 0 or done.returncode > 127:
        raise RuntimeError(done.stderr.decode("utf-8", "replace").strip() or "git merge-file failed")
    return done.stdout, done.returncode


def update(tool, clone, commit):
    """(what went in, what does not fit, changes in files of which we have our own): lines"""
    old = tool["commit"]
    changed = git(clone, "diff", "--name-status", "--no-renames", "-z", old, commit).decode("utf-8").split("\0")[:-1]
    done, open_, own = [], [], []
    for state, name in zip(changed[::2], changed[1::2]):
        place = target(tool, name)
        if place is False:
            continue
        if place is None:
            counts = git(clone, "diff", "--numstat", "--no-renames", old, commit, "--", name).decode().split("\t")[:2]
            own.append(f"{name} (+{counts[0]} -{counts[1]})")
            continue
        path = ROOT / place
        base, theirs = content(tool, clone, old, name), content(tool, clone, commit, name)
        ours = path.read_bytes().replace(b"\r\n", b"\n") if path.exists() else None
        if theirs is None:
            if ours is None:
                done.append(f"gone there and here: {name}")
            elif ours == base:
                path.unlink()
                done.append(f"removed: {place}")
            else:
                open_.append(f"removed there, changed here: {place}")
        elif base is None or ours == base:
            if base is None and ours not in (None, theirs):
                open_.append(f"new there, another file of that name here: {place}")
                continue
            put(path, theirs)
            done.append(f"{'new' if base is None else 'taken'}: {place}")
        elif ours is None:
            open_.append(f"changed there, missing here: {place}")
        elif not name.endswith(TEXT):
            open_.append(f"changed on both sides, not a text: {place}")
        else:
            merged, conflicts = merge(ours, base, theirs)
            if conflicts:
                open_.append(f"does not fit in {conflicts} places: {place}")
            else:
                put(path, merged)
                done.append(f"merged: {place}")
    return done, open_, own


def main(args):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=["list", "take", "update"])
    parser.add_argument("tool")
    parser.add_argument("clone")
    parser.add_argument("commit", nargs="?")
    parser.add_argument("--report")
    options = parser.parse_args(args)
    state = json.loads(STATE.read_text(encoding="utf-8"))
    tool = state[options.tool]
    if options.what == "list":
        for name in files(options.clone, tool["commit"]):
            print(f"{name} -> {({None: 'own', False: '-'}).get(target(tool, name), target(tool, name))}")
        return 0
    if options.what == "take":
        take(tool, options.clone)
        return 0
    commit = git(options.clone, "rev-parse", "--verify", options.commit + "^{commit}").decode().strip()
    done, open_, own = update(tool, options.clone, commit)
    lines = [f"{options.tool} {tool['commit'][:7]} -> {commit[:7]}: {len(done)} files went in, {len(open_)} do not fit, {len(own)} to look at"]
    lines += ["", "Does not fit, left as it was:", *("- " + line for line in open_)] if open_ else []
    lines += ["", "Went in:", *("- " + line for line in done)] if done else []
    lines += ["", "NikShBridge has its own of these, does the change belong here too?", *("- " + line for line in own)] if own else []
    text = "\n".join(lines) + "\n"
    print(text, end="")
    if options.report:
        Path(options.report).write_text(text, encoding="utf-8", newline="\n")
    tool["commit"] = commit
    STATE.write_text(dump(state), encoding="utf-8", newline="\n")
    return 10 if open_ else 0


def dump(state):
    """JSON with one line for each entry of the map."""
    text = json.dumps(state, indent=2, ensure_ascii=False)
    import re
    return re.sub(r"\[\s+(\"(?:[^\"\\\n]|\\.)*\"),\s+(\"(?:[^\"\\\n]|\\.)*\"|null|false)(?:,\s+(\"\w+\"))?\s+\]",
                  lambda m: f"[{m[1]}, {m[2]}{', ' + m[3] if m[3] else ''}]", text) + "\n"


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, OSError, KeyError) as error:
        sys.exit(f"takeover: {error!r}")

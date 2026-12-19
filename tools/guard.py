"""Refuses what must never be in the repository or its packages: foreign names and addresses. Standard library only.

    guard.py staged             what is about to be committed, and who commits     (commit hook)
    guard.py message <file>     a commit message                                   (commit hook)
    guard.py push               every commit that is not on the remote yet         (push hook, reads git's lines)
    guard.py range <a>..<b>     the commits of a range
    guard.py tree [<ref>]       all files of a commit (HEAD)
    guard.py package <file>...  a wheel, sdist or zip, with the archives in it
    guard.py install            put the hooks into this clone
    guard.py add <words>        a line for tools/guard_words.txt

The forbidden words are in tools/guard_words.txt as fingerprints, so the list itself names nobody. A word is found however it is
written: upper or lower case, joined_by_signs or InCapitals. .git/info/private_words.txt, if there, adds patterns of one's own.
Exit 1 and the findings, or 0.
"""
import hashlib
import io
import os
import re
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORDS = ROOT / "tools" / "guard_words.txt"
NAME, MAIL = "naveen daniel kennedy", "89059307+nvnkennedy@users.noreply.github.com"
TEXT = (".py", ".md", ".txt", ".html", ".css", ".js", ".json", ".toml", ".cfg", ".ini", ".yml", ".yaml", ".svg", ".spec", ".xml",
        ".sh", ".bat", ".ps1", ".in")
# an e-mail address of a real-looking domain; examples, git remotes and GitHub's private addresses are fine
EMAIL = re.compile(r"\b[\w.+-]+@(?!users\.noreply\.github\.com|(?:[\w-]+\.)*example\b|localhost|host\b|openssh\.com|github\.com)[\w-]+\.(?:com|net|org|de|in|io)\b", re.I)
FOLDER = re.compile(r"\b[a-z]:[\\/]+users[\\/]+(?!me\b|you\b|user\b|public\b|name\b|runneradmin\b|\w*test|[a-z]\b|bob\b|lab\b|dev\b|jane\b|john\b|ann\b|o'|m[^\x00-\x7f]|m\W)\w+", re.I)
THIRD = re.compile(r"_internal/(?!nikshbridge)|base_library\.zip|^OpenSSH-")
PIECES = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
found = []


def mark(text):
    return hashlib.sha256(("guard:" + text).encode()).hexdigest()[:20]


def pieces(text):
    return [p.lower() for p in PIECES.findall(text)]


MARKS = {line.strip() for line in WORDS.read_text().splitlines() if line.strip() and line[0] != "#"} if WORDS.exists() else set()


def _own():
    done = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--git-path", "info/private_words.txt"], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True)
    path = ROOT / done.stdout.strip()
    if done.returncode or not path.is_file():
        return []
    return [re.compile(x.strip(), re.I) for x in path.read_text(encoding="utf-8").splitlines() if x.strip() and x[0] != "#"]


OWN = _own()


def look(where, text):
    for number, line in enumerate(text.splitlines(), 1):
        if len(line) > 20000:
            continue
        words = pieces(line)
        hit = next((True for n in (1, 2, 3) for i in range(len(words) - n + 1) if mark(" ".join(words[i:i + n])) in MARKS), None)
        what = "a forbidden word" if hit else "an e-mail address" if EMAIL.search(line) and MAIL not in line else \
            "a folder of a person" if FOLDER.search(line) else "a private pattern" if any(r.search(line) for r in OWN) else None
        if what:
            found.append(f"{what} in {where}, line {number}")


def git(*args):
    return subprocess.run(["git", *args], stdout=subprocess.PIPE, check=True).stdout.decode("utf-8", "replace")


def added(diff, where):
    name = ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[6:]
            look(f"{where}: the file name {name}", name)
        elif line.startswith("+"):
            look(f"{where}: {name}", line[1:])


def who(name, mail, where):
    if mail != MAIL or name.lower() != NAME:
        found.append(f"another author, committer or address in {where}")


# the word "AI" (upper case, standing alone) in a commit message or a tag; the names of such tools are in the word list. Only there:
# code may well call a value "ai"
AI_WORD = re.compile(r"\b(?:AI|A\.I\.)\b")


def no_ai(text, where):
    if AI_WORD.search(text):
        found.append(f"an AI word in {where}")


def commit(sha):
    a, b, c, d, text = git("show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce%x00%B", sha).split("\0", 4)
    who(a, b, sha[:8])
    if (c, d) != ("GitHub", "noreply@github.com"):        # a merge made on GitHub's page
        who(c, d, sha[:8])
    look(f"the message of {sha[:8]}", text)
    no_ai(text, f"the message of {sha[:8]}")
    if re.search(r"^\s*(co-?authored|signed-?off|generated)-?\s?(by|with)", text, re.I | re.M):
        found.append(f"a contributor line in the message of {sha[:8]}")
    added(git("show", "--format=", "-U0", "--no-color", "--no-ext-diff", sha), sha[:8])


def package(name, data):
    if name.endswith((".whl", ".zip")):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            items = [(n, z.read(n)) for n in z.namelist() if not n.endswith("/")]
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            items = [(m.name, t.extractfile(m).read()) for m in t.getmembers() if m.isfile()]
    for n, b in items:
        if THIRD.search(n):
            continue
        inside = f"{os.path.basename(name)}: {n}"
        look(inside + " (name)", n)
        if n.endswith((".whl", ".zip")):
            package(n, b)
        elif n.endswith(TEXT) or "." not in os.path.basename(n) or "dist-info" in n or "egg-info" in n:
            look(inside, b.decode("utf-8", "replace"))


def install():
    folder = ROOT / git("-C", str(ROOT), "rev-parse", "--git-path", "hooks").strip()
    folder.mkdir(parents=True, exist_ok=True)
    python = Path(sys.executable).as_posix()
    for hook, mode in (("pre-commit", "staged"), ("commit-msg", "message"), ("pre-push", "push")):
        path = folder / hook
        path.write_text(f'#!/bin/sh\nexec "{python}" tools/guard.py {mode} "$@"\n', encoding="utf-8", newline="\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    print("hooks installed")


def main(args):
    if not args:
        sys.exit(__doc__)
    mode, rest = args[0], args[1:]
    if mode == "add":
        with WORDS.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(mark(" ".join(pieces(" ".join(rest)))) + "\n")
        return 0
    if mode == "install":
        install()
        return 0
    if mode == "staged":
        for kind in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            m = re.match(r"(.*) <(.*)> ", git("var", kind))
            who(m[1], m[2], "this commit")
        added(git("diff", "--cached", "-U0", "--no-color", "--no-ext-diff"), "staged")
    elif mode == "message":
        text = "".join(x for x in Path(rest[0]).read_text(encoding="utf-8", errors="replace").splitlines(True) if x[0] != "#")
        look("the commit message", text)
        no_ai(text, "the commit message")
        if re.search(r"^\s*(co-?authored|signed-?off|generated)-?\s?(by|with)", text, re.I | re.M):
            found.append("a contributor line in the commit message")
    elif mode == "push":
        for line in sys.stdin.read().splitlines():
            local, sha, _, _ = line.split()
            if set(sha) == {"0"}:
                continue
            if local.startswith("refs/tags/") and git("cat-file", "-t", sha).strip() == "tag":
                look(f"the tag {local}", git("cat-file", "tag", sha).partition("\n\n")[2])
                no_ai(git("cat-file", "tag", sha).partition("\n\n")[2], f"the tag {local}")
            for c in git("rev-list", sha, "--not", "--remotes").split():
                commit(c)
    elif mode == "range":
        for c in git("rev-list", rest[0]).split():
            commit(c)
    elif mode == "tree":
        ref = rest[0] if rest else "HEAD"
        for n in git("ls-tree", "-r", "-z", "--name-only", ref).split("\0"):
            if n and n.endswith(TEXT):
                look(n, git("show", f"{ref}:{n}"))
    elif mode == "package":
        for p in rest:
            package(p, Path(p).read_bytes())
    else:
        sys.exit(__doc__)
    if found:
        sys.stderr.write("Refused:\n" + "\n".join("  " + f for f in found[:60]) + (f"\n  ... {len(found)} in all" if len(found) > 60 else "") + "\n")
        return 1
    print(f"guard {mode}: clean")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))

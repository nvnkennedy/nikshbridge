"""The steps of .github/workflows/upstream.yml. It runs on GitHub only (it needs a token and pushes).

    take     newest releases of both tools -> merged into a branch upstream/..., which is pushed; what does not fit -> an issue
    finish   tests green -> the branch goes into main; red -> an issue
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import takeover

NAME, MAIL = "NAVEEN DANIEL KENNEDY", "89059307+nvnkennedy@users.noreply.github.com"
TITLE = "Take over upstream changes"


def run(*command, **kw):
    return subprocess.run(command, check=kw.pop("check", True), stdout=subprocess.PIPE, text=True, cwd=takeover.ROOT, **kw).stdout.strip()


def issue(text):
    """One open issue holds what a person has to do."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(text)
    number = run("gh", "issue", "list", "--state", "open", "--search", f"{TITLE} in:title", "--json", "number", "--jq", ".[0].number // empty")
    if number:
        run("gh", "issue", "comment", number, "--body-file", fh.name)
    else:
        run("gh", "issue", "create", "--title", TITLE, "--body-file", fh.name)


def output(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
        fh.write(f"{name}={value}\n")


def newest(repo):
    tag = run("gh", "api", f"repos/{repo}/releases/latest", "--jq", ".tag_name")
    if not re.fullmatch(r"v?\d+(\.\d+)*", tag):
        raise RuntimeError(f"{repo}: a release with the name {tag!r}")
    return tag


def asleep():
    """GitHub switches timed jobs off after 60 days without a commit: say so in time."""
    days = (time.time() - int(run("git", "log", "-1", "--format=%ct"))) / 86400
    if days > 50:
        issue(f"No commit for {days:.0f} days. After 60 GitHub switches this daily job off; any commit to main keeps it going.")


def take():
    asleep()
    run("git", "config", "user.name", NAME)
    run("git", "config", "user.email", MAIL)
    names, red = [], []
    for name, tool in json.loads(takeover.STATE.read_text(encoding="utf-8")).items():
        tag = newest(tool["repo"])
        if tag == tool["version"]:
            print(f"{name} {tag}: contained here")
            continue
        if run("git", "ls-remote", "--heads", "origin", f"upstream/*{name}-{tag}*"):
            print(f"{name} {tag}: was tried, its branch is a person's now")
            continue
        with tempfile.TemporaryDirectory() as clone:
            run("git", "clone", "-q", f"https://github.com/{tool['repo']}", clone)
            if subprocess.run(["git", "-C", clone, "merge-base", "--is-ancestor", tool["commit"], tag]).returncode:
                red.append(f"{name} {tag}: its history was replaced, the files have to be compared by hand")
                continue
            report = Path(clone) / "report.md"
            code = takeover.main(["update", name, clone, tag, "--report", str(report)])
            text = report.read_text(encoding="utf-8")
        state = json.loads(takeover.STATE.read_text(encoding="utf-8"))
        state[name]["version"] = tag
        takeover.STATE.write_text(takeover.dump(state), encoding="utf-8", newline="\n")
        title = f"Take over {name} {tag}"
        run("git", "add", "-A")
        run("git", "commit", "-q", "-m", title, "-m", text)
        names.append(f"{name}-{tag}")
        if code:
            red.append(text)
    if not names and not red:
        output("branch", "")
        return 0
    branch = "upstream/" + "_".join(names)
    if names:
        run("git", "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    if red:
        issue("\n\n".join(red) + (f"\n\nWhat went in is on the branch `{branch}`." if names else ""))
        output("branch", "")            # main stays as it is
        return 0
    output("branch", branch)
    output("commit", run("git", "rev-parse", "HEAD"))
    return 0


def finish():
    branch, commit = os.environ["BRANCH"], os.environ["COMMIT"]      # the commit that was tested, whatever the branch is now
    run("git", "fetch", "-q", "origin", branch)
    if os.environ["RESULT"] != "success":
        issue(f"`{branch}`: everything went in, but the tests are red. main stays as it is.\n\n{os.environ['RUN']}")
        return 0
    if subprocess.run(["git", "merge", "-q", "--ff-only", commit], cwd=takeover.ROOT).returncode:
        issue(f"`{branch}` is green, but main has moved on meanwhile. Merge it by hand, or delete the branch: then it is tried again.")
        return 0
    run("git", "push", "-q", "origin", "HEAD:main")
    text = run("git", "log", "-1", "--format=%B")
    if "NikShBridge has its own of these" in text:
        issue(text)
    return 0


if __name__ == "__main__":
    sys.exit({"take": take, "finish": finish}[sys.argv[1]]())

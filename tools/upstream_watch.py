"""Looks on GitHub for anything in ADB Central and Shell Central that NikShBridge does not have yet. Read only, standard library.

    python tools/upstream_watch.py            list what is open (exit 0 = nothing, 10 = something, 1 = GitHub could not be asked)
    python tools/upstream_watch.py --write    and add it to docs/UPSTREAM_TODO.md
    python tools/upstream_watch.py --done adbcentral <commit> <version>    everything up to this commit is taken over

docs/upstream.json holds the commit and version of each tool that NikShBridge contains.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE, TODO = ROOT / "docs" / "upstream.json", ROOT / "docs" / "UPSTREAM_TODO.md"


def ask(path):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "upstream-watch"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request("https://api.github.com/" + path, headers=headers), timeout=30) as answer:
        return json.load(answer)


def news(name, have):
    """The open changes of one tool: a list of lines, [] = nothing."""
    repo = have["repo"]
    release = ask(f"repos/{repo}/releases/latest")["tag_name"]
    try:
        diff = ask(f"repos/{repo}/compare/{have['commit']}...main")
    except urllib.error.HTTPError as error:
        if error.code == 404:       # the history was replaced: never guess, a person compares the files
            return [f"{name}: commit {have['commit'][:7]} is not in the repository any more - compare the files with {release} by hand"]
        raise
    if diff["status"] in ("identical", "behind"):
        return []
    if diff["status"] == "diverged":
        return [f"{name}: its history was rewritten - compare the files with {release} by hand"]
    lines = [f"{name} {have['version']} -> {release} (main {diff['commits'][-1]['sha'][:7]}), {diff['ahead_by']} commits, {len(diff['files'])} files"]
    lines += [f"  {c['sha'][:7]} {c['commit']['message'].splitlines()[0]}" for c in diff["commits"]]
    lines += [f"  file {f['status']}: {f['filename']} (+{f['additions']} -{f['deletions']})" for f in diff["files"]]
    if diff["ahead_by"] > len(diff["commits"]) or len(diff["files"]) >= 300:
        lines.append("  the list is cut by GitHub: look at the whole comparison on its page")
    return lines


def main(args):
    state = json.loads(STATE.read_text(encoding="utf-8"))
    if args[:1] == ["--done"]:
        _, name, commit, version = args
        full = ask(f"repos/{state[name]['repo']}/commits/{commit}")["sha"]
        state[name].update(commit=full, version=version)
        STATE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"{name}: taken over up to {full[:7]} ({version})")
        return 0
    try:
        found = {name: news(name, have) for name, have in state.items()}
    except (OSError, KeyError, ValueError) as error:
        print(f"GitHub could not be asked: {error}", file=sys.stderr)
        return 1
    text = "\n\n".join("\n".join(lines) for lines in found.values() if lines)
    print(text or "Nothing open: " + ", ".join(f"{n} {h['version']}" for n, h in state.items()))
    if "--write" in args:
        TODO.write_text("# Changes of ADB Central and Shell Central to take over\n\n" + (f"```text\n{text}\n```\n" if text else "Nothing open.\n"), encoding="utf-8")
    return 10 if text else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

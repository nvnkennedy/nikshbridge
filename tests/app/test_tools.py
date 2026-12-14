"""The take-over of the old tools' changes, the guard, and the limits of the package."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ROOT

import takeover

ROOT = Path(ROOT)
MAIL, LINE, HOME = "me" + "@company.com", "Co" + chr(45) + "Authored" + chr(45) + "By: X <x@y.z>", "/".join(("C:", "Users", "somebody"))        # in pieces: the guard reads this file too
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(folder, *args, **kw):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=T", "-c", "user.email=t@example.com", *args], check=True,
                          stdout=subprocess.PIPE, env=ENV, text=True, **kw).stdout.strip()


@pytest.fixture
def tool(tmp_path, monkeypatch):
    """An old tool with a history of two versions, and a repository of ours that contains the first."""
    old = tmp_path / "old"
    (old / "pkg").mkdir(parents=True)
    git(old, "init", "-q")
    lines = [f"line {n}" for n in range(30)]
    (old / "pkg" / "core.py").write_text("\n".join(lines) + "\n# Old Tool\n")
    (old / "pkg" / "page.py").write_text("\n".join(lines) + "\n")
    (old / "pkg" / "gone.py").write_text("x = 1\n")
    (old / "pkg" / "window.py").write_text("w = 1\n")
    (old / "README.md").write_text("a\n")
    git(old, "add", "-A")
    git(old, "commit", "-qm", "1")
    one = git(old, "rev-parse", "HEAD")
    ours = tmp_path / "ours"
    (ours / "docs").mkdir(parents=True)
    monkeypatch.setattr(takeover, "ROOT", ours)
    monkeypatch.setattr(takeover, "STATE", ours / "docs" / "upstream.json")
    state = {"old": {"commit": one, "version": "v1", "words": [["Old Tool", "New Tool"]],
                     "map": [["pkg/window.py", None], ["pkg/*.py", "new/"], ["*", False]]}}
    takeover.STATE.write_text(json.dumps(state))
    takeover.take(state["old"], old)

    def second(**files):
        for name, text in files.items():
            path = old / "pkg" / f"{name}.py"
            path.unlink() if text is None else path.write_text(text)
        (old / "README.md").write_text("b\n")
        git(old, "add", "-A")
        git(old, "commit", "-qm", "2")
        return takeover.main(["update", "old", str(old), "HEAD"])
    second.lines, second.ours = lines, ours
    return second


def test_words_are_replaced(tool):
    assert "# New Tool" in (tool.ours / "new" / "core.py").read_text()


def test_a_change_goes_in_beside_our_own(tool, capsys):
    page = tool.ours / "new" / "page.py"
    page.write_text(page.read_text().replace("line 2\n", "ours\n"))
    theirs = "\n".join(tool.lines).replace("line 25", "theirs") + "\n"
    assert tool(page=theirs, fresh="y = 1\n", gone=None, window="w = 2\n") == 0
    assert "ours\n" in page.read_text() and "theirs\n" in page.read_text()
    assert (tool.ours / "new" / "fresh.py").exists() and not (tool.ours / "new" / "gone.py").exists()
    said = capsys.readouterr().out
    assert "pkg/window.py (+1 -1)" in said and "README" not in said


def test_what_does_not_fit_is_left_alone_and_told(tool, capsys):
    page = tool.ours / "new" / "page.py"
    mine = page.read_text().replace("line 25\n", "ours\n")
    page.write_text(mine)
    assert tool(page="\n".join(tool.lines).replace("line 25", "theirs") + "\n") == 10
    assert page.read_text() == mine and "does not fit in 1 places: new/page.py" in capsys.readouterr().out


def test_the_next_step_starts_where_this_one_ended(tool):
    tool(core="a = 1\n")
    assert tool(core="a = 2\n") == 0
    assert (tool.ours / "new" / "core.py").read_text() == "a = 2\n"


def test_every_file_of_the_map_is_here():
    state = json.loads((ROOT / "docs" / "upstream.json").read_text(encoding="utf-8"))
    for name, tool in state.items():
        assert len(tool["commit"]) == 40, name
        for pattern, place, *_ in tool["map"]:
            if place and "*" not in pattern:
                assert (ROOT / place / (pattern.rsplit("/", 1)[-1] if place.endswith("/") else "")).is_file(), f"{pattern} -> {place}"


# ---- the guard ----
@pytest.fixture
def guarded(tmp_path):
    folder = tmp_path / "repo"
    (folder / "tools").mkdir(parents=True)
    for name in ("guard.py", "guard_words.txt"):
        shutil.copy(ROOT / "tools" / name, folder / "tools")
    git(folder, "init", "-q")
    subprocess.run([sys.executable, "tools/guard.py", "add", "bad", "word"], cwd=folder, check=True)
    subprocess.run([sys.executable, "tools/guard.py", "install"], cwd=folder, check=True, stdout=subprocess.DEVNULL)

    def commit(text="fine", message="A change", name="Naveen Daniel Kennedy", mail="89059307+nvnkennedy@users.noreply.github.com", file="a.py"):
        (folder / file).write_text(text, encoding="utf-8")
        git(folder, "add", "-A")
        done = subprocess.run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "-qm", message], cwd=folder, env=ENV,
                              stderr=subprocess.PIPE, text=True)
        return done.returncode == 0
    return commit


def test_the_guard_lets_a_clean_commit_pass(guarded):
    assert guarded()


@pytest.mark.parametrize("bad", [
    dict(text="a bad word"), dict(text="x = bad_word"), dict(text="class BadWord: pass"), dict(text="write to " + MAIL),
    dict(text=HOME), dict(message="Fix a bad word"), dict(message="Fix\n\n" + LINE),
    dict(name="Somebody"), dict(mail="a@example.com"), dict(file="bad_word.py")])
def test_the_guard_refuses(guarded, bad):
    assert not guarded(**bad)


def test_the_guard_looks_into_packages(tmp_path):
    import zipfile
    inner = tmp_path / "in.zip"
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("a/b.txt", "mail " + MAIL)
    with zipfile.ZipFile(tmp_path / "x.whl", "w") as z:
        z.write(inner, "p/in.zip")
    done = subprocess.run([sys.executable, str(ROOT / "tools" / "guard.py"), "package", str(tmp_path / "x.whl")], stderr=subprocess.PIPE, text=True)
    assert done.returncode == 1 and "in.zip: a/b.txt" in done.stderr


def test_the_package_stays_small():
    size = sum(f.stat().st_size for f in (ROOT / "nikshbridge").rglob("*") if f.is_file() and "__pycache__" not in f.parts)
    assert size < 20_000_000, f"{size / 1e6:.1f} MB"

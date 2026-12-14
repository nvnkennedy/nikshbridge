"""Builds and checks a release. It publishes nothing: uploading, tagging and pushing stay with the maintainer.

    python tools/release.py            wheel and sdist into dist/, checked: size, names, contents, a clean install
"""
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 20 * 1000 * 1000


def run(*command, **kw):
    print("+", " ".join(str(c) for c in command), flush=True)
    subprocess.run([str(c) for c in command], check=True, cwd=kw.pop("cwd", ROOT), **kw)


def main():
    if subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, stdout=subprocess.PIPE).stdout.strip():
        sys.exit("There are changes that are not committed.")
    dist = ROOT / "dist"
    if dist.exists():
        shutil.rmtree(dist)
    run(sys.executable, "-m", "build", "--outdir", dist)
    files = sorted(dist.iterdir())
    for path in files:
        print(f"{path.name}: {path.stat().st_size / 1e6:.2f} MB")
        if path.stat().st_size > LIMIT:
            sys.exit(f"{path.name} is bigger than {LIMIT / 1e6:.0f} MB")
    run(sys.executable, ROOT / "tools" / "guard.py", "tree")
    run(sys.executable, ROOT / "tools" / "guard.py", "package", *files)
    wheel = next(f for f in files if f.suffix == ".whl")
    folder = tempfile.mkdtemp(prefix="nikshbridge-install-")
    try:
        venv.create(folder, with_pip=True)
        python = Path(folder) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(python, "-m", "pip", "install", "-q", "--disable-pip-version-check", f"{wheel}[all]")
        from run_tests import environment
        home = os.path.join(folder, "home")
        os.mkdir(home)
        env = environment(home)
        env.pop("PYTHONPATH")
        env.pop("NIKSHBRIDGE_TESTS")
        run(python, "-m", "nikshbridge", "--version", cwd=folder, env=env)
        run(python, ROOT / "tools" / "check_installed.py", cwd=folder, env=env)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print("Built and checked. Nothing was published.")


if __name__ == "__main__":
    main()

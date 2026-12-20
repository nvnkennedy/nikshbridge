"""Runs the tests: a few files at a time, each batch in a fresh Python with a user profile of its own.

    python tools/run_tests.py [folder or file ...] [--out FILE] [--away] [-- pytest options]

No test reaches the real settings, the password store, an adb server or a phone: the batch's profile is a new folder that is removed
afterwards, keyring has nothing to open, and adb's server port is one nobody uses. On a person's PC it runs on the lowest priority with
half of the processor; --away (nobody sits there) takes all of it and two batches at a time. Exit 0 = everything passed.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = 12
CI = bool(os.environ.get("CI"))


def quiet(away):
    """Lowest priority and half of the processor, also for everything started from here; *away*: a little below the others."""
    if CI:
        return
    if os.name != "nt":
        os.nice(5 if away else 15)
        return
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    k.SetPriorityClass(k.GetCurrentProcess(), 0x4000 if away else 0x40)
    if away:
        return
    k.SetProcessAffinityMask(k.GetCurrentProcess(), (1 << max(2, (os.cpu_count() or 4) // 2)) - 1)


def environment(home):
    env = {n: v for n, v in os.environ.items() if n == "NIKSHBRIDGE_SOAK" or not n.startswith(("ADBCENTRAL", "SHELLCENTRAL", "NIKSHBRIDGE", "ANDROID_"))}
    env.update(HOME=home, USERPROFILE=home, TEMP=home, TMP=home, TMPDIR=home, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8",
               QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1", ANDROID_ADB_SERVER_PORT="5999", ANDROID_USER_HOME=home,
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", NIKSHBRIDGE_HOME=os.path.join(home, ".nikshbridge"),
               NIKSHBRIDGE_TESTS="1")
    # no real adb or scrcpy within reach: a test that starts one by mistake finds none, and nothing is fetched
    env["PATH"] = os.pathsep.join(folder for folder in env.get("PATH", "").split(os.pathsep)
                                  if folder and not any(os.path.exists(os.path.join(folder, n + e)) for n in ("adb", "scrcpy") for e in ("", ".exe")))
    env["NIKSHBRIDGE_AUTO_FETCH"] = "0"
    for name, sub in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
        env[name] = os.path.join(home, "AppData", sub)
        os.makedirs(env[name], exist_ok=True)
    return env


def use_here(home):
    """environment(*home*) for this process, a suite started without this script: the names it leaves out go as well (ANDROID_HOME
    stayed, and the PC's adb with it)."""
    env = environment(home)
    for name in [n for n in os.environ if n not in env]:
        del os.environ[name]
    os.environ.update(env)


def batches(places):
    for folder in places:
        path = (ROOT / folder).resolve()
        files = [path] if path.is_file() else sorted(path.glob("test_*.py"))
        if not files:
            sys.exit(f"no tests in {folder}")
        for i in range(0, len(files), BATCH):
            yield [f.relative_to(ROOT).as_posix() for f in files[i:i + BATCH]]


def main(args):
    more = args[args.index("--") + 1:] if "--" in args else []
    args = args[:args.index("--")] if "--" in args else args
    out = sys.stdout
    if hasattr(out, "reconfigure"):
        # a console in cp1252 (CI's Windows): a batch's output with a terminal's ─ or → ended the run before its result (20.12.)
        out.reconfigure(errors="backslashreplace")
    if "--out" in args:
        at = args.index("--out")
        out = open(args[at + 1], "w", encoding="utf-8")
        del args[at:at + 2]
    away = "--away" in args
    args = [a for a in args if a != "--away"]
    places = args or [f for f in ("tests/app", "tests/shellcentral/tests", "tests/adbcentral/tests") if any((ROOT / f).glob("test_*.py"))]
    work = list(batches(places))                # (a wrong path ends it here, before anything runs)
    quiet(away)
    began, failed, count = time.monotonic(), [], 0

    def batch(files):
        home = tempfile.mkdtemp(prefix="nikshbridge-run-")
        try:
            done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--no-header", "--tb=short", *more, *files],
                                  cwd=ROOT, env=environment(home), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=3600)
            return files, done.returncode, done.stdout.decode("utf-8", "replace")
        except subprocess.TimeoutExpired as late:
            return files, 99, (late.stdout or b"").decode("utf-8", "replace") + "\nnot finished within an hour"
        finally:
            shutil.rmtree(home, ignore_errors=True)

    with ThreadPoolExecutor(2 if away or CI else 1) as pool:
        for files, code, text in pool.map(batch, work):
            count += 1
            print(f"== {files[0]} .. {files[-1]}\n{text}", file=out, flush=True)
            if code and not (code == 5 and more):       # 5: nothing ran, right only where something was asked for with -k
                failed.append((files, code))
    print(f"== {count - len(failed)} of {count} batches passed in {time.monotonic() - began:.0f} s", file=out, flush=True)
    for files, code in failed:
        print(f"   exit {code}: {files[0]} .. {files[-1]}", file=out, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

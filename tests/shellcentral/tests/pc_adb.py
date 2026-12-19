"""The adb of the PC the tests run on, kept from the programs they start.

The suites hide it from pytest's own process and from what that starts with its environment (tools/run_tests.py environment(): PATH, the
Android SDK, winget's folders of this user, adb's port 5037). A NikShBridge a test starts looks further, where no environment reaches
(winget's folder of the machine; /usr/bin and /opt/homebrew/bin on Linux and macOS). ADB Central's copy, started with the test's whole
environment, ran the PC's adb and reached the adb server with the developer's phone (fd6f6bf, 19.12.)."""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
EXE = ".exe" if os.name == "nt" else ""


def no_adb_of_this_pc(env, folder=None):
    """*env*, for a NikShBridge a test starts: an adb and a scrcpy that are not there (it takes no other then, and starts no adb server)
    and an adb server port that is not this PC's. *folder*: where the missing files would be (nothing makes them)."""
    missing = os.path.join(str(folder or env.get("NIKSHBRIDGE_HOME") or os.environ.get("TEMP") or "/tmp"), "no-adb")
    env["NIKSHBRIDGE_ADB"] = os.path.join(missing, "adb" + EXE)
    env["NIKSHBRIDGE_SCRCPY"] = os.path.join(missing, "scrcpy" + EXE)
    if env.get("ANDROID_ADB_SERVER_PORT", "5037") == "5037":
        env["ANDROID_ADB_SERVER_PORT"] = "5999"
    return env


def adb_of_this_pc(folder, monkeypatch, machine=True):
    """This PC as a developer's or a runner's: an adb on PATH, in the Android SDK, in winget's folder of this user and (*machine*) of the
    machine, and adb's own port. Stand-ins: empty files that are never run; the program only says which one it would take."""
    names = ["path", "sdk/platform-tools", "local/Microsoft/WinGet/Packages/Google.PlatformTools_x/platform-tools"]
    if machine:
        names.append("programs/WinGet/Packages/Google.PlatformTools_x/platform-tools")
    for name in names:
        place = os.path.join(str(folder), *name.split("/"))
        os.makedirs(place)
        path = os.path.join(place, "adb" + EXE)
        open(path, "wb").close()
        os.chmod(path, 0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([os.path.join(str(folder), "path"), os.environ.get("PATH", "")]))
    monkeypatch.setenv("ANDROID_HOME", os.path.join(str(folder), "sdk"))
    monkeypatch.setenv("LOCALAPPDATA", os.path.join(str(folder), "local"))
    if machine:
        monkeypatch.setenv("ProgramFiles", os.path.join(str(folder), "programs"))
    for name in ("ANDROID_ADB_SERVER_PORT", "NIKSHBRIDGE_ADB", "NIKSHBRIDGE_SCRCPY", "NIKSHBRIDGE_TESTS"):
        monkeypatch.delenv(name, raising=False)


def adb_taken(env, *first):
    """[the adb a NikShBridge started with *env* runs (None: none), the adb server port it uses]; *first*: lines it runs before."""
    code = "\n".join([*first, "import json, os", "from nikshbridge.adb import tools",
                      "print(json.dumps([tools.locate('adb').get('path'), os.environ.get('ANDROID_ADB_SERVER_PORT') or '5037']))"])
    done = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-1500:]
    return json.loads(done.stdout.strip().splitlines()[-1])

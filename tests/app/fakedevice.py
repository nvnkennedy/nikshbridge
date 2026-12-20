"""A made-up phone for the tests of an ADB session: an ``adb`` that plays one device, and the adb server's socket inside the test.

``FakeDevice(folder, monkeypatch)`` writes the program (behind the launcher of tests/adbcentral/tests/fakeadb.py), opens a server on a free
port and points the engine at both, so nothing here reaches an adb of this PC or port 5037. Its state is a file every call reads:

* ``adb shell`` without a command is a shell in the console it was started in: ``echo``, ``size`` (the console's), ``sleep N`` (Ctrl+C ends
  it), ``flood N``, ``colour``, ``exit [N]``, and ``drop`` (ends as a lost connection does);
* the engine's own commands get the answers of a phone, or of a head unit (``play(automotive=True)``);
* ``adb reboot`` takes the device away for ``reboot_s`` seconds and ends its shells; :meth:`unplug` and :meth:`plug` do it by hand;
* ``play(answers=[[needle, text, exit code, seconds], ...])``: a call (``shell CMD``, ``install X`` ...) whose words hold *needle* prints
  *text* after *seconds* and ends with *exit code* (the last two may be left out: 0).

Every call is recorded: :meth:`calls`.
"""

from __future__ import annotations

import glob
import io
import json
import os
import socket
import stat
import struct
import threading
import time
import zipfile

from fakeadb import _launcher, alive, python

SERIAL = "FAKE0123"

SCRIPT = r'''
import json, os, re, shutil, sys, threading, time

PATH = os.environ["NIKSHBRIDGE_FAKE_DEVICE"]
FOLDER = os.path.dirname(PATH)


def read():
    for _ in range(50):
        try:
            with open(PATH, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            time.sleep(0.01)
    return {}


def change(**what):
    data = dict(read(), **what)
    temp = f"{PATH}.{os.getpid()}"
    with open(temp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    for _ in range(100):
        try:
            return os.replace(temp, PATH)
        except OSError:
            time.sleep(0.01)


def state():
    data = read()
    return data.get("state", "device") if time.time() >= data.get("away_until", 0) else ""


def out(text):
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def printf(form: str) -> str:
    """What a shell's printf prints for the format *form* (its escapes: \\NNN, \\n, \\r, \\\\, and %%)."""
    data, at = bytearray(), 0
    while at < len(form):
        char = form[at]
        if char == "\\" and re.match(r"[0-7]{1,3}", form[at + 1:]):
            digits = re.match(r"[0-7]{1,3}", form[at + 1:]).group(0)
            data.append(int(digits, 8))
            at += 1 + len(digits)
        elif char == "\\" and at + 1 < len(form):
            data += {"n": b"\n", "r": b"\r", "\\": b"\\"}.get(form[at + 1], form[at:at + 2].encode())
            at += 2
        elif form.startswith("%%", at):
            data += b"%"
            at += 2
        else:
            data += char.encode("utf-8")
            at += 1
    return data.decode("utf-8", "replace")


def gone_ends_us():
    boot = read().get("boot")

    def watch():
        while state() == "device" and read().get("boot") == boot:
            time.sleep(0.1)
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def shell():
    if os.name != "nt" and sys.stdin.isatty():
        os.open(os.ttyname(0), os.O_RDWR)        # our terminal, so that Ctrl+C reaches us (the real adb reads it as a key)
    data = read()
    gone_ends_us()
    number = 0
    time.sleep(data.get("first_prompt_s", 0))       # (a device slow to show its first prompt)
    while True:
        out(f"{number}|" * bool(number) + data.get("prompt", "fake:/ $ "))
        number = 0
        try:
            line = sys.stdin.readline()
        except KeyboardInterrupt:
            out("\n")
            number = 130
            continue
        if not line:
            return 0
        # (each line read, into a file of its own: device.json is read by every adb command, and written to it as well it was
        #  sometimes in use at the moment a made-up adb read it - on a slow machine its server did not start in time)
        with open(os.path.join(os.path.dirname(PATH), "lines.txt"), "a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\r\n")[:60].replace("\n", " ") + "\n")
        if "findstr()" in line:                 # (NikShBridge's setup line: a shell runs it and prints its mark)
            if read().get("setup_exits"):
                out("this shell refuses it\n")
                return 3
            if not read().get("no_mark"):
                # then the line's printfs, as a real shell runs them: the clean screen and the welcome block on Windows. (The clean
                #  screen printed always wiped the welcome block on Linux and macOS, which a phone never does - CI on 820ef44.)
                out("nikshbridge-ready\n")
                for form in re.findall(r"printf '([^']*)'", line.partition("-ready")[2]):
                    out(printf(form))
            continue
        word, _, rest = line.strip().partition(" ")
        if word == "exit":
            return int(rest or 0)
        if word == "drop":
            change(boot=time.time())
            time.sleep(5)
        elif word == "echo":
            out(rest + "\n")
        elif word == "size":
            size = shutil.get_terminal_size((0, 0))
            out(f"[{size.columns}x{size.lines}]\n")
        elif word == "colour":
            out("\x1b[32mgreen\x1b[0m plain\n")
        elif word == "flood":
            for i in range(int(rest)):
                out(f"line {i}\n")
        elif word == "sleep":
            try:
                time.sleep(float(rest))
            except KeyboardInterrupt:
                out("stopped\n")
                number = 130
        elif word:
            out(f"/system/bin/sh: {word}: not found\n")
            number = 127


def answered(text):
    """The exit code of the answer a test gave for a call of these words, or None when it gave none."""
    for needle, answer, *more in read().get("answers", []):
        if needle in text:
            time.sleep(more[1] if len(more) > 1 else 0)
            out(answer)
            return more[0] if more else 0
    return None


def command(text):
    data = read()
    if "__nikshbridge_probe_" in text:
        mark = "__nikshbridge_probe_{}__\n".format
        car = data.get("automotive")
        out(mark("prompt") + "2000|shell|fake\n" + mark("props"))
        for key, value in {"ro.product.manufacturer": "Acme", "ro.product.model": data.get("model", "Phone One"),
                           "ro.build.version.release": "14", "ro.build.version.sdk": "34", "ro.product.device": "fake",
                           "ro.product.cpu.abi": "arm64-v8a", "ro.serialno": "FAKE0123",
                           "ro.build.characteristics": "automotive" if car else "default"}.items():
            out(f"[{key}]: [{value}]\n")
        out(mark("kind") + "feature:android.hardware.touchscreen\n"
            + ("feature:android.hardware.type.automotive\n" if car else "") + "__nikshbridge_ch__\n"
            + ("automotive" if car else "default") + "\n__nikshbridge_wm__\nPhysical size: 1080x2400\n")
        out(mark("displays") + data.get("displays", "") + mark("end"))
        return 0
    if text.startswith("echo 1"):
        out("1\n")
    elif "ls -la" in text:
        out("total 8\n"
            "drwxrwx--x 2 root sdcard_rw 4096 2026-01-02 03:04 Download\n"
            "-rw-rw---- 1 root sdcard_rw   12 2026-01-02 03:04 note.txt\n")
    elif "pm list packages" in text:
        out("package:com.example.one\npackage:com.example.two\n")
    return 0


def born(pid):
    """When the process *pid* started (Windows: its creation time, in 100 ns), None elsewhere or when it cannot be read: a number
    Windows hands on to another process at once tells two processes apart only with it."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, int(pid))      # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def main():
    args = sys.argv[1:]
    while args and args[0] in ("-s", "-H", "-P", "-L"):
        args = args[2:]
    folder = os.path.join(FOLDER, "calls")
    os.makedirs(folder, exist_ok=True)               # (a file for each call: two processes cannot append to one at once)
    name = os.path.join(folder, f"{time.time_ns()}-{os.getpid()}")
    with open(name + ".tmp", "w", encoding="utf-8") as fh:
        json.dump({"pid": os.getpid(), "ppid": os.getppid(), "pid_born": born(os.getpid()), "ppid_born": born(os.getppid()),
                   "args": args, "all": sys.argv[1:]}, fh)
    os.replace(name + ".tmp", name + ".json")
    verb = args[0] if args else ""
    if verb == "start-server":
        open(os.path.join(FOLDER, "start"), "w").close()
        time.sleep(0.2)
        return 0
    if verb == "version":
        out("Android Debug Bridge version 1.0.41\nVersion 37.0.0-12345678\n")
        return 0
    if verb == "devices":
        now = state()
        out("List of devices attached\n" + (f"FAKE0123 {now} product:fake model:Phone_One device:fake transport_id:1\n" if now else ""))
        return 0
    if verb == "connect":
        out(read().get("connect", f"connected to {args[1]}") + "\n")
        return 0
    if verb == "pair":
        code = sys.stdin.readline().strip()
        out(f"Successfully paired to {args[1]}\n" if code == "123456" else "Failed: wrong code\n")
        return 0
    if verb == "wait-for-device" or verb.startswith("wait-for"):
        time.sleep(read().get("slow_s", 0))         # (adb as slow as on a busy PC)
        while state() != "device":
            time.sleep(0.05)
        return 0
    now = state()
    if now != "device":
        sys.stderr.write("error: device unauthorized.\n" if now == "unauthorized" else "adb: device 'FAKE0123' not found\n")
        return 1
    code = answered(" ".join(args)) if len(args) > 1 else None
    if code is not None:
        return code
    if verb == "get-state":
        out("device\n")
    elif verb == "reboot":
        change(away_until=time.time() + read().get("reboot_s", 1.0), boot=time.time())
    elif verb == "shell" and len(args) == 1:
        return shell()
    elif verb in ("shell", "exec-out"):
        return command(" ".join(args[1:]))
    elif verb == "logcat":
        gone_ends_us()
        for i in range(100000):
            out(f"01-02 03:04:05.{i % 1000:03d}  100  200 I Fake    : message {i}\n")
            time.sleep(0.05)
    return 0


sys.exit(main())
'''


def build(folder) -> str:
    os.makedirs(folder, exist_ok=True)
    if os.name == "nt":
        launcher = _launcher()
        if not launcher:
            raise RuntimeError("pip's launcher (distlib t64.exe) is not available")
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("__main__.py", SCRIPT)
        path = os.path.join(folder, "adb.exe")
        with open(path, "wb") as fh:
            fh.write(launcher + ('#!"%s"\n' % python()).encode("utf-8") + archive.getvalue())
        return path
    path = os.path.join(folder, "adb")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"#!{python()}\n{SCRIPT}")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def born(pid):
    """When the process *pid* started (Windows: its creation time, in 100 ns), None elsewhere or when it cannot be read: a number
    Windows hands on to another process at once tells two processes apart only with it."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, int(pid))      # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


class FakeDevice:
    def __init__(self, folder, monkeypatch, *, server=True):
        self.folder = str(folder)
        self.path = build(os.path.join(self.folder, "bin"))
        self.file = os.path.join(self.folder, "device.json")
        self._write({})
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        assert self.port != 5037
        monkeypatch.setenv("NIKSHBRIDGE_FAKE_DEVICE", self.file)
        monkeypatch.setenv("NIKSHBRIDGE_ADB", self.path)
        monkeypatch.setenv("NIKSHBRIDGE_AUTO_FETCH", "0")
        monkeypatch.setenv("ANDROID_ADB_SERVER_PORT", str(self.port))
        self._listener = None
        self._closed = False
        self._open = set()
        if server:
            self.open_server()
        self._starter = threading.Thread(target=self._start_when_asked, daemon=True)
        self._starter.start()

    # ---- the device ----
    def _write(self, data) -> None:
        temp = self.file + ".test"
        with open(temp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        for _ in range(100):
            try:
                return os.replace(temp, self.file)
            except OSError:              # (an adb reads it this moment)
                time.sleep(0.01)
        raise OSError("the fake device's file stays in use")

    def play(self, **what) -> "FakeDevice":
        with open(self.file, encoding="utf-8") as fh:
            data = json.load(fh)
        self._write(dict(data, **what))
        return self

    def unplug(self) -> None:
        self.play(away_until=time.time() + 3600, boot=time.time())

    def plug(self) -> None:
        self.play(away_until=0)

    def calls(self, verb=None) -> list:
        found = []
        for path in sorted(glob.glob(os.path.join(self.folder, "calls", "*.json"))):
            for _ in range(100):
                try:
                    with open(path, encoding="utf-8") as fh:
                        found.append(json.load(fh))
                    break
                except (PermissionError, ValueError):    # (its adb writes it this moment)
                    time.sleep(0.02)
        return [c for c in found if verb is None or (c["args"] and c["args"][0] == verb)]

    def setups(self) -> int:
        """How many setup lines (findstr) the shells were given."""
        return sum("findstr()" in line for line in self.lines())

    def lines(self) -> list:
        """The lines the shells read, in order (the first 60 characters of each)."""
        try:
            with open(os.path.join(os.path.dirname(self.file), "lines.txt"), encoding="utf-8") as fh:
                return fh.read().splitlines()
        except FileNotFoundError:
            return []

    def shells(self) -> list:
        """The interactive shells started, with their pids."""
        return [c for c in self.calls("shell") if len(c["args"]) == 1]

    def left_running(self) -> list:
        """The adb programs (and their launchers) that still run: a number counts while it is still the process the call noted
        (its start time; Windows gives an ended process's number to the next one at once - CI 20.12.: "still running: [5552]")."""
        noted = {(c[key], c.get(key + "_born")) for c in self.calls() for key in ("pid", "ppid")}

        def ours(pid, born_then):
            return alive(pid) and (born_then is None or born(pid) == born_then)
        left = []
        for pid, born_then in noted:
            if pid == os.getpid():
                continue
            end = time.monotonic() + (5.0 if ours(pid, born_then) else 0.0)
            while ours(pid, born_then) and time.monotonic() < end:
                time.sleep(0.05)
            if ours(pid, born_then):
                left.append(pid)
        return sorted(set(left))

    # ---- the server ----
    def open_server(self) -> None:
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR if os.name != "nt" else socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", self.port))
        listener.listen(20)
        self._listener = listener
        threading.Thread(target=self._accept, args=(listener,), daemon=True).start()

    def kill_server(self) -> None:
        """adb's server dies, as after a crash."""
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.shutdown(socket.SHUT_RDWR)      # (on Linux a thread in accept() keeps a closed socket listening)
            except OSError:
                pass
            listener.close()
        for conn in list(self._open):
            conn.close()

    def close(self) -> None:
        self._closed = True
        self.kill_server()

    def _start_when_asked(self) -> None:
        flag = os.path.join(self.folder, "start")
        while not self._closed:
            if os.path.exists(flag) and self._listener is None:
                try:
                    os.remove(flag)
                    self.open_server()
                except OSError:
                    pass
            time.sleep(0.05)

    def _accept(self, listener) -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            self._open.add(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _listed(self) -> bytes:
        try:
            with open(self.file, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        if time.time() < data.get("away_until", 0):
            return b""
        return f"{SERIAL} {data.get('state', 'device')} product:fake model:Phone_One device:fake transport_id:1\n".encode()

    def _serve(self, conn) -> None:
        def reply(data):
            conn.sendall(b"%04x" % len(data) + data)
        try:
            size = int(conn.recv(4, socket.MSG_WAITALL) or b"0", 16)
            service = conn.recv(size, socket.MSG_WAITALL).decode()
            if service == "host:version":
                conn.sendall(b"OKAY")
                reply(b"0029")
            elif service == "host:devices-l":
                conn.sendall(b"OKAY")
                reply(self._listed() or b"")
            elif service == "host:track-devices-l":
                conn.sendall(b"OKAY")
                last = None
                while True:
                    now = self._listed()
                    if now is not None and now != last:
                        reply(now)
                        last = now
                    time.sleep(0.05)
            else:
                text = b"unknown host service"
                conn.sendall(b"FAIL" + b"%04x" % len(text) + text)
        except (OSError, ValueError, struct.error):
            pass
        finally:
            self._open.discard(conn)
            conn.close()

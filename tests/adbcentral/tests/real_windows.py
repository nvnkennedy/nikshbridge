"""Three real programs for the tests of who waits for whom: a host (this
process), NikShBridge (a window of Qt put into the host's by the real
``embedding.embedder``) and a scrcpy (an edit field of Windows put into ADB
Central's by the real ``mirror_panel._reparent``).  Their windows are small
and far off the screen.  Windows only; the tests that use them run with
``NIKSHBRIDGE_REAL_SCREEN=1`` alone.

``python tests/real_windows.py`` prints how long each program does not answer
while another one hangs (see :func:`bench`).
"""
import ctypes
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_LINES = """
import threading, sys
def lines(said):
    def read():
        for line in sys.stdin:
            said(line.strip())
    threading.Thread(target=read, daemon=True).start()
"""

TOOL = _LINES + """
import ctypes, os, time
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QVBoxLayout, QWidget
from adbcentral.gui import embedding, mirror_panel, scrcpy_watch

parent, hosting = int(sys.argv[1]), sys.argv[2]
options = embedding.EmbedOptions(parent=parent or None, hosting=hosting)
embedding.activate(options)
if parent:
    embedding.match_host_dpi(parent)
QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)
app = QApplication([])
window = QWidget()
window.setMinimumSize(20, 20)
box = QVBoxLayout(window)
edit, screen = QLineEdit(), QWidget()
screen.setAttribute(Qt.WA_NativeWindow)
box.addWidget(edit); box.addWidget(screen, 1)
if parent:
    holder = embedding.embedder(window, options)
    holder.host_closed.connect(lambda: app.exit(0))
    assert holder.attach()
else:
    window.setGeometry(-3000, -3000, 260, 180); window.show()
from adbcentral.gui import window_ties
keeper = window_ties.start(window)
dialogs, mirrors = [], []

def do(line):
    word, _, value = line.partition(" ")
    answer = "ok"
    if word == "focus":
        window.activateWindow(); edit.setFocus()
        ctypes.windll.user32.SetFocus(int(window.winId()))
    elif word == "mirror":
        mirrors.append(int(value))
        mirror_panel._reparent(int(value), int(screen.winId()), screen.width(), screen.height())
        scrcpy_watch.watch(None, int(value), limit=999)
    elif word == "focusmirror":
        answer = str(mirror_panel._focus_embedded_child(mirrors[-1], int(screen.winId())))
    elif word == "dialog":  # (value: "inner", one over the last; "closed", hidden again)
        dialogs.append(QDialog(dialogs[-1] if value else window))
        dialogs[-1].setGeometry(-2990, -2990, 60, 40)
        dialogs[-1].show(); answer = str(int(dialogs[-1].winId()))
        if value == "closed":
            dialogs.pop().hide()
    elif word == "text":
        answer = "text:" + edit.text()
    elif word == "state":
        began = time.monotonic()
        {"min": window.showMinimized, "normal": window.showNormal, "max": window.showMaximized}[value]()
        app.processEvents()
        answer = f"{time.monotonic() - began:.3f}"
    print(answer, flush=True)
    if word == "hang":
        time.sleep(float(value))

class Relay(QObject):
    said = Signal(str)
relay = Relay(); relay.said.connect(do); lines(relay.said.emit)
print(int(window.winId()), flush=True)
app.exec()
"""

HOST = """
import ctypes, sys, time
from ctypes import wintypes as w
u = ctypes.windll.user32
u.CreateWindowExW.restype = w.HWND
u.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD) + (ctypes.c_int,) * 4 + (
    w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
root = u.CreateWindowExW(0x80, "STATIC", "", 0x80000000, -3000, -3000, 300, 200, None, None, None, None)
area = u.CreateWindowExW(0, "STATIC", "", 0x52000000, 0, 0, 300, 200, root, None, None, None)
u.ShowWindow(w.HWND(root), 4)
print(area, flush=True)
msg = w.MSG()
while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
    u.DispatchMessageW(ctypes.byref(msg))
"""

SCRCPY = _LINES + """
import ctypes, time
from ctypes import wintypes as w
u = ctypes.windll.user32
u.CreateWindowExW.restype = w.HWND
u.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD) + (ctypes.c_int,) * 4 + (
    w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
try:
    u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass
hwnd = u.CreateWindowExW(0x80, "EDIT", "", 0x80000000, -3000, -3000, 80, 60, None, None, None, None)
u.ShowWindow(hwnd, 4)
asked = []
lines(asked.append)
print(hwnd, flush=True)
msg = w.MSG()
while u.IsWindow(hwnd):
    while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        u.TranslateMessage(ctypes.byref(msg)); u.DispatchMessageW(ctypes.byref(msg))
    if asked:
        word, _, value = asked.pop(0).partition(" ")
        text = ctypes.create_unicode_buffer(200)
        u.GetWindowTextW(hwnd, text, 200)
        print("text:" + text.value if word == "text" else "ok", flush=True)
        if word == "hang":
            time.sleep(float(value))
    time.sleep(0.003)
"""


class Program:
    """A stand-in program: told a line, it answers with one."""

    def __init__(self, code, *args, pump=None):
        env = dict(os.environ, PYTHONPATH=ROOT)
        env.pop("QT_QPA_PLATFORM", None)
        self.pump = pump or (lambda done, limit: _wait(done, limit))
        self.proc = subprocess.Popen([sys.executable, "-c", code, *map(str, args)], env=env,
                                     text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lines = []
        threading.Thread(target=lambda: self.lines.extend(iter(self.proc.stdout.readline, "")),
                         daemon=True).start()
        self.hwnd = int(self.line(60))

    def line(self, limit=15):
        assert self.pump(lambda: bool(self.lines), limit), "no answer"
        return self.lines.pop(0).strip()

    def ask(self, text, limit=15):
        self.tell(text)
        return self.line(limit)

    def tell(self, text):
        self.proc.stdin.write(text + "\n")
        self.proc.stdin.flush()

    def end(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(15)
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass


def idle_for() -> float:
    """Seconds since the last key or mouse event on this PC."""
    class Last(ctypes.Structure):
        _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]

    last = Last(ctypes.sizeof(Last), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last))
    return ((ctypes.windll.kernel32.GetTickCount() - last.dwTime) & 0xFFFFFFFF) / 1000.0


def _wait(done, limit):
    end = time.monotonic() + limit
    while not done():
        if time.monotonic() > end:
            return False
        time.sleep(0.003)
    return True


def user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.restype = w.HWND
    u.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD) + (ctypes.c_int,) * 4 + (
        w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
    for name, args, result in (
        ("ShowWindow", (w.HWND, ctypes.c_int), w.BOOL), ("IsWindowVisible", (w.HWND,), w.BOOL), ("DestroyWindow", (w.HWND,), w.BOOL),
        ("SetWindowPos", (w.HWND, w.HWND) + (ctypes.c_int,) * 4 + (w.UINT,), w.BOOL),
        ("GetWindow", (w.HWND, w.UINT), w.HWND), ("GetAncestor", (w.HWND, w.UINT), w.HWND),
        ("GetWindowThreadProcessId", (w.HWND, ctypes.POINTER(w.DWORD)), w.DWORD),
        ("GetClassNameW", (w.HWND, w.LPWSTR, ctypes.c_int), ctypes.c_int),
        ("SetFocus", (w.HWND,), w.HWND), ("GetFocus", (), w.HWND), ("IsWindow", (w.HWND,), w.BOOL),
        ("SetForegroundWindow", (w.HWND,), w.BOOL), ("GetForegroundWindow", (), w.HWND),
        ("SetActiveWindow", (w.HWND,), w.HWND), ("EnableWindow", (w.HWND, w.BOOL), w.BOOL),
        ("keybd_event", (w.BYTE, w.BYTE, w.DWORD, ctypes.c_void_p), None),
        ("WindowFromPoint", (w.POINT,), w.HWND),
        ("mouse_event", (w.DWORD, w.DWORD, w.DWORD, w.DWORD, ctypes.c_void_p), None),
        ("AttachThreadInput", (w.DWORD, w.DWORD, w.BOOL), w.BOOL),
        ("SetWindowLongPtrW", (w.HWND, ctypes.c_int, ctypes.c_ssize_t), ctypes.c_ssize_t),
    ):
        function = getattr(u, name)
        function.argtypes, function.restype = args, result
    return u


class Host:
    """The host's window, an area in it, and the programs inside."""

    def __init__(self, hosting="child"):
        self.u = u = user32()
        self.hosting = hosting
        make = u.CreateWindowExW
        self.root = make(0x80, "EDIT", "", 0x80CF0000 & ~0x40000000, -3000, -3000, 400, 300,
                         None, None, None, None)
        self.area = make(0, "STATIC", "", 0x52000000, 5, 5, 300, 220, self.root, None, None, None)
        u.ShowWindow(self.root, 4)
        self.tool = self.scrcpy = None

    def start(self, scrcpy=True, joined=True):
        """*joined*: as a host does that holds a child, its input is joined
        with the child's (or the keys stay with the host)."""
        self.tool = Program(TOOL, self.area, self.hosting, pump=self.until)
        if scrcpy:
            self.scrcpy = Program(SCRCPY, pump=self.until)
            assert self.tool.ask(f"mirror {self.scrcpy.hwnd}") == "ok"
        if self.hosting == "child" and joined:
            self.u.AttachThreadInput(self.u.GetWindowThreadProcessId(self.root, None),
                                     self.u.GetWindowThreadProcessId(self.tool.hwnd, None), True)
        self.pump(0.3)

    def until(self, done, limit):
        msg, end = w.MSG(), time.monotonic() + limit
        while True:
            while self.u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                self.u.TranslateMessage(ctypes.byref(msg))
                self.u.DispatchMessageW(ctypes.byref(msg))
            if done():
                return True
            if time.monotonic() > end:
                return False
            time.sleep(0.002)

    def pump(self, seconds):
        self.until(lambda: False, seconds)

    def use(self):
        """The keyboard goes to NikShBridge, then to the scrcpy in it, as two
        clicks do."""
        self.u.SetForegroundWindow(self.root)
        self.pump(0.1)
        self.tool.ask("focus")
        self.pump(0.3)
        if self.scrcpy is not None:
            self.tool.ask("focusmirror")
            self.pump(0.3)

    def back(self):
        """... and back to the host: the click that comes before a minimise."""
        self.u.SetFocus(self.root)
        self.pump(0.6)

    def actions(self):
        """What is done to the host's window, each timed."""
        u, root = self.u, self.root
        return {
            "minimise": lambda: u.ShowWindow(root, 6),
            "restore": lambda: u.ShowWindow(root, 9),
            "maximise": lambda: u.ShowWindow(root, 3),
            "restore again": lambda: u.ShowWindow(root, 9),
            "move": lambda: u.SetWindowPos(root, None, -2980, -2980, 400, 300, 0x14),
            "raise": lambda: u.SetWindowPos(root, 0, 0, 0, 0, 0, 0x13),
        }

    def show_on_screen(self, idle=30.0, limit=600.0) -> bool:
        """A small window in the screen's corner, to be clicked.  Not while
        somebody uses the PC (False when that goes on for *limit* s)."""
        if not _wait(lambda: idle_for() >= idle, limit):
            return False
        self.u.SetWindowPos(self.root, -1, 30, 30, 400, 300, 0x0040)
        self.pump(0.5)
        return self.come_to_front()

    def come_to_front(self) -> bool:
        """By a click on the host's own edge, as a user does it."""
        self.click(self.root, 350, 275)
        self.pump(0.1)
        return self.in_front()

    def click(self, hwnd, dx=30, dy=12) -> bool:
        """A real click on *hwnd*, *dx* / *dy* px into it; the mouse goes back
        to where it was.  Not where something else lies over it (False)."""
        u, rect, was = self.u, w.RECT(), w.POINT()
        u.GetWindowRect(w.HWND(hwnd), ctypes.byref(rect))
        x, y = rect.left + dx, rect.top + dy
        under = u.WindowFromPoint(w.POINT(x, y))
        tops = {self.root} | ({self.tool.hwnd} if self.hosting == "owned" else set())
        if int(u.GetAncestor(under, 2) or 0) not in tops:
            return False
        u.GetCursorPos(ctypes.byref(was))
        u.SetCursorPos(x, y)
        u.mouse_event(0x0002, 0, 0, 0, None)
        u.mouse_event(0x0004, 0, 0, 0, None)
        self.pump(0.15)
        u.SetCursorPos(was.x, was.y)
        return True

    def use_by_click(self, who):
        """The keyboard goes to *who* ("tool" or "scrcpy")."""
        if who == "tool" and self.hosting == "child":
            self.tool.ask("focus")  # (a click into a child: its host's business)
        else:
            assert self.click(getattr(self, who).hwnd, 40, 22)

    def in_front(self) -> bool:
        front = int(self.u.GetForegroundWindow() or 0)
        return front == self.root or (self.tool is not None and front == self.tool.hwnd)

    def type(self, text) -> bool:
        """Press the keys of *text* (a to z) as a keyboard does.  Only while
        the host's window (or NikShBridge's) is the active one, asked before each: else the keys
        would go into whatever the user has in front (then False)."""
        for letter in text:
            if not self.in_front():
                return False
            for up in (0, 2):
                self.u.keybd_event(ord(letter.upper()), 0, up, None)
            self.pump(0.05)
        self.pump(0.3)
        return True

    def above(self, hwnd) -> list:
        """The windows in front of *hwnd*."""
        found = []
        while len(found) < 3000:
            hwnd = int(self.u.GetWindow(hwnd, 3) or 0)
            if not hwnd:
                break
            found.append(hwnd)
        return found

    def joins(self) -> dict:
        """How often each two programs' input is joined, as Windows counts it
        (undone one by one, and made again)."""
        threads = {"host": self.u.GetWindowThreadProcessId(self.root, None),
                   "tool": self.u.GetWindowThreadProcessId(self.tool.hwnd, None)}
        if self.scrcpy is not None:
            threads["scrcpy"] = self.u.GetWindowThreadProcessId(self.scrcpy.hwnd, None)
        found = {}
        for one in threads:
            for two in threads:
                pair, count = (threads[one], threads[two]), 0
                while one != two and count < 50 and self.u.AttachThreadInput(*pair, False):
                    count += 1
                for _ in range(count):
                    self.u.AttachThreadInput(*pair, True)
                if count:
                    found[f"{one}-{two}"] = count
        return found

    def owned(self):
        """``[(class, whose, owner's program)]``: the windows of the programs
        inside that a window of another program owns."""
        names = {os.getpid(): "host"}
        threads = {}
        for label, program in (("tool", self.tool), ("scrcpy", self.scrcpy)):
            if program is not None:
                pid = w.DWORD()
                threads[label] = self.u.GetWindowThreadProcessId(program.hwnd, ctypes.byref(pid))
                names[pid.value] = label
        found = []
        for label, thread in threads.items():
            for hwnd in thread_windows(thread):
                owner = int(self.u.GetWindow(hwnd, 4) or 0)
                if not owner:
                    continue
                pid, name = w.DWORD(), ctypes.create_unicode_buffer(64)
                top = int(self.u.GetAncestor(owner, 2) or owner)
                self.u.GetWindowThreadProcessId(top, ctypes.byref(pid))
                self.u.GetClassNameW(hwnd, name, 64)
                whose = names.get(pid.value, "?")
                if whose != label:
                    found.append((name.value, label, whose))
        return sorted(found)

    def close(self):
        for program in (self.scrcpy, self.tool):
            if program is not None:
                program.end()
        self.u.DestroyWindow(self.root)
        self.pump(0.1)


def thread_windows(thread) -> list:
    found = []
    each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(lambda h, _p: found.append(int(h)) or True)
    ctypes.WinDLL("user32").EnumThreadWindows(w.DWORD(thread), each, 0)
    return found


def timed(action) -> float:
    began = time.monotonic()
    action()
    return time.monotonic() - began


# without gui/window_ties, with it, and with the input parted as well
WAYS = (("before", {"NIKSHBRIDGE_WINDOW_TIES": "0"}), ("after", {}),
        ("after, input parted", {"NIKSHBRIDGE_PART_INPUT": "1"}))


def _way(settings):
    for name in ("NIKSHBRIDGE_WINDOW_TIES", "NIKSHBRIDGE_PART_INPUT"):
        os.environ.pop(name, None)
    os.environ.update(settings)


def bench(hang=4.0):
    """Print the longest time a window thread waits in any of
    :meth:`Host.actions` while a program hangs, 1 s and 0.05 s into the hang,
    each in :data:`WAYS`."""
    def longest(hosting, who, inside, dialog, joined, after):
        host = Host(hosting)
        try:
            host.start(joined=joined)
            host.use()
            if who == "tool":
                host.tool.ask("focus")
            if dialog:
                host.tool.ask("dialog")
            host.pump(0.6)
            if not inside:
                host.back()
            getattr(host, who).ask(f"hang {hang}")
            time.sleep(after)
            took = {name: timed(action) for name, action in host.actions().items()}
            return max((seconds, name) for name, seconds in took.items())
        finally:
            host.close()

    cases = [("child", who, inside, False, joined, after)
             for joined in (True, False) for who in ("tool", "scrcpy")
             for inside in (False, True) for after in (1.0, 0.05)]
    cases += [("owned", who, inside, False, False, after) for who in ("tool", "scrcpy")
              for inside in (False, True) for after in (1.0, 0.05)]
    cases += [("child", "tool", False, True, True, after) for after in (1.0, 0.05)]
    for case in cases:
        hosting, who, inside, dialog, joined, after = case
        cells = []
        for name, settings in WAYS:
            _way(settings)
            seconds, action = longest(*case)
            cells.append(f"{name} {seconds:.2f}" + (f" ({action})" if seconds > 0.1 else ""))
        print(f"{hosting:5} | {'joined' if joined else '-     '} | {who:6} hangs | "
              f"keyboard {'inside' if inside else 'back  '} | {'dialog' if dialog else '-     '} | "
              f"{after:4} s in | " + " | ".join(cells), flush=True)
    for state in ("min", "max"):
        cells = []
        for name, settings in WAYS:
            _way(settings)
            cells.append(f"{name} {alone(state, hang):.2f}")
        print(f"NikShBridge on its own, its scrcpy hangs: {state} | " + " | ".join(cells),
              flush=True)


def alone(state, hang) -> float:
    tool, scrcpy = Program(TOOL, 0, "child"), Program(SCRCPY)
    try:
        tool.ask(f"mirror {scrcpy.hwnd}")
        tool.ask("focus")
        time.sleep(0.2)
        tool.ask("focusmirror")
        time.sleep(0.3)
        tool.ask("focus")
        time.sleep(0.6)
        scrcpy.ask(f"hang {hang}")
        time.sleep(0.8)
        return float(tool.ask("state " + state))
    finally:
        scrcpy.end()
        tool.end()


if __name__ == "__main__":
    bench()

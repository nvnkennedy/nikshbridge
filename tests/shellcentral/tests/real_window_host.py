"""A host window with NikShBridge in it, run as a program of its own by
test_real_windows.py (it opens real windows, clicks and types). It goes through
the checks and prints what it measured as one JSON line; with ``--hold`` it only
starts NikShBridge, says so, and waits to be killed.

    python tests/real_window_host.py child|owned [--hold]

SHELLCENTRAL_HOME must point at a folder of its own (the test sets it)."""

import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes as w

if os.environ.get("HOST_QT"):
    __import__(os.environ["HOST_QT"] + ".QtWidgets")
from shellcentral import embed_qt                                    # noqa: E402
from shellcentral.embed_qt import QtCore, QtWidgets, NikShBridgeHost  # noqa: E402

u = ctypes.WinDLL("user32")
k = ctypes.WinDLL("kernel32")
for name, args, result in (
        ("GetWindowRect", [w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
        ("GetClientRect", [w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
        ("ClientToScreen", [w.HWND, ctypes.POINTER(w.POINT)], w.BOOL),
        ("IsWindowVisible", [w.HWND], w.BOOL), ("IsWindow", [w.HWND], w.BOOL),
        ("GetParent", [w.HWND], w.HWND), ("GetWindow", [w.HWND, w.UINT], w.HWND),
        ("GetAncestor", [w.HWND, w.UINT], w.HWND), ("WindowFromPoint", [w.POINT], w.HWND),
        ("GetForegroundWindow", [], w.HWND), ("SetForegroundWindow", [w.HWND], w.BOOL),
        ("GetWindowLongPtrW", [w.HWND, ctypes.c_int], ctypes.c_ssize_t),
        ("GetWindowThreadProcessId", [w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD),
        ("PostMessageW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL)):
    function = getattr(u, name)
    function.argtypes, function.restype = args, result
k.OpenProcess.restype = w.HANDLE
k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
for name in ("TerminateProcess", "CloseHandle"):
    getattr(k, name).argtypes = [w.HANDLE] + ([w.UINT] if name[0] == "T" else [])
ntdll = ctypes.WinDLL("ntdll")


class _Key(ctypes.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD),
                ("extra", ctypes.c_void_p)]


class _Mouse(ctypes.Structure):
    _fields_ = [("x", w.LONG), ("y", w.LONG), ("data", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", ctypes.c_void_p)]


class _Either(ctypes.Union):
    _fields_ = [("key", _Key), ("mouse", _Mouse)]


class _Input(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _Either)]


def pid_of(handle):
    pid = w.DWORD()
    u.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return pid.value


def type_text(text, pids):
    """Real key presses, only while a window of *pids* is in front."""
    for c in text:
        if pid_of(u.GetForegroundWindow()) not in pids:
            return False
        vk = 0x0D if c == "\n" else ord(c.upper())
        for flags in (0, 2):
            event = _Input(1, _Either(key=_Key(vk, 0, flags, 0, None)))
            u.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input))
        time.sleep(0.02)
    return True


def click(x, y, pids):
    """A real click at the screen point, if a window of *pids* is there."""
    if pid_of(u.WindowFromPoint(w.POINT(x, y))) not in pids:
        return False
    before = w.POINT()
    u.GetCursorPos(ctypes.byref(before))
    u.SetCursorPos(x, y)
    for flags in (2, 4):
        event = _Input(0, _Either(mouse=_Mouse(0, 0, 0, flags, 0, None)))
        u.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input))
    time.sleep(0.05)
    u.SetCursorPos(before.x, before.y)
    return True


def rect(handle):
    r = w.RECT()
    u.GetWindowRect(handle, ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def client_rect(handle):
    r, p = w.RECT(), w.POINT(0, 0)
    u.GetClientRect(handle, ctypes.byref(r))
    u.ClientToScreen(handle, ctypes.byref(p))
    return [p.x, p.y, p.x + r.right, p.y + r.bottom]


app = QtWidgets.QApplication(sys.argv[:1])


class Window(QtWidgets.QMainWindow):
    close_asked = 0
    closing_for_real = False

    def closeEvent(self, event):
        self.close_asked += 1
        if not self.closing_for_real:
            event.ignore()


class EnterButton(QtWidgets.QPushButton):
    """A host's button that Enter presses while it has the keyboard (as some hosts'
    keyboard handling does)."""

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


def top_windows_of(pid):
    """The visible top-level windows of process *pid*."""
    found = []
    each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def look(handle, _param):
        if u.IsWindowVisible(handle) and pid_of(handle) == pid:
            found.append(handle)
        return True
    u.EnumWindows(each(look), 0)
    return found


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)


def above_host(root, own):
    """*own* is the first visible window above *root*."""
    above = u.GetWindow(root, 3)
    while above and above != own and not u.IsWindowVisible(above):
        above = u.GetWindow(above, 3)
    return above == own


def until(test, timeout=20.0):
    """How long it took for *test* to hold (s), or None."""
    begin = time.monotonic()
    while time.monotonic() - begin < timeout:
        app.processEvents()
        if test():
            return round(time.monotonic() - begin, 3)
        time.sleep(0.002)
    return None


def main(hosting, hold):
    out = {"hosting": hosting, "binding": embed_qt.BINDING}
    win = Window()
    win.setWindowTitle("NikShBridge real-window test")
    win.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)   # until it is in front
    entry = QtWidgets.QLineEdit()
    opener = EnterButton("Open a shell")
    tabs = QtWidgets.QTabWidget()
    view = NikShBridgeHost(hosting=hosting, theme="dark", autostart=False)
    tabs.addTab(view, "NikShBridge")
    tabs.addTab(QtWidgets.QLabel("another page"), "Other")
    box = QtWidgets.QWidget()
    rows = QtWidgets.QVBoxLayout(box)
    rows.addWidget(entry)
    rows.addWidget(opener)
    rows.addWidget(tabs, 1)
    win.setCentralWidget(box)
    win.resize(903, 641)
    win.move(80, 60)
    started, crashed, finished, failed = [], [], [], []
    view.started.connect(lambda: started.append(1))
    view.failed.connect(failed.append)
    view.crashed.connect(lambda code, detail: crashed.append((code, detail)))
    view.finished.connect(lambda: finished.append(1))
    win.show()
    win.raise_()
    win.activateWindow()
    entry.setFocus()
    out["dpr"] = win.devicePixelRatioF()
    pump(0.4)
    # started in the background, only a click brings it to the front
    at = client_rect(int(win.winId()))
    out["in_front"] = click(at[0] + 60, at[1] + round(20 * out["dpr"]), {os.getpid()})
    pump(0.3)
    u.SetWindowPos(w.HWND(int(win.winId())), w.HWND(-2), 0, 0, 0, 0, 0x13)
    view.start()
    out["started_s"] = until(lambda: started or failed, 90)
    if failed:
        return dict(out, failed=failed)
    client, slot, root = view.client, int(view.winId()), int(win.winId())
    own, pid = client.window, client.ready["pid"]
    out.update(pid=pid, host_pid=os.getpid())
    if hold:
        print(json.dumps(out), flush=True)
        while True:
            pump(1)
    mine = {pid, os.getpid()}

    def fits():
        return bool(u.IsWindowVisible(own)) and rect(own) == client_rect(slot)
    out["fills_s"] = until(fits)
    pump(0.5)
    out["fills"] = [rect(own), client_rect(slot)]
    out["host_kept_focus"] = (u.GetForegroundWindow() == root and entry.hasFocus()) \
        if u.GetForegroundWindow() in (root, own) else None
    out["relation"] = {"child": u.GetParent(own) == slot, "owner": u.GetWindow(own, 4) == root,
                       "tool_window": bool(u.GetWindowLongPtrW(own, -20) & 0x80),
                       "above_host": until(lambda: above_host(root, own), 2) is not None}

    # resizing to odd sizes, moving
    out["resize_s"] = []
    for size in ((1101, 703), (997, 655), (1203, 717), (903, 641)):
        win.resize(*size)
        out["resize_s"].append(until(fits, 3))
    out["move_s"] = []
    for place in ((141, 97), (33, 71), (80, 60)):
        win.move(*place)
        out["move_s"].append(until(fits, 3))
    worst = 0                            # how far behind it is while being dragged
    for step in range(60):
        win.move(80 + step * 4, 60 + step)
        pump(0.016)
        worst = max(worst, abs(rect(own)[0] - client_rect(slot)[0]))
    out["drag_lag_px"] = worst
    out["drag_end_s"] = until(fits, 3)
    win.move(80, 60)
    until(fits, 3)

    # another tab, hidden, minimized
    tabs.setCurrentIndex(1)
    out["tab_away_s"] = until(lambda: not u.IsWindowVisible(own), 3)
    tabs.setCurrentIndex(0)
    out["tab_back_s"] = until(fits, 3)
    win.hide()
    out["hide_s"] = until(lambda: not u.IsWindowVisible(own), 3)
    win.show()
    out["show_s"] = until(fits, 3)
    win.showMinimized()
    out["minimize_s"] = until(lambda: not u.IsWindowVisible(own) or rect(own)[0] < -10000, 3)
    pump(0.3)
    win.showNormal()
    out["restore_s"] = until(fits, 3)

    # the keyboard: a real click in the terminal, real keys
    u.SetForegroundWindow(root)
    session = client.open_local_terminal()
    until(lambda: client.screen_text(session).strip(), 20)
    pump(1.5)
    left, top, right, bottom = rect(own)
    spot = (left + (right - left) // 2, top + (bottom - top) * 2 // 3)

    def shows(text):
        return lambda: text in client.screen_text(session).lower()
    out["clicked"] = click(*spot, mine)
    pump(0.4)
    out["typed"] = type_text("echo first42\n", mine)
    out["typing_s"] = until(shows("first42"), 5)
    corner = entry.mapToGlobal(QtCore.QPoint(20, entry.height() // 2))
    ratio = win.devicePixelRatioF()
    screen = win.screen().geometry()
    click(round(screen.x() + (corner.x() - screen.x()) * ratio),
          round(screen.y() + (corner.y() - screen.y()) * ratio), mine)
    pump(0.4)
    type_text("host7", mine)
    out["host_typing_s"] = until(lambda: entry.text().lower() == "host7", 3)

    def on_screen(widget, x, y):
        spot = widget.mapToGlobal(QtCore.QPoint(x, y))
        return (round(screen.x() + (spot.x() - screen.x()) * ratio),
                round(screen.y() + (spot.y() - screen.y()) * ratio))

    # a host's button opens a session; Enter pressed after it goes to the new
    # session, not to the button again (a bench: four sessions in three seconds)
    opened = []
    opener.clicked.connect(lambda: opened.append(client.open_local_terminal()))
    click(*on_screen(opener, opener.width() // 2, opener.height() // 2), mine)
    until(lambda: opened and client.screen_text(opened[0]).strip(), 20)
    pump(1.5)
    for _ in range(3):
        type_text("\n", mine)
        pump(0.4)
    out["enter_opens"] = len(opened)
    for extra in opened:                 # (the checks below work in the first session)
        client.close_session(extra)
    client.activate(session)
    pump(0.8)

    # a dialog of NikShBridge's stays in front when the host's window is clicked
    before = set(top_windows_of(pid))
    client.new_session_dialog()
    until(lambda: set(top_windows_of(pid)) - before - {own}, 10)
    dialogs = list(set(top_windows_of(pid)) - before - {own})
    if dialogs:
        dlg = dialogs[0]
        left_d, top_d, right_d, bottom_d = rect(dlg)
        middle = ((left_d + right_d) // 2, (top_d + bottom_d) // 2)
        click(*on_screen(entry, 20, entry.height() // 2), mine)
        pump(0.6)
        out["dialog_in_front_after_host_click"] = pid_of(u.WindowFromPoint(w.POINT(*middle))) == pid
        out["dialog_owner_root"] = u.GetAncestor(u.GetWindow(dlg, 4), 2) == root
        out["dialog_raw"] = {"dlg": dlg, "owner": u.GetWindow(dlg, 4), "root": root, "own": own,
                             "front": u.GetForegroundWindow()}
        u.PostMessageW(dlg, 0x0010, 0, 0)                      # WM_CLOSE
        until(lambda: not u.IsWindowVisible(dlg), 5)
    else:
        out["dialog_in_front_after_host_click"] = None

    # the host hangs: does what is typed still reach NikShBridge?
    click(*spot, mine)
    pump(0.4)
    seen = {}

    def while_hung():
        time.sleep(0.3)
        seen["typed"] = type_text("echo second43", mine)
        begin = time.monotonic()
        while time.monotonic() - begin < 2.5:
            if shows("second43")():
                seen["reached_s"] = round(time.monotonic() - begin, 3)
                return
            time.sleep(0.02)
        seen["reached_s"] = None
    thread = threading.Thread(target=while_hung)
    thread.start()
    time.sleep(4.0)                      # the GUI thread, hung
    thread.join()
    out["host_hung"] = seen
    pump(0.5)
    out["after_hang_s"] = until(fits, 5)

    # NikShBridge hangs: does the host still take input and repaint?
    handle = k.OpenProcess(0x0800 | 0x0001, False, pid)    # suspend/resume, terminate
    entry.clear()
    ntdll.NtSuspendProcess(w.HANDLE(handle))
    try:
        begin = time.monotonic()
        point = (round(screen.x() + (corner.x() - screen.x()) * ratio),
                 round(screen.y() + (corner.y() - screen.y()) * ratio))
        done = {}

        def poke():
            done["click"] = click(*point, mine)
            time.sleep(0.3)
            done["typed"] = type_text("alive8", mine)

        def rescue():                    # a host frozen by it would never resume it
            time.sleep(4.0)
            ntdll.NtResumeProcess(w.HANDLE(handle))
        poker = threading.Thread(target=poke)
        poker.start()
        threading.Thread(target=rescue, daemon=True).start()
        until(lambda: entry.text().lower() == "alive8", 8)
        out["guest_hung_host_typing_s"] = round(time.monotonic() - begin, 3)
        win.move(100, 80)
        pump(0.1)
        poker.join()
    finally:
        pass                             # (rescue resumes it)
    time.sleep(max(0.0, 4.2 - (time.monotonic() - begin)))
    out["after_guest_hang_s"] = until(fits, 5)

    if hosting == "owned":
        # in the stack: from its window to the host's, ours must not stay covered
        covered, longest = None, 0.0
        for _ in range(5):
            click(*spot, mine)
            pump(0.3)
            click(*point, mine)
            begin = time.monotonic()
            while time.monotonic() - begin < 0.4:
                app.processEvents()
                now = time.monotonic()
                if pid_of(u.WindowFromPoint(w.POINT(*spot))) == os.getpid():
                    covered = covered or now
                    longest = max(longest, now - covered)
                else:
                    covered = None
        out["covered_longest_ms"] = round(longest * 1000, 1)
        out["above_after_clicks"] = pid_of(u.WindowFromPoint(w.POINT(*spot))) == pid
        # a dialog of the host's that blocks its window
        dialog = QtWidgets.QDialog(win)
        dialog.setModal(True)
        dialog.resize(300, 200)
        dialog.show()
        pump(0.4)
        dialog_spot = ((left + right) // 2, (top + bottom) // 2)
        dialog.move(round(dialog_spot[0] / ratio) - 150, round(dialog_spot[1] / ratio) - 100)
        pump(0.4)
        out["dialog"] = {
            "on_top": u.GetAncestor(u.WindowFromPoint(w.POINT(*dialog_spot)), 2)
            == int(dialog.winId()), "blocks_ours": not u.IsWindowEnabled(own)}
        dialog.close()
        out["dialog"]["released"] = until(lambda: u.IsWindowEnabled(own), 3) is not None
        click(*[v + 20 for v in spot], mine)
        pump(0.4)
        if u.GetForegroundWindow() == own:
            u.PostMessageW(own, 0x0112, 0xF060, 0)             # what Alt+F4 becomes
            out["alt_f4_reaches_host"] = until(lambda: win.close_asked, 3) is not None
            out["alive_after_alt_f4"] = client.is_running

    # NikShBridge dies
    k.TerminateProcess(handle, 0xC0000005)
    k.CloseHandle(handle)
    out["crashed_s"] = until(lambda: crashed and finished, 10)
    out["crashed"] = crashed[:1]
    out["page_shown"] = view._page is not None and view._page.isVisible()
    entry.setText("host alive")
    out["host_alive"] = entry.text() == "host alive"
    view.restart()
    out["restart_s"] = until(lambda: len(started) == 2, 60)
    again = view.client
    out["again_fits_s"] = until(lambda: rect(again.window) == client_rect(slot), 5)
    out["again_pid"] = again.ready["pid"]
    win.closing_for_real = True
    win.close()
    win.deleteLater()                    # the widget goes with NikShBridge in it
    code = None
    begin = time.monotonic()
    while code is None and time.monotonic() - begin < 20:
        app.processEvents()
        app.sendPostedEvents(None, 52)   # DeferredDelete
        code = again.process.poll()
        time.sleep(0.01)
    out["ended_with_widget"] = [code, round(time.monotonic() - begin, 3)]
    out["crashes_in_all"] = len(crashed)
    return out


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1], "--hold" in sys.argv)), flush=True)

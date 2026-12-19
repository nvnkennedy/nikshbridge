"""NikShBridgeHost on a real Windows desktop, both hosting ways, at 100 % and 125 %.

Opt-in (it opens windows, moves the mouse, types and takes the keyboard for a few
seconds each): set SHELLCENTRAL_REAL_WINDOWS=1 and leave the PC alone meanwhile.
SHELLCENTRAL_REAL_WINDOWS_OUT=<file> keeps the numbers as JSON lines."""

import ctypes
import json
import os
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pytestmark = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("SHELLCENTRAL_REAL_WINDOWS") != "1",
    reason="opens real windows: set SHELLCENTRAL_REAL_WINDOWS=1 on a Windows desktop")

WAYS = [(hosting, scale) for hosting in ("child", "owned") for scale in (100, 125)]


def _env(tmp_path, scale):
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)
    env["PYTHONPATH"] = ROOT
    env["SHELLCENTRAL_HOME"] = str(tmp_path / "state")
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    # the same pixels whatever this display is set to: Qt's own scaling off, then
    # the one asked for
    env["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    env["QT_FONT_DPI"] = "96"
    env["QT_SCALE_FACTOR"] = str(scale / 100)
    from pc_adb import no_adb_of_this_pc
    return no_adb_of_this_pc(env, tmp_path)


def _run(tmp_path, hosting, scale, *more):
    return subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "tests", "real_window_host.py"), hosting, *more],
        env=_env(tmp_path, scale), cwd=ROOT, stdout=subprocess.PIPE, text=True)


def _alive(pid):
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if not handle:
        return False
    waiting = kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102
    kernel32.CloseHandle(ctypes.c_void_p(handle))
    return waiting


@pytest.mark.parametrize("hosting,scale", WAYS)
def test_a_host_window(tmp_path, hosting, scale):
    host = _run(tmp_path, hosting, scale)
    out, _ = host.communicate(timeout=240)
    seen = json.loads(out.strip().splitlines()[-1])
    target = os.environ.get("SHELLCENTRAL_REAL_WINDOWS_OUT")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(seen, scale=scale)) + "\n")
    assert host.returncode == 0 and "failed" not in seen, seen
    assert seen["dpr"] == scale / 100
    assert seen["fills"][0] == seen["fills"][1]
    for key in ("fills_s", "drag_end_s", "tab_away_s", "tab_back_s", "hide_s", "show_s",
                "minimize_s", "restore_s", "typing_s", "host_typing_s", "after_hang_s",
                "after_guest_hang_s", "crashed_s", "restart_s", "again_fits_s"):
        assert seen[key] is not None, (key, seen)
    assert None not in seen["resize_s"] + seen["move_s"], seen
    assert seen["in_front"] and seen["host_kept_focus"] is True, seen
    assert seen["enter_opens"] == 1, seen          # Enter after a host's open: no second
    assert seen["dialog_in_front_after_host_click"] is True, seen   # (above the host's window)
    relation = seen["relation"]
    assert relation["child"] is (hosting == "child")
    if hosting == "owned":
        # (no owner: its thread would wait for ours, see control.OwnedWindow)
        assert relation["tool_window"] and relation["above_host"] and not relation["owner"]
        assert seen["above_after_clicks"] and seen["covered_longest_ms"] < 100, seen
        assert seen["dialog"] == {"on_top": True, "blocks_ours": True, "released": True}
        assert seen["host_hung"]["reached_s"] is not None, seen
        assert seen["guest_hung_host_typing_s"] < 2.5, seen
        assert seen.get("alt_f4_reaches_host", True) and seen.get("alive_after_alt_f4", True)
    assert seen["crashed"][0][0] == -1073741819 and "access violation" in seen["crashed"][0][1]
    assert seen["page_shown"] and seen["host_alive"] and seen["crashes_in_all"] == 1
    assert seen["ended_with_widget"][0] is not None, seen
    assert not _alive(seen["pid"]) and not _alive(seen["again_pid"])


def test_a_frameless_window_goes_where_the_host_puts_it(tmp_path):
    from ctypes import wintypes
    from shellcentral.embed_client import NikShBridgeProcess
    user32 = ctypes.WinDLL("user32")
    # real pixels, not those Windows tells a program that knows of no scaling
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    before = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    gui = NikShBridgeProcess.launch(frameless=True, env=_env(tmp_path, 125), cwd=ROOT)
    try:
        window = wintypes.HWND(gui.window)
        assert gui.ready["hosting"] == "frameless" and not user32.IsWindowVisible(window)
        wanted = (123, 77, 1003, 701)
        gui.set_geometry(*wanted)
        gui.set_visible(True)
        rect, begin = wintypes.RECT(), time.monotonic()
        while time.monotonic() - begin < 5:
            user32.GetWindowRect(window, ctypes.byref(rect))
            found = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
            if found == wanted and user32.IsWindowVisible(window):
                break
            time.sleep(0.02)
        assert found == wanted and user32.IsWindowVisible(window)
        assert user32.GetWindowLongW(window, -20) & 0x80           # no taskbar button
    finally:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(before))
        assert gui.close(wait=1) == 0


@pytest.mark.parametrize("hosting,scale", WAYS)
def test_killing_the_host_leaves_no_process(tmp_path, hosting, scale):
    host = _run(tmp_path, hosting, scale, "--hold")
    seen = json.loads(host.stdout.readline())
    assert _alive(seen["pid"])
    time.sleep(1.0)
    os.kill(seen["host_pid"], 9)                # this host, by its own id
    host.wait(20)
    begin = time.monotonic()
    while _alive(seen["pid"]) and time.monotonic() - begin < 20:
        time.sleep(0.05)
    assert not _alive(seen["pid"]), seen
    target = os.environ.get("SHELLCENTRAL_REAL_WINDOWS_OUT")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"killed_host": hosting, "scale": scale,
                                 "gone_s": round(time.monotonic() - begin, 2)}) + "\n")


def test_a_program_asked_to_close_for_its_port_closes():
    """port_holder.ask_to_close: the program's own windows get a close message, as
    its close button sends (a Tk window stands in for a terminal program)."""
    from shellcentral.gui import port_holder
    child = subprocess.Popen(                # (the interpreter itself, not a venv's launcher)
        [getattr(sys, "_base_executable", sys.executable), "-c",
         "import tkinter; root = tkinter.Tk(); root.title('holder');"
         " root.after(300, lambda: print('ready', flush=True)); root.mainloop()"],
        stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        assert port_holder.ask_to_close(child.pid) >= 1
        child.wait(10)
        assert not port_holder.is_running(child.pid)
    finally:
        if child.poll() is None:
            child.kill()


def test_the_dark_title_bar_is_set_on_a_real_window():
    """title_bars.set_dark on a real dialog (Black theme: dark, White: light)."""
    code = ("import sys; from PySide6.QtWidgets import QApplication, QDialog; "
            "from shellcentral.gui import title_bars; app = QApplication(sys.argv[:1]); "
            "d = QDialog(); d.show(); app.processEvents(); "
            "print(title_bars.set_dark(int(d.winId()), True), "
            "title_bars.set_dark(int(d.winId()), False), flush=True)")
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)
    env["PYTHONPATH"] = ROOT
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == ["True", "True"], out.stdout + out.stderr

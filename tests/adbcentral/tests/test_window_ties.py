"""The hidden ties that let one program freeze another (gui/window_ties).

Windows makes the hidden IME window of a program's thread an owned window of
the program around it once the keyboard was inside, and waits for every owned
window at a minimise, maximise, restore or raise.  A scrcpy that hung froze
NikShBridge and its host that way, and an NikShBridge that hung its host.

The rules are tested on pretended windows everywhere.  No test of those can
change a real window: what changes one is replaced (see ``recorded``).  What
Windows really does, and that the keys still arrive, is tested with real
windows only with ``NIKSHBRIDGE_REAL_SCREEN=1``.
"""
import os
import threading
import time
import types

import pytest

pytest.importorskip("PySide6")

from adbcentral.gui import embedding, scrcpy_watch, window_ties  # noqa: E402

HOST, TOOL, SCRCPY, OTHER = 1, 2, 3, 9  # threads
PIDS = {HOST: 111, TOOL: os.getpid(), SCRCPY: 333, OTHER: 999}


class _Win:
    def __init__(self, thread, name="", owner=0, parent=0):
        self.thread, self.name, self.owner, self.parent = thread, name, owner, parent
        self.iconic, self.visible, self.cloaked = False, True, False


class _Windows:
    """The calls window_ties makes.  10 the host's window, 20 NikShBridge's
    in it, 30 scrcpy's in that, 90 another program's, with a dialog and an IME
    window."""

    import ctypes
    from ctypes import wintypes as w

    each = staticmethod(lambda look: look)

    class ThreadInfo(ctypes.Structure):
        import ctypes as _c
        from ctypes import wintypes as _w

        _fields_ = [("cbSize", _w.DWORD), ("hwndActive", _c.c_void_p)]

    def __init__(self):
        self.win = {
            90: _Win(OTHER), 91: _Win(OTHER, "IME", owner=90), 92: _Win(OTHER, "#32770", owner=90),
            10: _Win(HOST), 20: _Win(TOOL, parent=10), 30: _Win(SCRCPY, parent=20),
            11: _Win(HOST, "IME", owner=10), 21: _Win(TOOL, "IME", owner=10),
            31: _Win(SCRCPY, "IME", owner=20), 32: _Win(SCRCPY, "MSCTFIME UI", owner=31)}
        self.order = []  # the dialogs, back to front, as they were put to the front
        self.hung, self.shown = set(), []
        # how often each pair of threads is joined, as Windows counts it
        self.joins = {(SCRCPY, TOOL): 1, (TOOL, HOST): 1}
        self.active = 10  # the active window, of whatever program
        self.threads = {HOST, TOOL, SCRCPY, OTHER}
        self.kernel = types.SimpleNamespace(
            OpenThread=lambda _r, _i, t: t if t in self.threads else 0,
            GetProcessIdOfThread=lambda t: PIDS[t], CloseHandle=lambda h: 1,
            GetExitCodeThread=lambda t, at: setattr(at._obj, "value", 259) or 1)
        self.dwm = types.SimpleNamespace(DwmSetWindowAttribute=self._cloak)

    def _changes(self, h):
        assert PIDS[self.win[h].thread] in (os.getpid(), 333), "another program's window"

    def _cloak(self, h, what, at, _size):
        assert what == 13 and self.win[h].thread == TOOL
        self.win[h].cloaked = bool(at._obj.value)
        return 0

    def queue(self, thread):
        found, more = {thread}, True
        while more:
            more = False
            for pair, count in self.joins.items():
                if count and len(found & set(pair)) == 1:
                    found |= set(pair)
                    more = True
        return found

    def IsWindow(self, h):
        return h in self.win

    def IsWindowVisible(self, h):
        return self.win[h].visible

    def IsIconic(self, h):
        return self.win[h].iconic

    def GetWindow(self, h, how):
        assert how == 4
        return self.win[h].owner

    def GetAncestor(self, h, _how):
        while self.win[h].parent:
            h = self.win[h].parent
        return h

    def GetClassNameW(self, h, into, _size):
        into.value = self.win[h].name

    def GetWindowThreadProcessId(self, h, at):
        if h not in self.win:
            return 0
        if at is not None:
            at._obj.value = PIDS[self.win[h].thread]
        return self.win[h].thread

    def EnumThreadWindows(self, thread, look, param):
        for h, win in list(self.win.items()):
            if thread in (0, win.thread) and not win.parent:  # (0: everybody's)
                look(h, param)

    def GetGUIThreadInfo(self, thread, at):
        mine = self.active in self.win and self.win[self.active].thread in self.queue(thread)
        at._obj.hwndActive = self.active if mine else 0
        return 1

    def SetWindowLongPtrW(self, h, index, value):
        assert index == -8
        self._changes(h)
        win, owner = self.win[h], self.win[h].owner
        for other, step in ((owner, -1), (value, 1)):
            if other and self.win[other].thread != win.thread:
                pair = (win.thread, self.win[other].thread)
                self.joins[pair] = max(0, self.joins.get(pair, 0) + step)
        win.owner = value

    def AttachThreadInput(self, thread, other, on):
        pair = (thread, other)
        if not on and not self.joins.get(pair):
            return 0
        self.joins[pair] = self.joins.get(pair, 0) + (1 if on else -1)
        return 1

    def GetWindowLongPtrW(self, _h, _index):
        return 0

    def SetWindowPos(self, h, _after, *rest):
        assert rest[-1] & 0x4000, "another thread's window: never waited for"
        self._changes(h)
        self.order.append(h)

    def ShowWindowAsync(self, h, how):
        self._changes(h)
        self.win[h].visible = how != 0

    def SendMessageTimeoutW(self, h, *_rest):
        assert not window_ties._QUEUES._is_owned(), "asked while the queues are held"
        return 0 if self.win[h].thread in self.hung else 1


@pytest.fixture
def windows(monkeypatch):
    made = _Windows()
    monkeypatch.setattr(window_ties.Ties, "PART_S", 0.0)
    monkeypatch.setattr(window_ties, "_api", lambda: made)
    monkeypatch.setattr(window_ties, "_held", None)
    monkeypatch.setattr(scrcpy_watch, "windows", lambda: [30])
    monkeypatch.setattr(scrcpy_watch, "processes", lambda: {333})
    monkeypatch.setattr(scrcpy_watch, "recording", lambda: False)
    return made


def _keeper(**more):
    return window_ties.Ties(20, **dict({"area": 10, "dialogs": True}, **more))


def _dialog(windows, hwnd, owner=10):
    """As own_by gives it its owner."""
    windows.win[hwnd] = _Win(TOOL, "Qt6QWindowIcon")
    windows.SetWindowLongPtrW(hwnd, -8, owner)


# ---- never another program's window ----------------------------------------------------
@pytest.mark.skipif(os.name != "nt", reason="Windows' own windows")
def test_with_a_handle_that_is_none_no_window_of_this_pc_is_changed(monkeypatch):
    """Off screen a window's handle is a small number: its thread is 0, and
    Windows takes 0 for every thread.  The IME windows and dialogs of all other
    programs lost their owners."""
    real, changed = window_ties._api(), []

    class Recorder:
        """Windows, read only: what would change something is written down."""

        def __getattr__(self, name):
            return getattr(real, name)

        dwm = types.SimpleNamespace(
            DwmSetWindowAttribute=lambda *a: changed.append(("cloak", a[0])) or 0)

    for name in ("SetWindowLongPtrW", "SetWindowPos", "ShowWindowAsync", "AttachThreadInput"):
        setattr(Recorder, name,
                lambda _self, *a, _name=name: changed.append((_name, a[0])) or 0)
    recorder = Recorder()
    monkeypatch.setattr(window_ties, "_api", lambda: recorder)
    monkeypatch.setattr(window_ties.Ties, "PART_S", 0.0)
    for hwnd in (0, 1, 0x7FFFFFF0):
        assert window_ties._thread(hwnd) == 0
        keeper = window_ties.Ties(hwnd, area=1, dialogs=True, parting=True)
        for _ in range(3):
            keeper.look()
    assert window_ties.ties(0) == [] and changed == []
    # ... nor by any other way to the one that changes an owner
    foreign = []
    real.EnumWindows(real.each(lambda h, _p: foreign.append(h) or True), 0)
    foreign = [h for h in foreign if window_ties._process(h) not in (0, os.getpid())]
    assert foreign
    for hwnd in foreign:
        assert window_ties._set_owner(hwnd, 0) is False
        assert window_ties._let_go(window_ties.Tie(hwnd, foreign[0], True)) is False
        assert window_ties.give_owner(hwnd, foreign[0]) is False
    assert changed == []


def test_it_does_not_start_without_a_real_window(qapp, monkeypatch):
    from PySide6.QtWidgets import QWidget

    monkeypatch.setattr(window_ties.Ties, "start", lambda self: pytest.fail("it started"))
    monkeypatch.setattr(embedding, "_ACTIVE", embedding.EmbedOptions(parent=10))
    window = QWidget()
    if qapp.platformName() != "windows":
        assert window_ties.start(window) is None
    if os.name == "nt":  # Qt's Windows platform, and still no window of ours
        from PySide6.QtGui import QGuiApplication

        on_screen = qapp.platformName() == "windows"  # then the window is a real one
        monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "windows"))
        if not on_screen:
            assert window_ties.start(window) is None
        desktop = window_ties._api()
        desktop.GetDesktopWindow.restype = desktop.w.HWND
        hwnd = int(desktop.GetDesktopWindow())
        monkeypatch.setattr(window, "winId", lambda: hwnd, raising=False)
        assert window_ties.start(window) is None
    window.deleteLater()


def test_only_our_windows_and_a_watched_scrcpys_are_freed(windows, monkeypatch):
    _keeper().look()
    assert windows.win[21].owner == 0 and windows.win[31].owner == 0
    assert windows.win[91].owner == windows.win[92].owner == 90
    # a scrcpy that is nobody's any more (its process is not watched)
    windows.win[31].owner = 20
    monkeypatch.setattr(scrcpy_watch, "processes", lambda: set())
    _keeper().look()
    assert windows.win[31].owner == 20


def test_a_window_handle_used_again_is_not_scrcpys(monkeypatch):
    entry = types.SimpleNamespace(hwnd=30, pid=333, limit=None)
    monkeypatch.setattr(scrcpy_watch, "_entries", [entry])
    monkeypatch.setattr(scrcpy_watch, "window_process", lambda hwnd: 333)
    assert scrcpy_watch.windows() == [30] and scrcpy_watch.processes() == {333}
    monkeypatch.setattr(scrcpy_watch, "window_process", lambda hwnd: 999)
    assert scrcpy_watch.windows() == [] and scrcpy_watch.processes() == set()


# ---- when it runs -------------------------------------------------------------------------
def test_the_switches():
    on = embedding.parse([])
    assert window_ties.wanted(on, {}) and not window_ties.wanted(on, {"NIKSHBRIDGE_WINDOW_TIES": "0"})
    assert not window_ties.wanted(embedding.parse(["--window-ties", "off"]), {})
    assert window_ties.parting({}) is False
    assert window_ties.parting({"NIKSHBRIDGE_PART_INPUT": "1"}) is True


def test_on_its_own_it_runs_only_while_a_scrcpy_is_inside(windows, monkeypatch):
    inside = []
    monkeypatch.setattr(scrcpy_watch, "windows", lambda: list(inside))
    monkeypatch.setattr(window_ties.Ties, "EVERY_S", 0.01)
    monkeypatch.setattr(window_ties.Ties, "IDLE_S", 0.1)
    keeper = window_ties.Ties(20)

    def soon(done):
        end = time.monotonic() + 5
        while not done() and time.monotonic() < end:
            time.sleep(0.01)
        return done()

    assert not keeper.running
    inside.append(30)
    keeper.start()
    time.sleep(0.3)
    assert keeper.running
    inside.clear()
    assert soon(lambda: not keeper.running)
    inside.append(30)
    keeper.start()
    assert keeper.running
    keeper.close()


# ---- the hidden windows ---------------------------------------------------------------------
def test_the_hidden_windows_belong_to_nobody_else(windows):
    keeper = _keeper()
    keeper.look()
    assert windows.win[21].owner == 0 and windows.win[31].owner == 0
    assert windows.win[11].owner == 10  # the host's own is the host's
    assert windows.win[32].owner == 31  # it belongs to a window of its own thread
    assert keeper.freed == 2
    # the keyboard goes in again: Windows ties it again, the next look unties
    windows.win[21].owner = 10
    keeper.look()
    assert windows.win[21].owner == 0


def test_on_its_own_a_scrcpy_is_untied_from_adbcentral(windows):
    windows.win[20].parent, windows.win[21].owner = 0, 20
    window_ties.Ties(20).look()
    assert windows.win[31].owner == 0
    assert windows.win[21].owner == 20  # its own window's: nobody waits for another


@pytest.mark.parametrize("active", [10, 90], ids=["keyboard here", "keyboard elsewhere"])
@pytest.mark.parametrize("tool, scrcpy", [(1, 1), (0, 1), (3, 2), (0, 0)])
def test_the_queues_stay_as_joined_as_they_were(windows, active, tool, scrcpy):
    """With an owner Windows takes a join away, somebody else's too: keys for
    scrcpy went to NikShBridge."""
    windows.active = active
    windows.joins = {(TOOL, HOST): tool, (SCRCPY, TOOL): scrcpy}
    before = dict(windows.joins)
    _keeper().look()
    assert windows.win[21].owner == windows.win[31].owner == 0
    assert windows.joins == before


def test_while_the_windows_thread_changes_the_queues_nothing_else_does(windows, monkeypatch):
    held, leave = threading.Event(), threading.Event()

    def focus():
        with window_ties.joining(), window_ties.joining():  # (a focus change within one)
            held.set()
            leave.wait(10)

    thread = threading.Thread(target=focus)
    thread.start()
    try:
        assert held.wait(5)
        keeper = _keeper()
        keeper.look()
        assert windows.win[21].owner == 10  # next time
        # it hangs in there: the host must not hang with it
        monkeypatch.setattr(window_ties, "_HELD_S", 0.0)
        keeper.look()
        assert windows.win[21].owner == 0
    finally:
        leave.set()
        thread.join(5)


# ---- parting the input (off unless asked for) -------------------------------------------------
def test_the_input_is_left_alone_unless_asked_for(windows):
    windows.hung = {TOOL, SCRCPY}
    keeper, before = _keeper(), dict(windows.joins)
    for _ in range(3):
        keeper.look()
    assert windows.joins == before and keeper.parted == {}


@pytest.mark.parametrize("active", [10, 90], ids=["keyboard here", "keyboard elsewhere"])
@pytest.mark.parametrize("who", [SCRCPY, TOOL])
def test_the_input_of_one_that_hangs_is_its_own_until_it_answers(windows, who, active):
    windows.active = active
    windows.joins = {(SCRCPY, TOOL): 2, (TOOL, HOST): 1, (HOST, TOOL): 1}
    keeper, before = _keeper(parting=True), dict(windows.joins)
    keeper.look()
    assert windows.joins == before
    windows.hung.add(who)
    keeper.look()
    assert HOST not in windows.queue(who)
    keeper.look()
    windows.hung.clear()
    keeper.look()
    assert windows.joins == before and keeper.parted == {}


def test_one_that_is_only_busy_keeps_the_keyboard(windows, monkeypatch):
    """Keys typed while it opens a tab would go to the host."""
    monkeypatch.setattr(window_ties.Ties, "PART_S", 0.4)
    _dialog(windows, 25)
    keeper, before = _keeper(parting=True), dict(windows.joins)
    windows.hung.add(TOOL)
    keeper.look()
    assert windows.win[25].owner == 0  # (a dialog is let go at once: nobody notices)
    assert HOST in windows.queue(TOOL) and not keeper.parted
    windows.hung.clear()
    keeper.look()
    assert windows.win[25].owner == 10 and windows.joins == before


def test_a_parted_scrcpy_that_is_watched_anew_is_joined_again(windows, monkeypatch):
    """Its panel unwatches it and watches it again (MirrorPanel._watch_child):
    it had not ended."""
    keeper, before = _keeper(parting=True), dict(windows.joins)
    windows.hung.add(SCRCPY)
    keeper.look()
    assert SCRCPY in keeper.parted
    monkeypatch.setattr(scrcpy_watch, "windows", lambda: [])
    keeper.look()
    assert SCRCPY in keeper.parted  # not listed, and still silent
    windows.hung.clear()
    keeper.look()
    assert keeper.parted == {} and windows.joins == before


def test_a_parted_scrcpy_that_has_ended_is_forgotten(windows, monkeypatch):
    keeper = _keeper(parting=True)
    windows.hung.add(SCRCPY)
    keeper.look()
    monkeypatch.setattr(scrcpy_watch, "windows", lambda: [])
    windows.threads.discard(SCRCPY)
    keeper.look()
    assert keeper.parted == {} and not windows.joins[(SCRCPY, TOOL)]


# ---- the dialogs ------------------------------------------------------------------------------
def test_dialogs_are_the_hosts_only_while_nikshbridge_answers(windows):
    _dialog(windows, 25)
    windows.win[26] = _Win(TOOL, "Qt6QWindowIcon", owner=25)  # a menu of it
    keeper, before = _keeper(), dict(windows.joins)
    keeper.look()
    assert windows.win[25].owner == 10
    windows.hung.add(TOOL)
    keeper.look()
    assert windows.win[25].owner == 0 and windows.win[26].owner == 25
    keeper.look()
    windows.hung.clear()
    keeper.look()
    assert windows.win[25].owner == 10 and windows.order == [25]  # in front of the host
    assert windows.joins == before


def test_two_dialogs_keep_their_order(windows):
    _dialog(windows, 25)  # (Windows lists the frontmost first)
    _dialog(windows, 27)
    keeper = _keeper()
    windows.hung.add(TOOL)
    keeper.look()
    windows.hung.clear()
    keeper.look()
    assert windows.order == [27, 25]  # 25 last: in front again


def test_a_host_restored_during_the_stall_gets_its_dialog_back(windows):
    """The dialog stayed invisible: a modal one, and NikShBridge looked dead."""
    _dialog(windows, 25)
    windows.win[10].iconic, windows.win[25].visible = True, False  # the host minimised
    keeper = _keeper()
    windows.hung.add(TOOL)
    keeper.look()
    windows.win[10].iconic = False  # restored: Windows shows only what it owns
    keeper.look()
    windows.hung.clear()
    keeper.look()
    assert windows.win[25].visible and windows.win[25].owner == 10


def test_a_dialog_of_that_dialog_comes_back_too(windows):
    """A message box over Settings belongs to a window of our own thread: it
    was never let go, and stayed hidden.  It is modal: we looked dead."""
    _dialog(windows, 25)
    windows.win[26] = _Win(TOOL, "Qt6QWindowIcon", owner=25)
    windows.win[27] = _Win(TOOL, "#32770", owner=26)  # ... and one of that one
    windows.win[10].iconic = True
    for hwnd in (25, 26, 27):
        windows.win[hwnd].visible = False
    keeper = _keeper()
    windows.hung.add(TOOL)
    keeper.look()
    windows.win[10].iconic = False
    windows.hung.clear()
    keeper.look()
    assert all(windows.win[hwnd].visible for hwnd in (25, 26, 27))


def test_a_dialog_of_a_dialog_goes_with_a_host_minimised_during_the_stall(windows):
    _dialog(windows, 25)
    windows.win[26] = _Win(TOOL, "Qt6QWindowIcon", owner=25)
    keeper = _keeper()
    windows.hung.add(TOOL)
    keeper.look()
    windows.win[10].iconic = True
    keeper.look()
    assert windows.win[25].cloaked and windows.win[26].cloaked
    windows.win[10].iconic = False
    windows.hung.clear()
    keeper.look()
    assert not windows.win[25].cloaked and not windows.win[26].cloaked


def test_what_the_program_itself_has_hidden_is_not_shown(qapp, windows, monkeypatch):
    """Windows cannot say who hid a window; Qt knows what it wants shown."""
    from PySide6.QtWidgets import QWidget

    wanted, hidden = QWidget(), QWidget()
    monkeypatch.setattr(wanted, "isVisible", lambda: True, raising=False)
    monkeypatch.setattr(QWidget, "find", staticmethod({25: wanted, 26: hidden}.get))
    shown = []
    monkeypatch.setattr(window_ties, "_show", shown.append)
    window_ties._show_wanted([25, 26, 27])  # (27: not Qt's, a file dialog of Windows)
    assert shown == [25, 27]


def test_a_dialog_that_was_hidden_by_itself_stays_hidden(windows):
    _dialog(windows, 25)
    windows.win[25].visible = False
    keeper = _keeper()
    windows.hung.add(TOOL)
    keeper.look()
    windows.hung.clear()
    keeper.look()
    assert not windows.win[25].visible and windows.win[25].owner == 10


def test_a_host_minimised_during_the_stall_takes_its_dialog_along(windows):
    _dialog(windows, 25)
    keeper = _keeper()
    windows.hung.add(TOOL)
    keeper.look()
    assert not windows.win[25].cloaked
    windows.win[10].iconic = True
    keeper.look()
    assert windows.win[25].cloaked  # (works while it hangs)
    windows.hung.clear()
    keeper.look()
    assert windows.win[25].cloaked and windows.win[25].owner == 0  # the host is still away
    windows.win[10].iconic = False
    keeper.look()
    assert not windows.win[25].cloaked and windows.win[25].owner == 10


def test_a_dialog_or_a_host_that_has_gone_meanwhile_is_left_alone(windows):
    _dialog(windows, 25)
    _dialog(windows, 27)
    keeper = _keeper()
    windows.hung.add(TOOL)
    keeper.look()
    del windows.win[25]
    windows.win[27].owner = 20  # (Qt gave it another one)
    windows.hung.clear()
    keeper.look()
    assert windows.win[27].owner == 20 and keeper.lent == {}


# ---- left behind -------------------------------------------------------------------------------
@pytest.mark.parametrize("own_window_gone", [True, False])
@pytest.mark.parametrize("recording, limit", [(False, 8.0), (True, 30.0)])
def test_one_that_hangs_without_its_host_ends(windows, monkeypatch, recording, limit,
                                              own_window_gone):
    ended = []
    monkeypatch.setattr(scrcpy_watch, "recording", lambda: recording)
    monkeypatch.setattr(scrcpy_watch, "windows", lambda: [])
    keeper = _keeper(orphaned=lambda: ended.append(1))
    for hwnd in (20, 21, 30, 31, 32) if own_window_gone else (30, 31, 32):
        del windows.win[hwnd]
    monkeypatch.setattr(window_ties.Ties, "EVERY_S", 1.0)  # (a look a second)
    for _ in range(int(limit) + 2):
        keeper.look()
    assert ended == []  # the host is there: the hang may pass
    if own_window_gone:
        del windows.win[10]
    else:
        windows.win[20].parent = windows.win[21].owner = 0
        del windows.win[10], windows.win[11]
    for _ in range(3 * int(limit)):
        keeper.beat()
        keeper.look()
    assert ended == []  # it lives, and is closing
    # the PC sleeps for an hour in between: no look was silent meanwhile
    clock = time.monotonic
    monkeypatch.setattr(window_ties.time, "monotonic", lambda: clock() + 3600)
    for _ in range(int(limit) - 1):
        keeper.look()
    assert ended == []
    keeper.look()
    assert ended == [1]


def test_two_short_collisions_far_apart_are_no_hang(windows, monkeypatch):
    """The first one's time was kept, and the second counted as one that had
    lasted ever since."""
    now = [100.0]
    monkeypatch.setattr(window_ties.time, "monotonic", lambda: now[0])
    held, leave = threading.Event(), threading.Event()

    def focus():
        with window_ties.joining():
            held.set()
            leave.wait(10)

    thread = threading.Thread(target=focus)
    thread.start()
    try:
        assert held.wait(5)
        with window_ties._changing() as may:
            assert not may
        now[0] += 30  # (nothing to change in between: nobody looked)
        with window_ties._changing() as may:
            assert not may
        for _ in range(6):  # one that does last
            now[0] += 0.1
            with window_ties._changing() as may:
                pass
        assert may
    finally:
        leave.set()
        thread.join(5)


def test_a_scrcpy_moved_into_another_cell_is_followed(windows):
    """The grid of sessions moves the window scrcpy lies in."""
    windows.win[22] = _Win(TOOL, parent=20)
    keeper = _keeper()
    keeper.look()
    windows.win[30].parent = 22  # another cell of it
    windows.win[31].owner = 10  # (and the keyboard went in again)
    before = dict(windows.joins)
    keeper.look()
    assert windows.win[31].owner == 0
    assert {p: n for p, n in windows.joins.items() if n} == before


# ---- real windows ------------------------------------------------------------------------
real = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("NIKSHBRIDGE_REAL_SCREEN") != "1",
    reason="opens real windows: set NIKSHBRIDGE_REAL_SCREEN=1")


@pytest.fixture
def make():
    import real_windows

    made = []

    def build(hosting, scrcpy=True, **more):
        made.append(real_windows.Host(hosting))
        made[-1].start(scrcpy, **more)
        return made[-1]

    yield build
    for host in made:
        host.close()


@real
@pytest.mark.parametrize("hosting", ["child", "owned"])
def test_windows_counts_the_same_joins_with_and_without_it(make, monkeypatch, hosting):
    counts = {}
    for switch in ("0", "1"):
        monkeypatch.setenv("NIKSHBRIDGE_WINDOW_TIES", switch)
        host = make(hosting)
        counts[switch] = [host.joins()]
        for _ in range(4):  # (a join more or less each time would add up)
            host.use()
            host.back()
            counts[switch].append(host.joins())
        hidden = [tie for tie in host.owned() if tie[0] == "IME"]
        assert bool(hidden) is (switch == "0")
    print(hosting, counts)
    assert counts["0"] == counts["1"]


def _seen(host, hwnd) -> bool:
    """Whether the window is in the picture: shown, and not cloaked."""
    import ctypes
    from ctypes import wintypes as w

    value = w.DWORD()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(w.HWND(hwnd), 14, ctypes.byref(value), 4)
    return bool(host.u.IsWindowVisible(hwnd)) and not value.value


@real
def test_a_dialog_is_shown_again_with_a_host_restored_during_a_stall(make):
    host = make("child", scrcpy=False)
    host.use()
    dialog = int(host.tool.ask("dialog"))
    inner = int(host.tool.ask("dialog inner"))  # a message box over Settings
    closed = int(host.tool.ask("dialog closed"))  # one the program has hidden
    host.pump(0.4)
    assert _seen(host, dialog) and _seen(host, inner) and not _seen(host, closed)
    host.u.ShowWindow(host.root, 6)
    host.pump(0.4)
    assert not _seen(host, dialog) and not _seen(host, inner)
    host.tool.ask("hang 1.5")
    host.pump(0.8)
    host.u.ShowWindow(host.root, 9)
    assert host.until(lambda: _seen(host, dialog), 6), "the dialog stayed hidden"
    assert host.until(lambda: _seen(host, inner), 2), "the one over it stayed hidden"
    host.pump(0.5)
    assert not _seen(host, closed)
    assert inner in host.above(dialog)
    assert host.until(lambda: int(host.u.GetWindow(dialog, 4) or 0) == host.root, 3)
    # ... and from then on it goes and comes with its host as ever
    host.u.ShowWindow(host.root, 6)
    assert host.until(lambda: not _seen(host, dialog), 3)
    host.u.ShowWindow(host.root, 9)
    assert host.until(lambda: _seen(host, dialog), 3)


@real
def test_a_dialog_goes_with_a_host_minimised_during_a_stall(make):
    host = make("child", scrcpy=False)
    host.use()
    dialog = int(host.tool.ask("dialog"))
    inner = int(host.tool.ask("dialog inner"))
    host.pump(0.4)
    assert _seen(host, dialog) and _seen(host, inner)
    host.tool.ask("hang 2")
    host.pump(0.6)
    host.u.ShowWindow(host.root, 6)
    assert host.until(lambda: not _seen(host, dialog) and not _seen(host, inner), 1.0), (
        "it stayed on the desktop")
    host.pump(2.5)  # it answers again, and the host is still away
    assert not _seen(host, dialog) and not _seen(host, inner)
    host.u.ShowWindow(host.root, 9)
    assert host.until(lambda: _seen(host, dialog) and _seen(host, inner), 3)
    assert host.until(lambda: int(host.u.GetWindow(dialog, 4) or 0) == host.root, 3)


@real
def test_a_dialog_of_a_host_that_stays_minimised_comes_back_with_it(make):
    host = make("child", scrcpy=False)
    host.use()
    dialog = int(host.tool.ask("dialog"))
    host.pump(0.4)
    host.u.ShowWindow(host.root, 6)
    host.pump(0.3)
    host.tool.ask("hang 1")
    host.pump(2.0)
    assert not _seen(host, dialog)
    host.u.ShowWindow(host.root, 9)
    assert host.until(lambda: _seen(host, dialog), 3)


@real
def test_one_that_hangs_ends_after_its_host():
    from real_windows import HOST as CODE, TOOL as ADB, Program

    host = Program(CODE)
    tool = Program(ADB, host.hwnd, "child")
    try:
        time.sleep(0.5)
        tool.ask("hang 90")
        time.sleep(0.5)
        began = time.monotonic()
        host.end()  # (the process is ended, its windows with it)
        while tool.proc.poll() is None and time.monotonic() - began < 25:
            time.sleep(0.05)
        took = time.monotonic() - began
        print(f"ended {took:.1f} s after its host")
        assert tool.proc.poll() is not None and took > 5
    finally:
        tool.end()
        host.end()


# (hosting, who hangs, the keyboard is inside, the input is parted too): the
# rows that stay free by themselves, and all with NIKSHBRIDGE_PART_INPUT=1
_ROWS = [("child", "tool", False, False), ("child", "scrcpy", False, False),
         ("owned", "tool", False, False), ("owned", "tool", True, False)]
_ROWS += [(hosting, who, inside, True) for hosting in ("child", "owned")
          for who in ("tool", "scrcpy") for inside in (False, True)]


@real
@pytest.mark.parametrize("hosting, who, inside, parting", _ROWS)
def test_no_program_waits_for_one_that_hangs(make, monkeypatch, hosting, who, inside, parting):
    monkeypatch.setenv("NIKSHBRIDGE_PART_INPUT", "1" if parting else "0")
    from real_windows import timed

    host = make(hosting)
    host.use()
    host.pump(0.5)
    if not inside:
        host.back()
    assert not [tie for tie in host.owned() if tie[0] in ("IME", "MSCTFIME UI")]
    getattr(host, who).ask("hang 4")
    time.sleep(1.0)
    took = {name: round(timed(action), 2) for name, action in host.actions().items()}
    assert max(took.values()) < 0.5, took


@real
@pytest.mark.parametrize("parting", ["0", "1"])
@pytest.mark.parametrize("who", ["tool", "scrcpy"])
def test_the_keys_arrive_again_after_a_hang(make, monkeypatch, who, parting):
    """... also when the input was parted meanwhile."""
    monkeypatch.setenv("NIKSHBRIDGE_PART_INPUT", parting)
    host = make("child")
    if not host.show_on_screen(idle=20):
        pytest.skip("NOT RUN: somebody uses this PC")
    host.use_by_click(who)
    getattr(host, who).ask("hang 1.5")
    host.pump(2.2)
    if not host.come_to_front():
        pytest.skip("NOT RUN: the test window did not come to the front")
    host.use_by_click(who)
    before = len(getattr(host, who).ask("text"))
    if not host.type("xy"):
        pytest.skip("NOT RUN: another window came to the front")
    assert len(getattr(host, who).ask("text")) == before + 2


@real
def test_an_owned_window_does_not_hold_a_minimise_or_a_maximise_after_typing(make):
    """With the input not parted.  A host's bench had waited 9.2 s here: its
    window owned ours and our IME window."""
    from real_windows import timed

    host = make("owned")
    if not host.show_on_screen(idle=20):
        pytest.skip("NOT RUN: somebody uses this PC")
    if not host.come_to_front():
        pytest.skip("NOT RUN: the test window did not come to the front")
    host.use_by_click("tool")
    if not host.type("xy"):
        pytest.skip("NOT RUN: another window came to the front")
    assert len(host.tool.ask("text")) == len("text:xy")
    host.pump(0.5)
    host.tool.ask("hang 12")
    time.sleep(1.0)
    u, root, took = host.u, host.root, {}
    for name, how in (("minimise", 6), ("restore", 9), ("maximise", 3), ("restore 2", 9),
                      ("minimise 2", 6), ("maximise 2", 3)):
        took[name] = round(timed(lambda how=how: u.ShowWindow(root, how)), 2)
    print(took)
    assert max(took.values()) < 0.5, took


@real
def test_an_open_dialog_does_not_hold_the_host(make, monkeypatch):
    monkeypatch.setenv("NIKSHBRIDGE_PART_INPUT", "1")  # (the keyboard is in the dialog)
    from real_windows import timed

    host = make("child", scrcpy=False)
    host.use()
    dialog = int(host.tool.ask("dialog"))
    host.pump(0.4)
    assert int(host.u.GetWindow(dialog, 4) or 0) == host.root
    host.tool.ask("hang 4")
    time.sleep(1.0)
    took = {name: round(timed(action), 2) for name, action in host.actions().items()}
    assert max(took.values()) < 0.5, took
    # it answers again: the dialog is the host's again, in front of it
    assert host.until(lambda: int(host.u.GetWindow(dialog, 4) or 0) == host.root, 8)


@real
def test_nikshbridge_on_its_own_does_not_wait_for_its_scrcpy():
    from real_windows import SCRCPY as CODE, TOOL as ADB, Program

    tool, scrcpy = Program(ADB, 0, "child"), Program(CODE)
    try:
        tool.ask(f"mirror {scrcpy.hwnd}")
        tool.ask("focus")
        time.sleep(0.2)
        tool.ask("focusmirror")
        time.sleep(0.6)
        tool.ask("focus")
        time.sleep(0.4)
        scrcpy.ask("hang 4")
        time.sleep(1.0)
        took = {state: float(tool.ask(f"state {state}")) for state in ("min", "normal", "max")}
        assert max(took.values()) < 0.5, took
    finally:
        scrcpy.end()
        tool.end()


@real
@pytest.mark.parametrize("hosting", ["child", "owned"])
def test_the_keys_arrive_where_the_keyboard_is(make, hosting):
    """With clicks and keys as a user's: nobody may be using the PC."""
    host = make(hosting)
    if not host.show_on_screen(idle=20):
        pytest.skip("NOT RUN: somebody uses this PC")
    for n, wait in enumerate((0.02, 0.25, 0.8)):  # before, at and after a look
        for who in ("tool", "scrcpy"):
            if not host.come_to_front():
                pytest.skip("NOT RUN: the test window did not come to the front")
            host.use_by_click(who)
            host.pump(wait)
            before = len(getattr(host, who).ask("text"))
            if not host.type("xy"):
                pytest.skip("NOT RUN: another window came to the front")
            assert len(getattr(host, who).ask("text")) == before + 2, (who, wait, n)

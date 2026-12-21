"""Which program has a COM port open (Windows), and asking it to close.

Windows has no call for "who holds COM13". The port's device is looked up
(HKLM\\HARDWARE\\DEVICEMAP\\SERIALCOMM: ``\\Device\\VCP0`` -> ``COM13``), then the
open handles of the PC's programs are gone through as Sysinternals' Handle does:
each file handle of a program this user may look into is copied here and its
object's name compared. Only character devices (``GetFileType`` FILE_TYPE_CHAR,
as a serial port is) are asked their name, each on a helper thread with a time
limit: a name asked of some pipes never comes back. A program of another user
or running as administrator cannot be looked into: then nothing is found and
the caller says that Windows does not tell.

Closing asks the program to close as its own close button does (WM_CLOSE to its
windows), by its process number, never by its name, and nothing else.

Runs off the GUI thread (``find_holder`` takes from a few ms to a second).
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

_NAME_WAIT = 0.25            # s one handle's name may take
_SCAN_LIMIT = 8.0            # s the whole search may take


@dataclass
class Holder:
    pid: int
    exe: str                 # the program's file name, e.g. "putty.exe"
    name: str                # its product name ("PuTTY"), else the file name's stem
    started: str             # "08:31" (today) or "18.12. 08:31", "" if unknown
    created: int = 0         # its start, exactly (Windows' FILETIME): the same number later is the same program; 0 unknown


def device_of(port: str, values: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The kernel device name of *port* ("COM13" -> "\\Device\\VCP0"), from the
    registry's serial port map (*values*: that map, for a test)."""
    if values is None:
        values = _serialcomm()
    wanted = port.strip().upper()
    for device, name in values.items():
        if str(name).strip().upper() == wanted:
            return device
    return None


def _serialcomm() -> Dict[str, str]:
    if os.name != "nt":
        return {}
    import winreg
    values = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as key:
            index = 0
            while True:
                try:
                    name, data, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                values[name] = data
                index += 1
    except OSError:
        pass
    return values


def find_holder(port: str) -> Optional[Holder]:
    """The program that has *port* open, if this user may see it; else None."""
    device = device_of(port)
    if not device or os.name != "nt":
        return None
    for pid in holders_of(device):
        if pid != os.getpid():
            return describe(pid)
    return None


# --------------------------------------------------------------------------- #
# Windows
# --------------------------------------------------------------------------- #
def holders_of(device: str, deadline: float = _SCAN_LIMIT) -> List[int]:
    """The processes with a handle open on *device* (a kernel name such as
    ``\\Device\\VCP0``), as far as this user may look."""
    win = _Win()
    wanted = device.lower()
    found: List[int] = []
    end = time.monotonic() + deadline
    file_type = win.file_type_index()
    if file_type is None:
        return found
    me = os.getpid()
    opened: Dict[int, int] = {}
    try:
        for pid, handle, kind in win.handles():
            if kind != file_type or pid == me or pid in found:
                continue
            if time.monotonic() > end:
                break
            process = opened.get(pid)
            if process is None:
                process = opened[pid] = win.open_for_handles(pid)
            if not process:
                continue
            copy = win.copy_handle(process, handle)
            if not copy:
                continue
            try:
                if win.is_char_device(copy):
                    name = win.name_of(copy, _NAME_WAIT)
                    if name is not None and name.lower() == wanted:
                        found.append(pid)
            finally:
                win.close(copy)
    finally:
        for process in opened.values():
            if process:
                win.close(process)
    return found


def describe(pid: int) -> Optional[Holder]:
    win = _Win()
    path = win.image_of(pid)
    if not path:
        return None
    exe = os.path.basename(path)
    name = win.product_name(path) or os.path.splitext(exe)[0]
    return Holder(pid=pid, exe=exe, name=name, started=win.started(pid), created=win.created(pid))


def ask_to_close(pid: int) -> int:
    """Ask process *pid* to close, as its own close button does: WM_CLOSE to
    each of its visible top-level windows. How many were asked (0: it has none
    of its own, e.g. it is shown inside another program's window)."""
    if os.name != "nt":
        return 0
    return _Win().close_windows_of(pid)


def is_running(pid: int) -> bool:
    return os.name == "nt" and _Win().running(pid)


def host_of(holder: Holder) -> Optional[Holder]:
    """The program *holder* is shown in, when it has no window of its own: the one whose window holds a window of *holder*'s
    (MoTTY inside MobaXterm); else its parent, if that is older than it, has a main window of its own, and is neither
    Explorer nor NikShBridge. None if there is none."""
    if os.name != "nt":
        return None
    win = _Win()
    outer = win.window_holding(holder.pid)
    if outer:
        return describe(outer)
    parent = win.parent_of(holder.pid)
    if not parent or parent == os.getpid():
        return None
    found = describe(parent)
    if (found is None or found.exe.lower() == "explorer.exe" or not found.created or not holder.created
            or found.created >= holder.created or not win.main_windows(parent)):
        return None
    return found


def bring_to_front(pid: int) -> bool:
    """Bring process *pid*'s main window to the front (restored if it was minimised); whether it had one."""
    if os.name != "nt":
        return False
    return _Win().to_front(pid)


def end(holder: Holder) -> str:
    """End *holder*'s process at once, as Task Manager does: the user's explicit choice, by its number, never by its name, and only
    while that number is still the program found (its start time is the one kept). "" once it has ended (within 5 s), else why
    not."""
    if os.name != "nt":
        return "only on Windows"
    return _Win().end(holder.pid, holder.created)


class _Win:
    """The Win32 calls, made on use (the module imports on any system)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.w = ctypes, wintypes
        self.ntdll = ctypes.WinDLL("ntdll")
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u = ctypes.WinDLL("user32")
        self.version = ctypes.WinDLL("version")
        k, w = self.k, wintypes
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.OpenProcess.restype = w.HANDLE
        k.GetCurrentProcess.restype = w.HANDLE
        k.DuplicateHandle.argtypes = [w.HANDLE, w.HANDLE, w.HANDLE,
                                      ctypes.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD]
        k.DuplicateHandle.restype = w.BOOL
        k.CloseHandle.argtypes = [w.HANDLE]
        k.GetFileType.argtypes = [w.HANDLE]
        k.GetFileType.restype = w.DWORD
        k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR,
                                                 ctypes.POINTER(w.DWORD)]
        k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.WaitForSingleObject.restype = w.DWORD
        self.ntdll.NtQuerySystemInformation.argtypes = [w.ULONG, ctypes.c_void_p, w.ULONG,
                                                        ctypes.POINTER(w.ULONG)]
        self.ntdll.NtQuerySystemInformation.restype = ctypes.c_long
        self.ntdll.NtQueryObject.argtypes = [w.HANDLE, w.ULONG, ctypes.c_void_p, w.ULONG,
                                             ctypes.POINTER(w.ULONG)]
        self.ntdll.NtQueryObject.restype = ctypes.c_long

        class Entry(ctypes.Structure):          # SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX
            _fields_ = [("Object", ctypes.c_void_p), ("UniqueProcessId", ctypes.c_size_t),
                        ("HandleValue", ctypes.c_size_t), ("GrantedAccess", w.ULONG),
                        ("CreatorBackTraceIndex", w.USHORT), ("ObjectTypeIndex", w.USHORT),
                        ("HandleAttributes", w.ULONG), ("Reserved", w.ULONG)]
        self.Entry = Entry

    # ---- handles ----
    def handles(self):
        """(pid, handle value, object type index) of every open handle."""
        ct = self.ct
        size = 1 << 22
        while True:
            buffer = ct.create_string_buffer(size)
            needed = self.w.ULONG(0)
            status = self.ntdll.NtQuerySystemInformation(64, buffer, size, ct.byref(needed))
            if status == -1073741820:            # STATUS_INFO_LENGTH_MISMATCH
                size = max(size * 2, needed.value + 65536)
                if size > 1 << 30:
                    return []
                continue
            if status < 0:
                return []
            break
        count = ct.c_size_t.from_buffer(buffer).value
        first = 2 * ct.sizeof(ct.c_size_t)
        entries = (self.Entry * count).from_buffer(buffer, first)
        return [(int(e.UniqueProcessId), int(e.HandleValue), int(e.ObjectTypeIndex))
                for e in entries]

    def file_type_index(self) -> Optional[int]:
        """The object type index of files on this system: that of a file handle
        of our own."""
        import tempfile
        with tempfile.TemporaryFile() as fh:
            import msvcrt
            own = msvcrt.get_osfhandle(fh.fileno())
            me = os.getpid()
            for pid, handle, kind in self.handles():
                if pid == me and handle == own:
                    return kind
        return None

    def open_for_handles(self, pid: int) -> int:
        return self.k.OpenProcess(0x0040, False, pid) or 0        # PROCESS_DUP_HANDLE

    def copy_handle(self, process: int, handle: int) -> int:
        copy = self.w.HANDLE()
        if not self.k.DuplicateHandle(process, handle, self.k.GetCurrentProcess(),
                                      self.ct.byref(copy), 0, False, 0):
            return 0
        return copy.value or 0

    def close(self, handle: int) -> None:
        self.k.CloseHandle(handle)

    def is_char_device(self, handle: int) -> bool:
        return self.k.GetFileType(handle) == 2                     # FILE_TYPE_CHAR

    def name_of(self, handle: int, wait: float) -> Optional[str]:
        """The object's name (NtQueryObject ObjectNameInformation), asked on a
        helper thread: None if it takes longer than *wait*."""
        ct = self.ct
        got: list = []

        def ask():
            buffer = ct.create_string_buffer(4096)
            size = self.w.ULONG(0)
            if self.ntdll.NtQueryObject(handle, 1, buffer, 4096, ct.byref(size)) >= 0:
                length = ct.c_ushort.from_buffer(buffer).value
                pointer = ct.c_void_p.from_buffer(buffer, ct.sizeof(ct.c_void_p)).value
                got.append(ct.wstring_at(pointer, length // 2) if pointer and length else "")
        helper = threading.Thread(target=ask, daemon=True, name="nikshbridge-port-holder")
        helper.start()
        helper.join(wait)
        return got[0] if got else None

    # ---- the program ----
    def image_of(self, pid: int) -> str:
        process = self.k.OpenProcess(0x1000, False, pid)           # QUERY_LIMITED_INFORMATION
        if not process:
            return ""
        try:
            size = self.w.DWORD(1024)
            text = self.ct.create_unicode_buffer(1024)
            if self.k.QueryFullProcessImageNameW(process, 0, text, self.ct.byref(size)):
                return text.value
            return ""
        finally:
            self.k.CloseHandle(process)

    def _created_of(self, process: int) -> int:
        """The start of the process behind the open handle *process*, as Windows' FILETIME ticks; 0 if not told."""
        times = [self.w.FILETIME() for _ in range(4)]
        if not self.k.GetProcessTimes(process, *[self.ct.byref(t) for t in times]):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime

    def created(self, pid: int) -> int:
        process = self.k.OpenProcess(0x1000, False, pid)
        if not process:
            return 0
        try:
            return self._created_of(process)
        finally:
            self.k.CloseHandle(process)

    def started(self, pid: int) -> str:
        process = self.k.OpenProcess(0x1000, False, pid)
        if not process:
            return ""
        try:
            ticks = self._created_of(process)
            if not ticks:
                return ""
            when = ticks / 10_000_000 - 11_644_473_600             # FILETIME -> Unix time
            local = time.localtime(when)
            if time.strftime("%Y%m%d", local) == time.strftime("%Y%m%d"):
                return time.strftime("%H:%M", local)
            return time.strftime("%d.%m. %H:%M", local)
        finally:
            self.k.CloseHandle(process)

    def product_name(self, path: str) -> str:
        ct, v = self.ct, self.version
        size = v.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        data = ct.create_string_buffer(size)
        if not v.GetFileVersionInfoW(path, 0, size, data):
            return ""
        pointer, length = ct.c_void_p(), self.w.UINT()
        if not v.VerQueryValueW(data, "\\VarFileInfo\\Translation", ct.byref(pointer),
                                ct.byref(length)) or length.value < 4:
            return ""
        lang, page = ct.c_ushort.from_address(pointer.value).value, \
            ct.c_ushort.from_address(pointer.value + 2).value
        for field in ("ProductName", "FileDescription"):
            key = f"\\StringFileInfo\\{lang:04x}{page:04x}\\{field}"
            if v.VerQueryValueW(data, key, ct.byref(pointer), ct.byref(length)) and length.value:
                text = ct.wstring_at(pointer.value, length.value).rstrip("\x00").strip()
                if text:
                    return text
        return ""

    def running(self, pid: int) -> bool:
        process = self.k.OpenProcess(0x00100000, False, pid)       # SYNCHRONIZE
        if not process:
            return False
        try:
            return self.k.WaitForSingleObject(process, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            self.k.CloseHandle(process)

    def _user32(self):
        ct, w, u = self.ct, self.w, self.u
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
        u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.IsWindowVisible.argtypes = [w.HWND]
        u.IsIconic.argtypes = [w.HWND]
        u.GetWindow.argtypes = [w.HWND, w.UINT]
        u.GetWindow.restype = w.HWND
        u.ShowWindow.argtypes = [w.HWND, ct.c_int]
        u.SetForegroundWindow.argtypes = [w.HWND]
        return ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def _pid_of_window(self, handle) -> int:
        process = self.w.DWORD()
        self.u.GetWindowThreadProcessId(handle, self.ct.byref(process))
        return process.value

    def main_windows(self, pid: int) -> list:
        """Process *pid*'s visible top-level windows that are main windows: no owner, or one never shown (Tk's, for one)."""
        each, u = self._user32(), self.u
        found = []

        def look(handle, _param):
            if self._pid_of_window(handle) == pid and u.IsWindowVisible(handle):
                owner = u.GetWindow(handle, 4)                      # GW_OWNER
                if not owner or not u.IsWindowVisible(owner):
                    found.append(handle)
            return True
        u.EnumWindows(each(look), 0)
        return found

    def window_holding(self, pid: int) -> int:
        """The process whose top-level window holds a window of process *pid* inside it (a program shown in another's tab);
        0 if none."""
        each, u = self._user32(), self.u
        tops, outer = [], []

        def top(handle, _param):
            if u.IsWindowVisible(handle) and self._pid_of_window(handle) != pid:
                tops.append(handle)
            return True
        u.EnumWindows(each(top), 0)
        for handle in tops:
            def inner(child, _param):
                if self._pid_of_window(child) == pid:
                    outer.append(self._pid_of_window(handle))
                    return False
                return True
            u.EnumChildWindows(handle, each(inner), 0)
            if outer:
                return outer[0]
        return 0

    def parent_of(self, pid: int) -> int:
        """The process that started *pid* (0 if not known)."""
        ct, w, k = self.ct, self.w, self.k

        class Entry(ct.Structure):              # PROCESSENTRY32W
            _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                        ("th32DefaultHeapID", ct.c_size_t), ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                        ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", w.LONG), ("dwFlags", w.DWORD),
                        ("szExeFile", w.WCHAR * 260)]
        k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
        k.CreateToolhelp32Snapshot.restype = w.HANDLE
        k.Process32FirstW.argtypes = [w.HANDLE, ct.POINTER(Entry)]
        k.Process32NextW.argtypes = [w.HANDLE, ct.POINTER(Entry)]
        snapshot = k.CreateToolhelp32Snapshot(0x2, 0)              # TH32CS_SNAPPROCESS
        if not snapshot or snapshot == w.HANDLE(-1).value:
            return 0
        try:
            entry = Entry()
            entry.dwSize = ct.sizeof(Entry)
            more = k.Process32FirstW(snapshot, ct.byref(entry))
            while more:
                if entry.th32ProcessID == pid:
                    return int(entry.th32ParentProcessID)
                more = k.Process32NextW(snapshot, ct.byref(entry))
            return 0
        finally:
            k.CloseHandle(snapshot)

    def to_front(self, pid: int) -> bool:
        windows = self.main_windows(pid)
        if not windows:
            return False
        handle = windows[0]
        if self.u.IsIconic(handle):
            self.u.ShowWindow(handle, 9)                           # SW_RESTORE
        self.u.SetForegroundWindow(handle)
        return True

    def end(self, pid: int, created: int) -> str:
        if not created:
            return "its start is not known: NikShBridge cannot be sure the number is still that program"
        k = self.k
        k.TerminateProcess.argtypes = [self.w.HANDLE, self.w.UINT]
        k.TerminateProcess.restype = self.w.BOOL
        # PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION: checked and ended through the one handle
        process = k.OpenProcess(0x00101001, False, pid)
        if not process:
            if not self.running(pid):
                return ""                                          # (it has gone already)
            return f"Windows does not let NikShBridge end it (error {self.ct.get_last_error()}; it may run as administrator)"
        try:
            if self._created_of(process) != created:
                return "its number belongs to another program now"
            if k.WaitForSingleObject(process, 0) == 0:
                return ""                                          # (it has gone already)
            if not k.TerminateProcess(process, 1):
                return f"Windows refused (error {self.ct.get_last_error()})"
            if k.WaitForSingleObject(process, 5000) != 0:
                return "it has not ended within 5 s"
            return ""
        finally:
            k.CloseHandle(process)

    def close_windows_of(self, pid: int) -> int:
        asked = self.main_windows(pid)
        for handle in asked:
            self.u.PostMessageW(handle, 0x0010, 0, 0)              # WM_CLOSE
        return len(asked)

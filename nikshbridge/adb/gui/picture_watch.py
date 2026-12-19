"""Whether an embedded screen still follows the device.

scrcpy can stand still without a word: it runs, its window answers, and the
picture is an old one (paused by its own shortcut, a decoder or a connection
that stalls).  From here that looks like a device on which nothing happens, so
the device is asked: while the picture in the window stays exactly the same,
its own screen is looked at now and then, as a checksum made on the device
(``screencap | md5sum``).  Only when that changed, twice, and the picture here
did not, the picture stands still.  A picture that moves costs the device
nothing.

No Qt here, and nothing for the window's thread: :meth:`Watch.look` waits for
the device.
"""

from __future__ import annotations

import hashlib
import os
import re
import time

STILL_S = 8.0  # the picture here is the same for this long: the device is asked
LAG_S = 1.5  # the picture may be this late
CHANGES = 2  # of the device's screen, none of them seen here
MOST_PIXELS = 12_000_000  # a zoomed picture is looked at when it is smaller again

_SUM_RE = re.compile(r"^([0-9a-f]{32})\b", re.M)


def picture_of(hwnd):
    """A checksum of what the window *hwnd* shows, or None when it can't be
    told (hidden, gone, too big)."""
    if os.name != "nt" or not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    for call, result, args in (
            (u.GetDC, wintypes.HDC, [wintypes.HWND]),
            (u.ReleaseDC, ctypes.c_int, [wintypes.HWND, wintypes.HDC]),
            (u.IsWindowVisible, wintypes.BOOL, [wintypes.HWND]),
            (u.GetClientRect, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]),
            (u.PrintWindow, wintypes.BOOL, [wintypes.HWND, wintypes.HDC, wintypes.UINT]),
            (g.CreateCompatibleDC, wintypes.HDC, [wintypes.HDC]),
            (g.CreateCompatibleBitmap, wintypes.HBITMAP, [wintypes.HDC, ctypes.c_int, ctypes.c_int]),
            (g.SelectObject, wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]),
            (g.GetBitmapBits, wintypes.LONG, [wintypes.HBITMAP, wintypes.LONG, ctypes.c_void_p]),
            (g.DeleteObject, wintypes.BOOL, [wintypes.HGDIOBJ]),
            (g.DeleteDC, wintypes.BOOL, [wintypes.HDC])):
        call.restype, call.argtypes = result, args
    area = wintypes.RECT()
    if not u.IsWindowVisible(hwnd) or not u.GetClientRect(hwnd, ctypes.byref(area)):
        return None
    width, height = area.right, area.bottom
    if width < 16 or height < 16 or width * height > MOST_PIXELS:
        return None
    screen = u.GetDC(None)
    memory = g.CreateCompatibleDC(screen)
    bitmap = g.CreateCompatibleBitmap(screen, width, height)
    before = g.SelectObject(memory, bitmap)
    try:
        if not u.PrintWindow(hwnd, memory, 3):  # PW_CLIENTONLY, PW_RENDERFULLCONTENT
            return None
        held = ctypes.create_string_buffer(width * height * 4)
        if not g.GetBitmapBits(bitmap, len(held), held):
            return None
        return hashlib.blake2b(held, digest_size=16).hexdigest() + f" {width}x{height}"
    finally:
        g.SelectObject(memory, before)
        g.DeleteObject(bitmap)
        g.DeleteDC(memory)
        u.ReleaseDC(None, screen)


def screen_of(handler, display_id=None):
    """A checksum of the device's own screen, made on the device, or None."""
    ids = [None] if display_id in (None, 0) else handler._screencap_candidates(display_id)
    for found in ids:
        flag = "" if found is None else f"-d {int(found)} "
        res = handler._run(["shell", f"screencap {flag}| md5sum"], timeout=20, check=False)
        told = _SUM_RE.search(res.stdout or "")
        # (of nothing: screencap refused)
        if told and told.group(1) != hashlib.md5(b"").hexdigest():
            return told.group(1)
    return None


class Watch:
    """One screen session, looked at every few seconds with :meth:`look`."""

    def __init__(self, picture, screen, *, clock=time.time, wait=time.sleep):
        self._picture, self._screen = picture, screen
        self._clock, self._wait = clock, wait
        self._seen = None
        self.since = clock()  # when the picture here last changed
        self._device = None
        self.changes = 0

    def _same(self) -> bool:
        seen = self._picture()
        if seen is not None and seen == self._seen:
            return True
        self._seen, self.since, self._device, self.changes = seen, self._clock(), None, 0
        return False

    def look(self) -> bool:
        """True when the picture stands still although the device's does not."""
        if not self._same() or self._clock() - self.since < STILL_S:
            return False
        screen = self._screen()
        if screen is None:
            return False
        if self._device is None or screen == self._device:
            self._device = screen
            return False
        self._wait(LAG_S)
        if not self._same():
            return False
        self._device = screen
        self.changes += 1
        return self.changes >= CHANGES

"""What a program that hosts the window hears of its devices and asks of them: the list, the pages, the screens, and what would be lost if
it ended the window now. The window's thread only."""

from __future__ import annotations

import sys
import time

from PySide6.QtCore import QObject, QTimer, Signal

from . import busy

_WINDOW_S = 3.0              # a screen is told once scrcpy's window is up, or after this long
_END_S = 5.0                 # its end waits this long for scrcpy's exit code


def device_rows(watch) -> list:
    """The devices of *watch* (the window's :class:`~nikshbridge.adb.gui.devices.DeviceWatch`)."""
    return [{"serial": d.serial, "name": d.name, "state": d.state, "connection": d.how, "ready": d.ready, "hint": d.hint}
            for d in (watch.all_devices() if watch is not None else ())]      # (a host keeps one row per way)


def show_screen(page, start: bool, display=None) -> None:
    """Start or stop the screen of *page*, a device's session. ValueError says why that cannot be."""
    panel = getattr(page, "mirror_tab", None)
    if panel is None:
        raise ValueError("the device has not connected yet")
    if not start:
        panel.stop()
        return
    page.show_subtab("controls")
    panel.start(**({} if display is None else {"display_id": display}))


def _screens(pages) -> list:
    """``[(facts, key, scrcpy's session, page)]`` of the screens that run now, in *pages* and in the Screens tab (page None)."""
    module = sys.modules.get("nikshbridge.adb.gui.screen_registry")
    if module is None:
        return []
    from .session import PAGES
    found = []
    for (_device, display), panel in sorted(module.registry().held().items(), key=lambda item: str(item[0])):
        try:
            session = getattr(panel, "_scrcpy", None)
            screencap = getattr(panel, "_screencap", None) is not None
            if session is None and not screencap:
                continue                         # (starting, or closing)
            window = getattr(panel, "_child_hwnd", None)
            page = next((p for p in pages if p.isAncestorOf(panel)), None)
            wall = page is not None and getattr(page, "_pages", {}).get("ivi")
            found.append(({
                "serial": str(getattr(panel.handler, "serial", None) or ""), "display": display,
                "pid": int(session.pid) if session is not None else 0,
                "window": int(window or getattr(panel, "_separate_hwnd", None) or 0),
                "embedded": screencap or bool(window) or bool(getattr(panel, "_embed_on", False)),
                "page": None if page is None else PAGES["ivi"] if wall and wall.isAncestorOf(panel) else PAGES["controls"],
            }, id(panel), session, page))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            continue                             # (a panel being destroyed)
    return found


def screens(pages) -> list:
    """``[(facts, page)]`` of the screens that run now."""
    return [(facts, page) for facts, _key, _session, page in _screens(pages)]


class DeviceNews(QObject):
    """``told(event, facts, page)``: ``screen_started``, ``screen_ended`` (with ``exit_code`` and ``reason``) and ``busy`` as they happen.
    *pages()*: the devices' sessions that are open. It looks every half second while there is one."""

    told = Signal(str, dict, object)
    _look_now = Signal()                         # (busy.changed comes from any thread)

    def __init__(self, pages, parent=None):
        super().__init__(parent)
        self._pages, self._seen, self._busy = pages, {}, []
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.look)
        self._look_now.connect(self.look)
        busy.on_change(self._changed)

    def _changed(self) -> None:
        self._look_now.emit()

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        busy.off_change(self._changed)

    def look(self) -> None:
        pages = self._pages()
        self._screens(pages)
        now = busy.current()
        if now != self._busy:
            self._busy = now
            self.told.emit("busy", {"busy": now}, None)
        if not pages and not self._seen and not now:
            self._timer.stop()                   # (the next device that opens starts it)

    def _screens(self, pages) -> None:
        now, running = time.monotonic(), set()
        for facts, panel, session, page in _screens(pages):
            key = panel, facts["pid"]
            running.add(key)
            entry = self._seen.setdefault(key, {"since": now, "told": False, "ended": None})
            entry.update(facts=facts, session=session, page=page)
            if not entry["told"] and (facts["window"] or not facts["pid"] or sys.platform != "win32" or now - entry["since"] >= _WINDOW_S):
                entry["told"] = True
                self.told.emit("screen_started", facts, page)
        for key in [k for k in self._seen if k not in running]:
            entry = self._seen[key]
            session = entry["session"]
            if entry["ended"] is None:           # away from its page while scrcpy still ran: somebody stopped it
                entry["ended"], entry["stopped"] = now, session is None or bool(session.running)
            if session is not None and session.running and now - entry["ended"] < _END_S:
                continue
            del self._seen[key]
            if not entry["told"]:
                self.told.emit("screen_started", entry["facts"], entry["page"])
            code, reason = None, "stopped" if entry["stopped"] else "closed"
            if session is not None:
                try:
                    outcome = session.outcome()
                    code = outcome["exit_code"]
                    if code and not entry["stopped"]:
                        reason = outcome["error"] or reason
                except Exception:                # noqa: BLE001 - its end is told, with or without the code
                    pass
            self.told.emit("screen_ended", dict(entry["facts"], exit_code=code, reason=reason), entry["page"])


def take_effect(window, before: dict, changed) -> None:
    """Screens that run in *window* take another renderer or sound at once."""
    panels = sys.modules.get("nikshbridge.adb.gui.mirror_panel")
    if panels is None:
        return
    from . import settings
    if "screen_backend" in changed:
        panels.MirrorPanel.apply_default_backend(window, before["screen_backend"])
    if "scrcpy_audio" in changed:
        panels.MirrorPanel.apply_audio_setting(window, settings.get("scrcpy_audio"))

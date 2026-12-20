"""Resolve the one ADB executable used by every GUI worker.

Keeping this in a small dependency-free module avoids accidental fallbacks to a
different ``adb.exe`` in background dialogs.  Two ADB versions taking turns on
port 5037 is a common cause of device disconnects on Windows.
"""

from __future__ import annotations

import os
import threading

from . import settings as settings_mod

# The daemon thread of the one early server start (see prewarm_adb_server).
_prewarm_thread = None
_prewarm_lock = threading.Lock()
# How long the early start waits for the daemon.  It only waits: the launcher
# it starts is shared with every later caller, which wait on it in turn.
PREWARM_TIMEOUT_S = 20.0


def gui_adb_path() -> str | None:
    """Return the ADB the GUI pins: ``NIKSHBRIDGE_ADB``, else the newest release
    of the Settings path's adb and NikShBridge's own copies (the Settings one
    alone when "Use exactly this copy" is ticked).

    That is :func:`nikshbridge.adb.tools.find_adb`'s order, so the GUI and a CLI
    started from the same environment use the same adb.  The GUI used to
    ignore ``NIKSHBRIDGE_ADB`` once the managed copy existed, and the two adbs
    then kept restarting each other's server.  None while the only adb is a
    system one (PATH, SDK): workers then find it themselves.

    On the window's thread a copy another program has just updated is not
    run to read its release (seconds on Windows, the window held meanwhile):
    the adb found before is given while it is there, and the new copy from
    the next question on (see :func:`nikshbridge.adb.tools._resolve`)."""
    env = (os.environ.get("NIKSHBRIDGE_ADB") or "").strip()
    if env:
        try:
            from ..tools import _path_candidate

            found = _path_candidate("adb", env)
        except Exception:
            found = None
        if found:
            return found
    configured = (settings_mod.get("adb_path") or "").strip()
    try:
        from ..tools import _resolve

        choice = _resolve("adb", None,
                          wait=threading.current_thread() is not threading.main_thread())
        if choice.get("path") and choice.get("source") in ("setting", "winget", "nikshbridge"):
            return choice["path"]
    except Exception:
        pass
    # a Settings path that names no adb: find_adb says so, and uses another
    return configured or None


def prewarm_adb_server() -> None:
    """Start the GUI's adb server on a daemon thread, once per process.

    The Windows daemon's first USB scan is the slow part of a cold launch, so
    the ``nikshbridge-gui`` launcher calls this before importing PyQt, and
    ``gui.app.main`` again for every other entry point; only the first call
    starts anything.  :func:`nikshbridge.adb.tools.ensure_adb_server` shares its
    launcher with the main window's startup check and the device tabs, so one
    ``adb start-server`` runs however many of them ask while the daemon scans.

    Nothing starts before the GUI has its own adb (Settings path or managed
    copy): a system or PATH adb must not win this race.
    """
    global _prewarm_thread
    with _prewarm_lock:
        if _prewarm_thread is not None:
            return

        def run() -> None:
            try:
                # found here, not before the thread: finding it looks along
                # PATH (about 0.3 s), which held up the start of the window;
                # the window's own look a moment later finds it cached
                adb_path = gui_adb_path()
                if not adb_path:
                    return
                from ..tools import ensure_adb_server

                ensure_adb_server(adb_path, timeout=PREWARM_TIMEOUT_S)
            except Exception:
                # The main window reports an actionable message once it
                # exists; this early start is only a latency optimisation.
                pass

        _prewarm_thread = threading.Thread(
            target=run, name="NikShBridge-early-server-start", daemon=True
        )
        _prewarm_thread.start()


def console_environment(device: dict):
    """The environment of a shell on this PC in which ``adb`` is the one the window uses. *device*: ``{"serial", "server_host",
    "server_port"}`` of the device its commands are for ({}: none). None where no adb is known yet."""
    import os

    from ..tools import find_adb
    try:
        adb = gui_adb_path() or find_adb()
    except Exception:
        adb = None
    if not adb or not os.path.isfile(adb):
        return None
    env = dict(os.environ)
    name = next((n for n in env if n.upper() == "PATH"), "PATH")
    folder = os.path.dirname(os.path.abspath(adb))
    env[name] = os.pathsep.join([folder, *[p for p in env.get(name, "").split(os.pathsep) if p and os.path.normcase(p) != os.path.normcase(folder)]])
    if device.get("serial"):
        env["ANDROID_SERIAL"] = device["serial"]
    if device.get("server_host"):
        env["ADB_SERVER_SOCKET"] = f"tcp:{device['server_host']}:{device.get('server_port') or 5037}"
    return env

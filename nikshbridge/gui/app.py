"""GUI entry point: builds the QApplication, installs a crash-safe exception
hook (popup + log, non-fatal), creates a desktop shortcut on first run, and
shows the main window."""

from __future__ import annotations

import os
import sys
import threading
import traceback
import webbrowser

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import paths
from . import qtutil
from .main_window import MainWindow

DOCS_URL = "https://pypi.org/project/nikshbridge/"
_FLAG_DIR = paths.state_dir()
# how long the way out waits for workers that outlived the window
_WORKERS_WAIT_S = 3.0
_CRASH_LOG_LIMIT = 1024 * 1024       # crash.log is trimmed to its tail past this
_window = None          # set after creation, used by the exception hook


def _crash_log(text: str):
    try:
        os.makedirs(_FLAG_DIR, exist_ok=True)
        path = os.path.join(_FLAG_DIR, "crash.log")
        try:
            if os.path.getsize(path) > _CRASH_LOG_LIMIT:
                with open(path, "rb") as fh:            # keep the recent half
                    fh.seek(-_CRASH_LOG_LIMIT // 2, os.SEEK_END)
                    tail = fh.read()
                with open(path, "wb") as fh:
                    fh.write(tail)
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except Exception:
        pass


_fault_file = None                   # crash.log, open for the interpreter's fault handler


def record_native_crashes():
    """A crash in native code (an access violation in a library) ends the process
    without any exception: have Python write where every thread was to crash.log
    then. Returns the file's path, or None when it cannot be written. (Windows
    also reports errors a library handles by itself this way, so a record does
    not always mean that the process ended.)"""
    global _fault_file
    import faulthandler
    path = os.path.join(_FLAG_DIR, "crash.log")
    try:
        os.makedirs(_FLAG_DIR, exist_ok=True)
        fh = open(path, "ab", buffering=0)
        faulthandler.enable(fh, all_threads=True)
    except Exception:
        return None
    _fault_file = fh                     # the handler writes to its descriptor
    return path


class _ErrorRelay(QObject):
    """Brings an uncaught error to the GUI thread and shows ONE non-modal box.

    The hook may fire on any thread (a worker, a paramiko thread), and it may
    fire 30 times a second (an error inside a timer tick or paintEvent). A modal
    box per error — opened from whatever thread raised — stacked dialogs without
    end; this reuses a single box and counts.
    """
    error = Signal(str, str)         # one-line summary, full traceback

    def __init__(self):
        super().__init__()
        self._box = None
        self._count = 0
        self.error.connect(self._show)   # queued when emitted from another thread

    def _show(self, summary, details):
        if _window is not None:
            try:
                _window.log_panel.append(f"[ERROR] Unexpected error:\n{details.rstrip()}")
            except Exception:
                pass
        try:
            if self._box is None:
                self._count = 0
                box = QMessageBox(_window)
                box.setIcon(QMessageBox.Warning)
                box.setWindowTitle("NikShBridge — error")
                box.setStandardButtons(QMessageBox.Ok)
                box.setWindowModality(Qt.NonModal)
                box.finished.connect(self._dismissed)
                self._box = box
            self._count += 1
            more = (f"\n\n({self._count} errors so far — see the log.)"
                    if self._count > 1 else "")
            self._box.setText(f"{summary}\n\nThe app stayed open; details are in "
                              f"the log.{more}")
            self._box.setDetailedText(details)
            self._present(self._box)
        except Exception:
            pass

    def _present(self, box):
        box.show()

    def _dismissed(self, *_):
        box, self._box = self._box, None
        if box is not None:
            box.deleteLater()


_relay = None


def _install_excepthook():
    """Uncaught errors -> crash.log + the log panel + one non-fatal popup,
    instead of crashing the app. Covers worker threads too (their errors used to
    go to a stderr the windowed app doesn't have)."""
    global _relay
    _relay = _ErrorRelay()

    def report(exc_type, exc, tb):
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        _crash_log(details)
        try:
            _relay.error.emit(f"{exc_type.__name__}: {exc}", details)
        except Exception:
            pass

    sys.excepthook = report
    if hasattr(threading, "excepthook"):          # Python 3.8+
        threading.excepthook = lambda args: report(
            args.exc_type, args.exc_value, args.exc_traceback)


def _create_shortcuts_once():
    """Create the Desktop + Start-Menu shortcuts ONCE (the setting is "on first
    run"). They are not re-created on later launches: a shortcut the user deleted
    stays deleted. One that is there but broken (its icon was in a single-file
    exe's temporary folder, an update took its program away) or without the
    app's ID is written again (cli.refresh_shortcuts). Then the bundled app they
    start is unpacked, so their first start is as quick as the next."""
    try:
        from . import settings as _s
        if not _s.get("make_shortcut_first_run"):
            return                       # user opted out of shortcut creation
        from .. import bundled
        from ..ssh.cli import create_desktop_shortcut, refresh_shortcuts, shortcut_spec
        flag = os.path.join(_FLAG_DIR, "shortcuts-fast-v1")
        if os.path.exists(flag):
            refresh_shortcuts()
        else:
            create_desktop_shortcut()
            os.makedirs(_FLAG_DIR, exist_ok=True)
            with open(flag, "w") as fh:
                fh.write("1")
        if shortcut_spec()["args"] == "-m nikshbridge":
            bundled.ensure_app()
    except Exception as exc:
        _crash_log(f"shortcut creation failed: {exc}")


def _migrate_settings_once():
    """One-time: bump the OLD default terminal font (Consolas) to the crisper
    Cascadia Mono. Guarded by a flag so a later explicit font choice sticks."""
    try:
        from . import settings as s
        flag = os.path.join(_FLAG_DIR, "font-cascadia-v1")
        if os.path.exists(flag):
            return
        cfg = s.load()
        if (cfg.get("term_font") or "") == "Consolas":
            s.save({"term_font": "Cascadia Mono"})    # only this key (save merges)
        os.makedirs(_FLAG_DIR, exist_ok=True)
        with open(flag, "w") as fh:
            fh.write("1")
    except Exception:
        pass


def _first_run_tasks():
    """Shortcuts (first run only) and the docs page the first time the app runs.
    Runs on a background thread: creating shortcuts starts PowerShell, which
    takes seconds on a cold machine and must not freeze the freshly shown window."""
    _create_shortcuts_once()
    try:
        from . import settings as _s
        os.makedirs(_FLAG_DIR, exist_ok=True)
        flag = os.path.join(_FLAG_DIR, "first-run-done")
        if os.path.exists(flag):
            return
        if _s.get("open_docs_first_run"):
            webbrowser.open(DOCS_URL)
        with open(flag, "w") as fh:
            fh.write("1")
    except Exception:
        pass


def _place_file() -> str:
    return paths.state_path("window.json")


def remember_place(window) -> None:
    """Where the window is and how big, for the next start."""
    from .._jsonstore import atomic_write_json
    try:
        area = window.normalGeometry()
        atomic_write_json(_place_file(), {"x": area.x(), "y": area.y(), "width": area.width(), "height": area.height(),
                                          "maximized": bool(window.isMaximized())})
    except (OSError, RuntimeError):
        pass


def restore_place(window) -> bool:
    """Show *window* as it was left; False, and nothing done, the first time or where that screen is gone."""
    import json

    from PySide6.QtCore import QRect
    from PySide6.QtGui import QGuiApplication
    try:
        with open(_place_file(), encoding="utf-8") as fh:
            kept = json.load(fh)
        area = QRect(*(int(kept[k]) for k in ("x", "y", "width", "height")))
    except (OSError, ValueError, TypeError, KeyError):
        return False
    title = QRect(area.x() + 40, area.y(), max(1, area.width() - 80), 30)         # (what it is moved by has to be within reach)
    if area.width() < 300 or area.height() < 200 or not any(s.availableGeometry().intersects(title) for s in QGuiApplication.screens()):
        return False
    window.setGeometry(area)
    window.showMaximized() if kept.get("maximized") else window.show()
    return True


def fit_on_screen(window) -> None:
    """The whole window, its title bar too, in what the taskbar leaves of the screen. The frame's size is known only once it shows."""
    screen = window.screen()
    if screen is None or window.isMaximized() or window.isFullScreen():
        return
    room, frame, inner = screen.availableGeometry(), window.frameGeometry(), window.geometry()
    width, height = frame.width() - inner.width(), frame.height() - inner.height()
    window.resize(min(inner.width(), room.width() - width), min(inner.height(), room.height() - height))
    frame = window.frameGeometry()
    window.move(max(room.left(), min(frame.left(), room.right() + 1 - frame.width())),
                max(room.top(), min(frame.top(), room.bottom() + 1 - frame.height())))


def main(argv=None):
    """The desktop app; with --embed / --control, NikShBridge for another application
    (see control.py). ``argv`` defaults to the process's own arguments."""
    from . import options
    args = options.parse(sys.argv[1:] if argv is None else argv)
    if options.is_hosted(args):
        from .control import run_hosted
        return run_hosted(args)
    # When launched from a shortcut (or elevated) the working directory is often
    # System32, so cwd-relative saves (snapshots, "save output", recordings) would
    # try to write there and fail. Move to the user's Documents/home so everything
    # defaults to a writable, sensible place.
    try:
        home = os.path.expanduser("~")
        docs = os.path.join(home, "Documents")
        os.chdir(docs if os.path.isdir(docs) else home)
    except Exception:
        pass
    # Windows: set an explicit AppUserModelID BEFORE any window so the taskbar
    # shows our icon (instead of the generic python/pythonw icon). The Desktop
    # and Start-menu shortcuts carry the same ID: the taskbar takes the window
    # and a shortcut (or a pin of it) for one app, with the shortcut's icon.
    if os.name == "nt":
        try:
            import ctypes
            from ..bundled import APP_ID
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
    keep_widgets_in_one_window()        # (before the QApplication: an embedded screen is not covered)
    app = QApplication([sys.argv[0]] + list(args.qt_args))
    app.setApplicationName("NikShBridge")
    from . import one_window
    if one_window.already_running():     # (one window: the open one comes forward, this start ends)
        return 0
    start_adb_early()                    # (the ADB part: its server's USB scan runs while the window is made)
    from . import gc_guard
    gc_guard.install()                   # (no Qt object destroyed on a worker)
    # apply the saved theme + its matching app/taskbar icon (dark = original
    # artwork, light = generated light-tile variant)
    from . import theme, settings as settings_mod
    theme.apply_app_style(app)
    from . import title_bars
    title_bars.follow(app)            # (dark with the Black theme)
    _font = theme.ui_font()              # Segoe UI (not Tahoma)
    if _font is not None:
        app.setFont(_font)
    _theme = settings_mod.get("theme") or "dark"
    app.setStyleSheet(theme.stylesheet(_theme))
    try:
        _ic = theme.app_icon(_theme)
        if _ic is not None and not _ic.isNull():
            app.setWindowIcon(_ic)
    except Exception:
        pass
    _install_excepthook()

    global _window
    _window = MainWindow()
    _window._first_window = one_window.FirstWindow(_window)      # (a second start asks it to come forward)
    _window._follows_devices = _window._remembers_pins = True
    if settings_mod.get("parts") is not None:
        _window._follow_parts()
    else:
        _window.first_start()
    if not restore_place(_window):
        _window.show()
    fit_on_screen(_window)
    app.aboutToQuit.connect(lambda: remember_place(_window))

    # Run one-time housekeeping AFTER the window is on screen, so startup feels
    # instant: the settings migration here (cheap), the rest — which can shell
    # out to PowerShell — on a background thread.
    def _post_show():
        _migrate_settings_once()
        threading.Thread(target=_first_run_tasks, name="first-run",
                         daemon=True).start()
    QTimer.singleShot(0, _post_show)
    load_device_tabs_later()

    # Update check is on-demand via Help → Check for updates — not on
    # startup, so the app opens instantly.
    code = app.exec()
    # A worker that outlived its window (a connect still trying, a transfer
    # being cancelled) gets a moment to end; one still running then ends the
    # process here, without the teardown in which it aborted it.
    return qtutil.end_after_event_loop(code, _WORKERS_WAIT_S)


def keep_widgets_in_one_window() -> None:
    """Make only the embedded screen's own chain native Win32 child windows (call it before the QApplication).

    The embedded scrcpy window needs a native holder, and Qt by default turns every sibling of that holder into a native
    window too: in NikShBridge's window the work area, the session list, the log, the status bar and the menu bar - and the
    work area's native window lay over the screen, which stayed black (20.12., a real phone; ADB Central sets this too)."""
    QCoreApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)


def _adb_part_on() -> bool:
    from . import settings as settings_mod
    return "adb" in (settings_mod.get("parts") or [])


def start_adb_early() -> None:
    """With the ADB part on: adb's server starts now, on a thread of its own, while the
    window is still being made - its USB scan is the slow part, and devices are found
    sooner (the user, 20.12.2026). Nothing at the first start, which asks for the parts."""
    if _adb_part_on():
        from ..adb.gui.adb_path import prewarm_adb_server
        prewarm_adb_server()


def _load_device_tabs() -> None:
    import importlib
    importlib.import_module("nikshbridge.adb.gui.session")


_DEVICE_TABS_AFTER_MS = 2000


def load_device_tabs_later() -> None:
    """With the ADB part on: the code of a device's tab (some 60 modules, about a second)
    is loaded once the window is up and waiting, not when the first device is opened, on
    the window's thread in either case (Qt's pieces are made there only)."""
    if not _adb_part_on():
        return

    def load():
        try:
            _load_device_tabs()
        except Exception:                # (the first device opened loads it then, and says why)
            pass
    QTimer.singleShot(_DEVICE_TABS_AFTER_MS, load)


if __name__ == "__main__":
    raise SystemExit(main())

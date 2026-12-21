"""One phone or head unit as a tab of the window: Terminal, Logs, Files, Remote, Apps and Phone down its strip, and Displays for a device
with several screens.

:class:`AdbSession` has what the window, the Split and the Pinned tab ask of a session's page (the same as an SSH session's); what it does
with the device is :class:`.device.Device`. Terminal is there at once; the other pages are built when they are first shown, Remote as soon
as the device has answered.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager

import shiboken6
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QMessageBox

from ...gui import glyphs, labels, page_bar, qtutil, split_view
from ...gui.page_bar import FILES_PAGE, ActionButton, PageBar, PageTabs, StripPage
from . import devices, icons, looks
from .device import Device, _LazyPage, _StatePill
from .shell_page import ShellPage

# key -> the page's name in the strip, in the strip's order
PAGES = {"shell": "Terminal", "logcat": "Logcat", "files": FILES_PAGE, "controls": "Remote", "apps": "Apps", "phone": "Phone",
         "ivi": "Displays"}
_SAME = {"terminal": "shell", "mirror": "controls", "logs": "logcat", "remote": "controls", "displays": "ivi"}
MOST_TERMINALS = 8


class _Status(_StatePill):
    """The right end of the terminal's row: what the device is, or the state while it is not connected; the whole sentence as tooltip."""

    def __init__(self, text: str):
        self._facts = ""
        super().__init__(text)
        self.setObjectName("pageStatus")

    def set_facts(self, text: str) -> None:
        self._facts = text
        self.setText(self._full_text)

    def setText(self, text):  # noqa: N802 - Qt API
        super().setText(text)
        if self._facts and self.property("state") == "ok":       # (that it is connected, the dot on the tab says)
            QLabel.setText(self, self._facts)


class _Page(_LazyPage):
    """A page's place in the strip. Until the device has answered it says so; then the page is built in it at its first show."""

    def __init__(self, factory):
        super().__init__(None)
        self._make = factory
        self._note = QLabel("Connecting…")
        self._note.setObjectName("mutedHint")
        self._note.setAlignment(Qt.AlignCenter)
        self._note.setWordWrap(True)
        self.layout().addWidget(self._note)

    def say(self, text: str) -> None:
        self._note.setText(text)

    def open(self) -> None:
        """The device is there."""
        if self.page is None and self._make is not None:
            self._factory, self._make = self._make, None
            if self.isVisible():
                self.ensure_built()

    def ensure_built(self, *, show_now=True):
        if self.page is None and self._factory is not None:
            looks.dress(self)
            self._note.hide()
        return super().ensure_built(show_now=show_now)

    def release(self):
        self._make = None
        return super().release()

    def setFocus(self, reason=Qt.OtherFocusReason):  # noqa: N802 - Qt API
        (self.page if self.page is not None else super()).setFocus(reason)


class _FilesPage(_Page):
    """``close_browser`` says to the Split tab that the page is there (it is not while the session connects)."""

    def open(self) -> None:
        self.close_browser = lambda: self.page.close_panel() if self.page is not None else None
        super().open()


class _RemotePage(_Page):
    """The device's screen is a window of scrcpy's inside ours: it follows the page onto the screen, off it, and into a split."""

    mirror = None

    def event(self, event):
        done = super().event(event)
        mirror = self.mirror
        if mirror is not None:
            kind = event.type()
            if kind == QEvent.ParentChange:
                QTimer.singleShot(0, mirror.ensure_embedded)
            elif kind == QEvent.Show:
                mirror._resume_max()
            elif kind == QEvent.Hide:
                mirror._suspend_max()
                mirror.yield_keyboard()
        return done


class AdbPageBar(PageBar):
    """The strip with Reboot among its actions."""

    def action_buttons(self):
        if "reboot_button" not in self.__dict__:
            self.reboot_button = ActionButton("Reboot", "refresh", "red", "Reboot the device: system, recovery, bootloader or sideload",
                                              menu=True)
            self.reboot_button.setEnabled(False)
            self.screen_button = ActionButton("Screen", "monitor", "blue", "Open Remote and start the device's screen")
            self.screen_button.setEnabled(False)
        return [self.screen_button, self.split_button, self.pin_button, self.reconnect_button, self.reboot_button, self.more_button]

    def _offered(self, how="column"):
        offered = super()._offered(how)
        if how != "few":
            offered.insert(0, self.screen_button)
            offered.insert(-1, self.reboot_button)
        return offered


class _Terminals:
    """The session's terminals as one, for what becomes of the device."""

    def __init__(self):
        self.pages = []

    def _each(self, name, *args):
        for page in list(self.pages):
            getattr(page, name)(*args)


    def reconnect(self) -> bool:
        """The ones that are closed open again (one that runs is left alone); whether there was any."""
        closed = [page for page in self.pages if not (page.live or page.opening)]
        for page in closed:
            page.reconnect()
        return bool(closed)


for _name in ("set_handler", "pause_for_device_reboot", "pause_for_adb_restart", "hold_for_adbd_restart", "adb_restart_failed",
              "away", "give_up", "close_panel", "set_compact"):
    setattr(_Terminals, _name, lambda self, *args, _name=_name: self._each(_name, *args))


class AdbSession(Device, StripPage):
    """A tab on one device. *session*: ``{"name", "type": "adb", "serial" or "host" + "port", "server_host", "server_port"}``; without
    any of these, the only device there is. Also ``"first_page"`` ("Terminal" or "Remote") and ``"quick_cmds"`` (by commas)."""

    session_kind = "adb"
    log = Signal(str)
    connected = Signal(bool, str)        # whether the device is there, a line for a person
    failed = Signal(str)                 # it could not be connected at all
    notify = Signal(str, str)            # text, kind ("ok", "warn", "error"): a toast of the window
    ssh_setup_asked = Signal(str, dict)  # (what the window listens for on any session; never from here)
    trace = Signal(str)                  # the engine's own lines, every adb command among them: for the log alone, never a toast
    access_step = Signal(str)            # progress of "make files writable", from its worker
    screen_active = Signal(bool)         # the device's picture shows on Remote
    screen_maximized = Signal(bool)

    def __init__(self, session: dict, parent=None):
        super().__init__(parent)
        self.session = session
        self._muted = 0
        self._ready = False              # actions on the device can be used
        self._needs_reconnect = False
        self._linked = None
        self._tools = self._window = None
        self._going = False
        self._init_device(session)
        self.log.connect(self._tell)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.inner = PageTabs()
        self.page_bar = AdbPageBar(self.inner)
        self.page_bar.page_middle_clicked.connect(self._close_page_at)
        self.page_bar.page_context_menu.connect(self._page_menu)
        self.page_bar.reconnect_clicked.connect(self._manual_reconnect)
        self.page_bar.screen_button.clicked.connect(lambda: self.show_screen())
        self.page_bar.reboot_button.clicked.connect(
            lambda: self._show_reboot_menu(self.page_bar._beside(self.page_bar.reboot_button)))
        self.page_bar.more_button.clicked.disconnect()
        self.page_bar.more_button.clicked.connect(lambda: self._show_more(self.page_bar._beside(self.page_bar.more_button)))
        row.addWidget(self.page_bar)
        row.addWidget(self.inner, 1)

        self.status = _Status("Connecting…")
        self.shell = _Terminals()
        self.term_page = self._new_terminal(self.status)
        self.term = self.term_page.term
        self.inner.addTab(self.term_page, PAGES["shell"])
        self._pages = {}                 # key -> its place in the strip
        for key, kind, factory in (("logcat", _Page, self._build_logcat), ("files", _FilesPage, self._build_files),
                                   ("controls", _RemotePage, self._build_remote), ("apps", _Page, self._build_apps),
                                   ("phone", _Page, self._build_phone)):
            page = self._pages[key] = kind(factory)
            self.inner.addTab(page, PAGES[key])
        self._lazy_pages = {key: page for key, page in self._pages.items() if key != "controls"}     # (as ADB Central has them)
        if (session or {}).get("first_page") == PAGES["controls"]:
            self.inner.setCurrentIndex(self._index_of(PAGES["controls"]))
        self.inner.currentChanged.connect(self._on_inner_tab)
        # the session's key while something can be reconnected, whatever has the
        # keyboard (the session list, a button, the screen); a text box and a
        # terminal whose shell is open take it as a letter. (Only a session on
        # screen has it; of several in cells, the active one.)
        self._key = QShortcut(QKeySequence("Shift+R"), self, activated=self._manual_reconnect,
                              context=Qt.WindowShortcut)
        self._key.activatedAmbiguously.connect(self._reconnect_key_if_active)
        self._key.setEnabled(False)
        self.page_bar.set_reconnect_state(False, False)
        devices.join(self)
        self._new_connect_thread()
        QTimer.singleShot(0, self._auto_start_connect)

    @property
    def _closed(self) -> bool:
        return self._session_closed

    # ---- what the window hears ----
    @contextmanager
    def _quietly(self):
        """What these lines say is said another way already: ``connected``, ``failed``."""
        self._muted += 1
        try:
            yield
        finally:
            self._muted -= 1

    def _tell(self, line: str) -> None:
        """What an action came to is a line in the log, and a toast."""
        if self._muted or threading.current_thread() is not threading.main_thread():
            return
        for tag, kind in (("[ERROR]", "error"), ("[WARNING]", "warn"), ("[OK]", "ok")):
            text = line[len(tag):].strip()
            # ("[OK] 214 packages": a list was read, nothing the user did)
            if line.startswith(tag) and not (kind == "ok" and text[:1].isdigit()):
                self.notify.emit(text, kind)

    def _on_device_info(self, handler, info) -> None:
        with self._quietly():
            super()._on_device_info(handler, info)
        details = getattr(self, "_details", None) or {}
        model = " ".join(str(details.get(k) or "").strip() for k in ("manufacturer", "model")).strip()
        own = self.session.get("name") or ""
        address = f"{self.session.get('host') or ''}:{self.session.get('port') or 5555}"
        if handler is self.handler and model and own in (self.session.get("serial"), self.session.get("host"), address, "Device", ""):
            window = qtutil.owner_window(self)
            if hasattr(window, "rename_page"):
                window.rename_page(self, model)

    LEFT_MS = 1500                       # so long it has to be away (adbd's own restart is shorter)

    def note_tracked_devices(self, devices) -> None:
        """A terminal hears by itself that its device left. Without one that runs (the session opened on its screen, or in a host that has
        not shown it yet) adb's list says it."""
        super().note_tracked_devices(devices)
        serial = getattr(self.handler, "serial", None)
        remote = getattr(getattr(self.handler, "config", None), "is_remote_server", True)
        self._listed = any(d.serial == serial for d in devices)
        if serial and not remote and not self._listed and self._linked and not any(page.live for page in self.shell.pages):
            qtutil.single_shot(self.LEFT_MS, self, self._left)

    def _left(self) -> None:
        if not self._listed and self._linked and not self._busy() and not any(page.live for page in self.shell.pages):
            self._on_shell_lost()

    def _link(self, up: bool, text: str) -> None:
        if up is not self._linked:
            self._linked = up
            self.connected.emit(up, f"{self.session.get('name') or 'Device'}: {text}")

    def _show_reconnect(self, on: bool) -> None:
        self._needs_reconnect = bool(on)
        asking = self._reconnecting and not self._session_closed       # (a wait: Reconnect asks at once)
        self._key.setEnabled(self._needs_reconnect or asking)
        # (its button is there when there is something to reconnect; the window's menu asks whether it is enabled)
        self.page_bar.set_reconnect_state(self._needs_reconnect, asking or not self._busy())

    def _busy(self) -> bool:
        return (self._session_closed or self._reconnecting or self._adbd_busy or self._adb_restart_in_progress
                or (self.handler is None and not self._needs_reconnect))

    def _enable_actions(self, on: bool) -> None:
        self._ready = bool(on)
        self.page_bar.reboot_button.setEnabled(self._ready)
        self.page_bar.screen_button.setEnabled(self._ready)
        self._show_reconnect(False if on else self._needs_reconnect)

    def _offer_reconnect(self) -> None:
        """The device does not answer, and nobody waits for it any more."""
        self._show_reconnect(True)
        if self.handler is not None:
            self.page_bar.reboot_button.setEnabled(True)     # (recovery and bootloader take `adb reboot`, the way back)

    def _show_details(self) -> None:
        facts = self._details
        version = facts.get("android_version")
        name = " ".join(x for x in (facts.get("manufacturer"), facts.get("model")) if x)
        self.status.set_facts("  ·  ".join(x for x in (name, f"Android {version}" if version else "") if x))

    # ---- connecting ----
    def _on_connected(self, handler, info=None):
        if not self._session_closed and self.handler is None and not getattr(self, "_intro_shown", False):
            self._intro_shown = True
            self._intro_from = (handler, info)
            self.term_page.set_welcome(self._welcome)
        with self._quietly():
            super()._on_connected(handler, info)

    def _welcome(self) -> bytes:
        """The welcome block of the terminal, once, above the device's first prompt (as SSH, serial and local terminals
        have it, and ADB Central's had): NikShBridge and its version, the session's kind, the device, its Android, its
        serial or address. Made when the first prompt is there, with what is known of the device by then (the connect's
        quick identity, else the details that came after it)."""
        from ...gui import intro
        handler, info = getattr(self, "_intro_from", (None, None))
        identity = {k: v for k, v in info.items() if not str(k).startswith("_")} if isinstance(info, dict) else {}
        details = getattr(self, "_details", None) or {}
        for key in ("manufacturer", "model", "android_version", "abi"):
            if not identity.get(key) and details.get(key):
                identity[key] = details[key]
        try:
            return intro.build(intro.adb_chips(self.session, identity, getattr(handler, "serial", "") or ""),
                               self.term.cols).encode("utf-8")
        except Exception:                # (a welcome is never worth a failed shell)
            return b""

    def _on_reconnected(self, ok):
        with self._quietly():
            super()._on_reconnected(ok)

    def _wait_and_reconnect(self, **how):
        with self._quietly():
            super()._wait_and_reconnect(**how)

    def _on_fail(self, message: str) -> None:
        if self._session_closed:
            return
        self._started_connect = False            # (Reconnect tries again)
        self._show_reconnect(True)
        self.status.setText("Connect failed")
        self._linked = False
        for page in self._pages.values():
            page.say("Not connected")
        self.term_page.give_up(f"connect failed: {message}")
        with self._quietly():
            self.log.emit(f"[ERROR] {self.session.get('name')}: {message}")
        self.failed.emit(f"{self.session.get('name')}: {message}")

    def _manual_reconnect(self) -> None:
        """Reconnect in the strip and the menus, Shift+R at a closed terminal: the device where it is away, else the shell.
        While the session waits for the device, it asks the device at once."""
        if self._reconnecting and not self._session_closed:
            self.reconnect_device()
            return
        if self._busy():
            return
        if self._needs_reconnect:
            for page in self._pages.values():
                page.say("Connecting…")
            if self.handler is None:
                for page in self.shell.pages:
                    page._paused = ""
                    page._say("connecting", "33")
            self.reconnect_device()
        elif not self.shell.reconnect():
            self.term_page.restart()

    def _reconnect_key_if_active(self) -> None:
        """Shift+R with several sessions on screen (cells): the active one's."""
        current = getattr(self.window(), "_current_session_widget", None)
        if not callable(current) or current() is self:
            self._manual_reconnect()

    def _open_pages(self) -> None:
        """The device has answered: the pages can be built."""
        for page in self._pages.values():
            page.open()
        self._pages["controls"].ensure_built()

    def _build_remote(self, parent):
        self.combo_view = self._build_control_view(self.handler, place=lambda view: view.setParent(parent))
        self._pages["controls"].mirror = self.mirror_tab
        return self.combo_view

    # ---- the terminals ----
    def _new_terminal(self, status=None) -> ShellPage:
        page = ShellPage(status, quick=(self.session or {}).get("quick_cmds") or "")
        page.log.connect(self.log)
        page.lost.connect(self._on_shell_lost)
        page.access_refused.connect(self._on_access_refused)
        page.pc_command.connect(self.run_typed_on_pc)        # ("adb root" or "root" among the quick commands)
        page.adb_typed.connect(self._on_adb_typed)           # ("adb …" typed at the device prompt)
        page.reconnect_asked = self._manual_reconnect
        page.term.save_base = lambda: labels.save_name(self.session or {})     # (a host's parts of the name: project_console_link_…)
        page.term.installEventFilter(self)
        self.shell.pages.append(page)
        return page

    def add_terminal_page(self):
        """Second terminal: another shell on the device, as a page of its own. Returns it."""
        if self._session_closed or len(self.shell.pages) >= MOST_TERMINALS:
            return None
        page = self._new_terminal()
        page.set_compact(self.page_bar.is_compact())
        number = 2
        while self._index_of(f"{PAGES['shell']} {number}") >= 0:
            number += 1
        at = 1 + max(i for i in range(self.inner.count()) if self.inner.tabText(i).startswith(PAGES["shell"]))
        self.inner.insertTab(at, page, f"{PAGES['shell']} {number}")
        page.set_handler(self.handler)
        if not self._ready:
            page.pause("waiting for the device")
        self.inner.setCurrentWidget(page)
        page.focus_terminal()
        return page

    def close_terminal_page(self, page) -> bool:
        if page is self.term_page or page not in self.shell.pages:
            return False
        split_view.give_back(self, page)
        self.shell.pages.remove(page)
        page.close_panel()
        self._drop_page(page)
        return True

    def _close_terminals(self) -> None:
        self.shell.close_panel()

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.FocusIn:
            mirror = getattr(self, "mirror_tab", None)
            if mirror is not None:
                mirror.yield_keyboard()          # (a terminal takes the keyboard from the device's screen at once)
        return super().eventFilter(watched, event)

    # ---- the pages ----
    def _index_of(self, name: str) -> int:
        return next((i for i in range(self.inner.count()) if self.inner.tabText(i) == name), -1)

    def show_subtab(self, key: str) -> None:
        """Open the page *key* (one of :data:`PAGES`, or its name), where it is now."""
        key = _SAME.get(key, key)
        if key == "phone" and not self._phone_page_shown():
            self.set_phone_page(True)            # (asked for by name)
        name = PAGES.get(key, key)
        split = split_view.lent_to(self, name)
        if split is not None:
            split.reveal(self, name)
            return
        index = self._index_of(name)
        if index >= 0:
            self.inner.setCurrentIndex(index)

    def _on_inner_tab(self, index: int) -> None:
        page = self.inner.widget(index)
        if page in self.shell.pages and not self._session_closed:
            split_view.focus_terminal(self) if page is self.term_page else page.focus_terminal()

    def _drop_page(self, page) -> None:
        index = self.inner.indexOf(page)
        if index >= 0:
            self.inner.removeTab(index)
        page.setParent(None)
        page.deleteLater()

    def _phone_page_shown(self) -> bool:
        return not self._automotive or self._phone_on_head_unit

    def set_phone_page(self, shown: bool) -> None:
        """More › Phone page: a head unit opens without it."""
        self._phone_on_head_unit = bool(shown)
        self._apply_phone_page()
        if shown and self._automotive:
            self.show_subtab("phone")

    def _apply_phone_page(self) -> None:
        page, index = self._pages["phone"], self._index_of(PAGES["phone"])
        if self._phone_page_shown():
            if index < 0:
                self.inner.insertTab(self._index_of(PAGES["apps"]) + 1, page, PAGES["phone"])
        elif index >= 0:
            split_view.give_back(self, page)
            self.inner.removeTab(self._index_of(PAGES["phone"]))

    def _place_displays(self, wall) -> None:
        page = self._pages["ivi"] = _Page(lambda _parent: wall)
        self.inner.addTab(page, PAGES["ivi"])
        page.open()
        page.ensure_built()

    # ---- more Files pages ----
    def add_files_tab(self, remote_dir="", local_dir=""):
        """Another Files page on this device, in the folders given, else in those of the Files page that is open. Returns its browser."""
        from .file_browser import FileBrowser
        if self._session_closed or self.handler is None:
            return None
        if 1 + len(self._extra_files) >= self.MAX_FILES_TABS:
            self.notify.emit(f"This device has {self.MAX_FILES_TABS} Files pages open: close one to open another.", "warn")
            return None
        if not (remote_dir or local_dir):
            shown = self.inner.currentWidget()
            source = getattr(shown, "page", None) if isinstance(shown, _FilesPage) else self._built_page("files")
            remote_dir, local_dir = getattr(source, "remote_cwd", "") or "", getattr(source, "local_cwd", "") or ""

        def build(parent):
            browser = FileBrowser(self.handler, start=remote_dir or "/sdcard", local_start=local_dir or None, parent=parent,
                                  adb_gate=self._adb_gate)
            self._wire_files_page(browser)
            return browser

        number = 2
        while f"{FILES_PAGE} {number}" in self._extra_files:
            number += 1                          # (the lowest free number)
        name = f"{FILES_PAGE} {number}"
        page = _FilesPage(build)
        at = 1 + max(i for i in range(self.inner.count()) if page_bar.page_name(self.inner.tabText(i)).startswith(FILES_PAGE))
        self.inner.insertTab(at, page, name)
        page.open()
        browser = self._extra_files[name] = page.ensure_built()
        self.inner.setCurrentWidget(page)
        return browser

    open_files_tab = add_files_tab

    def close_files_tab(self, browser, ask: bool = True) -> bool:
        """Close a Files page opened by :meth:`add_files_tab`; with copies still running it asks first."""
        name = next((n for n, b in self._extra_files.items() if b is browser or b.parentWidget() is browser), None)
        if name is None:
            return False
        browser = self._extra_files[name]
        active = sum(1 for item in browser.transfers if item.active)
        if ask and active and QMessageBox.question(
                self, "Close Files page", f"{page_bar.strip_name(name)} is still copying ({active} transfer{'' if active == 1 else 's'} "
                "running or queued).\n\nClose it and cancel them?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        if self._extra_files.pop(name, None) is None:        # (the session closed meanwhile)
            return False
        page = browser.parentWidget()
        split_view.give_back(self, page)
        browser.close_panel()
        self._drop_page(page)
        return True

    # ---- the strip ----
    def _close_page_at(self, index: int) -> None:
        page = split_view.real_page(self, self.inner.widget(index))
        self.close_terminal_page(page) or self.close_files_tab(page)

    def _page_menu(self, index: int, pos) -> None:
        page = split_view.real_page(self, self.inner.widget(index))
        menu = QMenu(self)
        if page in self.shell.pages:
            menu.addAction(glyphs.icon("terminal", "teal"), "Second terminal", self.add_terminal_page)
            if page is not self.term_page:
                menu.addAction(glyphs.close_icon(), "Close this terminal", lambda: self.close_terminal_page(page))
        elif isinstance(page, _FilesPage):
            menu.addAction(glyphs.icon("folder-plus", "blue"), "New Files page",
                           lambda: self.add_files_tab()).setEnabled(self.handler is not None)
            if page.page in self._extra_files.values():
                menu.addAction(glyphs.close_icon(), "Close this Files page", lambda: self.close_files_tab(page))
        if not menu.isEmpty():
            menu.exec(pos)
        menu.deleteLater()

    def set_compact(self, compact: bool) -> None:
        """View › Layout: Compact (icons only, slimmer rows) or Standard."""
        self.page_bar.set_compact(compact)
        self.shell.set_compact(compact)

    def _fill_reboot(self, menu) -> None:
        for label, mode in (("System", None), ("Recovery", "recovery"), ("Bootloader", "bootloader"), ("Sideload", "sideload")):
            menu.addAction(label, lambda mode=mode: self.reboot(mode))

    def _show_reboot_menu(self, pos) -> None:
        menu = QMenu(self)
        self._fill_reboot(menu)
        menu.exec(pos)
        menu.deleteLater()

    def _show_more(self, pos) -> None:
        """More: the device's actions, then what the window offers for any tab."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        self.fill_more(menu)
        window = qtutil.owner_window(self)
        fill = getattr(window, "fill_page_menu", None)
        if callable(fill):
            menu.addSeparator()
            fill(menu, self)
        menu.exec(pos)
        menu.deleteLater()

    def fill_more(self, menu) -> None:
        """What can be done with the device, added to *menu* (once: the window's own menu for a session may ask for it, too)."""
        if menu.property("deviceActions"):
            return
        menu.setProperty("deviceActions", True)

        def add(where, glyph, tone, text, call, tip="", ready=True):
            action = where.addAction(icons.icon(glyph, tone), text, call)
            if tip:
                action.setToolTip(tip)
            action.setEnabled(self._ready if ready else True)
            return action

        add(menu, "camera", "teal", "Screenshot", self.screenshot, "Save a picture of the device's screen")
        add(menu, "monitor", "blue", "Show the screen", self.show_screen, "Open Remote and start the device's screen")
        add(menu, "external", "blue", "Open the screen in a separate window", lambda: self.mirror(embed=False))
        add(menu, "displays", "teal", "Choose a device display…", self.mirror_choose_display)
        menu.addSeparator()
        add(menu, "terminal", "teal", "Second terminal", self.add_terminal_page, "Another shell on this device, as a page of its own",
            ready=False)
        window = qtutil.owner_window(self)
        if hasattr(window, "open_local_terminal"):
            config = getattr(self.handler, "config", None)
            add(menu, "monitor", "blue", "Console of this PC for this device", lambda: window.open_local_terminal(device={
                "serial": getattr(config, "serial", "") or self.session.get("serial") or "", "server_host": self.session.get("server_host") or "",
                "server_port": self.session.get("server_port") or 5037}), "PowerShell or cmd in which adb means this device")
        if self._automotive:
            phone = menu.addAction("Phone page")
            phone.setCheckable(True)
            phone.setChecked(self._phone_page_shown())
            phone.setToolTip("A head unit opens without its Phone page; this shows it")
            phone.toggled.connect(self.set_phone_page)
        menu.addSeparator()
        add(menu, "heart", "red", "Device health…", self.show_health, "Battery, temperature, memory, CPU and uptime in one snapshot")
        add(menu, "chip", "blue", "Build details…", self.show_build, "Build identity, software version, kernel, and Android properties")
        add(menu, "wifi", "teal", "Go wireless (USB → Wi-Fi)", self.go_wireless)
        add(menu, "bug", "orange", "Capture bugreport…", self.capture_bugreport)
        root = menu.addMenu(icons.icon("shield", "amber"), "Root and mount")
        root.setToolTipsVisible(True)
        root.setEnabled(self._ready)
        root.addAction("adb root", lambda: self._adbd_action("root", lambda h: h.root(safe=True)))
        root.addAction("adb unroot", lambda: self._adbd_action("unroot", lambda h: h.unroot(safe=True)))
        root.addAction("Make files writable…", lambda: self.make_files_writable()).setToolTip(
            "Choose adb root, disable-verity and remount; reboots when needed")
        root.addSeparator()
        root.addAction("adb remount (rw)", lambda: self._op("remount", lambda h: h.remount(safe=True)))
        root.addAction("mount -o remount,rw /", lambda: self._op("mount rw", lambda h: h.mount_rw(safe=True)))
        root.addSeparator()
        root.addAction("adb disable-verity  (sync + reboot)", lambda: self._verity(False))
        root.addAction("adb enable-verity  (sync + reboot)", lambda: self._verity(True))
        if self.page_bar.isHidden():             # (in the Pinned tab: its button is not on screen)
            reboot = menu.addMenu(glyphs.icon("refresh", "red"), "Reboot")
            reboot.setEnabled(self.page_bar.reboot_button.isEnabled())
            self._fill_reboot(reboot)
        menu.addSeparator()
        watch = devices.watch()
        if watch is not None:
            add(menu, "refresh", "green", "Restart the adb server", watch.restart_server, "For a device that does not show or answer",
                ready=False)
        add(menu, "download", "blue", "adb and scrcpy…", self.show_tools, "Which adb and scrcpy run, and their updates", ready=False)

    def show_tools(self) -> None:
        from .tools_window import ToolsWindow
        if self._tools is None:
            self._tools = looks.dress(ToolsWindow(self, log=self.log.emit))
        self._tools.show()
        self._tools.raise_()
        self._tools.activateWindow()

    # ---- on screen ----
    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        window = self._window = self.window()
        if getattr(window, "_screen_ties", None) is None:
            from . import window_ties
            window._screen_ties = window_ties.start(window) or False    # (keeps the window free of a scrcpy that hangs inside it)

    # ---- the end ----
    def close_session(self) -> None:
        """Close the pages, the shells and the screen; never waits."""
        if self._session_closed:
            return
        devices.leave(self)
        self._key.setEnabled(False)
        for key in ("controls", "ivi"):
            if key in self._pages:
                self._pages[key].release()
        super().close_session()

    def deleteLater(self) -> None:  # noqa: N802 - Qt API
        """The window is done with the tab. scrcpy's own window may still be closing, or a recording be on its way to this PC: the tab is kept,
        hidden in the window it was in, until they have ended (destroyed before that, it would wait for scrcpy, and the window with it)."""
        if self._going:
            super().deleteLater()
            return
        self._going = True
        from .mirror_panel import MirrorPanel, delete_when_released
        window = self._window
        if window not in (None, self) and shiboken6.isValid(window) and self.parent() is None \
                and any(panel.still_closing() for panel in self.findChildren(MirrorPanel)):
            self.setParent(window)
        delete_when_released(self)


def finish(window) -> None:
    """Before the program ends, with the sessions of *window* closed: waits for recordings on their way to this PC (a dialog names them),
    then ends what is left of scrcpy, and adb's server if the settings say so."""
    from .mirror_panel import finish_recordings
    finish_recordings(window)
    devices.finish()

"""App manager: list packages, install (APK/splits), uninstall, clear, start, stop."""

from __future__ import annotations

import os
import time

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLineEdit,
                               QListView, QListWidget, QListWidgetItem, QCheckBox, QLabel,
                               QFrame, QFileDialog, QMessageBox, QToolButton, QButtonGroup,
                               QStyledItemDelegate, QStyleOptionViewItem)

from . import busy
from . import settings as settings_mod
from .icons import icon
from .qtutil import close_jobs, page_toolbar, run_job, unwrap

# What `adb install` takes (APEX modules install the same way).
_INSTALLABLE = (".apk", ".apex")

# How the packages are laid out (the "apps_view" setting); the first is the
# default.  List: one name per row.  Columns: the names run top to bottom,
# then on into the next column, across the whole page.
VIEWS = ("list", "columns")
_ROW_H = 26  # px, one package row in either view
_ICON = 16
# Columns: as wide as the longest name shown, within these (px).  A longer
# name is cut short with "…" and shows whole in its tooltip.
_COLUMN_MIN, _COLUMN_MAX = 220, 360
# Columns: room between a highlighted row and the next column.
_COLUMN_GAP = 6
# Set on the list itself: with the theme's padded rows (5 px 8 px, 44 px in
# all) a page showed 13 names.
_LIST_CSS = "QListWidget::item { padding: 0px 6px; border-radius: 4px; }"


class _RowDelegate(QStyledItemDelegate):
    """Package rows _ROW_H high; *gap* px of a row's right edge stay empty."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.gap = 0

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), _ROW_H)

    def paint(self, painter, option, index):
        if self.gap:
            option = QStyleOptionViewItem(option)
            option.rect = option.rect.adjusted(0, 0, -self.gap, 0)
        super().paint(painter, option, index)


def _glyph(name, tone, size=16):
    """A non-interactive, theme-following icon (a flat #iconButton)."""
    b = QToolButton()
    b.setObjectName("iconButton")
    b.setIcon(icon(name, tone))
    b.setIconSize(QSize(size, size))
    b.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    b.setFocusPolicy(Qt.NoFocus)
    return b


def _unwrap_packages(res) -> list:
    res = unwrap(res)
    if not isinstance(res, list):
        raise RuntimeError("ADB did not return a package list")
    return res


class AppsPanel(QWidget):
    # A listing that has not answered after this long is taken as stuck (a
    # device that went away, adb restarting): Refresh starts another instead
    # of waiting behind it.
    _STUCK_S = 8.0
    # A failed listing is tried again by itself, this long after each failure
    # (adb restarting, as after an adb update, takes a few seconds).
    _RETRY_MS = (2000, 6000)
    _RETRIES = 2
    # Shown again after this long, the page lists again: an app installed
    # another way (the phone, another program) shows up.
    _STALE_S = 10.0
    log = Signal(str)
    # Routine chatter for the log panel only — never a toast. The window
    # shows ONE activity toast at a time, so a package count emitted right
    # after an action replaced that action's result before it was read.
    trace = Signal(str)

    def __init__(self, handler, automotive=False, parent=None, *, adb_gate=None):
        """*adb_gate* (optional, from the device tab) has ``wrap(fn)``: device
        jobs then wait for one of the tab's adb slots before starting adb."""
        super().__init__(parent)
        self.handler = handler
        self._adb_gate = adb_gate
        self._jobs = []
        self._closed = False
        # Each refresh gets a generation; an older (slower) listing that
        # finishes after a newer one must not overwrite the newer result.
        self._list_generation = 0
        # One `pm list packages` at a time: refreshes requested while one runs
        # (Third-party toggled twice, Refresh clicked repeatedly) collapse into
        # a single follow-up listing instead of one adb process per click.
        self._listing = False
        self._refresh_pending = False
        # The listing that runs: one abandoned as stuck (see refresh) finds
        # another token here when it ends, and is ignored.
        self._listing_token = 0
        self._listing_started = 0.0
        self._listed_at = None  # monotonic time of the last listing that arrived
        self._retries_left = self._RETRIES
        self._expect_new = None  # the packages before an install (see _install)
        self._setting_automotive_default = False
        self._third_user_changed = False
        self._all = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # One page toolbar: Install left, the package filter in the middle,
        # then the actions that apply to the selected package on the right.
        # It wraps instead of widening the window when the tab is narrow.
        toolbar, top = page_toolbar()
        self.btn_install = self._button("Install APK(s)…", self._install, "ok",
                                        "Install one APK, several apps, or the split APKs "
                                        "of one app together",
                                        "download", "on-accent")
        self.filt = QLineEdit()
        self.filt.setPlaceholderText("Filter packages…")
        self.filt.setMinimumWidth(140)
        self.filt.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.filt.textChanged.connect(self._apply_filter)
        # On automotive / IVI builds nearly EVERYTHING is a preinstalled system
        # app — a third-party-only default showed a near-empty, useless list
        # there, so show all apps on those devices.
        self.third = QCheckBox("Third-party only")
        self.third.setChecked(not automotive)
        self.third.setToolTip(
            "Untick to include system / preinstalled apps — "
            "on IVI head units almost every app is one."
        )
        self.third.toggled.connect(self._on_third_toggled)
        self.btn_refresh = self._button("Refresh", self.refresh, "ghost",
                                        "Reload the package list from the device",
                                        "refresh", "green")
        self.btn_start = self._button("Start", self._start, "ghost", "Launch the selected app",
                                      "play", "green")
        self.btn_stop = self._button("Stop", self._stop, "ghost", "Force-stop the selected app",
                                     "stop", "amber")
        self.btn_clear = self._button("Clear data", self._clear, "ghost",
                                      "Clear all data of the selected app", "eraser", "red")
        self.btn_uninstall = self._button("Uninstall", self._uninstall, "danger",
                                          "Uninstall the selected app", "trash", "on-danger")
        top.addWidget(self.btn_install)
        top.addSpacing(8)
        top.addWidget(self.filt, 1)
        top.addWidget(self.third)
        top.addWidget(self.btn_refresh)
        top.addWidget(self._build_view_switch())
        top.addSpacing(8)
        for b in (self.btn_start, self.btn_stop, self.btn_clear, self.btn_uninstall):
            top.addWidget(b)
        lay.addWidget(toolbar)

        # The package list sits in a card with a header row and a live count.
        body = QVBoxLayout()
        body.setContentsMargins(12, 12, 12, 12)
        card = QFrame()
        card.setObjectName("card")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(0, 0, 0, 0)
        card_lay.setSpacing(0)
        header = QWidget()
        header.setObjectName("cardHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        header_lay = QHBoxLayout(header)
        header_lay.setContentsMargins(12, 8, 12, 8)
        header_lay.setSpacing(6)
        title = QLabel("Installed packages")
        title.setObjectName("cardTitle")
        self.count = QLabel("")
        self.count.setObjectName("mutedHint")
        header_lay.addWidget(_glyph("apps", "orange"))
        header_lay.addWidget(title)
        header_lay.addStretch(1)
        header_lay.addWidget(self.count)
        card_lay.addWidget(header)

        # Every package row shares one (theme-following) icon instance.
        self._pkg_icon = icon("apps", "orange")
        self.list = QListWidget()
        self.list.setContentsMargins(4, 4, 4, 4)
        self.list.setStyleSheet(_LIST_CSS)
        self.list.setIconSize(QSize(_ICON, _ICON))
        self._delegate = _RowDelegate(self.list)
        self.list.setItemDelegate(self._delegate)
        self.list.setUniformItemSizes(True)
        self.list.setFlow(QListView.TopToBottom)
        # Columns: a taller or shorter page holds more or fewer rows a column.
        self.list.setResizeMode(QListView.Adjust)
        self.list.currentItemChanged.connect(lambda *_: self._sync_actions())
        list_box = QVBoxLayout()
        list_box.setContentsMargins(6, 6, 6, 6)
        list_box.addWidget(self.list)
        list_box.addWidget(self._build_empty_state(), 1)
        card_lay.addLayout(list_box, 1)
        body.addWidget(card)
        lay.addLayout(body, 1)

        self._listed = False  # a package listing has arrived at least once
        self._loaded = False  # load lazily on first view (keeps connect fast)
        self._packages_shown = False  # the rows are packages, not "Loading…"
        self.set_view(settings_mod.get("apps_view"))
        self._sync_actions()

    def _build_view_switch(self):
        """List / Columns: two icon buttons, one of them pressed."""
        switch = QWidget()
        row = QHBoxLayout(switch)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self._view = VIEWS[0]
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self.view_buttons = {}
        for view, label in (("list", "List"), ("columns", "Columns")):
            b = QToolButton()
            b.setObjectName("iconButton")
            b.setCheckable(True)
            b.setIcon(icon(view, "blue"))
            b.setIconSize(QSize(16, 16))
            b.setToolTip(label)
            b.setAccessibleName(label)
            b.clicked.connect(lambda _=False, v=view: self._choose_view(v))
            self._view_group.addButton(b)
            row.addWidget(b)
            self.view_buttons[view] = b
        return switch

    def _choose_view(self, view):
        """The user picked a view: shown, and kept for the next Apps page."""
        self.set_view(view)
        try:
            settings_mod.set("apps_view", view)
        except Exception as exc:
            # The page shows it until it closes; only saving it failed.
            self.trace.emit(f"[WARNING] Could not save the Apps view: {exc}")

    def view(self) -> str:
        """The view shown: "list" or "columns"."""
        return self._view

    def set_view(self, view) -> None:
        """Show the packages as a List or in Columns (anything else: List).
        The selected package stays selected and in sight."""
        self._view = view if view in VIEWS else VIEWS[0]
        button = self.view_buttons[self._view]
        if not button.isChecked():
            button.setChecked(True)
        self._lay_out_list()
        current = self.list.currentItem()
        if current is not None:
            self.list.scrollToItem(current)

    def _lay_out_list(self):
        """Lay the rows out for the view.  Columns only while the rows are
        packages: a status row ("Loading…", an error) is one row across."""
        lst = self.list
        if self._view == "columns" and self._packages_shown and lst.count():
            width = self._column_width()
            self._delegate.gap = _COLUMN_GAP
            lst.setWrapping(True)
            lst.setGridSize(QSize(width, _ROW_H))
        else:
            self._delegate.gap = 0
            lst.setWrapping(False)
            lst.setGridSize(QSize())

    def _column_width(self):
        """The width of a column: room for the longest name shown, within
        _COLUMN_MIN.._COLUMN_MAX."""
        lst = self.list
        lst.ensurePolished()
        metrics = lst.fontMetrics()
        longest = max(range(lst.count()),
                      key=lambda row: metrics.horizontalAdvance(lst.item(row).text()))
        option = QStyleOptionViewItem()
        lst.initViewItemOption(option)
        needed = lst.itemDelegate().sizeHint(option, lst.model().index(longest, 0)).width()
        return max(_COLUMN_MIN, min(_COLUMN_MAX, needed + _COLUMN_GAP))

    def _build_empty_state(self):
        """Shown instead of the list when a listing (or the filter) has no rows."""
        self.empty = QWidget()
        v = QVBoxLayout(self.empty)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(6)
        v.addStretch(1)
        v.addWidget(_glyph("search", "orange", 40), 0, Qt.AlignHCenter)
        self.empty_title = QLabel("")
        self.empty_title.setObjectName("cardTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_hint = QLabel("")
        self.empty_hint.setObjectName("mutedHint")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        v.addWidget(self.empty_title)
        v.addWidget(self.empty_hint)
        v.addStretch(2)
        self.empty.setVisible(False)
        return self.empty

    def _show_list(self):
        self.empty.setVisible(False)
        self.list.setVisible(True)

    def _show_empty(self, title, hint):
        self.empty_title.setText(title)
        self.empty_hint.setText(hint)
        self.list.setVisible(False)
        self.empty.setVisible(True)

    def _status_row(self, text, name, tone):
        """A non-package row ("Loading…", errors); never selectable as a package."""
        self._show_list()
        self._packages_shown = False
        self.list.addItem(QListWidgetItem(icon(name, tone), text))
        self._lay_out_list()

    @staticmethod
    def _button(label, slot, role, tip, icon_name=None, tone=None):
        b = QPushButton(label)
        b.setProperty("role", role)
        b.setToolTip(tip)
        if icon_name:
            b.setIcon(icon(icon_name, tone))
        b.clicked.connect(lambda _=False: slot())
        return b

    def _sync_actions(self):
        """Package actions are only enabled while a real package is selected."""
        has_pkg = self._selected() is not None
        for b in (self.btn_start, self.btn_stop, self.btn_clear, self.btn_uninstall):
            b.setEnabled(has_pkg)

    def _update_count(self):
        shown, total = self.list.count(), len(self._all)
        if not total:
            self.count.setText("")
        elif shown == total:
            self.count.setText(f"{total} packages")
        else:
            self.count.setText(f"{shown} of {total} packages")

    def showEvent(self, event):
        super().showEvent(event)
        if not self._loaded:
            self._loaded = True
            self.refresh()
        elif (not self._listing and self._listed_at is not None
              and time.monotonic() - self._listed_at > self._STALE_S):
            # (quietly: the rows, the selected package and the scroll stay)
            self.refresh(announce=False, quiet=True)

    def _device_job(self, fn):
        return self._adb_gate.wrap(fn) if self._adb_gate is not None else fn

    def refresh(self, *, announce: bool = True, retry: bool = False, quiet: bool = False):
        """Re-list the packages.

        *announce* False keeps the resulting count out of the toast/status
        bar: the action that asked for the refresh has already reported
        itself, and its message is the one worth showing.  *retry*: asked by
        the page itself after a failed listing (it keeps the retries left).
        *quiet*: the rows stay while it lists, and the package selected and
        the scroll come back after (the page shown again after a while went
        to Loading…, its selection and the actions on it gone)."""
        if self._closed:
            return
        if not retry:
            self._retries_left = self._RETRIES
        self._announce_count = announce
        if quiet and self._listed and self.list.count():
            self._keep = (self._selected(), self.list.verticalScrollBar().value())
        else:
            self._keep = None
            self.list.clear()
            self._status_row("Loading…", "refresh", "dim")
            self._sync_actions()
        self._list_generation += 1
        if self._listing and time.monotonic() - self._listing_started < self._STUCK_S:
            self._refresh_pending = True  # listed when the running one ends
            return
        # Nothing runs, or the running one is stuck: it is left to end by
        # itself, and its answer is ignored (another token).
        self._start_listing()

    def _start_listing(self):
        self._listing = True
        self._refresh_pending = False
        self._listing_token += 1
        token = self._listing_token
        self._listing_started = time.monotonic()
        third = self.third.isChecked()
        generation = self._list_generation
        handler = self.handler
        run_job(
            self._jobs,
            self._device_job(
                lambda: _unwrap_packages(handler.list_packages(third_party=third, safe=True))
            ),
            lambda pkgs, g=generation, t=token: self._listing_done(g, pkgs, None, t),
            lambda message, g=generation, t=token: self._listing_done(g, None, message, t),
        )

    def _listing_done(self, generation, pkgs, message, token=None):
        if token is not None and token != self._listing_token:
            return  # abandoned as stuck: a newer listing runs
        self._listing = False
        if self._closed:
            return
        if self._refresh_pending:
            self._start_listing()  # newer settings: this result is stale anyway
            return
        if message is None:
            self._on_packages(generation, pkgs)
        else:
            self._on_packages_failed(generation, message)

    def _on_packages(self, generation, pkgs):
        if self._closed or generation != self._list_generation:
            return
        self._all = pkgs
        self._listed = True
        self._listed_at = time.monotonic()
        self._retries_left = self._RETRIES
        new = []
        if self._expect_new is not None:
            new = sorted(set(pkgs) - self._expect_new)
            self._expect_new = None
        if new and self.filt.text().strip() and not any(
                self.filt.text().strip().lower() in p.lower() for p in new):
            self.filt.blockSignals(True)  # the filter would hide what was installed
            self.filt.clear()
            self.filt.blockSignals(False)
        self._apply_filter(self.filt.text())
        keep, self._keep = getattr(self, "_keep", None), None
        if keep is not None and not new:
            selected, scroll = keep
            if selected in pkgs:
                self._select_package(selected)
            self.list.verticalScrollBar().setValue(scroll)
            self._sync_actions()
        if new:
            self._select_package(new[0])
            self.trace.emit("[OK] now installed: " + ", ".join(new))
        count = f"[OK] {len(pkgs)} packages"
        if getattr(self, "_announce_count", True):
            self.log.emit(count)
        else:
            self.trace.emit(count)

    def _on_packages_failed(self, generation, message):
        if self._closed or generation != self._list_generation:
            return
        self.list.clear()
        if self._retries_left > 0:
            delay = self._RETRY_MS[self._RETRIES - self._retries_left]
            self._retries_left -= 1
            self._status_row("Could not list packages — trying again…", "refresh", "amber")
            self.trace.emit("[WARNING] packages: " + message)
            QTimer.singleShot(delay, self._retry_listing)
        else:
            self._status_row("Could not list packages — Refresh tries again (see the log)",
                             "alert", "red")
            self.log.emit("[ERROR] packages: " + message)
        self._update_count()
        self._sync_actions()

    def _retry_listing(self):
        if not self._closed and not self._listing:
            self.refresh(announce=False, retry=True)

    def _select_package(self, pkg: str) -> None:
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.text() == pkg:
                self.list.setCurrentItem(item)
                self.list.scrollToItem(item)
                return

    def _on_third_toggled(self, _checked):
        if not self._setting_automotive_default:
            self._third_user_changed = True
        if self._loaded:
            self.refresh()

    def set_automotive_default(self, automotive: bool) -> None:
        """Apply delayed device identity without overriding a user choice."""
        if self._third_user_changed:
            return
        wanted = not bool(automotive)
        if self.third.isChecked() == wanted:
            return
        self._setting_automotive_default = True
        try:
            blocker = QSignalBlocker(self.third)
            self.third.setChecked(wanted)
            del blocker
        finally:
            self._setting_automotive_default = False
        if self._loaded:
            self.refresh()

    def _apply_filter(self, text):
        raw = (text or "").strip()
        text = raw.lower()  # " chrome" (a pasted name) matches like "chrome"
        self.list.clear()
        for p in self._all:
            if not text or text in p.lower():
                item = QListWidgetItem(self._pkg_icon, p)
                item.setToolTip(p)  # whole, where a column cuts it short
                self.list.addItem(item)
        self._packages_shown = True
        self._lay_out_list()
        self._update_count()
        self._sync_actions()
        if not self._listed or self.list.count():
            self._show_list()
            return
        system_tip = ("Untick Third-party only to include system apps."
                      if self.third.isChecked() else "")
        if self._all:
            self._show_empty(f"No packages match “{raw}”",
                             " ".join(filter(None, ("Try a shorter filter.", system_tip))))
        else:
            self._show_empty("No packages found", system_tip or "The device reported no packages.")

    def _selected(self):
        """The selected package name; None for no selection or a status row."""
        it = self.list.currentItem()
        if it is None or it.text() not in self._all:
            return None
        return it.text()

    def _install(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Select APK(s)", filter="APK files (*.apk);;All files (*)"
        )
        if not files:
            return
        # adb installs .apk files (and .apex modules) only: a bundle - .apks,
        # .apkm, .xapk - is a zip of APKs that has to be unpacked first
        others = [f for f in files if os.path.splitext(f)[1].lower() not in _INSTALLABLE]
        if others:
            names = ", ".join(os.path.basename(f) for f in others[:3])
            if len(others) > 3:
                names += f" +{len(others) - 3} more"
            QMessageBox.warning(
                self, "Install APK",
                f"Not an APK file: {names}\n\nadb installs .apk files only. Unpack an app "
                "bundle (.apks, .apkm, .xapk) and select the APK files inside it.")
            return
        handler = self.handler
        splits = False
        if len(files) > 1:
            splits = self._ask_splits(files)
            if splits is None:
                return
        if splits:

            def fn():
                return handler.install_multiple(files, grant_perms=True, safe=True)
        elif len(files) > 1:

            def fn():
                # separate apps: one after another, each on its own
                failed = []
                for path in files:
                    res = handler.install(path, grant_perms=True, safe=True)
                    if not getattr(res, "success", True):
                        failed.append(f"{os.path.basename(path)}: {res.error}")
                if failed:
                    raise RuntimeError(f"{len(files) - len(failed)} of {len(files)} installed; "
                                       + "; ".join(failed))
                return f"{len(files)} apps installed"
        else:

            def fn():
                return handler.install(files[0], grant_perms=True, safe=True)

        self.log.emit(f"[INFO] Installing {len(files)} APK(s)…")
        # An install can push hundreds of MB for minutes: like a file transfer
        # it takes no adb slot, so listings, Reboot and Health never queue
        # behind it.
        names = ", ".join(os.path.basename(f) for f in files[:2])
        if len(files) > 2:
            names += f" +{len(files) - 2} more"
        fn = busy.while_running("install", getattr(handler, "serial", ""), names, fn)
        self._do(fn, f"install {names}", refresh=True, gated=False)

    def _ask_splits(self, files):
        """Several APKs: True for the split APKs of ONE app (installed together,
        ``adb install-multiple``), False for separate apps, None to cancel.

        install-multiple puts every file into one package, so two different
        apps sent that way both failed; only the user knows which it is."""
        names = [os.path.basename(f).lower() for f in files]
        # the usual names of split APKs: base.apk, split_config.arm64_v8a.apk
        looks_split = any(n == "base.apk" or n.startswith("split_") or "config." in n
                          for n in names)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Install APKs")
        box.setText(f"Install {len(files)} APK files as separate apps, or as the parts "
                    "(split APKs) of one app?")
        separate = box.addButton("Separate apps", QMessageBox.AcceptRole)
        parts = box.addButton("Parts of one app", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(parts if looks_split else separate)
        box.exec()
        clicked = box.clickedButton()
        box.deleteLater()
        if clicked is parts:
            return True
        if clicked is separate:
            return False
        return None

    def _uninstall(self):
        pkg = self._selected()
        if not pkg:
            return
        if QMessageBox.question(self, "Uninstall", f"Uninstall {pkg}?") == QMessageBox.Yes:
            self._do(lambda h=self.handler: h.uninstall(pkg, safe=True), "uninstall", refresh=True)

    def _clear(self):
        pkg = self._selected()
        if (
            pkg
            and QMessageBox.question(self, "Clear data", f"Clear all data for {pkg}?")
            == QMessageBox.Yes
        ):
            self._do(lambda h=self.handler: h.clear_app(pkg, safe=True), "clear")

    def _start(self):
        pkg = self._selected()
        if pkg:
            self._do(lambda h=self.handler: h.start_app(pkg, safe=True), "start")

    def _stop(self):
        pkg = self._selected()
        if pkg:
            self._do(lambda h=self.handler: h.stop_app(pkg, safe=True), "stop")

    def _do(self, fn, label, refresh=False, *, gated=True):
        """Run a package action; *gated* False: it takes no adb slot."""
        if self._closed:
            return

        def done(message):
            self.log.emit(f"[OK] {label}: {message}")
            if refresh and label.startswith("install") and self._listed:
                # what the install adds is shown (known only against a listing)
                self._expect_new = set(self._all)
            if refresh:
                # quiet: this action's result is the news, not the new count
                self.refresh(announce=False)

        def job():
            return str(unwrap(fn()))

        run_job(
            self._jobs,
            self._device_job(job) if gated else job,
            done,
            lambda message: self.log.emit(f"[ERROR] {label}: " + message),
        )

    def close_panel(self):
        """Detach running jobs (no waiting on the UI thread) and drop the list."""
        self._closed = True
        self._refresh_pending = False
        close_jobs(self._jobs)
        self._all = []
        self.list.clear()

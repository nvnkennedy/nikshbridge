"""Small file helpers for the GUI: open a saved file, reveal it in the file
manager, and a 'Saved' popup offering both."""

from __future__ import annotations

import os
import re
import sys
import subprocess
import threading
import html

from . import notices


def _known_dir(location: str, folder: str) -> str:
    """The system's own answer for a user folder (``QStandardPaths.<location>``),
    else ``~/<folder>``, else the home directory: always a real directory.

    ``~/Desktop`` is not where Windows keeps a Desktop that OneDrive backs up
    (``~\\OneDrive\\Desktop``), and Linux desktops name the folders in the
    user's language; the system knows where they really are."""
    d = ""
    try:
        from PySide6.QtCore import QStandardPaths

        d = QStandardPaths.writableLocation(getattr(QStandardPaths, location)) or ""
    except Exception:
        d = ""
    if not d or not os.path.isdir(d):
        cand = os.path.join(os.path.expanduser("~"), folder)
        d = cand if os.path.isdir(cand) else os.path.expanduser("~")
    return d


def download_dir() -> str:
    """The user's Downloads folder — where saved files SHOULD land (screenshots,
    recordings, pulled files, logs…), not some arbitrary place. Falls back to
    ~/Downloads, then the home directory, and always returns a real directory."""
    return _known_dir("DownloadLocation", "Downloads")


def desktop_dir() -> str:
    """The user's Desktop folder, wherever the system keeps it (see
    :func:`_known_dir`); the home directory when there is none."""
    return _known_dir("DesktopLocation", "Desktop")


def download_path(filename: str) -> str:
    """A full path in the Downloads folder for *filename* (a bare name)."""
    return os.path.join(download_dir(), filename)


def _reaped(proc) -> None:
    """Wait for the opener *proc* on a daemon thread: ``open`` and ``xdg-open``
    hand the file over and exit, and an exited child nobody waits for stays
    behind as a zombie process."""
    threading.Thread(target=proc.wait, name="opener-reaper", daemon=True).start()


def open_path(path: str) -> None:
    """Open *path* with its default application."""
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            _reaped(subprocess.Popen(["open", path]))
        else:
            _reaped(subprocess.Popen(["xdg-open", path]))
    except Exception:
        pass


def reveal_path(path: str) -> None:
    """Show *path* selected in the OS file manager (Explorer / Finder / …)."""
    path = os.path.normpath(path)
    try:
        if sys.platform == "win32":
            # explorer needs the comma glued to /select and a quoted path
            _reaped(subprocess.Popen('explorer /select,"%s"' % path))
        elif sys.platform == "darwin":
            _reaped(subprocess.Popen(["open", "-R", path]))
        else:
            _reaped(subprocess.Popen(["xdg-open", os.path.dirname(path) or "."]))
    except Exception:
        pass


LOG_FILE_FILTER = "Log files (*.log);;Text files (*.txt);;All files (*)"


def _alive(widget) -> bool:
    """True while *widget*'s C++ object still exists (None counts as alive)."""
    if widget is None:
        return True
    try:
        import shiboken6

        return shiboken6.isValid(widget)
    except Exception:  # pragma: no cover - shiboken6 always ships with PySide6
        return True


def ask_save_path(parent, title: str, default_name: str, file_filter: str = LOG_FILE_FILTER,
                  suffix: str = "") -> str:
    """Ask for a destination (pre-filled in Downloads); '' when cancelled."""
    from PySide6.QtWidgets import QFileDialog

    path, _ = QFileDialog.getSaveFileName(parent, title, download_path(default_name), file_filter)
    if path and suffix and not os.path.splitext(path)[1]:
        path += suffix
    return path or ""


def write_file_async(parent, path: str, write, *, what: str = "file", title: str = "Save",
                     on_saved=None, on_failed=None, notify: bool = True):
    """Run ``write(path)`` off the UI thread, then report the outcome.

    Success shows a non-blocking saved toast (and calls ``on_saved(path)``);
    failure shows a warning with the real error (and calls
    ``on_failed(message)``).  If *parent* was closed in the meantime the
    outcome is still reported (unparented) but the callbacks are skipped.
    Snapshot any widget state BEFORE calling this — *write* runs on a worker
    thread and must not touch widgets.
    """
    from . import busy
    from .qtutil import FunctionThread, park_thread

    job = FunctionThread(busy.while_running("save", "", os.path.basename(path),
                                            lambda: write(path)))

    def done(_result):
        alive = _alive(parent)
        if notify:
            saved_toast(parent if alive else None, path, what)
        if alive and on_saved is not None:
            on_saved(path)

    def fail(message):
        from PySide6.QtWidgets import QMessageBox

        alive = _alive(parent)
        QMessageBox.warning(
            parent if alive else None, title, f"Could not save the {what}:\n{path}\n\n{message}"
        )
        if alive and on_failed is not None:
            on_failed(message)

    job.done.connect(done)
    job.fail.connect(fail)
    park_thread(job)  # referenced until finished, even if *parent* closes
    job.start()
    return job


def save_output(parent, title: str, default_name: str, write, *, what: str = "file",
                file_filter: str = LOG_FILE_FILTER, suffix: str = "", on_saved=None,
                on_failed=None):
    """The one "Save output…" flow: ask for a path, write it off the UI thread,
    show the saved toast or a real error.  Returns the chosen path ('' if
    cancelled); the write itself completes asynchronously."""
    path = ask_save_path(parent, title, default_name, file_filter, suffix)
    if path:
        write_file_async(parent, path, write, what=what, title=title,
                         on_saved=on_saved, on_failed=on_failed)
    return path


def write_text_file(path: str, text: str, newline: str = "") -> None:
    """Write *text* as UTF-8 (``newline=''`` keeps line endings exactly)."""
    with open(path, "w", encoding="utf-8", newline=newline) as fh:
        fh.write(text)


_telling = [True]


def _quietly(call, *args, **kwargs):
    """*call* a toast that was told of already (it waited behind a warning)."""
    _telling[0] = False
    try:
        return call(*args, **kwargs)
    finally:
        _telling[0] = True


def _tell_toast(host, level, title, text="", *, path="", actions=()) -> None:
    """Tell a host program of a toast (see notices)."""
    if _telling[0]:
        notices.toast(host, level, title, text, path=path, actions=actions)


def _action_key(words: str) -> str:
    """ "Show log" -> "show_log": the name a host presses the button by."""
    return re.sub(r"[^a-z0-9]+", "_", (words or "").lower()).strip("_")


def hide_toasts(host) -> None:
    """Take *host*'s toasts off the screen (a host program shows them now)."""
    for toast in [getattr(host, "_nikshbridge_activity_toast", None),
                  getattr(host, "_nikshbridge_error_toast", None),
                  *(getattr(host, "_nikshbridge_toasts", None) or ())]:
        if toast is not None and _alive(toast):
            toast.timer.stop()
            toast.hide()


def notification_toast(parent, title: str, message: str, *, action_text: str = "", action=None,
                       duration_ms: int = 7000, rich: bool = False, level: str = "info"):
    """A notification card at the bottom right of the parent window: a round
    *level* icon, the bold *title*, *message* under it and, with
    *action_text* and *action*, a button that runs *action* and closes the
    card. It goes after *duration_ms* (a thin line along its bottom counts
    down; pointing at the card pauses it), stacks with the other toasts and
    never takes the keyboard focus."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    host = parent.window() if parent is not None else None
    _tell_toast(host, level, title, _plain_text(message) if rich else message,
                actions=[(_action_key(action_text), action_text, action)])
    if notices.left_out(host):
        return None
    toast = _note_card(host, title, level)
    body = QLabel(message)
    body.setObjectName("notificationToastBody")
    body.setTextFormat(Qt.RichText if rich else Qt.PlainText)
    body.setWordWrap(True)
    _clean_copy_menu(body, lambda: _plain_text(message) if rich else message)
    toast.column.insertWidget(1, body)
    if action_text and action is not None:
        # Run the callback before closing the tool window: on Windows a close
        # may synchronously deactivate the parent, which used to make "Show
        # log" appear to do nothing for a hidden dock.
        toast.buttons.addWidget(_toast_button(action_text, _then_close(toast, action), primary=True))
    toast.buttons.addStretch(1)  # alone, the button row is empty and takes no room
    _show_note(toast, host, duration_ms, level,
               lambda: _fit_note(toast, host, body=body, message=message, rich=rich))
    return toast


def saved_toast(parent, path: str, what: str = "file"):
    """The "<What> saved" card: a green check, the file's name on one line
    (shortened in the middle when long, the full path in its tooltip and its
    Copy), "in <folder> · <size>", and Open, Show in folder (the file selected
    in Explorer) and Copy path. Like every notification it goes after a while,
    a thin line counting down, and stands still while pointed at."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    host = parent.window() if parent is not None else None
    what = (what or "file").strip()
    title = f"{what[:1].upper()}{what[1:]} saved"

    def copy_path():
        if host is not None and _alive(host):
            copy_to_clipboard(host, path, "the path")  # says so in the activity toast
        else:
            _copy_text(path)

    _tell_toast(host, "ok", title, f"{os.path.basename(path)} {_saved_detail(path)}", path=path,
                actions=[("open", "Open", lambda: open_path(path)),
                         ("show_in_folder", "Show in folder", lambda: reveal_path(path)),
                         ("copy_path", "Copy path", copy_path)])
    if notices.left_out(host):
        return None
    toast = _note_card(host, title, "ok")
    toast.path = path
    name = os.path.basename(path.rstrip("\\/")) or path
    body = QLabel(name)
    body.setObjectName("notificationToastBody")
    body.setTextFormat(Qt.PlainText)
    # Rich text, escaped: a path is never taken for markup ("<b>" in a name).
    body.setToolTip(f"<nobr>{html.escape(path)}</nobr>")
    _clean_copy_menu(body, lambda: path)
    detail = QLabel(_saved_detail(path))
    detail.setObjectName("notificationToastDetail")
    detail.setTextFormat(Qt.PlainText)
    detail.setWordWrap(True)
    toast.column.insertWidget(1, body)
    toast.column.insertWidget(2, detail)
    toast.body, toast.detail = body, detail
    toast.buttons.addWidget(_toast_button("Open", _then_close(toast, lambda: open_path(path)),
                                          primary=True))
    toast.buttons.addWidget(_toast_button("Show in folder",
                                          _then_close(toast, lambda: reveal_path(path))))
    toast.buttons.addWidget(_toast_button("Copy path", copy_path))
    toast.buttons.addStretch(1)
    _show_note(toast, host, _SAVED_DURATION_MS, "ok",
               lambda: _fit_note(toast, host, body=body, elide=name))
    return toast


def _saved_detail(path: str) -> str:
    """ "in Desktop · 214.0 KB": the folder's own name and the file's size
    (just the folder when the size can't be read)."""
    from ..results import human_bytes

    folder = os.path.dirname(os.path.abspath(path))
    shown = os.path.basename(folder.rstrip("\\/")) or folder
    try:
        size = human_bytes(os.path.getsize(path))
    except (OSError, ValueError):
        size = ""
    return f"in {shown} · {size}" if size else f"in {shown}"


def _then_close(toast, action):
    """A slot that runs *action*, then closes *toast* (even if it raised)."""
    def run():
        try:
            action()
        finally:
            if _alive(toast):
                toast.close()

    return run


def _toast_button(text: str, slot, *, primary: bool = False):
    """A compact toast button that never takes the keyboard focus."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton

    button = QPushButton(text)
    button.setFocusPolicy(Qt.NoFocus)
    if primary:
        button.setProperty("role", "ok")
    button.clicked.connect(slot)
    return button


def _close_button(slot):
    """The small × at a toast's top right."""
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtWidgets import QToolButton

    from .icons import icon

    close = QToolButton()
    close.setObjectName("toastClose")
    close.setIcon(icon("x"))
    close.setIconSize(QSize(14, 14))
    close.setFixedSize(_BADGE, _BADGE)
    close.setToolTip("Dismiss")
    close.setFocusPolicy(Qt.NoFocus)
    close.setAutoRaise(True)
    close.clicked.connect(slot)
    return close


def _badge(level: str):
    """The round icon at a toast's left, in the colour of its *level*
    (``info``, ``ok``, ``warning`` or ``error``)."""
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtWidgets import QToolButton

    badge = QToolButton()
    badge.setObjectName("toastBadge")
    badge.setFixedSize(_BADGE, _BADGE)
    badge.setIconSize(QSize(16, 16))
    badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    badge.setFocusPolicy(Qt.NoFocus)
    _set_level(badge, level)
    return badge


def _set_level(badge, level: str) -> None:
    from .icons import icon

    level = level if level in _LEVELS else "info"
    glyph, tone = _LEVELS[level]
    badge.setIcon(icon(glyph, tone, width=2.2))
    if badge.property("level") != level:
        badge.setProperty("level", level)  # theme.py tints the circle by it
        badge.style().unpolish(badge)
        badge.style().polish(badge)


def _note_card(host, title: str, level: str):
    """An empty notification card: badge | title, (the caller's rows), a row
    for buttons | ×. Closing deletes it."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

    toast = _toast_window(host, "notificationToast")
    toast.setAttribute(Qt.WA_DeleteOnClose, True)
    row = QHBoxLayout(toast)
    row.setContentsMargins(12, 12, 8, 12 + _COUNTDOWN_PX)
    row.setSpacing(12)
    toast.mark = _badge(level)
    row.addWidget(toast.mark, 0, Qt.AlignTop)
    column = QVBoxLayout()
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    toast.title = QLabel(title)
    toast.title.setObjectName("notificationToastTitle")
    toast.title.setTextFormat(Qt.PlainText)
    toast.title.setWordWrap(True)
    column.addWidget(toast.title)
    toast.buttons = QHBoxLayout()
    toast.buttons.setContentsMargins(0, 8, 0, 0)
    toast.buttons.setSpacing(6)
    column.addLayout(toast.buttons)
    row.addLayout(column, 1)
    toast.close_button = _close_button(toast.close)
    row.addWidget(toast.close_button, 0, Qt.AlignTop)
    toast.column = column
    return toast


def _show_note(toast, host, duration_ms: int, tone: str, fit) -> None:
    """Size (*fit*), place and show a notification card, and start its countdown.

    The window keeps its notifications in ``host._nikshbridge_toasts``, oldest
    first: they stack at the bottom right under the activity toast, clear of
    the error toast. Without a window the card sits at the bottom right of the
    screen."""
    if host is not None:
        bucket = getattr(host, "_nikshbridge_toasts", None)
        if bucket is None:
            bucket = host._nikshbridge_toasts = []
        bucket[:] = [note for note in bucket if note is not None and _alive(note) and note.isVisible()]
        bucket.append(toast)

        def forget(*_args, bucket=bucket, toast=toast):
            bucket[:] = [note for note in bucket if note is not toast]

        toast.destroyed.connect(forget)
    fit()
    if host is not None:
        _arrange_toasts(host, showing=toast)
    else:
        _anchor, work = _toast_area(None)
        toast.move(*_clamped(work.right() - _TOAST_SIDE - toast.width(),
                             work.bottom() - _ACTIVITY_BOTTOM - toast.height(), toast, work))
    toast.show()
    toast.raise_()
    _start_countdown(toast, duration_ms, _LEVELS.get(tone, _LEVELS["info"])[1])


def _start_countdown(toast, duration_ms: int, tone: str) -> None:
    """Close *toast* after *duration_ms*, the time left drawn as a line along
    its bottom edge; the countdown stands still while the pointer is on it."""
    from PySide6.QtCore import QVariantAnimation

    countdown = QVariantAnimation(toast)
    countdown.setStartValue(1.0)
    countdown.setEndValue(0.0)
    countdown.setDuration(max(1, int(duration_ms)))

    def repaint(_value, toast=toast):
        band = _COUNTDOWN_PX + 2
        toast.update(0, toast.height() - band, toast.width(), band)

    countdown.valueChanged.connect(repaint)
    countdown.finished.connect(toast.close)
    toast.countdown, toast.countdown_tone = countdown, tone
    countdown.start()
    if toast.underMouse():
        countdown.pause()


def _note_limit(toast, host, floor: int):
    """``(chrome, limit)`` for a notification card: the width of everything
    but its text column, and the widest that column may be (the window's
    room, at least *floor*, never past the screen)."""
    toast.ensurePolished()
    _invalidate(toast.layout())
    anchor, work = _toast_area(host)
    chrome = _row_chrome(toast.layout(), toast.column)
    widest = round(_NOTIFICATION_TEXT_MAX * _font_scale(toast.title))
    limit = min(widest, anchor.width() - 2 * _TOAST_SIDE - chrome)
    limit = max(limit, min(floor, widest))
    return chrome, max(40, min(limit, work.width() - chrome))


def _fit_note(toast, host, *, body, message: str = "", rich: bool = False, elide=None) -> None:
    """Size a notification card in one step: its text column as wide as its
    widest line (title, body, detail, button row), at least
    ``_NOTIFICATION_TEXT_MIN``, at most the allowed width. A word-wrapped
    *body* (*message*) wraps only past that width; with *elide* (a file
    name) the body is one line, shortened in the middle to fit."""
    from PySide6.QtCore import Qt

    scale = _font_scale(toast.title)
    buttons = toast.buttons.sizeHint().width() if toast.buttons.count() > 1 else 0
    floor = max(buttons, round(_NOTIFICATION_TEXT_MIN * scale))
    chrome, limit = _note_limit(toast, host, floor)
    labels = [label for label in (toast.title, body, getattr(toast, "detail", None))
              if label is not None]
    for label in labels:
        label.setMinimumWidth(0)
        label.setMaximumWidth(_QWIDGETSIZE_MAX)
    width = min(limit, floor)
    for label in labels:
        if label is body and elide is not None:
            wanted = label.fontMetrics().horizontalAdvance(elide) + _label_extra(label)
            width = max(width, min(limit, wanted))
            continue
        room = limit - _label_extra(label)
        metrics = label.fontMetrics()
        if label is body and rich:
            # A long file name or path gets break points too; in rich text
            # only its text is touched, so the escaped markup stays valid.
            label.setText(_breakable_html(message, metrics, room))
            width = max(width, _one_line_width(label, limit, _plain_text(label.text())))
        else:
            text = message if label is body else _strip_breaks(label.text())
            label.setText(_breakable(text, metrics, room))
            width = max(width, _one_line_width(label, limit))
    if elide is not None:
        from .qtutil import elided

        body.setText(elided(body.fontMetrics(), elide, Qt.ElideMiddle,
                            width - _label_extra(body)))
    for label in labels:
        label.setFixedWidth(width)
    _fit_toast(toast, chrome + width)


_TOAST_FRAME = []  # the toast window class, made on first use (Qt loads lazily)


def _toast_frame_class():
    """The QFrame every toast is. With a countdown (:func:`_start_countdown`)
    it draws the time left as a thin line along its bottom edge, inside its
    rounded border, and pauses the countdown while the pointer is on it."""
    if _TOAST_FRAME:
        return _TOAST_FRAME[0]
    from PySide6.QtCore import QAbstractAnimation, QRectF
    from PySide6.QtGui import QColor, QPainter, QPainterPath
    from PySide6.QtWidgets import QFrame

    from . import theme

    class ToastFrame(QFrame):
        countdown = None       # a QVariantAnimation from 1.0 (just shown) to 0.0
        countdown_tone = "accent"

        def enterEvent(self, event):
            countdown = self.countdown
            if countdown is not None and countdown.state() == QAbstractAnimation.Running:
                countdown.pause()
            super().enterEvent(event)

        def leaveEvent(self, event):
            countdown = self.countdown
            if countdown is not None and countdown.state() == QAbstractAnimation.Paused:
                countdown.resume()
            super().leaveEvent(event)

        def paintEvent(self, event):
            super().paintEvent(event)
            countdown = self.countdown
            left = countdown.currentValue() if countdown is not None else None
            if left is None:
                return
            inner = QRectF(self.rect()).adjusted(1, 1, -1, -1)  # inside the 1 px border
            clip = QPainterPath()
            clip.addRoundedRect(inner, _TOAST_RADIUS - 1, _TOAST_RADIUS - 1)
            line = QRectF(inner.left(), inner.bottom() - _COUNTDOWN_PX,
                          inner.width() * max(0.0, min(1.0, float(left))), _COUNTDOWN_PX)
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setClipPath(clip)
            painter.fillRect(line, QColor(theme.hue(self.countdown_tone)))
            painter.end()

    _TOAST_FRAME.append(ToastFrame)
    return ToastFrame


def _toast_window(host, name: str):
    """A frameless tool window above *host* that never steals keyboard focus
    (typing into a terminal or the device screen must keep working)."""
    from PySide6.QtCore import Qt, QTimer

    toast = _toast_frame_class()(host, Qt.Tool | Qt.FramelessWindowHint
                                 | Qt.WindowDoesNotAcceptFocus)
    toast.setObjectName(name)
    toast.setAttribute(Qt.WA_ShowWithoutActivating, True)
    toast.setAttribute(Qt.WA_StyledBackground, True)
    toast.setFocusPolicy(Qt.NoFocus)
    toast.timer = QTimer(toast)
    toast.timer.setSingleShot(True)
    toast.timer.timeout.connect(toast.hide)
    toast.on_action = None
    toast.message = ""
    from .looks import dress

    dress(toast)  # (the window's stylesheet does not know the toasts)
    return toast


def _copy_text(text: str, parent=None) -> None:
    """Copy *text*; with a *parent* widget it also confirms with a toast.

    A toast is a window of its own: a copy made on one confirms in the
    activity toast of the window it belongs to, not in a second activity
    toast hung on (and over) the toast itself."""
    if parent is not None:
        window = parent.window()
        if isinstance(window, _toast_frame_class()) and window.parentWidget() is not None:
            parent = window.parentWidget()
        copy_to_clipboard(parent, text)
        return
    from PySide6.QtWidgets import QApplication

    QApplication.clipboard().setText(text or "")


# Toast geometry, in logical pixels.
_ACTIVITY_TEXT_MAX = 460   # widest one-line activity message; longer ones wrap
_ACTIVITY_TEXT_MIN = 200   # a narrow window still gives the text this much
_NOTIFICATION_TEXT_MAX = 520  # a notification card's text column, at most
_NOTIFICATION_TEXT_MIN = 250  # ... and at least (its buttons may need more)
_SAVED_DURATION_MS = 7000  # a "<What> saved" card goes after this (paused while pointed at)
_PROGRESS_MIN = 240        # an activity toast's text column with a progress bar
_PROGRESS_IDLE_MS = 30000  # a progress under 100% stays up this long without an update
_DETAIL_LINES = 3          # an activity toast's muted detail line wraps to at most this
_TOAST_RADIUS = 10         # the cards' corner radius (theme.py's toast rules use the same)
_COUNTDOWN_PX = 3          # the countdown line along a notification card's bottom edge
_BADGE = 28                # the round level icon at a toast's left, and its ×
# level -> (icon, tone) of a toast's badge; the tone also colours a countdown.
_LEVELS = {"info": ("info", "accent"), "ok": ("check", "ok"),
           "warning": ("alert", "warn"), "error": ("alert", "danger")}
_ERROR_WIDTH = (420, 680)  # the error toast's width range on a roomy window
_TOAST_SIDE = 18           # gap between the activity toast and the window's right edge
_ACTIVITY_BOTTOM = 40      # gap above the window's bottom edge
_ERROR_BOTTOM = 44
_TOAST_GAP = 8             # between the activity toast and an error toast below it
_SCREEN_MARGIN = 8         # toasts keep this far inside the screen's work area
_QWIDGETSIZE_MAX = (1 << 24) - 1
# Longer messages are shortened on screen; the log (and the error toast's Copy
# button) keep all of them. A stack trace built a toast taller than the screen.
_ACTIVITY_LINES = 8
_ERROR_LINES = 14
# A warning stays readable this long before an info/OK message may replace it
# ("download failed" was gone the moment "Tools ready" followed).
_WARNING_HOLD_S = 2.5
# Updates this close together are one burst: the toast grows but does not shrink,
# instead of resizing and moving for every file of a long transfer.
_BURST_S = 1.0
_ERROR_BEEP_GAP_S = 1.5
_ZWSP = "\u200b"
_BREAK_AFTER = "\\/_.-:=&?,;|+"
_BREAK_RUN = 12            # code points between forced break points in a long run
_JOINERS = (0x200C, 0x200D)


def _strip_breaks(text: str) -> str:
    return (text or "").replace(_ZWSP, "")


def _may_break(before: str, after: str) -> bool:
    """False where a break (an inserted zero-width space) would change how the
    text renders: before a combining mark, variation selector or emoji
    modifier, after a virama (the next letter forms a conjunct), next to a
    zero-width (non-)joiner, inside a flag or a Hangul syllable."""
    import unicodedata

    b, a = ord(before), ord(after)
    if a in _JOINERS or b in _JOINERS:
        return False
    if unicodedata.category(after) in ("Mn", "Mc", "Me"):
        return False
    if unicodedata.combining(before) == 9:  # virama / halant
        return False
    if 0xFE00 <= a <= 0xFE0F or 0xE0100 <= a <= 0xE01EF or 0x1F3FB <= a <= 0x1F3FF:
        return False
    if 0x1F1E6 <= a <= 0x1F1FF and 0x1F1E6 <= b <= 0x1F1FF:
        return False
    return not 0x1160 <= a <= 0x11FF  # Hangul vowel / final jamo


def _break_points(word: str):
    """Indices of *word* before which a line may break: Qt's grapheme
    boundaries that :func:`_may_break` also allows."""
    from PySide6.QtCore import QTextBoundaryFinder

    python_index, unit = {}, 0
    for index, ch in enumerate(word):  # Qt counts UTF-16 units, Python code points
        python_index[unit] = index
        unit += 2 if ord(ch) > 0xFFFF else 1
    finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, word)
    points = []
    position = finder.toNextBoundary()
    while position != -1:
        index = python_index.get(position)
        if index is not None and 0 < index < len(word) and _may_break(word[index - 1], word[index]):
            points.append(index)
        position = finder.toNextBoundary()
    return points


def _breakable(text: str, metrics, width: int) -> str:
    """*text* with invisible break points inside every word wider than *width*.

    A word-wrapped QLabel only breaks between words, so a long path or package
    name wider than the toast was cut off at its edge. Words that fit are left
    untouched, so selecting and copying ordinary text never picks up a
    zero-width space. Breaks go after separators and every ``_BREAK_RUN``
    code points, but only between whole characters (:func:`_break_points`),
    so a Devanagari conjunct or an accent is never split.
    """
    import re

    if width <= 0 or not text:
        return text

    def split(match):
        word = match.group(0)
        if metrics.horizontalAdvance(word) <= width:
            return word
        pieces, last = [], 0
        for point in _break_points(word):
            if word[point - 1] in _BREAK_AFTER or point - last >= _BREAK_RUN:
                pieces.append(word[last:point])
                last = point
        pieces.append(word[last:])
        return _ZWSP.join(pieces)

    return re.sub(r"\S+", split, text)


def _breakable_html(markup: str, metrics, width: int) -> str:
    """:func:`_breakable` for the text of a rich-text *markup*, leaving its tags
    and entities intact (text is unescaped, broken, then escaped again)."""
    import re

    parts = re.split(r"(<[^>]*>)", markup)
    for index in range(0, len(parts), 2):
        if parts[index]:
            text = html.unescape(parts[index])
            parts[index] = html.escape(_breakable(text, metrics, width), quote=False)
    return "".join(parts)


def _plain_text(markup: str) -> str:
    """The text a rich-text QLabel shows for *markup*, one line per paragraph."""
    from PySide6.QtGui import QTextDocument

    document = QTextDocument()
    document.setHtml(markup)
    return document.toPlainText().replace("\u2028", "\n").replace("\u2029", "\n")


def _clean_copy_menu(label, full_text) -> None:
    """Right-click Copy / Select All for a toast's text without the invisible
    break points: a copied path must paste as the real path. Copy takes the
    selection, or the whole message (``full_text()``) when nothing is selected."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMenu

    from .qtutil import exec_menu

    def show(position):
        menu = QMenu(label)
        selected = label.selectedText()
        copy = menu.addAction("Copy")
        copy.triggered.connect(
            lambda: _copy_text(_strip_breaks(selected or full_text()), label)
        )
        select_all = menu.addAction("Select All")
        select_all.triggered.connect(lambda: label.setSelection(0, len(
            _plain_text(label.text()) if label.textFormat() == Qt.RichText else label.text()
        )))
        exec_menu(menu, label.mapToGlobal(position))
        menu.deleteLater()

    label.setContextMenuPolicy(Qt.CustomContextMenu)
    label.customContextMenuRequested.connect(show)


def _shortened(text: str, metrics, width: int, max_lines: int, note: str) -> str:
    """*text* cut to at most *max_lines* wrapped lines at *width*: the part that
    fits, "…", and *note* on a line of its own. Unchanged when it fits."""
    from PySide6.QtCore import QRect, Qt

    flags = int(Qt.AlignLeft | Qt.TextWordWrap)
    width = max(1, int(width))

    def height(candidate):
        return metrics.boundingRect(QRect(0, 0, width, 1 << 24), flags, candidate).height()

    limit = height("\n".join(["X"] * max(1, int(max_lines))))
    if height(text) <= limit:
        return text

    def cut(count):
        return text[:count].rstrip(" \t\r\n" + _ZWSP) + "…\n" + note

    low, high = 0, len(text)
    while low < high:  # the longest start of the text that still fits
        middle = (low + high + 1) // 2
        if height(cut(middle)) <= limit:
            low = middle
        else:
            high = middle - 1
    while 0 < low < len(text) and not _may_break(text[low - 1], text[low]):
        low -= 1  # never end inside a character (an accent, a conjunct)
    return cut(low)


def _fit_toast(toast, width=None, min_height: int = 0) -> None:
    """Size a toast with word-wrapped text to its content in one step.

    ``adjustSize()`` on a frameless top-level window asked Windows for a height
    that ignored the wrapped lines; Windows grew the window and Qt printed
    "QWindowsWindow::setGeometry: Unable to set geometry" on every toast.
    Going straight from the old fixed size to the new one also keeps a visible
    toast from shrinking below what Windows accepts in between.
    """
    from PySide6.QtCore import QSize

    layout = toast.layout()
    # Stylesheet padding and fonts apply at polish time; measuring an
    # unpolished toast gave a height the shown window then outgrew.
    toast.ensurePolished()
    # Measure against the new text, not the previous message's fixed size, and
    # only drop the layout's cached hints: activating it would first resize a
    # shown toast to the layout minimum — a height that ignores the wrapped
    # lines and a width the old maximum forbids. Windows refuses that
    # in-between geometry ("QWindowsWindow::setGeometry: Unable to set
    # geometry ... minimum size: 706x51 maximum size: 263x51"). The one size
    # this call settles on is set at the end, before anything is painted.
    toast.setMinimumSize(0, 0)
    toast.setMaximumSize(_QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX)
    _invalidate(layout)
    if width is None:
        width = layout.totalSizeHint().width()
    width = max(int(width), toast.minimumSizeHint().width())
    if layout.hasHeightForWidth():
        height = layout.totalHeightForWidth(width)
    else:
        height = layout.totalSizeHint().height()
    height = max(height, toast.minimumSizeHint().height(), int(min_height))
    toast.setFixedSize(QSize(width, height))


def _invalidate(layout) -> None:
    """Drop the cached sizes of *layout* and of every layout nested in it.

    ``QLayout.invalidate()`` leaves a nested layout's own cache alone (only
    activating does that, which :func:`_fit_toast` must avoid), so a toast's
    text column kept measuring the previous, longer message."""
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None:
            continue
        nested = item.layout()
        if nested is not None:
            _invalidate(nested)
        else:
            item.invalidate()
    layout.invalidate()


def _font_scale(widget) -> float:
    """How much larger than at 96 DPI text is drawn (1.25 at 125% scaling).

    Without Qt's high-DPI scaling, fonts grow with the Windows scale factor
    while pixel sizes stay put; widths meant for a number of characters
    follow the font so a scaled-up message doesn't wrap sooner."""
    try:
        return max(1.0, widget.logicalDpiX() / 96.0)
    except Exception:
        return 1.0


def _label_extra(label) -> int:
    """Horizontal pixels a QLabel adds around its text (margins, indent)."""
    margins = label.contentsMargins()
    return margins.left() + margins.right() + 2 * max(0, label.margin()) + max(0, label.indent())


def _widest_run(metrics, text: str) -> int:
    """Width of the widest piece of *text* that cannot wrap (a word, a path)."""
    from PySide6.QtCore import QRect, Qt

    flags = int(Qt.AlignLeft | Qt.TextWordWrap)
    return metrics.boundingRect(QRect(0, 0, 1, 1 << 24), flags, text).width()


def _one_line_width(label, limit: int, text=None) -> int:
    """The narrowest width at which *label* shows its text on as few lines as
    it would with unlimited room, or *limit* when the text has to wrap anyway.

    QLabel's own size hint for word-wrapped text deliberately picks a narrow
    column (a quarter or half of its maximum width), which wrapped "Wi-Fi on"
    and every sentence onto two or three short lines. *text* is what the label
    shows as plain text (needed for rich text); the label's own by default.
    The label's minimum width must be reset before measuring.
    """
    limit = max(1, int(limit))
    unlimited = label.heightForWidth(1 << 16)
    if label.heightForWidth(limit) > unlimited:
        return limit  # wraps even at the widest allowed width: fill the lines
    low, high = 1, limit
    while low < high:  # heightForWidth only grows as the width shrinks...
        middle = (low + high) // 2
        if label.heightForWidth(middle) > unlimited:
            low = middle + 1
        else:
            high = middle
    # ...except below the widest word: a word without a break point only
    # overflows, so its height never changes and the search ran down to 1 px
    # ("Home" became an empty toast). Never go narrower than that word.
    shown = label.text() if text is None else text
    floor = _widest_run(label.fontMetrics(), shown) + _label_extra(label)
    return max(low, min(limit, floor))


def _row_chrome(layout, skip) -> int:
    """Width of a horizontal toast row without the *skip* widget's (or
    nested layout's) own width; for a toast's own layout that includes the
    toast's border (the frame's contents margins)."""
    margins = layout.contentsMargins()
    total, shown = margins.left() + margins.right(), 0
    owner = layout.parentWidget()
    if owner is not None and owner.layout() is layout:
        frame = owner.contentsMargins()
        total += frame.left() + frame.right()
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None or item.isEmpty():
            continue
        shown += 1
        if item.widget() is not skip and item.layout() is not skip:
            total += item.sizeHint().width()
    return total + max(0, layout.spacing()) * max(0, shown - 1)


def _toast_area(host):
    """``(anchor, work)`` in global coordinates: the part of *host* that is on
    its screen, and that screen's work area less a small margin.

    Toasts line up with the anchor and never leave the work area, so a window
    near a screen edge or partly off screen still shows the whole toast.
    Without a *host* (its window closed meanwhile) both are the primary
    screen's work area.
    """
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication

    if host is None:
        screen = QApplication.primaryScreen()
        work = screen.availableGeometry() if screen is not None else QRect(0, 0, 1024, 768)
        work = work.adjusted(_SCREEN_MARGIN, _SCREEN_MARGIN, -_SCREEN_MARGIN, -_SCREEN_MARGIN)
        return QRect(work), work
    frame = QRect(host.mapToGlobal(host.rect().topLeft()), host.size())
    screen = None
    handle = host.windowHandle()
    if handle is not None:
        screen = handle.screen()
    if screen is None:
        screen = QApplication.screenAt(frame.center()) or QApplication.primaryScreen()
    work = screen.availableGeometry() if screen is not None else QRect(frame)
    work = work.adjusted(_SCREEN_MARGIN, _SCREEN_MARGIN, -_SCREEN_MARGIN, -_SCREEN_MARGIN)
    anchor = frame.intersected(work)
    if anchor.isEmpty():
        anchor = QRect(work)
    return anchor, work


def _clamped(x: int, y: int, toast, work):
    """``(x, y)`` moved just enough for *toast* to sit inside *work*."""
    x = max(work.left(), min(x, work.left() + work.width() - toast.width()))
    y = max(work.top(), min(y, work.top() + work.height() - toast.height()))
    return x, y


def _place(toast, x: int, y: int) -> None:
    if toast.x() != x or toast.y() != y:
        toast.move(x, y)


def _arrange_toasts(host, showing=None) -> None:
    """Place this window's toasts (the visible ones and *showing*, which is
    about to be shown), all kept on screen: the error toast centred at the
    bottom, and a column at the bottom right — the "Saved …" notifications,
    oldest lowest, with the activity toast on top. The column starts above
    the error toast wherever the two would overlap, so no toast ever covers
    another one's text or buttons."""
    from PySide6.QtCore import QRect

    def shown(toast):
        return toast is not None and _alive(toast) and (toast is showing or not toast.isHidden())

    anchor, work = _toast_area(host)
    error = getattr(host, "_nikshbridge_error_toast", None)
    error_rect = None
    if shown(error):
        x = anchor.left() + (anchor.width() - error.width()) // 2
        y = anchor.top() + anchor.height() - _ERROR_BOTTOM - error.height()
        x, y = _clamped(x, y, error, work)
        _place(error, x, y)
        error_rect = QRect(x, y, error.width(), error.height())
    column = [note for note in getattr(host, "_nikshbridge_toasts", None) or ()
              if note is not None and _alive(note) and (note is showing or note.isVisible())]
    activity = getattr(host, "_nikshbridge_activity_toast", None)
    if shown(activity):
        column.append(activity)
    bottom = anchor.top() + anchor.height() - _ACTIVITY_BOTTOM  # the next toast ends here
    for toast in column:
        x = anchor.left() + anchor.width() - _TOAST_SIDE - toast.width()
        y = bottom - toast.height()
        if error_rect is not None and QRect(
            x, y, toast.width(), toast.height() + _TOAST_GAP
        ).intersects(error_rect):
            y = min(y, error_rect.top() - _TOAST_GAP - toast.height())
        x, y = _clamped(x, y, toast, work)
        _place(toast, x, y)
        bottom = y - _TOAST_GAP


def _build_activity(host):
    """The window's one activity toast: badge | bold message, muted detail,
    progress bar and percent | action, Cancel | ×."""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QVBoxLayout

    toast = _toast_window(host, "activityToast")
    row = QHBoxLayout(toast)
    row.setContentsMargins(10, 8, 6, 8)
    row.setSpacing(10)
    toast.mark = _badge("info")
    row.addWidget(toast.mark, 0, Qt.AlignTop)
    column = QVBoxLayout()
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    toast.text = QLabel()
    toast.text.setObjectName("activityToastText")
    toast.detail = QLabel()
    toast.detail.setObjectName("activityToastDetail")
    for label in (toast.text, toast.detail):
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        column.addWidget(label)
    progress = QHBoxLayout()  # its margins are set as it shows (see _show_progress_row)
    progress.setSpacing(8)
    toast.bar = QProgressBar()
    toast.bar.setObjectName("toastProgress")
    toast.bar.setRange(0, 100)
    toast.bar.setTextVisible(False)
    toast.bar.setFixedHeight(4)
    toast.bar.setMinimumWidth(40)
    toast.percent = QLabel("100%")
    toast.percent.setObjectName("toastPercent")
    toast.percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    progress.addWidget(toast.bar, 1, Qt.AlignVCenter)
    progress.addWidget(toast.percent)
    column.addLayout(progress)
    row.addLayout(column, 1)
    toast.column, toast.progress_row = column, progress
    toast.action = _toast_button("", lambda: toast.on_action and toast.on_action())

    def cancel():
        toast.cancel.setEnabled(False)  # once: the caller reports what happens next
        if toast.on_cancel is not None:
            toast.on_cancel()

    toast.cancel = _toast_button("Cancel", cancel)
    for button in (toast.action, toast.cancel):
        row.addWidget(button)

    def dismiss():
        # Dismissed while it shows a progress: further updates of the same
        # work stay out of sight; its outcome (no progress) shows again.
        toast.dismissed = ((toast.kwargs.get("key") or toast.message)
                           if not toast.bar.isHidden() else None)
        toast.hide()

    row.addWidget(_close_button(dismiss), 0, Qt.AlignTop)
    for widget in (toast.detail, toast.action, toast.cancel):
        widget.setVisible(False)
    _show_progress_row(toast, False)
    toast.level, toast.shown_at, toast.updated_at = None, 0.0, float("-inf")
    toast.layout_key, toast.kwargs, toast.dismissed = None, {}, None
    toast.detail_text, toast.on_cancel = "", None
    toast.pending = None
    toast.hold = QTimer(toast)
    toast.hold.setSingleShot(True)

    def show_pending(toast=toast, host=host):
        pending, toast.pending = toast.pending, None
        if pending is not None and _alive(host):
            _quietly(activity_toast, host, **pending)

    toast.hold.timeout.connect(show_pending)
    host._nikshbridge_activity_toast = toast
    return toast


UNKNOWN = "unknown"  # a progress whose end isn't known: the bar moves, with no number


def _percent(progress):
    """*progress* as a whole percent from 0 to 100, -1 for :data:`UNKNOWN`, or
    None (no progress)."""
    if progress == UNKNOWN:
        return -1
    if progress is None or isinstance(progress, bool):
        return None
    try:
        return max(0, min(100, int(round(float(progress)))))
    except (TypeError, ValueError, OverflowError):
        return None


def _activity_timeout(level: str, duration_ms, percent) -> int:
    if duration_ms:
        return int(duration_ms)
    if percent is not None and percent < 100:
        return _PROGRESS_IDLE_MS  # the work goes on: up until it stops reporting
    return 8000 if level == "warning" else 4000


def activity_toast(parent, message: str, *, level: str = "info", action_text: str = "",
                   action=None, duration_ms=None, detail: str = "", progress=None,
                   on_cancel=None, key: str = "", path: str = ""):
    """A small toast at the bottom right for what the app just did. A host
    program is told of it, and draws it instead when it asked for that (see
    notices); *path* is the file it is about, for that host.

    One toast per window: a new message replaces the text and restarts the
    timer instead of stacking popups. *level* is ``info``, ``ok`` or
    ``warning`` (the round icon's glyph and colour); *message* is the bold
    title and *detail* an optional muted line under it.

    *progress* (0-100) adds a thin bar with the percent; calling again with
    the same message and a new value only moves the bar (so does
    :func:`activity_progress`). Under 100 the toast stays up while updates
    keep coming (``_PROGRESS_IDLE_MS`` without one). *on_cancel* adds a Cancel
    button that calls it once. Dismissed (×) during a progress, the same
    work's updates stay out of sight; another message shows again.  *key*
    names the work (a batch of transfers): its messages change with each
    file, and dismissing the toast hid only the file showing; with a key,
    :func:`activity_progress` moves the bar only for that work, and
    :func:`end_activity` takes its toast away.

    The toast is as wide as its text on one line, up to ``_ACTIVITY_TEXT_MAX``
    (less on a narrow window); only longer text wraps, and the height follows
    the wrapped lines. A warning younger than ``_WARNING_HOLD_S`` is not
    replaced by an info/OK message: that one follows once the hold is over.
    """
    import time

    host = parent.window() if parent is not None else None
    if host is None:
        return None
    if progress is None:  # (work with a progress is told as such: notices.Work)
        _tell_toast(host, level, message, detail, path=path, actions=[
            (_action_key(action_text), action_text, action), ("cancel", "Cancel", on_cancel)])
    if notices.left_out(host):
        return None
    toast = getattr(host, "_nikshbridge_activity_toast", None)
    if toast is None or not _alive(toast):
        toast = _build_activity(host)

    now = time.monotonic()
    visible = not toast.isHidden()
    detail = detail or ""
    percent = _percent(progress)
    kwargs = dict(message=message, level=level, action_text=action_text, action=action,
                  duration_ms=duration_ms, detail=detail, progress=percent, on_cancel=on_cancel,
                  key=key)
    if (visible and level != "warning" and toast.level == "warning"
            and now - toast.shown_at < _WARNING_HOLD_S):
        # The warning stays; the newest info/OK message follows after the hold
        # (the log and the status bar already have it).
        toast.pending = kwargs
        if not toast.hold.isActive():
            toast.hold.start(max(1, int((_WARNING_HOLD_S - (now - toast.shown_at)) * 1000)))
        return toast
    toast.hold.stop()
    toast.pending = None
    toast.kwargs = kwargs
    toast.on_action, toast.on_cancel = action, on_cancel
    if not visible and percent is not None and toast.dismissed == (key or message):
        toast.message = message  # dismissed during this work: keep up, out of sight
        return toast
    toast.dismissed = None
    has_action = bool(action_text and action is not None)
    layout_key = (message, level, detail, action_text, has_action, percent is not None,
                  on_cancel is not None)
    unchanged = visible and toast.layout_key == layout_key
    if not unchanged:
        _set_level(toast.mark, level)
        toast.message, toast.detail_text = message, detail
        toast.detail.setVisible(bool(detail))
        _show_progress_row(toast, percent is not None)
        toast.action.setText(action_text)
        toast.action.setVisible(has_action)
        toast.cancel.setVisible(on_cancel is not None)
        toast.cancel.setEnabled(True)
        burst = visible and now - toast.updated_at < _BURST_S
        _fit_activity(toast, host, message, keep=toast.size() if burst else None)
        _arrange_toasts(host, showing=toast)
    toast.layout_key = layout_key
    if percent is not None:
        _show_percent(toast, percent)
    if toast.level != level or not visible or level == "warning" and not unchanged:
        toast.shown_at = now
    toast.level = level
    toast.updated_at = now
    toast.show()
    toast.raise_()
    toast.timer.start(_activity_timeout(level, duration_ms, percent))
    return toast


def _show_progress_row(toast, shown: bool) -> None:
    """Show or hide the activity toast's progress bar and percent. A hidden
    nested layout still keeps its margins' room, so they go with it."""
    toast.bar.setVisible(shown)
    toast.percent.setVisible(shown)
    toast.progress_row.setContentsMargins(0, 5 if shown else 0, 0, 1 if shown else 0)


def _show_percent(toast, percent: int) -> None:
    if (percent < 0) != (toast.bar.maximum() == 0):
        toast.bar.setRange(0, 0 if percent < 0 else 100)
    if percent < 0:
        toast.percent.setText("")
        return
    if toast.bar.value() != percent:
        toast.bar.setValue(percent)
    toast.percent.setText(f"{percent}%")


def activity_progress(parent, progress, *, detail=None, key: str = ""):
    """Move the progress bar of the window's activity toast to *progress*
    (0-100) - and its detail line to *detail* when given - without laying the
    toast out again. Returns the toast, or None when the activity toast shows
    no progress (none yet, replaced by another message, or dismissed): show
    one with ``activity_toast(..., progress=0)`` first.  With *key*, only the
    toast of that work moves (two batches at once moved one bar between
    them, and its Cancel stopped only one)."""
    host = parent.window() if parent is not None else None
    toast = getattr(host, "_nikshbridge_activity_toast", None) if host is not None else None
    percent = _percent(progress)
    if toast is None or not _alive(toast) or percent is None:
        return None
    if key and (toast.pending or toast.kwargs).get("key") != key:
        return None  # the toast shows other work
    pending = toast.pending
    if pending is not None and pending.get("progress") is not None:
        pending["progress"] = percent  # held behind a fresh warning: shown with it later
        if detail is not None:
            pending["detail"] = detail
        return toast
    if toast.isHidden() or toast.bar.isHidden():
        return None
    if detail is not None and detail != toast.detail_text:
        return activity_toast(host, **dict(toast.kwargs, detail=detail,
                                           progress=UNKNOWN if percent < 0 else percent))
    toast.kwargs["progress"] = percent
    _show_percent(toast, percent)
    toast.timer.start(_activity_timeout(toast.level, toast.kwargs.get("duration_ms"), percent))
    return toast


def end_activity(parent, key: str) -> None:
    """The work *key* is over: its progress toast goes (it stayed up to
    ``_PROGRESS_IDLE_MS`` with a Cancel that did nothing when the outcome
    showed no toast, Silent on); a toast that shows other work stays."""
    host = parent.window() if parent is not None else None
    toast = getattr(host, "_nikshbridge_activity_toast", None) if host is not None else None
    if toast is None or not _alive(toast) or not key:
        return
    if toast.dismissed == key:
        toast.dismissed = None
    if toast.kwargs.get("key") == key and not toast.isHidden():
        toast.timer.stop()
        toast.hide()


def toasts_muted(parent) -> bool:
    """Whether the window's toasts are muted: Silent is ticked in the log
    while the log shows (the window says, see MainWindow.toasts_muted)."""
    host = parent.window() if parent is not None else None
    muted = getattr(host, "toasts_muted", None)
    return bool(muted()) if callable(muted) else False


def copy_to_clipboard(parent, text: str, what: str = "") -> None:
    """Put *text* on the clipboard and say so.

    Every clipboard write in the GUI was silent, so a copy that worked looked
    exactly like one that did nothing — the user had to paste somewhere else
    to find out. *what* names the thing copied ("the phone number"); without
    it the toast counts the lines.
    """
    from PySide6.QtWidgets import QApplication

    text = text or ""
    QApplication.clipboard().setText(text)
    host = parent.window() if parent is not None else None
    if host is None:
        return
    if not text:
        activity_toast(host, "Nothing to copy", level="warning")
        return
    if what:
        message = f"Copied {what}"
    else:
        lines = text.count(chr(10)) + 1
        message = "Copied 1 line" if lines == 1 else f"Copied {lines} lines"
    activity_toast(host, message, level="ok")


def _fit_activity(toast, host, message: str, keep=None) -> None:
    """Give the activity toast's text column its one-line width (the message
    and the detail line wrap only past the widest allowed width; a progress
    bar wants ``_PROGRESS_MIN``), then size the whole toast around it. With
    *keep* (the current size, during a burst of updates) it only grows."""
    toast.ensurePolished()
    label, detail, layout = toast.text, toast.detail, toast.layout()
    _invalidate(layout)
    anchor, work = _toast_area(host)
    # The text may use the window's visible width less the side gaps and the
    # toast's icon and buttons, up to the widest one-line message.
    scale = _font_scale(label)
    chrome = _row_chrome(layout, toast.column)
    widest = round(_ACTIVITY_TEXT_MAX * scale)
    limit = min(widest, anchor.width() - 2 * _TOAST_SIDE - chrome)
    # A very narrow window must not squeeze every word onto its own line:
    # the toast may then overhang the window, but never the screen.
    limit = max(limit, min(round(_ACTIVITY_TEXT_MIN * scale), widest))
    limit = max(40, min(limit, work.width() - chrome))
    metrics = label.fontMetrics()
    room = limit - _label_extra(label)
    shown = _breakable(message, metrics, room)
    lines = max(1, min(_ACTIVITY_LINES, (work.height() - 40) // max(1, metrics.lineSpacing())))
    shown = _shortened(shown, metrics, room, lines, "(shortened — the log has all of it)")
    label.setText(shown)
    # QLabel measures every width below its minimum at the minimum, so the
    # previous message's fixed width has to go before measuring this one.
    label.setMinimumWidth(0)
    label.setMaximumWidth(_QWIDGETSIZE_MAX)
    width = _one_line_width(label, limit)
    if not detail.isHidden():
        detail_metrics = detail.fontMetrics()
        detail_room = limit - _label_extra(detail)
        detail.setText(_shortened(_breakable(toast.detail_text, detail_metrics, detail_room),
                                  detail_metrics, detail_room, _DETAIL_LINES, "(shortened)"))
        detail.setMinimumWidth(0)
        detail.setMaximumWidth(_QWIDGETSIZE_MAX)
        width = max(width, _one_line_width(detail, limit))
    if not toast.bar.isHidden():
        toast.percent.setFixedWidth(toast.percent.fontMetrics().horizontalAdvance("100%")
                                    + _label_extra(toast.percent) + 2)
        width = max(width, min(limit, round(_PROGRESS_MIN * scale)))
    min_height = 0
    if keep is not None:
        width = max(width, min(limit, keep.width() - chrome))
        min_height = keep.height()
    label.setFixedWidth(width)
    if not detail.isHidden():
        detail.setFixedWidth(width)
    _fit_toast(toast, chrome + width, min_height=min_height)


_LAST_ERROR_SOUND = [float("-inf")]


def _play_error_sound() -> None:
    try:
        if sys.platform == "win32":
            import winsound

            winsound.MessageBeep(winsound.MB_ICONHAND)
            return
    except Exception:
        pass
    try:
        from PySide6.QtWidgets import QApplication

        QApplication.beep()
    except Exception:
        pass


def _error_beep() -> None:
    """The alert sound, at most once every ``_ERROR_BEEP_GAP_S`` seconds."""
    import time

    now = time.monotonic()
    if now - _LAST_ERROR_SOUND[0] < _ERROR_BEEP_GAP_S:
        return
    _LAST_ERROR_SOUND[0] = now
    _play_error_sound()


def error_toast(parent, message: str, *, title: str = "Error", action_text: str = "Show log",
                action=None, duration_ms: int = 12000):
    """A larger toast at the bottom centre of the window, with a beep: the
    same card as the other toasts, in red (a red-tinted card and edge, a red
    alert icon), the message selectable, and Show log, Copy and ×.

    Errors arriving while it is up update it in place and count them, so a
    burst of failures is one popup and one sound, not a pile of both: the
    sound plays only when the toast appears, not for errors that update it.
    A very long message (a stack trace) is shortened on screen; Copy and the
    log have all of it.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

    host = parent.window() if parent is not None else None
    if host is None:
        return None
    _tell_toast(host, "error", title, message,
                actions=[(_action_key(action_text), action_text, action)])
    if notices.left_out(host):
        return None
    toast = getattr(host, "_nikshbridge_error_toast", None)
    if toast is None or not _alive(toast):
        toast = _toast_window(host, "errorToast")
        row = QHBoxLayout(toast)
        row.setContentsMargins(12, 12, 8, 12)
        row.setSpacing(12)
        toast.mark = _badge("error")
        row.addWidget(toast.mark, 0, Qt.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        toast.title = QLabel()
        toast.title.setObjectName("errorToastTitle")
        toast.title.setTextFormat(Qt.PlainText)
        column.addWidget(toast.title)
        toast.text = QLabel()
        toast.text.setObjectName("errorToastText")
        toast.text.setTextFormat(Qt.PlainText)
        toast.text.setWordWrap(True)
        toast.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        _clean_copy_menu(toast.text, lambda: toast.message)
        column.addWidget(toast.text)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 6, 0, 0)
        buttons.setSpacing(6)
        toast.action = _toast_button("", lambda: toast.on_action and toast.on_action(),
                                     primary=True)
        buttons.addWidget(toast.action)
        # The toast never takes keyboard focus (typing must stay in the
        # terminal or on the device screen), so Ctrl+C would reach the
        # terminal and stop its command. Copy the message with a button.
        copy = _toast_button("Copy", lambda: _copy_text(toast.message, toast))
        copy.setToolTip("Copy the error message")
        buttons.addWidget(copy)
        buttons.addStretch(1)
        column.addLayout(buttons)
        row.addLayout(column, 1)
        row.addWidget(_close_button(toast.hide), 0, Qt.AlignTop)
        toast.column, toast.buttons = column, buttons
        toast.count = 0
        host._nikshbridge_error_toast = toast
    # Only a dismissed or timed-out toast starts counting again from 1.
    appearing = toast.isHidden()
    toast.count = 1 if appearing else toast.count + 1
    toast.title.setText(title if toast.count == 1 else f"{title} ({toast.count})")
    toast.message = message
    toast.on_action = action
    toast.action.setText(action_text)
    toast.action.setVisible(bool(action_text and action is not None))
    toast.ensurePolished()
    for label in (toast.title, toast.text):  # measured afresh, not at the last width
        label.setMinimumWidth(0)
        label.setMaximumWidth(_QWIDGETSIZE_MAX)
    _invalidate(toast.layout())
    anchor, work = _toast_area(host)
    scale = _font_scale(toast.text)
    chrome = _row_chrome(toast.layout(), toast.column)
    width = min(round(_ERROR_WIDTH[1] * scale),
                max(round(_ERROR_WIDTH[0] * scale), anchor.width() - 160))
    # A small window: stay inside it when the buttons still fit, and on the
    # screen in any case.
    least = chrome + toast.buttons.sizeHint().width()
    width = min(width, max(anchor.width() - 2 * _TOAST_SIDE, least))
    width = min(width, work.width())
    column_width = max(width - chrome, min(toast.buttons.sizeHint().width(), work.width() - chrome))
    width = chrome + column_width
    text_width = column_width - _label_extra(toast.text)
    toast.title.setFixedWidth(column_width)
    toast.text.setFixedWidth(column_width)
    metrics = toast.text.fontMetrics()
    broken = _breakable(message, metrics, text_width)
    lines = _ERROR_LINES
    for _attempt in range(4):
        toast.text.setText(_shortened(broken, metrics, text_width, lines,
                                      "(shortened — Copy or Show log has all of it)"))
        _fit_toast(toast, width)
        if toast.height() <= work.height() or lines == 1:
            break
        # Still taller than the screen: fewer lines, so the buttons stay on it.
        excess = toast.height() - work.height()
        lines = max(1, lines - (excess + metrics.lineSpacing() - 1) // metrics.lineSpacing())
    _arrange_toasts(host, showing=toast)
    toast.show()
    toast.raise_()
    toast.timer.start(duration_ms)
    if appearing:
        _error_beep()
    return toast


def saved_dialog(parent, path: str, what: str = "file") -> None:
    """After saving, show a popup with the path (as a clickable link) and
    Open file / Open folder / Close buttons."""
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtWidgets import QMessageBox, QLabel

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Information)
    box.setWindowTitle("Saved")
    box.setTextFormat(Qt.RichText)
    box.setText(f"Saved {html.escape(what)}.")
    # A properly percent-encoded file URL (spaces, '#', '%' in names) and an
    # escaped label, so '<' or '&' in a path can never inject markup.
    href = QUrl.fromLocalFile(os.path.abspath(path)).toString(QUrl.FullyEncoded)
    box.setInformativeText(
        f'<a href="{html.escape(href, quote=True)}">{html.escape(path)}</a>'
    )
    # make the file link actually clickable (opens the file in its default app)
    for lbl in box.findChildren(QLabel):
        lbl.setOpenExternalLinks(True)
        lbl.setTextInteractionFlags(lbl.textInteractionFlags() | Qt.TextBrowserInteraction)
    b_open = box.addButton("Open file", QMessageBox.AcceptRole)
    b_folder = box.addButton("Open folder", QMessageBox.ActionRole)
    box.addButton("Close", QMessageBox.RejectRole)
    box.setDefaultButton(b_open)
    box.exec()
    clicked = box.clickedButton()
    # the box has a parent, so without this every save leaked one dialog
    box.deleteLater()
    if clicked is b_open:
        open_path(path)
    elif clicked is b_folder:
        reveal_path(path)

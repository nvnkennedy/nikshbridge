"""The parts NikShBridge's dialogs are made of, so they look alike and like a
desktop dialog: a header (the dialog's icon, its title and one line on what
it is for), forms whose labels line up, port fields without spin arrows (the
theme draws none, so they showed two empty boxes), and at the bottom right a
button row: the dialog's action as the default button (Enter) and Cancel
beside it (Esc), one height and one width.

Before 1.1.2 the connect and target dialogs had no title inside, Cancel was a
bare text button beside a filled Connect, Pair was two text prompts in a row
and Discover a Yes / No message box."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractSpinBox, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from .icons import icon

#: the least width of a dialog's buttons (a short "OK" is as wide as Cancel)
BUTTON_WIDTH = 96


def header(title: str, text: str, glyph: str, tone: str) -> QWidget:
    """The dialog's head: its icon in a tinted badge, its title and one line
    (it wraps) on what it does."""
    head = QWidget()
    head.setObjectName("dialogHeader")
    row = QHBoxLayout(head)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    badge = QToolButton()
    badge.setObjectName("welcomeBadge")  # (the theme's tinted badge, as on the start page)
    badge.setProperty("tone", tone)
    badge.setIcon(icon(glyph, tone))
    badge.setFixedSize(36, 36)
    from PySide6.QtCore import QSize

    badge.setIconSize(QSize(20, 20))
    badge.setFocusPolicy(Qt.NoFocus)
    badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    row.addWidget(badge, 0, Qt.AlignTop)
    column = QVBoxLayout()
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    head.title = QLabel(title)
    head.title.setObjectName("dialogTitle")
    head.lead = QLabel(text)
    head.lead.setObjectName("dialogLead")
    head.lead.setWordWrap(True)
    column.addWidget(head.title)
    column.addWidget(head.lead)
    row.addLayout(column, 1)
    head.badge = badge
    return head


def form() -> QFormLayout:
    """A form: labels right-aligned beside their fields, which grow."""
    layout = QFormLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
    layout.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
    layout.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    layout.setRowWrapPolicy(QFormLayout.DontWrapRows)
    layout.setHorizontalSpacing(12)
    layout.setVerticalSpacing(8)
    return layout


def align_labels(*forms) -> None:
    """One label column for *forms* shown one under another: each label as
    wide as the widest, so their fields start at one edge."""
    labels = []
    for layout in forms:
        for row in range(layout.rowCount()):
            item = layout.itemAt(row, QFormLayout.LabelRole)
            widget = item.widget() if item is not None else None
            if widget is not None:
                labels.append(widget)
    if not labels:
        return
    for label in labels:
        label.ensurePolished()
    widest = max(label.sizeHint().width() for label in labels)
    for label in labels:
        label.setMinimumWidth(widest)
        if isinstance(label, QLabel):
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)  # its text by the field


def choice_box(box, letters: int = 20):
    """*box* (a QComboBox) asks for room for *letters* characters and its
    icon, not for its longest entry (a long one made the dialog wider than
    the screen); the list it opens still shows every entry whole."""
    from PySide6.QtWidgets import QComboBox

    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(letters)
    view = box.view()
    if view is not None:
        view.setTextElideMode(Qt.ElideNone)
    return box


def port_box(value: int) -> QSpinBox:
    """A TCP port (1 to 65535), typed: no spin arrows."""
    box = QSpinBox()
    box.setRange(1, 65535)
    box.setValue(int(value))
    box.setButtonSymbols(QAbstractSpinBox.NoButtons)
    box.setProperty("typed", "true")  # (the theme leaves no room for buttons)
    return box


def buttons(layout, primary: str, *, cancel: str = "Cancel", glyph: str = ""):
    """The button row at the bottom right of *layout* (a footer row): the
    dialog's action *primary* as the default button and *cancel* beside it,
    in the platform's order, of one width; *glyph*, the action's icon.
    Returns ``(box, action, cancel)``; connect the box's ``accepted`` and
    ``rejected``."""
    layout.addStretch(1)
    box = QDialogButtonBox()
    action = box.addButton(primary, QDialogButtonBox.AcceptRole)
    action.setProperty("role", "ok")
    if glyph:
        action.setIcon(icon(glyph, "on-accent"))
    action.setDefault(True)
    action.setAutoDefault(True)
    close = box.addButton(cancel, QDialogButtonBox.RejectRole)
    close.setAutoDefault(False)
    layout.addWidget(box)
    even_widths(action, close)
    return box, action, close


def even_widths(*widgets) -> None:
    """*widgets* one size: the widest's width (at least BUTTON_WIDTH) and
    the tallest's height (an icon made a button taller than one without)."""
    for widget in widgets:
        widget.ensurePolished()
        widget.setMinimumSize(0, 0)
    widest = max([BUTTON_WIDTH] + [w.sizeHint().width() for w in widgets])
    tallest = max(w.sizeHint().height() for w in widgets)
    for widget in widgets:
        widget.setMinimumSize(widest, tallest)


def enter_presses(dialog, action) -> None:
    """Enter in *dialog* presses *action*, wherever the focus is.  In a dialog
    every push button may become the default one (Qt's auto-default): with
    the focus in a field, Enter pressed Refresh or Scan, not Connect.  Call
    it once the dialog's buttons are all made."""
    from PySide6.QtWidgets import QPushButton

    for button in dialog.findChildren(QPushButton):
        if button is not action:
            button.setAutoDefault(False)
            button.setDefault(False)
    action.setAutoDefault(True)
    action.setDefault(True)


def fit_height(dialog) -> None:
    """Make *dialog* as tall as its word-wrapped text needs at its width.
    Qt sizes a window from its layout's minimum, which counts a wrapped label
    at its widest: with a larger font or a narrower dialog the label wraps to
    another line and was cut at the bottom (Pair a device's lead, 1.2.0's
    10.5 pt text in the offscreen font)."""
    layout = dialog.layout()
    if layout is None:
        return
    layout.activate()
    width = max(dialog.width(), dialog.minimumWidth())
    if not layout.hasHeightForWidth():
        return
    need = layout.totalHeightForWidth(width)
    if need > dialog.height():
        dialog.resize(width, need)


class _FitHeight(QObject):
    """Calls :func:`fit_height` on its dialog's show and resizes."""

    def eventFilter(self, watched, event):  # noqa: N802 (Qt's name)
        if event.type() in (QEvent.Show, QEvent.Resize, QEvent.LayoutRequest):
            fit_height(watched)
        return False


def keep_text_whole(dialog) -> None:
    """Keep *dialog* as tall as its wrapped text needs, whenever it shows or
    its size changes (see :func:`fit_height`)."""
    keeper = _FitHeight(dialog)
    dialog.installEventFilter(keeper)
    dialog._fit_height_keeper = keeper  # (kept alive with the dialog)

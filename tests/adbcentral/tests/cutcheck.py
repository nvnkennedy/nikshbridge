"""What a window cuts off, found by walking its widgets.

``cut_widgets(root)`` lists, for the widgets that show inside *root*:

- ``text``: a label whose text is wider than the label and neither wraps nor
  ends in "…" (cut mid-word), or a wrapping label too short for its lines or
  narrower than its longest word, or one whose lone "&" Qt eats;
- ``button``: a button narrower (or lower) than its text and icon, or whose
  lone "&" Qt eats (it marks a shortcut: "adb & scrcpy" showed "adb  scrcpy");
- ``squeezed``: a widget smaller than the least its layout needs, so its
  children overlap or are cut (a page that clips instead of scrolling);
- ``sticks out``: a widget that reaches past its parent (or the window);
- ``scroll``: a scroll area whose content is bigger than its view in a
  direction it may not scroll.

Content inside a scroll area's view is left alone where it may scroll.
Helpers for the tests and for the render scripts; Qt only, no app code.
"""
from __future__ import annotations

import re

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractScrollArea, QCheckBox, QComboBox, QLabel, QRadioButton,
    QScrollArea, QScrollBar, QSizePolicy, QSplitterHandle, QStackedLayout, QTabBar, QToolButton,
    QWidget,
)

ELLIPSIS = "…"
_TAGS = re.compile(r"<[^>]+>")
# Widgets that draw past their own edges on purpose, or are not content.
_SKIP_CLASSES = {"QSplitterHandle", "QScrollBar", "QRubberBand", "QSizeGrip", "QFocusFrame",
                 "QToolBarExtension", "QMenu", "QDockWidgetTitleButton", "QAbstractButton"}


def _shows(widget: QWidget, root: QWidget) -> bool:
    return (widget.isVisibleTo(root) and widget.width() > 0 and widget.height() > 0
            and not widget.isWindow())


def _in_scroll_view(widget: QWidget) -> bool:
    parent = widget.parentWidget()
    return parent is not None and parent.objectName() == "qt_scrollarea_viewport"


def _plain(text: str) -> str:
    text = _TAGS.sub("", text.replace("<br>", "\n").replace("<br/>", "\n"))
    return (text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
            .replace("&gt;", ">"))


def _label_text(label: QLabel) -> str:
    text = label.text() or ""
    if label.textFormat() == Qt.RichText or (label.textFormat() == Qt.AutoText
                                             and GuiQt.mightBeRichText(text)):
        text = _plain(text)
    return text


def _name(widget: QWidget) -> str:
    bits = [widget.metaObject().className()]
    if widget.objectName():
        bits.append(f"#{widget.objectName()}")
    text = ""
    if isinstance(widget, QLabel):
        text = _label_text(widget)
    elif isinstance(widget, QAbstractButton):
        text = widget.text()
    text = text or widget.accessibleName() or widget.toolTip()
    if text:
        text = " ".join(str(text).split())
        bits.append(repr(text[:48]))
    return " ".join(bits)


def _path(widget: QWidget, root: QWidget) -> str:
    names = []
    w = widget.parentWidget()
    while w is not None and w is not root and len(names) < 4:
        names.append(w.objectName() or w.metaObject().className())
        w = w.parentWidget()
    return " < ".join(names)


def _issue(kind, widget, root, detail):
    corner = widget.mapTo(root, widget.rect().topLeft())
    return {"kind": kind, "widget": _name(widget), "where": _path(widget, root),
            "rect": (corner.x(), corner.y(), widget.width(), widget.height()),
            "detail": detail, "object": widget}


_LONE_AMPERSAND = re.compile(r"&(?=\s|$)")


def _eaten_ampersand(text: str) -> bool:
    """A lone "&" before a space (or at the end) in a button's text, or a
    label's with a buddy: Qt takes it as a shortcut mark and shows no "&"."""
    return bool(_LONE_AMPERSAND.search(text.replace("&&", "")))


def _label_issue(label: QLabel):
    text = _label_text(label)
    if label.buddy() is not None and label.textFormat() != Qt.RichText:
        if _eaten_ampersand(label.text()):
            return "a lone '&' shows as none (write '&&')"
        text = text.replace("&&", "\0").replace("&", "").replace("\0", "&")  # as shown
    if not text.strip() or label.pixmap() is not None and not label.pixmap().isNull():
        return None
    if "Elid" in label.metaObject().className():
        return None  # draws its text elided ("…")
    shown = getattr(label, "shown_text", None)
    if callable(shown):
        text = shown()  # what it draws at its width (File Transfer's pane count)
    elif type(label).paintEvent is not QLabel.paintEvent:
        return None  # draws its own text
    room = label.contentsRect().width() - 2 * label.margin() - max(0, label.indent())
    metrics = label.fontMetrics()
    lines = text.split("\n")
    if label.wordWrap():
        words = [w for line in lines for w in line.split()]
        longest = max((metrics.horizontalAdvance(w) for w in words), default=0)
        if longest > room + 1:
            return f"longest word {longest} px, room {room} px"
        need = label.heightForWidth(label.width())
        if need > label.height() + 1:
            return f"wraps to {need} px high, has {label.height()} px"
        return None
    widest = max(metrics.horizontalAdvance(line) for line in lines)
    if widest > room + 1 and ELLIPSIS not in text:
        return f"text {widest} px, room {room} px"
    high = metrics.height() * len(lines)
    if high > label.contentsRect().height() + 2:
        return f"text {high} px high, room {label.contentsRect().height()} px"
    return None


def _button_issue(button: QAbstractButton):
    if _eaten_ampersand(button.text() or ""):
        return "a lone '&' shows as none (write '&&')"
    text = (button.text() or "").replace("&&", "\0").replace("&", "").replace("\0", "&")
    if isinstance(button, QToolButton) and button.toolButtonStyle() == Qt.ToolButtonIconOnly:
        text = ""
    if not text.strip():
        return None
    hint = button.sizeHint()
    if isinstance(button, (QCheckBox, QRadioButton)):
        need_w = hint.width()
    else:
        metrics = button.fontMetrics()
        need_w = max(metrics.horizontalAdvance(line) for line in text.split("\n"))
        if not button.icon().isNull() and not (isinstance(button, QToolButton)
                                               and button.toolButtonStyle()
                                               in (Qt.ToolButtonTextOnly,
                                                   Qt.ToolButtonTextUnderIcon)):
            need_w += button.iconSize().width() + 4
        need_w += 6  # the least room beside the text
        need_w = min(need_w, hint.width())
    if button.width() + 1 < need_w:
        return f"needs {need_w} px, has {button.width()} px"
    need_h = min(hint.height(), button.fontMetrics().height() + 2)
    if button.height() + 1 < need_h:
        return f"needs {need_h} px high, has {button.height()} px"
    return None


def _least(widget: QWidget):
    """The least room *widget* takes in a layout (Qt's qSmartMinSize)."""
    hint, least, policy = widget.sizeHint(), widget.minimumSizeHint(), widget.sizePolicy()

    def side(kind, hinted, least_v, set_v):
        value = 0
        if kind != QSizePolicy.Policy.Ignored:
            shrinks = kind.value & QSizePolicy.PolicyFlag.ShrinkFlag.value
            value = least_v if shrinks else max(hinted, least_v)
        return set_v if set_v > 0 else max(0, value)

    return type(hint)(side(policy.horizontalPolicy(), hint.width(), least.width(),
                           widget.minimumWidth()),
                      side(policy.verticalPolicy(), hint.height(), least.height(),
                           widget.minimumHeight()))


def _squeezed(widget: QWidget):
    layout = widget.layout()
    if layout is None or not layout.isEnabled():
        return None
    least = layout.totalMinimumSize()
    if isinstance(layout, QStackedLayout):  # only the page on screen shows
        page = layout.currentWidget()
        if page is None:
            return None
        least = _least(page)
    width, height = widget.width(), widget.height()
    short_w = least.width() - width
    least_h = least.height()  # (a wrapping toolbar's rows count: flowlayout.py)
    short_h = least_h - height
    if short_w > 1 or short_h > 1:
        return f"is {width}x{height}, its layout needs {least.width()}x{least_h}"
    return None


def _scroll_issue(area: QAbstractScrollArea):
    if not isinstance(area, QScrollArea) or area.widget() is None:
        return None
    content, view = area.widget(), area.viewport()
    bits = []
    if area.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff \
            and content.width() > view.width() + 1:
        bits.append(f"content {content.width()} px wide, view {view.width()} px, no scroll bar")
    if area.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff \
            and content.height() > view.height() + 1:
        bits.append(f"content {content.height()} px high, view {view.height()} px, "
                    "no scroll bar")
    return "; ".join(bits) or None


def cut_widgets(root: QWidget, *, skip=()):
    """What shows cut inside *root*: a list of issues (dicts with ``kind``,
    ``widget``, ``where``, ``rect`` in *root*'s coordinates, ``detail`` and
    ``object``).  Widgets in *skip* (and everything inside them) are left out."""
    issues = []
    skipped = set(id(w) for w in skip)
    bounds = root.rect()
    for widget in root.findChildren(QWidget):
        if not _shows(widget, root):
            continue
        if id(widget) in skipped or any(id(a) in skipped for a in _ancestors(widget, root)):
            continue
        cls = widget.metaObject().className()
        if cls in _SKIP_CLASSES or isinstance(widget, (QScrollBar, QSplitterHandle)):
            continue
        parent = widget.parentWidget()
        if isinstance(parent, QTabBar) or isinstance(widget, QTabBar):
            continue  # a tab bar scrolls its tabs (and their close buttons)
        if not _clipped_away(widget, root):
            if not _in_scroll_view(widget) and parent is not None:
                geo = widget.geometry()
                if not parent.rect().contains(geo) and not _covers_parent(widget):
                    issues.append(_issue("sticks out", widget, root,
                                         f"{tuple(geo.getRect())} in a parent of "
                                         f"{parent.width()}x{parent.height()}"))
            corner = widget.mapTo(root, widget.rect().topLeft())
            box = QRect(corner, widget.size())
            if parent is root and not bounds.contains(box):
                issues.append(_issue("sticks out", widget, root, "outside the window"))
        if _clipped_away(widget, root):
            continue  # scrolled out of view: nothing of it shows
        if isinstance(widget, QLabel):
            detail = _label_issue(widget)
            if detail:
                issues.append(_issue("text", widget, root, detail))
        elif isinstance(widget, QAbstractButton) and not isinstance(widget, QComboBox):
            detail = _button_issue(widget)
            if detail:
                issues.append(_issue("button", widget, root, detail))
        detail = _squeezed(widget)
        if detail:
            issues.append(_issue("squeezed", widget, root, detail))
        if isinstance(widget, QAbstractScrollArea):
            detail = _scroll_issue(widget)
            if detail:
                issues.append(_issue("scroll", widget, root, detail))
    return issues


def _ancestors(widget, root):
    w = widget.parentWidget()
    while w is not None and w is not root:
        yield w
        w = w.parentWidget()


def _covers_parent(widget) -> bool:
    """A widget laid over its parent's whole area (an overlay) is not cut."""
    return widget.geometry().contains(widget.parentWidget().rect())


def _clipped_away(widget, root) -> bool:
    """Whether nothing of *widget* shows: scrolled out of a scroll area's view."""
    w = widget
    rect = QRect(widget.rect())
    while w is not None and w is not root:
        parent = w.parentWidget()
        if parent is None:
            break
        rect = rect.translated(w.pos()).intersected(parent.rect())
        if rect.isEmpty():
            return True
        w = parent
    return False


def describe(issues) -> str:
    lines = []
    for issue in issues:
        x, y, w, h = issue["rect"]
        lines.append(f"  [{issue['kind']}] {issue['widget']} at {x},{y} {w}x{h}: "
                     f"{issue['detail']}  ({issue['where']})")
    return "\n".join(lines) or "  nothing cut"

"""A wrapping (flow) layout: lays items left to right and wraps to the next row
when they do not fit. Its minimum width is ONE item wide, so a row of buttons
using it never forces its pane — or the window — to stay wide."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import (QAbstractButton, QLabel, QLayout, QSizePolicy, QSpacerItem,
                               QToolButton)


class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, hspacing=6, vspacing=6):
        super().__init__(parent)
        self._items = []
        self._hspace = hspacing
        self._vspace = vspacing
        self.setContentsMargins(margin, margin, margin, margin)

    # --- QLayout plumbing ---
    def addItem(self, item):  # noqa: N802 - Qt API
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):  # noqa: N802 - Qt API
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):  # noqa: N802 - Qt API
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802 - Qt API
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):  # noqa: N802 - Qt API
        return True

    def heightForWidth(self, width):  # noqa: N802 - Qt API
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):  # noqa: N802 - Qt API
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):  # noqa: N802 - Qt API
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802 - Qt API
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    # --- the wrapping logic ---
    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = area.x(), area.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            w, h = hint.width(), hint.height()
            next_x = x + w + self._hspace
            if next_x - self._hspace > area.right() and line_h > 0:
                x = area.x()
                y = y + line_h + self._vspace
                next_x = x + w + self._hspace
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), QSize(w, h)))
            x = next_x
            line_h = max(line_h, h)
        return y + line_h - rect.y() + m.bottom()


class ToolbarFlowLayout(FlowLayout):
    """A row of buttons that behaves like a QHBoxLayout while it fits, and
    when it does not: the buttons' labels go first (the icon stays, the label
    goes into its tooltip, and comes back when there is room); only if the
    icons do not fit either do whole groups wrap, into rows as even as they
    can be, never one button alone on a row while it can be helped. A long
    row can never force the window wider.

    Groups are what lies between separators (a widget with the
    ``toolbarBreak`` property, see ``page_bar.row_separator``) and spacings;
    a separator is drawn only between two groups on one row. A label stays
    with what follows it ("Quick" with its commands).

    Supports the QHBoxLayout calls rows use: ``addWidget(w, stretch)``,
    ``addLayout(layout, stretch)``, ``addSpacing(px)`` and ``addStretch()``.
    Items after the first ``addStretch()`` are right-aligned on their row (a
    status at the right end) and items added with a stretch share the spare
    width. Hidden widgets take no room.
    """

    def __init__(self, parent=None, hspacing=8, vspacing=6):
        super().__init__(parent, 0, hspacing, vspacing)
        self._split = None
        self._stretch = {}
        self._measured = {}
        self._relabelling = False
        self._labels_shown = True

    def setSpacing(self, spacing):  # noqa: N802 - Qt API
        self._hspace = spacing

    def addWidget(self, widget, stretch=0, alignment=None):  # noqa: N802 - Qt API
        super().addWidget(widget)
        if stretch:
            self._stretch[id(self._items[-1])] = stretch

    def addLayout(self, layout, stretch=0):  # noqa: N802 - Qt API
        self.addChildLayout(layout)
        self.addItem(layout)
        if stretch:
            self._stretch[id(layout)] = stretch

    def addSpacing(self, size):  # noqa: N802 - Qt API
        self.addItem(QSpacerItem(size, 0, QSizePolicy.Fixed, QSizePolicy.Minimum))

    def addStretch(self, stretch=0):  # noqa: N802 - Qt API
        """Items added after the first call are right-aligned on their row."""
        if self._split is None:
            self._split = len(self._items)

    def takeAt(self, index):  # noqa: N802 - Qt API
        item = super().takeAt(index)
        if item is not None:
            self._stretch.pop(id(item), None)
            if self._split is not None and index < self._split:
                self._split -= 1
        return item

    def invalidate(self):  # noqa: N802 - Qt API
        # A button this layout relabels (or measures) while it lays the row
        # out: the row's sizes do not depend on its labels, so there is
        # nothing to lay out again; passed on, each such change laid the
        # window out again level by level, a pass of the event loop each.
        if not getattr(self, "_relabelling", False):     # (also while it is made)
            super().invalidate()

    def minimumSize(self):  # noqa: N802 - Qt API
        """One item wide, a button as its icon alone."""
        return self._one_item(False)

    def sizeHint(self):  # noqa: N802 - Qt API
        """One item wide, a button with its label."""
        return self._one_item(True)

    def _one_item(self, labelled: bool) -> QSize:
        # the same whether the labels show now or not: taking them away moves
        # neither size (nor lays the window out again)
        entries = [(i, item, item.sizeHint()) for i, item in enumerate(self._items)
                   if not item.isEmpty()]
        sizes = self._widths(entries)
        width = height = 0
        for i, item, _hint in entries:
            least = item.minimumSize()
            if self._labelled(item) is not None:
                least.setWidth(sizes[i][0 if labelled else 1])
            width, height = max(width, least.width()), max(height, least.height())
        m = self.contentsMargins()
        return QSize(width + m.left() + m.right(), height + m.top() + m.bottom())

    # ---- labels: shown while the row fits, else every button its icon alone ----
    # A tool button shows its icon alone by its style (its text stays: the app
    # may read it, and relabel it any time). A push button has no such style:
    # its text is kept in "flowLabel" while it shows its icon alone, and a
    # label the app gives it meanwhile becomes its label.
    def labels_shown(self) -> bool:
        """False while the row's buttons show their icons alone to fit."""
        return self._labels_shown

    def show_labels(self) -> None:
        """Every button this layout shows as its icon alone gets its label and
        its own tooltip back (before the app sets the labels itself, e.g. for
        the Compact layout); the next layout pass decides again."""
        self._set_labels([(i, item, None) for i, item in enumerate(self._items)], True)
        self._labels_shown = True
        self.invalidate()

    @staticmethod
    def _labelled(item):
        """The button of *item* that may show its icon alone, or None: one with
        an icon and a label."""
        widget = item.widget()
        if not isinstance(widget, QAbstractButton) or widget.icon().isNull():
            return None
        if isinstance(widget, QToolButton):
            if widget.property("flowStyle") is not None:
                return widget                    # showing its icon alone now
            shows = widget.text() and widget.toolButtonStyle() != Qt.ToolButtonIconOnly
            return widget if shows else None
        return widget if (widget.text() or widget.property("flowLabel")) else None

    @staticmethod
    def _compacted(button) -> bool:
        return button.property("flowStyle") is not None or bool(button.property("flowLabel"))

    @staticmethod
    def _label_of(button) -> str:
        if isinstance(button, QToolButton):
            return button.text()
        return button.property("flowLabel") or button.text()

    def _widths(self, entries):
        """``{index: (width with its label, width as its icon alone)}``."""
        out = {}
        for index, item, hint in entries:
            button = self._labelled(item)
            if button is None:
                out[index] = (hint.width(), hint.width())
                continue
            if (not isinstance(button, QToolButton) and button.property("flowLabel")
                    and button.text()):
                # relabelled by the app while it showed its icon alone: that
                # is its label now (the one kept before would come back stale)
                button.setProperty("flowLabel", None)
            out[index] = (self._measure(button, item, False),
                          self._measure(button, item, True))
        return out

    def _measure(self, button, item, icon_alone: bool) -> int:
        """The width *button* (in *item*) takes with its label or as its icon
        alone, as its style, the stylesheet and its own limits make it;
        measured once per label and look."""
        tool = isinstance(button, QToolButton)
        label = self._label_of(button)
        style = button.property("flowStyle")
        if tool and style is None:
            style = int(button.toolButtonStyle().value)
        key = (id(button), icon_alone, label, style, button.font().key(),
               button.iconSize().toTuple(), button.styleSheet(), button.style().name(),
               button.minimumWidth(), button.maximumWidth())
        if key in self._measured:
            return self._measured[key]
        was = self._relabelling
        self._relabelling = True
        try:
            if tool:
                current = button.toolButtonStyle()
                button.setToolButtonStyle(Qt.ToolButtonIconOnly if icon_alone
                                          else Qt.ToolButtonStyle(style))
                width = item.sizeHint().width()
                button.setToolButtonStyle(current)
            else:
                current = button.text()
                button.setText("" if icon_alone else label)
                width = item.sizeHint().width()
                button.setText(current)
        finally:
            self._relabelling = was
        if len(self._measured) > 512:
            self._measured.clear()
        self._measured[key] = width
        return width

    @staticmethod
    def _named_tip(label: str, tip: str):
        """The tooltip of a button showing its icon alone: its label, with its
        own tooltip after it unless that names it already (None: keep it)."""
        name = label.replace("&", "").rstrip(".…").strip()
        if not tip:
            return name or None
        if not name or name.lower() in tip.lower() or tip.lstrip().startswith("<"):
            return None
        return f"{name}: {tip}"

    def _name(self, button) -> None:
        """*button* shows its icon alone: its tooltip and its name for screen
        readers say its label (again after the app relabelled it). A tooltip
        or a name the app set since this layout's own stays."""
        label = self._label_of(button).replace("&", "")
        ours = button.property("flowName")
        if not button.accessibleName() or (ours is not None and button.accessibleName() == ours):
            if button.accessibleName() != label:
                button.setAccessibleName(label)
            button.setProperty("flowName", label)
        ours = button.property("flowTip")
        if ours is not None and button.toolTip() != ours:
            ours = None                          # the app's own now
        base = (button.property("flowTipWas") if ours is not None else button.toolTip()) or ""
        named = self._named_tip(label, base)
        if named is None or named == base:
            if ours is not None:
                button.setToolTip(base)
            button.setProperty("flowTip", None)
            button.setProperty("flowTipWas", None)
            return
        if button.toolTip() != named:
            button.setToolTip(named)
        button.setProperty("flowTip", named)
        button.setProperty("flowTipWas", base)

    @staticmethod
    def _unname(button) -> None:
        """*button* shows its label again: the tooltip and the name this layout
        gave it go (for one the app relabelled meanwhile too)."""
        ours = button.property("flowTip")
        if ours is not None and button.toolTip() == ours:
            button.setToolTip(button.property("flowTipWas") or "")
        ours = button.property("flowName")
        if ours is not None and button.accessibleName() == ours:
            button.setAccessibleName("")
        for prop in ("flowTip", "flowTipWas", "flowName"):
            button.setProperty(prop, None)

    def _set_labels(self, entries, shown: bool) -> None:
        """Show every label (*shown*) or every icon alone."""
        if self._relabelling:
            return
        self._relabelling = True
        taller = False
        try:
            for _index, item, _hint in entries:
                button = self._labelled(item)
                if button is None:
                    continue
                height = item.sizeHint().height()
                if shown:
                    if self._compacted(button):
                        if isinstance(button, QToolButton):
                            button.setToolButtonStyle(
                                Qt.ToolButtonStyle(button.property("flowStyle")))
                            button.setProperty("flowStyle", None)
                        else:
                            button.setText(button.property("flowLabel"))
                            button.setProperty("flowLabel", None)
                    self._unname(button)
                else:
                    if not self._compacted(button):
                        if isinstance(button, QToolButton):
                            button.setProperty("flowStyle", int(button.toolButtonStyle().value))
                            button.setToolButtonStyle(Qt.ToolButtonIconOnly)
                        else:
                            button.setProperty("flowLabel", button.text())
                            button.setText("")
                    self._name(button)           # (relabelled meanwhile: follows)
                taller = taller or item.sizeHint().height() != height
        finally:
            self._relabelling = False
        if taller:
            self.invalidate()                    # (a line of another height: it counts)

    # ---- rows: whole groups, as even as they can be ----
    @staticmethod
    def _is_break(item) -> bool:
        """A separator or a spacing: where one group of buttons ends."""
        if item.spacerItem() is not None:
            return True
        widget = item.widget()
        return widget is not None and bool(widget.property("toolbarBreak"))

    def _rows(self, entries, widths, width, gap, split):
        """*entries* in rows that fit *width*: no button alone on a row and no
        label apart from what it labels while that can be helped, then as few
        groups cut as can be, then the fewest rows, then the evenest."""
        seq = [e for e in entries if not self._is_break(e[1])]
        n = len(seq)
        if not n:
            return []
        between = [[] for _ in range(n)]         # breaks before seq[k]
        boundary = [False] * n                   # seq[k] starts a group
        k = 0
        for entry in entries:
            if self._is_break(entry[1]):
                if k < n:
                    between[k].append(entry)
                    boundary[k] = True
            else:
                if k and seq[k - 1][0] < split <= entry[0]:
                    boundary[k] = True           # the right-aligned part
                k += 1
        # x of each item's left and right edge, all on one endless row
        left, right, x = [0] * n, [0] * n, 0
        for k, entry in enumerate(seq):
            if k:
                x += gap + sum(widths[b[0]] + gap for b in between[k])
            left[k] = x
            x += widths[entry[0]]
            right[k] = x

        def is_button(entry):
            return isinstance(entry[1].widget(), QAbstractButton)

        def is_label(entry):
            return isinstance(entry[1].widget(), QLabel)

        # best[a]: (awkward, cut groups, rows, sum of squared widths, ends)
        best = [None] * (n + 1)
        best[n] = (0, 0, 0, 0, ())
        for a in range(n - 1, -1, -1):
            found = None
            for b in range(a + 1, n + 1):
                span = right[b - 1] - left[a]
                if span > width and b - a > 1:
                    break                        # (one item wider than the row: alone)
                rest = best[b]
                awkward = int(b - a == 1 and is_button(seq[a]))
                if b < n and is_label(seq[b - 1]) and not boundary[b]:
                    awkward += 1                 # a label apart from what it labels
                cut = int(b < n and not boundary[b])
                cost = (awkward + rest[0], cut + rest[1], 1 + rest[2],
                        span * span + rest[3], (b,) + rest[4])
                if found is None or cost[:4] < found[:4]:
                    found = cost
            best[a] = found
        rows, start = [], 0
        for end in best[0][4]:
            row = []
            for k in range(start, end):
                if k > start:
                    row.extend(between[k])       # drawn between groups on one row
                row.append(seq[k])
            rows.append(row)
            start = end
        return rows

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        width = max(0, area.width())
        split = len(self._items) if self._split is None else self._split
        entries = [
            (index, item, item.sizeHint())
            for index, item in enumerate(self._items)
            if not item.isEmpty() or item.spacerItem() is not None
        ]
        if not entries:
            return m.top() + m.bottom()
        gap = self._hspace
        sizes = self._widths(entries)

        def total(column):
            return sum(sizes[e[0]][column] for e in entries) + gap * (len(entries) - 1)

        labels = total(0) <= width
        if not test_only:
            self._labels_shown = labels
            self._set_labels(entries, labels)
            entries = [(i, item, item.sizeHint()) for i, item, _hint in entries]
        widths = {i: sizes[i][0 if labels else 1] for i, _item, _hint in entries}
        if labels or total(1) <= width:
            rows = [entries]
        else:
            rows = self._rows(entries, widths, width, gap, split)
            if not test_only:
                # a separator where a row ends is not drawn: moved out of sight
                # (hiding it would take it out of the layout for good)
                placed = {e[0] for row in rows for e in row}
                for i, item, hint in entries:
                    if i not in placed and item.widget() is not None:
                        item.widget().setGeometry(QRect(QPoint(-10000, -10000), hint))
        y = area.y()
        for number, row in enumerate(rows):
            line_h = max(hint.height() for _i, _item, hint in row)
            if not test_only:
                # nothing wider than the row (a long status is cut at its end)
                widths = {i: min(hint.width(), width) for i, _item, hint in row}
                used = sum(widths.values()) + gap * (len(row) - 1)
                weights = {i: self._stretch.get(id(item), 0) for i, item, _hint in row}
                share = sum(weights.values())
                spare = max(0, width - used)
                if share and spare:
                    for i in widths:
                        widths[i] += spare * weights[i] // share
                x = area.x()
                for i, item, hint in (e for e in row if e[0] < split):
                    w = widths[i]
                    item.setGeometry(QRect(QPoint(x, y + (line_h - hint.height()) // 2),
                                           QSize(w, hint.height())))
                    x += w + gap
                x = area.x() + width
                for i, item, hint in reversed([e for e in row if e[0] >= split]):
                    w = widths[i]
                    x -= w
                    item.setGeometry(QRect(QPoint(x, y + (line_h - hint.height()) // 2),
                                           QSize(w, hint.height())))
                    x -= gap
            y += line_h
            if number < len(rows) - 1:
                y += self._vspace
        return y - rect.y() + m.bottom()

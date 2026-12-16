"""A wrapping (flow) layout: lays items left-to-right and wraps to the next row
when they don't fit. Crucially its minimum width is just ONE item wide, so a
toolbar/button-row using it never forces the whole window to stay wide — which
is what let Win+Left/Right snap to a real half-screen and kept the ribbon's Exit
button on-screen.

Its minimum height is the rows it wraps into at the width it has, while it
shows (1.1.0): before, it was one row whatever the width, so the window's
minimum let a toolbar that had wrapped push what was under it off its page
(Remote Control's screen in a host program's small area).  A hidden one
(a page not on screen) asks for one row, as before: the width it was last
given may not be the one it gets when it shows again."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtWidgets import QLayout


class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, hspacing=6, vspacing=6):
        super().__init__(parent)
        self._items = []
        self._hspace = hspacing
        self._vspace = vspacing
        self._width = 0  # the width it was last laid out at (see minimumSize)
        self._rows_height = {}  # a width -> the height of its rows there
        self._heard_rows = 0  # the wrapped height its parents last heard of
        self._watching = None  # the widget it lays out, once it has
        self._look = None  # the timer of _recheck
        self.setContentsMargins(margin, margin, margin, margin)

    # --- QLayout plumbing ---
    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        # asked for the same width again and again in one layout pass: kept
        # until something in it changes (invalidate)
        height = self._rows_height.get(width)
        if height is None:
            height = self._do_layout(QRect(0, 0, width, 0), test_only=True)
            if len(self._rows_height) > 16:
                self._rows_height = {}
            self._rows_height[width] = height
        return height

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._width = rect.width()
        self._do_layout(rect, test_only=False)
        widget = self.parentWidget()
        if widget is not None and self._watching is not widget:
            self._watching = widget
            widget.installEventFilter(self)  # its Show and Hide (see _recheck)
        self._recheck()

    def eventFilter(self, watched, event):  # noqa: N802 (Qt's name)
        if watched is self._watching and event.type() in (QEvent.Show, QEvent.Hide):
            self._recheck()
        return False

    def _recheck(self) -> None:
        """Look again, once the event loop is back: another width, or shown
        or hidden, may mean more (or fewer) rows (see _announce)."""
        timer = self._look
        if timer is None:
            timer = self._look = QTimer(self)  # (goes with the layout)
            timer.setSingleShot(True)
            timer.setInterval(0)
            timer.timeout.connect(self._announce)
        timer.start()

    def _announce(self) -> None:
        """More (or fewer) rows than its parents last heard of: they ask for
        the minimum again."""
        rows = self._wrapped_height()
        if rows == self._heard_rows:
            return
        self._heard_rows = rows
        QLayout.invalidate(self)  # (keeps the rows measured)
        # Its parents learn of it from here, up to one that shows: a hidden
        # widget's layout is not laid out again until it shows.
        widget = self.parentWidget()
        while widget is not None:
            widget.updateGeometry()
            if widget.isVisible():
                break
            widget = widget.parentWidget()

    def invalidate(self):
        self._rows_height = {}
        super().invalidate()

    def _wrapped_height(self) -> int:
        """The height of its rows at the width it has, while it shows; 0 otherwise."""
        widget = self.parentWidget()
        if self._width <= 0 or widget is None or not widget.isVisible():
            return 0
        return self.heightForWidth(self._width)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        size.setHeight(max(size.height(), self._wrapped_height()))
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
    """A page toolbar that behaves like a QHBoxLayout while it fits and wraps
    onto more rows when it doesn't, so a long toolbar can never force the whole
    window wider than the screen.

    Supports the QHBoxLayout calls toolbars use: ``addWidget(w, stretch)``,
    ``addLayout(layout, stretch)``, ``addSpacing(px)`` and ``addStretch()``.
    On one row, items after the first ``addStretch()`` are right-aligned and
    items added with a stretch share the spare width.
    """

    def __init__(self, parent=None, hspacing=8, vspacing=6):
        super().__init__(parent, 0, hspacing, vspacing)
        self._split = None
        self._stretch = {}

    def setSpacing(self, spacing):
        self._hspace = spacing
        self.invalidate()  # (the heights kept were for the old one)

    def addWidget(self, widget, stretch=0, alignment=None):
        super().addWidget(widget)
        if stretch:
            self._stretch[id(self._items[-1])] = stretch

    def addLayout(self, layout, stretch=0):
        self.addChildLayout(layout)
        self.addItem(layout)
        if stretch:
            self._stretch[id(layout)] = stretch

    def addSpacing(self, size):
        from PySide6.QtWidgets import QSizePolicy, QSpacerItem

        self.addItem(QSpacerItem(size, 0, QSizePolicy.Fixed, QSizePolicy.Minimum))

    def addStretch(self, stretch=0):
        """Items added after the first call are right-aligned while the row fits."""
        if self._split is None:
            self._split = len(self._items)

    def takeAt(self, index):
        item = super().takeAt(index)
        if item is not None:
            self._stretch.pop(id(item), None)
            if self._split is not None and index < self._split:
                self._split -= 1
        return item

    # ---- when the row does not fit: labels go first, then whole groups wrap --
    # A tool button shows its icon alone by its style (its text stays: the
    # app may read it, and relabel it any time).  A push button has no such
    # style: its text is kept in "flowLabel" while it shows its icon alone,
    # and a label the app gives it meanwhile becomes its label.
    @staticmethod
    def _is_tool(button) -> bool:
        from PySide6.QtWidgets import QToolButton

        return isinstance(button, QToolButton)

    def _labelled(self, item):
        """The button of *item* that may show its icon alone, or None: one with
        an icon and a label (its label stays its tooltip), unless it is to
        keep its label whatever the room ("keepsLabel": it wraps instead)."""
        from PySide6.QtWidgets import QAbstractButton

        widget = item.widget()
        if (not isinstance(widget, QAbstractButton) or widget.icon().isNull()
                or widget.property("keepsLabel")):
            return None
        if self._is_tool(widget):
            if widget.property("flowStyle") is not None:
                return widget  # showing its icon alone now
            labelled = widget.text() and widget.toolButtonStyle() != Qt.ToolButtonIconOnly
            return widget if labelled else None
        return widget if (widget.text() or widget.property("flowLabel")) else None

    @staticmethod
    def _compacted(button) -> bool:
        if button.property("flowStyle") is not None:
            return True
        return bool(button.property("flowLabel"))

    @staticmethod
    def set_label_first_to_go(widget, first: bool = True) -> None:
        """*widget*'s label goes before the others': a nice to have, shown
        where the row has room for every label."""
        widget.setProperty("flowFirst", bool(first))

    @staticmethod
    def _early(item) -> bool:
        widget = item.widget()
        return widget is not None and bool(widget.property("flowFirst"))

    def _widths(self, entries):
        """``{index: (full width, compact width)}`` of *entries*."""
        out = {}
        for index, item, hint in entries:
            button = self._labelled(item)
            if button is None:
                out[index] = (hint.width(), hint.width())
                continue
            if not self._is_tool(button) and button.property("flowLabel") and button.text():
                # The app gave it a new label while it showed its icon alone
                # ("Start" became "Stop"): that one is its label now, never
                # the one kept before (it would come back stale).
                button.setProperty("flowLabel", None)
            out[index] = (self._measure(button, False), self._measure(button, True))
        return out

    def full_width(self, widget) -> int:
        """The width *widget* takes with its label shown, whether or not this
        layout shows its icon alone right now.  A width planned from what
        shows (Remote Control's card, from its toolbar) shrank with each
        label put away, and stayed narrow: on wider fonts a screen started and
        stopped left the card 44 px narrower than before."""
        from PySide6.QtWidgets import QWidgetItem

        least = widget.minimumWidth()
        button = self._labelled(QWidgetItem(widget))
        if button is None:
            return max(widget.sizeHint().width(), least)
        return max(self._measure(button, False), least)

    def icon_width(self, button) -> int:
        """The width *button* takes with its icon alone."""
        return max(self._measure(button, True), button.minimumWidth())

    def _measure(self, button, icon_alone: bool) -> int:
        """The width *button* takes with its label or its icon alone, as its
        style and the theme draw it (a minimum width included); measured once
        per label and font."""
        tool = self._is_tool(button)
        # a push button's label: its text, or the one kept while it shows its
        # icon alone (a text the app gave it since is the label now)
        label = button.text() if tool or button.text() else button.property("flowLabel")
        style = button.property("flowStyle")
        if tool and style is None:
            style = int(button.toolButtonStyle().value)
        key = (id(button), icon_alone, label, style, button.font().key(),
               button.iconSize().toTuple(), button.styleSheet(), button.style().name(),
               button.logicalDpiX())
        cache = self.__dict__.setdefault("_measured", {})
        if key in cache:
            return cache[key]
        was = getattr(self, "_relabelling", False)
        self._relabelling = True
        try:
            if tool:
                current = button.toolButtonStyle()
                button.setToolButtonStyle(Qt.ToolButtonIconOnly if icon_alone
                                          else Qt.ToolButtonStyle(style))
                width = button.sizeHint().width()
                button.setToolButtonStyle(current)
            else:
                current = button.text()
                button.setText("" if icon_alone else label)
                width = button.sizeHint().width()
                button.setText(current)
        finally:
            self._relabelling = was
        if len(cache) > 512:
            cache.clear()
        cache[key] = width
        return width

    def _set_labels(self, entries, show) -> None:
        """Show the label of each entry *show(item)* is true for, and the
        others' icon alone."""
        if getattr(self, "_relabelling", False):
            return
        self._relabelling = True
        try:
            for _index, item, _hint in entries:
                shown = show(item)
                button = self._labelled(item)
                if button is None:
                    continue
                if shown and self._compacted(button):
                    if self._is_tool(button):
                        label = button.text()
                        button.setToolButtonStyle(Qt.ToolButtonStyle(button.property("flowStyle")))
                        button.setProperty("flowStyle", None)
                    else:
                        label = button.property("flowLabel")
                        button.setText(label)
                        button.setProperty("flowLabel", None)
                    # the tooltip this layout gave it goes; one the app set
                    # since (it differs from ours) stays
                    if button.property("flowTip") is not None:
                        if button.toolTip() == button.property("flowTip"):
                            button.setToolTip("")
                        button.setProperty("flowTip", None)
                elif not shown and not self._compacted(button) and button.text():
                    label = button.text().replace("&", "")
                    ours = button.property("flowTip")
                    if not button.toolTip() or (ours is not None and button.toolTip() == ours):
                        button.setToolTip(label)
                        button.setProperty("flowTip", label)
                    if not button.accessibleName():
                        button.setAccessibleName(label)
                    if self._is_tool(button):
                        button.setProperty("flowStyle", int(button.toolButtonStyle().value))
                        button.setToolButtonStyle(Qt.ToolButtonIconOnly)
                    else:
                        button.setProperty("flowLabel", button.text())
                        button.setText("")
                elif not shown and self._is_tool(button):
                    # a tool button relabelled while it shows its icon alone:
                    # the tooltip this layout gave it follows the new label
                    ours = button.property("flowTip")
                    label = button.text().replace("&", "")
                    if ours is not None and button.toolTip() == ours and ours != label:
                        button.setToolTip(label)
                        button.setProperty("flowTip", label)
        finally:
            self._relabelling = False

    @staticmethod
    def _is_break(item) -> bool:
        """A separator line or a spacing: where one group of buttons ends."""
        if item.spacerItem() is not None:
            return True
        widget = item.widget()
        return widget is not None and widget.objectName() == "barSeparator"

    def _rows(self, entries, widths, width, gap):
        """*entries* in as few rows as fit *width*, whole groups kept together
        and the rows as even as they can be (no button alone on a row while a
        group can be split more evenly)."""
        # groups, each with the separator before it (drawn between two groups
        # on one row, left out where a row ends)
        groups, group, lead = [], [], None
        for entry in entries:
            if self._is_break(entry[1]):
                if group:
                    groups.append((lead, group))
                    group = []
                lead = entry
            else:
                if not group and not groups:
                    lead = None
                group.append(entry)
        if group:
            groups.append((lead, group))
        # a group wider than the row is wrapped button by button
        units = []
        for lead, group in groups:
            span = sum(widths[e[0]] for e in group) + gap * (len(group) - 1)
            if span > width:
                units.extend((lead if i == 0 else None, [e]) for i, e in enumerate(group))
            else:
                units.append((lead, group))

        def members(chunk):
            out = []
            for number, (lead, items) in enumerate(chunk):
                if number and lead is not None:
                    out.append(lead)
                out.extend(items)
            return out

        def span(chunk):
            parts = members(chunk)
            return sum(widths[e[0]] for e in parts) + gap * (len(parts) - 1)

        # the fewest rows, then the most even split into that many (small n)
        best = None
        for count in range(1, len(units) + 1):
            best = self._even_split(units, count, span, width)
            if best is not None:
                break
        if best is None:
            best = [[unit] for unit in units]
        return [members(chunk) for chunk in best]

    @staticmethod
    def _even_split(units, count, span, width):
        """*units* cut into *count* consecutive rows that each fit *width*,
        the widest as narrow as it can be; None when they cannot fit."""
        from functools import lru_cache

        n = len(units)

        @lru_cache(maxsize=None)
        def best(start, rows):
            if rows == 1:
                s = span(units[start:])
                return (s, (n,)) if s <= width else None
            found = None
            for end in range(start + 1, n - rows + 2):
                s = span(units[start:end])
                if s > width:
                    break
                rest = best(end, rows - 1)
                if rest is None:
                    continue
                worst = max(s, rest[0])
                if found is None or worst < found[0]:
                    found = (worst, (end,) + rest[1])
            return found

        if count > n:
            return None
        result = best(0, count)
        if result is None:
            return None
        cuts, start, rows = result[1], 0, []
        for end in cuts:
            rows.append(units[start:end])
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

        # every label, then all but those that go first, then none
        def total(show):
            return (sum(sizes[i][0 if show(item) else 1] for i, item, _hint in entries)
                    + gap * (len(entries) - 1))

        for show in (lambda _item: True, lambda item: not self._early(item), lambda _item: False):
            fits = total(show) <= width
            if fits:
                break
        if not test_only:
            self._set_labels(entries, show)
            entries = [(i, item, item.sizeHint()) for i, item, _hint in entries]
        widths = {i: sizes[i][0 if show(item) else 1] for i, item, _hint in entries}
        if fits:
            rows = [entries]
        else:
            rows = self._rows(entries, widths, width, gap)
            if not test_only:  # a separator where a row ends is not drawn:
                # moved out of sight (the layout item keeps a widget inside
                # the toolbar, at its top left; hiding it would take it out of
                # the layout, and it could not come back)
                placed = {e[0] for row in rows for e in row}
                for i, item, hint in entries:
                    if i not in placed and item.widget() is not None:
                        item.widget().setGeometry(QRect(QPoint(-10000, -10000), hint))
        y = area.y()
        for number, row in enumerate(rows):
            line_h = max(hint.height() for _i, _item, hint in row)
            if not test_only:
                one_row = len(rows) == 1
                widths = {i: hint.width() for i, _item, hint in row}
                used = sum(widths.values()) + gap * (len(row) - 1)
                weights = {i: self._stretch.get(id(item), 0) for i, item, _hint in row}
                share = sum(weights.values())
                spare = max(0, width - used)
                if share and spare:
                    for i in widths:
                        widths[i] += spare * weights[i] // share
                left = [e for e in row if not one_row or e[0] < split]
                right = [e for e in row if one_row and e[0] >= split]
                x = area.x()
                for i, item, hint in left:
                    w = widths[i]
                    item.setGeometry(QRect(QPoint(x, y + (line_h - hint.height()) // 2),
                                           QSize(w, hint.height())))
                    x += w + gap
                x = area.x() + width
                for i, item, hint in reversed(right):
                    w = widths[i]
                    x -= w
                    item.setGeometry(QRect(QPoint(x, y + (line_h - hint.height()) // 2),
                                           QSize(w, hint.height())))
                    x -= gap
            y += line_h
            if number < len(rows) - 1:
                y += self._vspace
        return y - rect.y() + m.bottom()

"""Small outline icons for the file browser, drawn with QPainter.

Each glyph is a few strokes on a 24 x 24 grid, scaled to the size asked for, in
a colour looked up when it is painted. One ``QIcon`` so follows a live theme
switch (the app restyles, the buttons repaint, the new colour is used); nothing
is cached per theme. Needs no QtSvg.

Tones: ``"blue"`` (this PC), ``"green"`` (the remote host), ``"accent"``,
``"text"``, ``"dim"``, the file kinds' ``"amber"``, ``"purple"``, ``"teal"``,
``"red"``, ``"pink"``, ``"orange"``, and ``"on-danger"`` (white, on a red
button); see :func:`tone_color`.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPainterPath, QPen, QPixmap

from . import theme

# (Black, White) for each colour tone, ADB Central's: vivid, light enough to
# read on black, deep enough on white
_HUES = {
    "blue": ("#5aa9ff", "#0a5fe0"),
    "green": ("#3ee584", "#0f8a40"),
    "amber": ("#ffc61a", "#a86800"),
    "purple": ("#c08bff", "#7a35e0"),
    "teal": ("#22e3cf", "#00897d"),
    "red": ("#ff6474", "#d01f30"),
    "pink": ("#ff6fb5", "#c2257a"),
    "orange": ("#ff9233", "#c85200"),
    "on-danger": ("#ffffff", "#ffffff"),
}


def tone_color(tone: str, name: str = None) -> str:
    """The colour of *tone* in theme *name* (default: the theme in force)."""
    name = theme.resolve_name(name or theme.current_name())
    palette = theme.THEMES[name]
    light = theme.is_light(name)
    if tone in _HUES:
        return _HUES[tone][1 if light else 0]
    if tone == "accent":
        return theme.accent_text(name)
    if tone == "off":                    # a control that cannot be used now
        return theme.disabled_text(palette)
    return palette.get(tone, palette["dim"])


def _line(*points):
    return ("line", points)


# name -> strokes: ("line", points) a polyline; ("rect", x, y, w, h, radius);
# ("arc", cx, cy, r, start degrees, span degrees); ("fill", points) a closed
# shape washed with the colour and outlined; ("dot", x, y, r) a filled circle
_GLYPHS = {
    "house": (_line((3, 11), (12, 3.5), (21, 11)),
              _line((5.5, 9.5), (5.5, 20.5), (10, 20.5), (10, 14.5), (14, 14.5),
                    (14, 20.5), (18.5, 20.5), (18.5, 9.5))),
    "monitor": (("rect", 2, 3.5, 20, 13.5, 2), _line((8, 21), (16, 21)),
                _line((12, 17), (12, 21))),
    "download": (_line((3, 15), (3, 19.5), (21, 19.5), (21, 15)),
                 _line((12, 3), (12, 15)), _line((7, 10), (12, 15), (17, 10))),
    "folder": (("fill", ((3, 6), (9.5, 6), (11.5, 8), (21, 8), (21, 19), (3, 19))),),
    "plus": (_line((12, 5), (12, 19)), _line((5, 12), (19, 12))),
    "arrow-up": (_line((12, 20), (12, 4)), _line((5, 11), (12, 4), (19, 11))),
    "arrow-down": (_line((12, 4), (12, 20)), _line((5.5, 13.5), (12, 20), (18.5, 13.5))),
    "arrow-left": (_line((20, 12), (4, 12)), _line((11, 5), (4, 12), (11, 19))),
    "arrow-right": (_line((4, 12), (20, 12)), _line((13, 5), (20, 12), (13, 19))),
    "refresh": (("arc", 12, 12, 8.5, 60, 290), _line((20.5, 3.5), (20.5, 9), (15, 9))),
    "shield": (_line((12, 2.8), (19.5, 5.8), (19.5, 11.5), (17, 17), (12, 21.2), (7, 17), (4.5, 11.5), (4.5, 5.8), (12, 2.8)),),
    "server": (("rect", 3, 3.5, 18, 7, 2), ("rect", 3, 13.5, 18, 7, 2),
               ("dot", 7, 7, 1.3), ("dot", 7, 17, 1.3)),
    # the sessions list: hide (on its header) and show again (the edge handle)
    "chevron-left": (_line((15, 5), (8, 12), (15, 19)),),
    "chevron-right": (_line((9, 5), (16, 12), (9, 19)),),
    # file operations
    "folder-plus": (("fill", ((3, 6), (9.5, 6), (11.5, 8), (21, 8), (21, 19), (3, 19))),
                    _line((12, 10.5), (12, 16.5)), _line((9, 13.5), (15, 13.5))),
    "file": (_line((14, 3), (6, 3), (6, 21), (18, 21), (18, 7), (14, 3)),
             _line((14, 3), (14, 7), (18, 7))),
    "file-plus": (_line((14, 3), (6, 3), (6, 21), (18, 21), (18, 7), (14, 3)),
                  _line((14, 3), (14, 7), (18, 7)),
                  _line((12, 11), (12, 17)), _line((9, 14), (15, 14))),
    "external": (_line((19, 13.5), (19, 20), (4, 20), (4, 5), (10.5, 5)),
                 _line((14, 4), (20, 4), (20, 10)), _line((20, 4), (11, 13))),
    "edit": (_line((14.5, 5.5), (18.5, 9.5), (8.5, 19.5), (4, 20), (4.5, 15.5), (14.5, 5.5)),
             _line((12.5, 7.5), (16.5, 11.5))),
    "copy": (("rect", 8.5, 8.5, 12, 12, 2), _line((15.5, 8.5), (15.5, 3.5), (3.5, 3.5),
                                                  (3.5, 15.5), (8.5, 15.5))),
    "paste": (("rect", 5, 5, 14, 16, 2), ("rect", 9, 3, 6, 4, 1),
              _line((9, 12), (15, 12)), _line((9, 16), (13, 16))),
    "rename": (("rect", 3, 7, 13, 10, 2), _line((19.5, 4), (19.5, 20)),
               _line((17.5, 4), (21.5, 4)), _line((17.5, 20), (21.5, 20))),
    "trash": (_line((4, 6.5), (20, 6.5)), _line((9.5, 6.5), (9.5, 3.5), (14.5, 3.5),
                                               (14.5, 6.5)),
              _line((6, 6.5), (7, 20.5), (17, 20.5), (18, 6.5)),
              _line((10, 10.5), (10, 16.5)), _line((14, 10.5), (14, 16.5))),
    # file kinds (the remote pane's rows)
    "image": (("rect", 3, 4, 18, 16, 2), ("dot", 8.5, 9.5, 1.6),
              _line((3.5, 17.5), (9, 12.5), (13, 16), (16, 13), (20.5, 17))),
    "video": (("rect", 2.5, 6, 13.5, 12, 2), _line((16, 10.5), (21.5, 7), (21.5, 17),
                                                   (16, 13.5))),
    "music": (_line((9, 17.5), (9, 4.5), (20, 3), (20, 15.5)),
              ("arc", 6.5, 17.5, 2.5, 0, 360), ("arc", 17.5, 15.5, 2.5, 0, 360)),
    "link": (_line((10, 14), (14, 10)),
             _line((11, 7), (13.5, 4.5), (16.5, 4.5), (19.5, 7.5), (19.5, 10.5), (17, 13)),
             _line((13, 17), (10.5, 19.5), (7.5, 19.5), (4.5, 16.5), (4.5, 13.5), (7, 11))),
    "chip": (("rect", 6, 6, 12, 12, 2), _line((9, 3), (9, 6)), _line((15, 3), (15, 6)),
             _line((9, 18), (9, 21)), _line((15, 18), (15, 21)),
             _line((3, 9), (6, 9)), _line((3, 15), (6, 15)),
             _line((18, 9), (21, 9)), _line((18, 15), (21, 15))),
    # the window: session kinds, pages, the tab row and the sessions panel
    "apps": (("rect", 4, 4, 6, 6, 1), ("rect", 14, 4, 6, 6, 1), ("rect", 4, 14, 6, 6, 1), ("rect", 14, 14, 6, 6, 1)),
    "call": (_line((5, 3), (9, 3), (11, 8), (8, 10), (14, 16), (16, 13), (21, 15), (21, 19), (19, 21), (12, 18.5),
                   (5.5, 12), (3, 5), (5, 3)),),
    "phone": (("rect", 7, 2.5, 10, 19, 2), _line((11, 18.5), (13, 18.5))),
    "terminal": (("rect", 2.5, 4, 19, 16, 2.5), _line((7, 9.5), (10, 12), (7, 14.5)),
                 _line((12.5, 15), (17, 15))),
    "logs": (_line((4, 6), (20, 6)), _line((4, 10), (20, 10)), _line((4, 14), (14, 14)),
             _line((4, 18), (10, 18)), ("arc", 18, 17, 2.6, 0, 360)),
    "bookmark": (("fill", ((6, 3), (18, 3), (18, 21), (12, 16.5), (6, 21))),),
    "split": (("rect", 2.5, 3.5, 19, 17, 2), _line((11, 3.5), (11, 20.5)),
              _line((11, 12), (21.5, 12))),
    "more": (("dot", 5, 12, 1.7), ("dot", 12, 12, 1.7), ("dot", 19, 12, 1.7)),
    "pin": (_line((12, 15.5), (12, 21.5)),
            ("fill", ((8.5, 3), (15.5, 3), (14.5, 9), (18, 12.5), (18, 15.5), (6, 15.5),
                      (6, 12.5), (9.5, 9)))),
    "chevrons-left": (_line((11.5, 6), (5.5, 12), (11.5, 18)),
                      _line((19, 6), (13, 12), (19, 18))),
    "expand": (_line((3, 8.5), (3, 3), (8.5, 3)), _line((15.5, 3), (21, 3), (21, 8.5)),
               _line((21, 15.5), (21, 21), (15.5, 21)), _line((8.5, 21), (3, 21), (3, 15.5))),
    "shrink": (_line((8.5, 3), (8.5, 8.5), (3, 8.5)), _line((15.5, 3), (15.5, 8.5), (21, 8.5)),
               _line((21, 15.5), (15.5, 15.5), (15.5, 21)),
               _line((3, 15.5), (8.5, 15.5), (8.5, 21))),
    "search": (("arc", 10.5, 10.5, 6.5, 0, 360), _line((15.5, 15.5), (20.5, 20.5))),
    "plug": (_line((9, 2.5), (9, 7)), _line((15, 2.5), (15, 7)),
             ("fill", ((6, 7), (18, 7), (18, 11.5), (14.5, 15.5), (9.5, 15.5), (6, 11.5))),
             _line((12, 15.5), (12, 21.5))),
    "stop": (("fill", ((6, 6), (18, 6), (18, 18), (6, 18))),),
    "eraser": (("fill", ((14, 3.5), (20.5, 10), (12, 18.5), (7, 18.5), (3.5, 15), (3.5, 14))),
               _line((8.5, 9), (15, 15.5)), _line((12, 20.5), (20.5, 20.5))),
    "save": (("fill", ((4, 3.5), (16, 3.5), (20.5, 8), (20.5, 20.5), (3.5, 20.5), (3.5, 4))),
             _line((8, 20.5), (8, 14), (16, 14), (16, 20.5)), _line((8, 3.5), (8, 8), (14, 8))),
    "check": (_line((20, 6.5), (9.5, 17), (4.5, 12)),),
    "chevron-down": (_line((6, 9.5), (12, 15.5), (18, 9.5)),),
    "gear": (("arc", 12, 12, 3.2, 0, 360), ("arc", 12, 12, 7.8, 0, 360),
             _line((12, 1.8), (12, 4.2)), _line((12, 19.8), (12, 22.2)),
             _line((1.8, 12), (4.2, 12)), _line((19.8, 12), (22.2, 12)),
             _line((4.8, 4.8), (6.5, 6.5)), _line((17.5, 17.5), (19.2, 19.2)),
             _line((4.8, 19.2), (6.5, 17.5)), _line((17.5, 6.5), (19.2, 4.8))),
    "book": (("fill", ((4, 4), (11, 4), (12, 5.5), (13, 4), (20, 4), (20, 19), (13, 19),
                       (12, 20.5), (11, 19), (4, 19))), _line((12, 5.5), (12, 20.5))),
    "update": (("arc", 12, 12, 8.5, 0, 360), _line((12, 16.5), (12, 7.5)),
               _line((8, 11), (12, 7), (16, 11))),
    "palette": (("arc", 12, 12, 9, 0, 360), ("dot", 8, 9, 1.5), ("dot", 12.5, 7, 1.5),
                ("dot", 16.5, 10, 1.5), ("dot", 9, 14.5, 1.5)),
    "exit": (_line((10, 4), (4, 4), (4, 20), (10, 20)), _line((9, 12), (20.5, 12)),
             _line((16, 7.5), (20.5, 12), (16, 16.5))),
}

# The session kinds: the glyph and the colour tone of their icon, tab stripe and
# page bar (a serial port reached over SSH is orange, one on this PC amber).
KINDS = {
    "ssh": ("server", "teal"),
    "adb": ("phone", "green"),
    "serial": ("plug", "amber"),
    "serial-ssh": ("plug", "orange"),
    "local": ("terminal", "blue"),
    "start": ("house", "accent"),
}
# a session's state, as the dot on its icon: up, on its way, down
STATE_COLORS = {"ok": "#5fd38a", "busy": "#e8b84a", "down": "#e25c52"}


def _paint(painter, rect, name, color, weight=1.9):
    """Draw glyph *name* into *rect* (a QRect / QRectF) in *color*, its lines
    *weight* (of 24) wide."""
    side = min(rect.width(), rect.height())
    if side <= 0:
        return
    scale = side / 24.0
    left = rect.x() + (rect.width() - side) / 2.0
    top = rect.y() + (rect.height() - side) / 2.0

    def at(x, y):
        return QPointF(left + x * scale, top + y * scale)

    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.0, weight * scale))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    for stroke in _GLYPHS.get(name, ()):
        kind = stroke[0]
        if kind == "line":
            points = [at(*p) for p in stroke[1]]
            for a, b in zip(points, points[1:]):
                painter.drawLine(a, b)
        elif kind == "rect":
            _, x, y, w, h, r = stroke
            painter.drawRoundedRect(QRectF(at(x, y), at(x + w, y + h)), r * scale, r * scale)
        elif kind == "arc":
            _, cx, cy, r, start, span = stroke
            box = QRectF(at(cx - r, cy - r), at(cx + r, cy + r))
            painter.drawArc(box, int(start * 16), int(span * 16))
        elif kind == "fill":
            path = QPainterPath(at(*stroke[1][0]))
            for p in stroke[1][1:]:
                path.lineTo(at(*p))
            path.closeSubpath()
            wash = QColor(color)
            wash.setAlphaF(0.28)
            painter.fillPath(path, wash)
            painter.drawPath(path)
        elif kind == "dot":
            _, x, y, r = stroke
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(at(x, y), r * scale, r * scale)
            painter.restore()
    painter.restore()


class _GlyphEngine(QIconEngine):
    """Paints a glyph in its tone's colour of the moment (disabled: "off")."""

    def __init__(self, name, tone):
        super().__init__()
        self.name, self.tone = name, tone

    def paint(self, painter, rect, mode, state):
        tone = "off" if mode == QIcon.Disabled else self.tone
        if tone == "on-danger":
            # white for a red button — with a soft dark edge, so it still
            # shows where the button is not red (a host's own look)
            _paint(painter, rect, self.name, "#66000000", weight=4.0)
        color = tone_color(tone)
        if mode == QIcon.Selected:           # on the colour of what is open ("mark"): still plain to see
            tokens = theme.THEMES.get(theme.current_name(), theme.THEMES["dark"])
            if theme.contrast(color, tokens["mark"]) < 3:
                color = tokens["text"]
        _paint(painter, rect, self.name, color)

    def pixmap(self, size, mode, state):
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        self.paint(painter, pm.rect(), mode, state)
        painter.end()
        return pm

    def clone(self):
        return _GlyphEngine(self.name, self.tone)


def icon(name: str, tone: str = "dim") -> QIcon:
    """Glyph *name* as an icon in *tone*, following theme switches."""
    return QIcon(_GlyphEngine(name, tone))


class _CloseEngine(QIconEngine):
    """The tab close glyph (theme.close_glyph) in the colour of the moment:
    white when hovered (on the red the theme gives a hovered close button)."""

    def paint(self, painter, rect, mode, state):
        side = min(rect.width(), rect.height())
        if side <= 0:
            return
        color = theme.close_color(hover=mode in (QIcon.Active, QIcon.Selected))
        if mode == QIcon.Disabled:
            color = tone_color("off")
        image = theme.close_glyph(side, color)
        painter.drawImage(rect.x() + (rect.width() - side) // 2,
                          rect.y() + (rect.height() - side) // 2, image)

    def pixmap(self, size, mode, state):
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        self.paint(painter, pm.rect(), mode, state)
        painter.end()
        return pm

    def clone(self):
        return _CloseEngine()


def close_icon() -> QIcon:
    """The close glyph of the tabs, for a close button of our own."""
    return QIcon(_CloseEngine())


class _DotEngine(QIconEngine):
    """Another icon with a state dot on its lower right corner, ringed in the
    colour it sits on, so it stays a dot of its own on any background."""

    def __init__(self, base: QIcon, dot: str, ring: str = "ribbon"):
        super().__init__()
        self.base, self.dot, self.ring = base, dot, ring

    def paint(self, painter, rect, mode, state):
        if state == QIcon.On and mode == QIcon.Normal:
            mode = QIcon.Selected            # (the open tab draws its icon so)
        self.base.paint(painter, rect, Qt.AlignCenter, mode, state)
        if not self.dot:
            return
        side = min(rect.width(), rect.height())
        radius = max(2.5, side * 0.2)
        center = QPointF(rect.x() + rect.width() - radius - 0.5,
                         rect.y() + rect.height() - radius - 0.5)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme.THEMES.get(theme.current_name(), theme.THEMES["dark"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette.get(self.ring, palette["win"])))
        painter.drawEllipse(center, radius + max(1.0, side * 0.08), radius + max(1.0, side * 0.08))
        painter.setBrush(QColor(STATE_COLORS.get(self.dot, self.dot)))
        painter.drawEllipse(center, radius, radius)
        painter.restore()

    def pixmap(self, size, mode, state):
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        self.paint(painter, pm.rect(), mode, state)
        painter.end()
        return pm

    def clone(self):
        return _DotEngine(self.base, self.dot, self.ring)


def kind_of(session: dict) -> str:
    """The kind (a key of KINDS) of a saved session's description."""
    if (session or {}).get("type") == "serial":
        return "serial-ssh" if session.get("via_ssh") else "serial"
    kind = (session or {}).get("type")
    return kind if kind in KINDS else "ssh"


def kind_icon(kind: str, state: str = None, emoji: str = None, ring: str = "ribbon") -> QIcon:
    """A session kind's icon (or the user's own emoji for it), with the dot of
    *state* ("ok", "busy", "down") when one is given."""
    glyph, tone = KINDS.get(kind, KINDS["ssh"])
    base = theme.emoji_icon(emoji) if emoji else icon(glyph, tone)
    return QIcon(_DotEngine(base, state, ring)) if state else base


def names():
    return tuple(_GLYPHS)

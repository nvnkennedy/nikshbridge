"""The shapes the page strip and the start page paint themselves: filled and
outlined boxes, the mark of a button that opens a menu, and the colours and
fonts for them.

They are painted, not styled, so they look the same inside a host that keeps
its own look (theme="inherit": no stylesheet of NikShBridge's): the colours
then come from the widget's palette (theme.palette_colors).
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF

from . import qtutil, theme


def colors(widget) -> dict:
    """The colour tokens (theme.THEMES' keys) for what *widget* paints."""
    if getattr(qtutil.owner_window(widget), "_inherit_style", False):
        return theme.palette_colors(widget.palette())
    return theme.THEMES[theme.resolve_name(theme.current_name())]


def outline(c: dict) -> str:
    """A button's outline: plainer to see than the hairline between surfaces."""
    return theme._mix(c["border"], c["frame"], 0.45)


def box(painter, rect, fill=None, edge=None, radius=8.0, width=1.0, dashed=False) -> None:
    """A rounded box inside *rect* (a QRect), its edge drawn whole."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    area = QRectF(rect)
    if edge:
        area.adjust(width / 2, width / 2, -width / 2, -width / 2)
        pen = QPen(QColor(edge), width)
        if dashed:
            pen.setDashPattern([3.5, 2.5])
        painter.setPen(pen)
    else:
        painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(fill) if fill else Qt.NoBrush)
    painter.drawRoundedRect(area, radius, radius)
    painter.restore()


def menu_mark(painter, x, y, color) -> None:
    """The small ▾ of a button that opens a menu, its middle at *x*, *y*."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawPolygon(QPolygonF([QPointF(x - 3.5, y - 2), QPointF(x + 3.5, y - 2),
                                   QPointF(x, y + 2.5)]))
    painter.restore()


def semibold(font) -> QFont:
    font = QFont(font)
    font.setWeight(QFont.DemiBold)
    return font


def smaller(font) -> QFont:
    """*font* for a second line: 9.5 pt beside a body text of 10.5, in the same
    proportion to a host's own size, never below 9 pt."""
    font = QFont(font)
    font.setWeight(QFont.Normal)
    points = font.pointSizeF()
    if points > 0:
        font.setPointSizeF(min(points, max(9.0, points * 9.5 / theme.UI_FONT_POINTS)))
    return font

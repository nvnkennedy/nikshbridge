"""NikShBridge's two themes, Black and White: one look with ADB Central (the
same colour tokens and text sizes). Black: a black page, white text, vivid
colours; White: a white page, near-black text, vivid colours. Applied at the
QApplication level so every window and dialog is styled — or, when NikShBridge
is embedded in another application, only to its own widget tree."""

from __future__ import annotations

import os
import re

_ON_WINDOWS = os.name == "nt"
# Black and White (tokens as ADB Central's). Surfaces are told apart by their
# fill, one step off the page; fields keep a hairline edge (border), check
# boxes and a hovered field a strong one (frame). accent is a FILL (the one
# primary button, ticked boxes) under on_accent; focus rings, hovered edges and
# links use accent_text; pick is a selected row, sel the wash of a checked or
# pressed control, mark says where one is (the open tab, its page, its row in
# the list); section is the colour of headings.
_DARK = {  # Black
    "win": "#000000", "panel": "#121215", "raised": "#1c1c21", "input": "#0b0b0e",
    "tab": "#0a0a0c", "ribbon": "#0a0a0c", "button": "#27272d", "hover": "#323239",
    "border": "#35353d", "frame": "#a3a3b0",
    "text": "#ffffff", "dim": "#e4e4ea", "placeholder": "#a6a6b2", "section": "#8fd3ff",
    "accent": "#1a64ec", "accent_hover": "#1f6af5", "on_accent": "#ffffff",
    "accent_text": "#7cb8ff", "pick": "#2563eb", "pick_text": "#ffffff", "sel": "#142951",
    "mark": "#1c52b8",
    "ok": "#4ef08f", "warn": "#ffd23f", "danger_text": "#ff8c99", "danger": "#d42a3e",
}
_LIGHT = {  # White
    "win": "#ffffff", "panel": "#f6f7f9", "raised": "#ffffff", "input": "#fafbfc",
    "tab": "#f1f3f6", "ribbon": "#f1f3f6", "button": "#eaedf2", "hover": "#dde2e9",
    "border": "#d2d7df", "frame": "#5b6478",
    "text": "#0d1117", "dim": "#2d3440", "placeholder": "#646d7c", "section": "#0a4fbf",
    "accent": "#0a5fe0", "accent_hover": "#084fc0", "on_accent": "#ffffff",
    "accent_text": "#0a55cc", "pick": "#d3e4ff", "pick_text": "#06142d", "sel": "#d0dff5",
    "mark": "#b3d1ff",
    "ok": "#0b7038", "warn": "#7d5200", "danger_text": "#b8102a", "danger": "#d0122f",
}
THEMES = {"dark": _DARK, "light": _LIGHT}
THEME_NAMES = list(THEMES)
THEME_LABELS = {"dark": "Black", "light": "White"}
# The themes of 1.1 and before, and the labels: a saved setting, a host's
# option or set_theme() may still name one; each opens as the one of its kind.
_RETIRED = {"midnight": "dark", "nord": "dark", "solarized-dark": "dark", "dracula": "dark",
            "paper": "light", "nord-light": "light", "solarized-light": "light",
            "black": "dark", "white": "light"}

ACCENT = _DARK["accent"]                # (for code outside the stylesheet)
ACCENT_2 = _DARK["accent_hover"]
ACCENT_DARK = _LIGHT["accent_text"]     # accent as TEXT on White
ACCENT_TEXT = _DARK["accent_text"]      # accent as TEXT on Black
ON_ACCENT = "#ffffff"                   # text / marks on the accent fill
DANGER = "#ff6474"        # a danger icon's colour, readable on both
CLOSE_RED = "#e81123"     # a hovered close button: Windows' own close red
WARN = "#ffc61a"
TERM_BG = "#0e0e10"


def resolve_name(name, fallback="dark"):
    """The theme ("dark" or "light") for a stored or asked-for *name*: a
    current one, a retired one (it opens as the one of its kind) or a label
    ("Black", "White"); *fallback* for anything else."""
    if isinstance(name, str):
        key = name.strip().lower()
        if key in THEMES:
            return key
        if key in _RETIRED:
            return _RETIRED[key]
    return fallback


def theme_label(name) -> str:
    """"Black" or "White"."""
    return THEME_LABELS[resolve_name(name)]


# The UI font. Qt 5 on Windows starts from "MS Shell Dlg 2",
# which Windows draws as Tahoma: an old look, and its weights between regular
# and bold come out bold. None elsewhere: the system's own font stays.
UI_FONT_FAMILY = "Segoe UI"
UI_FONT_POINTS = 10.5        # the body text of the one look with ADB Central


# The font a program NikShBridge runs inside asked for (--font-family, --font-size):
# for this process only, never written to settings.json.
_host_font = (None, None)


def set_host_font(family=None, points=None) -> None:
    """Use *family* / *points* for NikShBridge's own text in this process; None
    leaves that part as it is by itself."""
    global _host_font
    _host_font = (family or None, float(points) if points else None)


def host_font_set() -> bool:
    return _host_font != (None, None)


def ui_font():
    """The QFont NikShBridge's own windows use (Segoe UI 10.5 pt, or what the host
    asked for: set_host_font), or None off Windows without such a wish. Widgets
    with a font of their own (the terminal, the logs) keep it."""
    family, points = _host_font
    if not _ON_WINDOWS and not host_font_set():
        return None
    from PySide6.QtGui import QFont
    font = QFont(family or UI_FONT_FAMILY) if family or _ON_WINDOWS else QFont()
    font.setPointSizeF(points or UI_FONT_POINTS)
    return font


def room(height: int) -> int:
    """A row's fixed *height* (made for UI_FONT_POINTS) with room for a larger
    text the host asked for; never less than it was."""
    return max(height, round(height * (_host_font[1] or UI_FONT_POINTS) / UI_FONT_POINTS))


def sized(css: str) -> str:
    """*css* with its font sizes (written for a body text of UI_FONT_POINTS) in
    proportion to the size the host asked for."""
    points = _host_font[1]
    if not points or points == UI_FONT_POINTS:
        return css
    return re.sub(r"font-size: ([0-9.]+)pt",
                  lambda m: f"font-size: {float(m.group(1)) * points / UI_FONT_POINTS:.3g}pt",
                  css)


def apply_app_style(app) -> None:
    """Windows: Qt's "windowsvista" style under NikShBridge's stylesheet, for an
    application NikShBridge runs itself (the desktop app, the --embed process).
    Qt 6.7+ starts with "windows11", whose item views size their rows their
    own way under a stylesheet (the sessions list came out half again as
    tall); NikShBridge's look is made on this one. A host's style is never
    changed."""
    if not _ON_WINDOWS:
        return
    from PySide6.QtWidgets import QStyleFactory
    if "windowsvista" in (key.lower() for key in QStyleFactory.keys()):
        app.setStyle("windowsvista")


def accent_text(name: str = "dark") -> str:
    """The accent as TEXT (links, focus rings, hovered edges) on theme *name*."""
    return THEMES[resolve_name(name)]["accent_text"]


def section_text(name: str = "dark") -> str:
    """The colour of headings (section captions, group titles)."""
    return THEMES[resolve_name(name)]["section"]


LOG_COLORS = {
    "ERROR": "#ff7a6e", "WARNING": "#ffc34d", "WARN": "#ffc34d", "stderr": "#ffb37a",
    "OK": "#5be39a", "SUCCESS": "#5be39a", "INFO": "#cfe3f7", "DEBUG": "#8a8a8a",
}
# darker, saturated variants that stay readable on the LIGHT theme's pale bg
LOG_COLORS_LIGHT = {
    "ERROR": "#c0392b", "WARNING": "#9a6700", "WARN": "#9a6700", "stderr": "#9a6700",
    "OK": "#1e7e45", "SUCCESS": "#1e7e45", "INFO": "#1f2937", "DEBUG": "#6b7280",
}


def log_colors(name: str = "dark") -> dict:
    """Log-level colours for the current theme (light needs darker hues)."""
    return LOG_COLORS_LIGHT if is_light(name) else LOG_COLORS

def is_light(name: str) -> bool:
    """Whether a theme has a light background (text / icon / log colours that
    stay readable depend on this, not on the theme's name)."""
    return resolve_name(name) == "light"


def counterpart(name: str) -> str:
    """The theme the one-click toggle switches to: Black <-> White."""
    return "dark" if is_light(name) else "light"


# A theme chosen by the application NikShBridge is embedded in. It applies for this
# process only and is never written to settings.json (the user's own choice for
# the desktop app stays as it was).
_active = None


def set_active(name) -> None:
    """Use *name* instead of the saved theme; ``None`` goes back to the saved one."""
    global _active
    _active = resolve_name(name) if name else None


def current_name() -> str:
    """The theme in force: the embedding application's choice, else the saved one."""
    if _active:
        return _active
    from . import settings as _s
    return resolve_name(_s.get("theme"))


def closest_to_palette(palette) -> str:
    """"dark" or "light", whichever suits a Qt palette. Used when the host's own
    styling is kept, so icon and log colours stay readable on it."""
    return "light" if palette.window().color().lightness() > 127 else "dark"


def palette_colors(palette) -> dict:
    """The colour tokens (as THEMES has them) for what NikShBridge paints in a
    host's own look, made from its Qt *palette*: surfaces a step off its window
    colour, its highlight for what is chosen, and only text that reads on them."""
    base = THEMES[closest_to_palette(palette)]
    window = palette.window().color().name()
    text = palette.windowText().color().name()
    highlight = palette.highlight().color().name()
    if contrast(text, window) < 4.5:
        text = base["text"]
    sel = _mix(window, highlight, 0.28)
    while contrast(text, sel) < 4.5 and sel != window:
        sel = _mix(sel, window, 0.4)
    raised, dim = _mix(window, text, 0.07), _mix(text, window, 0.15)
    if contrast(dim, raised) < 4.5 or contrast(dim, sel) < 4.5:
        dim = text
    colours = dict(base, win=window, panel=window, raised=raised, hover=_mix(window, text, 0.14),
                   border=_mix(window, text, 0.22), frame=_mix(window, text, 0.6), sel=sel, mark=sel,
                   text=text, dim=dim)
    for key in ("section", "accent_text"):
        if contrast(base[key], window) < 4.5:
            colours[key] = text
    return colours


def _assets_dir():
    import os
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")


def icon_path(name: str = "dark", ext: str = "png") -> str:
    """The app icon's file (*ext*: "png" or "ico") for theme *name*: the dark
    tile, or in a light theme the light one."""
    import os
    base = "icon-light" if is_light(name) else "icon"
    return os.path.join(_assets_dir(), f"{base}.{ext}")


_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def taskbar_is_light() -> bool:
    """Whether Windows shows a light taskbar ("Choose your mode": Light, or Custom with a light Windows mode). Elsewhere, and Windows 10
    without the setting: dark. (As ADB Central reads it.)"""
    import sys
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE) as key:
            value, _kind = winreg.QueryValueEx(key, "SystemUsesLightTheme")
        return bool(value)
    except (OSError, ValueError):
        return False


def app_icon(name: str = "dark"):
    """QIcon for the app / taskbar in theme *name*: the dark tile, or the light
    one in a light theme (the ICO holds the small sizes, drawn bolder)."""
    import os
    from PySide6.QtGui import QIcon
    ic = QIcon()
    for ext in ("ico", "png"):
        path = icon_path(name, ext)
        if os.path.exists(path):
            ic.addFile(path)
    return ic


# themes whose arrow image was written during this run (stylesheet() is called
# on every theme application; re-drawing and re-saving the PNG each time is waste)
_ARROWS_WRITTEN: set = set()
# rendered emoji icons, keyed by (glyph, colour): menus and ribbons ask for the
# same handful again and again
_ICON_CACHE: dict = {}


def _arrow_image(name: str) -> str:
    """Generate (cached) a filled down-arrow PNG in the theme's text colour and
    return a Qt-stylesheet url() path. CSS border-triangles were rendering as a
    tiny dot; a real image always shows, clearly, in both themes."""
    import os
    from PySide6.QtCore import Qt, QPointF
    from PySide6.QtGui import QPixmap, QPainter, QColor, QPolygonF
    name = resolve_name(name)
    c = THEMES[name]
    try:
        from .. import paths
        cache = paths.state_path("cache")
        path = os.path.join(cache, f"arrow-{name}.png")
        if name in _ARROWS_WRITTEN and os.path.exists(path):
            return path.replace("\\", "/")     # drawn already in this run
        os.makedirs(cache, exist_ok=True)
        pm = QPixmap(16, 16); pm.fill(Qt.transparent)
        p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen); p.setBrush(QColor(c["text"]))
        p.drawPolygon(QPolygonF([QPointF(3, 5.5), QPointF(13, 5.5), QPointF(8, 11.5)]))
        p.end()
        pm.save(path, "PNG")
        _ARROWS_WRITTEN.add(name)
        return path.replace("\\", "/")
    except Exception:
        return ""



# image files written during this run, by file name (see _png)
_PNGS_WRITTEN: set = set()


def _step_image(name: str, up: bool) -> str:
    """The arrow of a number field's step button, up or down, in the theme's text colour (see _png)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPolygonF

    def draw(painter, side):
        unit = side / 16
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(THEMES[name]["text"]))
        painter.drawPolygon(QPolygonF([QPointF(x * unit, (16 - y if up else y) * unit) for x, y in ((2.5, 5), (13.5, 5), (8, 11.5))]))
    return _png(f"step-{'up' if up else 'down'}-{name}.png", draw)


def _mix(a: str, b: str, amount: float) -> str:
    """Colour *a* moved *amount* (0..1) of the way to colour *b*."""
    from PySide6.QtGui import QColor
    ca, cb = QColor(a), QColor(b)
    return QColor(round(ca.red() + (cb.red() - ca.red()) * amount),
                  round(ca.green() + (cb.green() - ca.green()) * amount),
                  round(ca.blue() + (cb.blue() - ca.blue()) * amount)).name()


def _png(file_name: str, draw) -> str:
    """Write ``file_name`` (16 px) and its ``@2x`` twin (32 px) to the cache
    folder, drawn by ``draw(painter, side)``, and return the stylesheet url
    path ("" if they cannot be written — the rule then goes without its
    image). Drawn once per run."""
    import os
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    try:
        from .. import paths
        cache = paths.state_path("cache")
        path = os.path.join(cache, file_name)
        if file_name in _PNGS_WRITTEN and os.path.exists(path):
            return path.replace("\\", "/")
        os.makedirs(cache, exist_ok=True)
        stem, ext = os.path.splitext(path)
        for side, target in ((16, path), (32, f"{stem}@2x{ext}")):
            img = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing)
            draw(p, side)
            p.end()
            if not img.save(target, "PNG"):
                return ""
        _PNGS_WRITTEN.add(file_name)
        return path.replace("\\", "/")
    except Exception:
        return ""


def close_glyph(side: int, color: str):
    """A *side* px QImage of the tabs' close glyph: a thin × in *color*,
    drawn here: the style's own title-bar glyph was an old boxed
    one on Windows."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen
    img = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.0, side * 0.1))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    lo, hi = side * 0.31, side * 0.69
    p.drawLine(QPointF(lo, lo), QPointF(hi, hi))
    p.drawLine(QPointF(hi, lo), QPointF(lo, hi))
    p.end()
    return img


def close_color(name: str = None, hover: bool = False) -> str:
    """The colour of the close glyph on a tab of theme *name*: near the text
    colour, so it is plain to see; white on the red of a hovered button
    (CLOSE_RED)."""
    if hover:
        return "#ffffff"
    c = THEMES[resolve_name(name or current_name())]
    return _mix(c["text"], c["tab"], 0.15)


def _close_image(color: str, tag: str) -> str:
    """The tab close button's image (:func:`close_glyph`) in *color*."""
    def draw(p, side):
        p.drawImage(0, 0, close_glyph(side, color))
    return _png(f"close-{tag}-{color.lstrip('#')}.png", draw)


def _check_image(color: str) -> str:
    """The tick of a checked checkbox (a stylesheet cannot draw one)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPen, QPolygonF

    def draw(p, side):
        pen = QPen(QColor(color))
        pen.setWidthF(side / 7.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        s = side / 16.0
        # one QPolygonF: PySide6 reads loose QPointF arguments as the C++
        # (pointer, count) overload, and Qt aborts the process
        p.drawPolyline(QPolygonF([QPointF(3.5 * s, 8.5 * s), QPointF(6.5 * s, 11.5 * s),
                                  QPointF(12.5 * s, 4.5 * s)]))
    return _png(f"check-{color.lstrip('#')}.png", draw)


def _dot_image(color: str) -> str:
    """The dot of a checked radio button."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor

    def draw(p, side):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(side / 2.0, side / 2.0), side * 0.22, side * 0.22)
    return _png(f"dot-{color.lstrip('#')}.png", draw)


def _css_url(path: str) -> str:
    """``url('path')`` — in double quotes if the path has an apostrophe (a
    home folder like C:/Users/O'Brien); "" if it has both kinds of quote
    (a stylesheet has no way to write that)."""
    if "'" in path and '"' in path:
        return ""
    quote = '"' if "'" in path else "'"
    return f"url({quote}{path}{quote})"


def _image_rule(url: str) -> str:
    """``image: url(...)`` — or nothing if the image could not be made or
    named (an empty url() is invalid, and Qt then paints its own fallback on
    top)."""
    css = _css_url(url) if url else ""
    return f"image: {css};" if css else ""


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio of two colours (1 = the same, 21 = black on white)."""
    from PySide6.QtGui import QColor

    def luminance(color):
        def channel(v):
            v /= 255.0
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        c = QColor(color)
        return (0.2126 * channel(c.red()) + 0.7152 * channel(c.green())
                + 0.0722 * channel(c.blue()))
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def disabled_text(c: dict) -> str:
    """Text and glyphs of a control that cannot be used now: half way from
    the text to the panel, so it reads as off (the secondary text is nearly
    the text colour on the dark and light themes, and showed nothing)."""
    return _mix(c["text"], c["panel"], 0.55)


def _tone_rules(c: dict, name: str) -> str:
    """Push / Pull and the other buttons tinted with a tone (``setProperty
    ("tone", "blue")``): a wash of the tone, readable text, a firmer edge."""
    from .glyphs import tone_color
    light = is_light(name)
    rules = []
    for tone in ("blue", "green"):
        hue = tone_color(tone, name)
        wash = _mix(c["panel"], hue, 0.22 if light else 0.30)
        edge = _mix(c["panel"], hue, 0.55)
        hover = _mix(c["panel"], hue, 0.32 if light else 0.42)
        rules.append(
            f'QPushButton[tone="{tone}"] {{ background: {wash}; color: {c["text"]};'
            f' border: 1px solid {edge}; border-radius: 7px; font-weight: 600; }}\n'
            f'    QPushButton[tone="{tone}"]:hover {{ background: {hover}; border-color: {hue}; }}\n'
            f'    QPushButton[tone="{tone}"]:pressed {{ background: {edge}; }}\n'
            f'    QPushButton[tone="{tone}"]:disabled {{ background: {c["panel"]};'
            f' color: {disabled_text(c)}; border-color: {c["border"]}; }}')
    return "\n    ".join(rules)


def _layout_rules(c: dict, name: str) -> str:
    """The window's parts: the tab row, the page bars and the pages' rows of
    buttons, the Sessions panel, the start page, the New menu, the status
    bar's chips and the split view's panes."""
    from .glyphs import tone_color
    atext = accent_text(name)
    tiles = []
    for tone in ("green", "blue", "teal", "amber", "orange"):
        hue = tone_color(tone, name)
        tiles.append(f'QToolButton#startTileIcon[tone="{tone}"] {{ background: '
                     f'{_mix(c["panel"], hue, 0.22)}; border: 1px solid '
                     f'{_mix(c["panel"], hue, 0.45)}; border-radius: 8px; padding: 0; }}')
    tiles = "\n    ".join(tiles)
    return f"""
    /* ---- over a session whose PC has no SSH server (ssh_setup.py) ---- */
    QFrame#sshSetupBar {{ background: {_mix(c['panel'], tone_color('amber', name), 0.16)};
        border: 1px solid {_mix(c['panel'], tone_color('amber', name), 0.55)};
        border-radius: 6px; }}
    QFrame#sshSetupBar QLabel {{ background: transparent; }}
    /* ---- the tab row (session_tabs.py) ---- */
    QWidget#tabRow {{ background: {c['ribbon']}; border: none;
        border-bottom: 1px solid {c['border']}; }}
    QWidget#tabRowTools {{ background: transparent; }}
    QTabBar#sessionTabs {{ background: transparent; font-weight: 600; }}
    QTabBar#sessionTabs::tab {{ background: transparent; color: {c['dim']}; min-width: 0;
        height: 26px; padding: 0 3px 0 9px; margin: 0 2px 0 0;
        border: 1px solid transparent; border-bottom: none;
        border-top-left-radius: 7px; border-top-right-radius: 7px; }}
    QTabBar#sessionTabs[compact="true"]::tab {{ height: 22px; }}
    QTabBar#sessionTabs::tab:selected {{ background: {c['mark']}; color: {c['text']};
        border-color: {c['mark']}; }}
    QTabBar#sessionTabs::tab:hover:!selected {{ color: {c['text']}; background: {c['raised']}; }}
    QToolButton#rowIcon {{ background: transparent; border: 1px solid transparent;
        border-radius: 6px; padding: 0; }}
    QToolButton#rowIcon:hover {{ background: {c['raised']}; border-color: {c['border']}; }}
    QToolButton#rowIcon:checked {{ background: {c['sel']}; border-color: {atext}; }}
    QWidget#newPlace {{ background: transparent; }}
    QToolButton#newButton {{ background: {c['accent']}; border: 1px solid {c['accent']};
        border-radius: 6px; padding: 0 3px; font-size: 10pt; font-weight: 600;
        color: {c['on_accent']}; }}
    QToolButton#newButton:hover, QToolButton#newButton:open {{
        background: {c['accent_hover']}; border-color: {atext}; }}
    QToolButton#newButton:focus {{ border-color: {c['text']}; }}
    QToolButton#newButton:disabled {{ background: {c['raised']}; color: {disabled_text(c)};
        border-color: {c['border']}; }}
    QToolButton#newButton::menu-indicator {{ image: none; width: 0; }}
    QLineEdit#quickConnect {{ padding: 1px 6px; border-radius: 6px; }}

    /* ---- a session's page bar and its pages' rows (page_bar.py) ---- */
    QFrame#pageBar {{ background: {c['panel']}; border: none;
        border-right: 1px solid {c['border']}; }}
    QScrollArea#pageBarScroll, QScrollArea#pageBarScroll QWidget#qt_scrollarea_viewport,
    QWidget#pageBarList {{ background: transparent; border: none; }}
    QLabel#pageBarCaption, QLabel#startCaption {{ background: transparent;
        color: {c['section']}; font-size: 10pt; font-weight: 600; }}
    /* (their shapes are painted: page_bar.PageButton, ActionButton) */
    QToolButton#pageButton, QToolButton#pageAction {{ font-size: 10.5pt; padding: 0; }}
    QTabWidget#sessionPages::pane {{ border: none; background: {c['panel']}; }}
    QWidget#pageRow {{ background: {c['panel']}; border: none;
        border-bottom: 1px solid {c['border']}; }}
    QLabel#rowLabel, QLabel#pageStatus {{ color: {c['dim']}; font-size: 9.5pt; }}
    QFrame#rowSep {{ background: {c['border']}; border: none; }}
    QPushButton#rowButton, QPushButton#latestButton {{ background: transparent;
        color: {c['text']}; border: 1px solid transparent; border-radius: 6px;
        padding: 0 10px; font-weight: 600; }}
    QPushButton#rowButton:hover, QPushButton#latestButton:hover {{ background: {c['raised']};
        border-color: {c['border']}; }}
    QPushButton#rowButton:pressed, QPushButton#latestButton:pressed {{ background: {c['sel']}; }}
    /* "↓ Latest": greyed while the terminal follows the newest line (latest.py) */
    QPushButton#latestButton:disabled {{ color: {disabled_text(c)}; }}
    QPushButton#rowButton:checked {{ background: {c['sel']}; border-color: {atext}; }}
    QPushButton#rowButton[role="danger"] {{ background: {c['danger']}; color: #ffffff;
        border-color: {c['danger']}; }}
    QPushButton#rowButton[role="danger"]:hover {{ background: {_mix(c['danger'], '#ffffff', 0.12)};
        border-color: {c['danger_text']}; }}
    QPushButton#quickCmd {{ background: {c['button']}; color: {c['text']};
        border: 1px solid {c['button']}; border-radius: 6px; padding: 0 9px; font-weight: 500; }}
    QPushButton#quickCmd:hover {{ border-color: {atext}; background: {c['hover']}; }}
    QPushButton#quickCmd:pressed {{ background: {c['accent']}; color: {c['on_accent']}; }}
    QComboBox#shellChoice {{ padding: 2px 8px; }}

    /* ---- the Sessions panel (sessions_panel.py) ---- */
    QFrame#sessionsPanel {{ background: {c['raised']}; border: none;
        border-right: 1px solid {c['border']}; }}
    QToolButton#sessionsHandle {{ background: {c['button']}; padding: 0; border-radius: 0;
        border: none; border-left: 1px solid {c['border']}; border-right: 1px solid {c['border']}; }}
    QToolButton#sessionsHandle:hover, QToolButton#sessionsHandle:focus {{
        background: {c['sel']}; border-color: {atext}; }}
    QToolButton#sessionsHandle:focus {{ border-width: 0 2px; border-style: solid; }}
    QWidget#sessionsHead {{ background: {c['ribbon']}; border: none;
        border-bottom: 1px solid {c['border']}; }}
    QLabel#sessionsTitle {{ color: {c['text']}; font-weight: 600; }}
    QToolButton#sessionsMark {{ background: transparent; border: none; padding: 0; }}
    QListWidget#sessionTree {{ background: {c['raised']}; border: none; border-radius: 0;
        padding: 2px 0; }}

    /* ---- the start page (start_page.py) ---- */
    QWidget#startPage, QWidget#startBack, QScrollArea#startScroll,
    QScrollArea#startScroll QWidget#qt_scrollarea_viewport {{ background: {c['win']}; }}
    QFrame#startCard {{ background: {c['panel']}; border: 1px solid {c['border']};
        border-radius: 12px; }}
    QWidget#startPart {{ background: transparent; }}
    QLabel#startName {{ color: {atext}; font-size: 17pt; font-weight: 600; }}
    QWidget#sessionsBelow {{ background: transparent; }}
    QFrame#sessionsEmpty, QFrame#sessionsEmpty QLabel {{ background: transparent; border: none; }}
    QFrame#sessionsEmpty QPushButton {{ padding-left: 3px; padding-right: 3px; }}
    QLabel#sessionsEmptyTitle {{ color: {c['text']}; font-weight: 600; }}
    QLabel#sessionsEmptyText {{ color: {c['dim']}; font-size: 9.5pt; }}
    QLabel#startKey {{ background: transparent; color: {c['text']}; font-size: 9.5pt;
        font-weight: 600; }}
    QLabel#startKeyText {{ background: transparent; color: {c['text']}; }}
    QPushButton#startTile {{ background: {c['raised']}; border: 1px solid {c['border']};
        border-radius: 8px; padding: 0; text-align: left; }}
    QPushButton#startTile:hover {{ border-color: {atext}; background: {c['hover']}; }}
    QPushButton#startTile:pressed {{ background: {c['sel']}; }}
    QPushButton#startTile:disabled {{ background: {c['panel']}; border-color: {c['border']}; }}
    QLabel#startTileTitle {{ color: {c['text']}; font-weight: 600; font-size: 12pt; }}
    QLabel#startTileText {{ color: {c['dim']}; font-size: 9.5pt; }}
    {tiles}
    QToolButton#sessionsEmptyIcon, QToolButton#tileIcon, QToolButton#menuRowIcon {{
        background: transparent; border: none; padding: 0; }}

    /* ---- New ▾ (main_window._MenuRow) ---- */
    QMenu#newMenu {{ padding: 5px; }}
    QWidget#menuRow {{ background: transparent; border-radius: 6px; }}
    QWidget#menuRow:hover, QWidget#menuRow:focus {{ background: {c['pick']}; }}
    QLabel#menuRowTitle {{ color: {c['text']}; }}
    QLabel#menuRowText, QLabel#menuRowKey {{ color: {c['dim']}; font-size: 9.5pt; }}

    /* ---- the status bar's chips, the log, the split view's panes ---- */
    QStatusBar::item {{ border: none; }}
    QToolButton#statusChip {{ background: {c['raised']}; border: 1px solid {c['border']};
        border-radius: 9px; padding: 0 8px 0 5px; margin: 0 2px; color: {c['text']};
        font-size: 9.5pt; }}
    QToolButton#statusChip:hover {{ border-color: {atext}; }}
    QMenuBar[compact="true"]::item {{ padding: 4px 10px; }}
    QGroupBox#logPanel {{ margin-top: 0; padding: 0; border: none; border-radius: 0;
        background: {c['panel']}; }}
    QWidget#tileCell {{ background: {c['panel']}; border: 1px solid {c['border']};
        border-radius: 6px; }}
    QWidget#tileHead {{ background: {c['ribbon']}; border: none;
        border-bottom: 1px solid {c['border']}; }}
    QLabel#tileTitle {{ color: {c['text']}; font-weight: 600; }}
    QLabel#cellAddress {{ color: {c['dim']}; font-size: 9.5pt; }}
    QWidget#cellPages {{ background: {c['panel']}; border: none;
        border-bottom: 1px solid {c['border']}; }}
    QToolButton#cellPage {{ background: transparent; border: 1px solid transparent;
        border-radius: 5px; padding: 0; }}
    QToolButton#cellPage:hover, QToolButton#cellPage:focus {{ border-color: {atext}; }}
    QToolButton#cellPage:checked {{ background: {c['mark']}; }}
    """


def stylesheet(name: str = "dark") -> str:
    name = resolve_name(name)
    c = THEMES[name]
    atext = accent_text(name)        # accent that's readable as text on this bg
    arrow = _arrow_image(name)
    close = _image_rule(_close_image(close_color(name), "normal"))
    close_hover = _image_rule(_close_image(close_color(name, hover=True), "hover"))
    check = _image_rule(_check_image(c['on_accent']))
    dot = _image_rule(_dot_image(c['on_accent']))
    # ticked but disabled: a muted accent, the mark in the text colour
    muted = _mix(c['accent'], c['panel'], 0.5)
    check_off = _image_rule(_check_image(c['text']))
    dot_off = _image_rule(_dot_image(c['text']))
    # an unticked box: an edge that stands out from the field it sits on
    box_edge = c["frame"]
    off = disabled_text(c)
    tones = _tone_rules(c, name)
    return sized(f"""
    QWidget {{ background: {c['win']}; color: {c['text']}; font-size: 10.5pt; }}
    QMainWindow::separator {{ background: {c['border']}; width: 1px; height: 1px; }}
    QToolBar {{
        background: {c['ribbon']}; border: none;
        border-bottom: 1px solid {c['border']}; spacing: 3px; padding: 5px;
    }}
    QToolButton {{
        background: transparent; border: 1px solid transparent; border-radius: 8px;
        padding: 5px 12px; color: {c['text']};
    }}
    QToolButton:hover {{ background: {c['raised']}; border: 1px solid {c['border']}; }}
    QToolButton:pressed {{ background: {c['accent']}; color: {c['on_accent']}; }}
    QToolButton[role="ok"] {{ background: {c['accent']}; color: {c['on_accent']}; border-radius: 8px;
        padding: 6px 12px; font-weight: 600; }}
    QToolButton[role="ok"]:hover {{ background: {c['accent_hover']}; border: 1px solid {c['accent_hover']}; }}
    QToolButton[role="ghost"] {{ background: {c['raised']}; color: {c['text']};
        border: 1px solid {c['border']}; border-radius: 8px; padding: 6px 12px; font-weight: 600; }}
    QToolButton[role="ghost"]:hover {{ border: 1px solid {atext}; }}
    QToolButton[role="danger"] {{ background: {c['danger']}; color: #ffffff; border-radius: 6px;
        padding: 6px 12px; font-weight: 600; }}
    QToolButton[role="ok"]:disabled, QToolButton[role="ghost"]:disabled {{
        background: {c['raised']}; color: {off}; border-color: {c['border']}; }}
    QToolBar QToolButton {{ padding: 4px 8px; }}
    QToolButton::menu-indicator {{ subcontrol-position: right center;
        subcontrol-origin: padding; right: 5px; }}
    QToolButton#iconButton::menu-indicator {{ image: none; width: 0px; }}
    QDockWidget {{ color: {c['dim']}; }}
    QDockWidget::title {{
        background: {c['ribbon']}; padding: 6px 10px;
        border-bottom: 1px solid {c['border']}; font-weight: 600;
    }}
    QWidget#dockTitle {{ background: {c['ribbon']}; border-bottom: 1px solid {c['border']}; }}
    QWidget#dockTitle QToolButton#innerTabClose {{ background: {c['button']};
        border: 1px solid {c['frame']}; }}
    QWidget#dockTitle QToolButton#innerTabClose:hover {{ background: {CLOSE_RED};
        border-color: {CLOSE_RED}; }}
    QLabel#dockTitleText {{ color: {c['text']}; font-weight: 600; }}
    QListWidget, QTreeWidget {{
        background: {c['raised']}; border: 1px solid {c['border']}; border-radius: 8px;
        outline: 0;
    }}
    QListWidget::item {{ padding: 5px 8px; border-radius: 6px; }}
    QListWidget::item:selected {{ background: {c['pick']}; color: {c['pick_text']}; }}
    QTableWidget, QTableView {{
        background: {c['raised']}; alternate-background-color: {c['panel']};
        color: {c['text']}; gridline-color: {c['border']};
        border: 1px solid {c['border']}; border-radius: 8px; outline: 0;
    }}
    QTableWidget::item, QTableView::item {{ padding: 4px 6px; }}
    QTableWidget::item:selected, QTableView::item:selected {{
        background: {c['pick']}; color: {c['pick_text']}; }}
    QHeaderView::section {{
        background: {c['ribbon']}; color: {c['section']}; padding: 6px 8px; border: none;
        border-right: 1px solid {c['border']}; border-bottom: 1px solid {c['border']};
        font-weight: 600;
    }}
    QTableCornerButton::section {{ background: {c['ribbon']}; border: none; }}
    QLineEdit, QSpinBox, QComboBox {{
        background: {c['input']}; border: 1px solid {c['border']}; border-radius: 6px;
        padding: 6px 9px; color: {c['text']}; selection-background-color: {c['pick']};
        selection-color: {c['pick_text']};
        placeholder-text-color: {c['placeholder']};
    }}
    QLineEdit:hover, QSpinBox:hover, QComboBox:hover {{ border-color: {c['frame']};
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {atext}; }}
    QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
        background: {c['panel']}; color: {off}; border-color: {c['border']};
    }}
    QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right;
        width: 24px; border-left: 1px solid {c['border']};
        border-top-right-radius: 6px; border-bottom-right-radius: 6px; }}
    QComboBox::drop-down:hover {{ background: {c['raised']}; }}
    QSpinBox {{ padding-right: 28px; }}
    QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 23px;
        border: none; border-left: 1px solid {c['border']}; background: transparent; }}
    QSpinBox::up-button {{ subcontrol-position: top right; margin: 1px 1px 0 0; border-top-right-radius: 6px; }}
    QSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 1px 1px 0; border-bottom-right-radius: 6px; }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {c['raised']}; }}
    QSpinBox::up-arrow {{ {_image_rule(_step_image(name, True))} width: 10px; height: 10px; }}
    QSpinBox::down-arrow {{ {_image_rule(_step_image(name, False))} width: 10px; height: 10px; }}
    QComboBox::down-arrow {{ {_image_rule(arrow)} width: 13px; height: 13px; }}
    QComboBox QAbstractItemView, QListView {{
        background: {c['raised']}; color: {c['text']}; border: 1px solid {c['border']};
        selection-background-color: {c['pick']}; selection-color: {c['pick_text']}; outline: 0;
    }}
    QComboBox QAbstractItemView::item {{ min-height: 22px; padding: 2px 6px; color: {c['text']}; }}
    QComboBox QAbstractItemView::item:disabled {{ color: {off}; }}
    QLabel {{ background: transparent; color: {c['text']}; }}
    QPushButton {{
        background: {c['button']}; color: {c['text']}; border: none; border-radius: 6px;
        padding: 7px 16px; font-weight: 600;
    }}
    QPushButton:hover {{ background: {c['hover']}; }}
    QPushButton:default, QPushButton[role="ok"] {{ background: {c['accent']};
        color: {c['on_accent']}; font-weight: 700; }}
    QPushButton:default:hover, QPushButton[role="ok"]:hover {{
        background: {c['accent_hover']}; }}
    QPushButton:disabled {{ background: {c['raised']}; color: {off}; }}
    QPushButton[role="danger"] {{ background: {c['danger']}; color: #ffffff; }}
    QPushButton[role="ghost"] {{
        background: {c['button']}; color: {c['text']}; border: 1px solid {c['button']};
        font-weight: 600;
    }}
    QPushButton[role="ghost"]:hover {{ border-color: {atext}; background: {c['hover']}; }}
    /* a log's "↓ Latest", greyed while the log follows its newest line (latest.py) */
    QPushButton#latestGhost:disabled {{ background: {c['raised']}; color: {off};
        border-color: {c['raised']}; }}
    QPushButton[role="ghost"]:pressed {{ background: {c['accent']}; color: {c['on_accent']}; }}
    QGroupBox {{
        background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px;
        margin-top: 13px; padding: 10px; font-weight: 600;
    }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px;
        color: {c['section']}; font-size: 10pt; letter-spacing: 0.5px; }}
    QTabWidget::pane {{ border: 1px solid {c['border']}; background: {c['panel']}; border-radius: 6px; }}
    QTabBar {{ font-weight: 600; }}
    QTabBar::tab {{
        background: {c['tab']}; color: {c['dim']}; padding: 3px 12px; min-width: 90px;
        border: 1px solid {c['border']}; border-bottom: none;
        border-top-left-radius: 7px; border-top-right-radius: 7px; margin-right: 2px;
    }}
    QTabBar::tab:selected {{ background: {c['panel']}; color: {atext}; }}
    QTabBar::tab:hover {{ color: {c['text']}; }}
    QTabBar::close-button {{ {close} subcontrol-position: right; border-radius: 4px;
        margin: 1px; padding: 1px; }}
    QTabBar::close-button:hover {{ {close_hover} background: {CLOSE_RED}; }}
    QTabBar::close-button:pressed {{ {close_hover} background: {_mix(CLOSE_RED, '#000000', 0.2)}; }}
    QToolButton#innerTabClose {{ background: transparent; border: none; border-radius: 4px;
        padding: 1px; margin: 0; }}
    QToolButton#innerTabClose:hover {{ background: {CLOSE_RED}; border: none; }}
    QToolButton#innerTabClose:pressed {{ background: {_mix(CLOSE_RED, '#000000', 0.2)}; }}
    QTabBar::scroller {{ width: 28px; }}
    QSplitter::handle {{ background: {c['border']}; }}
    QSplitter::handle:hover {{ background: {c['accent']}; }}
    QSplitter::handle:horizontal {{ width: 6px; }}
    QSplitter::handle:vertical {{ height: 6px; }}
    QCheckBox, QRadioButton {{ background: transparent; color: {c['text']}; spacing: 7px; }}
    QRadioButton {{ padding-right: 14px; }}
    QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px;
        border: 2px solid {box_edge}; background: {c['input']}; }}
    QCheckBox::indicator {{ border-radius: 4px; }}
    QRadioButton::indicator {{ border-radius: 10px; }}
    QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {atext}; }}
    QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; {check} }}
    QCheckBox::indicator:checked:hover {{ background: {c['accent_hover']}; border-color: {c['accent_hover']}; }}
    QRadioButton::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; {dot} }}
    QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
        border-color: {c['border']}; background: {c['panel']}; }}
    QCheckBox::indicator:checked:disabled {{ background: {muted}; border-color: {muted};
        {check_off} }}
    QRadioButton::indicator:checked:disabled {{ background: {muted}; border-color: {muted};
        {dot_off} }}
    QCheckBox:disabled, QRadioButton:disabled {{ color: {off}; }}
    QStatusBar {{ background: {c['ribbon']}; color: {c['dim']}; border-top: 1px solid {c['border']}; }}
    QProgressBar {{ border: 1px solid {c['border']}; border-radius: 6px; background: {c['input']};
        text-align: center; color: {c['text']}; height: 14px; }}
    QProgressBar::chunk {{ background: {c['accent']}; border-radius: 5px; }}
    QScrollBar:vertical {{ background: {c['panel']}; width: 11px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 5px; min-height: 24px; }}
    QScrollBar::handle:vertical:hover {{ background: {c['accent']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QScrollBar:horizontal {{ background: {c['panel']}; height: 11px; margin: 0; }}
    QScrollBar::handle:horizontal {{ background: {c['border']}; border-radius: 5px; min-width: 24px; }}
    QMenuBar {{ background: {c['ribbon']}; color: {c['text']};
        border-bottom: 1px solid {c['border']}; }}
    QMenuBar::item {{ background: transparent; padding: 5px 11px; }}
    QMenuBar::item:selected {{ background: {c['raised']}; color: {atext}; border-radius: 5px; }}
    QMenuBar::item:pressed {{ background: {c['accent']}; color: {c['on_accent']}; border-radius: 5px; }}
    QMenu {{ background: {c['raised']}; border: 1px solid {c['border']}; }}
    QMenu::item {{ padding: 5px 22px 5px 14px; }}
    QMenu::item:selected {{ background: {c['pick']}; color: {c['pick_text']}; }}
    QMenu::icon {{ left: 7px; }}
    QMenu::indicator {{ width: 16px; height: 16px; left: 6px; border: 2px solid {box_edge};
        border-radius: 4px; background: {c['input']}; }}
    QMenu::indicator:exclusive {{ border-radius: 10px; }}
    QMenu::indicator:checked {{ background: {c['accent']}; border-color: {atext}; {check} }}
    QMenu::indicator:exclusive:checked {{ {dot} }}
    QToolTip {{ background: {c['raised']}; color: {c['text']}; border: 1px solid {atext};
        padding: 4px 7px; }}
    QDialog {{ background: {c['win']}; }}

    /* ---- the Files tab (file_browser.py / sftp_browser.py) ---- */
    QWidget#pageToolbar {{ background: {c['ribbon']}; border-bottom: 1px solid {c['border']}; }}
    QLabel#mutedHint {{ color: {c['dim']}; font-size: 9.5pt; }}

    /* ---- New session (session_dialog.py) ---- */
    QWidget#dialogHead {{ background: {c['ribbon']}; border: none;
        border-bottom: 1px solid {c['border']}; }}
    QLabel#dialogTitle {{ color: {c['text']}; font-size: 14pt; font-weight: 600; }}
    QWidget#kindColumn {{ background: {c['panel']}; border: none; border-right: 1px solid {c['border']}; }}
    QRadioButton#kindRow {{ background: transparent; color: {c['text']}; border: none;
        border-left: 3px solid transparent; border-radius: 6px; padding: 10px 26px 10px 8px;
        spacing: 10px; font-size: 11pt; }}
    QRadioButton#kindRow::indicator {{ width: 0px; height: 0px; image: none; border: none; background: transparent; }}
    QRadioButton#kindRow:hover {{ background: {c['raised']}; }}
    QRadioButton#kindRow:checked {{ background: {c['mark']}; border-left-color: {atext}; font-weight: 600; }}
    QRadioButton#kindRow:focus {{ border-left-color: {atext}; }}
    QPushButton#startPin {{ background: {c['raised']}; color: {c['text']}; border: 1px solid {c['border']};
        border-radius: 8px; padding: 6px 10px; text-align: left; }}
    QPushButton#startPin:hover, QPushButton#startPin:focus {{ border-color: {atext}; }}
    QLabel#startAsk {{ color: {c['dim']}; font-size: 11pt; }}
    QComboBox#iconChoice {{ font-size: 16pt; padding: 1px 9px; }}
    QComboBox#iconChoice QAbstractItemView {{ font-size: 16pt; }}
    QPushButton#quickLink {{ background: transparent; color: {c['text']};
        border: 1px solid transparent; border-radius: 6px; padding: 3px 8px; font-weight: 500; }}
    QPushButton#quickLink:hover {{ background: {c['raised']}; border-color: {c['border']}; }}
    QPushButton#quickLink:pressed {{ background: {c['sel']}; }}
    QPushButton#quickLink:disabled {{ background: transparent; color: {off}; }}
    QPushButton#paneOp {{ padding: 4px 6px; }}
    QPushButton#paneOp[role="ghost"] {{ background: transparent; color: {c['text']};
        border: 1px solid transparent; font-weight: 500; }}
    QPushButton#paneOp[role="ghost"]:hover {{ background: {c['raised']};
        border-color: transparent; }}
    QPushButton#paneOp[role="ghost"]:pressed {{ background: {c['sel']}; color: {c['text']}; }}
    QPushButton#paneOp[role="ghost"]:disabled {{ background: transparent; color: {off};
        border-color: transparent; }}
    QSplitter#filePanes::handle, QWidget#pinnedTab QSplitter#splitPanes::handle,
    QWidget#pinnedTab QSplitter#splitRow::handle {{ background: transparent; }}
    QSplitter#filePanes::handle:hover, QWidget#pinnedTab QSplitter#splitPanes::handle:hover,
    QWidget#pinnedTab QSplitter#splitRow::handle:hover {{ background: {c['border']}; }}
    QToolButton#paneTitle {{ background: transparent; border: none; color: {c['text']};
        padding: 2px 4px 2px 0; font-weight: 600; }}

    QToolButton#iconButton {{ background: transparent; border: 1px solid transparent;
        border-radius: 6px; padding: 3px; }}
    QToolButton#iconButton:hover {{ background: {c['raised']}; border-color: {c['border']}; }}
    {_layout_rules(c, name)}
    QTreeWidget#fileList {{ background: {c['panel']}; alternate-background-color: {c['raised']};
        color: {c['text']}; border: 1px solid {c['border']}; border-radius: 6px;
        selection-background-color: {c['pick']}; selection-color: {c['pick_text']}; }}
    QTreeWidget#fileList::item {{ padding: 0px 2px; border: none; }}
    QTreeWidget#fileList::item:hover {{ background: {c['hover']}; }}
    QTreeWidget#fileList::item:selected {{ background: {c['pick']}; color: {c['pick_text']}; }}
    QTreeWidget#fileList QHeaderView::section {{ background: {c['panel']}; color: {c['dim']};
        padding: 6px 8px; border: none; border-bottom: 1px solid {c['border']};
        font-weight: 600; font-size: 9.5pt; }}
    QTreeWidget#fileList QHeaderView::section:hover {{ color: {c['text']}; }}
    {tones}
    """)


def attach_eye(line_edit):
    """Add a show/hide-password eye toggle inside a QLineEdit."""
    from PySide6.QtWidgets import QLineEdit
    act = line_edit.addAction(emoji_icon("👁"), QLineEdit.TrailingPosition)
    act.setToolTip("Show / hide password")

    def _toggle():
        normal = line_edit.echoMode() == QLineEdit.Normal
        line_edit.setEchoMode(QLineEdit.Password if normal else QLineEdit.Normal)
    act.triggered.connect(_toggle)
    return act


def _icon_pen_color(color):
    """Default tint for monochrome glyphs: an accent that's readable on the CURRENT
    theme's background (cyan-on-light was nearly invisible)."""
    if color:
        return color
    try:
        return accent_text(current_name())
    except Exception:
        return ACCENT


def emoji_icon(ch: str, color: str = None):
    """Render an emoji/symbol to a QIcon. Colour emojis paint themselves; plain
    symbol glyphs (⚙ ⬆ ⏻ …) draw in the pen colour, which now follows the theme so
    they stay visible in light mode too."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap, QPainter, QFont, QIcon, QColor
    pen = _icon_pen_color(color)
    cached = _ICON_CACHE.get((ch, pen))
    if cached is not None:
        return cached
    pm = QPixmap(28, 28)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setPen(QColor(pen))
    p.setFont(QFont("Segoe UI Emoji", 14))
    p.drawText(pm.rect(), Qt.AlignCenter, ch)
    p.end()
    icon = _ICON_CACHE[(ch, pen)] = QIcon(pm)
    return icon


def split_icon(color: str = None):
    """A clear 'split view' icon: two side-by-side panes (the 🔲 emoji looked like
    a blank patch)."""
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QPixmap, QPainter, QIcon, QColor, QPen
    pm = QPixmap(28, 28); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(_icon_pen_color(color))); pen.setWidth(2); p.setPen(pen)
    p.drawRoundedRect(QRectF(4.5, 6.5, 7.5, 15), 2, 2)
    p.drawRoundedRect(QRectF(16, 6.5, 7.5, 15), 2, 2)
    p.end()
    return QIcon(pm)


def server_icon(color: str = None):
    """A clear 'SSH server' icon — a small rack with status LEDs (the globe emoji
    looked wrong)."""
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QPixmap, QPainter, QIcon, QColor, QPen
    pm = QPixmap(28, 28); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    col = QColor(_icon_pen_color(color))
    pen = QPen(col); pen.setWidth(2); p.setPen(pen)
    p.drawRoundedRect(QRectF(6, 5, 16, 7.5), 2, 2)        # upper rack unit
    p.drawRoundedRect(QRectF(6, 15.5, 16, 7.5), 2, 2)     # lower rack unit
    p.setPen(Qt.NoPen); p.setBrush(col)
    p.drawEllipse(QRectF(9, 7.7, 2.2, 2.2))               # LEDs
    p.drawEllipse(QRectF(9, 18.2, 2.2, 2.2))
    p.end()
    return QIcon(pm)

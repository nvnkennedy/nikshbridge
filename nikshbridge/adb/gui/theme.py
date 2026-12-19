"""NikShBridge colour palettes and the application-wide Qt stylesheet.

Two themes, sharing one set of tokens and one stylesheet: **Black** (``dark``),
white text and vivid colours on a black page, and **White** (``light``), near-black
text on a white page with the same vivid colours, deepened to read on white. Cards,
bars and fields sit one step off the page so the layers still read. The ribbon toggle switches between them
(see :func:`toggle_target`). The sixteen other themes of 1.1 are gone (the user
asked for these two, brighter); a settings file that still names one, or another
retired theme, opens the theme of its kind (see :func:`resolve_name`).
The stylesheet is deliberately "soft": surfaces are separated by fill and
rounded corners rather than outlines, buttons are filled, and only text fields
keep a hairline edge.

Body text is white on Black and near-black on White (about 19-21:1), second
lines nearly as bright, and the accent, the headings and the icons' hues are
saturated: nothing reads dull or washed out (the user's choice for 1.2.0).

Terminal-like surfaces (shell, logcat, the log dock) use the terminal colours
below in both themes, so their ANSI and log-level colours are tuned for one
dark background. Every colour the GUI paints should come from this module.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from functools import partial

# Text tokens (text, dim, accent_text, section_text, sel_text) keep at least
# 4.5:1 contrast on win/panel/raised/input/ribbon, ``text`` also on ``button``,
# and ``frame`` (hovered field edge, checkbox outline) at least 3:1 on
# win/input; tests/test_gui.py enforces all of it. ``border`` is the quiet
# hairline used for field edges, menus and header rules.
# Layers, darkest to lightest (dark) / most to least recessed (light):
# chrome (top bar, sidebar, status bar) → win (page canvas) → panel (cards, tables)
# → raised (hover, elevated) ; ``border`` is the hairline that makes those layers read.
# ``accent`` is a FILL (primary buttons, checked boxes, text selection) under
# ``on_accent`` text and icons; focus rings, hovered outlines and the tab
# underline use ``accent_text``, so a theme may choose a deep, low-glare fill.
_DARK = dict(  # Black: a black page, white text, vivid colours
    chrome="#0a0a0c", win="#000000", panel="#121215", raised="#1c1c21",
    button="#27272d", button_hover="#323239", input="#0b0b0e", ribbon="#0a0a0c",
    border="#35353d", frame="#a3a3b0", line="#a9a9b5",
    text="#ffffff", dim="#e4e4ea", placeholder="#a6a6b2", sel="#2563eb", sel_text="#ffffff",
    accent="#1a64ec", accent_hover="#1f6af5", accent_text="#7cb8ff", on_accent="#ffffff",
    section_text="#8fd3ff", danger="#d42a3e", danger_text="#ff8c99", on_danger="#ffffff",
    warn_text="#ffd23f", ok_text="#4ef08f",
)
_LIGHT = dict(  # White: a white page, near-black text, vivid colours
    chrome="#f1f3f6", win="#ffffff", panel="#f6f7f9", raised="#ffffff",
    button="#eaedf2", button_hover="#dde2e9", input="#fafbfc", ribbon="#f1f3f6",
    border="#d2d7df", frame="#5b6478", line="#606a7e",
    text="#0d1117", dim="#2d3440", placeholder="#646d7c", sel="#d3e4ff", sel_text="#06142d",
    accent="#0a5fe0", accent_hover="#084fc0", accent_text="#0a55cc", on_accent="#ffffff",
    section_text="#0a4fbf", danger="#d0122f", danger_text="#b8102a", on_danger="#ffffff",
    warn_text="#7d5200", ok_text="#0b7038",
)

# (key, label, description, palette, pair) in the order shown in Settings.
# Each description must fit on its Settings -> Themes card (about 36
# characters; longer ones were cut off with "..." at the default dialog size).
_THEME_TABLE = (
    ("dark", "Black", "Black, white text, vivid colours.", _DARK, "light"),
    ("light", "White", "White, dark text, vivid colours.", _LIGHT, "dark"),
)
THEMES = {key: pal for key, _label, _desc, pal, _pair in _THEME_TABLE}
THEME_LABELS = {key: label for key, label, _desc, _pal, _pair in _THEME_TABLE}
THEME_DESCRIPTIONS = {key: desc for key, _label, desc, _pal, _pair in _THEME_TABLE}
_COUNTERPARTS = {key: pair for key, _label, _desc, _pal, pair in _THEME_TABLE}
# Removed themes, mapped to the default of their kind: a settings file may
# still name one as ``theme`` or as the remembered dark/light choice.
_RETIRED = {
    "forest-dark": "dark", "forest-light": "light",
    "plum-dark": "dark", "plum-light": "light",
    "teal-dark": "dark", "teal-light": "light",
    # 1.2.0 keeps two themes, Black and White (the user's choice: brighter,
    # vivid, no theme list); the other sixteen open as the one of their kind
    **{f"{family}-dark": "dark" for family in (
        "ocean", "dusk", "evergreen", "mono", "slate", "night", "mocha", "contrast")},
    **{f"{family}-light": "light" for family in (
        "ocean", "dusk", "evergreen", "mono", "slate", "night", "mocha", "contrast")},
}

# ---- terminal-like surfaces (identical in both themes) --------------------
TERM_BG = "#0e0e10"
TERM_FG = "#eef0f4"
TERM_PROMPT = "#7cb8ff"
TERM_SELECTION = "#2b4f86"
TERM_SELECTION_TEXT = "#ffffff"
TERM_BORDER = "#2e3034"

# ANSI SGR colours, bright and saturated on TERM_BG.
ANSI_FG = {
    30: "#6b7280", 31: "#ff6b7a", 32: "#7ee787", 33: "#ffd866",
    34: "#6cb6ff", 35: "#d68bff", 36: "#5ce1e6", 37: "#d0d4da",
    90: "#8b93a1", 91: "#ff8a95", 92: "#9cf0a3", 93: "#ffe38a",
    94: "#8cc8ff", 95: "#e2a8ff", 96: "#7eeaee", 97: "#f2f4f7",
}
ANSI_BG = {
    40: "#2b2d30", 41: "#9e3b43", 42: "#4f7a3a", 43: "#8a6a2f",
    44: "#2f5f8f", 45: "#7a4a8f", 46: "#2f7a82", 47: "#9aa0a8",
    100: "#4a4d52", 101: "#b8505a", 102: "#62934a", 103: "#a8843d",
    104: "#3f76ad", 105: "#935cab", 106: "#3d939c", 107: "#c8cbd0",
}

# The prompt, in one quiet colour whoever draws it: a device shell's own
# (gui/shell_colors.py), NikShBridge's over a pipe, PowerShell's and CMD's.  The
# parts of "130|user@host:/path $" as (colour, bold); red only where it means
# something: a failed command's exit status and root's "#".
TERM_PROMPT_COLORS = {
    # as Linux draws it: the device in bold green, the folder in blue (ls's
    # folders are yellow, so the two never run together), the $ in the
    # text's colour.  All in one blue, a listing under it was all blue; all
    # in grey, the device and the folder were hard to make out.
    "status": (ANSI_FG[91], True),
    "user": (ANSI_FG[32], True),
    "host": (ANSI_FG[32], True),
    "colon": (ANSI_FG[90], False),
    "path": (TERM_PROMPT, False),
    "mark": (TERM_FG, False),
    "root": (ANSI_FG[91], True),
}

# Messages NikShBridge itself echoes into a terminal.
ECHO_ERROR = "#ff6b7a"
ECHO_WARN = "#ffcc4d"
# The lines of a reconnect (the same in every terminal): lost, and back again.
ECHO_LOST, ECHO_BACK = "#8b95a1", "#4ef08f"
KEY_FG, KEY_BG = "#ffffff", "#1f6feb"  # a key to press, named in a terminal

# The words of plain output that say what happened (gui/shell_colors.py), as
# (colour, bold): something failed or was refused, needs attention, or worked.
# All other output keeps TERM_FG, so what matters stands out.
TERM_MEANING_COLORS = {
    "error": (ANSI_FG[91], True),
    "warning": (ECHO_WARN, False),
    "success": (ANSI_FG[92], False),
}

# Log dock: level -> (badge colour, message colour).
LOG_LEVEL_STYLE = {
    "DEBUG": ("#8b9099", "#9ba0a8"),
    "INFO": ("#8fb3d9", "#c3cfdd"),
    "OK": ("#8fbf73", "#b7d3a6"),
    "WARNING": ("#e9b44c", "#eed293"),
    "ERROR": ("#e06c75", "#e8a3a8"),
}
LOG_TIMESTAMP = "#7c8189"
LOG_TEXT = "#c3c7cd"

# Logcat priority letters, plus the default line colour and match highlight.
# A terminal colours only warnings, errors and fatal lines (see
# shell_colors.COLOURED_LEVELS); the Logcat tab colours every line.
LOGCAT_LEVELS = {
    "E": "#e06c75",
    "F": "#d292e6",
    "W": "#e9b44c",
    "I": "#8fbf73",
    "D": "#8fb3d9",
    "V": "#8b9099",
}
LOGCAT_DEFAULT = LOG_TEXT
HIGHLIGHT_BG = "#f0c948"
HIGHLIGHT_FG = "#1a1a1a"

# Backwards-compatible names used across the GUI.
ACCENT = _DARK["accent"]
ACCENT_2 = _DARK["accent_hover"]
ACCENT_DARK = _LIGHT["accent"]
DANGER = "#c75c62"  # icon tint readable on both ribbons
WARN = ECHO_WARN


def theme_names() -> tuple[str, ...]:
    """Return palette keys in the order presented to the user."""
    return tuple(THEME_LABELS)


def key_for(name: str | None) -> str | None:
    """The theme key for *name*: a key (a retired one too), or a theme's label
    in any case ("Porcelain"), as a host program may give it; None for
    anything else."""
    key = resolve_name(name, None)
    if key is not None or not isinstance(name, str):
        return key
    wanted = name.strip().casefold()
    return next((k for k, label, *_rest in _THEME_TABLE if label.casefold() == wanted), None)


def resolve_name(name: str | None, fallback: str | None = "dark") -> str | None:
    """The theme key to use for a stored or requested *name*.

    A current key is returned as is; a retired one (Forest, Plum, Deep teal and
    their light halves) becomes the default of its kind, so a settings file
    naming Rose opens in Porcelain, not Graphite; anything else is *fallback*.
    Every lookup in this module goes through here.
    """
    if not isinstance(name, str):
        return fallback
    if name in THEMES:
        return name
    return _RETIRED.get(name, fallback)


def theme_label(name: str) -> str:
    return THEME_LABELS[resolve_name(name)]


def theme_description(name: str) -> str:
    return THEME_DESCRIPTIONS.get(name, "")


def current_name() -> str:
    """The saved theme name (retired or unknown values resolved, see :func:`resolve_name`)."""
    try:
        from . import settings as settings_mod

        name = settings_mod.get("theme")
    except Exception:
        name = None
    return resolve_name(name)


_ACTIVE_NAME = None  # the theme last applied to the app (live previews included)


def palette(name: str | None = None) -> dict:
    """Colour tokens for *name* (default: the theme currently applied, else the saved one)."""
    return THEMES[resolve_name(name or _ACTIVE_NAME or current_name())]


# Colour-coding hues for icons and tinted tiles: (dark themes, light themes).
# Dark-theme values are light enough to read on panels; light-theme values are
# deep enough for the same on porcelain. Contrast is checked in tests.
_HUES = {
    "blue": ("#5aa9ff", "#0a5fe0"),
    "green": ("#3ee584", "#0f8a40"),
    "amber": ("#ffc61a", "#a86800"),
    "red": ("#ff6474", "#d01f30"),
    "purple": ("#c08bff", "#7a35e0"),
    "teal": ("#22e3cf", "#00897d"),
    "orange": ("#ff9233", "#c85200"),
    "pink": ("#ff6fb5", "#c2257a"),
}
TONES = tuple(_HUES)
_ROLE_TONES = {
    "dim": "dim",
    "text": "text",
    "accent": "accent_text",
    "ok": "ok_text",
    "warn": "warn_text",
    "danger": "danger_text",
    "on-accent": "on_accent",
    "on-danger": "on_danger",
}


def _mix(base: str, over: str, amount: float) -> str:
    """Blend hex colour *over* onto *base* by *amount* (0..1)."""
    b = [int(base.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    o = [int(over.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(b, o))


def hue(tone: str | None = None, name: str | None = None) -> str:
    """The colour for an icon *tone* in theme *name* (default: the active theme).

    Tones are the colour hues in ``TONES`` or a palette role (``dim``, ``text``,
    ``accent``, ``ok``, ``warn``, ``danger``); unknown tones fall back to ``dim``.
    """
    c = palette(name)
    if tone in _HUES:
        dark_value, light_value = _HUES[tone]
        return light_value if _luminance(c["win"]) > 0.4 else dark_value
    return c[_ROLE_TONES.get(tone or "dim", "dim")]


def tree_background(name: str | None = None) -> str:
    """The session tree's fill: a light theme's field colour, a dark theme's
    panel colour (its field colour is as dark as the strip beside it)."""
    c = palette(name)
    return c["input"] if _luminance(c["win"]) > 0.4 else c["panel"]


def tint(tone: str, name: str | None = None, extra: float = 0.0) -> str:
    """A soft background wash of *tone* over the panel colour."""
    c = palette(name)
    amount = (0.2 if _luminance(c["win"]) > 0.4 else 0.32) + extra  # vivid, not a faint wash
    return _mix(c["panel"], hue(tone, name), amount)


def _tone_rules(name: str) -> str:
    """Tinted buttons: ``setProperty("tone", "green")`` on a QPushButton/QToolButton."""
    c = THEMES[resolve_name(name)]
    rules = []
    for tone in TONES:
        sel = f'QPushButton[tone="{tone}"], QToolButton[tone="{tone}"]'
        rules.append(
            f"{sel} {{ background: {tint(tone, name)}; color: {c['text']};"
            f" border: 1px solid {tint(tone, name, 0.12)}; }}"
        )
        rules.append(
            f'QPushButton[tone="{tone}"]:hover, QToolButton[tone="{tone}"]:hover'
            f" {{ background: {tint(tone, name, 0.09)}; }}"
        )
        rules.append(
            f'QPushButton[tone="{tone}"]:pressed, QToolButton[tone="{tone}"]:pressed,'
            f' QPushButton[tone="{tone}"]:checked, QToolButton[tone="{tone}"]:checked'
            f" {{ background: {tint(tone, name, 0.18)}; border-color: {hue(tone, name)}; }}"
        )
        rules.append(f'QLabel[tone="{tone}"] {{ color: {hue(tone, name)}; }}')
        # the open tab's stripe in its page's or device's colour
        rules.append(f'QFrame#animatedTabIndicator[tone="{tone}"] {{ background: {hue(tone, name)}; }}')
    rules.append(
        "QPushButton[tone]:disabled, QToolButton[tone]:disabled"
        f" {{ background: {c['button']}; color: {c['placeholder']}; border-color: transparent; }}"
    )
    return "\n    ".join(rules)


def _toast_rules(c: dict) -> str:
    """The toasts (gui/fileutil.py): raised cards with a 10 px radius and a
    soft edge; a round badge tinted by the level (``level`` property: info,
    ok, warning, error); a bold title over a muted detail line; compact
    buttons; a thin progress bar. The error toast is the same card washed
    and edged in red."""
    edge = _mix(c["border"], c["frame"], 0.45)
    badges = {"info": c["accent_text"], "ok": c["ok_text"], "warning": c["warn_text"],
              "error": c["danger_text"]}
    rules = [
        f"QFrame#activityToast, QFrame#notificationToast {{ background: {c['raised']};"
        f" border: 1px solid {edge}; border-radius: 10px; }}",
        f"QFrame#errorToast {{ background: {_mix(c['raised'], c['danger'], 0.1)};"
        f" border: 1px solid {_mix(c['raised'], c['danger_text'], 0.6)}; border-radius: 10px; }}",
        f"QToolButton#toastBadge {{ border: none; border-radius: 14px; padding: 0;"
        f" background: {_mix(c['raised'], badges['info'], 0.2)}; }}",
    ]
    for level, colour in badges.items():
        rules.append(f'QToolButton#toastBadge[level="{level}"] {{'
                     f" background: {_mix(c['raised'], colour, 0.2)}; }}")
    rules += [
        "QToolButton#toastClose { background: transparent; border: none; border-radius: 6px;"
        " padding: 0; }",
        f"QToolButton#toastClose:hover {{ background: {c['button']}; }}",
        f"QToolButton#toastClose:pressed {{ background: {c['sel']}; }}",
        "QFrame#activityToast QPushButton, QFrame#notificationToast QPushButton,"
        " QFrame#errorToast QPushButton { padding: 4px 10px; }",
        f"QLabel#activityToastText, QLabel#notificationToastTitle {{ color: {c['text']};"
        " font-weight: 600; font-size: 10.5pt; }",
        f"QLabel#notificationToastBody {{ color: {c['text']}; font-size: 10.5pt; }}",
        f"QLabel#activityToastDetail, QLabel#notificationToastDetail {{ color: {c['dim']};"
        " font-size: 9.5pt; }",
        f"QLabel#toastPercent {{ color: {c['dim']}; font-size: 9pt; }}",
        f"QProgressBar#toastProgress {{ background: {_mix(c['raised'], c['frame'], 0.3)};"
        " border: none; border-radius: 2px; }",
        f"QProgressBar#toastProgress::chunk {{ background: {c['accent_text']};"
        " border-radius: 2px; }",
        f"QLabel#errorToastTitle {{ color: {c['text']}; font-size: 12pt; font-weight: 600; }}",
        f"QLabel#errorToastText {{ color: {c['text']}; font-size: 10.5pt; }}",
    ]
    return "\n    ".join(rules)


def _luminance(colour: str) -> float:
    channels = [int(colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(fg: str, bg: str) -> float:
    """WCAG contrast ratio of two hex colours (1 to 21)."""
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _readable_fill(track: str, fill: str, text: str, minimum: float = 4.6) -> str:
    """*fill*, blended toward *track* only as far as *text* needs to stay readable on it.

    For a surface that one text colour crosses, such as a progress bar whose
    label sits over both the chunk and the empty track: Graphite's light-blue
    and White's near-black accents left that label unreadable over the chunk.
    """
    for step in range(20, -1, -1):
        colour = _mix(track, fill, step / 20)
        if _contrast(text, colour) >= minimum:
            return colour
    return track


def is_light(name: str | None = None) -> bool:
    """True when the palette's window colour is light (any palette, not a name)."""
    return _luminance(palette(name)["win"]) > 0.4


def counterpart(name: str | None = None) -> str:
    """The other half of *name*'s dark/light pair in ``_THEME_TABLE``.

    Not what the ribbon toggle switches to: that is :func:`toggle_target`."""
    return _COUNTERPARTS.get(resolve_name(name or current_name(), None), "dark")


# Settings keys holding the user's most recent theme of each kind, and the
# defaults used until one is chosen.
LAST_DARK_KEY = "theme_last_dark"
LAST_LIGHT_KEY = "theme_last_light"


def last_theme_key(name: str) -> str:
    """The settings key that remembers the most recent theme of *name*'s kind."""
    return LAST_LIGHT_KEY if is_light(name) else LAST_DARK_KEY


def theme_choice(name: str, previous: str | None = None) -> dict:
    """Settings changes for choosing theme *name* (menu, Settings or toggle).

    Besides ``theme`` itself, *name* becomes the remembered theme of its kind.
    *previous*, the theme being left, is recorded under its kind first: it was
    the latest of that kind, and a settings file older than these keys names
    it only as ``theme``.
    """
    changes = {}
    for key in (previous, name):
        key = resolve_name(key, None)
        if key is not None:
            changes[last_theme_key(key)] = key
    changes["theme"] = resolve_name(name)
    return changes


def toggle_target(name: str | None = None) -> str:
    """The theme the dark/light toggle switches to from *name* (default: the saved one).

    Users read the toggle as "light mode / dark mode", so it goes to the most
    recently chosen theme of the OTHER kind (Slate -> Porcelain -> Slate), not to
    *name*'s pair; Graphite / Porcelain until a theme of that kind was chosen.
    """
    name = resolve_name(name, None) or current_name()
    to_light = not is_light(name)
    key, fallback = (LAST_LIGHT_KEY, "light") if to_light else (LAST_DARK_KEY, "dark")
    try:
        from . import settings as settings_mod

        target = settings_mod.get(key)
    except Exception:
        target = None
    # A hand-edited file may name an unknown theme, or one of the wrong kind;
    # a retired one stands for the default of its kind.
    target = resolve_name(target, fallback)
    if is_light(target) != to_light:
        target = fallback
    return target


# Settings files already checked for retired theme names (by path).
_RETIRED_CHECKED = set()


def _forget_retired_themes() -> None:
    """Rewrite saved theme names that were retired, once, to their kind's default.

    Lookups here resolve them anyway, but the Settings dialog preselects (and
    its OK re-applies) the raw saved name; left in place, a Rose user would be
    shown Graphite there and switched to it. Attempted once per settings file:
    a read-only file would otherwise make every theme switch wait out the
    write retries.
    """
    try:
        from . import settings as settings_mod

        path = settings_mod.settings_file()
        if path in _RETIRED_CHECKED:
            return
        _RETIRED_CHECKED.add(path)

        saved = {key: settings_mod.get(key) for key in ("theme", LAST_DARK_KEY, LAST_LIGHT_KEY)}
        changes = {key: _RETIRED[value] for key, value in saved.items()
                   if isinstance(value, str) and value in _RETIRED}
        if changes:
            settings_mod.update(changes)
    except Exception:  # an unreadable or read-only settings file: resolve per lookup
        pass


def accent_text(name: str = "dark") -> str:
    """Accent colour which remains legible when used for text."""
    return THEMES[resolve_name(name)]["accent_text"]


def section_text(name: str = "dark") -> str:
    """Sidebar section-heading colour for the active theme."""
    return THEMES[resolve_name(name)]["section_text"]


def report_palette(name: str | None = None) -> dict:
    """Colours for exported HTML/PNG reports, matching the app theme."""
    c = palette(name)
    light = is_light(name)
    return {
        "background": c["input"] if light else c["win"],
        "surface": c["raised"] if light else c["panel"],
        "header": c["panel"] if light else c["raised"],
        "foreground": c["text"],
        "muted": c["dim"],
        "border": c["border"],
        "accent": c["accent_text"],
    }


def apply_to_app(app, name: str | None = None) -> None:
    """Apply the stylesheet plus the palette roles QSS can't reach.

    Placeholder text colour is only settable through ``QPalette``, so it is
    applied here to follow live theme switches too. So are link colours (rich
    text links, such as the file link in a "Saved ..." toast, were Qt's default
    dark blue, unreadable on dark themes) and the bevel roles (light, midlight,
    mid, dark, shadow) that native controls still draw with: their Windows
    defaults are white and light grey.

    One such bevel was the bright rule above the device actions: in document
    mode a QTabWidget has the native style paint a tab-bar base line behind
    each corner widget (``setDrawBase(False)`` doesn't reach it), in the tab
    bar's light/dark roles. Tab bars get those roles in the page colour, which
    is what shows behind a corner widget, so the line disappears.

    A retired theme name (see :func:`resolve_name`) is also rewritten in the
    settings file here, which runs before any window opens.
    """
    global _ACTIVE_NAME
    _forget_retired_themes()
    name = resolve_name(name, None) or current_name()
    _ACTIVE_NAME = name  # glyph icons repaint in this palette on their next paint
    css = stylesheet(name)
    if app.styleSheet():
        # Swapping one large stylesheet for another makes Qt resolve every
        # widget against both; clearing first more than halves a live switch
        # (about 830 ms to 370 ms with a device open). Nothing paints between.
        app.setStyleSheet("")
    app.setStyleSheet(css)
    try:
        from PySide6.QtGui import QColor, QPalette

        c = THEMES[name]
        pal = app.palette()
        pal.setColor(QPalette.PlaceholderText, QColor(c["placeholder"]))
        pal.setColor(QPalette.Link, QColor(c["accent_text"]))
        pal.setColor(QPalette.LinkVisited, QColor(c["accent_text"]))
        bevels =(QPalette.Light, QPalette.Midlight, QPalette.Mid, QPalette.Dark)
        for role in bevels:
            pal.setColor(role, QColor(c["border"]))
        pal.setColor(QPalette.Shadow, QColor(c["chrome"]))
        app.setPalette(pal)  # (this also drops the class palette below)
        tab_bars = QPalette(pal)
        for role in bevels + (QPalette.Shadow,):
            tab_bars.setColor(role, QColor(c["win"]))
        app.setPalette(tab_bars, "QTabBar")
    except Exception:
        pass
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QLabel

        # A rich-text label takes its link colour from the application palette
        # when its text is parsed, so a label already showing a link kept the
        # previous theme's colour through a live switch. Setting the same text
        # again is a no-op in QLabel, hence the empty string first.
        for widget in QApplication.allWidgets():
            if isinstance(widget, QLabel) and widget.textFormat() != Qt.PlainText:
                text = widget.text()
                if "<a " in text.lower():
                    widget.setText("")
                    widget.setText(text)
    except Exception:
        pass


_LOG_BOX_DECL = f"background:{TERM_BG};color:{LOG_TEXT};border:none;border-radius:6px;"


def log_box_css() -> str:
    """Stylesheet for read-only log boxes (terminal colours, no outline).

    In-app log boxes use ``setObjectName("logBox")`` instead, which the
    application stylesheet styles the same way without a per-widget stylesheet.
    """
    return f"QPlainTextEdit{{{_LOG_BOX_DECL}}}"


# ---- small generated images for QSS sub-controls ---------------------------
_PNG_CACHE = {}
_PNG_DIR = None  # this process's own folder for them (see _png_dir)


def _png_dir() -> str:
    """A folder of this process's own for the stylesheet's small images,
    made on first use and removed at exit.

    They were written under fixed names straight into the system temp
    folder. With a shared /tmp (a Linux machine several people log in to)
    the next user could not replace the first one's files, and that user's
    check marks and radio dots went missing while arrows and tab close
    buttons fell back to Qt's own; anyone could also plant a file under such
    a name. mkdtemp gives a new folder that only this user can write to."""
    global _PNG_DIR
    if _PNG_DIR is None or not os.path.isdir(_PNG_DIR):
        _PNG_DIR = tempfile.mkdtemp(prefix="nikshbridge-qss-")
        atexit.register(shutil.rmtree, _PNG_DIR, True)
    return _PNG_DIR


def _cached_png(kind: str, color: str, width: int, height: int, paint) -> str:
    """Paint (once) a small transparent PNG and return a QSS-safe path, or ""."""
    key = (kind, color)
    cached = _PNG_CACHE.get(key)
    if cached and os.path.exists(cached):
        return cached
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap, QPainter

    pm = QPixmap(width, height)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    paint(p, color)
    p.end()
    try:
        path = os.path.join(_png_dir(), f"nikshbridge-{kind}-{color.lstrip('#')}.png")
    except OSError:  # no temp folder can be made: the rules go without images
        return ""
    if not pm.save(path):
        return ""
    path = path.replace("\\", "/")
    _PNG_CACHE[key] = path
    return path


def _pen(color: str, width: float):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPen

    pen = QPen(QColor(color))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _checkmark_png(color: str) -> str:
    """A ✓ for ticked checkboxes / menu items (QSS can't draw one natively)."""

    def paint(p, c):
        p.setPen(_pen(c, 2.4))
        p.drawLine(4, 9, 8, 13)
        p.drawLine(8, 13, 14, 5)

    return _cached_png("check", color, 18, 18, paint)


def _dot_png(color: str) -> str:
    """The inner marker of a checked radio button."""

    def paint(p, c):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c))
        p.drawEllipse(6, 6, 8, 8)

    return _cached_png("dot", color, 20, 20, paint)


# Chevron image size and its three stroke points, per direction.
_CHEVRONS = {
    "down": ((14, 9), ((3, 3), (7, 7), (11, 3))),
    "up": ((14, 9), ((3, 6), (7, 2), (11, 6))),
    "right": ((9, 14), ((3, 3), (7, 7), (3, 11))),
    "left": ((9, 14), ((6, 3), (2, 7), (6, 11))),
}


def _arrow_png(color: str, direction: str = "down") -> str:
    """A chevron for QSS arrow sub-controls (a CSS triangle renders as a dot):
    the combo box drop-down, the theme toggle and tab bar scroll buttons."""
    (width, height), (start, tip, end) = _CHEVRONS[direction]

    def paint(p, c):
        p.setPen(_pen(c, 1.8))
        p.drawLine(*start, *tip)
        p.drawLine(*tip, *end)

    kind = "arrow" if direction == "down" else f"arrow-{direction}"
    return _cached_png(kind, color, width, height, paint)


def _close_png(color: str) -> str:
    """A thin × for closable tabs (Qt's stylesheet fallback is a red box)."""

    def paint(p, c):
        p.setPen(_pen(c, 1.6))
        p.drawLine(4, 4, 10, 10)
        p.drawLine(10, 4, 4, 10)

    return _cached_png("close", color, 14, 14, paint)


def _float_png(color: str) -> str:
    """Two windows: the mark that takes a docked panel out of the window."""
    from PySide6.QtCore import QPoint

    def paint(p, c):
        p.setPen(_pen(c, 1.4))
        p.drawRect(2, 5, 7, 7)
        p.drawPolyline([QPoint(5, 5), QPoint(5, 2), QPoint(12, 2), QPoint(12, 9), QPoint(9, 9)])

    return _cached_png("float", color, 14, 14, paint)


def _tab_separator_png(color: str) -> str:
    """A short vertical hairline drawn between adjacent tab headers."""

    def paint(p, c):
        from PySide6.QtGui import QColor

        p.fillRect(0, 0, 1, 16, QColor(c))

    return _cached_png("tabsep", color, 1, 16, paint)


def _image(fn, color: str) -> str:
    try:
        return fn(color)
    except Exception:  # no QGuiApplication yet (e.g. imported by a CLI tool)
        return ""


def stylesheet(name: str = "dark") -> str:
    c = THEMES[resolve_name(name)]
    check = _image(_checkmark_png, c["on_accent"])
    dot = _image(_dot_png, c["on_accent"])
    arrow = _image(_arrow_png, c["dim"])
    close = _image(_close_png, c["dim"])
    # a spin box's up / down buttons: chevrons, in the text's colour (and the
    # frame's where a step is not possible: at the end of its range, disabled)
    spin_arrows = []
    for direction in ("up", "down"):
        for state, colour in (("", c["text"]), (":disabled", c["frame"]), (":off", c["frame"])):
            image = _image(partial(_arrow_png, direction=direction), colour)
            spin_arrows.append(
                f"QAbstractSpinBox::{direction}-arrow{state} {{ "
                + (f"image: url({image}); " if image else "") + "width: 10px; height: 7px; }")
    spin_arrow_rules = "\n    ".join(spin_arrows)
    # A missing PNG (no QGuiApplication, or an unwritable cache) must drop the
    # image property entirely: "image: url()" is invalid and Qt then paints its
    # own fallback arrow/cross on top of the rule.
    close_image = f"image: url({close});" if close else ""
    arrow_image = f"image: url({arrow});" if arrow else ""
    check_image = f"image: url({check});" if check else ""
    dock_icons = " ".join(
        f"titlebar-{part}-icon: url({image});" for part, image in (
            ("close", _image(_close_png, c["text"])), ("normal", _image(_float_png, c["text"])))
        if image)
    dot_image = f"image: url({dot});" if dot else ""
    # Device and section tab headers are partitioned by a short hairline at
    # each header's right edge, a little firmer than ``border`` so it reads on
    # the tab row. The background shorthands of the :last, :next-selected,
    # :hover and :selected rules drop it again: nothing trails the last header,
    # and the selected or hovered header is never cut by a line of its own.
    tab_sep = _image(_tab_separator_png, _mix(c["border"], c["frame"], 0.3))
    tab_sep_image = (
        f"background-image: url({tab_sep}); background-position: right center;"
        " background-repeat: no-repeat;"
    ) if tab_sep else ""
    # Chevrons for the scroll buttons of an overflowing tab bar, enabled and disabled.
    scroll_arrows = []
    for direction in ("left", "right", "up", "down"):
        size = "width: 9px; height: 14px;" if direction in ("left", "right") else (
            "width: 14px; height: 9px;")
        for state, colour in (("", c["text"]), (":disabled", c["frame"])):
            image = _image(partial(_arrow_png, direction=direction), colour)
            scroll_arrows.append(
                f"QTabBar QToolButton::{direction}-arrow{state} {{ "
                + (f"image: url({image}); " if image else "") + f"{size} }}"
            )
    scroll_arrow_rules = "\n    ".join(scroll_arrows)
    # A progress bar's label crosses the chunk and the track in one colour.
    progress_chunk = _readable_fill(c["button"], c["accent"], c["text"])
    return f"""
    QWidget {{
        background: {c["win"]}; color: {c["text"]};
        font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
        font-size: 10.5pt;
    }}
    QMainWindow::separator {{ background: {c["win"]}; width: 6px; height: 6px; }}
    QDialog {{ background: {c["win"]}; }}
    QLabel {{ background: transparent; color: {c["dim"]}; font-size: 10.5pt; }}
    QScrollArea {{ border: none; background: transparent; }}
    QToolTip {{ background: {c["raised"]}; color: {c["text"]}; border: 1px solid {c["border"]};
        border-radius: 6px; padding: 5px 8px; }}

    QMenuBar {{ background: {c["ribbon"]}; color: {c["text"]}; border: none; padding: 2px 4px; }}
    QMenuBar::item {{ background: transparent; color: {c["text"]}; padding: 4px 9px;
        border-radius: 5px; }}
    QMenuBar::item:selected {{ background: {c["button"]}; color: {c["text"]}; }}
    QMenuBar::item:pressed {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    QMenu {{
        background: {c["raised"]}; color: {c["text"]}; border: 1px solid {c["border"]};
        border-radius: 8px; padding: 6px; font-size: 10.5pt;
    }}
    QMenu::item {{ background: transparent; color: {c["text"]}; padding: 6px 28px 6px 12px;
        border-radius: 6px; }}
    QMenu::item:selected {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    QMenu::item:disabled {{ color: {c["dim"]}; }}
    QMenu::separator {{ height: 1px; background: {c["border"]}; margin: 5px 10px; }}
    /* A tickable entry shows its box also while it is not ticked: large, its
       edge in the text's colour, the tick white on the accent. */
    QMenu::indicator {{ width: 16px; height: 16px; left: 4px;
        border: 2px solid {c["text"]}; border-radius: 5px; background: {c["input"]}; }}
    QMenu::indicator:checked {{ background: {c["accent"]}; {check_image} }}
    QMenu::indicator:exclusive {{ border-radius: 10px; }}
    QMenu::indicator:exclusive:checked {{ {dot_image} }}
    QMenu::indicator:disabled {{ border-color: {c["frame"]}; background: {c["panel"]}; }}
    QMenu::indicator:checked:disabled {{ background: {c["frame"]}; }}

    QToolBar {{ background: {c["chrome"]}; border: none; border-bottom: 1px solid {c["border"]};
        spacing: 3px; padding: 4px 6px; }}
    /* (without these Qt draws its own dark marks: not seen on a dark title) */
    QDockWidget {{ color: {c["dim"]}; {dock_icons} }}
    QDockWidget::close-button, QDockWidget::float-button {{ background: {c["button"]};
        border: none; border-radius: 4px; padding: 2px; }}
    QDockWidget::close-button:hover, QDockWidget::float-button:hover {{
        background: {c["button_hover"]}; }}
    QDockWidget::title {{ background: {c["chrome"]}; padding: 6px 10px; font-weight: 600;
        font-size: 10.5pt; border-bottom: 1px solid {c["border"]}; }}
    QStatusBar {{ background: {c["chrome"]}; color: {c["dim"]}; border: none;
        border-top: 1px solid {c["border"]}; font-size: 9.5pt; }}
    QStatusBar::item {{ border: none; }}

    /* Soft filled buttons: separated from the surface by fill, never outlines. */
    QPushButton, QToolButton {{
        background: {c["button"]}; color: {c["text"]}; border: none;
        border-radius: 6px; padding: 5px 12px; font-weight: 600; font-size: 10.5pt;
    }}
    QPushButton:hover, QToolButton:hover {{ background: {c["button_hover"]}; }}
    QPushButton:pressed, QToolButton:pressed {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    QPushButton:disabled, QToolButton:disabled {{ background: {c["panel"]}; color: {c["dim"]}; }}
    QPushButton[role="ok"], QToolButton[role="ok"] {{ background: {c["accent"]};
        color: {c["on_accent"]}; font-weight: 700; }}
    QPushButton[role="ok"]:hover, QToolButton[role="ok"]:hover,
    QPushButton[role="ok"]:pressed, QToolButton[role="ok"]:pressed {{
        background: {c["accent_hover"]}; color: {c["on_accent"]}; }}
    QPushButton[role="danger"], QToolButton[role="danger"] {{ background: {c["danger"]};
        color: {c["on_danger"]}; }}
    QPushButton[role="ghost"], QToolButton[role="ghost"] {{
        background: transparent; color: {c["text"]}; font-weight: 500;
    }}
    QPushButton[role="ghost"]:hover, QToolButton[role="ghost"]:hover {{
        background: {c["button"]}; }}
    QPushButton[role="ghost"]:pressed, QToolButton[role="ghost"]:pressed {{
        background: {c["sel"]}; color: {c["sel_text"]}; }}
    QPushButton[role="ok"]:disabled, QToolButton[role="ok"]:disabled,
    QPushButton[role="danger"]:disabled, QToolButton[role="danger"]:disabled {{
        background: {c["button"]}; color: {c["dim"]}; }}
    QPushButton[role="ghost"]:disabled, QToolButton[role="ghost"]:disabled {{
        background: transparent; color: {c["dim"]}; }}
    QPushButton#latestFollowButton:checked {{
        background: {c["accent"]}; color: {c["on_accent"]}; font-weight: 700;
    }}
    QPushButton#latestFollowButton:checked:hover {{ background: {c["accent_hover"]}; }}
    QToolButton::menu-button {{ border: none; width: 0px; }}
    QToolButton::menu-arrow, QToolButton::menu-indicator {{ image: none; width: 0px; height: 0px; }}
    QToolBar QToolButton {{ background: transparent; border: none; border-radius: 6px;
        padding: 4px 8px; }}
    QToolBar QToolButton:hover {{ background: {c["button"]}; }}
    QToolBar QToolButton:pressed {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    #ribbon QToolButton {{ font-size: 9.5pt; font-weight: 400; color: {c["text"]}; }}
    QToolBar#ribbon::separator {{ background: {c["border"]}; width: 1px; margin: 9px 5px; }}

    QLineEdit, QSpinBox, QComboBox {{
        background: {c["input"]}; border: 1px solid {c["border"]}; border-radius: 6px;
        padding: 4px 8px; color: {c["text"]}; selection-background-color: {c["accent"]};
        selection-color: {c["on_accent"]}; font-size: 10.5pt;
    }}
    QLineEdit:hover, QSpinBox:hover, QComboBox:hover {{ border-color: {c["frame"]}; }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {c["accent_text"]}; }}
    QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
        background: {c["panel"]}; color: {c["dim"]}; border-color: {c["panel"]};
    }}
    /* A spin box's up / down buttons, stacked in a column of their own at its
       right edge, divided from the number by a line (with no rules, the theme
       left two empty boxes there).  A typed number (a port) has none. */
    QAbstractSpinBox {{ padding-right: 26px; }}
    QAbstractSpinBox[typed="true"] {{ padding-right: 8px; }}
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
        subcontrol-origin: border; width: 20px; border: none;
        border-left: 1px solid {c["border"]}; background: {c["button"]}; }}
    QAbstractSpinBox::up-button {{ subcontrol-position: top right;
        border-top-right-radius: 6px; }}
    QAbstractSpinBox::down-button {{ subcontrol-position: bottom right;
        border-bottom-right-radius: 6px; border-top: 1px solid {c["border"]}; }}
    QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{
        background: {c["button_hover"]}; }}
    QAbstractSpinBox::up-button:pressed, QAbstractSpinBox::down-button:pressed {{
        background: {c["sel"]}; }}
    QAbstractSpinBox::up-button:disabled, QAbstractSpinBox::down-button:disabled {{
        background: {c["panel"]}; }}
    {spin_arrow_rules}
    QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right;
        border: none; width: 22px; }}
    QComboBox::down-arrow, QComboBox::down-arrow:disabled {{ {arrow_image} width: 12px;
        height: 8px; margin-right: 6px; }}
    QComboBox QAbstractItemView {{
        background: {c["raised"]}; color: {c["text"]}; border: 1px solid {c["border"]};
        selection-background-color: {c["sel"]}; selection-color: {c["sel_text"]}; outline: 0;
        padding: 4px; font-size: 10.5pt;
    }}
    QComboBox QAbstractItemView::item {{ min-height: 22px; padding: 2px 6px; color: {c["text"]}; }}
    QPlainTextEdit, QTextEdit {{
        font-family: 'Consolas', 'Cascadia Code', monospace;
        background: {c["input"]}; border: none; border-radius: 6px;
        selection-background-color: {c["accent"]}; selection-color: {c["on_accent"]};
    }}

    QListWidget, QTreeWidget {{
        background: transparent; border: none; outline: 0; font-size: 10.5pt;
    }}
    QListWidget::item {{ padding: 5px 8px; border-radius: 6px; }}
    QListWidget::item:hover, QTreeWidget::item:hover, QTreeView::item:hover {{
        background: {c["panel"]}; }}
    QListWidget::item:selected, QTreeWidget::item:selected, QTreeView::item:selected {{
        background: {c["sel"]}; color: {c["sel_text"]}; }}
    QListWidget::indicator, QTreeWidget::indicator, QTreeView::indicator,
    QListView::indicator {{
        width: 15px; height: 15px; border: 1px solid {c["dim"]};
        border-radius: 4px; background: {c["input"]}; margin-right: 4px;
    }}
    QListWidget::indicator:hover, QTreeWidget::indicator:hover,
    QListView::indicator:hover {{ border-color: {c["accent_text"]}; }}
    QListWidget::indicator:checked, QTreeWidget::indicator:checked,
    QListView::indicator:checked {{
        background: {c["accent"]}; border-color: {c["accent"]}; {check_image} }}
    /* Tables: rows separated by shade only — no cell grid, no outer frame. */
    QTableWidget, QTableView {{
        background: {c["panel"]}; alternate-background-color: {c["raised"]};
        color: {c["text"]}; gridline-color: {c["panel"]};
        border: 1px solid {c["border"]}; border-radius: 8px; outline: 0; font-size: 10.5pt;
        selection-background-color: {c["sel"]}; selection-color: {c["sel_text"]};
    }}
    QTableWidget::item, QTableView::item {{ padding: 4px 6px; border: none; }}
    QTableWidget::item:hover, QTableView::item:hover {{ background: {c["button"]};
        color: {c["text"]}; }}
    QTableWidget::item:selected, QTableView::item:selected {{
        background: {c["sel"]}; color: {c["sel_text"]}; }}
    QHeaderView {{ background: transparent; border: none; }}
    QHeaderView::section {{
        background: {c["panel"]}; color: {c["dim"]}; padding: 6px 8px; border: none;
        border-bottom: 1px solid {c["border"]}; font-weight: 600; font-size: 9.5pt;
    }}
    QHeaderView::section:hover {{ color: {c["text"]}; }}
    QHeaderView::section:pressed {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    QTableCornerButton::section {{ background: {c["panel"]}; border: none;
        border-bottom: 1px solid {c["border"]}; }}

    /* Group boxes are rounded cards: the title sits above, the fill does the rest. */
    QGroupBox {{
        background: {c["panel"]}; border: 1px solid {c["border"]}; border-radius: 8px;
        margin-top: 22px; padding: 10px 8px 8px 8px; font-weight: 600; font-size: 10.5pt;
    }}
    QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 4px;
        top: 3px; padding: 0 4px; color: {c["section_text"]}; }}
    /* A pane must not draw a generic frame: the nested terminal/device tab
       bars otherwise create a double divider between tab rows. */
    QTabWidget::pane {{ border: 0; background: {c["panel"]}; }}
    /* Qt measures tab labels with the QTabBar's font and ignores font rules on
       ::tab, so the weight lives on the bar and never changes per state;
       otherwise labels were clipped ("VI head uni"). */
    QTabBar {{ font-weight: 600; background: transparent; }}
    QTabBar::tab {{
        background: transparent; color: {c["dim"]}; padding: 7px 14px; margin: 0 1px;
        border: none; border-bottom: 2px solid transparent;
        border-top-left-radius: 6px; border-top-right-radius: 6px;
    }}
    QTabBar::tab:hover {{ background: {c["button"]}; color: {c["text"]}; }}
    QTabBar::tab:selected {{ color: {c["text"]}; border-bottom-color: {c["accent_text"]}; }}
    /* Primary workspace tabs read as folder tabs merged into the page; device
       and terminal tabs rely on the animated underline. */
    QTabWidget#mainTabs::pane {{ border: 0; background: {c["win"]}; }}
    QTabWidget#mainTabs QTabBar {{ background: {c["chrome"]}; }}
    /* The strip beside the tab bar (behind the + corner) is the widget's own
       fill; it only paints with Qt.WA_StyledBackground set on the tab widget. */
    QTabWidget#mainTabs {{ background: {c["chrome"]}; }}
    QFrame#animatedTabIndicator {{ background: {c["accent_text"]}; border: none; border-radius: 1px; }}
    QTabWidget#mainTabs QTabBar::tab {{
        background: transparent; border: none; border-bottom: 2px solid transparent;
        margin: 2px 1px 0 1px; padding: 4px 10px; color: {c["dim"]};
        border-top-left-radius: 8px; border-top-right-radius: 8px; {tab_sep_image}
    }}
    /* No hairline after the last header or on either side of the selected one. */
    QTabWidget#mainTabs QTabBar::tab:last, QTabWidget#mainTabs QTabBar::tab:next-selected {{
        background: transparent; }}
    QTabWidget#mainTabs QTabBar::tab:hover {{ background: {c["button"]}; color: {c["text"]}; }}
    QTabWidget#mainTabs QTabBar::tab:selected {{
        background: {c["win"]}; color: {c["text"]}; border-bottom-color: transparent;
    }}
    QTabWidget#deviceTabs::pane {{ border: 0; background: {c["win"]}; }}
    QTabWidget#deviceTabs QTabBar {{ background: {c["win"]}; }}
    QTabWidget#deviceTabs QTabBar::tab {{
        background: transparent; border: none; border-bottom: 2px solid transparent;
        margin: 1px 1px 0 1px; padding: 5px 10px; color: {c["dim"]}; {tab_sep_image}
    }}
    QTabWidget#deviceTabs QTabBar::tab:last, QTabWidget#deviceTabs QTabBar::tab:next-selected {{
        background: transparent; }}
    QTabWidget#deviceTabs QTabBar::tab:hover {{ background: {c["button"]}; color: {c["text"]}; }}
    QTabWidget#deviceTabs QTabBar::tab:selected {{
        background: transparent; color: {c["text"]}; border-bottom-color: transparent;
    }}
    /* The terminal's shell choices are a segmented control, not a second row of
       document tabs; its ::tab rules live with the rest of the shell below. */
    QTabWidget#terminalTabs::pane {{ border: none; border-radius: 0; background: {c["input"]}; }}

    QCheckBox {{ background: transparent; color: {c["text"]}; spacing: 6px; font-size: 10.5pt; }}
    /* A box that reads at a glance: its edge in the secondary text's colour
       (7:1 on the dark field, 6:1 on the light one; the line colour was 3.5:1
       and 4.2:1, and hard to see), a filled box with a tick when ticked. */
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator, QGroupBox::indicator {{ width: 16px; height: 16px;
        border: 1px solid {c["dim"]}; border-radius: 4px; background: {c["input"]}; }}
    QCheckBox::indicator:hover, QGroupBox::indicator:hover {{
        border-color: {c["accent_text"]}; background: {c["button"]}; }}
    QCheckBox::indicator:checked, QGroupBox::indicator:checked {{
        background: {c["accent"]}; border-color: {c["accent"]}; {check_image} }}
    QCheckBox::indicator:checked:hover {{ background: {c["accent_hover"]};
        border-color: {c["accent_hover"]}; }}
    QCheckBox::indicator:disabled {{ border-color: {c["frame"]}; background: {c["panel"]}; }}
    QCheckBox::indicator:checked:disabled {{ background: {c["frame"]}; border-color: {c["frame"]}; }}
    QRadioButton {{ background: transparent; color: {c["text"]}; spacing: 8px; font-size: 10.5pt; }}
    QRadioButton::indicator {{ width: 16px; height: 16px;
        border: 1px solid {c["dim"]}; border-radius: 9px; background: {c["input"]}; }}
    QRadioButton::indicator:hover {{ border-color: {c["accent_text"]}; }}
    QRadioButton::indicator:checked {{ background: {c["accent"]}; border-color: {c["accent"]};
        {dot_image} }}
    QRadioButton::indicator:disabled {{ border-color: {c["frame"]}; }}

    QSplitter::handle {{ background: transparent; }}
    QSplitter::handle:horizontal {{ width: 6px; }}
    QSplitter::handle:vertical {{ height: 6px; }}
    QSplitter::handle:hover {{ background: {c["button"]}; }}
    QProgressBar {{ border: none; border-radius: 6px; background: {c["button"]};
        text-align: center; color: {c["text"]}; height: 12px; font-size: 9pt; }}
    QProgressBar::chunk {{ background: {progress_chunk}; border-radius: 6px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {c["button_hover"]}; border-radius: 4px;
        min-height: 28px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {c["button_hover"]}; border-radius: 4px;
        min-width: 28px; }}
    QScrollBar::handle:hover {{ background: {c["line"]}; }}
    QScrollBar::handle:pressed {{ background: {c["accent"]}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    #welcomeCard {{ background: {c["panel"]}; border: 1px solid {c["border"]}; border-radius: 12px; }}
    #welcomeKeys {{ background: transparent; }}
    #welcomeLogo {{ color: {c["accent_text"]}; font-size: 20pt; font-weight: 800;
        letter-spacing: 0.5px; }}
    #welcomeSection {{ color: {c["section_text"]}; font-size: 10pt; font-weight: 600; }}
    QLabel#keyName {{ color: {c["text"]}; font-size: 10.5pt; }}
    /* a key of the keyboard: a thicker edge below, as a real one has */
    QLabel#keyCap {{ color: {c["text"]}; background: {tint("blue", name)};
        border: 1px solid {c["accent_text"]}; border-bottom: 2px solid {c["accent_text"]};
        border-radius: 5px; padding: 1px 7px; font-size: 9.5pt; font-weight: 600; }}
    #welcomeTileSub {{ color: {c["dim"]}; font-size: 9.5pt; background: transparent; padding: 0px; }}
    QLabel#welcomeTileTitle {{ color: {c["text"]}; font-weight: 700; font-size: 10.5pt;
        background: transparent; padding: 0px; }}
    QToolButton#welcomeBadge {{ padding: 0px; border-radius: 10px; }}
    QToolButton#iconButton[flush="true"] {{ padding: 0px; }}
    QPushButton#welcomeTile, QToolButton#welcomeTile {{ background: {c["raised"]};
        color: {c["text"]}; border: 1px solid {c["border"]}; border-radius: 10px; text-align: left; }}
    QPushButton#welcomeTile:hover, QToolButton#welcomeTile:hover {{
        background: {c["button"]}; border-color: {c["accent_text"]}; }}
    QPushButton#welcomeTile:pressed, QToolButton#welcomeTile:pressed {{
        background: {c["sel"]}; }}
    QFrame#deviceControlCard {{ background: {c["panel"]}; border: 1px solid {c["border"]};
        border-radius: 8px; }}
    QFrame#iviPreviewTile {{ background: {c["panel"]}; border: 1px solid {c["border"]};
        border-radius: 8px; }}
    QLabel#deviceControlCardTitle, QLabel#splitPaneTitle {{
        background: transparent; color: {c["section_text"]}; border: none;
        border-bottom: 1px solid {c["border"]}; padding: 8px 10px; font-weight: 700;
    }}
    QWidget#splitWorkspace {{ background: {c["panel"]}; }}
    QFrame#splitPane {{ background: {c["panel"]}; border: none; }}
    QLabel#iviPreviewTitle {{ color: {c["text"]}; font-weight: 600; font-size: 12pt; }}
    QLabel#iviPreviewStatus {{ color: {c["dim"]}; font-size: 9.5pt; }}
    QLabel#settingsPageTitle {{ color: {c["accent_text"]}; font-size: 14pt; font-weight: 600; }}
    QLabel#settingsHint, QLabel#mutedHint {{ color: {c["dim"]}; font-size: 9.5pt; }}
    /* Settings pages scroll inside the dialog: no frame, and the viewport and
       body show the dialog's own fill instead of painting a second slab. */
    QScrollArea#displayWallScroll, QScrollArea#displayWallScroll > QWidget,
    QWidget#displayWallBody {{ background: transparent; border: none; }}
    QScrollArea#dialogScroll, QScrollArea#dialogScroll > QWidget, QWidget#dialogBody,
    QScrollArea#settingsPageScroll, QScrollArea#settingsPageScroll > QWidget,
    QWidget#settingsPageBody {{ background: transparent; border: none; }}
    QLabel#sidebarSection {{
        color: {c["section_text"]}; font-weight: 600; font-size: 10pt;
        padding: 7px 2px 2px 2px; letter-spacing: 1px;
    }}

    /* ---- production shell: app bar, sidebar, page header, toolbars, cards ---- */
    QWidget#appBar {{ background: {c["chrome"]}; border-bottom: 1px solid {c["border"]}; }}
    QLabel#appTitle {{ color: {c["text"]}; font-size: 12pt; font-weight: 600;
        padding: 0 10px 0 4px; }}
    QFrame#barSeparator {{ background: {c["border"]}; min-width: 1px; max-width: 1px;
        margin: 7px 6px; }}
    QToolButton#iconButton {{ background: transparent; border: none; border-radius: 6px;
        padding: 5px; }}
    QToolButton#iconButton:hover {{ background: {c["button_hover"]}; }}
    QToolButton#iconButton:checked {{ background: {c["sel"]}; }}
    QWidget#sidebarPanel {{ background: {c["chrome"]}; }}
    QWidget#sidebarPanel QListWidget {{ background: transparent; border: none; }}
    QLabel#sidebarTitle {{ color: {c["text"]}; font-size: 12pt; font-weight: 600; }}
    QLabel#countBadge {{ background: {c["button"]}; color: {c["dim"]}; border-radius: 8px;
        padding: 1px 7px; font-size: 9pt; font-weight: 700; }}
    QLabel#emptyState {{ color: {c["dim"]}; font-size: 9.5pt; padding: 6px 8px; }}
    QWidget#pageHeader {{ background: {c["win"]}; border-bottom: 1px solid {c["border"]}; }}
    QLabel#pageTitle {{ color: {c["text"]}; font-size: 14pt; font-weight: 600; }}
    QLabel#deviceChip {{ background: {c["panel"]}; color: {c["dim"]}; border: 1px solid {c["border"]};
        border-radius: 9px; padding: 1px 8px; font-size: 9.5pt; }}
    QLabel#statePill {{ background: {c["panel"]}; color: {c["dim"]}; border: 1px solid {c["border"]};
        border-radius: 9px; padding: 1px 9px; font-size: 9.5pt; font-weight: 600; }}
    QLabel#statePill[state="ok"] {{ color: {c["ok_text"]}; }}
    QLabel#statePill[state="warn"] {{ color: {c["warn_text"]}; }}
    QLabel#statePill[state="error"] {{ color: {c["danger_text"]}; }}
    QWidget#pageToolbar {{ background: {c["win"]}; border-bottom: 1px solid {c["border"]}; }}
    /* the bar over a screen that is recorded (gui/record_bar.py) */
    QFrame#recordBar {{ background: {_mix(c["win"], c["danger"], 0.16 if is_light(name) else 0.36)}; border: none;
        border-top: 1px solid {c["danger"]}; border-bottom: 1px solid {c["danger"]}; }}
    QFrame#recordBar QLabel {{ background: transparent; color: {c["text"]}; font-size: 10.5pt; }}
    QFrame#recordBar QLabel#recordDot {{ background: {hue("red", name)}; border-radius: 6px; }}
    QFrame#recordBar QLabel#recordTitle {{ font-weight: 700; }}
    QFrame#recordBar QLabel#recordTime {{ font-weight: 600; }}
    QFrame#recordBar QLabel#recordFile {{ color: {c["dim"]}; }}
    QFrame#recordBar QPushButton#recordStop {{ padding: 4px 12px; }}
    QFrame#card {{ background: {c["panel"]}; border: 1px solid {c["border"]}; border-radius: 8px; }}
    QWidget#cardHeader {{ background: transparent; border-bottom: 1px solid {c["border"]}; }}
    QLabel#cardTitle {{ color: {c["section_text"]}; font-size: 10pt; font-weight: 600; }}
    QFrame#videoWell {{ background: #000; border: 1px solid {c["border"]}; border-radius: 8px; }}
    QWidget#dialogFooter {{ background: {c["chrome"]}; border-top: 1px solid {c["border"]}; }}
    /* A dialog's buttons read as buttons on the footer: an edge round each
       (Cancel's fill all but vanished on the light footer), the action's in
       its own colour; one padding less for the edge, so the height holds. */
    QWidget#dialogFooter QPushButton {{ border: 1px solid {_mix(c["border"], c["frame"], 0.55)};
        padding: 4px 12px; }}
    QWidget#dialogFooter QPushButton:hover {{ border-color: {c["frame"]}; }}
    QWidget#dialogFooter QPushButton[role="ok"] {{ border-color: {c["accent"]}; }}
    QWidget#dialogFooter QPushButton[role="ok"]:hover {{ border-color: {c["accent_hover"]}; }}
    QWidget#dialogFooter QPushButton:disabled {{ border-color: {c["border"]}; }}
    QWidget#dialogHeader {{ background: transparent; }}
    QLabel#dialogTitle {{ color: {c["text"]}; font-size: 14pt; font-weight: 600; }}
    QLabel#dialogLead {{ color: {c["dim"]}; font-size: 10.5pt; }}
    QLabel#dialogSection {{ color: {c["section_text"]}; font-size: 10pt; font-weight: 600; }}
    QLabel#dialogError {{ color: {c["danger_text"]}; font-size: 10.5pt; }}
    QToolBar#ribbon {{ padding: 0 2px; spacing: 2px; border: none;
        border-bottom: 1px solid {c["border"]}; background: {c["ribbon"]}; }}
    QLabel#treeBranchTitle {{ color: {c["section_text"]}; font-size: 10pt; font-weight: 600;
        padding: 0; }}
    QWidget#treeBranchHeader {{ background: transparent; }}
    QWidget#tabCorner {{ background: transparent; }}
    QPushButton[iconOnly="true"] {{ padding: 4px 6px; }}
    #ribbon QToolButton[role="ok"] {{ background: {c["accent"]}; color: {c["on_accent"]};
        font-weight: 700; padding: 3px 11px; }}
    #ribbon QToolButton[role="ok"]:hover {{ background: {c["accent_hover"]}; }}
    QGroupBox#logPanel {{ background: {c["chrome"]}; border: none; border-radius: 0;
        margin-top: 0; padding: 0; }}
    QWidget#sidePanel, QFrame#mirrorView {{ background: {c["panel"]};
        border: 1px solid {c["border"]}; border-radius: 8px; }}
    QWidget#sidePanel QLabel#cardTitle {{ padding: 10px 12px 6px 12px; }}
    QWidget#barSpacer {{ background: transparent; }}
    /* Plain container widgets (exact QWidget, not subclasses) inside a card
       show the card's fill instead of painting a darker page-coloured slab. */
    QFrame#card .QWidget, QFrame#sidePanel .QWidget, QFrame#mirrorView .QWidget,
    QWidget#pageHeader .QWidget, QWidget#pageToolbar .QWidget {{ background: transparent; }}
    QPushButton#terminalFontButton {{ padding: 4px 8px; min-width: 0; }}
    /* Terminal shells are a segmented control, one level below the section tabs. */
    QTabWidget#terminalTabs QTabBar::tab {{
        background: transparent; color: {c["dim"]}; border: 1px solid transparent;
        border-radius: 6px; margin: 6px 2px 4px 2px; padding: 3px 12px; font-size: 9.5pt;
    }}
    QTabWidget#terminalTabs QTabBar::tab:hover {{ background: {c["button"]}; color: {c["text"]}; }}
    QTabWidget#terminalTabs QTabBar::tab:selected {{
        background: {c["raised"]}; color: {c["text"]}; border: 1px solid {c["border"]};
    }}
    QTabWidget#terminalTabs QTabBar::tab:first {{ margin-left: 10px; }}
    QTabBar::close-button {{ {close_image} subcontrol-position: right; border-radius: 4px;
        margin: 2px; padding: 1px; }}
    QTabBar::close-button:hover {{ background: {c["button_hover"]}; }}
    /* Scroll buttons of a tab bar whose headers overflow (a 1366 px screen
       with a device open). The generic button padding left them as blank
       boxes; they are opaque in the tab row's colour, since scrolled headers
       paint underneath them, and carry a chevron. The scroller width covers
       both buttons. */
    QTabBar::scroller {{ width: 44px; }}
    QTabBar QToolButton, QTabBar QToolButton:disabled {{ background: {c["win"]}; border: none;
        border-radius: 0px; padding: 0px; }}
    /* Child combinators: the device section tabs sit inside a main tab page. */
    QTabWidget#mainTabs > QTabBar > QToolButton,
    QTabWidget#mainTabs > QTabBar > QToolButton:disabled {{ background: {c["chrome"]}; }}
    QTabBar QToolButton:hover, QTabWidget#mainTabs > QTabBar > QToolButton:hover {{
        background: {c["button_hover"]}; border-radius: 6px; }}
    QTabBar QToolButton:pressed, QTabWidget#mainTabs > QTabBar > QToolButton:pressed {{
        background: {c["sel"]}; border-radius: 6px; }}
    {scroll_arrow_rules}
    QFrame#sidebarCard {{ background: transparent; border: none; }}
    QToolButton#treeBranch {{ background: transparent; border: none; color: {c["section_text"]};
        font-size: 10pt; font-weight: 600; padding: 3px 2px; text-align: left; }}
    QToolButton#treeBranch:hover {{ color: {c["text"]}; }}
    QWidget#sidebarPanel QListWidget::item {{ padding: 3px 4px; border-radius: 0; }}
    QWidget#sidebarPanel QListWidget::item:selected {{ background: {c["sel"]};
        color: {c["sel_text"]}; border-left: 3px solid {c["accent_text"]}; }}
    QToolButton#railDevice {{ background: transparent; border: none; border-radius: 5px; padding: 2px; }}
    QToolButton#railDevice:hover {{ background: {c["button_hover"]}; }}
    QFrame#sidebarCard QLabel#sidebarSection {{ padding: 0; color: {c["section_text"]};
        font-size: 10pt; }}
    QWidget#sidebarCardHeader {{ background: transparent; border: none;
        border-bottom: 1px solid {c["border"]}; }}
    QWidget#deviceActions {{ background: transparent; }}
    /* As a corner widget the device actions paint their tab row's colour over
       the native tab-bar base line (see apply_to_app), which Fusion still
       draws from the window colour; in split view they stay transparent. */
    QTabWidget#deviceTabs > QWidget#deviceActions {{ background: {c["win"]}; }}
    {_toast_rules(c)}
    {_tone_rules(name)}
    QToolButton#shellSwitch {{ background: transparent; color: {c["dim"]}; border: 1px solid transparent;
        border-radius: 6px; padding: 3px 9px; font-weight: 600; }}
    QToolButton#shellSwitch:hover {{ background: {c["button"]}; color: {c["text"]}; }}
    QToolButton#shellSwitch:checked {{ background: {c["raised"]}; color: {c["text"]};
        border: 1px solid {c["border"]}; }}
    QToolBar#ribbon QToolButton {{ padding: 3px 8px; }}
    /* ---- 1.0.0: the tab row, the session tree, the page bar ---- */
    QWidget#ribbon {{ background: transparent; }}
    QPushButton#sessionsHandle {{ background: {c["button"]}; border-radius: 0; padding: 0;
        border: 1px solid {c["border"]}; border-width: 0 1px; }}
    QPushButton#sessionsHandle:hover {{ background: {c["sel"]}; border-color: {c["accent_text"]}; }}
    QPushButton#sessionsHandle:focus {{ border: 2px solid {c["accent_text"]}; }}
    QPushButton#newButton {{ background: {c["accent"]}; color: {c["on_accent"]}; border: none;
        border-radius: 6px; padding: 0 2px; font-weight: 600; font-size: 10pt;
        min-height: 26px; max-height: 26px; }}
    QPushButton#newButton:hover, QPushButton#newButton:pressed, QPushButton#newButton:open {{
        background: {c["accent_hover"]}; color: {c["on_accent"]}; }}
    QPushButton#newButton:focus {{ border: 1px solid {c["on_accent"]}; }}
    QPushButton#newButton:disabled {{ background: {c["button"]}; color: {c["dim"]}; }}
    QPushButton#newButton::menu-indicator {{ image: none; width: 0; }}
    QLineEdit#quickConnect {{ background: {c["input"]}; border: 1px solid {c["border"]};
        border-radius: 5px; padding: 2px 6px; font-size: 10.5pt; }}
    QLineEdit#quickConnect:focus {{ border: 1px solid {c["accent_text"]}; }}
    QWidget#sidebarPanel, QWidget#sessionTree {{ background: {tree_background(name)}; }}
    QWidget#sidebarPanel {{ border: none; }}
    QWidget#sessionHeader {{ background: {c["chrome"]}; border-bottom: 1px solid {c["border"]}; }}
    QLabel#sessionTitle {{ color: {c["text"]}; font-weight: 700; font-size: 12pt; }}
    /* nothing saved yet: the framed prompt for the first session */
    QFrame#firstSession {{ background: {tint("blue", name)}; border: 2px dashed {c["accent_text"]};
        border-radius: 10px; }}
    QLabel#firstSessionTitle {{ color: {c["text"]}; font-size: 10.5pt; font-weight: 700; }}
    QLabel#firstSessionText {{ color: {c["text"]}; font-size: 9.5pt; }}
    QPushButton#firstSessionButton {{ background: {c["accent"]}; color: {c["on_accent"]};
        border: none; border-radius: 6px; padding: 7px 6px; font-size: 10pt; font-weight: 600; }}
    QPushButton#firstSessionButton:hover {{ background: {c["accent_hover"]}; }}
    QFrame#pageBar {{ background: {c["panel"]}; border: none; border-right: 1px solid {c["border"]}; }}
    QLabel#pageBarCaption {{ color: {c["accent_text"]}; font-size: 10pt; font-weight: 600;
        padding: 0 0 2px 14px; }}
    QFrame#pageBarRule {{ background: {c["border"]}; border: none; }}
    QScrollArea#pageBarScroll, QScrollArea#pageBarScroll > QWidget, QWidget#pageBarList,
    QWidget#pageBarGroup {{ background: transparent; border: none; }}
    QScrollArea#pageBarScroll QScrollBar:vertical {{ width: 6px; margin: 0; }}
    /* a page: a flat row, the open one filled with a bar at its left edge */
    QToolButton#pageButton {{ background: transparent; color: {c["text"]}; border: none;
        border-left: 3px solid transparent; border-radius: 5px; border-top-left-radius: 1px;
        border-bottom-left-radius: 1px; padding: 0 4px 0 0; font-size: 10.5pt; font-weight: 400; }}
    QToolButton#pageButton[icons="true"] {{ padding: 0 3px 0 0; }}
    QToolButton#pageButton:hover, QToolButton#pageButton:focus {{
        background: {c["button_hover"]}; color: {c["text"]}; }}
    QToolButton#pageButton:focus {{ border-left-color: {c["frame"]}; }}
    QToolButton#pageButton:checked {{ background: {tint("blue", name)}; color: {c["text"]};
        border-left-color: {c["accent_text"]}; font-weight: 600; }}
    QToolButton#pageButton:checked:hover, QToolButton#pageButton:checked:focus {{
        background: {tint("blue", name, 0.09)}; }}
    /* sessions side by side: the cells, the one with the keyboard framed */
    QWidget#sessionGrid {{ background: {c["win"]}; }}
    QFrame#gridCell {{ background: {c["panel"]}; border: 1px solid {_mix(c["border"], c["frame"], 0.2)};
        border-radius: 5px; padding: 1px; }}
    QFrame#gridCell[active="true"] {{ border: 2px solid {c["accent"]}; padding: 0; }}
    QWidget#gridCellHead {{ background: {c["chrome"]}; border: none; border-radius: 3px; }}
    QToolButton#gridCellButton {{ background: transparent; border: 1px solid transparent;
        border-radius: 5px; padding: 0; }}
    QToolButton#gridCellButton[on="true"] {{ background: {tint("blue", name)}; }}
    QToolButton#gridCellButton:hover, QToolButton#gridCellButton:focus {{
        background: {c["button_hover"]}; border-color: {c["accent_text"]}; }}
    QFrame#pageRow {{ background: {c["panel"]}; border: none; border-bottom: 1px solid {c["border"]}; }}
    QToolButton#pageRowButton {{ background: transparent; border: 1px solid transparent;
        border-radius: 5px; padding: 0; }}
    QToolButton#pageRowButton:checked {{ background: {tint("blue", name)}; }}
    QToolButton#pageRowButton:hover, QToolButton#pageRowButton:focus {{
        background: {c["button_hover"]}; border-color: {c["frame"]}; }}
    QToolButton#pageRowButton:checked:hover, QToolButton#pageRowButton:checked:focus {{
        background: {tint("blue", name, 0.09)}; border-color: {c["accent_text"]}; }}
    /* an action: a round, outlined button (its radius is half its height) */
    QToolButton#actionButton {{ background: {c["button"]}; color: {c["text"]};
        border: 1px solid {_mix(c["border"], c["frame"], 0.45)}; padding: 0 4px 0 3px; font-size: 10.5pt; font-weight: 400; }}
    QToolButton#actionButton[icons="true"] {{ padding: 0; }}
    QToolButton#actionButton[round="16"] {{ border-radius: 16px; }}
    QToolButton#actionButton[round="15"] {{ border-radius: 15px; }}
    QToolButton#actionButton[round="13"] {{ border-radius: 13px; }}
    QToolButton#actionButton[round="11"] {{ border-radius: 11px; }}
    QToolButton#actionButton:hover, QToolButton#actionButton:focus {{
        background: {c["button_hover"]}; border-color: {c["accent_text"]}; }}
    QToolButton#actionButton:pressed {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    QToolButton#actionButton:disabled {{ background: transparent; color: {c["dim"]};
        border-color: {c["border"]}; }}
    QToolButton#actionButton[role="ok"] {{ background: {c["accent"]}; color: {c["on_accent"]};
        border-color: {c["accent"]}; font-weight: 600; }}
    QToolButton#actionButton[role="ok"]:hover, QToolButton#actionButton[role="ok"]:focus {{
        background: {c["accent_hover"]}; border-color: {c["text"]}; }}
    QToolButton#actionButton[role="ok"]:pressed {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    /* Screenshot, Record and Maximize above the device's screen */
    QToolButton#screenAction {{ background: {c["button"]}; color: {c["text"]}; padding: 5px; }}
    QToolButton#screenAction:hover {{ background: {c["button_hover"]}; }}
    QToolButton#screenAction:checked {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    /* the heading of a group of rows in a menu */
    QLabel#menuHeading {{ color: {c["accent_text"]}; font-size: 9.5pt; font-weight: 600;
        padding: 6px 12px 2px 12px; background: transparent; }}
    /* the one-click commands above the Android terminal */
    QWidget#quickRow {{ background: {c["panel"]}; border-bottom: 1px solid {c["border"]}; }}
    QLabel#quickTitle {{ color: {c["accent_text"]}; font-size: 10pt; font-weight: 600; }}
    QToolButton#quickCommand {{ background: {c["button"]}; color: {c["text"]};
        border: 1px solid {c["border"]}; border-radius: 5px; padding: 1px 9px; font-size: 9.5pt;
        font-weight: 400; }}
    QToolButton#quickCommand:hover, QToolButton#quickCommand:focus {{
        background: {c["button_hover"]}; border-color: {c["accent_text"]}; }}
    QToolButton#quickCommand:pressed {{ background: {c["sel"]}; color: {c["sel_text"]}; }}
    /* Compact (View > Layout): slimmer rows */
    QMenuBar[compact="true"] {{ padding: 0 4px; }}
    QMenuBar[compact="true"]::item {{ padding: 3px 8px; }}
    QStatusBar[compact="true"] {{ font-size: 9pt; }}
    QTabWidget#mainTabs[compact="true"] QTabBar::tab {{ padding: 2px 9px; }}
    QTabWidget#mainTabs[compact="true"] QPushButton#newButton {{
        min-height: 22px; max-height: 22px; }}
    /* The ribbon theme toggle is a split button: the icon switches light/dark,
       the arrow lists every theme. Other menu buttons hide their arrow. */
    QToolBar#ribbon QToolButton#themeToggle {{ padding-right: 18px; }}
    QToolButton#themeToggle::menu-button {{ border: none; width: 16px;
        border-top-right-radius: 6px; border-bottom-right-radius: 6px; }}
    QToolButton#themeToggle::menu-button:hover {{ background: {c["button_hover"]}; }}
    QToolButton#themeToggle::menu-arrow {{ {arrow_image} width: 10px; height: 7px; }}

    /* ---- page details that used to be widget-level stylesheets ----
       Qt keeps a separate style engine for every widget with its own
       stylesheet (and its whole subtree) and rebuilds each one on a theme
       switch, so page styling lives here, keyed by object name or property. */
    /* Device controls: geometry only; fills come from the tone rules. */
    QToolButton#ctlNav {{ border-radius: 14px; padding: 4px; }}
    QToolButton#ctlTile {{ border-radius: 10px; padding: 6px 2px 5px 2px; font-size: 9.5pt; }}
    QToolButton#ctlKey {{ border-radius: 8px; padding: 4px 8px; }}
    QToolButton#ctlMedia {{ border-radius: 10px; padding: 4px; }}
    QToolButton#ctlSeg {{ border-radius: 7px; padding: 2px 6px; font-size: 9.5pt; }}
    QToolButton#ctlAction {{ border-radius: 8px; padding: 4px 10px; }}
    /* Section titles align with their buttons. Same specificity as the
       #sidePanel caption rule above, so this one must stay after it. */
    QWidget#controlsPanel QLabel#cardTitle {{ padding: 0px; }}
    /* Screen options popover: the menu's raised surface, fields included. */
    QWidget#screenOptions {{ background: {c["raised"]}; }}
    QScrollArea#screenOptionsScroll, QScrollArea#screenOptionsScroll > QWidget,
    QScrollArea#sessionTreeScroll, QScrollArea#sessionTreeScroll > QWidget
        {{ background: transparent; border: none; }}
    QWidget#screenOptions QComboBox {{ background: {c["raised"]}; }}
    QWidget#screenOptions QLabel#mutedHint {{ padding-left: 22px; }}
    QLabel#screenOptionsTitle {{ color: {c["accent_text"]}; font-weight: 600; font-size: 12pt; }}
    QLabel#screenOptionsSection {{ color: {c["accent_text"]}; font-weight: 600; font-size: 10pt;
        letter-spacing: 1px; padding-top: 10px; }}
    QLabel#iviPreviewImage {{ background: #000; border-radius: 4px; }}
    QStackedWidget#phoneStack {{ background: transparent; }}
    QLineEdit#phoneNumber {{ font-size: 16pt; font-weight: 600; padding: 6px 10px; }}
    QToolButton#paneTitle {{ padding: 2px 4px 2px 0px; font-weight: 700; }}
    QPushButton#paneOp {{ padding: 4px 6px; }}
    QPlainTextEdit#logcatView {{ background: {TERM_BG}; border: none; }}
    /* Its scroll bars and their (plain QWidget) containers too, or the bars'
       2px margins show the page colour around the terminal-dark tracks. */
    QPlainTextEdit#logcatView QScrollBar, QPlainTextEdit#logcatView .QWidget {{
        background: {TERM_BG}; }}
    QLabel#logcatEmptyHint {{ color: {LOG_TIMESTAMP}; font-size: 11pt; }}
    QPlainTextEdit#logBox {{ {_LOG_BOX_DECL} }}
    QLineEdit[invalid="true"] {{ color: {c["danger_text"]}; }}
    """


_GLYPH_ENGINE = None


def _glyph_engine_class():
    """Build (once) the QIconEngine that draws a glyph in the live theme colour."""
    global _GLYPH_ENGINE
    if _GLYPH_ENGINE is not None:
        return _GLYPH_ENGINE
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QIcon, QIconEngine, QPainter, QPixmap

    class _GlyphIconEngine(QIconEngine):
        def __init__(self, glyph, color=None):
            super().__init__()
            self.glyph = glyph
            self.color = color

        def paint(self, painter, rect, mode, state):
            tokens = palette()
            colour = self.color or (tokens["frame"] if mode == QIcon.Disabled else tokens["dim"])
            # Segoe UI Symbol carries monochrome versions of most emoji, so the
            # pen colour applies instead of the colour-emoji font's own palette.
            font = QFont("Segoe UI Symbol")
            font.setPixelSize(max(8, int(min(rect.width(), rect.height()) * 0.9)))
            painter.save()
            painter.setRenderHint(QPainter.TextAntialiasing)
            painter.setPen(QColor(colour))
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignCenter, self.glyph)
            painter.restore()

        def pixmap(self, size, mode, state):
            pm = QPixmap(size)
            pm.fill(Qt.transparent)
            painter = QPainter(pm)
            self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
            painter.end()
            return pm

        def clone(self):
            return _GlyphIconEngine(self.glyph, self.color)

    _GLYPH_ENGINE = _GlyphIconEngine
    return _GLYPH_ENGINE


def emoji_icon(ch: str, color: str | None = None):
    """A monochrome glyph icon for toolbars, menus and tabs.

    Without *color* the glyph is painted in the active theme's icon colour each
    time it is drawn, so a live theme switch restyles every icon; pass *color*
    for a fixed semantic tint (for example ``DANGER``). Multicolour emoji made
    the chrome look like a toy, so emoji are drawn as single-colour glyphs.
    """
    from PySide6.QtGui import QIcon

    return QIcon(_glyph_engine_class()(ch, color))

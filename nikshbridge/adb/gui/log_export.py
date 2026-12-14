"""Save a log in the format the user picks, with the colours its view shows.

Six formats (``FORMATS``): plain text (``.txt``), a log (``.log``, plain
text too), coloured HTML (``.html``: opens in any browser looking like the
view, on its dark background), ANSI colour text (``.ansi``: the colours as
a terminal's escape codes, for a terminal or ``less -R``), RTF (``.rtf``:
colours in Word and WordPad, on white paper) and zipped HTML (``.zip``
holding the ``.html``; Windows opens a zip by itself).  The setting
``save_format`` picks the one a save dialog offers first (Coloured HTML
unless it says otherwise).

Every writer takes a log's lines as ``(runs, line break)``: *runs* are
``(text, style)`` pieces, *style* ``(foreground, background, bold)`` with
colours as ``"#rrggbb"`` (None: the view's own), or None for the view's
default look (see ``shell_colors.Style``).  The line break is the line's own
(``""`` for a last line that never ended).  Lines are written as they come,
so a history of a million lines is never held in memory, let alone twice:
HTML and RTF, whose colour table comes first, write their body to a
temporary file (in memory while it is small) and copy it in after the
table.  Without its colours every format holds exactly the plain text.

Pure Python: Qt is only imported to ask where to save (:func:`save_log`).
"""

from __future__ import annotations

import html
import io
import os
import shutil
import tempfile
import time
import zipfile

from ..config import replace_file

FORMATS = ("txt", "log", "html", "ansi", "rtf", "zip")
DEFAULT_FORMAT = "html"
EXTENSIONS = {"txt": ".txt", "log": ".log", "html": ".html", "ansi": ".ansi", "rtf": ".rtf",
              "zip": ".zip"}
# What the save dialog and Settings call each format.
LABELS = {
    "txt": "Plain text",
    "log": "Log, plain text",
    "html": "Coloured HTML",
    "ansi": "ANSI colour text",
    "rtf": "RTF with colours, for Word and WordPad",
    "zip": "Zipped coloured HTML",
}
_BY_EXTENSION = dict({ext: fmt for fmt, ext in EXTENSIONS.items()}, **{".htm": "html", ".ans": "ansi"})

# The body of an HTML or RTF file stays in memory up to this size, then goes
# to a temporary file until the colour table is written.
_SPOOL_MAX = 16 * 1024 * 1024
_FLUSH_LINES = 256  # lines gathered before one write


def default_format() -> str:
    """The format the save dialog offers first: the ``save_format`` setting."""
    try:
        from . import settings as settings_mod

        fmt = settings_mod.get("save_format") or DEFAULT_FORMAT
    except Exception:
        fmt = DEFAULT_FORMAT
    return fmt if fmt in FORMATS else DEFAULT_FORMAT


def file_filter(first: str = None) -> str:
    """The save dialog's file types, *first* (the default format) first."""
    first = first if first in FORMATS else default_format()
    order = [first] + [fmt for fmt in FORMATS if fmt != first]
    return ";;".join(f"{LABELS[fmt]} (*{EXTENSIONS[fmt]})" for fmt in order)


def format_for_path(path: str) -> str:
    """The format a file named *path* is written in: its extension's (the
    save dialog makes the extension follow the type picked), plain text for
    an extension of no format."""
    return _BY_EXTENSION.get(os.path.splitext(path)[1].lower(), "log")


class Page:
    """How a view looks, for the formats that show it: its text and
    background colours, its font (family, points), and the SGR codes of the
    colours that are one of a terminal's 16 (``{"#rrggbb": 34}``), which ANSI
    text writes as those codes rather than as true colour."""

    def __init__(self, fg: str, bg: str, font: str = "Consolas", size: int = 10,
                 ansi_fg=None, ansi_bg=None):
        self.fg = fg
        self.bg = bg
        self.font = font or "Consolas"
        self.size = max(4, int(size or 10))
        self.ansi_fg = {colour.lower(): code for colour, code in (ansi_fg or {}).items()}
        self.ansi_bg = {colour.lower(): code for colour, code in (ansi_bg or {}).items()}


def plain_lines(lines):
    """``(runs, line break)`` for plain *lines* that come with their breaks."""
    for line in lines:
        if line.endswith("\n"):
            eol = "\r\n" if line.endswith("\r\n") else "\n"
            yield [(line[:-len(eol)], None)], eol
        else:
            yield [(line, None)], ""


def _compact(runs):
    """*runs* without empty pieces, neighbours of one look joined; blanks
    between two pieces of one look without a background join them too (a
    prompt's ``/`` and ``$``), as the blanks look the same either way."""
    out = []
    for text, style in runs:
        if not text:
            continue
        if out:
            last_text, last_style = out[-1]
            if last_style == style:
                out[-1] = (last_text + text, style)
                continue
            if (style is not None and style[1] is None and last_style is None
                    and len(out) >= 2 and out[-2][1] == style and not last_text.strip()):
                out.pop()
                out[-1] = (out[-1][0] + last_text + text, style)
                continue
        out.append((text, style))
    return out


# ------------------------------------------------------------------- plain
def write_plain(items, out) -> None:
    """The text alone (``.txt`` and ``.log``)."""
    buf = []
    for runs, eol in items:
        buf.append("".join(text for text, _style in runs) + eol)
        if len(buf) >= _FLUSH_LINES:
            out.write("".join(buf))
            buf.clear()
    out.write("".join(buf))


# -------------------------------------------------------------------- HTML
def _class_name(index: int) -> str:
    """``a`` … ``z``, ``aa`` …: a short class name for the *index*-th look."""
    name = ""
    index += 1
    while index:
        index, digit = divmod(index - 1, 26)
        name = chr(97 + digit) + name
    return name


def _css(style) -> str:
    fg, bg, bold = style
    rules = []
    if fg:
        rules.append(f"color:{fg}")
    if bg:
        rules.append(f"background-color:{bg}")
    if bold:
        rules.append("font-weight:bold")
    return ";".join(rules)


def _css_font(font: str) -> str:
    families = [font, "Cascadia Code", "Consolas", "DejaVu Sans Mono", "Menlo"]
    seen, out = set(), []
    for family in families:
        if family and family.lower() not in seen:
            seen.add(family.lower())
            out.append("'" + family.replace("\\", "").replace("'", "") + "'")
    return ",".join(out + ["monospace"])


def write_html(items, out, page: Page, title: str = "Log") -> None:
    """One ``<pre>`` on the view's background in its font; a coloured piece
    is a ``<span>`` with a short class, every look's class in one small
    ``<style>`` block; the default look has none."""
    classes = {}
    escape = html.escape
    with tempfile.SpooledTemporaryFile(_SPOOL_MAX, "w+", encoding="utf-8", newline="") as body:
        buf = []
        for runs, eol in items:
            parts = []
            for text, style in _compact(runs):
                if "&" in text or "<" in text or ">" in text:
                    text = escape(text, quote=False)
                if style is None:
                    parts.append(text)
                    continue
                name = classes.get(style)
                if name is None:
                    name = classes[style] = _class_name(len(classes))
                parts.append(f"<span class={name}>{text}</span>")
            if eol:
                parts.append("\n")
            buf.append("".join(parts))
            if len(buf) >= _FLUSH_LINES:
                body.write("".join(buf))
                buf.clear()
        body.write("".join(buf))
        rules = "".join(f".{name}{{{_css(style)}}}\n" for style, name in classes.items())
        out.write(
            "<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
            f"<title>{escape(title)}</title>\n<style>\n"
            f"body{{margin:0;background-color:{page.bg}}}\n"
            f"pre{{margin:0;padding:8px 12px;color:{page.fg};background-color:{page.bg};"
            f"font-family:{_css_font(page.font)};font-size:{page.size}pt;line-height:1.25}}\n"
            f"{rules}</style></head><body><pre>\n"
        )
        body.seek(0)
        shutil.copyfileobj(body, out, 1024 * 1024)
    out.write("</pre></body></html>\n")


# -------------------------------------------------------------------- ANSI
def _sgr_colour(colour: str, codes: dict, base: int) -> str:
    code = codes.get(colour.lower())
    if code is not None:
        return str(code)
    return "%d;2;%d;%d;%d" % (base, int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16))


def write_ansi(items, out, page: Page) -> None:
    """The text with SGR codes: a coloured piece starts with its colours and
    ends with a reset, the rest is in the viewer's own colours.  One of the
    terminal's 16 colours is written as its code, any other as true colour."""
    codes = {}
    buf = []
    for runs, eol in items:
        parts = []
        for text, style in _compact(runs):
            if style is None:
                parts.append(text)
                continue
            code = codes.get(style)
            if code is None:
                fg, bg, bold = style
                params = (["1"] if bold else []) + (
                    [_sgr_colour(fg, page.ansi_fg, 38)] if fg else []) + (
                    [_sgr_colour(bg, page.ansi_bg, 48)] if bg else [])
                code = codes[style] = "\x1b[" + ";".join(params) + "m"
            parts.append(code + text + "\x1b[0m")
        buf.append("".join(parts) + eol)
        if len(buf) >= _FLUSH_LINES:
            out.write("".join(buf))
            buf.clear()
    out.write("".join(buf))


# --------------------------------------------------------------------- RTF
# Text without a colour of its own, on white paper.
PAPER_TEXT = "#202124"


def _luminance(colour: str) -> float:
    def channel(value):
        value /= 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def on_paper(colour: str) -> str:
    """*colour*, darkened as little as it takes to read on white paper (a
    contrast of 4.5:1): the views' colours are made for a dark background."""
    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    scale = 1.0
    while scale > 0:
        shade = "#%02x%02x%02x" % (int(red * scale), int(green * scale), int(blue * scale))
        if 1.05 / (_luminance(shade) + 0.05) >= 4.5:
            return shade
        scale -= 0.05
    return "#000000"


def _rtf_text(text: str) -> str:
    if "\\" in text or "{" in text or "}" in text:
        text = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    if "\t" in text:
        text = text.replace("\t", "\\tab ")
    if text.isascii():
        return text
    out = []
    for ch in text:
        code = ord(ch)
        if code < 128:
            out.append(ch)
        elif code < 0x10000:
            out.append("\\u%d?" % (code - 0x10000 if code >= 0x8000 else code))
        else:
            code -= 0x10000
            for unit in (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)):
                out.append("\\u%d?" % (unit - 0x10000))
    return "".join(out)


def write_rtf(items, out, page: Page) -> None:
    """A document in the view's font on white paper: the text in a dark
    grey, each colour darkened until it reads on white (:func:`on_paper`), a
    piece with a background of its own in its own colours.  One paragraph
    per line."""
    colours = {PAPER_TEXT: 1}
    controls = {}

    def index(colour):
        number = colours.get(colour)
        if number is None:
            number = colours[colour] = len(colours) + 1
        return number

    with tempfile.SpooledTemporaryFile(_SPOOL_MAX, "w+", encoding="ascii", newline="") as body:
        buf = []
        for runs, eol in items:
            parts = []
            for text, style in _compact(runs):
                text = _rtf_text(text)
                if style is None:
                    parts.append(text)
                    continue
                control = controls.get(style)
                if control is None:
                    fg, bg, bold = style
                    words = ["\\b"] if bold else []
                    if bg:
                        number = index(bg.lower())
                        words.append(f"\\chshdng10000\\chcbpat{number}\\highlight{number}")
                        if fg:
                            words.append(f"\\cf{index(fg.lower())}")
                    elif fg:
                        words.append(f"\\cf{index(on_paper(fg))}")
                    control = controls[style] = "{" + "".join(words) + " "
                parts.append(control + text + "}")
            if eol:
                parts.append("\\par\n")
            buf.append("".join(parts))
            if len(buf) >= _FLUSH_LINES:
                body.write("".join(buf))
                buf.clear()
        body.write("".join(buf))
        table = "".join(
            "\\red%d\\green%d\\blue%d;" % tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
            for colour in colours
        )
        font = page.font.replace("\\", "").replace("{", "").replace("}", "").replace(";", "")
        out.write(
            "{\\rtf1\\ansi\\ansicpg1252\\deff0\\uc1"
            f"{{\\fonttbl{{\\f0\\fmodern\\fcharset0 {font};}}}}\n"
            f"{{\\colortbl;{table}}}\n"
            f"\\viewkind4\\pard\\plain\\f0\\fs{page.size * 2}\\cf1\n"
        )
        body.seek(0)
        shutil.copyfileobj(body, out, 1024 * 1024)
    out.write("}\n")


# --------------------------------------------------------------------- zip
def write_zip(items, path: str, page: Page, title: str = "Log", name: str = "") -> None:
    """A zip holding the coloured HTML, named as the zip is (or *name*),
    deflated."""
    inner = zipfile.ZipInfo(name or os.path.splitext(os.path.basename(path))[0] + ".html",
                            time.localtime()[:6])
    inner.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        with archive.open(inner, "w", force_zip64=True) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8", newline="")
            write_html(items, text, page, title)
            text.flush()
            text.detach()


def export(path: str, fmt: str, items, page: Page, *, newline: str = "") -> None:
    """Write *items* (see the module docstring) to *path* as *fmt*.  A plain
    format writes its line breaks as *newline* says (``open``'s meaning:
    ``""`` as they are, None as the system's)."""
    title = os.path.splitext(os.path.basename(path))[0] or "Log"
    # Written beside it first and put in its place once complete: a save that
    # fails part way (the history could not be read, the disk is full) leaves
    # the file it would have replaced as it was.  The file was opened first,
    # so a failed save over an existing log left it empty.
    handle, part = tempfile.mkstemp(prefix=".~" + os.path.basename(path) + ".", suffix=".part",
                                    dir=os.path.dirname(os.path.abspath(path)))
    os.close(handle)
    try:
        if fmt == "zip":
            write_zip(items, part, page, title, name=title + ".html")
        elif fmt == "html":
            with open(part, "w", encoding="utf-8", newline="") as out:
                write_html(items, out, page, title)
        elif fmt == "ansi":
            with open(part, "w", encoding="utf-8", newline="") as out:
                write_ansi(items, out, page)
        elif fmt == "rtf":
            with open(part, "w", encoding="ascii", newline="") as out:
                write_rtf(items, out, page)
        else:
            with open(part, "w", encoding="utf-8", newline=newline) as out:
                write_plain(items, out)
        if os.name != "nt":  # (a temporary file is private: the log is not)
            if os.path.exists(path):
                shutil.copymode(path, part)
            else:
                os.chmod(part, 0o644)
        replace_file(part, path)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def save_log(parent, title: str, base_name: str, write, *, what: str = "log", on_saved=None):
    """The one "Save log…" flow for every log: ask where, in which format,
    then write it off the UI thread (see ``fileutil.save_output``).

    The dialog lists the six formats with the default one first, and a name
    ending in its extension; the extension follows the type picked, and the
    file is written in the format its extension names.  *write(path, fmt)*
    does the writing on a worker: take whatever it needs from widgets
    before.  Returns the chosen path ('' if cancelled)."""
    from . import fileutil

    fmt = default_format()
    return fileutil.save_output(
        parent, title, base_name + EXTENSIONS[fmt], lambda path: write(path, format_for_path(path)),
        what=what, file_filter=file_filter(fmt), suffix=EXTENSIONS[fmt], on_saved=on_saved,
    )

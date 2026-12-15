"""The GUI's command-line options (no Qt in here).

Shared by ``nikshbridge-gui`` / ``python -m nikshbridge`` / the bundled exe, by
``shellcentral gui`` (cli.py), and by :mod:`shellcentral.embed_client`, which builds the
command line for an application that embeds NikShBridge. One definition, so the
three can never disagree.

Without options it is the desktop app. ``--embed`` and/or ``--control`` make it
a guest of another application (any UI toolkit); EMBEDDING.md has the details.
"""

from __future__ import annotations

import argparse
from typing import List, Optional, Sequence

# what --hide accepts: the parts around the tabs (NikShBridgeWidget's options)
PARTS = ("menu_bar", "ribbon", "sidebar", "log_dock", "status_bar", "home",
         "settings_entry", "toasts")
CONTROLS = ("stdio",)
# how the window lives in the host's: a child window of it, or a window of its own
# that the host's top-level window owns, kept over it (control.py)
HOSTINGS = ("child", "owned")
LAYOUTS = ("standard", "compact")       # View > Layout
# NikShBridge's own body text is 10.5 pt; its rows have room for these sizes
FONT_SIZES = (8.0, 12.0)
_FONT_NAME_LIMIT = 64


def window_handle(text: str) -> int:
    """A native window handle: decimal, or hexadecimal with 0x."""
    try:
        value = int(text, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"not a window handle: {text!r} (decimal, or hex like 0x1A2B)") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("a window handle is a positive number")
    return value


def font_family(text: str) -> str:
    """The name of a font for NikShBridge's own text. One this PC does not have
    is replaced by the system; a name that cannot be one is refused."""
    name = text.strip()
    if not name or len(name) > _FONT_NAME_LIMIT \
            or not all(c.isalnum() or c in " -_.&+@" for c in name):
        raise argparse.ArgumentTypeError(f"not a font name: {text!r}")
    return name


def font_size(text) -> float:
    """A size in points for NikShBridge's body text."""
    try:
        size = float(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"not a font size: {text!r} (points)") from None
    low, high = FONT_SIZES
    if not low <= size <= high:          # (NaN is refused here too)
        raise argparse.ArgumentTypeError(f"a font size is from {low:g} to {high:g} points")
    return size


def part_list(text: str) -> List[str]:
    parts = [p.strip().replace("-", "_") for p in text.split(",") if p.strip()]
    unknown = [p for p in parts if p not in PARTS]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown part(s) {', '.join(unknown)}; choose from {', '.join(PARTS)}")
    return parts


def add_gui_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group(
        "hosting", "Run inside another application (any UI toolkit). The other "
                   "options need --embed or --control.")
    group.add_argument("--embed", metavar="WINDOW", type=window_handle,
                       help="native handle of the window to live in (HWND on "
                            "Windows, X11 window id on Linux); NikShBridge fills it")
    group.add_argument("--hosting", choices=HOSTINGS,
                       help="how it lives there: child (a child window of it, the "
                            "default) or owned (a window of its own kept exactly "
                            "over it; Windows). Needs --embed")
    group.add_argument("--frameless", action="store_true",
                       help="without --embed: a window without a frame or a taskbar "
                            "button, hidden until the host places and shows it. "
                            "Needs --control")
    group.add_argument("--control", choices=CONTROLS,
                       help="take commands and send events as JSON lines on "
                            "stdin / stdout")
    group.add_argument("--hide", metavar="PARTS", type=part_list, default=[],
                       help="comma-separated parts not to show: " + ", ".join(PARTS))
    group.add_argument("--theme", metavar="NAME",
                       help="a theme name, or 'inherit' (no NikShBridge styling)")
    group.add_argument("--layout", choices=LAYOUTS,
                       help="View > Layout for this run; the saved choice stays")
    group.add_argument("--font-family", metavar="NAME", type=font_family,
                       help="the font of NikShBridge's own text for this run (the "
                            "terminals keep theirs)")
    group.add_argument("--font-size", metavar="POINTS", type=font_size,
                       help=f"the size of that text, {FONT_SIZES[0]:g} to "
                            f"{FONT_SIZES[1]:g} points, for this run")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nikshbridge-gui", description="The NikShBridge desktop app.")
    add_gui_options(parser)
    return parser


def parse(argv: Optional[Sequence[str]]):
    """Parse the GUI's options. Unknown arguments are left for Qt (-platform …)."""
    parser = build_parser()
    args, rest = parser.parse_known_args(list(argv or ()))
    validate(parser, args)
    args.qt_args = rest
    return args


def validate(parser: argparse.ArgumentParser, args) -> None:
    if not is_hosted(args):
        if args.hide or args.theme:
            parser.error("--hide and --theme need --embed or --control")
        if args.layout or args.font_family or args.font_size:
            parser.error("--layout, --font-family and --font-size need --embed "
                         "or --control")
    if args.hosting and not args.embed:
        parser.error("--hosting needs --embed")
    if args.frameless and (args.embed or not args.control):
        parser.error("--frameless needs --control, and no --embed")
    if args.theme:
        # here, not when the window is built: by then a hosted run has claimed
        # stdio, and the error would reach the host as a dead process
        from .theme import THEME_NAMES, resolve_name     # no Qt in there either
        if args.theme != "inherit" and resolve_name(args.theme, None) is None:
            parser.error(f"--theme: unknown theme {args.theme!r}; one of "
                         f"{', '.join(THEME_NAMES)} or inherit")


def is_hosted(args) -> bool:
    return bool(getattr(args, "embed", None) or getattr(args, "control", None))


def to_argv(args) -> List[str]:
    """The options back as a command line (``shellcentral gui …`` -> the GUI)."""
    out: List[str] = []
    if getattr(args, "embed", None):
        out += ["--embed", str(args.embed)]
    if getattr(args, "hosting", None):
        out += ["--hosting", args.hosting]
    if getattr(args, "frameless", None):
        out += ["--frameless"]
    if getattr(args, "control", None):
        out += ["--control", args.control]
    if getattr(args, "hide", None):
        out += ["--hide", ",".join(args.hide)]
    if getattr(args, "theme", None):
        out += ["--theme", args.theme]
    if getattr(args, "layout", None):
        out += ["--layout", args.layout]
    if getattr(args, "font_family", None):
        out += ["--font-family", args.font_family]
    if getattr(args, "font_size", None):
        out += ["--font-size", f"{args.font_size:g}"]
    return out

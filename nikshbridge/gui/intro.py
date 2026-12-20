"""The intro NikShBridge writes into a terminal when its tab opens: exactly three
lines, a frame with NikShBridge's name and version in its top edge, the session as
coloured chips inside it, and what NikShBridge is in its bottom edge::

    ┌──────── • NikShBridge 1.0.0 • ────────┐
    │ SSH session  target-ecu  myuser@10.0.0.12:22  Linux │
    └───── One toolkit for shells & hardware ─────┘

Nothing is sent to the target; Save all output keeps it as plain text. In a
terminal narrower than the frame the chips on the right are left out (the
details first, then the address), so it stays three lines.
"""

from __future__ import annotations

from .. import __version__
from . import glyphs

GREY = "#3a3f47"          # the fill of an address chip
_FRAME = "#5c6370"
_TITLE = "#74dbe6"
_BOTTOM = "#8a8a8a"
BOTTOM = "One toolkit for shells & hardware"


def _rgb(color: str) -> str:
    color = color.lstrip("#")
    return ";".join(str(int(color[i:i + 2], 16)) for i in (0, 2, 4))


def _fg(color):
    return f"\x1b[38;2;{_rgb(color)}m"


def _bg(color):
    return f"\x1b[48;2;{_rgb(color)}m"


RESET = "\x1b[0m"
BOLD = "\x1b[1m"


def fill(tone: str) -> str:
    """A chip's fill for colour *tone*: the tone's deep shade (white text
    reads on it); "grey" for an address."""
    if tone == "grey":
        return GREY
    return glyphs._HUES.get(tone, glyphs._HUES["teal"])[1]


def build(chips, columns: int, title: str = None, bottom: str = BOTTOM) -> str:
    """The intro's three lines (CR LF after each) for a terminal *columns* wide.
    *chips*: ``[(text, tone, bold)]``, the most important first: the kind and
    the name stay, the others are left out from the right when it is narrow."""
    title = title or f"• NikShBridge {__version__} •"
    chips = [(str(text), tone, bold) for text, tone, bold in chips if text]
    columns = max(20, int(columns or 80))

    def width_of(some):
        chips_width = sum(len(text) + 2 for text, _t, _b in some)
        return max(chips_width, len(title) + 8, len(bottom) + 8) + 4

    while len(chips) > 2 and width_of(chips) > columns:
        chips.pop()
    if width_of(chips) > columns:                # still too wide: shorten the name
        room = columns - 4 - sum(len(t) + 2 for t, _o, _b in chips[:1]) - 2
        if len(chips) > 1 and room > 4:
            text, tone, bold = chips[1]
            chips[1] = (text[:room - 1] + "…" if len(text) > room else text, tone, bold)
    chips_width = sum(len(text) + 2 for text, _t, _b in chips)
    inner = max(chips_width, len(title) + 8, len(bottom) + 8)
    if inner + 4 > columns:                      # a very narrow terminal: one plain line
        plain = " ".join(text for text, _t, _b in chips)
        return f"{_fg(_TITLE)}{BOLD}{title}{RESET} {plain[:max(0, columns - len(title) - 2)]}\r\n"
    width = inner + 2                            # one space inside each edge

    def edge(label, color, bold, left_corner, right_corner):
        left = (width - len(label) - 2) // 2
        right = width - len(label) - 2 - left
        return (f"{_fg(_FRAME)}{left_corner}{'─' * left} {RESET}"
                f"{_fg(color)}{BOLD if bold else ''}{label}{RESET}"
                f"{_fg(_FRAME)} {'─' * right}{right_corner}{RESET}")

    middle = f"{_fg(_FRAME)}│ {RESET}"
    for text, tone, bold in chips:
        back = fill(tone)
        fore = "#dfe5ec" if tone == "grey" else "#ffffff"
        middle += f"{_bg(back)}{_fg(fore)}{BOLD if bold else ''} {text} {RESET}"
    middle += f"{' ' * (inner - chips_width)}{_fg(_FRAME)} │{RESET}"
    return "\r\n".join((edge(title, _TITLE, True, "┌", "┐"), middle,
                        edge(bottom, _BOTTOM, False, "└", "┘"))) + "\r\n"


def ssh_chips(session: dict, os_name: str = "") -> list:
    """The chips of an SSH session: kind, name, user@host:port, OS, jump host."""
    s = session or {}
    host = s.get("host") or ""
    user = s.get("user") or ""
    address = f"{user}@{host}:{s.get('port', 22)}" if user else f"{host}:{s.get('port', 22)}"
    chips = [("SSH session", "green", True), (s.get("name") or host or "session", "purple", True),
             (address, "grey", False)]
    if os_name:
        chips.append((os_name, "teal", False))
    if s.get("use_jump") and s.get("jhost"):
        chips.append((f"via {s.get('jhost')}", "amber", False))
    return chips


def serial_chips(session: dict, device: str, baud, via_ssh: bool, adapter: str = "") -> list:
    """The chips of a serial session: kind, name, port and speed, and the
    machine it is on (over SSH) or the USB adapter's name (on this PC)."""
    s = session or {}
    chips = [("Serial over SSH" if via_ssh else "Serial session",
              "orange" if via_ssh else "amber", True),
             (s.get("name") or device or "serial", "purple", True),
             (f"{device} · {baud}", "grey", False)]
    if via_ssh:
        user = s.get("user") or ""
        host = s.get("host") or ""
        chips.append((f"on {user}@{host}" if user else f"on {host}", "teal", False))
    elif adapter:
        chips.append((adapter, "teal", False))
    return chips


def adb_chips(session: dict, identity: dict, serial: str = "") -> list:
    """The chips of an ADB session: how it reaches the device (USB, Wi-Fi, another PC's adb server), the device, its
    Android and ABI, its serial or address. *identity*: the quick identity of the connect (manufacturer, model,
    android_version, abi), {} while unknown."""
    s, i = session or {}, identity or {}
    serial = serial or s.get("serial") or ""
    if s.get("server_host"):
        kind = "ADB session · remote"
        where = f"{serial} via {s.get('server_host')}:{s.get('server_port') or 5037}" if serial else str(s.get("server_host"))
    elif s.get("host"):
        kind, where = "ADB session · Wi-Fi", f"{s.get('host')}:{s.get('port') or 5555}"
    else:
        kind, where = "ADB session", serial
    model = " ".join(bit for bit in (i.get("manufacturer"), i.get("model")) if bit).strip() or s.get("name") or "device"
    facts = " · ".join(bit for bit in (f"Android {i['android_version']}" if i.get("android_version") else "",
                                        i.get("abi") or "") if bit)
    return [(kind, "green", True), (model, "purple", True), (facts, "teal", False), (where, "grey", False)]


def local_chips(shell_label: str, folder: str = "") -> list:
    """The chips of a local terminal: the shell, this PC, the folder it is in."""
    chips = [(shell_label or "Shell", "blue", True), ("this PC", "grey", False)]
    if folder:
        chips.append((folder, "teal", False))
    return chips


def usb_adapter(device: str) -> str:
    """The USB serial adapter's name for a COM port on this PC ("" if unknown)."""
    try:
        from serial.tools import list_ports
        for port in list_ports.comports():
            if (port.device or "").lower() == (device or "").lower():
                text = port.description or ""
                # Windows appends the port: "CP210x USB to UART Bridge (COM5)"
                suffix = f"({port.device})"
                if text.endswith(suffix):
                    text = text[:-len(suffix)].strip()
                return "" if text.lower() in ("n/a", port.device.lower()) else text
    except Exception:
        pass
    return ""

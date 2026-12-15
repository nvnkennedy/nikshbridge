"""The program's output on its way into the screen model: pyte's stream, with what pyte does not know taken out or done here.

pyte reads a string that never ends (a window title cut off, ``cat`` of a binary) until the end of days and shows nothing any more, loses
the rest of a read after a sequence it did not expect, and prints the rest of those it does not know. Here each sequence is looked at
whole first: a string ends at its end, at the next escape, at a line's end (a title has none) or after :data:`LONGEST`; what the screen
cannot do is left out; scrolling, repeating and the soft reset go to the screen (:class:`~.termscreen.TermScreen`) directly.
"""

from __future__ import annotations

import re

import pyte

LONGEST = 65536                         # bytes of a string that is waited for
_LONGEST_CSI = 256

_CSI = re.compile(rb"([<=>?]?)([0-9;:]*)([ -/]*)([@-~])")
_CSI_PART = re.compile(rb"[<=>?]?[0-9;:]*[ -/]*\Z")
_C1 = re.compile(rb"\xc2[\x80-\x9f]")           # U+0080 to U+009F: pyte takes two of them for the start of a sequence
_CONTROLS = re.compile(rb"[\x00-\x06\x10-\x1a\x1c-\x1f\x7f]+")     # nothing to see, and nothing this terminal does
_PLAIN = frozenset(b"@ABCDEFGHJKLMPXacdefghlmnr`'")          # what pyte does (with "?" only those below)
_PRIVATE = {ord("h"): b"?", ord("l"): b"?", ord("J"): b"", ord("K"): b""}


def _colours(params: bytes) -> bytes:
    """SGR with sub-parameters ("4:3", "38:2::r:g:b") as pyte reads it."""
    out = []
    for part in params.split(b";"):
        if b":" not in part:
            out.append(part)
            continue
        bits = part.split(b":")
        if bits[0] == b"4":
            out.append(b"24" if bits[1] == b"0" else b"4")
        elif bits[0] in (b"38", b"48") and len(bits) >= 3:
            values = bits[2:] if bits[1] == b"5" else bits[-3:]
            out += [bits[0], bits[1], *(v or b"0" for v in values)]
    return b";".join(out)


class TermStream:
    """``feed(bytes)`` into *screen*. Never raises for what a program sends."""

    def __init__(self, screen):
        self._screen = screen
        self._held = b""                 # a sequence whose end has not come yet
        self._stream = pyte.ByteStream(screen)

    def reset(self) -> None:
        """Another program speaks from here on: nothing half read is left."""
        self._held = b""
        self._stream = pyte.ByteStream(self._screen)

    def _give(self, data) -> None:
        if data:
            try:
                self._stream.feed(_CONTROLS.sub(b"", bytes(data)))
            except Exception:            # noqa: BLE001 - (pyte starts afresh by itself)
                pass

    def feed(self, data: bytes) -> None:
        if self._held:
            data, self._held = self._held + data, b""
        if b"\x1b" not in data and b"\xc2" not in data:
            self._give(data)
            return
        if data.endswith(b"\xc2"):       # (the second half of it comes with the next read)
            data, self._held = data[:-1], b"\xc2"
        out, at, size, held = bytearray(), 0, len(data), b""
        while at < size:
            esc = data.find(b"\x1b", at)
            if esc < 0:
                out += _C1.sub(b"", data[at:])
                break
            out += _C1.sub(b"", data[at:esc])
            if esc + 1 >= size:
                held = data[esc:]
                break
            kind = data[esc + 1]
            if kind == 0x5B:                                     # [
                found = _CSI.match(data, esc + 2)
                if found is not None:
                    at = found.end()
                    self._sequence(found, out)
                    continue
                part = _CSI_PART.match(data, esc + 2)
                if part is not None and size - esc <= _LONGEST_CSI:
                    held = data[esc:]
                    break
                # something that belongs in no sequence: it ends there, and that is looked at again
                at = esc + 2
                while at < size and 0x20 <= data[at] <= 0x3F:
                    at += 1
                if at < size and data[at] in b"\n\r\x08\t":      # (a line's end inside one is done, the sequence is not)
                    out.append(data[at])
                    at += 1
                continue
            if kind in b"]PX^_k":
                end, after = self._string_end(data, esc + 2, kind)
                if end is None:
                    held = data[esc:]
                    break
                if kind == 0x5D and data[esc + 2:esc + 4] in (b"0;", b"1;", b"2;"):
                    out += b"\x1b]" + _C1.sub(b"", data[esc + 2:end]) + b"\x07"
                at = after
                continue
            if kind == 0x1B:
                at = esc + 1
                continue
            if kind == 0x5C:                                     # the end of a string nobody began
                at = esc + 2
                continue
            if kind in b"#%()*+-./ ":                            # one more character belongs to it
                if esc + 2 >= size:
                    held = data[esc:]
                    break
                if kind in b"#%()":
                    out += data[esc:esc + 3]
                at = esc + 3
                continue
            out += data[esc:esc + 2]
            at = esc + 2
        self._give(out)
        self._held = held + self._held if held else self._held

    @staticmethod
    def _string_end(data, start, kind):
        """``(where its text ends, where the output goes on)``; ``(None, None)``: not yet."""
        size = len(data)
        for at in range(start, min(size, start + LONGEST)):
            c = data[at]
            if c == 0x07 and kind in b"]k":
                return at, at + 1
            if c in b"\x18\x1a":
                return at, at + 1
            if c in b"\r\n" and kind in b"]k":
                return at, at
            if c == 0x1B:
                if at + 1 >= size:
                    return None, None
                return (at, at + 2) if data[at + 1] == 0x5C else (at, at)
        return (start, start) if size - start >= LONGEST else (None, None)

    def _sequence(self, found, out: bytearray) -> None:
        mark, params, middle, final = found.groups()
        code = final[0]
        if middle:
            if middle == b"!" and final == b"p" and not mark:
                self._do(out, self._screen.soft_reset)
            return                                               # (the cursor's shape, questions nobody here answers)
        if mark == b"?":
            if code in _PRIVATE and b":" not in params:
                out += b"\x1b[" + _PRIVATE[code] + params + final
            return
        if mark:
            return
        if code == 0x6D:                                         # m
            if b":" in params:
                params = _colours(params)
                if not params:
                    return
            out += b"\x1b[" + params + final
            return
        if b":" in params:
            return
        if final in (b"S", b"T", b"b"):
            first = params.split(b";")[0]
            if final == b"T" and b";" in params:
                return                                           # (mouse tracking, not scrolling)
            count = max(1, min(int(first[:5] or 1), 9999))
            self._do(out, {b"S": self._screen.scroll_up, b"T": self._screen.scroll_down, b"b": self._screen.repeat_last}[final], count)
        elif final == b"s" and not params:
            out += b"\x1b7"
        elif final == b"u" and not params:
            out += b"\x1b8"
        elif code in _PLAIN:
            if final not in b"hl":                               # (more than it takes ends pyte's reading)
                params = b";".join(params.split(b";")[:2 if final in b"Hfr" else 1])
            out += b"\x1b[" + params + final

    def _do(self, out: bytearray, call, *args) -> None:
        self._give(out)
        out.clear()
        call(*args)

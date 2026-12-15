"""Keeps a command's last line when it has no line end.

``cat`` of such a file leaves the cursor behind its last character. Some shells
(QNX's ksh) then write a carriage return and their prompt, over the line's first
characters: "BUILD_REVISION=…" reads "# ILD_REVISION=…". The prompt is given a line of
its own instead, where that is certainly what happened:

* the user pressed Enter, and output has come since;
* the line the cursor is on is not empty and not the shell's own prompt line;
* what arrives is a carriage return and exactly the prompt this shell showed when
  the user last began to type, and nothing after it;
* the screen is the normal one (not vim's or top's).

Anything else is left as the program wrote it. No Qt here.
"""

from __future__ import annotations

_ENDS = ("#", "$", ">", "%")     # what a prompt ends with
_LONGEST = 120                   # a prompt longer than this is not looked for


class PromptLine:
    def __init__(self, screen):
        self._screen = screen
        self._prompt = b""       # as the shell draws it
        self._typing = False     # a line is being typed at the prompt
        self._ran = False        # Enter was pressed, and the prompt is not back yet
        self._returned = False   # the last byte shown was a carriage return

    def _line(self) -> str:
        """The cursor's row, up to the cursor."""
        screen = self._screen()
        y, x = screen.cursor.y, screen.cursor.x
        return screen.row_text(len(screen.history.top) + y)[:x]

    def _whole_line(self) -> str:
        screen = self._screen()
        return screen.row_text(len(screen.history.top) + screen.cursor.y).rstrip()

    def user_sent(self, data: bytes) -> None:
        """What the user typed (or a host program sent as typed)."""
        try:
            if not self._typing and not self._ran and not self._screen().in_alt_screen:
                line = self._line()
                if line.rstrip().endswith(_ENDS) and len(line) <= _LONGEST:
                    self._prompt = line.encode("utf-8")
            self._typing = True
            if b"\r" in data or b"\n" in data:
                self._typing, self._ran = False, True
        except Exception:        # (only a help: typing never fails over it)
            self._prompt = b""

    def feed(self, data: bytes, show) -> None:
        """Show *data* with ``show(bytes)``, the prompt on a line of its own where
        it would cover an unfinished one."""
        prompt, ran = self._prompt, self._ran
        returned, self._returned = self._returned, data.endswith(b"\r")
        if not (ran and prompt and data.endswith(prompt)):
            show(data)
            return
        before = data[:-len(prompt)]
        self._ran = False                # (the prompt is back, wherever it stands)
        if before.endswith(b"\r"):
            show(before[:-1])
            covered = self._unfinished()
            show(b"\r\n" if covered else b"\r")
        elif not before and returned and self._unfinished(returned=True):
            show(b"\n")
        else:
            show(before)
        show(prompt)

    def _unfinished(self, returned: bool = False) -> bool:
        """The cursor is on a line of output without an end (*returned*: already
        back at its start)."""
        try:
            screen = self._screen()
            if screen.in_alt_screen:
                return False
            line = self._whole_line() if returned else self._line()
            mark = self._prompt.decode("utf-8", "replace").rstrip()
            return bool(line.strip()) and not line.startswith(mark)
        except Exception:
            return False

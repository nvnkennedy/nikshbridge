"""Save all output writes each line as the terminal showed it.

A shell that redraws the line being typed (Tab completion on a QNX ksh, for
one) sends a Tab, then moves back and writes over it. The save used to strip
the escape codes and the backspaces / carriage returns only, so the saved line
kept the Tab and the overwritten text: "cat /m<Tab>" showed as blank space in
the log where the screen showed "cat /mnt/build-version.txt".
"""

import pytest

from shellcentral.results import strip_ansi, terminal_text


@pytest.mark.parametrize("raw, shown", [
    # Tab completion: the Tab is echoed, then the line is redrawn from column 0
    ("$ cat /m\t\r$ cat /mnt/build-version.txt\r\n", "$ cat /mnt/build-version.txt\n"),
    # ... or the word is backed over and written again
    ("$ cat /m\t\x08\x08\x08\x08\x08\x08\x08\x08\x08\x08/mnt/", "$ cat /mnt/"),
    ("$ cat /m\x08\x08/mnt/", "$ cat /mnt/"),
    # cursor-left / erase-to-end as line editors send them
    ("$ cat /m\x1b[2D/mnt/", "$ cat /mnt/"),
    ("$ cat /mnt/xyz\x1b[3D\x1b[K", "$ cat /mnt/"),
    ("$ cat /mnt/xyz\x1b[3D\x1b[0K\r\n", "$ cat /mnt/\n"),
    # delete / insert / erase characters
    ("abcd\x1b[3D\x1b[P", "acd"),
    ("acd\x1b[2D\x1b[@b", "abcd"),
    ("abcd\x1b[3D\x1b[2X", "a  d"),
    # cursor to a column, cursor right over what is there
    ("hello\x1b[1GJ", "Jello"),
    ("hello\r\x1b[4CO", "hellO"),
    # a progress line rewritten in place
    ("  10%\r  50%\r 100%\r\n", " 100%\n"),
    # colours around an edit
    ("\x1b[32mok\x1b[0m\x08\x08OK", "OK"),
    # a Tab nothing wrote over stays a Tab, even on an edited line
    ("a\tb\x08c", "a\tc"),
    ("key\tvalue\x1b[K", "key\tvalue"),
    # ... and one written over is what the screen shows: spaces and the new text
    ("ab\tz\rabcdef", "abcdef  z"),
    # the whole line erased, then written
    ("old text\x1b[2K\rnew", "new"),
])
def test_lines_come_out_as_the_screen_showed_them(raw, shown):
    assert terminal_text(raw) == shown


@pytest.mark.parametrize("raw", [
    "plain line\r\n",
    "tab\tseparated\tcolumns\r\n",
    "\x1b[1;34mbin\x1b[0m  \x1b[32mrun.sh\x1b[0m\r\n",
    "\x1b]0;title\x07prompt$ \r\n",
    "no newline at the end",
    "",
])
def test_lines_without_edits_are_saved_as_before(raw):
    assert terminal_text(raw) == strip_ansi(raw)


def test_several_lines_each_on_their_own():
    raw = ("$ cat /m\t\r$ cat /mnt/build-version.txt\r\n"
           "version 4.2.1\tbuild 1187\r\n"
           "$ ")
    assert terminal_text(raw) == ("$ cat /mnt/build-version.txt\n"
                                  "version 4.2.1\tbuild 1187\n"
                                  "$ ")


def test_save_all_output_matches_the_screen(qapp, tmp_path):
    from shellcentral.gui import vt100
    term = vt100.Vt100Terminal(send_fn=lambda data: None)
    try:
        # what a QNX ksh sends while "cat /m<Tab>b<Tab>" is typed and run
        term._feed(b"$ cat /m\t\r$ cat /mnt/\x08\x08\x08\x08\x08/mnt/b\t"
                   b"\r$ cat /mnt/build-version.txt \r\n"
                   b"4.2.1 (build 1187)\r\n$ ")
        on_screen = [row.rstrip() for row in vt100.rows_text(term.screen.snapshot())
                     .splitlines() if row.strip()]
        assert on_screen[0] == "$ cat /mnt/build-version.txt"
        out = tmp_path / "saved.txt"
        term.save_output_to(str(out)).join(30)
        saved = [ln.rstrip() for ln in out.read_text(encoding="utf-8").splitlines()
                 if ln.strip()]
        assert saved == on_screen
        assert "\t" not in out.read_text(encoding="utf-8")
    finally:
        term.cleanup()
        term.deleteLater()

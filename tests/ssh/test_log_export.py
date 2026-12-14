"""Saving a log in the type the user picks, with the colours its view shows:
the six writers, the colour-keeping line editor, the save dialog's types, the
setting, and the terminal's, the Logs tab's and the log panel's saves."""

from __future__ import annotations

import io
import os
import re
import zipfile

import pytest

from shellcentral.results import Sgr, styled_line, terminal_text

EIGHT = ["#000000", "#cd3131", "#0dbc79", "#e5e510", "#2472c8", "#bc3fbc", "#11a8cd",
         "#e5e5e5"]
BRIGHT = ["#666666", "#f14c4c", "#23d18b", "#f5f543", "#3b8eea", "#d670d6", "#29b8db",
          "#ffffff"]


def sgr():
    return Sgr(EIGHT, BRIGHT, "#cccccc", "#000000")


# ------------------------------------------------------------------ the line editor
@pytest.mark.parametrize("line", [
    "plain", "\x1b[31mred\x1b[0m then plain", "\x1b[1;32mbold green", "a\tb",
    "$ cat /m\t\r$ cat /mnt/x", "\x1b[32mok\x1b[0m\x08\x08OK", "abcd\x1b[3D\x1b[P",
    "\x1b]0;title\x07prompt$ ", "\x1b[38;5;208mo\x1b[48;2;1;2;3mx\x1b[m", "",
])
def test_the_styled_text_is_exactly_the_saved_plain_text(line):
    runs = styled_line(line, sgr())
    assert "".join(text for text, _style in runs) == terminal_text(line)


def test_colours_carry_from_line_to_line_and_survive_edits():
    state = sgr()
    assert styled_line("\x1b[31mred starts", state) == [("red starts", (EIGHT[1], None, False))]
    assert styled_line("still red\x1b[0m", state) == [("still red", (EIGHT[1], None, False))]
    assert styled_line("plain", state) == [("plain", None)]
    # a carriage return and a redraw keep what each character was written in
    runs = styled_line("\x1b[32mabc\x1b[0m\rXY", state)
    assert runs == [("XY", None), ("c", (EIGHT[2], None, False))]
    runs = styled_line("\x1b[34mab\x08\x08\x1b[33mcd", state)
    assert runs == [("cd", (EIGHT[3], None, False))]
    assert styled_line("\x1b[7minv", sgr()) == [("inv", ("#000000", "#cccccc", False))]
    assert styled_line("\x1b[95;104mx", sgr()) == [("x", (BRIGHT[5], BRIGHT[4], False))]


# ------------------------------------------------------------------ the writers
def coloured_log(lines=1000):
    """A typical coloured log: most lines plain, some with a coloured word."""
    out = []
    for i in range(lines):
        stamp = f"2026-12-05 10:{i // 60 % 60:02d}:{i % 60:02d} "
        if i % 5 == 0:
            out.append(([(stamp + "diag: ", None), ("ERROR", ("#ff7a6e", None, True)),
                         (f" timeout waiting for 0x7E8, attempt {i}", None)], "\n"))
        else:
            out.append(([(stamp + f"diag: frame {i} received, crc ok, length 64", None)],
                        "\n"))
    return out


def page():
    from shellcentral.gui.log_export import Page
    return Page("#cfd8e3", "#000000", "Cascadia Mono", 11,
                {c: 30 + i for i, c in enumerate(EIGHT)}, {c: 40 + i for i, c in enumerate(EIGHT)})


def written(fmt, items, tmp_path):
    from shellcentral.gui import log_export
    path = tmp_path / ("log" + log_export.EXTENSIONS[fmt])
    log_export.export(str(path), fmt, iter(items), page())
    return path


def test_plain_and_log_hold_exactly_the_text(tmp_path):
    items = coloured_log(50)
    plain = "".join("".join(t for t, _ in runs) + eol for runs, eol in items)
    for fmt in ("txt", "log"):
        assert written(fmt, items, tmp_path).read_text(encoding="utf-8") == plain


def test_coloured_html_is_small_one_style_block_spans_only_where_coloured(tmp_path):
    items = coloured_log()
    plain = written("txt", items, tmp_path).stat().st_size
    html = written("html", items, tmp_path).read_text(encoding="utf-8")
    assert html.count("<style>") == 1
    spans = re.findall(r"<span class=([a-z]+)>([^<]*)</span>", html)
    assert spans and {name for name, _ in spans} == {"a"}            # one look: class a
    assert all(text == "ERROR" for _, text in spans)                 # only coloured runs
    assert ".a{color:#ff7a6e;font-weight:bold}" in html
    assert len(html.encode("utf-8")) <= plain * 1.25                 # about 1.1x


def test_rtf_darkens_colours_for_white_paper(tmp_path):
    from shellcentral.gui import log_export
    items = [([("pale", ("#ffd479", None, False))], "\n")]
    rtf = written("rtf", items, tmp_path).read_text(encoding="ascii")
    dark = log_export.on_paper("#ffd479")
    r, g, b = (int(dark[i:i + 2], 16) for i in (1, 3, 5))
    assert f"\\red{r}\\green{g}\\blue{b};" in rtf and "\\red255\\green212\\blue121;" not in rtf
    assert rtf.startswith("{\\rtf1") and "pale" in rtf


def test_zipped_html_holds_the_html(tmp_path):
    items = coloured_log(20)
    path = written("zip", items, tmp_path)
    with zipfile.ZipFile(path) as archive:
        assert archive.namelist() == ["log.html"]
        inner = archive.read("log.html").decode("utf-8")
    assert inner.startswith("<!DOCTYPE html>") and "ERROR" in inner


def test_ansi_text_round_trips_the_colours(tmp_path):
    # (bold is drawn as the bright colour, as the terminal draws it)
    items = [([("red", (EIGHT[1], None, False)), (" plain ", None),
               ("bright", (BRIGHT[2], None, False))], "\n")]
    from shellcentral.gui.log_export import Page
    look = Page("#cfd8e3", "#000000", ansi_fg=dict(
        [(c, 30 + i) for i, c in enumerate(EIGHT)] + [(c, 90 + i) for i, c in enumerate(BRIGHT)]))
    from shellcentral.gui import log_export
    out = io.StringIO()
    log_export.write_ansi(iter(items), out, look)
    back = styled_line(out.getvalue().rstrip("\n"), sgr())
    assert back == items[0][0]


# ------------------------------------------------------------------ the dialog
def test_the_save_dialog_offers_the_default_type_first_and_follows_the_pick(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QFileDialog
    from shellcentral.gui import log_export, settings
    assert log_export.file_filter("html").startswith("Coloured HTML (*.html);;")
    assert log_export.file_filter("txt").split(";;")[0] == "Plain text (*.txt)"
    assert log_export.file_filter("txt").count(";;") == 5
    monkeypatch.setattr(settings, "get", lambda key: "rtf" if key == "save_format" else None)
    assert log_export.default_format() == "rtf"
    asked = {}

    def answer(parent, title, name, filters, chosen):
        asked.update(name=name, first=chosen)
        return answer.reply
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(answer))
    answer.reply = ("C:/logs/out", "Coloured HTML (*.html)")
    assert log_export.ask_save_path(None, "Save", "terminal") == ("C:/logs/out.html", "html")
    assert asked == {"name": "terminal.rtf", "first": "RTF with colours, for Word and WordPad (*.rtf)"}
    # a name typed with a format's extension is written in that format
    answer.reply = ("C:/logs/out.txt", "Zipped coloured HTML (*.zip)")
    assert log_export.ask_save_path(None, "Save", "t") == ("C:/logs/out.txt", "txt")
    answer.reply = ("C:/logs/out.htm", "Plain text (*.txt)")
    assert log_export.ask_save_path(None, "Save", "t") == ("C:/logs/out.htm", "html")
    answer.reply = ("C:/logs/out.backup", "ANSI colour text (*.ansi)")
    assert log_export.ask_save_path(None, "Save", "t") == ("C:/logs/out.backup.ansi", "ansi")
    answer.reply = ("", "")
    assert log_export.ask_save_path(None, "Save", "t") == ("", None)
    answer.reply = ("C:/logs/x.txt", "Plain text (*.txt)")
    assert log_export.ask_save_path(None, "Save", "t", "zip")[1] == "txt"
    assert asked["first"] == "Zipped coloured HTML (*.zip)"


def test_the_setting_is_in_the_schema_with_six_choices():
    pytest.importorskip("PySide6")
    from shellcentral.gui import settings, settings_api
    fields = {f["key"]: f for s in settings_api.schema()["sections"] for f in s["fields"]}
    field = fields["save_format"]
    assert field["type"] == "choice" and field["default"] == "html" == settings.DEFAULTS[
        "save_format"]
    assert [c["value"] for c in field["choices"]] == ["txt", "log", "html", "ansi", "rtf", "zip"]


# ------------------------------------------------------------------ the saves
def test_the_terminal_saves_its_history_with_its_colours(qapp, tmp_path):
    from shellcentral.gui import vt100
    term = vt100.Vt100Terminal(send_fn=lambda data: None)
    try:
        term._feed(b"\x1b[31mfailed\x1b[0m to start\r\nall good here\r\n")
        term.save_output_to(str(tmp_path / "t.txt")).join(30)
        term.save_output_to(str(tmp_path / "t.html")).join(30)
        term.save_output_to(str(tmp_path / "t.dat"), "ansi").join(30)
        plain = (tmp_path / "t.txt").read_text(encoding="utf-8")
        assert plain.splitlines()[:2] == ["failed to start", "all good here"]
        html = (tmp_path / "t.html").read_text(encoding="utf-8")
        red = vt100._PALETTE["red"]
        assert f"color:{red}" in html and ">failed</span> to start" in html
        assert f"background-color:{vt100._BG_DEFAULT}" in html       # the terminal's own
        ansi = (tmp_path / "t.dat").read_text(encoding="utf-8")
        assert "\x1b[31mfailed\x1b[0m" in ansi
    finally:
        term.cleanup()
        term.deleteLater()


def test_the_terminal_colours_keywords_as_it_shows_them(qapp, tmp_path, monkeypatch):
    from shellcentral.gui import settings, vt100
    monkeypatch.setattr(settings, "get",
                        lambda key, _real=settings.get: True if key == "highlight_keywords"
                        else _real(key))
    term = vt100.Vt100Terminal(send_fn=lambda data: None)
    try:
        term._feed(b"connection refused by host\r\n")
        term.save_output_to(str(tmp_path / "k.html")).join(30)
        html = (tmp_path / "k.html").read_text(encoding="utf-8")
        assert re.search(r"<span class=a>refused</span>", html)
    finally:
        term.cleanup()
        term.deleteLater()


def test_the_logs_tab_and_the_log_panel_save_with_colours(qapp, tmp_path):
    from shellcentral.gui import log_panel, logs_tab
    tab = logs_tab.LogsTab()
    try:
        tab._lines.extend(["boot ok", "kernel: error -5 on mmc0", "plain line"])
        tab._save_to(str(tmp_path / "tab.html")).join(10)
        html = (tmp_path / "tab.html").read_text(encoding="utf-8")
        assert re.search(r"<span class=[a-z]+>kernel: error -5 on mmc0</span>", html)
        assert "\nplain line\n" in html                   # no colour: no span
        tab._save_to(str(tmp_path / "tab.txt")).join(10)
        assert (tmp_path / "tab.txt").read_text(encoding="utf-8").splitlines() == [
            "boot ok", "kernel: error -5 on mmc0", "plain line"]
    finally:
        tab.close_tab()
        tab.deleteLater()
    panel = log_panel.LogPanel()
    try:
        panel.append("[ERROR] could not connect")
        panel.append("[OK] connected")
        panel.save_to(str(tmp_path / "panel.rtf"))
        panel.save_to(str(tmp_path / "panel.txt"))
        rtf = (tmp_path / "panel.rtf").read_text(encoding="ascii")
        assert "could not connect" in rtf and "\\colortbl" in rtf
        assert "[OK] connected" in (tmp_path / "panel.txt").read_text(encoding="utf-8")
    finally:
        panel.deleteLater()
    assert os.path.getsize(tmp_path / "panel.rtf") > 0


def test_bold_is_the_bright_colour_as_the_terminal_draws_it():
    s = sgr()
    s.apply("1;34")
    assert s.style() == (BRIGHT[4], None, False)
    s.apply("0;1")
    assert s.style() is not None and s.style()[0] is not None   # bold text: bright
    s.apply("0;1;38;5;196")
    assert s.style() == ("#ff0000", None, False)     # a 256 colour stays as it is


def test_colon_colours_and_private_modes():
    s = sgr()
    s.apply("38:2::10:20:30")                        # with an empty colour-space id
    assert s.style() == ("#0a141e", None, False)
    s.apply("0;38:2:10:20:30;7")                     # without, then reverse
    assert s.style()[1] == "#0a141e"
    s.apply("0;31")
    runs = styled_line("\x1b[31mred\x08\x1b[>4;2m!", s)     # a mode, not a reset
    assert runs == [("re!", (EIGHT[1], None, False))]

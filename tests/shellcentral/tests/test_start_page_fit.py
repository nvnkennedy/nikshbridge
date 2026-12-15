"""The start page in the room it gets: the card in the middle of what is beside
the sessions, both ways, never cut and with no scroll bar — at the window sizes of
1366 x 768 and 1920 x 1080 screens at 100 % and 125 % Windows scaling, in the
desktop app and inside a host application's window, with the Sessions panel pinned
or not, Standard or Compact, the log shown or hidden; and on its own in the slots
an embedding host gives it (932 x 567 down to 600 x 250). The richest of its
layouts that fits shows: in little room the shortcuts go first, then the sessions,
then the tiles' lines of text, then the name."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QGridLayout, QLabel, QLayout,  # noqa: E402
                               QMainWindow, QScrollArea, QStatusBar, QToolBar, QToolButton)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# Logical window sizes: a maximized window on 1366 x 768 and 1920 x 1080 screens
# at 100 % and at 125 % (1093 x 614 and 1536 x 864 logical), less the taskbar and
# the title bar; a host window of 1093 x 546; smaller windows.
SIZES = [(1366, 737), (1093, 583), (1093, 546), (1920, 1049), (1536, 833),
         (1200, 780), (900, 600), (760, 520), (640, 480),
         (1366, 700), (1920, 1000), (2560, 1400)]


def settle():
    for _ in range(6):
        QApplication.processEvents()


def centre_offsets(win, top):
    """How far the card's centre is from the content area's, across and up and
    down; 0 for a way the page scrolls (narrower or shorter than the card: then
    the card starts at the edge)."""
    settle()
    home = win._home
    area = card_area(home, top)
    card = QRect(home.card.mapTo(top, QPoint(0, 0)), home.card.size())
    dx = (card.left() + card.right()) / 2 - (area.left() + area.right()) / 2
    dy = (card.top() + card.bottom()) / 2 - (area.top() + area.bottom()) / 2

    def scrolls(bar):
        return bar.maximum() > bar.minimum()
    scroll = home.findChild(QScrollArea, "startScroll")
    return (0 if scrolls(scroll.horizontalScrollBar()) else dx,
            0 if scrolls(scroll.verticalScrollBar()) else dy)


def card_area(page, top):
    """The room the card stands in the middle of: the page."""
    return QRect(page.mapTo(top, QPoint(0, 0)), page.size())


def ink(image, box, ratio):
    """The first and the last column (logical px) of *box* in *image* with
    anything on the background."""
    left, right = round(box.left() * ratio), round((box.right() + 1) * ratio) - 1
    rows = range(round(box.top() * ratio), round((box.bottom() + 1) * ratio))
    under = image.pixel(left, rows[0])
    marked = [x for x in range(left, right + 1) if any(image.pixel(x, y) != under for y in rows)]
    return (marked[0] / ratio, (marked[-1] + 1) / ratio) if marked else (None, None)


def off_centre(page):
    """What on the page is not in the middle: the card on the page
    (the room left and right of it, and above and below it, differ by 1 px
    at most); on the card the name, the Shortcuts heading and the shortcuts as one
    block. In Windows' own font the text is also
    measured as it is painted (a letter's side room may differ by a pixel or two;
    the stand-in test font's is wide)."""
    settle()
    problems = []
    card = page.card
    area = card_area(page, page)
    box = QRect(card.mapTo(page, QPoint(0, 0)), card.size())
    across, down = scroll_bars(page)
    for scrolls, before, after, way in (
            (across, box.left() - area.left(), area.right() - box.right(), "left / right"),
            (down, box.top() - area.top(), area.bottom() - box.bottom(), "above / below")):
        if not scrolls and abs(before - after) > 1:
            problems.append(f"the card has {before} / {after} px {way}")

    def painted(holder, parts, what):
        shown = [p for p in parts if p.isVisibleTo(holder)]
        if not shown:
            return
        left = min(p.mapTo(holder, QPoint(0, 0)).x() for p in shown)
        right = holder.width() - max(p.mapTo(holder, QPoint(p.width(), 0)).x() for p in shown)
        if abs(left - right) > 1:
            problems.append(f"{what}: {left} / {right} px beside it")
        if len(shown) == 1 and not shown[0].alignment() & Qt.AlignHCenter:
            problems.append(f"{what}: its text is not centred")
        if QFontInfo(shown[0].font()).family() != "Segoe UI":
            return
        image = holder.grab().toImage()
        ratio = image.devicePixelRatio()
        box = QRect()
        for part in shown:
            box = box.united(QRect(part.mapTo(holder, QPoint(0, 0)), part.size()))
        first, last = ink(image, box, ratio)
        if abs(first - (holder.width() - last)) > 3:
            problems.append(f"{what}: {first} px left, {holder.width() - last} px right of it")
    painted(card, [page.findChild(QLabel, "startName")], "the name")
    painted(card, [label for label in card.findChildren(QLabel, "startCaption")], "Shortcuts")
    painted(card, card.findChildren(QLabel, "startKey")
            + card.findChildren(QLabel, "startKeyText"), "the shortcuts")
    return problems


def cut_text(home):
    """Every label on the card whose text does not fit in it, and every label
    or tile not wholly inside what holds it."""
    settle()
    problems = []
    card = home.card
    page = card.parentWidget()
    if not QRect(QPoint(0, 0), page.size()).contains(card.geometry()):
        problems.append(f"the card {card.geometry()} is not inside its page {page.size()}")
    for tile in home._shown_tiles():
        if not card.rect().contains(QRect(tile.mapTo(card, QPoint(0, 0)), tile.size())):
            problems.append(f"tile {tile.accessibleName()!r} is not inside the card")
    for label in card.findChildren(QLabel):
        if not label.isVisibleTo(card) or not label.text():
            continue                     # (a part the layout that shows leaves out)
        what = f"{label.objectName()} {label.text()[:24]!r}"
        metrics = label.fontMetrics()
        inner = label.contentsRect()
        if label.wordWrap():
            need = label.heightForWidth(label.width())
            if need > label.height():
                problems.append(f"{what}: needs {need} px of height, has {label.height()}")
        else:
            if metrics.horizontalAdvance(label.text()) > inner.width():
                problems.append(f"{what}: needs {metrics.horizontalAdvance(label.text())} px "
                                f"of width, has {inner.width()}")
            if metrics.height() > inner.height():
                problems.append(f"{what}: {metrics.height()} px high in {inner.height()}")
        holder = label.parentWidget()
        if not QRect(QPoint(0, 0), holder.size()).contains(
                QRect(label.mapTo(holder, QPoint(0, 0)), label.size())):
            problems.append(f"{what}: not inside its {holder.objectName() or 'parent'}")
    return problems


def scroll_bars(page):
    """Which of the start page's scroll bars show: (across, up and down)."""
    scroll = page.findChild(QScrollArea, "startScroll")
    return tuple(bar.maximum() > bar.minimum() for bar in (scroll.horizontalScrollBar(),
                                                            scroll.verticalScrollBar()))


def page_need(page, name):
    """The page height layout *name* needs, as Qt's layout of the page says
    (not the page's own measuring); None if the card cannot be that narrow."""
    page._use_layout(name)
    width = page.width()
    page._fit_tiles(page._card_width(width))
    for part in (page.header, page.keys, page.card):
        part.updateGeometry()
    inner = page.findChild(QScrollArea, "startScroll").widget()
    # every layout on the page: a nested one remembers the card's previous
    # maximum width and height (this measure must not take them over)
    for layout in inner.findChildren(QLayout):
        layout.invalidate()
    inner.layout().invalidate()
    if page._card_width(width) < page.card.layout().totalMinimumSize().width():
        return None
    return inner.heightForWidth(width)


def fitting_layouts(page, names=None):
    """The layouts (of *names*, else all) that fit the page without a scroll
    bar, richest first; the page as it was after."""
    from shellcentral.gui.start_page import LAYOUTS
    shown = page.layout_name
    fits = []
    for name in (names if names is not None else LAYOUTS):
        need = page_need(page, name)
        if need is not None and need <= page.height():
            fits.append(name)
    page._use_layout(shown)
    page._forget_sizes()
    page._fit_page()
    settle()
    return fits


def fitting_layout(page):
    """A layout that would fit the page without a scroll bar; None if none."""
    fits = fitting_layouts(page)
    return fits[0] if fits else None


def check_window(win, top, sizes, label):
    """Every size: centred, nothing cut, and no scroll bar while one of the
    page's layouts fits (a page smaller than even the tiles scrolls)."""
    failures = []
    for width, height in sizes:
        top.resize(width, height)
        dx, dy = centre_offsets(win, top)
        where = f"{label} {width}x{height}"
        if any(scroll_bars(win._home)):
            fits = fitting_layout(win._home)
            if fits:
                failures.append(f"{where}: a scroll bar, though the {fits} layout fits (page "
                                f"{win._home.width()}x{win._home.height()})")
        if abs(dx) > 1:
            failures.append(f"{where}: the card is {dx:+.1f} px off the middle across")
        if abs(dy) > 1:
            failures.append(f"{where}: the card is {dy:+.1f} px off the middle up and down")
        failures += [f"{where}: {p}" for p in cut_text(win._home) + off_centre(win._home)]
    return failures


@pytest.fixture()
def saved_settings(qapp):
    from shellcentral.gui import settings, theme
    before = settings.load()
    settings.save({"sessions_shown": False, "compact_ribbon": False, "theme": "dark"})
    yield
    theme.set_active(None)
    settings.save(before)


def desktop_window():
    from shellcentral.gui.main_window import MainWindow

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()
    win = Window()
    win.show()
    QTest.qWait(20)
    return win


def host_window():
    """A host application's window: menu bar, tool bar, status bar, and SSH
    Central in the middle."""
    from shellcentral.gui import NikShBridgeWidget
    host = QMainWindow()
    host.menuBar().addMenu("File")
    tools = QToolBar("tools")
    tools.addAction("Run")
    host.addToolBar(tools)
    host.setStatusBar(QStatusBar())
    widget = NikShBridgeWidget(host)
    host.setCentralWidget(widget)
    host.show()
    QTest.qWait(20)
    return host, widget


def pin_sessions(win, pinned):
    win.toggle_sidebar(pinned)


# the slots an embedding host gives the page (logical px)
SLOTS = [(932, 567), (719, 416), (719, 303), (600, 250)]
# a page where the full layout must show (also in the wide stand-in test font)
LARGE = (1600, 1000)


def richer_fits(page):
    """A layout richer than the one shown that would fit the page too (the
    page should show that one); None if there is none."""
    from shellcentral.gui.start_page import LAYOUTS
    richer = LAYOUTS[:LAYOUTS.index(page.layout_name)]
    fits = fitting_layouts(page, richer) if richer else []
    return fits[0] if fits else None


def run_slot_checks(expect=None):
    """The page on its own in each slot, with nothing saved and with ten saved
    sessions: no scroll bar, nothing cut, the card in the middle, the richest
    layout that fits (and the layout *expect* names for a slot, ``{(w, h):
    name}``); the failures."""
    failures = []
    for saved in (0, 10):
        failures += [f"{saved} saved, {f}" for f in slot_failures(saved, expect)]
    # (the window's Sessions panel open makes no difference to the page itself)
    failures += [f"panel open, {f}" for f in slot_failures(4, panel=True)]
    return failures


def some_sessions(count):
    return [{"name": f"Bench target with a long name {i}", "type": "ssh", "user": "root",
             "host": f"192.168.1.{40 + i}", "pinned": i < 3} for i in range(count)]


def slot_failures(saved, expect=None, panel=False):
    from shellcentral.gui.start_page import _PARTS, StartPage
    failures = []
    win = desktop_window()
    win.store.sessions = some_sessions(saved)      # (in memory only)
    win.show_sessions(panel)
    try:
        for width, height in SLOTS + [LARGE]:
            page = StartPage(win)
            page.setStyleSheet(win.styleSheet())
            page.resize(width, height)
            page.show()
            settle()
            where = f"slot {width}x{height} ({page.layout_name})"
            try:
                if any(scroll_bars(page)):
                    failures.append(f"{where}: a scroll bar")
                failures += [f"{where}: {p}" for p in cut_text(page) + off_centre(page)]
                card = QRect(page.card.mapTo(page, QPoint(0, 0)), page.card.size())
                area = card_area(page, page)
                dx = (card.left() + card.right()) / 2 - (area.left() + area.right()) / 2
                dy = (card.top() + card.bottom()) / 2 - (height - 1) / 2
                if abs(dx) > 1 or abs(dy) > 1:
                    failures.append(f"{where}: the card is {dx:+.1f}, {dy:+.1f} px off")
                tiles = list(page._shown_tiles())
                if sorted(tiles, key=lambda t: (t.y(), t.x())) != tiles:
                    failures.append(f"{where}: the tiles are out of order")
                brief = not _PARTS[page.layout_name][2]
                for tile in tiles:
                    if tile.text_label.isVisibleTo(tile) == brief:
                        failures.append(f"{where}: {tile.accessibleName()}'s line shown={not brief}")
                    if not tile.toolTip():
                        failures.append(f"{where}: {tile.accessibleName()} has no tooltip")
                richer = richer_fits(page)
                if richer:
                    failures.append(f"{where}: the {richer} layout would fit")
                if (width, height) == LARGE and page.layout_name != "keys":
                    failures.append(f"{where}: not everything on a large page")
                wanted = (expect or {}).get((width, height))
                if wanted and page.layout_name != wanted:
                    failures.append(f"{where}: the {wanted} layout expected")
            finally:
                page.hide()
                page.deleteLater()
                settle()
    finally:
        win.hide()
        win.deleteLater()
    settle()
    return failures


def run_checks():
    """Every case, in this process; the failures."""
    failures = run_slot_checks()
    win = desktop_window()
    try:
        for compact in (False, True):
            win.set_compact_layout(compact, save=False)
            for log in (False, True):
                win._log_dock.setVisible(log)
                for pinned in (False, True):
                    pin_sessions(win, pinned)
                    failures += check_window(
                        win, win, SIZES, f"desktop {'compact' if compact else 'standard'} "
                                         f"log={'on' if log else 'off'} pinned={pinned}")
        pin_sessions(win, False)
    finally:
        win.hide()
        win.deleteLater()
    host, widget = host_window()
    try:
        for pinned in (False, True):
            pin_sessions(widget._win, pinned)
            failures += check_window(widget._win, host, SIZES, f"embedded pinned={pinned}")
        pin_sessions(widget._win, False)
    finally:
        widget.shutdown()
        host.hide()
        host.deleteLater()
    settle()
    return failures


def test_the_page_fits_an_embedding_hosts_slot_without_a_scroll_bar(saved_settings):
    """An embedding host's slot (932 x 567 down to 600 x 250): the card scrolled
    in it (a fixed 600 x 519 card). The richest layout that fits shows — with
    the shortcuts, without them, the compact one (the name, the tiles' titles), or the tiles alone — in the
    middle, nothing cut, no scroll bar. (At 125 %: see the test below.)"""
    failures = run_slot_checks()
    assert not failures, "\n".join(failures[:40])


def test_the_card_is_centred_and_nothing_is_cut_at_100_percent(saved_settings):
    """Before: the card sat above the middle (stretches of 2 above, 3 below), a
    scroll bar pushed it 5 px left, and a narrow page (a 1093 px window with the
    Sessions panel pinned, a 700 px one) squeezed the tiles under their text:
    'Set up SSH server' cut at the right, the descriptions' second lines cut at
    the top and bottom."""
    failures = run_checks()
    assert not failures, "\n".join(failures[:40])


def run_scaled(tmp_path, scale, call, segoe_only=False, module="test_start_page_fit"):
    """*call* (code returning the failures) in a process of its own at *scale*
    (QT_SCALE_FACTOR, as Qt scales on such a screen), with the system's fonts
    and, where it is there (Windows), its UI font, Segoe UI 9 pt: the text as
    wide as the user sees it. The failures. *segoe_only*: skip without Segoe UI
    (elsewhere the default font is used)."""
    home = tmp_path / "home"
    state = home / ".shellcentral"
    for folder in (state, home / "AppData" / "Roaming", home / "AppData" / "Local",
                   tmp_path / "temp"):
        folder.mkdir(parents=True, exist_ok=True)
    (state / "settings.json").write_text(json.dumps(
        {"make_shortcut_first_run": False, "open_docs_first_run": False}), encoding="utf-8")
    env = dict(os.environ)
    env.update(HOME=str(home), USERPROFILE=str(home), SHELLCENTRAL_HOME=str(state),
               APPDATA=str(home / "AppData" / "Roaming"),
               LOCALAPPDATA=str(home / "AppData" / "Local"),
               TEMP=str(tmp_path / "temp"), TMP=str(tmp_path / "temp"),
               QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=str(scale),
               PYTHONPATH=os.pathsep.join([ROOT, HERE, env.get("PYTHONPATH", "")]))
    fonts = os.path.join(os.environ.get("WINDIR", ""), "Fonts")
    if os.name == "nt" and os.path.isdir(fonts):
        env["QT_QPA_FONTDIR"] = fonts
    code = ("import json, sys\n"
            "from PySide6.QtGui import QFont, QFontInfo\n"
            "from PySide6.QtWidgets import QApplication\n"
            "app = QApplication([])\n"
            "default = app.font()\n"
            "app.setFont(QFont('Segoe UI', 9))\n"
            "if QFontInfo(app.font()).family() != 'Segoe UI':\n"
            "    print('NOFONT', flush=True)\n"
            f"    if {segoe_only!r}: sys.exit(0)\n"
            "    app.setFont(default)\n"
            f"import {module} as t\n"
            f"assert QApplication.primaryScreen().devicePixelRatio() == {scale}\n"
            f"print('FAILURES' + json.dumps({call}), flush=True)\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=240)
    if "NOFONT" in done.stdout and segoe_only:
        pytest.skip("no Segoe UI here")
    lines = [line for line in done.stdout.splitlines() if line.startswith("FAILURES")]
    assert lines, f"the check did not run:\n{done.stdout[-2000:]}\n{done.stderr[-3000:]}"
    return json.loads(lines[-1][len("FAILURES"):])


def test_the_card_is_centred_and_nothing_is_cut_at_125_percent(tmp_path):
    """The same at 125 % Windows scaling (in Segoe UI where it is there)."""
    failures = run_scaled(tmp_path, 1.25, "t.run_checks()")
    assert not failures, "\n".join(failures[:40])


@pytest.mark.parametrize("scale", [1, 1.25])
def test_a_hosts_slots_in_segoe_ui_at_100_and_125_percent(tmp_path, scale):
    """The slots in Windows' own font, measured against Qt's own layout of the
    page: what each shows. The shortcuts go first, then the tiles' lines of text,
    then the name."""
    six = os.name == "nt"                    # (Windows has two shells, and the tile for both)
    expect = {(932, 567): "keys", (719, 416): "card" if six else "keys",
              (719, 303): "compact" if six else "card", (600, 250): "compact", LARGE: "keys"}
    failures = run_scaled(tmp_path, scale, f"t.run_slot_checks({expect!r})", segoe_only=True)
    assert not failures, "\n".join(failures[:40])


@pytest.mark.parametrize("scale", [1, 1.25])
def test_a_host_with_its_own_look_cuts_nothing(tmp_path, scale):
    """theme="inherit": no stylesheet of NikShBridge's, the host's font."""
    failures = run_scaled(tmp_path, scale, "t.inherit_failures()")
    assert not failures, "\n".join(failures[:40])


def inherit_failures():
    from shellcentral.gui import NikShBridgeWidget
    failures = []
    for saved in (0, 4):
        host = QMainWindow()
        widget = NikShBridgeWidget(host, theme="inherit")
        host.setCentralWidget(widget)
        widget._win.store.sessions = some_sessions(saved)
        widget._win.refresh_sessions()
        host.show()
        try:
            for pinned in (False, True):
                pin_sessions(widget._win, pinned)
                failures += check_window(widget._win, host, SIZES, f"{saved} saved, own look, "
                                                                   f"pinned={pinned}")
            pin_sessions(widget._win, False)
        finally:
            widget.shutdown()
            host.hide()
            host.deleteLater()
        settle()
    return failures


def wrapped_width(tile):
    """How wide a tile must be for its title to wrap word by word."""
    row = tile.layout()
    margins = row.contentsMargins()
    title = tile.findChild(QLabel, "startTileTitle")
    badge = tile.findChild(QToolButton, "startTileIcon")
    return (margins.left() + badge.width() + row.spacing()
            + max(title.fontMetrics().horizontalAdvance(word) for word in title.text().split())
            + margins.right() + 2)


def test_the_tiles_stack_in_one_column_when_two_would_cut_their_titles(saved_settings):
    from shellcentral.gui.start_page import _TILE_MIN_WIDTH
    win = desktop_window()
    try:
        home = win._home
        tiles = list(home._shown_tiles())
        grid = home.card.findChildren(QGridLayout)[0]

        def columns():
            settle()
            return len({tile.x() for tile in tiles})

        def two_fit():
            """Do two tiles fit side by side, their titles whole word by word?"""
            margins = home.card.layout().contentsMargins()
            inner = home.card.contentsRect().width() - margins.left() - margins.right()
            need = max(_TILE_MIN_WIDTH, *(wrapped_width(tile) for tile in tiles))
            return inner >= 2 * need + grid.horizontalSpacing()

        seen = set()
        for width, pinned in ((1400, False), (900, False), (820, True), (780, True),
                              (740, True), (700, True), (600, True), (560, True)):
            # tall enough for the card with its lines, also in one column
            win.resize(width, 1300)
            pin_sessions(win, pinned)
            settle()
            assert home.layout_name in ("keys", "card")
            assert columns() == (2 if two_fit() else 1), (width, pinned)
            seen.add(columns())
            assert not cut_text(home), (width, pinned)
            # in their order: across, then down
            assert sorted(tiles, key=lambda t: (t.y(), t.x())) == tiles
        assert seen == {1, 2}              # (a narrow page: one column)
        pin_sessions(win, False)
    finally:
        win.hide()
        win.deleteLater()


def test_the_card_is_centred_right_after_opening_and_after_the_last_tab_closes(
        saved_settings):
    win = desktop_window()
    try:
        win.resize(1200, 800)
        assert max(map(abs, centre_offsets(win, win))) <= 1, centre_offsets(win, win)
        win.open_home()                            # File › Start page: a tab
        settle()
        win._close_tab(win.tabs.indexOf(win._start_tab))
        win.resize(1300, 900)                      # resized while it was hidden
        settle()
        assert win._content.currentWidget() is win._home
        assert max(map(abs, centre_offsets(win, win))) <= 1, centre_offsets(win, win)
    finally:
        win.hide()
        win.deleteLater()


def centre_failures():
    """The page in the window's content and as a tab, with nothing and with some
    sessions saved, the Sessions panel closed and open, after a theme change
    and at every few pixels of width and height, through every layout."""
    from shellcentral.gui import settings
    from shellcentral.gui.start_page import LAYOUTS
    failures = []
    win = desktop_window()
    win.resize(1366, 700)
    real, saved_before = win._all_sessions, list(win.store.sessions)
    try:
        for saved in (0, 4):
            win.store.sessions = some_sessions(saved)
            win.refresh_sessions()
            for name in ("light", "dark"):
                win.set_theme(name)
                for panel in ("closed", "open"):
                    win.toggle_sidebar(panel == "open")
                    failures += [f"{saved} saved, {name}, {panel}: {p}"
                                 for p in off_centre(win._home)]
                win.toggle_sidebar(False)
        page, seen = win._home, set()
        for width, height in ([(w, 700) for w in range(1200, 500, -13)]
                              + [(1100, h) for h in range(720, 180, -11)]
                              + [(719, h) for h in range(460, 320, -9)]):
            win.resize(width, height)
            failures += [f"{win.width()}x{win.height()} {page.layout_name}: {p}"
                         for p in off_centre(page)]
            seen.add(page.layout_name)
        assert seen == set(LAYOUTS), seen
        from test_turboadb_layout import _Page
        win.resize(1366, 700)
        tab = _Page()
        win._host_session_widget(tab, "fake", name="fake")
        win.open_home()
        for name in ("light", "dark"):
            win.set_theme(name)
            failures += [f"the Start tab, {name}: {p}" for p in off_centre(win._start_tab)]
        win._close_tab(win.tabs.indexOf(win._start_tab))
        win._close_session_widget(tab)
        assert real() == []
    finally:
        win.store.sessions = saved_before
        win.hide()
        win.deleteLater()
        settings.save({"theme": "dark", "sessions_shown": False})
    settle()
    return failures


@pytest.mark.parametrize("scale", [1, 1.25])
def test_the_welcome_text_is_in_the_middle_on_every_screen(tmp_path, scale):
    """The name and the Shortcuts heading stood at the card's left edge, the
    shortcuts in two columns as wide as the card."""
    failures = run_scaled(tmp_path, scale, "t.centre_failures()")
    assert not failures, "\n".join(failures[:40])


def font_change_failures():
    """Pages 1000 px wide, 600 to 700 px high: a theme's larger fonts, then a
    refresh at once (as the window does after a theme change); the pages that
    kept a scroll bar although a layout fits."""
    from PySide6.QtTest import QTest
    from shellcentral.gui.start_page import StartPage
    failures = []
    win = desktop_window()
    base = win.styleSheet()
    big = base + (" QLabel#startTileTitle { font-size: 12pt; } QLabel#startTileText { font-size: 11pt; }"
                  " QLabel#startKeyText { font-size: 12pt; } QLabel#startName { font-size: 22pt; }")
    try:
        for height in range(600, 700, 2):
            page = StartPage(win)
            try:
                page.setStyleSheet(base)
                page.resize(1000, height)
                page.show()
                settle()
                page.setStyleSheet(big)
                page.refresh()
                settle()
                QTest.qWait(30)
                settle()
                if any(scroll_bars(page)):
                    fits = fitting_layout(page)
                    if fits:
                        failures.append(f"1000x{height}: {page.layout_name} with a scroll "
                                        f"bar, though {fits} fits")
            finally:
                page.hide()
                page.deleteLater()
                settle()
    finally:
        win.hide()
        win.deleteLater()
    settle()
    return failures


def test_larger_fonts_then_a_refresh_leave_no_needless_scroll_bar(tmp_path):
    """The sizes a refresh measured right after a theme's new fonts (before the
    tiles' and shortcuts' own layouts had them) were kept: at 1000 x 636, in
    Segoe UI, the compact card showed with a scroll bar though it fits."""
    failures = run_scaled(tmp_path, 1, "t.font_change_failures()", segoe_only=True)
    assert not failures, "\n".join(failures[:40])

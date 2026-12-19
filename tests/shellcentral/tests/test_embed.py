"""NikShBridgeWidget: the whole GUI as a child widget of somebody else's
application. Sessions run against the loopback SSH server."""

from __future__ import annotations

import importlib.util
import inspect
import os
import sys
import time

import pytest
from qtwait import pump as qt_pump  # noqa: E402 - (an event loop: QTest.qWait starves threads)

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtGui import QShortcut  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLineEdit, QMainWindow, QVBoxLayout, QWidget)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        qt_pump(25)
    return predicate()


def flush_deletes():
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()


@pytest.fixture(autouse=True)
def _clean_settings(qapp):
    """Each test starts from the defaults for what these tests change, and leaves
    every setting as it found it (a changed terminal font size used to change the
    terminal width for the tests that run next)."""
    from shellcentral.gui import settings, theme
    before = settings.load()
    settings.save({"theme": "dark"})
    yield
    theme.set_active(None)
    settings.save(before)


@pytest.fixture()
def host(qapp):
    """A host application's window, with a central page NikShBridge goes on."""
    window = QMainWindow()
    window.setWindowTitle("Host")
    page = QWidget()
    QVBoxLayout(page)
    window.setCentralWidget(page)
    window.resize(1000, 700)
    window.show()
    yield window
    window.hide()
    window.deleteLater()
    qt_pump(30)


@pytest.fixture()
def embed(host):
    from shellcentral.gui import NikShBridgeWidget, qtutil
    made = []

    def make(**options):
        widget = NikShBridgeWidget(host.centralWidget(), **options)
        host.centralWidget().layout().addWidget(widget)
        made.append(widget)
        QApplication.processEvents()
        return widget
    yield make
    for widget in made:
        widget.shutdown()
    assert qtutil.wait_for_teardowns(10)
    # a connect still in flight was parked: let it finish against the live server
    # (requested before this fixture, so torn down after it), not leak into the
    # next test as a retry loop against a closed port
    assert wait_until(lambda: not qtutil._PARKED, 30), \
        f"still parked: {[type(t).__name__ for t in qtutil._PARKED]}"


@pytest.fixture()
def window(qapp):
    """The desktop app's window."""
    from shellcentral.gui.main_window import MainWindow

    class Window(MainWindow):
        def closeEvent(self, event):
            event.accept()

    win = Window()
    win.show()
    yield win
    win.shut_down()
    win.hide()
    win.deleteLater()
    qt_pump(50)


# ------------------------------------------------------------------ the start page
def test_the_start_page_shows_while_nothing_is_open(window):
    home = window._home
    assert window.tabs.count() == 0                         # it is not a tab
    assert window._content.currentWidget() is home
    assert set(home.tiles) >= {"ssh", "serial", "local", "server"}


# ------------------------------------------------------------------ good guest
def test_a_hosted_gui_leaves_the_application_alone(qapp, host, embed):
    from shellcentral.gui import theme
    qapp.setStyleSheet("QPushButton { color: red; }")
    icon = qapp.windowIcon().cacheKey()
    try:
        turbo = embed()
        turbo.main_window.apply_theme("light")
        turbo.main_window._apply_app_icon()                 # what showEvent re-asserts
        assert qapp.styleSheet() == "QPushButton { color: red; }"
        assert qapp.windowIcon().cacheKey() == icon
        assert host.windowTitle() == "Host"
        assert not turbo.main_window.isWindow()
        assert turbo.main_window.window() is host
        assert turbo.main_window.styleSheet() == theme.stylesheet("light")
    finally:
        qapp.setStyleSheet("")


def test_the_desktop_app_still_themes_the_whole_application(qapp, window):
    from shellcentral.gui import theme
    assert not window.embedded and window.isWindow()
    assert qapp.styleSheet() == theme.stylesheet("dark")
    assert window.named_actions["updates"]
    qapp.setStyleSheet("")


def test_nothing_hosted_quits_the_application(qapp, embed, monkeypatch):
    quits = []
    monkeypatch.setattr(QApplication, "quit", lambda *a: quits.append(a))
    turbo = embed()
    turbo.main_window.close()
    turbo.shutdown()
    assert quits == []


def test_no_exit_and_no_self_update_when_hosted(embed):
    turbo = embed()
    texts = [a.text() for m in turbo.menus() for a in m.actions()]
    assert "Exit" not in texts and "Check for updates…" not in texts
    assert "updates" not in turbo.action_names()
    assert "updates" in turbo.main_window.hidden_home_cards()
    assert "Exit" not in [row.source.text() for row in turbo.main_window._new_rows]


def test_shortcuts_only_work_inside_the_widget(embed):
    turbo = embed()
    win = turbo.main_window
    own = [s for s in win.findChildren(QShortcut) if s.parent() is win]
    assert own and all(s.context() == Qt.WidgetWithChildrenShortcut for s in own)
    with_keys = [a for m in turbo.menus() for a in m.actions() if not a.shortcut().isEmpty()]
    assert with_keys
    for action in with_keys:
        assert action.shortcutContext() == Qt.WidgetWithChildrenShortcut
        assert action in win.actions()                     # or that context never matches


def test_a_host_shortcut_still_fires_with_the_focus_outside(qapp, host, embed):
    turbo = embed()
    fired = []
    outside = QLineEdit(host.centralWidget())
    host.centralWidget().layout().addWidget(outside)
    # Ctrl+N is also File → New session: hosted, it must not be taken from the host
    shortcut = QShortcut("Ctrl+N", host, activated=lambda: fired.append(True))
    host.activateWindow()
    QTest.qWaitForWindowActive(host, 2000)
    outside.setFocus()
    QApplication.processEvents()
    if not outside.hasFocus():
        shortcut.setParent(None)
        pytest.skip("this platform plugin does not give windows the keyboard")
    called = []
    turbo.main_window.new_session = lambda *a, **k: called.append(True)
    QTest.keyClick(outside, "n", Qt.ControlModifier)
    assert fired == [True] and called == []
    shortcut.setParent(None)


def test_chrome_is_the_hosts_choice(embed):
    turbo = embed(menu_bar=False, ribbon=False, sidebar=False, log_dock=False,
                  status_bar=False, home=False)
    win = turbo.main_window
    sessions = win._sessions_handle
    assert not any(p.isVisible() for p in (win.menuBar(), win._ribbon, win._new_button,
                                           sessions, win._sidebar_dock, win._log_dock,
                                           win._log_chip, win.statusBar()))
    assert win.tabs.count() == 0
    assert win._content.currentWidget() is win.tabs        # no start page either
    turbo.set_chrome(sidebar=True)
    assert sessions.isVisible() and not win._ribbon.isVisible()
    assert turbo.menus()                                   # still there for the host


def test_docks_cannot_float_out_of_the_host(embed):
    from PySide6.QtWidgets import QDockWidget
    win = embed().main_window
    for dock in (win._sidebar_dock, win._log_dock):
        assert not dock.features() & QDockWidget.DockWidgetFloatable


def test_actions_join_the_hosts_toolbar(host, embed):
    turbo = embed()
    toolbar = host.addToolBar("host")
    toolbar.addAction(turbo.action("session"))
    assert turbo.action("session") in toolbar.actions()
    with pytest.raises(KeyError, match="no action"):
        turbo.action("nonsense")


def test_settings_dialog_defers_to_the_host(embed):
    from shellcentral.gui.settings_dialog import SettingsDialog
    dlg = SettingsDialog(embed(theme="light").main_window)
    names = [dlg.nav.item(i).text() for i in range(dlg.nav.count())]
    assert "Startup" not in names
    assert not dlg.theme.isEnabled()
    assert dlg.theme.currentData() == "light"
    result = dlg.result_settings()
    assert not {"theme", "open_docs_first_run"} & set(result)
    dlg.done(0)
    dlg.deleteLater()


def test_a_file_editor_dialog_keeps_the_theme(embed):
    from shellcentral.gui import qtutil
    win = embed().main_window
    inner = QWidget(win)
    assert inner.window() is not win                       # the host's window...
    assert qtutil.owner_window(inner) is win               # ...is not who we want


# ------------------------------------------------------------------ theme
def test_a_theme_set_by_the_host_is_not_saved(embed):
    from shellcentral.gui import settings, theme
    settings.save({"theme": "light"})                     # the user's own choice
    turbo = embed(theme="dark")
    assert theme.current_name() == "dark" and turbo.current_theme() == "dark"
    assert not turbo.main_window._theme_act.isVisible()
    turbo.set_theme("light")
    turbo.set_theme("dark")
    assert turbo.current_theme() == "dark" and settings.get("theme") == "light"
    turbo.shutdown()
    assert theme.current_name() == "light"
    settings.save({"theme": "dark"})


def test_a_retired_theme_opens_as_the_one_of_its_kind(embed):
    """1.2 keeps Black and White: a host or a saved setting may still name a
    theme of 1.1 (or a label); it opens as Black or White, never an error."""
    from shellcentral.gui import options, theme
    assert theme.THEME_NAMES == ["dark", "light"]
    assert [theme.resolve_name(n) for n in ("nord", "dracula", "midnight", "Black")] == ["dark"] * 4
    assert [theme.resolve_name(n) for n in ("paper", "solarized-light", "White")] == ["light"] * 3
    assert theme.resolve_name("no-such", None) is None
    turbo = embed(theme="nord")
    assert turbo.current_theme() == "dark"
    turbo.set_theme("paper")
    assert turbo.current_theme() == "light"
    with pytest.raises(ValueError):
        turbo.set_theme("no-such")
    args = options.parse(["--control", "stdio", "--theme", "midnight"])    # not an error
    assert args.theme == "midnight"


def test_a_host_theme_lasts_while_any_widget_using_it_is_alive(embed):
    from shellcentral.gui import theme
    first = embed(theme="light")
    embed(theme="light")
    first.shutdown()
    assert theme.current_name() == "light"


def test_the_settings_dialog_never_restyles_the_host(qapp, embed, monkeypatch):
    from shellcentral.gui.settings_dialog import SettingsDialog
    win = embed().main_window
    dlg = SettingsDialog(win)

    def broken(_name):
        raise RuntimeError("boom")
    monkeypatch.setattr(win, "apply_theme", broken)
    qapp.setStyleSheet("QPushButton { color: red; }")
    try:
        dlg._apply_theme_live("light")
        assert qapp.styleSheet() == "QPushButton { color: red; }"
    finally:
        qapp.setStyleSheet("")
        dlg.done(0)
        dlg.deleteLater()


def test_inherit_keeps_the_hosts_styling(embed):
    from shellcentral.gui import settings, theme
    from PySide6.QtCore import Qt
    turbo = embed(theme="inherit")
    assert turbo.main_window.styleSheet() == ""
    # nor a font of its own: the host's comes through (theme.ui_font is for
    # NikShBridge's own look)
    assert not turbo.main_window.testAttribute(Qt.WA_SetFont)
    assert turbo.current_theme() == "inherit"
    assert theme.current_name() in ("dark", "light") and settings.get("theme") == "dark"


def dark_palette():
    from PySide6.QtGui import QColor, QPalette
    palette = QPalette()
    for role, color in ((QPalette.Window, "#1e1e1e"), (QPalette.WindowText, "#e0e0e0"),
                        (QPalette.Base, "#121212"), (QPalette.AlternateBase, "#1a1a1a"),
                        (QPalette.Text, "#e0e0e0"), (QPalette.Button, "#2a2a2a"),
                        (QPalette.ButtonText, "#e0e0e0"), (QPalette.Highlight, "#2a82da"),
                        (QPalette.HighlightedText, "#ffffff")):
        palette.setColor(role, QColor(color))
    return palette


@pytest.fixture()
def app_look(qapp):
    """Set the application's style, palette and stylesheet for one test, as a
    host does, and put back exactly what was there."""
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QStyleFactory
    sheet = qapp.styleSheet()
    qapp.setStyleSheet("")                       # (the style's own name shows then)
    before = (qapp.style().objectName(), QPalette(qapp.palette()))

    def apply(style="Fusion", palette=None, stylesheet=""):
        qapp.setStyle(QStyleFactory.create(style))
        qapp.setPalette(palette or dark_palette())
        qapp.setStyleSheet(stylesheet)
    yield apply
    qapp.setStyleSheet("")
    qapp.setPalette(before[1])
    qapp.setStyle(QStyleFactory.create(before[0]) or QStyleFactory.create("Windows"))
    qapp.setStyleSheet(sheet)


# what a dark host's stylesheet may do: style check boxes, leave radio buttons
# to the style (Fusion then drew no ring on the dark background)
HOST_SHEET = ("QWidget { background: #1e1e1e; color: #e0e0e0; }\n"
              "QCheckBox::indicator { width: 16px; height: 16px; "
              "border: 2px solid #c0c0c0; border-radius: 4px; }\n"
              "QCheckBox::indicator:checked { background: #2a82da; border-color: #2a82da; }")


def visible(image, background, minimum=2.5) -> int:
    """Pixels of *image* that stand out from *background*."""
    from shellcentral.gui.theme import contrast
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            if c.alpha() > 128 and contrast(c.name(), background) >= minimum:
                count += 1
    return count


def accent_pixels(image, accent="#2a82da") -> int:
    from shellcentral.gui.theme import contrast
    return sum(1 for y in range(image.height()) for x in range(image.width())
               if contrast(image.pixelColor(x, y).name(), accent) < 1.15)


def indicator_image(button, within=None):
    """The indicator of a radio button / check box, as drawn (not its text);
    *within*: grabbed from that ancestor, with what lies under it."""
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QStyle, QStyleOptionButton
    option = QStyleOptionButton()
    option.initFrom(button)
    element = (QStyle.SE_RadioButtonIndicator if isinstance(button, _radio())
               else QStyle.SE_CheckBoxIndicator)
    rect = button.style().subElementRect(element, option, button)
    area = QRect(rect.x() - 1, rect.y() - 1, rect.width() + 2, rect.height() + 2)
    if within is not None:
        area.moveTopLeft(button.mapTo(within, area.topLeft()))
        return within.grab(area).toImage()
    return button.grab(area).toImage()


def _radio():
    from PySide6.QtWidgets import QRadioButton
    return QRadioButton


@pytest.mark.parametrize("stylesheet", [HOST_SHEET, ""], ids=["host-sheet", "no-sheet"])
def test_radio_rings_and_check_boxes_show_on_a_dark_host(app_look, embed, stylesheet):
    """The Connect dialog of NikShBridge in a dark Fusion host that keeps its own
    look: an unticked radio button has a ring, a ticked one is filled, and so
    are check boxes — with or without a host stylesheet."""
    from PySide6.QtWidgets import QCheckBox, QRadioButton
    from shellcentral.gui.session_dialog import SessionDialog
    app_look(stylesheet=stylesheet)
    turbo = embed(theme="inherit")
    dlg = SessionDialog(turbo.main_window)
    dlg.show()
    try:
        qt_pump(50)
        radios = [r for r in dlg.findChildren(QRadioButton) if r.isVisible()]
        on = [r for r in radios if r.isChecked()]
        off = [r for r in radios if not r.isChecked()]
        assert on and off
        background = "#1e1e1e"
        for radio in off:                                # a ring, not nothing
            assert visible(indicator_image(radio), background) >= 20, radio.text()
        for radio in on:                                 # filled with the accent
            assert accent_pixels(indicator_image(radio)) >= 30, radio.text()
        box = [b for b in dlg.findChildren(QCheckBox) if b.isVisible()][0]
        box.setChecked(False)
        qt_pump(20)
        assert visible(indicator_image(box), background) >= 20
        box.setChecked(True)
        qt_pump(20)
        assert accent_pixels(indicator_image(box)) >= 30
    finally:
        dlg.done(0)
        dlg.deleteLater()


def test_a_host_stylesheet_that_draws_indicators_keeps_its_own(app_look, embed):
    """The host's ::indicator rule still wins: NikShBridge draws only what the
    host leaves to the style."""
    from PySide6.QtWidgets import QCheckBox
    app_look(stylesheet=HOST_SHEET.replace("#c0c0c0", "#ff00ff"))
    turbo = embed(theme="inherit")
    box = QCheckBox("x", turbo.main_window)
    box.show()
    qt_pump(30)
    image = indicator_image(box)
    magenta = sum(1 for y in range(image.height()) for x in range(image.width())
                  if image.pixelColor(x, y).name() == "#ff00ff")
    assert magenta >= 20


def test_shellcentral_keeps_the_palette_and_font_of_the_host_window(app_look, host, embed):
    """A host that sets its colours and font on its window, not on the
    application: NikShBridge's widgets take them (a stylesheet of NikShBridge's on
    its window would cut them off) and its marks follow a switch to light."""
    from PySide6.QtGui import QColor, QFont, QPalette
    from PySide6.QtWidgets import QCheckBox, QLineEdit, QRadioButton
    app_look(palette=QPalette(QApplication.palette()))  # Fusion, the app's colours
    host.setPalette(dark_palette())
    font = QFont(host.font())
    font.setPointSize(15)
    host.setFont(font)
    turbo = embed(theme="inherit")
    win = turbo.main_window
    field = QLineEdit(win)
    radio = QRadioButton("off", win)
    box = QCheckBox("on", win)
    box.setChecked(True)
    for w in (field, radio, box):
        w.show()
    radio.move(0, 40)
    box.move(0, 80)
    qt_pump(30)
    assert field.palette().color(QPalette.Base).name() == "#121212"
    assert field.font().pointSize() == 15 and radio.font().pointSize() == 15
    assert visible(indicator_image(radio), "#121212") >= 20
    assert accent_pixels(indicator_image(box)) >= 30

    light = QPalette(dark_palette())
    for role, color in ((QPalette.Window, "#f0f0f0"), (QPalette.Base, "#ffffff"),
                        (QPalette.Text, "#202020"), (QPalette.WindowText, "#202020")):
        light.setColor(role, QColor(color))
    host.setPalette(light)
    qt_pump(30)
    assert field.palette().color(QPalette.Base).name() == "#ffffff"
    assert visible(indicator_image(radio), "#ffffff") >= 20


def test_a_theme_of_its_own_gives_the_marks_back(app_look, embed):
    from PySide6.QtWidgets import QCheckBox
    app_look()
    turbo = embed(theme="inherit")
    box = QCheckBox("x", turbo.main_window)
    box.show()
    qt_pump(20)
    assert box.property("shellcentral_indicator")
    turbo.set_theme("light")
    assert not box.property("shellcentral_indicator")
    assert turbo.main_window.styleSheet()


def magenta_pixels(image) -> int:
    return sum(1 for y in range(image.height()) for x in range(image.width())
               if image.pixelColor(x, y).name() == "#ff00ff")


def test_a_host_stylesheet_set_later_still_wins(qapp, app_look, embed):
    """A host that switches theme by setting its stylesheet after NikShBridge's
    marks were drawn: the host's rule takes over (Qt leaves a widget with a
    style of its own out of a new application stylesheet)."""
    from PySide6.QtWidgets import QCheckBox
    app_look(stylesheet="")
    turbo = embed(theme="inherit")
    box = QCheckBox("x", turbo.main_window)
    box.show()
    qt_pump(30)
    assert box.property("shellcentral_indicator")
    qapp.setStyleSheet(HOST_SHEET.replace("#c0c0c0", "#ff00ff"))
    qt_pump(30)
    assert magenta_pixels(indicator_image(box)) >= 20
    qapp.setStyleSheet("")                              # and back: NikShBridge's ring
    qt_pump(30)
    assert magenta_pixels(indicator_image(box)) == 0
    assert visible(indicator_image(box), "#121212") >= 20


def counting_box(window):
    """A check box in *window* that notes each style it is given, and whether a
    restyle of the host was under way (``box.inside``) at that moment."""
    from PySide6.QtWidgets import QCheckBox

    class Box(QCheckBox):
        inside = False
        given = None

        def setStyle(self, style):  # noqa: N802 - Qt API
            self.given.append(self.inside)
            super().setStyle(style)
    box = Box("x", window)
    box.given = []
    box.show()
    qt_pump(30)
    assert box.property("shellcentral_indicator")
    return box


def test_marks_are_never_restyled_inside_the_hosts_own_restyle(qapp, app_look, embed):
    """Qt sends StyleChange while the host's setStyleSheet is still walking its
    widgets: giving our boxes their style in there nests one repolish in
    another. It waits for the event loop, once for several restyles."""
    app_look(stylesheet="")
    turbo = embed(theme="inherit")
    box = counting_box(turbo.main_window)
    box.given.clear()
    box.inside = True
    for colour in ("#111111", "#222222", "#333333"):
        qapp.setStyleSheet(f"QLabel {{ color: {colour}; }}")
    box.inside = False
    assert box.given == []
    qt_pump(30)
    assert box.given == [False]                         # three restyles, one round


def test_the_same_style_is_not_given_again(qapp, app_look, embed):
    """A change of the window that leaves the application's style and stylesheet
    as they are (its font, its own stylesheet) gives no box its style again."""
    from shellcentral.gui import indicators
    app_look(stylesheet="")
    turbo = embed(theme="inherit")
    box = counting_box(turbo.main_window)
    box.given.clear()
    for _ in range(5):
        QApplication.sendEvent(turbo.main_window, QEvent(QEvent.StyleChange))
        qt_pump(5)
    indicators.follow(turbo.main_window)
    qt_pump(5)
    assert box.given == []


def test_a_stylesheet_of_the_hosts_window_set_later_still_wins(app_look, host, embed):
    """The same for a host that styles its window instead of the application."""
    from PySide6.QtWidgets import QCheckBox
    app_look(stylesheet="")
    turbo = embed(theme="inherit")
    box = QCheckBox("x", turbo.main_window)
    box.show()
    qt_pump(30)
    host.setStyleSheet(HOST_SHEET.replace("#c0c0c0", "#ff00ff"))
    qt_pump(30)
    assert magenta_pixels(indicator_image(box)) >= 20
    host.setStyleSheet("")
    qt_pump(30)
    assert magenta_pixels(indicator_image(box)) == 0
    assert visible(indicator_image(box), "#121212") >= 20


def test_a_window_deleted_before_its_marks_are_restyled(qapp, app_look, embed):
    app_look(stylesheet="")
    turbo = embed(theme="inherit")
    counting_box(turbo.main_window)
    qapp.setStyleSheet("QLabel { color: #123456; }")    # a round is due...
    turbo.shutdown()
    turbo.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)    # ...and it is gone
    qt_pump(30)


def test_the_marks_style_is_never_built_on_the_applications_own(qapp, app_look):
    """QProxyStyle takes the ownership of its base: over QApplication.style() the
    application's style ends up owned twice, an access violation at exit."""
    import shiboken6
    from shellcentral.gui import indicators
    for sheet in ("", "QLabel { color: #e0e0e0; }"):
        app_look(stylesheet=sheet)
        for key in indicators._PALETTE_STYLES:
            base = indicators._style(key).baseStyle()
            assert (shiboken6.getCppPointer(base)[0]
                    != shiboken6.getCppPointer(QApplication.style())[0])


def test_a_host_style_of_its_own_is_left_alone(qapp, app_look, embed):
    """A host with its own style (a proxy, a desktop theme): NikShBridge's marks
    are the host's, as before — only palette-drawn styles get the help."""
    from PySide6.QtWidgets import QCheckBox, QProxyStyle, QStyleFactory
    app_look(stylesheet="")

    class HostStyle(QProxyStyle):
        pass
    qapp.setStyle(HostStyle(QStyleFactory.create("Fusion")))
    turbo = embed(theme="inherit")
    box = QCheckBox("x", turbo.main_window)
    box.show()
    qt_pump(30)
    assert not box.property("shellcentral_indicator")


def test_the_application_filter_goes_with_the_last_window(embed):
    from shellcentral.gui import indicators
    turbo = embed(theme="inherit")
    assert indicators._installed
    turbo.set_theme("light")                             # a look of its own
    assert not indicators._installed
    turbo.set_theme("inherit")
    assert indicators._installed
    turbo.shutdown()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()
    assert not indicators._installed
    for _ in range(5):                                  # no pile of filters
        turbo2 = embed(theme="inherit")
        turbo2.set_theme("light")
    from shellcentral.gui.indicators import _Polisher
    assert len([c for c in QApplication.instance().children()
                if isinstance(c, _Polisher)]) == 1


def test_the_style_behind_a_host_stylesheet_decides(qapp, app_look, embed):
    """Behind an application stylesheet: a host's own style is still left
    alone, and a palette-drawn one still gets the help."""
    from PySide6.QtWidgets import QCheckBox, QProxyStyle, QStyleFactory
    app_look(stylesheet="")

    class HostStyle(QProxyStyle):
        pass
    qapp.setStyle(HostStyle(QStyleFactory.create("Fusion")))
    qapp.setStyleSheet("QLabel { color: #e0e0e0; }")
    turbo = embed(theme="inherit")
    box = QCheckBox("x", turbo.main_window)
    box.show()
    qt_pump(20)
    assert not box.property("shellcentral_indicator")
    qapp.setStyleSheet("")
    qapp.setStyle(QStyleFactory.create("Windows"))
    qapp.setStyleSheet("QLabel { color: #e0e0e0; }")
    qt_pump(20)
    other = QCheckBox("y", turbo.main_window)
    other.show()
    qt_pump(20)
    assert other.property("shellcentral_indicator")


@pytest.mark.parametrize("look", ["light-transparent", "dark-tint", "dark-sheet-only",
                                  "dark-sheet-gradient"])
def test_an_empty_mark_over_a_see_through_background_is_not_solid(app_look, embed, look):
    """A host stylesheet's see-through background on check boxes: the empty
    mark shows the background, not a solid black (or white) disc."""
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QRadioButton
    if look == "light-transparent":
        light = QPalette(dark_palette())
        for role, color in ((QPalette.Window, "#f0f0f0"), (QPalette.Base, "#ffffff"),
                            (QPalette.Text, "#202020"), (QPalette.WindowText, "#202020")):
            light.setColor(role, QColor(color))
        page, sheet = "#f0f0f0", ("QWidget { background: #f0f0f0; color: #202020; }\n"
                                  "QRadioButton, QCheckBox { background: transparent; }")
        app_look(palette=light, stylesheet=sheet)
    elif look == "dark-tint":
        page, sheet = "#1e1e1e", ("QWidget { background: #1e1e1e; color: #e0e0e0; }\n"
                                  "QRadioButton, QCheckBox "
                                  "{ background: rgba(255, 255, 255, 12); }")
        app_look(stylesheet=sheet)
    else:                    # dark by its stylesheet alone, the app palette light
        fill = ("transparent" if look == "dark-sheet-only" else
                "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #202020, stop:1 #181818)")
        page = "#1e1e1e"
        sheet = ("QWidget { background: #1e1e1e; color: #e0e0e0; }\n"
                 f"QRadioButton, QCheckBox {{ background: {fill}; }}")
        light = QPalette()                              # Qt's own light colours
        light.setColor(QPalette.Highlight, QColor("#2a82da"))
        app_look(palette=light, stylesheet=sheet)
    turbo = embed(theme="inherit")
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtWidgets import QWidget as _Pad
    pad = _Pad(turbo.main_window)              # a plain patch of the page, nothing else
    pad.setAttribute(_Qt.WA_StyledBackground, True)
    pad.setGeometry(300, 300, 200, 60)
    pad.show()
    radio = QRadioButton("off", pad)
    radio.move(10, 10)
    radio.show()
    qt_pump(30)
    image = indicator_image(radio)             # (the button alone: no page under it)
    centre = image.pixelColor(image.width() // 2, image.height() // 2)
    from shellcentral.gui.theme import contrast
    solid = centre.alpha() >= 128 and contrast(centre.name(), page) >= 1.15
    assert not solid, f"a solid {centre.name()} disc on {page}"
    # and a ring that shows on the page, seen with the page under it
    seen = indicator_image(radio, within=pad)
    assert seen.pixelColor(0, 0).name() == page         # (the page is under it)
    assert visible(seen, page) >= 15, "no ring on the page"


def test_a_box_polished_before_it_joins_the_window_gets_the_marks(app_look, embed):
    from PySide6.QtWidgets import QCheckBox
    app_look()
    turbo = embed(theme="inherit")
    box = QCheckBox("late")
    box.sizeHint()                                      # polished on its own
    box.setParent(turbo.main_window)
    box.show()
    qt_pump(20)
    assert box.property("shellcentral_indicator")


def test_the_ring_takes_the_text_colour_when_the_palette_is_flat(qapp):
    from PySide6.QtGui import QColor, QPalette
    from shellcentral.gui.indicators import indicator_colors
    flat = dark_palette()
    flat.setColor(QPalette.Text, QColor("#2c2c2c"))      # text barely off the base
    flat.setColor(QPalette.HighlightedText, QColor("#2a82da"))   # and on the accent
    colors = indicator_colors(flat)
    assert colors["edge"] == "#ffffff"                   # the text would not show
    assert colors["on_accent"] in ("#ffffff", "#000000")
    usable = dark_palette()
    usable.setColor(QPalette.Base, QColor("#1e1e1e"))
    usable.setColor(QPalette.Text, QColor("#9a9a9a"))
    assert indicator_colors(usable)["edge"] in ("#9a9a9a", "#5c5c5c")


def test_set_theme_is_the_users_choice_when_the_host_set_none(embed):
    from shellcentral.gui import settings, theme
    turbo = embed()
    seen = []
    turbo.theme_changed.connect(seen.append)
    turbo.set_theme("light")
    assert settings.get("theme") == "light" and seen == ["light"]
    assert turbo.main_window.styleSheet() == theme.stylesheet("light")
    with pytest.raises(ValueError):
        turbo.set_theme("nonsense")


def test_unknown_theme_is_refused_up_front(qapp):
    from shellcentral.gui import NikShBridgeWidget
    with pytest.raises(ValueError, match="unknown theme"):
        NikShBridgeWidget(theme="nonsense")


# ------------------------------------------------------------------ sessions
def _connect(turbo, ssh_server, password="good", **extra):
    return turbo.connect_ssh("127.0.0.1", port=ssh_server.port, username="u",
                             password=password, name="loop", **extra)


def test_a_host_that_deletes_the_widget_ends_every_session(ssh_server, host, qapp, monkeypatch):
    """No shutdown() first: every open session ends and the host's theme choice
    goes, with no error (the first session's ``session_closed``, sent from a
    widget already half gone, raised and left the others as they were)."""
    from shellcentral.gui import NikShBridgeWidget, qtutil, theme
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: errors.append(exc[1]))
    turbo = NikShBridgeWidget(host.centralWidget(), theme="light")
    sessions = [_connect(turbo, ssh_server), _connect(turbo, ssh_server),
                turbo.open_local_terminal()]
    assert wait_until(lambda: all(s.state in ("connected", "open") for s in sessions))
    _connect(turbo, ssh_server).close()  # (the error came once a session had been closed)
    closed = []
    for session in sessions:
        session.closed.connect(lambda s=session: closed.append(s))
    turbo.setParent(None)
    turbo.deleteLater()
    del turbo                            # (the host keeps no reference either)
    flush_deletes()
    assert errors == []
    assert [s.state for s in sessions] == ["closed"] * 3 and len(closed) == 3
    assert theme._active is None
    assert qtutil.wait_for_teardowns(10)


def test_ssh_session_from_code_end_to_end(ssh_server, embed):
    turbo = embed()
    opened, closed, logged, up = [], [], [], []
    turbo.session_opened.connect(opened.append)
    turbo.session_closed.connect(closed.append)
    turbo.log_message.connect(logged.append)

    session = _connect(turbo, ssh_server)
    session.connected.connect(lambda: up.append(True))
    assert opened == [session] and turbo.sessions() == [session]
    assert (session.kind, session.name, session.state) == ("ssh", "loop", "connecting")
    assert turbo.current_session() is session
    with pytest.raises(RuntimeError, match="connecting"):
        session.send_line("too early")                     # would be lost, so it says so

    assert wait_until(lambda: session.state == "connected")
    assert up == [True] and session.handler.is_connected
    assert any("Opening 'loop'" in line for line in logged)

    session.send("typed-from-the-host")
    assert wait_until(lambda: "typed-from-the-host" in session.screen_text())
    session.send(b"raw-bytes")
    assert wait_until(lambda: "raw-bytes" in session.screen_text())

    finished = []
    session.closed.connect(lambda: finished.append(True))
    session.close()
    assert session.state == "closed" and finished == [True]
    assert closed == [session] and turbo.sessions() == []
    with pytest.raises(RuntimeError, match="closed"):
        session.send("x")
    session.close()                                        # twice is fine


def test_a_connection_from_code_leaves_nothing_on_disk(ssh_server, embed):
    from shellcentral.gui import sessions as sessions_mod
    turbo = embed()
    session = _connect(turbo, ssh_server, password="good")
    assert wait_until(lambda: session.state == "connected")
    assert "loop" not in turbo.saved_session_names()
    assert sessions_mod.SessionStore.password("loop") is None
    if os.path.exists(sessions_mod._FILE):
        with open(sessions_mod._FILE, encoding="utf-8") as fh:
            assert '"loop"' not in fh.read()


def test_host_keys_are_checked_unless_the_host_says_otherwise(ssh_server, embed):
    turbo = embed()
    checked = _connect(turbo, ssh_server)
    lab = _connect(turbo, ssh_server, ignore_host_key=True)
    assert checked.widget._cfg.host_key_policy == "auto"   # known_hosts, refuse a change
    assert lab.widget._cfg.host_key_policy == "ignore"
    assert wait_until(lambda: checked.state == lab.state == "connected")


def test_a_session_saved_elsewhere_after_start_can_be_opened(ssh_server, embed):
    from shellcentral.gui.sessions import SessionStore
    turbo = embed()
    other = SessionStore()                                 # e.g. the desktop app
    other.save({"name": "later", "type": "ssh", "host": "127.0.0.1",
                "port": ssh_server.port, "user": "u", "ignore_hostkey": True}, "good")
    try:
        assert "later" in turbo.saved_session_names()
        session = turbo.open_saved("later")
        assert wait_until(lambda: session.state == "connected")
    finally:
        other.delete("later")


def test_failed_login_is_reported(ssh_server, embed):
    turbo = embed()
    session = _connect(turbo, ssh_server, password="WRONG")
    reasons = []
    session.failed.connect(reasons.append)
    assert wait_until(lambda: session.state == "failed")
    assert reasons and "loop" in reasons[0]


def test_open_saved_uses_the_stored_password(ssh_server, embed):
    turbo = embed()
    with pytest.raises(KeyError):
        turbo.open_saved("nobody")
    store = turbo.main_window.store
    store.save({"name": "saved", "type": "ssh", "host": "127.0.0.1",
                "port": ssh_server.port, "user": "u", "ignore_hostkey": True}, "good")
    try:
        assert "saved" in turbo.saved_session_names()
        session = turbo.open_saved("saved")
        assert wait_until(lambda: session.state == "connected")
    finally:
        store.delete("saved")


def test_activate_brings_a_tab_forward_and_current_changes_are_reported(ssh_server, embed):
    turbo = embed()
    first = _connect(turbo, ssh_server)
    second = _connect(turbo, ssh_server)
    current = []
    turbo.current_session_changed.connect(current.append)
    assert turbo.current_session() is second
    first.activate()
    assert turbo.current_session() is first and current == [first]
    assert wait_until(lambda: first.state == second.state == "connected")


def test_set_focus_lands_in_the_terminal(ssh_server, host, embed):
    turbo = embed()
    session = _connect(turbo, ssh_server)
    host.activateWindow()
    QTest.qWaitForWindowActive(host, 2000)
    session.terminal.clearFocus()
    turbo.setFocus()
    QApplication.processEvents()
    if QApplication.focusWidget() is None:
        pytest.skip("this platform plugin does not give windows the keyboard")
    assert QApplication.focusWidget() is session.terminal


# ------------------------------------------------------------------ lifetime
def test_shutdown_closes_everything_and_is_final(ssh_server, embed):
    from shellcentral.gui import qtutil
    turbo = embed()
    session = _connect(turbo, ssh_server)
    assert wait_until(lambda: session.state == "connected")
    handler = session.handler
    closed = []
    turbo.session_closed.connect(closed.append)

    turbo.shutdown()
    turbo.shutdown()
    assert turbo.is_shut_down and session.state == "closed" and closed == [session]
    assert turbo.main_window.tabs.indexOf(session.widget) == -1
    assert qtutil.wait_for_teardowns(10) and not handler.is_connected
    for call in (lambda: turbo.connect_ssh("x"), turbo.open_local_terminal,
                 lambda: turbo.open_saved("x"), lambda: turbo.set_theme("dark")):
        with pytest.raises(RuntimeError, match="shut down"):
            call()


def _hosted(qapp, ssh_server):
    from shellcentral.gui import NikShBridgeWidget
    parent = QWidget()
    QVBoxLayout(parent)
    turbo = NikShBridgeWidget(parent)
    parent.layout().addWidget(turbo)
    session = _connect(turbo, ssh_server)
    assert wait_until(lambda: session.state == "connected")
    return parent, turbo, session, session.handler


def _closed_cleanly(turbo, session, handler):
    from shellcentral.gui import embed, qtutil
    assert turbo.is_shut_down and id(turbo) not in embed._LIVE
    assert session.state == "closed"
    assert wait_until(lambda: qtutil.wait_for_teardowns(0.1) and not handler.is_connected)


def test_deleting_a_parent_closes_the_sessions(qapp, ssh_server):
    """Qt tears the child down with no event a Python class can see. Sessions own
    running QThreads: losing them unnoticed would abort the whole host process."""
    parent, turbo, session, handler = _hosted(qapp, ssh_server)
    shiboken6.delete(parent)
    _closed_cleanly(turbo, session, handler)


def test_delete_later_closes_the_sessions(qapp, ssh_server):
    parent, turbo, session, handler = _hosted(qapp, ssh_server)
    parent.layout().removeWidget(turbo)
    turbo.setParent(None)
    turbo.deleteLater()
    flush_deletes()
    assert not shiboken6.isValid(turbo)
    _closed_cleanly(turbo, session, handler)
    parent.deleteLater()


def test_dropping_the_last_reference_to_a_parent_closes_the_sessions(qapp, ssh_server):
    import gc
    parent, turbo, session, handler = _hosted(qapp, ssh_server)
    del parent
    gc.collect()
    _closed_cleanly(turbo, session, handler)


def test_a_parentless_widget_the_host_forgot_is_kept_alive(qapp, ssh_server):
    """Its sessions own running QThreads: collecting it would abort the process."""
    import gc
    from shellcentral.gui import NikShBridgeWidget, embed
    turbo = NikShBridgeWidget()
    session = _connect(turbo, ssh_server)
    assert wait_until(lambda: session.state == "connected")
    handler, key = session.handler, id(turbo)
    del turbo
    gc.collect()
    qt_pump(30)
    assert key in embed._LIVE and session.state == "connected"
    embed._LIVE[key].shutdown()
    assert wait_until(lambda: not handler.is_connected)


def test_quitting_the_application_shuts_everything_down(qapp, ssh_server):
    from shellcentral.gui import embed
    parent, turbo, session, handler = _hosted(qapp, ssh_server)
    embed._shutdown_all()                                  # what aboutToQuit runs
    _closed_cleanly(turbo, session, handler)
    assert not handler.is_connected                        # joined, not just started
    parent.deleteLater()


def test_about_to_quit_is_hooked_once(qapp, embed):
    from shellcentral.gui import embed as module
    embed()
    embed()
    assert module._hooked_app is qapp


def test_close_event_on_a_stand_alone_widget_shuts_it_down(qapp):
    from shellcentral.gui import NikShBridgeWidget
    turbo = NikShBridgeWidget()
    turbo.show()
    turbo.close()
    assert turbo.is_shut_down
    turbo.deleteLater()
    qt_pump(30)


def test_confirm_close_asks_only_with_sessions_shown(ssh_server, embed, monkeypatch):
    turbo = embed()
    asked = []

    from shellcentral.gui import main_window as mw

    def answer(box, close):
        asked.append(box.text())
        return False
    monkeypatch.setattr(mw, "_ask", answer)
    assert turbo.confirm_close() is True and asked == []
    _connect(turbo, ssh_server)
    assert turbo.confirm_close() is False and len(asked) == 1 and "1 session" not in asked[0]
    assert "This session is open" in asked[0]


def test_crash_guard_never_replaces_the_hosts_hook(embed, monkeypatch):
    def mine(*_args):
        pass
    monkeypatch.setattr(sys, "excepthook", mine)
    embed()
    assert sys.excepthook is mine


def test_crash_guard_stops_an_uncaught_error_aborting_a_host_with_no_hook(embed, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    turbo = embed()
    assert sys.excepthook is not sys.__excepthook__
    logged = []
    turbo.log_message.connect(logged.append)
    sys.excepthook(ValueError, ValueError("boom"), None)
    assert logged and "boom" in logged[-1]


# ------------------------------------------------------------------ the rest
def test_the_package_exports_the_api_without_importing_qt_eagerly():
    import subprocess
    code = ("import sys, shellcentral.gui; assert 'PySide6' not in sys.modules; "
            "from shellcentral.gui import settings; assert 'PySide6' not in sys.modules; "
            "print(shellcentral.gui.NikShBridgeWidget.__name__); assert 'PySide6' in sys.modules")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "NikShBridgeWidget"


def test_unknown_attribute_is_still_an_attribute_error():
    import shellcentral.gui
    with pytest.raises(AttributeError):
        shellcentral.gui.NoSuchThing


def _public_names(cls):
    qt_overrides = {"sizeHint", "focusInEvent", "closeEvent"}
    for name, member in vars(cls).items():
        if name.startswith("_") or name in qt_overrides:
            continue
        if inspect.isfunction(member) or isinstance(member, property) \
                or type(member).__name__ == "Signal":
            yield name


def test_every_public_name_is_in_the_reference():
    """EMBEDDING.md is the contract: it cannot drift from the code."""
    from shellcentral.gui import EmbeddedSession, NikShBridgeWidget
    with open(os.path.join(ROOT, "EMBEDDING.md"), encoding="utf-8") as fh:
        text = fh.read()
    names = [n for cls in (NikShBridgeWidget, EmbeddedSession) for n in _public_names(cls)]
    assert len(names) > 30
    missing = [n for n in names if f"`{n}" not in text]
    assert not missing, f"not documented in EMBEDDING.md: {missing}"


def test_every_action_name_is_in_the_reference(embed):
    with open(os.path.join(ROOT, "EMBEDDING.md"), encoding="utf-8") as fh:
        text = fh.read()
    missing = [n for n in embed().action_names() if f"`{n}`" not in text]
    assert not missing, f"not documented in EMBEDDING.md: {missing}"


def _load_example(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "examples", f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_embed_example_runs(qapp, ssh_server, monkeypatch):
    window = _load_example("embed_demo").HostWindow()
    window.show()
    try:
        assert window.central.main_window.window() is window
        assert window.menuBar().actions()                  # NikShBridge's menus, in ours
        window.host.setText("127.0.0.1")
        window.user.setText("u")
        window.password.setText("good")
        real = window.central.connect_ssh
        monkeypatch.setattr(window.central, "connect_ssh",
                            lambda host, **kw: real(host, port=ssh_server.port, **kw))
        window.connect_target()
        session = window.central.sessions()[0]
        assert wait_until(lambda: session.state == "connected")
    finally:
        from shellcentral.gui import main_window as mw
        monkeypatch.setattr(mw, "_ask", lambda box, close: True)
        window.close()
    assert window.central.is_shut_down
    window.deleteLater()
    qt_pump(30)


def test_the_library_demo_imports_and_connects(qapp, ssh_server):
    demo = _load_example("pyside6_demo").Demo()
    demo.host.setText("127.0.0.1")
    demo.port.setValue(ssh_server.port)
    demo.user.setText("u")
    demo.password.setText("good")
    demo.on_connect()
    assert wait_until(lambda: demo.btn_run.isEnabled())
    demo.command.setText("echo hi")
    demo.on_run()
    assert wait_until(lambda: "echo hi" in demo.log.toPlainText())
    demo.close()
    demo.deleteLater()
    qt_pump(30)


def test_split_view_menu_actions_skip_the_start_tab(window):
    from shellcentral.gui.vt100 import Vt100Terminal

    class Page(QWidget):
        def close_session(self):
            pass

    page = Page()
    page.term = Vt100Terminal(send_fn=lambda data: None, parent=page)
    window.tabs.addTab(page, "s")
    window.open_home()                                    # a Start tab beside it
    window.toggle_split()
    split = window._split_tab()
    assert split.entries() == [(page, "Terminal")]       # the Start tab is not split
    assert window.tabs.indexOf(window._start_tab) >= 0    # it stays a tab
    assert window._current_session_widget() is page
    window.toggle_split()
    assert window._split_tab() is None and page.term.parentWidget() is page
    page.term.cleanup()

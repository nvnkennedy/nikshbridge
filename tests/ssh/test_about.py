"""Help › About."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyte")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


@pytest.mark.parametrize("embedded", [False, True])
def test_about_names_the_version_the_developer_and_the_licence(qapp, embedded):
    from shellcentral import __version__
    from shellcentral.gui.main_window import MainWindow, WindowOptions
    window = MainWindow(None, WindowOptions(embedded=embedded))
    seen = []

    def look():
        box = QApplication.activeModalWidget()
        seen.append((box.windowTitle(), box.text()))
        box.done(QMessageBox.Close)
    try:
        assert window.named_actions["about"] in window.menuBar().actions()[-1].menu().actions()
        QTimer.singleShot(50, look)
        window.named_actions["about"].trigger()
    finally:
        window.shut_down()
        window.deleteLater()
    (title, text), = seen
    assert title == "About NikShBridge"
    assert f"NikShBridge {__version__}" in text
    assert ("Created by Naveen Daniel Kennedy — Test Automation Lead &amp; Architect, "
            "Automotive Infotainment") in text
    for url in ("https://pypi.org/user/nvnkennedy", "https://www.linkedin.com/in/nvnkennedy",
                "https://github.com/nvnkennedy/shellcentral"):
        assert f'href="{url}"' in text
    assert "GNU General Public License version 3" in text


@pytest.mark.parametrize("name, page", [("dark", "#000000"), ("light", "#ffffff")])
def test_the_links_are_readable_in_both_themes(qapp, name, page):
    import re
    from shellcentral.gui import theme
    from shellcentral.gui.about import about_html
    theme.set_active(name)
    try:
        colours = set(re.findall(r'style="color:(#[0-9a-f]{6})"', about_html()))
    finally:
        theme.set_active(None)
    assert len(colours) == 1
    assert theme.contrast(colours.pop(), page) >= 4.5


def test_the_about_box_fits_its_text(qapp):
    from shellcentral.gui.about import about_box
    box = about_box(None)
    box.show()
    qapp.processEvents()
    from PySide6.QtWidgets import QLabel
    label = box.findChild(QLabel, "qt_msgbox_label")
    assert label.height() >= label.heightForWidth(label.width())
    assert label.openExternalLinks()
    box.close()
    box.deleteLater()

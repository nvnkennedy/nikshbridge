"""Help › About: the version, who made it, the licence."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMessageBox

from .. import __version__
from . import theme

PROJECT_URL = "https://github.com/nvnkennedy/nikshbridge"
PYPI_PROFILE_URL = "https://pypi.org/user/nvnkennedy"
LINKEDIN_URL = "https://www.linkedin.com/in/nvnkennedy"
CREATED_BY = ("Created by Naveen Daniel Kennedy — Test Automation Lead & Architect, "
              "Automotive Infotainment")


def about_html() -> str:
    colour = theme.accent_text(theme.current_name())   # (Qt's own blue is dark on black)

    def link(url, text):
        return f'<a href="{url}" style="color:{colour}">{text}</a>'
    return (
        f"<p><b>NikShBridge {__version__}</b></p>"
        "<p>Native Interface Kit for Shells &amp; Hardware: the console of this PC, phones and head units "
        "over ADB, Linux and QNX over SSH, and serial ports in one window.</p>"
        f"<p>{CREATED_BY.replace('&', '&amp;')}<br>"
        f"{link(PYPI_PROFILE_URL, 'PyPI')} &nbsp;·&nbsp; {link(LINKEDIN_URL, 'LinkedIn')} "
        f"&nbsp;·&nbsp; {link(PROJECT_URL, 'GitHub')}</p>"
        "<p>Free software under the "
        f"{link(PROJECT_URL + '/blob/main/LICENSE', 'GNU General Public License version 3')}, "
        "without any warranty. It uses Qt and PySide6 (GNU LGPL version 3) and other free software: "
        f"{link(PROJECT_URL + '/blob/main/nikshbridge/licenses/THIRD-PARTY-NOTICES.md', 'Third-party notices')}.</p>")


def about_box(parent) -> QMessageBox:
    """The box, not shown yet. Its links open in the browser."""
    box = QMessageBox(parent)
    box.setWindowTitle("About NikShBridge")
    box.setTextFormat(Qt.RichText)
    box.setTextInteractionFlags(Qt.TextBrowserInteraction)
    box.setText(about_html())
    icon = theme.app_icon(theme.current_name())
    if icon is not None and not icon.isNull():
        box.setIconPixmap(icon.pixmap(64, 64))
    box.setStandardButtons(QMessageBox.Close)
    label = box.findChild(QLabel, "qt_msgbox_label")
    if label is not None:                # (left alone, Qt folds it to a narrow column)
        label.setMinimumWidth(460)
    return box

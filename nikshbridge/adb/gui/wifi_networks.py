"""The Wi-Fi networks a device can be connected to with one click.

Their names are kept in settings.json (``wifi_networks``); each password is
in the OS vault (Windows Credential Manager, through keyring), as
"NikShBridge/Wi-Fi/<name>", never in a file.  :class:`NetworkDialog` adds
one; the Device controls' Wi-Fi tile lists them under Connect.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from . import dialog_parts, settings as settings_mod


def _vault_name(ssid: str) -> str:
    return f"NikShBridge/Wi-Fi/{ssid}"


def known() -> list:
    """The known networks' names, in the order they were added."""
    return [str(name) for name in settings_mod.get("wifi_networks", []) or [] if str(name).strip()]


def password(ssid: str) -> str:
    """The network's password from the vault ("" for an open network, or
    when the vault can't be read)."""
    try:
        import keyring

        return keyring.get_password(_vault_name(ssid), ssid) or ""
    except Exception:
        return ""


def add(ssid: str, secret: str = "") -> None:
    """Keep the network *ssid*, its password (if any) in the vault."""
    ssid = str(ssid).strip()
    if not ssid:
        return
    try:
        import keyring

        if secret:
            keyring.set_password(_vault_name(ssid), ssid, secret)
        else:
            try:
                keyring.delete_password(_vault_name(ssid), ssid)
            except Exception:
                pass
    except ImportError:
        if secret:
            raise RuntimeError("the password can't be kept: keyring is not installed") from None
    names = [name for name in known() if name != ssid] + [ssid]
    settings_mod.set("wifi_networks", names)


def forget(ssid: str) -> None:
    """Forget the network and its password."""
    try:
        import keyring

        keyring.delete_password(_vault_name(ssid), ssid)
    except Exception:
        pass
    settings_mod.set("wifi_networks", [name for name in known() if name != ssid])


class NetworkDialog(QDialog):
    """A Wi-Fi network to connect devices to: its name and (WPA2) password."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add a Wi-Fi network")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(dialog_parts.header(
            "Add a Wi-Fi network",
            "A network the Wi-Fi tile's Connect joins with one click. Its password is kept "
            "in Windows Credential Manager, never in a file or the log.", "wifi", "blue"))
        fields = dialog_parts.form()
        self.ssid = QLineEdit()
        self.ssid.setPlaceholderText("The network's name (SSID)")
        fields.addRow("Network", self.ssid)
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setPlaceholderText("WPA2 password (empty: an open network)")
        fields.addRow("Password", self.secret)
        lay.addLayout(fields)
        self.problem = QLabel("")
        self.problem.setObjectName("mutedHint")
        self.problem.setWordWrap(True)
        lay.addWidget(self.problem)
        footer = QHBoxLayout()
        self._box, self.ok, _cancel = dialog_parts.buttons(footer, "Save")
        lay.addLayout(footer)
        self._box.accepted.connect(self._save)
        self._box.rejected.connect(self.reject)
        dialog_parts.keep_text_whole(self)

    def _save(self):
        if not self.ssid.text().strip():
            self.problem.setText("Give the network's name.")
        else:
            self.accept()

    def network(self):
        return self.ssid.text().strip(), self.secret.text()


def ask_network(parent) -> Optional[tuple]:
    """``(name, password)`` of a network to add; None when cancelled.  (Tests
    replace it.)"""
    dialog = NetworkDialog(parent)
    try:
        return dialog.network() if dialog.exec() == QDialog.Accepted else None
    finally:
        dialog.deleteLater()

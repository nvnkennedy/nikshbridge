"""
NikShBridge on a tab of a Qt application, in a process of its own.

    pip install nikshbridge
    python examples/embed_host_qt.py [child|owned]

The application may use PySide6, PyQt5, PyQt6 or PySide2: NikShBridge's own Qt runs in
its own process, and a crash there leaves this window standing (the tab says so
and offers to start it again). EMBEDDING.md says which hosting to use when.
"""

import sys

# the Qt of your application, imported before embed_qt, which takes the same one
from nikshbridge.embed_qt import QtWidgets, NikShBridgeHost


class HostWindow(QtWidgets.QMainWindow):
    def __init__(self, hosting="child", view=None):
        super().__init__()
        self.setWindowTitle("My test bench (Qt)")
        self.resize(1200, 780)

        self.address = QtWidgets.QLineEdit("10.0.0.5")
        self.user = QtWidgets.QLineEdit("root")
        connect = QtWidgets.QPushButton("Connect")
        connect.clicked.connect(self.connect_ssh)
        terminal = QtWidgets.QPushButton("Local terminal")
        terminal.clicked.connect(lambda: self.ask("open_local_terminal"))
        self.status = QtWidgets.QLabel("starting NikShBridge…")

        self.view = view or NikShBridgeHost(hosting=hosting, hide=("log_dock",))
        self.view.started.connect(
            lambda: self.status.setText(f"NikShBridge {self.view.client.version} ready"))
        self.view.failed.connect(self.status.setText)
        self.view.crashed.connect(
            lambda code, detail: self.status.setText(detail.splitlines()[0]))
        self.view.event_received.connect(self.on_event)

        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self.view, "SSH")
        tabs.addTab(QtWidgets.QLabel("Another page of this application"), "Other")

        page = QtWidgets.QWidget()
        rows = QtWidgets.QVBoxLayout(page)
        bar = QtWidgets.QHBoxLayout()
        for widget in (self.address, self.user, connect, terminal, self.status):
            bar.addWidget(widget)
        rows.addLayout(bar)
        rows.addWidget(tabs, 1)
        self.setCentralWidget(page)

    def ask(self, command, **args):
        """A request whose answer nobody waits for: the events tell what came of it."""
        if self.view.client is not None:
            self.view.client.call_async(command, **args)

    def connect_ssh(self):
        # without a password it logs in with the SSH agent or the default keys
        self.ask("connect_ssh", host=self.address.text().strip(),
                 username=self.user.text().strip() or None)

    def on_event(self, event):
        if event["event"] in ("session_connected", "session_failed", "session_closed"):
            self.status.setText(f"{event['event']} {event.get('session', '')} "
                                f"{event.get('message', '')}".strip())

    def closeEvent(self, event):
        self.view.stop()                # closes every session, releases remote ports
        super().closeEvent(event)


if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    window = HostWindow(*sys.argv[1:2])
    window.show()
    sys.exit(app.exec() if hasattr(app, "exec") else app.exec_())

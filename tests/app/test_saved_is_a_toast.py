"""A screenshot or a recording that was saved is said by a toast at the bottom right of the window (findings 17.12., ADB Central 3
and 4: "the toastpoup comes in the middle of the tool instead of the right side corner ... same for recording too"). It was a box in
the middle that had to be closed by hand; a host program hears of it as a toast event and draws it itself."""
import os

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QWidget  # noqa: E402

from nikshbridge.adb.gui import fileutil, notices  # noqa: E402


@pytest.fixture
def window(app):
    win = QMainWindow()
    screen = app.primaryScreen().availableGeometry()
    win.resize(min(1000, screen.width() - 80), min(700, screen.height() - 80))
    win.move(screen.left() + 20, screen.top() + 20)
    middle = QWidget()
    win.setCentralWidget(middle)
    win.show()
    app.processEvents()
    yield win, middle
    fileutil.hide_toasts(win)
    win.close()
    win.deleteLater()


def _boxes_closed_meanwhile(app):
    """Close any modal box that comes (the old way); say whether one came."""
    came = []

    def close_box():
        box = QApplication.activeModalWidget()
        if isinstance(box, QMessageBox):
            came.append(box.text())
            box.reject()
    timer = QTimer()
    timer.timeout.connect(close_box)
    timer.start(200)
    return came, timer


@pytest.mark.parametrize("what", ["screenshot", "recording"])
def test_saved_shows_a_toast_at_the_bottom_right_and_no_box(app, window, tmp_path, what):
    win, middle = window
    path = tmp_path / f"{what}.png"
    path.write_bytes(b"x" * 10)
    came, timer = _boxes_closed_meanwhile(app)
    try:
        fileutil.saved_dialog(middle, str(path), what)
        for _ in range(20):
            app.processEvents()
    finally:
        timer.stop()
    assert came == [], f"a box in the middle came: {came}"
    toasts = [t for t in (getattr(win, "_nikshbridge_toasts", None) or ()) if t is not None and t.isVisible()]
    assert toasts, "no toast"
    frame = win.frameGeometry()
    toast = toasts[-1].frameGeometry()
    assert toast.right() > frame.center().x() and toast.bottom() > frame.center().y(), (toast, frame)
    assert frame.right() - toast.right() < 60 and frame.bottom() - toast.bottom() < 120, (toast, frame)


def test_a_host_hears_of_it_as_a_toast(app, window, tmp_path, monkeypatch):
    win, middle = window
    told = []
    monkeypatch.setattr(notices, "toast", lambda host, kind, text, detail="", **k: told.append((kind, text, k.get("path"))) or True)
    path = tmp_path / "shot.png"
    path.write_bytes(b"x")
    came, timer = _boxes_closed_meanwhile(app)
    try:
        fileutil.saved_dialog(middle, str(path), "screenshot")
        for _ in range(10):
            app.processEvents()
    finally:
        timer.stop()
    assert came == [] and told and told[0][0] == "ok" and told[0][1] == "Screenshot saved" and told[0][2] == str(path)
    assert os.path.basename(str(path))

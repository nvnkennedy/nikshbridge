"""The exact bytes beside every size the Files page shows: the size cells of
both panes and of the Transfers panel, the totals and the copy's lines.

Headless (Qt offscreen); no device, adb or network is used."""

import types

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402

from adbcentral.gui.transfer_log import DONE, TransferLog, TransferStats  # noqa: E402
from adbcentral.results import SIZE_COUNTING  # noqa: E402

INSTALLER = 501_234_567  # 478.0 MB counted in 1024s, "501 MB" on a phone


class Clock:
    def __init__(self, t=500.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def panel(qapp):
    from adbcentral.gui.transfer_panel import TransferPanel

    log = TransferLog(clock=Clock())
    widget = TransferPanel(log)
    widget.resize(900, 400)
    widget.log_model = log
    yield widget
    widget.close_panel()
    widget.deleteLater()
    qapp.processEvents()


# --------------------------------------------------------------------------- #
# the file lists
# --------------------------------------------------------------------------- #
def test_a_listed_files_size_cell_has_its_exact_bytes(qapp, tmp_path):
    from adbcentral.gui import file_browser as fb

    (tmp_path / "notes.txt").write_bytes(b"x" * 1500)
    (tmp_path / "tiny.txt").write_bytes(b"x" * 15)
    (tmp_path / "album").mkdir()
    _path, local_rows = fb._list_local_dir(str(tmp_path))  # the PC pane's own rows
    device_rows = [
        ("setup.exe", INSTALLER, fb._human_size(INSTALLER), "EXE", "", "-rw-rw----", "u0", False),
        ("null", 0, "1, 3", "Character Device", "", "crw-rw-rw-", "root", False),
        ("lost", 0, "Unknown", "Unknown", "", "-?????????", "?", False),
    ]
    table = fb._FileTableWidget(is_remote=True)
    try:
        rows = [row[:8] for row in local_rows] + device_rows
        table.setRowCount(len(rows))
        for index, entry in enumerate(rows):
            fb.FileBrowser._set_row(table, index, entry, 0.0, "")
        tips = {table.item(index, 0).text(): table.item(index, 1).toolTip()
                for index in range(len(rows))}
        assert tips["notes.txt"] == "1,500 bytes"
        assert tips["setup.exe"] == "501,234,567 bytes"
        assert tips["tiny.txt"] == ""  # "15 B" is exact
        # a folder, a device node and an unreadable entry show no size
        assert tips["album"] == tips["null"] == tips["lost"] == ""
    finally:
        table.deleteLater()
        qapp.processEvents()


# --------------------------------------------------------------------------- #
# the Transfers panel
# --------------------------------------------------------------------------- #
def test_a_transfer_rows_size_cell_has_its_exact_bytes_or_says_about(panel):
    from adbcentral.gui.transfer_panel import COL_SIZE

    log = panel.log_model
    exact, estimate = log.add([("/sdcard/setup.exe", "C:/dl", "pull"),
                               ("/sdcard/DCIM", "C:/dl", "pull")])
    log.set_size(exact, INSTALLER)
    log.set_size(estimate, 8192, exact=False, files=12)
    panel.render()
    model = panel.model
    assert model.data(model.index(0, COL_SIZE), Qt.ToolTipRole) == "501,234,567 bytes"
    assert model.headerData(COL_SIZE, Qt.Horizontal, Qt.ToolTipRole) == SIZE_COUNTING
    about = model.data(model.index(1, COL_SIZE), Qt.ToolTipRole)
    assert about.startswith("About 8.0 KB: ") and "du" in about  # and why it is not exact
    assert "could not add up its files' sizes" in about  # (no find, a loop, a closed folder)
    assert "8,192 bytes" not in about


def test_a_row_whose_size_is_not_known_has_no_size_tooltip(panel):
    from adbcentral.gui.transfer_panel import COL_NAME, COL_SIZE

    log = panel.log_model
    queued, running = log.add([("/sdcard/a", "C:/dl", "pull"), ("/sdcard/b", "C:/dl", "pull")])
    log.start(running)
    log.moved(running, 4096, None)  # bytes come, the total is not known
    panel.render()
    model = panel.model
    for row in (0, 1):
        tip = model.data(model.index(row, COL_SIZE), Qt.ToolTipRole)
        assert "bytes" not in tip and "About" not in tip
        assert tip == model.data(model.index(row, COL_NAME), Qt.ToolTipRole)  # the row's own


def test_the_panels_total_says_its_exact_bytes(panel):
    from adbcentral.gui.transfer_panel import summary_text

    stats = TransferStats(total=2, done=1, running=1, bytes_total=INSTALLER,
                          bytes_done=1024 ** 2, by_size=True, directions=("pull",))
    assert summary_text(stats) == "Pulling 2 of 2 · 1.0 MB of 478.0 MB"  # (live: no bytes)

    log = panel.log_model
    [item_id] = log.add([("/sdcard/setup.exe", "C:/dl", "pull")])
    log.set_size(item_id, INSTALLER)
    panel.render()
    assert panel.summary.toolTip() == "In all: 501,234,567 bytes"


def test_the_panels_estimated_total_says_about_and_why(panel):
    log = panel.log_model
    [item_id] = log.add([("/sdcard/DCIM", "C:/dl", "pull")])
    log.set_size(item_id, 8192, exact=False)
    panel.render()
    assert "~8.0 KB" in panel.summary.text() and "bytes" not in panel.summary.text()
    tip = panel.summary.toolTip()
    assert tip.startswith("About 8.0 KB in all: ") and "du" in tip


# --------------------------------------------------------------------------- #
# the copy's own lines
# --------------------------------------------------------------------------- #
def test_the_copys_lines_say_the_exact_bytes(qapp):
    from adbcentral.gui import file_browser as fb

    copied = fb.FileBrowser._copied_text
    # while it runs: no exact bytes
    assert copied(TransferStats(bytes_total=INSTALLER, bytes_done=1024 ** 2)) == (
        "1.0 MB of 478.0 MB")
    assert copied(TransferStats(bytes_total=8192, bytes_done=0, bytes_estimated=True)) == (
        "0 B of ~8.0 KB")

    log = TransferLog(clock=Clock())
    one, two = log.add([("/sdcard/a.exe", "C:/dl", "pull"), ("/sdcard/DCIM", "C:/dl", "pull")])
    log.set_size(one, INSTALLER - 2048)
    log.set_size(two, 2048, files=3)
    for item_id in (one, two):
        log.start(item_id)
        log.finish(item_id, DONE)
    page = types.SimpleNamespace(transfers=log, _summarised_batch=None, _to_eject="")
    assert fb.FileBrowser._copied_note(page, two) == " (3 files, 2.0 KB · 2,048 bytes)"
    assert fb.FileBrowser._batch_summary(page) == (
        "[OK] Pulled 2 items, 478.0 MB · 501,234,567 bytes")
    [small] = log.add([("/sdcard/a.txt", "C:/dl", "pull")])  # (a batch of its own)
    log.set_size(small, 15)
    assert fb.FileBrowser._copied_note(page, small) == " (15 bytes)"


# --------------------------------------------------------------------------- #
# the measurement before a copy gives way to the copy's own figures
# --------------------------------------------------------------------------- #
def _measured(log, item_id, size, *, local=False):
    """What the Files page does with a measurement made before the copy."""
    from adbcentral.gui import file_browser as fb

    page = types.SimpleNamespace(transfers=log,
                                 transfer_panel=types.SimpleNamespace(refresh=lambda: None))
    found = (size, 1) if local else (size, True)
    fb.FileBrowser._apply_sizes(page, [("src", item_id)], {"src": found}, local=local)


@pytest.mark.parametrize("local", [False, True])
def test_a_late_measurement_never_replaces_the_copys_result(qapp, local):
    log = TransferLog(clock=Clock())
    [item_id] = log.add([("src", "dst", "push" if local else "pull")])
    log.start(item_id)
    log.moved(item_id, 1000, 5000)
    log.set_size(item_id, 5000, exact=True, files=3)  # the copy's result
    log.finish(item_id, DONE)
    _measured(log, item_id, 3000, local=local)  # measured before, answered after
    item = log.get(item_id)
    assert (item.size, item.transferred) == (5000, 5000)


def test_the_copys_own_total_wins_over_the_measurement(qapp):
    """Measured while queued, the folder grew before the copy: the copy's
    total counts, and the row does not stop at 99 %."""
    log = TransferLog(clock=Clock())
    [item_id] = log.add([("src", "dst", "pull")])
    _measured(log, item_id, 3000)
    log.start(item_id)
    log.moved(item_id, 4000, 5000)
    item = log.get(item_id)
    assert (item.size, item.transferred, item.percent) == (5000, 4000, 80)
    _measured(log, item_id, 3000)  # a second answer changes nothing
    assert log.get(item_id).size == 5000


def test_a_device_links_size_cell_says_it_is_the_links_own(qapp):
    from adbcentral.gui import file_browser as fb

    table = fb._FileTableWidget(is_remote=True)
    try:
        table.setRowCount(1)
        fb.FileBrowser._set_row(table, 0, ("vendor", 23, fb._human_size(23), "File Link", "",
                                           "lrwxrwxrwx", "root", False), 0.0, "")
        tip = table.item(0, 1).toolTip()
        assert tip == "The link itself: 23 bytes, not the file it points to"
    finally:
        table.deleteLater()
        qapp.processEvents()

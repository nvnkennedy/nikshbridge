"""Sizes are counted in 1024s everywhere (as Windows Explorer and ``ls -lh`` do),
and the exact bytes are always at hand: a size cell's tooltip has them (from 1 KB
up; "15 B" is exact already), the Size column's header says how sizes are
counted, and every line that tells what a copy did gives them after the size.
Live progress gives none. A 501,234,567-byte installer reads 478.0 MB here and
"501 MB" on a phone, which counts in 1000s."""

from __future__ import annotations

import pytest

from shellcentral import results
from shellcentral.results import TransferResult

BIG = 501_234_567                        # 478.0 MB in 1024s, "501 MB" in 1000s


# ------------------------------------------------------------------ the words
def test_exact_bytes():
    assert results.exact_bytes(BIG) == "501,234,567 bytes"
    assert results.exact_bytes(1) == "1 byte"
    assert results.exact_bytes(0) == "0 bytes"
    assert results.exact_bytes(999) == "999 bytes"
    assert results.exact_bytes(1024) == "1,024 bytes"
    assert results.exact_bytes(None) == ""


def test_the_counting_is_said_once_the_same_way():
    assert results.SIZE_COUNTING == "1 MB = 1,048,576 bytes, as Windows Explorer and ls -lh count"


def test_size_tip_is_the_exact_bytes_from_1_kb_up():
    assert results.size_tip(BIG) == "501,234,567 bytes"
    assert results.size_tip(3000) == "3,000 bytes"
    assert results.size_tip(1024) == "1,024 bytes"
    assert results.size_tip(1023) == ""                  # "1023 B" is exact already
    assert results.size_tip(15) == "" and results.size_tip(0) == ""
    assert results.size_tip(None) == ""


def test_size_and_bytes_under_1_kb_is_only_the_bytes():
    assert results.size_and_bytes(BIG) == "478.0 MB · 501,234,567 bytes"
    assert results.size_and_bytes(3000) == "2.9 KB · 3,000 bytes"
    assert results.size_and_bytes(1024) == "1.0 KB · 1,024 bytes"
    assert results.size_and_bytes(1023) == "1,023 bytes"
    assert results.size_and_bytes(15) == "15 bytes"
    assert results.size_and_bytes(1) == "1 byte"
    assert results.size_and_bytes(0) == "0 bytes"
    assert results.size_and_bytes(None) == ""


VALUES = [0, 1, 500, 1023, 1024, 1536, 1_048_575, 1_048_576, 3_145_728, BIG,
          5 * 1024 ** 3 + 7, 3 * 1024 ** 4, 2 * 1024 ** 5]


def test_one_counting_for_the_library_and_the_window():
    """The library's compact spelling ("478.0MB") and the window's ("478.0 MB")
    are one counting: the same number and unit for every size."""
    from shellcentral.gui import transfer_log as tl
    for n in VALUES:
        shown = results.size_text(n)
        assert tl.human_size(n) == shown
        assert tl.size_and_bytes(n) == results.size_and_bytes(n)
        if n >= 1024:
            assert results._human_size(n) == shown.replace(" ", ""), n
    assert results.size_text(BIG) == "478.0 MB"
    assert results.size_text(500) == "500 B"
    assert results.size_text(None) == ""
    assert results._human_size(BIG) == "478.0MB"          # (unchanged spelling)


# ------------------------------------------------------------------ transfers
def test_transfer_result_tells_the_exact_bytes_and_one_spelling():
    result = TransferResult("a", "b", "pull", "sftp", BIG, 58.0)
    assert str(result) == ("Downloaded a -> b  (478.0 MB · 501,234,567 bytes in 58.00s, "
                           "8.2 MB/s)")
    folder = TransferResult("C:/tree", "/srv/tree", "push", "sftp", 3_145_728, 2.0, 3)
    assert str(folder) == ("Uploaded C:/tree -> /srv/tree  (3 files, 3.0 MB · 3,145,728 "
                           "bytes in 2.00s, 1.5 MB/s)")
    small = TransferResult("a", "b", "push", "sftp", 15, 0.1)
    assert str(small) == "Uploaded a -> b  (15 bytes in 0.10s, 150 B/s)"
    # the properties keep their spelling (--json and callers read them)
    assert result.human_size == "478.0MB" and result.human_speed == "8.2MB/s"


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_finished_lines_tell_the_exact_bytes_live_progress_does_not():
    from shellcentral.gui import transfer_log as tl
    clock = _Clock()
    log = tl.TransferLog(clock=clock)
    one = log.add("download", "/srv/setup.exe", "C:/setup.exe")
    log.start(one)
    clock.now += 58
    log.finish(one, tl.DONE, size=BIG)
    assert tl.past_tense(log.get(one)) == ("Downloaded setup.exe (478.0 MB · "
                                           "501,234,567 bytes in 58s)")
    assert "(478.0 MB · 501,234,567 bytes, 58s)" in log.report()

    tree = log.add("download", "/srv/tree", "C:/tree", is_dir=True)
    log.start(tree)
    log.progress(tree, "b.txt", 50, 3_145_728, total=10, files=2)
    assert log.get(tree).progress_text() == "2 files, 3.0 MB"          # live: no bytes
    clock.now += 2
    log.finish(tree, tl.DONE, size=3_145_728, files=2)
    assert tl.past_tense(log.get(tree)) == ("Downloaded tree (2 files, 3.0 MB · "
                                            "3,145,728 bytes in 2s)")

    unknown = log.add("download", "/srv/pipe", "C:/pipe")
    log.start(unknown)
    log.progress(unknown, "pipe", -1, 2048, total=0)
    assert log.get(unknown).progress_text() == "2.0 KB copied, size not known"

    small = log.add("upload", "/srv/a.txt", "C:/a.txt")
    log.start(small)
    clock.now += 1
    log.finish(small, tl.DONE, size=15)
    assert tl.past_tense(log.get(small)) == "Uploaded a.txt (15 bytes in 1s)"
    assert "(15 bytes, 1s)" in log.report()


# ------------------------------------------------------------------ the window
def _tip_shown(tree, item, column):
    """The tooltip the list shows for *item*'s *column*, asked as Qt asks it."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QHelpEvent
    from PySide6.QtWidgets import QApplication, QToolTip
    from qtwait import pump
    QToolTip.hideText()                  # (Qt hides a tooltip a moment later)
    for _ in range(100):
        if not QToolTip.isVisible():
            break
        pump(20)
    rect = tree.visualRect(tree.indexFromItem(item, column))
    pos = rect.center()
    QApplication.sendEvent(tree.viewport(), QHelpEvent(
        QEvent.ToolTip, pos, tree.viewport().mapToGlobal(pos)))
    return QToolTip.text() if QToolTip.isVisible() else ""


def test_list_rows_tell_the_exact_bytes_from_1_kb_up(qapp):
    import stat
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from shellcentral.gui import sftp_browser as sb
    entries = [sb._Entry(name, False, False, size, 0, stat.S_IFREG | 0o644, stat.S_IFREG)
               for name, size in (("setup.exe", BIG), ("small.txt", 15),
                                  ("edge.bin", 1024), ("odd", None))]
    entries.append(sb._Entry("docs", True, False, None, 0, stat.S_IFDIR | 0o755,
                             stat.S_IFDIR))
    specs = sb._row_specs(entries, (0, True))
    assert len(specs[0]) == 6, "a row carries nothing more than it shows"
    tree = sb.ListTree()
    try:
        tree.resize(700, 300)
        rows = {s.name: sb.make_row(s.name, QIcon(), s.rank, s.keys, *s.texts)
                for s in specs}
        tree.addTopLevelItems(list(rows.values()))
        tree.show()
        qapp.processEvents()
        assert rows["setup.exe"].text(1) == "478.0 MB"
        assert tree.size_tip_of(rows["setup.exe"], 1) == "501,234,567 bytes"
        assert tree.size_tip_of(rows["edge.bin"], 1) == "1,024 bytes"
        assert tree.size_tip_of(rows["small.txt"], 1) == ""     # "15 B" is exact
        assert tree.size_tip_of(rows["odd"], 1) == ""           # no size from the server
        assert tree.size_tip_of(rows["docs"], 1) == ""          # <DIR>
        assert tree.size_tip_of(rows["setup.exe"], 0) == ""     # only the Size column
        assert _tip_shown(tree, rows["setup.exe"], 1) == "501,234,567 bytes"
        assert _tip_shown(tree, rows["small.txt"], 1) == ""
        # how sizes are counted: said once, on the column's header
        assert tree.model().headerData(1, Qt.Horizontal, Qt.ToolTipRole) \
            == results.SIZE_COUNTING
    finally:
        tree.deleteLater()


def test_the_transfers_panel_size_cell_tells_the_exact_bytes(qapp):
    from PySide6.QtCore import Qt
    from shellcentral.gui import transfer_log as tl
    from shellcentral.gui.transfer_panel import COLUMNS, TransferTableModel
    clock = _Clock()
    log = tl.TransferLog(clock=clock)
    done = log.add("download", "/srv/setup.exe", "C:/setup.exe")
    log.start(done)
    log.finish(done, tl.DONE, size=BIG)
    small = log.add("download", "/srv/a.txt", "C:/a.txt")
    log.start(small)
    log.finish(small, tl.DONE, size=15)
    queued = log.add("download", "/srv/b.bin", "C:/b.bin")
    folder = log.add("download", "/srv/tree", "C:/tree", is_dir=True)
    log.start(folder)
    log.progress(folder, "x", 50, 3_145_728, files=1)          # its total: not known
    tree = log.add("upload", "/srv/t2", "C:/t2", is_dir=True)
    log.start(tree)
    log.finish(tree, tl.DONE, size=3_145_728, files=2)
    model = TransferTableModel(log)
    model.sync()
    size = COLUMNS.index("Size")

    def tip(item_id, column=size):
        row = [i.id for i in log.items()].index(item_id)
        return model.data(model.index(row, column), Qt.ToolTipRole)

    assert model.data(model.index(0, size)) == "478.0 MB"
    assert tip(done) == "501,234,567 bytes"
    assert tip(tree) == "3,145,728 bytes"                   # a folder copied whole
    for item_id, local in ((small, "C:/a.txt"), (queued, "C:/b.bin"),
                           (folder, "C:/tree")):
        # under 1 KB, waiting, or a folder still moving: the row's own tooltip
        assert f"Local: {local}" in tip(item_id) and "bytes" not in tip(item_id)
    assert "Remote: /srv/setup.exe" in tip(done, 1)          # the other cells: the row's
    assert model.headerData(size, Qt.Horizontal, Qt.ToolTipRole) == results.SIZE_COUNTING
    assert model.headerData(1, Qt.Horizontal, Qt.ToolTipRole) is None


class _Link:
    def __init__(self, size, files):
        self.answer = (size, files)

    def run(self, _move):
        return self.answer


class _Job:
    def __init__(self, kind, remote, local):
        self.kind, self.remote, self.local = kind, remote, local


@pytest.mark.parametrize("kind, size, line", [
    ("copy", BIG, "Copied /a/setup.exe -> /b/setup.exe  (478.0 MB · 501,234,567 bytes in "),
    ("upload", BIG, "Uploaded /b/setup.exe -> /a/setup.exe  (478.0 MB · 501,234,567 "
                    "bytes in "),
    ("copy", 15, "Copied /a/setup.exe -> /b/setup.exe  (15 bytes in "),
])
def test_the_window_s_finished_line_tells_the_exact_bytes(qapp, kind, size, line):
    from shellcentral.gui import sftp_browser as sb
    job = (_Job(kind, "/b/setup.exe", "/a/setup.exe") if kind == "copy"
           else _Job(kind, "/a/setup.exe", "/b/setup.exe"))
    thread = sb._TransferThread(_Link(size, 1), job)
    said = []
    thread.done.connect(lambda text, moved, files: said.append((text, moved, files)))
    thread.run()                         # (on this thread: the fake link is instant)
    assert len(said) == 1 and said[0][0].startswith(line), said
    assert said[0][1:] == (size, 1)
    thread.deleteLater()


def test_a_saved_file_s_toast_tells_the_exact_bytes(qapp, tmp_path):
    from shellcentral.gui import toast
    path = tmp_path / "Desktop" / "notes.txt"
    path.parent.mkdir()
    path.write_bytes(b"x" * 219_000)
    assert toast._saved_detail(str(path)) == "in Desktop · 213.9 KB · 219,000 bytes"
    path.write_bytes(b"x" * 15)
    assert toast._saved_detail(str(path)) == "in Desktop · 15 bytes"


def test_the_big_history_question_tells_the_exact_bytes(qapp):
    from shellcentral.gui import vt100
    assert vt100._size_text(26_528_972) == "25.3 MB · 26,528,972 bytes"

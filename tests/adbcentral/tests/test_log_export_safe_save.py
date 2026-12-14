"""A save that fails part way leaves the file it would have replaced as it
was (the coloured formats opened the file first, so a failed save over an
existing log left it empty), and leaves nothing of its own behind.

No Qt, no device."""
import os

import pytest

pytest.importorskip("PySide6")

from adbcentral.gui import log_export  # noqa: E402

PAGE = log_export.Page("#d4d6da", "#0e0e10", "Consolas", 10)


def _failing_items():
    yield [("first line", None)], "\n"  # (runs, line break)
    raise OSError("the history could not be read")


@pytest.mark.parametrize("fmt", log_export.FORMATS)
def test_a_failed_save_keeps_the_old_file_and_leaves_nothing(tmp_path, fmt):
    target = tmp_path / f"old.{fmt}"
    target.write_bytes(b"x" * 2200)
    with pytest.raises(OSError):
        log_export.export(str(target), fmt, _failing_items(), PAGE)
    assert target.read_bytes() == b"x" * 2200
    assert sorted(os.listdir(tmp_path)) == [f"old.{fmt}"]


@pytest.mark.parametrize("fmt", log_export.FORMATS)
def test_a_save_replaces_the_old_file_whole(tmp_path, fmt):
    target = tmp_path / f"log.{fmt}"
    target.write_bytes(b"old")
    lines = [([("hello", None)], "\n"), ([("red", ("#e06c75", None, True))], "\n")]
    log_export.export(str(target), fmt, iter(lines), PAGE)
    assert target.stat().st_size > 0 and target.read_bytes() != b"old"
    assert sorted(os.listdir(tmp_path)) == [f"log.{fmt}"]

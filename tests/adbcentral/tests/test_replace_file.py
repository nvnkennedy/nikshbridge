"""A file that another program opens for a moment (a virus scanner, an
indexer, another NikShBridge reading it) is replaced a moment later."""
import os

import pytest

from adbcentral import config, neighbours


@pytest.fixture
def held_twice(monkeypatch):
    """The first two replaces meet a file that is open elsewhere."""
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(13, "Access is denied", dst)
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(config.time, "sleep", lambda _s: None)
    return calls


def test_the_replace_is_tried_again_and_gives_up_in_the_end(tmp_path, monkeypatch, held_twice):
    new, old = tmp_path / "new", tmp_path / "old"
    new.write_text("new")
    old.write_text("old")
    config.replace_file(str(new), str(old))
    assert old.read_text() == "new" and len(held_twice) == 3

    def never(_src, dst):
        raise PermissionError(13, "Access is denied", dst)

    monkeypatch.setattr(os, "replace", never)
    new.write_text("newer")
    with pytest.raises(PermissionError):
        config.replace_file(str(new), str(old))
    assert old.read_text() == "new" and new.exists()


def test_a_note_for_the_other_windows_is_not_lost(tmp_path, monkeypatch, held_twice):
    monkeypatch.setattr(neighbours, "folder", lambda: str(tmp_path))
    neighbours.say("pause", "paused", "update")
    assert [name.rpartition(".")[2] for name in os.listdir(tmp_path)] == ["pause"]


def test_a_log_is_saved_over_one_that_is_open_for_a_moment(tmp_path, held_twice):
    pytest.importorskip("PySide6")
    from adbcentral.gui import log_export

    path = tmp_path / "log.txt"
    path.write_text("old")
    log_export.export(str(path), "txt", iter([([("hello", None)], "\n")]),
                      log_export.Page("#000000", "#ffffff", "Consolas", 11))
    assert path.read_text().strip() == "hello" and os.listdir(tmp_path) == ["log.txt"]

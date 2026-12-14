"""The '..' row of a Files list goes up on one click (it took a double-click),
and a double-click on it is still one step up, not two."""
import pytest

pytest.importorskip("PySide6")

from adbcentral.gui import file_browser as fb  # noqa: E402


@pytest.fixture
def page(qapp, monkeypatch, tmp_path):
    def run(jobs, fn, on_done=None, on_fail=None):
        result = fn()
        if on_done is not None:
            on_done(result)

    monkeypatch.setattr(fb, "run_job", run)
    monkeypatch.setattr(fb.FileBrowser, "refresh_remote", lambda self: None)
    deep = tmp_path / "one" / "two"
    deep.mkdir(parents=True)
    browser = fb.FileBrowser(None, local_start=str(deep))
    browser._navigate_local(str(deep))
    browser.tmp = tmp_path
    try:
        yield browser
    finally:
        browser.close_panel()


def test_one_click_on_the_parent_row_goes_up(page):
    table = page.local_table
    assert table.is_parent_row(0)
    table.cellClicked.emit(0, 0)
    assert page.local_cwd == str(page.tmp / "one")


def test_a_double_click_on_it_is_one_step_up(page):
    table = page.local_table
    table.cellClicked.emit(0, 0)  # the first click of the double-click
    table.cellDoubleClicked.emit(0, 0)  # (row 0 is the new folder's '..')
    assert page.local_cwd == str(page.tmp / "one")


def test_a_click_on_another_row_only_selects(page):
    (page.tmp / "one" / "two" / "a.txt").write_text("x")
    page._navigate_local(str(page.tmp / "one" / "two"))
    page.local_table.cellClicked.emit(1, 0)
    assert page.local_cwd == str(page.tmp / "one" / "two")

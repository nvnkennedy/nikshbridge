"""A shell of this PC as administrator: the Console's button. Windows' question is never put."""
import os
import time

import pytest

from nikshbridge.gui import admin_shell

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows asks for it")


@pytest.fixture
def page(gui, monkeypatch):
    from nikshbridge.gui.local_terminal import LocalTerminalWidget
    monkeypatch.setattr(admin_shell, "is_admin", lambda: False)
    made = LocalTerminalWidget(session={"name": "", "type": "local", "for_device": {"serial": "SER1", "server_host": "lab-pc", "server_port": 5040}})
    made.said = []
    made.log.connect(made.said.append)
    made.resize(900, 500)
    made.show()
    yield made
    made.close_session()
    made.deleteLater()


@pytest.mark.parametrize("error, said", [(None, "[OK]"), (admin_shell.Declined(), "answered with No"), (OSError("blocked by a policy"), "blocked by a policy")])
def test_it_asks_once_and_says_what_came_of_it(page, gui, monkeypatch, error, said):
    asked = []

    def ask(program, parameters):
        asked.append((program, parameters))
        time.sleep(0.1)
        if error is not None:
            raise error
    monkeypatch.setattr(admin_shell, "_ask_windows", ask)
    page.btn_admin.click()
    assert not page.btn_admin.isEnabled() and page.btn_admin.isVisible()
    assert gui(page.btn_admin.isEnabled)
    assert len(asked) == 1 and "SER1" in asked[0][1] and "tcp:lab-pc:5040" in asked[0][1]
    assert len([line for line in page.said if "administrator" in line]) == 1 and said in page.said[-1]


def test_it_starts_where_the_shell_is(page, gui, tmp_path):
    assert gui(lambda: any(line.startswith("PS ") for line in page.term.screen.display), 30)
    there = tmp_path / ("a folder with a name that does not fit into one line of this terminal " * 2).strip()
    there.mkdir()
    page._on_keys(f"cd '{there}'\r".encode())
    assert gui(lambda: os.path.normcase(page._folder_now()) == os.path.normcase(str(there)), 20), page._folder_now()


@pytest.mark.parametrize("columns", range(20, 60, 3))
def test_a_folder_in_several_rows_is_found_wherever_it_breaks(page, tmp_path, columns):
    """Also where the row ends with a space of the folder's name."""
    there = tmp_path / "one two three four five"
    there.mkdir()
    for prompt in (f"PS {there}> ", f"{there}>"):
        page.term.screen.reset()
        page.term.screen.resize(10, columns)
        page.term.stream.feed(prompt.encode())
        assert page._folder_now() == str(there), (columns, prompt)


def test_a_console_that_is_administrator_already_says_so(gui, monkeypatch):
    from nikshbridge.gui.local_terminal import LocalTerminalWidget
    monkeypatch.setattr(admin_shell, "is_admin", lambda: True)
    page = LocalTerminalWidget()
    assert not page.btn_admin.isEnabled() and "runs as administrator" in page.btn_admin.toolTip()
    page.close_session()
    page.deleteLater()


def test_without_adb_there_is_none_in_it(monkeypatch):
    from nikshbridge import kinds
    monkeypatch.setattr(kinds, "parts_on", lambda: ("ssh",))
    asked = []
    monkeypatch.setattr(admin_shell, "_ask_windows", lambda *a: asked.append(a))
    admin_shell.open_window("cmd", "C:\\")
    assert "adb" not in asked[0][1]

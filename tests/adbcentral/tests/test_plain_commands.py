"""``nikshbridge-shortcut`` and ``nikshbridge-docs`` read their arguments:
``--help`` prints the help and a wrong argument is refused, before anything
happens.  ``nikshbridge-shortcut --help`` remade the shortcuts and
``nikshbridge-docs --help`` opened the browser."""
import pytest

from adbcentral import cli


@pytest.fixture
def nothing_happens(monkeypatch):
    done = []
    import webbrowser

    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: done.append(("browser", a)) or True)
    monkeypatch.setattr(cli, "ensure_shortcuts", lambda *a, **k: done.append(("shortcuts", a)) or {})
    return done


@pytest.mark.parametrize("command, name", [
    (cli.create_shortcut, "nikshbridge-shortcut"), (cli.open_docs, "nikshbridge-docs"),
])
def test_help_prints_help_and_does_nothing_else(command, name, nothing_happens, capsys):
    with pytest.raises(SystemExit) as stop:
        command(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith(f"usage: {name}") and "--help" in out
    assert nothing_happens == []


@pytest.mark.parametrize("command", [cli.create_shortcut, cli.open_docs])
@pytest.mark.parametrize("argument", ["--force", "now", "-x"])
def test_a_wrong_argument_is_refused(command, argument, nothing_happens, capsys):
    with pytest.raises(SystemExit) as stop:
        command([argument])
    assert stop.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
    assert nothing_happens == []


def test_without_arguments_the_docs_open(nothing_happens, capsys):
    assert cli.open_docs([]) == 0
    assert nothing_happens and nothing_happens[0][0] == "browser"


def test_the_command_line_is_read_when_none_is_given(monkeypatch, nothing_happens):
    monkeypatch.setattr("sys.argv", ["nikshbridge-docs", "--help"])
    with pytest.raises(SystemExit):
        cli.open_docs()
    assert nothing_happens == []

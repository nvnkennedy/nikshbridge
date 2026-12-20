"""Scripts written for Shell Central set SHELLCENTRAL_PASSWORD and SHELLCENTRAL_JUMP_PASSWORD: they still work here. Where
NikShBridge's own name is set too, that one wins. SHELLCENTRAL_HOME only says where Shell Central's sessions are taken over from:
following it would move the folder of someone who has it set, and their sessions would seem gone."""

import os

import pytest

from nikshbridge import old_tools, paths
from nikshbridge.ssh import cli

OURS = ("NIKSHBRIDGE_PASSWORD", "NIKSHBRIDGE_JUMP_PASSWORD", "NIKSHBRIDGE_HOME")
OLD = ("SHELLCENTRAL_PASSWORD", "SHELLCENTRAL_JUMP_PASSWORD", "SHELLCENTRAL_HOME")


@pytest.fixture
def env(monkeypatch):
    for name in OURS + OLD:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def passwords():
    """The target's and the jump host's password, as a command takes them."""
    args = cli.build_parser().parse_args(["run", "--host", "pc", "--user", "u", "--jump-host", "gate", "--jump-user", "j", "echo"])
    made = cli._build_config(args)
    return tuple(p.reveal() if p is not None else None for p in (made.password, made.jump_host.password))


def test_the_old_password_names_still_work(env):
    env.setenv("SHELLCENTRAL_PASSWORD", "old")
    env.setenv("SHELLCENTRAL_JUMP_PASSWORD", "old jump")
    assert passwords() == ("old", "old jump")


def test_our_password_names_win(env):
    for name, value in zip(OLD + OURS, ("old", "old jump", "", "new", "new jump", "")):
        env.setenv(name, value)
    assert passwords() == ("new", "new jump")


def test_the_winrm_login_says_which_name_gave_the_password(env, monkeypatch, capsys):
    env.setenv("SHELLCENTRAL_PASSWORD", "old")
    monkeypatch.setattr(cli, "_stdin_is_console", lambda: False)
    args = cli.build_parser().parse_args(["install-ssh-remote", "--host", "pc", "--user", "admin"])
    assert cli._winrm_password(args, "admin").reveal() == "old"
    assert "SHELLCENTRAL_PASSWORD" in capsys.readouterr().err


def test_the_old_home_is_where_shell_centrals_sessions_are_taken_from_and_does_not_move_ours(env, tmp_path):
    env.setenv("SHELLCENTRAL_HOME", str(tmp_path / "old"))
    assert paths.state_dir() == os.path.join(os.path.expanduser("~"), ".nikshbridge")
    assert os.path.normcase(old_tools.folder_of(old_tools.SHELL)) == os.path.normcase(str(tmp_path / "old"))
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "sessions.json").write_text('[{"name": "Bench", "type": "ssh", "host": "pc"}]', encoding="utf-8")
    assert old_tools.SHELL in old_tools.found()


def test_our_home_wins(env, tmp_path):
    env.setenv("SHELLCENTRAL_HOME", str(tmp_path / "old"))
    env.setenv("NIKSHBRIDGE_HOME", str(tmp_path / "new"))
    assert paths.state_dir() == str(tmp_path / "new")

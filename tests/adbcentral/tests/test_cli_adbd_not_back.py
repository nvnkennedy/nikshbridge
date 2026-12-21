"""`nikshbridge adb root` / `unroot` where adbd did not come back as asked in time: printed, and the exit status said success
(the independent review of 1.3.0). It is exit 1 now, "ok": false with --json. A made-up device handler, as test_cli_commands."""
import json

import pytest

from adbcentral import cli
from adbcentral.core import NotBack
from test_cli_commands import FakeDev


@pytest.fixture
def run(monkeypatch, capsys):
    monkeypatch.setattr(cli, "adb_available", lambda *a, **k: True)
    monkeypatch.setattr(cli, "scrcpy_available", lambda *a, **k: True)

    def go(argv, said):
        dev = FakeDev(root=said, unroot=said)
        monkeypatch.setattr(cli, "_handler", lambda args, **kw: dev)
        rc = cli.main(argv)
        out, err = capsys.readouterr()
        return rc, out, err
    return go


def test_adb_root_that_did_not_come_back_is_no_success(run):
    rc, _out, err = run(["-s", "X1234", "root"], NotBack("adbd did not come back as root within 20 s"))
    assert rc == 1 and "did not come back" in err


def test_with_json_it_says_ok_false(run):
    rc, out, _err = run(["--json", "-s", "X1234", "unroot"], NotBack("adbd did not come back without root within 20 s"))
    doc = json.loads(out)
    assert rc == 1 and doc["ok"] is False and "did not come back" in doc["warning"]


def test_adb_root_that_came_back_is_a_success(run):
    rc, out, _err = run(["-s", "X1234", "root"], "restarting adbd as root")
    assert rc == 0 and "restarting adbd as root" in out

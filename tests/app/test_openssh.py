"""Microsoft's OpenSSH: fetched once, checked, kept only when it is the right file. No network: the release page is a folder here."""

import hashlib

import pytest

from nikshbridge.ssh import openssh


@pytest.fixture
def page(tmp_path, monkeypatch):
    there = tmp_path / "release"
    there.mkdir()
    for name in openssh.FILES:
        (there / name).write_bytes(name.encode())
    monkeypatch.setattr(openssh, "URL", there.as_uri() + "/")
    monkeypatch.setattr(openssh, "FILES", {n: hashlib.sha256(n.encode()).hexdigest() for n in openssh.FILES})
    monkeypatch.setenv("NIKSHBRIDGE_HOME", str(tmp_path / "state"))
    return there


def test_fetched_once(page):
    said = []
    assert openssh.missing() == list(openssh.FILES)
    folder = openssh.fetch(said.append)
    assert len(said) == 3 and openssh.missing() == [] and openssh.fetch(said.append) == folder and len(said) == 3


def test_a_file_that_is_not_microsofts_is_not_kept(page, tmp_path):
    (page / "OpenSSH-ARM64.zip").write_bytes(b"something else")
    with pytest.raises(OSError, match="checksum"):
        openssh.fetch()
    assert "OpenSSH-ARM64.zip" in openssh.missing() and not list((tmp_path / "state").rglob("*.part"))


def test_no_network_says_where_to_put_it(page):
    (page / "OpenSSH-Win64.zip").unlink()
    with pytest.raises(OSError, match="put it into"):
        openssh.fetch()


def test_the_setup_bar_does_not_promise_no_download(app):
    """(It said "no download needed", as in Shell Central, whose package had OpenSSH in it; here it is fetched the first time.)"""
    from nikshbridge.ssh.gui.ssh_setup import SetupBar
    bar = SetupBar()
    bar.offer("lab-pc")
    said = bar.text.text().lower()
    bar.deleteLater()
    assert "lab-pc" in said and "no download" not in said and "download" in said


def test_the_real_list_is_pinned():
    assert all(len(checksum) == 64 for checksum in openssh.FILES.values()) and openssh.RELEASE in openssh.URL

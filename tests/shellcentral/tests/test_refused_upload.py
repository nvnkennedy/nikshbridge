"""An upload the server answers with a bare "Failure": the reason in plain words,
and the way out where the mount is read-only."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from shellcentral import _refused as rf

QNX_MOUNTS = ("/dev/disk/uda0.177 on / type qnx6 (read-only)\n"
              "/dev/disk/uda0.178 on /mnt type qnx6 (read-only)\n"
              "/dev/disk/uda0.179 on /mnt/vcdata type qnx6\n")
LINUX_MOUNTS = ("/dev/root on / type ext4 (ro,relatime)\n"
                "/dev/sda2 on /opt type ext4 (rw,relatime)\n"
                "/dev/loop0 on /snap type squashfs (ro)\n")


class Target:
    """What a target's shell answers; *touch*: what making a file says."""

    def __init__(self, mounts=QNX_MOUNTS, system="QNX", touch="", existing="", free=10**6,
                 remount=""):
        self.mounts, self.system, self.free = mounts, system, free
        self.touch, self.existing, self.remount = touch, existing, remount
        self.asked = []

    def __call__(self, command):
        self.asked.append(command.replace(" 2>&1", "") if command.startswith("mount -") else command)
        command = command.replace(" 2>&1", "") if command.startswith("mount -") else command
        if command.startswith("mount -"):
            if not self.remount:
                self.touch = ""                       # it is writable now
            return self.remount
        if command == "mount":
            return self.mounts
        if command.startswith("uname"):
            return self.system + "\n"
        if command.startswith("df"):
            return f"Filesystem 1K-blocks Used Available Use% Mounted\n/dev/x 100 1 {self.free} 1% /mnt\n"
        return self.existing if ">>" in command else self.touch


RO = "sh: cannot create /mnt/x: Read-only file system\n"


def test_a_read_only_mount_is_named_and_can_be_made_writable():
    target = Target(touch=RO)
    why = rf.explain(target, "/mnt/audio_flinger.txt", 1000)
    assert why.text == "/mnt is read-only on the target"
    assert why.mount == "/mnt" and why.remount == "mount -uw /mnt"
    assert rf.make_writable(target, why, "/mnt/audio_flinger.txt") == ""
    assert "mount -uw /mnt" in target.asked


def test_the_mount_that_holds_the_folder_not_the_one_above():
    why = rf.explain(Target(touch=RO), "/mnt/vcdata/sub/f", 10)
    assert why.mount == "/mnt/vcdata" and why.remount == "mount -uw /mnt/vcdata"
    why = rf.explain(Target(touch=RO), "/mntother/f", 10)
    assert why.mount == "/"


def test_linux_has_its_own_command_and_an_image_cannot_be_changed():
    why = rf.explain(Target(LINUX_MOUNTS, "Linux", RO), "/etc/f", 10)
    assert why.remount == "mount -o remount,rw /"
    why = rf.explain(Target(LINUX_MOUNTS, "Linux", RO), "/snap/f", 10)
    assert why.remount == "" and "image" in why.text


def test_a_remount_that_does_not_help_says_the_targets_words():
    target = Target(touch=RO, remount="mount: Operation not permitted\n")
    why = rf.explain(target, "/mnt/f", 10)
    said = rf.make_writable(target, why, "/mnt/f")
    assert "Operation not permitted" in said


def test_no_room_a_busy_file_and_no_rights():
    why = rf.explain(Target(free=5), "/mnt/f", 1_000_000)
    assert "no room" in why.text and "/mnt" in why.text and not why.remount
    why = rf.explain(Target(existing="sh: cannot create f: Text file busy\n"), "/mnt/f", 10,
                     exists=True)
    assert "in use" in why.text
    why = rf.explain(Target(touch="sh: cannot create: Permission denied\n"), "/mnt/f", 10)
    assert "may not write" in why.text


def test_nothing_found_is_no_reason():
    assert rf.explain(Target(), "/mnt/f", 10) is None

    def broken(command):
        raise OSError("gone")
    assert rf.explain(broken, "/mnt/f", 10) is None


def test_names_are_quoted_and_nothing_else_is_touched():
    target = Target(touch=RO)
    rf.explain(target, "/mnt/it's; reboot/f", 10)
    first = target.asked[0]
    assert "'/mnt/it'\"'\"'s; reboot/.shellcentral-" in first
    assert first.count("rm -f") == 1 and ".shellcentral-" in first.split("rm -f")[1]


@pytest.mark.skipif(not shutil.which("bash"), reason="needs a POSIX shell")
def test_the_questions_in_a_real_shell(tmp_path):
    """They leave nothing behind, and make no file that was not there."""
    def ask(command):
        done = subprocess.run(["bash", "-c", command], capture_output=True, text=True,
                              cwd=tmp_path, timeout=30)
        return done.stdout + done.stderr
    (tmp_path / "there.txt").write_text("as it was")
    assert rf.explain(ask, "./there.txt", 5, exists=True) is None
    assert rf.explain(ask, "./missing.txt", 5, exists=True) is None
    assert [p.name for p in tmp_path.iterdir()] == ["there.txt"]
    assert (tmp_path / "there.txt").read_text() == "as it was"
    why = rf.explain(ask, "./there.txt", 10**18, exists=True)
    assert why is None or "no room" in why.text


@pytest.mark.parametrize("text, plain", [
    ("OSError: Failure", True), ("OSError: [Errno 30] Read-only file system", True),
    ("PermissionError: [Errno 13] Permission denied", True),
    ("OSError: the remote host did not answer for 30 s", False)])
def test_when_the_target_is_asked(text, plain):
    assert rf.worth_asking(text) is plain


# ------------------------------------------------------------------ in the Files page
def test_the_files_page_offers_to_make_it_writable(qapp, ssh, ssh_server, tmp_path, monkeypatch):
    pytest.importorskip("pyte")
    from test_fixes_files import tl, wait_until
    from shellcentral.gui import sftp_browser as sb
    target = Target(touch=RO)
    monkeypatch.setattr(sb, "_target_shell", lambda handler: target)
    real = sb.put_atomic

    def put(sftp, local, remote, callback=None, existing=sb._UNKNOWN):
        if target.touch:
            raise OSError("Failure")
        return real(sftp, local, remote, callback, existing)
    monkeypatch.setattr(sb, "put_atomic", put)
    page = sb.SftpBrowser(ssh)
    said = []
    page.notify.connect(lambda text, kind: said.append((kind, text)))
    try:
        assert wait_until(lambda: not page.busy)
        local = tmp_path / "audio.txt"
        local.write_bytes(b"data")
        page.queue_upload(str(local), "/mnt/audio.txt")
        assert wait_until(lambda: page.refused_bar.isVisibleTo(page))
        assert said[-1][0] == "error" and "/mnt is read-only" in said[-1][1]
        assert page.transfers.items()[-1].status == tl.FAILED
        bar = page.refused_bar
        assert bar.button.text() == "Make /mnt writable and upload again"
        assert "mount -uw /mnt" in bar.button.toolTip() and "restart" in bar.button.toolTip()
        assert said[-1][1] == ("Upload of audio.txt failed: /mnt is read-only on the target "
                               "(the server said: Failure)")
        assert "mount -uw /mnt" not in target.asked              # only on the click
        bar.button.click()
        assert wait_until(lambda: (ssh_server.root / "mnt" / "audio.txt").exists())
        assert wait_until(lambda: not page.busy)
        assert not bar.isVisibleTo(page)
        assert (ssh_server.root / "mnt" / "audio.txt").read_bytes() == b"data"
    finally:
        page.close_browser()
        page.deleteLater()

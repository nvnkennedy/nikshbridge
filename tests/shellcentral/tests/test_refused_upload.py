"""An upload the server answers with a bare "Failure": the reason in plain words,
and the way out where the mount is read-only."""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess

import pytest

from shellcentral import _refused as rf

QNX_MOUNTS = ("/dev/disk/uda0.177 on / type qnx6 (read-only)\n"
              "/dev/disk/uda0.178 on /mnt type qnx6 (read-only)\n"
              "/dev/disk/uda0.179 on /mnt/vcdata type qnx6\n")
RW_MOUNTS = QNX_MOUNTS.replace(" (read-only)", "")
LINUX_MOUNTS = ("/dev/root on / type ext4 (ro,relatime)\n"
                "/dev/sda2 on /opt type ext4 (rw,relatime)\n"
                "/dev/loop0 on /snap type squashfs (ro)\n")


@pytest.fixture(autouse=True)
def _every_question_known():
    """``explain`` takes any error for "no reason": a question the fake target
    does not know would pass unseen."""
    Target.made = []
    yield
    assert [q for t in Target.made for q in t.unknown] == []


class Target:
    """What a target's shell answers. *touch*: the folder may not be written
    (what writing there would say); *existing*: what opening the file to write
    would say; *root*: the user is root; *busybox*: its ``[ -w ]`` says yes to
    root whatever the mount; *df_on*: the mount ``df`` names (else the one that
    holds the folder by its name)."""

    def __init__(self, mounts=QNX_MOUNTS, system="QNX", touch="", existing="", free=10**6,
                 remount="", root=True, busybox=False, df_on=None, missing=False):
        self.mounts, self.system, self.free = mounts, system, free
        self.touch, self.existing, self.remount = touch, existing, remount
        self.root, self.busybox, self.df_on, self.missing = root, busybox, df_on, missing
        self.asked, self.unknown = [], []
        Target.made.append(self)

    def __call__(self, command):
        command = command.replace(" 2>&1", "") if command.startswith("mount -") else command
        self.asked.append(command)
        if command.startswith("mount -"):
            if not self.remount:                      # it is writable now
                self.touch = ""
                self.mounts = self.mounts.replace(" (read-only)", "").replace("(ro,", "(rw,")
            return self.remount
        if command == "mount":
            return self.mounts
        if command.startswith("uname"):
            return self.system + "\n"
        if command.startswith("id -u"):
            return "0\n" if self.root else "1000\n"
        if command.startswith("df"):
            on = self.df_on or self._holder(shlex.split(command)[2])
            if self.missing:
                return f"df: {shlex.split(command)[2]}: No such file or directory\n"
            return f"Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/x 100 1 {self.free} 1% {on}\n"
        if command.startswith("if [ -f "):            # (is the file there?)
            return "@@f\n" if self.existing else ""
        if command.startswith("if [ -d "):            # (is the folder there?)
            return "" if self.missing else "@@d\n"
        if command.startswith("if [ -w "):            # (may this user write there?)
            if self.busybox and self.root:
                return "@@w\n"
            if shlex.split(command)[3].endswith("/f"):
                writable = not re.search(r"denied|read-only", self.existing, re.I)
            else:
                writable = not self.touch
            return "@@w\n" if writable else "@@n\n"
        self.unknown.append(command)
        return ""

    def _holder(self, folder):
        places = [line.split(" on ", 1)[1].split(" type ")[0] for line in self.mounts.splitlines()]
        inside = [w for w in places
                  if w == "/" or folder == w or folder.startswith(w.rstrip("/") + "/")]
        return max(inside, key=len)


RO = "sh: cannot create /mnt/x: Read-only file system\n"


def test_a_read_only_mount_is_named_and_can_be_made_writable():
    target = Target(touch=RO)
    why = rf.explain(target, "/mnt/audio_flinger.txt", 1000)
    assert why.text == "/mnt is read-only on the target"
    assert why.mount == "/mnt" and why.remount == "mount -uw /mnt"
    assert rf.make_writable(target, why, "/mnt/audio_flinger.txt") == ""
    assert "mount -uw /mnt" in target.asked


def test_the_mount_that_holds_the_folder_not_the_one_above():
    mounts = QNX_MOUNTS.replace("on /mnt/vcdata type qnx6", "on /mnt/vcdata type qnx6 (read-only)")
    why = rf.explain(Target(mounts, touch=RO), "/mnt/vcdata/sub/f", 10)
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


def test_no_room_and_no_rights():
    why = rf.explain(Target(RW_MOUNTS, free=5), "/mnt/f", 1_000_000)
    assert "no room" in why.text and "/mnt" in why.text and not why.remount
    why = rf.explain(Target(RW_MOUNTS, touch="sh: cannot create: Permission denied\n",
                            root=False), "/mnt/f", 10)
    assert "may not write" in why.text
    why = rf.explain(Target(RW_MOUNTS, existing="sh: f: Permission denied\n", root=False),
                     "/mnt/f", 10, exists=True)
    assert "may not change /mnt/f" in why.text
    # a file in use: that cannot be told without opening it to write, so it is not said
    assert rf.explain(Target(RW_MOUNTS, existing="sh: cannot create f: Text file busy\n"),
                      "/mnt/f", 10, exists=True) is None



def test_no_room_tells_both_sizes_as_the_window_does():
    """Counted in 1024s as every size; the file's own size with its exact bytes, the free space as df gives it (whole KB:
    no exact bytes claimed for it)."""
    why = rf.explain(Target(RW_MOUNTS, free=2048), "/mnt/setup.exe", 501_234_567)
    assert why is not None and "no room" in why.text
    assert why.text.endswith("2.0 MB are free (df counts whole KB), the file has "
                             "478.0 MB · 501,234,567 bytes"), why.text

def test_busybox_root_is_told_by_the_mount_table():
    """BusyBox's ``[ -w ]`` says yes to root on a read-only mount: the mount is
    asked first, and again after the remount."""
    target = Target(LINUX_MOUNTS, "Linux", RO, busybox=True)
    why = rf.explain(target, "/etc/f", 10)
    assert why.text == "/ is read-only on the target" and why.remount == "mount -o remount,rw /"
    assert rf.make_writable(target, why, "/etc/f") == ""
    target = Target(LINUX_MOUNTS, "Linux", RO, busybox=True,
                    remount="mount: permission denied\n")
    why = rf.explain(target, "/etc/f", 10)
    assert "permission denied" in rf.make_writable(target, why, "/etc/f")
    why = rf.explain(Target(LINUX_MOUNTS, "Linux", RO, busybox=True), "/snap/f", 10)
    assert "image (squashfs)" in why.text and not why.remount       # (df: 0 KB free there)


def test_root_told_no_on_a_mount_listed_without_flags_is_on_a_read_only_mount():
    why = rf.explain(Target(RW_MOUNTS, touch=RO), "/mnt/f", 10)
    assert why.text == "/mnt is read-only on the target" and why.remount == "mount -uw /mnt"
    why = rf.explain(Target(RW_MOUNTS, touch=RO, root=False), "/mnt/f", 10)
    assert "may not write" in why.text and not why.remount


def test_a_linked_folder_is_judged_by_the_mount_it_is_on():
    """/var/log a link into a writable tmpfs under a read-only /: df names the
    tmpfs, and a user without rights there is told so, not that / is read-only."""
    mounts = LINUX_MOUNTS + "tmpfs on /var/volatile type tmpfs (rw,nosuid)\n"
    why = rf.explain(Target(mounts, "Linux", "Permission denied", root=False,
                            df_on="/var/volatile"), "/var/log/f", 10)
    assert "may not write to /var/log" in why.text and not why.remount


def test_root_told_no_on_a_mount_listed_writable_is_given_no_reason():
    """Linux lists a read-only mount as such: a no to root on one listed rw is
    something else (immutable, SELinux, NFS); no remount is offered for it."""
    mounts = "/dev/root on / type ext4 (rw,relatime)\n"
    assert rf.explain(Target(mounts, "Linux", RO), "/etc/f", 10) is None


def test_a_folder_that_is_not_there_is_given_no_reason():
    assert rf.explain(Target(RW_MOUNTS, touch=RO, missing=True), "/mnt/gone/f", 10) is None
    assert rf.explain(Target(RW_MOUNTS, touch=RO, missing=True, root=False),
                      "/mnt/gone/f", 10) is None


def test_the_mount_df_names():
    assert rf._mounted_on("Filesystem 1K-blocks Used Available Use% Mounted on\n"
                          "/dev/sda1 100 1 99 1% /mnt/\n") == "/mnt"
    assert rf._mounted_on("Filesystem 1K-blocks Used Available Use% Mounted on\n"
                          "/dev/mapper/a-very-long-device-name\n 100 1 99 1% /\n") == "/"
    assert rf._mounted_on("df: /x: No such file or directory\n") == ""


def test_a_mount_point_with_a_space():
    mounts = LINUX_MOUNTS + "/dev/sdb1 on /media/my disk type vfat (ro,relatime)\n"
    why = rf.explain(Target(mounts, "Linux", RO), "/media/my disk/f", 10)
    assert why.mount == "/media/my disk" and why.remount == "mount -o remount,rw '/media/my disk'"


def test_a_shell_that_gives_no_answer_says_nothing():
    """A shell that repeats a command it did not take is no yes and no no."""
    assert rf.explain(lambda command: f"fish: Unknown command: {command}\n", "/mnt/f", 10) is None


def test_nothing_found_is_no_reason():
    assert rf.explain(Target(RW_MOUNTS), "/mnt/f", 10) is None

    def broken(command):
        raise OSError("gone")
    assert rf.explain(broken, "/mnt/f", 10) is None


def test_names_are_quoted():
    target = Target(touch=RO)
    rf.explain(target, "/mnt/it's; reboot/f", 10)
    assert "'/mnt/it'\"'\"'s; reboot'" in target.asked[0]


_WRITES = re.compile(r">|\brm\b|\btouch\b|\bmkdir\b|\bmv\b|\bcp\b|\bdd\b|\btee\b")


def test_explaining_a_refusal_writes_nothing_on_the_target():
    """Looking for the reason asks the target only what it can answer without a
    file made, removed or opened to write: nothing is written there before the user
    clicks (a reviewer of what writes to a unit: an empty file was made and removed
    in the destination folder, and an existing file opened to append)."""
    targets = [Target(touch=RO), Target(LINUX_MOUNTS, "Linux", RO), Target(RW_MOUNTS, free=5),
               Target(RW_MOUNTS, touch="sh: cannot create: Permission denied\n", root=False),
               Target(RW_MOUNTS, existing="sh: cannot create f: Text file busy\n"),
               Target(LINUX_MOUNTS, "Linux", RO, busybox=True), Target(RW_MOUNTS, touch=RO),
               Target(RW_MOUNTS)]
    for target in targets:
        rf.explain(target, "/mnt/f", 10, exists=True)
        rf.explain(target, "/mnt/sub/g", 10)
        for command in target.asked:
            plain = re.sub(r"2>&1|2>/dev/null|>/dev/null", "", command)
            assert not _WRITES.search(plain), command
    target = Target(touch=RO)                           # after the click: looks only
    why = rf.explain(target, "/mnt/f", 10)
    rf.make_writable(target, why, "/mnt/f")
    after = target.asked[target.asked.index("mount -uw /mnt"):]
    assert all(not _WRITES.search(re.sub(r"2>&1|2>/dev/null", "", c)) for c in after[1:]), after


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

    def put(sftp, local, remote, callback=None, existing=sb._UNKNOWN, known_at=None):
        if target.touch:
            raise OSError("Failure")
        return real(sftp, local, remote, callback, existing, known_at)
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

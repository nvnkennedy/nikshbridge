"""Sizes are counted in 1024s everywhere (1 MB = 1,048,576 bytes, as Windows
Explorer and ``ls -lh`` count), and the exact bytes are always at hand: a
phone or a web page counts in 1000s and says 501 MB for a file of
501,234,567 bytes, which reads 478.0 MB here.

Pure Python: no Qt, no adb, no device."""

import types

import pytest

import adbcentral.cli as cli
from adbcentral.config import ADBConfig
from adbcentral.gui import transfer_log as tl
from adbcentral.gui.transfer_log import DONE, TransferLog, measure_remote
from adbcentral.results import (SIZE_COUNTING, TransferResult, exact_bytes, size_tip,
                                size_with_bytes)

INSTALLER = 501_234_567  # 478.0 MB counted in 1024s, "501 MB" on a phone


def test_exact_bytes_separates_thousands():
    assert exact_bytes(INSTALLER) == "501,234,567 bytes"
    assert exact_bytes(1) == "1 byte"
    assert exact_bytes(0) == "0 bytes"
    assert exact_bytes(999) == "999 bytes"
    assert exact_bytes(1024) == "1,024 bytes"
    assert exact_bytes(None) == ""


def test_a_size_tooltip_is_only_the_exact_bytes_and_only_from_1_kb():
    """The counting is said once, on the Size column's header; under 1 KB the
    cell's "15 B" already is exact."""
    assert SIZE_COUNTING == "1 MB = 1,048,576 bytes, as Windows Explorer and ls -lh count"
    assert size_tip(INSTALLER) == "501,234,567 bytes"
    assert size_tip(1024) == "1,024 bytes"
    assert size_tip(1023) == size_tip(15) == size_tip(0) == ""
    assert size_tip(None) == ""


def test_a_size_with_its_bytes_says_only_the_bytes_under_1_kb():
    assert size_with_bytes(INSTALLER) == "478.0 MB · 501,234,567 bytes"
    assert size_with_bytes(3000) == "2.9 KB · 3,000 bytes"
    assert size_with_bytes(1024) == "1.0 KB · 1,024 bytes"
    assert size_with_bytes(15) == "15 bytes"
    assert size_with_bytes(1) == "1 byte"
    assert size_with_bytes(None) == ""


def test_a_transfer_result_says_its_exact_bytes():
    result = TransferResult("/sdcard/Download/setup.exe", "C:/dl/setup.exe", "pull",
                            INSTALLER, 58.0)
    assert str(result) == ("Pulled /sdcard/Download/setup.exe -> C:/dl/setup.exe  "
                           "(478.0 MB · 501,234,567 bytes in 58.00s, 8.2 MB/s)")
    folder = TransferResult("C:/photos", "/sdcard/DCIM", "push", 2048, 0.5, files=3)
    assert str(folder) == ("Pushed C:/photos -> /sdcard/DCIM  "
                           "(3 files, 2.0 KB · 2,048 bytes in 0.50s, 4.0 KB/s)")
    assert str(TransferResult("a", "b", "push", 15, 0.1)) == (
        "Pushed a -> b  (15 bytes in 0.10s, 150 B/s)")  # the speed as the size is written


class _Dev:
    """A device whose pull copies the installer."""

    def __init__(self):
        self.config = ADBConfig()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: True

    def pull(self, remote, local, on_progress=None, **_kw):
        return TransferResult(remote, local, "pull", INSTALLER, 58.0)


def test_the_cli_says_a_pulls_exact_bytes(monkeypatch, capsys):
    monkeypatch.setattr(cli, "adb_available", lambda *a, **k: True)
    monkeypatch.setattr(cli, "scrcpy_available", lambda *a, **k: True)
    monkeypatch.setattr(cli, "_handler", lambda args, **kw: _Dev())
    rc = cli.main(["pull", "/sdcard/Download/setup.exe", "setup.exe"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "(478.0 MB · 501,234,567 bytes in 58.00s, 8.2 MB/s)" in out


# --------------------------------------------------------------------------- #
# a device folder's size: the sum of its files' sizes, not the space it takes
# --------------------------------------------------------------------------- #
class _Shell:
    def __init__(self, reply):
        self.reply = reply
        self.commands = []

    def shell(self, command, timeout=None, safe=None, **_kw):
        self.commands.append(command)
        return types.SimpleNamespace(stdout=self.reply)


def test_a_device_folder_measures_the_sum_of_its_files_sizes():
    """``du -sk`` counted the folder's disk blocks (4 KB for a file of 10
    bytes): the folder's size is what its files hold, as Explorer adds it up."""
    device = _Shell("@@0 S\n10\n4096\n3000000000\n@@0 E\n@@1 S\n@@1 E\n")
    result = measure_remote(device, ["/sdcard/DCIM/.", "/sdcard/empty"])
    assert result == {"/sdcard/DCIM/.": (3_000_004_106, True), "/sdcard/empty": (0, True)}
    command = device.commands[0]
    assert "find -L " in command and "-type f" in command and "stat -L -c %s" in command


def test_a_device_without_find_or_stat_gives_the_disk_space_as_an_estimate():
    device = _Shell("@@0 S\n12\n@@0 D 8\n@@1 S\n@@1 D\n")
    result = measure_remote(device, ["/sdcard/a", "/sdcard/b"])
    assert result == {"/sdcard/a": (8192, False)}  # "about", never a part sum


def test_an_unexpected_line_inside_a_folder_leaves_its_size_unknown():
    device = _Shell("@@0 S\n10\nfind: bad option\n20\n@@0 E\n@@1 F 7\n")
    assert measure_remote(device, ["/sdcard/a", "/sdcard/b.txt"]) == {"/sdcard/b.txt": (7, True)}


def test_a_report_says_the_exact_bytes_of_what_was_copied():
    log = TransferLog(clock=lambda: 100.0)
    [item_id] = log.add([("/sdcard/setup.exe", "C:/dl/setup.exe", "pull")])
    log.set_size(item_id, INSTALLER)
    log.start(item_id)
    log.finish(item_id, DONE, duration=58.0)
    report = log.report()
    assert "Transferred 478.0 MB of 478.0 MB · 501,234,567 bytes" in report
    assert "478.0 MB · 501,234,567 bytes" in report.splitlines()[-1]


def test_a_report_of_a_small_file_says_its_bytes_once():
    log = TransferLog(clock=lambda: 100.0)
    [item_id] = log.add([("/sdcard/a.txt", "C:/dl/a.txt", "pull")])
    log.set_size(item_id, 15)
    log.start(item_id)
    log.finish(item_id, DONE, duration=0.1)
    report = log.report()
    assert "Transferred 15 bytes of 15 bytes" in report
    assert " 15 bytes " in report.splitlines()[-1] and "15 B" not in report


def test_an_estimate_in_a_report_keeps_its_tilde_and_no_exact_bytes():
    log = TransferLog(clock=lambda: 100.0)
    [item_id] = log.add([("/sdcard/DCIM", "C:/dl", "pull")])
    log.set_size(item_id, 8192, exact=False)
    report = log.report()
    assert "~8.0 KB" in report and "8,192 bytes" not in report


@pytest.mark.parametrize("paths", [1, 150])
def test_every_measuring_command_defines_what_it_calls(paths):
    """The measuring is a shell function written once at the start of each
    command, so a command for 100 paths stays short."""
    device = _Shell("")
    measure_remote(device, [f"/sdcard/{i}" for i in range(paths)])
    for command in device.commands:
        name = tl._MEASURE_FUNCTION.split("(", 1)[0]
        assert command.startswith(tl._MEASURE_FUNCTION)
        assert command.count(f"; {name} ") <= tl._MEASURE_CHUNK


def test_a_sign_that_is_no_digit_never_ends_the_measuring():
    """"²" passes str.isdigit(), and int() then raised."""
    from adbcentral import remotefs

    device = _Shell("@@0 S\n10\n\u00b2\n@@0 E\n@@1 F 7\n")
    assert measure_remote(device, ["/sdcard/a", "/sdcard/b.txt"]) == {"/sdcard/b.txt": (7, True)}
    assert remotefs._sum_sizes("5\n\u00b2\n7\n") == 12


def test_the_measuring_follows_links_as_adb_pull_does():
    """adb pull copies a link to a file as the file, and goes into a link to a
    folder: the sizes count the same (a link's own length is not a size)."""
    from adbcentral import remotefs

    folder, _, rest = tl._MEASURE_FUNCTION.partition("elif")
    assert "find -L " in folder and "stat -L -c %s" in folder
    assert 'stat -L -c %s "$2"' in rest  # a path that is a link to a file
    assert "find -L " in remotefs._sizes_cmd("/sdcard/DCIM")
    assert "stat -L -c %s" in remotefs._sizes_cmd("/sdcard/DCIM").partition("elif")[0]


def _sh_with_links(tmp_path):
    """A POSIX sh whose find -L, stat -L -c and du work as a device's do, and
    a folder with links in it; else None."""
    import shutil
    import subprocess

    sh = shutil.which("sh") or shutil.which("bash")
    if sh is None:
        return None
    (tmp_path / "outside.bin").write_bytes(b"o" * 2000)
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "c.bin").write_bytes(b"c" * 300)
    (tmp_path / "album").mkdir()
    (tmp_path / "album" / "a.bin").write_bytes(b"a" * 100)
    try:
        (tmp_path / "album" / "to_file").symlink_to(tmp_path / "outside.bin")
        (tmp_path / "album" / "to_folder").symlink_to(tmp_path / "other", target_is_directory=True)
        (tmp_path / "file_link").symlink_to(tmp_path / "outside.bin")
    except (OSError, NotImplementedError):
        return None
    try:
        tried = subprocess.run([sh, "-c", f'cd "{tmp_path.as_posix()}" && test -L file_link && '
                                          "find -L album/ -type f -exec stat -L -c %s {} + "
                                          "&& du -sk album | cut -f1"],
                               capture_output=True, text=True)
    except OSError:
        return None
    return sh if tried.returncode == 0 and len(tried.stdout.split()) == 4 else None


def test_links_count_as_what_they_point_to_in_a_real_shell(tmp_path):
    import subprocess

    from adbcentral import remotefs

    sh = _sh_with_links(tmp_path)
    if sh is None:
        pytest.skip("needs a POSIX sh with find -L, stat -L -c and du, and symbolic links")

    def run(command):
        return subprocess.run([sh, "-c", f'cd "{tmp_path.as_posix()}" || exit; ' + command],
                              capture_output=True, text=True).stdout

    result = measure_remote(types.SimpleNamespace(
        shell=lambda command, **_kw: types.SimpleNamespace(stdout=run(command))),
        ["album", "file_link"])
    assert result == {"album": (100 + 2000 + 300, True), "file_link": (2000, True)}
    assert remotefs._sum_sizes(run(remotefs._sizes_cmd("album"))) == 2400
    assert remotefs._sum_sizes(run(remotefs._sizes_cmd("file_link"))) == 2000


# --------------------------------------------------------------------------- #
# a measurement that is no limit, and sums that are not whole
# --------------------------------------------------------------------------- #
def test_a_measurement_made_when_queued_never_holds_the_copy_back():
    """The folder grew after it was measured, and the copy's own total is not
    known (yet): the bytes count on, the measured size stays (at 99 %), and
    the percent follows the total that comes, not the 99 % the old size gave."""
    t = [0.0]
    log = TransferLog(clock=lambda: t[0])
    [item_id] = log.add([("/sdcard/f", "C:/x", "pull")])
    log.set_size(item_id, 3000, exact=True, measured=True)
    log.start(item_id)
    for done in (1000, 3000, 4000, 4500):
        t[0] += 1
        log.moved(item_id, done, None)
    item = log.get(item_id)
    assert item.transferred == 4500  # not held at 3000
    assert (item.size, item.percent) == (3000, 99)
    t[0] += 1
    log.moved(item_id, 4800, 5000)
    assert (item.size, item.transferred, item.percent) == (5000, 4800, 96)


def test_a_few_bytes_over_the_measurement_keep_the_batch_counted_by_bytes():
    """Before the copy's own total, *done* is adb's own I/O count, which may
    be a little more than the file holds: 10 bytes over made the size unknown,
    and the batch's bar jumped from bytes to counting items."""
    t = [0.0]
    log = TransferLog(clock=lambda: t[0])
    one, two = log.add([("/sdcard/a", "C:/x", "pull"), ("/sdcard/b", "C:/x", "pull")])
    log.set_size(one, 3000, exact=True, measured=True)
    log.set_size(two, 9500, exact=True, measured=True)
    log.start(one)
    t[0] += 1
    log.moved(one, 2900, None)
    before = log.stats().fraction
    t[0] += 1
    log.moved(one, 3010, None)
    stats = log.stats()
    assert log.get(one).size == 3000 and log.get(one).percent == 99
    assert stats.by_size and not stats.unknown and stats.bytes_total == 12500
    assert before <= stats.fraction < 0.25  # (3010 of 12500, not one item of two)


def test_a_pushs_progress_counts_what_find_reached(fake_adb, monkeypatch, tmp_path):
    """Pushed into a folder with a link loop or a folder find may not read:
    the numbers it did print are the copy's progress (only a total needs all
    of them), or a healthy push looked stalled and was ended."""
    import adbcentral.core as core
    from adbcentral import ADBHandler
    from adbcentral import remotefs

    local = tmp_path / "maps"
    local.mkdir()
    (local / "a.bin").write_bytes(b"a" * 1000)

    def answer(argv):
        script = argv[-1] if "shell" in argv else ""
        reply = "@@new\n" if "@@merge" in script else f"4000\n{remotefs._SIZES_PARTIAL}\n"
        return 0, reply.encode(), b""

    monkeypatch.setattr(fake_adb, "_answer", answer)
    watch = core._TransferWatch(ADBHandler(ADBConfig(serial="x")), "push", str(local),
                                "/sdcard/maps")
    assert watch._target == "/sdcard/maps"
    assert watch._moved() == 4000


def test_a_measurement_still_gives_a_share_while_it_holds():
    log = TransferLog(clock=lambda: 0.0)
    [item_id] = log.add([("/sdcard/f", "C:/x", "pull")])
    log.set_size(item_id, 4000, exact=True, measured=True)
    log.start(item_id)
    log.moved(item_id, 1000, None)
    item = log.get(item_id)
    assert (item.size, item.transferred, item.percent) == (4000, 1000, 25)


def test_a_folder_whose_files_can_not_all_be_added_up_falls_back_to_du_with_links():
    folder = tl._MEASURE_FUNCTION.partition("elif")[0]
    assert 'du -skL "$2"' in folder and 'du -sk "$2"' in folder  # (-L, else without)


def test_a_partial_sum_is_no_total(fake_adb, monkeypatch, tmp_path):
    """find stopped (a link loop, a folder it may not read): what it counted
    is not the copy's total, and adb's listing would miss the same."""
    import adbcentral.core as core
    from adbcentral import ADBHandler
    from adbcentral import remotefs

    command = remotefs._sizes_cmd("/sdcard/DCIM")
    assert "|| echo " + remotefs._SIZES_PARTIAL in command
    assert remotefs._sum_sizes(f"100\n200\n{remotefs._SIZES_PARTIAL}\n") is None
    assert remotefs._sum_sizes("100\n200\n") == 300

    answers = {}

    def answer(argv):
        if "shell" in argv:
            return 0, answers["shell"].encode(), b""
        return 0, b"000081b0 00000064 655a0000 a.bin\n", b""  # adb ls: one file of 100

    monkeypatch.setattr(fake_adb, "_answer", answer)
    handler = ADBHandler(ADBConfig(serial="x"))

    def total():
        return core._TransferWatch(handler, "pull", str(tmp_path / "x"), "/sdcard/DCIM")._total()

    answers["shell"] = f"100\n200\n{remotefs._SIZES_PARTIAL}\n"
    assert total() is None
    answers["shell"] = f"{remotefs._SIZES_PARTIAL}\n"  # no find there: adb ls answers
    assert total() == 100
    answers["shell"] = "100\n200\n"
    assert total() == 300


def test_a_link_loop_gives_an_estimate_in_a_real_shell(tmp_path):
    import subprocess

    from adbcentral import remotefs

    sh = _sh_with_links(tmp_path)
    if sh is None:
        pytest.skip("needs a POSIX sh with find -L, stat -L -c and du, and symbolic links")
    (tmp_path / "loop").mkdir()
    (tmp_path / "loop" / "a.bin").write_bytes(b"a" * 10)
    (tmp_path / "loop" / "back").symlink_to(tmp_path / "loop", target_is_directory=True)

    def run(command):
        return subprocess.run([sh, "-c", f'cd "{tmp_path.as_posix()}" || exit; ' + command],
                              capture_output=True, text=True).stdout

    result = measure_remote(types.SimpleNamespace(
        shell=lambda command, **_kw: types.SimpleNamespace(stdout=run(command))), ["loop"])
    size, exact = result["loop"]
    assert exact is False and size % 1024 == 0
    assert remotefs._sum_sizes(run(remotefs._sizes_cmd("loop"))) is None

"""A device command as people type it: "adb root" or "root", "adb devices" or
"devices", "adb shell cmd wifi status" or "cmd wifi status".  Never adb or
shell twice, never ``adb shell devices``; the person's own -s wins."""
import pytest

from adbcentral.typed_command import read

S = "SER1"


@pytest.mark.parametrize("text", ["cmd wifi status", "adb shell cmd wifi status",
                                  "  adb  shell  cmd wifi status ", "adb -s SER1 shell cmd wifi status",
                                  'adb shell "cmd wifi status"', "adb.exe shell cmd wifi status"])
def test_a_shell_command_with_or_without_adb_shell(text):
    typed = read(text, S)
    assert (typed.kind, typed.serial, typed.command, typed.note) == ("shell", S, "cmd wifi status", "")
    assert typed.runs() == "adb -s SER1 shell cmd wifi status"


@pytest.mark.parametrize("text, args", [("adb root", ("root",)), ("root", ("root",)),
                                        ("adb devices", ("devices",)), ("devices", ("devices",)),
                                        ("adb remount", ("remount",)), ("unroot", ("unroot",)),
                                        ("adb reboot", ("reboot",)),
                                        ("adb push a.txt /sdcard/", ("push", "a.txt", "/sdcard/"))])
def test_an_adb_command_with_or_without_adb(text, args):
    typed = read(text, S)
    assert (typed.kind, typed.serial, typed.args) == ("adb", S, args)
    assert typed.runs() == "adb -s SER1 " + " ".join(args)
    assert "shell" not in typed.runs()


def test_an_adb_command_typed_alone_says_it_runs_on_the_pc():
    assert read("root", S).note == "'root' is a command of adb on this PC: it runs as adb -s SER1 root"
    assert read("adb root", S).note == ""


def test_a_word_the_device_has_too_stays_a_shell_command():
    for text in ("reboot", "logcat -d", "ls /sdcard", "getprop ro.build.version.release"):
        typed = read(text, S)
        assert typed.kind == "shell" and typed.command == text


def test_the_typed_serial_wins():
    typed = read("adb -s OTHER shell ls /sdcard", S)
    assert (typed.kind, typed.serial, typed.command) == ("shell", "OTHER", "ls /sdcard")
    assert typed.runs() == "adb -s OTHER shell ls /sdcard"
    assert "OTHER" in typed.note
    assert read("adb -s OTHER root", S).runs() == "adb -s OTHER root"


def test_what_is_typed_is_kept():
    text = "  adb shell cmd wifi status "
    assert read(text, S).typed == text


def test_adb_or_adb_shell_alone_says_what_is_missing():
    for text in ("adb", "adb ", " adb -s SER1"):
        assert read(text, S).note == "say what adb is to do after adb"
    alone = read("adb shell", S)
    assert alone.kind == "shell" and alone.command == "" and "alone" in alone.note


def test_a_quote_left_open_is_not_guessed_at():
    typed = read("adb shell echo 'hi", S)
    assert typed.note == "a quote is not closed"

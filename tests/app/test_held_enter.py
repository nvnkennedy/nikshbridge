"""(Second reader, 19.12.) Enter held down on a row of the Sessions list opens one session, and the keyboard moves into its terminal: the
key's repeats must not be typed there (into a serial port they stop U-Boot's countdown or repeat its last command). A terminal that got
the keyboard takes no repeat of a key that was pressed before it had it; a key pressed in it repeats as ever."""
import pytest

pytest.importorskip("PySide6")


def _term(gui):
    from nikshbridge.gui.vt100 import Vt100Terminal
    sent = []
    term = Vt100Terminal(send_fn=sent.append)
    term.resize(600, 300)
    term.show()
    return term, sent


def _key(term, kind, key, text, repeat):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    event = QKeyEvent(QEvent.KeyPress if kind == "press" else QEvent.KeyRelease, key, Qt.NoModifier, text, repeat)
    QApplication.sendEvent(term, event)


def _focus(term):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtWidgets import QApplication
    QApplication.sendEvent(term, QFocusEvent(QEvent.FocusIn, Qt.OtherFocusReason))


def test_repeats_of_an_enter_pressed_elsewhere_are_not_typed(gui):
    from PySide6.QtCore import Qt
    term, sent = _term(gui)
    _focus(term)
    for _ in range(5):
        _key(term, "press", Qt.Key_Return, "\r", True)
    assert b"".join(sent) == b""
    _key(term, "release", Qt.Key_Return, "\r", False)
    _key(term, "press", Qt.Key_Return, "\r", False)            # (pressed again, here)
    assert b"".join(sent) == b"\r"
    term.deleteLater()


def test_a_key_pressed_in_the_terminal_repeats_as_ever(gui):
    from PySide6.QtCore import Qt
    term, sent = _term(gui)
    _focus(term)
    _key(term, "press", Qt.Key_A, "a", False)
    _key(term, "press", Qt.Key_A, "a", True)
    _key(term, "press", Qt.Key_A, "a", True)
    assert b"".join(sent) == b"aaa"
    term.deleteLater()


def test_another_key_after_the_held_one_is_typed(gui):
    from PySide6.QtCore import Qt
    term, sent = _term(gui)
    _focus(term)
    _key(term, "press", Qt.Key_Return, "\r", True)             # (still held from the list)
    _key(term, "press", Qt.Key_L, "l", False)                  # (the user types on)
    _key(term, "press", Qt.Key_S, "s", False)
    assert b"".join(sent) == b"ls"
    term.deleteLater()

"""Device Control's Screen settings popover: as wide as its contents (it was a
680 px menu with the settings squeezed into its right half), words instead of
scrcpy's flags, and the frame rate only where screenshots are used."""
import types

import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def panel(qapp):
    from adbcentral.gui.mirror_panel import MirrorPanel

    mirror = MirrorPanel(types.SimpleNamespace(serial="X1", config=None), None)
    mirror.resize(900, 700)
    mirror.show()
    yield mirror
    mirror.deleteLater()


def test_the_settings_fill_the_popover(panel, qapp):
    menu = panel._build_options_menu()
    menu.popup(panel.mapToGlobal(panel.rect().center()))
    for _ in range(10):
        qapp.processEvents()
    inner = panel._opts_panel
    assert inner.width() == panel._OPTIONS_WIDTH
    assert menu.width() - inner.width() <= 24  # the menu's own frame, no empty half
    menu.close()


def test_plain_words_and_sentence_case(panel):
    panel._build_options_menu()
    from PySide6.QtWidgets import QLabel

    texts = [w.text() for w in panel._opts_panel.findChildren(QLabel)]
    assert "--" not in " ".join(texts)  # no scrcpy flags in the panel itself
    for label, _is_title in panel._opts_headings:
        assert label.text() != label.text().upper()


def test_the_frame_rate_shows_only_for_screenshots(panel):
    panel._build_options_menu()
    panel.set_screen_backend("scrcpy")
    panel._sync_renderer_controls()
    assert panel.cmb_screencap_fps.isHidden()
    panel.set_screen_backend("screencap")
    panel._sync_renderer_controls()
    assert not panel.cmb_screencap_fps.isHidden()

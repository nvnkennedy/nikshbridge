"""The marks for colours that the Logs page's history keeps (:mod:`.scrollback`)."""

from __future__ import annotations

import re

SGR_KEEP_MAX = 64
STYLE_ESC_RE = re.compile(r"\x1b(?:\[[0-9;:]*m|\]133;B\x07)")
STYLE_ESC_BYTES_RE = re.compile(rb"\x1b(?:\[[0-9;:]*m|\]133;B\x07)")

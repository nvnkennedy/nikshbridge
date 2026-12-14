"""NikShBridge's release, for the parts of the engine that ask: the tools' stamp, and sharing the devices of another PC, which installs
NikShBridge there."""

from __future__ import annotations

from .. import __version__


def current_version() -> str:
    return __version__


def wheel_url(version: str) -> str:
    """Where the wheel of *version* is published."""
    return f"https://github.com/nvnkennedy/nikshbridge/releases/download/v{version}/nikshbridge-{version}-py3-none-any.whl"

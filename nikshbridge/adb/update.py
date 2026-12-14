"""The release of ADB Central whose engine is in this folder, for the parts of it that ask: the tools' stamp, and the share of a PC's
devices that is set up on another machine (it runs ADB Central there)."""

from __future__ import annotations

ENGINE = "1.4.0"


def current_version() -> str:
    return ENGINE


def wheel_url(version: str) -> str:
    """Where the wheel of *version* is published."""
    return ("https://github.com/nvnkennedy/adbcentral/releases/download/"
            f"v{version}/adbcentral-{version}-py3-none-any.whl")

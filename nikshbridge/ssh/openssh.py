"""Microsoft's OpenSSH for Windows, for setting up an SSH server on a PC: fetched once from its release page and checked.

It is not in the package (15 MB). Without a network, put the three files into :func:`folder` yourself; they are checked the same way.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import urllib.request

from ..paths import state_path

RELEASE = "10.0.0.0p2-Preview"
URL = "https://github.com/PowerShell/Win32-OpenSSH/releases/download/" + RELEASE + "/"
FILES = {
    "OpenSSH-Win64.zip": "23f50f3458c4c5d0b12217c6a5ddfde0137210a30fa870e98b29827f7b43aba5",
    "OpenSSH-ARM64.zip": "698c6aec31c1dd0fb996206e8741f4531a97355686b5431ef347d531b07fcd42",
    "OpenSSH-Win32.zip": "c61d7fea20ddfe0fc50eb56210a66464557721120f7794ff9cc883b5ba526abd",
}


def folder() -> str:
    return state_path("openssh", RELEASE)


def for_this_pc() -> str:
    """The file for this PC's processor."""
    import platform
    machine = (os.environ.get("PROCESSOR_ARCHITEW6432") or platform.machine()).upper()
    return {"AMD64": "OpenSSH-Win64.zip", "ARM64": "OpenSSH-ARM64.zip"}.get(machine, "OpenSSH-Win32.zip")


def _sum(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for piece in iter(lambda: fh.read(1 << 20), b""):
            digest.update(piece)
    return digest.hexdigest()


def missing() -> list:
    """The files that are not there, or not what they should be."""
    return [name for name, wanted in FILES.items()
            if not os.path.isfile(os.path.join(folder(), name)) or _sum(os.path.join(folder(), name)) != wanted]


def fetch(log=lambda text: None) -> str:
    """The folder with all three files, fetched where they are missing. OSError says what went wrong. Blocks: never on the window's thread."""
    for name in missing():
        os.makedirs(folder(), exist_ok=True)
        log(f"Fetching {name} from Microsoft's OpenSSH release {RELEASE}…")
        handle, part = tempfile.mkstemp(dir=folder(), suffix=".part")
        try:
            with os.fdopen(handle, "wb") as fh:
                try:
                    with urllib.request.urlopen(URL + name, timeout=30) as answer:
                        for piece in iter(lambda: answer.read(1 << 18), b""):
                            fh.write(piece)
                except OSError as exc:
                    raise OSError(f"{name} could not be fetched ({exc}). Without a network, put it into {folder()}") from None
            if _sum(part) != FILES[name]:
                raise OSError(f"{name} is not the file Microsoft released (its checksum differs): it was not kept")
            os.replace(part, os.path.join(folder(), name))
        finally:
            if os.path.exists(part):
                os.remove(part)
    return folder()

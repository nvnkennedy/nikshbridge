"""Where NikShBridge keeps its per-user state: one answer for the window, the engines and the commands.

``NIKSHBRIDGE_HOME`` relocates it (portable installs, tests). Shell Central's ``SHELLCENTRAL_HOME`` does not: following it would move
the folder of someone who has it set, and their sessions would seem gone (old_tools reads Shell Central's sessions there).
"""

from __future__ import annotations

import os


def state_dir() -> str:
    """``$NIKSHBRIDGE_HOME`` if set, otherwise ``~/.nikshbridge``. Not created here."""
    override = os.environ.get("NIKSHBRIDGE_HOME")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), ".nikshbridge")


def state_path(*parts: str) -> str:
    """A path inside :func:`state_dir`."""
    return os.path.join(state_dir(), *parts)

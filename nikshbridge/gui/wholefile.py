"""A file the user saves: written beside its place and moved there once it is whole. A save that breaks off leaves the older file as it
was, and one that a virus scanner has open for a moment is tried again."""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile

from .._jsonstore import _replace_with_retry


@contextlib.contextmanager
def writing(path: str, mode: str = "w", **options):
    """As ``open(path, mode, ...)`` for writing. OSError where the folder or the file there cannot be written."""
    path = os.path.realpath(path)
    if os.path.exists(path) and not stat.S_ISREG(os.stat(path).st_mode):      # a device, a pipe: nothing to put beside it
        with open(path, mode, **options) as fh:
            yield fh
        return
    if os.path.exists(path) and not os.access(path, os.W_OK):
        raise PermissionError(13, "The file there is read-only", path)
    handle, beside = tempfile.mkstemp(prefix=".", suffix=".part", dir=os.path.dirname(path) or ".")
    try:
        with open(handle, mode, **options) as fh:
            yield fh
        if os.name != "nt":
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(beside, stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else 0o666 & ~umask)
        _replace_with_retry(beside, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(beside)
        raise

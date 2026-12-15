"""The engine's transfer policy (:mod:`nikshbridge.ssh.engine._transfer`), run beside the SFTP client it is given."""

from __future__ import annotations

from ..worker import beside
from .engine import _transfer
from .engine._transfer import S_IFLNK, SHARED_MEMORY, TEMP_SUFFIX, UNKNOWN, NotInPlace, left_half, temp_name    # noqa: F401


def _there(name):
    def call(sftp, *args, **kwargs):
        if kwargs.get("existing") is UNKNOWN:       # that default is only itself in its own process
            del kwargs["existing"]
        return beside(sftp, getattr(_transfer, name), sftp, *args, **kwargs)
    call.__name__, call.__doc__ = name, getattr(_transfer, name).__doc__
    return call


put_file, get_file, put_stream, put_data, resolve, rename_over, stat_or_none, shared_memory = map(
    _there, ("put_file", "get_file", "put_stream", "put_data", "resolve", "rename_over", "stat_or_none", "shared_memory"))

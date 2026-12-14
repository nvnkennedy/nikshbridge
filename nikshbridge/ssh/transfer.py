"""The engine's transfer policy (:mod:`nikshbridge.ssh.engine._transfer`), run beside the SFTP client it is given."""

from __future__ import annotations

from ..worker import beside
from .engine import _transfer
from .engine._transfer import S_IFLNK, TEMP_SUFFIX, UNKNOWN, NotInPlace, temp_name    # noqa: F401


def _there(name):
    function = getattr(_transfer, name)

    def call(sftp, *args, **kwargs):
        if kwargs.get("existing") is UNKNOWN:       # that default is only itself in its own process
            del kwargs["existing"]
        return beside(sftp, function, sftp, *args, **kwargs)
    call.__name__, call.__doc__ = name, function.__doc__
    return call


put_file, get_file, put_stream, put_data, resolve, rename_over, stat_or_none = map(
    _there, ("put_file", "get_file", "put_stream", "put_data", "resolve", "rename_over", "stat_or_none"))

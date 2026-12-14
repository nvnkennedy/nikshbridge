"""Phones and head units over ADB: ADB Central's engine (its files, unchanged) and, in :mod:`.gui`, the pages of an ADB session.

What NikShBridge needs differently is here, around the engine: its folder is NikShBridge's own (:mod:`nikshbridge.paths`), never
``~/.adbcentral``. The names of the library (``ADBHandler``, ``list_devices`` ...) load their module on first use.
"""

from __future__ import annotations

from .. import __version__  # noqa: F401 - the tools' report names it
from .. import paths as _paths
from . import config as _config

_config.user_dir = _paths.state_dir        # (user_path() asks it on every call)

_NAMES = {
    "config": "ADBConfig AUTOMOTIVE_AUDIO_ARGS ScrcpyOptions format_host_port parse_host_port user_dir user_path validate_port",
    "core": "ADBHandler ADBDevice ShellSession ForwardHandle",
    "devices": "Device list_devices first_online remote_devices mdns_devices start_shared_server stop_shared_server server_is_shared "
               "install_startup uninstall_startup install_serve_task uninstall_serve_task open_firewall",
    "scrcpy": "launch_scrcpy ScrcpySession resolve_host is_remote_session is_local_host",
    "audio": "AudioCapture AudioCaptureError",
    "tools": "find_adb find_scrcpy adb_available scrcpy_available adb_version tool_version locate diagnose ADB_DOWNLOAD SCRCPY_DOWNLOAD",
    "toolsdl": "fetch_tools download_platform_tools download_scrcpy tools_dir check_updates upgrade_tools update_tool check_tool "
               "auto_update tools_report",
    "results": "TIMEOUT_EXIT_CODE CommandResult TransferResult StreamResult OperationResult strip_ansi",
    "exceptions": "ADBError ADBNotFoundError ADBConnectionError ADBTimeoutError ADBDeviceTimeoutError ADBCancelledError "
                  "ADBNotConnectedError ADBCommandError ADBTransferError ADBInstallError ScrcpyError DEVICE_PROBLEMS device_problem",
}
_WHERE = {name: module for module, names in _NAMES.items() for name in names.split()}
__all__ = [*_WHERE, "__version__"]


def __getattr__(name):
    if name not in _WHERE:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module
    return getattr(import_module(f".{_WHERE[name]}", __name__), name)

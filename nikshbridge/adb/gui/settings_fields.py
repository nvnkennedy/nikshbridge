"""The ADB settings for the settings page of a host program: fields in the form of nikshbridge.gui.settings_api, and their actions."""

from __future__ import annotations

from . import settings

# what the window remembers by itself, and the login for other PCs, which belongs to its dialog
NOT_SETTINGS = ("recent_network_hosts", "recent_remote_hosts", "deploy_user", "deploy_remember",
                # (remembered lists, kept by the device page: an app tile's choice per model, own shortcuts, known Wi-Fi networks)
                "app_tile_choices", "own_shortcuts", "wifi_networks", "wifi_open_networks")
_PIN = "This copy runs even while a newer release is on the PC."
HISTORY_MB = 1024
LOG_FORMATS = ("threadtime", "time", "brief", "tag", "process", "long", "raw")


def sections(field) -> list:
    """*field*: settings_api's maker of one."""
    def f(key, label, kind, help_text="", **more):
        default = settings.DEFAULTS.get(key, more.pop("default", None))
        return field(key, label, kind, help_text, default=list(default) if isinstance(default, list) else default, **more)

    def choices(*pairs):
        return [{"value": value, "label": label} for value, label in pairs]
    quick = [{"key": "name", "label": "Name", "type": "text", "help": "What the button says; empty: its command"},
             {"key": "command", "label": "Command", "type": "text", "help": "One line, run as if it was typed"}]
    return [
        {"key": "adb_tools", "title": "adb and scrcpy", "help": "Empty paths: found, fetched and kept new by themselves.", "fields": [
            f("adb_path", "adb", "file", "With a path, the newest of that copy and NikShBridge's own runs. The server that runs keeps its adb until "
              "it is restarted."),
            f("adb_path_pinned", "adb: use exactly this copy", "bool", _PIN),
            f("scrcpy_path", "scrcpy", "file", "With a path, the newest of that copy and NikShBridge's own runs, from the next screen on."),
            f("scrcpy_path_pinned", "scrcpy: use exactly this copy", "bool", _PIN),
            f("auto_update_tools", "Keep both at their newest release", "bool", "Looked at once a day.", scope="host"),
            f("stop_adb_on_exit", "Close adb and scrcpy when the program closes", "bool", "Never a server that another program started.", scope="host"),
            f("keep_adb_server", "Keep the adb server running for the next start", "bool", "Starting it takes about 5 seconds. Off: the server NikShBridge started stops when it closes. A program holding NikShBridge keeps it for itself with NIKSHBRIDGE_KEEP_ADB_SERVER=1 instead.", scope="host"),
            f("auto_save_targets", "Save a device that was opened", "bool", "In NikShBridge's own window only.", scope="host")]},
        {"key": "adb_screen", "title": "Screen of a device", "help": "", "fields": [
            f("screen_backend", "Picture by", "choice", "Screens that run take it at once.",
              choices=choices(("scrcpy", "scrcpy, with its own defaults"), ("screencap", "adb screencap, where scrcpy does not run"))),
            f("scrcpy_audio", "Play the device's sound on this PC", "bool", "Android 11 or newer. A screen that runs starts again with it."),
            f("scrcpy_stay_awake", "Keep the device awake meanwhile", "bool", "From the next screen on."),
            f("scrcpy_turn_screen_off", "Turn the device's own screen off meanwhile", "bool", "From the next screen on."),
            f("max_live_screens", "Screens at once", "int", "One more pauses a screen nobody sees.", minimum=1, maximum=12, step=1),
            f("lighter_screens", "Lighter video from the third screen on", "bool")]},
        {"key": "adb_pages", "title": "Pages of a device", "help": "They apply to pages opened from now on.", "fields": [
            f("logcat_format", "Logcat format", "choice", choices=choices(*((n, n) for n in LOG_FORMATS))),
            f("terminal_quick_row", "One-click commands above the terminal", "bool"),
            f("terminal_quick_commands", "One-click commands", "list", "The buttons, in their order.", list_fields=quick),
            f("history_limit_mb", "Output kept per terminal", "int", "For Save and Copy all. 0: no limit.", minimum=0, maximum=1_048_576, step=64,
              unit="MB", default=HISTORY_MB),
            f("apps_view", "Apps page", "choice", choices=choices(("list", "List"), ("columns", "Columns"))),
            f("phone_page_on_head_units", "Phone page for head units, too", "bool")]},
    ]


def values() -> dict:
    """``{key: value}`` of these settings as saved now."""
    now = settings.load()
    return dict({key: value for key, value in now.items() if key not in NOT_SETTINGS and key not in settings.SHARED},
                history_limit_mb=now.get("history_limit_mb", HISTORY_MB))


def clean_item(key: str, item: dict):
    """``(problem, entry)`` of one entry of a list setting."""
    entry = {"name": item.get("name", "").strip(), "command": item.get("command", "").strip()}
    return (None, entry) if entry["command"] and "\n" not in entry["command"] else ("needs a command of one line", None)


ACTIONS = [{"key": "detect_adb", "label": "Find adb", "section": "adb_tools", "help": "The adb that runs while its path is empty."},
           {"key": "detect_scrcpy", "label": "Find scrcpy", "section": "adb_tools", "help": "The scrcpy that runs while its path is empty."}]


def run_action(key: str):
    """The answer of one of :data:`ACTIONS`, None for another key."""
    tool = {"detect_adb": "adb", "detect_scrcpy": "scrcpy"}.get(key)
    if tool is None:
        return None
    from .. import tools
    path, source = tools._discover_with_source(tool)
    if not path:
        return {"ok": False, "values": {}, "message": f"There is no {tool} on this PC yet. It is fetched with the first device that opens."}
    version = tools.tool_version(tool, path)
    return {"ok": True, "values": {f"{tool}_path": path},
            "message": f"{tool} {version or '(release unknown)'}: {path} ({tools.SOURCE_TEXT.get(source, source)})"}

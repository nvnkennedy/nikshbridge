"""A saved ADB session as the engine understands it. No Qt: the window and the commands use it."""

from __future__ import annotations

from .config import format_host_port, parse_host_port, validate_port

KINDS = ("usb", "network", "remote")


def target_of(session: dict) -> dict:
    """*session* (``{"name", "type": "adb", "serial" or "host" + "port", "server_host", "server_port"}``) as the pages know a device:
    ``type`` usb, network or remote (an adb server on another PC). NikShBridge's own saved targets are understood too."""
    s = session or {}
    kind, name = s.get("type"), str(s.get("name") or "").strip()
    serial, host = str(s.get("serial") or "").strip(), str(s.get("host") or "").strip()
    server = str(s.get("server_host") or s.get("adb_host") or "").strip()
    if kind == "usb":
        host = server = ""
    if not (host or server) and parse_host_port(serial)[1]:
        host, port = parse_host_port(serial)            # a device adb reaches over Wi-Fi
        return {"name": name, "type": "network", "host": host, "port": port}
    port = validate_port(s.get("port") or 5555)
    if server:
        return {"name": name, "type": "remote", "adb_host": server, "adb_port": validate_port(s.get("server_port") or s.get("adb_port") or 5037),
                "serial": serial or (format_host_port(host, port) if host else "")}
    if host:
        return {"name": name, "type": "network", "host": host, "port": port}
    return {"name": name, "type": "usb", "serial": serial, "server_port": validate_port(s.get("server_port") or 5037)}


def session_of(row: dict) -> dict:
    """*row* (a saved ADB session, or a target as ADB Central saves it) as NikShBridge saves one; ValueError where it is neither."""
    if not isinstance(row, dict) or row.get("type") not in ("adb", *KINDS):
        raise ValueError("not a saved target")
    if not str(row.get("name") or "").strip():
        raise ValueError("a target needs a name")
    if row["type"] == "network" and not row.get("host"):
        raise ValueError("a network target needs HOST[:PORT]")
    if row["type"] == "remote" and not row.get("adb_host"):
        raise ValueError("a remote target needs the adb server HOST[:PORT]")
    target = target_of(row)
    return {"name": target["name"], "type": "adb", "serial": target.get("serial", ""), "host": target.get("host", ""),
            "port": target.get("port", 5555), "server_host": target.get("adb_host", ""),
            "server_port": target.get("adb_port") or target.get("server_port") or 5037,
            **{key: row[key] for key in ("first_page", "icon", "quick_cmds", "pinned") if key in row}}


def config_fields(session: dict) -> dict:
    """The fields of an ``ADBConfig`` for *session*, without the paths of adb and scrcpy."""
    target = target_of(session)
    if target["type"] == "network":
        return {"serial": None, "host": target["host"], "port": target["port"]}
    if target["type"] == "remote":
        return {"serial": target["serial"] or None, "adb_server_host": target["adb_host"], "adb_server_port": target["adb_port"]}
    return {"serial": target["serial"] or None, "adb_server_port": target["server_port"]}


def where(session: dict) -> str:
    """Where the device is, for a list."""
    target = target_of(session)
    if target["type"] == "network":
        return format_host_port(target["host"], target["port"])
    device = target["serial"] or "(the only device)"
    return device if target["type"] == "usb" else f"{device} on {format_host_port(target['adb_host'], target['adb_port'])}"


def saved() -> list:
    """The saved sessions of type "adb", in the list's order."""
    from ..gui.sessions import SessionStore
    return [s for s in SessionStore().sessions if s.get("type") == "adb"]

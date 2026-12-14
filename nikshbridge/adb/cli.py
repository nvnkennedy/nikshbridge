"""The text the tools window copies (:mod:`.gui.tools_window`)."""

from __future__ import annotations


def _when(epoch) -> str:
    """An epoch time as the local ``YYYY-MM-DD HH:MM``, or "never"."""
    import time as _time

    if not isinstance(epoch, (int, float)) or epoch <= 0:
        return "never"
    return _time.strftime("%Y-%m-%d %H:%M", _time.localtime(epoch))


def _tools_status_text(report: dict) -> str:
    """The tools' report for a person (see toolsdl.tools_report)."""
    lines = []
    own = report["adbcentral"]
    lines.append(f"NikShBridge {own['version']} - adb and scrcpy (tools folder {report['tools_folder']})")
    auto = report["auto_update"]
    if auto["enabled"] and not auto["last_check"]:
        lines.append(f"Automatic updates: on (every {auto['interval_hours']} h) - not run yet; "
                     "the next GUI start or scrcpy / audio command runs it")
    elif auto["enabled"]:
        lines.append(f"Automatic updates: on (every {auto['interval_hours']} h) - last check "
                     f"{_when(auto['last_check'])}, next after {_when(auto['next_check'])}")
    else:
        lines.append(f"Automatic updates: off ({auto['why_off']})")
    state_text = {"up-to-date": "up to date", "update-available": "UPDATE AVAILABLE",
                  "unknown": "not checked yet",
                  "not-found": "NOT FOUND",
                  "older-in-use": "AN OLDER COPY RUNS (set on purpose: used exactly)",
                  "not-downloadable": "NikShBridge downloads none for this machine"}
    for tool in ("adb", "scrcpy"):
        r = report[tool]
        lines.append("")
        if r["path"]:
            lines.append(f"{tool:7} {r['version'] or '(release unknown)':8} {r['path']}")
            lines.append(f"{'':7} from    {r['source_text']}")
        else:
            lines.append(f"{tool:7} not found{': ' + r['error'] if r['error'] else ''}")
        latest = r["latest"] or "?"
        lines.append(f"{'':7} latest  {latest} - {state_text.get(r['state'], r['state'])}")
        if r.get("latest_error"):
            lines.append(f"{'':7}         why: {r['latest_error']}")
        names = {"google": "Google", "github": "GitHub", "winget": "winget"}
        for source, newest in (r.get("latest_by_source") or {}).items():
            why = (r.get("source_errors") or {}).get(source)
            lines.append(f"{'':7}         {names.get(source, source)}: {newest or '?'}"
                         + (f" ({why})" if why and not newest else ""))
        if r["state"] == "older-in-use" and r.get("newest_other"):
            lines.append(f"{'':7}         {r['newest_other']} is on this PC (below): untick \"Use "
                         "exactly this copy\" in Settings > Tools / clear ADBCENTRAL_"
                         + tool.upper() + " to use it")
        if not r["downloadable"]:
            lines.append(f"{'':7}         NikShBridge downloads no {tool} for this machine")
        if r["note"]:
            lines.append(f"{'':7} note    {r['note']}")
        if tool == "adb":
            server = report["adb_server"]
            if not server["running"]:
                lines.append(f"{'':7} server  not running on port {server['port']}")
            else:
                what = f"adb {server['version']}" if server["version"] else f"protocol {server['protocol']}"
                where = f" ({server['executable']})" if server["executable"] else ""
                tail = "" if server["same_as_adb"] or not server["executable"] else (
                    ": another copy; it runs the adb above from its next start")
                lines.append(f"{'':7} server  port {server['port']} runs {what}{where}{tail}")
        for index, other in enumerate(r["others"]):
            relation = {"older": "older, not used", "same": "same release, not used",
                        "newer": "NEWER, not used", "unknown": "not used"}[other["relation"]]
            head = "others " if index == 0 else ""
            lines.append(f"{'':7} {head:7} {other['version'] or '?':8} {other['path']}   "
                         f"({other['source_text']}) {relation}")
    return "\n".join(lines)

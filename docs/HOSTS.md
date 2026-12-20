# Embedding NikShBridge in your own application

The whole NikShBridge GUI — the Sessions panel, tabbed terminals, SFTP browser, Logs
page, split view, settings — can live inside another application and be
driven from it. It looks and behaves exactly like the NikShBridge desktop app,
because it *is* the desktop app, running as a guest.

There are two ways in:

| Your application is… | Use | How it runs |
|---|---|---|
| Python with Qt: PySide6, PyQt5, PyQt6, PySide2 | [`NikShBridgeHost`](#a-qt-application-in-python-nikshbridgehost) | a `QWidget` that runs NikShBridge as its own process and holds its window: a crash there leaves your program running |
| anything else: C# WinForms / WPF, C++ Win32 / MFC / Qt, Electron, Java, Delphi, LabVIEW, Python with Tk / wxPython … | [the NikShBridge process](#part-1--any-application-the-nikshbridge-process) | NikShBridge runs as its own process inside one of your windows, and you drive it over JSON lines on its stdin / stdout |
| a PySide6 application that wants NikShBridge in its own process | [`NikShBridgeWidget`](#part-2--pyside6-applications-nikshbridgewidget) | a `QWidget` in your own process: a native crash in it ends your program too |

All of them give you the same commands (open sessions, type into them, read the screen,
run commands over their connection, theme …) and the same events (opened,
connected, dropped, failed, closed).

**Licensing.** NikShBridge is licensed under the GNU GPL v3 (see LICENSE). In the
first two ways NikShBridge stays a separate program that your application starts and
talks to over a pipe; the last loads it into your program's own process.
Which obligations follow for an
application you distribute depends on that difference; check the GPL's terms
for your case.

# Part 1 — Any application: the NikShBridge process

## A Qt application in Python: `NikShBridgeHost`

```python
from nikshbridge.embed_qt import NikShBridgeHost

view = NikShBridgeHost(hide=("log_dock",))            # any layout, tab or dock
view.started.connect(lambda: view.client.connect_ssh("10.0.0.5", username="root"))
view.event_received.connect(lambda e: print(e["event"], e))
view.crashed.connect(lambda code, detail: print("NikShBridge ended:", code, detail))
tabs.addTab(view, "SSH")
```

[`examples/embed_host_qt.py`](../examples/embed_host_qt.py) is a complete host. The
widget uses the Qt your program has imported (else the first of PyQt5, PySide6,
PyQt6, PySide2 it finds). It starts NikShBridge the first time it is shown, on a
thread of its own, and NikShBridge ends with the widget, with your application
(also when that is killed), or on `stop()`.

| Option | Meaning |
|---|---|
| `command` (a list) or `exe` (a path) | how to start NikShBridge; by default as `embed_client.gui_command()` finds it |
| `hide`, `theme`, `layout`, `font_family`, `font_size`, `env`, `timeout` | as for [`launch`](#from-python-nikshbridgeembed_client) (`timeout` 90 s) |
| `hosting` | `"child"` (the default) or `"owned"`: see [Two ways to be hosted](#two-ways-to-be-hosted) |
| `autostart` | `False`: only `start()` starts it |
| `follow_minimum` | `True`: NikShBridge's minimum size becomes the widget's, so your layout makes room instead of cutting it off |
| `show_crash_page` | `False`: no message in the widget after an end nobody asked for |

| Signal | When |
|---|---|
| `started` | `client`, the [`NikShBridgeProcess`](#from-python-nikshbridgeembed_client), can be used |
| `failed(str)` | it could not start, and why |
| `event_received(object)` | every [event](#events), a dict, in order |
| `settings_changed(list)` | keys of NikShBridge's settings that changed |
| `minimum_changed(int, int)` | the least this widget needs to show all of NikShBridge, in its own logical pixels (also the attribute `nikshbridge_minimum`); told once it has held for 300 ms |
| `crashed(int, str)` | an end nobody asked for: the exit code (as a signed 32-bit number) and what is known of it: the code's name, the last lines of stderr, what was written to `crash.log` |
| `finished` | its process has ended, by any route: once for each `started` (after `crashed`, if that comes) |

`start()`, `stop()`, `restart()` and `is_running` do what they say. After an end
nobody asked for the widget shows a short message with a Restart button; it never
restarts by itself. `setFocus()` on the widget puts the keyboard in NikShBridge.

Never wait in your GUI thread for something the user has to do in NikShBridge
(`client.confirm_close()`): use `client.call_async` and the events.

`NikShBridgeHost` is a convenience around `NikShBridgeProcess`, which is the API for
every host: a program that arranges its windows itself uses that one alone.

## Two ways to be hosted

| | `child` (the default) | `owned` (Windows) |
|---|---|---|
| What it is | a child window of yours | a frameless window of its own, kept exactly over yours and right above your top-level window |
| Moving, resizing, hiding, tabs, minimizing | Windows moves it with yours | it follows your window's system events; while your window is dragged fast it can be a few pixels behind |
| Your own widgets drawn over it | are drawn over it | are covered by it (dialogs and menus, which are windows, are not) |
| The keyboard and the mouse | one input queue for both programs: while one hangs, typing and clicks can stop in the other | two queues: either program can hang and the other goes on |
| While NikShBridge hangs | its picture moves and hides with your window | its picture stays where it was |
| Active window | yours, always | a click inside makes its window the active one (your title bar stays drawn as active) |

Take `child` where your interface draws over NikShBridge or your users drag its window
a lot. Take `owned` where neither program may ever stop the other. Other toolkits
choose with `--hosting`; the commands and events are the same.

Windows' own owner relation is not used in `owned`: the owner's thread waits for
the windows it owns whenever it comes to the front, so a click on the host would
freeze it while NikShBridge hangs.

As a `child`, NikShBridge takes back the hidden ties Windows makes between the two
programs' windows, so that minimizing your window does not wait for a NikShBridge that
hangs (0.01 s instead of 3 s). While the keyboard is inside it that wait stays;
`NIKSHBRIDGE_PART_INPUT=1` in its environment parts the keyboard's queue too as long as
it hangs. `NIKSHBRIDGE_WINDOW_TIES=0` switches all of this off. If your program ends
while NikShBridge hangs, it ends by itself. This needs the ADB part to be on.

To place the window yourself, start it with `--frameless` instead of `--embed`: a
frameless window without a taskbar button, hidden until you give it a place
(`set_geometry`, in pixels of the screen) and show it (`set_visible`). Its handle is
the `window` of `ready`; you may make it a window that yours owns, with the above in
mind.

## Any toolkit

```text
 your application (any toolkit)                 NikShBridge (its own process)
┌──────────────────────────────────┐
│ your toolbar, your pages …       │   starts   NikShBridge.exe
│ ┌──────────────────────────────┐ │ ─────────► --embed <window handle>
│ │ a panel / frame of yours     │ │            --control stdio
│ │  ╔════════════════════════╗  │ │
│ │  ║ NikShBridge fills it, and ║  │ │  stdin:  {"id":1,"cmd":"connect_ssh",…}
│ │  ║ follows its size       ║  │ │  stdout: {"id":1,"ok":true,…}
│ │  ╚════════════════════════╝  │ │          {"event":"session_connected",…}
│ └──────────────────────────────┘ │
└──────────────────────────────────┘
```

1. Give NikShBridge a window of its own in your UI: an empty panel, frame or child
   window. Get its native handle (table below).
2. Start `NikShBridge.exe --embed <handle> --control stdio` (or
   `python -m nikshbridge …` where PySide6 is installed) with stdin and stdout
   redirected. NikShBridge appears inside that window, fills it, and follows it when
   it is resized, hidden or shown.
3. Read its stdout line by line: each line is a JSON object. Wait for
   `{"event": "ready"}`, then send requests on its stdin.
4. To finish, send `shutdown` (or just close stdin, or destroy the window: it
   notices either and closes cleanly).

This way in comes from Shell Central, where each host was checked on Windows 11 at
125 % display scaling. NikShBridge's own tests drive its process over JSON lines:

| Host | Checked |
|---|---|
| Python + Tk (DPI-aware and DPI-unaware) | child of the frame and fills it exactly, follows resizes, `set_geometry` / `fill_parent`, real mouse clicks and keystrokes reach its terminal, Tk's own entry gets the keyboard back, closing the Tk window ends NikShBridge cleanly |
| a PyQt5 application, as a separate process (what a Qt C++ application does too) | the same, plus hiding and showing with the host's tab |
| `NikShBridgeHost` in a PySide6 application, `child` and `owned`, at 100 % and 125 % | fills its slot exactly; follows resizing, moving, a tab switch, hiding, minimizing; real clicks and keystrokes go where they were made, both ways; the end of either program. PyQt5, PyQt6 and PySide2 hosts of this widget are not tested |
| C# WinForms, DPI-unaware (`examples/embed_host_winforms.cs`) | child of the panel and fills it exactly, follows a resize, commands sent over the channel run in the embedded terminal, closing the form ends NikShBridge |

| Platform | Status |
|---|---|
| Windows 10 / 11 | supported and tested |
| Linux (X11) | not tested. Qt supports foreign windows there, but NikShBridge does not follow the parent's size by itself, so send `set_geometry` when it changes |
| macOS | no: macOS does not let one process put a window inside another's. Use `--control stdio` without `--embed` (NikShBridge in a window of its own, driven by you) |

## Getting the window handle

| Toolkit | The handle to pass |
|---|---|
| Win32 / MFC / C++ | the `HWND` of a child window you create for NikShBridge |
| C# WinForms | `panel.Handle` of a `Panel` (Dock = Fill) — see `examples/embed_host_winforms.cs` |
| C# WPF | the child `HWND` your `HwndHost.BuildWindowCore` creates |
| Python Tk | `frame.winfo_id()` after `root.update()` — see `examples/embed_host_tk.py` |
| wxPython | `panel.GetHandle()` |
| PySide6 / PyQt6 / Qt C++ | `int(widget.winId())` of a `QWidget` with `Qt.WA_NativeWindow` set |
| Java (Swing / AWT) | `Native.getComponentID(canvas)` (JNA) of a heavyweight `Canvas` |
| Electron | `win.getNativeWindowHandle()` (read as a pointer-sized integer), then `set_geometry` with the placeholder element's rectangle × `screen.getPrimaryDisplay().scaleFactor` |
| Delphi / Lazarus | `Panel.Handle` |

Give NikShBridge a window of its own. It fills the window's whole client area unless
you send `set_geometry`.

## Starting it

```text
NikShBridge.exe --embed <handle> --control stdio [--hosting child|owned]
    [--hide PARTS] [--theme NAME] [--layout standard|compact]
    [--font-family NAME] [--font-size POINTS]
NikShBridge.exe --frameless --control stdio …
python -m nikshbridge --embed <handle> --control stdio …        (with PySide6 installed)
```

`--hide` takes a comma-separated list of `menu_bar`, `ribbon` (the tab row's tools:
New, Quick connect, the work area button), `sidebar` (the Sessions panel
and its handle), `log_dock` (the log and its chip), `status_bar`, `home` (the start page),
`toasts` (the cards in the corner, see [Toasts](#toasts)), `settings_entry` (File › Settings…, for a host that shows NikShBridge's settings on a
page of its own: see [Settings](#settings)). `--theme` takes a theme name or `inherit`.
`--layout` is View › Layout, `--font-family` and `--font-size` (8 to 12 points, 10.5
without it) the font of NikShBridge's own text: your program's, so the two look like
one. These four hold from the first paint, for this run only, and are never saved.
The terminals keep the font of NikShBridge's settings.
A wrong option ends it at once
with exit code 2 and the reason on stderr, before anything is sent on stdout.
A host without Python uses the Windows app of the GitHub release, which needs none, and
ships it itself.

**adb in a host.** With the ADB part on, NikShBridge starts adb's server as it starts, and stops the server it started when it
closes (never one another program started). A host that goes on using adb after NikShBridge closes starts it with
`NIKSHBRIDGE_KEEP_ADB_SERVER=1` in its environment: the server stays, and the user's own setting (Settings › ADB › "Keep the adb
server running for the next start", `keep_adb_server`) is left as it is. One adb for the host and NikShBridge:
`NIKSHBRIDGE_ADB` and `NIKSHBRIDGE_SCRCPY` name the copies to use, `NIKSHBRIDGE_AUTO_FETCH=0` keeps NikShBridge from fetching or
updating them. (`env` of `launch` / `NikShBridgeHost` replaces the environment: pass `dict(os.environ, …)`.)

**The keyboard.** (`--hosting child`; an `owned` window is activated by a click, as
any window.) A click inside NikShBridge gives it the keyboard (it joins its
input to your window's thread, as Windows does for a parent and child window), and
everything typed then goes to it, Ctrl+C and Tab included. A click on one of
your own controls takes the keyboard back: Win32, WinForms and WPF controls do
that by themselves, and `NikShBridgeHost` sees to it for Qt. Tk does not (it only takes the keyboard when its window is
activated), so a Tk host adds
`root.bind_all("<Button-1>", lambda e: e.widget.focus_force(), add="+")`, as
`examples/embed_host_tk.py` does. The `focus` request hands the keyboard to
NikShBridge from code. An `owned` window can only come to the front when your program,
while it is in front itself, allows it: call Windows' `AllowSetForegroundWindow` with
the `pid` of `ready` first (`nikshbridge.embed_client` does).

Never put passwords on the command line (other processes can read it): send them
in `connect_ssh` over stdin. NikShBridge takes on your window's DPI awareness by
itself, so both sides measure in the same pixels and it fills the window exactly
whether your application is DPI-aware or not.

## The protocol

UTF-8, one JSON object per line, both ways. Protocol version: `1` (in `ready`).
What a version has beyond the first one of that protocol is listed in `features`, in
`ready` and the answer to `ping`: `hosting`, `frameless`, `start_hints`,
`save_session`, `saved_sessions`, `rename_session`, `ui`, `min_size`, `menus`,
`waiting_for_user`, `confirm_close_detail`, `closing`, `crash_log`, `focus_keep`,
`release_port`, `toasts`, `devices`, `pages`, `screens`, `busy`, `open_focus`, `open_twin`,
`session_labels`, `adb_pause`, `session_title`, `busy_commands`, `busy_event`, `reconnect`,
`device_commands`.

A request is `{"id": <number>, "cmd": "<command>", "args": {…}}`; `args` may be
left out when there are none. Every request gets exactly one response with the
same id:

```json
{"id": 7, "ok": true, "result": {"session": "s1"}}
{"id": 8, "ok": false, "error": "no open session 's9'", "type": "ProtocolError"}
```

Everything else on stdout is an event: `{"event": "<name>", …}`.

Arguments are checked by type: a flag is JSON `true` / `false` (not `"false"`, not
`0`), and a number is finite and within its range (no `Infinity`, `NaN` or
`1e999`), whole where it must be (a port is `22`, not `22.5`). A number may also
come as a string holding one (`"port": "22"`, `"baudrate": "115200"`, `"timeout":
"30"`), and `null` for an optional argument means its default. Anything else is
refused with a `ProtocolError`. The flags are `focus`, `twin`, `ignore_host_key`,
`legacy_algorithms`, `ask`, `detail`, `keep`, `overwrite`, `persist`, `visible`, `follow` and
the parts of `set_chrome`. `"focus": "true"` (text) is refused with
`focus must be true or false, not 'true'`: a flag given as text would otherwise
read `"false"` as true.

NikShBridge answers every request immediately; what the request does to the window
happens right after the answer has gone. The one exception is a command whose
result only exists later — `run`, `device` and `confirm_close` — which is answered when it
is ready (other requests are answered in the meantime). Opening a session answers
with its id at once; watch the events for how it goes. Because of this you may
wait for an answer on your UI thread. On Windows, wait in a way that still
delivers *sent* window messages, as .NET's `WaitOne` on an STA thread does and as
`nikshbridge.embed_client` does (`MsgWaitForMultipleObjects` / `PeekMessage` with
`PM_QS_SENDMESSAGE` in C/C++): the embedded window shares your input queue, so
focus changes in it can send messages to your thread.

Session ids are strings (`"s1"`, `"s2"` …), also for tabs the user opens
themselves. The id an open request answers with is always the one its
`session_opened` carries, even when several opens are under way at once (one
waiting on a question to the user, say); an id that ends up with no session gets
`session_failed` and `session_closed`.

While the host holds something (`hold_ssh`, `reserve_ports`, `watch_only`), an
open request it refuses is answered at once with `"ok": false`, `"type":
"Refused"` and `"error": "not opened: …"` with the host's reason; no session id
is made for it. `reopen_port` on a reserved port is refused the same way.

Read stdout continuously (a background reader, as in the examples), not only
while you wait for an answer. If you fall far behind, NikShBridge drops `log`
events rather than wait for you; answers and the other events are never dropped.

### Commands

| Command | `args` | Result |
|---|---|---|
| `ping` | — | `{"version", "protocol", "pid", "features"}` |
| `connect_ssh` | `host`, and any of `username`, `password`, `port`, `domain`, `key_file`, `name`, `jump_host`, `jump_username`, `jump_password`, `jump_port`, `jump_domain`, `legacy_algorithms`, `ignore_host_key`, `quick_commands`, `console`, `link`, `project`, `hu`, `focus`, `twin` | `{"session"}` — an SSH tab; nothing is saved. Host keys are checked unless `ignore_host_key` is true |
| `open_serial` | `device`, and any of `baudrate`, `name`, `quick_commands`, `console`, `link`, `project`, `hu`, `focus`, `twin` | `{"session"}` — a serial port on that machine |
| `open_serial_over_ssh` | `device`, `host`, and any of `username`, `password`, `port`, `domain`, `key_file`, `baudrate`, `name`, `ignore_host_key`, `quick_commands`, `console`, `link`, `project`, `hu`, `focus`, `twin` | `{"session"}` |
| `open_saved` | `name`, and any of `focus`, `twin`, `console`, `link`, `project`, `hu` | `{"session"}` — a session saved in NikShBridge, with its stored passwords. With Settings › Defaults › "A saved session that is open" set to go to it, the id of that session when it is open already (it comes to the front; no `session_opened` follows) |
| `open_device` | any of `serial`, `host`, `port`, `server_host`, `server_port`, `first_page` (`"Terminal"` or `"Remote"`), `name`, `quick_commands`, `console`, `link`, `project`, `hu`, `focus`, `twin` | `{"session"}` — a phone or head unit over ADB; with neither `serial` nor `host` the only device there is |
| `open_local_terminal` | any of `focus`, `twin` | `{"session"}` |
| `devices` | optional `follow` (default true) | `[{"serial", "name", "state", "connection", "ready", "hint", "sessions"}, …]`: the phones and head units adb lists as known now. Followed, each change comes as a `devices` event, the first one once adb has answered; adb's server is started where none runs. On by itself from the first device that is opened. `sessions`: the open sessions of that device |
| `open_home` | — | `{}` |
| `new_session_dialog` | — | `{}` — NikShBridge's own dialog |
| `show_settings` | — | `{}` — NikShBridge's own dialog |
| `settings_schema` | — | what there is to set (see [Settings](#settings)) |
| `settings` | — | `{key: value}` for every setting in the schema; the jump password only as `{"set": true\|false}` |
| `apply_settings` | `changes` (`{key: value}`), optional `persist` (default true) | `{"ok", "applied", "errors", "next_start"}`: every change is checked first, then all are applied or none |
| `run_settings_action` | `key` | `{"ok", "message", "values"}`; answered when it ends (a login takes seconds) |
| `sessions` | — | `[{"session", "name", "title", "kind", "state", "address", "busy", …}, …]`: `title` is the tab's own name (`"board (2)"` for a second session of one name, which `name` and `address` cannot tell apart), `address` as the close question says it, `busy` what closing it would end, a line each (see [What still runs](#what-still-runs)); what it connects to, where it has it: `host`, `port`, `user`, `device`, `baud`, `via_ssh`, `server_host` (never a password); the parts of its name a host gave (`console`, `link`, `project`, `hu`); a device's also `serial`, as `devices` has it (`""` while "the only device" has not answered) |
| `current_session` | — | `{"session"}` (or `null`) |
| `saved_session_names` | — | `["…", …]` |
| `saved_sessions` | — | `[{"name", "kind", "host", "device", "username", "port"}, …]`: the saved sessions without their passwords. `kind` is `ssh`, `serial`, `serial_over_ssh`, `adb` or `local`; `null` where a field does not apply |
| `save_session` | `kind`, `name`, the arguments of `connect_ssh`, `open_serial`, `open_serial_over_ssh` or (kind `adb`) `open_device`, optional `overwrite` (default false) | `{"name"}` — saved and in the Sessions panel, not opened. No password is stored (giving one is refused) and the password vault is not changed. A name in use is refused unless `overwrite`; a session with a stored password is not overwritten by one for another machine or user, which that password would then be sent to, and a free name is refused when the vault still has a password under it |
| `rename_session` | `session`, `name` | `{}` — another name on an open tab; `session_renamed` follows. A saved session keeps its name |
| `send` | `session`, and `text` *or* `data_base64` | `{}` — type into the terminal (raw bytes base64-encoded, e.g. `"Aw=="` for Ctrl-C). An SSH / serial session must be connected |
| `send_line` | `session`, `text` | `{}` — type a line and press Enter |
| `screen_text` | `session` | `{"text"}` — what the terminal shows now |
| `run` | `session`, `command`, optional `timeout` (s, default 60, at most 86400; `0` is no limit) | `{"exit_code", "stdout", "stderr", "duration"}` — runs on the session's SSH connection in a channel of its own, or on an ADB session's device as `adb shell <command>`, an adb call of its own (the terminal is not touched either way); answered when it ends. A timeout ends it with an error (`SSHTimeoutError`, `ADBTimeoutError`); a device's `run` also ends when its session closes. On a device with the feature `device_commands` |
| `device` | `session` (a device's), `action`, and that action's arguments (see [A device's commands](#a-devices-commands)) | `{"ok": true, …}` — taps, swipes, keys, text, file copies, an install, a reboot or a screenshot on the session's device; answered when it is done, or with an error (the engine's, with its `type`: `ADBInstallError`, `ADBTransferError` …). In `features` as `device_commands` |
| `activate` | `session` | `{}` — bring the tab forward and give it the keyboard (the Split tab while the page it shows is there; a pinned session: its cell in the Pinned tab) |
| `release_port` | `session`, optional `note` (why; shown in the terminal) | `{}` — close the port of a serial session on this PC for another program (a flash tool, for example); the tab and its text stay. Answered once the port is free; `session_disconnected` comes before |
| `reopen_port` | `session` | `{}` — open a released port again: `session_connected` follows, or `session_failed` while another program has it. Ask again then; NikShBridge asks the user nothing |
| `close_session` | `session` | `{}` |
| `reconnect` | `session` (one) or `hosts` (a list, matched to each session's `host` as `session_opened` tells it), optional `delay` (s before the first try, default 0) and `window` (s it goes on trying, default 90; both at most 3600) | `{"count"}` — after the host powered a target off and on: each of those SSH sessions connects again (an open connection is made anew), and goes on trying for `window` s, longer than a lost connection is tried by itself; one already reconnecting goes on at least that long. Sessions the user closed, and serial and ADB sessions, are left alone; `count` is how many it started or kept going. In `features` as `reconnect` |
| `pages` | `session` | `{"pages": ["Terminal", "Files", …], "page"}` — the pages of a session and the one that shows |
| `show_page` | `session`, `page` (a name from `pages`; a device's log page is "Logcat" since 1.2.0, and "Logs" still finds it) | `{}` — that session in front with that page; `page` follows when another one showed |
| `screen` | `session` (a device's), `action` (`"start"` or `"stop"`), optional `display` | `{}` — its screen on its Remote page, that `display` of it; `screen_started` and `screen_ended` follow. An error while the device has not connected yet |
| `screens` | — | the devices' screens that run now, as in `screen_started` |
| `busy` | — | what would be lost if NikShBridge ended now: `[{"kind", "serial", "since", "detail"}, …]`, `kind` a device's `recording`, `transfer`, `install` or `save` |
| `hold_ssh` | `reason` (text, shown in the terminals; `""` ends it) | `{"held", "sessions"}` — while the host flashes a unit, SSH waits: no input to an SSH session, its Files pages or a serial port over SSH (one line in the terminal says why), a lost connection is not tried again, and a new SSH session is not opened (`Refused`, below). Ended, the sessions that lost their connection meanwhile connect again (for 60 s). `sessions`: the SSH sessions that wait. Serial ports of this PC and local terminals go on; ADB has `pause`. In `features` as `hold_ssh` |
| `reserve_ports` | `ports` (`{"COM12": "why", …}`: the whole set; `{}` none) | `{"reserved", "let_go"}` — the serial ports of this PC the host uses for a while (a flash, a test). A session that has one open lets it go (as `release_port`; `session_disconnected` first) and does not open it again, not on the user's Reconnect and not on `reopen_port` (`Refused`), until the port is no longer reserved; then it opens it again (as `reopen_port`). A new session on one is `Refused`. Answered once the ports let go are free: `reserved` the ports (upper case), `let_go` the sessions. A port over SSH is another PC's and is not affected. In `features` as `reserve_ports` |
| `watch_only` | `reason` (`""` ends it) | `{"watch_only"}` — while a test runs: every terminal shows its output and takes no input (one line says why), Files pages take nothing, the user closes no session (its tab's ×, Ctrl+W, the menus) and no new session opens (`Refused`; the user's New session says why). The host's own `close_session` still closes. In `features` as `watch_only` |
| `asleep` | `hosts` (a list, as `reconnect` takes them; `[]` ends it), optional `reason` (the line shown) | `{"asleep"}` — the host knows these targets are off (power, ignition, sleep): an SSH session to one that loses its connection waits quietly — not tried again, no card in the corner, one line (`reason`) in its terminal; `session_disconnected` still comes. Shift+R (Ctrl+R) in it is one reconnect of its own; `reconnect` brings them back once they are up. In `features` as `asleep_hosts` |
| `pause` | optional `reason` (text, shown in the log), `timeout_s` (default 600: a pause nobody ends ends by itself then) | the ADB part lets go of adb and scrcpy until `resume` - a flash, or an update of their files; SSH and serial sessions go on. Answered once it is so: `{"paused": true, "reason", "timeout_s", "server", "running": [{"pid", "name", "path"}]}`. `server`: `stopped`, `none` (none ran), `shared` (with the network: left alone), `other` (another program's: left alone) or `running` (it did not stop); `running`: what runs of adb and scrcpy from the tools folders all the same. An error says why it could not, and everything goes on as before: `refused: a recording runs on …` while a recording, a file copy, an app install or a save runs on a device. Asked again while paused: the new reason and time count, `running` is read again. Up to about two minutes |
| `resume` | — | `{"paused": false, "server", "error"}`: the adb server starts, the ADB sessions and the device list come back (`server`: whether it answers); fine without a pause |
| `focus` | optional `keep` (default false) | `{}` — give NikShBridge the keyboard: the terminal in front, or with `keep` whatever had it there last |
| `ui` | — | `{"menu_bar", "ribbon", "sidebar", "log_dock", "status_bar", "settings_entry", "toasts"` (shown or not)`, "layout", "theme", "min_width", "min_height", "min_width_px", "min_height_px", "pixel_ratio"}` — the smallest size NikShBridge fits in, in its logical pixels and in device pixels. In less room it is cut off at the right and the bottom |
| `set_geometry` | `x`, `y`, `width`, `height` | `{}` — sit at this rectangle of your window (physical pixels, client coordinates) instead of filling it; with `--frameless`, of the screen. Needs one of the two |
| `fill_parent` | — | `{}` — fill your window again |
| `set_visible` | `visible` | `{}` |
| `window` | — | `{"window", "embedded_in", "hosting", "geometry", "device_pixel_ratio", "follows_parent", "parent_client_size"}` — for chasing a layout problem |
| `current_theme` | — | the theme name, or `"inherit"` |
| `set_theme` | `name` | `{}` |
| `set_chrome` | any of `menu_bar`, `ribbon`, `sidebar`, `log_dock`, `status_bar`, `settings_entry`, `toasts` (true / false; `null` leaves it as it is) | `{}` |
| `cancel_progress` | `progress` | `{}` — cancel the transfer whose `progress` event has that key (`"p13"`), as the Cancel button would; an error when there is none |
| `press_toast` | `toast`, `action` | `{}` — press a button of a message of a device's page: an `id` of its `actions`; an error when it has none of that name |
| `action_names` | — | `["session", "local", …]` (see [Action names](#joining-the-hosts-menus-and-toolbars)) |
| `menus` | — | NikShBridge's menus as they are now, for a host that shows them in its own: `[{"text", "visible", "items"}, …]`, an item an action `{"name", "text", "enabled", "checkable", "checked", "visible", "shortcut", "tip"}`, a menu, or `{"separator": true}`. `actions_changed` says when to ask again |
| `trigger_action` | `name` | `{}` — as if its menu item was chosen. A name from `action_names` or from `menus` (`"menu:Session/Copy"` for an action without a name of its own) |
| `confirm_close` | optional `ask` (default true), `detail` (default false) | `true` when nothing is open (no session, no remote-file editor with unsaved changes) or the user agreed to close; answered when they have. `ask` false: the user is not asked, and `true` only when nothing is open. With `detail`: `{"ok", "asked", "sessions"` (as `sessions`)`, "unsaved_editors"` (how many)`}`. To close whatever is open, send `shutdown` |
| `shutdown` | optional `wait` (s, default 6, 0 to 60: more counts as 60) | `{}` — closes every session (waiting up to `wait` for remote ports to be released, and no longer) and ends the process |

Every open request (`connect_ssh`, `open_serial`, `open_serial_over_ssh`, `open_saved`,
`open_local_terminal`) gives the new session the keyboard, as `activate` does, while
your window (or NikShBridge's) is the one in front and NikShBridge's is shown and
not minimized: a button of yours that kept the keyboard would otherwise be pressed
again by the user's Enter. `"focus": false` leaves the keyboard where it is (a
session you open in the background). The same request again (the same command and
arguments, the same password) while the first one's session still connects, and
less than two seconds after the last of them, is answered with that session's id:
one session, however often a key is pressed. `"twin": true` opens a second one all
the same. Both are in `features` as `open_focus` and `open_twin`.

`console`, `link`, `project` and `hu` are the parts of a session's name as you see
it (the console, how it is reached, the project, the unit; text, all optional):
the tab's hover shows the unit, where the session goes and when it opened, a saved
log is offered as `project_console_link_YYYY-MM-DD_HHMM` (the time of saving), and
`sessions` gives them back with each session. In `features` as `session_labels`.

#### A device's commands

`device` works the device of an ADB session, as ADB Central's host API did: each one is an adb call of its own on that device
(never typed into its terminal), checked before anything is done, and answered when it has ended. An argument it does not take,
one it needs that is missing, or a wrong value is refused with a `ProtocolError`; so is a session whose device has not connected
yet. Places on this PC are full paths.

| `action` | Arguments | Result |
|---|---|---|
| `tap` | `x`, `y`, optional `display` | `{"ok": true}` |
| `swipe` | `x1`, `y1`, `x2`, `y2`, optional `ms` (how long, default 200; a long one on one spot is a long press), `display` | `{"ok": true}` |
| `key` | `code`: a key code (`66`), a name (`home`, `back`, `enter`, `vol_up` …) or Android's own (`KEYCODE_ENTER`); optional `long` (a long press), `display` | `{"ok": true}` |
| `text` | `text` (typed into the field that has the focus), optional `display` | `{"ok": true}` |
| `push` | `local` (a file or folder on this PC), `remote` | `{"ok": true, "source", "dest", "size_bytes", "files", "duration"}` |
| `pull` | `remote`, `local` (a file, or a folder that is there) | as `push` |
| `install` | `apk`, optional `replace` (default true), `downgrade`, `grant` (all its permissions) | `{"ok": true, "output"}` — an error unless the package manager said Success |
| `reboot` | optional `mode`: `recovery`, `bootloader`, `fastboot` or `sideload` (null: the system) | `{"ok": true}` once adb has sent it. The session waits and comes back after a normal reboot (`session_disconnected`, then `session_connected`), as after its own Reboot; the user is not asked |
| `screenshot` | `path` (the PNG to write; its folder is made), optional `display` | `{"ok": true, "path"}` |

A copy and an install count as work that runs while they do (`busy`; a `pause` is refused meanwhile). Nothing reboots or installs
unless you ask for it by name.

#### What still runs

`busy` (in `sessions`, `session_opened` and `confirm_close`'s detail) lists what
closing a session would end, a line each, starting with its tab's `title`:

* a copy in its Files page: `"board, Files: ota.tar to /mnt/data (42 %)"`;
* an ADB device's work: a recording, a file copy, an app install (`"Phone, a recording runs"`);
* a program its local terminal's shell started that still runs (Windows and
  Linux; looked up when asked, at most every 2 s): `"PowerShell, ping.exe"`;
* a `run` of yours on it that has not ended: `"board, run: ./flash.sh"` (the
  command's first line, at most 60 characters).

A command typed into an SSH, serial or ADB terminal is not named: NikShBridge
cannot know whether one still runs there. NikShBridge's own close question names
the same copies and commands. `session_busy` tells you when this changes (a copy
or a command starts or ends; a copy's progress alone sends none), so you need not
ask. In `features` as `session_title`, `busy_commands` and `busy_event`.

Once NikShBridge has shut down (by `shutdown`, or any of the ways under
[Ending it](#ending-it)), it answers only `ping`, `shutdown` and the queries
(`sessions`, `current_session`, `saved_session_names`, `saved_sessions`, `current_theme`,
`action_names`, `window`); every other request gets a
`ProtocolError` until the process has ended. What was asked before still gets its
due as it ends: an open whose session had not opened yet gets `session_failed`
and `session_closed` for its id, and a `confirm_close`, `run` or `device` still waiting is
answered with a `ProtocolError`.

### Events

| Event | Fields | When |
|---|---|---|
| `ready` | `protocol`, `version`, `pid`, `window` (NikShBridge's own handle), `embedded_in`, `hosting` (`child`, `owned`, `frameless` or `null`), `features`, `crash_log` (the file a native crash is recorded in, or `null`) | it is up and listening |
| `session_opened` | `session`, `name`, `title`, `kind` (`ssh`, `serial`, `local`, `adb`), `state`, `address`, `busy`, and the parts of its name | a tab opened, from a request or by the user |
| `session_busy` | `session`, `busy` | what still runs in it changed: a copy or a command started or ended (see [What still runs](#what-still-runs)); checked twice a second |
| `session_connected` | `session` | the link is up (again after an automatic reconnect) |
| `session_disconnected` | `session`, `message` | the link dropped; an SSH tab retries by itself for 30 s |
| `session_failed` | `session`, `message` | it could not connect, or could not be opened at all |
| `session_closed` | `session` | the tab is gone, by any route |
| `session_renamed` | `session`, `name` | after `rename_session` |
| `current_session_changed` | `session` (or `null`) | another tab came to the front: the user switched tabs (to the Split or the Pinned tab: the session working there) or went to another session in one of those, or a new one opened (then right after its `session_opened`). Pinned sessions moving between the grid and tabs send none: the same session stays in front |
| `log` | `text` | every line of NikShBridge's log |
| `sidebar` | `shown` | the Sessions panel beside the page was opened or closed |
| `toast` | `toast`, `kind`, `text`, `detail`, `path` | a message for the user (see [Toasts](#toasts)) |
| `recording_started`, `recording_stopped` | `serial`, `display`, `file`; at the end also `files`, `saved`, `reason`, `error` | a device's screen is being recorded, and its end: one for every start |
| `devices` | `devices` (as the command answers) | a device came, went or changed its state, once they are followed |
| `page` | `session`, `page` | another page of a session shows |
| `screen_started`, `screen_ended` | `session` (`null` in the Screens tab), `serial`, `display`, `pid`, `window`, `embedded`, `page`; at the end also `exit_code`, `reason` (`stopped`, `closed` or what scrcpy said) | a device's screen runs, and its end: one for every start |
| `busy` | `busy` (as the command answers) | what would be lost changed; empty: nothing any more |
| `paused` | as `pause` answers | the ADB part let go of adb and scrcpy |
| `resumed` | as `resume` answers | the ADB part goes on (also when a pause ended by itself) |
| `progress` | `progress`, `text`, `detail`, `percent`, `state`, `can_cancel` | a transfer under way, and its end (see [Toasts](#toasts)) |
| `theme_changed` | `theme` | |
| `min_size` | `min_width`, `min_height`, `min_width_px`, `min_height_px`, `pixel_ratio` | the smallest size NikShBridge fits in changed (`ui` tells the one before the first event). It jumps while NikShBridge starts: let it rest for 300 ms before you follow it |
| `actions_changed` | — | an action in the menus changed (enabled, checked, text …) since you last asked with `menus`; not sent before you did |
| `waiting_for_user` | `waiting`; when true also `title`, `text` | a dialog that blocks NikShBridge opened (a question, a file dialog, Settings), and, with `waiting` false, the last one closed |
| `settings_changed` | `keys` | settings changed: in NikShBridge's own Settings dialog or menus, through `apply_settings`, or saved by another NikShBridge process (read when NikShBridge next reads the file) |
| `error` | `text` | an unexpected error inside NikShBridge (it keeps running) |
| `parent_closed` | — | your window went away; NikShBridge is closing |
| `closing` | — | NikShBridge starts to shut down, whoever asked for it; the sessions close after this |
| `exited` | — | the last line before the process ends. `nikshbridge.embed_client` tells it once the process has ended, however it ended, with `exit_code` and `asked` (whether your side asked for the end) |

### Ending it

Any of these closes every session cleanly (remote COM ports are released) and ends the process with exit code 0, sending `exited` last:

- the `shutdown` request (wait for the process to exit afterwards);
- closing NikShBridge's stdin, or your process ending;
- destroying the window NikShBridge lives in;
- closing NikShBridge's own window: a `WM_CLOSE` sent to it, or, without `--embed`,
  the user closing it (who is asked first when sessions are open; with `--frameless`
  nobody is asked).

With `--hosting owned`, Alt+F4 in NikShBridge goes to your window, as it does anywhere
else in it: closing is up to your program.

Should anything get stuck on the way out, the process ends by itself 15 s after the
time its sessions had (6 s, or the `wait` of `shutdown`), with exit code 70: a host
that has gone never leaves a NikShBridge behind.

Nothing else ends it. In particular, without `--embed`, closing one of
NikShBridge's dialogs while its window is hidden (`set_visible`) does not.

A crash in native code ends the process without any of this. Its exit code is
Windows' own (`0xC0000005` is an access violation), and Python's fault handler writes
where every thread was to `crash.log` in NikShBridge's folder (`~/.nikshbridge`). That
file also gets errors NikShBridge survived.

## From Python: `nikshbridge.embed_client`

A ready-made client for any Python program; it needs no Qt (NikShBridge runs as
`python -m nikshbridge` when this Python has PySide6, otherwise
pass the path of `NikShBridge.exe` as `command`). [`examples/embed_host_tk.py`](../examples/embed_host_tk.py) is a complete Tk
application.

```python
from nikshbridge.embed_client import NikShBridgeProcess

gui = NikShBridgeProcess.launch(parent=frame.winfo_id(), hide=["log_dock"])
session = gui.connect_ssh("10.0.0.5", username="root", password="…")
gui.wait_for("session_connected", session)
gui.send_line(session, "uname -a")
print(gui.run(session, "uptime")["stdout"])
gui.close()
```

| | |
|---|---|
| `launch(parent=None, *, hide=(), theme=None, command=None, env=None, cwd=None, timeout=60, hosting=None, layout=None, font_family=None, font_size=None, on_event=None, frameless=False)` | Class method, `NikShBridgeProcess.launch(…)`: start NikShBridge (in `parent`, or as its own window; `frameless`: one you place and show) and wait for `ready`. `on_event` is an `on_event` callback that misses nothing, `ready` included. `command` overrides how it is started, e.g. `["C:/tools/NikShBridge.exe"]`. It waits until NikShBridge is ready (seconds, up to `timeout`): call it from a worker thread. `NikShBridgeHost` does that for you. |
| `call(cmd, *, timeout=30, **args)` | Any command of the table above; returns its result or raises `NikShBridgeError` (with `.type`). |
| `call_async(cmd, callback=None, **args)` | The same without waiting; `callback(result_or_error)` runs on the callback thread (also, with an error, if NikShBridge exits first). |
| `connect_ssh`, `open_serial`, `open_serial_over_ssh`, `open_device`, `open_saved`, `open_local_terminal` | Return the new session's id. |
| `sessions`, `current_session`, `saved_session_names`, `saved_sessions`, `save_session(kind, name, *, overwrite=False, …)`, `rename_session`, `send`, `send_line`, `screen_text`, `run`, `activate`, `close_session` | As the commands (`send` takes `str` or `bytes`; `run(session, command, timeout=60)`, on an SSH session or a device's, waits for the answer up to `timeout` + 15 s, or as long as it takes with `timeout=0`). |
| `device(session, action, *, timeout=None, **args)` | As the command: `gui.device(s, "tap", x=540, y=1200)`, `gui.device(s, "push", local="C:/build/app.cfg", remote="/sdcard/app.cfg")`. Returns `{"ok": True, …}` or raises `NikShBridgeError`; waits up to `timeout` s for the answer, or as long as it takes (a big copy, an install). |
| `focus`, `ui`, `set_geometry`, `fill_parent`, `set_visible`, `set_theme`, `set_chrome`, `menus`, `trigger_action`, `show_settings`, `new_session_dialog` | As the commands. |
| `devices(follow=True)`, `pages(session)`, `show_page(session, page)`, `screen(session, action, display=None)`, `screens()`, `busy()` | As the commands. |
| `confirm_close(ask=True, timeout=None)` | As the command, always with its detail. It waits for the user: on a UI thread use `call_async("confirm_close", callback, detail=True)`. A NikShBridge without the feature `confirm_close_detail` always asks (`ask=False` raises) and gives `None` for `unsaved_editors`. |
| `allow_foreground()` | Windows: let NikShBridge bring its window to the front (`focus` and `activate` do it themselves). |
| `settings_schema()`, `settings()`, `apply_settings(changes, persist=True)`, `run_settings_action(key, timeout=60)` | As the commands ([Settings](#settings)). |
| `on_event(callback)` | `callback(event)` for every event, on the callback thread. |
| `poll_events()` | The events since the last poll (the latest 50 000) — call it from a UI timer (Tk `after`, a `QTimer` …). |
| `wait_for(event, session=None, *, timeout=30)` | The first such event, including one that already arrived. |
| `window`, `version`, `features`, `ready`, `is_running`, `stderr_tail()` | NikShBridge's own handle, version, features, `ready` event, whether it runs, its last stderr lines. |
| `exit_code`, `asked_to_end`, `crash_record()` | The exit code once it has ended; whether this side ended it or asked it to; what was written to its `crash.log` since it started. |
| `close(wait=6, timeout=20)` | `shutdown` (`wait` 0 to 60 s, more counts as 60), wait for the process, return its exit code. The process gets `timeout` s to end, and at least `wait` + 5; if `shutdown` is refused, closing its stdin ends it as cleanly. Also a context manager. It waits that long: from a worker thread too, or use `call_async("shutdown")` and the `exited` event. |
| `kill()` | End it at once (sessions are not released). |

Waiting calls keep delivering the window messages the embedded window sends to
your thread, so they are safe on your UI thread.

**The callback thread.** One background thread only reads NikShBridge's output and
hands each answer to the call waiting for it; another runs your `on_event` and
`call_async` callbacks, one at a time and in the order they arrived. So a
callback may call NikShBridge itself (`call`, `send_line`, `wait_for` …): the answer
is read meanwhile. A slow callback holds up the callbacks after it, never the
answers. Marshal to your UI thread from a callback as usual (Tk `after`,
`QMetaObject.invokeMethod` …), or use `poll_events()` instead.

## From C# (.NET)

[`examples/embed_host_winforms.cs`](../examples/embed_host_winforms.cs) is a
complete WinForms application; its `NikShBridge` class (about 100 lines, no NuGet
packages) is all a .NET host needs. It builds with the C# compiler in every
Windows install:

```text
%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /target:winexe
    /r:System.Web.Extensions.dll embed_host_winforms.cs
```

```csharp
var central = new NikShBridge(@"C:\tools\NikShBridge.exe", "", panel.Handle);
central.Ready.WaitOne();
central.EventReceived += e => BeginInvoke((MethodInvoker)(() => status.Text = (string)e["event"]));
var s = (Dictionary<string, object>)central.Call("connect_ssh",
    NikShBridge.Args("host", "10.0.0.5", "username", "root", "password", password));
```

For WPF, create a child window in an `HwndHost` and pass its handle.

## From Electron / Node.js

```js
const { spawn } = require("child_process");
const readline = require("readline");

const handle = win.getNativeWindowHandle();          // a Buffer holding the HWND
const hwnd = handle.length === 8 ? handle.readBigUInt64LE() : handle.readUInt32LE();
const central = spawn("C:/tools/NikShBridge.exe",
                    ["--embed", hwnd.toString(), "--control", "stdio"]);
let nextId = 0;
const waiting = new Map();
readline.createInterface({ input: central.stdout }).on("line", (line) => {
  const msg = JSON.parse(line);
  if (msg.event) return onEvent(msg);                // ready, session_connected, …
  waiting.get(msg.id)?.(msg);
  waiting.delete(msg.id);
});
function call(cmd, args = {}) {
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    waiting.set(id, (m) => (m.ok ? resolve(m.result) : reject(new Error(m.error))));
    central.stdin.write(JSON.stringify({ id, cmd, args }) + "\n");
  });
}
// Electron draws its page in the same window: put NikShBridge over a placeholder
// element and keep it there (physical pixels).
function place(rect) {
  const k = screen.getPrimaryDisplay().scaleFactor;
  return call("set_geometry", { x: Math.round(rect.x * k), y: Math.round(rect.y * k),
                                width: Math.round(rect.width * k),
                                height: Math.round(rect.height * k) });
}
```

# Part 2 — PySide6 applications: `NikShBridgeWidget`

The whole GUI is also a normal `QWidget` that a PySide6 application can put on a
tab, in a splitter or in a dock, in its own process.

Prefer [`NikShBridgeHost`](#a-qt-application-in-python-nikshbridgehost) where you can:
there NikShBridge is a process of its own. `NikShBridgeWidget` runs inside yours, so
a native crash in it (in Qt, or a library it uses) ends your program, and a hang in
either stops both. What it has over the process is direct access: `QAction`s and
menus for your own window, `EmbeddedSession.handler`, the widgets themselves.

```python
from nikshbridge.gui import NikShBridgeWidget

central = NikShBridgeWidget(parent=self, log_dock=False)
tabs.addTab(central, "SSH")

session = central.connect_ssh("10.0.0.5", username="root", password="…")
session.connected.connect(lambda: session.send_line("uname -a"))
```

[`examples/embed_demo.py`](../examples/embed_demo.py) is a complete host
application: NikShBridge on a tab, its commands on the host's toolbar, its menus in
the host's menu bar, a connection started from a host form, and a clean exit.

Requirements: PySide6: `pip install nikshbridge` brings it (PySide6 6.5 or later: its Essentials
wheel, `PySide6-Essentials`, is enough; the full `PySide6` works too). The host must be
a PySide6 application, since the widget runs in the host's own process and event
loop. A PyQt5 or PyQt6 application cannot load it (two Qt bindings cannot share one
process): it uses `NikShBridgeHost` (Part 1).

## What embedding changes

It is the same window as the desktop app, running as a child widget. Everything
that belongs to the application stays with the host:

| | Desktop app | Embedded |
|---|---|---|
| Stylesheet | applied to the whole application | applied to the NikShBridge widget only, or not at all (`theme="inherit"`) |
| Window title, window / taskbar icon | set | untouched |
| Keyboard shortcuts | work anywhere in the window | work only while the focus is inside NikShBridge, so the host's own Ctrl+N, Ctrl+S, F1 … keep working |
| Exit, Check for updates | offered | not offered: quitting and updating are the host's business |
| Closing | asks, then quits the application | never quits; see [Lifetime](#lifetime) |
| Uncaught errors in NikShBridge | popup + log | log, and the host's `sys.excepthook` if it has one |
| Docks | can float | stay inside the widget |
| First-run tasks (desktop shortcut, docs page) | run once | never run |

The terminals still claim the keys a shell needs (Ctrl+C, Ctrl+W, arrows …) while
they have the focus; everything with Ctrl+Shift goes to the application, as in
the desktop app.

## Creating the widget

```python
NikShBridgeWidget(parent=None, *, menu_bar=True, ribbon=True, sidebar=True,
               log_dock=True, status_bar=True, home=True, settings_entry=True, toasts=True,
               theme=None, layout=None)
```

| Option | Meaning |
|---|---|
| `settings_entry` | Show File › Settings…. `False` for a host that shows NikShBridge's settings on a page of its own ([Settings](#settings)); `show_settings()` still opens the dialog. Change later with `set_chrome()`. |
| `menu_bar`, `ribbon`, `sidebar`, `log_dock`, `status_bar` | Show that part around the tabs. Change later with `set_chrome()`. `ribbon` is the tab row's tools (New, Quick connect, the work area button); `sidebar` the Sessions panel and the handle that hides and shows it; `log_dock` the log and its chip in the status bar (the log itself starts hidden; `set_chrome(log_dock=True)` shows it). |
| `home` | Show the start page while no session is open. It fits the space it is given, without a scroll bar while it can shrink: four tiles and the shortcuts as keys where there is room; in less the shortcuts go first, then the tiles' lines of text, then the name. With `sidebar=False` it lists no sessions. It shows the keys that work inside your window (`Ctrl+Shift+B` for Sessions). It adapts on every resize; there is nothing to call. |
| `theme` | `None`: the user's saved NikShBridge theme. A name from `nikshbridge.gui.theme.THEME_NAMES`: `dark` (Black) or `light` (White); the themes of 1.1 (`midnight`, `paper`, `nord`, `nord-light`, `solarized-dark`, `solarized-light`, `dracula`) and the labels `Black` / `White` are still taken and open as the one of their kind (`current_theme()` then says `dark` or `light`): that theme, for this run only, and the theme switches are hidden. With an NikShBridge theme (saved or named), NikShBridge's own window uses Segoe UI 10.5 pt on Windows (the one look with ADB Central) (Qt's default there is drawn as Tahoma); the host's own font is left alone. `"inherit"`: no NikShBridge stylesheet at all, so it takes the host's look (its palette and font too); icon and log colours follow the host's palette. Its text is then as clear as the host's palette makes it: for NikShBridge's own Black or White look inside a host, pass the theme that matches the host's mode (`dark` or `light`, and `set_theme()` when the host switches). The Files tab's buttons and folder links are flat buttons, so they show no box in the host's style either. Only the boxes of NikShBridge's check boxes and the rings of its radio buttons are drawn by NikShBridge (a proxy style on those widgets) where the host's style is Fusion or Windows, or hidden behind an application stylesheet, from the palette as it is when painted: some styles, Fusion among them, draw a radio button's ring from a dark palette in a colour that does not show. A host stylesheet rule for `::indicator` still wins. |

| `layout` | `None`: the saved View › Layout. `"standard"` or `"compact"`: that one for this run only; what the user or `apply_settings()` then changes is not saved either. |

An unknown theme or layout raises `ValueError` straight away.

## `NikShBridgeWidget`

### Signals

| Signal | Arguments | When |
|---|---|---|
| `session_opened` | `EmbeddedSession` | a tab was opened, from code or by the user |
| `session_closed` | `EmbeddedSession` | a tab went away, by any route |
| `current_session_changed` | `EmbeddedSession` or `None` | another tab came to the front: the user switched tabs (`None`: no session tab, e.g. the start page; the Split or the Pinned tab: the session working there), or a new one opened (then right after its `session_opened`) |
| `log_message` | `str` | every line written to NikShBridge's log, also with the log dock hidden |
| `sessions_panel_shown` | `bool` | the Sessions panel beside the page was opened or closed |
| `told` | `str, dict` | an event and its facts: `devices`, `page`, `screen_started`, `screen_ended`, `busy`, `recording_started`, `recording_stopped` (see [Events](#events); `session` is the `EmbeddedSession`) |
| `toast`, `progress` | `dict` | a message for the user; a transfer under way and its end (see [Toasts](#toasts)) |
| `theme_changed` | `str` | the theme changed |
| `settings_changed` | `list` of keys | settings in the schema changed (see [Settings](#settings)) |

### Opening things

Each returns an [`EmbeddedSession`](#embeddedsession) and shows the new tab.

| Method | |
|---|---|
| `connect_ssh(host, *, username=None, password=None, port=22, domain=None, key_file=None, name=None, jump_host=None, jump_username=None, jump_password=None, jump_port=22, jump_domain=None, legacy_algorithms=False, ignore_host_key=False, quick_commands=())` | An SSH tab (Terminal, Files and Logs). Nothing is saved: not the session, not the password. With no password it logs in with `key_file`, the SSH agent or the default keys. The host key is checked as the library does: known hosts are verified and a changed key is refused; `ignore_host_key=True` accepts any key, for lab devices that are reimaged and get a new one. `quick_commands` become the one-click buttons above the terminal. |
| `open_serial(device, *, baudrate=115200, name=None, quick_commands=())` | A serial port on this machine (`"COM5"`, `"/dev/ttyUSB0"`). Returns `None` when that port is already open in another tab and the user chose to leave it there. |
| `open_serial_over_ssh(device, host, *, username=None, password=None, port=22, domain=None, key_file=None, baudrate=115200, name=None, ignore_host_key=False, quick_commands=())` | A serial port on another machine, over SSH (see "Serial over RDP" in the README). |
| `open_saved(name)` | A session the user saved in NikShBridge, with its stored passwords. `KeyError` if there is none by that name. With Settings › Defaults › "A saved session that is open" set to go to it, the session of that name that is open already (it comes to the front). |
| `open_device(serial="", *, host=None, port=5555, server_host=None, server_port=5037, first_page="Terminal", name=None, quick_commands=())` | A phone or head unit over ADB: by its serial, or by host and port over the network; `first_page="Remote"` opens its screen. |
| `open_local_terminal()` | A shell on this machine. |
| `open_home()` | Shows the start page: with sessions open, as a Start tab of its own (focused if it is open already). Returns nothing. |
| `new_session_dialog()` | NikShBridge's own New session dialog. |
| `show_settings()` | NikShBridge's own Settings dialog. An option the host decided (`theme=`) is read-only there. |
| `follow_devices(on=True)` | Follow the phones and head units adb lists: `told("devices", …)` says each change. On by itself from the first device that is opened. `RuntimeError` while the ADB part is off. |

### What is open

| | |
|---|---|
| `sessions()` | Every open tab, in the order they were opened. A session whose pages are in the Split tab is still that session: it keeps its own tab and stays here, and closing it closes its panes. So is a pinned one, side by side with others or not. |
| `current_session()` | The tab the user is working in, or `None`. On the Split tab, the session whose pane has the keyboard focus (else its first pane's); on the Pinned tab, the one whose cell is in use. |
| `saved_session_names()` | Names of the sessions saved in NikShBridge, re-read from disk when the file has changed (so sessions saved meanwhile in the desktop app count too; `open_saved` does the same). Cheap to poll: the Sessions list is rebuilt only on a change, and keeps the user's selection. |

| `saved_sessions()` | Those sessions as `{"name", "kind", "host", "device", "username", "port"}`, without their passwords. |
| `save_session(kind, name, *, overwrite=False, **options)` | Save a session without opening it; returns its name. `kind`: `"ssh"`, `"serial"` or `"serial_over_ssh"`, with the options of the method that opens one, except the passwords: none is stored and the password vault is not changed. `ValueError` for a password, a name in use (without `overwrite`), or overwriting a session that has a stored password with one for another machine or user. |
| `devices()` | What adb lists now, `[{"serial", "name", "state", "connection", "ready", "hint", "sessions"}]`; empty until it is followed. |
| `screens()` | The devices' screens that run now, each with `"session"`. |
| `busy()` | What would be lost if NikShBridge ended now: recordings, copies, installs and saves of a device. |

### Look

| | |
|---|---|
| `ui()` | The parts shown, `layout`, `theme`, and the smallest size it fits in (as the `ui` command of Part 1). |
| `current_theme()` | The theme in force, or `"inherit"`. |
| `set_theme(name)` | Switch theme at once (a theme name, or `"inherit"`). Saved as the user's choice unless the host passed `theme=`, in which case it lasts for this run. |
| `set_chrome(*, menu_bar=None, ribbon=None, sidebar=None, log_dock=None, status_bar=None, settings_entry=None, toasts=None)` | Show or hide the parts around the tabs; `None` leaves one as it is. |

### Joining the host's menus and toolbars

| | |
|---|---|
| `action_names()` | The names `action()` accepts. |
| `action(name)` | An NikShBridge command as a `QAction`, to put on the host's own toolbar or menu. It is the window's own action (the one in its menus), so it follows NikShBridge's state. `KeyError` for an unknown name. |
| `menus()` | NikShBridge's menus (File, View, Device, Session, Tools, Help) as `QMenu`s (Device is hidden while the ADB part is off, the themes in View while the host decides the theme): `host.menuBar().addMenu(menu)`. Pair it with `menu_bar=False`. Their shortcuts still only work while the focus is inside NikShBridge. |
| `main_window` | The `MainWindow` inside, for anything this API does not cover. Its methods are internal and can change in any release. |

Action names:

| Name | Command |
|---|---|
| `session` | New session dialog (SSH picked) |
| `local`, `local_cmd` | PowerShell, Command Prompt in a tab (`local` alone, your shell, elsewhere than on Windows) |
| `local_admin`, `local_cmd_admin` | The same as administrator, in a window of their own; Windows asks first. Not there when the program has those rights already |
| `sftp` | Switch the current session to its Files page (**Files** in the tab's strip; called SFTP before 1.1.0: page names given as "SFTP" or "SFTP 2" still find it) |
| `logs` | Switch the current session to its Logs page |
| `split` | Split view: a Split tab with every open session's terminal side by side; with one open, it closes and its pages go back to their tabs |
| `log_dock` | Show / hide the log |
| `ssh_server` | Set up an OpenSSH server (this PC or a remote one) |
| `settings` | Settings dialog |
| `help` | Documentation |
| `about` | About NikShBridge: the version, who made it, the licence |

```python
toolbar = self.addToolBar("Bench")
for name in ("session", "local", "split"):
    toolbar.addAction(central.action(name))

central = NikShBridgeWidget(self, menu_bar=False)
for menu in central.menus():
    self.menuBar().addMenu(menu)
```

### Settings

A host with one Settings page of its own can show NikShBridge's settings there,
drawn from NikShBridge's own description of them, and leave NikShBridge's dialog out
(`settings_entry=False`). NikShBridge stays their owner: the values are kept where it
keeps them (`settings.json`, the jump password in the system's password vault), and
are only read, checked and written through it. A setting a later version adds is in
the description with it, so a page drawn from it shows that setting without a change
of the host's own.

| | |
|---|---|
| `settings_schema()` | `{"schema_version": 1, "tool_version", "sections", "actions"}`. A section is `{"key", "title", "help", "fields"}`. A field is `{"key", "label", "help", "type", "choices", "min", "max", "step", "unit", "default", "applies", "scope", "list_fields"}`, `null` where one does not apply. `type`: `bool`, `int`, `float`, `text`, `choice` (`choices`: `[{"value", "label"}]`), `file`, `folder`, `font`, `secret` (a password: written, never read back) or `list` (of objects with the `list_fields`). `applies`: `now`, or `next_start` (when the desktop app next starts). `scope`: `user`, or `host`: a setting the host decides for its users (the theme, the layout, what the desktop app does on its first run), which a host's page does not show. An action is `{"key", "label", "help", "section"}`. |
| `settings()` | `{key: value}` for every field, as saved now (also what another NikShBridge process saved). A `secret` as `{"set": true\|false}`. |
| `apply_settings(changes, persist=True)` | Change settings: `{key: value}`, any number. Every change is checked first (a known key, its type, `min` / `max`, a `choice`'s values, a `list`'s fields); with one wrong, none is applied. Then all are, and saved where NikShBridge keeps them; `persist=False` applies them for this run only. The jump host, user, domain and password are kept together: one changed keeps the others as saved. Returns `{"ok", "applied": [keys], "errors": {key: "the reason"}, "next_start": [keys]}`. An empty `secret` removes the password. |
| `run_settings_action(key)` | Run one of the schema's actions: `detect_adb` and `detect_scrcpy` say which copy runs while its path is empty; `test_jump_host` logs in to the jump host with the saved host, user and password, and logs out. Returns `{"ok", "message", "values"}` (`values`: settings it changed). It blocks until done (up to about 15 s) and touches no widget: run it on a worker thread to keep the window responsive. |
| `settings_changed` | The signal: the keys of the schema that changed, in NikShBridge's own dialog or menus, through `apply_settings`, or saved by another NikShBridge process (taken in when NikShBridge next reads the file, e.g. when `settings()` is called). Refresh the page from `settings()`. |

The settings, by section: **Appearance** `theme` (host), `compact_ribbon`
(host), `sessions_layout`, `sessions_shown` (the Sessions panel beside the page), `term_font`, `term_font_size`, `term_scrollback`, `highlight_keywords`;
**Defaults** `default_baud`, `confirm_multiline_paste`, `save_format`,
`duplicate_session_action`, `ls_colors`, `tab_completion`; **Jump host** `jump_host`,
`jump_user`, `jump_domain`, `jump_password` (secret); **Saved machines** `machines`
(name, host, user, domain); **Startup** `open_docs_first_run`,
`make_shortcut_first_run` (both host, next start). What the window remembers by
itself (the Files tab's local folder) is not a setting.

`sessions_layout` is how the sessions the user pinned (up to four) show: `auto`,
`compact` (always tabs) or `pinned` (always side by side). Inside a host program
`auto` goes by the area the host gives NikShBridge, not by the screen: side by
side from 1600 × 900 logical pixels up, tabs below. It follows a resize once the
size has rested for about 0.3 s, and once side by side stays so until the area is
48 pixels under the limit, so a splitter dragged around it does not make it flip.
Session ids, `sessions()` and the connections stay the same throughout.

The same calls are commands of the protocol, with the `settings_changed` event (Part 1).

### Lifetime

| | |
|---|---|
| `shutdown(wait=0.0)` | Close every tab and connection and stop all background work. The application keeps running. Safe to call twice; afterwards every `open_*` method raises `RuntimeError`. `wait` is how many seconds to block while remote COM ports are released: pass some when the process is about to end. |
| `confirm_close()` | Ask the user, as the desktop app does: "N open sessions will be disconnected", and about remote-file editors with unsaved changes. `True` when nothing is open or they agreed. |
| `is_shut_down` | `True` after `shutdown()`. |

You do not have to call `shutdown()`. It happens by itself when:

- the application quits (`QApplication.aboutToQuit`; it then waits up to 6 s for
  remote ports to be released, unless your last `shutdown(wait=…)`
  already waited, and up to 3 s more for its worker threads to end: a
  connect still trying is stopped, and a thread still running when Python
  ends makes Qt abort the process),
- the widget is deleted: `deleteLater()`, a deleted parent, or the last Python
  reference to its parent dropped,
- the widget is shown as a window of its own and the user closes it.

A widget without a parent stays alive until one of those happens, even if your
code drops every reference to it: its sessions run threads, and Qt aborts the
process if a running thread is destroyed.

A typical host window:

```python
def closeEvent(self, event):
    if not self.central.confirm_close():
        event.ignore()
        return
    self.central.shutdown(wait=6.0)
    event.accept()
```

## `EmbeddedSession`

One open tab. It stays valid after the tab closes (its `state` is then
`"closed"`), so you can keep it around.

### Attributes

| | |
|---|---|
| `name` | The tab's name. |
| `kind` | `"ssh"`, `"serial"`, `"adb"` or `"local"`. |
| `state` | `"connecting"`, `"connected"`, `"disconnected"`, `"failed"` or `"closed"` for SSH, serial and ADB; `"open"` or `"closed"` for a local terminal. |
| `widget` | The tab's page (a `QWidget`). |
| `terminal` | The terminal widget, or `None` for a tab without one. |
| `handler` | The live connection: an `SSHHandler` (SSH, serial over SSH) or a `SerialHandler` (local serial), or `None` until it has connected. Use it to run commands or move files over the same connection: `session.handler.run("uptime")`. It is in safe mode (calls return an `OperationResult` instead of raising) and its calls block, so make them from a worker thread. |

### Signals

| Signal | Arguments | When |
|---|---|---|
| `connected` | | The link is up. Again after an automatic reconnect. |
| `disconnected` | `str` | The link dropped. An SSH tab then retries for 30 s by itself. |
| `failed` | `str` | It could not connect (wrong password, host unreachable, port busy …). |
| `closed` | | The tab is gone, by any route. |

### Methods

| | |
|---|---|
| `send(data)` | Type into the terminal: a `str`, or `bytes` such as `b"\x03"` (Ctrl-C). An SSH or serial session only takes input while `state` is `"connected"`, so send from its `connected` signal; before that, while it reconnects, and once closed this raises `RuntimeError` instead of losing the input. `TypeError` for a tab without a terminal. |
| `send_line(text)` | Type a line and press Enter. |
| `screen_text()` | What the terminal shows right now, as plain text (no scrollback). |
| `serial` | A device's serial number or address, as `devices()` has it; `None` for another kind. |
| `pages()`, `current_page()`, `show_page(name)` | The names of its pages ("Terminal", "Files", …), the one that shows, and that session in front with another one. |
| `start_screen(display=None)`, `stop_screen()` | A device's screen on its Remote page; `TypeError` for any other session. |
| `rename(name)` | Another name on the tab. A saved session keeps the one it is saved under. |
| `activate()` | Bring the tab to the front and give it the keyboard (the Split tab, while the page the session shows is in a pane there; a pinned session's cell in the Pinned tab). |
| `release_port(note="", done=None)` | A serial session of this PC: close its port for another program and keep the tab with its text. `done()` is called once the port is free; `note` (why) shows in the terminal. `state` is `"disconnected"` meanwhile. |
| `reopen_port()` | Open a released port again: `connected` follows, or `failed` while another program has it; then call it again. |
| `close()` | Close the tab and its connection. |

## Toasts

NikShBridge says what happened on cards at the bottom of its window: a file saved, a
connection that failed, how far an upload is. A host with toasts of its own gets all of
it as events, whether the cards show or not, and can leave the cards out: `toasts=False`
for `NikShBridgeWidget`, `--hide toasts` for the process, or `set_chrome(toasts=False)`.
Questions that need an answer stay NikShBridge's own windows.

`toast` is one message: `{"toast": "t12", "kind": "ok", "text": "Log saved", "detail":
"slog2info.txt", "path": "C:\\logs\\slog2info.txt"}`. `kind` is `info`, `ok`, `warn` or
`error`. `path` is the file that was saved or downloaded, so a host can offer Open and Show
in folder; else it is `null`.

`progress` is a work under way: `{"progress": "p13", "text": "Uploading a.bin", "detail": "2
more queued", "percent": 40, "state": "running", "can_cancel": true}`. The key `progress`
stays the same from the first event to the last. There are at most five a second; the last one
always comes, its `state` is `done`, `failed` or `cancelled`. What it came to is said by a
`toast` as well; a folder that was copied in part ends as `failed`, with a `warn` toast
("2 of 3 files copied", the refused files in `detail`). `cancel_progress` with that key (the widget's `cancel_progress(key)`)
cancels it while `can_cancel` is true.

Messages and copies of a phone's or head unit's pages come the same way; their keys begin with `adb-`. Such a message may
have `actions`, its buttons: `[{"id": "show_in_folder", "text": "Show in folder"}]`. `press_toast` with the message's key and
an `id` presses one (the widget's `press_toast(key, action)`). Such a `progress` also says `serial`, `bytes`, `total`,
`items`, `items_total` and `error`; `percent` and `total` are `null` while the size is not known.

## Good to know

- **GUI thread only.** Call everything here from the thread that runs the event
  loop, like any other widget. `handler` calls are the exception: they block, so
  make them from a worker thread.
- **Saved data.** The widget reads and writes the same saved sessions and
  settings as the desktop app (`~/.nikshbridge`). To keep a host's NikShBridge data
  apart, set the `NIKSHBRIDGE_HOME` environment variable before `nikshbridge.gui` is
  imported. Passwords stay in the OS credential vault either way.
- **One theme per process.** `theme=` applies to every NikShBridge widget in the
  process; the last one created wins, and it stays until the last widget with a
  `theme=` is shut down.
- **Dialogs.** NikShBridge's own dialogs (new session, settings, file editor) are
  parented to the widget, so they carry its theme and centre on the host window.
- **Errors.** An exception that escapes a slot goes to `sys.excepthook`. If the
  host has not replaced it, the widget installs a hook that prints the traceback
  and also sends it to `log_message` (a windowed host has no stderr to show it).
  A host with its own hook keeps it.

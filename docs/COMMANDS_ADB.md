# NikShBridge command line reference

Every `nikshbridge adb` command, with its options and examples. The same reference is
on the website: <https://github.com/nvnkennedy/nikshbridge/cli.html>.

`nikshbridge adb -h` lists the commands and `nikshbridge adb <command> -h` shows one command's
options, straight from the installed version.

## Contents

- [Getting started](#getting-started)
- [Global options](#global-options) · [Output and exit codes](#output-and-exit-codes) · [Environment variables](#environment-variables)
- Commands:
  [Setup and tools](#setup-and-tools) ·
  [Devices and connection](#devices-and-connection) ·
  [Shell, logs and reports](#shell-logs-and-reports) ·
  [Files](#files) ·
  [Apps](#apps) ·
  [Screen, capture and mirroring](#screen-capture-and-mirroring) ·
  [Keys and input](#keys-and-input) ·
  [Connectivity](#connectivity) ·
  [Open apps and the web](#open-apps-and-the-web) ·
  [Device status](#device-status) ·
  [Phone and messages](#phone-and-messages) ·
  [Root and system](#root-and-system) ·
  [Port forwarding](#port-forwarding) ·
  [Sharing devices with other PCs](#sharing-devices-with-other-pcs)
- [Other console scripts](#other-console-scripts) · [Shell tab completion](#shell-tab-completion)

---

## Getting started

```bash
pip install nikshbridge
nikshbridge adb doctor                                   # are adb and scrcpy available?
nikshbridge adb tools status                             # which adb / scrcpy run, and are they the newest?
nikshbridge adb devices                                  # what's attached
nikshbridge adb -s R5CT30ABCDE info                  # talk to one device by serial
nikshbridge adb -s 192.168.1.50:5555 screenshot shot.png # …or a network device
nikshbridge adb --adb-host lab-pc-01 -s DEVICE info      # …or a device on another PC
nikshbridge adb targets add bench network 192.168.1.50   # save a target once…
nikshbridge adb -s @bench info                           # …and use it by name
```

`adb` and `scrcpy` download themselves into `~/.nikshbridge/tools` on first use, so
they don't need to be on your PATH: adb on Windows, macOS and x86-64 Linux,
scrcpy on Windows. Elsewhere NikShBridge uses the ones it finds on PATH. Once a day
NikShBridge brings them to the newest release by itself (see
[`update`](#nikshbridge-adb-update)), and the newest copy it has is the one it runs. Neither
is ever taken from the current folder: name one you keep there with its folder
(`--adb-path .\adb.exe`).

> **Git Bash on Windows** rewrites arguments that look like Unix paths, so
> `nikshbridge adb ls /sdcard` reaches the device as `/C:/Program Files/Git/sdcard`. Run
> `export MSYS_NO_PATHCONV=1` first (or write `//sdcard`). PowerShell and Command
> Prompt are not affected.

## Global options

These work on every device command, **before or after** the command name
(`nikshbridge adb -s SERIAL info` and `nikshbridge adb info -s SERIAL` are the same) — but
before the words of `shell`, `adb`, `text`, `search` and `send-sms`, which take
everything after their first word as it is. `text`, `search` and `send-sms`
refuse an option found among their words (it would be typed on the device);
put `--` before the words to send them exactly as written.

| Option | Meaning |
|---|---|
| `-s`, `--serial SERIAL` | The device: a USB serial, or `host:port` for a network device. Omit it when only one device is attached. `-s @NAME` uses a saved target (see [`targets`](#nikshbridge-adb-targets)). |
| `--adb-host HOST` | Use the adb server on another machine, to drive a device plugged into that PC (it must share its server — see [`serve`](#nikshbridge-adb-serve)). |
| `--adb-port PORT` | adb server port (default `5037`). |
| `--adb-path PATH` | Use this adb executable (or the folder that holds it). A path with no adb is an error (exit `3`); NikShBridge never falls back to another adb or downloads one instead. |
| `--scrcpy-path PATH` | Use this scrcpy executable. |
| `--timeout SECONDS` | Timeout for each command (default 60 s) and for `bugreport` (default 15 minutes). A push or pull fails only when nothing has moved for this long (default 600 s), however long it takes in all. `install`, `cp` and `rm` have longer limits of their own (5 minutes for an install or a delete, 10 for a split install or a copy, and more for a large APK): a longer `--timeout` extends them, a shorter one never cuts them. `0` means no limit. `shell -- COMMAND` and `adb -- ARGS` run as long as they take unless `--timeout` is given. |
| `--json` | Machine-readable output (see below). |
| `-V`, `--version` | Print the NikShBridge version. |

`doctor`, `fetch-tools`, `upgrade-tools`, `update`, `version`, `tools`, `self-update`,
`shortcut`, `gui` and `deploy-serve` don't talk to a device, so of these options they take only
`--json` (before or after the command name, like everything else).

## Output and exit codes

With `--json`, every command prints **one** JSON document on stdout and nothing
else; progress and warnings go to stderr, so `nikshbridge adb … --json | jq` always
works. Three commands follow something that goes on, and print one JSON object
per line (JSON Lines) instead: [`audio`](#nikshbridge-adb-audio) (one event a line; on
stderr when `--pcm-out -` puts the samples on stdout), [`update`](#nikshbridge-adb-update)
(progress, a result per tool, done) and [`scrcpy`](#nikshbridge-adb-scrcpy) (`started`
or `failed`, then with `--wait` `ended`).

Commands that return data print it as JSON (`devices`, `info`, `shell`, `adb`,
`push`, `pull`, `ls`, `stat`, `packages`, `displays`, `getprop`, `battery`,
`health`, `build-info`, `call-log`, `sms`, `phone-support`, `targets list`,
`forward --list`, `doctor`, `fetch-tools`, `upgrade-tools`, `update`, `version`,
`tools status`, `self-update` …).
Actions print `{"ok": true, "message": "…"}` (so do the `targets` actions, and
`forward` / `reverse` once Ctrl+C has removed the rule); commands that return a
value (`pair`, `disconnect`, `restart-server`, `connect` …) print
`{"ok": true, "result": …}`; commands that save a file
print `{"ok": true, "path": "…"}`. `health --full` and `build-info --full` print
`{"ok": true, "report": "…"}` unless `-o FILE` is given, `record` prints
`{"ok": true, "paths": [...]}` (every part of a `--continuous` recording),
`serve` prints `{"ok": …, "port": N, "messages": [...]}` (plus `"errors"` when a
step failed), and `logcat` streams plain lines.

| Exit code | Meaning |
|---|---|
| `0` | Success. |
| `1` | The action failed or the device refused it, an adb error, or invalid input (the reason is printed as one `ERROR:` line). |
| `2` | Wrong command-line usage (for example a missing argument). |
| `3` | adb could not be found — run `nikshbridge adb fetch-tools` or set `NIKSHBRIDGE_ADB` — or `--adb-path` / `NIKSHBRIDGE_ADB` names no adb (correct it). The same for scrcpy (`scrcpy`, `audio`). |
| `4` | `scrcpy` / `audio`: the device gives no audio of that source (car playback needs Android 13), or capturing it failed: scrcpy's own words are printed. |
| `124` | `scrcpy` / `audio`: scrcpy did not reach the device within `--start-timeout`. |
| `130` | Stopped with Ctrl+C. |

`shell` and `adb` exit with the device command's own exit code.

## Environment variables

| Variable | Effect |
|---|---|
| `NIKSHBRIDGE_ADB` | Path to the adb executable to use. A path that names no adb is an error (exit 3), never a reason to use or download another one. |
| `NIKSHBRIDGE_SCRCPY` | Path to the scrcpy executable to use (the same rule). |
| `NIKSHBRIDGE_AUTO_FETCH=0` | Never install or update adb / scrcpy automatically (offline, CI or locked-down machines); `nikshbridge adb update` still works. |
| `NIKSHBRIDGE_SYSTEM_FETCH=0` | On Windows, never read Google's or GitHub's pages through the Windows network settings (Windows PowerShell with the system proxy, also one from a configuration script, and this account's sign-in to it); only Python's own client. |
| `NIKSHBRIDGE_AUDIO_PIPE=0` | `nikshbridge adb audio`: scrcpy records to a file NikShBridge reads as it grows, not into a pipe. |
| `ANDROID_ADB_SERVER_PORT` | adb's own variable: moves the local adb server off port 5037. NikShBridge follows it everywhere the default port applies (its server checks, the device list and `--adb-port 5037`). |
| `VISUAL`, `EDITOR` | The editor `nikshbridge adb edit` opens. |
| `NIKSHBRIDGE_API_TOKEN` | The token of the control API that `nikshbridge adb gui --api-port` starts (otherwise it makes one and writes it to the handshake file). NikShBridge removes it from its environment, so nothing it starts inherits it. |

---

## Setup and tools

### `nikshbridge adb doctor`
Report whether adb and scrcpy were found, and where; the running adb server
(its port, adb release, protocol and executable — asked without starting one),
with a warning when it is another adb's that NikShBridge's adb would keep
restarting; and which NikShBridge runs, with a warning when this Python has a
different copy installed (the one shortcuts and `self-update` use). When
`NIKSHBRIDGE_ADB` or `NIKSHBRIDGE_SCRCPY` names no executable it says so instead of
pointing to a download. With `--json` it prints the whole diagnosis as one
object (`adb_server` and `nikshbridge adb` hold the new parts; `adb_error` and
`scrcpy_error` say why such a path is not used).
```bash
nikshbridge adb doctor
nikshbridge adb doctor --json
```

### `nikshbridge adb fetch-tools`
Install adb and scrcpy: through winget on Windows, else into `~/.nikshbridge/tools`. `--adb-only` and
`--scrcpy-only` are mutually exclusive — asking for both leaves nothing to
download. adb is downloaded where Google builds it for the machine (Windows,
macOS, Linux on x86-64) and scrcpy on Windows; a downloaded adb that does not
run on the machine is not installed, and the adb in use stays as it is.

| Option | Meaning |
|---|---|
| `--adb-only` | Only platform-tools (adb). |
| `--scrcpy-only` | Only scrcpy. |
| `--force` | Download again even if present. |
| `--json` | Print what was downloaded (and any errors) as one object. |

```bash
nikshbridge adb fetch-tools
nikshbridge adb fetch-tools --scrcpy-only --force
```

### `nikshbridge adb upgrade-tools`
Update adb and scrcpy, downloading only when a newer version exists: the same
update as [`update all`](#nikshbridge-adb-update), with the older output.

| Option | Meaning |
|---|---|
| `--check` | Only report what would be updated. |
| `--json` | Print the version check (with `--check`) or what was updated. |

```bash
nikshbridge adb upgrade-tools --check
nikshbridge adb upgrade-tools --check --json
```

### `nikshbridge adb update`
Bring NikShBridge's own adb and/or scrcpy to the newest release: Google's
platform-tools (checked against Google's manifest) and scrcpy's latest GitHub
release (checked against its `SHA256SUMS`), into `~/.nikshbridge/tools`, the place
NikShBridge can always write to (also when it runs inside another program,
whose own folder may be read-only). The new copy is swapped in
while the adb server keeps running, so no device is dropped: the server runs
the new adb from its next start, every new adb command and every new scrcpy at
once. The newest copy is the one that runs: of NikShBridge's own (its tools
folder's, winget's) and the one a path in Settings › Tools names, the newest
release, so an update takes over from an older copy chosen in Settings (and a
newer one chosen there runs instead of NikShBridge's). Settings › Tools › "Use
exactly this copy" keeps the Settings one whatever else is newer. A release
older than the one installed is never installed.

scrcpy's newest release is read from GitHub's API, and where that is blocked or
its limit for the network is used up, from github.com's release page (its
redirect names the release; the zip and `SHA256SUMS.txt` are downloaded from
the release's own addresses). On Windows, what Python's own client cannot
reach is read once more through the Windows network settings: the system
proxy, also one from a configuration script or automatic detection, signed in
to as this Windows account (off with `NIKSHBRIDGE_SYSTEM_FETCH=0`). When neither
answers, the reason is said: an HTTP status, GitHub's limit and when it resets,
a proxy that asks for a sign-in, a name that could not be looked up, a
certificate a proxy replaced, a timeout.

**winget** (Windows, where winget is installed) is the other way: when the copy
that runs came from winget (`Google.PlatformTools`, `Genymobile.scrcpy`) and
winget has the newest release, or when Google / GitHub could not say which
release is the newest, the update goes through winget (`winget install --id …
--exact`, which also updates), then the newest copy runs as always. When winget
fails and Google / GitHub answered, their download is used instead. `update`
accepts winget's agreements as it updates (it is what you asked for); the
automatic update never does, and never runs winget while the adb server runs
from the copy winget would replace. winget downloads scrcpy from GitHub too,
so it helps when GitHub's API is the problem, not when GitHub itself is blocked.

NikShBridge does the same by itself **once a day** (an hour later after a check
that could not reach Google or GitHub): the window at start and every hour
(also embedded in another program), and `scrcpy` and `audio` before they start.
Off with Settings › Tools › "Keep adb and scrcpy up to date by themselves", or
`NIKSHBRIDGE_AUTO_FETCH=0`. A tool whose path is set on purpose (`NIKSHBRIDGE_ADB`,
`NIKSHBRIDGE_SCRCPY`, or Settings › Tools with "Use exactly this copy") is not
updated by itself; `update` still updates NikShBridge's own copy and says that the
chosen path is used instead.

| Option | Meaning |
|---|---|
| `TOOL` | `adb`, `scrcpy` or `all` (default). |
| `--check` | Only say whether a newer release exists; download nothing. |
| `--force` | Download and install it again even when it is the newest. |
| `--json` | One event per line: `{"event": "checking", "tool"}`, `{"event": "progress", "tool", "stage": "download", "percent"}` (every 5 %) and `{"event": "progress", "tool", "stage": "install"}`, then `{"event": "result", "tool", "state", "before", "after", "latest", "path", "source", "pinned", "error", "via", "latest_by_source", "source_errors", "note", …}` (`via`: where the update came from, `google`, `github` or `winget`; `latest_by_source`: the newest each source named, `null` when it could not say; `source_errors`: why, per source; `note`: e.g. "GitHub: … - updated through winget") and at the end `{"event": "done", "ok"}`. `state` is `updated`, `up-to-date`, `update-available` and `missing` (with `--check`), `unknown`, `failed`, `busy` or `not-downloadable`. |

Exit code `1` when an update failed or the newest release could not be read
(the copy that works is kept, and the reason is printed).

```bash
nikshbridge adb update
nikshbridge adb update scrcpy
nikshbridge adb update --check --json
```

### `nikshbridge adb version`
The release of NikShBridge, and of the adb and scrcpy it runs, read from the
executables themselves (`adb version`, `scrcpy --version`), with where each one
is and where it came from.

| Option | Meaning |
|---|---|
| `TOOL` | `adb`, `scrcpy`, `nikshbridge adb` or `all` (default). |
| `--json` | `{"version", "path", "source", "error", "pinned", "note"}` (for `all`: one per tool). `pinned`: it runs because it was set on purpose, whatever else is newer; `note`: why the Settings path's copy does not run (it names nothing, or another copy is newer). |

Exit code `3` when a tool is not found.

```bash
nikshbridge adb version
nikshbridge adb version scrcpy --json
```

### `nikshbridge adb tools`
`nikshbridge adb tools status`: for adb and scrcpy the copy NikShBridge runs (its path, the
release it reports, where it came from), the newest release and whether it is
that, every other copy found on the PC with its release (older ones are never
used), the running adb server (asked without starting one) and the automatic
update (on or off, the last check, the next).

| Option | Meaning |
|---|---|
| `status --check` | Ask Google and GitHub for the newest releases now (otherwise what the last check found). |
| `--json` | The whole report as one object: `nikshbridge adb`, `auto_update` (`enabled`, `why_off`, `interval_hours`, `last_check`, `next_check`), `adb_server` (`port`, `running`, `version`, `executable`, `same_as_adb`), and `tools`, a list with one object per tool (also as `adb` and `scrcpy`): `name`, `path`, `source`, `version`, `latest`, `state` (`up-to-date`, `update-available`, `older-in-use`: a path set on purpose while a newer one is out or on the PC, `not-found`, `unknown`: the newest not read yet, `not-downloadable`), `pinned`, `note`, `error` (why the copy can't run, else why the newest release could not be read), `latest_error` (why the newest release could not be read), `latest_by_source` and `source_errors` (each source's newest and why one could not say), `via` (where an update would come from), `winget` (whether this PC has it), and `copies` (every copy found: `path`, `source`, `version`, `in_use`, `relation`). |

`nikshbridge adb tools doctor`: why updates can or cannot reach Google and GitHub from
this PC. It reads only. For GitHub's API, scrcpy's release page, the host GitHub
serves release files from (followed from a real release file) and Google's
platform-tools list, one line per step: the name lookup, a direct TCP connection
to port 443, the TLS handshake (whose certificate: a proxy that inspects HTTPS
shows here), the answer to Python's own client and to the Windows network
settings (HTTP status, GitHub's API requests left and when they reset, the proxy
each went through); then the proxy settings (environment, Python, WinINET with
its configuration script, WinHTTP; no password is shown), winget, and a verdict
("GitHub's API limit for this network is used up until 14:05", "the proxy asks
for a sign-in", "the name can't be looked up"…). Exit code `1` when adb or
scrcpy can't be updated from here by any way. `--json`: `targets` (each with
`what`, `host`, `url`, `steps`), `checks` (one row per step: `host`, `step`
`dns` / `tcp` / `tls` / `python` / `windows`, `ok`, `detail`, `ms`, and `status`,
`ratelimit_remaining`, `ratelimit_reset`, `proxy`, `location` where there are),
`proxy`, `winget`, `verdict` (lines) and `ok`.

`nikshbridge adb tools --json` (since 1.1.0; no subcommand): only the adb and scrcpy
NikShBridge runs, read now, for a program that holds NikShBridge and runs adb itself
too (one adb for everything: two adb releases keep restarting each other's
server). The same order as NikShBridge's window: `NIKSHBRIDGE_ADB` /
`NIKSHBRIDGE_SCRCPY`, then the newest release of the Settings path's copy and
NikShBridge's own (the Settings one alone with "Use exactly this copy"), then one
on `PATH` or in the Android SDK. It needs no NikShBridge window, and reads the
releases with `adb version` and `scrcpy --version`, which start no adb server. In
Python: `nikshbridge.adb.tools.resolved()`. Exit code `3` when adb or scrcpy is not
found. Without `--json`, `nikshbridge adb tools` still asks for `status` or `doctor`.

```json
{"adb": {"path": "C:\\Users\\me\\.nikshbridge\\tools\\platform-tools\\adb.exe",
         "version": "36.0.0", "source": "nikshbridge", "error": null},
 "scrcpy": {"path": "C:\\Users\\me\\.nikshbridge\\tools\\scrcpy\\scrcpy.exe",
            "version": "3.3.1", "source": "nikshbridge", "error": null}}
```

`path` and `version` are `null` where none is found (`version` also when the
release can't be read), `source` says where the copy is (`env`, `setting`,
`nikshbridge adb`, `winget`, `scrcpy-adb`, `bundled`, `path`, `sdk`), and `error` why a
path set on purpose (`NIKSHBRIDGE_ADB`) is not used.

```bash
nikshbridge adb tools status
nikshbridge adb tools status --check --json
nikshbridge adb tools doctor
nikshbridge adb tools doctor --json
nikshbridge adb tools --json
```

## Devices and connection

### `nikshbridge adb devices`
List the devices on the local adb server, or on another PC's with `--adb-host`
(or `-s @NAME` for a saved remote target — the list comes from *that* server).
"No devices found" means the server answered with none: a missing adb exits
`3`, and an adb server that cannot be started (or reached) exits `1` with the
reason.
```bash
nikshbridge adb devices
nikshbridge adb --adb-host lab-pc-01 devices --json
nikshbridge adb -s @lab-pc devices
```

### `nikshbridge adb info`
Connect and print the device's identity and build, one `key: value` line each:
manufacturer, model, Android version, SDK, CPU, device type (`kind`: phone,
tablet, tv, watch, automotive, headunit), telephony and display size.
```bash
nikshbridge adb -s SERIAL info
nikshbridge adb -s SERIAL info --json
```

### `nikshbridge adb connect`
`adb connect` to a network device.

| Argument | Meaning |
|---|---|
| `HOST:PORT` | The device's address, for example `192.168.1.50:5555`. |

```bash
nikshbridge adb connect 192.168.1.50:5555
```

### `nikshbridge adb disconnect`
`adb disconnect` one network device, or all of them when no address is given.
```bash
nikshbridge adb disconnect 192.168.1.50:5555
nikshbridge adb disconnect
```

### `nikshbridge adb pair`
Pair with an Android 11+ device using Wireless debugging.

| Argument | Meaning |
|---|---|
| `HOST:PORT` | The pairing address shown on the device. |
| `CODE` | The six-digit pairing code shown on the device. |

```bash
nikshbridge adb pair 192.168.1.50:37123 482913
```

### `nikshbridge adb tcpip`
Restart adbd on a USB device in TCP mode.

| Argument | Meaning |
|---|---|
| `PORT` | Optional, default `5555`. |

```bash
nikshbridge adb -s SERIAL tcpip 5555
```

### `nikshbridge adb wireless`
Switch a USB device to Wi-Fi adb in one step: read its IP address, run
`adb tcpip`, then connect. Afterwards the cable can be unplugged.

| Argument | Meaning |
|---|---|
| `PORT` | Optional, default `5555`. |

```bash
nikshbridge adb -s SERIAL wireless
```

### `nikshbridge adb discover`
Find Android 11+ devices with Wireless debugging on the network (adb mDNS). The
adb server does the discovery, so with `--adb-host` (or `-s @NAME` for a saved
remote target) it lists the devices on *that* PC's network — the server
`--connect` then connects them through.

| Option | Meaning |
|---|---|
| `--connect` | Also connect every device that is ready to connect. |

```bash
nikshbridge adb discover
nikshbridge adb discover --connect
nikshbridge adb --adb-host lab-pc-01 discover --connect
```

### `nikshbridge adb stop-server`
Stop the adb server, leaving no adb daemon running (every shell and stream on it
ends). The GUI does the same when it closes, unless you turn that off in
**Settings → Startup**.
```bash
nikshbridge adb stop-server
```

### `nikshbridge adb restart-server`
Kill and start the adb server. Fixes devices that don't show up after an adb
version mismatch. It restarts this PC's server only: with `--adb-host` it
refuses, because adb cannot start a server on another machine (restart it
there, for example with `nikshbridge adb serve`).
```bash
nikshbridge adb restart-server
```

### `nikshbridge adb wait`
Wait until the device is online (`adb wait-for-device`).

| Argument | Meaning |
|---|---|
| `SECONDS` | Optional: give up after this long (exit code `1`). |

```bash
nikshbridge adb -s SERIAL wait 60
```

### `nikshbridge adb state`
The device's adb state: `device`, `offline`, `unauthorized`, `recovery`,
`bootloader`, `sideload` or `unknown`. Works while the device is offline or
rebooting.
```bash
nikshbridge adb -s SERIAL state
```

### `nikshbridge adb serialno`
The device's serial number (`adb get-serialno`).
```bash
nikshbridge adb -s 192.168.1.50:5555 serialno
```

### `nikshbridge adb ip`
The device's Wi-Fi or Ethernet IP address.
```bash
nikshbridge adb -s SERIAL ip
```

### `nikshbridge adb targets`
Saved device targets — the same list as the GUI's session tree. Use one anywhere with
`-s @NAME`.

Every action takes `--json`: `list` prints the targets, the others
`{"ok": …, "message": "…"}`.

| Subcommand | Meaning |
|---|---|
| `list` | Show the saved targets (`--json` for JSON). |
| `add NAME usb [SERIAL]` | A USB device (no serial: the only attached device). |
| `add NAME network HOST[:PORT]` | A network device (port `5555` by default). |
| `add NAME remote ADBHOST[:PORT] [SERIAL]` | A device on another PC's shared adb server. |
| `remove NAME` | Delete a saved target. |
| `export FILE` | Write every target to a JSON file. |
| `import FILE` | Merge targets from a JSON file. |

```bash
nikshbridge adb targets add bench network 192.168.1.50
nikshbridge adb targets add lab remote lab-pc-01 R5CT30ABCDE
nikshbridge adb -s @lab screenshot lab.png
nikshbridge adb targets export targets.json
```

---

## Shell, logs and reports

### `nikshbridge adb shell`
Run a command on the device. Put `--` before the command so its own options
aren't read as NikShBridge options. With no command, it opens an interactive shell.

The command runs as `adb shell` runs it: its output appears as the device
writes it (a `ping`, `top` or `logcat` streams), it reads what you type, and
there is no time limit unless you give `--timeout`. With `--json` the output is
collected into the one JSON document instead (60 s limit by default), as it is
for `--all` and `--batch`. A command that runs out of time (other than in a
`--batch`) still gets its document, with what it printed until then,
`"timed_out": true` and the error (with `--all`, after the devices it had
finished), and exits `1`.

| Option | Meaning |
|---|---|
| `--su` | Run it as root: through the device's `su` (`su -c` for Magisk and SuperSU, `su 0 sh -c` for userdebug and eng builds), or as it is when adbd already runs as root. |
| `--all` | Run the command on every online device, one after another — on the adb server `--adb-host` or `-s @NAME` selects. |
| `--batch FILE` | Run each line of FILE as a command, in order (blank and `#` lines are skipped). Stops at the first failing command. The file is read as UTF-8, with or without a byte order mark, or as UTF-16 / UTF-32 when it starts with that mark (as Notepad and Windows PowerShell's `>` write it). |
| `--keep-going` | With `--batch`: carry on after a failing command. |
| `COMMAND…` | The command and its arguments. |

```bash
nikshbridge adb -s SERIAL shell
nikshbridge adb -s SERIAL shell -- getprop ro.build.version.release
nikshbridge adb -s SERIAL shell -- ping 8.8.8.8
nikshbridge adb -s SERIAL shell --su -- "cat /data/misc/file"
nikshbridge adb shell --all -- getprop ro.product.model
nikshbridge adb -s SERIAL shell --batch setup.txt --keep-going
```

### `nikshbridge adb adb`
Run any adb command for the selected device, with `-s` and `--adb-host` added
for you. Everything after `--` goes to adb, which runs attached to your console
as it does on its own: output streams (`logcat`, a long `install`,
`wait-for-device`), `exec-out` output redirected to a file stays byte-exact, and
`adb -- shell` is interactive. `--timeout` ends it after that many seconds;
without it there is no limit. With `--json` the output is collected into one
document instead; one that runs out of time keeps what it printed until then,
with `"timed_out": true` and the error, and exits `1`.
```bash
nikshbridge adb -s @bench adb -- get-devpath
nikshbridge adb --adb-host lab-pc-01 -s DEVICE adb -- shell ls /sdcard
nikshbridge adb -s SERIAL adb -- exec-out screencap -p > screen.png
```

### `nikshbridge adb logcat`
Stream logcat live, with filters, and save it to a file.

| Option | Meaning |
|---|---|
| `--tag TAG` | Only this tag, or several separated by commas (`ActivityManager,CarService`). Tags are matched exactly and are case-sensitive; every other tag is silenced. |
| `--priority P` | Minimum level: `V`, `D`, `I`, `W`, `E` or `F`. |
| `--filter TAG:LEVEL` | A logcat filter spec, for example `ActivityManager:I`; repeat for several. Replaces `--tag` and `--priority`. As in logcat itself, specs don't silence the other tags: add `--filter '*:S'` to see only the tags you listed. |
| `--buffer NAME` | Buffer to read (`main`, `system`, `crash`, `radio`, `events`); repeat for several. |
| `--crashes` | Crashes and errors only: the `crash`, `main` and `system` buffers at level `E`. |
| `--pid PID` | Only the lines of this process (Android 7 and later). |
| `--package NAME` | Only the lines of this app. Its running process is looked up once, when the stream starts, so restart the command after the app restarts. |
| `--format FORMAT` | Output format (default `threadtime`). |
| `--grep REGEX` | Print only lines matching this regular expression (case-insensitive). adb's own error messages are never hidden. |
| `--match REGEX` | Count lines matching this regular expression (case-sensitive), and report the total at the end, after Ctrl+C too. |
| `--stop-on-match` | Stop at the first line matching `--match` (needs `--match`). |
| `--save FILE` | Also write the lines to a file. |
| `--clear` | Clear the buffers first (only once every option has been accepted). |
| `--dump` | Print the current buffer and exit instead of streaming. |
| `--tail N` | Only the last N lines (N is at least 1): with `--dump` the last N buffered lines; otherwise the live stream starts there. |

Every line is written out as it arrives, so piping into `findstr`, `grep` or
`tee`, or redirecting to a file, shows lines live; when the reader stops early
(`| head`), `logcat` ends quietly. If adb or logcat itself fails (the device is
offline, a buffer doesn't exist), `logcat` prints the reason as an `ERROR:` line
and exits with `1`, even when `--grep` matched nothing.

```bash
nikshbridge adb -s SERIAL logcat --tag ActivityManager --priority W
nikshbridge adb -s SERIAL logcat --filter ActivityManager:I --filter CarService:D --filter '*:S'
nikshbridge adb -s SERIAL logcat --crashes --dump
nikshbridge adb -s SERIAL logcat --package com.example.app --priority W
nikshbridge adb -s SERIAL logcat --grep "bluetooth|a2dp" --save bt.log
nikshbridge adb -s SERIAL logcat --match "ANR|FATAL" --stop-on-match
nikshbridge adb -s SERIAL logcat --dump --tail 500
```

### `nikshbridge adb logcat-clear`
Clear the logcat buffers (`logcat -c`).
```bash
nikshbridge adb -s SERIAL logcat-clear
```

### `nikshbridge adb bugreport`
Capture a full `adb bugreport`. It is slow — a few minutes is normal. `--timeout`
sets how long it may take (default 15 minutes; `0` for no limit).

| Argument | Meaning |
|---|---|
| `PATH` | Optional output file (`.zip` is added when the name lacks it) or an existing folder (the file gets the name the device gives it). The command prints the file that was saved. |

```bash
nikshbridge adb -s SERIAL bugreport
nikshbridge adb -s SERIAL bugreport reports/head-unit.zip --timeout 1800
```

---

## Files

Device paths are checked before anything changes: a missing path, or a folder
without `-r`, is an error and nothing is touched.

### `nikshbridge adb push`
Upload a file or folder to the device, with progress.
```bash
nikshbridge adb -s SERIAL push app.apk /data/local/tmp/
nikshbridge adb -s SERIAL push ./maps /sdcard/maps --timeout 3600
```

### `nikshbridge adb pull`
Download a file or folder from the device, with progress. The result counts
what this pull copied, not what its folder held before. On Windows a name with
a character Windows forbids (a `:`, say) is saved under a valid one, and a
warning says which.
```bash
nikshbridge adb -s SERIAL pull /sdcard/Download/log.txt .
nikshbridge adb -s SERIAL pull /sdcard/DCIM ./photos --json
```

### `nikshbridge adb ls`
List a device folder, folders first: permissions, owner, size, date and name.

| Argument | Meaning |
|---|---|
| `PATH` | Optional, default `/sdcard`. |

```bash
nikshbridge adb -s SERIAL ls /sdcard/Download
nikshbridge adb -s SERIAL ls /data/local/tmp --json
```

### `nikshbridge adb mkdir`
Create one or more device folders, with any missing parents.
```bash
nikshbridge adb -s SERIAL mkdir /sdcard/logs/today
```

### `nikshbridge adb touch`
Create empty device files.
```bash
nikshbridge adb -s SERIAL touch /sdcard/marker.txt
```

### `nikshbridge adb rm`
Delete device files. `/` is always refused.

| Option | Meaning |
|---|---|
| `PATH…` | One or more paths. |
| `-r`, `--recursive` | Also delete folders and everything in them. |

```bash
nikshbridge adb -s SERIAL rm /sdcard/old.log
nikshbridge adb -s SERIAL rm -r /sdcard/logs
```

### `nikshbridge adb mv`
Move or rename a device file or folder. When the destination is an existing
folder, the item moves into it. A folder given its own name in other letters
(`Docs` to `docs` on `/sdcard`, which ignores case) is renamed.

| Option | Meaning |
|---|---|
| `-f`, `--force` | Replace an existing destination. |

```bash
nikshbridge adb -s SERIAL mv /sdcard/a.txt /sdcard/b.txt
nikshbridge adb -s SERIAL mv /sdcard/clip.mp4 /sdcard/Movies
```

### `nikshbridge adb cp`
Copy a device file or folder. When the destination is an existing folder, the
item is copied into it: a folder of the same name there is merged into, and a
file of the same name is replaced. A folder is never copied into itself (not
through a symlinked path either). A symbolic link is copied as a link, not what
it points to, and never over an item that is already there. An item of another
kind is never overwritten: a file is not copied over a folder, nor a folder over
a file.
```bash
nikshbridge adb -s SERIAL cp /sdcard/config.xml /sdcard/config.bak
nikshbridge adb -s SERIAL cp /sdcard/DCIM /sdcard/Backup
```

### `nikshbridge adb stat`
The path, real path (symlinks followed), type, size and octal mode of a device
file.
```bash
nikshbridge adb -s SERIAL stat /system/build.prop
```

### `nikshbridge adb edit`
Edit a device text file in a local editor. NikShBridge pulls it, opens the editor,
and pushes it back only if it was changed, keeping its permissions. Needs write
access to the file (for system files: `root` and `remount` first).

| Option | Meaning |
|---|---|
| `--editor COMMAND` | The editor (default `$VISUAL`, then `$EDITOR`, else Notepad on Windows and `vi` elsewhere). The editor must wait until the file is closed (for VS Code: `"code --wait"`). The program is found on PATH (on Windows `code` is `code.cmd`), never in the current folder unless it is named with its folder (`.\myedit.cmd`), and a quoted path may contain spaces (`"\"C:\Program Files\Sublime Text\subl.exe\" -w"`). An editor that can't be found is reported before the file is pulled. |

```bash
nikshbridge adb -s SERIAL edit /data/local/tmp/config.ini
nikshbridge adb -s SERIAL edit /vendor/etc/audio_policy.conf --editor "code --wait"
```

---

## Apps

### `nikshbridge adb packages`
List installed packages.

| Option | Meaning |
|---|---|
| `--third-party` | Only apps the user installed. |
| `--system` | Only system apps. |
| `--enabled` | Only enabled packages. |
| `--disabled` | Only disabled packages. |
| `--path` | Show each package's APK path. |
| `FILTER` | Optional text the package name must contain. |

```bash
nikshbridge adb -s SERIAL packages --third-party
nikshbridge adb -s SERIAL packages --disabled
nikshbridge adb -s SERIAL packages google --path --json
```

### `nikshbridge adb install`
Install one APK, or several APKs as one split install.

| Option | Meaning |
|---|---|
| `APK…` | One or more APK files. |
| `--grant` | Grant all runtime permissions. |
| `--downgrade` | Allow installing an older version. |
| `--no-replace` | Fail instead of replacing an installed app. |
| `--test` | Allow test-only APKs (`-t`). |

```bash
nikshbridge adb -s SERIAL install app.apk --grant
nikshbridge adb -s SERIAL install app-debug.apk --test
nikshbridge adb -s SERIAL install base.apk split_config.en.apk split_config.arm64_v8a.apk
```

### `nikshbridge adb uninstall`
Uninstall a package.

| Option | Meaning |
|---|---|
| `PACKAGE` | The package name. |
| `--keep-data` | Keep the app's data and cache. `adb uninstall` refuses that option, so the device's own package manager is asked (`cmd package uninstall -k`, or `pm uninstall -k`). |

```bash
nikshbridge adb -s SERIAL uninstall com.example.app
```

### `nikshbridge adb clear`
Clear an app's data (`pm clear`). On a device with several users (Android
Automotive, where the driver is not user 0) it clears the foreground user's
copy of the app.
```bash
nikshbridge adb -s SERIAL clear com.example.app
```

### `nikshbridge adb start`
Launch an app by package name. It resolves the launcher activity, so it also
works on head units where `monkey` is blocked.
```bash
nikshbridge adb -s SERIAL start com.android.settings
```

### `nikshbridge adb start-activity`
Start a specific activity (`am start -n`), with an optional intent action, data
and extras.

| Option | Meaning |
|---|---|
| `COMPONENT` | `package/.Activity`. |
| `--action ACTION` | Intent action. |
| `--data URI` | Intent data. |
| `--es KEY VALUE` | A string extra; repeat for several. |
| `--ei KEY VALUE` | An integer extra; repeat for several. |
| `--ez KEY VALUE` | A boolean extra (`true` / `false`); repeat for several. |

```bash
nikshbridge adb -s SERIAL start-activity com.android.settings/.Settings
nikshbridge adb -s SERIAL start-activity com.example/.MainActivity --es mode demo --ez debug true
```

### `nikshbridge adb activity`
The activity in the foreground — handy on head units to see which app is showing.
```bash
nikshbridge adb -s SERIAL activity
```

### `nikshbridge adb stop`
Force-stop an app.
```bash
nikshbridge adb -s SERIAL stop com.example.app
```

### `nikshbridge adb grant`
Grant a runtime permission (`pm grant`), to the foreground user's copy of the
app on a device with several users (see [`clear`](#nikshbridge-adb-clear)).
```bash
nikshbridge adb -s SERIAL grant com.example.app android.permission.ACCESS_FINE_LOCATION
```

### `nikshbridge adb revoke`
Revoke a runtime permission (`pm revoke`), for the foreground user's copy of
the app on a device with several users.
```bash
nikshbridge adb -s SERIAL revoke com.example.app android.permission.CAMERA
```

### `nikshbridge adb close-apps`
Close background apps.
```bash
nikshbridge adb -s SERIAL close-apps
```

---

## Screen, capture and mirroring

Commands with `--display N` work on one display of a multi-display device (an IVI
cluster, centre stack or passenger screen). `nikshbridge adb displays` lists the ids.

### `nikshbridge adb displays`
List the device's displays: id, size and name.

| Option | Meaning |
|---|---|
| `--method METHOD` | `adb` (fast), `scrcpy`, or `auto` (default: adb, then scrcpy). |

```bash
nikshbridge adb -s SERIAL displays
nikshbridge adb -s SERIAL displays --json
```

### `nikshbridge adb screenshot`
Save a PNG screenshot of the device screen.

| Option | Meaning |
|---|---|
| `--display N` | Capture this display. |

```bash
nikshbridge adb -s SERIAL screenshot shot.png
nikshbridge adb -s SERIAL screenshot cluster.png --display 2
```

### `nikshbridge adb record`
Record the screen on the device (`screenrecord`) and pull the video. It needs no
video tunnel, so it works over Remote Desktop. Ctrl+C stops early and still
saves the file.

| Option | Meaning |
|---|---|
| `PATH` | Output `.mp4` file, or a folder (one that exists, or a path ending in a separator): the recording is saved there as `recording-YYYYMMDD-HHMMSS.mp4`, and recordings started in the same second each get a file of their own. |
| `--time-limit SECONDS` | Length (default `30`; Android caps one recording at 180). |
| `--size WxH` | Video size, for example `1280x720`. |
| `--bit-rate RATE` | For example `8M`. |
| `--display N` | Record this display. |
| `--continuous` | Keep recording past the 3-minute cap, in 3-minute parts (`clip.mp4`, `clip-part02.mp4` …), until Ctrl+C. |
| `--json` | One `{"ok": …, "paths": [...]}` object listing every part. A part that fails after earlier ones were saved still exits `1`. |

```bash
nikshbridge adb -s SERIAL record clip.mp4 --time-limit 20 --size 1280x720 --bit-rate 8M
nikshbridge adb -s SERIAL record drive.mp4 --continuous --display 0
```

### `nikshbridge adb scrcpy`
Mirror and control the screen with scrcpy. It says it started only once scrcpy
has reached the device and is still running a moment later; when scrcpy fails
it prints scrcpy's own error line and output and exits `1` (`4` when it is the
audio, `124` when scrcpy did not reach the device in time). The scrcpy and adb
that run are named first, with their releases, then the command line.

With no option scrcpy runs exactly as it does when it is started by hand: its
own video, renderer and audio defaults; only `--serial` is added. Each option
below is passed on only when it is given.

| Option | Meaning |
|---|---|
| `--display-id N` | Mirror this display. |
| `--compat` | Still accepted from older scripts; it changes nothing (it named H.264 and turned audio off). |
| `--max-size PX` | Limit the longer side, for example `1280`. |
| `--bit-rate RATE` | Video bitrate, for example `8M`. |
| `--max-fps N` | Frame-rate cap. |
| `--video-codec CODEC` | `h264`, `h265` or `av1`. |
| `--crop W:H:X:Y` | Mirror part of the screen, for example `1920:720:0:0`. |
| `--render-driver NAME` | SDL render driver, for example `software` over Remote Desktop. |
| `--keyboard MODE` | Keyboard injection: `sdk`, `uhid` or `aoa`. |
| `--force-adb-forward` | Use a forward tunnel, for devices that block `adb reverse`. |
| `--no-audio` | Don't forward sound. |
| `--audio-source SOURCE` | `output`, `playback`, `mic`, `voice-call-downlink` or `voice-performance`. |
| `--audio-codec CODEC` | `opus`, `aac`, `flac` or `raw`. |
| `--audio-bit-rate RATE` | For example `128K`. |
| `--audio-buffer MS` | Audio buffer. |
| `--audio-output-buffer MS` | Playback buffer on the PC. |
| `--audio-dup` | Keep playing sound on the device too (with `--audio-source playback`). |
| `--require-audio` | Fail when the device gives no audio, instead of mirroring without it. |
| `--automotive-audio` | The head units' playback audio, exactly `--audio-source=playback --audio-dup --require-audio` (codec, bit rate and buffers stay scrcpy's own). |
| `--record FILE` | Also record to a file. |
| `--record-format FORMAT` | `mp4` or `mkv`. |
| `--no-playback` | Don't show the video (for example to only `--record`). |
| `--turn-screen-off` | Turn the device screen off while mirroring. |
| `--stay-awake` | Keep the device awake while mirroring (scrcpy's own default lets it sleep). `--no-stay-awake`, the old way to ask for that default, is still accepted. |
| `--show-touches` | Show touches on the device. |
| `--no-control` | View only: no keyboard or mouse control. |
| `--fullscreen` | Start full screen. |
| `--always-on-top` | Keep the window above others. |
| `--window-borderless` | No window frame. |
| `--window-title TITLE` | The window title. |
| `--video-source SOURCE` | `display` (default) or `camera`. |
| `--camera-facing FACING` | `front`, `back` or `external` (with `--video-source camera`). |
| `--camera-size WxH` | Camera resolution. |
| `--log FILE` | Write scrcpy's own log to a file (for troubleshooting). scrcpy's output also goes to stderr while it starts. |
| `--start-timeout SECONDS` | How long scrcpy may take to reach the device (default `30`). |
| `--no-auto-update` | Skip the once-a-day adb / scrcpy update before starting. |
| `--wait` | Block until the scrcpy window closes; exit with scrcpy's exit code. |
| `--json` | One line `{"ok": true, "event": "started", "result": {"pid": N}, "pid", "device", "scrcpy": {"path", "version"}, "adb": {…}, "command": […]}`, or `{"ok": false, "event": "failed", "state", "kind", "error", "exit_code", "output", …}`; with `--wait` then `{"event": "ended", "exit_code", "error", "kind"}`. |

```bash
nikshbridge adb -s SERIAL scrcpy
nikshbridge adb -s SERIAL scrcpy --display-id 2 --log scrcpy.log
nikshbridge adb -s SERIAL scrcpy --automotive-audio
nikshbridge adb -s SERIAL scrcpy --audio-source=playback --audio-dup --require-audio
nikshbridge adb -s SERIAL scrcpy --max-size 1280 --bit-rate 8M
nikshbridge adb -s SERIAL scrcpy --no-playback --record drive.mkv --record-format mkv
nikshbridge adb -s SERIAL scrcpy --video-source camera --camera-facing front
nikshbridge adb --adb-host lab-pc-01 -s DEVICE scrcpy --render-driver software --wait
```

### `nikshbridge adb audio`
Record the device's playback audio with scrcpy, with no window and no video:
the head units' configuration `--audio-source=playback --audio-dup
--require-audio` (the car keeps playing), plus scrcpy's
--no-video, --no-window and --no-control, its --no-audio-playback (unless
`--play`), and the file.
It runs until `--duration`, Ctrl+C, a line `stop` on stdin, or the end of stdin
when that is a pipe (the program that started it closed it or ended); the file is
always finished. scrcpy runs in NikShBridge's kill-on-close job, so it ends with
this command whatever ends it.

scrcpy records into a pipe NikShBridge owns (a named pipe on Windows, a FIFO
elsewhere), so nothing piles up on disk however long it runs, and NikShBridge
hands the samples on: to stdout or a file (`--pcm-out`), into `--out` (a WAV it
writes itself), as `level` events and on `--pcm-port`. A scrcpy that cannot
open the pipe makes it start again recording to a file it reads as it grows, and
a `warning` event (`pipe-unavailable`) says so (`NIKSHBRIDGE_AUDIO_PIPE=0` always
records to such a file). Events are written by a thread of their own: a program
that reads them late never stalls the samples (when it falls far behind,
`level` and `log` events are dropped). A scrcpy that fails reports its own words, never
"started": exit `4` when the device gives no audio of that source (car playback
needs Android 13), `1` for any other failure, `124` when it did not reach the
device within `--start-timeout`.

`--format wav` (the default) adds `--audio-codec raw`: the file is uncompressed
PCM, 48 kHz, signed 16-bit little-endian, stereo, and the samples are also
delivered live (`level` events, `--pcm-port`). `--format opus` keeps scrcpy's
own codec (Opus) and adds nothing to the four options: the file is small, and
there are no live samples.

| Option | Meaning |
|---|---|
| `--out FILE` | Where to save it (default `audio-<serial>-<date>-<time>.<format>` in the current folder; no file with `--pcm-out` unless asked). |
| `--pcm-out TARGET` | Write the raw samples (s16le, no header) as they arrive: `-` for stdout (then every message and `--json` event goes to stderr), or a file. |
| `--rate HZ` | The rate the samples are delivered at (default `48000`, scrcpy's own; another is interpolated). |
| `--channels N` | `2` (default) or `1` (mixed down). |
| `--format FORMAT` | `wav` (default) or `opus`. |
| `--duration SECONDS` | Stop by itself after this long. |
| `--play` | Also play it on this PC. |
| `--levels MS` | With `--json`: a `level` event every MS milliseconds of audio (default `100`; `0`: none). |
| `--pcm-port PORT` | Also serve the raw samples (no header) to every client of `127.0.0.1:PORT`; `0` picks a free port, named in the `started` event (`--format wav` only). |
| `--start-timeout SECONDS` | How long scrcpy may take to start capturing (default `30`). |
| `--no-auto-update` | Skip the once-a-day adb / scrcpy update before starting. |
| `--json` | One event per line on stdout (below); without it, a line when it starts and one when the file is saved, scrcpy's output on stderr. |

The events (each also has `"time"`, epoch seconds):

| Event | Fields |
|---|---|
| `starting` | `serial`, `format`, `out`, `record_to`, `command` (scrcpy's whole command line), `scrcpy` and `adb` (`{"path", "version"}`: what really runs). |
| `started` | `pid`, `device` (as scrcpy's server names it), `format`, `out`, `rate`, `channels`, `sample_format` (`s16le`), `pcm_port`, `audio_source` (`playback`), `record_to` (`pipe` or `file`). |
| `receiving` | The first audio arrived: `after` (seconds after the start). |
| `level` | `t` (seconds of audio), `peak` and `rms` per channel, 0.0 to 1.0. |
| `log` | `line`: a line scrcpy printed. |
| `warning` | `code` (`no-audio-data`: nothing arrived 5 s after the start; `pipe-unavailable`), `message`. |
| `failed` | `state` (`failed` or `timeout`), `kind`, `error` (scrcpy's own line), `exit_code`, `output` (all scrcpy printed). |
| `ended` | `ok`, `reason` (`stopped`, `duration`, `output-closed`: the reader of `--pcm-out` went away, or `scrcpy-exit`), `exit_code`, `error`, `kind`, `out`, `format`, `seconds` (of audio), `bytes` (of the samples delivered). |

`kind` is `audio-unsupported`, `audio-capture`, `unauthorized`, `no-device`,
`disconnected`, `adb`, `options`, `record`, `server`, `timeout` or empty.

```bash
nikshbridge adb -s SERIAL audio --out drive.wav --duration 60
nikshbridge adb -s SERIAL audio --out drive.wav --json --pcm-port 0
nikshbridge adb -s SERIAL audio --pcm-out - --json        # raw PCM on stdout, events on stderr
nikshbridge adb -s SERIAL audio --format opus --out drive.opus
```

### `nikshbridge adb screen`
Turn the device screen on or off.
```bash
nikshbridge adb -s SERIAL screen off
nikshbridge adb -s SERIAL screen on
```

---

## Keys and input

### `nikshbridge adb key`
Send keys by name or Android keycode number. Several keys are sent in order.

Names: `home`, `back`, `recents`, `menu`, `search`, `power`, `sleep`, `wake`,
`notifications`, `call`, `enter`, `del` (Backspace), `tab`, `space`, `esc`, `up`,
`down`, `left`, `right`, `center`, `vol_up`, `vol_down`, `vol_mute`, `play_pause`,
`media_play`, `media_pause`, `stop`, `next`, `prev`, `rewind`, `fast_forward`,
`brightness_up`, `brightness_down`.

| Option | Meaning |
|---|---|
| `KEY…` | One or more key names or numbers. |
| `--longpress` | Long-press the key (one key only). |
| `--display N` | Send to this display. |

```bash
nikshbridge adb -s SERIAL key home
nikshbridge adb -s SERIAL key down down enter
nikshbridge adb -s SERIAL key power --longpress
nikshbridge adb -s SERIAL key 26          # KEYCODE_POWER by number
```

### `nikshbridge adb text`
Type text into the focused field. Options go before the text: an option among
the words (`text hello --display 2`) is refused rather than typed, and `--`
before the text types it exactly as written.

| Option | Meaning |
|---|---|
| `--display N` | Type on this display. |

```bash
nikshbridge adb -s SERIAL text "hello world"
nikshbridge adb -s SERIAL text --display 2 hello
nikshbridge adb -s SERIAL text -- --verbose
nikshbridge adb -s SERIAL key enter
```

### `nikshbridge adb tap`
Tap a point, or the centre of the screen when no point is given.

| Option | Meaning |
|---|---|
| `X Y` | Optional point, in screen pixels. |
| `--display N` | Tap on this display. |

```bash
nikshbridge adb -s SERIAL tap 540 1200
nikshbridge adb -s SERIAL tap
```

### `nikshbridge adb tap-burst`
Tap one point over and over — a soak or stress test. The whole burst runs as one
loop **on the device**, so no tap waits for the PC.

| Argument | Meaning |
|---|---|
| `X Y` | Where to tap, in display pixels. |

| Option | Meaning |
|---|---|
| `--count` | How many taps (default 100). |
| `--rate` | Taps per second, at most. Without it the device goes as fast as it can. |
| `--duration` | With `--rate`: keep tapping for this many seconds instead of counting. |
| `--display` | Display id (a burst to another display always uses `--method input`). |
| `--method` | `auto` (default), `input` (any device) or `events` (`sendevent`, several times faster). |

`events` writes touch events straight to the touchscreen, which is what `auto`
picks when the adb shell may write to it (`nikshbridge adb touch-device` says whether
it may; `adb root` usually makes it writable). Otherwise the burst uses the
device's `input` tool, which works everywhere but starts a JVM per tap — about
ten taps a second. A touchscreen keeps reporting in its own orientation, so on
a turned display (a phone in landscape) `auto` uses `input`, and `events` turns
the point the way Android turns the panel's reports.

The burst keeps going as long as the device reports progress, however slow each
tap is; `--timeout` caps the whole burst.

```bash
nikshbridge adb -s SERIAL tap-burst 540 1200 --count 5000
nikshbridge adb -s SERIAL tap-burst 540 1200 --rate 20 --duration 60
nikshbridge adb -s SERIAL tap-burst 960 360 --count 2000 --display 2 --json
```

### `nikshbridge adb touch-device`
The touchscreen `tap-burst` can write to: its input node, size in event units,
protocol, and whether the adb shell may send events to it. It exits `1` when
no touchscreen is found, with `--json` too (which then prints `null`).
```bash
nikshbridge adb -s SERIAL touch-device
nikshbridge adb -s SERIAL touch-device --json
```

### `nikshbridge adb swipe`
Swipe from one point to another.

| Option | Meaning |
|---|---|
| `X1 Y1 X2 Y2` | Start and end points, in screen pixels. |
| `--ms MS` | Duration (default `200`). |
| `--display N` | Swipe on this display. |

```bash
nikshbridge adb -s SERIAL swipe 500 1500 500 400 --ms 300
```

### `nikshbridge adb scroll`
Scroll the screen with a swipe: `up`, `down`, `left` or `right`.

| Option | Meaning |
|---|---|
| `--display N` | Scroll on this display. |

```bash
nikshbridge adb -s SERIAL scroll down
```

### `nikshbridge adb media`
Control media playback through the active media session (falls back to media
keys): `play-pause`, `play`, `pause`, `next`, `previous`, `stop`,
`fast-forward`, `rewind` or `mute`.
```bash
nikshbridge adb -s SERIAL media play-pause
nikshbridge adb -s SERIAL media next
```

### `nikshbridge adb brightness`
Set the screen brightness live from `0.0` to `1.0`, or read and step the
brightness setting (0–255).

| Option | Meaning |
|---|---|
| `FRACTION` | Live brightness, `0.0` to `1.0`. |
| `--get` | Print the brightness setting. |
| `--level N` | Set the brightness setting, `0`–`255` (turns auto-brightness off). |
| `--step N` | Change the setting by N, for example `20` or `-20`. |

```bash
nikshbridge adb -s SERIAL brightness 0.6
nikshbridge adb -s SERIAL brightness --get
nikshbridge adb -s SERIAL brightness --step -20
```

### `nikshbridge adb notifications`
Pull the notification shade down (`expand`) or close it (`collapse`).
```bash
nikshbridge adb -s SERIAL notifications expand
```

---

## Connectivity

### `nikshbridge adb wifi`
Turn Wi-Fi `on` or `off`.
```bash
nikshbridge adb -s SERIAL wifi on
```

### `nikshbridge adb bluetooth`
Turn Bluetooth `on` or `off`.
```bash
nikshbridge adb -s SERIAL bluetooth off
```

### `nikshbridge adb airplane`
Turn airplane mode `on` or `off`.
```bash
nikshbridge adb -s SERIAL airplane on
```

### `nikshbridge adb hotspot`
Turn the mobile hotspot `on` or `off`. Best effort: when adb isn't allowed to
toggle it, NikShBridge opens the tethering settings instead.
```bash
nikshbridge adb -s SERIAL hotspot on
```

### `nikshbridge adb mobile-data`
Turn mobile data `on` or `off`.
```bash
nikshbridge adb -s SERIAL mobile-data off
```

---

## Open apps and the web

### `nikshbridge adb settings`
Open the Settings app.
```bash
nikshbridge adb -s SERIAL settings
```

### `nikshbridge adb open`
Open a URL or link with the app that handles it (a VIEW intent). The shortcuts
`browser`, `youtube`, `maps`, `spotify` and `play-store` open those sites.
```bash
nikshbridge adb -s SERIAL open https://maps.google.com
nikshbridge adb -s SERIAL open youtube
```

### `nikshbridge adb search`
Search the web in the browser. As for [`text`](#nikshbridge-adb-text), options go
before the query, and `--` sends it exactly as written.
```bash
nikshbridge adb -s SERIAL search "nearest charger"
```

### `nikshbridge adb camera`
Open the camera app.
```bash
nikshbridge adb -s SERIAL camera
```

### `nikshbridge adb gallery`
Open the gallery / photos app.
```bash
nikshbridge adb -s SERIAL gallery
```

### `nikshbridge adb calculator`
Open the calculator app.
```bash
nikshbridge adb -s SERIAL calculator
```

---

## Device status

### `nikshbridge adb battery`
Battery details (`dumpsys battery`). With `--json`: level, temperature, status and
the other fields as numbers and booleans.
```bash
nikshbridge adb -s SERIAL battery
nikshbridge adb -s SERIAL battery --json
```

### `nikshbridge adb health`
A one-shot health snapshot: battery, temperature, memory, CPU and uptime.

| Option | Meaning |
|---|---|
| `--full` | The detailed report, with the raw system dumps. |
| `-o`, `--output FILE` | Save the `--full` report to a file (only with `--full`). |
| `--json` | The snapshot as data, or with `--full` the report as `{"ok": true, "report": "…"}` (or `{"ok": true, "path": "…"}` with `-o`). |

```bash
nikshbridge adb -s SERIAL health
nikshbridge adb -s SERIAL health --full -o health.txt
nikshbridge adb -s SERIAL health --full --json
```

### `nikshbridge adb build-info`
Build and version properties.

| Option | Meaning |
|---|---|
| `--full` | The detailed report, with every property. |
| `-o`, `--output FILE` | Save the `--full` report to a file (only with `--full`). |
| `--json` | The properties as data, or with `--full` the report as `{"ok": true, "report": "…"}` (or `{"ok": true, "path": "…"}` with `-o`). |

```bash
nikshbridge adb -s SERIAL build-info
nikshbridge adb -s SERIAL build-info --full -o build.txt
```

### `nikshbridge adb getprop`
One Android property, or all of them.
```bash
nikshbridge adb -s SERIAL getprop ro.build.fingerprint
nikshbridge adb -s SERIAL getprop --json
```

---

## Phone and messages

### `nikshbridge adb dial`
Open the dialler with a number filled in (it does not call).
```bash
nikshbridge adb -s SERIAL dial 1800123456
```

### `nikshbridge adb call`
Place a call.
```bash
nikshbridge adb -s SERIAL call 1800123456
```

### `nikshbridge adb answer`
Answer a ringing call.
```bash
nikshbridge adb -s SERIAL answer
```

### `nikshbridge adb end-call`
Hang up or reject the current call.
```bash
nikshbridge adb -s SERIAL end-call
```

### `nikshbridge adb call-state`
The call state: `idle`, `ringing` or `in call` (every SIM counts), or `unknown`
when the device answers without one (it has no telephony). A device that could
not be asked is an error (exit `1`), not `unknown`.
```bash
nikshbridge adb -s SERIAL call-state
```

### `nikshbridge adb call-log`
Recent calls.

| Option | Meaning |
|---|---|
| `--limit N` | How many (default `20`). |

```bash
nikshbridge adb -s SERIAL call-log --limit 50
```

### `nikshbridge adb sms`
Recent SMS messages.

| Option | Meaning |
|---|---|
| `--limit N` | How many (default `20`). |

```bash
nikshbridge adb -s SERIAL sms --limit 10 --json
```

### `nikshbridge adb send-sms`
Open the Messages app with a draft to a number; you press Send on the device.
As for [`text`](#nikshbridge-adb-text), options go before the message, and `--` sends
it exactly as written.
```bash
nikshbridge adb -s SERIAL send-sms 1800123456 "on my way"
```

### `nikshbridge adb phone-support`
What the device has for calls and messages, found without calling anyone:
telephony, the app handling the dialler, calls and SMS (`none` when no app
does), and any phone-like apps such as a customised head unit's own Bluetooth
phone app.
```bash
nikshbridge adb -s SERIAL phone-support
nikshbridge adb -s SERIAL phone-support --json
```

---

## Root and system

For rooted and engineering builds.

### `nikshbridge adb root`
Restart adbd as root.
```bash
nikshbridge adb -s SERIAL root
```

### `nikshbridge adb unroot`
Restart adbd without root.
```bash
nikshbridge adb -s SERIAL unroot
```

### `nikshbridge adb remount`
`adb remount` the system partitions read-write.
```bash
nikshbridge adb -s SERIAL remount
```

### `nikshbridge adb access`
Show what decides whether protected files can be changed: whether adbd runs as
root, whether the build allows `adb root` (debuggable, build type), the
dm-verity mode and the bootloader lock state.
```bash
nikshbridge adb -s SERIAL access
nikshbridge adb -s SERIAL access --json
```

### `nikshbridge adb make-writable`
Prepare the device so files under `/system`, `/vendor` and the other system
partitions can be changed: `adb root`, optionally `adb disable-verity`, then
`adb remount`. It reboots when a step needs it (disable-verity always does;
remount does on Android 10 and later when it first sets up overlayfs), waits for
the boot and runs root and remount again.

| Option | Meaning |
|---|---|
| `--no-root` | Skip `adb root`. |
| `--disable-verity` | Also run `adb disable-verity` (reboots the device). |
| `--no-remount` | Skip `adb remount`. |
| `--no-reboot` | Never reboot; say when a reboot is still needed. |
| `--boot-timeout` | Seconds to wait for each reboot (default 180). |

```bash
nikshbridge adb -s SERIAL make-writable
nikshbridge adb -s SERIAL make-writable --disable-verity
```

### `nikshbridge adb mount-rw`
Remount a partition read-write (`mount -o remount,rw`), `/` by default. Pass
`/system` or `/vendor` on devices that need it.
```bash
nikshbridge adb -s SERIAL mount-rw
nikshbridge adb -s SERIAL mount-rw /vendor
```

### `nikshbridge adb disable-verity`
`adb disable-verity`. It takes effect after a reboot.

| Option | Meaning |
|---|---|
| `--reboot` | Sync and reboot straight away to apply it. |

```bash
nikshbridge adb -s SERIAL disable-verity --reboot
```

### `nikshbridge adb enable-verity`
`adb enable-verity`. It takes effect after a reboot.

| Option | Meaning |
|---|---|
| `--reboot` | Sync and reboot straight away to apply it. |

```bash
nikshbridge adb -s SERIAL enable-verity --reboot
```

### `nikshbridge adb reboot`
Reboot the device, optionally into `recovery`, `bootloader`, `fastboot` or
`sideload`. Many head units have no on-screen recovery UI, so use those modes
with care.

| Option | Meaning |
|---|---|
| `--wait` | After a normal reboot, wait until Android has finished booting. |
| `--wait-timeout SECONDS` | How long `--wait` waits (default `180`). |

```bash
nikshbridge adb -s SERIAL reboot --wait
nikshbridge adb -s SERIAL reboot recovery
```

---

## Port forwarding

### `nikshbridge adb forward`
`adb forward LOCAL REMOTE`. It stays active until you press Ctrl+C, which removes
it; `--no-wait` leaves it in place and exits. With `--json` the "active" notice
goes to stderr and the one document is printed once the rule is removed.

| Option | Meaning |
|---|---|
| `LOCAL REMOTE` | The PC-side and device-side specs, for example `tcp:8080 tcp:8080`. |
| `--no-wait` | Add the rule and exit, leaving it active. |
| `--list` | List this device's forward rules. |
| `--remove SPEC` | Remove one rule by its PC-side spec. |
| `--remove-all` | Remove this device's forward rules. |

```bash
nikshbridge adb -s SERIAL forward tcp:8080 tcp:8080
nikshbridge adb -s SERIAL forward tcp:9222 localabstract:chrome_devtools_remote --no-wait
nikshbridge adb -s SERIAL forward --list
nikshbridge adb -s SERIAL forward --remove tcp:9222
```

### `nikshbridge adb reverse`
`adb reverse REMOTE LOCAL`. It stays active until you press Ctrl+C, which removes
it; `--no-wait` leaves it in place and exits. `--json` works as for `forward`.

| Option | Meaning |
|---|---|
| `REMOTE LOCAL` | The device-side and PC-side specs, for example `tcp:3000 tcp:3000`. |
| `--no-wait` | Add the rule and exit, leaving it active. |
| `--list` | List this device's reverse rules. |
| `--remove SPEC` | Remove one rule by its device-side spec. |
| `--remove-all` | Remove this device's reverse rules. |

```bash
nikshbridge adb -s SERIAL reverse tcp:3000 tcp:3000
nikshbridge adb -s SERIAL reverse --remove-all
```

---

## Sharing devices with other PCs

### `nikshbridge adb serve`
Share this PC's adb server on the network so other machines can drive its
devices (`--adb-host` on their side). Opens the firewall ports, which needs
Administrator; what it could not do is reported on stderr and exits `1`. The
adb server has no password, so the firewall rules cover Domain and Private
networks only.

`serve` never downloads adb by itself: the startup task runs it as SYSTEM, where
a download would put a second adb in another profile and bind port 5037 with it.
Run `nikshbridge adb fetch-tools` (or set `NIKSHBRIDGE_ADB`) if adb is missing there. The
startup task and the login launcher run the same adb the server was started
with (`--adb-path`, or the one NikShBridge finds), so they never replace it with
another version. The startup task runs as SYSTEM, so an adb that accounts
without administrator rights could change (the downloaded one in
`~/.nikshbridge/tools`) is copied to `%ProgramFiles%\NikShBridge\adb`, where only
administrators can change it, and the task runs that copy; `--startup-task`
warns when the Python it runs can be changed without administrator rights.

| Option | Meaning |
|---|---|
| `--port PORT` | adb server port (default: `--adb-port`, which is `5037` unless given). |
| `--startup-task` | Keep sharing across reboots with a headless SYSTEM startup task. |
| `--install-startup` | Start sharing at login instead. |
| `--uninstall-startup` | Remove the auto-start again: the login launcher and the startup task. Removing the task needs Administrator; when it is still installed the command says so and exits `1`. |
| `--status` | Report whether the adb server is shared. |
| `--stop` | Stop sharing and go back to a local-only adb server. |
| `--json` | Print `{"ok": …, "port": …, "messages": [...]}` (and `"errors"` for a step that failed), or with `--status` `{"port": …, "shared": …}`. |

```bash
nikshbridge adb serve
nikshbridge adb serve --startup-task
nikshbridge adb serve --status
nikshbridge adb serve --stop
```

### `nikshbridge adb deploy-serve`
Set up `nikshbridge adb serve` on remote Windows PCs from your machine, over WinRM
(NTLM). Needs `pip install "nikshbridge[adb]"`; each target needs WinRM enabled
(`Enable-PSRemoting -Force`), Python installed for all users and an admin account. A
target that cannot download NikShBridge gets the copy of your PC over the same connection.
A target without adb gets it downloaded first, and what `serve` warns about there is
passed on. A target whose WinRM port does not answer is reported after five seconds.

| Option | Meaning |
|---|---|
| `HOST…` | One or more remote machines. |
| `-u`, `--user USER` | Admin account, for example `DOMAIN\user`. |
| `--password-stdin` | Read the password from standard input. |
| `-p`, `--password PASSWORD` | The password (asked for when omitted). |
| `--port PORT` | adb server port on the targets (default `5037`). |
| `--ssl` | WinRM over HTTPS. |
| `--winrm-port PORT` | WinRM port (default `5985`, or `5986` with `--ssl`). |
| `--no-update` | Don't upgrade NikShBridge on the targets. |
| `--test` | Only check the WinRM connection. |
| `--json` | Print `{"ok": …, "hosts": [...]}`; the running commentary moves to stderr. |

```bash
nikshbridge adb deploy-serve lab-pc-01 -u "DOMAIN\user" --test
nikshbridge adb deploy-serve lab-pc-01 lab-pc-02 -u "DOMAIN\user" --ssl
```

---

## Other console scripts

| Script | What it does |
|---|---|
| `nikshbridge-gui` | Start the desktop app (on Windows it runs the bundled executable when PySide6 isn't installed, from a copy in `~/.nikshbridge/gui`). |
| `nikshbridge-docs` | Open the documentation website (or the bundled README offline). |
| `nikshbridge-shortcut` | Create Desktop and Start-menu shortcuts (Windows). |

## Shell tab completion

Optional: `pip install argcomplete`, then in bash or zsh:

```bash
eval "$(register-python-argcomplete nikshbridge)"
```

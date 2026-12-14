# NikShBridge: how it is built

One window, one package, four kinds of session: **Console** (PowerShell, cmd), **ADB**, **SSH**, **Serial**. What a session can do
depends on its kind; everything else exists once.

```
 window process                                              other processes
 ┌──────────────────────────────────────────────────┐
 │ gui/     window, tabs, start page, Settings, look│
 │          the one terminal                        │
 │ kinds/   console   adb      ssh        serial    │
 └────────────┬────────┬────────┬───────────┬───────┘
              │        │        └── worker ──┘  one per connection: ssh/engine (Paramiko, pyserial)
              │        └── adb.exe, one per command and shell · scrcpy.exe, one per screen
              └── the shell in a Windows pseudo console (a pty elsewhere)
```

## Decisions

Numbers were measured on 14 December 2026, Windows 11, lowest priority, without a real device.

| # | Decision | Why | Not taken, and why |
|---|---|---|---|
| 1 | **The window starts from Shell Central's window**, with its tests; the ADB pages are added as a kind | The approved layout has its structure already; a session is one widget per kind; 1,300 tests come along | A new window: about 55,000 lines of the old windows to write again. ADB Central's window: twice the size, and it knows only devices |
| 2 | **One terminal: Shell Central's** (a real screen of cells) for every kind | The window never waits more than 38 ms in a flood (the other: 242 ms); vim and top need no second widget; a third of the code | ADB Central's text view: faster in a flood (1.5 s for 60,000 lines, here 7.2 s), but prompt, Tab, line editing and Ctrl+C are imitated. Its time limit per frame is raised when nothing else waits |
| 3 | **Local shells and `adb shell` run in a pseudo console** | The program sees a real console: size, Tab, colours and Ctrl+C are its own | Pipes: everything has to be imitated |
| 4 | **SSH and serial run in a worker process, one per connection** | Proven: starts in 0.46 s, 0.1 ms for a call, 74 MB/s for a file (52 in the window's process), 47 MB of memory; when it is killed the waiting call ends after 4 ms and the window goes on | One worker for all: one hang would take every connection. Threads only: a native crash or a busy engine takes the window |
| 5 | **ADB needs no extra worker**: each adb command, each shell and each screen already is a process of its own, tied to ours by a Windows job | A Python process around adb.exe would cost 47 MB and half a second, and protect from nothing | A worker around the ADB engine |
| 6 | **The engines keep the files of the old tools**, unchanged: `adb/`, `ssh/engine/` | Their changes come in by a script ([UPSTREAM.md](UPSTREAM.md)) | Merging the two engines: no common code to gain, and every later change by hand |
| 7 | **The window talks to an engine through stand-ins** (`worker/wire.py`) | The pages call the same methods as before; a file, a callback or an event may be an argument | A protocol per function: about 200 messages to write and keep |
| 8 | The wheel holds code only; adb and scrcpy are fetched on first use as ADB Central does it, OpenSSH likewise (Microsoft's release, checksum) | The limit of 20 MB; Shell Central's bundled OpenSSH alone is bigger than the rest of it | OpenSSH in the wheel |
| 9 | **Files and Logs: ADB keeps its own pages**, SSH and serial theirs; same names, same look | The ADB file page handles many cases met on real head units; its logs come from logcat, with filters of their own | One joint page for both in the first release: every one of those cases to prove again |

## The worker

`Worker().run(function, *args)` runs a function of this package in the worker. Plain data comes back by value. What has to stay (a connection, an
open file, a shell) stays there and a `Remote` comes back, which is used like the object.

- **Ends with the window:** the window's end of the pipe closes, the worker gets two seconds to close its connections, then it is gone.
- **Crash:** every waiting call raises `WorkerGone`; the session shows "stopped" with its text kept and Shift+R opens it again.
- **Hang:** no call is made on the window's thread (a call from there is an error in the tests and gives up after a second in the program). A worker
  that has been silent is asked for a sign of life and ended after 30 seconds without one. Closing the tab waits three seconds at most on a helper
  thread, then ends that process by its handle, never by name.
- **Not a way in:** the pipes are private to the two processes. The window takes from a worker only answers and calls of the callbacks it has handed
  out: no attribute, no method, no other object. A message holds plain values, errors, and classes of a fixed table that is looked up before
  anything is imported. A worker taken over by a hostile server cannot make the window run code (tests/app/test_worker.py).
- **Passwords** go to the worker through the pipe, never on a command line or in the environment.
- `NIKSHBRIDGE_WORKERS=0` keeps the engines in the window's process (tests, a search for a fault).

## Packages

| Folder | Holds | May import |
|---|---|---|
| `nikshbridge/` | results, paths, safe JSON files | nothing of the others |
| `gui/` | window, look, terminal, start page, Settings, the Files and Logs pages of SSH and serial | the package itself |
| `kinds/` | one file per kind: its session widget, its form in New session, its entry in the list | `gui/`, its own engine |
| `adb/`, `adb/gui/` | ADB engine, and its pages: Files, Logs, Remote, Apps, Phone, Displays | `gui/`, never `ssh/` |
| `ssh/`, `ssh/engine/` | the window's side, and the engine in the worker | `gui/`, never `adb/` |
| `worker/` | the wire and both ends | nothing of the others |
| `embed_client.py`, `embed_qt.py` | NikShBridge inside another program | the package itself |

A test reads the imports and fails when one kind imports another.

`kinds/` is a table. A kind that is not installed is not in it, so the list, New session, Settings and the commands need no question "is ADB here?".

## Parts

`pip install nikshbridge` brings Console and the window's code; `[adb]`, `[ssh]`, `[all]` add the parts. The first start asks which parts to show. A part
that is missing its packages says what to install.

ADB itself needs no Python package; `[adb]` adds pywinrm and keyring for adb servers on other PCs, `[ssh]` adds Paramiko, pyserial, scp, pywinrm and keyring.

## Settings and the two old tools

State lives in `~/.nikshbridge` (`NIKSHBRIDGE_HOME` moves it): `settings.json`, `sessions.json`. The first start offers to take over sessions, quick
commands and settings from `~/.adbcentral` and `~/.shellcentral`. It only reads there; both tools go on working. Saved passwords stay in the
system's store: they are read from the old entry and written to a new one, only after a yes.

## Inside another program

One way in, for Python and for any other language: a process of its own, driven by lines of JSON over standard input and output, with its window
placed in the host's (Shell Central's way; the host goes on when it hangs). `embed_qt.py` is a ready widget for Qt hosts. The old packages become
thin ones that translate their API to this one, once NikShBridge passes their tests.

## Versions

Windows 10 1809 or later (pseudo console), Linux, macOS. Python 3.10 to 3.14, each end tested; PySide6-Essentials 6.5 or later.

## What is not proven yet

- `adb shell` in a pseudo console on a real head unit: needs a device.
- scrcpy's window inside ours with several kinds open at once: needs a device.
- Linux and macOS: only GitHub's checks will show it.

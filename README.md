<div align="center">
  <img src="https://raw.githubusercontent.com/nvnkennedy/nikshbridge/main/nikshbridge/assets/icon.png" width="112" height="112" alt="NikShBridge icon">

  # NikShBridge

  **Native Interface Kit for Shells & Hardware.** One window for the console of this PC, phones and head units over ADB, Linux and QNX
  boards over SSH, and serial ports - a desktop app, commands and a Python library.

  [![PyPI](https://img.shields.io/pypi/v/nikshbridge.svg?label=PyPI)](https://pypi.org/project/nikshbridge/)
  [![Release](https://img.shields.io/github/v/release/nvnkennedy/nikshbridge.svg)](https://github.com/nvnkennedy/nikshbridge/releases/latest)
  [![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
  [![License: GPL v3](https://img.shields.io/badge/license-GPL%20v3-blue.svg)](https://github.com/nvnkennedy/nikshbridge/blob/main/LICENSE)

  **[📦 PyPI](https://pypi.org/project/nikshbridge/) · [🌐 Website](https://nvnkennedy.github.io/nikshbridge/) · [⤓ Download for Windows](https://github.com/nvnkennedy/nikshbridge/releases/latest)**
</div>

---

![Start page: Console, ADB, SSH, Serial](https://raw.githubusercontent.com/nvnkennedy/nikshbridge/main/docs/pictures/start.png)

Open what you need with **New session**. Every session is a tab with the same kind of terminal, and any pages can stand side by side:

![An SSH session and a head unit side by side](https://raw.githubusercontent.com/nvnkennedy/nikshbridge/main/docs/pictures/split.png)

## What it does

| Session | Pages |
|---|---|
| **Console** | PowerShell or cmd on Windows, your shell on Linux and macOS |
| **ADB** | Terminal, Logs (logcat), Files, Remote (the device's screen with scrcpy, keys and controls), Apps, and Phone or Displays, as the device has them |
| **SSH** | Terminal, Files (SFTP), Logs of the target; jump hosts, keys, old ciphers |
| **Serial** | A COM port of this PC, or one of another machine over SSH |

- Saved and pinned sessions of all four kinds are in one list, in folders if you like (right-click › Move to folder, or drag).
- A phone on a cable and on wireless debugging at once is one entry.
- In a device's terminal, `ps -A | findstr word` works as it does after `adb shell` in PowerShell.
- A second start brings the open window to the front.
- Each SSH and serial connection runs in a process of its own. When one crashes or hangs, the window and the other sessions go on.
- Everything is also there as commands and as a Python library.

## Install

Python 3.10 or later:

```
pip install "nikshbridge[all]"
nikshbridge
```

| Install | Brings |
|---|---|
| `nikshbridge` | the window and the console |
| `nikshbridge[adb]` | ADB |
| `nikshbridge[ssh]` | SSH and serial |
| `nikshbridge[all]` | everything |

**Windows without Python:** take `NikShBridge-…-win64.zip` from the [releases](https://github.com/nvnkennedy/nikshbridge/releases), unpack it and start `NikShBridge.exe`. The commands below need the installation with pip.

`adb` and, on Windows, `scrcpy` are fetched from Google and GitHub when they are first needed. On Linux and macOS, install scrcpy yourself.

It is made for Windows 10 (1809) and 11. Linux and macOS run the same code, but have been tried far less.

## The first start

NikShBridge asks which parts to show. **Settings › Parts** changes it later.

**Coming from ADB Central or Shell Central?** The first start offers to take over your saved sessions, quick commands and settings. Saved passwords come along only if you tick that too. Both old tools stay as they are. Later you find it under **Tools › Take over from ADB Central / Shell Central…**

## Keys

| Keys | Do |
|---|---|
| Ctrl+T | new session |
| Ctrl+Tab, Ctrl+Shift+Tab | next tab, tab before |
| Ctrl+B | show or hide the list of sessions |
| F11 | work area only |
| Ctrl+Shift+C, Ctrl+Shift+V | copy, paste |
| Ctrl+Plus, Ctrl+Minus, Ctrl+0 | text size |
| Shift+R | connect again, once a session has ended |

In a terminal, plain Ctrl keys belong to the shell. Add Shift there: Ctrl+Shift+T, Ctrl+Shift+W, Ctrl+Shift+B.

## Commands

```
nikshbridge adb devices
nikshbridge adb -s SERIAL shell getprop ro.product.model
nikshbridge adb -s SERIAL screenshot screen.png

nikshbridge ssh run --host 10.0.0.5 --user root --password uname -a
nikshbridge ssh pull --host 10.0.0.5 --user root /var/log/messages .
nikshbridge ssh serial-monitor --port COM5 --baud 115200
```

All of them: [ADB](https://github.com/nvnkennedy/nikshbridge/blob/main/docs/COMMANDS_ADB.md) · [SSH and serial](https://github.com/nvnkennedy/nikshbridge/blob/main/docs/COMMANDS_SSH.md)

## Python

```python
from nikshbridge.adb import ADBConfig, ADBHandler

with ADBHandler(ADBConfig(serial="SERIAL")) as device:
    print(device.shell("getprop ro.product.model").stdout)
```

```python
from nikshbridge.ssh.engine import SSHConfig, SSHHandler

with SSHHandler(SSHConfig(host="10.0.0.5", username="root", password="…")) as board:
    print(board.run("uname -a").stdout)
```

More in [examples](https://github.com/nvnkennedy/nikshbridge/tree/main/examples).

## Inside your own program

The whole window can live inside another application: a ready widget for Qt programs in Python, or lines of JSON for everything else (C#, C++, Electron, Java …). See [HOSTS.md](https://github.com/nvnkennedy/nikshbridge/blob/main/docs/HOSTS.md).

## Your data

- Sessions and settings are in `~/.nikshbridge`. The variable `NIKSHBRIDGE_HOME` names another folder. Scripts written for Shell
  Central keep working: `SHELLCENTRAL_PASSWORD` and `SHELLCENTRAL_JUMP_PASSWORD` count where NikShBridge's name is not set.
- Passwords are kept only in the password store of your system, for example the Windows Credential Manager.

## Work on it

```
python -m pip install -e ".[all,test]"
python tools/guard.py install
python tools/run_tests.py
```

The tests use a made-up adb and a made-up SSH server. They never touch your settings, saved passwords or an attached phone. How it is built: [DESIGN.md](https://github.com/nvnkennedy/nikshbridge/blob/main/docs/DESIGN.md). How changes of ADB Central and Shell Central get here: [UPSTREAM.md](https://github.com/nvnkennedy/nikshbridge/blob/main/docs/UPSTREAM.md).

Created by Naveen Daniel Kennedy — Test Automation Lead & Architect, Automotive Infotainment. GPL-3.0-only.

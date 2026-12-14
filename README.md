# NikShBridge

**Native Interface Kit for Shells & Hardware**: one window for the console of this PC, phones and head units over ADB, Linux and QNX boards over SSH, and serial ports.

One **New session** asks what to open. Console, ADB, SSH and Serial sessions are tabs side by side, with the same terminal, the same shortcuts and one list of saved sessions.

NikShBridge is being built and has no release yet.

| Read | For |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | how it is built, and why |
| [docs/UPSTREAM.md](docs/UPSTREAM.md) | how changes of ADB Central and Shell Central get here |

## Work on it

```
python -m pip install -e ".[all,test]"
python tools/guard.py install
python tools/run_tests.py
python -m nikshbridge
```

The tests use a made-up adb and a made-up SSH server. They never touch your settings, saved passwords or an attached phone.

Created by Naveen Daniel Kennedy — Test Automation Lead & Architect, Automotive Infotainment. GPL-3.0-only.

# Changes

## 1.4.0 (23.12.2026)

- Sizes are counted in 1024s, as Windows Explorer and `ls -lh` count (1 MB = 1,048,576 bytes): a file of 501,234,567 bytes
  is 478.0 MB here, where a phone or a web page, counting in 1000s, says 501 MB. The Size column of the Files lists (device,
  remote and PC) and of the Transfers panels says so once, in its header's tooltip. A size of 1 KB and more has its exact
  bytes in its tooltip ("501,234,567 bytes"), also on a "saved" card and a pane's "2 selected (1.4 MB)" (PC and device); under 1 KB the
  size is written in bytes ("15 B") and has no tooltip. A link's row says its size is the link's own, not the file it points to.
- What a finished copy tells gives the exact bytes after the size: the line when it is done, its card, the Transfers report,
  a saved file's card and the result of `nikshbridge adb push` / `pull` and `nikshbridge ssh push` / `pull` - "478.0 MB ·
  501,234,567 bytes", or only "15 bytes" under 1 KB. Progress while a copy runs shows the size alone (a device copy's line
  "1.2 GB of 2.9 GB" has the bytes in its tooltip). The same goes for a terminal's history size in Copy all, the OpenSSH
  package sent over WinRM, and an upload a target has no room for (the file's size with its bytes, the free space as `df`
  counts it, in whole KB). Every size and speed is written the same way ("8.2 MB/s"), so the lists, the Transfers panels
  and the command line give the same number; `nikshbridge.results` has `exact_bytes`, `size_text`, `size_and_bytes`,
  `size_tip` and `SIZE_COUNTING` for a host program that shows sizes too.
- A device folder queued for a copy showed the space it takes on the device's disk (`du`, whole 4 KB blocks: a folder of small
  files read much larger than it is) until the copy started. Its size is now the sum of its files' sizes, as Windows Explorer
  adds a folder up; links count as what they point to, as `adb pull` copies them. A folder whose files can't all be added up
  (a link loop, a folder the device may not read) says so: its size keeps its "~", its tooltip says why, and the estimate
  follows links (`du -skL`, else `du -sk`); a copy's own total is then unknown rather than a part of the sum, and a push's
  progress counts what could be read.
- A size measured while a copy waits never holds the copy back: the bytes count on past it (the copy stands at 99 % until its
  own total comes), and the percent then follows the copy's own total.
- Not yet tried on a head unit: the folder measuring has tests against simulated devices and a real shell, and was not yet seen
  working on a real head unit (`find -L … -exec stat -L -c %s {} +` on its toybox or busybox, and the "~" fallback to
  `du -skL` or `du -sk` where that does not answer). BusyBox's `find -L` has no check for a link loop: such a folder is
  measured until the time limit (120 s) and then shows no size until the copy gives it.

## 1.3.1 (22.12.2026)

- The window keeps answering when a copy ends with a program: after a 485 MB setup `.exe` was downloaded from a head unit, the
  window stood still for 9 s ("not responding") until the copy was done. The local pane asked Windows for the new file's own
  icon on the window's thread, and Windows opens the file for it - which Windows Defender holds until it has scanned a program
  just written. Those pictures (programs, icons, folders) are now looked up on the shell's thread, as the remote pane's are;
  the row shows the plain icon until its own is in.

## 1.3.0 (21.12.2026)

- After a device came back, its terminal shows "connection lost" and "reconnected" right above the new prompt again, as ADB
  Central does: on Windows the new console's clean screen took them into the scrollback with the old screen, and the prompt
  stood alone at the top ("I have to scroll up to see reconnect"). Now the old screen goes into the scrollback without them, and
  the device prints them at the top of its screen; each line is there once.
- The terminal's rules are ADB Central's: four lines each side ("──── reconnected 10:55:53 · was away 0:29 ────"), no longer
  drawn to the terminal's edge.
- Play / pause, Next and Previous reach the app on a car (Android Automotive): they went by the shell's own media-session
  command, which reached nothing there ("not confirmed" for the car's YouTube). On a car the key now goes as the steering wheel
  sends it, through the car service (`cmd car_service inject-key`); a way the device refuses is followed by the next, still one
  key.
- A media key is said as done only when the app it went to changed: a change anywhere else (another app's or a radio's state)
  said "Play / pause → YouTube" while YouTube had not paused.
- A card says all it has to say ("toast popup are truncated for device controls"): no more cut after 8 lines, its detail after
  3, an error after 14, or a saved file's name in the middle; only what would not fit the window's height is shortened. A card
  over the device's screen keeps its hole when the screen is placed again (every half second: the part over the screen was
  gone); on a narrow window a card is never wider than the window; the screen's "saved" cards and short notices are the
  window's own cards (they came as cards of their own, over the window's).
- The shield beside "Device · … folders, … files" in Files is a button now ("this root enabling button does not work"): a
  click offers adb root / adb unroot (the one in force ticked) and Make files writable…; a build that does not allow adb root
  says "This build does not allow adb root (ro.debuggable is not 1)". adb root and unroot say "[WARNING] … adbd did not come
  back as root within 20 s" where they said OK while adbd had not come back as asked, and a device over Wi-Fi is connected
  again every 2 s while they wait.
- The App store tile (it was "Play Store") opens the Play Store, else an app that opens market:// links, else one whose package
  says it is an app store ("App Manager": appmanager, app_manager, appstore, appmarket, appcenter, …), and never a web page:
  on a head unit without the Play Store it started any app whose name held "play" (a display or a media player screen).
  Browser, YouTube, Spotify and Maps open their own app, else the web in the device's browser, named by its package (never a
  link any app could take). A device with nothing for a tile is asked about once ("Choose the app store on <model>"); the
  answer is kept per device model, and a right-click on the tile changes or forgets it.
- Shortcuts of your own in Apps & web: Add, then Edit… and Remove by right-click; each opens an app (picked from the device's
  apps, or a package or package/activity) or a web address, on every device.
- Quick settings: Wi-Fi's Connect joins a known network with one click (Add a network… keeps its name in the settings and its
  password in the Windows Credential Manager, "NikShBridge/Wi-Fi/<name>"; the password reaches the device on adb's input,
  never on a command line or in the log; a network kept with a password is never joined as an open one when the Credential
  Manager can't give it). Bluetooth's Connect switches it on and opens its page, the paired devices named. The
  hotspot is the device's own, as set up on it: a made-up network with its password on the command line is gone.
- adb root, unroot and remount over Wi-Fi: adb printed "restarting adbd as root", then timed out waiting for the device (a
  device on the network does not come back by itself) and exited 1, and NikShBridge said "[ERROR] adb root" while adbd ran as
  root. A restart is taken as one now, the device is connected again at once and every 2 s until adbd answers as asked (20 s
  at most; a link adb still keeps as offline is dropped once and made again), and a build that refuses root is an error
  still. `nikshbridge adb root` / `unroot` exit with 1 ("ok": false with --json) when adbd did not come back as asked.
- A device command may be typed as "adb root" or "root", "adb devices" or "devices", "adb shell cmd wifi status" or "cmd wifi
  status", in the quick commands, Run on all devices and at the device prompt: "adb shell X" runs X, an adb command runs as
  adb -s SERIAL … on this PC (adb root / unroot / remount / reboot the device page's own ways: "adb reboot bootloader",
  "recovery", "fastboot" are asked about and the risky ones warned about), never "adb shell devices"; a
  typed -s names the device. The quick commands' editor and Run on all devices say what runs ("Runs: adb -s SERIAL shell …");
  "adb root" typed at the device prompt still goes to the device, and a card offers to run it on this PC. What is kept stays
  as typed.
- "↓ Latest" in every log and terminal (the log, the Logs tab, Logcat, and the device's, SSH, serial and local terminals; in
  the device's terminal in the place of "Follow output"): at the bottom a view follows its newest line; scrolled up it stays
  where you read while lines keep coming, also while a full log drops its oldest lines, and "↓ Latest (+N)" brings it back; a
  terminal made taller that is back at its newest line follows again.
- A serial port that is not there (an adapter unplugged, a board that is off, a new COM number) is said so: "COM13 is not on
  this PC: plug in the adapter (or switch on the board), or it has another number now - serial ports here now: COM3, COM14;
  then open the session again". It was "in use by another program - NikShBridge cannot see which", with the question about
  the program holding it: the open's own words ("could not open port") were taken for a port in use. The engine's own answer
  decides now (in use, missing, or another error, shown as it is), also by Windows' error number. As Shell Central 1.7.0.

## 1.2.1 (21.12.2026)

- A device's terminal shows the new prompt right under "reconnected" again: when a device came back (Wi-Fi dropped and
  returned), the old screen went into the scrollback with every row its clean screen had erased, a screen height of empty
  lines between the two. Clear did the same in every terminal: the erased rows under the prompt went into the scrollback.
  Only rows that show something go there now; an empty line inside the output stays.
- A window closed within half a second of starting, on a PC without adb, no longer asks "Install adb and scrcpy now?": the
  question came all the same, and the window, deleted while it waited, ended the program.
- A serial port held by a program that does not close when asked no longer loops: "Close MoTTY and connect" asked nothing
  (MoTTY, MobaXterm's terminal, has no window of its own), and 10 s later the port was tried again, and the same question came
  back with no reason. Now the reason is said: "MoTTY has no window that NikShBridge can close: It runs inside MobaXterm
  (MobaXterm.exe · PID n): close COM13 there", or "MoTTY did not close in 10 s" (it may be asking something in its own
  window). That window, or the program it runs in, comes to the front. The question then offers "End MoTTY (PID n)": that
  one program at once, as Task Manager does, by its number and only while it is still the program found (its start time).
  Nothing is tried again by itself.

## 1.2.0 (21.12.2026)

What ADB Central and Shell Central had and 1.0.0 and 1.1.0 did not, and what was found in 1.1.0.

- A device's screen shows in its Remote page again instead of staying black: embedding it made the window's other parts native
  windows of their own, and the work area's lay over the screen (in 1.0.0 already; ADB Central never had it).
- New session › ADB lists the connected devices again (it stopped at the first one: a device's entry has had a fifth field since
  a phone on cable and Wi-Fi is one entry).
- A title bar that turns dark or light with the theme is drawn anew at once: its text could stay unreadable until the window was
  brought to the front again.
- The version is at the bottom of the window again (a click shows About).
- The 'adb & scrcpy' window, opened from Settings, comes up in front and can be used (it waited behind Settings).
- A device's terminal opens with the welcome block, as SSH, serial and local terminals do: NikShBridge and its version, the
  session, the device, its Android, its serial or address. On Windows the device prints it after its console's clean screen, so
  it is on the screen above the prompt (written before, it went into the scrollback); it is made when the first prompt comes,
  with the device's model and Android known by then.
- New session › ADB lists every device in sight, as ADB Central's "Devices on this PC": each with its state, a click picks one,
  a double click opens it.
- Title bars: Qt makes each window with the theme's title bar before it is on screen, a theme switch changes the open ones at
  once, and a window that comes up behind another program has its title drawn again (its text stayed unreadable until it was
  activated).
- The version and devices chips give way in a narrow window (shortened, then empty): with them the window could not get
  narrower than about 670 px, and the Sessions panel never folded.
- A device's log page is called "Logcat" again ("Logs" in a host's request, and the Logs shortcut, still find it).
- Back from ADB Central: a devices chip at the bottom ("2 devices online", "1 of 2 online" with who is not ready; a click
  shows the list); the ADB chip opens the server's menu (a new ADB session, sharing this PC's devices, restarting the
  server, adb and scrcpy); without adb NikShBridge installs it at once, or asks "Install adb and scrcpy now?" where it
  fetches nothing by itself; About names the third-party notices, which are shipped again.
- Back from ADB Central: a folder can be renamed (its sessions go along); "A saved session that is open" can open a
  terminal in the open tab; Silent is remembered, on at first, and keeps the cards away only while the log shows.
- `nikshbridge ssh docs` without a browser opens the README the installed package carries (it looked for a file that is not there).
- Scripts written for Shell Central work again: `SHELLCENTRAL_PASSWORD` and `SHELLCENTRAL_JUMP_PASSWORD` count where NikShBridge's
  name is not set (`SHELLCENTRAL_HOME` still only says where Shell Central's sessions are taken over from).
- The bar offering to set up an SSH server says that Microsoft's OpenSSH is downloaded the first time (it said "no download needed").
- docs/HOSTS.md names the menus there are (File, View, Device, Session, Tools, Help), and `"menu:Session/Copy"` as the example.
- A host program holds what it needs for a while (it did so by patching Shell Central inside its own process): `hold_ssh` (SSH
  waits while a unit is flashed: no input, no reconnect, no new SSH session; afterwards they connect again), `reserve_ports`
  (serial ports of this PC let go and kept closed, a new session on one refused), `watch_only` (while a test runs: no typing, no
  closing, no new session) and `asleep` (targets known to be off: their SSH sessions wait quietly, no tries, no cards). An open
  request refused meanwhile is answered with `"type": "Refused"` and the reason. See docs/HOSTS.md.
- A host program runs commands on a device again, as ADB Central's host API let it: `run` works on an ADB session (`adb shell`,
  never in its terminal), and the new `device` taps, swipes, presses keys, types, copies files, installs, reboots and takes
  screenshots (feature `device_commands`, `device()` in the Python client; see docs/HOSTS.md).
- A device's terminal has ADB Central's Follow output, Copy and Restart ADB on its row again: Follow output on keeps the view at the
  latest output (a click goes to the end, as Latest did), off keeps it still to read back while a command runs.
- The Device menu has Mirror (scrcpy) and Screenshot for the device in front again, as ADB Central's had (they were in each device's
  More only).

## 1.1.0 (20.12.2026)

It joins ADB Central up to 1.7.0.

- A device opened after another program updated the adb NikShBridge shares no longer holds the window: the window keeps the copy it
  knows, and the new one is read on a thread of its own (it ran the new executable, whose first start takes seconds on Windows).
- With the ADB part on, adb's server starts as NikShBridge starts, and the code of a device's tab is loaded a moment after the window
  shows: devices are found sooner, and the first one opens without a pause.
- The adb server NikShBridge started ends when it closes, as its scrcpy windows do (Settings › ADB › "Keep the adb server running for
  the next start" brings the old way back; a server another program started is never ended). A program holding NikShBridge keeps
  it for itself with `NIKSHBRIDGE_KEEP_ADB_SERVER=1`, without changing the user's setting; see docs/HOSTS.md.
- The README names the PyPI page, the website and the Windows download.

## 1.0.0 (20.12.2026)

The first release: one window for the console of this PC, phones and head units over ADB, Linux and QNX boards over SSH, and serial
ports. It joins ADB Central (up to 1.6.3) and Shell Central (up to 1.5.4), with their fixes.

- Sessions: Console, ADB, SSH and Serial as tabs with the same terminal; pages side by side; saved and pinned sessions in one list,
  in folders (one level); a phone on cable and Wi-Fi is one entry.
- Terminals: what is typed while a session opens goes to it in order, and Ctrl+C drops it; nothing typed while a connection is lost is
  sent later; a key held down elsewhere does not repeat into a terminal that just opened; `findstr` in a device's terminal.
- Connections: one line per state with its time (lost, reconnected and how long it was away, closed); Shift+R reconnects; an ADB
  session waits for its device for as long as it is open; a quiet SSH link is found when typing gets no answer.
- A COM port that another program holds: that program is named, and it is asked to close only when you click.
- The window: one window (a second start brings it forward); in a narrow window the list of sessions lies over the page; the taskbar
  icon follows Windows' light or dark taskbar; a quiet note at the start when a newer version is out (Settings › Startup).
- Inside another program: the window can live in a host program, which can pause the ADB part (adb and scrcpy are let go and taken
  back), tell a target's SSH sessions to connect again for a while after it powered the target off and on, and asks
  before a session is closed; it tells twin sessions apart ("name (2)") and hears what still runs in each - copies,
  a device's recording, a program a local shell started - and when that changes; see docs/HOSTS.md.
- Files over SSH: an upload the target refuses is explained (a read-only mount, no room, no rights) without writing anything there,
  and an upload never replaces a file that came to its name meanwhile.
- A Mac whose own name never resolves no longer holds up the window's end (asking whether adb's server is shared).

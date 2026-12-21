/* Recorded from NikShBridge 1.3.0 by scripts/site/record_runs.py. Not written by hand. */
window.nikbRuns = {
 "pip": "Successfully installed PySide6-Essentials-6.12.1 backports.tarfile-1.2.0 bcrypt-5.1.0 certifi-2026.11.20 cffi-2.1.1 charset_normalizer-3.5.3 cryptography-51.0.1 idna-3.22 importlib_metadata-10.2.0 invoke-3.0.3 jaraco.classes-3.4.0 jaraco.context-6.1.2 jaraco.functools-4.6.0 keyring-25.7.0 lazy-importer-0.1.0 more-itertools-11.2.1 nikshbridge-1.3.0 paramiko-5.1.0 pycparser-3.12 pynacl-1.6.2 pyserial-3.5 pyspnego-0.13.0 pyte-0.8.2 pywin32-ctypes-0.2.3 pywinrm-0.5.0 requests-2.34.2 requests-ntlm-1.3.0 scp-0.16.2 shiboken6-6.12.1 sspilib-0.6.0 urllib3-2.8.1 wcwidth-0.9.6 xmltodict-1.1.1 zipp-4.1.2",
 "real": {
  "adb doctor": {
   "cmd": "nikshbridge adb doctor",
   "code": 0,
   "err": "",
   "out": "adb      : Android Debug Bridge version 1.0.41\n           C:\\Users\\you\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe\\platform-tools\\adb.exe\nscrcpy   : found at C:\\Users\\you\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Genymobile.scrcpy_Microsoft.Winget.Source_8wekyb3d8bbwe\\scrcpy-win64-v5.0.1\\scrcpy.exe\nserver   : port 5037, adb 37.0.3, protocol 41\n           C:\\Users\\you\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe\\platform-tools\\adb.exe\nNikShBridge: 1.3.0\n           C:\\Users\\you\\venv\\Lib\\site-packages\\nikshbridge\\adb"
  },
  "adb targets": {
   "cmd": "nikshbridge adb targets list",
   "code": 0,
   "err": "",
   "out": "No saved targets. Add one with: nikshbridge adb targets add NAME usb SERIAL"
  },
  "adb version": {
   "cmd": "nikshbridge adb version",
   "code": 0,
   "err": "",
   "out": "nikshbridge 1.3.0     C:\\Users\\you\\venv\\Lib\\site-packages\\nikshbridge\\adb\nadb      37.0.3    C:\\Users\\you\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe\\platform-tools\\adb.exe   (winget)\nscrcpy   5.0.1     C:\\Users\\you\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Genymobile.scrcpy_Microsoft.Winget.Source_8wekyb3d8bbwe\\scrcpy-win64-v5.0.1\\scrcpy.exe   (winget)"
  },
  "help": {
   "cmd": "nikshbridge --help",
   "code": 0,
   "err": "",
   "out": "``nikshbridge``: the window, and the commands of its parts.\n\n    nikshbridge                 open the window\n    nikshbridge ssh ...         SSH, files, serial (nikshbridge ssh --help)\n    nikshbridge adb ...         phones and head units (nikshbridge adb --help)"
  },
  "nocommand": {
   "cmd": "nikshbridge devices",
   "code": 2,
   "err": "nikshbridge: there is no command 'devices'. Did you mean: nikshbridge adb devices?\nnikshbridge --help says what there is.",
   "out": ""
  },
  "ssh check-update": {
   "cmd": "nikshbridge ssh check-update",
   "code": 0,
   "err": "",
   "out": "nikshbridge 1.3.0 is the latest version."
  },
  "ssh run": {
   "cmd": "nikshbridge ssh run uname -a",
   "code": 2,
   "err": "ERROR: no target: give --host (or --session NAME).",
   "out": ""
  },
  "ssh sessions": {
   "cmd": "nikshbridge ssh sessions",
   "code": 0,
   "err": "No saved sessions. Create one in the GUI (nikshbridge).",
   "out": ""
  },
  "ssh version": {
   "cmd": "nikshbridge ssh version",
   "code": 0,
   "err": "",
   "out": "nikshbridge 1.3.0"
  },
  "version": {
   "cmd": "nikshbridge --version",
   "code": 0,
   "err": "",
   "out": "nikshbridge 1.3.0"
  }
 },
 "version": "1.3.0"
};

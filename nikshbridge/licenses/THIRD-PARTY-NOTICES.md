# Licences of what NikShBridge ships

NikShBridge is Copyright © 2026 Naveen Daniel Kennedy and is licensed under the GNU General Public License version 3
(`LICENSE` in the repository and the source package). It comes with no warranty.

The Windows app (`NikShBridge.exe` in `NikShBridge-*-win64.zip`) also contains the software listed below, each under its own
licence; the wheel installs the Python packages of the same list as its dependencies instead. **The app as a whole is
distributed under the GPL v3.**

## Getting the source

- **NikShBridge:** <https://github.com/nvnkennedy/nikshbridge>. Every release is tagged there, and `tools/build_app.py`
  builds the app from it.
- **PySide6 and Shiboken6 (Qt for Python):** source packages at <https://pypi.org/project/PySide6/#files> and
  <https://pypi.org/project/shiboken6/#files>, and the repository <https://code.qt.io/cgit/pyside/pyside-setup.git/>.
- **Qt 6:** <https://download.qt.io/official_releases/qt/>. To use a different build of Qt for Python or the Qt libraries
  (LGPL v3), run NikShBridge from its source with your own PySide6, or build the app with `tools/build_app.py`.
- **pyte, paramiko and scp** (LGPL): their source packages on PyPI, linked below.

## What it contains

| Component | Licence |
| --- | --- |
| [PySide6](https://pypi.org/project/PySide6/) (Qt for Python: PySide6_Essentials) | LGPL v3 |
| [Shiboken6](https://pypi.org/project/shiboken6/) | LGPL v3 |
| [Qt 6](https://www.qt.io/) | LGPL v3 |
| [pyte](https://pypi.org/project/pyte/) (the terminal's screen) | LGPL v3 |
| [wcwidth](https://pypi.org/project/wcwidth/) | MIT |
| [paramiko](https://pypi.org/project/paramiko/) (SSH) | LGPL v2.1 |
| [scp](https://pypi.org/project/scp/) | LGPL v2.1 |
| [invoke](https://pypi.org/project/invoke/) | BSD-2-Clause |
| [bcrypt](https://pypi.org/project/bcrypt/) | Apache-2.0 |
| [PyNaCl](https://pypi.org/project/PyNaCl/) (with libsodium, ISC) | Apache-2.0 |
| [cryptography](https://pypi.org/project/cryptography/) | Apache-2.0 or BSD-3-Clause |
| [cffi](https://pypi.org/project/cffi/) | MIT-0 |
| [pycparser](https://pypi.org/project/pycparser/) | BSD-3-Clause |
| [pyserial](https://pypi.org/project/pyserial/) (serial ports) | BSD-3-Clause |
| [keyring](https://pypi.org/project/keyring/) (the system's password store) | MIT |
| [pywin32-ctypes](https://pypi.org/project/pywin32-ctypes/) | BSD-3-Clause |
| [pywinrm](https://pypi.org/project/pywinrm/) (WinRM) | MIT |
| [requests](https://pypi.org/project/requests/) | Apache-2.0 |
| [requests_ntlm](https://pypi.org/project/requests-ntlm/) | ISC |
| [pyspnego](https://pypi.org/project/pyspnego/) | MIT |
| [sspilib](https://pypi.org/project/sspilib/) | MIT |
| [xmltodict](https://pypi.org/project/xmltodict/) | MIT |
| [certifi](https://pypi.org/project/certifi/) | MPL-2.0 |
| [charset-normalizer](https://pypi.org/project/charset-normalizer/) | MIT |
| [idna](https://pypi.org/project/idna/) | BSD-3-Clause |
| [urllib3](https://pypi.org/project/urllib3/) | MIT |
| [PyYAML](https://pypi.org/project/PyYAML/) | MIT |
| [importlib_metadata](https://pypi.org/project/importlib-metadata/), [zipp](https://pypi.org/project/zipp/), [jaraco.classes, jaraco.context, jaraco.functools](https://github.com/jaraco), [more-itertools](https://pypi.org/project/more-itertools/) | Apache-2.0 / MIT |
| The Windows app only: [Python](https://www.python.org/) | PSF-2.0 |
| The Windows app only: [OpenSSL](https://www.openssl.org/) (libcrypto, libssl) | Apache-2.0 |
| The Windows app only: [libffi](https://sourceware.org/libffi/) | MIT |
| The Windows app only: the Microsoft Visual C++ runtime (VCRUNTIME140) | Microsoft's redistributable licence |
| The Windows app only: [PyInstaller](https://pyinstaller.org/) bootloader | GPL v2 or later, with an exception for the programs it packages |

## Not shipped

NikShBridge does not include adb, scrcpy or OpenSSH. They are fetched when first needed, through winget or from their
publishers, under their own terms: [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)
(Google), [scrcpy](https://github.com/Genymobile/scrcpy) (Apache-2.0) and
[Win32-OpenSSH](https://github.com/PowerShell/Win32-OpenSSH) (BSD-style).

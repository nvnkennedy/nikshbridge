"""Builds the Windows app that needs no Python: dist/NikShBridge-<version>-win64.zip with NikShBridge.exe and its folder.

A folder, never a single file that unpacks itself at each start, and no packer: both are slow, and virus scanners distrust them.
It publishes nothing.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from nikshbridge import __version__  # noqa: E402

# parts of Qt and Python that nothing here uses
LEAVE_OUT = ["tkinter", "unittest", "pydoc_data", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL", "PySide6.QtTest", "pytest",
             "numpy", "PIL", "setuptools", "pip"]


def main():
    folder = Path(tempfile.mkdtemp(prefix="nikshbridge-app-"))
    try:
        entry = folder / "NikShBridge.py"
        entry.write_text("import sys\n\nfrom nikshbridge.__main__ import main\n\nsys.exit(main())\n", encoding="utf-8")
        command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--noupx", "--name", "NikShBridge",
                   "--icon", ROOT / "nikshbridge" / "assets" / "icon.ico", "--paths", ROOT, "--distpath", folder / "out", "--workpath", folder / "work",
                   "--specpath", folder, "--collect-submodules", "nikshbridge", "--collect-data", "nikshbridge", "--collect-submodules", "keyring.backends",
                   "--copy-metadata", "keyring"]
        for name in LEAVE_OUT:
            command += ["--exclude-module", name]
        subprocess.run([str(c) for c in [*command, entry]], check=True, cwd=folder)
        app = folder / "out" / "NikShBridge"
        shutil.copy(ROOT / "LICENSE", app)
        size = sum(f.stat().st_size for f in app.rglob("*") if f.is_file())
        (ROOT / "dist").mkdir(exist_ok=True)
        made = shutil.make_archive(str(ROOT / "dist" / f"NikShBridge-{__version__}-win64"), "zip", app.parent, "NikShBridge")
        print(f"{Path(made).name}: {os.path.getsize(made) / 1e6:.0f} MB, unpacked {size / 1e6:.0f} MB")
        subprocess.run([sys.executable, str(ROOT / "tools" / "guard.py"), "package", made], check=True)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()

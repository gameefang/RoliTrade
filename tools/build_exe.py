"""Build RoliTrade.exe (one file, no console window) into dist/ with PyInstaller.

    python -m pip install -r source/requirements.txt pyinstaller
    python tools/build_exe.py

Use Python 3.11 on Windows. The exe's entry point is source/launcher.py; config_defaults.cfg and the RoliTrade
server's certificate are bundled inside it. numpy and tkinter are left out: nothing uses them, and Pillow's optional
numpy import would otherwise add about 12 MB."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "source")
WORK = os.path.join(ROOT, "build")


def main():
    data = [f"{os.path.join(SOURCE, name)}{os.pathsep}." for name in ("config_defaults.cfg", "server_ca.crt")]
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed", "--name", "RoliTrade",
           "--icon", os.path.join(SOURCE, "rolitrade.ico"), "--exclude-module", "numpy", "--exclude-module", "tkinter",
           "--distpath", os.path.join(ROOT, "dist"), "--workpath", WORK, "--specpath", WORK]
    for d in data:
        cmd += ["--add-data", d]
    sys.exit(subprocess.call(cmd + ["launcher.py"], cwd=SOURCE))


if __name__ == "__main__":
    main()

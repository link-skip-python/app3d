"""Build the Easy3D Windows installer: dist/Easy3D-<version>-Setup.exe

    python packaging/build.py            # everything
    python packaging/build.py --app      # only the program folder (dist/Easy3D)

Steps:
1. the program folder with PyInstaller (packaging/easy3d.spec): Easy3D.exe + easy3d-mcp.exe
2. assets/ files that are in git (base humans, library manifests) copied next to them
3. the folder zipped into payload.zip
4. the installer (packaging/installer/) built as one EXE, and payload.zip appended to it:
   the installer reads its own file as a zip (zipfile allows data in front of the archive)
"""

import os
import shutil
import subprocess
import sys
import json
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
from easy3d import __version__  # noqa: E402

BUILD = os.path.join(ROOT, "build")
DIST = os.path.join(ROOT, "dist")
APP_DIR = os.path.join(DIST, "Easy3D")
PAYLOAD = os.path.join(BUILD, "payload.zip")
SETUP = os.path.join(DIST, f"Easy3D-{__version__}-Setup.exe")
EDITION = sys.argv[sys.argv.index("--edition") + 1] if "--edition" in sys.argv else None
if EDITION:
    SETUP = os.path.join(DIST, "editions", f"Easy3D-{__version__}-{EDITION.title()}-Setup.exe")


def version_info():
    nums = (__version__.split(".") + ["0", "0", "0"])[:4]
    t = ", ".join(str(int(n)) for n in nums)
    os.makedirs(BUILD, exist_ok=True)
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({t}), prodvers=({t}), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Easy3D'),
      StringStruct('FileDescription', 'Easy3D - 3D for people and AI agents'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('ProductName', 'Easy3D'),
      StringStruct('ProductVersion', '{__version__}'),
      StringStruct('LegalCopyright', 'Easy3D contributors')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    with open(os.path.join(BUILD, "version_info.txt"), "w", encoding="utf-8") as f:
        f.write(text)


def pyinstaller(spec, workpath):
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                           "--distpath", DIST, "--workpath", workpath, spec], cwd=ROOT)


def build_app():
    version_info()
    if not os.path.isfile(os.path.join(ROOT, "packaging", "easy3d.ico")):
        subprocess.check_call([sys.executable, os.path.join(ROOT, "packaging", "make_art.py")])
    pyinstaller(os.path.join(ROOT, "packaging", "easy3d.spec"), os.path.join(BUILD, "pyi-app"))
    tracked = subprocess.check_output(["git", "ls-files", "assets"], cwd=ROOT, text=True).split()
    for rel in tracked:
        dst = os.path.join(APP_DIR, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(ROOT, rel), dst)
    with open(os.path.join(APP_DIR, "version.txt"), "w", encoding="utf-8") as f:
        f.write(__version__)
    if EDITION:
        with open(os.path.join(ROOT, "private", EDITION, "edition.json"), encoding="utf-8") as f:
            cfg = json.load(f)          # {"title": ..., "avatars": [Rocketbox avatars it ships]}
        title, avatars = cfg["title"], cfg.get("avatars", [])
        for name in avatars:
            shutil.copytree(os.path.join(ROOT, "assets", "humans", "rocketbox", name),
                            os.path.join(APP_DIR, "assets", "humans", "rocketbox", name), dirs_exist_ok=True)
        with open(os.path.join(APP_DIR, "edition.txt"), "w", encoding="utf-8") as f:
            f.write(title)
    print(f"program folder: {APP_DIR} ({len(tracked)} asset files)")


def build_payload():
    if os.path.exists(PAYLOAD):
        os.remove(PAYLOAD)
    with zipfile.ZipFile(PAYLOAD, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for folder, _dirs, files in os.walk(APP_DIR):
            for name in files:
                full = os.path.join(folder, name)
                z.write(full, os.path.relpath(full, APP_DIR))
    print(f"payload: {os.path.getsize(PAYLOAD) / 1e6:.0f} MB")


def build_installer():
    pyinstaller(os.path.join(ROOT, "packaging", "installer", "installer.spec"), os.path.join(BUILD, "pyi-setup"))
    stub = os.path.join(DIST, "Easy3D-Setup-stub.exe")
    with open(SETUP, "wb") as out:
        with open(stub, "rb") as f:
            shutil.copyfileobj(f, out)
        with open(PAYLOAD, "rb") as f:
            shutil.copyfileobj(f, out)
    os.remove(stub)
    with zipfile.ZipFile(SETUP) as z:            # the appended payload must read back
        assert z.testzip() is None
    print(f"installer: {SETUP} ({os.path.getsize(SETUP) / 1e6:.0f} MB)")


def main():
    if EDITION:
        if not os.path.isfile(os.path.join(ROOT, "private", EDITION, "edition.json")):
            sys.exit(f"Unknown edition {EDITION!r} (needs private/{EDITION}/edition.json + easy3d_edition/)")
        os.environ["EASY3D_EDITION"] = EDITION
        os.makedirs(os.path.dirname(SETUP), exist_ok=True)
    build_app()
    if "--app" in sys.argv:
        return
    build_payload()
    build_installer()


if __name__ == "__main__":
    main()

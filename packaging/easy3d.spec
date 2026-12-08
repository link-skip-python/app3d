# PyInstaller spec - builds a single Easy3D.exe (answer #29: "one exe").
# Usage:  pip install -e .[package]   then   pyinstaller packaging/easy3d.spec
# TODO(impl): app icon, version resource, bundling the compiled _core .pyd (picked up
#             automatically once `pip install -e .` has built it), splash screen.

import os

root = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(root, "src", "easy3d", "__main__.py")],
    pathex=[os.path.join(root, "src")],
    datas=[
        (os.path.join(root, "src", "easy3d", "addons"), "easy3d/addons"),
        (os.path.join(root, "src", "easy3d", "presets"), "easy3d/presets"),
        (os.path.join(root, "src", "easy3d", "guides"), "easy3d/guides"),
    ],
    hiddenimports=["easy3d.addons.hello_world", "easy3d.agent.bridge"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="Easy3D",
    console=False,   # one-file build: binaries + datas are packed into the EXE (no COLLECT)
)

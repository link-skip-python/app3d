# PyInstaller spec: the Easy3D program folder that the installer ships.
#
#   python packaging/build.py        (builds this, then the installer)
#
# One folder, two programs sharing the same files:
#   Easy3D.exe      the app (no console window)
#   easy3d-mcp.exe  console program: the MCP bridge agents such as Claude Code start (stdio),
#                   and --run-module for helper jobs (preset thumbnails)
# The compiled native core (easy3d/_core.pyd, Vulkan viewport + path tracer, shaders embedded) is
# picked up from site-packages. assets/ (the files in git: base humans, library manifests) is
# copied next to the programs by build.py.

import os

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

root = os.path.abspath(os.path.join(SPECPATH, ".."))
src = os.path.join(root, "src")
icon = os.path.join(root, "packaging", "easy3d.ico")
version_file = os.path.join(root, "build", "version_info.txt")

hidden = (collect_submodules("easy3d") + ["easy3d._core"]
          + collect_submodules("mcp", filter=lambda n: not n.startswith("mcp.cli")))
pathex = [src]
edition = os.environ.get("EASY3D_EDITION")      # a private edition package (build.py --edition NAME)
if edition:
    pathex.append(os.path.join(root, "private", edition))
    hidden += ["easy3d_edition", "easy3d_edition.tutorial", "easy3d_edition.panel", "winsound"]
datas = [
    (os.path.join(src, "easy3d", "addons"), "easy3d/addons"),
    (os.path.join(src, "easy3d", "presets"), "easy3d/presets"),
    (os.path.join(src, "easy3d", "guides"), "easy3d/guides"),
]
_pxr = collect_all("pxr")
datas += _pxr[0]
hidden += _pxr[2]
for dist in ("mcp", "pydantic", "pydantic_core", "usd-core", "PySide6"):
    try:
        datas += copy_metadata(dist)
    except Exception:
        pass

excludes = ["tkinter", "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtWebEngineCore",
            "PySide6.QtWebEngineWidgets", "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization",
            "PySide6.QtPdf", "PySide6.QtBluetooth", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtLocation",
            "PySide6.QtPositioning", "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSql", "PySide6.QtTest",
            "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets"]

# The compiled core is installed into site-packages/easy3d by `pip install -e .`, while the Python
# package is taken from src/: name it explicitly, or the build silently runs on Python fallbacks.
import glob
import sysconfig
cores = glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "easy3d", "_core*.pyd"))
if not cores:
    raise SystemExit("easy3d/_core*.pyd not found: build the C++ core first (pip install -e .)")
binaries = [(cores[0], "easy3d")] + _pxr[1]

app = Analysis([os.path.join(root, "packaging", "entry_app.py")], pathex=pathex, datas=datas,
               binaries=binaries, hiddenimports=hidden, excludes=excludes)
tool = Analysis([os.path.join(root, "packaging", "entry_tool.py")], pathex=pathex, datas=[],
                hiddenimports=hidden, excludes=excludes)

app_exe = EXE(PYZ(app.pure), app.scripts, [], exclude_binaries=True, name="Easy3D", icon=icon,
              version=version_file, console=False, upx=False)
tool_exe = EXE(PYZ(tool.pure), tool.scripts, [], exclude_binaries=True, name="easy3d-mcp", icon=icon,
               version=version_file, console=True, upx=False)

COLLECT(app_exe, app.binaries, app.datas, tool_exe, tool.binaries, tool.datas,
        name="Easy3D", upx=False)

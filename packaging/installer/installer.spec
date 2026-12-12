# PyInstaller spec: the installer window as one EXE (packaging/build.py appends the program files).
import os

root = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
icon = os.path.join(root, "packaging", "easy3d.ico")

a = Analysis([os.path.join(SPECPATH, "installer.py")], datas=[(icon, ".")],
             excludes=["tkinter", "numpy", "PySide6.QtNetwork", "PySide6.QtMultimedia", "PySide6.QtQml",
                       "PySide6.QtQuick", "PySide6.QtWebEngineCore", "PySide6.QtPdf", "PySide6.QtSql",
                       "PySide6.QtOpenGL", "PySide6.QtSvg"])
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, name="Easy3D-Setup-stub", icon=icon,
          version=os.path.join(root, "build", "version_info.txt"), console=False, upx=False)

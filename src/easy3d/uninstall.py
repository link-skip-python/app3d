"""Uninstall Easy3D (installed build): ``Easy3D.exe --uninstall``, run from Settings > Apps.

Removes the shortcuts and the Settings > Apps entry, then the program folder (after this process
has exited, by a short-lived cmd). Settings, autosaves and scenes are kept unless the user ticks
"Also remove my settings".
"""

import os
import subprocess
import sys

UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Easy3D"


def _entry():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            def get(name):
                try:
                    return winreg.QueryValueEx(k, name)[0]
                except OSError:
                    return ""
            return {"dir": get("InstallLocation"), "links": [p for p in get("Shortcuts").split(";") if p]}
    except OSError:
        return None


def remove(install_dir, links, settings=False):
    import shutil
    import winreg
    for link in links:
        try:
            os.remove(link)
        except OSError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass
    if settings:
        shutil.rmtree(os.path.join(os.environ.get("APPDATA", ""), "Easy3D"), ignore_errors=True)
    if install_dir and os.path.isfile(os.path.join(install_dir, "Easy3D.exe")):
        # this program runs from that folder: delete it once we have exited
        cmd = f'ping 127.0.0.1 -n 3 > nul & rmdir /s /q "{install_dir}"'
        subprocess.Popen(["cmd", "/c", cmd], cwd=os.path.dirname(install_dir),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) |
                         getattr(subprocess, "DETACHED_PROCESS", 0), close_fds=True)


def run():
    from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox
    app = QApplication.instance() or QApplication(sys.argv)
    entry = _entry()
    install_dir = (entry or {}).get("dir") or os.path.dirname(os.path.abspath(sys.executable))
    box = QMessageBox()
    box.setWindowTitle("Uninstall Easy3D")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText("Remove Easy3D from this computer?")
    box.setInformativeText(f"The program folder will be deleted:\n{install_dir}\n\n"
                           "Your saved scenes are not touched.")
    keep = QCheckBox("Also remove my Easy3D settings and autosaves")
    box.setCheckBox(keep)
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    if box.exec() != QMessageBox.StandardButton.Yes:
        return 0
    remove(install_dir, (entry or {}).get("links", []), settings=keep.isChecked())
    QMessageBox.information(None, "Uninstall Easy3D", "Easy3D has been removed.")
    del app
    return 0

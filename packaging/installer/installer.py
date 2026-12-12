"""Easy3D Setup: a custom installer window (dark, animated) that installs Easy3D for the current
user, without admin rights.

The program files travel as a zip appended to this EXE (packaging/build.py); ``zipfile`` reads it
straight from ``sys.executable``. Installing:
  1. files -> %LOCALAPPDATA%\\Programs\\Easy3D (or a folder the user picks)
  2. Start Menu and (optional) desktop shortcuts
  3. an entry in Settings > Apps (HKCU ... \\Uninstall\\Easy3D) whose uninstaller is
     ``Easy3D.exe --uninstall``
Run with ``--payload <zip>`` to test from source.
"""

import math
import os
import random
import shutil
import subprocess
import sys
import threading
import zipfile

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal, QObject
from PySide6.QtGui import (
    QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget,
)

APP = "Easy3D"
ACCENT = QColor("#e0782a")
ACCENT_2 = QColor("#ffb066")
BG_TOP, BG_BOTTOM = QColor("#23252d"), QColor("#121318")
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Easy3D"


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def payload_path():
    if "--payload" in sys.argv:
        return sys.argv[sys.argv.index("--payload") + 1]
    return sys.executable


def default_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Programs", APP)


# =============================================================================
# Installing (worker thread)
# =============================================================================
class Installer(QObject):
    progress = Signal(float, str)
    finished = Signal(str)          # "" = ok, else the error message

    def __init__(self, target, desktop, start_menu):
        super().__init__()
        self.target, self.desktop, self.start_menu = target, desktop, start_menu

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self._install()
            self.finished.emit("")
        except Exception as exc:   # noqa: BLE001 - shown to the user
            self.finished.emit(f"{type(exc).__name__}: {exc}")

    def _install(self):
        with zipfile.ZipFile(payload_path()) as z:
            members = [m for m in z.infolist() if not m.is_dir()]
            total = sum(m.file_size for m in members) or 1
            self.progress.emit(0.0, "Making room…")
            if os.path.isdir(self.target):
                if _running(self.target):
                    raise RuntimeError("Easy3D is running. Save your work, close it and try again.")
                for name in os.listdir(self.target):   # an older version: replace the program files
                    p = os.path.join(self.target, name)
                    shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
            os.makedirs(self.target, exist_ok=True)
            done = 0
            for i, m in enumerate(members):
                dest = os.path.join(self.target, *m.filename.split("/"))
                root = os.path.abspath(self.target)
                if os.path.commonpath([root, os.path.abspath(dest)]) != root:
                    continue   # never write outside the install folder
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(m) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                done += m.file_size
                if i % 20 == 0 or i == len(members) - 1:
                    self.progress.emit(0.92 * done / total, f"Copying {os.path.basename(m.filename)}")
        self.progress.emit(0.94, "Creating shortcuts…")
        exe = os.path.join(self.target, "Easy3D.exe")
        links = []
        if self.start_menu:
            programs = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs")
            links.append(os.path.join(programs, "Easy3D.lnk"))
        if self.desktop:
            links.append(os.path.join(_desktop(), "Easy3D.lnk"))
        for link in links:
            _shortcut(link, exe, self.target)
        self.progress.emit(0.98, "Registering…")
        _register(self.target, exe, _version(self.target), links)
        self.progress.emit(1.0, "Done")


def _version(target):
    try:
        with open(os.path.join(target, "version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _running(target):
    exe = os.path.join(target, "Easy3D.exe")
    if not os.path.exists(exe):
        return False
    try:   # a running exe cannot be renamed
        os.rename(exe, exe)
        tmp = exe + ".check"
        os.rename(exe, tmp)
        os.rename(tmp, exe)
        return False
    except OSError:
        return True


def _desktop():
    try:
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)   # CSIDL_DESKTOPDIRECTORY
        if buf.value:
            return buf.value
    except Exception:   # noqa: BLE001
        pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def _shortcut(link, target, workdir):
    os.makedirs(os.path.dirname(link), exist_ok=True)
    q = lambda s: s.replace("'", "''")   # noqa: E731
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(link)}');"
          f"$s.TargetPath='{q(target)}';$s.WorkingDirectory='{q(workdir)}';"
          f"$s.IconLocation='{q(target)},0';$s.Description='Easy3D';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True)


def _register(target, exe, version, links):
    import winreg
    size_kb = 0
    for folder, _d, files in os.walk(target):
        size_kb += sum(os.path.getsize(os.path.join(folder, f)) for f in files) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, value in (("DisplayName", "Easy3D"), ("DisplayVersion", version), ("Publisher", "Easy3D"),
                            ("InstallLocation", target), ("DisplayIcon", f"{exe},0"),
                            ("UninstallString", f'"{exe}" --uninstall'),
                            ("Shortcuts", ";".join(links))):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


# =============================================================================
# The look: animated background
# =============================================================================
def _ico():
    """Icosahedron vertices and edges."""
    t = (1 + 5 ** 0.5) / 2
    v = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
         (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    n = math.sqrt(1 + t * t)
    v = [(x / n, y / n, z / n) for x, y, z in v]
    edges = [(i, j) for i in range(12) for j in range(i + 1, 12)
             if abs(sum((a - b) ** 2 for a, b in zip(v[i], v[j])) - (2 / n) ** 2) < 1e-6]
    return v, edges


ICO_V, ICO_E = _ico()
CUBE_V = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
CUBE_E = [(i, j) for i in range(8) for j in range(i + 1, 8)
          if sum(a != b for a, b in zip(CUBE_V[i], CUBE_V[j])) == 1]


def _rot(p, ax, ay):
    x, y, z = p
    y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
    x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
    return x, y, z


class Backdrop(QWidget):
    """Dark gradient, a slowly turning wireframe icosahedron with a glow, an orbiting cube and drifting
    particles. Children are laid out on top of it."""

    def __init__(self):
        super().__init__()
        self.t = 0.0
        self.boost = 0.0          # spins faster while installing
        rnd = random.Random(7)
        self.dots = [(rnd.random(), rnd.random(), rnd.uniform(0.3, 1.2), rnd.uniform(0.5, 2.2))
                     for _ in range(70)]
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)

    def _tick(self):
        self.t += 0.016 * (1.0 + 3.0 * self.boost)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 16, 16)
        p.setClipPath(path)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, BG_TOP)
        g.setColorAt(1, BG_BOTTOM)
        p.fillPath(path, g)

        cx, cy, r = w * 0.73, h * 0.47, min(w, h) * 0.30
        glow = QRadialGradient(QPointF(cx, cy), r * 1.6)
        glow.setColorAt(0, QColor(224, 120, 42, 70))
        glow.setColorAt(1, QColor(224, 120, 42, 0))
        p.fillRect(self.rect(), glow)

        for x, y, speed, size in self.dots:   # particles drifting upwards
            yy = (y - self.t * 0.02 * speed) % 1.0
            a = int(40 + 80 * speed / 1.2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 190, 130, a))
            p.drawEllipse(QPointF(x * w, yy * h), size, size)

        self._wire(p, ICO_V, ICO_E, cx, cy, r, self.t * 0.35, self.t * 0.5, ACCENT_2, 1.6)
        ox = cx + math.cos(self.t * 0.7) * r * 1.25
        oy = cy + math.sin(self.t * 0.7) * r * 0.45
        self._wire(p, CUBE_V, CUBE_E, ox, oy, r * 0.16, self.t * 1.1, self.t * 0.8, QColor(255, 255, 255), 1.2)
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _wire(self, p, verts, edges, cx, cy, r, ax, ay, color, width):
        pts = []
        for v in verts:
            x, y, z = _rot(v, ax, ay)
            k = 2.6 / (3.2 - z)
            pts.append((cx + x * r * k, cy + y * r * k, z))
        for i, j in sorted(edges, key=lambda e: pts[e[0]][2] + pts[e[1]][2]):
            depth = (pts[i][2] + pts[j][2]) / 2
            c = QColor(color)
            c.setAlpha(int(70 + 150 * (depth + 1) / 2))
            p.setPen(QPen(c, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(pts[i][0], pts[i][1]), QPointF(pts[j][0], pts[j][1]))
        p.setPen(Qt.PenStyle.NoPen)
        for x, y, z in pts:
            c = QColor(color)
            c.setAlpha(int(110 + 145 * (z + 1) / 2))
            p.setBrush(c)
            p.drawEllipse(QPointF(x, y), width * 1.6, width * 1.6)


STYLE = """
QWidget { color: #e8e8ea; font-family: 'Segoe UI'; font-size: 13px; background: transparent; }
QLabel#title { font-size: 40px; font-weight: 700; }
QLabel#version { color: #ffb066; font-size: 15px; font-weight: 600; }
QLabel#tagline { color: #b5b6bd; font-size: 14px; }
QLabel#dim { color: #8d8f98; font-size: 12px; }
QPushButton#primary { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #f08a3c, stop:1 #d0641c);
    color: white; font-size: 15px; font-weight: 700; border: none; border-radius: 21px; min-height: 42px; max-height: 42px; padding: 0 34px; }
QPushButton#primary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #ff9d52, stop:1 #e0782a); }
QPushButton#primary:disabled { background: #4a4b52; color: #9a9ba2; }
QPushButton#link { color: #ffb066; border: none; padding: 2px; text-decoration: underline; }
QPushButton#win { color: #b5b6bd; border: none; font-size: 16px; padding: 4px 10px; border-radius: 6px; }
QPushButton#win:hover { background: rgba(255,255,255,0.08); color: white; }
QPushButton#close:hover { background: #c42b1c; color: white; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px; border: 1px solid #6b6c74; background: #1c1d22; }
QCheckBox::indicator:checked { background: #e0782a; border-color: #e0782a; }
QProgressBar { background: rgba(255,255,255,0.08); border: none; border-radius: 5px; height: 10px; }
QProgressBar::chunk { border-radius: 5px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #e0782a, stop:1 #ffb066); }
"""


class SetupWindow(Backdrop):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Easy3D Setup")
        self.setWindowIcon(QIcon(resource("easy3d.ico")))
        self.resize(820, 500)
        self.setStyleSheet(STYLE)
        self.target = default_dir()
        self._drag = None
        self.version = self._payload_version()
        self.edition = self._payload_version("edition.txt")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(36, 14, 14, 30)
        bar = QHBoxLayout()
        brand = QLabel("EASY3D  SETUP")
        brand.setObjectName("dim")
        bar.addWidget(brand)
        bar.addStretch(1)
        for text, slot, name in (("—", self.showMinimized, "win"), ("✕", self.close, "close")):
            b = QPushButton(text)
            b.setObjectName("win")
            if name == "close":
                b.setProperty("class", "close")
                b.setObjectName("close")
                b.setStyleSheet("QPushButton { color: #b5b6bd; border: none; font-size: 15px; padding: 4px 10px;"
                                " border-radius: 6px; } QPushButton:hover { background: #c42b1c; color: white; }")
            b.clicked.connect(slot)
            bar.addWidget(b)
        outer.addLayout(bar)
        self.pages = QStackedWidget()
        self.pages.setMaximumWidth(460)
        outer.addWidget(self.pages, 1)
        self.pages.addWidget(self._welcome())
        self.pages.addWidget(self._installing())
        self.pages.addWidget(self._done())

    # -- pages -------------------------------------------------------------------------------------
    def _heading(self, lay, title, sub):
        t = QLabel(title)
        t.setObjectName("title")
        lay.addWidget(t)
        v = QLabel(sub)
        v.setObjectName("version")
        lay.addWidget(v)

    def _welcome(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 30, 0, 0)
        lay.setSpacing(6)
        sub = f"Version {self.version}" if self.version else ""
        if self.edition:
            sub = f"{self.edition}  ·  {sub}"
        self._heading(lay, "Easy3D", sub)
        tag = QLabel("3D scenes, people, animation and rendering —\nfor you and for AI agents.")
        tag.setObjectName("tagline")
        lay.addSpacing(10)
        lay.addWidget(tag)
        lay.addSpacing(26)
        self.desktop = QCheckBox("Desktop shortcut")
        self.desktop.setChecked(True)
        self.start_menu = QCheckBox("Start Menu shortcut")
        self.start_menu.setChecked(True)
        self.launch = QCheckBox("Start Easy3D when done")
        self.launch.setChecked(True)
        for c in (self.desktop, self.start_menu, self.launch):
            lay.addWidget(c)
        lay.addSpacing(14)
        row = QHBoxLayout()
        self.where = QLabel()
        self.where.setObjectName("dim")
        row.addWidget(self.where)
        change = QPushButton("Change")
        change.setObjectName("link")
        change.setCursor(Qt.CursorShape.PointingHandCursor)
        change.clicked.connect(self._choose)
        row.addWidget(change)
        row.addStretch(1)
        lay.addLayout(row)
        self._show_where()
        lay.addStretch(1)
        go = QHBoxLayout()
        self.install_btn = QPushButton("Install")
        self.install_btn.setObjectName("primary")
        self.install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.install_btn.clicked.connect(self._install)
        go.addWidget(self.install_btn)
        note = QLabel("No admin rights needed · installs for you only")
        note.setObjectName("dim")
        go.addSpacing(14)
        go.addWidget(note)
        go.addStretch(1)
        lay.addLayout(go)
        return w

    def _installing(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 30, 0, 0)
        self._heading(lay, "Installing…", "Setting up Easy3D for you")
        lay.addStretch(1)
        self.status = QLabel("")
        self.status.setObjectName("dim")
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(400)
        lay.addWidget(self.bar)
        self.percent = QLabel("0 %")
        self.percent.setObjectName("version")
        lay.addWidget(self.percent)
        return w

    def _done(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 30, 0, 0)
        self.done_title = QLabel("You're all set")
        self.done_title.setObjectName("title")
        lay.addWidget(self.done_title)
        self.done_text = QLabel("Easy3D is installed. Find it in the Start Menu or on your desktop.")
        self.done_text.setObjectName("tagline")
        self.done_text.setWordWrap(True)
        self.done_text.setMaximumWidth(430)
        lay.addSpacing(8)
        lay.addWidget(self.done_text)
        lay.addStretch(1)
        row = QHBoxLayout()
        self.finish_btn = QPushButton("Launch Easy3D")
        self.finish_btn.setObjectName("primary")
        self.finish_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.finish_btn.clicked.connect(self._finish)
        row.addWidget(self.finish_btn)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    # -- actions -------------------------------------------------------------------------------------
    @staticmethod
    def _payload_version(name="version.txt"):
        try:
            with zipfile.ZipFile(payload_path()) as z:
                return z.read(name).decode().strip()
        except (OSError, KeyError, zipfile.BadZipFile):
            return ""

    def _show_where(self):
        text = self.target if len(self.target) <= 44 else self.target[:16] + "…" + self.target[-27:]
        self.where.setText(f"Install to  {text}")
        self.where.setToolTip(self.target)

    def _choose(self):
        d = QFileDialog.getExistingDirectory(self, "Install Easy3D in", os.path.dirname(self.target))
        if d:
            self.target = os.path.join(d, APP) if os.path.basename(d).lower() != APP.lower() else d
            self._show_where()

    def _install(self):
        self.pages.setCurrentIndex(1)
        self.boost = 1.0
        self.job = Installer(self.target, self.desktop.isChecked(), self.start_menu.isChecked())
        self.job.progress.connect(self._progress)
        self.job.finished.connect(self._installed)
        self.job.start()

    def _progress(self, f, text):
        self.bar.setValue(int(f * 1000))
        self.percent.setText(f"{int(f * 100)} %")
        self.status.setText(text[:70])

    def _installed(self, error):
        self.boost = 0.0
        self.pages.setCurrentIndex(2)
        if error:
            self.done_title.setText("Something went wrong")
            self.done_text.setText(error)
            self.finish_btn.setText("Close")
            self._ok = False
        else:
            self._ok = True
            if not self.launch.isChecked():
                self.finish_btn.setText("Close")

    def _finish(self):
        if getattr(self, "_ok", False) and self.launch.isChecked():
            exe = os.path.join(self.target, "Easy3D.exe")
            subprocess.Popen([exe], cwd=self.target, close_fds=True,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        self.close()

    # -- frameless window: drag anywhere ------------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        self._drag = None


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    try:
        zipfile.ZipFile(payload_path()).close()
    except (OSError, zipfile.BadZipFile):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "Easy3D Setup", "This setup file is damaged. Please download it again.")
        return 1
    win = SetupWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

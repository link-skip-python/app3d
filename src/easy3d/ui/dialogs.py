"""Dialogs: render result window, preferences, F3 operator search."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from .. import APP_NAME, __version__, addons
from ..core import events, keymap, log, operators
from ..core.undo import stack as undo_stack
from ..core.native import describe as native_describe
from ..core.stub import not_implemented
from .widgets import FloatField, IntField


# =========================================================================
# Render window
# =========================================================================
class RenderWindow(QDialog):
    """Shows a render result, or a progressive render job (path tracer) refining live."""

    def __init__(self, result=None, parent=None, job=None):
        super().__init__(parent)
        self.job, self.result = job, result
        self.image = None
        w, h = (job.width, job.height) if job else (result.width, result.height)
        self.setWindowTitle(f"{APP_NAME} Render")
        self.resize(min(1280, w + 40), min(860, h + 110))
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.info = QLabel()
        top.addWidget(self.info)
        top.addStretch(1)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self._stop)
        self.stop.setVisible(job is not None)
        top.addWidget(self.stop)
        save = QPushButton("Save Image…")
        save.clicked.connect(self._save)
        top.addWidget(save)
        lay.addLayout(top)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(self.label)
        scroll.setWidgetResizable(True)
        lay.addWidget(scroll, 1)
        if job is None:
            self._show(result.rgba, result.width, result.height,
                       f"{result.engine}  •  {result.width}×{result.height}  •  {result.time_ms:.1f} ms"
                       + (f"  •  {result.message}" if result.message else ""),
                       overlay=f"{result.engine}\n{result.message}" if result.placeholder else None)
        else:   # the job renders on a worker thread; the window polls it
            job.start_thread()
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._tick)
            self.timer.start(50)
            self._shown = None

    def _show(self, rgba, w, h, text, overlay=None):
        img = QImage(rgba, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
        if overlay:   # placeholder engines label their stub output
            p = QPainter(img)
            p.setPen(QColor(255, 255, 255, 200))
            f = QFont()
            f.setPointSize(max(10, h // 40))
            p.setFont(f)
            p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, overlay)
            p.end()
        self.image = img
        self.label.setPixmap(QPixmap.fromImage(img))
        self.info.setText(text)

    def _tick(self):
        job = self.job
        if job.error is not None and job.done and self.timer.isActive():
            log.error(f"Render failed: {job.error}")
        rgba = job.rgba
        if rgba is not None and (rgba is not self._shown or job.done):
            self._shown = rgba
            state = "done" if job.done and not job.cancelled else ("stopped" if job.cancelled else "rendering")
            self._show(rgba, job.width, job.height,
                       f"Path Tracer  •  {job.width}×{job.height}  •  {job.samples}/{job.target} samples  •  "
                       f"{job.elapsed_ms / 1000:.1f} s  •  {state}" + ("  •  denoised" if job.denoised else ""))
        if job.done:
            self.timer.stop()
            self.stop.setVisible(False)
            log.info(f"Render finished: {job.samples} samples in {job.elapsed_ms / 1000:.1f} s")

    def _stop(self):
        if self.job and not self.job.done:
            self.job.cancel()
            self.job.wait(30)   # the worker finishes the current chunk and denoises
            self._tick()

    def closeEvent(self, ev):
        self._stop()
        super().closeEvent(ev)

    def reject(self):
        self._stop()
        super().reject()

    def _save(self):
        if self.image is None:
            return
        if self.job is not None and not self.job.done:
            log.warn("The render is still running: Stop it or wait, then save")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Render", "render.png",
            "PNG (*.png);;JPEG (*.jpg *.jpeg);;TIFF (*.tif *.tiff);;OpenEXR, linear + passes (*.exr)")
        if not path:
            return
        from ..render import output
        result = self.job.result() if self.job is not None else self.result
        try:
            output.save(result, path)
        except (OSError, ValueError) as exc:
            log.error(f"Could not save {path}: {exc}")


# =========================================================================
# Preferences
# =========================================================================
class PreferencesDialog(QDialog):
    def __init__(self, ctx, addon_api, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.api = addon_api
        prefs = ctx.prefs
        self.setWindowTitle(f"{APP_NAME} Preferences")
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)

        # Interface
        w = QWidget()
        f = QFormLayout(w)
        scale = FloatField(prefs.ui_scale, 0.05, 2, 0.5, 3)
        scale.valueChanged.connect(lambda v: (setattr(prefs, "ui_scale", v), not_implemented("Live UI scale")))
        f.addRow("Resolution Scale", scale)
        theme_c = QComboBox()
        theme_c.addItems(["Dark Grey", "Light  (placeholder)"])
        theme_c.currentIndexChanged.connect(lambda i: i and not_implemented("Light theme"))
        f.addRow("Theme", theme_c)
        f.addRow("Splash Screen", QCheckBox())
        tabs.addTab(w, "Interface")

        # Navigation
        w = QWidget()
        f = QFormLayout(w)
        for attr, label in (("orbit_with_rmb", "Orbit with Right Mouse (hold)"),
                            ("orbit_with_mmb", "Orbit with Middle Mouse"),
                            ("invert_zoom", "Invert Zoom Direction")):
            cb = QCheckBox()
            cb.setChecked(getattr(prefs, attr))
            cb.toggled.connect(lambda v, a=attr: setattr(prefs, a, v))
            f.addRow(label, cb)
        orbit_sel = QCheckBox()
        orbit_sel.toggled.connect(lambda v: v and not_implemented("Orbit around selection"))
        f.addRow("Orbit Around Selection", orbit_sel)
        tabs.addTab(w, "Navigation")

        # Keymap
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Key", "Action", "Context"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rows = keymap.all_rows()
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                table.setItem(r, c, QTableWidgetItem(v))
        km = QWidget()
        kl = QVBoxLayout(km)
        kl.addWidget(QLabel("Blender-like keymap (left click select). Editing keys is TODO(impl)."))
        kl.addWidget(table)
        tabs.addTab(km, "Keymap")

        # Add-ons
        aw = QWidget()
        al = QVBoxLayout(aw)
        self.addon_list = QListWidget()
        for rec in addons.all_addons():
            info = rec.info or {"name": rec.module_name}
            item = QListWidgetItem(f"{info.get('category', 'Misc')}: {info.get('name')}   —  {info.get('description', '')}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if rec.enabled else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, rec.module_name)
            self.addon_list.addItem(item)
        self.addon_list.itemChanged.connect(self._addon_toggled)
        al.addWidget(QLabel(f"User add-ons folder: {addons.USER_DIR}"))
        al.addWidget(self.addon_list)
        install = QPushButton("Install from File  •")
        install.clicked.connect(lambda: not_implemented("Install add-on from .zip"))
        al.addWidget(install)
        tabs.addTab(aw, "Add-ons")

        # System
        w = QWidget()
        f = QFormLayout(w)
        dev = QComboBox()
        dev.addItems(["CPU", "GPU (CUDA)  •", "GPU (Vulkan)  •"])
        dev.currentIndexChanged.connect(lambda i: i and not_implemented("GPU render devices"))
        f.addRow("Render Device", dev)
        undo = IntField(prefs.undo_steps, 1, 256)
        undo.valueChanged.connect(lambda v: (setattr(prefs, "undo_steps", v), setattr(undo_stack, "limit", v)))
        f.addRow("Undo Steps", undo)
        autosave_min = IntField(prefs.autosave_minutes, 0, 60)
        autosave_min.setToolTip("Minutes between autosaves of unsaved work (0 = off). Used for crash recovery.")
        autosave_min.valueChanged.connect(lambda v: (setattr(prefs, "autosave_minutes", v), events.emit("prefs")))
        f.addRow("Autosave (minutes)", autosave_min)
        f.addRow("Native Core", QLabel(native_describe()))
        f.addRow("Version", QLabel(f"{APP_NAME} {__version__}"))
        tabs.addTab(w, "System")

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        save = QPushButton("Save Preferences  •")
        save.clicked.connect(lambda: not_implemented("Save preferences to disk"))
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        bottom.addWidget(save)
        bottom.addWidget(close)
        lay.addLayout(bottom)

    def _addon_toggled(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            addons.enable(name, self.api)
        else:
            addons.disable(name, self.api)


# =========================================================================
# F3 operator search
# =========================================================================
class OperatorSearch(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.resize(520, 420)
        lay = QVBoxLayout(self)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("⌕  Search operators...")
        self.list = QListWidget()
        lay.addWidget(self.edit)
        lay.addWidget(self.list)
        self.edit.textChanged.connect(self._filter)
        self.edit.returnPressed.connect(self._run_current)
        self.list.itemActivated.connect(lambda *_: self._run_current())
        self._filter("")

    def _filter(self, text):
        self.list.clear()
        text = text.lower()
        for op in operators.all_operators():
            if text in op.label.lower() or text in op.idname:
                stub = "  •" if op.is_stub else ""
                item = QListWidgetItem(f"{op.label}{stub}      {op.idname}")
                item.setData(Qt.ItemDataRole.UserRole, op.idname)
                self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run_current(self):
        item = self.list.currentItem()
        if item is not None:
            idname = item.data(Qt.ItemDataRole.UserRole)
            self.close()
            if idname not in ("object.add", "object.mode_set", "scene.frame_set"):
                operators.call(idname)

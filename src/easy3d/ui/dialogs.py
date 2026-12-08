"""Dialogs: render result window, preferences, F3 operator search."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from .. import APP_NAME, __version__, addons
from ..core import events, keymap, operators
from ..core.undo import stack as undo_stack
from ..core.native import describe as native_describe
from ..core.stub import not_implemented
from .widgets import FloatField, IntField


# =========================================================================
# Render window
# =========================================================================
class RenderWindow(QDialog):
    def __init__(self, result, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} Render")
        self.resize(min(1280, result.width + 40), min(860, result.height + 110))
        img = QImage(result.rgba, result.width, result.height, result.width * 4,
                     QImage.Format.Format_RGBA8888).copy()
        p = QPainter(img)
        p.setPen(QColor(255, 255, 255, 200))
        f = QFont()
        f.setPointSize(max(10, result.height // 40))
        p.setFont(f)
        p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, f"{result.engine}\n{result.message}")
        p.end()
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel(f"{result.engine}  •  {result.width}×{result.height}  •  {result.time_ms:.1f} ms"))
        top.addStretch(1)
        save = QPushButton("Save Image  •")
        save.clicked.connect(lambda: operators.call("image.save"))
        top.addWidget(save)
        lay.addLayout(top)
        label = QLabel()
        label.setPixmap(QPixmap.fromImage(img))
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(label)
        scroll.setWidgetResizable(True)
        lay.addWidget(scroll, 1)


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

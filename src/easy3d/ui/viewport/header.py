"""Viewport header: mode selector, menus, gizmo/overlay toggles, shading buttons."""

from PySide6.QtWidgets import QButtonGroup, QComboBox, QMenu, QSizePolicy, QToolButton

from ...core import events, operators
from ...core.context import MODES, SHADING
from .. import menus
from ..widgets import EditorHeader


def _menu_button(text, menu):
    b = QToolButton()
    b.setText(text)
    b.setProperty("flat", True)
    b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    b.setMenu(menu)
    return b


class ViewportHeader(EditorHeader):
    def __init__(self, ctx, viewport, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.viewport = viewport

        self.mode_combo = QComboBox()
        for mid, label in MODES:
            self.mode_combo.addItem(label, mid)
        self.mode_combo.setMinimumWidth(150)
        self.mode_combo.activated.connect(self._mode_chosen)
        self.add(self.mode_combo)

        self.add(_menu_button("View", self._view_menu()))
        self.add(_menu_button("Select", self._select_menu()))
        self.add(_menu_button("Add", menus.build_add_menu(self)))
        self.add(_menu_button("Object", self._object_menu()))
        self.add_stretch()

        self.gizmo_btn = self._toggle("✥", "Show Gizmo", ctx.show_gizmo, self._set_gizmo)
        self.overlay_btn = self._toggle("◎", "Show Overlays", ctx.show_overlays, self._set_overlays)
        self.add(self.gizmo_btn)
        self.add(self.overlay_btn)

        self.shading_group = QButtonGroup(self)
        self.shading_group.setExclusive(True)
        glyphs = {"SOLID": "●", "MATERIAL": "◑", "RENDERED": "☀"}
        for sid, label in SHADING:
            b = QToolButton()
            b.setText(glyphs[sid])
            b.setToolTip(f"Viewport Shading: {label}  (Z cycles)")
            b.setCheckable(True)
            b.setChecked(sid == ctx.shading)
            b.clicked.connect(lambda _=False, s=sid: ctx.set_shading(s))
            self.shading_group.addButton(b)
            b.setProperty("shading", sid)
            self.add(b)

        events.subscribe("mode", self._sync)
        events.subscribe("shading", self._sync)
        # Never force the window wider: on a narrow window the header is clipped at the right
        # instead (its buttons alone want ~800 px).
        self.setMinimumWidth(240)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, self.sizePolicy().verticalPolicy())

    def _toggle(self, text, tip, checked, fn):
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tip)
        b.setCheckable(True)
        b.setChecked(checked)
        b.toggled.connect(fn)
        return b

    def _set_gizmo(self, on):
        self.ctx.show_gizmo = on
        events.emit("redraw")

    def _set_overlays(self, on):
        self.ctx.show_overlays = on
        events.emit("redraw")

    def _mode_chosen(self, index):
        operators.call("object.mode_set", mode=self.mode_combo.itemData(index))
        self._sync()

    def _sync(self, *_):
        i = self.mode_combo.findData(self.ctx.mode)
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(i)
        self.mode_combo.blockSignals(False)
        for b in self.shading_group.buttons():
            b.setChecked(b.property("shading") == self.ctx.shading)

    # -- menus -----------------------------------------------------------------
    def _view_menu(self):
        m = QMenu(self)
        vp = self.viewport
        m.addAction("Frame Selected\tNum .").triggered.connect(lambda: vp.run_action("view_selected"))
        m.addAction("Frame All\tHome").triggered.connect(lambda: vp.run_action("view_all"))
        m.addSeparator()
        for label, view, key in [("Front", "FRONT", "Num1"), ("Back", "BACK", "Ctrl Num1"),
                                 ("Right", "RIGHT", "Num3"), ("Left", "LEFT", "Ctrl Num3"),
                                 ("Top", "TOP", "Num7"), ("Bottom", "BOTTOM", "Ctrl Num7")]:
            m.addAction(f"{label}\t{key}").triggered.connect(lambda _=False, v=view: vp.run_action(f"view:{v}"))
        m.addSeparator()
        m.addAction("Perspective / Orthographic\tNum5").triggered.connect(lambda: vp.run_action("toggle_ortho"))
        m.addAction("Camera  •\tNum0").triggered.connect(lambda: vp.run_action("view:CAMERA"))
        m.addSeparator()
        m.addAction("Toolbar\tT").triggered.connect(lambda: vp.run_action("toggle_toolbar"))
        m.addAction("Sidebar  •\tN").triggered.connect(lambda: vp.run_action("toggle_sidebar"))
        return m

    def _select_menu(self):
        m = QMenu(self)
        menus.op_action(m, "object.select_all", "All", action="SELECT")
        menus.op_action(m, "object.select_all", "None", action="DESELECT")
        menus.op_action(m, "object.select_all", "Invert  •", action="TOGGLE")
        return m

    def _object_menu(self):
        m = QMenu(self)
        for idname in ("object.duplicate", "object.join", "object.parent_set", "object.transform_apply",
                       "object.snap", "object.shade_smooth", "object.shade_flat"):
            menus.op_action(m, idname)
        m.addSeparator()
        menus.op_action(m, "object.hide")
        menus.op_action(m, "object.reveal")
        m.addSeparator()
        menus.op_action(m, "object.delete")
        return m

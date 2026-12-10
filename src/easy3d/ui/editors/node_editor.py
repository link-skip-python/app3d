"""Node editor canvas for Shader / Geometry / Sound / Compositor trees.

Working: pan (middle mouse), zoom (wheel), move nodes, connect sockets by
dragging from an output to an input, Shift+A add node, X / Delete remove.
The side panel edits the selected node's unlinked input values and settings. Geometry trees
pick the node group from the header (groups are used by Geometry Nodes modifiers).
TODO(impl): frames / reroutes, nested node groups.
"""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QCursor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGraphicsItem, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ...core import events
from ...materials.nodes import CATEGORY_COLORS, NODE_TYPES, SOCKET_COLORS, TREE_TYPES
from .. import theme
from ..widgets import ColorButton, EditorHeader, FloatField, Vec3Field

def _kv(k):
    return k.value if hasattr(k, "value") else int(k)


NODE_W = 190
HEADER_H = 26
ROW_H = 24


class NodeItem(QGraphicsItem):
    def __init__(self, node, editor):
        super().__init__()
        self.node = node
        self.editor = editor
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPos(node.x, node.y)
        rows = len(node.type.outputs) + len(node.type.inputs)
        self.h = HEADER_H + 8 + rows * ROW_H

    def boundingRect(self):
        return QRectF(-6, -2, NODE_W + 12, self.h + 4)

    def socket_pos(self, index, is_output):
        t = self.node.type
        if is_output:
            y = HEADER_H + 4 + index * ROW_H + ROW_H / 2
            return self.mapToScene(QPointF(NODE_W, y))
        y = HEADER_H + 4 + (len(t.outputs) + index) * ROW_H + ROW_H / 2
        return self.mapToScene(QPointF(0, y))

    def socket_at(self, scene_pos):
        t = self.node.type
        for i in range(len(t.outputs)):
            if (self.socket_pos(i, True) - scene_pos).manhattanLength() < 12:
                return (i, True)
        for i in range(len(t.inputs)):
            if (self.socket_pos(i, False) - scene_pos).manhattanLength() < 12:
                return (i, False)
        return None

    def paint(self, p, _option, _widget=None):
        t = self.node.type
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(0, 0, NODE_W, self.h)
        p.setPen(QPen(QColor(theme.SEL_OBJECT if self.isSelected() else "#151515"), 2 if self.isSelected() else 1))
        p.setBrush(QColor("#3c3c3c"))
        p.drawRoundedRect(body, 7, 7)
        head = QPainterPath()
        head.addRoundedRect(QRectF(0, 0, NODE_W, HEADER_H), 7, 7)
        head.addRect(QRectF(0, HEADER_H / 2, NODE_W, HEADER_H / 2))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CATEGORY_COLORS.get(t.category, "#555555")))
        p.drawPath(head.simplified())
        font = QFont()
        font.setPointSizeF(9.5)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(10, 0, NODE_W - 20, HEADER_H), Qt.AlignmentFlag.AlignVCenter, t.label)
        font.setBold(False)
        p.setFont(font)
        for i, (name, kind) in enumerate(t.outputs):
            y = HEADER_H + 4 + i * ROW_H
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(10, y, NODE_W - 22, ROW_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, name)
            self._socket(p, QPointF(NODE_W, y + ROW_H / 2), kind)
        for i, (name, kind) in enumerate(t.inputs):
            y = HEADER_H + 4 + (len(t.outputs) + i) * ROW_H
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(14, y, NODE_W - 20, ROW_H), Qt.AlignmentFlag.AlignVCenter, name)
            self._socket(p, QPointF(0, y + ROW_H / 2), kind)

    @staticmethod
    def _socket(p, c, kind):
        p.setPen(QPen(QColor("#101010"), 1))
        p.setBrush(QColor(SOCKET_COLORS.get(kind, "#a1a1a1")))
        p.drawEllipse(c, 5.5, 5.5)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.node.x, self.node.y = self.pos().x(), self.pos().y()
            self.editor.update_links()
        return super().itemChange(change, value)


def _bezier(a, b):
    path = QPainterPath(a)
    dx = max(40.0, abs(b.x() - a.x()) * 0.5)
    path.cubicTo(QPointF(a.x() + dx, a.y()), QPointF(b.x() - dx, b.y()), b)
    return path


class NodeScene(QGraphicsScene):
    def drawBackground(self, p, rect):
        p.fillRect(rect, QColor("#262626"))
        step = 25
        left = int(math.floor(rect.left() / step) * step)
        top = int(math.floor(rect.top() / step) * step)
        p.setPen(QPen(QColor("#303030"), 1))
        x = left
        while x < rect.right():
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            x += step
        y = top
        while y < rect.bottom():
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += step


class NodeView(QGraphicsView):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._pan = None
        self._drag = None   # (NodeItem, socket index, temp path item)

    def wheelEvent(self, e):
        f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        self.scale(f, f)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton:
            self._pan = e.position()
            return
        if e.button() == Qt.MouseButton.LeftButton:
            sp = self.mapToScene(e.position().toPoint())
            for item in self.scene().items(sp, Qt.ItemSelectionMode.IntersectsItemShape):
                if isinstance(item, NodeItem):
                    hit = item.socket_at(sp)
                    if hit and hit[1]:
                        tmp = QGraphicsPathItem()
                        tmp.setPen(QPen(QColor("#cfcfcf"), 2, Qt.PenStyle.DashLine))
                        self.scene().addItem(tmp)
                        self._drag = (item, hit[0], tmp)
                        return
                    if hit and not hit[1]:
                        self.editor.disconnect_input(item, hit[0])
                        return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            self.translate_view(d.x(), d.y())
            return
        if self._drag:
            item, idx, tmp = self._drag
            tmp.setPath(_bezier(item.socket_pos(idx, True), self.mapToScene(e.position().toPoint())))
            return
        super().mouseMoveEvent(e)

    def translate_view(self, dx, dy):
        z = self.transform().m11()
        self.setSceneRect(self.sceneRect().translated(-dx / z, -dy / z))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton:
            self._pan = None
            return
        if self._drag:
            item, idx, tmp = self._drag
            self.scene().removeItem(tmp)
            self._drag = None
            sp = self.mapToScene(e.position().toPoint())
            for target in self.scene().items(sp, Qt.ItemSelectionMode.IntersectsItemShape):
                if isinstance(target, NodeItem) and target is not item:
                    hit = target.socket_at(sp)
                    if hit and not hit[1]:
                        self.editor.connect(item, idx, target, hit[0])
                    break
            return
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        k = _kv(e.key())
        if k == _kv(Qt.Key.Key_A) and e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.editor.add_node_menu(self.mapToScene(self.mapFromGlobal(QCursor.pos()))).exec(QCursor.pos())
        elif k in (_kv(Qt.Key.Key_X), _kv(Qt.Key.Key_Delete)):
            self.editor.delete_selected()
        elif k == _kv(Qt.Key.Key_Home):
            self.editor.frame_all()
        else:
            super().keyPressEvent(e)


class NodeEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.tree = None
        self.items = {}
        self.link_items = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        h = EditorHeader()
        self.type_combo = QComboBox()
        for tid, label in TREE_TYPES:
            self.type_combo.addItem(label, tid)
        self.type_combo.currentIndexChanged.connect(lambda *_: self.load())
        h.add(self.type_combo)
        self.group_combo = QComboBox()
        self.group_combo.setToolTip("Geometry Nodes group")
        self.group_combo.activated.connect(lambda *_: self.load())
        h.add(self.group_combo)
        newg = QPushButton("New Group")
        newg.clicked.connect(self._new_group)
        self.new_group_btn = newg
        h.add(newg)
        play = QPushButton("▶  Play")
        play.setToolTip("Hear this sound graph (its Simulation Event at full strength)")
        play.clicked.connect(self._play_sound)
        self.play_btn = play
        h.add(play)
        self.info = QLabel()
        h.add(self.info)
        h.add_stretch()
        add = QPushButton("+  Add Node")
        add.clicked.connect(lambda: self.add_node_menu(self.view.mapToScene(self.view.viewport().rect().center())).exec(QCursor.pos()))
        h.add(add)
        h.add(QLabel("Shift+A add • drag socket to link • X delete • MMB pan"))
        lay.addWidget(h)
        self.scene = NodeScene()
        self.view = NodeView(self)
        self.view.setScene(self.scene)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.view, 1)
        self.side = QScrollArea()
        self.side.setWidgetResizable(True)
        self.side.setFixedWidth(250)
        body.addWidget(self.side)
        lay.addLayout(body, 1)
        self.scene.selectionChanged.connect(self._fill_side)
        for topic in ("selection", "material"):
            events.subscribe(topic, lambda *_: self.load() if self.tree_type == "SHADER" else None)
        for topic in ("nodes", "scene"):
            events.subscribe(topic, lambda *_: self._external_change())
        self._own_edit = False
        self.load()

    @property
    def tree_type(self):
        return self.type_combo.currentData()

    def _resolve_tree(self):
        if self.tree_type == "SHADER":
            obj = self.ctx.active_object
            mat = obj.material() if obj else None
            if mat is None:
                return None, "No active material - add one in Properties ▸ Material"
            return mat.node_tree, f"Material: {mat.name}"
        key = self.tree_type
        if key in ("GEOMETRY", "SOUND"):
            key = self.group_combo.currentData() or key
        tree = self.ctx.scene.node_trees.get(key)
        return tree, (tree.name if tree else "")

    def _fill_groups(self):
        kind = self.tree_type
        grouped = kind in ("GEOMETRY", "SOUND")
        self.group_combo.setVisible(grouped)
        self.new_group_btn.setVisible(grouped)
        self.play_btn.setVisible(kind == "SOUND")
        if not grouped:
            return
        self.group_combo.setToolTip("Geometry Nodes group" if kind == "GEOMETRY" else "Sound graph")
        self.new_group_btn.setText("New Group" if kind == "GEOMETRY" else "New Sound ▾")
        current = self.group_combo.currentData()
        if current not in self.ctx.scene.node_trees or self.ctx.scene.node_trees[current].tree_type != kind:
            current = kind
        self.group_combo.blockSignals(True)
        self.group_combo.clear()
        for key, t in self.ctx.scene.node_trees.items():
            if t.tree_type == kind:
                self.group_combo.addItem(t.name if key == t.name else f"{t.name} ({key})", key)
        i = self.group_combo.findData(current)
        self.group_combo.setCurrentIndex(max(0, i))
        self.group_combo.blockSignals(False)

    def _new_group(self):
        from ...core import operators
        if self.tree_type == "SOUND":
            from ...audio import sound_graph
            menu = QMenu(self)
            for label in ["Empty (Noise Hit)"] + sorted(sound_graph.STARTERS):
                menu.addAction(label, lambda s=label: self._new_sound(None if s.startswith("Empty") else s))
            menu.exec(QCursor.pos())
            return
        n = 1
        while f"Geometry Nodes.{n:03d}" in self.ctx.scene.node_trees:
            n += 1
        name = f"Geometry Nodes.{n:03d}"
        operators.call("node.group_new", name=name)
        self._fill_groups()
        self.group_combo.setCurrentIndex(self.group_combo.findData(name))
        self.load()

    def _new_sound(self, starter):
        from ...core import operators
        base = starter or "Sound"
        name, n = base, 1
        while name in self.ctx.scene.node_trees:
            name, n = f"{base}.{n:03d}", n + 1
        operators.call("sound.graph_new", name=name, starter=starter)
        self._fill_groups()
        self.group_combo.setCurrentIndex(self.group_combo.findData(name))
        self.load()

    def _play_sound(self):
        from ...audio import playback, sound_graph
        if self.tree is None or self.tree.tree_type != "SOUND":
            return
        try:
            samples = sound_graph.render(self.tree)
        except ValueError as e:
            self.info.setText(str(e))
            return
        if samples is not None:
            playback.play_mono(samples, sound_graph.SAMPLE_RATE)

    def _external_change(self):
        if not self._own_edit:
            self.load()

    def edited(self):
        """The tree changed here: re-evaluate whatever uses it."""
        self._own_edit = True
        try:
            events.emit("nodes")
            events.emit("redraw")
        finally:
            self._own_edit = False

    def load(self):
        self._fill_groups()
        self.scene.clear()
        self.items, self.link_items = {}, []
        self.tree, info = self._resolve_tree()
        self.info.setText(info)
        if self.tree is None:
            return
        for node in self.tree.nodes:
            item = NodeItem(node, self)
            self.scene.addItem(item)
            self.items[node.id] = item
        self.update_links()
        self.frame_all()
        self._fill_side()

    def frame_all(self):
        rect = self.scene.itemsBoundingRect().adjusted(-200, -150, 200, 150)
        self.view.setSceneRect(rect)
        self.view.centerOn(rect.center())

    def update_links(self):
        for li in self.link_items:
            self.scene.removeItem(li)
        self.link_items = []
        if self.tree is None:
            return
        for link in self.tree.links:
            a, b = self.items.get(link.from_node.id), self.items.get(link.to_node.id)
            if not a or not b:
                continue
            kind = link.from_node.type.outputs[link.from_socket][1]
            item = QGraphicsPathItem(_bezier(a.socket_pos(link.from_socket, True), b.socket_pos(link.to_socket, False)))
            item.setPen(QPen(QColor(SOCKET_COLORS.get(kind, "#aaaaaa")), 2.2))
            item.setZValue(-1)
            self.scene.addItem(item)
            self.link_items.append(item)

    def connect(self, from_item, from_idx, to_item, to_idx):
        self.tree.link(from_item.node, from_idx, to_item.node, to_idx)
        self.update_links()
        self._fill_side()
        self.edited()

    def disconnect_input(self, item, idx):
        for link in list(self.tree.links):
            if link.to_node is item.node and link.to_socket == idx:
                self.tree.unlink(link)
        self.update_links()
        self._fill_side()
        self.edited()

    def add_node_menu(self, scene_pos):
        m = QMenu(self)
        if self.tree is None:
            m.addAction("(no node tree)").setEnabled(False)
            return m
        by_cat = {}
        for nt in NODE_TYPES[self.tree_type].values():
            by_cat.setdefault(nt.category, []).append(nt)
        for cat, types in by_cat.items():
            sub = m.addMenu(cat)
            for nt in types:
                sub.addAction(nt.label).triggered.connect(
                    lambda _=False, i=nt.idname, p=scene_pos: self._add(i, p))
        return m

    def _add(self, idname, pos):
        node = self.tree.add_node(idname, pos.x(), pos.y())
        item = NodeItem(node, self)
        self.scene.addItem(item)
        self.items[node.id] = item
        self.edited()

    def delete_selected(self):
        for item in self.scene.selectedItems():
            if isinstance(item, NodeItem):
                self.tree.remove_node(item.node)
                self.items.pop(item.node.id, None)
                self.scene.removeItem(item)
        self.update_links()
        self.edited()

    # -- side panel: the selected node's values -----------------------------------------------
    def _selected_node(self):
        sel = [i for i in self.scene.selectedItems() if isinstance(i, NodeItem)]
        return sel[0].node if len(sel) == 1 else None

    def _fill_side(self):
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(8, 8, 8, 8)
        node = self._selected_node() if self.tree is not None else None
        self.side_fields = {}
        if node is None:
            form.addRow(QLabel("Select one node to edit its values."))
            self.side.setWidget(page)
            return
        form.addRow(QLabel(f"<b>{node.type.label}</b>"))
        linked = {l.to_socket for l in self.tree.links if l.to_node is node}
        seen = {}
        for i, (name, kind) in enumerate(node.type.inputs):
            nth = seen.get(name, 0)
            seen[name] = nth + 1
            if i in linked or kind not in ("float", "vector", "color"):
                continue
            key = name if nth == 0 else f"{name}.{nth}"
            w = self._value_widget(node, key, name, kind)
            if w is not None:
                form.addRow(key, w)
                self.side_fields[key] = w
        for key, choices in self._settings(node).items():
            w = self._setting_widget(node, key, choices)
            form.addRow(key.replace("_", " ").title(), w)
            self.side_fields[key] = w
        self.side.setWidget(page)

    def _default(self, node, name):
        if self.tree_type == "GEOMETRY":
            from ...core import geonodes
            d = geonodes.DEFAULTS.get(node.type.idname, {}).get(name)
            return tuple(d) if d is not None and not isinstance(d, (int, float)) else d
        if self.tree_type == "SHADER":
            from ...materials.compiler import DEFAULTS
            return DEFAULTS.get(node.type.idname, {}).get(name)
        if self.tree_type == "SOUND":
            from ...audio import sound_graph
            return sound_graph.DEFAULTS.get(node.type.idname, {}).get(name)
        return None

    def _value_widget(self, node, key, name, kind):
        v = node.values.get(key)
        if v is None:
            v = self._default(node, name)
        if kind == "float":
            w = FloatField(float(v if isinstance(v, (int, float)) else 0.0))
            w.valueChanged.connect(lambda x, k=key: self._set_value(node, k, float(x)))
        elif kind == "vector":
            vv = tuple(v)[:3] if isinstance(v, (list, tuple)) and len(v) >= 3 else (0.0, 0.0, 0.0)
            w = Vec3Field(vv)
            w.valueChanged.connect(lambda x, k=key: self._set_value(node, k, list(x)))
        else:
            vv = tuple(v)[:3] if isinstance(v, (list, tuple)) and len(v) >= 3 else (0.8, 0.8, 0.8)
            w = ColorButton(vv)
            w.colorChanged.connect(lambda x, k=key: self._set_value(node, k, list(x)))
        return w

    def _settings(self, node):
        if self.tree_type == "GEOMETRY":
            from ...core import geonodes
            return geonodes.SETTINGS.get(node.type.idname, {})
        if self.tree_type == "SOUND":
            from ...audio import sound_graph
            return sound_graph.SETTINGS.get(node.type.idname, {})
        if self.tree_type == "SHADER" and node.type.idname in ("math", "vector_math"):
            from ...materials import compiler
            ops = compiler.MATH_OPS if node.type.idname == "math" else compiler.VECTOR_OPS
            return {"operation": list(ops)}
        return {}

    def _setting_widget(self, node, key, choices):
        if key == "object":
            w = QComboBox()
            w.addItems([""] + [o.name for o in self.ctx.scene.objects])
            w.setCurrentText(str(node.values.get(key, "")))
            w.currentTextChanged.connect(lambda x: self._set_value(node, key, x))
        elif isinstance(choices, list):
            w = QComboBox()
            w.addItems(choices)
            w.setCurrentText(str(node.values.get(key, choices[0])))
            w.currentTextChanged.connect(lambda x: self._set_value(node, key, x))
        else:
            w = FloatField(float(node.values.get(key, choices or 0.0)))
            w.valueChanged.connect(lambda x: self._set_value(node, key, float(x)))
        return w

    def _set_value(self, node, key, value):
        node.values[key] = value
        item = self.items.get(node.id)
        if item is not None:
            item.update()
        self.edited()

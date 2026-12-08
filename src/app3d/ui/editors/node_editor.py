"""Node editor canvas for Shader / Geometry / Sound / Compositor trees.

Working: pan (middle mouse), zoom (wheel), move nodes, connect sockets by
dragging from an output to an input, Shift+A add node, X / Delete remove.
TODO(impl): evaluation, frames/reroutes, node groups, input value widgets.
"""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QCursor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QGraphicsItem, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QLabel,
    QMenu, QPushButton, QVBoxLayout, QWidget,
)

from ...core import events
from ...materials.nodes import CATEGORY_COLORS, NODE_TYPES, SOCKET_COLORS, TREE_TYPES
from .. import theme
from ..widgets import EditorHeader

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
        lay.addWidget(self.view, 1)
        for topic in ("selection", "material"):
            events.subscribe(topic, lambda *_: self.load() if self.tree_type == "SHADER" else None)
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
        tree = self.ctx.scene.node_trees.get(self.tree_type)
        return tree, (tree.name if tree else "")

    def load(self):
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

    def disconnect_input(self, item, idx):
        for link in list(self.tree.links):
            if link.to_node is item.node and link.to_socket == idx:
                self.tree.unlink(link)
        self.update_links()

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

    def delete_selected(self):
        for item in self.scene.selectedItems():
            if isinstance(item, NodeItem):
                self.tree.remove_node(item.node)
                self.items.pop(item.node.id, None)
                self.scene.removeItem(item)
        self.update_links()

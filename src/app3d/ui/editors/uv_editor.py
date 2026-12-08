"""UV / Image editor: checker image canvas + UV bounds. Unwrapping is TODO."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QGraphicsScene, QGraphicsView, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from ...core import events, operators
from ...core.scene import Mesh
from ..widgets import EditorHeader

SIZE = 512


def _checker():
    img = QImage(SIZE, SIZE, QImage.Format.Format_RGB32)
    p = QPainter(img)
    cell = SIZE // 8
    for y in range(8):
        for x in range(8):
            p.fillRect(x * cell, y * cell, cell, cell, QColor("#bdbdbd" if (x + y) % 2 else "#7a7a7a"))
    p.end()
    return QPixmap.fromImage(img)


class UVImageEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        h = EditorHeader()
        self.mode = QComboBox()
        self.mode.addItems(["UV Editor", "Image Editor"])
        h.add(self.mode)
        for label, op in (("Open Image", "image.open"), ("New Image", "image.new"),
                          ("Unwrap (U)", "uv.unwrap"), ("Smart UV Project", "uv.smart_project"),
                          ("Pack Islands", "uv.pack_islands")):
            b = QPushButton(label + "  •")
            b.clicked.connect(lambda _=False, o=op: operators.call(o))
            h.add(b)
        h.add_stretch()
        self.info = QLabel()
        h.add(self.info)
        lay.addWidget(h)

        self.scene = QGraphicsScene()
        self.view = QGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setBackgroundBrush(QColor("#262626"))
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        lay.addWidget(self.view, 1)
        self.scene.addPixmap(_checker())
        pen = QPen(QColor("#ff9a2e"), 2)
        self.scene.addRect(QRectF(0, 0, SIZE, SIZE), pen)
        grid = QPen(QColor(0, 0, 0, 70), 1)
        for i in range(1, 10):
            t = i * SIZE / 10
            self.scene.addLine(t, 0, t, SIZE, grid)
            self.scene.addLine(0, t, SIZE, t, grid)
        self.overlay = self.scene.addText("")
        self.overlay.setDefaultTextColor(QColor("white"))
        self.overlay.setPos(12, SIZE + 10)
        events.subscribe("selection", lambda *_: self._sync())
        self._sync()

    def _sync(self):
        obj = self.ctx.active_object
        if obj is None or not isinstance(obj.data, Mesh):
            text = "No active mesh"
        elif obj.data.uvs is None:
            text = f"{obj.name}: no UV map - Unwrap is not implemented yet"
        else:
            text = f"{obj.name}: UV map"   # TODO(impl): draw UV islands
        self.info.setText(text)
        self.overlay.setPlainText(text)

    def showEvent(self, e):
        super().showEvent(e)
        self.view.fitInView(QRectF(-20, -20, SIZE + 40, SIZE + 60), Qt.AspectRatioMode.KeepAspectRatio)

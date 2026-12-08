"""Outliner: tree of the scene's objects with visibility toggles."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ...core import events
from ..widgets import EditorHeader

TYPE_GLYPHS = {
    "MESH": "△", "CAMERA": "▷", "LIGHT": "☀", "EMPTY": "⌖",
    "FORCE_FIELD": "◎", "SPEAKER": "♪", "HUMAN": "☺", "GUN": "⌖", "CURVE": "∿",
}


class Outliner(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._syncing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        header = EditorHeader()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("⌕  Filter objects")
        self.filter.textChanged.connect(lambda *_: self.schedule_rebuild())
        header.add(self.filter, 1)
        lay.addWidget(header)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.setIndentation(16)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemChanged.connect(self._renamed)
        lay.addWidget(self.tree)

        self._pending = False
        events.subscribe("scene", lambda *_: self.schedule_rebuild())
        events.subscribe("material", lambda *_: self.schedule_rebuild())
        events.subscribe("selection", lambda *_: self._sync_selection())
        events.subscribe("simulation", lambda *_: self.schedule_rebuild())
        self.rebuild()

    def schedule_rebuild(self):
        # Deferred: rebuilding inside a QTreeWidget signal handler would delete live items.
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self.rebuild)

    def rebuild(self):
        self._pending = False
        self._syncing = True
        self.tree.clear()
        root = QTreeWidgetItem(self.tree, ["▤  Scene Collection", ""])
        root.setFlags(Qt.ItemFlag.ItemIsEnabled)
        text = self.filter.text().lower()
        for obj in self.ctx.scene.objects:
            if text and text not in obj.name.lower():
                continue
            item = QTreeWidgetItem(root, [f"{TYPE_GLYPHS.get(obj.type, '?')}  {obj.name}",
                                          "\U0001f441" if obj.visible else "–"])
            item.setData(0, Qt.ItemDataRole.UserRole, obj)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            item.setToolTip(0, f"{obj.name} ({obj.type.title()})")
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignCenter)
            for sim in obj.simulations.values():
                child = QTreeWidgetItem(item, [f"≈  {sim.label}", ""])
                child.setFlags(Qt.ItemFlag.ItemIsEnabled)
                child.setForeground(0, Qt.GlobalColor.gray)
            for mat in obj.materials:
                child = QTreeWidgetItem(item, [f"●  {mat.name}", ""])
                child.setFlags(Qt.ItemFlag.ItemIsEnabled)
                child.setForeground(0, Qt.GlobalColor.gray)
        root.setExpanded(True)
        self.tree.setColumnWidth(0, max(150, self.tree.width() - 50))
        self.tree.setColumnWidth(1, 30)
        self._syncing = False
        self._sync_selection()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.tree.setColumnWidth(0, max(150, self.tree.width() - 50))

    def _items(self):
        root = self.tree.topLevelItem(0)
        if root is None:
            return []
        return [root.child(i) for i in range(root.childCount())]

    def _sync_selection(self):
        self._syncing = True
        scene = self.ctx.scene
        for item in self._items():
            obj = item.data(0, Qt.ItemDataRole.UserRole)
            item.setSelected(obj in scene.selected)
            font = item.font(0)
            font.setBold(obj is scene.active)
            item.setFont(0, font)
        self._syncing = False

    def _selection_changed(self):
        if self._syncing:
            return
        objs = [i.data(0, Qt.ItemDataRole.UserRole) for i in self.tree.selectedItems()]
        objs = [o for o in objs if o is not None]
        current = self.tree.currentItem()
        cur = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        if cur in objs:
            objs.remove(cur)
            objs.append(cur)    # clicked item becomes active
        self.ctx.scene.select_many(objs)

    def _clicked(self, item, column):
        obj = item.data(0, Qt.ItemDataRole.UserRole)
        if obj is not None and column == 1:
            obj.visible = not obj.visible
            events.emit("scene")

    def _renamed(self, item, column):
        if self._syncing or column != 0:
            return
        obj = item.data(0, Qt.ItemDataRole.UserRole)
        if obj is None:
            return
        new = item.text(0).split("  ", 1)[-1].strip()
        self.ctx.scene.rename(obj, new)

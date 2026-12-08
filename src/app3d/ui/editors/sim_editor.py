"""Simulations overview: every simulation in the scene, with bake status."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...core import events, operators
from ..widgets import EditorHeader


class SimulationEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._pending = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        h = EditorHeader()
        h.add(QLabel("Physics, fluids, particles, gunshot and human simulations in the scene"))
        h.add_stretch()
        for label, op in (("Bake All", "sim.bake_all"), ("Free All Bakes", "sim.free_all")):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, o=op: operators.call(o))
            h.add(b)
        lay.addWidget(h)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Object", "Simulation", "Category", "Cache", ""])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.table, 1)
        for topic in ("simulation", "scene"):
            events.subscribe(topic, lambda *_: self.schedule())
        self.rebuild()

    def schedule(self):
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self.rebuild)

    def rebuild(self):
        self._pending = False
        rows = [(o, s) for o in self.ctx.scene.objects for s in o.simulations.values()]
        self.table.setRowCount(len(rows))
        for r, (obj, sim) in enumerate(rows):
            for c, text in enumerate((obj.name, sim.label, sim.category, "Baked" if sim.baked else "Not baked")):
                self.table.setItem(r, c, QTableWidgetItem(text))
            b = QPushButton("Bake")
            b.clicked.connect(lambda _=False, s=sim: s.bake(self.ctx.scene))
            self.table.setCellWidget(r, 4, b)
            self.table.setRowHeight(r, 32)

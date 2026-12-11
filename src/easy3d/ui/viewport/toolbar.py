"""Vertical tool shelf on the left of the viewport. Tools change with the mode."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QButtonGroup, QFrame, QToolButton, QVBoxLayout, QWidget

from ...core import events
from ...core.stub import not_implemented


class ToolBar(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.labels = False             # Simple mode: tool names next to their symbols
        self.setFixedWidth(52)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(6, 8, 6, 8)
        self.lay.setSpacing(4)
        self.lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self._rebuild()
        events.subscribe("mode", lambda *_: self._rebuild())
        events.subscribe("tool", lambda *_: self._sync())

    def _rebuild(self):
        for b in self.group.buttons():
            self.group.removeButton(b)
        while self.lay.count():
            item = self.lay.takeAt(0)
            if item.widget():
                w = item.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()
        tools = self.ctx.tools_for_mode()
        for i, (tid, glyph, label, implemented) in enumerate(tools):
            if i in (1, 2) and self.ctx.mode in ("OBJECT", "EDIT", "POSE"):
                line = QFrame()
                line.setFixedHeight(1)
                line.setStyleSheet("background: #444;")
                self.lay.addWidget(line)
            b = QToolButton()
            b.setObjectName("toolButton")
            b.setText(f"{glyph}  {label}" if self.labels else glyph)
            if self.labels:
                b.setStyleSheet("text-align: left; padding-left: 8px; font-size: 13px;")
                b.setFixedWidth(138)
            b.setCheckable(True)
            b.setChecked(tid == self.ctx.tool)
            b.setToolTip(label if implemented else f"{label}  (placeholder)")
            b.setProperty("tool", tid)
            b.clicked.connect(lambda _=False, t=tid, lab=label, ok=implemented: self._choose(t, lab, ok))
            self.group.addButton(b)
            self.lay.addWidget(b)

    def set_labels(self, on):
        on = bool(on)
        if on == self.labels:
            return
        self.labels = on
        self.setFixedWidth(150 if on else 52)
        self._rebuild()

    def _choose(self, tid, label, implemented):
        self.ctx.set_tool(tid)
        if not implemented:
            not_implemented(f"{label} tool")   # TODO(impl)

    def _sync(self):
        for b in self.group.buttons():
            b.setChecked(b.property("tool") == self.ctx.tool)

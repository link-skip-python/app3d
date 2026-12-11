"""Scene Check editor: the problems core/scene_check.py finds, one row each, with a fix.

Floating and sunk objects get a "Put down" button (object.drop); every row has "Select" to find the
object in the viewport. The check runs when the tab opens and when "Check again" is pressed (not on
every change: it reads every surface in the scene).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from ...core import log, operators, scene_check
from .. import theme
from ..widgets import EditorHeader

GOOD, BAD, WARN = "#5fbf6f", "#e0605a", "#e0a040"
KIND_TEXT = {"FLOATING": ("Floating", WARN), "SUNK": ("Sunk in", WARN), "OVERLAP": ("Overlapping", BAD),
             "SIZE": ("Size", WARN), "CAMERA": ("Camera", BAD)}


class SceneCheckEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.issues = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = EditorHeader()
        title = QLabel("🔍  Scene Check")
        title.setStyleSheet("font-weight: 600;")
        head.add(title)
        self.summary = head.add(QLabel(""))
        head.add_stretch()
        self.camera_box = head.add(QCheckBox("Camera"))
        self.camera_box.setChecked(True)
        self.camera_box.setToolTip("Also check that the camera sees the objects")
        self.fix_all_btn = head.add(QPushButton("Put all down"))
        self.fix_all_btn.setToolTip("Drop every floating or sunk object onto what is under it")
        self.fix_all_btn.clicked.connect(self._fix_all)
        again = head.add(QPushButton("Check again"))
        again.setToolTip("Look for floating, sunk and overlapping objects, scale mistakes, and what the camera sees")
        again.clicked.connect(self.run)
        lay.addWidget(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget()
        self.rows = QVBoxLayout(self.body)
        self.rows.setContentsMargins(10, 8, 10, 8)
        self.rows.setSpacing(6)
        scroll.setWidget(self.body)
        lay.addWidget(scroll, 1)
        self._show([], checked=False)

    def showEvent(self, event):
        super().showEvent(event)
        self.run()

    # -- running -------------------------------------------------------------------------------------
    def run(self):
        try:
            self.issues = scene_check.check(self.ctx.scene, camera=self.camera_box.isChecked())
        except Exception as exc:     # a check must never break the editor
            log.error(f"Scene check failed: {exc}")
            self.issues = []
        self._show(self.issues)

    def _drop(self, names):
        operators.call("object.drop", objects=list(names))
        self.run()

    def _fix_all(self):
        names = sorted({i["object"] for i in self.issues if i["kind"] in ("FLOATING", "SUNK")})
        if names:
            self._drop(names)

    def _select(self, name):
        operators.call("object.select", name=name)

    # -- showing ---------------------------------------------------------------------------------------
    def _clear(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _show(self, issues, checked=True):
        self._clear()
        droppable = [i for i in issues if i["kind"] in ("FLOATING", "SUNK")]
        self.fix_all_btn.setEnabled(bool(droppable))
        if not checked:
            self.summary.setText("")
        elif not issues:
            self.summary.setText("  No problems found")
            self.summary.setStyleSheet(f"color: {GOOD};")
        else:
            self.summary.setText(f"  {len(issues)} problem{'s' if len(issues) != 1 else ''}")
            self.summary.setStyleSheet(f"color: {WARN};")
        if checked and not issues:
            ok = QLabel("✓  Everything rests on something, nothing shares space, sizes look right"
                        + (", and the camera sees the scene." if self.camera_box.isChecked() else "."))
            ok.setStyleSheet(f"color: {GOOD}; padding: 12px;")
            ok.setWordWrap(True)
            self.rows.addWidget(ok)
        for issue in issues:
            self.rows.addWidget(self._row(issue))
        self.rows.addStretch(1)

    def _row(self, issue):
        row = QFrame()
        row.setObjectName("checkRow")
        label, color = KIND_TEXT.get(issue["kind"], (issue["kind"].title(), WARN))
        row.setStyleSheet(f"#checkRow {{ background: {theme.PANEL_ALT}; border-left: 3px solid {color}; "
                          f"border-radius: 4px; }}")
        h = QHBoxLayout(row)
        h.setContentsMargins(10, 6, 8, 6)
        tag = QLabel(label)
        tag.setMinimumWidth(96)
        tag.setStyleSheet(f"color: {color}; font-weight: 600;")
        h.addWidget(tag)
        text = QLabel(issue["message"])
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        h.addWidget(text, 1)
        name = issue["object"]
        if issue["kind"] in ("FLOATING", "SUNK"):
            b = QPushButton("Put down")
            b.setToolTip(f"Move {name} straight down (or up) to rest on what is under it")
            b.clicked.connect(lambda _=False, n=name: self._drop([n]))
            h.addWidget(b)
        if any(o.name == name for o in self.ctx.scene.objects):
            s = QPushButton("Select")
            s.setToolTip(f"Select {name}")
            s.clicked.connect(lambda _=False, n=name: self._select(n))
            h.addWidget(s)
        return row

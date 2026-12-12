"""Action Editor: animate a person by listing what they do.

Pick the person, then add steps (Walk to, Pick up, Aim at, Pose, Wait...) with what they act on,
reorder or remove them, and press Animate: human.act (core/actions.py) keys them one after another
from the current frame. The report under the list says which frames each step got.
"""

from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QListWidget, QPushButton, QSpinBox, QVBoxLayout,
                               QWidget)

from ...core import events, hands, log, operators, posing
from .. import theme
from ..widgets import EditorHeader

# action key -> (label, what it takes: "thing", "pose", "hand", "frames")
ACTIONS = {
    "walk_to": ("Walk to", "thing"), "turn_to": ("Turn to", "thing"), "look_at": ("Look at", "thing"),
    "reach": ("Reach for", "thing"), "pick_up": ("Pick up", "thing"), "release": ("Let go of", "thing"),
    "aim": ("Aim at", "thing"), "pose": ("Pose", "pose"), "hand": ("Hands", "hand"), "wait": ("Wait", "frames"),
}
NO_TARGET = ("CAMERA", "LIGHT", "FORCE_FIELD", "SPEAKER")


def describe(step):
    kind = next(k for k in ACTIONS if k in step)
    label = ACTIONS[kind][0]
    arg = step[kind]
    text = f"{label} {arg}" if kind != "wait" else f"Wait {arg} frames"
    if step.get("gait"):
        text += f" ({str(step['gait']).lower()})"
    if step.get("support"):
        text += " with both hands"
    return text


class ActionEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.steps = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = EditorHeader()
        title = QLabel("🎭  Action Editor")
        title.setStyleSheet("font-weight: 600;")
        head.add(title)
        head.add(QLabel("  Who:"))
        self.who = head.add(QComboBox())
        self.who.setMinimumWidth(140)
        self.who.setToolTip("The person to animate")
        head.add_stretch()
        go = head.add(QPushButton("▶  Animate"))
        go.setToolTip("Key the steps one after another, starting at the current frame")
        go.clicked.connect(self.animate)
        lay.addWidget(head)

        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(10, 8, 10, 8)
        b.setSpacing(6)
        add = QHBoxLayout()
        self.action = QComboBox()
        for key, (label, _) in ACTIONS.items():
            self.action.addItem(label, key)
        self.action.currentIndexChanged.connect(self._action_changed)
        add.addWidget(self.action)
        self.what = QComboBox()
        self.what.setMinimumWidth(150)
        add.addWidget(self.what)
        self.frames = QSpinBox()
        self.frames.setRange(1, 2000)
        self.frames.setValue(24)
        self.frames.setSuffix(" frames")
        add.addWidget(self.frames)
        self.gait = QComboBox()
        self.gait.addItems(["Walk", "Jog", "Run", "Sneak"])
        self.gait.setToolTip("How to get there")
        add.addWidget(self.gait)
        plus = QPushButton("+ Add step")
        plus.clicked.connect(self.add_step)
        add.addWidget(plus)
        add.addStretch(1)
        b.addLayout(add)

        row = QHBoxLayout()
        self.list = QListWidget()
        row.addWidget(self.list, 1)
        side = QVBoxLayout()
        for text, tip, fn in (("Up", "Move the step earlier", lambda: self._move(-1)),
                              ("Down", "Move the step later", lambda: self._move(1)),
                              ("Remove", "Take the step out", self._remove),
                              ("Clear", "Start a new list", self._clear)):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.clicked.connect(fn)
            side.addWidget(btn)
        side.addStretch(1)
        row.addLayout(side)
        b.addLayout(row, 1)
        self.report = QLabel("Add steps like Walk to → Pick up → Aim at, then Animate.")
        self.report.setWordWrap(True)
        self.report.setStyleSheet(f"color: {theme.TEXT_DIM};")
        b.addWidget(self.report)
        lay.addWidget(body, 1)

        for topic in ("scene", "undo", "selection"):
            events.subscribe(topic, lambda *_: self.sync())
        self.sync()
        self._action_changed()

    # -- lists ---------------------------------------------------------------------------------------
    def sync(self):
        try:
            objs = list(self.ctx.scene.objects)
        except RuntimeError:
            return
        people = [o.name for o in objs if o.type == "HUMAN"]
        active = self.ctx.scene.active
        cur = self.who.currentText() or (active.name if active is not None and active.type == "HUMAN" else "")
        self._fill(self.who, people, cur)
        if ACTIONS[self.action.currentData()][1] == "thing":
            things = [o.name for o in objs if o.type not in NO_TARGET and not o.props.get("ground")
                      and o.name != self.who.currentText()]
            self._fill(self.what, things, self.what.currentText())

    @staticmethod
    def _fill(combo, items, current):
        if [combo.itemText(i) for i in range(combo.count())] == items:
            return
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(items)
        if current in items:
            combo.setCurrentText(current)
        combo.blockSignals(False)

    def _action_changed(self, *_):
        kind = self.action.currentData()
        takes = ACTIONS[kind][1]
        self.what.setVisible(takes != "frames")
        self.frames.setVisible(takes == "frames")
        self.gait.setVisible(kind == "walk_to")
        self.what.clear()
        if takes == "pose":
            self.what.addItems(list(posing.POSES))
        elif takes == "hand":
            self.what.addItems(list(hands.PRESETS))
        else:
            self.sync()

    # -- the list of steps ------------------------------------------------------------------------------
    def add_step(self):
        kind = self.action.currentData()
        takes = ACTIONS[kind][1]
        if takes == "frames":
            step = {"wait": int(self.frames.value())}
        else:
            what = self.what.currentText()
            if not what:
                self.report.setText("Pick what the step acts on first.")
                return None
            step = {kind: what}
            if kind == "walk_to" and self.gait.currentText() != "Walk":
                step["gait"] = self.gait.currentText().upper()
            if kind == "aim":
                step["support"] = True
        self.steps.append(step)
        self._refresh()
        return step

    def _refresh(self):
        self.list.clear()
        for n, step in enumerate(self.steps):
            self.list.addItem(f"{n + 1}.  {describe(step)}")

    def _move(self, d):
        i = self.list.currentRow()
        j = i + d
        if 0 <= i < len(self.steps) and 0 <= j < len(self.steps):
            self.steps[i], self.steps[j] = self.steps[j], self.steps[i]
            self._refresh()
            self.list.setCurrentRow(j)

    def _remove(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.steps):
            del self.steps[i]
            self._refresh()

    def _clear(self):
        self.steps = []
        self._refresh()

    def animate(self):
        who = self.who.currentText()
        if not who:
            self.report.setText("Add a person first (Add ▸ Human).")
            return None
        if not self.steps:
            self.report.setText("Add some steps first.")
            return None
        try:
            out = operators.call("human.act", raise_errors=True, object=who, steps=list(self.steps))
        except ValueError as exc:
            self.report.setText(str(exc))
            self.report.setStyleSheet("color: #e0a040;")
            return None
        except Exception as exc:     # never break the editor
            log.error(f"Animate failed: {exc}")
            return None
        parts = [f"{s['step']}: {s['from']:.0f}–{s['to']:.0f}" + (f" ({s['note']})" if s.get("note") else "")
                 for s in out["steps"]]
        self.report.setText(f"Animated {who} from frame {out['start']:.0f} to {out['end']:.0f}.  " + ",  ".join(parts))
        self.report.setStyleSheet(f"color: {theme.TEXT};")
        return out

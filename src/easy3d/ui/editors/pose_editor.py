"""Pose Editor: pose a human by picking a ready-made pose, by goals, or bone by bone.

Left, the pose library (core/posing.py POSES): one click poses the active human to fit its body.
Middle, the bones: pick one and turn it with X / Y / Z sliders (degrees about the body's own axes;
dragging is live, letting go makes one undo step). Right, goals: pick an object, then send a hand
or a foot to it, make the head look at it, or aim at it (with the gun the hand holds).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
                               QPushButton, QSlider, QSplitter, QVBoxLayout, QWidget)

from ...core import events, humanoid, log, operators, posing
from .. import theme
from ..widgets import EditorHeader

BONE_LABELS = {"pelvis": "Hips", "spine": "Spine", "chest": "Chest", "neck": "Neck", "head": "Head",
               "upper_arm": "Upper arm", "forearm": "Forearm", "hand": "Hand", "thigh": "Thigh", "shin": "Shin",
               "foot": "Foot"}


def bone_label(b):
    base, _, side = b.partition(".")
    name = BONE_LABELS.get(base, base)
    return f"{name} ({'left' if side == 'L' else 'right'})" if side else name


class PoseEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._target_name = None
        self._drag_start = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = EditorHeader()
        title = QLabel("🕺  Pose Editor")
        title.setStyleSheet("font-weight: 600;")
        head.add(title)
        self.target_label = head.add(QLabel(""))
        self.target_label.setStyleSheet(f"color: {theme.TEXT_DIM};")
        head.add_stretch()
        for text, tip, fn in (("Mirror L → R", "Copy the left side's pose to the right, mirrored",
                               lambda: self._mirror("L")),
                              ("Mirror R → L", "Copy the right side's pose to the left, mirrored",
                               lambda: self._mirror("R")),
                              ("Reset", "Back to standing straight", lambda: self._preset("STAND")),
                              ("◆ Key Pose", "Key every posed bone at the current frame", self._key)):
            b = head.add(QPushButton(text))
            b.setToolTip(tip)
            b.clicked.connect(fn)
        lay.addWidget(head)

        split = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(split, 1)

        # library
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(8, 6, 8, 6)
        ll.addWidget(self._caption("POSES"))
        grid = QGridLayout()
        grid.setSpacing(3)
        for i, (name, (_fn, doc)) in enumerate(posing.POSES.items()):
            b = QPushButton(name.replace("_", " ").title())
            b.setToolTip(doc)
            b.setStyleSheet("padding: 3px 6px;")
            b.clicked.connect(lambda _=False, n=name: self._preset(n))
            grid.addWidget(b, i // 2, i % 2)
        ll.addLayout(grid)
        ll.addStretch(1)
        split.addWidget(left)

        # bones
        mid = QWidget()
        ml = QHBoxLayout(mid)
        ml.setContentsMargins(8, 6, 8, 6)
        self.bones = QListWidget()
        for b in humanoid.BONES:
            self.bones.addItem(bone_label(b))
        self.bones.setCurrentRow(humanoid.INDEX["upper_arm.R"])
        self.bones.currentRowChanged.connect(lambda *_: self.sync())
        self.bones.setMaximumWidth(170)
        ml.addWidget(self.bones)
        sl = QGridLayout()
        sl.setVerticalSpacing(4)
        self.axis = {}
        tips = {"X": "Tip forward (+) or back (-)", "Y": "Roll / swing sideways", "Z": "Turn left (+) or right (-)"}
        for r, ax in enumerate("XYZ"):
            lab = QLabel(ax)
            lab.setStyleSheet(f"color: {(theme.AXIS_X, theme.AXIS_Y, theme.AXIS_Z)[r]}; font-weight: 600;")
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(-180, 180)
            s.setToolTip(tips[ax])
            v = QLabel("0°")
            v.setFixedWidth(42)
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            s.valueChanged.connect(lambda _v, a=ax: self._moved(a))
            s.sliderPressed.connect(self._drag_begin)
            s.sliderReleased.connect(self._drag_end)
            sl.addWidget(lab, r, 0)
            sl.addWidget(s, r, 1)
            sl.addWidget(v, r, 2)
            self.axis[ax] = (s, v)
        zero = QPushButton("Straighten this bone")
        zero.clicked.connect(self._zero_bone)
        sl.addWidget(zero, 3, 1)
        sl.setRowStretch(4, 1)
        holder = QWidget()
        holder.setLayout(sl)
        ml.addWidget(holder, 1)
        split.addWidget(mid)

        # goals
        right = QFrame()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 6, 8, 6)
        rl.addWidget(self._caption("GOALS"))
        self.goal = QComboBox()
        self.goal.setToolTip("The object to reach, look at or aim at")
        rl.addWidget(self.goal)
        g = QGridLayout()
        g.setSpacing(3)
        for i, (text, tip, fn) in enumerate((
                ("Right hand →", "Put the right hand on it", lambda: self._reach("arm.R")),
                ("Left hand →", "Put the left hand on it", lambda: self._reach("arm.L")),
                ("Right foot →", "Put the right foot on it", lambda: self._reach("leg.R")),
                ("Left foot →", "Put the left foot on it", lambda: self._reach("leg.L")),
                ("Look at", "Turn the head towards it", self._look),
                ("Aim at", "Point the right arm (and its gun) at it", self._aim))):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            g.addWidget(b, i // 2, i % 2)
        rl.addLayout(g)
        self.support = QCheckBox("Both hands on the gun")
        self.support.setChecked(True)
        rl.addWidget(self.support)
        self.report = QLabel("")
        self.report.setWordWrap(True)
        self.report.setStyleSheet(f"color: {theme.TEXT_DIM};")
        rl.addWidget(self.report)
        rl.addStretch(1)
        split.addWidget(right)
        split.setSizes([260, 520, 300])

        for topic in ("selection", "scene", "undo", "object", "frame"):
            events.subscribe(topic, lambda *_: self.sync())
        self.sync()

    @staticmethod
    def _caption(text):
        lab = QLabel(text)
        lab.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 10px; letter-spacing: 1px;")
        return lab

    # -- target ---------------------------------------------------------------------------------------
    def target(self):
        scene = self.ctx.scene
        act = scene.active
        if act is not None and act.type == "HUMAN" and act in scene.objects:
            self._target_name = act.name
            return act
        return next((o for o in scene.objects if o.name == self._target_name and o.type == "HUMAN"), None)

    def bone(self):
        return humanoid.BONES[max(0, self.bones.currentRow())]

    def sync(self):
        if self._drag_start is not None:
            return
        obj = self.target()
        self.target_label.setText(f"  posing {obj.name}" if obj is not None else "  select a human")
        rot = (obj.props.get("pose") or {}).get(self.bone(), (0.0, 0.0, 0.0)) if obj is not None else (0, 0, 0)
        for (s, v), val in zip(self.axis.values(), rot):
            s.blockSignals(True)
            s.setValue(int(round(float(val))))
            s.blockSignals(False)
            v.setText(f"{float(val):.0f}°")
            s.setEnabled(obj is not None)
        cur = self.goal.currentText()
        names = [o.name for o in self.ctx.scene.objects if o is not obj and not o.props.get("ground")]
        self.goal.blockSignals(True)
        self.goal.clear()
        self.goal.addItems(names)
        if cur in names:
            self.goal.setCurrentText(cur)
        self.goal.blockSignals(False)

    # -- calls ----------------------------------------------------------------------------------------
    def _call(self, op, **kw):
        res = operators.call(op, **kw)
        if isinstance(res, dict) and res.get("error"):
            log.warn(res["error"])
            self.report.setText(res["error"])
        return res

    def _preset(self, name):
        obj = self.target()
        if obj is not None:
            self._call("human.pose_preset", object=obj.name, pose=name, keep_hands=False)
            self.sync()

    def _mirror(self, side):
        obj = self.target()
        if obj is not None:
            self._call("human.pose_mirror", object=obj.name, from_side=side)

    def _key(self):
        obj = self.target()
        if obj is None:
            return
        pose = obj.props.get("pose") or {}
        if not pose:
            self.report.setText("Nothing posed to key.")
            return
        self._call("human.pose", object=obj.name, pose=pose, keyframe=float(self.ctx.scene.frame_current))
        self.report.setText(f"Keyed {len(pose)} bones at frame {self.ctx.scene.frame_current}.")

    def _values(self):
        return [float(s.value()) for s, _ in self.axis.values()]

    def _drag_begin(self):
        obj = self.target()
        if obj is not None:
            self._drag_start = dict(obj.props.get("pose") or {})

    def _moved(self, ax):
        s, v = self.axis[ax]
        v.setText(f"{s.value()}°")
        obj = self.target()
        if obj is None:
            return
        if self._drag_start is not None:   # live; the release makes the undo step
            pose = dict(obj.props.get("pose") or {})
            pose[self.bone()] = self._values()
            obj.props["pose"] = pose
            events.emit("redraw")
        else:
            self._call("human.pose", object=obj.name, pose={self.bone(): self._values()})

    def _drag_end(self):
        obj = self.target()
        start, self._drag_start = self._drag_start, None
        if obj is None or start is None:
            return
        obj.props["pose"] = start
        self._call("human.pose", object=obj.name, pose={self.bone(): self._values()})
        self.sync()

    def _zero_bone(self):
        obj = self.target()
        if obj is None:
            return
        pose = dict(obj.props.get("pose") or {})
        pose.pop(self.bone(), None)
        self._call("human.pose", object=obj.name, pose=pose, replace=True)

    def _goal(self):
        return self.goal.currentText() or None

    def _reach(self, limb):
        obj, goal = self.target(), self._goal()
        if obj is None or goal is None:
            return
        res = self._call("human.reach", object=obj.name, limb=limb, target=goal)
        if isinstance(res, dict) and "reached" in res:
            self.report.setText("Reached." if res["reached"] else
                                f"Out of reach by {res['short_by_m'] * 100:.0f} cm: move {obj.name} closer.")

    def _look(self):
        obj, goal = self.target(), self._goal()
        if obj is not None and goal is not None:
            self._call("human.look_at", object=obj.name, target=goal)

    def _aim(self):
        obj, goal = self.target(), self._goal()
        if obj is None or goal is None:
            return
        res = self._call("human.aim", object=obj.name, side="R", target=goal, support=self.support.isChecked())
        if isinstance(res, dict):
            self.report.setText(res.get("note") or f"On target (off by {res.get('miss_m', 0) * 100:.0f} cm).")

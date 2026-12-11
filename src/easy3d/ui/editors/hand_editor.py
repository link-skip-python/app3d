"""Hand Editor: mould a human's fingers and make it hold things (core/hands.py, core/grip.py).

Left, ready-made hand shapes (fist, point, grip...). Middle, a slider per finger (curl) and the
spread, with a drawing of the hand that bends as they move; dragging shapes the human in the
viewport live, letting go makes one undo step. Right, holding: pick an object, Hold puts it in the
hand (turned so its grip lies across the palm) and closes the fingers until they touch it, Grip
closes the fingers on what is already there, and Check says finger by finger whether the hand
really holds it (touching, a gap in millimetres, or sunk into it).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QSlider, QSplitter, QVBoxLayout, QWidget)

from ...core import events, hands, log, operators
from .. import theme
from ..widgets import EditorHeader

STEPS = 100
GOOD, BAD, WARN = "#5fbf6f", "#e0605a", "#e0a040"
LABELS = {"thumb": "Thumb", "index": "Index", "middle": "Middle", "ring": "Ring", "pinky": "Pinky",
          "spread": "Spread"}
PRESET_TIPS = {
    "RELAXED": "A hand at rest, fingers gently curled", "OPEN": "Fingers straight and spread wide",
    "FLAT": "Fingers straight and together", "FIST": "A closed fist", "GRIP": "Closed around a handle "
    "(use Hold to fit an actual object)", "TRIGGER": "Holding a gun, finger on the trigger",
    "POINT": "Pointing with the index finger", "PINCH": "Thumb and index pinching", "PEACE": "Index and middle up",
    "THUMBS_UP": "A fist with the thumb up",
}


class HandDiagram(QWidget):
    """A hand seen from the palm side whose fingers bend with the curls (a quick visual check)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.values = {k: 0.0 for k in hands.KEYS}
        self.verdict = {}
        self.side = "R"
        self.setMinimumSize(150, 170)

    def set_values(self, values, side, verdict=None):
        self.values = {k: float(values.get(k, 0.0)) for k in hands.KEYS}
        self.side = side
        self.verdict = verdict or {}
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = min(w / 150.0, h / 170.0)
        p.translate(w / 2, h * 0.62)
        p.scale(s, s)
        if self.side == "L":
            p.scale(-1, 1)
        skin = QColor(theme.ACCENT)
        skin.setAlpha(60)
        p.setPen(QPen(QColor(theme.TEXT_DIM), 1.5))
        p.setBrush(skin)
        palm = QPainterPath()
        palm.addRoundedRect(QRectF(-34, -30, 64, 62), 16, 16)
        p.drawPath(palm)
        spread = self.values.get("spread", 0.0)
        bases = {"index": (-24, -30, -3.0), "middle": (-7, -32, 0.0), "ring": (9, -31, 2.0), "pinky": (24, -26, 5.0)}
        lengths = {"index": (24, 15, 12), "middle": (27, 17, 13), "ring": (25, 16, 12), "pinky": (19, 12, 10)}
        fan = {"index": -11, "middle": 0, "ring": 7, "pinky": 16}
        for f, (x, y, rest) in bases.items():
            ang = math.radians(-90 + rest + fan[f] * spread)
            self._finger(p, f, QPointF(x, y), ang, lengths[f], hands._CURL[f])
        # the thumb comes off the side of the palm
        self._finger(p, "thumb", QPointF(-30, 18), math.radians(-150 - 26 * spread), (20, 16, 13),
                     hands._CURL["thumb"])

    def _finger(self, p, f, at, ang, lengths, degs):
        c = self.values.get(f, 0.0)
        state = self.verdict.get(f)
        color = {"touching": GOOD, "inside": BAD}.get(state, theme.TEXT)
        pen = QPen(QColor(color), 9 if f != "pinky" else 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        pt = at
        a = ang
        # curling folds the finger towards the viewer: drawn as a shortening plus a turn
        for k, ln in enumerate(lengths):
            bend = math.radians(degs[k] * c)
            a_seg = a + bend * (0.08 if f != "thumb" else -0.45)
            ln2 = ln * max(0.25, math.cos(bend * 0.85) if c > 0 else 1.0)
            nxt = QPointF(pt.x() + math.cos(a_seg) * ln2, pt.y() + math.sin(a_seg) * ln2)
            p.drawLine(pt, nxt)
            pt, a = nxt, a_seg


class _Slider:
    def __init__(self, key, lo, hi):
        self.key, self.lo = key, lo
        self.label = QLabel(LABELS[key])
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(lo * STEPS), int(hi * STEPS))
        self.slider.setMinimumWidth(70)
        self.slider.setToolTip("Spread the fingers apart (0 together, 1 wide)" if key == "spread" else
                               f"Curl the {key}: 0 straight, 1 closed, below 0 bent back")
        self.value = QLabel("0.00")
        self.value.setFixedWidth(40)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def set(self, v):
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(v * STEPS)))
        self.slider.blockSignals(False)
        self.show(v)

    def show(self, v):
        self.value.setText(f"{v:.2f}")
        self.value.setStyleSheet(f"color: {theme.ACCENT if abs(v) > 1e-6 else theme.TEXT_DIM};")

    def get(self):
        return self.slider.value() / STEPS


class HandEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._target_name = None
        self._drag_start = None
        self.side = "R"
        self._verdict = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = EditorHeader()
        title = QLabel("✋  Hand Editor")
        title.setStyleSheet("font-weight: 600;")
        head.add(title)
        self.target_label = head.add(QLabel(""))
        self.target_label.setStyleSheet(f"color: {theme.TEXT_DIM};")
        head.add_stretch()
        self.side_group = QButtonGroup(self)
        self.side_buttons = {}
        for key, text in (("L", "Left hand"), ("R", "Right hand"), ("BOTH", "Both")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setToolTip({"L": "Edit the human's left hand", "R": "Edit the human's right hand",
                          "BOTH": "Edit both hands the same"}[key])
            self.side_group.addButton(b)
            b.clicked.connect(lambda _=False, k=key: self._set_side(k))
            head.add(b)
            self.side_buttons[key] = b
        self.side_buttons["R"].setChecked(True)
        mirror = head.add(QPushButton("Mirror ⇄"))
        mirror.setToolTip("Copy this hand's fingers to the other hand")
        mirror.clicked.connect(self._mirror)
        key = head.add(QPushButton("◆ Key"))
        key.setToolTip("Key the fingers at the current frame (hand.<side>.<finger> channels), so hands animate")
        key.clicked.connect(self._key)
        lay.addWidget(head)

        split = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(split, 1)

        # presets
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(8, 6, 8, 6)
        hdr = QLabel("SHAPES")
        hdr.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 10px; letter-spacing: 1px;")
        ll.addWidget(hdr)
        grid = QGridLayout()
        grid.setSpacing(3)
        for i, name in enumerate(hands.PRESETS):
            b = QPushButton(name.replace("_", " ").title())
            b.setToolTip(PRESET_TIPS.get(name, ""))
            b.setStyleSheet("padding: 3px 6px;")
            b.clicked.connect(lambda _=False, n=name: self._preset(n))
            grid.addWidget(b, i // 2, i % 2)
        ll.addLayout(grid)
        ll.addStretch(1)
        split.addWidget(left)

        # sliders + diagram
        mid = QWidget()
        ml = QHBoxLayout(mid)
        ml.setContentsMargins(8, 6, 8, 6)
        sl = QGridLayout()
        sl.setHorizontalSpacing(6)
        sl.setVerticalSpacing(4)
        self.sliders = {}
        for r, k in enumerate(hands.KEYS):
            lo, hi = (hands.SPREAD_MIN, hands.SPREAD_MAX) if k == "spread" else (hands.CURL_MIN, hands.CURL_MAX)
            row = _Slider(k, lo, hi)
            row.slider.valueChanged.connect(lambda _v, kk=k: self._moved(kk))
            row.slider.sliderPressed.connect(self._drag_begin)
            row.slider.sliderReleased.connect(self._drag_end)
            sl.addWidget(row.label, r, 0)
            sl.addWidget(row.slider, r, 1)
            sl.addWidget(row.value, r, 2)
            self.sliders[k] = row
        sl.setRowStretch(len(hands.KEYS), 1)
        holder = QWidget()
        holder.setLayout(sl)
        ml.addWidget(holder, 3)
        self.diagram = HandDiagram()
        self.diagram.setToolTip("The hand from the palm side. After Check: green fingers touch the object, red "
                                "ones go through it")
        ml.addWidget(self.diagram, 2)
        split.addWidget(mid)

        # holding
        right = QFrame()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 6, 8, 6)
        hdr = QLabel("HOLD AN OBJECT")
        hdr.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 10px; letter-spacing: 1px;")
        rl.addWidget(hdr)
        self.item = QComboBox()
        self.item.setToolTip("The object to hold")
        rl.addWidget(self.item)
        row = QHBoxLayout()
        for text, tip, fn in (("Hold", "Put the object in the hand (its grip across the palm), attach it so it "
                                       "follows the hand, and close the fingers until they touch it", self._hold),
                              ("Grip", "Close the fingers on the object already in the hand", self._grip),
                              ("Release", "Let go: the object stops following the hand", self._release),
                              ("Check", "Does the hand really hold it? Finger by finger", self._check)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        rl.addLayout(row)
        self.report = QLabel("")
        self.report.setWordWrap(True)
        self.report.setTextFormat(Qt.TextFormat.RichText)
        self.report.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        rl.addWidget(self.report, 1)
        split.addWidget(right)
        split.setSizes([220, 520, 320])

        for topic in ("selection", "scene", "undo", "object", "frame"):
            events.subscribe(topic, lambda *_: self.sync())
        self.sync()

    # -- target ---------------------------------------------------------------------------------------
    def target(self):
        scene = self.ctx.scene
        act = scene.active
        if act is not None and act.type == "HUMAN" and act in scene.objects:
            self._target_name = act.name
            return act
        return next((o for o in scene.objects if o.name == self._target_name and o.type == "HUMAN"), None)

    def _sides(self):
        return ["L", "R"] if self.side == "BOTH" else [self.side]

    def _shown_side(self):
        return "R" if self.side == "BOTH" else self.side

    def sync(self):
        if self._drag_start is not None:
            return
        obj = self.target()
        ok = obj is not None and self._has_fingers(obj)
        if obj is None:
            self.target_label.setText("  select a human")
        elif not ok:
            self.target_label.setText(f"  {obj.name}: this body has no finger joints")
        else:
            self.target_label.setText(f"  editing {obj.name}")
        vals = {}
        if ok:
            vals = {k: hands.get(obj, self._shown_side(), k) for k in hands.KEYS}
        for k, row in self.sliders.items():
            row.set(vals.get(k, 0.0))
            row.slider.setEnabled(ok)
        self.diagram.set_values(vals, self._shown_side(), self._verdict)
        current = self.item.currentText()
        self.item.blockSignals(True)
        self.item.clear()
        names = [o.name for o in self.ctx.scene.objects
                 if o.type not in ("HUMAN", "CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD", "SPEAKER")
                 and not o.props.get("ground")]
        self.item.addItems(names)
        if current in names:
            self.item.setCurrentText(current)
        else:   # prefer what the hand already holds
            held = next((o.name for o in self.ctx.scene.objects
                         if (o.props.get("held_by") or {}).get("human") == (obj.name if obj else None)), None)
            if held:
                self.item.setCurrentText(held)
        self.item.blockSignals(False)

    @staticmethod
    def _has_fingers(obj):
        from ...core import humanoid
        try:
            return bool(hands.rest_of(humanoid.rig_of(obj)))
        except Exception:   # a broken body must not break the editor
            return False

    def _set_side(self, side):
        self.side = side
        self._verdict = {}
        self.sync()

    # -- fingers --------------------------------------------------------------------------------------
    def _call(self, op, **kw):
        res = operators.call(op, **kw)
        if isinstance(res, dict) and res.get("error"):
            log.warn(res["error"])
            self.report.setText(f"<span style='color:#e0605a'>{res['error']}</span>")
        return res

    def _preset(self, name):
        obj = self.target()
        if obj is None:
            return
        self._verdict = {}
        self._call("human.hand", object=obj.name, side=self.side, preset=name)
        self.sync()

    def _values(self):
        return {k: row.get() for k, row in self.sliders.items()}

    def _drag_begin(self):
        obj = self.target()
        if obj is not None:
            self._drag_start = {s: dict(v) for s, v in (obj.props.get("hands") or {}).items()}

    def _moved(self, key):
        row = self.sliders[key]
        row.show(row.get())
        obj = self.target()
        if obj is None:
            return
        vals = self._values()
        self.diagram.set_values(vals, self._shown_side())
        if self._drag_start is not None:   # live; the release makes the undo step
            for s in self._sides():
                hands.set_values(obj, s, {key: vals[key]})
            events.emit("redraw")
        else:
            self._call("human.hand", object=obj.name, side=self.side, **{key: vals[key]})

    def _drag_end(self):
        obj = self.target()
        start, self._drag_start = self._drag_start, None
        if obj is None or start is None:
            return
        obj.props["hands"] = start
        self._call("human.hand", object=obj.name, side=self.side, **self._values())
        self.sync()

    def _mirror(self):
        obj = self.target()
        if obj is None or self.side == "BOTH":
            return
        other = "L" if self.side == "R" else "R"
        vals = {k: hands.get(obj, self.side, k) for k in hands.KEYS}
        self._call("human.hand", object=obj.name, side=other, **vals)

    def _key(self):
        obj = self.target()
        if obj is None:
            return
        self._call("human.hand", object=obj.name, side=self.side, keyframe=float(self.ctx.scene.frame_current),
                   **self._values())

    # -- holding --------------------------------------------------------------------------------------
    def _item(self):
        name = self.item.currentText()
        return name or None

    def _one_side(self):
        if self.side == "BOTH":
            self.report.setText("Pick the left or the right hand to hold something.")
            return None
        return self.side

    def _hold(self):
        obj, item, side = self.target(), self._item(), self._one_side()
        if obj is None or item is None or side is None:
            return
        res = self._call("human.hold", object=obj.name, item=item, side=side)
        if isinstance(res, dict) and "verdict" in res:
            self._check()

    def _grip(self):
        obj, item, side = self.target(), self._item(), self._one_side()
        if obj is None or item is None or side is None:
            return
        res = self._call("human.grip", object=obj.name, item=item, side=side)
        if isinstance(res, dict) and "verdict" in res:
            self._check()

    def _release(self):
        item = self._item()
        if item is not None:
            self._call("human.release", item=item)
            self._verdict = {}
            self.report.setText(f"{item} released.")
            self.sync()

    def _check(self):
        from ...core import grip
        obj, item, side = self.target(), self._item(), self._one_side()
        if obj is None or item is None or side is None:
            return
        try:
            c = grip.check(obj, grip.find(self.ctx.scene, item), side)
        except ValueError as exc:
            self.report.setText(f"<span style='color:#e0605a'>{exc}</span>")
            return
        good = c["verdict"] == "holding"
        color = "#5fbf6f" if good else "#e0a040"
        rows = []
        self._verdict = {}
        for f, v in c["fingers"].items():
            if v["inside"]:
                state, txt = "inside", "<span style='color:#e0605a'>goes through it</span>"
            elif v["touching"]:
                state, txt = "touching", "<span style='color:#5fbf6f'>touching</span>"
            else:
                state = None
                txt = f"{v['gap_mm']:.0f} mm away" if v["gap_mm"] is not None else "far away"
            self._verdict[f] = state
            rows.append(f"<tr><td>{LABELS[f]}</td><td>&nbsp;{txt}</td></tr>")
        palm = f"palm {c['palm_gap_mm']:.0f} mm away" if c["palm_gap_mm"] is not None else ""
        self.report.setText(f"<b style='color:{color}'>{c['verdict'].upper()}</b> &nbsp;{palm}"
                            f"<table>{''.join(rows)}</table>"
                            + (f"<p style='color:{theme.TEXT_DIM}'>{c['advice']}</p>" if c["advice"] else ""))
        self.diagram.set_values({k: hands.get(obj, side, k) for k in hands.KEYS}, side, self._verdict)

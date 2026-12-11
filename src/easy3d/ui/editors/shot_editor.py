"""Shot Editor: point the camera by naming the shot.

Pick what the shot is of, then click a shot size (Wide .. Extreme close-up) or an angle (Front,
Three-quarter, Side, Back, High, Low, Top, Over the shoulder): camera.frame (core/shots.py) places
and aims the scene camera. Lens buttons change how wide the camera sees and re-frame.
"""

from __future__ import annotations

from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from ...core import events, light_rigs, log, operators, shots
from .. import theme
from ..widgets import EditorHeader

SHOT_LABELS = {"EXTREME_WIDE": "Extreme wide", "WIDE": "Wide", "FULL": "Full", "MEDIUM": "Medium",
               "MEDIUM_CLOSE": "Medium close", "CLOSE_UP": "Close-up", "EXTREME_CLOSE_UP": "Extreme close-up"}
ANGLE_LABELS = {"FRONT": "Front", "THREE_QUARTER": "Three-quarter", "SIDE": "Side", "BACK": "Back",
                "HIGH": "High (looking down)", "LOW": "Low (looking up)", "TOP": "Top", "OVER_SHOULDER": "Over the shoulder"}
LIGHT_LABELS = {"THREE_POINT": "Three-point", "TWO_POINT": "Two-point", "REMBRANDT": "Rembrandt",
                "BUTTERFLY": "Butterfly", "SPLIT": "Split", "RIM": "Rim only", "SOFT": "Soft", "HORROR": "Horror",
                "NEON": "Neon"}
LENSES = ((24, "24 mm wide"), (35, "35 mm"), (50, "50 mm normal"), (85, "85 mm portrait"))
CAMERA_LESS = ("CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD", "SPEAKER")


class ShotEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.shot = "MEDIUM"
        self.angle = "THREE_QUARTER"
        self.lens = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = EditorHeader()
        title = QLabel("🎬  Shot Editor")
        title.setStyleSheet("font-weight: 600;")
        head.add(title)
        head.add(QLabel("  Of:"))
        self.subject = head.add(QComboBox())
        self.subject.setMinimumWidth(150)
        self.subject.setToolTip("What the shot is of")
        head.add(QLabel("  Over:"))
        self.over = head.add(QComboBox())
        self.over.setMinimumWidth(130)
        self.over.setToolTip("For an over-the-shoulder shot: the person the camera looks past")
        self.left = head.add(QCheckBox("From its left"))
        self.left.setToolTip("Take the angle from the subject's left instead of its right")
        head.add_stretch()
        lay.addWidget(head)

        body = QWidget()
        g = QVBoxLayout(body)
        g.setContentsMargins(10, 8, 10, 8)
        g.setSpacing(8)
        self.shot_buttons = self._row(g, "SHOT SIZE", SHOT_LABELS, self._pick_shot, shots.SHOTS)
        self.angle_buttons = self._row(g, "ANGLE", ANGLE_LABELS, self._pick_angle, None)
        lens_row = QHBoxLayout()
        lens_row.addWidget(self._caption("LENS"))
        self.lens_group = QButtonGroup(self)
        for mm, text in LENSES:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setToolTip(f"A {mm} mm lens, then frame the shot again")
            b.clicked.connect(lambda _=False, m=mm: self._pick_lens(m))
            self.lens_group.addButton(b, mm)
            lens_row.addWidget(b)
        lens_row.addStretch(1)
        g.addLayout(lens_row)
        self.light_buttons = self._row(g, "LIGHTING", LIGHT_LABELS, self._light,
                                       {k: v[0] for k, v in light_rigs.STYLES.items()})
        self.report = QLabel("Pick what the shot is of, then a shot size, an angle or a lighting style.")
        self.report.setWordWrap(True)
        self.report.setStyleSheet(f"color: {theme.TEXT_DIM};")
        g.addWidget(self.report)
        g.addStretch(1)
        lay.addWidget(body, 1)
        self.shot_buttons["MEDIUM"].setChecked(True)
        self.angle_buttons["THREE_QUARTER"].setChecked(True)

        for topic in ("scene", "undo", "selection"):
            events.subscribe(topic, lambda *_: self.sync())
        self.sync()

    @staticmethod
    def _caption(text):
        lab = QLabel(text)
        lab.setFixedWidth(84)
        lab.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 10px; letter-spacing: 1px;")
        return lab

    def _row(self, parent, caption, labels, fn, tips):
        row = QHBoxLayout()
        row.addWidget(self._caption(caption))
        grid = QGridLayout()
        grid.setSpacing(4)
        group = QButtonGroup(self)
        buttons = {}
        for i, (key, text) in enumerate(labels.items()):
            b = QPushButton(text)
            b.setCheckable(True)
            if tips:
                b.setToolTip(tips[key][0].upper() + tips[key][1:])
            b.clicked.connect(lambda _=False, k=key: fn(k))
            group.addButton(b)
            grid.addWidget(b, i // 4, i % 4)
            buttons[key] = b
        row.addLayout(grid, 1)
        parent.addLayout(row)
        return buttons

    # -- the lists ---------------------------------------------------------------------------------
    def sync(self):
        try:
            objs = [o for o in self.ctx.scene.objects if o.type not in CAMERA_LESS and not o.props.get("ground")]
        except RuntimeError:
            return
        names = [o.name for o in objs]
        people = [o.name for o in objs if o.type == "HUMAN"]
        active = self.ctx.scene.active
        want = self.subject.currentText() or (active.name if active is not None and active.name in names else "")
        self._fill(self.subject, names, want)
        self._fill(self.over, [""] + people, self.over.currentText())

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

    # -- actions -------------------------------------------------------------------------------------
    def _pick_shot(self, key):
        self.shot = key
        self.frame()

    def _pick_angle(self, key):
        self.angle = key
        self.frame()

    def _pick_lens(self, mm):
        self.lens = mm
        self.frame()

    def _light(self, style):
        subject = self.subject.currentText()
        if not subject:
            self.report.setText("Add something to light first.")
            return None
        try:
            out = operators.call("light.rig", raise_errors=True, subjects=[subject], style=style,
                                 side=-1 if self.left.isChecked() else 1)
        except ValueError as exc:
            self.report.setText(str(exc))
            return None
        self.report.setText(f"{LIGHT_LABELS[style]} lighting: {', '.join(out['lights'])}. "
                            f"{out['description']}." + (" (Replaced the last rig.)" if out["replaced"] else ""))
        self.report.setStyleSheet(f"color: {theme.TEXT};")
        return out

    def frame(self):
        subject = self.subject.currentText()
        if not subject:
            self.report.setText("Add something to film first: there is nothing in the scene to point at.")
            return None
        kw = dict(subjects=[subject], shot=self.shot, angle=self.angle, side=-1 if self.left.isChecked() else 1)
        if self.over.currentText():
            kw["over"] = self.over.currentText()
        if self.lens:
            kw["lens"] = self.lens
        try:
            out = operators.call("camera.frame", raise_errors=True, **kw)
        except ValueError as exc:
            self.report.setText(str(exc))
            self.report.setStyleSheet(f"color: {theme.TEXT_DIM};")
            return None
        except Exception as exc:     # never break the editor
            log.error(f"Shot failed: {exc}")
            return None
        text = (f"{SHOT_LABELS[self.shot]}, {ANGLE_LABELS[self.angle].lower()}: {out['camera']} is "
                f"{out['distance_m']:.1f} m away with a {out['lens']:.0f} mm lens.")
        if out.get("note"):
            text += "  " + out["note"] + "."
        self.report.setText(text)
        self.report.setStyleSheet(f"color: {'#e0a040' if out.get('blocked_by') else theme.TEXT};")
        return out

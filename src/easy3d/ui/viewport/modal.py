"""Blender-style modal transforms: G / R / S, X / Y / Z axis constraints.

Confirm with Left Mouse or Enter, cancel with Right Mouse or Esc.
TODO(impl): typed numeric input, Shift precision, Ctrl snapping, view-axis rotation.
"""

import math

from PySide6.QtCore import QPointF

from ...core import events
from ...core.mathutils import Vec3

AXES = {"X": Vec3(1, 0, 0), "Y": Vec3(0, 1, 0), "Z": Vec3(0, 0, 1)}
LABELS = {"MOVE": "Move", "ROTATE": "Rotate", "SCALE": "Scale"}


class ModalTransform:
    def __init__(self, viewport, kind, start_pos: QPointF, axis=None, release_confirms=False):
        self.vp = viewport
        self.kind = kind
        self.axis = axis
        self.release_confirms = release_confirms
        self.objs = list(viewport.ctx.scene.selected)
        self.orig = [(o.location.copy(), o.rotation.copy(), o.scale.copy()) for o in self.objs]
        n = max(1, len(self.objs))
        self.center = Vec3(sum(o.location.x for o in self.objs) / n,
                           sum(o.location.y for o in self.objs) / n,
                           sum(o.location.z for o in self.objs) / n)
        self.start = QPointF(start_pos)
        self.pos = QPointF(start_pos)
        self.value_text = ""

    @property
    def valid(self):
        return bool(self.objs)

    def set_axis(self, axis):
        self.axis = None if self.axis == axis else axis
        self.update(self.pos)

    # -- core ----------------------------------------------------------------
    def _restore(self):
        for o, (loc, rot, scl) in zip(self.objs, self.orig):
            o.location, o.rotation, o.scale = loc.copy(), rot.copy(), scl.copy()

    def update(self, pos: QPointF):
        self.pos = QPointF(pos)
        self._restore()
        dx, dy = pos.x() - self.start.x(), pos.y() - self.start.y()
        if self.kind == "MOVE":
            self._move(dx, dy)
        elif self.kind == "ROTATE":
            self._rotate(pos)
        elif self.kind == "SCALE":
            self._scale(pos)
        events.emit("transform")

    def _move(self, dx, dy):
        if self.axis:
            a = AXES[self.axis]
            p0 = self.vp.to_screen(self.center)
            p1 = self.vp.to_screen(self.center + a)
            if p0 is None or p1 is None:
                return
            sx, sy = p1[0].x() - p0[0].x(), p1[0].y() - p0[0].y()
            len2 = sx * sx + sy * sy
            amount = (dx * sx + dy * sy) / len2 if len2 > 1e-6 else 0.0
            delta = a * amount
        else:
            hit = self.vp.to_screen(self.center)
            depth = hit[1] if hit else self.vp.cam.distance
            s = self.vp.cam.world_per_pixel(depth, self.vp.height())
            _, r, u = self.vp.cam.basis()
            delta = r * (dx * s) - u * (dy * s)
        for o, (loc, _, _) in zip(self.objs, self.orig):
            o.location = loc + delta
        self.value_text = f"D: {delta.x:.3f} m  {delta.y:.3f} m  {delta.z:.3f} m"

    def _rotate(self, pos):
        c = self.vp.to_screen(self.center)
        if c is None:
            return
        c = c[0]
        a0 = math.atan2(self.start.y() - c.y(), self.start.x() - c.x())
        a1 = math.atan2(pos.y() - c.y(), pos.x() - c.x())
        angle = -math.degrees(a1 - a0)
        axis = self.axis or "Z"   # TODO(impl): rotate around the view axis when unconstrained
        idx = "XYZ".index(axis)
        for o, (_, rot, _) in zip(self.objs, self.orig):
            r = rot.copy()
            r[idx] = r[idx] + angle
            o.rotation = r
        self.value_text = f"Rot: {angle:.1f}° along {axis}"

    def _scale(self, pos):
        c = self.vp.to_screen(self.center)
        if c is None:
            return
        c = c[0]
        d0 = max(4.0, math.hypot(self.start.x() - c.x(), self.start.y() - c.y()))
        d1 = math.hypot(pos.x() - c.x(), pos.y() - c.y())
        f = d1 / d0
        for o, (loc, _, scl) in zip(self.objs, self.orig):
            if self.axis:
                s = scl.copy()
                i = "XYZ".index(self.axis)
                s[i] = s[i] * f
                o.scale = s
            else:
                o.scale = scl * f
                o.location = self.center + (loc - self.center) * f
        self.value_text = f"Scale: {f:.3f}" + (f" along {self.axis}" if self.axis else "")

    def confirm(self):
        events.emit("transform")   # the viewport records the undo step (Viewport._finish_modal)

    def cancel(self):
        self._restore()
        events.emit("transform")

    def status_text(self):
        axis = f"  [{self.axis} axis]" if self.axis else ""
        return (f"{LABELS[self.kind]}  {self.value_text}{axis}    "
                "LMB/Enter confirm • RMB/Esc cancel • X/Y/Z constrain")

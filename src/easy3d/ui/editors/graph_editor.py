"""Graph Editor: the active object's F-curves over time, with their keys to select and drag.

Mouse: click a key to select it (Shift adds), drag selected keys to retime / change them (frames
snap to whole frames; hold Ctrl for free), drag on empty space to box-select, click empty space
to move the playhead, wheel zooms time (Ctrl + wheel zooms values), middle-drag pans.
Keys: Home frames everything, X / Delete removes the selected keys, T sets their interpolation,
A selects all (Alt+A none), N adds noise to the shown channels (camera shake).
"""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QLabel, QListWidget, QListWidgetItem, QMenu, QSplitter, \
    QVBoxLayout, QWidget

from ...core import anim, events
from .. import theme
from ..widgets import EditorHeader

COMPONENT_COLORS = ("#e5525f", "#7fcf3b", "#4c8df0", "#d9c34a")   # x / r, y / g, z / b, w
KEY_SIZE = 4.5


def _component_names(path, n):
    if path in ("location", "rotation", "scale") or n == 3:
        return "XYZ"[:n]
    return "RGBA"[:n] if n == 4 else [str(i) for i in range(n)]


class CurveView(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setMinimumHeight(120)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.f0, self.f1 = 0.0, 100.0      # visible frames
        self.v0, self.v1 = -1.0, 1.0       # visible values
        self.selected = set()               # (path, component, frame)
        self._drag = None
        self._framed_for = None

    # -- mapping -----------------------------------------------------------------------------
    def x(self, f):
        return (f - self.f0) / max(1e-9, self.f1 - self.f0) * self.width()

    def y(self, v):
        return self.height() - (v - self.v0) / max(1e-12, self.v1 - self.v0) * self.height()

    def frame_at(self, x):
        return self.f0 + x / max(1, self.width()) * (self.f1 - self.f0)

    def value_at(self, y):
        return self.v0 + (self.height() - y) / max(1, self.height()) * (self.v1 - self.v0)

    # -- data ----------------------------------------------------------------------------------
    def obj(self):
        return self.editor.ctx.scene.active

    def channels(self):
        """[(path, component, keys)] of the channels shown."""
        o = self.obj()
        if o is None:
            return []
        shown = self.editor.shown()
        out = []
        for path, comps in anim.curves(o).items():
            for i, keys in enumerate(comps):
                if keys and (shown is None or (path, i) in shown):
                    out.append((path, i, keys))
        return out

    def frame_all(self):
        chans = self.channels()
        s = self.editor.ctx.scene
        if not chans:
            self.f0, self.f1, self.v0, self.v1 = s.frame_start - 2, s.frame_end + 2, -1.0, 1.0
            self.update()
            return
        o = self.obj()
        fs = [k[0] for _, _, keys in chans for k in keys]
        lo_f, hi_f = min(fs + [s.frame_start]), max(fs + [s.frame_end])
        vals = []
        for path, i, keys in chans:
            mods = anim.modifiers(o, path)
            step = max(0.5, (hi_f - lo_f) / 200)
            f = lo_f
            while f <= hi_f:
                vals.append(anim._apply_modifiers(mods, i, keys, f, lambda q, k=keys: anim.evaluate_keys(k, q))
                            if mods else anim.evaluate_keys(keys, f))
                f += step
            vals += [k[1] for k in keys]
        lo_v, hi_v = min(vals), max(vals)
        pad_f = max(2.0, (hi_f - lo_f) * 0.05)
        pad_v = max(0.1, (hi_v - lo_v) * 0.12)
        self.f0, self.f1, self.v0, self.v1 = lo_f - pad_f, hi_f + pad_f, lo_v - pad_v, hi_v + pad_v
        self.update()

    def key_at(self, pos):
        best, best_d = None, 9.0
        for path, i, keys in self.channels():
            for k in keys:
                d = math.hypot(self.x(k[0]) - pos.x(), self.y(k[1]) - pos.y())
                if d < best_d:
                    best, best_d = (path, i, k[0]), d
        return best

    # -- painting --------------------------------------------------------------------------------
    def _grid(self, p):
        w, h = self.width(), self.height()
        font = QFont(self.font())
        font.setPointSizeF(8)
        p.setFont(font)
        span_f = self.f1 - self.f0
        step = next((s for s in (1, 2, 5, 10, 20, 50, 100, 250, 500, 1000, 5000) if s * w / span_f >= 50), 10000)
        f = math.floor(self.f0 / step) * step
        while f <= self.f1:
            x = self.x(f)
            p.setPen(QPen(QColor("#353535"), 1))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x + 3, h - 16, 60, 14), Qt.AlignmentFlag.AlignLeft, f"{f:g}")
            f += step
        span_v = self.v1 - self.v0
        raw = span_v / max(1, h / 40)
        mag = 10 ** math.floor(math.log10(max(raw, 1e-9)))
        vstep = next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw)
        v = math.floor(self.v0 / vstep) * vstep
        while v <= self.v1:
            y = self.y(v)
            p.setPen(QPen(QColor("#4a4a4a" if abs(v) < vstep * 1e-6 else "#323232"), 1))
            p.drawLine(QPointF(0, y), QPointF(w, y))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(4, y - 15, 80, 14), Qt.AlignmentFlag.AlignLeft, f"{v:.4g}")
            v += vstep

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#232323"))
        s = self.editor.ctx.scene
        # the scene's frame range, lighter
        p.fillRect(QRectF(self.x(s.frame_start), 0, self.x(s.frame_end) - self.x(s.frame_start), self.height()),
                   QColor("#272727"))
        self._grid(p)
        o = self.obj()
        chans = self.channels()
        if o is None or not chans:
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       "Select an animated object (insert keys with I) to see its curves")
        for path, i, keys in chans:
            color = QColor(COMPONENT_COLORS[i % len(COMPONENT_COLORS)])
            mods = anim.modifiers(o, path)
            path_ = QPainterPath()
            n = max(2, self.width() // 2)
            for k in range(n + 1):
                f = self.frame_at(k * self.width() / n)
                v = (anim._apply_modifiers(mods, i, keys, f, lambda q, kk=keys: anim.evaluate_keys(kk, q))
                     if mods else anim.evaluate_keys(keys, f))
                pt = QPointF(self.x(f), self.y(v))
                path_.moveTo(pt) if k == 0 else path_.lineTo(pt)
            p.setPen(QPen(color, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path_)
            for key in keys:
                sel = (path, i, key[0]) in self.selected
                p.setPen(QPen(QColor("#111"), 1))
                p.setBrush(QColor(theme.SEL_ACTIVE if sel else "#e8e8e8"))
                c = QPointF(self.x(key[0]), self.y(key[1]))
                r = KEY_SIZE + (1 if sel else 0)
                p.drawPolygon([c + QPointF(0, -r), c + QPointF(r, 0), c + QPointF(0, r), c + QPointF(-r, 0)])
        # playhead
        x = self.x(s.frame_current)
        p.setPen(QPen(QColor(theme.ACCENT), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        if self._drag and self._drag[0] == "box":
            a, b = self._drag[1], self._drag[2]
            p.setPen(QPen(QColor("#ffffff"), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor(255, 255, 255, 25))
            p.drawRect(QRectF(a, b).normalized())

    # -- interaction ------------------------------------------------------------------------------
    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() == Qt.MouseButton.MiddleButton:
            self._drag = ("pan", pos, (self.f0, self.f1, self.v0, self.v1))
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        key = self.key_at(pos)
        shift = e.modifiers() & Qt.KeyboardModifier.ShiftModifier
        if key is not None:
            if shift:
                self.selected ^= {key}
            elif key not in self.selected:
                self.selected = {key}
            self._drag = ("move", pos, self.frame_at(pos.x()), self.value_at(pos.y()), False)
        else:
            if not shift:
                self.selected = set()
            self._drag = ("box", pos, pos)
        self.update()

    def mouseMoveEvent(self, e):
        if not self._drag:
            return
        pos = e.position()
        kind = self._drag[0]
        if kind == "pan":
            start, (f0, f1, v0, v1) = self._drag[1], self._drag[2]
            df = (pos.x() - start.x()) / max(1, self.width()) * (f1 - f0)
            dv = (pos.y() - start.y()) / max(1, self.height()) * (v1 - v0)
            self.f0, self.f1, self.v0, self.v1 = f0 - df, f1 - df, v0 + dv, v1 + dv
        elif kind == "box":
            self._drag = ("box", self._drag[1], pos)
        elif kind == "move":
            _, start, f_start, v_start, moved = self._drag
            if not moved and (pos - start).manhattanLength() < 4:
                return
            snap = not (e.modifiers() & Qt.KeyboardModifier.ControlModifier)
            df = self.frame_at(pos.x()) - f_start
            if snap:
                df = round(df)
            dv = self.value_at(pos.y()) - v_start
            if abs(df) > 1e-9 or abs(dv) > 1e-12:
                self._move(df, dv, snap)
                self._drag = ("move", start, f_start + df, v_start + dv, True)
        self.update()

    def _move(self, df, dv, snap):
        o = self.obj()
        new = set()
        for path in {k[0] for k in self.selected}:
            sel = [k for k in self.selected if k[0] == path]
            new |= set(anim.move_keys(o, sel, df, dv, snap=False))
        if snap:   # keep whole frames once snapped
            new = {(p, i, float(round(f))) for p, i, f in new}
        self.selected = new
        anim.evaluate(o, self.editor.ctx.scene.frame_current)
        events.emit("scene")

    def mouseReleaseEvent(self, e):
        if self._drag and self._drag[0] == "box":
            a, b = self._drag[1], self._drag[2]
            r = QRectF(a, b).normalized()
            if r.width() < 3 and r.height() < 3:   # a click: move the playhead
                s = self.editor.ctx.scene
                s.set_frame(int(round(self.frame_at(a.x()))))
            else:
                for path, i, keys in self.channels():
                    for k in keys:
                        if r.contains(QPointF(self.x(k[0]), self.y(k[1]))):
                            self.selected.add((path, i, k[0]))
        self._drag = None
        self.update()

    def wheelEvent(self, e):
        z = 0.85 if e.angleDelta().y() > 0 else 1 / 0.85
        pos = e.position()
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            v = self.value_at(pos.y())
            self.v0, self.v1 = v + (self.v0 - v) * z, v + (self.v1 - v) * z
        else:
            f = self.frame_at(pos.x())
            self.f0, self.f1 = f + (self.f0 - f) * z, f + (self.f1 - f) * z
        self.update()

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Home:
            self.frame_all()
        elif k in (Qt.Key.Key_X, Qt.Key.Key_Delete):
            self.delete_selected()
        elif k == Qt.Key.Key_A:
            if e.modifiers() & Qt.KeyboardModifier.AltModifier:
                self.selected = set()
            else:
                self.selected = {(p, i, key[0]) for p, i, keys in self.channels() for key in keys}
            self.update()
        elif k == Qt.Key.Key_T:
            self.interpolation_menu()
        elif k == Qt.Key.Key_N:
            self.editor.add_noise()
        else:
            super().keyPressEvent(e)

    def delete_selected(self):
        o = self.obj()
        if o is None or not self.selected:
            return
        data = {p: [list(map(list, c)) for c in comps] for p, comps in anim.curves(o).items()}
        for path, i, f in self.selected:
            if path in data and i < len(data[path]):
                data[path][i] = [k for k in data[path][i] if abs(k[0] - f) > 1e-6]
        anim._store(o, data)
        self.selected = set()
        anim.evaluate(o, self.editor.ctx.scene.frame_current)
        events.emit("scene")
        self.update()

    def set_interpolation(self, interp):
        o = self.obj()
        for path, i, f in list(self.selected):
            try:
                anim.set_key(o, path, i, f, interpolation=interp)
            except ValueError:
                pass
        anim.evaluate(o, self.editor.ctx.scene.frame_current)
        events.emit("scene")
        self.update()

    def interpolation_menu(self):
        if not self.selected:
            return
        menu = QMenu(self)
        for name in anim.INTERPOLATIONS:
            menu.addAction(name.replace("_", " ").title(), lambda n=name: self.set_interpolation(n))
        menu.exec(self.cursor().pos())


class GraphEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        h = EditorHeader()
        h.add(QLabel("Graph Editor"))
        self.interp = QComboBox()
        self.interp.addItem("Interpolation…")
        self.interp.addItems([n.replace("_", " ").title() for n in anim.INTERPOLATIONS])
        self.interp.setToolTip("Interpolation of the selected keys (T)")
        self.interp.activated.connect(self._interp_chosen)
        h.add(self.interp)
        h.add_stretch()
        self.hint = QLabel("Home: frame all · T: interpolation · X: delete · N: noise · Ctrl+wheel: zoom values")
        self.hint.setStyleSheet(f"color: {theme.TEXT_DIM}")
        h.add(self.hint)
        lay.addWidget(h)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.setMaximumWidth(220)
        self.list.itemChanged.connect(lambda *_: self.view.update())
        split.addWidget(self.list)
        self.view = CurveView(self)
        split.addWidget(self.view)
        split.setSizes([170, 900])
        lay.addWidget(split, 1)
        self._listed = None
        for name in ("scene", "selection", "frame"):
            events.subscribe(name, lambda *_: self.refresh())
        self.refresh()

    def _interp_chosen(self, index):
        if index > 0:
            self.view.set_interpolation(anim.INTERPOLATIONS[index - 1])
        self.interp.setCurrentIndex(0)

    def shown(self):
        """{(path, component)} ticked in the channel list (None: show all)."""
        if self.list.count() == 0:
            return None
        return {self.list.item(r).data(Qt.ItemDataRole.UserRole) for r in range(self.list.count())
                if self.list.item(r).checkState() == Qt.CheckState.Checked}

    def refresh(self):
        o = self.ctx.scene.active
        sig = (id(o), tuple((p, len(c)) for p, c in anim.curves(o).items())) if o is not None else None
        if sig != self._listed:
            self._listed = sig
            self.list.blockSignals(True)
            self.list.clear()
            if o is not None:
                for path, comps in anim.curves(o).items():
                    names = _component_names(path, len(comps))
                    for i, keys in enumerate(comps):
                        if not keys:
                            continue
                        mods = [m["type"].title() for m in anim.modifiers(o, path) if m.get("index", -1) in (-1, i)]
                        label = f"{path} {names[i] if i < len(names) else i}" + (f"  ({', '.join(mods)})" if mods else "")
                        it = QListWidgetItem(label)
                        it.setData(Qt.ItemDataRole.UserRole, (path, i))
                        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        it.setCheckState(Qt.CheckState.Checked)
                        it.setForeground(QColor(COMPONENT_COLORS[i % len(COMPONENT_COLORS)]))
                        self.list.addItem(it)
            self.list.blockSignals(False)
            if self.view._framed_for != (id(o) if o is not None else None):
                self.view._framed_for = id(o) if o is not None else None
                self.view.selected = set()
                self.view.frame_all()
        self.view.update()

    def add_noise(self):
        """N: a gentle handheld wobble on the shown channels (anim.modifier_add NOISE)."""
        o = self.ctx.scene.active
        shown = self.shown() or set()
        if o is None or not shown:
            return
        for path in sorted({p for p, _ in shown}):
            if path == "visible" or any(m.get("type") == "NOISE" for m in anim.modifiers(o, path)):
                continue
            strength = 0.6 if path == "rotation" else 0.03 if path == "location" else 0.05
            anim.add_modifier(o, path, "NOISE", strength=strength, scale=18.0)
        anim.evaluate(o, self.ctx.scene.frame_current)
        self._listed = None
        events.emit("scene")

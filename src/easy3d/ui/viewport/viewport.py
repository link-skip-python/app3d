"""The 3D viewport.

Drawing: meshes, grid and selection outlines come from the native Vulkan
renderer (``gpu.GpuRenderer``: offscreen deferred G-buffer + composite, read
back into a QImage) with GPU ID-buffer picking. Gizmos, glyphs, the nav gizmo,
the HUD and the Edit Mode overlay are painted on top with QPainter.

When Vulkan or the native core is unavailable, everything falls back to the
QPainter renderer: painter's-algorithm flat shading, no depth buffer.

Navigation (answers #17/#18): hold Right Mouse and drag to orbit, Middle
Mouse orbit / Shift pan / Ctrl zoom, wheel zoom, Left click select,
Left drag box select, Right click (no drag) context menu.
"""

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QCursor, QFont, QLinearGradient, QPainter, QPen, QPolygonF,
)
from PySide6.QtWidgets import QApplication, QWidget

from ...core import events, keymap, log, models, operators, undo
from ...core.context import SHADING
from ...core.mathutils import Mat4, Vec3
from ...core.scene import Mesh
from ...core.stub import not_implemented
from ...render import get_engine
from ...render.pathtracer import HELPERS as HELPER_TYPES
from .. import menus, theme
from .camera import OrbitCamera
from .glyphs import GLYPHS
from .gpu import GpuRenderer
from ...core import editmesh as em
from .modal import AXES, LABELS, ModalTransform, VertexTransform

LIGHT_DIR = Vec3(0.35, 0.55, 0.75).normalized()   # in view space
AXIS_COLORS = {"X": theme.AXIS_X, "Y": theme.AXIS_Y, "Z": theme.AXIS_Z}
NAV_RADIUS = 42


def _key_value(k):
    return k.value if hasattr(k, "value") else int(k)


# Fly navigation: hold the right mouse button and use WASD (Q down, E up), like a game editor.
# key -> (forward, right, up)
FLY_KEYS = {
    _key_value(Qt.Key.Key_W): (1, 0, 0), _key_value(Qt.Key.Key_S): (-1, 0, 0),
    _key_value(Qt.Key.Key_D): (0, 1, 0), _key_value(Qt.Key.Key_A): (0, -1, 0),
    _key_value(Qt.Key.Key_E): (0, 0, 1), _key_value(Qt.Key.Key_Q): (0, 0, -1),
}
FLY_SPEED = 4.0          # metres per second at the default speed
FLY_FAST = 3.0           # Shift multiplies the speed


_SPECIAL_KEYS = {
    _key_value(Qt.Key.Key_Tab): "Tab",
    _key_value(Qt.Key.Key_Backtab): "Tab",
    _key_value(Qt.Key.Key_Delete): "Delete",
    _key_value(Qt.Key.Key_Home): "Home",
    _key_value(Qt.Key.Key_Period): ".",
    _key_value(Qt.Key.Key_BracketLeft): "[",
    _key_value(Qt.Key.Key_BracketRight): "]",
    _key_value(Qt.Key.Key_BraceLeft): "[",       # Shift+[ arrives as { on most layouts
    _key_value(Qt.Key.Key_BraceRight): "]",
}


def key_string(event) -> str:
    """Turn a QKeyEvent into a keymap string such as 'Shift+A' or 'Ctrl+Num1'."""
    mods = event.modifiers()
    k = _key_value(event.key())
    if k in _SPECIAL_KEYS:
        name = _SPECIAL_KEYS[k]
    elif _key_value(Qt.Key.Key_A) <= k <= _key_value(Qt.Key.Key_Z):
        name = chr(k)
    elif _key_value(Qt.Key.Key_0) <= k <= _key_value(Qt.Key.Key_9):
        name = chr(k)
    else:
        return ""
    if mods & Qt.KeyboardModifier.KeypadModifier and (name.isdigit() or name == "."):
        name = "Num" + name
    parts = []
    if mods & Qt.KeyboardModifier.ControlModifier:
        parts.append("Ctrl")
    if mods & Qt.KeyboardModifier.ShiftModifier or k == _key_value(Qt.Key.Key_Backtab):
        parts.append("Shift")
    if mods & Qt.KeyboardModifier.AltModifier:
        parts.append("Alt")
    parts.append(name)
    return "+".join(parts)


def _dist_to_segment(p, a, b):
    ax, ay, bx, by = a.x(), a.y(), b.x(), b.y()
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 < 1e-9 else max(0.0, min(1.0, ((p.x() - ax) * dx + (p.y() - ay) * dy) / l2))
    return math.hypot(p.x() - (ax + t * dx), p.y() - (ay + t * dy))


class Viewport(QWidget):
    toolbarToggleRequested = Signal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.cam = OrbitCamera()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 220)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

        self.modal: ModalTransform | None = None
        self._press = None
        self._button = None
        self._nav = None            # "orbit" | "pan" | "zoom"
        self._nav_pending = None    # RMB: becomes a nav once the mouse moves
        self._last = None
        self._moved = False
        self._box = None            # (QPointF start, QPointF end)
        self._stroke_logged = False
        self._sculpt = None         # (Stroke, object, inverse matrix, anchor (world), view forward)
        self._gradient = None       # Weight Paint gradient: (object, start point (world))
        self._hover = None

        self._V = Mat4()
        self._P = Mat4()
        self._pick_faces = []       # (depth, QPolygonF, obj)
        self._pick_segments = []    # (QPointF, QPointF, obj)
        self._pick_verts = []       # (QPointF, vert index)   Edit Mode
        self._pick_edges = []       # (QPointF, QPointF, (a, b))   Edit Mode
        self._pick_face_dots = []   # (QPointF, depth, face index)   Edit Mode
        self.knife = None           # Edit Mode knife: screen points clicked so far
        self._gizmo_handles = []    # (axis, [(QPointF, QPointF)])
        self._nav_hits = []         # (QPointF, view name)
        self.gpu = GpuRenderer()

        self._fly_keys = set()      # WASDQE held while the right mouse button is down
        self._fly_speed = FLY_SPEED
        self._fly_used = False      # flew during this right-button hold: drag looks around
        self._fly_last = 0.0
        self._fly_timer = QTimer(self)
        self._fly_timer.setInterval(16)
        self._fly_timer.timeout.connect(self._fly_tick)

        for topic in ("scene", "selection", "transform", "mode", "shading", "frame",
                      "material", "redraw", "tool", "simulation"):
            events.subscribe(topic, self._on_event)

    def _on_event(self, *_):
        self.update()

    # Let Tab reach keyPressEvent (Tab toggles Edit Mode).
    def focusNextPrevChild(self, _next):
        return False

    # =====================================================================
    # Projection helpers
    # =====================================================================
    def _update_matrices(self):
        w, h = max(1, self.width()), max(1, self.height())
        self._V = self.cam.view_matrix()
        self._P = self.cam.proj_matrix(w / h)

    def _near(self):
        return -1e9 if self.cam.ortho else self.cam.near

    def _view_to_screen(self, vx, vy, vz):
        cx, cy, _, cw = self._P.transform((vx, vy, vz))
        if abs(cw) < 1e-9:
            return None
        return QPointF((cx / cw + 1) * 0.5 * self.width(), (1 - cy / cw) * 0.5 * self.height())

    def to_screen(self, p):
        """World point -> (QPointF, depth) or None when behind the camera."""
        self._update_matrices()
        vx, vy, vz, _ = self._V.transform(p)
        if -vz < self._near():
            return None
        s = self._view_to_screen(vx, vy, vz)
        return (s, -vz) if s is not None else None

    def _clip_segment(self, a, b):
        """View-space segment -> screen segment, clipped against the near plane."""
        near = self._near() + 1e-4
        da, db = -a[2], -b[2]
        if da < near and db < near:
            return None
        if da < near:
            t = (near - da) / (db - da)
            a = tuple(a[i] + (b[i] - a[i]) * t for i in range(3))
        elif db < near:
            t = (near - db) / (da - db)
            b = tuple(b[i] + (a[i] - b[i]) * t for i in range(3))
        pa = self._view_to_screen(a[0], a[1], a[2])
        pb = self._view_to_screen(b[0], b[1], b[2])
        return (pa, pb) if pa is not None and pb is not None else None

    @staticmethod
    def _clip_polygon(pts, near):
        """Sutherland-Hodgman clip of a view-space polygon against depth >= near."""
        near += 1e-4
        if all(-q[2] >= near for q in pts):
            return pts
        out = []
        n = len(pts)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            da, db = -a[2], -b[2]
            if da >= near:
                out.append(a)
            if (da >= near) != (db >= near):
                t = (near - da) / (db - da)
                out.append(tuple(a[k] + (b[k] - a[k]) * t for k in range(3)))
        return out

    def _silhouette_edges(self, mesh, vs):
        """Boundary edges + edges between a front-facing and a back-facing face."""
        facing = []
        for f in mesh.faces:
            a, b, c = vs[f[0]], vs[f[1]], vs[f[2]]
            n = Vec3(b[0] - a[0], b[1] - a[1], b[2] - a[2]).cross((c[0] - a[0], c[1] - a[1], c[2] - a[2]))
            facing.append(n.dot(a) < 0 if not self.cam.ortho else n.z > 0)
        edge_faces = {}
        for fi, f in enumerate(mesh.faces):
            for i in range(len(f)):
                e = (f[i], f[(i + 1) % len(f)])
                edge_faces.setdefault((min(e), max(e)), []).append(fi)
        out = []
        for e, fs in edge_faces.items():
            if len(fs) == 1 or len({facing[i] for i in fs}) > 1:
                out.append(e)
        return out

    # =====================================================================
    # Painting
    # =====================================================================
    def paintEvent(self, _event):
        self._update_matrices()
        scene = self.ctx.scene
        objs = [o for o in scene.objects if o.visible]
        ground = [o for o in objs if o.props.get("ground")]
        rest = [o for o in objs if not o.props.get("ground")]
        self._pick_faces, self._pick_segments, self._pick_verts = [], [], []
        self._pick_edges, self._pick_face_dots = [], []

        frame = None
        if self.gpu.active:
            try:
                frame = self.gpu.render(self)
            except Exception as exc:   # device lost etc.: keep the app usable
                log.error(f"Vulkan viewport failed, switching to the QPainter fallback: {exc}")
                self.gpu.vp = None

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if frame is not None:
            p.drawImage(0, 0, frame)
        else:
            self._draw_background(p)
            self._draw_meshes(p, ground)
            if self.ctx.show_overlays:
                self._draw_grid(p)
            self._draw_meshes(p, rest)
            self._draw_selection_overlay(p, objs)
        # Objects with a built-in 3D model are drawn by the GPU; flat line glyphs are only the
        # QPainter fallback (and for types that have no model yet, like curves).
        # A path-traced frame leaves out helpers (lights, cameras, empties...): draw their glyphs.
        pt = frame is not None and self.gpu.pt_frame
        self._draw_glyphs(p, [o for o in rest if not isinstance(o.data, Mesh)
                              and not (frame is not None and models.has_model(o)
                                       and not (pt and o.type in HELPER_TYPES))])
        self._draw_bounds(p, [o for o in rest if o.props.get("display") == "BOUNDS" and isinstance(o.data, Mesh)])
        if self.ctx.mode == "EDIT":
            self._draw_edit_overlay(p)
        if self.ctx.show_overlays:
            self._draw_origins(p, objs)
        self._gizmo_handles = []
        if self.ctx.show_gizmo and scene.selected and self.ctx.mode in ("OBJECT", "POSE"):
            self._draw_gizmo(p)
        self._draw_nav_gizmo(p)
        self._draw_hud(p)
        if self.ctx.mode in ("SCULPT", "VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT") and self._hover is not None:
            from ...core import paint, sculpt
            rad = (sculpt.settings if self.ctx.mode == "SCULPT" else paint.settings)["radius_px"]
            p.setPen(QPen(QColor(255, 255, 255, 170), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(self._hover, rad, rad)
        if self._box:
            r = QRectF(self._box[0], self._box[1]).normalized()
            p.setPen(QPen(QColor(255, 255, 255, 200), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor(255, 255, 255, 18))
            p.drawRect(r)
        p.end()
        if frame is not None and self.gpu.pt_continue:
            QTimer.singleShot(0, self.update)   # keep refining the path-traced image

    def _draw_background(self, p):
        g = QLinearGradient(0, 0, 0, self.height())
        if self.ctx.shading == "RENDERED":
            wc = QColor.fromRgbF(*[min(1.0, c + 0.12) for c in self.ctx.scene.world.color])
            g.setColorAt(0, wc.lighter(130))
            g.setColorAt(1, wc)
        else:
            g.setColorAt(0, QColor(theme.VP_BG_TOP))
            g.setColorAt(1, QColor(theme.VP_BG_BOTTOM))
        p.fillRect(self.rect(), QBrush(g))

    def _draw_grid(self, p):
        step = 1.0 if self.cam.distance < 80 else 10.0
        n = int(min(200, max(20, self.cam.distance * 1.5)) / step) * int(step)
        n = max(20, n)
        V = self._V
        for i in range(-n, n + 1, int(step)):
            for a, b, axis in (((i, -n, 0), (i, n, 0), "Y"), ((-n, i, 0), (n, i, 0), "X")):
                if i == 0:
                    color, width = QColor(theme.AXIS_X if axis == "X" else theme.AXIS_Y), 1.6
                else:
                    major = i % 10 == 0
                    color = QColor(theme.VP_GRID_MAJOR if major else theme.VP_GRID)
                    width = 1.0
                seg = self._clip_segment(V.transform(a)[:3], V.transform(b)[:3])
                if seg:
                    p.setPen(QPen(color, width))
                    p.drawLine(seg[0], seg[1])

    def _object_color(self, obj, mat=False):
        mat = obj.material() if mat is False else mat
        if self.ctx.shading in ("MATERIAL", "RENDERED") and mat is not None:
            from ...materials.compiler import preview_color
            from ...render.textures import average_color
            return preview_color(mat, average_color)
        if obj.props.get("ground"):
            return (0.5, 0.5, 0.52)
        return (0.78, 0.78, 0.78)

    def _draw_meshes(self, p, objs):
        near = self._near()
        polys = []
        for o in objs:
            if not isinstance(o.data, Mesh) or o.props.get("render_only") or o.props.get("display") == "BOUNDS":
                continue
            MV = self._V @ o.matrix_world()
            vs = [MV.transform(v) for v in o.data.verts]
            base = self._object_color(o)
            for f in o.data.faces:
                orig = [vs[i] for i in f]
                a, b, c = orig[0], orig[1], orig[2]
                n = Vec3(b[0] - a[0], b[1] - a[1], b[2] - a[2]).cross(
                    (c[0] - a[0], c[1] - a[1], c[2] - a[2])).normalized()
                pts = self._clip_polygon(orig, near)
                if len(pts) < 3:
                    continue
                scr = [self._view_to_screen(q[0], q[1], q[2]) for q in pts]
                if any(s is None for s in scr):
                    continue
                shade = 0.3 + 0.7 * abs(n.dot(LIGHT_DIR))
                depth = sum(-q[2] for q in pts) / len(pts)
                polys.append((depth, QPolygonF(scr), base, shade, o))
        polys.sort(key=lambda t: -t[0])
        for depth, poly, base, shade, o in polys:
            col = QColor.fromRgbF(min(1.0, base[0] * shade), min(1.0, base[1] * shade), min(1.0, base[2] * shade))
            p.setBrush(col)
            p.setPen(QPen(col.darker(108), 0.8))
            p.drawPolygon(poly)
            self._pick_faces.append((depth, poly, o))

    def _draw_selection_overlay(self, p, objs):
        scene = self.ctx.scene
        for o in objs:
            if not isinstance(o.data, Mesh) or o not in scene.selected:
                continue
            if self.ctx.mode == "EDIT" and o is scene.active:
                continue
            color = QColor(theme.SEL_ACTIVE if o is scene.active else theme.SEL_OBJECT)
            p.setPen(QPen(color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            MV = self._V @ o.matrix_world()
            vs = [MV.transform(v)[:3] for v in o.data.verts]
            for a, b in self._silhouette_edges(o.data, vs):
                seg = self._clip_segment(vs[a], vs[b])
                if seg:
                    p.drawLine(seg[0], seg[1])

    def _draw_edit_overlay(self, p):
        obj = self.ctx.scene.active
        if obj is None or not isinstance(obj.data, Mesh):
            return
        mesh = obj.data
        mode = self.ctx.edit_select_mode
        MV = self._V @ obj.matrix_world()
        vs = [MV.transform(v)[:3] for v in mesh.verts]
        sel_faces = set(em.selected_faces(mesh)) if mode == "FACE" else set()
        # selected faces: a translucent fill
        if sel_faces:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 160, 40, 55))
            for fi in sel_faces:
                pts = [self._view_to_screen(*vs[v]) if -vs[v][2] >= self._near() else None for v in mesh.faces[fi]]
                if all(q is not None for q in pts):
                    p.drawPolygon(QPolygonF(pts))
        hot = {em.edge_key(a, b) for fi in sel_faces for a, b in em.face_edges(mesh.faces[fi])}
        sv = mesh.selected_verts
        p.setPen(QPen(QColor("#0a0a0a"), 1.2))
        for a, b in mesh.edges():
            seg = self._clip_segment(vs[a], vs[b])
            if not seg:
                continue
            self._pick_edges.append((seg[0], seg[1], (a, b)))
            if (a, b) in hot or (not sel_faces and a in sv and b in sv):
                p.setPen(QPen(QColor(theme.VERT_SELECTED), 1.6))
                p.drawLine(seg[0], seg[1])
                p.setPen(QPen(QColor("#0a0a0a"), 1.2))
            else:
                p.drawLine(seg[0], seg[1])
        p.setPen(Qt.PenStyle.NoPen)
        if mode == "FACE":
            for fi, f in enumerate(mesh.faces):
                c = [sum(vs[v][k] for v in f) / len(f) for k in range(3)]
                if -c[2] < self._near():
                    continue
                s = self._view_to_screen(*c)
                if s is None:
                    continue
                self._pick_face_dots.append((s, -c[2], fi))
                p.setBrush(QColor(theme.VERT_SELECTED if fi in sel_faces else theme.VERT))
                p.drawRect(QRectF(s.x() - 2.5, s.y() - 2.5, 5, 5))
        for i, v in enumerate(vs):
            if -v[2] < self._near():
                continue
            s = self._view_to_screen(*v)
            if s is None:
                continue
            self._pick_verts.append((s, i))
            if mode == "FACE":
                continue
            p.setBrush(QColor(theme.VERT_SELECTED if i in sv else theme.VERT))
            p.drawEllipse(s, 3.2, 3.2)
        if self.knife:
            p.setPen(QPen(QColor(120, 255, 120), 1.6, Qt.PenStyle.DashLine))
            pts = list(self.knife) + [QPointF(self.mapFromGlobal(QCursor.pos()))]
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)

    def _draw_glyphs(self, p, objs):
        scene = self.ctx.scene
        for o in objs:
            segs = GLYPHS.get(o.type)
            if not segs:
                continue
            if o is scene.active and o in scene.selected:
                color = QColor(theme.SEL_ACTIVE)
            elif o in scene.selected:
                color = QColor(theme.SEL_OBJECT)
            else:
                color = QColor("#141414")
            p.setPen(QPen(color, 1.5))
            MV = self._V @ o.matrix_world()
            for a, b in segs:
                seg = self._clip_segment(MV.transform(a)[:3], MV.transform(b)[:3])
                if seg:
                    p.drawLine(seg[0], seg[1])
                    self._pick_segments.append((seg[0], seg[1], o))

    def _draw_bounds(self, p, objs):
        """Objects shown as their bounding box (fluid domains): 12 edges, clickable like glyphs."""
        scene = self.ctx.scene
        for o in objs:
            vs = o.data.verts
            if not vs:
                continue
            lo = [min(v[a] for v in vs) for a in range(3)]
            hi = [max(v[a] for v in vs) for a in range(3)]
            corner = [(hi[0] if c & 1 else lo[0], hi[1] if c & 2 else lo[1], hi[2] if c & 4 else lo[2]) for c in range(8)]
            edges = [(a, a | bit) for a in range(8) for bit in (1, 2, 4) if not a & bit]
            if o is scene.active and o in scene.selected:
                color = QColor(theme.SEL_ACTIVE)
            elif o in scene.selected:
                color = QColor(theme.SEL_OBJECT)
            else:
                color = QColor("#202020")
            p.setPen(QPen(color, 1.2, Qt.PenStyle.DashLine))
            MV = self._V @ o.matrix_world()
            for a, b in edges:
                seg = self._clip_segment(MV.transform(corner[a])[:3], MV.transform(corner[b])[:3])
                if seg:
                    p.drawLine(seg[0], seg[1])
                    self._pick_segments.append((seg[0], seg[1], o))

    def _draw_origins(self, p, objs):
        scene = self.ctx.scene
        for o in objs:
            if o not in scene.selected:
                continue
            hit = self.to_screen(o.location)
            if hit:
                p.setPen(QPen(QColor("#000000"), 1))
                p.setBrush(QColor(theme.SEL_ACTIVE if o is scene.active else theme.SEL_OBJECT))
                p.drawEllipse(hit[0], 3.5, 3.5)
        # 3D cursor
        hit = self.to_screen(scene.cursor)
        if hit:
            c = hit[0]
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#ff3030"), 1.5, Qt.PenStyle.DashLine))
            p.drawEllipse(c, 9, 9)
            p.setPen(QPen(QColor("#000000"), 1))
            p.drawLine(QPointF(c.x() - 14, c.y()), QPointF(c.x() - 5, c.y()))
            p.drawLine(QPointF(c.x() + 5, c.y()), QPointF(c.x() + 14, c.y()))
            p.drawLine(QPointF(c.x(), c.y() - 14), QPointF(c.x(), c.y() - 5))
            p.drawLine(QPointF(c.x(), c.y() + 5), QPointF(c.x(), c.y() + 14))

    # -- transform gizmo -------------------------------------------------
    def _gizmo_kind(self):
        return {"rotate": "ROTATE", "scale": "SCALE"}.get(self.ctx.tool, "MOVE")

    def _gizmo_center(self):
        scene = self.ctx.scene
        if scene.active in scene.selected:
            return scene.active.location
        sel = scene.selected
        return Vec3(sum(o.location.x for o in sel) / len(sel),
                    sum(o.location.y for o in sel) / len(sel),
                    sum(o.location.z for o in sel) / len(sel))

    def _draw_gizmo(self, p):
        center = self._gizmo_center()
        hit = self.to_screen(center)
        if hit is None:
            return
        length = self.cam.world_per_pixel(hit[1], self.height()) * 90
        kind = self._gizmo_kind()
        V = self._V
        for axis, vec in AXES.items():
            color = QColor(AXIS_COLORS[axis])
            segs = []
            if kind == "ROTATE":
                pts = []
                u = AXES["Y"] if axis == "X" else AXES["X"]
                w = vec.cross(u)
                for i in range(49):
                    a = 2 * math.pi * i / 48
                    pts.append(center + (u * math.cos(a) + w * math.sin(a)) * (length * 0.85))
                for i in range(48):
                    seg = self._clip_segment(V.transform(pts[i])[:3], V.transform(pts[i + 1])[:3])
                    if seg:
                        segs.append(seg)
            else:
                seg = self._clip_segment(V.transform(center + vec * (length * 0.2))[:3],
                                         V.transform(center + vec * length)[:3])
                if seg:
                    segs.append(seg)
            p.setPen(QPen(color, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for a, b in segs:
                p.drawLine(a, b)
            if kind != "ROTATE" and segs:
                tip = segs[0][1]
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                if kind == "SCALE":
                    p.drawRect(QRectF(tip.x() - 5, tip.y() - 5, 10, 10))
                else:
                    p.drawEllipse(tip, 6, 6)
            self._gizmo_handles.append((axis, segs))
        p.setPen(QPen(QColor(255, 255, 255, 180), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(hit[0], 9, 9)

    def _gizmo_hit(self, pos):
        best, best_d = None, 8.0
        for axis, segs in self._gizmo_handles:
            for a, b in segs:
                d = _dist_to_segment(pos, a, b)
                if d < best_d:
                    best, best_d = axis, d
        return best

    # -- navigation gizmo (top right) ------------------------------------------
    def _draw_nav_gizmo(self, p):
        c = QPointF(self.width() - 62, 62)
        self._nav_hits = []
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 14))
        p.drawEllipse(c, NAV_RADIUS + 14, NAV_RADIUS + 14)
        items = []
        for axis, vec in AXES.items():
            d = self._V.transform_dir(vec)
            for sign in (1, -1):
                items.append((d.z * sign, axis, sign, QPointF(c.x() + d.x * sign * NAV_RADIUS,
                                                              c.y() - d.y * sign * NAV_RADIUS)))
        items.sort(key=lambda t: t[0])
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        font.setBold(True)
        p.setFont(font)
        views = {("X", 1): "RIGHT", ("X", -1): "LEFT", ("Y", 1): "BACK",
                 ("Y", -1): "FRONT", ("Z", 1): "TOP", ("Z", -1): "BOTTOM"}
        for _, axis, sign, pt in items:
            color = QColor(AXIS_COLORS[axis])
            if sign > 0:
                p.setPen(QPen(color, 2))
                p.drawLine(c, pt)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawEllipse(pt, 10, 10)
                p.setPen(QColor("#111111"))
                p.drawText(QRectF(pt.x() - 10, pt.y() - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, axis)
            else:
                dim = QColor(color)
                dim.setAlpha(110)
                p.setPen(QPen(color, 1.2))
                p.setBrush(dim)
                p.drawEllipse(pt, 8, 8)
            self._nav_hits.append((pt, views[(axis, sign)]))

    def _nav_hit(self, pos):
        for pt, view in reversed(self._nav_hits):
            if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= 11:
                return view
        return None

    # -- text overlays -------------------------------------------------------
    def _draw_hud(self, p):
        scene = self.ctx.scene
        font = QFont(self.font())
        font.setPointSizeF(9.5)
        p.setFont(font)
        p.setPen(QColor(theme.TEXT))
        proj = "Orthographic" if self.cam.ortho else "Perspective"
        name = scene.active.name if scene.active else ""
        lines = [f"{self.cam.view_name} {proj}", f"({scene.frame_current}) Scene Collection | {name}"]
        if self.ctx.shading == "RENDERED":
            eng = get_engine(scene.render.engine)
            if self.gpu.active and self.gpu.pt_frame:
                lines.append(f"Rendered: {eng.label} - {self.gpu.pt.status()}")
            elif getattr(eng, "traced", False):
                lines.append(f"Rendered: {eng.label} needs a GPU with ray tracing - showing a raster preview")
            else:
                lines.append(f"Rendered: {eng.label} preview")
        if self.ctx.mode == "SCULPT":
            lines.append("Sculpt: drag on the mesh - Ctrl inverts, Shift smooths, [ ] radius, Shift [ ] strength")
        elif self.ctx.mode in ("VERTEX_PAINT", "WEIGHT_PAINT"):
            lines.append("Paint: drag on the mesh - Ctrl inverts, Shift blurs, [ ] radius, Shift [ ] strength")
        elif self.ctx.mode == "TEXTURE_PAINT":
            lines.append("Texture Paint: drag on the mesh - Ctrl inverts, Shift softens, [ ] radius, "
                         "Shift [ ] strength")
        for i, text in enumerate(lines):
            p.drawText(QPointF(14, 22 + i * 18), text)
        if self.modal:
            text = self.modal.status_text()
            w = p.fontMetrics().horizontalAdvance(text) + 24
            r = QRectF((self.width() - w) / 2, 8, w, 26)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRoundedRect(r, 6, 6)
            p.setPen(QColor(theme.TEXT))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)

    # =====================================================================
    # Mouse
    # =====================================================================
    def mousePressEvent(self, e):
        self.setFocus()
        pos = e.position()
        btn = e.button()
        if self.modal:
            if btn == Qt.MouseButton.LeftButton:
                self._finish_modal(True)
            elif btn == Qt.MouseButton.RightButton:
                self._finish_modal(False)
            return
        if self.knife is not None:
            if btn == Qt.MouseButton.LeftButton:
                self.knife.append(QPointF(pos))
            elif btn == Qt.MouseButton.RightButton:
                self.knife = None
                events.emit("status", "")
            self.update()
            return
        self._press, self._last, self._button, self._moved = pos, pos, btn, False
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if btn == Qt.MouseButton.MiddleButton:
            self._nav = "pan" if shift else "zoom" if ctrl else "orbit"
        elif btn == Qt.MouseButton.RightButton and self.ctx.prefs.orbit_with_rmb:
            self._nav_pending = "pan" if shift else "orbit"
        elif btn == Qt.MouseButton.LeftButton:
            view = self._nav_hit(pos)
            if view:
                self.cam.set_view(view)
                self._button = None
                self.update()
                return
            axis = self._gizmo_hit(pos)
            if axis:
                self._start_modal(self._gizmo_kind(), pos, axis, release_confirms=True)
                self._button = None
                return
            if self.ctx.mode in ("SCULPT", "VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT"):
                self._sculpt_begin(pos, shift, ctrl)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self.ctx.mode in ("SCULPT", "VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT"):
            self._hover = QPointF(pos)
            if self._sculpt is not None:
                self._sculpt_move(pos)
                self._last = pos
                return
            if self._last is None:
                self.update()     # the brush circle follows the cursor
        if self.knife is not None:
            self.update()
            return
        if self.modal:
            self.modal.update(pos)
            events.emit("status", self.modal.status_text())
            self.update()
            return
        if self._last is None:
            return
        dx, dy = pos.x() - self._last.x(), pos.y() - self._last.y()
        if not self._moved and math.hypot(pos.x() - self._press.x(), pos.y() - self._press.y()) > 4:
            self._moved = True
            if self._nav_pending:
                self._nav = self._nav_pending
        if self._nav == "orbit" and self._fly_used:
            self.cam.look(dx, dy)
        elif self._nav == "orbit":
            self.cam.orbit(dx, dy)
        elif self._nav == "pan":
            self.cam.pan(dx, dy, self.height())
        elif self._nav == "zoom":
            self.cam.zoom(1.0 + dy * 0.01)
        elif (self._button == Qt.MouseButton.LeftButton and self._moved
              and self.ctx.mode in ("OBJECT", "EDIT", "POSE")):
            self._box = (self._press, pos)
        self._last = pos
        self.update()

    def mouseReleaseEvent(self, e):
        pos = e.position()
        btn = e.button()
        if self.modal:
            if self.modal.release_confirms and btn == Qt.MouseButton.LeftButton:
                self._finish_modal(True)
            return
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if self._gradient is not None and btn == Qt.MouseButton.LeftButton:
            obj, start = self._gradient
            self._gradient = None
            o, d = self._screen_ray(pos)
            f, _, _ = self.cam.basis()
            denom = d.dot(f)
            if abs(denom) > 1e-9:
                end = o + d * ((start - o).dot(f) / denom)
                operators.call("paint.weight_gradient", object=obj.name, start=list(start), end=list(end),
                               start_weight=1.0, end_weight=0.0)
        elif self._sculpt is not None and btn == Qt.MouseButton.LeftButton:
            stroke, obj = self._sculpt[0], self._sculpt[1]
            self._sculpt = None
            if self.ctx.mode == "TEXTURE_PAINT":
                try:
                    stroke.finish()   # writes the PNG
                except OSError as exc:
                    log.warn(str(exc))
                events.emit("texture")
                undo.stack.checkpoint("Texture Paint")
            else:
                events.emit("geometry", obj)
        elif btn == Qt.MouseButton.LeftButton and self._button == Qt.MouseButton.LeftButton:
            if self._box:
                self._box_select(QRectF(self._box[0], self._box[1]).normalized(), shift)
            elif not self._moved and self.ctx.mode in ("OBJECT", "EDIT", "POSE"):
                self._click_select(pos, shift)
        elif btn == Qt.MouseButton.RightButton and self._button == Qt.MouseButton.RightButton and not self._moved:
            menus.build_context_menu(self, self.ctx).exec(e.globalPosition().toPoint())
        if btn == Qt.MouseButton.RightButton:
            self._fly_stop()
        self._press = self._last = self._button = self._nav = self._nav_pending = self._box = None
        self._stroke_logged = False
        self.update()

    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        if self._button == Qt.MouseButton.RightButton and self._fly_used:
            self._fly_speed = max(0.25, min(200.0, self._fly_speed * 1.25 ** steps))
            events.emit("status", f"Fly speed {self._fly_speed:.1f} m/s")
            return
        if self.ctx.prefs.invert_zoom:
            steps = -steps
        self.cam.zoom(0.87 ** steps)
        self.update()

    # -- selection ---------------------------------------------------------
    def _pick_object(self, pos):
        best, best_d = None, 8.0
        for a, b, o in self._pick_segments:
            d = _dist_to_segment(pos, a, b)
            if d < best_d:
                best, best_d = o, d
        if best:
            return best
        if self.gpu.active:
            return self.gpu.pick(pos)
        # QPainter fallback: face-average depth is unreliable for huge faces (the
        # baseplate), so ground objects are only picked when nothing else is under the cursor.
        front = None
        for depth, poly, o in self._pick_faces:
            if not poly.containsPoint(pos, Qt.FillRule.OddEvenFill):
                continue
            key = (bool(o.props.get("ground")), depth)
            if front is None or key < front[0]:
                front = (key, o)
        return front[1] if front else None

    def _click_select(self, pos, extend):
        scene = self.ctx.scene
        if self.ctx.mode == "EDIT":
            obj = scene.active
            if obj is not None and isinstance(obj.data, Mesh):
                self._edit_click(obj.data, pos, extend)
                events.emit("selection")
                undo.stack.checkpoint("Select")
            return
        hit = self._pick_object(pos)
        if hit is None:
            if not extend:
                scene.deselect_all()
        else:
            scene.select(hit, extend=extend, toggle=extend)
        undo.stack.checkpoint("Select")

    def _edit_click(self, m, pos, extend):
        mode = self.ctx.edit_select_mode
        if mode == "FACE":
            hit = None
            near = [(math.hypot(s.x() - pos.x(), s.y() - pos.y()), d, fi) for s, d, fi in self._pick_face_dots]
            near = [n for n in near if n[0] < 14]
            if near:   # the front-most dot under the cursor
                hit = min(near, key=lambda n: (n[1], n[0]))[2]
            else:   # inside a face's outline, the nearest such face
                best = None
                MV = self._V @ self.ctx.scene.active.matrix_world()
                vs = [MV.transform(v)[:3] for v in m.verts]
                for s, d, fi in self._pick_face_dots:
                    pts = [self._view_to_screen(*vs[v]) for v in m.faces[fi]]
                    if all(q is not None for q in pts) and QPolygonF(pts).containsPoint(pos, Qt.FillRule.OddEvenFill):
                        if best is None or d < best[0]:
                            best = (d, fi)
                hit = best[1] if best else None
            faces = set(em.selected_faces(m)) if extend else set()
            if hit is not None:
                faces ^= {hit} if extend else set()
                if not extend:
                    faces.add(hit)
            em.select(m, (), faces)
            return
        if mode == "EDGE":
            best, best_d = None, 10.0
            for a, b, e in self._pick_edges:
                d = _dist_to_segment(pos, a, b)
                if d < best_d:
                    best, best_d = e, d
            picked = set(best) if best else set()
        else:
            best, best_d = None, 12.0
            for s, i in self._pick_verts:
                d = math.hypot(s.x() - pos.x(), s.y() - pos.y())
                if d < best_d:
                    best, best_d = i, d
            picked = {best} if best is not None else set()
        verts = set(m.selected_verts) if extend else set()
        if extend and picked and picked <= verts:
            verts -= picked
        else:
            verts |= picked
        em.select(m, verts)

    def _edge_under_cursor(self):
        pos = QPointF(self.mapFromGlobal(QCursor.pos()))
        best, best_d = None, 14.0
        for a, b, e in self._pick_edges:
            d = _dist_to_segment(pos, a, b)
            if d < best_d:
                best, best_d = e, d
        return best

    def _knife_cut(self):
        """Cut the active mesh along the clicked screen points (planes through the eye)."""
        obj = self.ctx.scene.active
        pts, self.knife = self.knife, None
        if obj is None or not isinstance(obj.data, Mesh) or not pts or len(pts) < 2:
            return
        from ...core.mesh_ops import _to_local
        eye = self.cam.eye()
        rays = [self._screen_ray(q) for q in pts]
        mesh = obj.data
        local_eye = Vec3(*_to_local(obj, eye))
        before = len(mesh.faces)
        for (o0, d0), (o1, d1) in zip(rays, rays[1:]):
            a = Vec3(*_to_local(obj, o0 + d0)) - local_eye
            b = Vec3(*_to_local(obj, o1 + d1)) - local_eye
            n = a.cross(b)
            if n.length() < 1e-12:
                continue
            na, nb = n.cross(a), b.cross(n)   # inside the wedge between the two rays

            def within(x, na=na, nb=nb):
                v = x - local_eye
                return v.dot(na) >= -1e-9 and v.dot(nb) >= -1e-9

            em.bisect(mesh, local_eye, n.normalized(), faces=range(len(mesh.faces)), limit=within)
        undo.stack.checkpoint("Knife")
        log.info(f"Knife: {len(mesh.faces) - before} new faces")
        events.emit("redraw")

    # -- sculpting ------------------------------------------------------------------------------
    def _sculpt_begin(self, pos, shift, ctrl):
        from ...core import paint, sculpt
        obj = self.ctx.scene.active
        if obj is None or not isinstance(obj.data, Mesh):
            events.emit("status", "Select a mesh object to paint or sculpt")
            return False
        if not sculpt.available():
            log.warn("Sculpting needs the native core")
            return False
        mw = obj.matrix_world()
        inv = mw.inverted()
        o, d = self._screen_ray(pos)
        hit = sculpt.raycast(obj.data, inv.transform3(o), inv.transform_dir(d))
        if hit is None:
            return False
        f, _, _ = self.cam.basis()
        anchor = mw.transform3(Vec3(*hit["position"]))
        depth = (anchor - self.cam.eye()).dot(f)
        scale = max(1e-9, (abs(obj.scale[0]) + abs(obj.scale[1]) + abs(obj.scale[2])) / 3.0)
        st = sculpt.settings if self.ctx.mode == "SCULPT" else paint.settings
        radius = st["radius_px"] * self.cam.world_per_pixel(depth, self.height()) / scale
        if self.ctx.mode == "TEXTURE_PAINT":
            stroke = self._texture_stroke(obj, radius, st, shift, ctrl)
            if stroke is None:
                return False
        elif self.ctx.mode == "SCULPT":
            brush = "SMOOTH" if shift else sculpt.TOOL_BRUSH.get(self.ctx.tool, "DRAW")
            stroke = sculpt.Stroke(obj.data, brush, radius, st["strength"], invert=ctrl,
                                   symmetry=st["symmetry"], spacing=st["spacing"])
        else:
            if self.ctx.tool in ("gradient", "sample"):
                return self._weight_tool(obj, hit, mw)
            brush = "BLUR" if shift else paint.TOOL_BRUSH.get(self.ctx.tool, "DRAW")
            stroke = paint.PaintStroke(obj.data, "COLOR" if self.ctx.mode == "VERTEX_PAINT" else "WEIGHT", brush,
                                       radius, st["strength"], color=st["color"], weight=st["weight"],
                                       blend=st["blend"], invert=ctrl, symmetry=st["symmetry"],
                                       spacing=st["spacing"])
        stroke.add(hit["position"])
        self._sculpt = (stroke, obj, inv, anchor, f)
        self._button = None
        self.update()
        return True

    def _texture_stroke(self, obj, radius, st, shift, ctrl):
        """A Texture Paint stroke on the active object's Base Color image (made on first use).
        The Fill tool fills the whole image instead and returns None."""
        from ...core import texpaint
        color = list(st["color"])[:3]
        if self.ctx.tool == "fill":
            operators.call("paint.texture_fill", object=obj.name, color=color)
            return None
        try:
            img = texpaint.target(self.ctx, obj)
        except ValueError:
            if operators.call("paint.texture_new", object=obj.name) is None:
                return None
            img = texpaint.target(self.ctx, obj)
        brush = "SOFTEN" if shift else texpaint.TOOL_BRUSH.get(self.ctx.tool, "DRAW")
        try:
            return texpaint.TextureStroke(obj.data, img, brush, radius, st["strength"], color=color,
                                          blend=st["blend"], invert=ctrl, symmetry=st["symmetry"],
                                          spacing=st["spacing"])
        except ValueError as exc:
            events.emit("status", str(exc))
            return None

    def _weight_tool(self, obj, hit, mw):
        """Weight Paint's Sample (pick the weight under the cursor) and Gradient (drag a line)."""
        from ...core import paint
        if self.ctx.tool == "sample":
            res = operators.call("paint.sample", object=obj.name, point=list(mw.transform3(Vec3(*hit["position"]))))
            if res and res.get("weight") is not None:
                paint.settings["weight"] = res["weight"]
                events.emit("status", f"Weight {res['weight']:.3f}")
                events.emit("tool")
            return False
        self._gradient = (obj, mw.transform3(Vec3(*hit["position"])))
        return False

    def _sculpt_move(self, pos):
        stroke, obj, inv, anchor, f = self._sculpt
        o, d = self._screen_ray(pos)
        if self.ctx.mode == "SCULPT" and stroke.brush in ("GRAB", "SNAKE_HOOK"):
            denom = d.dot(f)
            if abs(denom) < 1e-9:
                return
            local = inv.transform3(o + d * ((anchor - o).dot(f) / denom))
        else:
            from ...core import sculpt
            hit = sculpt.raycast(obj.data, inv.transform3(o), inv.transform_dir(d))
            if hit is None:
                return
            local = hit["position"]
        stroke.add(local)
        self.update()

    def _screen_ray(self, q):
        """(origin, direction) of the view ray through screen point q (world space)."""
        f, r, u = self.cam.basis()
        w, h = max(1, self.width()), max(1, self.height())
        if self.cam.ortho:
            s = self.cam.world_per_pixel(self.cam.distance, h)
            o = self.cam.eye() + r * ((q.x() - w / 2) * s) - u * ((q.y() - h / 2) * s)
            return o, f
        s = self.cam.world_per_pixel(1.0, h)
        d = f + r * ((q.x() - w / 2) * s) - u * ((q.y() - h / 2) * s)
        return self.cam.eye(), d.normalized()

    def _box_select(self, rect, extend):
        scene = self.ctx.scene
        if self.ctx.mode == "EDIT":
            obj = scene.active
            if obj is not None and isinstance(obj.data, Mesh):
                m = obj.data
                mode = self.ctx.edit_select_mode
                if mode == "FACE":
                    faces = {fi for s, _, fi in self._pick_face_dots if rect.contains(s)}
                    if extend:
                        faces |= set(em.selected_faces(m))
                    em.select(m, (), faces)
                else:
                    inside = {i for s, i in self._pick_verts if rect.contains(s)}
                    if mode == "EDGE":   # whole edges only
                        inside = {v for a, b, (i, j) in self._pick_edges
                                  if rect.contains(a) and rect.contains(b) for v in (i, j)}
                    em.select(m, (m.selected_verts if extend else set()) | inside)
                events.emit("selection")
                undo.stack.checkpoint("Box Select")
            return
        hits = []
        for o in scene.objects:
            if not o.visible:
                continue
            s = self.to_screen(o.location)
            if s and rect.contains(s[0]):
                hits.append(o)
        if hits or not extend:
            scene.select_many(hits, extend=extend)
            undo.stack.checkpoint("Box Select")

    # =====================================================================
    # Keyboard
    # =====================================================================
    def keyPressEvent(self, e):
        if self._fly_key(e, True):
            return
        if self.knife is not None:
            k = _key_value(e.key())
            if k in (_key_value(Qt.Key.Key_Return), _key_value(Qt.Key.Key_Enter), _key_value(Qt.Key.Key_Space)):
                self._knife_cut()
            elif k == _key_value(Qt.Key.Key_Escape):
                self.knife = None
            events.emit("status", "")
            self.update()
            return
        if self.modal:
            k = _key_value(e.key())
            if k == _key_value(Qt.Key.Key_Escape):
                self._finish_modal(False)
            elif k in (_key_value(Qt.Key.Key_Return), _key_value(Qt.Key.Key_Enter)):
                self._finish_modal(True)
            elif k in (_key_value(Qt.Key.Key_X), _key_value(Qt.Key.Key_Y), _key_value(Qt.Key.Key_Z)):
                self.modal.set_axis(chr(k))
                events.emit("status", self.modal.status_text())
                self.update()
            elif _key_value(Qt.Key.Key_0) <= k <= _key_value(Qt.Key.Key_9) or k == _key_value(Qt.Key.Key_Minus):
                not_implemented("Typed numeric input during transform")   # TODO(impl)
            return
        action = keymap.lookup(self.ctx.mode, key_string(e))
        if action:
            self.run_action(action)
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if not self._fly_key(e, False):
            super().keyReleaseEvent(e)

    def focusOutEvent(self, e):
        self._fly_stop()
        super().focusOutEvent(e)

    # -- fly navigation (hold right mouse + WASD / Q / E) -------------------------
    def _fly_key(self, e, down):
        """Handle a WASDQE key while the right mouse button is held. True if it was used."""
        key = _key_value(e.key())
        if key not in FLY_KEYS or self.modal or self.knife is not None:
            return False
        if down and self._button != Qt.MouseButton.RightButton:
            return False
        if not down and key not in self._fly_keys:
            return False
        if e.isAutoRepeat():
            return True
        if down:
            self._fly_keys.add(key)
            self._fly_used = True
            self._moved = True              # no context menu when the button comes up
            if self._nav_pending:
                self._nav = self._nav_pending
            if not self._fly_timer.isActive():
                self._fly_last = time.monotonic()
                self._fly_timer.start()
                events.emit("status", "Flying: WASD move, Q / E down / up, Shift faster, wheel sets speed")
        else:
            self._fly_keys.discard(key)
        return True

    def _fly_tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._fly_last)
        self._fly_last = now
        if not self._fly_keys:
            return
        f = r = u = 0
        for key in self._fly_keys:
            kf, kr, ku = FLY_KEYS[key]
            f, r, u = f + kf, r + kr, u + ku
        speed = self._fly_speed
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            speed *= FLY_FAST
        self.cam.fly(f, r, u, speed * dt)
        self.update()

    def _fly_stop(self):
        was = self._fly_used
        self._fly_keys.clear()
        self._fly_timer.stop()
        self._fly_used = False
        if was:
            events.emit("status", "")

    def run_action(self, action):
        ctx, scene = self.ctx, self.ctx.scene
        kind, _, arg = action.partition(":")
        if kind == "op":
            operators.call(arg)
        elif kind == "modal":
            if ctx.mode in ("OBJECT", "POSE", "EDIT"):
                self._start_modal(arg, QPointF(self.mapFromGlobal(QCursor.pos())))
        elif kind == "menu" and arg == "add":
            if ctx.mode == "OBJECT":
                menus.build_add_menu(self).exec(QCursor.pos())
            else:
                not_implemented(f"Add menu in {ctx.mode.title()} mode")
        elif kind == "view":
            if arg == "CAMERA":
                not_implemented("View through active camera")   # TODO(impl)
            else:
                self.cam.set_view(arg)
        elif kind == "select_mode":
            ctx.edit_select_mode = arg
            log.info(f"Select mode: {arg.title()}")
        elif action == "toggle_edit":
            operators.call("object.mode_set", mode="OBJECT" if ctx.mode == "EDIT" else "EDIT")
        elif action == "cycle_shading":
            ids = [s[0] for s in SHADING]
            ctx.set_shading(ids[(ids.index(ctx.shading) + 1) % len(ids)])
        elif action == "toggle_toolbar":
            self.toolbarToggleRequested.emit()
        elif action == "toggle_sidebar":
            not_implemented("Viewport sidebar (N panel)")   # TODO(impl)
        elif action == "mode_pie":
            not_implemented("Mode pie menu")
        elif action == "toggle_ortho":
            self.cam.ortho = not self.cam.ortho
        elif action == "view_all":
            self.frame_objects([o for o in scene.objects if o.visible and not o.props.get("ground")]
                               or scene.objects)
        elif action == "view_selected":
            self.frame_objects(scene.selected)
        elif action == "deselect_all":
            scene.deselect_all()
            undo.stack.checkpoint("Deselect All")
        elif action == "duplicate_move":
            if operators.call("object.duplicate"):
                self._start_modal("MOVE", QPointF(self.mapFromGlobal(QCursor.pos())))
        elif action == "extrude_move":   # E: extrude, then slide along the normal
            obj = scene.active
            if obj is not None and isinstance(obj.data, Mesh):
                m = obj.data
                faces = em.selected_faces(m)
                axis = None
                if faces:
                    n = em.region_normal(m, faces)
                    M = obj.matrix_world()
                    axis = Vec3(*M.transform_dir(n)).normalized()
                before = (list(m.verts), list(m.faces), em._uvs(m), set(m.selected_verts),
                          set(getattr(m, "selected_faces", ())))

                def revert(m=m, b=before):
                    em._set(m, b[0], b[1], b[2], sel_verts=b[3], sel_faces=b[4], compact=False)
                    events.emit("redraw")

                with undo.stack.paused():
                    out = operators.call("mesh.extrude", distance=0.0, offset=None if faces else [0, 0, 0])
                if out:
                    self._start_modal("MOVE", QPointF(self.mapFromGlobal(QCursor.pos())), axis_vec=axis)
                    if self.modal is not None:
                        self.modal.label, self.modal.revert = "Extrude", revert
                    else:
                        revert()
        elif action == "loopcut_hover":   # Ctrl R: a loop through the edge under the cursor
            edge = self._edge_under_cursor()
            if edge is None:
                log.info("Loop Cut: hover an edge first")
            else:
                operators.call("mesh.loopcut", edge=list(edge))
        elif action == "knife_start":
            self.knife = []
            events.emit("status", "Knife: click points • Enter cut • Esc cancel")
        elif action.startswith("brush:"):      # [ ] radius, Shift [ ] strength
            from ...core import paint, sculpt
            what = action.split(":", 1)[1]
            st = sculpt.settings if self.ctx.mode == "SCULPT" else paint.settings
            if what in ("smaller", "bigger"):
                st["radius_px"] = max(2.0, min(800.0, st["radius_px"] * (0.8 if what == "smaller" else 1.25)))
            else:
                st["strength"] = max(0.0, min(1.0, st["strength"] + (-0.1 if what == "weaker" else 0.1)))
            events.emit("status", f"Brush radius {st['radius_px']:.0f} px, strength {st['strength']:.2f}")
            events.emit("tool")
        elif action in ("edit_select_all", "edit_deselect_all"):
            obj = scene.active
            if obj is not None and isinstance(obj.data, Mesh):
                operators.call("mesh.select_all", action="SELECT" if action == "edit_select_all" else "DESELECT")
        else:
            not_implemented(f"Action '{action}'")
        self.update()

    # -- modal helpers ---------------------------------------------------------
    def _start_modal(self, kind, pos, axis=None, release_confirms=False, axis_vec=None):
        if self.ctx.mode == "EDIT":
            modal = VertexTransform(self, kind, pos, axis, release_confirms, axis_vec)
        else:
            modal = ModalTransform(self, kind, pos, axis, release_confirms)
        if not modal.valid:
            log.info("Select vertices first" if self.ctx.mode == "EDIT" else "Select an object first")
            return
        self.modal = modal
        undo.stack.pause()      # the transform becomes one step when it is confirmed
        self.grabMouse()
        events.emit("status", modal.status_text())
        self.update()

    def _finish_modal(self, confirm):
        kind = self.modal.kind
        label = getattr(self.modal, "label", None) or LABELS.get(kind, "Transform")
        if confirm:
            self.modal.confirm()
        else:
            self.modal.cancel()
            revert = getattr(self.modal, "revert", None)
            if revert is not None:   # a cancelled extrude takes its new geometry back too
                revert()
        self.modal = None
        undo.stack.resume()
        if confirm:
            undo.stack.checkpoint(label)
        self.releaseMouse()
        events.emit("status", "")
        self.update()

    def frame_objects(self, objs):
        pts = []
        for o in objs:
            if isinstance(o.data, Mesh):
                M = o.matrix_world()
                pts.extend(M.transform3(v) for v in o.data.verts)
            else:
                pts.append(o.location)
        if not pts:
            return
        lo = [min(p[i] for p in pts) for i in range(3)]
        hi = [max(p[i] for p in pts) for i in range(3)]
        center = [(lo[i] + hi[i]) / 2 for i in range(3)]
        radius = max(0.5, math.dist(lo, hi) / 2)
        self.cam.frame(center, radius)
        self.update()

    def view_matrices(self):
        self._update_matrices()
        return self._V, self._P

"""Vertex Paint and Weight Paint: brush strokes on per-vertex colour and weight layers.

Colours are ``mesh.vertex_colors`` ((r, g, b, a) sRGB per vertex); weights are
``mesh.vertex_groups[name]`` (0..1 per vertex), painted into ``mesh.active_group``. Brushes find
their vertices with the native SculptMesh (core/sculpt.py), so painting is as fast as sculpting.
Points and radii are local to the object here; the operators take world space.
"""

from . import events, sculpt
from .mathutils import Vec3
from .operators import BOOL, INTEGER, NUMBER, STRING, VEC3, described, enum, operator, schema
from .scene import Mesh

BRUSHES = ["DRAW", "BLUR", "AVERAGE", "SMEAR"]
TOOL_BRUSH = {"draw": "DRAW", "blur": "BLUR", "average": "AVERAGE", "smear": "SMEAR"}
BLENDS = ["MIX", "ADD", "SUBTRACT", "MULTIPLY", "LIGHTEN", "DARKEN"]

# Brush settings shared by the viewport and the Tool page
settings = {"radius_px": 50.0, "strength": 1.0, "color": (1.0, 0.2, 0.1), "weight": 1.0, "blend": "MIX",
            "symmetry": [False, False, False], "spacing": 0.1}


def ensure_colors(mesh, fill=(1.0, 1.0, 1.0, 1.0)):
    if not mesh.colors_valid():
        mesh.vertex_colors = [tuple(fill)] * len(mesh.verts)
    return mesh.vertex_colors


def ensure_group(mesh, name=None):
    """The weights of group `name` (default: the active group, made if there is none)."""
    name = name or mesh.active_group or "Group"
    w = mesh.vertex_groups.get(name)
    if w is None or len(w) != len(mesh.verts):
        w = mesh.vertex_groups[name] = [0.0] * len(mesh.verts)
    if mesh.active_group is None:
        mesh.active_group = name
    return name, w


def _blend(a, b, t, mode):
    """Blend value / colour channel a towards b by t (0..1) with a paint blend mode."""
    if mode == "ADD":
        target = a + b
    elif mode == "SUBTRACT":
        target = a - b
    elif mode == "MULTIPLY":
        target = a * b
    elif mode == "LIGHTEN":
        target = max(a, b)
    elif mode == "DARKEN":
        target = min(a, b)
    else:
        target = b
    return max(0.0, min(1.0, a + (target - a) * t))


class PaintStroke:
    """One stroke on the colour layer (target COLOR) or the active weight group (target WEIGHT)."""

    def __init__(self, mesh, target, brush="DRAW", radius=0.2, strength=1.0, color=(1, 1, 1), weight=1.0,
                 blend="MIX", invert=False, symmetry=(), spacing=0.1):
        brush, target, blend = brush.upper(), target.upper(), blend.upper()
        if brush not in BRUSHES:
            raise ValueError(f"Unknown paint brush {brush!r}: {', '.join(BRUSHES)}")
        if target not in ("COLOR", "WEIGHT"):
            raise ValueError("target is COLOR or WEIGHT")
        if blend not in BLENDS:
            raise ValueError(f"Unknown blend {blend!r}: {', '.join(BLENDS)}")
        self.mesh, self.target, self.brush, self.blend = mesh, target, brush, blend
        self.radius, self.strength = float(radius), max(0.0, min(1.0, float(strength)))
        self.color = tuple(float(c) for c in color)[:3]
        self.weight = float(weight)
        if invert:   # Ctrl: draw the opposite (subtract weight, or paint black)
            if target == "WEIGHT":
                self.blend = "SUBTRACT" if blend in ("MIX", "ADD") else "ADD"
            else:
                self.color = tuple(1.0 - c for c in self.color)
        self.symmetry = list(symmetry or ())
        self.spacing = max(0.02, float(spacing)) * self.radius
        self.sm = sculpt.session(mesh)
        if target == "COLOR":
            self.values = [list(c) for c in ensure_colors(mesh)]
        else:
            self.group, w = ensure_group(mesh)
            self.values = list(w)
        self._nbrs = None
        self.last = None
        self.direction = Vec3()
        self.touched = 0

    def neighbours(self):
        if self._nbrs is None:
            nb = [[] for _ in self.mesh.verts]
            for a, b in self.mesh.edges():
                nb[a].append(b)
                nb[b].append(a)
            self._nbrs = nb
        return self._nbrs

    def add(self, point):
        p = Vec3(*point)
        if self.last is None:
            self.last = p
            self._dab(p)
            self.finish()
            return
        d = p - self.last
        length = d.length()
        if length < self.spacing:
            return
        self.direction = d * (1.0 / length)
        steps = int(length / self.spacing)
        for k in range(1, steps + 1):
            self._dab(self.last + d * (k * self.spacing / length))
        self.last = self.last + d * (steps * self.spacing / length)
        self.finish()

    def _dab(self, p):
        for q in sculpt._mirrors(p, self.symmetry):
            idx, w = self.sm.brush_weights(q, self.radius)
            if idx:
                self._apply(idx, w)

    def _apply(self, idx, w):
        vals = self.values
        color = self.target == "COLOR"
        s = self.strength
        if self.brush == "DRAW":
            if color:
                for i, f in zip(idx, w):
                    v, t = vals[i], f * s
                    for c in range(3):
                        v[c] = _blend(v[c], self.color[c], t, self.blend)
            else:
                for i, f in zip(idx, w):
                    vals[i] = _blend(vals[i], self.weight, f * s, self.blend)
        elif self.brush == "AVERAGE":
            tw = sum(w)
            if color:
                avg = [sum(vals[i][c] * f for i, f in zip(idx, w)) / tw for c in range(3)]
                for i, f in zip(idx, w):
                    for c in range(3):
                        vals[i][c] += (avg[c] - vals[i][c]) * f * s
            else:
                avg = sum(vals[i] * f for i, f in zip(idx, w)) / tw
                for i, f in zip(idx, w):
                    vals[i] += (avg - vals[i]) * f * s
        else:   # BLUR (neighbour average) / SMEAR (the upstream neighbour, along the stroke)
            nb = self.neighbours()
            verts = self.mesh.verts
            src = [(i, list(vals[i]) if color else vals[i]) for i in idx]
            snapshot = {i: v for i, v in src}
            for (i, _), f in zip(src, w):
                ring = nb[i]
                if not ring:
                    continue
                if self.brush == "SMEAR":
                    if self.direction.length() == 0:
                        continue
                    pick = min(ring, key=lambda j: (verts[j] - verts[i]).dot(self.direction))
                    target = snapshot.get(pick, vals[pick])
                else:
                    if color:
                        target = [sum((snapshot.get(j) or vals[j])[c] for j in ring) / len(ring) for c in range(3)]
                    else:
                        target = sum(snapshot.get(j, vals[j]) for j in ring) / len(ring)
                t = f * s
                if color:
                    for c in range(3):
                        vals[i][c] += (target[c] - vals[i][c]) * t
                else:
                    vals[i] += (target - vals[i]) * t
        self.touched += len(idx)

    def finish(self):
        m = self.mesh
        if self.target == "COLOR":
            m.vertex_colors = [tuple(v) for v in self.values]
        else:
            m.vertex_groups[self.group] = [max(0.0, min(1.0, x)) for x in self.values]
        m.touch()
        sculpt.mark_synced(m)


def stroke(mesh, target, brush, points, radius, snap=True, **kw):
    s = PaintStroke(mesh, target, brush, radius, **kw)
    for p in points:
        if snap:
            hit = s.sm.closest_point(tuple(p))
            if hit is not None:
                p = hit["position"]
        s.add(p)
    s.finish()
    return s.touched


def gradient(mesh, start, end, w0=1.0, w1=0.0, group=None):
    """Linear weight gradient from `start` (weight w0) to `end` (w1), local space."""
    name, w = ensure_group(mesh, group)
    a, b = Vec3(*start), Vec3(*end)
    d = b - a
    l2 = max(d.dot(d), 1e-12)
    mesh.vertex_groups[name] = [w0 + (w1 - w0) * max(0.0, min(1.0, (v - a).dot(d) / l2)) for v in mesh.verts]
    mesh.touch()
    return name


# =============================================================================================
# Operators
# =============================================================================================
OBJ = described(STRING, "Mesh object; default: the active object")
COLOR = {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 4}


def _object(ctx, name):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    return obj


def _changed(obj):
    events.emit("geometry", obj)
    events.emit("redraw")


@operator("paint.stroke", "Paint Stroke",
          "Paint vertex colours (target COLOR) or the active vertex group's weights (target WEIGHT) along "
          "world-space points on the surface. Brushes: DRAW, BLUR, AVERAGE, SMEAR (along the path). "
          "Blend modes for DRAW: MIX, ADD, SUBTRACT, MULTIPLY, LIGHTEN, DARKEN. Colours are 0..1 sRGB. "
          "Detail needs vertices: colours live on vertices and blend across faces.",
          params=schema(["points"], object=OBJ, target=enum("COLOR", "WEIGHT"), brush=enum(*BRUSHES),
                        points={"type": "array", "items": VEC3, "minItems": 1},
                        radius=described(NUMBER, "metres (default 0.2)"), strength=NUMBER,
                        color=COLOR, weight=described(NUMBER, "0..1 (WEIGHT target)"), blend=enum(*BLENDS),
                        invert=BOOL, symmetry={"type": "array", "items": BOOL, "maxItems": 3}))
def op_stroke(ctx, points, object=None, target="COLOR", brush="DRAW", radius=0.2, strength=1.0, color=(1, 1, 1),
              weight=1.0, blend="MIX", invert=False, symmetry=None):
    obj = _object(ctx, object)
    inv = obj.matrix_world().inverted()
    local = [inv.transform3(Vec3(*p)) for p in points]
    n = stroke(obj.data, target, brush, local, float(radius) / sculpt._scale(obj), strength=strength,
               color=tuple(color)[:3], weight=weight, blend=blend, invert=invert, symmetry=symmetry or ())
    _changed(obj)
    return {"object": obj.name, "target": target, "vertices_painted": n,
            "group": obj.data.active_group if target == "WEIGHT" else None}


@operator("paint.fill", "Fill Paint",
          "Set every vertex colour (target COLOR) or every weight of the active group (target WEIGHT); "
          "with only_selected, just the Edit Mode selection.",
          params=schema(object=OBJ, target=enum("COLOR", "WEIGHT"), color=COLOR, weight=NUMBER,
                        only_selected=BOOL))
def op_fill(ctx, object=None, target="COLOR", color=(1, 1, 1), weight=1.0, only_selected=False):
    obj = _object(ctx, object)
    m = obj.data
    which = m.selected_verts if only_selected else range(len(m.verts))
    if target == "COLOR":
        cols = list(ensure_colors(m))
        c = tuple(float(x) for x in color)
        c = c + (1.0,) if len(c) == 3 else c
        for i in which:
            cols[i] = c
        m.vertex_colors = cols
    else:
        name, w = ensure_group(m)
        w = list(w)
        for i in which:
            w[i] = max(0.0, min(1.0, float(weight)))
        m.vertex_groups[name] = w
    m.touch()
    _changed(obj)


@operator("paint.weight_gradient", "Weight Gradient",
          "Fill the active vertex group with a linear gradient between two world points.",
          params=schema(["start", "end"], object=OBJ, start=VEC3, end=VEC3, start_weight=NUMBER, end_weight=NUMBER))
def op_gradient(ctx, start, end, object=None, start_weight=1.0, end_weight=0.0):
    obj = _object(ctx, object)
    inv = obj.matrix_world().inverted()
    name = gradient(obj.data, inv.transform3(Vec3(*start)), inv.transform3(Vec3(*end)), start_weight, end_weight)
    _changed(obj)
    return {"object": obj.name, "group": name}


@operator("paint.sample", "Sample", "The colour and active-group weight on the surface nearest a world point.",
          params=schema(["point"], object=OBJ, point=VEC3), undo=False)
def op_sample(ctx, point, object=None):
    obj = _object(ctx, object)
    m = obj.data
    local = obj.matrix_world().inverted().transform3(Vec3(*point))
    i = min(range(len(m.verts)), key=lambda k: (m.verts[k] - local).length_squared())
    w = m.vertex_groups.get(m.active_group or "")
    return {"vertex": i, "color": list(m.vertex_colors[i]) if m.colors_valid() else None,
            "weight": w[i] if w is not None and len(w) == len(m.verts) else None}


@operator("object.vertex_group_add", "Add Vertex Group", "Add a vertex group (all weights 0) and make it active.",
          params=schema(object=OBJ, name=STRING))
def op_group_add(ctx, object=None, name="Group"):
    obj = _object(ctx, object)
    m = obj.data
    base, n = name, 1
    while name in m.vertex_groups:
        name = f"{base}.{n:03d}"
        n += 1
    m.vertex_groups[name] = [0.0] * len(m.verts)
    m.active_group = name
    m.touch()
    _changed(obj)
    return name


@operator("object.vertex_group_remove", "Remove Vertex Group", "Delete a vertex group (default: the active one).",
          params=schema(object=OBJ, name=STRING))
def op_group_remove(ctx, object=None, name=None):
    obj = _object(ctx, object)
    m = obj.data
    name = name or m.active_group
    if name not in m.vertex_groups:
        raise ValueError(f"{obj.name} has no vertex group {name!r}")
    del m.vertex_groups[name]
    m.active_group = next(iter(m.vertex_groups), None)
    m.touch()
    _changed(obj)


@operator("object.vertex_group_set_active", "Set Active Vertex Group", "Choose the group Weight Paint draws into.",
          params=schema(["name"], object=OBJ, name=STRING))
def op_group_active(ctx, name, object=None):
    obj = _object(ctx, object)
    m = obj.data
    if name not in m.vertex_groups:
        raise ValueError(f"No vertex group {name!r}; groups: {sorted(m.vertex_groups)}")
    m.active_group = name
    m.touch()
    _changed(obj)


@operator("object.vertex_group_assign", "Assign to Vertex Group",
          "Set the weight of vertices (indices; default: the Edit Mode selection) in a group (default: active).",
          params=schema(object=OBJ, name=STRING, verts={"type": "array", "items": INTEGER}, weight=NUMBER))
def op_group_assign(ctx, object=None, name=None, verts=None, weight=1.0):
    obj = _object(ctx, object)
    m = obj.data
    name, w = ensure_group(m, name)
    w = list(w)
    for i in (m.selected_verts if verts is None else verts):
        if 0 <= int(i) < len(w):
            w[int(i)] = max(0.0, min(1.0, float(weight)))
    m.vertex_groups[name] = w
    m.touch()
    _changed(obj)
    return {"group": name, "weighted": sum(1 for x in w if x > 0)}


@operator("object.vertex_groups", "List Vertex Groups", "Groups with their weighted vertex count and mean weight.",
          params=schema(object=OBJ), undo=False)
def op_groups(ctx, object=None):
    obj = _object(ctx, object)
    m = obj.data
    return {"active": m.active_group,
            "groups": {k: {"weighted": sum(1 for x in v if x > 0), "mean": sum(v) / max(1, len(v))}
                       for k, v in m.vertex_groups.items()},
            "has_vertex_colors": m.colors_valid()}


@operator("material.use_vertex_colors", "Use Vertex Colours",
          "Feed the painted vertex colours into the active material's Base Color (a Color Attribute node), "
          "so renders show them.", params=schema(object=OBJ))
def op_use_colors(ctx, object=None):
    obj = _object(ctx, object)
    mat = obj.material()
    if mat is None:
        from .ops_builtin import material_new
        mat = material_new(ctx, object=obj.name, name=f"{obj.name} Paint")
    tree = mat.node_tree
    bsdf = next((n for n in tree.nodes if n.type.idname == "principled_bsdf"), None)
    if bsdf is None:
        raise ValueError("The material has no Principled BSDF node")
    attr = next((n for n in tree.nodes if n.type.idname == "color_attribute"), None)
    if attr is None:
        attr = tree.add_node("color_attribute", bsdf.x - 240, bsdf.y)
    tree.link(attr, 0, bsdf, 0)
    ensure_colors(obj.data)
    obj.data.touch()
    events.emit("material")
    _changed(obj)
    return {"material": mat.name}

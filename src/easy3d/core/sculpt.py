"""Sculpting: brush strokes on a mesh's vertices (the native core's SculptMesh does the work).

A SculptMesh is kept per mesh while its topology is unchanged; strokes move vertices in it and
copy the moved ones back into the Mesh, so the viewport and undo see ordinary geometry edits.
Positions, points and radii here are in the object's local space; the operators take world space.
"""

from . import events
from .mathutils import Vec3
from .native import HAS_NATIVE, core
from .operators import BOOL, NUMBER, STRING, VEC3, described, enum, operator, schema
from .scene import Mesh

BRUSHES = ["DRAW", "CLAY", "CREASE", "SMOOTH", "FLATTEN", "GRAB", "INFLATE", "SNAKE_HOOK", "MASK",
           "PINCH", "SCRAPE", "FILL"]
TOOL_BRUSH = {"draw": "DRAW", "clay": "CLAY", "crease": "CREASE", "smooth": "SMOOTH", "flatten": "FLATTEN",
              "grab": "GRAB", "inflate": "INFLATE", "snake_hook": "SNAKE_HOOK", "mask": "MASK"}

# Brush settings shared by the viewport and the Tool page
settings = {"radius_px": 50.0, "strength": 0.5, "symmetry": [True, False, False], "spacing": 0.15}


def available():
    return HAS_NATIVE and hasattr(core, "SculptMesh")


def _need():
    if not available():
        raise RuntimeError("Sculpting needs the native core (build it with pip install -e .)")


_sessions = {}   # id(mesh) -> [signature, SculptMesh, mesh]


def _sig(mesh):
    return (mesh.version, len(mesh.verts), len(mesh.faces))


def session(mesh):
    """The SculptMesh for `mesh` (rebuilt when its topology or positions changed elsewhere)."""
    _need()
    entry = _sessions.get(id(mesh))
    if entry is not None and entry[0] == _sig(mesh) and entry[2] is mesh:
        return entry[1]
    sm = core.SculptMesh([tuple(v) for v in mesh.verts], [list(f) for f in mesh.faces])
    if entry is not None and entry[2] is mesh and len(entry[1].get_mask()) == len(mesh.verts):
        sm.set_mask(entry[1].get_mask())   # keep the mask across outside edits that keep the vertices
    _sessions[id(mesh)] = [_sig(mesh), sm, mesh]
    return sm


def _sync(mesh, sm, idx):
    """Copy moved vertices back into the Mesh."""
    if not idx:
        return
    idx = sorted(set(idx))
    xyz = sm.positions(idx)
    verts = mesh.verts
    for k, i in enumerate(idx):
        v = verts[i]
        v.x, v.y, v.z = xyz[3 * k], xyz[3 * k + 1], xyz[3 * k + 2]
    mesh.touch()
    _sessions[id(mesh)][0] = _sig(mesh)


def mark_synced(mesh):
    """The mesh changed in ways the SculptMesh already has (or does not care about: colours,
    weights): keep the session instead of rebuilding it."""
    entry = _sessions.get(id(mesh))
    if entry is not None and entry[2] is mesh and entry[0][1:] == _sig(mesh)[1:]:
        entry[0] = _sig(mesh)


def _mirrors(p, symmetry):
    """p and its mirror images across the enabled local axes."""
    out = [tuple(p)]
    for axis, on in enumerate(symmetry or ()):
        if on:
            out += [tuple(-c if k == axis else c for k, c in enumerate(q)) for q in out]
    return list(dict.fromkeys(out))


def raycast(mesh, origin, direction):
    return session(mesh).raycast(tuple(origin), tuple(direction))


def closest_point(mesh, point):
    return session(mesh).closest_point(tuple(point))


class Stroke:
    """One brush stroke: feed it surface points (local space) with add(); dabs are spaced along
    the path. GRAB and SNAKE_HOOK take the cursor's 3D position instead (it leaves the surface)."""

    def __init__(self, mesh, brush, radius, strength=0.5, invert=False, symmetry=(), spacing=0.15):
        brush = brush.upper()
        if brush not in BRUSHES:
            raise ValueError(f"Unknown brush {brush!r}: {', '.join(BRUSHES)}")
        self.mesh, self.brush = mesh, brush
        self.radius, self.strength, self.invert = float(radius), float(strength), bool(invert)
        self.symmetry = list(symmetry or ())
        self.spacing = max(0.02, float(spacing)) * self.radius
        self.sm = session(mesh)
        self.kind = getattr(core.SculptBrush, brush)
        self.last = None
        self.start = None
        self.moved = 0

    def add(self, point):
        p = Vec3(*point)
        if self.brush == "GRAB":
            if self.start is None:
                self.start = p
                self.sm.grab_begin(tuple(p), self.radius)
                return
            idx = self.sm.grab_update(tuple(p - self.start), 1.0)
            self._done(idx)
            return
        if self.last is None:
            self.last = p
            if self.brush != "SNAKE_HOOK":
                self._dab(p)
            return
        d = p - self.last
        length = d.length()
        if length < self.spacing:
            return
        steps = int(length / self.spacing)
        if self.brush == "SNAKE_HOOK":
            for k in range(steps):
                a = self.last + d * (k * self.spacing / length)
                b = self.last + d * ((k + 1) * self.spacing / length)
                idx = []
                for pa, pb in zip(_mirrors(a, self.symmetry), _mirrors(b, self.symmetry)):
                    idx += self.sm.snake(pa, pb, self.radius, self.strength * 2)
                self._done(idx)
        else:
            for k in range(1, steps + 1):
                self._dab(self.last + d * (k * self.spacing / length))
        self.last = self.last + d * (steps * self.spacing / length)

    def _dab(self, p):
        idx = []
        for q in _mirrors(p, self.symmetry):
            idx += self.sm.dab(self.kind, q, self.radius, self.strength, self.invert)
        self._done(idx)

    def _done(self, idx):
        if self.brush == "MASK":
            self.moved += len(idx)
            events.emit("redraw")
            return
        self.moved += len(idx)
        _sync(self.mesh, self.sm, idx)


def stroke(mesh, brush, points, radius, strength=0.5, invert=False, symmetry=(), snap=True, spacing=0.15):
    """Run a whole stroke through `points` (local space). With snap, points are moved onto the
    surface first (GRAB / SNAKE_HOOK: only the first, the rest are where to drag to)."""
    s = Stroke(mesh, brush, radius, strength, invert, symmetry, spacing)
    for i, p in enumerate(points):
        if snap and (i == 0 or s.brush not in ("GRAB", "SNAKE_HOOK")):
            hit = s.sm.closest_point(tuple(p))
            if hit is not None:
                p = hit["position"]
        s.add(p)
    return s.moved


def mask(mesh):
    return list(session(mesh).get_mask())


# =============================================================================================
# Operators
# =============================================================================================
OBJ = described(STRING, "Mesh object; default: the active object")


def _object(ctx, name):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    return obj


def _scale(obj):
    return max(1e-9, (abs(obj.scale[0]) + abs(obj.scale[1]) + abs(obj.scale[2])) / 3.0)


@operator("sculpt.stroke", "Sculpt Stroke",
          "Sculpt along a path of world-space points on (or near) the surface. Brushes: DRAW (raise; "
          "invert to dig), CLAY (build up in layers), CREASE (groove; invert: ridge), SMOOTH, FLATTEN, "
          "SCRAPE (cut down bumps), FILL (fill dents), INFLATE, PINCH, GRAB (drag what is under the first "
          "point along the path), SNAKE_HOOK (pull out a tendril along the path), MASK (freeze areas; "
          "invert clears). Dabs are spaced along the path; meshes need enough vertices to show detail "
          "(subdivide first). Radius is in metres.",
          params=schema(["brush", "points"], object=OBJ, brush=enum(*BRUSHES),
                        points={"type": "array", "items": VEC3, "minItems": 1},
                        radius=described(NUMBER, "Brush radius in metres (default 0.25)"),
                        strength=described(NUMBER, "0..1 (default 0.5)"), invert=BOOL,
                        symmetry=described({"type": "array", "items": BOOL, "maxItems": 3},
                                           "Mirror across local X / Y / Z (default [true, false, false])"),
                        snap=described(BOOL, "Move points onto the surface first (default true)")))
def op_stroke(ctx, brush, points, object=None, radius=0.25, strength=0.5, invert=False, symmetry=None, snap=True):
    obj = _object(ctx, object)
    inv = obj.matrix_world().inverted()
    local = [inv.transform3(Vec3(*p)) for p in points]
    moved = stroke(obj.data, brush, local, float(radius) / _scale(obj), strength, invert,
                   [True, False, False] if symmetry is None else symmetry, snap)
    events.emit("geometry", obj)
    events.emit("redraw")
    return {"object": obj.name, "brush": brush, "dabs_moved_vertices": moved}


@operator("sculpt.raycast", "Surface Point",
          "Where a ray (world space) first hits an object's surface: {position, normal, distance} or null. "
          "Use it to find points for sculpt.stroke.",
          params=schema(["origin", "direction"], object=OBJ, origin=VEC3, direction=VEC3), undo=False)
def op_raycast(ctx, origin, direction, object=None):
    obj = _object(ctx, object)
    mw = obj.matrix_world()
    inv = mw.inverted()
    hit = raycast(obj.data, inv.transform3(Vec3(*origin)), inv.transform_dir(Vec3(*direction)))
    if hit is None:
        return None
    p = mw.transform3(Vec3(*hit["position"]))
    n = _normal_to_world(inv, hit["normal"])
    return {"position": [p.x, p.y, p.z], "normal": [n.x, n.y, n.z],
            "distance": (p - Vec3(*origin)).length()}


def _normal_to_world(inv, n):
    m = inv.m   # normals transform by the inverse transpose
    x, y, z = n
    return Vec3(m[0] * x + m[4] * y + m[8] * z, m[1] * x + m[5] * y + m[9] * z,
                m[2] * x + m[6] * y + m[10] * z).normalized()


@operator("sculpt.mask_clear", "Clear Mask", "Unfreeze every vertex of an object.", params=schema(object=OBJ))
def op_mask_clear(ctx, object=None):
    obj = _object(ctx, object)
    sm = session(obj.data)
    sm.set_mask([0.0] * sm.vertex_count)
    events.emit("redraw")


@operator("sculpt.remesh", "Voxel Remesh",
          "Rebuild a closed mesh as an even triangle mesh, ready for sculpting: voxel_size is the edge "
          "length in metres (default: 1/100 of the object's largest dimension). Fixes overlapping or "
          "self-intersecting parts too (they merge). UVs are dropped. Open meshes are refused.",
          shortcut="Ctrl R",
          params=schema(object=OBJ, voxel_size=described(NUMBER, "Edge length in metres")))
def op_remesh(ctx, object=None, voxel_size=None):
    from . import geometry
    obj = _object(ctx, object)
    m = obj.data
    if not m.verts:
        raise ValueError(f"{obj.name} has no vertices")
    scale = _scale(obj)
    if voxel_size is None:
        size = max(max(v[i] for v in m.verts) - min(v[i] for v in m.verts) for i in range(3))
        local = max(size / 100.0, 1e-4)
    else:
        local = float(voxel_size) / scale
    faces = geometry.voxel_remesh(m, local)
    events.emit("geometry", obj)
    events.emit("redraw")
    return {"object": obj.name, "faces": faces, "verts": len(m.verts), "voxel_size": local * scale}

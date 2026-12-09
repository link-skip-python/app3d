"""Geometry Nodes: evaluates a GEOMETRY node tree (materials/nodes.py) into a mesh.

A tree runs as a modifier (type NODES, setting ``group`` = key in ``scene.node_trees``): the Group
Input node gives the mesh so far, the Group Output node's geometry is the result.

Values flowing along links are numbers, vectors (Vec3), Geometry, or *fields*: functions that are
evaluated per element by the node that consumes them (Set Position evaluates its Offset field once
per vertex, Instance on Points its Scale field once per point...). Position, Normal, Index, Random
Value and Noise Texture are fields; Math / Vector Math / Compare... on fields give fields.

Rotations are Euler angles in degrees (X, then Y, then Z), like Object.rotation.
"""

import math
import random

from . import editmesh as em
from .mathutils import Mat4, Vec3
from .scene import Mesh


# =============================================================================================
# Values
# =============================================================================================
class Geometry:
    """A mesh, a point cloud and instances (mesh + matrix), any of which may be empty."""

    def __init__(self, mesh=None, points=None, instances=None):
        self.mesh = mesh                          # Mesh or None
        self.points = points or []                # [Vec3]
        self.point_attrs = {}                     # name -> list parallel to points (normal, rotation)
        self.instances = instances or []          # [(Mesh, Mat4)]

    def copy(self):
        g = Geometry(_copy_mesh(self.mesh) if self.mesh is not None else None,
                     [p.copy() for p in self.points], list(self.instances))
        g.point_attrs = {k: list(v) for k, v in self.point_attrs.items()}
        return g

    def empty(self):
        return (self.mesh is None or not self.mesh.verts) and not self.points and not self.instances

    def realized(self):
        """One mesh with the instances baked in (points have no surface and are dropped)."""
        parts = ([(self.mesh, None)] if self.mesh is not None else []) + list(self.instances)
        return join_meshes(parts)


class Field:
    """A per-element value: ``fn(FieldContext) -> list``."""

    def __init__(self, fn):
        self.fn = fn


class FieldContext:
    def __init__(self, positions, normals, domain="POINT", extra=None):
        self.positions = positions
        self.normals = normals
        self.domain = domain
        self.count = len(positions)
        self.extra = extra or {}


def evaluate(value, fc):
    if isinstance(value, Field):
        out = value.fn(fc)
        return out if len(out) == fc.count else (list(out) + [out[-1] if out else 0.0] * fc.count)[:fc.count]
    return [value] * fc.count


def lift(fn, *args):
    """Apply fn element-wise when any argument is a field, otherwise directly."""
    if any(isinstance(a, Field) for a in args):
        return Field(lambda fc: [fn(*xs) for xs in zip(*(evaluate(a, fc) for a in args))])
    return fn(*args)


def _vec(v):
    if isinstance(v, Vec3):
        return v
    if isinstance(v, (int, float)):
        return Vec3(v, v, v)
    if isinstance(v, (list, tuple)) and len(v) >= 3:
        return Vec3(float(v[0]), float(v[1]), float(v[2]))
    return Vec3()


def _float(v):
    if isinstance(v, Vec3):
        return (v.x + v.y + v.z) / 3.0
    if isinstance(v, (list, tuple)):
        return float(v[0]) if v else 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _copy_mesh(mesh):
    m = Mesh([v.copy() for v in mesh.verts], list(mesh.faces), mesh.name)
    m.uvs = list(mesh.uvs) if mesh.uvs is not None else None
    m.smooth_angle = mesh.smooth_angle
    return m


def join_meshes(parts):
    """[(Mesh, Mat4 or None)] -> one Mesh (UVs kept when any part has them)."""
    verts, faces, uvs, any_uv, smooth = [], [], [], False, 30.0
    for mesh, mat in parts:
        if mesh is None:
            continue
        base = len(verts)
        flip = mat is not None and _det(mat) < 0
        verts += [mat.transform3(v) if mat is not None else v.copy() for v in mesh.verts]
        has = mesh.uvs is not None and len(mesh.uvs) == len(mesh.faces)
        any_uv |= has
        smooth = mesh.smooth_angle
        for fi, f in enumerate(mesh.faces):
            uv = list(mesh.uvs[fi]) if has else [(0.0, 0.0)] * len(f)
            f = [base + i for i in f]
            if flip:
                f, uv = f[::-1], uv[::-1]
            faces.append(tuple(f))
            uvs.append(tuple(tuple(c) for c in uv))
    out = Mesh(verts, faces, "Geometry Nodes")
    out.uvs = uvs if any_uv else None
    out.smooth_angle = smooth
    return out


def _det(m):
    a = m.m
    return (a[0] * (a[5] * a[10] - a[6] * a[9]) - a[1] * (a[4] * a[10] - a[6] * a[8])
            + a[2] * (a[4] * a[9] - a[5] * a[8]))


def _transform_mesh(mesh, mat):
    out = join_meshes([(mesh, mat)])
    out.name = mesh.name
    return out


def _point_context(geo):
    """FieldContext over a geometry's mesh vertices, or its points when it has no mesh."""
    if geo.mesh is not None and geo.mesh.verts:
        from .modifiers import vertex_normals
        return FieldContext(geo.mesh.verts, vertex_normals(geo.mesh), "POINT")
    normals = geo.point_attrs.get("normal") or [Vec3(0, 0, 1)] * len(geo.points)
    return FieldContext(geo.points, normals, "POINT", {"rotation": geo.point_attrs.get("rotation")})


def _face_context(mesh):
    return FieldContext([em.face_center(mesh.verts, f) for f in mesh.faces],
                        [em.face_normal(mesh.verts, f) for f in mesh.faces], "FACE")


def euler_from_z(n):
    """Euler XYZ (degrees) of a rotation taking +Z to `n`."""
    z = _vec(n).normalized()
    if z.length() < 1e-9:
        return Vec3()
    ref = Vec3(0, 0, 1) if abs(z.z) < 0.999 else Vec3(1, 0, 0)
    x = ref.cross(z).normalized() if abs(z.z) < 0.999 else Vec3(0, 1, 0).cross(z).normalized()
    y = z.cross(x)
    ry = math.asin(max(-1.0, min(1.0, -x.z)))
    rx = math.atan2(y.z, z.z)
    rz = math.atan2(x.y, x.x)
    return Vec3(math.degrees(rx), math.degrees(ry), math.degrees(rz))


def hash01(i, seed):
    n = (int(i) * 374761393 + int(seed) * 668265263) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFFFF) / float(0x1000000)


def fbm(p, scale, detail, roughness):
    from .modifiers import _noise
    amp, freq, total, norm = 1.0, scale, 0.0, 0.0
    for _ in range(max(1, int(detail) + 1)):
        total += amp * _noise(p.x * freq, p.y * freq, p.z * freq)
        norm += amp
        amp *= roughness
        freq *= 2.0
    return 0.5 + 0.5 * total / max(norm, 1e-9)


# =============================================================================================
# Evaluation
# =============================================================================================
DEFAULTS = {
    "transform": {"Translation": Vec3(), "Rotation": Vec3(), "Scale": Vec3(1, 1, 1)},
    "set_position": {"Offset": Vec3(), "Selection": 1.0},
    "subdivide": {"Level": 1.0},
    "instance_on_points": {"Selection": 1.0, "Rotation": Vec3(), "Scale": Vec3(1, 1, 1)},
    "distribute_points": {"Density": 10.0, "Seed": 0.0, "Selection": 1.0},
    "random_value": {"Min": 0.0, "Max": 1.0, "Seed": 0.0},
    "mesh_cube": {"Size": Vec3(1, 1, 1)},
    "mesh_grid": {"Size X": 1.0, "Size Y": 1.0, "Vertices X": 3.0, "Vertices Y": 3.0},
    "mesh_uv_sphere": {"Segments": 32.0, "Rings": 16.0, "Radius": 1.0},
    "mesh_ico_sphere": {"Radius": 1.0, "Subdivisions": 1.0},
    "mesh_cylinder": {"Vertices": 32.0, "Radius": 1.0, "Depth": 2.0},
    "mesh_cone": {"Vertices": 32.0, "Radius": 1.0, "Depth": 2.0},
    "mesh_torus": {"Major Radius": 1.0, "Minor Radius": 0.25},
    "mesh_line": {"Count": 10.0, "Start": Vec3(), "Offset": Vec3(0, 0, 1)},
    "mesh_circle": {"Vertices": 32.0, "Radius": 1.0},
    "delete_geometry": {"Selection": 1.0},
    "extrude_mesh": {"Selection": 1.0, "Offset Scale": 1.0},
    "mesh_to_points": {"Selection": 1.0},
    "merge_by_distance": {"Distance": 0.001},
    "subdivision_surface": {"Level": 1.0},
    "set_shade_smooth": {"Angle": 180.0},
    "math": {"Value": 0.5},
    "vector_math": {"Scale": 1.0},
    "map_range": {"Value": 1.0, "From Min": 0.0, "From Max": 1.0, "To Min": 0.0, "To Max": 1.0},
    "clamp": {"Value": 1.0, "Min": 0.0, "Max": 1.0},
    "noise_texture": {"Scale": 5.0, "Detail": 2.0, "Roughness": 0.5},
    "align_euler_to_vector": {"Vector": Vec3(0, 0, 1)},
}

# settings that are not sockets (lower-case keys in Node.values) and their choices
SETTINGS = {
    "math": {"operation": ["ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "POWER", "SQRT", "ABSOLUTE", "MINIMUM",
                           "MAXIMUM", "SINE", "COSINE", "FLOOR", "MODULO", "MULTIPLY_ADD", "SNAP", "PINGPONG"]},
    "vector_math": {"operation": ["ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "CROSS_PRODUCT", "DOT_PRODUCT",
                                  "LENGTH", "DISTANCE", "SCALE", "NORMALIZE"]},
    "compare": {"operation": ["GREATER_THAN", "LESS_THAN", "EQUAL", "NOT_EQUAL"]},
    "delete_geometry": {"domain": ["POINT", "FACE"]},
    "extrude_mesh": {"mode": ["FACES", "INDIVIDUAL"]},
    "mesh_boolean": {"operation": ["DIFFERENCE", "UNION", "INTERSECT"]},
    "object_info": {"object": None, "transform_space": ["ORIGINAL", "RELATIVE"]},
    "mesh_circle": {"fill": ["NGON", "NONE"]},
    "value": {"value": 0.0},
}


class Evaluator:
    def __init__(self, tree, mesh, obj=None, scene=None):
        self.tree = tree
        self.input_mesh = mesh
        self.obj = obj
        self.scene = scene
        self.links = {(l.to_node.id, l.to_socket): (l.from_node, l.from_socket) for l in tree.links}
        self.cache = {}
        self.active = set()

    def run(self):
        out = next((n for n in self.tree.nodes if n.type.idname == "group_output"), None)
        if out is None:
            return Geometry(_copy_mesh(self.input_mesh))
        g = self.input(out, "Geometry")
        return g if isinstance(g, Geometry) else Geometry()

    def outputs(self, node):
        if node.id in self.cache:
            return self.cache[node.id]
        if node.id in self.active:
            raise ValueError(f"Node loop at {node.type.label}")
        self.active.add(node.id)
        fn = NODES.get(node.type.idname)
        if fn is None:
            raise ValueError(f"No geometry node {node.type.idname}")
        res = fn(self, node)
        res = res if isinstance(res, list) else [res]
        self.active.discard(node.id)
        self.cache[node.id] = res
        return res

    def input(self, node, name, nth=0):
        idx = [i for i, (n, _) in enumerate(node.type.inputs) if n == name][nth]
        kind = node.type.inputs[idx][1]
        link = self.links.get((node.id, idx))
        if link is not None:
            src, sock = link
            outs = self.outputs(src)
            v = outs[sock] if sock < len(outs) else None
            return self._as(v, kind)
        key = name if nth == 0 else f"{name}.{nth}"
        if key in node.values:
            return self._as(node.values[key], kind)
        d = DEFAULTS.get(node.type.idname, {}).get(name)
        if d is None:
            return Geometry() if kind == "geometry" else (Vec3() if kind == "vector" else 0.0)
        return d.copy() if isinstance(d, Vec3) else d

    @staticmethod
    def _as(v, kind):
        if kind == "geometry":
            return v if isinstance(v, Geometry) else Geometry()
        if isinstance(v, Field) or v is None:
            return v if v is not None else (Vec3() if kind == "vector" else 0.0)
        if isinstance(v, Geometry):
            return Vec3() if kind == "vector" else 0.0
        return _vec(v) if kind == "vector" else _float(v)

    def setting(self, node, key, default):
        return node.values.get(key, default)

    def has_link(self, node, name):
        idx = [i for i, (n, _) in enumerate(node.type.inputs) if n == name][0]
        return (node.id, idx) in self.links


def evaluate_tree(tree, mesh, obj=None, scene=None):
    """Run a GEOMETRY tree on `mesh`; returns the realized result Mesh."""
    return Evaluator(tree, mesh, obj, scene).run().realized()


def dependencies(tree, scene, obj):
    """Things outside the tree that its result depends on (for the modifier cache)."""
    out = []
    for n in tree.nodes:
        t = n.type.idname
        if t == "scene_time" and scene is not None:
            out.append(("frame", scene.frame_current if hasattr(scene, "frame_current") else 0))
        elif t == "object_info" and scene is not None:
            other = next((o for o in scene.objects if o.name == n.values.get("object")), None)
            if other is not None:
                m = other.data if isinstance(other.data, Mesh) else None
                out.append((other.name, tuple(other.matrix_world().m), id(m), m.version if m else 0,
                            len(other.modifiers)))
                if obj is not None:
                    out.append(tuple(obj.matrix_world().m))
    return tuple(out)


# =============================================================================================
# Nodes
# =============================================================================================
NODES = {}


def node(idname):
    def wrap(fn):
        NODES[idname] = fn
        return fn
    return wrap


@node("group_input")
def _group_input(ev, n):
    return [Geometry(_copy_mesh(ev.input_mesh)) if ev.input_mesh is not None else Geometry()]


@node("group_output")
def _group_output(ev, n):
    return []


@node("position")
def _position(ev, n):
    return [Field(lambda fc: [p.copy() for p in fc.positions])]


@node("normal")
def _normal(ev, n):
    return [Field(lambda fc: [v.copy() for v in fc.normals])]


@node("index")
def _index(ev, n):
    return [Field(lambda fc: [float(i) for i in range(fc.count)])]


@node("value")
def _value(ev, n):
    return [_float(n.values.get("value", 0.0))]


@node("scene_time")
def _scene_time(ev, n):
    scene = ev.scene
    frame = float(getattr(scene, "frame_current", 1)) if scene is not None else 1.0
    fps = float(getattr(scene, "fps", 24) or 24) if scene is not None else 24.0
    return [frame / fps, frame]


@node("random_value")
def _random_value(ev, n):
    lo, hi, seed = ev.input(n, "Min"), ev.input(n, "Max"), ev.input(n, "Seed")

    def scalar(fc):
        los, his, seeds = evaluate(lo, fc), evaluate(hi, fc), evaluate(seed, fc)
        return [a + (b - a) * hash01(i, s) for i, (a, b, s) in enumerate(zip(los, his, seeds))]

    def vector(fc):
        los, his, seeds = evaluate(lo, fc), evaluate(hi, fc), evaluate(seed, fc)
        return [Vec3(*(a + (b - a) * hash01(i * 3 + k, s + 17) for k in range(3)))
                for i, (a, b, s) in enumerate(zip(los, his, seeds))]

    return [Field(scalar), Field(vector)]


@node("object_info")
def _object_info(ev, n):
    from . import modifiers
    name = n.values.get("object")
    other = next((o for o in ev.scene.objects if o.name == name), None) if ev.scene is not None and name else None
    if other is None:
        return [Geometry(), Vec3(), Vec3(), Vec3(1, 1, 1)]
    geo = Geometry()
    if isinstance(other.data, Mesh) and other is not ev.obj:
        mesh = modifiers.evaluated(other, ev.scene)
        if n.values.get("transform_space", "ORIGINAL") == "RELATIVE" and ev.obj is not None:
            from .geometry import object_matrix_to
            mesh = _transform_mesh(mesh, object_matrix_to(other, ev.obj))
        else:
            mesh = _copy_mesh(mesh)
        geo.mesh = mesh
    return [geo, Vec3(*other.location), Vec3(*other.rotation), Vec3(*other.scale)]


# -- primitives -------------------------------------------------------------------------------
def _prim(mesh):
    return [Geometry(mesh)]


def _int(v, lo, hi):
    return max(lo, min(hi, int(round(_float(v)))))


@node("mesh_cube")
def _mesh_cube(ev, n):
    from .primitives import make_box
    s = _vec(ev.input(n, "Size"))
    return _prim(make_box(s.x, s.y, s.z))


@node("mesh_grid")
def _mesh_grid(ev, n):
    from . import uvs
    sx, sy = _float(ev.input(n, "Size X")), _float(ev.input(n, "Size Y"))
    nx, ny = _int(ev.input(n, "Vertices X"), 2, 1000), _int(ev.input(n, "Vertices Y"), 2, 1000)
    verts = [(-sx / 2 + sx * i / (nx - 1), -sy / 2 + sy * j / (ny - 1), 0.0) for j in range(ny) for i in range(nx)]
    faces = [(j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i)
             for j in range(ny - 1) for i in range(nx - 1)]
    return _prim(uvs.project(Mesh(verts, faces, "Grid"), "PLANAR"))


@node("mesh_uv_sphere")
def _mesh_uv_sphere(ev, n):
    from .primitives import make_uv_sphere
    return _prim(make_uv_sphere(_int(ev.input(n, "Segments"), 3, 1024), _int(ev.input(n, "Rings"), 2, 1024),
                                _float(ev.input(n, "Radius"))))


@node("mesh_ico_sphere")
def _mesh_ico_sphere(ev, n):
    from .primitives import make_ico_sphere
    return _prim(make_ico_sphere(_int(ev.input(n, "Subdivisions"), 0, 6) + 1, _float(ev.input(n, "Radius"))))


@node("mesh_cylinder")
def _mesh_cylinder(ev, n):
    from .primitives import make_cylinder
    return _prim(make_cylinder(_int(ev.input(n, "Vertices"), 3, 1024), _float(ev.input(n, "Radius")),
                               _float(ev.input(n, "Depth"))))


@node("mesh_cone")
def _mesh_cone(ev, n):
    from .primitives import make_cone
    return _prim(make_cone(_int(ev.input(n, "Vertices"), 3, 1024), _float(ev.input(n, "Radius")),
                           _float(ev.input(n, "Depth"))))


@node("mesh_torus")
def _mesh_torus(ev, n):
    from .primitives import make_torus
    return _prim(make_torus(_float(ev.input(n, "Major Radius")), _float(ev.input(n, "Minor Radius"))))


@node("mesh_line")
def _mesh_line(ev, n):
    count = _int(ev.input(n, "Count"), 1, 100000)
    start, off = _vec(ev.input(n, "Start")), _vec(ev.input(n, "Offset"))
    return [Geometry(None, [start + off * i for i in range(count)])]


@node("mesh_circle")
def _mesh_circle(ev, n):
    count, r = _int(ev.input(n, "Vertices"), 3, 100000), _float(ev.input(n, "Radius"))
    pts = [Vec3(r * math.cos(2 * math.pi * i / count), r * math.sin(2 * math.pi * i / count), 0.0)
           for i in range(count)]
    if n.values.get("fill", "NGON") == "NONE":
        return [Geometry(None, pts)]
    from . import uvs
    return _prim(uvs.project(Mesh(pts, [tuple(range(count))], "Circle"), "PLANAR"))


# -- geometry ---------------------------------------------------------------------------------
@node("transform")
def _transform(ev, n):
    g = ev.input(n, "Geometry").copy()
    t, r, s = (_vec(ev.input(n, k)) for k in ("Translation", "Rotation", "Scale"))
    mat = Mat4.compose(tuple(t), tuple(r), tuple(s))
    rot = Mat4.rotation_euler(*r)
    if g.mesh is not None:
        g.mesh = _transform_mesh(g.mesh, mat)
    g.points = [mat.transform3(p) for p in g.points]
    if "normal" in g.point_attrs:
        g.point_attrs["normal"] = [rot.transform_dir(v).normalized() for v in g.point_attrs["normal"]]
    g.instances = [(m, mat @ im) for m, im in g.instances]
    return [g]


@node("set_position")
def _set_position(ev, n):
    g = ev.input(n, "Geometry").copy()
    pos_linked = ev.has_link(n, "Position") or "Position" in n.values
    pos, off, sel = ev.input(n, "Position"), ev.input(n, "Offset"), ev.input(n, "Selection")
    target = g.mesh.verts if g.mesh is not None and g.mesh.verts else g.points
    if not target:
        return [g]
    fc = _point_context(g)
    ps = evaluate(pos, fc) if pos_linked else [p.copy() for p in target]
    offs, sels = evaluate(off, fc), evaluate(sel, fc)
    new = [(_vec(p) + _vec(o)) if _float(s) > 0.5 else v for v, p, o, s in zip(target, ps, offs, sels)]
    if g.mesh is not None and g.mesh.verts:
        g.mesh.verts = new
    else:
        g.points = new
    return [g]


@node("subdivide")
def _subdivide(ev, n):
    g = ev.input(n, "Mesh").copy()
    level = _int(ev.input(n, "Level"), 0, 6)
    if g.mesh is not None and g.mesh.faces and level:
        em.subdivide(g.mesh, faces=list(range(len(g.mesh.faces))), cuts=2 ** level - 1)
    return [g]


@node("subdivision_surface")
def _subdivision_surface(ev, n):
    from .modifiers import catmull_clark
    g = ev.input(n, "Mesh").copy()
    if g.mesh is not None and g.mesh.faces:
        for _ in range(_int(ev.input(n, "Level"), 0, 6)):
            g.mesh = catmull_clark(g.mesh)
    return [g]


@node("join_geometry")
def _join(ev, n):
    out = Geometry()
    meshes = []
    for k in range(4):
        g = ev.input(n, "Geometry", k)
        if g.mesh is not None:
            meshes.append((g.mesh, None))
        base = len(out.points)
        for key, vals in g.point_attrs.items():
            out.point_attrs.setdefault(key, [None] * base)
        out.points += [p.copy() for p in g.points]
        for key in out.point_attrs:
            out.point_attrs[key] += g.point_attrs.get(key) or [None] * len(g.points)
        out.instances += g.instances
    if meshes:
        out.mesh = join_meshes(meshes)
    for key, vals in out.point_attrs.items():
        fill = Vec3(0, 0, 1) if key == "normal" else Vec3()
        out.point_attrs[key] = [v if v is not None else fill.copy() for v in vals]
    return [out]


@node("realize_instances")
def _realize(ev, n):
    g = ev.input(n, "Geometry")
    out = Geometry(g.realized() if (g.mesh is not None or g.instances) else None, [p.copy() for p in g.points])
    out.point_attrs = {k: list(v) for k, v in g.point_attrs.items()}
    return [out]


@node("switch")
def _switch(ev, n):
    s = ev.input(n, "Switch")
    return [ev.input(n, "True") if _float(s if not isinstance(s, Field) else 0.0) > 0.5 else ev.input(n, "False")]


@node("delete_geometry")
def _delete(ev, n):
    g = ev.input(n, "Geometry").copy()
    sel = ev.input(n, "Selection")
    domain = n.values.get("domain", "POINT")
    if g.mesh is not None and g.mesh.verts:
        m = g.mesh
        if domain == "FACE" and m.faces:
            s = evaluate(sel, _face_context(m))
            keep = [i for i, x in enumerate(s) if _float(x) <= 0.5]
            uvs = m.uvs if m.uvs is not None and len(m.uvs) == len(m.faces) else None
            em._set(m, m.verts, [m.faces[i] for i in keep], [uvs[i] for i in keep] if uvs else None)
        else:
            s = evaluate(sel, _point_context(g))
            m.selected_verts = {i for i, x in enumerate(s) if _float(x) > 0.5}
            if m.selected_verts:
                em.delete(m, "VERT")
            m.selected_verts = set()
    if g.points:
        s = evaluate(sel, FieldContext(g.points, g.point_attrs.get("normal") or [Vec3(0, 0, 1)] * len(g.points)))
        keep = [i for i, x in enumerate(s) if _float(x) <= 0.5]
        g.points = [g.points[i] for i in keep]
        g.point_attrs = {k: [v[i] for i in keep] for k, v in g.point_attrs.items()}
    return [g]


@node("extrude_mesh")
def _extrude(ev, n):
    g = ev.input(n, "Mesh").copy()
    m = g.mesh
    if m is None or not m.faces:
        return [g, 0.0, 0.0]
    sel = evaluate(ev.input(n, "Selection"), _face_context(m))
    faces = [i for i, x in enumerate(sel) if _float(x) > 0.5]
    dist = _float(ev.input(n, "Offset Scale"))
    if not faces:
        return [g, 0.0, 0.0]
    nf = len(m.faces)
    if n.values.get("mode", "FACES") == "INDIVIDUAL":
        top = set(em.extrude_individual(m, faces, dist))
    else:
        top = set(em.extrude_region(m, faces, distance=dist))
    m.selected_verts, m.selected_faces = set(), set()
    side = set(range(nf, len(m.faces))) - top
    flag = lambda s: Field(lambda fc: [1.0 if fc.domain == "FACE" and i in s else 0.0 for i in range(fc.count)])  # noqa: E731
    return [g, flag(top), flag(side)]


@node("mesh_to_points")
def _mesh_to_points(ev, n):
    g = ev.input(n, "Mesh")
    if g.mesh is None or not g.mesh.verts:
        return [Geometry()]
    fc = _point_context(g)
    sel = evaluate(ev.input(n, "Selection"), fc)
    keep = [i for i, x in enumerate(sel) if _float(x) > 0.5]
    out = Geometry(None, [fc.positions[i].copy() for i in keep])
    out.point_attrs["normal"] = [fc.normals[i] for i in keep]
    out.point_attrs["rotation"] = [euler_from_z(fc.normals[i]) for i in keep]
    return [out]


@node("merge_by_distance")
def _merge(ev, n):
    g = ev.input(n, "Geometry").copy()
    d = max(0.0, _float(ev.input(n, "Distance")))
    if g.mesh is not None and g.mesh.verts:
        g.mesh.selected_verts = set()
        em.merge_by_distance(g.mesh, d, only_selected=False)
    if g.points and d > 0:
        seen, keep = {}, []
        for i, p in enumerate(g.points):
            key = (round(p.x / d), round(p.y / d), round(p.z / d))
            if key not in seen:
                seen[key] = i
                keep.append(i)
        g.points = [g.points[i] for i in keep]
        g.point_attrs = {k: [v[i] for i in keep] for k, v in g.point_attrs.items()}
    return [g]


@node("triangulate")
def _triangulate(ev, n):
    from .modifiers import triangulate
    g = ev.input(n, "Mesh").copy()
    if g.mesh is not None:
        g.mesh = triangulate(g.mesh, {"min_vertices": 4}, None, None)
    return [g]


@node("flip_faces")
def _flip(ev, n):
    g = ev.input(n, "Mesh").copy()
    if g.mesh is not None and g.mesh.faces:
        em.flip_normals(g.mesh, list(range(len(g.mesh.faces))))
    return [g]


@node("mesh_boolean")
def _mesh_boolean(ev, n):
    from . import geometry
    a, b = ev.input(n, "Mesh A").copy(), ev.input(n, "Mesh B")
    if a.mesh is None or not a.mesh.faces:
        return [a]
    bm = b.realized() if (b.mesh is not None or b.instances) else None
    if bm is None or not bm.faces or not geometry.available():
        return [a]
    geometry.boolean(a.mesh, bm, n.values.get("operation", "DIFFERENCE"))
    return [a]


@node("bounding_box")
def _bbox(ev, n):
    g = ev.input(n, "Geometry")
    pts = list(g.points)
    if g.mesh is not None or g.instances:
        pts += g.realized().verts
    if not pts:
        return [Geometry(), Vec3(), Vec3()]
    lo = Vec3(min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))
    hi = Vec3(max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))
    from .primitives import make_box
    box = make_box(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z, "Bounding Box")
    c = (lo + hi) * 0.5
    box.verts = [v + c for v in box.verts]
    return [Geometry(box), lo, hi]


@node("set_shade_smooth")
def _shade_smooth(ev, n):
    g = ev.input(n, "Geometry").copy()
    if g.mesh is not None:
        g.mesh.smooth_angle = max(0.0, min(180.0, _float(ev.input(n, "Angle"))))
    return [g]


# -- points / instances -----------------------------------------------------------------------
@node("distribute_points")
def _distribute(ev, n):
    g = ev.input(n, "Mesh")
    m = g.realized() if (g.mesh is not None or g.instances) else None
    if m is None or not m.faces:
        return [Geometry(), Vec3(0, 0, 1), Vec3()]
    density = max(0.0, _float(ev.input(n, "Density")))
    seed = int(_float(ev.input(n, "Seed")))
    sel = evaluate(ev.input(n, "Selection"), _face_context(m))
    rng = random.Random(seed * 7919 + 1)
    pts, normals = [], []
    for fi, f in enumerate(m.faces):
        if _float(sel[fi]) <= 0.5:
            continue
        nrm = em.face_normal(m.verts, f)
        for k in range(1, len(f) - 1):   # fan triangles
            a, b, c = m.verts[f[0]], m.verts[f[k]], m.verts[f[k + 1]]
            area = (b - a).cross(c - a).length() * 0.5
            expected = area * density
            count = int(expected) + (1 if rng.random() < expected - int(expected) else 0)
            for _ in range(count):
                r1, r2 = rng.random(), rng.random()
                if r1 + r2 > 1:
                    r1, r2 = 1 - r1, 1 - r2
                pts.append(a + (b - a) * r1 + (c - a) * r2)
                normals.append(nrm)
    out = Geometry(None, pts)
    out.point_attrs["normal"] = normals
    out.point_attrs["rotation"] = [euler_from_z(v) for v in normals]
    return [out,
            Field(lambda fc: [v.copy() for v in fc.normals]),
            Field(lambda fc: list(fc.extra.get("rotation") or [euler_from_z(v) for v in fc.normals]))]


@node("instance_on_points")
def _instance(ev, n):
    pts_geo = ev.input(n, "Points")
    inst = ev.input(n, "Instance")
    if pts_geo.points:
        fc = FieldContext(pts_geo.points, pts_geo.point_attrs.get("normal") or [Vec3(0, 0, 1)] * len(pts_geo.points),
                          "POINT", {"rotation": pts_geo.point_attrs.get("rotation")})
    elif pts_geo.mesh is not None and pts_geo.mesh.verts:
        fc = _point_context(pts_geo)
    else:
        return [Geometry()]
    if inst.empty():
        return [Geometry()]
    imesh = inst.realized()
    sel, rot, scl = (evaluate(ev.input(n, k), fc) for k in ("Selection", "Rotation", "Scale"))
    out = Geometry()
    for p, s, r, k in zip(fc.positions, sel, rot, scl):
        if _float(s) <= 0.5:
            continue
        out.instances.append((imesh, Mat4.compose(tuple(p), tuple(_vec(r)), tuple(_vec(k)))))
    return [out]


# -- utilities --------------------------------------------------------------------------------
def _safe_div(a, b):
    return a / b if b != 0 else 0.0


MATH = {
    "ADD": lambda a, b, c: a + b, "SUBTRACT": lambda a, b, c: a - b, "MULTIPLY": lambda a, b, c: a * b,
    "DIVIDE": lambda a, b, c: _safe_div(a, b),
    "POWER": lambda a, b, c: math.copysign(abs(a) ** b, a) if a < 0 and float(b).is_integer() else (abs(a) ** b if a >= 0 else 0.0),
    "SQRT": lambda a, b, c: math.sqrt(a) if a > 0 else 0.0, "ABSOLUTE": lambda a, b, c: abs(a),
    "MINIMUM": lambda a, b, c: min(a, b), "MAXIMUM": lambda a, b, c: max(a, b),
    "SINE": lambda a, b, c: math.sin(a), "COSINE": lambda a, b, c: math.cos(a),
    "FLOOR": lambda a, b, c: float(math.floor(a)), "MODULO": lambda a, b, c: math.fmod(a, b) if b else 0.0,
    "MULTIPLY_ADD": lambda a, b, c: a * b + c,
    "SNAP": lambda a, b, c: math.floor(_safe_div(a, b)) * b if b else 0.0,
    "PINGPONG": lambda a, b, c: abs(math.fmod(a, 2 * b) - b) if b else 0.0,
}


@node("math")
def _math(ev, n):
    op = MATH.get(str(n.values.get("operation", "ADD")).upper(), MATH["ADD"])
    a, b, c = (ev.input(n, "Value", k) for k in range(3))
    return [lift(lambda x, y, z: float(op(_float(x), _float(y), _float(z))), a, b, c)]


def _vmath(op, a, b, s):
    a, b, s = _vec(a), _vec(b), _float(s)
    if op == "ADD":
        return a + b, 0.0
    if op == "SUBTRACT":
        return a - b, 0.0
    if op == "MULTIPLY":
        return Vec3(a.x * b.x, a.y * b.y, a.z * b.z), 0.0
    if op == "DIVIDE":
        return Vec3(_safe_div(a.x, b.x), _safe_div(a.y, b.y), _safe_div(a.z, b.z)), 0.0
    if op == "CROSS_PRODUCT":
        return a.cross(b), 0.0
    if op == "DOT_PRODUCT":
        return Vec3(), a.dot(b)
    if op == "LENGTH":
        return Vec3(), a.length()
    if op == "DISTANCE":
        return Vec3(), (a - b).length()
    if op == "SCALE":
        return a * s, 0.0
    if op == "NORMALIZE":
        return a.normalized() if a.length() > 0 else Vec3(), 0.0
    return a, 0.0


@node("vector_math")
def _vector_math(ev, n):
    op = str(n.values.get("operation", "ADD")).upper()
    a, b, s = ev.input(n, "Vector", 0), ev.input(n, "Vector", 1), ev.input(n, "Scale")
    return [lift(lambda x, y, z: _vmath(op, x, y, z)[0], a, b, s),
            lift(lambda x, y, z: _vmath(op, x, y, z)[1], a, b, s)]


@node("combine_xyz")
def _combine(ev, n):
    return [lift(lambda x, y, z: Vec3(_float(x), _float(y), _float(z)),
                 ev.input(n, "X"), ev.input(n, "Y"), ev.input(n, "Z"))]


@node("separate_xyz")
def _separate(ev, n):
    v = ev.input(n, "Vector")
    return [lift(lambda a: _vec(a).x, v), lift(lambda a: _vec(a).y, v), lift(lambda a: _vec(a).z, v)]


@node("map_range")
def _map_range(ev, n):
    def f(v, a, b, c, d):
        t = _safe_div(_float(v) - _float(a), _float(b) - _float(a))
        if n.values.get("clamp", True):
            t = max(0.0, min(1.0, t))
        return _float(c) + (_float(d) - _float(c)) * t
    return [lift(f, *(ev.input(n, k) for k in ("Value", "From Min", "From Max", "To Min", "To Max")))]


@node("clamp")
def _clamp(ev, n):
    return [lift(lambda v, a, b: max(_float(a), min(_float(b), _float(v))),
                 ev.input(n, "Value"), ev.input(n, "Min"), ev.input(n, "Max"))]


@node("compare")
def _compare(ev, n):
    op = str(n.values.get("operation", "GREATER_THAN")).upper()
    eps = float(n.values.get("epsilon", 0.001))
    fns = {"GREATER_THAN": lambda a, b: a > b, "LESS_THAN": lambda a, b: a < b,
           "EQUAL": lambda a, b: abs(a - b) <= eps, "NOT_EQUAL": lambda a, b: abs(a - b) > eps}
    fn = fns.get(op, fns["GREATER_THAN"])
    return [lift(lambda a, b: 1.0 if fn(_float(a), _float(b)) else 0.0, ev.input(n, "A"), ev.input(n, "B"))]


@node("noise_texture")
def _noise_texture(ev, n):
    vec = ev.input(n, "Vector") if (ev.has_link(n, "Vector") or "Vector" in n.values) else _position(ev, n)[0]
    scale, detail, rough = ev.input(n, "Scale"), ev.input(n, "Detail"), ev.input(n, "Roughness")

    def fac(p, s, d, r):
        return fbm(_vec(p), _float(s), _float(d), _float(r))

    def color(p, s, d, r):
        p = _vec(p)
        return Vec3(fbm(p, _float(s), _float(d), _float(r)),
                    fbm(p + Vec3(31.4, 7.1, 2.9), _float(s), _float(d), _float(r)),
                    fbm(p + Vec3(-5.3, 19.7, 13.3), _float(s), _float(d), _float(r)))
    return [lift(fac, vec, scale, detail, rough), lift(color, vec, scale, detail, rough)]


@node("align_euler_to_vector")
def _align(ev, n):
    return [lift(euler_from_z, ev.input(n, "Vector"))]

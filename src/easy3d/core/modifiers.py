"""The modifier stack: non-destructive mesh operations evaluated on top of an object's mesh.

``obj.modifiers`` is a list of plain dicts (saved, undoable)::

    {"type": "SUBSURF", "name": "Subdivision", "show_viewport": True, "show_render": True, "levels": 2}

``evaluated(obj)`` returns the mesh after the stack (the object's own mesh when it has none). The
result is cached per object and updated in place, so renderers see one stable Mesh whose
``version`` changes when the result does.
"""

import math

from . import editmesh as em
from .mathutils import Vec3
from .scene import Mesh

TYPES = {}   # type -> (label, defaults, function(mesh, settings, obj, scene) -> mesh)
# Simulations that move the mesh's vertices before the stack (sim/cloth.py): objects with
# deform(obj, scene) -> (key, local verts) or None. The key changes whenever the verts do.
DEFORMERS = []


def modifier(type_, label, **defaults):
    def wrap(fn):
        TYPES[type_] = (label, defaults, fn)
        return fn
    return wrap


def new(type_, **settings):
    """A modifier dict with the type's defaults, overridden by `settings`."""
    if type_ not in TYPES:
        raise ValueError(f"Unknown modifier {type_!r}: {', '.join(TYPES)}")
    label, defaults, _ = TYPES[type_]
    unknown = set(settings) - set(defaults) - {"name", "show_viewport", "show_render"}
    if unknown:
        raise ValueError(f"{type_} has no setting {', '.join(sorted(unknown))}; it has {', '.join(defaults)}")
    m = {"type": type_, "name": label, "show_viewport": True, "show_render": True}
    m.update(defaults)
    m.update(settings)
    return m


def _copy(mesh):
    m = Mesh([v.copy() for v in mesh.verts], list(mesh.faces), mesh.name)
    m.uvs = list(mesh.uvs) if mesh.uvs is not None else None
    m.smooth_angle = mesh.smooth_angle
    if mesh.colors_valid():
        m.vertex_colors = list(mesh.vertex_colors)
    fm = getattr(mesh, "face_material", None)
    m.face_material = list(fm) if fm is not None and len(fm) == len(mesh.faces) else None
    return m


# =============================================================================================
# Evaluation
# =============================================================================================
_cache = {}   # id(obj) -> (key, Mesh)


def _signature(obj, scene, render):
    parts = [id(obj.data), obj.data.version, len(obj.data.verts), len(obj.data.faces), render]
    for m in obj.modifiers:
        parts.append(tuple(sorted((k, _freeze(v)) for k, v in m.items())))
        if m.get("type") == "BOOLEAN" and scene is not None:
            other = _find(scene, m.get("object"))
            if other is not None and isinstance(other.data, Mesh):
                parts.append((id(other.data), other.data.version, tuple(other.matrix_world().m),
                              tuple(obj.matrix_world().m)))
        if m.get("type") == "NODES" and scene is not None:
            tree = scene.node_trees.get(m.get("group") or "GEOMETRY")
            if tree is not None:
                from . import geonodes
                parts.append((_freeze(tree.to_dict()), geonodes.dependencies(tree, scene, obj)))
    return tuple(parts)


def _freeze(v):
    if isinstance(v, (list, tuple)):
        return tuple(_freeze(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((k, _freeze(x)) for k, x in v.items()))
    return v


def _find(scene, name):
    return next((o for o in scene.objects if o.name == name), None) if name else None


def active(obj, render=False):
    key = "show_render" if render else "show_viewport"
    return [m for m in obj.modifiers if m.get(key, True) and m.get("type") in TYPES]


def _deformed(obj, scene):
    for d in DEFORMERS:
        out = d.deform(obj, scene)
        if out is not None:
            return out
    return None


def evaluated(obj, scene=None, render=False):
    """The object's mesh after its simulations (cloth) and modifiers (cached)."""
    if not isinstance(obj.data, Mesh):
        return obj.data
    if scene is None and (obj.modifiers or obj.simulations):
        from .context import ctx
        scene = ctx.scene
    deform = _deformed(obj, scene) if obj.simulations else None
    if deform is None and not active(obj, render):
        return obj.data
    key = (_signature(obj, scene, render), deform[0] if deform is not None else None)
    entry = _cache.get((id(obj), render))
    if entry is not None and entry[0] == key:
        return entry[1]
    mesh = _copy(obj.data)
    if deform is not None:
        mesh.verts = deform[1]
    for m in active(obj, render):
        _, _, fn = TYPES[m["type"]]
        settings = dict(m)
        if render and "render_levels" in m:
            settings["levels"] = m["render_levels"]
        try:
            mesh = fn(mesh, settings, obj, scene) or mesh
        except (ValueError, RuntimeError) as exc:   # a broken modifier is skipped, not fatal
            from . import log
            log.warn(f"{obj.name}: modifier {m.get('name')} skipped ({exc})")
    out = entry[1] if entry is not None else Mesh(name=obj.data.name)
    out.verts, out.faces, out.uvs = mesh.verts, mesh.faces, mesh.uvs
    out.vertex_colors = mesh.vertex_colors if mesh.colors_valid() else None
    fm = getattr(mesh, "face_material", None)
    out.face_material = fm if fm is not None and len(fm) == len(mesh.faces) else None
    out.smooth_angle = mesh.smooth_angle
    out.touch()
    _cache[(id(obj), render)] = (key, out)
    return out


def apply(obj, index, scene=None):
    """Bake modifier `index` (and those before it) into the object's mesh and remove it."""
    stack = obj.modifiers
    if not 0 <= index < len(stack):
        raise ValueError("No such modifier")
    keep_after = stack[index + 1:]
    obj.modifiers = stack[:index + 1]
    for m in obj.modifiers:   # applying evaluates what is there, viewport visibility aside
        m["show_viewport"] = True
    result = evaluated(obj, scene)
    data = obj.data
    em._set(data, result.verts, result.faces, [list(c) for c in result.uvs] if result.uvs is not None else None,
            compact=False)
    obj.modifiers = keep_after


# =============================================================================================
# Modifiers
# =============================================================================================
@modifier("SUBSURF", "Subdivision", levels=2, render_levels=2)
def subsurf(mesh, s, obj, scene):
    for _ in range(max(0, min(6, int(s.get("levels", 2))))):
        mesh = catmull_clark(mesh)
    return mesh


def catmull_clark(mesh):
    """One Catmull-Clark step (boundaries kept as B-spline curves, UVs subdivided linearly)."""
    V, F = mesh.verts, mesh.faces
    uvs = mesh.uvs if mesh.uvs is not None and len(mesh.uvs) == len(F) else None
    nv = len(V)
    face_pts = [em.face_center(V, f) for f in F]
    ef = em.edge_faces(F)
    edge_index = {}
    verts = [None] * nv
    for e, fs in ef.items():
        a, b = e
        if len(fs) == 2:
            p = (V[a] + V[b] + face_pts[fs[0]] + face_pts[fs[1]]) * 0.25
        else:
            p = (V[a] + V[b]) * 0.5
        edge_index[e] = len(verts)
        verts.append(p)
    # vertex points
    vf = [[] for _ in range(nv)]
    for fi, f in enumerate(F):
        for v in f:
            vf[v].append(fi)
    ve = [[] for _ in range(nv)]
    for e in ef:
        ve[e[0]].append(e)
        ve[e[1]].append(e)
    for v in range(nv):
        edges = ve[v]
        if not edges:
            verts[v] = V[v].copy()
            continue
        boundary = [e for e in edges if len(ef[e]) == 1]
        if boundary:
            if len(boundary) == 2:
                a = boundary[0][0] if boundary[0][1] == v else boundary[0][1]
                b = boundary[1][0] if boundary[1][1] == v else boundary[1][1]
                verts[v] = V[v] * 0.75 + (V[a] + V[b]) * 0.125
            else:   # a corner of non-manifold geometry: keep it
                verts[v] = V[v].copy()
            continue
        n = len(edges)
        fsum = Vec3()
        for fi in vf[v]:
            fsum = fsum + face_pts[fi]
        favg = fsum * (1.0 / len(vf[v]))
        rsum = Vec3()
        for a, b in edges:
            rsum = rsum + (V[a] + V[b]) * 0.5
        ravg = rsum * (1.0 / n)
        verts[v] = (favg + ravg * 2.0 + V[v] * (n - 3)) * (1.0 / n)
    faces, out_uv = [], []
    for fi, f in enumerate(F):
        c = len(verts)
        verts.append(face_pts[fi])
        n = len(f)
        fu = uvs[fi] if uvs is not None else None
        cu = (sum(u for u, _ in fu) / n, sum(w for _, w in fu) / n) if fu is not None else None
        for i in range(n):
            a, b, p = f[i], f[(i + 1) % n], f[(i - 1) % n]
            faces.append((a, edge_index[em.edge_key(a, b)], c, edge_index[em.edge_key(p, a)]))
            if fu is not None:
                ua, ub, up = fu[i], fu[(i + 1) % n], fu[(i - 1) % n]
                out_uv.append(((ua[0], ua[1]), ((ua[0] + ub[0]) / 2, (ua[1] + ub[1]) / 2), cu,
                               ((ua[0] + up[0]) / 2, (ua[1] + up[1]) / 2)))
    m = Mesh(name=mesh.name)
    m.verts, m.faces = verts, faces
    m.uvs = out_uv if uvs is not None else None
    m.smooth_angle = 180.0 if mesh.smooth_angle > 0 else 0.0   # subdivided surfaces shade smooth
    return m


@modifier("MIRROR", "Mirror", axis=[True, False, False], merge=True, merge_threshold=0.001)
def mirror(mesh, s, obj, scene):
    for k, on in enumerate(s.get("axis", [True, False, False])[:3]):
        if not on:
            continue
        n = len(mesh.verts)
        thr = float(s.get("merge_threshold", 0.001))
        verts = list(mesh.verts)
        for v in mesh.verts:
            p = v.copy()
            p[k] = -p[k]
            verts.append(p)
        faces = list(mesh.faces) + [tuple(i + n for i in reversed(f)) for f in mesh.faces]
        uvs = None
        if mesh.uvs is not None:
            uvs = list(mesh.uvs) + [tuple(reversed(c)) for c in mesh.uvs]
        remap = {}
        if s.get("merge", True):
            for i, v in enumerate(mesh.verts):
                if abs(v[k]) <= thr:
                    remap[i + n] = i
                    verts[i] = v.copy()
                    verts[i][k] = 0.0
        faces = [tuple(remap.get(i, i) for i in f) for f in faces]
        out = Mesh(name=mesh.name)
        em._set(out, verts, faces, [list(c) for c in uvs] if uvs is not None else None)
        out.smooth_angle = mesh.smooth_angle
        mesh = out
    return mesh


@modifier("ARRAY", "Array", count=3, relative_offset=[1.0, 0.0, 0.0], constant_offset=[0.0, 0.0, 0.0],
          merge=False, merge_threshold=0.001)
def array(mesh, s, obj, scene):
    count = max(1, min(1000, int(s.get("count", 3))))
    if not mesh.verts:
        return mesh
    lo = [min(v[k] for v in mesh.verts) for k in range(3)]
    hi = [max(v[k] for v in mesh.verts) for k in range(3)]
    rel, const = s.get("relative_offset", [1, 0, 0]), s.get("constant_offset", [0, 0, 0])
    step = Vec3(*((hi[k] - lo[k]) * rel[k] + const[k] for k in range(3)))
    n = len(mesh.verts)
    verts, faces, uvs = [], [], [] if mesh.uvs is not None else None
    for c in range(count):
        off = step * c
        verts += [v + off for v in mesh.verts]
        faces += [tuple(i + c * n for i in f) for f in mesh.faces]
        if uvs is not None:
            uvs += [list(x) for x in mesh.uvs]
    out = Mesh(name=mesh.name)
    em._set(out, verts, faces, uvs)
    out.smooth_angle = mesh.smooth_angle
    if s.get("merge"):
        out.selected_verts = set()
        em.merge_by_distance(out, float(s.get("merge_threshold", 0.001)), only_selected=False)
    return out


def vertex_normals(mesh):
    acc = [Vec3() for _ in mesh.verts]
    for f in mesh.faces:
        n = em.face_normal(mesh.verts, f)
        for v in f:
            acc[v] = acc[v] + n
    return [a.normalized() for a in acc]


@modifier("SOLIDIFY", "Solidify", thickness=0.05, offset=-1.0)
def solidify(mesh, s, obj, scene):
    """Give a surface thickness: a second shell along the vertex normals and a rim on open edges."""
    t = float(s.get("thickness", 0.05))
    off = float(s.get("offset", -1.0))   # -1: inward, 0: centred, 1: outward
    normals = vertex_normals(mesh)
    n = len(mesh.verts)
    outer = [v + nm * (t * (off + 1) / 2) for v, nm in zip(mesh.verts, normals)]
    inner = [v + nm * (t * (off - 1) / 2) for v, nm in zip(mesh.verts, normals)]
    verts = outer + inner
    faces = list(mesh.faces) + [tuple(i + n for i in reversed(f)) for f in mesh.faces]
    uvs = None
    if mesh.uvs is not None:
        uvs = [list(c) for c in mesh.uvs] + [list(reversed(c)) for c in mesh.uvs]
    ef = em.edge_faces(mesh.faces)
    for f in mesh.faces:
        for a, b in em.face_edges(f):
            if len(ef[em.edge_key(a, b)]) == 1:   # rim: the open edge joins the two shells
                faces.append((b, a, a + n, b + n))
                if uvs is not None:
                    uvs.append([(0, 0), (1, 0), (1, 1), (0, 1)])
    out = Mesh(name=mesh.name)
    em._set(out, verts, faces, uvs)
    out.smooth_angle = mesh.smooth_angle
    return out


@modifier("BEVEL", "Bevel", width=0.05, segments=2, angle_limit=30.0, profile=0.5)
def bevel(mesh, s, obj, scene):
    """Bevel the edges sharper than `angle_limit` degrees."""
    limit = math.cos(math.radians(float(s.get("angle_limit", 30.0))))
    ef = em.edge_faces(mesh.faces)
    normals = [em.face_normal(mesh.verts, f) for f in mesh.faces]
    edges = [e for e, fs in ef.items() if len(fs) == 2 and normals[fs[0]].dot(normals[fs[1]]) < limit]
    if not edges:
        return mesh
    out = _copy(mesh)
    em.bevel(out, edges=edges, offset=float(s.get("width", 0.05)), segments=int(s.get("segments", 2)),
             profile=float(s.get("profile", 0.5)))
    return out


@modifier("BOOLEAN", "Boolean", object="", operation="DIFFERENCE")
def boolean(mesh, s, obj, scene):
    from . import geometry
    other = _find(scene, s.get("object"))
    if other is None or not isinstance(other.data, Mesh) or other is obj:
        return mesh
    out = _copy(mesh)
    geometry.boolean(out, evaluated(other, scene), s.get("operation", "DIFFERENCE"),
                     geometry.object_matrix_to(other, obj))
    return out


@modifier("SMOOTH", "Smooth", factor=0.5, iterations=2)
def smooth(mesh, s, obj, scene):
    f = float(s.get("factor", 0.5))
    nbr = [set() for _ in mesh.verts]
    for face in mesh.faces:
        for a, b in em.face_edges(face):
            nbr[a].add(b)
            nbr[b].add(a)
    verts = [v.copy() for v in mesh.verts]
    for _ in range(max(0, int(s.get("iterations", 2)))):
        new = []
        for i, v in enumerate(verts):
            if not nbr[i]:
                new.append(v)
                continue
            c = Vec3()
            for j in nbr[i]:
                c = c + verts[j]
            c = c * (1.0 / len(nbr[i]))
            new.append(v.lerp(c, f))
        verts = new
    out = _copy(mesh)
    out.verts = verts
    return out


@modifier("WELD", "Weld", distance=0.001)
def weld(mesh, s, obj, scene):
    out = _copy(mesh)
    out.selected_verts = set()
    em.merge_by_distance(out, float(s.get("distance", 0.001)), only_selected=False)
    return out


@modifier("TRIANGULATE", "Triangulate", min_vertices=4)
def triangulate(mesh, s, obj, scene):
    lim = max(4, int(s.get("min_vertices", 4)))
    faces, uvs = [], [] if mesh.uvs is not None else None
    for fi, f in enumerate(mesh.faces):
        if len(f) < lim:
            faces.append(f)
            if uvs is not None:
                uvs.append(list(mesh.uvs[fi]))
            continue
        for i in range(1, len(f) - 1):   # fan (faces are convex enough after modelling ops)
            faces.append((f[0], f[i], f[i + 1]))
            if uvs is not None:
                c = mesh.uvs[fi]
                uvs.append([c[0], c[i], c[i + 1]])
    out = Mesh(name=mesh.name)
    em._set(out, mesh.verts, faces, uvs, compact=False)
    out.smooth_angle = mesh.smooth_angle
    return out


def _noise(x, y, z):
    """Smooth value noise in [-1, 1] (hash of the lattice, trilinear with smoothstep)."""
    def h(i, j, k):
        n = (i * 73856093) ^ (j * 19349663) ^ (k * 83492791)
        n = (n << 13) ^ n
        return 1.0 - ((n * (n * n * 15731 + 789221) + 1376312589) & 0x7FFFFFFF) / 1073741824.0

    xi, yi, zi = math.floor(x), math.floor(y), math.floor(z)
    fx, fy, fz = x - xi, y - yi, z - zi
    sx, sy, sz = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy), fz * fz * (3 - 2 * fz)
    out = 0.0
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                w = (sx if dx else 1 - sx) * (sy if dy else 1 - sy) * (sz if dz else 1 - sz)
                out += w * h(xi + dx, yi + dy, zi + dz)
    return out


@modifier("DISPLACE", "Displace", strength=0.2, scale=1.0, octaves=3)
def displace(mesh, s, obj, scene):
    """Push vertices along their normals by fractal noise."""
    k, sc = float(s.get("strength", 0.2)), max(1e-6, float(s.get("scale", 1.0)))
    normals = vertex_normals(mesh)
    out = _copy(mesh)
    verts = []
    for v, n in zip(mesh.verts, normals):
        amp, freq, d = 1.0, 1.0 / sc, 0.0
        for _ in range(max(1, int(s.get("octaves", 3)))):
            d += amp * _noise(v.x * freq, v.y * freq, v.z * freq)
            amp *= 0.5
            freq *= 2.0
        verts.append(v + n * (d * k))
    out.verts = verts
    return out


@modifier("NODES", "Geometry Nodes", group="GEOMETRY")
def nodes(mesh, s, obj, scene):
    """Run a geometry node tree (a key of scene.node_trees) on the mesh."""
    from . import geonodes
    tree = scene.node_trees.get(s.get("group") or "GEOMETRY") if scene is not None else None
    if tree is None or tree.tree_type != "GEOMETRY":
        raise ValueError(f"No geometry node group {s.get('group')!r}")
    return geonodes.evaluate_tree(tree, mesh, obj, scene)

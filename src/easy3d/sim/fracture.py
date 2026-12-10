"""Voronoi pre-fracture: split a solid into pieces ready to shatter as rigid bodies.

The native core cuts the cells (``core.voronoi_fracture``: convex cells from bisector planes, each
intersected with the solid by Manifold). Seeds are spread through the solid, evenly or crowded
around an impact point so the pieces are small where it is hit and large further away. Each piece
becomes its own object with its origin at its centre; with ``rigid=True`` they become sleeping
Active rigid bodies that wake when something hits them. The faces the cut makes use a second
material slot: the interior material (``interior_material``), shared by all the pieces.
"""

import math
import random

from ..core import geometry, modifiers
from ..core.mathutils import Vec3
from ..core.native import HAS_NATIVE, core
from ..core.scene import Mesh, Object

DENSITY = 1000.0   # kg/m^3 for pieces of an object that was not a rigid body yet (water-like)


def available():
    return HAS_NATIVE and hasattr(core, "voronoi_fracture")


def _triangles(verts, faces):
    for f in faces:
        for i in range(1, len(f) - 1):
            yield verts[f[0]], verts[f[i]], verts[f[i + 1]]


def inside(point, tris):
    """Ray parity: is `point` inside the closed surface made of `tris`? (A slanted ray avoids
    running exactly along edges of axis-aligned models.)"""
    d = (1.0, 0.000123, 0.000457)
    hits = 0
    px, py, pz = point
    for a, b, c in tris:
        e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        p = (d[1] * e2[2] - d[2] * e2[1], d[2] * e2[0] - d[0] * e2[2], d[0] * e2[1] - d[1] * e2[0])
        det = e1[0] * p[0] + e1[1] * p[1] + e1[2] * p[2]
        if abs(det) < 1e-14:
            continue
        inv = 1.0 / det
        s = (px - a[0], py - a[1], pz - a[2])
        u = (s[0] * p[0] + s[1] * p[1] + s[2] * p[2]) * inv
        if u < 0.0 or u > 1.0:
            continue
        q = (s[1] * e1[2] - s[2] * e1[1], s[2] * e1[0] - s[0] * e1[2], s[0] * e1[1] - s[1] * e1[0])
        v = (d[0] * q[0] + d[1] * q[1] + d[2] * q[2]) * inv
        if v < 0.0 or u + v > 1.0:
            continue
        if (e2[0] * q[0] + e2[1] * q[1] + e2[2] * q[2]) * inv > 0.0:
            hits += 1
    return hits % 2 == 1


def seeds(verts, faces, count, seed=0, impact=None, spread=None):
    """`count` points inside the solid: uniform, or normally distributed around `impact` with
    standard deviation `spread` (default: a quarter of the object's size)."""
    rng = random.Random(seed)
    lo = [min(v[k] for v in verts) for k in range(3)]
    hi = [max(v[k] for v in verts) for k in range(3)]
    size = max(hi[k] - lo[k] for k in range(3)) or 1.0
    tris = list(_triangles(verts, faces))
    sigma = float(spread) if spread else size * 0.25
    out, tries = [], 0
    while len(out) < count and tries < count * 200:
        tries += 1
        if impact is not None:
            p = tuple(impact[k] + rng.gauss(0.0, sigma) for k in range(3))
            if not all(lo[k] <= p[k] <= hi[k] for k in range(3)):
                continue
        else:
            p = tuple(lo[k] + rng.random() * (hi[k] - lo[k]) for k in range(3))
        if inside(p, tris):
            out.append(p)
    return out


def _plane_key(verts, loop, interior):
    """(inside?, plane rounded) of a polygon by its Newell normal, or None if it has no area."""
    n = Vec3()
    for i, vi in enumerate(loop):
        a, b = verts[vi], verts[loop[(i + 1) % len(loop)]]
        n = n + Vec3((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y))
    ln = n.length()
    if ln < 1e-12:
        return None
    n = n * (1.0 / ln)
    return (interior, round(n.x, 3), round(n.y, 3), round(n.z, 3), round(n.dot(verts[loop[0]]), 3))


def _piece_mesh(cell, name, with_uvs):
    """Native cell -> (Mesh around its centre, centre, volume). Coplanar triangles of a side merge
    into n-gons; the new inside faces are returned too (indices into the faces)."""
    flat = cell["verts"]
    verts = [Vec3(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]
    tris, ids = cell["tris"], cell["face_ids"]
    # volume-weighted centre (signed tetrahedra from the origin)
    vol, cx, cy, cz = 0.0, 0.0, 0.0, 0.0
    for t in range(len(tris) // 3):
        a, b, c = (verts[i] for i in tris[3 * t:3 * t + 3])
        v = a.dot(b.cross(c)) / 6.0
        vol += v
        cx += v * (a.x + b.x + c.x) / 4.0
        cy += v * (a.y + b.y + c.y) / 4.0
        cz += v * (a.z + b.z + c.z) / 4.0
    if vol <= 1e-12:
        return None
    centre = Vec3(cx / vol, cy / vol, cz / vol)
    groups, keys, keep = [], {}, []
    for t in range(len(tris) // 3):
        key = _plane_key(verts, tris[3 * t:3 * t + 3], ids[t] < 0)
        if key is None:
            continue
        keep.append(t)
        groups.append(keys.setdefault(key, len(keys)))
    sub_tris = [i for t in keep for i in tris[3 * t:3 * t + 3]]
    sub_uvs = [u for t in keep for u in cell["tri_uvs"][6 * t:6 * t + 6]] if with_uvs else None
    faces, uvs = geometry._polygons(sub_tris, sub_uvs, groups)
    # inside faces: their plane appears among the inside triangles' planes
    inside_planes = {k[1:] for k in keys if k[0]}
    interior = set()
    for i, f in enumerate(faces):
        key = _plane_key(verts, f, True)
        if key is not None and key[1:] in inside_planes:
            interior.add(i)
    mesh = Mesh([v - centre for v in verts], faces, name)
    if uvs is not None:
        mesh.uvs = uvs
    return mesh, centre, vol, interior


def interior_material(obj, color=None):
    """The material of the faces a fracture cuts: a rougher, slightly darker copy of the object's own
    (glass stays glass), or `color` (sRGB) over that."""
    from ..materials.material import new_material
    outer = obj.material()
    inside = new_material(f"{outer.name if outer is not None else obj.name} Inside")
    if outer is not None:
        name = inside.name
        inside.load_dict(outer.to_dict())
        inside.name = name
        inside.base_color = tuple(c * 0.82 for c in outer.base_color[:3])
        inside.roughness = max(0.8, float(outer.roughness)) if outer.transmission < 0.5 else outer.roughness
        inside.emission_strength = 0.0
    else:
        inside.base_color, inside.roughness = (0.6, 0.6, 0.6), 0.85
    if color is not None:
        inside.base_color = tuple(float(c) for c in color[:3])
    return inside


def neighbours(built, seed_of, pts):
    """Shared cut area (m^2) between pieces: {(i, j): area} with i < j (indices into built). A cut
    face lies on the bisector plane of its piece's seed and the neighbour's, so reflecting the seed
    across the face lands on the neighbour's seed."""
    if len(pts) < 2:
        return {}
    lo = [min(p[k] for p in pts) for k in range(3)]
    hi = [max(p[k] for p in pts) for k in range(3)]
    h = max(1e-6, (max(1e-12, (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])) / len(pts)) ** (1 / 3),
            max(b - a for a, b in zip(lo, hi)) / 64.0)
    grid = {}
    for j, p in enumerate(pts):
        grid.setdefault(tuple(int(math.floor(c / h)) for c in p), []).append(j)
    piece_of = {s: i for i, s in enumerate(seed_of)}
    out = {}
    for i, (mesh, centre, _, interior) in enumerate(built):
        si = pts[seed_of[i]]
        for fi in interior:
            f = mesh.faces[fi]
            vs = [mesh.verts[v] + centre for v in f]
            nx = ny = nz = 0.0
            for a, b in zip(vs, vs[1:] + vs[:1]):   # Newell normal: its length is twice the area
                nx += (a.y - b.y) * (a.z + b.z)
                ny += (a.z - b.z) * (a.x + b.x)
                nz += (a.x - b.x) * (a.y + b.y)
            ln = math.sqrt(nx * nx + ny * ny + nz * nz)
            if ln <= 1e-15:
                continue
            n = (nx / ln, ny / ln, nz / ln)
            c = [sum(v[k] for v in vs) / len(vs) for k in range(3)]
            d = sum((si[k] - c[k]) * n[k] for k in range(3))
            q = [si[k] - 2.0 * d * n[k] for k in range(3)]
            cell = [int(math.floor(x / h)) for x in q]
            best, best_d = None, 0.05 * h
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in grid.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), ()):
                            dist = math.dist(q, pts[j])
                            if dist < best_d and j != seed_of[i]:
                                best, best_d = j, dist
            if best is None or best not in piece_of:
                continue
            key = tuple(sorted((i, piece_of[best])))
            out[key] = out.get(key, 0.0) + ln / 2.0
    return {k: a / 2.0 for k, a in out.items()}   # each shared face was counted from both sides


def fracture(scene, obj, count=20, seed=0, impact=None, spread=None, rigid=True, hide_original=True,
             interior=None, glue=0.0):
    """Split `obj` into about `count` pieces (new objects, returned). See the module docstring.
    `interior`: the material of the cut faces (a Material, an sRGB colour, or None: made from the
    object's own); the pieces carry it in a second material slot. `glue` (kPa, rigid pieces): hold
    each piece to its neighbours until something tears them apart (0: loose)."""
    if not available():
        raise RuntimeError("Fracture needs the native core (easy3d._core)")
    if not isinstance(obj.data, Mesh) or not obj.data.faces:
        raise ValueError(f"{obj.name} is not a mesh with faces")
    count = max(2, min(int(count), 500))
    mesh = modifiers.evaluated(obj, scene)
    m = obj.matrix_world()
    verts = [tuple(m.transform3(v)) for v in mesh.verts]
    faces = [list(f) for f in mesh.faces]
    if geometry._flips(m):
        faces = [f[::-1] for f in faces]
    from ..core.uvs import valid
    uvs = None
    if valid(mesh):
        uvs = []
        for f, c in zip(mesh.faces, mesh.uvs):
            c = list(c)
            uvs.extend(tuple(u) for u in (c[::-1] if geometry._flips(m) else c))
        if len(uvs) != sum(len(f) for f in faces):
            uvs = None
    pts = seeds(verts, faces, count, seed, impact, spread)
    if len(pts) < 2:
        raise ValueError(f"{obj.name} has no room inside for seeds (is it a closed solid?)")
    try:
        cells = core.voronoi_fracture(verts, faces, uvs, pts)
    except RuntimeError as exc:
        raise ValueError(str(exc)) from None

    sim = obj.simulations.get("rigid_body")
    base = dict(sim.settings) if sim is not None else {}
    built, seed_of = [], []
    for k, c in enumerate(cells):
        b = _piece_mesh(c, f"{obj.name}_cell", uvs is not None) if c is not None else None
        if b:
            built.append(b)
            seed_of.append(k)
    total = sum(b[2] for b in built) or 1.0
    mass = float(base["mass"]) if "mass" in base else DENSITY * total   # whole object, split by volume
    from ..materials.material import Material
    inside = interior if isinstance(interior, Material) else interior_material(obj, interior)
    outer_mats = list(obj.materials)
    if not outer_mats:
        outer = Material(f"{obj.name} Surface", (0.8, 0.8, 0.8))
        outer_mats = [outer]
    outer_slot = min(max(0, obj.active_material), len(outer_mats) - 1)
    pieces = []
    for i, (piece, centre, vol, interior) in enumerate(built):
        piece.smooth_angle = mesh.smooth_angle
        o = Object(f"{obj.name}_cell_{i + 1:03d}", "MESH", piece)
        o.location = centre
        o.materials = outer_mats + [inside]
        o.active_material = outer_slot
        cut = set(interior)
        piece.face_material = [len(outer_mats) if f in cut else outer_slot for f in range(len(piece.faces))]
        o.props = dict(obj.props)
        o.props["fracture_interior_faces"] = sorted(interior)
        o.props["fractured_from"] = obj.name
        o.props.pop("fracture_glue", None)   # a piece fractured again: its pieces get their own
        if "ballistic_material" in obj.props:
            o.props["ballistic_material"] = obj.props["ballistic_material"]
        scene.link(o, select=False)
        if rigid:
            from . import base as simbase
            s = simbase.add_simulation(o, "rigid_body")
            for k, v in base.items():
                if k in s.settings:
                    s.settings[k] = v
            s.settings["type"] = "Active"
            s.settings["shape"] = "Convex Hull"       # Voronoi cells of convex parts are convex
            s.settings["mass"] = mass * vol / total
            s.settings["start_deactivated"] = True
            s.settings["glue_strength"] = float(glue)
        pieces.append(o)
    shared = neighbours(built, seed_of, pts)
    for (i, j), area in shared.items():   # names, so it survives saving and undo
        pieces[i].props.setdefault("fracture_glue", {})[pieces[j].name] = round(area, 8)
        pieces[j].props.setdefault("fracture_glue", {})[pieces[i].name] = round(area, 8)
    if hide_original:
        obj.visible = False
        if sim is not None:
            from . import base as simbase
            simbase.remove_simulation(obj, "rigid_body")
    scene.select_many(pieces)
    return pieces


def impact_point(scene, obj, origin, direction):
    """Where a ray first hits `obj` (world space), for crowding seeds around a hit."""
    mesh = modifiers.evaluated(obj, scene)
    m = obj.matrix_world()
    verts = [tuple(m.transform3(v)) for v in mesh.verts]
    best = math.inf
    ox, oy, oz = origin
    dl = math.sqrt(sum(c * c for c in direction)) or 1.0
    d = tuple(c / dl for c in direction)
    for a, b, c in _triangles(verts, mesh.faces):
        e1 = [b[k] - a[k] for k in range(3)]
        e2 = [c[k] - a[k] for k in range(3)]
        p = [d[1] * e2[2] - d[2] * e2[1], d[2] * e2[0] - d[0] * e2[2], d[0] * e2[1] - d[1] * e2[0]]
        det = sum(e1[k] * p[k] for k in range(3))
        if abs(det) < 1e-14:
            continue
        s = [ox - a[0], oy - a[1], oz - a[2]]
        u = sum(s[k] * p[k] for k in range(3)) / det
        if not 0.0 <= u <= 1.0:
            continue
        q = [s[1] * e1[2] - s[2] * e1[1], s[2] * e1[0] - s[0] * e1[2], s[0] * e1[1] - s[1] * e1[0]]
        v = sum(d[k] * q[k] for k in range(3)) / det
        if v < 0.0 or u + v > 1.0:
            continue
        t = sum(e2[k] * q[k] for k in range(3)) / det
        if 1e-9 < t < best:
            best = t
    if best == math.inf:
        return None
    return tuple(origin[k] + d[k] * best for k in range(3))

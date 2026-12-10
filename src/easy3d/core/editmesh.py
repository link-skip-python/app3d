"""Edit Mode mesh operations on Easy3D's polygon meshes (``Mesh.verts`` / ``faces`` / ``uvs``).

Faces are vertex index tuples wound counter-clockwise seen from outside. Every operation keeps
the mesh valid: no unused vertices (``_compact``), the UV map stays parallel to the faces (new
corners get interpolated UVs), and it leaves a sensible selection: the new geometry, the way
Blender does.

Selection: ``mesh.selected_verts`` (Vertex / Edge select) and ``mesh.selected_faces`` (Face select;
an explicit set, because selecting the vertices of two opposite cube faces would otherwise select
all six). An operation that works on faces takes ``selected_faces`` when it is non-empty, else the
faces whose vertices are all selected.
"""

import math

from .mathutils import Vec3

EPS = 1e-9


# =============================================================================================
# Helpers
# =============================================================================================
def _v(p):
    return Vec3(p.x, p.y, p.z)


def face_normal(verts, face):
    """Newell normal (unit; zero for a degenerate face)."""
    nx = ny = nz = 0.0
    n = len(face)
    for i in range(n):
        a, b = verts[face[i]], verts[face[(i + 1) % n]]
        nx += (a.y - b.y) * (a.z + b.z)
        ny += (a.z - b.z) * (a.x + b.x)
        nz += (a.x - b.x) * (a.y + b.y)
    ln = math.sqrt(nx * nx + ny * ny + nz * nz)
    return Vec3(nx / ln, ny / ln, nz / ln) if ln > EPS else Vec3(0, 0, 0)


def face_center(verts, face):
    n = len(face)
    return Vec3(sum(verts[i].x for i in face) / n, sum(verts[i].y for i in face) / n,
                sum(verts[i].z for i in face) / n)


def edge_key(a, b):
    return (a, b) if a < b else (b, a)


def face_edges(face):
    n = len(face)
    return [(face[i], face[(i + 1) % n]) for i in range(n)]


def edge_faces(faces):
    """{sorted edge: [face index, ...]}"""
    out = {}
    for fi, f in enumerate(faces):
        for a, b in face_edges(f):
            out.setdefault(edge_key(a, b), []).append(fi)
    return out


def vert_faces(faces, nverts):
    out = [[] for _ in range(nverts)]
    for fi, f in enumerate(faces):
        for v in f:
            out[v].append(fi)
    return out


def _uvs(mesh):
    """A mutable copy of the UV map, or None when the mesh has no valid one."""
    from .uvs import valid
    return [list(c) for c in mesh.uvs] if valid(mesh) else None


def _lerp_uv(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def selected_faces(mesh):
    sel = getattr(mesh, "selected_faces", None)
    if sel:
        return sorted(i for i in sel if 0 <= i < len(mesh.faces))
    sv = mesh.selected_verts
    return [i for i, f in enumerate(mesh.faces) if f and all(v in sv for v in f)]


def selected_edges(mesh):
    """Edges with both vertices selected (or the edges of selected faces in Face select)."""
    if getattr(mesh, "selected_faces", None):
        return sorted({edge_key(a, b) for fi in selected_faces(mesh) for a, b in face_edges(mesh.faces[fi])})
    sv = mesh.selected_verts
    return sorted({edge_key(a, b) for f in mesh.faces for a, b in face_edges(f) if a in sv and b in sv})


def select(mesh, verts=(), faces=()):
    """Set the selection: the faces' vertices are selected with them."""
    faces = set(faces)
    mesh.selected_faces = faces
    mesh.selected_verts = set(verts) | {v for fi in faces for v in mesh.faces[fi]}


def _clean_face(face, uv=None):
    """Drop repeated consecutive vertices (merges); None when fewer than 3 remain."""
    out, out_uv = [], []
    n = len(face)
    for i in range(n):
        if face[i] != face[(i - 1) % n] or n == 1:
            out.append(face[i])
            if uv is not None:
                out_uv.append(uv[i])
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
        if uv is not None:
            out_uv.pop()
    if len(set(out)) < 3:
        return None, None
    return tuple(out), (out_uv if uv is not None else None)


def _carry_vertex_attrs(mesh, source, new_verts):
    """Per-vertex layers (colours, weights) follow the vertices: index `source[i]` of the old
    numbering becomes vertex i. Vertices made by the operation copy their nearest old vertex."""
    old_n = len(mesh.verts)
    layers = []
    if mesh.vertex_colors is not None and len(mesh.vertex_colors) == old_n:
        layers.append(("c", None, mesh.vertex_colors))
    for name, w in mesh.vertex_groups.items():
        if len(w) == old_n:
            layers.append(("g", name, w))
    if not layers:
        return
    if any(i >= old_n for i in source) and old_n:
        old = mesh.verts
        cell = {}
        for i, v in enumerate(old):
            cell.setdefault((round(v.x, 3), round(v.y, 3), round(v.z, 3)), i)

        def nearest(p):
            hit = cell.get((round(p[0], 3), round(p[1], 3), round(p[2], 3)))
            if hit is not None:
                return hit
            return min(range(old_n), key=lambda k: (old[k].x - p[0]) ** 2 + (old[k].y - p[1]) ** 2 + (old[k].z - p[2]) ** 2)
        src = [i if i < old_n else nearest(tuple(new_verts[k])) for k, i in enumerate(source)]
    else:
        src = [min(i, old_n - 1) for i in source] if old_n else []
    for kind, name, vals in layers:
        new = [vals[i] for i in src]
        if kind == "c":
            mesh.vertex_colors = new
        else:
            mesh.vertex_groups[name] = new


def _set(mesh, verts, faces, uvs, sel_verts=None, sel_faces=None, compact=True):
    """Install new geometry: drops degenerate faces and duplicate faces, then unused vertices
    (renumbering the selection), and bumps the mesh version."""
    from .matslots import carry
    slots = carry(mesh.faces, getattr(mesh, "face_material", None), faces, len(mesh.verts))
    keep_f, keep_uv, keep_slot, seen = [], [], [], set()
    face_map = {}
    for i, f in enumerate(faces):
        f, uv = _clean_face(f, uvs[i] if uvs is not None else None)
        if f is None:
            continue
        k = frozenset(f)
        if k in seen and len(k) == len(f):
            continue
        seen.add(k)
        face_map[i] = len(keep_f)
        keep_f.append(f)
        keep_uv.append(uv)
        keep_slot.append(slots[i] if slots is not None else 0)
    sel_faces = {face_map[i] for i in (sel_faces or ()) if i in face_map}
    source = list(range(len(verts)))
    if compact:
        used = sorted({v for f in keep_f for v in f})
        remap = {old: new for new, old in enumerate(used)}
        verts = [verts[i] for i in used]
        source = used
        keep_f = [tuple(remap[v] for v in f) for f in keep_f]
        sel_verts = {remap[v] for v in (sel_verts or ()) if v in remap}
    else:
        sel_verts = set(sel_verts or ())
    _carry_vertex_attrs(mesh, source, verts)
    mesh.verts = [_v(p) for p in verts]
    mesh.faces = keep_f
    mesh.uvs = [tuple(tuple(c) for c in uv) for uv in keep_uv] if uvs is not None else None
    mesh.face_material = keep_slot if slots is not None else None
    mesh.selected_verts = sel_verts
    mesh.selected_faces = sel_faces
    mesh.touch()
    return mesh


# =============================================================================================
# Extrude / inset
# =============================================================================================
def _region(mesh, faces):
    """Duplicate the vertices of a face region and stitch side quads along its boundary.
    Returns (verts, faces, uvs, new index of each region vertex, region face indices, side face
    indices, boundary [(a, b)] in region winding)."""
    verts = list(mesh.verts)
    out = list(mesh.faces)
    uvs = _uvs(mesh)
    region = set(faces)
    count = {}
    for fi in region:
        for a, b in face_edges(out[fi]):
            k = edge_key(a, b)
            count[k] = count.get(k, 0) + 1
    rverts = sorted({v for fi in region for v in out[fi]})
    new = {}
    for v in rverts:
        new[v] = len(verts)
        verts.append(_v(verts[v]))
    boundary, side_uv = [], []
    for fi in sorted(region):
        f = out[fi]
        for i, (a, b) in enumerate(face_edges(f)):
            if count[edge_key(a, b)] == 1:
                boundary.append((a, b))
                if uvs is not None:
                    ua, ub = uvs[fi][i], uvs[fi][(i + 1) % len(f)]
                    side_uv.append([ua, ub, ub, ua])
        out[fi] = tuple(new[v] for v in f)
    sides = []
    for k, (a, b) in enumerate(boundary):
        sides.append(len(out))
        out.append((a, b, new[b], new[a]))
        if uvs is not None:
            uvs.append(side_uv[k])
    return verts, out, uvs, new, sorted(region), sides, boundary


def region_normal(mesh, faces):
    n = Vec3()
    for fi in faces:
        f = mesh.faces[fi]
        n = n + face_normal(mesh.verts, f) * max(_area(mesh.verts, f), EPS)
    ln = n.length()
    return n * (1.0 / ln) if ln > EPS else Vec3(0, 0, 1)


def _area(verts, f):
    c = face_center(verts, f)
    a = Vec3()
    for i in range(len(f)):
        a = a + (verts[f[i]] - c).cross(verts[f[(i + 1) % len(f)]] - c)
    return a.length() * 0.5


def extrude_region(mesh, faces=None, offset=None, distance=1.0):
    """Extrude a face region (default: the selection) and move it by `offset` (a vector) or
    `distance` along the region's average normal. Returns the moved region's face indices."""
    faces = selected_faces(mesh) if faces is None else list(faces)
    if not faces:
        raise ValueError("No faces selected to extrude")
    move = Vec3(*offset) if offset is not None else region_normal(mesh, faces) * float(distance)
    verts, out, uvs, new, region, _, _ = _region(mesh, faces)
    for v in new.values():
        verts[v] = verts[v] + move
    _set(mesh, verts, out, uvs, sel_verts=set(new.values()), sel_faces=set(region))
    return selected_faces(mesh)


def extrude_individual(mesh, faces=None, distance=1.0):
    """Extrude every face on its own along its normal."""
    faces = selected_faces(mesh) if faces is None else list(faces)
    if not faces:
        raise ValueError("No faces selected to extrude")
    normals = {fi: face_normal(mesh.verts, mesh.faces[fi]) for fi in faces}
    moved = []
    for fi in sorted(faces):
        # one region per face; indices of earlier faces stay put (new faces are appended)
        verts, out, uvs, new, _, _, _ = _region(mesh, [fi])
        for v in new.values():
            verts[v] = verts[v] + normals[fi] * float(distance)
        _set(mesh, verts, out, uvs, compact=False)
        moved.append(fi)
    _set(mesh, mesh.verts, mesh.faces, _uvs(mesh),
         sel_verts={v for fi in moved for v in mesh.faces[fi]}, sel_faces=set(moved))
    return moved


def extrude_edges(mesh, edges=None, offset=(0, 0, 1)):
    """Extrude edges (default: the selected ones) into quads, moving the copies by `offset`."""
    edges = selected_edges(mesh) if edges is None else [edge_key(*e) for e in edges]
    if not edges:
        raise ValueError("No edges selected to extrude")
    ef = edge_faces(mesh.faces)
    verts = list(mesh.verts)
    out = list(mesh.faces)
    uvs = _uvs(mesh)
    move = Vec3(*offset)
    new = {}
    for a, b in edges:
        for v in (a, b):
            if v not in new:
                new[v] = len(verts)
                verts.append(verts[v] + move)
    for a, b in edges:
        # wind the quad against the edge's face so normals agree
        owner = ef.get((a, b), [])
        if owner:
            f = out[owner[0]]
            i = f.index(a)
            if f[(i + 1) % len(f)] == a or f[(i + 1) % len(f)] != b:
                a, b = b, a
        out.append((b, a, new[a], new[b]))
        if uvs is not None:
            uvs.append([(0, 0), (1, 0), (1, 1), (0, 1)])
    _set(mesh, verts, out, uvs, sel_verts=set(new.values()))


def inset(mesh, faces=None, thickness=0.1, depth=0.0, individual=False):
    """Inset faces: a border ring of `thickness` (measured in the face planes), the inner part
    pushed by `depth` along the normal. `individual` insets every face on its own."""
    faces = selected_faces(mesh) if faces is None else list(faces)
    if not faces:
        raise ValueError("No faces selected to inset")
    if individual:
        for fi in sorted(faces):
            _inset_region(mesh, [fi], thickness, depth)
        sel = set(faces)
        _set(mesh, mesh.verts, mesh.faces, _uvs(mesh), sel_verts={v for fi in sel for v in mesh.faces[fi]},
             sel_faces=sel, compact=False)
    else:
        _inset_region(mesh, faces, thickness, depth)
    return selected_faces(mesh)


def _inset_region(mesh, faces, thickness, depth):
    normals = {fi: face_normal(mesh.verts, mesh.faces[fi]) for fi in faces}
    rn = region_normal(mesh, faces)
    old_verts = list(mesh.verts)
    verts, out, uvs, new, region, sides, boundary = _region(mesh, faces)
    # every boundary vertex moves inward along the bisector of its two boundary edges
    owner = {}
    for fi in region:
        f = mesh.faces[fi]
        for a, b in face_edges(f):
            owner[(a, b)] = fi
    inward = {}
    for a, b in boundary:
        n = normals[owner[(a, b)]]
        d = (old_verts[b] - old_verts[a])
        ln = d.length()
        if ln < EPS:
            continue
        side = n.cross(d * (1.0 / ln))   # points into the face for counter-clockwise winding
        for v in (a, b):
            inward.setdefault(v, []).append(side)
    for v, dirs in inward.items():
        s = Vec3()
        for d in dirs:
            s = s + d
        ln = s.length()
        if ln < EPS:
            continue
        s = s * (1.0 / ln)
        cos = max(0.2, min(d.dot(s) for d in dirs))   # miter: keep `thickness` from both edges
        verts[new[v]] = verts[new[v]] + s * (thickness / cos)
    for v in new.values():
        verts[v] = verts[v] + rn * float(depth)
    if uvs is not None:   # inner corners: the UVs move like the vertices, within each face
        for fi in region:
            f_old, f_new = mesh.faces[fi], out[fi]
            uvs[fi] = [_uv_at(old_verts, f_old, uvs[fi], verts[nv]) for nv in f_new]
    _set(mesh, verts, out, uvs, sel_verts=set(new.values()), sel_faces=set(region))


def _uv_at(verts, face, face_uv, p):
    """UV of point p inside a face: barycentric in the corner triangle fan that holds it."""
    c = face_center(verts, face)
    cu = (sum(u for u, _ in face_uv) / len(face_uv), sum(v for _, v in face_uv) / len(face_uv))
    best, best_err = cu, float("inf")
    for i in range(len(face)):
        a, b = verts[face[i]], verts[face[(i + 1) % len(face)]]
        w = _barycentric(p, c, a, b)
        err = sum(max(0.0, -x) for x in w)
        if err < best_err:
            ua, ub = face_uv[i], face_uv[(i + 1) % len(face)]
            best = (w[0] * cu[0] + w[1] * ua[0] + w[2] * ub[0], w[0] * cu[1] + w[1] * ua[1] + w[2] * ub[1])
            best_err = err
    return best


def _barycentric(p, a, b, c):
    v0, v1, v2 = b - a, c - a, p - a
    d00, d01, d11 = v0.dot(v0), v0.dot(v1), v1.dot(v1)
    d20, d21 = v2.dot(v0), v2.dot(v1)
    den = d00 * d11 - d01 * d01
    if abs(den) < EPS:
        return (1.0, 0.0, 0.0)
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    return (1.0 - v - w, v, w)


# =============================================================================================
# Subdivide
# =============================================================================================
def subdivide(mesh, faces=None, cuts=1):
    """Split the selected faces `cuts` times per edge: quads into grids, triangles into
    triangles, other polygons into quads around a centre vertex (one cut) or a triangle fan.
    Neighbouring faces get the new edge vertices too, so the mesh stays closed."""
    faces = selected_faces(mesh) if faces is None else list(faces)
    cuts = max(1, int(cuts))
    if not faces:
        raise ValueError("No faces selected to subdivide")
    verts = list(mesh.verts)
    uvs = _uvs(mesh)
    region = set(faces)
    cut_edges = {edge_key(a, b) for fi in region for a, b in face_edges(mesh.faces[fi])}
    edge_pts = {}   # sorted edge -> [new vertex] from the lower index to the higher
    for a, b in sorted(cut_edges):
        pts = []
        for k in range(1, cuts + 1):
            pts.append(len(verts))
            verts.append(verts[a].lerp(verts[b], k / (cuts + 1)))
        edge_pts[(a, b)] = pts

    def along(a, b):
        pts = edge_pts.get(edge_key(a, b))
        if pts is None:
            return []
        return pts if a < b else pts[::-1]

    out, out_uv, new_sel = [], [], set()
    for fi, f in enumerate(mesh.faces):
        fu = uvs[fi] if uvs is not None else None
        if fi not in region:
            poly, puv = [], []
            for i, (a, b) in enumerate(face_edges(f)):
                poly.append(a)
                mids = along(a, b)
                poly.extend(mids)
                if fu is not None:
                    puv.append(fu[i])
                    for k in range(len(mids)):
                        puv.append(_lerp_uv(fu[i], fu[(i + 1) % len(f)], (k + 1) / (cuts + 1)))
            out.append(tuple(poly))
            out_uv.append(puv if fu is not None else None)
            continue
        start = len(out)
        if len(f) == 4:
            _grid_quad(f, fu, along, verts, cuts, out, out_uv)
        elif len(f) == 3:
            _grid_tri(f, fu, along, verts, cuts, out, out_uv)
        else:
            _fan_ngon(f, fu, along, verts, cuts, out, out_uv)
        new_sel.update(range(start, len(out)))
    _set(mesh, verts, out, out_uv if uvs is not None else None,
         sel_verts={v for fi in new_sel for v in out[fi]}, sel_faces=new_sel)
    return selected_faces(mesh)


def _grid_quad(f, fu, along, verts, cuts, out, out_uv):
    n = cuts + 1
    a, b, c, d = f
    bottom = [a] + along(a, b) + [b]          # u along a -> b
    right = [b] + along(b, c) + [c]           # v along b -> c
    top = [d] + along(d, c) + [c]             # u along d -> c
    left = [a] + along(a, d) + [d]            # v along a -> d
    grid = [[None] * (n + 1) for _ in range(n + 1)]   # grid[j][i]: i along u, j along v
    for i in range(n + 1):
        grid[0][i], grid[n][i] = bottom[i], top[i]
    for j in range(n + 1):
        grid[j][0], grid[j][n] = left[j], right[j]
    for j in range(1, n):
        for i in range(1, n):
            p = verts[left[j]].lerp(verts[right[j]], i / n)
            grid[j][i] = len(verts)
            verts.append(p)

    def uv(i, j):
        u, v = i / n, j / n
        lo = _lerp_uv(fu[0], fu[1], u)
        hi = _lerp_uv(fu[3], fu[2], u)
        return _lerp_uv(lo, hi, v)

    for j in range(n):
        for i in range(n):
            out.append((grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]))
            out_uv.append([uv(i, j), uv(i + 1, j), uv(i + 1, j + 1), uv(i, j + 1)] if fu is not None else None)


def _grid_tri(f, fu, along, verts, cuts, out, out_uv):
    n = cuts + 1
    a, b, c = f
    # rows from edge a-b (row 0) up to c (row n); row j has n - j + 1 points
    rows = []
    ab, ac, bc = [a] + along(a, b) + [b], [a] + along(a, c) + [c], [b] + along(b, c) + [c]
    bary = []
    for j in range(n + 1):
        row, brow = [], []
        for i in range(n - j + 1):
            w = ((n - i - j) / n, i / n, j / n)   # weights of a, b, c
            if j == 0:
                idx = ab[i]
            elif i == 0:
                idx = ac[j]
            elif i == n - j:
                idx = bc[j]
            else:
                idx = len(verts)
                verts.append(verts[a] * w[0] + verts[b] * w[1] + verts[c] * w[2])
            row.append(idx)
            brow.append(w)
        rows.append(row)
        bary.append(brow)

    def uv(w):
        return (w[0] * fu[0][0] + w[1] * fu[1][0] + w[2] * fu[2][0], w[0] * fu[0][1] + w[1] * fu[1][1] + w[2] * fu[2][1])

    for j in range(n):
        for i in range(n - j):
            tri = [(j, i), (j, i + 1), (j + 1, i)]
            out.append(tuple(rows[r][k] for r, k in tri))
            out_uv.append([uv(bary[r][k]) for r, k in tri] if fu is not None else None)
            if i < n - j - 1:
                tri = [(j, i + 1), (j + 1, i + 1), (j + 1, i)]
                out.append(tuple(rows[r][k] for r, k in tri))
                out_uv.append([uv(bary[r][k]) for r, k in tri] if fu is not None else None)


def _fan_ngon(f, fu, along, verts, cuts, out, out_uv):
    c = len(verts)
    verts.append(face_center(verts, f))
    cu = None
    if fu is not None:
        cu = (sum(u for u, _ in fu) / len(fu), sum(v for _, v in fu) / len(fu))
    ring, ring_uv = [], []
    for i, (a, b) in enumerate(face_edges(f)):
        ring.append(a)
        mids = along(a, b)
        ring.extend(mids)
        if fu is not None:
            ring_uv.append(fu[i])
            for k in range(len(mids)):
                ring_uv.append(_lerp_uv(fu[i], fu[(i + 1) % len(f)], (k + 1) / (cuts + 1)))
    m = len(ring)
    if cuts == 1:   # quads: corner, next midpoint, centre, previous midpoint
        for k in range(0, m, 2):
            out.append((ring[k], ring[(k + 1) % m], c, ring[(k - 1) % m]))
            out_uv.append([ring_uv[k], ring_uv[(k + 1) % m], cu, ring_uv[(k - 1) % m]] if fu is not None else None)
    else:
        for k in range(m):
            out.append((ring[k], ring[(k + 1) % m], c))
            out_uv.append([ring_uv[k], ring_uv[(k + 1) % m], cu] if fu is not None else None)


# =============================================================================================
# Merge / delete / fill
# =============================================================================================
def _remap(mesh, remap, sel_verts=None):
    """Point vertices at others (merges), then clean up."""
    uvs = _uvs(mesh)
    faces = [tuple(remap.get(v, v) for v in f) for f in mesh.faces]
    sel = {remap.get(v, v) for v in (mesh.selected_verts if sel_verts is None else sel_verts)}
    _set(mesh, mesh.verts, faces, uvs, sel_verts=sel)


def merge(mesh, verts=None, at="CENTER", cursor=(0, 0, 0)):
    """Merge vertices (default: the selection) into one: CENTER, CURSOR, FIRST or LAST (by index),
    or COLLAPSE (each connected group of selected edges into its own centre)."""
    sel = sorted(mesh.selected_verts if verts is None else set(verts))
    if len(sel) < 2:
        raise ValueError("Select at least two vertices to merge")
    at = at.upper()
    vs = list(mesh.verts)
    if at == "COLLAPSE":
        groups = _components(sel, [e for e in selected_edges(mesh) if e[0] in sel and e[1] in sel]
                             if verts is None else [e for f in mesh.faces for e in face_edges(f)
                                                    if e[0] in sel and e[1] in sel])
    else:
        groups = [sel]
    remap = {}
    for g in groups:
        if len(g) < 2:
            continue
        if at in ("CENTER", "COLLAPSE"):
            p = Vec3(sum(vs[i].x for i in g) / len(g), sum(vs[i].y for i in g) / len(g),
                     sum(vs[i].z for i in g) / len(g))
        elif at == "CURSOR":
            p = Vec3(*cursor)
        elif at == "FIRST":
            p = vs[g[0]]
        elif at == "LAST":
            p = vs[g[-1]]
        else:
            raise ValueError("at: CENTER, CURSOR, FIRST, LAST or COLLAPSE")
        target = g[0]
        vs[target] = _v(p)
        for i in g[1:]:
            remap[i] = target
    mesh.verts = vs
    _remap(mesh, remap, {g[0] for g in groups})
    return len(remap)


def merge_by_distance(mesh, threshold=1e-4, only_selected=True):
    """Weld vertices closer than `threshold`. Returns how many were removed."""
    idx = sorted(mesh.selected_verts) if only_selected and mesh.selected_verts else list(range(len(mesh.verts)))
    cell = max(float(threshold), 1e-12)
    grid = {}
    remap = {}
    t2 = threshold * threshold
    vs = mesh.verts
    for i in idx:
        p = vs[i]
        key = (math.floor(p.x / cell), math.floor(p.y / cell), math.floor(p.z / cell))
        found = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in grid.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        if (vs[j] - p).length_squared() <= t2:
                            found = j
                            break
                    if found is not None:
                        break
                if found is not None:
                    break
            if found is not None:
                break
        if found is None:
            grid.setdefault(key, []).append(i)
        else:
            remap[i] = found
    if remap:
        _remap(mesh, remap)
    return len(remap)


def _components(nodes, edges):
    parent = {n: n for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in edges:
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    groups = {}
    for n in nodes:
        groups.setdefault(find(n), []).append(n)
    return [sorted(g) for g in groups.values()]


def delete(mesh, kind="VERT"):
    """Delete the selection: VERT (vertices and every face using them), EDGE (edges and their
    faces), FACE (selected faces), ONLY_FACES (faces, keeping their edges' other faces)."""
    kind = kind.upper()
    uvs = _uvs(mesh)
    if kind == "VERT":
        sv = mesh.selected_verts
        drop = {i for i, f in enumerate(mesh.faces) if any(v in sv for v in f)}
    elif kind == "EDGE":
        se = set(selected_edges(mesh))
        drop = {i for i, f in enumerate(mesh.faces) if any(edge_key(a, b) in se for a, b in face_edges(f))}
    elif kind in ("FACE", "ONLY_FACES"):
        drop = set(selected_faces(mesh))
    else:
        raise ValueError("kind: VERT, EDGE, FACE or ONLY_FACES")
    if not drop and kind != "VERT":
        raise ValueError("Nothing selected to delete")
    keep = [i for i in range(len(mesh.faces)) if i not in drop]
    _set(mesh, mesh.verts, [mesh.faces[i] for i in keep], [uvs[i] for i in keep] if uvs is not None else None)
    return len(drop)


def boundary_loops(mesh, verts=None):
    """Closed chains of boundary edges (edges with one face), oriented against their face, i.e. the
    winding a new face filling the hole needs. Optionally only edges between `verts`."""
    ef = edge_faces(mesh.faces)
    nxt = {}
    for f in mesh.faces:
        for a, b in face_edges(f):
            if len(ef[edge_key(a, b)]) == 1 and (verts is None or (a in verts and b in verts)):
                nxt[b] = a   # the hole runs the other way
    loops, seen = [], set()
    for s in list(nxt):
        if s in seen:
            continue
        loop, v = [], s
        while v in nxt and v not in seen:
            seen.add(v)
            loop.append(v)
            v = nxt[v]
        if v == s and len(loop) >= 3:
            loops.append(loop)
    return loops


def fill(mesh, verts=None):
    """Make faces: each closed boundary loop through the selected vertices becomes one face; a
    selection with no edges between its vertices becomes a face around their centre."""
    sel = set(mesh.selected_verts if verts is None else verts)
    if len(sel) < 3:
        raise ValueError("Select at least three vertices to fill")
    loops = boundary_loops(mesh, sel)
    uvs = _uvs(mesh)
    faces = list(mesh.faces)
    new = []
    if loops:
        for loop in loops:
            new.append(len(faces))
            faces.append(tuple(loop))
            if uvs is not None:
                uvs.append(_planar_uv(mesh.verts, loop))
    else:
        used = {v for f in mesh.faces for v in f}
        loose = [v for v in sel if v not in used] or sorted(sel)
        loop = _order_around(mesh.verts, loose)
        new.append(len(faces))
        faces.append(tuple(loop))
        if uvs is not None:
            uvs.append(_planar_uv(mesh.verts, loop))
    _set(mesh, mesh.verts, faces, uvs, sel_verts=sel, sel_faces=set(new), compact=False)
    return new


def _plane_basis(verts, idx):
    c = Vec3(sum(verts[i].x for i in idx) / len(idx), sum(verts[i].y for i in idx) / len(idx),
             sum(verts[i].z for i in idx) / len(idx))
    n = face_normal(verts, idx)
    if n.length() < 0.5:
        n = Vec3(0, 0, 1)
    u = Vec3(1, 0, 0) if abs(n.x) < 0.9 else Vec3(0, 1, 0)
    u = (u - n * u.dot(n)).normalized()
    return c, n, u, n.cross(u)


def _order_around(verts, idx):
    c, n, u, w = _plane_basis(verts, idx)
    # best-fit normal for a loose point cloud: the one from the centroid fan
    if len(idx) >= 3:
        acc = Vec3()
        for i in range(len(idx)):
            for j in range(i + 1, len(idx)):
                cr = (verts[idx[i]] - c).cross(verts[idx[j]] - c)
                acc = acc + (cr if cr.z >= 0 else cr * -1.0)
        if acc.length() > EPS:
            n = acc.normalized()
            u = Vec3(1, 0, 0) if abs(n.x) < 0.9 else Vec3(0, 1, 0)
            u = (u - n * u.dot(n)).normalized()
            w = n.cross(u)
    return sorted(idx, key=lambda i: math.atan2((verts[i] - c).dot(w), (verts[i] - c).dot(u)))


def _planar_uv(verts, loop):
    c, n, u, w = _plane_basis(verts, loop)
    pts = [((verts[i] - c).dot(u), (verts[i] - c).dot(w)) for i in loop]
    lo_u, lo_v = min(p[0] for p in pts), min(p[1] for p in pts)
    span = max(max(p[0] for p in pts) - lo_u, max(p[1] for p in pts) - lo_v, EPS)
    return [((p[0] - lo_u) / span, (p[1] - lo_v) / span) for p in pts]


# =============================================================================================
# Loop cut
# =============================================================================================
def edge_ring(mesh, edge):
    """The quads crossed by a loop cut through `edge`: [(face index, side a, side b)], where the
    cut runs from point (a0 -> a1) to (b0 -> b1) consistently oriented, and whether it closes."""
    faces = mesh.faces
    ef = edge_faces(faces)
    a, b = edge
    if edge_key(a, b) not in ef:
        raise ValueError(f"{a}-{b} is not an edge")

    def walk(start_edge, start_face):
        out = []
        e = start_edge
        f = start_face
        seen = set()
        while f is not None and f not in seen and len(faces[f]) == 4:
            seen.add(f)
            q = faces[f]
            i = next(k for k in range(4) if edge_key(q[k], q[(k + 1) % 4]) == edge_key(*e))
            p0, p1 = q[i], q[(i + 1) % 4]
            o0, o1 = q[(i + 3) % 4], q[(i + 2) % 4]   # opposite edge, p0 ~ o0, p1 ~ o1
            # keep the direction of `e`
            if (p0, p1) != tuple(e):
                p0, p1, o0, o1 = p1, p0, o1, o0
            out.append((f, (p0, p1), (o0, o1)))
            e = (o0, o1)
            nxt = [g for g in ef[edge_key(o0, o1)] if g != f]
            f = nxt[0] if nxt else None
        return out, f

    owners = ef[edge_key(a, b)]
    fwd, end = walk((a, b), owners[0])
    closed = bool(fwd) and end == owners[0]
    if closed or len(owners) < 2:
        return fwd, closed
    back, _ = walk((a, b), owners[1])
    ring = [(f, o, p) for f, p, o in reversed(back)] + fwd
    return ring, False


def loopcut(mesh, edge, cuts=1, factor=0.5):
    """Cut `cuts` edge loops through the quad ring that crosses `edge` (a vertex pair). One cut
    sits at `factor` along the ring's edges (from the edge's first vertex). Faces at the ends of
    an open ring get the new vertices on their edge. Selects the new loop(s)."""
    cuts = max(1, int(cuts))
    ring, _ = edge_ring(mesh, tuple(edge))
    if not ring:
        raise ValueError("The edge has no quads to cut through")
    verts = list(mesh.verts)
    uvs = _uvs(mesh)
    ts = [factor] if cuts == 1 else [k / (cuts + 1) for k in range(1, cuts + 1)]
    pts = {}   # directed ring edge -> new vertices from its first vertex

    def cut_points(e):
        k = edge_key(*e)
        if k not in pts:
            lst = []
            for t in ts:
                lst.append(len(verts))
                verts.append(verts[k[0]].lerp(verts[k[1]], t if e[0] == k[0] else 1 - t))
            pts[k] = (e[0], lst)
        first, lst = pts[k]
        return lst if first == e[0] else lst[::-1]

    ring_faces = {}
    for f, side_a, side_b in ring:
        ring_faces[f] = (side_a, side_b, cut_points(side_a), cut_points(side_b))
    out, out_uv = [], []
    new_sel = set()
    for fi, f in enumerate(mesh.faces):
        fu = uvs[fi] if uvs is not None else None
        if fi in ring_faces:
            (a0, a1), (b0, b1), pa, pb = ring_faces[fi]
            ca, cb = [a0] + pa + [a1], [b0] + pb + [b1]
            i_a0 = f.index(a0)
            forward = f[(i_a0 + 1) % 4] == a1   # face runs a0 -> a1 -> b1 -> b0
            uva = uvb = None
            if fu is not None:
                uv = {v: fu[k] for k, v in enumerate(f)}
                full = [0.0] + list(ts) + [1.0]
                uva = [_lerp_uv(uv[a0], uv[a1], t) for t in full]
                uvb = [_lerp_uv(uv[b0], uv[b1], t) for t in full]
            for k in range(len(ca) - 1):
                if forward:
                    quad = (ca[k], ca[k + 1], cb[k + 1], cb[k])
                    q_uv = [uva[k], uva[k + 1], uvb[k + 1], uvb[k]] if fu is not None else None
                else:
                    quad = (ca[k], cb[k], cb[k + 1], ca[k + 1])
                    q_uv = [uva[k], uvb[k], uvb[k + 1], uva[k + 1]] if fu is not None else None
                out.append(quad)
                out_uv.append(q_uv)
            continue
        poly, puv = [], []
        for i, (a, b) in enumerate(face_edges(f)):
            poly.append(a)
            if fu is not None:
                puv.append(fu[i])
            k = edge_key(a, b)
            if k in pts:
                first, lst = pts[k]
                mids = lst if first == a else lst[::-1]
                poly.extend(mids)
                if fu is not None:
                    n = len(mids)
                    for m in range(n):
                        t = ts[m] if first == a else 1 - ts[n - 1 - m]
                        puv.append(_lerp_uv(fu[i], fu[(i + 1) % len(f)], t))
        out.append(tuple(poly))
        out_uv.append(puv if fu is not None else None)
    for _, lst in pts.values():
        new_sel.update(lst)
    _set(mesh, verts, out, out_uv if uvs is not None else None, sel_verts=new_sel)
    return sorted(mesh.selected_verts)


# =============================================================================================
# Bisect / knife
# =============================================================================================
def bisect(mesh, point, normal, faces=None, clear_inner=False, clear_outer=False, fill_cut=False,
           limit=None):
    """Cut faces (default: all, or the selection) along a plane. `clear_inner` / `clear_outer`
    delete what lies behind / in front of it; `fill_cut` closes the cut with faces. `limit(p)`
    can veto cut points (the knife keeps a cut within its line). Selects the cut vertices."""
    p0, n = Vec3(*point), Vec3(*normal).normalized()
    if n.length() < 0.5:
        raise ValueError("The plane needs a normal")
    targets = set(range(len(mesh.faces)) if faces is None and not selected_faces(mesh)
                  else (selected_faces(mesh) if faces is None else faces))
    verts = list(mesh.verts)
    uvs = _uvs(mesh)
    dist = [(v - p0).dot(n) for v in verts]
    tol = 1e-7
    on_plane = {i for i, d in enumerate(dist) if abs(d) <= tol}
    split_pts = {}

    def crossing(a, b):
        k = edge_key(a, b)
        if k not in split_pts:
            da, db = dist[k[0]], dist[k[1]]
            t = da / (da - db)
            p = verts[k[0]].lerp(verts[k[1]], t)
            if limit is not None and not limit(p):
                split_pts[k] = None
            else:
                split_pts[k] = (len(verts), t)
                verts.append(p)
                dist.append(0.0)
        hit = split_pts[k]
        if hit is None:
            return None, None
        return hit[0], (hit[1] if a == k[0] else 1 - hit[1])

    def crosses(a, b):
        return (dist[a] > tol and dist[b] < -tol) or (dist[a] < -tol and dist[b] > tol)

    # first pass: the points on the edges the target faces cross
    for fi in sorted(targets):
        for a, b in face_edges(mesh.faces[fi]):
            if crosses(a, b):
                crossing(a, b)
    out, out_uv, cut_verts = [], [], set(on_plane)
    for fi, f in enumerate(mesh.faces):
        fu = uvs[fi] if uvs is not None else None
        if fi not in targets:   # untouched, but it takes the points on its edges (stays closed)
            poly, puv = [], []
            for i, (a, b) in enumerate(face_edges(f)):
                poly.append(a)
                if fu is not None:
                    puv.append(fu[i])
                hit = split_pts.get(edge_key(a, b))
                if hit is not None:
                    poly.append(hit[0])
                    if fu is not None:
                        puv.append(_lerp_uv(fu[i], fu[(i + 1) % len(f)], hit[1] if a < b else 1 - hit[1]))
            out.append(tuple(poly))
            out_uv.append(puv if fu is not None else None)
            continue
        poly, puv = [], []
        for i, (a, b) in enumerate(face_edges(f)):
            poly.append(a)
            if fu is not None:
                puv.append(fu[i])
            if crosses(a, b):
                v, t = crossing(a, b)
                if v is not None:
                    poly.append(v)
                    if fu is not None:
                        puv.append(_lerp_uv(fu[i], fu[(i + 1) % len(f)], t))
        on = [k for k, v in enumerate(poly) if abs(dist[v]) <= tol]
        if len(on) == 2 and (on[1] - on[0]) not in (1, len(poly) - 1):
            i, j = on
            p1, p2 = poly[i:j + 1], poly[j:] + poly[:i + 1]
            out += [tuple(p1), tuple(p2)]
            if fu is not None:
                out_uv += [puv[i:j + 1], puv[j:] + puv[:i + 1]]
            else:
                out_uv += [None, None]
            cut_verts.update(poly[k] for k in on)
        else:
            out.append(tuple(poly))
            out_uv.append(puv if fu is not None else None)
            # a crossing point on this face's edge still marks the cut (neighbour was cut)
            cut_verts.update(v for v in poly if v >= len(mesh.verts))
    keep, keep_uv = [], []
    for f, fu in zip(out, out_uv):
        side = max((dist[v] for v in f), key=abs)
        if clear_inner and side < -tol and all(dist[v] <= tol for v in f):
            continue
        if clear_outer and side > tol and all(dist[v] >= -tol for v in f):
            continue
        keep.append(f)
        keep_uv.append(fu)
    _set(mesh, verts, keep, keep_uv if uvs is not None else None, sel_verts=cut_verts, compact=False)
    if fill_cut and (clear_inner or clear_outer):
        loops = boundary_loops(mesh, mesh.selected_verts)
        if loops:
            fill(mesh, {v for loop in loops for v in loop})
    _set(mesh, mesh.verts, mesh.faces, _uvs(mesh), sel_verts=mesh.selected_verts,
         sel_faces=getattr(mesh, "selected_faces", set()))
    return sorted(mesh.selected_verts)


def knife(mesh, points, view_dir, faces=None):
    """Cut along a polyline drawn in a view: each segment cuts with the plane through it and the
    view direction, only between its end points (like dragging Blender's knife across faces)."""
    d = Vec3(*view_dir).normalized()
    pts = [Vec3(*p) for p in points]
    if len(pts) < 2:
        raise ValueError("The knife needs at least two points")
    for p, q in zip(pts, pts[1:]):
        seg = q - p
        n = seg.cross(d)
        if n.length() < EPS:
            continue
        axis = (seg - d * seg.dot(d))
        ln2 = axis.length_squared()

        def within(x, p=p, axis=axis, ln2=ln2):
            t = (x - p).dot(axis) / ln2
            return -1e-6 <= t <= 1 + 1e-6

        bisect(mesh, p, n.normalized(), faces=faces, limit=within)
    return sorted(mesh.selected_verts)


# =============================================================================================
# Bevel
# =============================================================================================
def bevel(mesh, edges=None, offset=0.1, segments=1, profile=0.5):
    """Bevel edges (default: the selected ones) by `offset` (distance from the edge, in the faces
    either side) with `segments` rows on a rounded profile. Manifold edges only; vertices where
    three or more bevelled edges meet get a patch face. Selects the new faces."""
    edges = {edge_key(*e) for e in (selected_edges(mesh) if edges is None else edges)}
    segments = max(1, int(segments))
    ef = edge_faces(mesh.faces)
    edges = {e for e in edges if len(ef.get(e, ())) == 2}
    if not edges:
        raise ValueError("No manifold edges selected to bevel")
    V = list(mesh.verts)
    faces = mesh.faces
    uvs = _uvs(mesh)
    bev_v = {v for e in edges for v in e}
    verts = list(V)

    def unit(a, b):
        d = V[b] - V[a]
        ln = d.length()
        return d * (1.0 / ln) if ln > EPS else Vec3(), ln

    # how far a point may slide along an edge before meeting the one coming from its other end
    def limit(a, b):
        _, ln = unit(a, b)
        return ln * (0.5 if (a in bev_v and b in bev_v) else 0.98)

    slide = {}   # (vertex, towards) -> new vertex on that unbevelled edge

    def slide_point(a, p, across):
        """Point on edge a -> p at `offset` from the bevelled edge a -> across (same face)."""
        key = (a, p)
        if key not in slide:
            u, ln = unit(a, p)
            w, _ = unit(a, across)
            sin = math.sqrt(max(0.0, 1.0 - u.dot(w) ** 2))
            dist = min(offset / max(sin, 0.2), limit(a, p))
            slide[key] = len(verts)
            verts.append(V[a] + u * dist)
        return slide[key]

    # 1. every corner of a face at a bevelled vertex is replaced by one or two points
    corner_pts = {}   # (face, vertex) -> [new vertex]
    for fi, f in enumerate(faces):
        n = len(f)
        for i, a in enumerate(f):
            if a not in bev_v:
                continue
            p, q = f[(i - 1) % n], f[(i + 1) % n]
            sel_prev, sel_next = edge_key(p, a) in edges, edge_key(a, q) in edges
            if sel_prev and sel_next:   # between two bevelled edges: the mitred point inside
                up, _ = unit(a, p)
                uq, _ = unit(a, q)
                sin = math.sqrt(max(0.0, 1.0 - up.dot(uq) ** 2))
                s = min(offset / max(sin, 0.2), limit(a, p), limit(a, q))
                pts = [len(verts)]
                verts.append(V[a] + up * s + uq * s)
            elif sel_next:
                pts = [slide_point(a, p, q)]
            elif sel_prev:
                pts = [slide_point(a, q, p)]
            else:   # a bevelled vertex, but this face touches none of its bevelled edges
                ws = [o for e in edges if a in e for o in e if o != a]
                pts = [slide_point(a, p, ws[0]), slide_point(a, q, ws[0])]
            corner_pts[(fi, a)] = pts

    # 2. the strip along each bevelled edge, with intermediate profile rows
    def arc(a, b, s, e):
        """Points from s to e bulging towards the edge a-b (quadratic Bezier, `profile`)."""
        if segments == 1:
            return [s, e]
        out = [s]
        ps, pe = verts[s], verts[e]
        mid = ps.lerp(pe, 0.5)
        d, _ = unit(a, b)
        on_edge = V[a] + d * (mid - V[a]).dot(d)   # the edge point across the chord
        # control point: on the edge at profile 0.5 (tangent to both faces), the chord at 0
        c = mid.lerp(on_edge, 2.0 * profile)
        for k in range(1, segments):
            t = k / segments
            p = ps * ((1 - t) ** 2) + c * (2 * t * (1 - t)) + pe * (t * t)
            out.append(len(verts))
            verts.append(p)
        out.append(e)
        return out

    new_faces, new_uv, sel = [], [], set()
    arcs = {}   # (vertex, edge) -> profile points from the face that runs vertex -> other to the other face
    for e in sorted(edges):
        f1, f2 = ef[e]
        fa, fb = faces[f1], faces[f2]
        a, b = e
        if fa[(fa.index(a) + 1) % len(fa)] != b:   # f1 runs a -> b
            f1, f2, fa, fb = f2, f1, fb, fa
        A1 = corner_pts[(f1, a)][-1]
        B1 = corner_pts[(f1, b)][0]
        A2 = corner_pts[(f2, a)][0]
        B2 = corner_pts[(f2, b)][-1]
        ra, rb = arc(a, b, A1, A2), arc(b, a, B1, B2)
        arcs[(a, e)], arcs[(b, e)] = ra, rb
        for k in range(segments):
            new_faces.append((rb[k], ra[k], ra[k + 1], rb[k + 1]))
            new_uv.append([(0, k / segments), (1, k / segments), (1, (k + 1) / segments), (0, (k + 1) / segments)])
            sel.add(len(faces) + len(new_faces) - 1)

    # 3. faces with their corners replaced
    out, out_uv = [], []
    for fi, f in enumerate(faces):
        poly, puv = [], []
        fu = uvs[fi] if uvs is not None else None
        for i, a in enumerate(f):
            pts = corner_pts.get((fi, a), [a])
            poly.extend(pts)
            if fu is not None:
                for p in pts:
                    puv.append(_uv_at(V, f, fu, verts[p]) if p >= len(V) else fu[i])
        out.append(tuple(poly))
        out_uv.append(puv if fu is not None else None)

    # 4. patch the hole left at each bevelled vertex (the ring of everything around it)
    vf = vert_faces(faces, len(V))
    for a in sorted(bev_v):
        sel_at = [e for e in edges if a in e]
        if segments > 1 and len(sel_at) == 3 and len(vf[a]) == 3:
            # three rounded edges meet: a triangular grid bounded by their arcs, on a sphere
            arcd = {}
            for e in sel_at:
                pts = arcs[(a, e)]
                arcd[(pts[0], pts[-1])] = pts[1:-1]
                arcd[(pts[-1], pts[0])] = pts[-2:0:-1]
            tri = [corner_pts[(fi, a)][0] for fi in vf[a]]
            avg = Vec3()
            for fi in vf[a]:
                avg = avg + face_normal(V, faces[fi])
            if face_normal(verts, tri).dot(avg) < 0:
                tri = tri[::-1]
            first = len(verts)
            grid, grid_uv = [], []
            _grid_tri(tuple(tri), None, lambda x, y: list(arcd.get((x, y), [])), verts, segments - 1, grid, grid_uv)
            ring = tri + [v for pts in arcd.values() for v in pts]
            fit = _fit_sphere([verts[v] for v in set(ring)])
            if fit is not None:
                c, r = fit
                for i in range(first, len(verts)):
                    verts[i] = c + (verts[i] - c).normalized() * r
            for f in grid:
                new_faces.append(f)
                new_uv.append(_planar_uv(verts, list(f)))
                sel.add(len(faces) + len(new_faces) - 1)
            continue
        ring = []
        for fi in _fan(faces, vf[a], a):
            f = faces[fi]
            n = len(f)
            i = f.index(a)
            ring.extend(corner_pts[(fi, a)])
            q = f[(i + 1) % n]
            e = edge_key(a, q)
            if e in edges:
                pts = arcs[(a, e)]
                # the arc runs from the face going a -> q's side ... orient it from this face on
                ring.extend(pts if pts[0] in corner_pts[(fi, a)] else pts[::-1])
        dedup = []
        for v in ring:
            if not dedup or dedup[-1] != v:
                dedup.append(v)
        while len(dedup) > 1 and dedup[0] == dedup[-1]:
            dedup.pop()
        if len(set(dedup)) >= 3:
            patch = dedup
            # wind it like the faces around: its normal along their average
            avg = Vec3()
            for fi in vf[a]:
                avg = avg + face_normal(V, faces[fi])
            if face_normal(verts, patch).dot(avg) < 0:
                patch = patch[::-1]
            if len(patch) <= 4 or segments == 1:
                new_faces.append(tuple(patch))
                new_uv.append(_planar_uv(verts, patch))
                sel.add(len(faces) + len(new_faces) - 1)
            else:   # a rounded corner: a fan around a centre lifted onto the corner's curve
                ring_c = Vec3(sum(verts[v].x for v in patch) / len(patch), sum(verts[v].y for v in patch) / len(patch),
                              sum(verts[v].z for v in patch) / len(patch))
                c = len(verts)
                verts.append(ring_c.lerp(V[a], 0.7 * profile))
                uv = _planar_uv(verts, patch)
                for k in range(len(patch)):
                    new_faces.append((patch[k], patch[(k + 1) % len(patch)], c))
                    new_uv.append([uv[k], uv[(k + 1) % len(patch)], (0.5, 0.5)])
                    sel.add(len(faces) + len(new_faces) - 1)
    all_faces = out + new_faces
    all_uv = (out_uv + new_uv) if uvs is not None else None
    _set(mesh, verts, all_faces, all_uv, sel_verts={v for i in sel for v in all_faces[i]}, sel_faces=sel)
    return selected_faces(mesh)


def _fit_sphere(pts):
    """(centre, radius) of the least-squares sphere through points, or None if degenerate."""
    # |p|^2 = 2 p.c + k, linear in (c, k)
    A = [[0.0] * 4 for _ in range(4)]
    b = [0.0] * 4
    for p in pts:
        row = (2 * p.x, 2 * p.y, 2 * p.z, 1.0)
        rhs = p.dot(p)
        for i in range(4):
            b[i] += row[i] * rhs
            for j in range(4):
                A[i][j] += row[i] * row[j]
    for col in range(4):   # Gaussian elimination with partial pivoting
        piv = max(range(col, 4), key=lambda r: abs(A[r][col]))
        if abs(A[piv][col]) < 1e-12:
            return None
        A[col], A[piv], b[col], b[piv] = A[piv], A[col], b[piv], b[col]
        for r in range(col + 1, 4):
            f = A[r][col] / A[col][col]
            for k in range(col, 4):
                A[r][k] -= f * A[col][k]
            b[r] -= f * b[col]
    x = [0.0] * 4
    for r in range(3, -1, -1):
        x[r] = (b[r] - sum(A[r][k] * x[k] for k in range(r + 1, 4))) / A[r][r]
    c = Vec3(x[0], x[1], x[2])
    r2 = x[3] + c.dot(c)
    return (c, math.sqrt(r2)) if r2 > 0 else None


def _fan(faces, around, a):
    """The faces around vertex `a` in order (crossing from each face's outgoing edge at `a` to the
    face that has it incoming). Open fans start at a boundary."""
    nxt = {}
    incoming = {}
    for fi in around:
        f = faces[fi]
        i = f.index(a)
        out_v = f[(i + 1) % len(f)]
        in_v = f[(i - 1) % len(f)]
        nxt[fi] = out_v
        incoming[in_v] = fi
    start = next((fi for fi in around if faces[fi][faces[fi].index(a) - 1] not in nxt.values()), around[0])
    order, fi, seen = [], start, set()
    while fi is not None and fi not in seen:
        seen.add(fi)
        order.append(fi)
        fi = incoming.get(nxt[fi])
    order += [fi for fi in around if fi not in seen]
    return order


# =============================================================================================
# Normals / separate
# =============================================================================================
def recalc_normals(mesh, inside=False):
    """Make face windings consistent per connected piece and point them outward (or inward)."""
    faces = [list(f) for f in mesh.faces]
    uvs = _uvs(mesh)
    ef = edge_faces(mesh.faces)
    seen = [False] * len(faces)
    flipped = 0
    for s in range(len(faces)):
        if seen[s]:
            continue
        comp, stack = [], [s]
        seen[s] = True
        while stack:
            fi = stack.pop()
            comp.append(fi)
            f = faces[fi]
            for a, b in face_edges(f):
                for g in ef[edge_key(a, b)]:
                    if seen[g]:
                        continue
                    seen[g] = True
                    # consistent: the neighbour runs the shared edge b -> a
                    if any((x, y) == (a, b) for x, y in face_edges(faces[g])):
                        faces[g].reverse()
                        if uvs is not None:
                            uvs[g].reverse()
                    stack.append(g)
        # signed volume decides outward
        vol = 0.0
        for fi in comp:
            f = faces[fi]
            p0 = mesh.verts[f[0]]
            for k in range(1, len(f) - 1):
                vol += p0.dot(mesh.verts[f[k]].cross(mesh.verts[f[k + 1]]))
        if (vol < 0) != inside:
            for fi in comp:
                faces[fi].reverse()
                if uvs is not None:
                    uvs[fi].reverse()
            flipped += len(comp)
    _set(mesh, mesh.verts, [tuple(f) for f in faces], uvs, sel_verts=mesh.selected_verts,
         sel_faces=getattr(mesh, "selected_faces", set()), compact=False)
    return flipped


def flip_normals(mesh, faces=None):
    faces = selected_faces(mesh) if faces is None else faces
    uvs = _uvs(mesh)
    out = list(mesh.faces)
    for fi in faces:
        out[fi] = tuple(reversed(out[fi]))
        if uvs is not None:
            uvs[fi] = uvs[fi][::-1]
    _set(mesh, mesh.verts, out, uvs, sel_verts=mesh.selected_verts, sel_faces=set(faces), compact=False)


def split_off(mesh, faces=None):
    """Remove faces (default: the selection) and return them as a new Mesh."""
    from .scene import Mesh
    faces = sorted(selected_faces(mesh) if faces is None else faces)
    if not faces:
        raise ValueError("No faces selected to separate")
    uvs = _uvs(mesh)
    part = Mesh(name=mesh.name)
    _set(part, mesh.verts, [mesh.faces[i] for i in faces], [uvs[i] for i in faces] if uvs is not None else None)
    part.smooth_angle = mesh.smooth_angle
    drop = set(faces)
    keep = [i for i in range(len(mesh.faces)) if i not in drop]
    _set(mesh, mesh.verts, [mesh.faces[i] for i in keep], [uvs[i] for i in keep] if uvs is not None else None)
    return part


# =============================================================================================
# Checks (tests, agents)
# =============================================================================================
def manifold_report(mesh):
    """{boundary, non_manifold, inconsistent} edge counts: a closed, consistently wound mesh has
    all three at zero."""
    ef = {}
    directed = {}
    for f in mesh.faces:
        for a, b in face_edges(f):
            ef[edge_key(a, b)] = ef.get(edge_key(a, b), 0) + 1
            directed[(a, b)] = directed.get((a, b), 0) + 1
    return {
        "boundary": sum(1 for c in ef.values() if c == 1),
        "non_manifold": sum(1 for c in ef.values() if c > 2),
        "inconsistent": sum(1 for c in directed.values() if c > 1),
    }


def volume(mesh):
    vol = 0.0
    for f in mesh.faces:
        p0 = mesh.verts[f[0]]
        for k in range(1, len(f) - 1):
            vol += p0.dot(mesh.verts[f[k]].cross(mesh.verts[f[k + 1]]))
    return vol / 6.0

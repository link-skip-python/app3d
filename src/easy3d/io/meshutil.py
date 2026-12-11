"""Geometry helpers shared by the importers / exporters."""

import math

from ..core.mathutils import Mat4, Vec3

# Y-up (glTF, OBJ) <-> Z-up (Easy3D): (x, y, z)_yup == (x, -z, y)_zup  ... a +90 deg turn around X
YUP_TO_ZUP = Mat4([1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1])
ZUP_TO_YUP = Mat4([1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1])


def yup_to_zup(p):
    return (p[0], -p[2], p[1])


def zup_to_yup(p):
    return (p[0], p[2], -p[1])


def newell(points):
    nx = ny = nz = 0.0
    n = len(points)
    for i in range(n):
        x0, y0, z0 = points[i]
        x1, y1, z1 = points[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return nx, ny, nz


def triangulate_face(points):
    """Triangles (as index triples into `points`) for a planar-ish polygon of any size."""
    n = len(points)
    if n < 3:
        return []
    if n == 3:
        return [(0, 1, 2)]
    if n == 4:   # split along the shorter diagonal (better for bent quads)
        d02 = sum((points[0][i] - points[2][i]) ** 2 for i in range(3))
        d13 = sum((points[1][i] - points[3][i]) ** 2 for i in range(3))
        return [(0, 1, 2), (0, 2, 3)] if d02 <= d13 else [(0, 1, 3), (1, 2, 3)]
    from ..core.meshkit import triangulate
    nx, ny, nz = newell(points)
    ax = max(range(3), key=lambda i: abs((nx, ny, nz)[i]))   # drop the dominant axis
    keep = [i for i in range(3) if i != ax]
    flip = (nx, ny, nz)[ax] < 0
    poly = [(p[keep[0]], p[keep[1]]) for p in points]
    if flip:
        poly = [(x, -y) for x, y in poly]
    tris = triangulate(poly)
    if len(tris) != n - 2:   # degenerate / self-intersecting: fall back to a fan
        tris = [(0, i, i + 1) for i in range(1, n - 1)]
    return tris


def corner_normals(verts, faces, smooth_angle_deg):
    """One normal per face corner, matching the viewport's auto smooth (vk_viewport.cpp):
    a corner averages the area-weighted normals of the faces around its vertex that are within
    `smooth_angle_deg` of its own face. Returns [[(nx, ny, nz) per corner] per face]."""
    face_n = []
    for f in faces:
        nx, ny, nz = newell([verts[i] for i in f])
        face_n.append((nx, ny, nz))   # length = 2 * area: area weighting for free
    unit = []
    for nx, ny, nz in face_n:
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        unit.append((nx / ln, ny / ln, nz / ln) if ln > 1e-20 else (0.0, 0.0, 1.0))
    if smooth_angle_deg <= 0:
        return [[unit[fi]] * len(f) for fi, f in enumerate(faces)]
    around = {}
    for fi, f in enumerate(faces):
        for v in f:
            around.setdefault(v, []).append(fi)
    cos_limit = math.cos(math.radians(min(180.0, smooth_angle_deg))) - 1e-6
    out = []
    for fi, f in enumerate(faces):
        un = unit[fi]
        corners = []
        for v in f:
            sx = sy = sz = 0.0
            for g in around[v]:
                ug = unit[g]
                if g == fi or un[0] * ug[0] + un[1] * ug[1] + un[2] * ug[2] >= cos_limit:
                    sx += face_n[g][0]
                    sy += face_n[g][1]
                    sz += face_n[g][2]
            ln = math.sqrt(sx * sx + sy * sy + sz * sz)
            corners.append((sx / ln, sy / ln, sz / ln) if ln > 1e-20 else un)
        out.append(corners)
    return out


def weld(positions, triangles, tolerance=1e-6, kept=None):
    """Merge vertices at the same position (glTF/OBJ split them at UV and normal seams, which would
    make auto smooth see hard edges everywhere). Returns (verts, faces). Pass a list as `kept` to
    get the index of the input triangle behind each face (collapsed triangles are dropped)."""
    inv = 1.0 / tolerance
    index, verts, remap = {}, [], []
    for p in positions:
        key = (round(p[0] * inv), round(p[1] * inv), round(p[2] * inv))
        i = index.get(key)
        if i is None:
            i = index[key] = len(verts)
            verts.append(tuple(p))
        remap.append(i)
    faces = []
    for k, tri in enumerate(triangles):
        f = tuple(remap[i] for i in tri)
        if len(set(f)) == len(f):   # drop triangles that collapsed
            faces.append(f)
            if kept is not None:
                kept.append(k)
    return verts, faces


def decompose(m: Mat4):
    """Row-major TRS matrix -> (location, rotation Euler XYZ degrees, scale), the inverse of
    Mat4.compose (R = Rz @ Ry @ Rx). Shear is dropped."""
    a = m.m
    loc = Vec3(a[3], a[7], a[11])
    cols = [(a[0], a[4], a[8]), (a[1], a[5], a[9]), (a[2], a[6], a[10])]
    sx, sy, sz = (math.sqrt(c[0] ** 2 + c[1] ** 2 + c[2] ** 2) for c in cols)
    det = (cols[0][0] * (cols[1][1] * cols[2][2] - cols[1][2] * cols[2][1])
           - cols[1][0] * (cols[0][1] * cols[2][2] - cols[0][2] * cols[2][1])
           + cols[2][0] * (cols[0][1] * cols[1][2] - cols[0][2] * cols[1][1]))
    if det < 0:
        sx = -sx
    r = [[cols[j][i] / (sx, sy, sz)[j] if (sx, sy, sz)[j] else 0.0 for j in range(3)] for i in range(3)]
    # R = Rz Ry Rx:  r[2][0] = -sin(y)
    sy_ = -max(-1.0, min(1.0, r[2][0]))
    ry = math.asin(sy_)
    if abs(sy_) < 0.999999:
        rx = math.atan2(r[2][1], r[2][2])
        rz = math.atan2(r[1][0], r[0][0])
    else:   # gimbal lock: put everything in Z
        rx = 0.0
        rz = math.atan2(-r[0][1], r[1][1])
    rot = Vec3(math.degrees(rx), math.degrees(ry), math.degrees(rz))
    return loc, Vec3(*(round(v, 9) + 0.0 for v in rot)), Vec3(sx, sy, sz)


def sanitize(mesh):
    """Make a loaded mesh safe to use: faces pointing at missing vertices, with fewer than three
    corners or repeated corners go, non-finite coordinates become 0, and per-face / per-vertex lists
    that do not match are dropped. Returns how many faces were removed (a damaged file)."""
    n = len(mesh.verts)
    for i, v in enumerate(mesh.verts):
        if not (math.isfinite(v.x) and math.isfinite(v.y) and math.isfinite(v.z)):
            mesh.verts[i] = Vec3(*(c if math.isfinite(c) else 0.0 for c in (v.x, v.y, v.z)))
    keep = [k for k, f in enumerate(mesh.faces)
            if len(f) >= 3 and all(isinstance(i, int) and 0 <= i < n for i in f) and len(set(f)) >= 3]
    removed = len(mesh.faces) - len(keep)
    if removed:
        old = mesh.faces
        mesh.faces = [old[k] for k in keep]
        if mesh.uvs is not None:
            mesh.uvs = [mesh.uvs[k] for k in keep] if len(mesh.uvs) == len(old) else None
        if mesh.face_material is not None:
            mesh.face_material = [mesh.face_material[k] for k in keep] if len(mesh.face_material) == len(old) else None
        mesh.selected_faces = set()
    if mesh.uvs is not None and (len(mesh.uvs) != len(mesh.faces) or
                                 any(len(u) != len(f) for u, f in zip(mesh.uvs, mesh.faces))):
        mesh.uvs = None
    if mesh.face_material is not None and len(mesh.face_material) != len(mesh.faces):
        mesh.face_material = None
    if mesh.vertex_colors is not None and len(mesh.vertex_colors) != n:
        mesh.vertex_colors = None
    for g, w in list(mesh.vertex_groups.items()):
        if len(w) != n:
            del mesh.vertex_groups[g]
    mesh.selected_verts = {i for i in mesh.selected_verts if 0 <= i < n}
    return removed

"""Per-face-corner UV coordinates: validation, flattening for the GPU, and projections.

``Mesh.uvs`` is None (no UV map) or a list parallel to ``Mesh.faces``: for each face a tuple of
``(u, v)`` pairs, one per corner, in the face's vertex order. Corners carry their own UVs so
seams need no split vertices. The projections give primitives a usable default map (the same
idea as Blender's primitives coming with UVs).
"""

import math


def valid(mesh):
    """True if the mesh has a UV map that matches its faces."""
    uvs = getattr(mesh, "uvs", None)
    if uvs is None or len(uvs) != len(mesh.faces):
        return False
    return all(len(c) == len(f) for c, f in zip(uvs, mesh.faces))


def flat(mesh):
    """UVs as one flat float list (u, v per corner, face order), or None without a valid map."""
    if not valid(mesh):
        return None
    out = []
    for corners in mesh.uvs:
        for u, v in corners:
            out.append(float(u))
            out.append(float(v))
    return out


def _bounds(verts):
    xs, ys, zs = [v[0] for v in verts], [v[1] for v in verts], [v[2] for v in verts]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _face_normal(pts):
    nx = ny = nz = 0.0
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    return nx, ny, nz


def planar(verts, faces):
    """Top-down projection over the bounding box (planes, grids)."""
    lo, hi = _bounds(verts)
    sx, sy = max(hi[0] - lo[0], 1e-9), max(hi[1] - lo[1], 1e-9)
    return [tuple(((verts[i][0] - lo[0]) / sx, (verts[i][1] - lo[1]) / sy) for i in f) for f in faces]


def box(verts, faces):
    """Each face projected along its dominant axis, scaled so the largest extent spans 0..1."""
    lo, hi = _bounds(verts)
    size = max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2], 1e-9)
    out = []
    for f in faces:
        pts = [verts[i] for i in f]
        n = _face_normal(pts)
        axis = max(range(3), key=lambda k: abs(n[k]))
        # (u axis, v axis, mirror u) so every face reads upright and unmirrored from outside
        if axis == 2:
            ua, va, flip = 0, 1, n[2] < 0
        elif axis == 1:
            ua, va, flip = 0, 2, n[1] > 0
        else:
            ua, va, flip = 1, 2, n[0] < 0
        corners = []
        for p in pts:
            u = (p[ua] - lo[ua]) / size
            corners.append((1.0 - u if flip else u, (p[va] - lo[va]) / size))
        out.append(tuple(corners))
    return out


def _wrap_seam(us):
    """Corners of one face that straddle the u = 0/1 seam: lift the small ones by 1."""
    if max(us) - min(us) > 0.5:
        return [u + 1.0 if u < 0.5 else u for u in us]
    return us


def sphere(verts, faces):
    """Equirectangular map around the bounding box centre (u around Z, v from the bottom)."""
    lo, hi = _bounds(verts)
    c = [(lo[k] + hi[k]) / 2 for k in range(3)]
    out = []
    for f in faces:
        us, vs, poles = [], [], []
        for i in f:
            x, y, z = verts[i][0] - c[0], verts[i][1] - c[1], verts[i][2] - c[2]
            r = math.sqrt(x * x + y * y + z * z) or 1.0
            pole = math.hypot(x, y) < 1e-6 * r
            poles.append(pole)
            us.append(math.atan2(y, x) / (2 * math.pi) + 0.5)
            vs.append(0.5 + math.asin(max(-1.0, min(1.0, z / r))) / math.pi)
        others = [u for u, p in zip(us, poles) if not p]
        if others:
            others = _wrap_seam(others)
            it = iter(others)
            us = [next(it) if not p else 0.0 for p in poles]
            mid = sum(others) / len(others)
            us = [mid if p else u for u, p in zip(us, poles)]   # a pole takes its face's middle u
        out.append(tuple(zip(us, vs)))
    return out


def cylinder(verts, faces):
    """u around Z, v along Z; caps (faces facing up/down) get a planar disc in the 0..1 square."""
    lo, hi = _bounds(verts)
    c = [(lo[k] + hi[k]) / 2 for k in range(3)]
    h = max(hi[2] - lo[2], 1e-9)
    rad = max(hi[0] - lo[0], hi[1] - lo[1], 1e-9) / 2
    out = []
    for f in faces:
        pts = [verts[i] for i in f]
        n = _face_normal(pts)
        ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1.0
        if abs(n[2]) / ln > 0.7:
            out.append(tuple((0.5 + (p[0] - c[0]) / (2 * rad), 0.5 + (p[1] - c[1]) / (2 * rad)) for p in pts))
            continue
        us = _wrap_seam([math.atan2(p[1] - c[1], p[0] - c[0]) / (2 * math.pi) + 0.5 for p in pts])
        out.append(tuple((u, (p[2] - lo[2]) / h) for u, p in zip(us, pts)))
    return out


def torus(verts, faces):
    """u around the ring, v around the tube."""
    rs = [math.hypot(v[0], v[1]) for v in verts]
    big = (max(rs) + min(rs)) / 2 if rs else 1.0
    out = []
    for f in faces:
        us = _wrap_seam([math.atan2(verts[i][1], verts[i][0]) / (2 * math.pi) + 0.5 for i in f])
        vs = _wrap_seam([math.atan2(verts[i][2], math.hypot(verts[i][0], verts[i][1]) - big) / (2 * math.pi) + 0.5
                         for i in f])
        out.append(tuple(zip(us, vs)))
    return out


PROJECTIONS = {"PLANAR": planar, "BOX": box, "SPHERE": sphere, "CYLINDER": cylinder, "TORUS": torus}


def project(mesh, mode="BOX"):
    """Give `mesh` a UV map from one of PROJECTIONS (replaces any it had) and mark it changed."""
    fn = PROJECTIONS.get(mode)
    if fn is None:
        raise ValueError(f"unknown UV projection {mode!r}; use one of {sorted(PROJECTIONS)}")
    verts = [(v[0], v[1], v[2]) for v in mesh.verts]
    mesh.uvs = fn(verts, mesh.faces) if mesh.faces else []
    mesh.touch()
    return mesh

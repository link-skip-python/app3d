"""Small procedural modelling kit used by the built-in models (core/models.py) and primitives.

Every shape function returns ``(verts, faces)`` in local space with outward-facing polygons, so the
GPU viewport's auto smooth can average normals correctly. ``Builder`` places shapes with a
transform and merges them into one ``Mesh``.

Units are metres, Z is up.
"""

import math

from .scene import Mesh

TAU = 2 * math.pi


# -- tiny vector helpers (tuples, no allocation-heavy classes) ----------------------------------------
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    length = math.sqrt(_dot(a, a))
    return _mul(a, 1.0 / length) if length > 1e-12 else (0.0, 0.0, 1.0)


def _perp(d):
    """Any unit vector perpendicular to d."""
    helper = (1.0, 0.0, 0.0) if abs(d[0]) < 0.9 else (0.0, 1.0, 0.0)
    return _norm(_cross(helper, d))


# -- transforms: (rows of a 3x3 matrix, translation) -------------------------------------------------
IDENTITY = (((1, 0, 0), (0, 1, 0), (0, 0, 1)), (0, 0, 0))


def rot(rx=0.0, ry=0.0, rz=0.0):
    """Rotation matrix rows for Euler XYZ in degrees (R = Rz @ Ry @ Rx, like Object.rotation)."""
    x, y, z = (math.radians(a) for a in (rx, ry, rz))
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return ((cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz),
            (cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz),
            (-sy, sx * cy, cx * cy))


def xform(t=(0, 0, 0), r=(0, 0, 0), s=(1, 1, 1)):
    """Transform: scale, then rotate (Euler degrees), then translate."""
    R = rot(*r)
    rows = tuple(tuple(R[i][j] * s[j] for j in range(3)) for i in range(3))
    return rows, tuple(t)


def along(p0, p1):
    """Transform that maps local +Z (0..length) onto the segment p0 -> p1. Returns (xf, length)."""
    d = _sub(p1, p0)
    length = math.sqrt(_dot(d, d))
    z = _norm(d)
    x = _perp(z)
    y = _cross(z, x)
    rows = ((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2]))
    return (rows, tuple(p0)), length


def _apply(xf, p):
    rows, t = xf
    return (rows[0][0] * p[0] + rows[0][1] * p[1] + rows[0][2] * p[2] + t[0],
            rows[1][0] * p[0] + rows[1][1] * p[1] + rows[1][2] * p[2] + t[1],
            rows[2][0] * p[0] + rows[2][1] * p[1] + rows[2][2] * p[2] + t[2])


def _flips(xf):
    rows = xf[0]
    det = (rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
           - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
           + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0]))
    return det < 0


class Builder:
    """Accumulates shapes into one mesh."""

    def __init__(self):
        self.verts = []
        self.faces = []

    def add(self, shape, xf=IDENTITY):
        verts, faces = shape
        base = len(self.verts)
        self.verts.extend(_apply(xf, v) for v in verts)
        flip = _flips(xf)   # mirrored transforms would turn faces inside out
        for f in faces:
            f = tuple(base + i for i in f)
            self.faces.append(tuple(reversed(f)) if flip else f)
        return self

    def mesh(self, name="Mesh", smooth_angle=30.0):
        m = Mesh(self.verts, self.faces, name)
        m.smooth_angle = smooth_angle
        return m


# -- shapes ------------------------------------------------------------------------------------------
def box(sx, sy, sz, center=(0, 0, 0)):
    x, y, z = sx / 2, sy / 2, sz / 2
    cx, cy, cz = center
    verts = [(cx + a, cy + b, cz + c) for a, b, c in
             ((-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z), (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z))]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return verts, faces


def lathe(profile, segments=24):
    """Revolve [(radius, z), ...] (bottom to top) around Z. Zero radius at an end makes a pole."""
    verts, faces, rings = [], [], []
    for r, z in profile:
        if r <= 1e-9:
            rings.append([len(verts)])
            verts.append((0.0, 0.0, z))
        else:
            ring = []
            for s in range(segments):
                a = TAU * s / segments
                ring.append(len(verts))
                verts.append((r * math.cos(a), r * math.sin(a), z))
            rings.append(ring)
    for lo, hi in zip(rings, rings[1:]):
        if len(lo) == 1 and len(hi) == 1:
            continue
        for s in range(segments):
            s1 = (s + 1) % segments
            if len(lo) == 1:
                faces.append((lo[0], hi[s1], hi[s]))
            elif len(hi) == 1:
                faces.append((lo[s], lo[s1], hi[0]))
            else:
                faces.append((lo[s], lo[s1], hi[s1], hi[s]))
    # Cap open ends (outward: bottom faces down, top faces up)
    if len(rings[0]) > 1:
        faces.append(tuple(reversed(rings[0])))
    if len(rings[-1]) > 1:
        faces.append(tuple(rings[-1]))
    return verts, faces


def cylinder(r, h, segments=24, r_top=None, z0=0.0):
    """Cylinder (or truncated cone) along +Z from z0 to z0 + h."""
    return lathe([(r, z0), (r if r_top is None else r_top, z0 + h)], segments)


def sphere(r, segments=24, rings=12):
    prof = [(r * math.sin(math.pi * i / rings), -r * math.cos(math.pi * i / rings)) for i in range(rings + 1)]
    prof[0] = (0.0, -r)
    prof[-1] = (0.0, r)
    return lathe(prof, segments)


def capsule(r, length, segments=16, rings=6, r2=None):
    """Capsule along +Z from 0 to length (hemisphere centres), optionally tapering to r2."""
    r2 = r if r2 is None else r2
    prof = []
    for i in range(rings + 1):   # bottom hemisphere
        a = -math.pi / 2 + (math.pi / 2) * i / rings
        prof.append((r * math.cos(a), r * math.sin(a)))
    for i in range(rings + 1):   # top hemisphere
        a = (math.pi / 2) * i / rings
        prof.append((r2 * math.cos(a), length + r2 * math.sin(a)))
    prof[0] = (0.0, -r)
    prof[-1] = (0.0, length + r2)
    return lathe(prof, segments)


def torus(R, r, segments=32, sides=12, arc=TAU):
    """Torus around Z. A partial arc (radians) leaves open, capped ends."""
    closed = arc >= TAU - 1e-9
    n = segments if closed else segments + 1
    verts, faces = [], []
    for i in range(n):
        a = arc * i / segments
        ca, sa = math.cos(a), math.sin(a)
        for j in range(sides):
            b = TAU * j / sides
            rr = R + r * math.cos(b)
            verts.append((rr * ca, rr * sa, r * math.sin(b)))
    for i in range(segments):
        i1 = (i + 1) % n
        for j in range(sides):
            j1 = (j + 1) % sides
            faces.append((i * sides + j, i1 * sides + j, i1 * sides + j1, i * sides + j1))
    if not closed:
        faces.append(tuple(range(sides)))
        faces.append(tuple((n - 1) * sides + j for j in reversed(range(sides))))
    return verts, faces


def sweep(points, r, sides=10, caps=True):
    """Tube of radius r along a polyline (parallel-transport frames)."""
    n = len(points)
    tangents = []
    for i in range(n):
        a = points[max(i - 1, 0)]
        b = points[min(i + 1, n - 1)]
        tangents.append(_norm(_sub(b, a)))
    normal = _perp(tangents[0])
    verts, faces = [], []
    for i, p in enumerate(points):
        t = tangents[i]
        normal = _norm(_sub(normal, _mul(t, _dot(normal, t))))   # transport
        binormal = _cross(t, normal)
        for j in range(sides):
            a = TAU * j / sides
            off = _add(_mul(normal, r * math.cos(a)), _mul(binormal, r * math.sin(a)))
            verts.append(_add(p, off))
    for i in range(n - 1):
        for j in range(sides):
            j1 = (j + 1) % sides
            faces.append((i * sides + j, i * sides + j1, (i + 1) * sides + j1, (i + 1) * sides + j))
    if caps:
        faces.append(tuple(reversed(range(sides))))
        faces.append(tuple((n - 1) * sides + j for j in range(sides)))
    return verts, faces


def arc_points(center, radius, a0, a1, steps=8, plane="XZ"):
    """Points on a circular arc (degrees) in the XZ or XY plane."""
    pts = []
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        u, v = radius * math.cos(a), radius * math.sin(a)
        if plane == "XZ":
            pts.append((center[0] + u, center[1], center[2] + v))
        else:
            pts.append((center[0] + u, center[1] + v, center[2]))
    return pts


def _signed_area(poly):
    return 0.5 * sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                     for i in range(len(poly)))


def triangulate(poly):
    """Ear-clipping triangulation of a simple 2D polygon. Returns CCW index triangles."""
    idx = list(range(len(poly)))
    if _signed_area(poly) < 0:
        idx.reverse()

    def inside(p, a, b, c):
        def side(p1, p2, p3):
            return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])
        d1, d2, d3 = side(p, a, b), side(p, b, c), side(p, c, a)
        return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))

    tris = []
    guard = 0
    while len(idx) > 3 and guard < 10 * len(poly):
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) <= 1e-12:
                continue   # reflex corner
            if any(inside(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append(tuple(idx))
    return tris


def extrude(profile, depth, plane="XZ"):
    """Extrude a 2D polygon. plane 'XZ': profile is (x, z), extruded along Y centred on 0.
    plane 'XY': profile is (x, y), extruded along Z from 0 to depth."""
    n = len(profile)
    if _signed_area(profile) < 0:
        profile = list(reversed(profile))
    if plane == "XZ":
        h = depth / 2
        front = [(x, -h, z) for x, z in profile]
        back = [(x, h, z) for x, z in profile]
    else:
        front = [(x, y, 0.0) for x, y in profile]
        back = [(x, y, depth) for x, y in profile]
    verts = front + back
    faces = []
    for a, b, c in triangulate(profile):
        if plane == "XZ":   # CCW in (x, z) faces -Y when viewed from -Y
            faces.append((a, b, c))
            faces.append((n + c, n + b, n + a))
        else:
            faces.append((c, b, a))
            faces.append((n + a, n + b, n + c))
    for i in range(n):
        j = (i + 1) % n
        if plane == "XZ":
            faces.append((i, n + i, n + j, j))
        else:
            faces.append((i, j, n + j, n + i))
    return verts, faces


def chamfer(poly, amount):
    """Cut every corner of a 2D polygon by `amount` (softer silhouettes on hard-surface parts)."""
    out = []
    n = len(poly)
    for i in range(n):
        p, a, b = poly[i], poly[i - 1], poly[(i + 1) % n]
        for q in (a, b):
            dx, dy = q[0] - p[0], q[1] - p[1]
            length = math.hypot(dx, dy)
            t = min(amount, length * 0.45) / length if length > 1e-12 else 0.0
            out.append((p[0] + dx * t, p[1] + dy * t))
    # order: for each corner, the point towards the previous vertex then towards the next one
    return out

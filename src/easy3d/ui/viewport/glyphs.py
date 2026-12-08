"""Wireframe "glyphs" drawn for non-mesh objects (local-space line segments)."""

import math


def _circle(r, z=0.0, n=24, plane="XY", cx=0.0, cy=0.0, cz=0.0):
    pts = []
    for i in range(n):
        a = 2 * math.pi * i / n
        c, s = r * math.cos(a), r * math.sin(a)
        if plane == "XY":
            pts.append((cx + c, cy + s, cz + z))
        elif plane == "XZ":
            pts.append((cx + c, cy, cz + s))
        else:
            pts.append((cx, cy + c, cz + s))
    return [(pts[i], pts[(i + 1) % n]) for i in range(n)]


def _camera():
    a = (0, 0, 0)
    w, h, d = 0.5, 0.32, -1.0
    c = [(-w, -h, d), (w, -h, d), (w, h, d), (-w, h, d)]
    segs = [(a, p) for p in c] + [(c[i], c[(i + 1) % 4]) for i in range(4)]
    segs += [((-0.3, h + 0.05, d), (0, h + 0.3, d)), ((0, h + 0.3, d), (0.3, h + 0.05, d)),
             ((0.3, h + 0.05, d), (-0.3, h + 0.05, d))]
    return segs


def _light():
    segs = _circle(0.18, plane="XY") + _circle(0.18, plane="XZ")
    segs += [((0, 0, -0.25), (0, 0, -1.5))]
    return segs


def _empty():
    return [((-1, 0, 0), (1, 0, 0)), ((0, -1, 0), (0, 1, 0)), ((0, 0, -1), (0, 0, 1))]


def _force_field():
    return _circle(1.0) + _circle(0.6) + _circle(0.25) + [((0, 0, 0), (0, 0, 1.2))]


def _speaker():
    segs = _circle(0.25, plane="YZ", cx=0.0) + _circle(0.6, plane="YZ", cx=0.5)
    for a in range(0, 360, 90):
        r = math.radians(a)
        segs.append(((0, 0.25 * math.cos(r), 0.25 * math.sin(r)), (0.5, 0.6 * math.cos(r), 0.6 * math.sin(r))))
    return segs


def _human():
    segs = _circle(0.12, plane="XZ", cz=1.62)
    segs += [((0, 0, 1.5), (0, 0, 0.95)),                     # spine
             ((-0.22, 0, 1.42), (0.22, 0, 1.42)),             # shoulders
             ((-0.22, 0, 1.42), (-0.3, 0, 1.0)), ((-0.3, 0, 1.0), (-0.32, 0, 0.72)),
             ((0.22, 0, 1.42), (0.3, 0, 1.0)), ((0.3, 0, 1.0), (0.32, 0, 0.72)),
             ((-0.12, 0, 0.95), (0.12, 0, 0.95)),             # hips
             ((-0.12, 0, 0.95), (-0.14, 0, 0.5)), ((-0.14, 0, 0.5), (-0.14, 0, 0.0)),
             ((0.12, 0, 0.95), (0.14, 0, 0.5)), ((0.14, 0, 0.5), (0.14, 0, 0.0))]
    return segs


def _gun():
    # side profile of a simple pistol in the XZ plane, barrel along +X
    pts = [(-0.1, 0, 0.1), (0.35, 0, 0.1), (0.35, 0, 0.02), (0.02, 0, 0.02),
           (0.0, 0, -0.18), (-0.08, 0, -0.18), (-0.06, 0, 0.02), (-0.1, 0, 0.02)]
    segs = [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]
    segs.append(((0.35, 0, 0.06), (1.2, 0, 0.06)))   # aim line
    return segs


GLYPHS = {
    "CAMERA": _camera(),
    "LIGHT": _light(),
    "EMPTY": _empty(),
    "FORCE_FIELD": _force_field(),
    "SPEAKER": _speaker(),
    "HUMAN": _human(),
    "GUN": _gun(),
    "CURVE": _empty(),
}

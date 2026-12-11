"""Scene Check: the mistakes agents make that a screenshot hides.

An agent places things by numbers, so a box ends up 30 cm above the table it was meant to sit on,
a chair sinks into the floor, two crates share the same space, a cup is 20 m tall, or the camera
points at nothing. ``check(scene)`` finds those and says how to fix each one; ``drop(obj)`` puts
an object down on whatever is under it (or the floor).

Everything here is pure Python on the shown surfaces (core/grip.py ``triangles``), so it works with
no GPU and on built-in models, meshes after modifiers and posed humans alike.
"""

import math

from . import humanoid as H

TOL = 0.02          # gaps and sinking under 2 cm are fine
SKIP_TYPES = ("CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD", "SPEAKER")


# -- surfaces -------------------------------------------------------------------------------------------
class Shape:
    """An object's world triangles with their bounds and a coarse XY grid for vertical rays."""

    CELL = 0.1

    def __init__(self, obj):
        self.obj = obj
        self.tris = _triangles(obj)
        pts = [p for t in self.tris for p in t]
        if pts:
            self.lo = tuple(min(p[i] for p in pts) for i in range(3))
            self.hi = tuple(max(p[i] for p in pts) for i in range(3))
        else:
            self.lo = self.hi = None
        self._grid = None

    def size(self):
        return tuple(self.hi[i] - self.lo[i] for i in range(3)) if self.lo else (0.0, 0.0, 0.0)

    def diagonal(self):
        return math.sqrt(sum(c * c for c in self.size()))

    def grid(self):
        if self._grid is None:
            g = {}
            c = self.CELL
            for t in self.tris:
                x0 = int(math.floor(min(p[0] for p in t) / c))
                x1 = int(math.floor(max(p[0] for p in t) / c))
                y0 = int(math.floor(min(p[1] for p in t) / c))
                y1 = int(math.floor(max(p[1] for p in t) / c))
                if (x1 - x0 + 1) * (y1 - y0 + 1) > 4096:   # a huge triangle (a floor): keep it apart
                    g.setdefault("big", []).append(t)
                    continue
                for i in range(x0, x1 + 1):
                    for j in range(y0, y1 + 1):
                        g.setdefault((i, j), []).append(t)
            self._grid = g
        return self._grid

    def column(self, x, y):
        g = self.grid()
        c = self.CELL
        return g.get((int(math.floor(x / c)), int(math.floor(y / c))), []) + g.get("big", [])

    def heights(self, x, y, up=False):
        """Z of every crossing of the vertical line through (x, y) (up: only faces looking up,
        the ones something can stand on)."""
        out = []
        for a, b, c in self.column(x, y):
            if up and (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 0:
                continue
            z = _vertical_hit(a, b, c, x, y)
            if z is not None:
                out.append(z)
        return out

    def below(self, x, y, z):
        """The highest upward-facing surface under (x, y, z), or None."""
        hs = [h for h in self.heights(x, y, up=True) if h <= z]
        return max(hs) if hs else None

    def inside(self, p):
        """Is p inside the closed surface (an odd number of crossings above it)?"""
        if not self.lo or any(p[i] < self.lo[i] or p[i] > self.hi[i] for i in range(3)):
            return False
        return sum(1 for h in self.heights(p[0] + 1.37e-5, p[1] + 2.91e-5) if h > p[2]) % 2 == 1


def _vertical_hit(a, b, c, x, y):
    """Z where the vertical line through (x, y) crosses triangle abc (None if it misses)."""
    d = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if abs(d) < 1e-14:
        return None
    u = ((x - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (y - a[1])) / d
    v = ((b[0] - a[0]) * (y - a[1]) - (x - a[0]) * (b[1] - a[1])) / d
    if u < -1e-9 or v < -1e-9 or u + v > 1 + 1e-9:
        return None
    return a[2] + u * (b[2] - a[2]) + v * (c[2] - a[2])


def _triangles(obj):
    if obj.type == "HUMAN":
        m = obj.matrix_world()
        out = []
        for part in H.display_parts(obj):
            vs = [tuple(m.transform3(v)) for v in part.mesh.verts]
            for f in part.mesh.faces:
                for k in range(1, len(f) - 1):
                    out.append((vs[f[0]], vs[f[k]], vs[f[k + 1]]))
        return out
    from . import grip
    return grip.triangles(obj)


# -- what counts ---------------------------------------------------------------------------------------
def _is_ground(obj):
    return bool(obj.props.get("ground"))


def _solid(obj):
    return obj.type not in SKIP_TYPES and getattr(obj, "visible", True)


def _animated(obj):
    from . import anim
    try:
        curves = anim.curves(obj)
    except Exception:
        return False
    return any(k == "location" or k.startswith("location") for k in curves)


def _simulated(obj):
    """Physics will move it (a ragdoll waits for a hit, so a standing human still counts as placed)."""
    return any(k not in ("muscle", "ragdoll", "crowd", "locomotion") for k in getattr(obj, "simulations", {}) or {})


def floor_height(scene):
    tops = [Shape(o).hi[2] for o in scene.objects if _is_ground(o) and _triangles(o)]
    return max(tops) if tops else 0.0


# -- support: what is under an object --------------------------------------------------------------
def _contacts(obj, shape):
    """Points that should rest on something: (x, y, z) of an object's underside. For a human, the
    soles of the feet (and a kneeling knee, a sitting seat)."""
    if obj.type == "HUMAN":
        from . import posing
        r = H.rig_of(obj)
        sz = obj.scale.z or 1.0
        rest_low = min(min(r.head[H.INDEX[b]][2], r.tail[H.INDEX[b]][2]) for b in ("foot.L", "foot.R"))
        out = []
        for b in ("foot.L", "foot.R"):
            for end in (False, True):
                p = posing.joint_world(obj, b, end)
                out.append((p[0], p[1], p[2] - rest_low * sz, "feet"))
        for b in ("shin.L", "shin.R"):
            p = posing.joint_world(obj, b)
            out.append((p[0], p[1], p[2] - 0.05 * r.k * sz, "knee"))
        p = posing.joint_world(obj, "pelvis")
        out.append((p[0], p[1], p[2] - 0.09 * r.k * sz, "seat"))
        return out
    lo, hi = shape.lo, shape.hi
    pts = []
    n = 4
    for i in range(n + 1):
        for j in range(n + 1):
            x = lo[0] + (hi[0] - lo[0]) * (0.1 + 0.8 * i / n)
            y = lo[1] + (hi[1] - lo[1]) * (0.1 + 0.8 * j / n)
            hs = shape.heights(x, y)
            if hs:                          # the underside right here
                pts.append((x, y, min(hs), "base"))
    if not pts:
        pts.append(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2], "base"))
    return pts


def support(scene, obj, shapes=None, floor=None):
    """(gap m, what it rests on) for an object: gap > 0 floats above the nearest surface under it,
    gap < 0 sinks into it. None when nothing at all is under it (no floor either)."""
    shapes = shapes if shapes is not None else {}
    me = shapes.get(obj.name) or Shape(obj)
    if not me.lo:
        return None
    floor = floor_height(scene) if floor is None else floor
    mid = (me.lo[2] + me.hi[2]) / 2
    others = [o for o in scene.objects if o is not obj and _solid(o) and not _related(obj, o)]
    best = []          # per contact: (gap, name)
    for x, y, z, kind in _contacts(obj, me):
        top, name = floor, "the floor"
        start = max(z + 0.25, mid) if obj.type == "HUMAN" else mid
        for o in others:
            s = shapes.get(o.name)
            if s is None:
                s = shapes[o.name] = Shape(o)
            if not s.lo or x < s.lo[0] or x > s.hi[0] or y < s.lo[1] or y > s.hi[1] or s.lo[2] > start:
                continue
            h = s.below(x, y, start)
            if h is not None and h > top:
                top, name = h, ("the floor" if _is_ground(o) else o.name)
        best.append((z - top, name, kind))
    if obj.type == "HUMAN":
        feet = [b for b in best if b[2] == "feet"]
        rest = min(best, key=lambda b: b[0])            # whatever is lowest takes the weight
        sink = min(feet, key=lambda b: b[0])
        if sink[0] < -TOL:
            return sink[0], sink[1]
        return rest[0], rest[1]
    lowest = min(best, key=lambda b: b[0])
    return lowest[0], lowest[1]


def _related(a, b):
    """Held objects, and the human holding them, don't rest on or clash with each other."""
    for x, y in ((a, b), (b, a)):
        h = x.props.get("held_by") or {}
        if h.get("human") == y.name:
            return True
    return False


# -- the checks ---------------------------------------------------------------------------------------
def _issue(kind, obj, message, fix=None):
    return {"kind": kind, "object": obj, "message": message, "fix": fix}


def check(scene, objects=None, ignore=(), camera=True, limit=60):
    """A list of problems: FLOATING, SUNK, OVERLAP, SIZE, CAMERA (each with a message and a fix)."""
    ignore = set(ignore or ())
    pool = [o for o in scene.objects if _solid(o) and not _is_ground(o) and o.name not in ignore]
    if objects:
        names = set(objects)
        pool = [o for o in pool if o.name in names]
    pool = pool[:limit]
    shapes = {}
    for o in scene.objects:
        if _solid(o):
            shapes[o.name] = Shape(o)
    floor = floor_height(scene)
    issues = []
    sunk_into = set()
    for o in pool:
        s = shapes[o.name]
        if not s.lo:
            continue
        issues += _size(o, s)
        if o.props.get("held_by") or _simulated(o):
            continue
        res = support(scene, o, shapes, floor)
        if res is None:
            continue
        gap, on = res
        if gap > TOL and not _animated(o):
            what = "feet are" if o.type == "HUMAN" else "is"
            name = f"{o.name}'s" if o.type == "HUMAN" else o.name
            issues.append(_issue("FLOATING", o.name,
                                 f"{name} {what} {gap * 100:.0f} cm above {on}, with nothing holding {'them' if o.type == 'HUMAN' else 'it'} up.",
                                 f"object_drop with objects=[\"{o.name}\"] (or move it on purpose and pass ignore)"))
        elif gap < -TOL:
            sunk_into.add((o.name, on))
            issues.append(_issue("SUNK", o.name, f"{o.name} goes {-gap * 100:.0f} cm into {on}.",
                                 f"object_drop with objects=[\"{o.name}\"] lifts it to rest on top"))
    issues += _overlaps(pool, shapes, sunk_into)
    if camera:
        issues += _camera(scene, pool, shapes)
    return issues


def _size(o, s):
    d = s.diagonal()
    big = max(s.size())
    if o.type == "HUMAN":
        h = s.size()[2]
        if h > 2.6 or h < 0.4:
            return [_issue("SIZE", o.name, f"{o.name} is {h:.2f} m tall: check its scale (people are about 1.5-2 m).",
                           "object_transform_set with scale [1, 1, 1], or human_shape height")]
        return []
    if o.type == "GUN" and big > 2.0:
        return [_issue("SIZE", o.name, f"{o.name} is {big:.1f} m long: a gun is well under 1.5 m.",
                       "object_transform_set with a smaller scale")]
    if d < 0.005:
        return [_issue("SIZE", o.name, f"{o.name} is only {d * 1000:.1f} mm across: probably a scale mistake "
                       "(units are metres).", "object_transform_set with a bigger scale")]
    if big > 300:
        return [_issue("SIZE", o.name, f"{o.name} is {big:.0f} m across: probably a scale mistake (units are metres).",
                       "object_transform_set with a smaller scale")]
    return []


def _overlaps(pool, shapes, sunk_into):
    out = []
    for i, a in enumerate(pool):
        sa = shapes[a.name]
        if not sa.lo:
            continue
        for b in pool[i + 1:]:
            sb = shapes[b.name]
            if not sb.lo or _related(a, b) or (a.name, b.name) in sunk_into or (b.name, a.name) in sunk_into:
                continue
            if any(sa.hi[k] < sb.lo[k] or sb.hi[k] < sa.lo[k] for k in range(3)):
                continue
            small, big = (sa, sb) if sa.diagonal() <= sb.diagonal() else (sb, sa)
            frac = _inside_fraction(small, big)
            if frac >= 0.15:
                out.append(_issue("OVERLAP", small.obj.name,
                                  f"{small.obj.name} and {big.obj.name} take up the same space "
                                  f"({frac * 100:.0f}% of {small.obj.name} is inside {big.obj.name}).",
                                  f"move {small.obj.name} (object_transform_set with name=\"{small.obj.name}\") so they only touch"))
    return out


def _inside_fraction(small, big, most=300):
    c = tuple((small.lo[k] + small.hi[k]) / 2 for k in range(3))
    verts = list({p for t in small.tris for p in t})
    if not verts:
        return 0.0
    step = max(1, len(verts) // most)
    pts = verts[::step]
    # pulled a little towards the middle, so touching faces don't count as inside
    pts = [tuple(c[k] + (p[k] - c[k]) * 0.9 for k in range(3)) for p in pts]
    pts.append(c)
    return sum(1 for p in pts if big.inside(p)) / len(pts)


def _camera(scene, pool, shapes):
    from ..render.pathtracer import camera_view, scene_camera
    cam = scene_camera(scene)
    if cam is None or not pool:
        return []
    r = scene.render
    w = max(1, int(getattr(r, "resolution_x", 1920)))
    h = max(1, int(getattr(r, "resolution_y", 1080)))
    view, proj, *_ = camera_view(cam, w, h)
    seen = []
    for o in pool:
        s = shapes[o.name]
        if not s.lo:
            continue
        corners = [(x, y, z) for x in (s.lo[0], s.hi[0]) for y in (s.lo[1], s.hi[1]) for z in (s.lo[2], s.hi[2])]
        corners.append(tuple((s.lo[k] + s.hi[k]) / 2 for k in range(3)))
        for p in corners:
            v = view.m
            cx = v[0] * p[0] + v[1] * p[1] + v[2] * p[2] + v[3]
            cy = v[4] * p[0] + v[5] * p[1] + v[6] * p[2] + v[7]
            cz = v[8] * p[0] + v[9] * p[1] + v[10] * p[2] + v[11]
            if cz >= -1e-3:
                continue                         # behind the camera
            P = proj.m
            px = (P[0] * cx + P[1] * cy + P[2] * cz + P[3]) / -cz
            py = (P[4] * cx + P[5] * cy + P[6] * cz + P[7]) / -cz
            if abs(px) <= 1.0 and abs(py) <= 1.0:
                seen.append(o.name)
                break
    if seen:
        return []
    names = ", ".join(o.name for o in pool[:5])
    return [_issue("CAMERA", cam.name, f"The camera {cam.name} sees none of the objects ({names}).",
                   f"camera_track_to with object=\"{cam.name}\" and a target, then render_preview to look")]


# -- fixing ---------------------------------------------------------------------------------------------
def drop(scene, obj):
    """Move an object straight down (or up, if sunk) to rest on what is under it. Returns the move (m)."""
    from .mathutils import Vec3
    res = support(scene, obj)
    if res is None:
        return 0.0
    gap, _ = res
    if abs(gap) <= 1e-4:
        return 0.0
    obj.location = Vec3(obj.location.x, obj.location.y, obj.location.z - gap)
    return -gap


def report(issues):
    if not issues:
        return "Scene check: no problems found."
    lines = [f"Scene check: {len(issues)} problem{'s' if len(issues) != 1 else ''}."]
    for i in issues:
        lines.append(f"- {i['kind']}: {i['message']}" + (f" Fix: {i['fix']}." if i.get("fix") else ""))
    return "\n".join(lines)

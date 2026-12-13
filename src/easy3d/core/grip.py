"""Holding things: is a hand really holding an object, close the fingers on it, keep it in the hand.

``check`` measures one hand against one object's surface: which fingers touch it, which sink into
it, how far it is from the palm, and a verdict. ``grip`` closes each finger until it touches.
``hold`` attaches an object to a hand (it follows the hand bone every frame, an anim.MATRIX_HOOKS
constraint like Track To) and grips it. ``alerts`` looks for objects that sit at a hand as if held
and says what is wrong with each grip; agent/tools.py appends it to tool results, because agents
often believe a hand holds something it does not (the object floats beside the fingers, or the
fingers go through it).

Pure Python; an object's surface is sampled every few millimetres near the hand and kept in a
hash grid for the nearest-surface queries, and in an XY column grid for inside tests (a ray up
from the point, counting signed crossings, so overlapping closed parts still work).
"""

import math

from . import anim, hands, humanoid as H
from .mathutils import Mat4, Vec3

TOUCH = 0.004        # metres: a finger closer than this to the surface touches it
SINK = 0.003         # a finger vertex this far inside counts as sinking in
NEAR = 0.06          # an object this close to the palm seems to be held
HANDHELD = 0.9       # objects bigger than this (bounding box diagonal) are furniture, not held
SPACING = 0.003      # surface sample spacing
_CELL = 0.006
_COL = 0.01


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


def _len(a):
    return math.sqrt(_dot(a, a))


def find(scene, name):
    obj = next((o for o in scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}")
    return obj


# -- the object's surface ---------------------------------------------------------------------------
def triangles(obj):
    """World-space triangles of an object's shown surface (mesh after modifiers, or built-in model)."""
    from . import models, modifiers
    from .scene import Mesh
    meshes = []
    if isinstance(obj.data, Mesh):
        meshes.append(modifiers.evaluated(obj))
    elif obj.type not in ("HUMAN", "CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD", "SPEAKER"):
        meshes += [p.mesh for p in (models.display_parts(obj) or [])]
    m = obj.matrix_world()
    out = []
    for mesh in meshes:
        vs = [tuple(m.transform3(v)) for v in mesh.verts]
        for f in mesh.faces:
            for k in range(1, len(f) - 1):
                out.append((vs[f[0]], vs[f[k]], vs[f[k + 1]]))
    return out


_bounds_cache = {}


def bounds(obj):
    """World bounding box of the shown surface, or None (cached while the object is unchanged)."""
    data = obj.data
    key = (tuple(round(x, 6) for x in obj.matrix_world().m), id(data), len(getattr(data, "verts", ()) or ()),
           len(obj.modifiers), obj.type, obj.props.get("gun_model"))
    hit = _bounds_cache.get(id(obj))
    if hit is not None and hit[0] == key and hit[2] is obj:
        return hit[1]
    tris = triangles(obj)
    box = None
    if tris:
        pts = [p for t in tris for p in t]
        box = (tuple(min(p[i] for p in pts) for i in range(3)), tuple(max(p[i] for p in pts) for i in range(3)))
    if len(_bounds_cache) > 512:
        _bounds_cache.clear()
    _bounds_cache[id(obj)] = (key, box, obj)
    return box


def _box_dist(p, lo, hi):
    d = [max(lo[i] - p[i], 0.0, p[i] - hi[i]) for i in range(3)]
    return _len(d)


def _halton(i, base):
    f, r = 1.0, 0.0
    while i > 0:
        f /= base
        r += f * (i % base)
        i //= base
    return r


class Surface:
    """Samples (point, normal) of the triangles within `radius` of `centre`, with lookup grids."""

    def __init__(self, tris, centre=None, radius=None):
        self.tris = []
        for t in tris:
            if centre is not None:
                lo = tuple(min(p[i] for p in t) for i in range(3))
                hi = tuple(max(p[i] for p in t) for i in range(3))
                if _box_dist(centre, lo, hi) > radius:
                    continue
            n = _cross(_sub(t[1], t[0]), _sub(t[2], t[0]))
            area2 = _len(n)
            if area2 < 1e-14:
                continue
            self.tris.append((t, _mul(n, 1.0 / area2), area2 * 0.5))
        self.points, self.normals = [], []
        budget = 120000
        for t, n, area in self.tris:
            # along every edge, then inside (a low-discrepancy fill): long thin triangles too
            for e in range(3):
                a, b = t[e], t[(e + 1) % 3]
                k = max(1, min(400, int(_len(_sub(b, a)) / SPACING) + 1))
                for i in range(k):
                    u = i / k
                    self.points.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u))
                    self.normals.append(n)
            inner = min(2000, int(area / (SPACING * SPACING)))
            for i in range(inner):
                u, v = _halton(i + 1, 2), _halton(i + 1, 3)
                if u + v > 1.0:
                    u, v = 1.0 - u, 1.0 - v
                w = 1.0 - u - v
                self.points.append(tuple(t[0][q] * w + t[1][q] * u + t[2][q] * v for q in range(3)))
                self.normals.append(n)
            if len(self.points) > budget:
                break
        self.grid = {}
        for i, p in enumerate(self.points):
            self.grid.setdefault(self._cell(p), []).append(i)
        self.columns = {}
        for ti, (t, n, _) in enumerate(self.tris):
            if abs(n[2]) < 1e-9:
                continue
            x0, x1 = (int(math.floor(min(p[0] for p in t) / _COL)), int(math.floor(max(p[0] for p in t) / _COL)))
            y0, y1 = (int(math.floor(min(p[1] for p in t) / _COL)), int(math.floor(max(p[1] for p in t) / _COL)))
            if (x1 - x0 + 1) * (y1 - y0 + 1) > 4000:
                continue
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    self.columns.setdefault((x, y), []).append(ti)

    @staticmethod
    def _cell(p):
        return (int(math.floor(p[0] / _CELL)), int(math.floor(p[1] / _CELL)), int(math.floor(p[2] / _CELL)))

    def nearest(self, p):
        """Distance to the nearest sample within about a cell, or None."""
        cx, cy, cz = self._cell(p)
        best = None
        pts = self.points
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for i in self.grid.get((cx + dx, cy + dy, cz + dz), ()):
                        q = pts[i]
                        d = (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2
                        if best is None or d < best:
                            best = d
        return None if best is None else math.sqrt(best)

    def distance(self, p):
        """Distance to the nearest sample (any range)."""
        d = self.nearest(p)
        if d is not None:
            return d
        if not self.points:
            return float("inf")
        return math.sqrt(min((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2 for q in self.points))

    def closest_point(self, p):
        if not self.points:
            return None
        return min(self.points, key=lambda q: (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2)

    def inside(self, p):
        """Is p inside the (closed) surface? Signed crossings of a ray going up from p."""
        wind = 0
        x, y = p[0], p[1]
        for ti in self.columns.get((int(math.floor(x / _COL)), int(math.floor(y / _COL))), ()):
            t, n, _ = self.tris[ti]
            a, b, c = t
            d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(d) < 1e-18:
                continue
            u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / d
            v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / d
            if u < 0 or v < 0 or u + v > 1:
                continue
            z = u * a[2] + v * b[2] + (1 - u - v) * c[2]
            if z > p[2]:
                wind += 1 if n[2] > 0 else -1
        return wind != 0


# -- the hand in the world --------------------------------------------------------------------------
def _lbs(sp, i, R, t):
    x = (sp.rest[3 * i], sp.rest[3 * i + 1], sp.rest[3 * i + 2])
    o = [0.0, 0.0, 0.0]
    for k in range(H.INFLUENCES):
        w = sp.weights[H.INFLUENCES * i + k]
        if w <= 0:
            continue
        b = sp.bones[H.INFLUENCES * i + k]
        q = _add(H.mvec(R[b], x), t[b])
        o[0] += w * q[0]
        o[1] += w * q[1]
        o[2] += w * q[2]
    return tuple(o)


class HandPose:
    """One hand's finger vertices in the world for any finger values (the body stays as posed)."""

    def __init__(self, obj, side, step=1):
        self.obj, self.side = obj, side
        self.rig = H.rig_of(obj)
        self.rest = hands.rest_of(self.rig).get(side)
        if self.rest is None:
            raise ValueError(f"{obj.name}'s body has no finger joints")
        self.R, self.t = H.bone_transforms(obj)
        self.M = obj.matrix_world()
        self.hand_R = self.R[H.INDEX[f"hand.{side}"]]
        base = hands.SIDES.index(side) * 5
        self.rows = {f: [] for f in hands.FINGERS}   # finger -> [(depth, rest point, posed base)]
        self.palm_pts = []
        hb = H.INDEX[f"hand.{side}"]
        for sp in self.rig.parts:
            data = hands._part_data(sp)
            if data:
                for fi, f in enumerate(hands.FINGERS):
                    for n, (i, depth, p) in enumerate(data.get(base + fi, ())):
                        if n % step == 0:
                            self.rows[f].append((depth, p, _lbs(sp, i, self.R, self.t)))
            for i in range(0, sp.count, 3):
                if (not getattr(sp, "finger_code", None) or sp.finger_code[i] < 0) and \
                        sp.bones[H.INFLUENCES * i] == hb and sp.weights[H.INFLUENCES * i] > 0.8:
                    self.palm_pts.append(self.world(_lbs(sp, i, self.R, self.t)))

        # sinking counts past the first knuckle (the thumb's: its second joint)
        self.firm = {f: [depth >= (1.2 if f == "thumb" else 0.8) for depth, _, _ in rows]
                     for f, rows in self.rows.items()}

    def world(self, p):
        return tuple(self.M.transform3(p))

    def finger(self, f, curl, spread=0.0):
        vals = {f: curl, "spread": spread}
        m = self.hand_R
        out = []
        for depth, p, posed in self.rows[f]:
            q = hands.bend(self.rest, f, vals, depth, p)
            d = _sub(q, p)
            out.append(self.world(_add(posed, H.mvec(m, d))))
        return out

    def palm(self):
        """World palm centre and palm-side normal."""
        hb = H.INDEX[f"hand.{self.side}"]
        c = _add(H.mvec(self.R[hb], self.rest.palm), self.t[hb])
        n = H.mvec(self.R[hb], self.rest.normal)
        world_n = self.M.transform_dir(n)
        ln = world_n.length() or 1.0
        return self.world(c), (world_n.x / ln, world_n.y / ln, world_n.z / ln)


def _finger_contact(surf, pts, firm=None):
    """(min distance, vertices inside deeper than SINK) over the `firm` points: past the first
    knuckle (the fleshy base of a finger presses into what it holds; touching there is the palm)."""
    best, sunk = float("inf"), 0
    for i, p in enumerate(pts):
        if firm is not None and not firm[i]:
            continue
        d = surf.nearest(p)
        if d is not None and d < best:
            best = d
        if surf.inside(p) and (d is None or d > SINK):
            sunk += 1
    return best, sunk


def _held(touching, palm_gap):
    """A pinch (thumb against a finger) or a wrap (two fingers or more against the palm or thumb)."""
    others = [f for f in touching if f != "thumb"]
    if "thumb" in touching and others:
        return True
    return len(others) >= 2 and palm_gap <= 0.008


# -- checking -----------------------------------------------------------------------------------------
def check(human, item, side):
    """How one hand holds an object: per finger contact, the palm gap and a verdict."""
    hp = HandPose(human, side)
    palm, _ = hp.palm()
    surf = Surface(triangles(item), palm, hp.rest.length() * 1.6 + 0.05)
    vals = (human.props.get("hands") or {}).get(side) or {}
    fingers = {}
    for f in hands.FINGERS:
        pts = hp.finger(f, float(vals.get(f, 0.0)), float(vals.get("spread", 0.0)))
        d, sunk = _finger_contact(surf, pts, hp.firm[f])
        if d == float("inf"):
            d = min((surf.distance(p) for p, ok in zip(pts, hp.firm[f]) if ok), default=float("inf"))
        fingers[f] = {"gap_mm": round(d * 1000, 1) if d != float("inf") else None, "sunk_vertices": sunk,
                      "touching": d <= TOUCH or sunk > 0, "inside": sunk >= 3}
    palm_gap = surf.distance(palm)
    palm_inside = sum(1 for p in hp.palm_pts if surf.inside(p))
    touching = [f for f, v in fingers.items() if v["touching"] and not v["inside"]]
    inside = [f for f, v in fingers.items() if v["inside"]]
    gaps = [v["gap_mm"] for v in fingers.values() if v["gap_mm"] is not None]
    if inside or palm_inside > 3:
        verdict = "fingers inside"
        advice = (f"The {', '.join(inside) or 'palm'} go{'es' if len(inside) == 1 else ''} through {item.name}. "
                  "Open the hand a little (human.hand) or move the object out of the hand, then human.grip.")
    elif not touching:
        verdict = "not touching"
        g = min(gaps) if gaps else None
        advice = (f"No finger touches {item.name}" + (f" (closest {g:.0f} mm away)" if g is not None else "") +
                  ". Move it into the palm (human.hold snap=true) or close the fingers on it (human.grip).")
    elif not _held(touching, palm_gap):
        verdict = "loose"
        advice = (f"Only {', '.join(touching)} touch{'es' if len(touching) == 1 else ''} {item.name}; nothing "
                  "holds it from the other side, so it would fall. human.grip closes the fingers and thumb on "
                  "it.")
    else:
        verdict = "holding"
        advice = ""
    return {"human": human.name, "side": side, "object": item.name, "verdict": verdict, "advice": advice,
            "touching": touching, "inside": inside, "palm_gap_mm": round(palm_gap * 1000, 1)
            if palm_gap != float("inf") else None, "fingers": fingers}


# -- gripping -----------------------------------------------------------------------------------------
def grip(human, item, side, fingers=None, tightness=0.0):
    """Close each finger from open until it touches the object (backing off if it would sink in).
    Fingers that never reach it close to `miss` (a loose fist). Returns {finger: curl}."""
    hp = HandPose(human, side)
    palm, _ = hp.palm()
    surf = Surface(triangles(item), palm, hp.rest.length() * 1.6 + 0.05)
    if not surf.points:
        raise ValueError(f"{item.name} is out of reach of {human.name}'s {side} palm: put it in the hand first "
                         "(human.hold with snap=true)")
    gap = surf.distance(palm)
    if gap > hp.rest.length() * 0.6:
        raise ValueError(f"{item.name} is {gap * 100:.0f} cm from {human.name}'s {side} palm: put it in the hand "
                         f"first (human.hold with snap=true, or move it to the palm human.hand_info gives)")
    spread = float(((human.props.get("hands") or {}).get(side) or {}).get("spread", 0.0))
    spread = min(spread, 0.15)
    out = {}
    for f in (fingers or hands.FINGERS):
        firm = hp.firm[f]
        lo, hit = 0.0, None
        if _finger_contact(surf, hp.finger(f, 0.0, spread), firm)[1]:
            lo = hands.CURL_MIN   # already in it when straight: open it back as far as it goes
            if _finger_contact(surf, hp.finger(f, lo, spread), firm)[1]:
                # in it whatever it does: the curl where the least of it is inside
                tries = [hands.CURL_MIN + (1.0 - hands.CURL_MIN) * i / 26 for i in range(27)]
                out[f] = round(min(tries, key=lambda c: (_finger_contact(surf, hp.finger(f, c, spread), firm)[1],
                                                          abs(c - 0.5))), 3)
                continue
        steps = 40
        for s in range(1, steps + 1):
            c = max(lo, 0.0) + (1.0 - max(lo, 0.0)) * s / steps if lo < 0 else s / steps
            d, sunk = _finger_contact(surf, hp.finger(f, c, spread), firm)
            if sunk or d <= TOUCH:
                hit = c
                break
            lo = c
        if hit is None:
            out[f] = 0.85   # never reaches it: a loose fist
            continue
        hi = hit
        for _ in range(6):   # home in on the surface: touching (2 mm) without sinking
            mid = 0.5 * (lo + hi)
            d, sunk = _finger_contact(surf, hp.finger(f, mid, spread), firm)
            if sunk or d <= TOUCH * 0.5:
                hi = mid
            else:
                lo = mid
        d, sunk = _finger_contact(surf, hp.finger(f, hi, spread), firm)
        best = lo if sunk else hi
        out[f] = round(min(1.0, best + 0.03 * tightness), 3)
    vals = dict(out, spread=spread)
    hands.set_values(human, side, vals)
    return out


# -- holding (the object follows the hand) ----------------------------------------------------------------
def hand_matrix(human, side, frame=None):
    """World matrix of the hand bone (rest space -> world) now or at a frame. side: L / R, or any
    bone's name ('head', 'pelvis'...) for things worn on the body (ears, a tail, a hat)."""
    R, t = H.bone_transforms(human, frame)
    b = H.INDEX[side] if side in H.INDEX else H.INDEX[f"hand.{side}"]
    m, v = R[b], t[b]
    local = Mat4([m[0][0], m[0][1], m[0][2], v[0], m[1][0], m[1][1], m[1][2], v[1],
                  m[2][0], m[2][1], m[2][2], v[2], 0, 0, 0, 1])
    world = anim.matrix_at(human, frame) if frame is not None and anim.moves(human) else human.matrix_world()
    return world @ local


def decompose(m):
    """Mat4 -> (location, Euler XYZ degrees, scale)."""
    a = m.m
    cols = [(a[0], a[4], a[8]), (a[1], a[5], a[9]), (a[2], a[6], a[10])]
    sc = [_len(c) or 1.0 for c in cols]
    rot = tuple(tuple(cols[c][r] / sc[c] for c in range(3)) for r in range(3))
    return Vec3(a[3], a[7], a[11]), Vec3(*H.matrix_euler(rot)), Vec3(*sc)


def attach(human, item, side, from_frame=None, rest=None):
    """Keep the object where it is relative to the hand from now on. from_frame: it lies where it is
    until that frame (a pick-up in an animation), and is in the hand from then on."""
    off = hand_matrix(human, side).inverted() @ item.matrix_world()
    held = {"human": human.name, "side": side, "offset": [round(x, 7) for x in off.m]}
    if from_frame is not None:
        held["from_frame"] = float(from_frame)
        held["rest"] = [round(x, 7) for x in (rest if rest is not None else item.matrix_world()).m]
    item.props["held_by"] = held
    item._held_placed = _placed(item)


def let_go_at(item, frame):
    """An animated release: the object stays in the hand until `frame`, then stays where it was."""
    h = item.props.get("held_by")
    if not h:
        raise ValueError(f"{item.name} is not held")
    h = dict(h)
    h["until_frame"] = float(frame)
    item.props["held_by"] = h


def _timed(h):
    return "from_frame" in h or "until_frame" in h


def release(item):
    return item.props.pop("held_by", None) is not None


def _held_matrix(scene, item, frame=None):
    h = item.props.get("held_by") or {}
    human = next((o for o in scene.objects if o.name == h.get("human") and o.type == "HUMAN"), None)
    if human is None or "offset" not in h:
        return None
    if _timed(h):
        f = float(frame if frame is not None else getattr(scene, "frame_current", 1))
        if "from_frame" in h and f < h["from_frame"]:
            return Mat4(h["rest"]) if "rest" in h else None
        if "until_frame" in h and f >= h["until_frame"]:
            frame = h["until_frame"]           # left where the hand let go
    return hand_matrix(human, h.get("side", "R"), frame) @ Mat4(h["offset"])


def _placed(item):
    return tuple(round(c, 6) for v in (item.location, item.rotation, item.scale) for c in v)


def follow(scene, item):
    """Put a held object in its hand. If it was moved by hand since it was last put there, its new
    place becomes its place in the hand instead."""
    h = item.props.get("held_by") or {}
    last = getattr(item, "_held_placed", None)
    if last is not None and last != _placed(item) and not anim.is_animated(item) and not _timed(h):
        human = next((o for o in scene.objects if o.name == h.get("human") and o.type == "HUMAN"), None)
        if human is not None:
            attach(human, item, h.get("side", "R"))
    m = _held_matrix(scene, item)
    if m is not None:
        item.location, item.rotation, item.scale = decompose(m)
        item._held_placed = _placed(item)


def follow_all(*_args):
    from .context import ctx
    scene = ctx.scene
    for o in list(scene.objects):
        if o.props.get("held_by"):
            try:
                follow(scene, o)
            except (ValueError, KeyError, IndexError):
                pass


# Where built-in models are held (object space): the grip's middle, the direction along the grip
# from the index finger to the pinky, and the way that points along the hand (a gun's barrel).
GRIPS = {
    "PISTOL": {"point": (-0.019, 0.0, 0.012), "across": (-0.17, 0.0, -0.985), "along": (1.0, 0.0, 0.0)},
    "RIFLE": {"point": (-0.052, 0.0, -0.02), "across": (-0.2, 0.0, -0.98), "along": (1.0, 0.0, 0.0)},
}


def grip_spec(item):
    """{point, across, along} in the object's space: a built-in model's grip, else the middle of its
    bounding box and its longest side across the palm."""
    if item.type == "GUN":
        spec = GRIPS.get(str(item.props.get("gun_model", "PISTOL")).upper())
        if spec is not None:
            return spec
    m = item.matrix_world()
    try:
        inv = m.inverted()
    except ValueError:
        return None
    pts = [tuple(inv.transform3(p)) for t in triangles(item) for p in t]
    if not pts:
        return None
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    sx = [(hi[i] - lo[i]) * abs((item.scale.x, item.scale.y, item.scale.z)[i]) for i in range(3)]
    k = max(range(3), key=lambda i: sx[i])
    axis = tuple(1.0 if i == k else 0.0 for i in range(3))
    return {"point": tuple((lo[i] + hi[i]) / 2 for i in range(3)), "across": axis, "along": None}


def _frame(a, b):
    """Orthonormal columns from a and (b made perpendicular to a)."""
    a = _mul(a, 1.0 / (_len(a) or 1.0))
    b = _sub(b, _mul(a, _dot(a, b)))
    b = _mul(b, 1.0 / (_len(b) or 1.0))
    return a, b, _cross(a, b)


def align(human, item, side):
    """Turn the object so its grip lies across the palm (index to pinky); a gun's barrel points along
    the hand. Other objects turn their longest side across the palm, by the smallest rotation."""
    spec = grip_spec(item)
    if spec is None:
        return False
    M = hand_matrix(human, side)
    rest = hands.rest_of(H.rig_of(human))[side]
    across = tuple(M.transform_dir(rest.across).normalized())
    down = tuple(M.transform_dir(rest.down).normalized())
    R = H.euler_matrix(*item.rotation)
    a_w = H.mvec(R, spec["across"])
    if spec["along"] is not None:
        L = _frame(spec["across"], spec["along"])
        W = _frame(across, down)
        new = tuple(tuple(sum(W[k][r] * L[k][c] for k in range(3)) for c in range(3)) for r in range(3))
    else:
        if _dot(a_w, across) < 0:
            a_w = _mul(a_w, -1.0)
        new = H.mmul(H.align(a_w, across), R)
    item.rotation = Vec3(*H.matrix_euler(new))
    return True


def snap(human, item, side, gap=0.003):
    """Move the object (keeping its rotation) so its grip is over the palm and rests `gap` off it.
    Returns the move."""
    hp = HandPose(human, side)
    palm, n = hp.palm()
    surf = Surface(triangles(item))
    if not surf.points:
        raise ValueError(f"{item.name} has no surface to hold")
    spec = grip_spec(item)
    m = item.matrix_world()
    if spec is not None:
        c = tuple(m.transform3(spec["point"]))
        ax = tuple(m.transform_dir(spec["across"]).normalized())
    else:
        pts = surf.points
        c = tuple((min(p[i] for p in pts) + max(p[i] for p in pts)) / 2 for i in range(3))
        ax = None
    shift = _sub(palm, c)
    pts = surf.points[::max(1, len(surf.points) // 8000)]
    if ax is not None:   # only the part of the object around the grip rests on the palm
        width = hp.rest.width() * 0.75
        near = [p for p in pts if _len(_sub(_sub(p, c), _mul(ax, _dot(_sub(p, c), ax)))) < 0.05
                and abs(_dot(_sub(p, c), ax)) < width]
        pts = near or pts
    low = min(_dot(_add(p, shift), n) for p in pts)
    delta = _add(shift, _mul(n, _dot(palm, n) + gap - low))
    item.location = Vec3(item.location.x + delta[0], item.location.y + delta[1], item.location.z + delta[2])
    return delta


class _Hold:
    """anim.MATRIX_HOOKS entry: a held object's transform at any frame."""

    scene = None

    @staticmethod
    def applies(obj):
        return bool(obj.props.get("held_by"))

    def transform(self, obj, frame, loc, rot, scale):
        scene = self.scene
        if scene is None or obj not in scene.objects:   # the evaluator's scene may be an old one
            from .context import ctx
            scene = ctx.scene
        m = _held_matrix(scene, obj, frame)
        return decompose(m) if m is not None else (loc, rot, scale)


HOLD = _Hold()


class _Evaluator:
    @staticmethod
    def evaluate(scene, frame):
        HOLD.scene = scene
        for o in scene.objects:
            if o.props.get("held_by"):
                follow(scene, o)

    @staticmethod
    def moves(scene):
        return any(o.props.get("held_by") for o in scene.objects)


def _register():
    from . import events
    if follow_all not in events._subscribers.get("object", ()):
        events.subscribe("object", follow_all)
    if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
        anim.EVALUATORS.append(_Evaluator())
    if HOLD not in anim.MATRIX_HOOKS:
        anim.MATRIX_HOOKS.append(HOLD)


_register()


# -- alerts for agents --------------------------------------------------------------------------------
def held_candidates(scene):
    """[(human, side, item)] for objects that sit at a hand as if held (or are attached to one)."""
    humans = [o for o in scene.objects if o.type == "HUMAN" and o.visible]
    if not humans:
        return []
    out = []
    items = [o for o in scene.objects if o.type not in ("HUMAN", "CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD",
                                                         "SPEAKER") and o.visible
             and not o.props.get("ground")]
    for item in items:
        held = item.props.get("held_by")
        if held:
            h = next((o for o in humans if o.name == held.get("human")), None)
            if h is not None and held.get("side", "R") in ("L", "R"):    # not things worn on the head etc.
                out.append((h, held.get("side", "R"), item))
            continue
        box = None
        loc = item.matrix_world().transform3((0.0, 0.0, 0.0))
        for h in humans:
            if (loc - h.matrix_world().transform3((0.0, 0.0, 1.0))).length() > 3.0 * float(h.props.get("height", 1.8)):
                continue
            r = H.rig_of(h)
            rest = hands.rest_of(r)
            if not rest:
                continue
            R, t = H.bone_transforms(h)
            M = h.matrix_world()
            for side, hr in rest.items():
                b = H.INDEX[f"hand.{side}"]
                palm = tuple(M.transform3(_add(H.mvec(R[b], hr.palm), t[b])))
                if box is None:
                    box = bounds(item) or False
                if not box:
                    break
                lo, hi = box
                if _len(_sub(hi, lo)) > HANDHELD:
                    break
                if _box_dist(palm, lo, hi) <= NEAR:
                    out.append((h, side, item))
    return out


def alerts(scene, limit=4):
    """Warnings (strings) for objects that look held but are not held right."""
    msgs = []
    for human, side, item in held_candidates(scene)[:limit]:
        try:
            c = check(human, item, side)
        except ValueError:
            continue
        if c["verdict"] != "holding":
            where = "left" if side == "L" else "right"
            msgs.append(f"GRIP CHECK: {item.name} is at {human.name}'s {where} hand but it is NOT held "
                        f"({c['verdict']}). {c['advice']} Then look: render_views with objects="
                        f"[\"{item.name}\"].")
    return msgs

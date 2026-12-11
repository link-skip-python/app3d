"""Fingers: five per hand, three joints each, as a layer on top of the 17-bone rig.

The rig has one bone per hand (core/humanoid.py). Fingers are added after skinning by a skin hook:
each finger vertex knows its finger and how far along it is (``depth``: joint k sits at depth k,
the palm is below 0), and is turned about the finger's rest joints, tip first, by the curl angles,
then carried with the hand bone. So fingers cost nothing until they move, never rebuild the rig,
and work the same on the mannequin, the Rocketbox avatars and the blank (shaped) bodies.

A HUMAN's ``props["hands"]`` holds the values: ``{"L": {"thumb": c, "index": c, "middle": c,
"ring": c, "pinky": c, "spread": s}, "R": {...}}``. A curl ``c`` of 0 is straight, 1 a fist
(-0.3 bends back); ``spread`` fans the fingers (0 together, 1 wide). The ``hand.<side>.<finger>``
channels key them (core/anim.py).

``grip`` closes the fingers until they touch an object and ``check`` reports, for an object that
seems to be held, whether the fingers touch it, float off it or sink into it (agents usually
think a hand holds something when it does not; agent/tools.py warns them with it).
"""

import math

from . import humanoid as H

FINGERS = ("thumb", "index", "middle", "ring", "pinky")
SIDES = ("L", "R")
CURL_MIN, CURL_MAX = -0.3, 1.0
SPREAD_MIN, SPREAD_MAX = -0.5, 1.0
# Degrees at curl 1 for (base, middle, end) joints, and spread at 1 per finger (towards the thumb)
_CURL = {"thumb": (28.0, 42.0, 62.0), "index": (82.0, 98.0, 68.0), "middle": (86.0, 100.0, 70.0),
         "ring": (88.0, 100.0, 70.0), "pinky": (90.0, 98.0, 68.0)}
_SPREAD = {"thumb": 26.0, "index": 11.0, "middle": 0.0, "ring": -7.0, "pinky": -16.0}

PRESETS = {
    "RELAXED": {"thumb": 0.15, "index": 0.2, "middle": 0.27, "ring": 0.32, "pinky": 0.38, "spread": 0.1},
    "OPEN": {"thumb": 0.0, "index": 0.0, "middle": 0.0, "ring": 0.0, "pinky": 0.0, "spread": 0.7},
    "FLAT": {"thumb": 0.0, "index": 0.0, "middle": 0.0, "ring": 0.0, "pinky": 0.0, "spread": 0.0},
    "FIST": {"thumb": 0.8, "index": 1.0, "middle": 1.0, "ring": 1.0, "pinky": 1.0, "spread": 0.0},
    "GRIP": {"thumb": 0.55, "index": 0.6, "middle": 0.62, "ring": 0.64, "pinky": 0.66, "spread": 0.0},
    "TRIGGER": {"thumb": 0.5, "index": 0.32, "middle": 0.68, "ring": 0.7, "pinky": 0.72, "spread": 0.0},
    "POINT": {"thumb": 0.75, "index": 0.0, "middle": 1.0, "ring": 1.0, "pinky": 1.0, "spread": 0.0},
    "PINCH": {"thumb": 0.45, "index": 0.5, "middle": 0.3, "ring": 0.3, "pinky": 0.3, "spread": 0.0},
    "PEACE": {"thumb": 0.8, "index": 0.0, "middle": 0.0, "ring": 1.0, "pinky": 1.0, "spread": 0.8},
    "THUMBS_UP": {"thumb": -0.1, "index": 1.0, "middle": 1.0, "ring": 1.0, "pinky": 1.0, "spread": 0.0},
}
KEYS = FINGERS + ("spread",)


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
    n = math.sqrt(_dot(a, a))
    return _mul(a, 1.0 / n) if n > 1e-12 else (0.0, 0.0, 1.0)


def _perp(v, axis):
    """v without its part along the unit axis, normalised."""
    return _norm(_sub(v, _mul(axis, _dot(v, axis))))


# -- the rest hand ------------------------------------------------------------------------------------
class HandRest:
    """One hand's rest joints and axes in rig space: joints[finger] = [base, middle, end, tip]."""

    def __init__(self, side, joints, wrist):
        self.side, self.joints, self.wrist = side, {f: [tuple(p) for p in j] for f, j in joints.items()}, wrist
        idx, pky = self.joints["index"], self.joints["pinky"]
        tips = [self.joints[f][0] for f in FINGERS[1:]]
        knuckles = _mul(_add(_add(tips[0], tips[1]), _add(tips[2], tips[3])), 0.25)
        self.down = _norm(_sub(knuckles, wrist))                       # wrist to knuckles
        self.across = _perp(_sub(pky[0], idx[0]), self.down)           # index to pinky
        n = _cross(self.down, self.across)                             # palm side (see module tests)
        self.normal = _mul(n, -1.0) if side == "L" else n
        self.palm = _add(_mul(_add(wrist, knuckles), 0.5), _mul(self.normal, 0.25 * self.width()))
        self.spread_axis = _norm(_cross(self.across, self.down))       # +angle: towards the thumb side

    def width(self):
        return math.sqrt(sum(c * c for c in _sub(self.joints["pinky"][0], self.joints["index"][0]))) or 0.06

    def length(self):
        tip = self.joints["middle"][3]
        return math.sqrt(sum(c * c for c in _sub(tip, self.wrist)))

    def rotations(self, finger, curl, spread):
        """[(pivot, axis, radians)] for the end, middle and base joints, then the spread at the base."""
        j = self.joints[finger]
        out = []
        if finger == "thumb":
            # the thumb closes across the palm, towards the middle finger's middle joint
            target = _add(_mul(_add(self.joints["index"][1], self.joints["middle"][1]), 0.5),
                          _mul(self.normal, 0.35 * self.width()))
        for k in (2, 1, 0):
            d = _norm(_sub(j[k + 1], j[k]))
            if finger == "thumb":
                axis = _norm(_cross(d, _perp(_sub(target, j[k]), d)))
            else:
                axis = _norm(_cross(d, self.normal))
            out.append((j[k], axis, math.radians(_CURL[finger][k] * curl)))
        out.append((j[0], self.spread_axis, math.radians(_SPREAD[finger] * spread)))
        return out


def rest_of(r):
    """{side: HandRest} for a rig (built once per rig)."""
    hands = getattr(r, "_hands", None)
    if hands is None:
        hands = {}
        for side, joints in (getattr(r, "finger_joints", None) or {}).items():
            if joints and all(f in joints for f in FINGERS):
                hands[side] = HandRest(side, joints, r.head[H.INDEX[f"hand.{side}"]])
        r._hands = hands
    return hands


# -- values -------------------------------------------------------------------------------------------
def values(obj):
    """{side: {key: value}} with only the hands that are not at rest."""
    raw = obj.props.get("hands") or {}
    out = {}
    for side in SIDES:
        h = raw.get(side) or {}
        v = {k: float(h.get(k, 0.0)) for k in KEYS}
        if any(abs(x) > 1e-4 for x in v.values()):
            out[side] = v
    return out


def get(obj, side, key):
    if side not in SIDES or key not in KEYS:
        raise ValueError(f"Unknown hand channel hand.{side}.{key}: side L or R, then {', '.join(KEYS)}")
    return float(((obj.props.get("hands") or {}).get(side) or {}).get(key, 0.0))


def set_values(obj, side, vals):
    if side not in SIDES:
        raise ValueError(f"side must be L or R, not {side!r}")
    hands = {s: dict(v) for s, v in (obj.props.get("hands") or {}).items()}
    h = hands.setdefault(side, {})
    for key, v in vals.items():
        if key not in KEYS:
            raise ValueError(f"Unknown finger {key!r}: {', '.join(KEYS)}")
        lo, hi = (SPREAD_MIN, SPREAD_MAX) if key == "spread" else (CURL_MIN, CURL_MAX)
        h[key] = max(lo, min(hi, float(v)))
    obj.props["hands"] = hands
    return dict(h)


def _key(obj):
    v = values(obj)
    return tuple((s, tuple(round(x[k], 4) for k in KEYS)) for s, x in sorted(v.items())) if v else None


# -- the skin hook ------------------------------------------------------------------------------------
def _part_data(sp):
    """Per finger code of a SkinPart: [(vertex index, depth, rest point)] (False when it has none)."""
    data = getattr(sp, "_finger_data", None)
    if data is not None:
        return data
    codes = getattr(sp, "finger_code", None)
    data = {}
    if codes:
        rest, depth = sp.rest, sp.finger_depth
        for i, c in enumerate(codes):
            if c >= 0:
                data.setdefault(c, []).append((i, depth[i], (rest[3 * i], rest[3 * i + 1], rest[3 * i + 2])))
    sp._finger_data = data or False
    return sp._finger_data


def _turn(p, pivot, axis, ang):
    """p rotated by ang radians about the axis through pivot (Rodrigues)."""
    v = _sub(p, pivot)
    c, s = math.cos(ang), math.sin(ang)
    k = _dot(v, axis) * (1.0 - c)
    x = _cross(axis, v)
    return (pivot[0] + v[0] * c + x[0] * s + axis[0] * k, pivot[1] + v[1] * c + x[1] * s + axis[1] * k,
            pivot[2] + v[2] * c + x[2] * s + axis[2] * k)


def bend(hand, finger, vals, depth, point):
    """A rest point at `depth` along `finger`, moved by the hand's values (rest space)."""
    rots = hand.rotations(finger, vals.get(finger, 0.0), vals.get("spread", 0.0))
    for k, (pivot, axis, ang) in zip((2, 1, 0, 0), rots):
        w = depth - k + 0.5
        w = 0.0 if w < 0.0 else 1.0 if w > 1.0 else w
        if ang and w:
            point = _turn(point, pivot, axis, w * ang)
    return point


def offsets(r, side, vals, data):
    """[(vertex index, rest-space displacement)] of one hand's finger vertices."""
    hand = rest_of(r).get(side)
    out = []
    if hand is None:
        return out
    base = SIDES.index(side) * 5
    for f, name in enumerate(FINGERS):
        rows = data.get(base + f)
        if not rows:
            continue
        rots = hand.rotations(name, vals.get(name, 0.0), vals.get("spread", 0.0))
        if all(abs(a) < 1e-6 for _, _, a in rots):
            continue
        for i, depth, p in rows:
            q = p
            for k, (pivot, axis, ang) in zip((2, 1, 0, 0), rots):
                w = depth - k + 0.5
                w = 0.0 if w < 0.0 else 1.0 if w > 1.0 else w
                if ang and w:
                    q = _turn(q, pivot, axis, w * ang)
            if q is not p:
                out.append((i, _sub(q, p)))
    return out


def _hook(obj, index, sp, posed, R, t):
    vals = values(obj)
    if not vals:
        return
    data = _part_data(sp)
    if not data:
        return
    r = H.rig_of(obj)
    for side, v in vals.items():
        m = R[H.INDEX[f"hand.{side}"]]
        for j, d in offsets(r, side, v, data):
            posed[3 * j] += m[0][0] * d[0] + m[0][1] * d[1] + m[0][2] * d[2]
            posed[3 * j + 1] += m[1][0] * d[0] + m[1][1] * d[1] + m[1][2] * d[2]
            posed[3 * j + 2] += m[2][0] * d[0] + m[2][1] * d[1] + m[2][2] * d[2]


if _hook not in H.SKIN_HOOKS:
    H.SKIN_HOOKS.append(_hook)
    H.SKIN_KEYS.append(_key)


# -- the mannequin's hands ----------------------------------------------------------------------------
# Left hand at 1.8 m (x mirrors for the right): palm towards the thigh (-X), thumb forwards (-Y).
# (base, lengths of the three segments, direction, radius)
_MANNEQUIN = {
    "thumb": ((0.298, -0.030, 0.862), (0.034, 0.029, 0.025), (-0.10, -0.50, -0.86), 0.0110),
    "index": ((0.300, -0.031, 0.797), (0.038, 0.023, 0.019), (0.0, -0.06, -1.0), 0.0093),
    "middle": ((0.301, -0.010, 0.793), (0.042, 0.026, 0.020), (0.0, 0.0, -1.0), 0.0096),
    "ring": ((0.301, 0.011, 0.796), (0.039, 0.024, 0.019), (0.0, 0.05, -1.0), 0.0090),
    "pinky": ((0.300, 0.030, 0.803), (0.030, 0.018, 0.017), (0.0, 0.10, -1.0), 0.0080),
}


def mannequin_joints(x_sign, P):
    """{finger: [base, middle, end, tip]} for one mannequin hand (P scales a 1.8 m point)."""
    out = {}
    for f, (b, lens, d, _) in _MANNEQUIN.items():
        d = _norm((d[0] * x_sign, d[1], d[2]))
        p = (b[0] * x_sign, b[1], b[2])
        pts = [p]
        for ln in lens:
            p = _add(p, _mul(d, ln))
            pts.append(p)
        out[f] = [P(*q) for q in pts]
    return out


def mannequin_shapes(x_sign, P, k, mk):
    """[(shape, transform, finger or None, depth)] for one mannequin hand: a palm and a capsule per
    finger segment (each segment rigid, like a wooden artist's mannequin)."""
    out = []
    # palm: a rounded slab, wrist to knuckles
    sph = mk.sphere(1.0, 20, 12)
    e = 0.55
    verts = [tuple(math.copysign(abs(c) ** e, c) for c in v) for v in sph[0]]
    palm = (verts, sph[1])
    out.append((palm, mk.xform(t=P(0.301 * x_sign, -0.001, 0.838), s=(0.0155 * k, 0.040 * k, 0.050 * k)),
                None, 0.0))
    joints = mannequin_joints(x_sign, P)
    for f in FINGERS:
        rad = _MANNEQUIN[f][3] * k
        j = joints[f]
        for s in range(3):
            xf, ln = mk.along(j[s], j[s + 1])
            r1 = rad * (0.92 if s < 2 else 0.85)
            shape = mk.capsule(rad * (1.0 - 0.06 * s), ln, 10, 3, r2=r1)
            out.append((shape, xf, f, s + 0.5))
    return out


# -- a real body's fingers (humans/body.py) -----------------------------------------------------------
def biped_finger(name):
    """('L', finger index, segment) for a Biped finger bone ('Bip01 L Finger21' -> ('L', 2, 1))."""
    n = name.split(" ", 1)[1] if name.startswith("Bip") and " " in name else name
    if n[:2] not in ("L ", "R ") or not n[2:].startswith("Finger"):
        return None
    digits = n[8:]
    if not digits or not digits.isdigit() or int(digits[0]) > 4:
        return None
    return n[0], int(digits[0]), min(2, len(digits) - 1)


def skin_tags(skin, count, hand_weight):
    """Per vertex (finger code or -1, depth) from a Biped skin {bone: (indices, weights)};
    hand_weight(i, side) is the vertex's total weight on our hand bone (fingers folded in)."""
    acc = {}
    for bname, (idx, w) in skin.items():
        tag = biped_finger(bname)
        if tag is None:
            continue
        side, f, s = tag
        code = SIDES.index(side) * 5 + f
        for i, wi in zip(idx, w):
            if 0 <= i < count and wi > 0:
                segs = acc.setdefault(i, {}).setdefault(code, [0.0, 0.0, 0.0])
                segs[s] += wi
    codes, depths = [-1] * count, [0.0] * count
    for i, per in acc.items():
        code, segs = max(per.items(), key=lambda kv: sum(kv[1]))
        total = sum(segs)
        if total < 0.02:
            continue
        side = SIDES[code // 5]
        fingers_total = sum(sum(v) for v in per.values())
        palm = max(0.0, hand_weight(i, side) - fingers_total)
        codes[i] = code
        depths[i] = (sum(w * (s + 0.5) for s, w in enumerate(segs)) - 0.5 * palm) / (total + palm)
    return codes, depths


def tip_of(verts, codes, depths, code, j1, j2):
    """The fingertip: the end segment's farthest vertex along the finger."""
    d = _norm(_sub(j2, j1))
    best = 0.0
    for v, c, dep in zip(verts, codes, depths):
        if c == code and dep > 1.8:
            best = max(best, _dot(_sub(v, j2), d))
    if best <= 1e-4:
        best = 0.85 * math.sqrt(_dot(_sub(j2, j1), _sub(j2, j1)))
    return _add(j2, _mul(d, best * 0.92))


def transform_joints(fingers, m, t):
    """fingers {side: {finger: [p...]}} moved by x -> m x + t (per side: (m, t) or one pair)."""
    out = {}
    for side, joints in (fingers or {}).items():
        ms, ts = (m[side], t[side]) if isinstance(m, dict) else (m, t)
        out[side] = {f: [_add(H.mvec(ms, p), ts) for p in pts] for f, pts in joints.items()}
    return out

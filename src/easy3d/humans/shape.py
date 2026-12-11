"""The blank body: a parametric human like MakeHuman's, made from a Rocketbox base and shaped by
sliders whose effects are read off the avatars.

A HUMAN wears it with ``props["body"] = "blank"``; ``props["shape"]`` holds the slider values
(missing ones are 0, the base as it is):

* ``base``: ``female`` / ``male`` / ``girl`` / ``boy`` (the Sports and Child avatars: a body in
  swimwear, the closest Rocketbox has to a blank one), or any Rocketbox avatar's name, to reshape
  that person in their clothes;
* body sliders (-1..1): weight, muscle, chest, belly, waist, hips, shoulders, neck_girth, arm_girth,
  thigh_girth, calf_girth, and the proportions leg_length, arm_length, torso_length, neck_length,
  head_size, hand_size, foot_size;
* data sliders: ``average`` (0..1: towards the average Rocketbox body of the group, clothes and all)
  and ``pc1``..``pc6`` (-3..3 standard deviations along the main ways the avatars differ,
  humans/measure.py); ``like(name)`` sets them to look like one avatar.

How it works: every vertex is read in the region cylinders of humans/measure.py (per bone it is
weighted to). The girth sliders and the data scale each region's radius over (t, angle) bins, and the
proportion sliders move and stretch the bones; vertices blend both by their skin weights, so joints
stay smooth. Height is the HUMAN's own ``height`` prop (the Rig scales the body to it).
"""

import math

from . import body as B
from . import measure as M
from ..core import humanoid as H

BASES = {"female": "Sports_Female_01", "male": "Sports_Male_01", "girl": "Female_Child_01", "boy": "Male_Child_01"}
GROUP = {"female": "female", "male": "male", "girl": "child", "boy": "child"}


def avatar_of(base):
    """The Rocketbox avatar a base is made from: one of BASES, or any avatar by name (its clothes
    and all)."""
    return BASES.get(base, base)


def group_of(base):
    """The statistics group (female / male / child) of a base."""
    if base in GROUP:
        return GROUP[base]
    from . import rocketbox
    i = rocketbox.info(base)
    return "child" if i["age"] == "child" else i["sex"]

# (key, label, section, low, high, what it does)
SLIDERS = [
    ("weight", "Weight", "Body", -1.0, 1.0, "thin to heavy: everything gets softer and rounder"),
    ("muscle", "Muscle", "Body", -1.0, 1.0, "arms, shoulders, chest, thighs and calves"),
    ("chest", "Chest", "Torso", -1.0, 1.0, "chest / bust size"),
    ("belly", "Belly", "Torso", -1.0, 1.0, "belly forward"),
    ("waist", "Waist", "Torso", -1.0, 1.0, "waist girth"),
    ("hips", "Hips", "Torso", -1.0, 1.0, "hip width and seat"),
    ("shoulders", "Shoulders", "Torso", -1.0, 1.0, "shoulder width"),
    ("torso_length", "Torso length", "Torso", -1.0, 1.0, "longer or shorter back"),
    ("neck_girth", "Neck girth", "Head", -1.0, 1.0, "neck thickness"),
    ("neck_length", "Neck length", "Head", -1.0, 1.0, "neck length"),
    ("head_size", "Head size", "Head", -1.0, 1.0, "head (and hair) size"),
    ("arm_length", "Arm length", "Arms", -1.0, 1.0, "upper arm and forearm length"),
    ("arm_girth", "Arm girth", "Arms", -1.0, 1.0, "upper arm and forearm thickness"),
    ("hand_size", "Hand size", "Arms", -1.0, 1.0, "hand size"),
    ("leg_length", "Leg length", "Legs", -1.0, 1.0, "thigh and shin length"),
    ("thigh_girth", "Thigh girth", "Legs", -1.0, 1.0, "thigh thickness"),
    ("calf_girth", "Calf girth", "Legs", -1.0, 1.0, "calf thickness"),
    ("foot_size", "Foot size", "Legs", -1.0, 1.0, "foot size"),
    ("average", "Average avatar", "Data", 0.0, 1.0, "towards the average Rocketbox body of the group (clothes included)"),
] + [(f"pc{k}", f"Variation {k}", "Data", -3.0, 3.0, "one of the main ways the Rocketbox avatars differ")
     for k in range(1, 7)]
KEYS = [s[0] for s in SLIDERS]
RANGE = {s[0]: (s[3], s[4]) for s in SLIDERS}


def clean(shape):
    """A shape dict with known keys, values clamped, base checked."""
    shape = dict(shape or {})
    from . import rocketbox
    base = shape.get("base", "female")
    out = {"base": base if base in BASES or base in rocketbox.FOLDER else "female"}
    for k in KEYS:
        if k in shape:
            lo, hi = RANGE[k]
            v = max(lo, min(hi, float(shape[k])))
            if abs(v) > 1e-6:
                out[k] = round(v, 4)
    return out


# -- the base ---------------------------------------------------------------------------------------------
class _Base:
    """A base body read once: its own vertices in every region frame it is weighted to."""

    def __init__(self, base):
        from . import rocketbox
        self.base = base
        self.name = avatar_of(base)
        self.body = rocketbox.load(self.name)
        if self.body is None:
            raise ValueError(f"The {base} base body ({self.name}) is missing")
        b = self.body
        self.k = b.height / 1.8
        self.frames = M.Frames(b.head, b.tail, self.k)
        self.landmarks = M.landmarks(self.frames, b.head)
        self.log_profile = [math.log(max(v, 0.02)) for v in M.flatten(M.profiles(b, self.frames))]
        # per vertex, per influence: (weight, region, t, angle, radius, radial unit vector) or None
        self.reads = []
        for i, v in enumerate(b.verts):
            row = []
            for k in range(B.INFLUENCES):
                w = b.weights[B.INFLUENCES * i + k]
                bone = H.BONES[b.bones[B.INFLUENCES * i + k]]
                region, mirrored = M.region_of(bone)
                if w <= 0 or region is None:
                    continue
                t, ang, r, axis = self.frames.coords(region, mirrored, v)
                if mirrored:
                    axis = (-axis[0], axis[1], axis[2])
                if r < 1e-6:
                    continue
                d = ((v[0] - axis[0]) / r, (v[1] - axis[1]) / r, (v[2] - axis[2]) / r)
                row.append((w, region, t, ang, r, d))
            self.reads.append(row)


_bases = {}


def base(name):
    b = _bases.get(name)
    from . import rocketbox
    current = rocketbox.load(avatar_of(name))
    if b is None or b.body is not current:
        b = _bases[name] = _Base(name)
    return b


# -- fields -------------------------------------------------------------------------------------------------
def _g(t, mu, sig):
    return math.exp(-0.5 * ((t - mu) / sig) ** 2)


def _procedural(shape, lm, region, t, ang):
    """Fractional radius change of the girth sliders at one (t, angle) of a region."""
    front = max(0.0, math.cos(ang)) ** 2
    back = max(0.0, -math.cos(ang)) ** 2
    side = math.sin(ang) ** 2
    weight = shape.get("weight", 0.0)
    weight = weight if weight > 0 else 0.7 * weight   # thin goes less far than heavy
    s = (lambda key, default=0.0: weight if key == "weight" else shape.get(key, default))
    d = 0.0
    if region == "torso":
        hips, waist, chest, neck = lm["hips"], lm["waist"], lm["chest"], lm["neck"]
        shoulder = chest + 0.6 * (neck - chest)
        neckish = _g(t, neck, 0.05)
        d += s("weight", 0) * ((0.20 + 0.28 * front * _g(t, 0.5 * (waist + hips), 0.14)) * (1 - 0.6 * neckish))
        d += s("muscle", 0) * (0.10 * _g(t, chest, 0.10) * (front + side) + 0.10 * side * _g(t, shoulder, 0.07)
                               - 0.05 * _g(t, waist, 0.08) + 0.12 * neckish)
        d += s("chest", 0) * 0.45 * front * _g(t, chest, 0.075)
        d += s("belly", 0) * 0.32 * front * _g(t, 0.5 * (waist + hips), 0.12)
        d += s("waist", 0) * 0.18 * _g(t, waist, 0.09)
        d += s("hips", 0) * 0.22 * _g(t, hips, 0.10) * (side + back + 0.3 * front)
        d += s("shoulders", 0) * 0.12 * side * _g(t, shoulder, 0.07)
        d += s("neck_girth", 0) * 0.28 * neckish
    elif region == "head":
        d += s("weight", 0) * 0.05 * _g(t, 0.25, 0.2) * (front + side)
    elif region == "upper_arm":
        d += s("weight", 0) * 0.22 + s("muscle", 0) * 0.22 * _g(t, 0.45, 0.3) + s("arm_girth", 0) * 0.25
    elif region == "forearm":
        d += s("weight", 0) * 0.12 + s("muscle", 0) * 0.14 * _g(t, 0.3, 0.3) + s("arm_girth", 0) * 0.20
    elif region == "thigh":
        d += (s("weight", 0) * 0.22 * (1 - 0.4 * max(0.0, t)) + s("muscle", 0) * 0.13
              + s("thigh_girth", 0) * 0.25 * (1 - 0.3 * max(0.0, t)) + s("hips", 0) * 0.08 * _g(t, 0.05, 0.2))
    elif region == "shin":
        d += (s("weight", 0) * 0.12 + s("muscle", 0) * (0.05 + 0.16 * back * _g(t, 0.3, 0.2))
              + s("calf_girth", 0) * 0.25 * _g(t, 0.35, 0.25))
    return d


def _data_log(shape, b):
    """Per profile bin: the log radius change of the data sliders (None when they are all 0)."""
    avg = shape.get("average", 0.0)
    pcs = [shape.get(f"pc{k}", 0.0) for k in range(1, 7)]
    if not avg and not any(pcs):
        return None
    st = M.stats()
    group = st and st["groups"].get(group_of(b.base))
    if not group:
        return None
    out = [avg * (m - own) for m, own in zip(group["mean_log_profile"], b.log_profile)]
    for c, comp in zip(pcs, group["components"]):
        if c:
            sd = comp["sd"]
            out = [o + c * sd * x for o, x in zip(out, comp["vector"])]
    return out


def ratio_grids(shape, b):
    """{region: grid of radius factors} for a shape on a base."""
    data = _data_log(shape, b)
    data_grids = M.unflatten(data) if data is not None else None
    grids = {}
    for region, (nt, na, t0, t1) in M.REGIONS.items():
        grid = []
        for i in range(nt):
            t = t0 + (i + 0.5) / nt * (t1 - t0)
            row = []
            for j in range(na):
                ang = (j + 0.5) / na * 2 * math.pi
                f = 1.0 + _procedural(shape, b.landmarks, region, t, ang)
                if data_grids is not None:
                    f *= math.exp(max(-1.5, min(1.5, data_grids[region][i][j])))
                row.append(max(0.35, f))
            grid.append(row)
        grids[region] = grid
    return grids


# -- proportions --------------------------------------------------------------------------------------------
def _bone_changes(shape, k):
    """Per bone: (axial stretch, uniform scale, head offset) from the proportion sliders."""
    s = shape.get
    axial = [1.0] * len(H.BONES)
    uniform = [1.0] * len(H.BONES)
    offset = [(0.0, 0.0, 0.0)] * len(H.BONES)
    for name, i in H.INDEX.items():
        base, _, side = name.partition(".")
        sign = 1.0 if side == "L" else -1.0
        if base in ("thigh", "shin"):
            axial[i] = 1.0 + 0.15 * s("leg_length", 0)
        elif base in ("upper_arm", "forearm"):
            axial[i] = 1.0 + 0.15 * s("arm_length", 0)
        elif base in ("spine", "chest"):
            axial[i] = 1.0 + 0.12 * s("torso_length", 0)
        elif base == "neck":
            axial[i] = 1.0 + 0.45 * s("neck_length", 0)
        elif base == "head":
            uniform[i] = 1.0 + 0.15 * s("head_size", 0)
        elif base == "hand":
            uniform[i] = 1.0 + 0.15 * s("hand_size", 0)
        elif base == "foot":
            uniform[i] = 1.0 + 0.15 * s("foot_size", 0)
        if base == "upper_arm":
            offset[i] = (sign * k * (0.035 * s("shoulders", 0) + 0.012 * s("muscle", 0)), 0.0, 0.0)
        elif base == "thigh":
            offset[i] = (sign * k * (0.02 * s("hips", 0) + 0.008 * s("weight", 0)), 0.0, 0.0)
    return axial, uniform, offset


def _bone_transforms(body, shape, k):
    """Per bone (3x3, translation): rest point x -> new rest point."""
    axial, uniform, offset = _bone_changes(shape, k)
    mats, trans = [], []
    for b in range(len(H.BONES)):
        h, e = body.head[b], body.tail[b]
        a = H._norm(H._sub(e, h))
        la, u = axial[b], uniform[b]
        S = tuple(tuple(u * ((1.0 if r == c else 0.0) + (la - 1.0) * a[r] * a[c]) for c in range(3)) for r in range(3))
        p = H.PARENT[b]
        new_head = h if p < 0 else H._add(H.mvec(mats[p], h), trans[p])
        new_head = H._add(new_head, offset[b])
        mats.append(S)
        trans.append(H._sub(new_head, H.mvec(S, h)))
    return mats, trans


# -- building -----------------------------------------------------------------------------------------------
def build(shape):
    """A Body for a shape dict (cached for the last few)."""
    shape = clean(shape)
    key = repr(sorted(shape.items()))
    hit = _built.get(key)
    b = base(shape["base"])
    if hit is not None and hit[0] is b:
        return hit[1]
    src = b.body
    grids = ratio_grids(shape, b)
    verts = []
    for v, reads in zip(src.verts, b.reads):
        x, y, z = v
        for w, region, t, ang, r, d in reads:
            f = M.sample(grids[region], region, t, ang) - 1.0
            if f:
                g = w * r * f
                x, y, z = x + g * d[0], y + g * d[1], z + g * d[2]
        verts.append((x, y, z))
    mats, trans = _bone_transforms(src, shape, b.k)
    out = []
    for i, v in enumerate(verts):
        x = y = z = 0.0
        for k in range(B.INFLUENCES):
            w = src.weights[B.INFLUENCES * i + k]
            if w <= 0:
                continue
            bi = src.bones[B.INFLUENCES * i + k]
            q = H._add(H.mvec(mats[bi], v), trans[bi])
            x, y, z = x + w * q[0], y + w * q[1], z + w * q[2]
        out.append((x, y, z))
    body = B.Body("blank")
    body.version = key
    body.verts = out
    body.faces, body.uvs, body.face_slot, body.slots = src.faces, src.uvs, src.face_slot, src.slots
    body.bones, body.weights = src.bones, src.weights
    body.head = [H._add(H.mvec(mats[i], src.head[i]), trans[i]) for i in range(len(H.BONES))]
    body.tail = [H._add(H.mvec(mats[i], src.tail[i]), trans[i]) for i in range(len(H.BONES))]
    if src.fingers:
        from ..core import hands
        hb = {s: H.INDEX[f"hand.{s}"] for s in src.fingers}
        body.fingers = hands.transform_joints(src.fingers, {s: mats[b] for s, b in hb.items()},
                                              {s: trans[b] for s, b in hb.items()})
        body.finger_code, body.finger_depth = src.finger_code, src.finger_depth
    body.sex = src.sex
    body.source = src.name
    body.age = src.age
    B._ground(body)
    if len(_built) > 12:
        _built.clear()
    _built[key] = (b, body)
    return body


_built = {}


def natural_height(shape):
    """The shaped base's own height in metres (before the HUMAN's height scales it)."""
    return build(shape).height


def like(name, shape=None):
    """Shape values that make the blank body look like a Rocketbox avatar (its group's base, the
    average and the avatar's coordinates on the main variations)."""
    st = M.stats()
    a = st and st["avatars"].get(name)
    if not a:
        raise ValueError(f"No statistics for {name} (measure.build_stats measures the avatars)")
    out = {k: v for k, v in clean(shape).items() if k not in ("average",) and not k.startswith("pc")}
    out["base"] = {"female": "female", "male": "male"}.get(a["group"], out.get("base", "female"))
    if a["group"] == "child":
        out["base"] = "girl" if "Female" in name else "boy"
    out["average"] = 1.0
    for k, c in enumerate(a.get("coords", [])[:6], 1):
        out[f"pc{k}"] = c
    return clean(out)


def closest(shape, limit=3):
    """The avatars whose measurements are nearest the shape's (scaled by the group's spread):
    [(name, distance)]."""
    st = M.stats()
    if not st:
        return []
    shape = clean(shape)
    body = build(shape)
    mine = M.measurements(body)
    group = group_of(shape["base"])
    spread = st["groups"][group]["measurements"]
    out = []
    for n, a in st["avatars"].items():
        if a["group"] != group:
            continue
        d = 0.0
        for k in ("chest", "waist", "hips", "neck", "upper_arm", "thigh", "calf"):
            sd = max(spread[k]["sd"], 1.0)
            d += ((mine[k] - a["measurements"][k]) / sd) ** 2
        out.append((n, round(math.sqrt(d), 3)))
    return sorted(out, key=lambda x: x[1])[:limit]


def _source(key, props):
    if key != "blank" and not key.startswith("blank:"):
        return None
    shape = dict(props.get("shape") or {})
    if key.startswith("blank:") and "base" not in shape:
        shape["base"] = key.split(":", 1)[1]
    try:
        return build(shape)
    except ValueError:
        return None


B.register(_source)

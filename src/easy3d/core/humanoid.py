"""Parametric human: skeleton, auto-rigged mannequin skin, poses.

A HUMAN object (props ``height`` in metres and ``build``, the width factor) gets a skeleton of 17
bones built to its proportions and a smooth mannequin skin weighted to it automatically (each
vertex follows its own bone, blending into the next bone over a joint-sized band, so elbows and
knees bend smoothly). The rest pose stands on Z = 0 facing -Y with the character's left at +X.

Poses: every bone's rest orientation is the object's own axes, so a bone rotation (Euler XYZ
degrees, R = Rz Ry Rx) turns it about the object's X / Y / Z axes as they are at rest, around the
bone's head (its joint): ``pose["thigh.L"] = (-40, 0, 0)`` swings the left leg forward. Rotations
chain down the hierarchy (the shin follows the thigh). Pose values live in ``props["pose"]`` and
are keyable as ``pose.<bone>`` channels (core/anim.py).

On top of the keyed pose an object can play a motion-capture clip (core/mocap.py, props
``mocap``...): the clip gives every bone's rotation and the root's motion, the keyed pose is added
after it, and ``mocap_weight`` (0..1, keyable) fades the clip in and out. A ragdoll (sim/ragdoll.py)
overrides the whole pose with its simulated bones while it is active.

All of this is evaluated in ``bone_transforms`` (object space, one rotation + translation per
bone) and drawn by ``display_parts`` (models.py), which skins the cached rest mesh with numpy.
"""

import math

from . import meshkit as mk
from .mathutils import Vec3

# -- the skeleton -----------------------------------------------------------------------------------
# (name, parent, head, tail) for a 1.8 m, build 1.0 human; x and y scale with build, all with height.
_REST = [
    ("pelvis", None, (0.0, 0.0, 0.93), (0.0, 0.0, 1.05)),
    ("spine", "pelvis", (0.0, 0.0, 1.05), (0.0, 0.0, 1.25)),
    ("chest", "spine", (0.0, 0.0, 1.25), (0.0, 0.0, 1.49)),
    ("neck", "chest", (0.0, 0.0, 1.49), (0.0, 0.005, 1.58)),
    ("head", "neck", (0.0, 0.005, 1.58), (0.0, -0.01, 1.80)),
]
for _s, _x in (("L", 1.0), ("R", -1.0)):
    _REST += [
        (f"upper_arm.{_s}", "chest", (0.20 * _x, 0.0, 1.44), (0.27 * _x, 0.01, 1.15)),
        (f"forearm.{_s}", f"upper_arm.{_s}", (0.27 * _x, 0.01, 1.15), (0.30 * _x, -0.02, 0.88)),
        (f"hand.{_s}", f"forearm.{_s}", (0.30 * _x, -0.02, 0.88), (0.305 * _x, -0.02, 0.77)),
        (f"thigh.{_s}", "pelvis", (0.095 * _x, 0.0, 0.90), (0.105 * _x, -0.01, 0.49)),
        (f"shin.{_s}", f"thigh.{_s}", (0.105 * _x, -0.01, 0.49), (0.11 * _x, 0.01, 0.085)),
        (f"foot.{_s}", f"shin.{_s}", (0.11 * _x, 0.01, 0.085), (0.11 * _x, -0.16, 0.02)),
    ]

BONES = [b[0] for b in _REST]
INDEX = {name: i for i, name in enumerate(BONES)}
PARENT = [INDEX[b[1]] if b[1] else -1 for b in _REST]
CHILDREN = [[j for j, p in enumerate(PARENT) if p == i] for i in range(len(BONES))]
# Joints whose skin blends smoothly across (a chain continues through them). Arms and legs do not
# pull the torso's surface along (raising an arm would drag the ribs); only their own skin leans
# on the torso near the joint.
_CHAIN = {"spine", "chest", "neck", "head", "forearm.L", "forearm.R", "hand.L", "hand.R", "shin.L", "shin.R",
          "foot.L", "foot.R"}
# Joint blend band (metres at 1.8 m): how far either side of a joint the skin shares its two bones.
_BAND = {"spine": 0.06, "chest": 0.07, "neck": 0.035, "head": 0.035, "upper_arm": 0.06, "forearm": 0.05,
         "hand": 0.03, "thigh": 0.08, "shin": 0.065, "foot": 0.04}
INFLUENCES = 3
# Functions (obj, part index, SkinPart, posed flat xyz, R, t) that change the skinned vertices in
# place before they are shown (sim/muscle.py: jiggle and bulges).
SKIN_HOOKS = []
# Functions obj -> hashable: what else the hooks read (the shown mesh is re-skinned when it changes)
SKIN_KEYS = []
# Facial shape names a HUMAN's face.<name> channels may use (humans/face.py fills it)
FACE_NAMES = []


def _band(name):
    return _BAND.get(name.split(".")[0], 0.05)


def side_mirror(name):
    """The same bone on the other side (or itself)."""
    if name.endswith(".L"):
        return name[:-2] + ".R"
    if name.endswith(".R"):
        return name[:-2] + ".L"
    return name


# -- small 3x3 / quaternion helpers (row-major nested tuples; quaternions x, y, z, w) ----------------
IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def mmul(a, b):
    return tuple(tuple(a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j] for j in range(3)) for i in range(3))


def mvec(m, v):
    return (m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
            m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
            m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2])


def transpose(m):
    return tuple(tuple(m[j][i] for j in range(3)) for i in range(3))


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    n = math.sqrt(_dot(a, a))
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 0.0)


def euler_matrix(rx, ry, rz):
    """Euler XYZ degrees -> 3x3 (R = Rz Ry Rx, as Mat4.rotation_euler)."""
    a, b, c = (math.radians(float(t)) for t in (rx, ry, rz))
    ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
    return ((cb * cc, sa * sb * cc - ca * sc, ca * sb * cc + sa * sc),
            (cb * sc, sa * sb * sc + ca * cc, ca * sb * sc - sa * cc),
            (-sb, sa * cb, ca * cb))


def matrix_euler(m):
    """3x3 -> Euler XYZ degrees (inverse of euler_matrix)."""
    sy = max(-1.0, min(1.0, -m[2][0]))
    ry = math.asin(sy)
    if abs(sy) < 0.999999:
        rx, rz = math.atan2(m[2][1], m[2][2]), math.atan2(m[1][0], m[0][0])
    else:
        rx, rz = 0.0, math.atan2(-m[0][1], m[1][1])
    return (math.degrees(rx), math.degrees(ry), math.degrees(rz))


def quat_matrix(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


def matrix_quat(m):
    t = m[0][0] + m[1][1] + m[2][2]
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        q = ((m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s, 0.25 * s)
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2
        q = (0.25 * s, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s, (m[2][1] - m[1][2]) / s)
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2
        q = ((m[0][1] + m[1][0]) / s, 0.25 * s, (m[1][2] + m[2][1]) / s, (m[0][2] - m[2][0]) / s)
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2
        q = ((m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, 0.25 * s, (m[1][0] - m[0][1]) / s)
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    q = tuple(c / n for c in q)
    return q if q[3] >= 0 else tuple(-c for c in q)


def slerp(a, b, t):
    d = sum(x * y for x, y in zip(a, b))
    if d < 0:
        b, d = tuple(-x for x in b), -d
    if d > 0.9995:
        q = tuple(x + (y - x) * t for x, y in zip(a, b))
    else:
        th = math.acos(min(1.0, d))
        s = math.sin(th)
        wa, wb = math.sin((1 - t) * th) / s, math.sin(t * th) / s
        q = tuple(wa * x + wb * y for x, y in zip(a, b))
    n = math.sqrt(sum(x * x for x in q)) or 1.0
    return tuple(x / n for x in q)


def align(a, b):
    """Smallest rotation (3x3) taking direction a onto direction b."""
    a, b = _norm(a), _norm(b)
    v = _cross(a, b)
    c = _dot(a, b)
    if c < -0.999999:   # opposite: half a turn about any perpendicular
        p = _cross(a, (1.0, 0.0, 0.0))
        if _dot(p, p) < 1e-12:
            p = _cross(a, (0.0, 1.0, 0.0))
        p = _norm(p)
        return tuple(tuple(2.0 * p[i] * p[j] - (1.0 if i == j else 0.0) for j in range(3)) for i in range(3))
    vx = ((0.0, -v[2], v[1]), (v[2], 0.0, -v[0]), (-v[1], v[0], 0.0))
    vx2 = mmul(vx, vx)
    f = 1.0 / (1.0 + c)
    return tuple(tuple((1.0 if i == j else 0.0) + vx[i][j] + vx2[i][j] * f for j in range(3)) for i in range(3))


# -- the rig ------------------------------------------------------------------------------------------
class Rig:
    """Rest skeleton and auto-weighted skin for one (height, build), or a real body's (humans/):
    its own joints and skinned mesh, scaled to the height."""

    def __init__(self, height=1.8, build=1.0, body=None):
        self.height, self.build = float(height), float(build)
        k, w = self.height / 1.8, self.build
        self.k, self.w = k, w
        self.body = body
        if body is not None:
            s = self.height / max(body.height, 1e-6)

            def sc(p):
                return (p[0] * s * w, p[1] * s * w, p[2] * s)

            self.head = [sc(p) for p in body.head]
            self.tail = [sc(p) for p in body.tail]
            self.finger_joints = {side: {f: [sc(p) for p in pts] for f, pts in joints.items()}
                                  for side, joints in (getattr(body, "fingers", None) or {}).items()}
            self.parts = _body_parts(self, body, sc)
            return

        def sc(p):
            return (p[0] * k * w, p[1] * k * w, p[2] * k)

        self.head = [sc(b[2]) for b in _REST]
        self.tail = [sc(b[3]) for b in _REST]
        self.finger_joints = {}
        self.parts = _skin_parts(self)

    def direction(self, i):
        return _norm(_sub(self.tail[i], self.head[i]))

    def length(self, bone):
        i = INDEX[bone] if isinstance(bone, str) else bone
        d = _sub(self.tail[i], self.head[i])
        return math.sqrt(_dot(d, d))

    def leg_length(self):
        return self.length("thigh.L") + self.length("shin.L")


_rigs = {}     # (height, build, body key) -> Rig, least recently used first
RIG_CACHE = 160   # crowds: an agent's rig is its height and body
# Where real bodies come from (humans/): functions (props["body"], props) -> humans.body.Body or None
BODIES = []


def body_for(name, props=None):
    """The Body a HUMAN's props["body"] names, or None (the mannequin)."""
    if not name:
        return None
    for source in BODIES:
        b = source(str(name), props or {})
        if b is not None:
            return b
    return None


def rig(height=1.8, build=1.0, body=None):
    key = (round(float(height), 5), round(float(build), 5), body.key if body is not None else None)
    r = _rigs.pop(key, None)
    if r is None or (body is not None and r.body is not body):
        while len(_rigs) >= RIG_CACHE:
            _rigs.pop(next(iter(_rigs)))
        r = Rig(key[0], key[1], body)
    _rigs[key] = r   # (re)inserted last: the most recently used
    return r


def rig_of(obj):
    body = body_for(obj.props.get("body"), obj.props) if obj.props.get("body") else None
    return rig(float(obj.props.get("height", 1.8)), float(obj.props.get("build", 1.0)), body)


# -- the skin -----------------------------------------------------------------------------------------
class SkinPart:
    """One material's mesh with INFLUENCES bone influences per vertex (flat lists)."""

    def __init__(self, name, look, verts, faces, bones, weights, smooth):
        self.name, self.look, self.smooth = name, look, smooth
        self.rest = [c for v in verts for c in v]
        self.count = len(verts)
        self.faces = faces
        self.bones = bones
        self.weights = weights
        self.correctives = None   # set by _correctives
        self.uvs = None           # per face corner UVs (a real body's)
        self.source = None        # a real body's vertex index per vertex (facial shapes use it)
        self.finger_code = None   # per vertex: side * 5 + finger, or -1 (core/hands.py)
        self.finger_depth = None  # per vertex: how far along its finger (joint k at k)


def _correctives(r, sp):
    """Per vertex: the parent / child pair it blends between, how far into the blend it is, the
    joint (child's rest head, moved by the child) and the child's rest direction."""
    pair, amount, pivot, pivot_bone, axis = [], [], [], [], []
    for i in range(sp.count):
        infl = {}
        for k in range(INFLUENCES):
            w = sp.weights[INFLUENCES * i + k]
            if w > 0:
                b = sp.bones[INFLUENCES * i + k]
                infl[b] = infl.get(b, 0.0) + w
        best = sorted(infl.items(), key=lambda kv: -kv[1])[:2]
        a = b = -1
        amt = 0.0
        if len(best) == 2:
            (x, wx), (y, wy) = best
            if PARENT[y] == x:
                a, b = x, y
            elif PARENT[x] == y:
                a, b = y, x
            if a >= 0:
                amt = min(1.0, 4.0 * wx * wy / max((wx + wy) ** 2, 1e-12))
        if a < 0:
            pair += [-1, -1]
            amount.append(0.0)
            pivot += [0.0, 0.0, 0.0]
            pivot_bone.append(-1)
            axis += [0.0, 0.0, 1.0]
            continue
        pair += [a, b]
        amount.append(amt)
        pivot += list(r.head[b])
        pivot_bone.append(b)
        axis += list(r.direction(b))
    return pair, amount, pivot, pivot_bone, axis


def _skin_parts(r):
    """Mannequin shapes for each bone (the look of models.human), weighted to the rig."""
    from . import hands
    k, w = r.k, r.w

    def P(x, y, z):
        return (x * k * w, y * k * w, z * k)

    body, joints = [], []   # (shape, transform, owner): owner is a bone or "torso"

    def limb(a, b, r0, r1, owner):
        xf, ln = mk.along(a, b)
        body.append((_limb_shape(r0, r1, ln), xf, owner))

    torso = mk.lathe([(0.0, 0.0), (0.150, 0.0), (0.160, 0.05), (0.165, 0.08), (0.158, 0.14), (0.150, 0.20),
                      (0.140, 0.25), (0.135, 0.28), (0.145, 0.33), (0.165, 0.40), (0.182, 0.45), (0.190, 0.48),
                      (0.180, 0.53), (0.130, 0.565), (0.090, 0.58), (0.0, 0.585)], 24)
    body.append((torso, mk.xform(t=P(0, 0, 0.92), s=(k * w, 0.62 * k * w, k)), "torso"))
    pelvis = mk.lathe([(0.0, -0.10), (0.125, -0.085), (0.165, 0.0), (0.155, 0.06), (0.0, 0.065)], 24)
    body.append((pelvis, mk.xform(t=P(0, 0, 0.93), s=(k * w, 0.7 * k * w, k)), "pelvis"))
    limb(P(0, 0, 1.47), P(0, 0.005, 1.60), 0.055 * k, 0.05 * k, "neck")
    body.append((mk.sphere(0.105, 28, 16), mk.xform(t=P(0, -0.01, 1.68), s=(0.86 * k, 0.98 * k, 1.12 * k)), "head"))
    body.append((mk.capsule(0.018, 0.03, 10, 3), mk.xform(t=P(0, -0.09, 1.665), r=(90, 0, 0), s=(k, k, k)), "head"))
    for s, x in (("L", 1), ("R", -1)):
        sh, el, wr = P(0.20 * x, 0, 1.44), P(0.27 * x, 0.01, 1.15), P(0.30 * x, -0.02, 0.88)
        limb(sh, el, 0.050 * k, 0.042 * k, f"upper_arm.{s}")
        limb(el, wr, 0.041 * k, 0.032 * k, f"forearm.{s}")
        joints.append((mk.sphere(0.058 * k, 16, 10), mk.xform(t=sh), f"upper_arm.{s}"))
        r.finger_joints[s] = hands.mannequin_joints(x, P)
        for shape, xf, finger, depth in hands.mannequin_shapes(x, P, k, mk):
            tag = (hands.SIDES.index(s) * 5 + hands.FINGERS.index(finger), depth) if finger else None
            body.append((shape, xf, f"hand.{s}", tag))
        hip, kn, an = P(0.095 * x, 0, 0.90), P(0.105 * x, -0.01, 0.49), P(0.11 * x, 0.01, 0.085)
        limb(hip, kn, 0.075 * k, 0.055 * k, f"thigh.{s}")
        limb(kn, an, 0.053 * k, 0.038 * k, f"shin.{s}")
        foot = mk.extrude(mk.chamfer([(-0.05, 0.0), (0.20, 0.0), (0.21, 0.04), (0.10, 0.075), (-0.05, 0.08)],
                                     0.018), 0.09)
        body.append((foot, mk.xform(t=P(0.11 * x, 0.05, 0.0), r=(0, 0, -90), s=(k, k, k)), f"foot.{s}"))
    from .models import JOINT, SKIN
    out = []
    for name, shapes, look in (("Body", body, SKIN), ("Joints", joints, JOINT)):
        b = mk.Builder()
        owners, codes, depths = [], [], []
        for shape, xf, owner, *tag in shapes:
            before = len(b.verts)
            b.add(shape, xf)
            n = len(b.verts) - before
            owners += [owner] * n
            tag = tag[0] if tag else None
            codes += [tag[0] if tag else -1] * n
            depths += [tag[1] if tag else 0.0] * n
        verts = [tuple(v) for v in b.verts]
        bones, weights = _weights(r, verts, owners)
        sp = SkinPart(name, look, verts, b.faces, bones, weights, 60.0)
        if any(c >= 0 for c in codes):
            sp.finger_code, sp.finger_depth = codes, depths
        sp.correctives = _correctives(r, sp)
        out.append(sp)
    return out


def _body_parts(r, body, sc):
    """One SkinPart per material slot of a real body (humans/body.py), scaled by `sc`."""
    from ..humans import materials
    out = []
    fcode, fdepth = getattr(body, "finger_code", None), getattr(body, "finger_depth", None)
    for slot_index, slot in enumerate(body.slots):
        look = materials.look(body, slot)
        if look is None:
            continue   # e.g. hair cards without their cut-out texture
        remap, verts, bones, weights, faces, uvs, source = {}, [], [], [], [], [], []
        for fi, f in enumerate(body.faces):
            if body.face_slot[fi] != slot_index:
                continue
            nf = []
            for v in f:
                j = remap.get(v)
                if j is None:
                    j = remap[v] = len(verts)
                    verts.append(sc(body.verts[v]))
                    source.append(v)
                    bones += body.bones[INFLUENCES * v:INFLUENCES * v + INFLUENCES]
                    weights += body.weights[INFLUENCES * v:INFLUENCES * v + INFLUENCES]
                nf.append(j)
            faces.append(tuple(nf))
            if body.uvs:
                uvs.append(body.uvs[fi])
        if not faces:
            continue
        sp = SkinPart(slot["name"], look, verts, faces, bones, weights, 75.0)
        sp.uvs = uvs if len(uvs) == len(faces) else None
        sp.source = source
        if fcode and len(fcode) == len(body.verts):
            codes = [fcode[v] for v in source]
            if any(c >= 0 for c in codes):
                sp.finger_code, sp.finger_depth = codes, [fdepth[v] for v in source]
        sp.correctives = _correctives(r, sp)
        out.append(sp)
    return out


def _limb_shape(r0, r1, length, segments=18, cap=6, rings=10):
    """A tapered capsule along +Z (hemisphere centres at 0 and length) with rings along its length,
    so it bends smoothly at the joints and muscles can bulge mid-limb."""
    prof = []
    for i in range(cap + 1):   # bottom hemisphere, pole first
        a = -math.pi / 2 + (math.pi / 2) * i / cap
        prof.append((r0 * math.cos(a), r0 * math.sin(a)))
    for j in range(1, rings):
        u = j / rings
        prof.append((r0 + (r1 - r0) * u, length * u))
    for i in range(cap + 1):   # top hemisphere, pole last
        a = (math.pi / 2) * i / cap
        prof.append((r1 * math.cos(a), length + r1 * math.sin(a)))
    prof[0] = (0.0, -r0)
    prof[-1] = (0.0, length + r1)
    return mk.lathe(prof, segments)


def _smooth01(t):
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    return t * t * (3.0 - 2.0 * t)


def _weights(r, verts, owners):
    """INFLUENCES per vertex: its own bone, the parent across the joint at its head and the chain
    child across the joint at its tail, sharing half at the joint and fading out over the joint's
    band. The torso picks pelvis / spine / chest by height first."""
    z_spine, z_chest = r.head[INDEX["spine"]][2], r.head[INDEX["chest"]][2]
    bones, weights = [], []
    for v, owner in zip(verts, owners):
        if owner == "torso":
            b = INDEX["pelvis"] if v[2] < z_spine else INDEX["spine"] if v[2] < z_chest else INDEX["chest"]
        else:
            b = INDEX[owner]
        name = BONES[b]
        p = PARENT[b]
        wp = 0.0
        if p >= 0:
            band = _band(name) * r.k
            s = _dot(_sub(v, r.head[b]), r.direction(b))
            if name in _CHAIN and s < 0:
                wp = 0.5 + 0.5 * _smooth01(-s / band)
            else:
                wp = 0.5 * _smooth01(1.0 - s / band)
        wc, c_best = 0.0, b
        for c in CHILDREN[b]:
            if BONES[c] not in _CHAIN:
                continue
            band = _band(BONES[c]) * r.k
            off = _sub(v, r.head[c])
            if _dot(off, off) > (4.0 * band) ** 2:
                continue
            s = _dot(off, r.direction(c))
            wcc = 0.5 + 0.5 * _smooth01(s / band) if s > 0 else 0.5 * _smooth01(1.0 + s / band)
            if wcc > wc:
                wc, c_best = wcc, c
        wown = max(0.0, 1.0 - wp - wc)
        total = max(wown + wp + wc, 1e-9)
        bones += [b, max(p, 0), c_best]
        weights += [wown / total, wp / total, wc / total]
    return bones, weights


# -- poses --------------------------------------------------------------------------------------------
def keyed_locals(obj, frame=None):
    """Local rotation per bone from props["pose"] (identity where unposed); with a frame, keyed
    pose.<bone> channels are read at that frame instead."""
    out = [IDENTITY] * len(BONES)
    pose = dict(obj.props.get("pose") or {})
    if frame is not None:
        from . import anim
        for path in anim.curves(obj):
            if path.startswith("pose.") and path[5:] in INDEX:
                v = anim.evaluate_path(obj, path, frame)
                if v is not None:
                    pose[path[5:]] = v
    for name, e in pose.items():
        i = INDEX.get(name)
        if i is not None:
            out[i] = euler_matrix(*e)
    return out


def forward(r, local, root=(0.0, 0.0, 0.0)):
    """Object-space rotation and translation per bone from local rotations: a point x of bone b at
    rest goes to R[b] x + t[b]."""
    R, t = [], []
    for b in range(len(BONES)):
        p = PARENT[b]
        if p < 0:
            Rb = local[b]
            pivot = _add(r.head[b], root)
        else:
            Rb = mmul(R[p], local[b])
            pivot = _add(mvec(R[p], r.head[b]), t[p])
        R.append(Rb)
        t.append(_sub(pivot, mvec(Rb, r.head[b])))
    return R, t


def to_locals(R):
    """Local rotations from object-space ones (inverse of forward's chaining)."""
    return [R[b] if PARENT[b] < 0 else mmul(transpose(R[PARENT[b]]), R[b]) for b in range(len(BONES))]


def bone_transforms(obj, frame=None):
    """Object-space (R, t) per bone: the ragdoll's while it drives the body, else the mocap clip
    (if any) with the keyed pose on top. With a frame, the animation at that frame (the ragdoll
    and the crowd read ahead and behind without changing the object)."""
    if frame is None:
        rag = getattr(obj, "_ragdoll_pose", None)
        if rag is not None:
            return rag
    r = rig_of(obj)
    local = keyed_locals(obj, frame)
    root = (0.0, 0.0, 0.0)
    if obj.props.get("mocap"):
        from . import mocap
        sample = mocap.sample(obj, r, getattr(obj, "_frame", None) if frame is None else frame)
        if sample is not None:
            m_quats, m_root = sample
            weight = max(0.0, min(1.0, float(obj.props.get("mocap_weight", 1.0))))
            if weight < 1.0:
                m_quats = [slerp((0.0, 0.0, 0.0, 1.0), q, weight) for q in m_quats]
                m_root = tuple(c * weight for c in m_root)
            local = [mmul(quat_matrix(q), l) for q, l in zip(m_quats, local)]
            root = m_root
    else:
        g = gait_at(obj, getattr(obj, "_frame", None) if frame is None else frame)
        if g is not None:
            g_pose, root = g
            for name, e in g_pose.items():
                i = INDEX[name]
                local[i] = mmul(euler_matrix(*e), local[i])
    return forward(r, local, root)


# Procedural gaits (sim/crowd.py: crowd agents and the Locomotion simulation): functions
# (obj, frame) -> ({bone: euler degrees}, root offset) or None, tried in order.
GAIT_SOURCES = []


def gait_at(obj, frame):
    for source in GAIT_SOURCES:
        g = source(obj, frame)
        if g is not None:
            return g
    return None


def joints(obj, frame=None):
    """Object-space head and tail per bone in the current pose: {bone: (head, tail)}."""
    r = rig_of(obj)
    R, t = bone_transforms(obj, frame)
    return {name: (_add(mvec(R[i], r.head[i]), t[i]), _add(mvec(R[i], r.tail[i]), t[i]))
            for i, name in enumerate(BONES)}


def _mats(R, t):
    out = []
    for m, v in zip(R, t):
        out += [m[0][0], m[0][1], m[0][2], v[0], m[1][0], m[1][1], m[1][2], v[1], m[2][0], m[2][1], m[2][2], v[2]]
    return out


def skin(part, R, t, corrective=0.7):
    """Posed flat xyz of a part's vertices: linear blend skinning, then joint correctives (bent
    elbows and knees keep their thickness; native when available)."""
    from .native import core
    mats = _mats(R, t)
    native = core is not None and hasattr(core, "skin")
    out = core.skin(part.rest, part.bones, part.weights, INFLUENCES, mats) if native else _skin_py(part, mats)
    if corrective > 0 and part.correctives is not None:
        if native and hasattr(core, "preserve_volume"):
            out = core.preserve_volume(out, *part.correctives, mats, corrective)
        else:
            _preserve_py(out, part.correctives, R, t, corrective)
    return out


def _preserve_py(posed, corr, R, t, strength):
    pair, amount, pivot, pivot_bone, axis = corr
    for i in range(len(amount)):
        a, b = pair[2 * i], pair[2 * i + 1]
        amt = amount[i] * strength
        if a < 0 or amt <= 0:
            continue
        Ra, Rb = R[a], R[b]
        tr = sum(Ra[r][k] * Rb[r][k] for r in range(3) for k in range(3))
        cos_bend = max(-1.0, min(1.0, (tr - 1.0) * 0.5))
        half = math.sqrt(max(0.0, (1.0 + cos_bend) * 0.5))
        if half > 0.9999:
            continue
        grow = 1.0 + amt * (1.0 / max(half, 0.62) - 1.0)
        p = pivot_bone[i]
        pp = _add(mvec(R[p], pivot[3 * i:3 * i + 3]), t[p])
        ax = axis[3 * i:3 * i + 3]
        d = _norm(_add(mvec(Ra, ax), mvec(Rb, ax)))
        if d == (0.0, 0.0, 0.0):
            continue
        off = (posed[3 * i] - pp[0], posed[3 * i + 1] - pp[1], posed[3 * i + 2] - pp[2])
        along = _dot(off, d)
        for k in range(3):
            posed[3 * i + k] = pp[k] + along * d[k] + (off[k] - along * d[k]) * grow


def _skin_py(part, mats):
    out = []
    rest, bones, weights = part.rest, part.bones, part.weights
    for i in range(part.count):
        x, y, z = rest[3 * i], rest[3 * i + 1], rest[3 * i + 2]
        ox = oy = oz = 0.0
        for k in range(INFLUENCES):
            w = weights[INFLUENCES * i + k]
            if w <= 0:
                continue
            m = mats[12 * bones[INFLUENCES * i + k]:]
            ox += w * (m[0] * x + m[1] * y + m[2] * z + m[3])
            oy += w * (m[4] * x + m[5] * y + m[6] * z + m[7])
            oz += w * (m[8] * x + m[9] * y + m[10] * z + m[11])
        out += [ox, oy, oz]
    return out


def display_parts(obj):
    """models.Part list for a HUMAN in its current pose (meshes kept per object and updated in
    place when the pose changes, so the viewport re-uploads only what moved)."""
    from .models import Part
    from .scene import Mesh
    r = rig_of(obj)
    R, t = bone_transforms(obj)
    jig = getattr(obj, "_jiggle", None)
    key = (tuple(round(c, 6) for c in _mats(R, t)),
           tuple(sorted((b, tuple(round(c, 6) for c in o)) for b, o in jig.items())) if jig else None,
           repr(obj.simulations["muscle"].settings) if "muscle" in obj.simulations else None,
           tuple(fn(obj) for fn in SKIN_KEYS))
    cache = getattr(obj, "_human_parts", None)
    if cache is not None and cache[0] is r and cache[1] == key:
        return cache[2]
    if cache is None or cache[0] is not r:
        parts = []
        for sp in r.parts:
            m = Mesh([], sp.faces, sp.name)
            m.smooth_angle = sp.smooth
            m.uvs = sp.uvs
            parts.append(Part(m, **sp.look))
    else:
        parts = cache[2]
    for index, (sp, part) in enumerate(zip(r.parts, parts)):
        p = skin(sp, R, t)
        for hook in SKIN_HOOKS:
            hook(obj, index, sp, p, R, t)
        part.mesh.verts = [Vec3(p[i], p[i + 1], p[i + 2]) for i in range(0, len(p), 3)]
        part.mesh.touch()
    obj._human_parts = (r, key, parts)
    return parts


def world_points(obj):
    """Posed skin vertices in world space."""
    m = obj.matrix_world()
    return [m.transform3(v) for part in display_parts(obj) for v in part.mesh.verts]


# -- frames -------------------------------------------------------------------------------------------
class _Evaluator:
    """Tells humans the frame (their mocap clips play by it; core/anim.py EVALUATORS)."""

    @staticmethod
    def evaluate(scene, frame):
        for o in scene.objects:
            if o.type == "HUMAN":
                o._frame = float(frame)
                o._fps = scene.fps

    @staticmethod
    def moves(scene):
        return any(o.type == "HUMAN" and o.props.get("mocap") for o in scene.objects)


def _register():
    from . import anim
    if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
        anim.EVALUATORS.insert(0, _Evaluator())   # before the simulations that read the pose


_register()
from . import hands as _hands  # noqa: E402,F401  (registers the finger skin hook)

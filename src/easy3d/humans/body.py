"""A body: a skinned human mesh on our 17-bone rig, in the rig's rest pose.

``from_fbx`` turns a skinned FBX character on a 3ds Max Biped skeleton (``Bip01 ...`` bones, as the
Rocketbox avatars use) into a Body: Z up, metres, standing on Z = 0 facing -Y with its left at +X,
every vertex weighted to our bones (fingers fold into the hand, the clavicle into the chest, the
face bones into the head), and the arms swung down from the capture's A-pose into our rest pose so
gaits, poses and motion capture move it exactly like the mannequin.

core/humanoid.py asks ``BODIES`` (functions ``key -> Body or None``) for the body a HUMAN wears
(``props["body"]``) and skins it per frame like its own.
"""

import math

from ..core import humanoid as H

INFLUENCES = H.INFLUENCES


class Body:
    """Rest mesh (natural size) + weights + joints. Lists only (no numpy)."""

    def __init__(self, name):
        self.name = name
        self.verts = []        # [(x, y, z)] in metres, rest pose
        self.faces = []        # [(a, b, c)]
        self.uvs = []          # per face ((u, v),) * 3, or []
        self.face_slot = []    # material slot per face
        self.slots = []        # [{"name", "texture" (path or None), "alpha" (cut out by the texture's alpha)}]
        self.bones = []        # INFLUENCES bone indices per vertex (flat)
        self.weights = []      # INFLUENCES weights per vertex (flat)
        self.head = [None] * len(H.BONES)   # rest joint positions per bone
        self.tail = [None] * len(H.BONES)
        self.height = 1.8
        self.sex = None        # "female" / "male" when known
        self.age = None        # "adult" / "child"
        self.version = 0       # bumped when reshaped (core/humanoid.py caches rigs per version)
        self.source = name     # the avatar whose mesh this is (facial shapes, humans/face.py)
        self.fingers = {}      # {side: {finger: [base, middle, end, tip]}} rest joints (core/hands.py)
        self.finger_code = None   # per vertex: side * 5 + finger, or -1
        self.finger_depth = None  # per vertex: how far along its finger

    @property
    def key(self):
        return (self.name, self.version)

    def owner(self, i):
        """The bone with the largest weight on vertex i."""
        k = INFLUENCES * i
        best = max(range(INFLUENCES), key=lambda j: self.weights[k + j])
        return self.bones[k + best]


# -- Biped -> our bones ----------------------------------------------------------------------------------
_BIPED = {"Pelvis": "pelvis", "Spine": "spine", "Spine1": "spine", "Spine2": "chest", "Spine3": "chest",
          "Neck": "neck", "Neck1": "neck", "Head": "head", "Clavicle": "chest", "UpperArm": "upper_arm",
          "Forearm": "forearm", "Hand": "hand", "Thigh": "thigh", "Calf": "shin", "Foot": "foot"}


def our_bone(name):
    """Our bone for a Biped bone name ('Bip01 L Forearm' -> 'forearm.L'), or None for the root."""
    n = name.split(" ", 1)[1] if name.startswith("Bip") and " " in name else name
    side = None
    if n[:2] in ("L ", "R "):
        side, n = n[0], n[2:]
    base = _BIPED.get(n)
    if base is None:
        if n.startswith("Finger"):
            base = "hand"
        elif n.startswith("Toe"):
            base = "foot"
        elif n.startswith("Spine"):
            base = "chest"
        elif n.startswith("Neck"):
            base = "neck"
        elif n in ("", "Bip01", "Footsteps"):
            return None
        else:
            return "head"   # eyes, jaw, lips, brows...: the face rides on the head
    if base in ("pelvis", "spine", "chest", "neck", "head"):
        return base
    return f"{base}.{side or 'L'}"


def _yup_to_zup(p):
    return (p[0], -p[2], p[1])


def _apply(m, p):
    return tuple(m[r][0] * p[0] + m[r][1] * p[1] + m[r][2] * p[2] + m[r][3] for r in range(3))


def from_fbx(scene, name, textures=None):
    """Body from a parsed fbx.Scene (io/fbx.py) holding one skinned Biped character. `textures`:
    {material name: image path} for the slots."""
    meshes = [m for m in scene.meshes.values() if m.skin]
    if not meshes:
        raise ValueError("the FBX has no skinned mesh")
    mesh = max(meshes, key=lambda m: len(m.positions))
    unit = scene.unit_scale / 100.0   # FBX lengths are centimetres times UnitScaleFactor
    to_world = mesh.model.geometry_matrix() if mesh.model is not None else None
    zup = scene.up_axis == 1

    def place(p):
        if to_world is not None:
            p = _apply(to_world, p)
        if zup:
            p = _yup_to_zup(p)
        return (p[0] * unit, p[1] * unit, p[2] * unit)

    verts = [place(p) for p in mesh.positions]
    bones = {b.name: b for b in scene.bones()}

    def joint(bname):
        m = mesh.bind.get(bname) or (bones[bname].world_matrix() if bname in bones else None)
        if m is None:
            return None
        p = (m[0][3], m[1][3], m[2][3])
        if zup:
            p = _yup_to_zup(p)
        return (p[0] * unit, p[1] * unit, p[2] * unit)

    # weights per vertex on our bones
    acc = [dict() for _ in verts]
    for bname, (idx, w) in mesh.skin.items():
        ours = our_bone(bname)
        if ours is None:
            continue
        b = H.INDEX[ours]
        for i, wi in zip(idx, w):
            if 0 <= i < len(acc) and wi > 0:
                acc[i][b] = acc[i].get(b, 0.0) + wi

    body = Body(name)
    low = name.lower()
    body.sex = "female" if "female" in low else "male" if "male" in low else None
    body.age = "child" if "child" in low else "adult"

    # joints (rest, before re-posing)
    prefixes = sorted({b.split(" ", 1)[0] + " " for b in bones if b.startswith("Bip") and " " in b}) + [""]

    def find(*names):
        for n in names:
            for prefix in prefixes:
                p = joint(prefix + n)
                if p is not None:
                    return p
        return None

    top = max(v[2] for v in verts)
    head, tail = {}, {}
    pelvis, spine, chest, neck, headp = (find("Pelvis"), find("Spine"), find("Spine2", "Spine1"), find("Neck"),
                                         find("Head"))
    if None in (pelvis, spine, chest, neck, headp):
        raise ValueError("the skeleton is not a Biped (Pelvis / Spine / Spine2 / Neck / Head missing)")
    head["pelvis"], tail["pelvis"] = pelvis, spine
    head["spine"], tail["spine"] = spine, chest
    head["chest"], tail["chest"] = chest, neck
    head["neck"], tail["neck"] = neck, headp
    head["head"], tail["head"] = headp, (headp[0], headp[1], top)
    for s in ("L", "R"):
        sh, el, wr = find(f"{s} UpperArm"), find(f"{s} Forearm"), find(f"{s} Hand")
        f1, f2 = find(f"{s} Finger21", f"{s} Finger2"), find(f"{s} Finger22", f"{s} Finger21")
        hip, kn, an, toe = find(f"{s} Thigh"), find(f"{s} Calf"), find(f"{s} Foot"), find(f"{s} Toe0")
        if None in (sh, el, wr, hip, kn, an):
            raise ValueError(f"the skeleton's {s} arm or leg is missing")
        hand_tip = _add(f2, _scale(_sub(f2, f1), 1.2)) if f1 and f2 else _add(wr, _scale(_sub(wr, el), 0.35))
        b_foot = H.INDEX[f"foot.{s}"]
        foot_vs = [v for v, a in zip(verts, acc) if a and max(a, key=a.get) == b_foot]
        front = min((v[1] for v in foot_vs), default=an[1] - 0.15)
        toe_tip = (toe[0] if toe else an[0], front + 0.01, max(0.02, toe[2] if toe else 0.02))
        head[f"upper_arm.{s}"], tail[f"upper_arm.{s}"] = sh, el
        head[f"forearm.{s}"], tail[f"forearm.{s}"] = el, wr
        head[f"hand.{s}"], tail[f"hand.{s}"] = wr, hand_tip
        head[f"thigh.{s}"], tail[f"thigh.{s}"] = hip, kn
        head[f"shin.{s}"], tail[f"shin.{s}"] = kn, an
        head[f"foot.{s}"], tail[f"foot.{s}"] = an, toe_tip

    # fingers (core/hands.py): which finger each vertex is on and how far along, and the joints
    from ..core import hands
    codes, depths = hands.skin_tags(mesh.skin, len(verts),
                                    lambda i, side: acc[i].get(H.INDEX[f"hand.{side}"], 0.0))
    if any(c >= 0 for c in codes):
        for s in hands.SIDES:
            joints = {}
            for f, fname in enumerate(hands.FINGERS):
                j0, j1, j2 = find(f"{s} Finger{f}"), find(f"{s} Finger{f}1"), find(f"{s} Finger{f}2")
                if None in (j0, j1, j2):
                    break
                code = hands.SIDES.index(s) * 5 + f
                joints[fname] = [j0, j1, j2, hands.tip_of(verts, codes, depths, code, j1, j2)]
            if len(joints) == 5:
                body.fingers[s] = joints
        if body.fingers:
            body.finger_code, body.finger_depth = codes, depths

    # influences: the strongest INFLUENCES, normalised; unweighted vertices take the nearest bone
    flat_b, flat_w = [], []
    for v, a in zip(verts, acc):
        if not a:
            best = min(range(len(H.BONES)), key=lambda b: _seg_dist(v, head[H.BONES[b]], tail[H.BONES[b]]))
            a = {best: 1.0}
        top_k = sorted(a.items(), key=lambda kv: -kv[1])[:INFLUENCES]
        total = sum(w for _, w in top_k) or 1.0
        while len(top_k) < INFLUENCES:
            top_k.append((top_k[0][0], 0.0))
        flat_b += [b for b, _ in top_k]
        flat_w += [w / total for _, w in top_k]
    body.bones, body.weights = flat_b, flat_w
    body.head = [head[n] for n in H.BONES]
    body.tail = [tail[n] for n in H.BONES]
    body.verts = verts
    _to_rest_pose(body)
    _ground(body)

    # faces, UVs, slots
    slot_names = list(mesh.materials) or ["Body"]
    corner = 0
    has_uv = len(mesh.uvs) >= sum(len(p) for p in mesh.polygons)
    for pi, poly in enumerate(mesh.polygons):
        slot = mesh.poly_material[pi] if pi < len(mesh.poly_material) else 0
        uv = mesh.uvs[corner:corner + len(poly)] if has_uv else None
        for k in range(1, len(poly) - 1):
            body.faces.append((poly[0], poly[k], poly[k + 1]))
            body.face_slot.append(slot)
            if uv is not None:
                body.uvs.append((uv[0], uv[k], uv[k + 1]))
        corner += len(poly)
    textures = textures or {}
    body.slots = [{"name": n, "texture": textures.get(n), "alpha": "opacity" in n.lower()} for n in slot_names]
    return body


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _seg_dist(p, a, b):
    ab = _sub(b, a)
    ap = _sub(p, a)
    L = ab[0] ** 2 + ab[1] ** 2 + ab[2] ** 2
    t = 0.0 if L < 1e-12 else max(0.0, min(1.0, (ap[0] * ab[0] + ap[1] * ab[1] + ap[2] * ab[2]) / L))
    d = _sub(ap, _scale(ab, t))
    return math.sqrt(d[0] ** 2 + d[1] ** 2 + d[2] ** 2)


# our rest directions for the arms (the mannequin's, core/humanoid.py _REST)
def _rest_dir(bone):
    i = H.INDEX[bone]
    rest = H._REST[i]
    return H._norm(_sub(rest[3], rest[2]))


_REPOSE = ("upper_arm", "forearm", "hand")


def _to_rest_pose(body):
    """Swing the arms from the capture's pose onto our rest directions (linear blend skinning with
    the body's own weights), moving the joints along."""
    R, t = [], []
    head, tail = body.head, body.tail
    for b, name in enumerate(H.BONES):
        p = H.PARENT[b]
        if name.split(".")[0] in _REPOSE:
            Rb = H.align(_sub(tail[b], head[b]), _rest_dir(name))
        else:
            Rb = R[p] if p >= 0 else H.IDENTITY
        pivot = head[b] if p < 0 else _add(H.mvec(R[p], head[b]), t[p])
        R.append(Rb)
        t.append(_sub(pivot, H.mvec(Rb, head[b])))
    out = []
    for i, v in enumerate(body.verts):
        x = y = z = 0.0
        for k in range(INFLUENCES):
            w = body.weights[INFLUENCES * i + k]
            if w <= 0:
                continue
            b = body.bones[INFLUENCES * i + k]
            q = _add(H.mvec(R[b], v), t[b])
            x, y, z = x + w * q[0], y + w * q[1], z + w * q[2]
        out.append((x, y, z))
    body.verts = out
    body.head = [_add(H.mvec(R[b], head[b]), t[b]) for b in range(len(H.BONES))]
    body.tail = [_add(H.mvec(R[b], tail[b]), t[b]) for b in range(len(H.BONES))]
    if body.fingers:
        from ..core import hands
        hb = {s: H.INDEX[f"hand.{s}"] for s in body.fingers}
        body.fingers = hands.transform_joints(body.fingers, {s: R[b] for s, b in hb.items()},
                                              {s: t[b] for s, b in hb.items()})


def _ground(body):
    """Stand on Z = 0, centred over the pelvis in X and Y."""
    low = min(v[2] for v in body.verts)
    px, py = body.head[0][0], body.head[0][1]
    off = (-px, -py, -low)
    body.verts = [_add(v, off) for v in body.verts]
    body.head = [_add(p, off) for p in body.head]
    body.tail = [_add(p, off) for p in body.tail]
    body.fingers = {s: {f: [_add(p, off) for p in pts] for f, pts in j.items()} for s, j in body.fingers.items()}
    body.height = max(v[2] for v in body.verts)


# -- the registry core/humanoid.py asks -------------------------------------------------------------------
def register(source):
    if source not in H.BODIES:
        H.BODIES.append(source)

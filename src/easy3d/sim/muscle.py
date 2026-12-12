"""Muscle / skin for humans: soft-tissue jiggle and muscle bulges on the skinned mannequin.

Every human's skin already keeps its volume at bent joints (core/humanoid.py correctives). A
Muscle / Skin simulation adds:

* Jiggle: the soft parts (belly, chest, glutes, thighs, the backs of the upper arms) hang on
  damped springs that the bones drag along, so they lag, overshoot and wobble when the body
  starts, stops, lands or is hit. It is simulated from the first frame and cached (it follows the
  animation, and the ragdoll's motion while that drives the body). ``jiggle`` scales how far they
  swing (0 = none), ``fat_layer`` how much of the body is soft, ``muscle_stiffness`` how fast they
  wobble (stiffer = quicker, smaller), ``damping`` how soon they settle.
* Bulge: the biceps swells as the elbow bends and the calf as the knee bends (``bulge``).
"""

import math
import weakref

from ..core import anim, humanoid as H
from ..core import busy
from .base import Simulation, register


@register
class MuscleSkin(Simulation):
    idname = "muscle"
    label = "Muscle / Skin"
    category = "Human"
    description = "Soft-tissue jiggle and muscle bulges on a human's skin."
    native_solver = None
    settings_schema = [
        ("jiggle", 0.4),
        ("fat_layer", 0.5),
        ("muscle_stiffness", 0.5),
        ("damping", 0.3),
        ("bulge", 0.5),
    ]


# -- where the body is soft ------------------------------------------------------------------------
def _smooth(a, b, x):
    if b == a:
        return 1.0 if x >= b else 0.0
    t = max(0.0, min(1.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def _bell(c, half, x):
    d = abs(x - c) / half
    return 0.0 if d >= 1 else (1 - d * d) ** 2


class _Regions:
    """Per skin part: soft vertices [(index, bone, weight)] and bulging ones [(index, kind, weight)]."""

    def __init__(self, r):
        k, w = r.k, r.w
        self.jiggle, self.bulge = [], []
        ip, isp, ic = H.INDEX["pelvis"], H.INDEX["spine"], H.INDEX["chest"]
        for sp in r.parts:
            jig, bul = [], []
            for i in range(sp.count):
                x, y, z = sp.rest[3 * i:3 * i + 3]
                b = sp.bones[3 * i] if sp.weights[3 * i] >= max(sp.weights[3 * i + 1], sp.weights[3 * i + 2]) else (
                    sp.bones[3 * i + 1] if sp.weights[3 * i + 1] >= sp.weights[3 * i + 2] else sp.bones[3 * i + 2])
                name = H.BONES[b]
                front = _smooth(0.02 * k * w, 0.12 * k * w, -y)
                back = _smooth(0.02 * k * w, 0.10 * k * w, y)
                weight = 0.0
                if b in (ip, isp, ic) and sp.name == "Body":
                    weight = max(front * _bell(1.12 * k, 0.16 * k, z),           # belly
                                 0.8 * front * _bell(1.36 * k, 0.09 * k, z),     # chest
                                 back * _bell(0.90 * k, 0.10 * k, z))            # glutes
                elif name.startswith("thigh"):
                    hi, lo = r.head[b][2], r.tail[b][2]
                    weight = 0.6 * _smooth(lo, hi, z) * (0.6 + 0.4 * back)
                elif name.startswith("upper_arm") and sp.name == "Body":
                    hi, lo = r.head[b][2], r.tail[b][2]
                    weight = 0.5 * back * _bell((hi + lo) / 2, (hi - lo) / 2, z)
                if weight > 0.01:
                    jig.append((i, b, weight))
                # bulges: biceps (front of the upper arm), calf (back of the shin), measured
                # from the limb's own axis
                ax_a, ax_b = r.head[b], r.tail[b]
                ab = H._sub(ax_b, ax_a)
                u = max(0.0, min(1.0, H._dot(H._sub((x, y, z), ax_a), ab) / max(H._dot(ab, ab), 1e-12)))
                rel_y = y - (ax_a[1] + ab[1] * u)
                lfront = _smooth(0.004 * k, 0.03 * k, -rel_y)
                lback = _smooth(0.004 * k, 0.03 * k, rel_y)
                if name.startswith("upper_arm") and sp.name == "Body":
                    hi, lo = r.head[b][2], r.tail[b][2]
                    s = lfront * _bell(lo + 0.4 * (hi - lo), 0.35 * (hi - lo), z)
                    if s > 0.01:
                        bul.append((i, b, H.CHILDREN[b][0], s, 0.012 * k))
                elif name.startswith("shin"):
                    hi, lo = r.head[b][2], r.tail[b][2]
                    s = lback * _bell(lo + 0.7 * (hi - lo), 0.3 * (hi - lo), z)
                    if s > 0.01:
                        bul.append((i, b, b, s, 0.010 * k))
            self.jiggle.append(jig)
            self.bulge.append(bul)
        self.bones = sorted({b for jig in self.jiggle for _, b, _ in jig})


_regions = weakref.WeakKeyDictionary()


def regions(r):
    g = _regions.get(r)
    if g is None:
        g = _regions[r] = _Regions(r)
    return g


# -- the springs -----------------------------------------------------------------------------------
def _bone_points(obj, scene, frame, r, bones):
    """World position of each soft bone's middle at a frame (the ragdoll's pose where it drives)."""
    from . import rigid
    pose = None
    if rigid.available():
        w = rigid._worlds.get(scene)
        if w is not None:
            pose = w.ragdoll_pose_at(obj, frame)
    R, t = pose if pose is not None else H.bone_transforms(obj, frame)
    m = anim.matrix_at(obj, frame)
    out = {}
    for b in bones:
        mid = tuple((a + c) / 2 for a, c in zip(r.head[b], r.tail[b]))
        out[b] = tuple(m.transform3(H._add(H.mvec(R[b], mid), t[b])))
    return out


class _Cache:
    def __init__(self):
        self.sig = None
        self.frames = {}    # frame -> {bone: world offset}
        self.state = None   # (frame, {bone: (x, v)}) where the integration has got to


_caches = weakref.WeakKeyDictionary()


def _signature(obj, scene):
    from . import ragdoll, rigid
    st = obj.simulations["muscle"].settings
    rag = None
    if "ragdoll" in obj.simulations and rigid.available():
        w = rigid._worlds.get(scene)
        rag = (ragdoll.signature(scene), id(w.world) if w is not None else None)
    return (tuple(sorted((k, repr(v)) for k, v in st.items())), repr(anim.curves(obj)), repr(obj.props.get("pose")),
            tuple(sorted((k, repr(v)) for k, v in obj.props.items() if k.startswith("mocap"))),
            obj.props.get("height"), obj.props.get("build"), tuple(obj.location), tuple(obj.rotation),
            scene.fps, scene.frame_start, rag)


def offsets(obj, scene, frame):
    """{bone: world offset} of the soft tissue at an integer frame (simulated up to it)."""
    st = obj.simulations["muscle"].settings
    r = H.rig_of(obj)
    reg = regions(r)
    c = _caches.get(obj)
    if c is None:
        c = _caches[obj] = _Cache()
    sig = _signature(obj, scene)
    if sig != c.sig:
        c.sig, c.frames, c.state = sig, {}, None
    frame = int(max(scene.frame_start, frame))
    if frame in c.frames:
        return c.frames[frame]
    fps = max(1, int(scene.fps))
    dt = 1.0 / fps
    omega = 2 * math.pi * (1.5 + 6.0 * max(0.0, min(1.0, float(st.get("muscle_stiffness", 0.5)))))
    zeta = 0.08 + 0.6 * max(0.0, min(1.0, float(st.get("damping", 0.3))))
    limit = 0.05 * r.k
    if c.state is None or c.state[0] > frame:
        f0 = scene.frame_start
        c.state = (f0, {b: ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)) for b in reg.bones})
        c.frames = {f0: {b: (0.0, 0.0, 0.0) for b in reg.bones}}
    f, springs = c.state
    pts = {g: _bone_points(obj, scene, g, r, reg.bones) for g in (f - 1, f, f + 1)}
    sub = 4
    h = dt / sub
    while f < frame:
        busy.tick(f"Muscles: frame {f + 1} of {frame}")
        acc = {b: tuple((pts[f + 1][b][k] - 2 * pts[f][b][k] + pts[f - 1][b][k]) / (dt * dt) for k in range(3))
               for b in reg.bones}
        if f == scene.frame_start:   # no motion before the first frame
            acc = {b: (0.0, 0.0, 0.0) for b in reg.bones}
        for b in reg.bones:
            x, v = springs[b]
            a_b = acc[b]
            for _ in range(sub):   # semi-implicit Euler on x'' = -w^2 x - 2 z w x' - a
                v = tuple(vi + h * (-omega * omega * xi - 2 * zeta * omega * vi - ai) for xi, vi, ai in zip(x, v, a_b))
                x = tuple(xi + h * vi for xi, vi in zip(x, v))
            n = math.sqrt(sum(xi * xi for xi in x))
            if n > limit:
                x = tuple(xi * limit / n for xi in x)
            springs[b] = (x, v)
        c.frames[f + 1] = {b: springs[b][0] for b in reg.bones}
        if f + 1 < frame:   # slide the window: f, f + 1, f + 2 (never past the frame asked for)
            pts = {f: pts[f], f + 1: pts[f + 1], f + 2: _bone_points(obj, scene, f + 2, r, reg.bones)}
        f += 1
    c.state = (f, springs)
    return c.frames[frame]


# -- applied after skinning ----------------------------------------------------------------------------
def _apply(obj, index, sp, posed, R, t):
    sim = obj.simulations.get("muscle")
    if sim is None:
        return
    st = sim.settings
    r = H.rig_of(obj)
    reg = regions(r)
    if index >= len(reg.jiggle):
        return
    gain = 2.5 * max(0.0, float(st.get("jiggle", 0.4))) * (0.4 + 1.2 * max(0.0, float(st.get("fat_layer", 0.5))))
    jig = getattr(obj, "_jiggle", None)
    if jig and gain > 0:
        for i, b, w in reg.jiggle[index]:
            o = jig.get(b)
            if o is not None:
                for k in range(3):
                    posed[3 * i + k] += gain * w * o[k]
    bulge = max(0.0, float(st.get("bulge", 0.5)))
    if bulge > 0:
        for i, b, child, s, size in reg.bulge[index]:
            Rb, Rc = R[b], R[child]
            tr = sum(Rb[p][q] * Rc[p][q] for p in range(3) for q in range(3)) if child != b else 3.0
            if child == b:   # the calf: the knee is the joint at the shin's head
                parent = H.PARENT[b]
                Rp = R[parent]
                tr = sum(Rp[p][q] * Rb[p][q] for p in range(3) for q in range(3))
            bend = math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0)))   # radians
            amount = bulge * s * size * min(1.0, bend / 1.6)
            if amount <= 0:
                continue
            # outward from the bone's axis, in the posed bone's frame
            p = posed[3 * i:3 * i + 3]
            hd = H._add(H.mvec(Rb, r.head[b]), t[b])
            tl = H._add(H.mvec(Rb, r.tail[b]), t[b])
            ax = H._norm(H._sub(tl, hd))
            off = H._sub(p, hd)
            radial = H._sub(off, tuple(H._dot(off, ax) * c for c in ax))
            n = H._norm(radial)
            for k in range(3):
                posed[3 * i + k] += amount * n[k]


def to_object(obj, world_offsets):
    """World offsets -> the object's own space (its rotation and scale undone)."""
    m = obj.matrix_world().inverted()
    return {b: tuple(m.transform_dir(o)) for b, o in world_offsets.items()}


class _Evaluator:
    """Soft tissue at the frame for every human with a Muscle / Skin simulation (anim EVALUATORS,
    after the rigid world so a ragdoll's motion counts)."""

    @staticmethod
    def evaluate(scene, frame):
        for o in scene.objects:
            if o.type != "HUMAN":
                continue
            if "muscle" not in o.simulations:
                o._jiggle = None
                continue
            f = float(frame)
            lo, hi = int(math.floor(f)), int(math.ceil(f))
            a = offsets(o, scene, lo)
            b = offsets(o, scene, hi) if hi != lo else a
            u = f - lo
            mixed = {k: tuple(x + (y - x) * u for x, y in zip(a[k], b.get(k, a[k]))) for k in a}
            o._jiggle = to_object(o, mixed)

    @staticmethod
    def moves(scene):
        return any(o.type == "HUMAN" and "muscle" in o.simulations for o in scene.objects)


def _register():
    if _apply not in H.SKIN_HOOKS:
        H.SKIN_HOOKS.append(_apply)
    if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
        anim.EVALUATORS.append(_Evaluator())


_register()

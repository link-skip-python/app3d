"""Posing humans by goals instead of angles: reach, look at, aim, and a pose library.

Agents (and people) are bad at Euler angles: "put the right hand on the door handle" is a point,
not three rotations per bone. ``reach`` solves a two-bone limb (shoulder-elbow-wrist, hip-knee-
ankle) so the hand or ankle lands on a world point, bending the elbow or knee towards a pole
(elbows out and back, knees forward by default). ``look_at`` turns the neck and head towards a
point. ``aim`` points an arm at a target, and the barrel of the gun it holds (core/grip.py), with
the other hand supporting it if asked. ``apply_pose`` sets a named pose from ``POSES``, built from
those goals, so it fits any body size.

Everything writes ``props["pose"]`` (local Euler degrees per bone, core/humanoid.py), so poses key,
blend with mocap and show in the Pose Editor like hand-set ones.
"""

import math

from . import humanoid as H
from .mathutils import Vec3

LIMBS = {"arm.L": ("upper_arm.L", "forearm.L", "hand.L"), "arm.R": ("upper_arm.R", "forearm.R", "hand.R"),
         "leg.L": ("thigh.L", "shin.L", "foot.L"), "leg.R": ("thigh.R", "shin.R", "foot.R")}


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _len(a):
    return math.sqrt(_dot(a, a))


def _unit(a, fallback=(0.0, 0.0, 1.0)):
    n = _len(a)
    return _mul(a, 1.0 / n) if n > 1e-9 else fallback


def _state(obj):
    """(rig, local rotations, object-space R, t) for the human's props pose."""
    r = H.rig_of(obj)
    local = H.keyed_locals(obj)
    R, t = H.forward(r, local)
    return r, local, R, t


def _write(obj, local, bones):
    pose = dict(obj.props.get("pose") or {})
    for b in bones:
        e = H.matrix_euler(local[H.INDEX[b]])
        pose[b] = [round(c, 3) for c in e]
    obj.props["pose"] = pose


def _to_object(obj, p):
    inv = obj.matrix_world().inverted()
    return tuple(inv.transform3(p))


def _dir_to_object(obj, d):
    inv = obj.matrix_world().inverted()
    v = inv.transform_dir(d)
    return _unit((v.x, v.y, v.z))


def joint_world(obj, bone, end=False):
    r, _, R, t = _state(obj)
    i = H.INDEX[bone]
    p = _add(H.mvec(R[i], r.tail[i] if end else r.head[i]), t[i])
    return tuple(obj.matrix_world().transform3(p))


def _default_pole(limb):
    side = 1.0 if limb.endswith("L") else -1.0
    if limb.startswith("arm"):
        return (0.35 * side, 1.0, -0.45)     # elbows back, a little out and down
    return (0.1 * side, -1.0, 0.0)            # knees forward


# -- reach ----------------------------------------------------------------------------------------------
def reach(obj, limb, target, pole=None, keep_end=None, object_space=False):
    """Bend a limb so its hand (wrist) or foot (ankle) reaches `target` (world point; object space
    with object_space=True). `pole`: the way the elbow / knee points (object-space direction).
    keep_end: the hand / foot keeps its orientation in the body (default: feet do, so they stay flat;
    hands follow the forearm). Returns the distance left (m)."""
    if limb not in LIMBS:
        raise ValueError(f"Unknown limb {limb!r}: {', '.join(LIMBS)}")
    upper, lower, end = LIMBS[limb]
    r, local, R, t = _state(obj)
    iu, il, ie = H.INDEX[upper], H.INDEX[lower], H.INDEX[end]
    T = tuple(target) if object_space else _to_object(obj, target)
    S = _add(H.mvec(R[iu], r.head[iu]), t[iu])
    L1, L2 = r.length(upper), r.length(lower)
    d = _sub(T, S)
    D = _len(d)
    dn = _unit(d, (0.0, -1.0, 0.0))
    reach_d = max(abs(L1 - L2) + 1e-4, min(L1 + L2 - 1e-4, D))
    pv = _unit(tuple(pole) if pole is not None else _default_pole(limb))
    pn = _sub(pv, _mul(dn, _dot(pv, dn)))
    if _len(pn) < 1e-6:   # pole along the reach: any perpendicular
        pn = _sub((0.0, 0.0, -1.0), _mul(dn, -dn[2]))
    pn = _unit(pn, (0.0, 1.0, 0.0))
    a = (L1 * L1 - L2 * L2 + reach_d * reach_d) / (2.0 * reach_d)
    h = math.sqrt(max(0.0, L1 * L1 - a * a))
    E = _add(S, _add(_mul(dn, a), _mul(pn, h)))
    W = _add(S, _mul(dn, reach_d))
    end_obj = R[ie]
    Ru = H.mmul(H.align(H.mvec(R[iu], r.direction(iu)), _unit(_sub(E, S))), R[iu])
    Rl = H.mmul(H.align(H.mvec(Ru, H.mvec(H.transpose(R[iu]), H.mvec(R[il], r.direction(il)))),
                        _unit(_sub(W, E))), H.mmul(Ru, H.mmul(H.transpose(R[iu]), R[il])))
    p = H.PARENT[iu]
    local = list(local)
    local[iu] = H.mmul(H.transpose(R[p]), Ru)
    local[il] = H.mmul(H.transpose(Ru), Rl)
    if keep_end is None:
        keep_end = limb.startswith("leg")
    if keep_end:
        local[ie] = H.mmul(H.transpose(Rl), end_obj)
    _write(obj, local, (upper, lower, end))
    return max(0.0, D - reach_d)


# -- look at --------------------------------------------------------------------------------------------
def look_at(obj, target, amount=1.0, object_space=False):
    """Turn the neck and head towards a point (yaw up to 80 degrees, pitch up to 55)."""
    r, local, R, t = _state(obj)
    ih, ineck, ichest = H.INDEX["head"], H.INDEX["neck"], H.INDEX["chest"]
    T = tuple(target) if object_space else _to_object(obj, target)
    eye = _add(H.mvec(R[ih], _add(r.head[ih], _mul(_sub(r.tail[ih], r.head[ih]), 0.45))), t[ih])
    d = _unit(_sub(T, eye), (0.0, -1.0, 0.0))
    # in the chest's frame: yaw and pitch, limited
    dl = H.mvec(H.transpose(R[ichest]), d)
    yaw = math.atan2(dl[0], -dl[1])
    pitch = math.atan2(dl[2], math.hypot(dl[0], dl[1]))
    yaw = max(-math.radians(80), min(math.radians(80), yaw)) * amount
    pitch = max(-math.radians(55), min(math.radians(45), pitch)) * amount
    # head yaw about Z, pitch about X (looking up: -X rotation tips the face up for a -Y facing head)
    full = H.mmul(H.euler_matrix(0.0, 0.0, math.degrees(yaw)), H.euler_matrix(math.degrees(pitch), 0.0, 0.0))
    neck = H.mmul(H.euler_matrix(0.0, 0.0, math.degrees(yaw) * 0.4), H.euler_matrix(math.degrees(pitch) * 0.4, 0, 0))
    local = list(local)
    local[ineck] = neck
    local[ih] = H.mmul(H.transpose(neck), full)
    _write(obj, local, ("neck", "head"))
    return {"yaw": round(math.degrees(yaw), 1), "pitch": round(math.degrees(pitch), 1)}


# -- aim --------------------------------------------------------------------------------------------------
def _held_item(scene, obj, side):
    for o in scene.objects:
        h = o.props.get("held_by") or {}
        if h.get("human") == obj.name and h.get("side") == side:
            return o
    return None


def aim(scene, obj, side, target, support=False):
    """Point an arm at a world point; a held gun's barrel goes on the target. support: the other
    hand holds the gun too. Returns how far off the barrel line passes the target (m), or None."""
    from . import grip
    limb = f"arm.{side}"
    upper, lower, hand = LIMBS[limb]
    r, _, R, t = _state(obj)
    iu = H.INDEX[upper]
    S = _add(H.mvec(R[iu], r.head[iu]), t[iu])
    T = _to_object(obj, target)
    d = _unit(_sub(T, S), (0.0, -1.0, 0.0))
    arm = r.length(upper) + r.length(lower)
    side_x = 1.0 if side == "L" else -1.0
    reach(obj, limb, _add(S, _mul(d, arm * 0.97)), pole=(0.6 * side_x, 0.3, -1.0), object_space=True)
    item = _held_item(scene, obj, side)
    miss = None
    if item is not None and item.type == "GUN":
        ih = H.INDEX[hand]
        for _ in range(4):
            grip.follow(scene, item)
            m = item.matrix_world()
            muzzle = tuple(m.transform3((0.16, 0.0, 0.096)))
            barrel = m.transform_dir((1.0, 0.0, 0.0)).normalized()
            want = _unit(_sub(tuple(target), muzzle))
            q_world = H.align(tuple(barrel), want)
            M = obj.matrix_world()
            Mr = tuple(tuple(M.m[4 * i + j] for j in range(3)) for i in range(3))
            sc = [_len((Mr[0][j], Mr[1][j], Mr[2][j])) or 1.0 for j in range(3)]
            Rot = tuple(tuple(Mr[i][j] / sc[j] for j in range(3)) for i in range(3))
            q = H.mmul(H.transpose(Rot), H.mmul(q_world, Rot))
            r, local, R, t = _state(obj)
            local = list(local)
            new_hand = H.mmul(q, R[ih])
            local[ih] = H.mmul(H.transpose(R[H.INDEX[lower]]), new_hand)
            _write(obj, local, (hand,))
        grip.follow(scene, item)
        m = item.matrix_world()
        muzzle = tuple(m.transform3((0.16, 0.0, 0.096)))
        barrel = tuple(m.transform_dir((1.0, 0.0, 0.0)).normalized())
        to = _sub(tuple(target), muzzle)
        miss = _len(_sub(to, _mul(barrel, _dot(to, barrel))))
        if support:
            other = "R" if side == "L" else "L"
            spot = tuple(m.transform3((-0.02, 0.045 * (1 if other == "L" else -1) * _hand_y(item, obj), 0.0)))
            reach(obj, f"arm.{other}", spot, pole=(0.5 * (1 if other == "L" else -1), 0.2, -1.0))
            from . import hands
            hands.set_values(obj, other, hands.PRESETS["GRIP"])
    look_at(obj, target, 0.8)
    if item is not None:
        grip.follow(scene, item)
    return miss


def _hand_y(item, obj):
    """+1 when the gun's +Y side faces the human's left, else -1 (which side the support hand is on)."""
    m = item.matrix_world()
    y = m.transform_dir((0.0, 1.0, 0.0))
    left = obj.matrix_world().transform_dir((1.0, 0.0, 0.0))
    return 1.0 if y.x * left.x + y.y * left.y + y.z * left.z > 0 else -1.0


# -- grounding ------------------------------------------------------------------------------------------
def ground(obj):
    """Keep the lowest foot (or a kneeling knee) on the floor after bending the legs: moves the
    object up or down by what the pose changed (remembered in props["pose_drop"])."""
    r, _, R, t = _state(obj)
    pts = []
    for b in ("foot.L", "foot.R"):
        i = H.INDEX[b]
        pts += [_add(H.mvec(R[i], p), t[i]) for p in (r.head[i], r.tail[i])]
    for b in ("shin.L", "shin.R"):   # a kneeling knee rests on its front
        i = H.INDEX[b]
        k = _add(H.mvec(R[i], r.head[i]), t[i])
        pts.append((k[0], k[1], k[2] - 0.05 * r.k))
    low = min(p[2] for p in pts)
    rest_low = min(min(r.head[H.INDEX[b]][2], r.tail[H.INDEX[b]][2]) for b in ("foot.L", "foot.R"))
    offset = round(rest_low - low, 4)          # + lifts the body, - lowers it
    old = float(obj.props.get("pose_drop", 0.0))
    if abs(offset - old) > 1e-6:
        obj.location = Vec3(obj.location.x, obj.location.y, obj.location.z + (offset - old) * obj.scale.z)
    if abs(offset) > 1e-6:
        obj.props["pose_drop"] = offset
    else:
        obj.props.pop("pose_drop", None)
    return offset


# -- the pose library -------------------------------------------------------------------------------------
def _P(r, x, y, z):
    """A point on a 1.8 m, build 1 body, scaled to this rig."""
    return (x * r.k * r.w, y * r.k * r.w, z * r.k)


def _legs(obj, pose):
    p = dict(obj.props.get("pose") or {})
    p.update(pose)
    obj.props["pose"] = p


def _arms_down(obj):
    p = dict(obj.props.get("pose") or {})
    for b in ("upper_arm.L", "upper_arm.R", "forearm.L", "forearm.R", "hand.L", "hand.R"):
        p.pop(b, None)
    obj.props["pose"] = p


POSES = {}


def pose(name, doc):
    def deco(fn):
        POSES[name] = (fn, doc)
        return fn
    return deco


@pose("STAND", "Standing straight, arms down (the rest pose)")
def _stand(obj, r, scene):
    obj.props.pop("pose", None)


@pose("T_POSE", "Arms straight out to the sides")
def _t(obj, r, scene):
    for s, x in (("L", 1), ("R", -1)):
        reach(obj, f"arm.{s}", _P(r, 0.78 * x, 0.0, 1.44), pole=(0, 1, 0), object_space=True)


@pose("HANDS_UP", "Both hands raised above the head (surrender)")
def _hands_up(obj, r, scene):
    for s, x in (("L", 1), ("R", -1)):
        reach(obj, f"arm.{s}", _P(r, 0.34 * x, 0.02, 1.86), pole=(x, 0.3, -0.4), object_space=True)
    _hands(obj, "OPEN")


@pose("HANDS_ON_HIPS", "Hands on the hips, elbows out")
def _hips(obj, r, scene):
    for s, x in (("L", 1), ("R", -1)):
        reach(obj, f"arm.{s}", _P(r, 0.165 * x, 0.01, 1.0), pole=(x, 0.5, 0.2), object_space=True)
    _hands(obj, "FLAT")


@pose("ARMS_CROSSED", "Arms folded across the chest")
def _crossed(obj, r, scene):
    reach(obj, "arm.L", _P(r, -0.13, -0.15, 1.27), pole=(1, 0.2, -1), object_space=True)
    reach(obj, "arm.R", _P(r, 0.13, -0.11, 1.23), pole=(-1, 0.2, -1), object_space=True)
    _hands(obj, "RELAXED")


@pose("WAVE", "Waving with the right hand")
def _wave(obj, r, scene):
    reach(obj, "arm.R", _P(r, -0.46, -0.06, 1.72), pole=(-0.6, 0.4, -1), object_space=True)
    _hands(obj, "OPEN", "R")


@pose("POINT", "Pointing forward with the right arm")
def _point(obj, r, scene):
    S = _add(r.head[H.INDEX["upper_arm.R"]], (0.0, 0.0, 0.0))
    reach(obj, "arm.R", _add(S, _mul((0.0, -1.0, 0.05), (r.length("upper_arm.R") + r.length("forearm.R")) * 0.97)),
          pole=(-0.5, 0.3, -1), object_space=True)
    _hands(obj, "POINT", "R")


@pose("PHONE_CALL", "Right hand holding a phone to the ear")
def _phone(obj, r, scene):
    reach(obj, "arm.R", _P(r, -0.085, 0.0, 1.63), pole=(-0.3, 0.2, -1), object_space=True)
    _hands(obj, "GRIP", "R")


@pose("THINKING", "Hand on the chin, the other arm across the body")
def _thinking(obj, r, scene):
    reach(obj, "arm.R", _P(r, -0.02, -0.12, 1.56), pole=(-0.2, -0.2, -1), object_space=True)
    reach(obj, "arm.L", _P(r, -0.08, -0.12, 1.2), pole=(1, 0.3, -1), object_space=True)
    _hands(obj, "FIST", "R")
    _hands(obj, "RELAXED", "L")


@pose("PROTECT_HEAD", "Arms up in front of the face, flinching")
def _protect(obj, r, scene):
    reach(obj, "arm.L", _P(r, 0.07, -0.2, 1.7), pole=(1, 0.2, -1), object_space=True)
    reach(obj, "arm.R", _P(r, -0.07, -0.21, 1.67), pole=(-1, 0.2, -1), object_space=True)
    _legs(obj, {"head": [12, 0, 0], "spine": [10, 0, 0]})
    _hands(obj, "OPEN")


@pose("CROUCH", "Crouching low, knees bent")
def _crouch(obj, r, scene):
    _legs(obj, {"thigh.L": [-95, 0, -8], "thigh.R": [-95, 0, 8], "shin.L": [120, 0, 0], "shin.R": [120, 0, 0],
                "foot.L": [-25, 0, 0], "foot.R": [-25, 0, 0], "spine": [28, 0, 0], "chest": [12, 0, 0]})
    for s, x in (("L", 1), ("R", -1)):
        reach(obj, f"arm.{s}", _P(r, 0.17 * x, -0.32, 0.72), object_space=True)


@pose("SIT", "Sitting on a chair (seat about knee high)")
def _sit(obj, r, scene):
    _legs(obj, {"thigh.L": [-88, 0, -4], "thigh.R": [-88, 0, 4], "shin.L": [88, 0, 0], "shin.R": [88, 0, 0]})
    for s, x in (("L", 1), ("R", -1)):
        reach(obj, f"arm.{s}", _P(r, 0.14 * x, -0.28, 0.98), object_space=True)
    _hands(obj, "RELAXED")


@pose("KNEEL", "Kneeling on the right knee")
def _kneel(obj, r, scene):
    _legs(obj, {"thigh.L": [-85, 0, 0], "shin.L": [85, 0, 0], "thigh.R": [5, 0, 0], "shin.R": [95, 0, 0],
                "foot.R": [55, 0, 0]})


@pose("AIM_PISTOL", "Aiming a pistol forward with both hands (hold one first: human.hold)")
def _aim(obj, r, scene):
    target = tuple(obj.matrix_world().transform3(_P(r, -0.05, -6.0, 1.42)))
    aim(scene, obj, "R", target, support=True)


def _hands(obj, preset, side="BOTH"):
    from . import hands
    for s in (("L", "R") if side == "BOTH" else (side,)):
        try:
            hands.set_values(obj, s, hands.PRESETS[preset])
        except ValueError:
            pass


def apply_pose(scene, obj, name, keep_hands=False):
    """Set a named pose (POSES) on a human. Legs-bent poses keep the feet on the floor."""
    key = str(name).upper()
    if key not in POSES:
        raise ValueError(f"Unknown pose {name!r}: {', '.join(POSES)}")
    r = H.rig_of(obj)
    saved_hands = obj.props.get("hands")
    obj.props.pop("pose", None)
    POSES[key][0](obj, r, scene)
    if keep_hands and saved_hands is not None:
        obj.props["hands"] = saved_hands
    ground(obj)
    return dict(obj.props.get("pose") or {})


def mirror(obj, from_side="L"):
    """Copy one side's bone rotations (and fingers) to the other, mirrored across the body's middle."""
    to = "R" if from_side == "L" else "L"
    pose = dict(obj.props.get("pose") or {})
    for b in H.BONES:
        if b.endswith("." + from_side):
            twin = b[:-1] + to
            if b in pose:
                x, y, z = pose[b]
                pose[twin] = [x, -y, -z]
            else:
                pose.pop(twin, None)
    obj.props["pose"] = pose
    from . import hands
    vals = ((obj.props.get("hands") or {}).get(from_side))
    if vals:
        hands.set_values(obj, to, vals)
    return pose

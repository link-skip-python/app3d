"""Animate a person with a list of actions: walk there, pick that up, aim, wave.

Keyframing a human bone by bone is where agents give up. ``act(scene, human, steps)`` takes steps
like ``{"walk_to": "Table"}``, ``{"pick_up": "Cup"}``, ``{"pose": "WAVE"}`` and keys them one after
another from a start frame. Each step changes the human from where the last left it, keys the
bones, hands and location it changed at its start and end, and the walk cycle (human.walk) moves
the legs while the human travels. Picking up uses a timed hold (core/grip.py): the object lies
where it is until the hand reaches it, then goes with the hand.

Steps (one action key each, plus optional "frames" for its length):
  walk_to  object or [x, y, z]  ("speed" m/s, "gait" WALK / JOG / RUN / SNEAK, "stop" metres short)
  turn_to  object or point
  pose     a pose from core/posing.py POSES
  reach    object or point, with "limb" (arm.R default)
  look_at  object or point
  aim      object or point ("side" R, "support" true)
  pick_up  object ("side" R)
  release  object (lets go where the hand is)
  hand     a hand preset ("side" BOTH)
  wait     frames
"""

import math

from . import anim, grip, hands, humanoid as H, posing
from .mathutils import Vec3

KINDS = ("walk_to", "turn_to", "pose", "reach", "look_at", "aim", "pick_up", "release", "hand", "wait")
DEFAULT_FRAMES = {"turn_to": 10, "pose": 14, "reach": 14, "look_at": 10, "aim": 14, "pick_up": 14,
                  "release": 8, "hand": 6, "wait": 24}
MAX_STEPS = 200


def _find(scene, name):
    o = next((o for o in scene.objects if o.name == name), None)
    if o is None:
        raise ValueError(f"No object named {name!r}")
    return o


def _point(scene, target, part=None):
    if isinstance(target, (list, tuple)):
        if len(target) < 3:
            raise ValueError("A point needs [x, y, z]")
        return tuple(float(c) for c in target[:3]), None
    o = _find(scene, str(target))
    if o.type == "HUMAN" and part:
        return posing.joint_world(o, part, part == "head"), o
    from .scene_check import Shape
    s = Shape(o)
    if s.lo:
        return tuple((s.lo[i] + s.hi[i]) / 2 for i in range(3)), o
    return tuple(o.location), o


class _State:
    """What the human looks like now (props), to key before and after each change."""

    def __init__(self, obj):
        self.pose = {k: list(v) for k, v in (obj.props.get("pose") or {}).items()}
        self.hands = {s: dict(v) for s, v in (obj.props.get("hands") or {}).items()}
        self.loc = tuple(obj.location)
        self.rot = tuple(obj.rotation)


def _key_changes(obj, before, t0, t1):
    """Key everything that changed between `before` and now: at t0 the old values, at t1 the new."""
    after = _State(obj)
    keyed = []
    for b in sorted(set(before.pose) | set(after.pose)):
        old = before.pose.get(b, [0.0, 0.0, 0.0])
        new = after.pose.get(b, [0.0, 0.0, 0.0])
        if old != new:
            anim.insert(obj, f"pose.{b}", t0, old)
            anim.insert(obj, f"pose.{b}", t1, new)
            keyed.append(b)
    for side in ("L", "R"):
        old, new = before.hands.get(side, {}), after.hands.get(side, {})
        for k in hands.KEYS:
            a, b = float(old.get(k, 0.0)), float(new.get(k, 0.0))
            if abs(a - b) > 1e-6:
                anim.insert(obj, f"hand.{side}.{k}", t0, a)
                anim.insert(obj, f"hand.{side}.{k}", t1, b)
    for path, a, b in (("location", before.loc, after.loc), ("rotation", before.rot, after.rot)):
        if any(abs(x - y) > 1e-6 for x, y in zip(a, b)):
            anim.insert(obj, path, t0, list(a))
            anim.insert(obj, path, t1, list(b))
            keyed.append(path)
    return keyed


def _facing(obj, point):
    """Z rotation (degrees) that faces `point`, the turn nearest the current one."""
    dx, dy = point[0] - obj.location.x, point[1] - obj.location.y
    if math.hypot(dx, dy) < 1e-6:
        return obj.rotation.z
    rz = math.degrees(math.atan2(dx, -dy))
    cur = obj.rotation.z
    return rz + 360.0 * round((cur - rz) / 360.0)


def act(scene, obj, steps, start=None):
    """Key `steps` on a human from frame `start` (default: the current frame). Returns per step
    its frames, and the last frame."""
    if obj.type != "HUMAN":
        raise ValueError(f"{obj.name} is not a human")
    if not isinstance(steps, (list, tuple)) or not steps:
        raise ValueError("Give steps: a list like [{\"walk_to\": \"Table\"}, {\"pick_up\": \"Cup\"}]")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"At most {MAX_STEPS} steps at once")
    _check(scene, steps)
    fps = float(getattr(scene, "fps", 24) or 24)
    t = float(scene.frame_current if start is None else start)
    shown = scene.frame_current
    try:
        out = _act(scene, obj, steps, t, fps)
    finally:
        scene.frame_current = shown
    anim.evaluate_scene(scene, shown)     # show the frame we were on, now animated
    return out


def _check(scene, steps):
    """Find mistakes in the list before anything is keyed (a half-keyed list is hard to undo)."""
    names = {o.name for o in scene.objects}
    for n, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValueError(f"Step {n + 1} should be an object like {{\"walk_to\": \"Table\"}}")
        kind = next((k for k in KINDS if k in step), None)
        if kind is None:
            raise ValueError(f"Step {n + 1} {step!r}: say what to do ({', '.join(KINDS)})")
        arg = step[kind]
        if kind in ("walk_to", "turn_to", "reach", "look_at", "aim", "pick_up", "release") and                 isinstance(arg, str) and arg not in names:
            raise ValueError(f"Step {n + 1}: no object named {arg!r}")
        if kind == "pose" and str(arg).upper() not in posing.POSES:
            raise ValueError(f"Step {n + 1}: unknown pose {arg!r}: {', '.join(posing.POSES)}")
        if kind == "hand" and str(arg).upper() not in hands.PRESETS:
            raise ValueError(f"Step {n + 1}: unknown hand preset {arg!r}: {', '.join(hands.PRESETS)}")
        if kind == "reach" and step.get("limb", "arm.R") not in posing.LIMBS:
            raise ValueError(f"Step {n + 1}: limb must be one of {', '.join(posing.LIMBS)}")
        f = step.get("frames")
        if f is not None and (not isinstance(f, (int, float)) or not 0 < f <= 10000):
            raise ValueError(f"Step {n + 1}: frames must be between 1 and 10000")


def _act(scene, obj, steps, t, fps):
    first = t
    log = []
    walked = False
    for n, step in enumerate(steps):
        # things that read "now" (a timed hold) see the frame this step starts on
        scene.frame_current = int(round(t))
        if not isinstance(step, dict):
            raise ValueError(f"Step {n + 1} should be an object like {{\"walk_to\": \"Table\"}}")
        kind = next((k for k in KINDS if k in step), None)
        if kind is None:
            raise ValueError(f"Step {n + 1} {step!r}: say what to do ({', '.join(KINDS)})")
        frames = step.get("frames")
        if frames is not None:
            frames = float(frames)
            if not 0 < frames <= 10000:
                raise ValueError(f"Step {n + 1}: frames must be between 1 and 10000")
        before = _State(obj)
        t0 = t
        note = None
        arg = step[kind]
        if kind == "wait":
            t1 = t0 + float(frames or (arg if isinstance(arg, (int, float)) and arg > 0 else DEFAULT_FRAMES["wait"]))
        elif kind == "walk_to":
            t1, note = _walk(scene, obj, arg, step, t0, fps, frames)
            walked = True
        elif kind == "turn_to":
            p, _ = _point(scene, arg)
            obj.rotation = Vec3(obj.rotation.x, obj.rotation.y, _facing(obj, p))
            t1 = t0 + (frames or DEFAULT_FRAMES[kind])
        elif kind == "pose":
            keep = obj.props.get("hands")
            posing.apply_pose(scene, obj, arg, keep_hands=False)
            if keep is not None and obj.props.get("hands") is None:
                obj.props["hands"] = keep
            t1 = t0 + (frames or DEFAULT_FRAMES[kind])
        elif kind == "reach":
            p, _ = _point(scene, arg)
            short = posing.reach(obj, step.get("limb", "arm.R"), p)
            note = f"{short:.2f} m short" if short > 0.01 else None
            t1 = t0 + (frames or DEFAULT_FRAMES[kind])
        elif kind == "look_at":
            p, _ = _point(scene, arg, "head")
            posing.look_at(obj, p, float(step.get("amount", 1.0)))
            t1 = t0 + (frames or DEFAULT_FRAMES[kind])
        elif kind == "aim":
            p, _ = _point(scene, arg, "chest")
            miss = posing.aim(scene, obj, step.get("side", "R"), p, support=bool(step.get("support", False)))
            note = f"barrel {miss:.2f} m off" if miss is not None and miss > 0.05 else None
            t1 = t0 + (frames or DEFAULT_FRAMES[kind])
        elif kind == "pick_up":
            t1, note = _pick_up(scene, obj, str(arg), step.get("side", "R"), t0, frames, before)
            log.append({"step": n + 1, "do": kind, "from": t0, "to": t1, **({"note": note} if note else {})})
            t = t1
            continue
        elif kind == "release":
            item = _find(scene, str(arg))
            h = item.props.get("held_by") or {}
            if h.get("human") != obj.name:
                raise ValueError(f"Step {n + 1}: {item.name} is not held by {obj.name}")
            grip.let_go_at(item, t0)
            hands.set_values(obj, h.get("side", "R"), hands.PRESETS["OPEN"])
            t1 = t0 + (frames or DEFAULT_FRAMES[kind])
        elif kind == "hand":
            side = step.get("side", "BOTH")
            preset = str(arg).upper()
            if preset not in hands.PRESETS:
                raise ValueError(f"Step {n + 1}: unknown hand preset {arg!r}: {', '.join(hands.PRESETS)}")
            for s in (("L", "R") if side == "BOTH" else (side,)):
                hands.set_values(obj, s, hands.PRESETS[preset])
            t1 = t0 + (frames or DEFAULT_FRAMES[kind])
        if kind not in ("wait", "walk_to"):
            _key_changes(obj, before, t0, t1)
        entry = {"step": n + 1, "do": kind, "from": t0, "to": t1}
        if note:
            entry["note"] = note
        log.append(entry)
        t = t1
    if walked and "locomotion" not in obj.simulations:
        from ..sim import base
        base.add_simulation(obj, "locomotion")
    if t > scene.frame_end:
        scene.frame_end = int(math.ceil(t))
    return {"object": obj.name, "start": first, "end": t, "steps": log}


def _walk(scene, obj, target, step, t0, fps, frames):
    p, o = _point(scene, target)
    start = (obj.location.x, obj.location.y)
    dx, dy = p[0] - start[0], p[1] - start[1]
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return t0 + 1, "already there"
    ux, uy = dx / dist, dy / dist
    stop = step.get("stop")
    if stop is None:
        stop = 0.0
        if o is not None:                         # stop at its edge (along the way we come), not inside it
            from .scene_check import Shape
            s = Shape(o)
            if s.lo:
                hx, hy = (s.hi[0] - s.lo[0]) / 2, (s.hi[1] - s.lo[1]) / 2
                stop = abs(ux) * hx + abs(uy) * hy + (0.45 if o.type == "HUMAN" else 0.22) * H.rig_of(obj).k
    go = max(0.0, dist - float(stop))
    if go < 1e-3:
        return t0 + 1, "already there"
    end = (start[0] + ux * go, start[1] + uy * go)
    # turn to face the way, then walk
    turn = 8.0
    before = _State(obj)
    obj.rotation = Vec3(obj.rotation.x, obj.rotation.y, _facing(obj, (end[0], end[1], 0.0)))
    _key_changes(obj, before, t0, t0 + turn)
    speed = {"WALK": 1.4, "JOG": 2.6, "RUN": 4.0, "SNEAK": 0.7}.get(str(step.get("gait", "WALK")).upper(), 1.4)
    speed = float(step.get("speed", speed))
    if not 0.05 <= speed <= 15:
        raise ValueError("speed must be between 0.05 and 15 m/s")
    length = frames or max(4.0, float(round(go / speed * fps)))
    before = _State(obj)
    obj.location = Vec3(end[0], end[1], obj.location.z)
    _key_changes(obj, before, t0 + turn, t0 + turn + length)
    gait = step.get("gait")
    if gait:
        from ..sim import base
        sim = obj.simulations.get("locomotion") or base.add_simulation(obj, "locomotion")
        sim.settings["gait"] = str(gait).title()
    return t0 + turn + length, f"{go:.1f} m"


def _pick_up(scene, obj, name, side, t0, frames, before):
    item = _find(scene, name)
    if item is obj:
        raise ValueError("A person cannot pick themselves up")
    h = item.props.get("held_by")
    if h and h.get("human") != obj.name:
        raise ValueError(f"{item.name} is held by {h.get('human')}")
    p, _ = _point(scene, name)
    shoulder = posing.joint_world(obj, f"upper_arm.{side}")
    r = H.rig_of(obj)
    arm = r.length(f"upper_arm.{side}") + r.length(f"forearm.{side}")
    # lean forward (spine and chest) until it is within reach, for things low down
    lean = 0.0
    while math.dist(shoulder, p) > arm * 0.98 and lean < 70:
        lean += 7.0
        pose = dict(obj.props.get("pose") or {})
        for b, share in (("spine", 0.6), ("chest", 0.4)):
            base = before.pose.get(b, [0.0, 0.0, 0.0])
            pose[b] = [base[0] + lean * share, base[1], base[2]]
        obj.props["pose"] = pose
        shoulder = posing.joint_world(obj, f"upper_arm.{side}")
    if math.dist(shoulder, p) > arm * 1.15 + 0.1:
        raise ValueError(f"{item.name} is {math.dist(shoulder, p):.1f} m from {obj.name}'s shoulder (an arm is "
                         f"{arm:.2f} m): add a walk_to step first")
    reach_t = frames or DEFAULT_FRAMES["pick_up"]
    # 1) reach: the hand opens and goes to the object (the wrist stops a palm short of its middle)
    hands.set_values(obj, side, hands.PRESETS["OPEN"])
    k = r.k
    d = [p[i] - shoulder[i] for i in range(3)]
    n = math.sqrt(sum(c * c for c in d)) or 1.0
    wrist = tuple(p[i] - d[i] / n * 0.07 * k for i in range(3))
    short = posing.reach(obj, f"arm.{side}", wrist)
    _key_changes(obj, before, t0, t0 + reach_t)
    t1 = t0 + reach_t
    # 2) close the fingers on it and take it from this frame on. Something with a known grip (a gun)
    # settles into the hand the right way round as the fingers close.
    grabbed = _State(obj)
    lying = item.matrix_world()
    loc, rot, scl = item.location.copy(), item.rotation.copy(), item.scale.copy()
    if grip.grip_spec(item) is not None:
        try:
            grip.align(obj, item, side)
            grip.snap(obj, item, side)
        except ValueError:
            item.location, item.rotation, item.scale = loc, rot, scl
    try:
        grip.grip(obj, item, side)
    except ValueError:
        hands.set_values(obj, side, hands.PRESETS["GRIP"])
    _key_changes(obj, grabbed, t1, t1 + 4)
    grip.attach(obj, item, side, from_frame=t1 + 2, rest=lying)
    item.location, item.rotation, item.scale = loc, rot, scl     # it lies where it was until then
    # 3) stand up straight and bring it up in front of the body
    lifted = _State(obj)
    if lean:
        pose = dict(obj.props.get("pose") or {})
        for b in ("spine", "chest"):
            if b in before.pose:
                pose[b] = list(before.pose[b])
            else:
                pose.pop(b, None)
        obj.props["pose"] = pose
    carry = posing.joint_world(obj, "chest")
    fx, fy = _front_xy(obj)
    sx = 0.18 * k * (1 if side == "L" else -1)
    lx, ly = obj.matrix_world().transform_dir((1.0, 0.0, 0.0)).x, obj.matrix_world().transform_dir((1.0, 0.0, 0.0)).y
    spot = (carry[0] + fx * 0.32 * k + lx * sx, carry[1] + fy * 0.32 * k + ly * sx, carry[2] - 0.12 * k)
    posing.reach(obj, f"arm.{side}", spot)
    _key_changes(obj, lifted, t1 + 4, t1 + 4 + reach_t)
    note = f"hand {short:.2f} m short of it" if short > 0.02 else None
    return t1 + 4 + reach_t, note


def _front_xy(obj):
    f = obj.matrix_world().transform_dir((0.0, -1.0, 0.0))
    n = math.hypot(f.x, f.y) or 1.0
    return f.x / n, f.y / n

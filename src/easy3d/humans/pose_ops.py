"""Posing by goals: reach, look at, aim, and the pose library (core/posing.py)."""

from ..core import anim, events, hands, posing
from ..core.operators import BOOL, NUMBER, STRING, VEC3, described, enum, operator, schema
from ..sim.human_ops import HUMAN, human

TARGET = described(STRING, "An object to go to (its origin)")
POINT = described(VEC3, "A world point [x, y, z] (instead of target)")
KEY = described(NUMBER, "frame to key the changed bones at")


def _point(ctx, target=None, point=None, part=None):
    """The point to go to: `point`, or the target object's origin; for a human target, `part`
    ("chest" or "head") of its current pose."""
    if point is not None:
        return tuple(float(c) for c in point)[:3]
    if target:
        obj = next((o for o in ctx.scene.objects if o.name == target), None)
        if obj is None:
            raise ValueError(f"No object named {target}")
        if obj.type == "HUMAN" and part:
            return posing.joint_world(obj, "chest" if part == "chest" else "head", end=part == "head")
        m = obj.matrix_world()
        return (m.m[3], m.m[7], m.m[11])
    raise ValueError("Give a target object or a point [x, y, z]")


def _key(obj, bones, frame, with_hands=False):
    if frame is None:
        return
    for b in bones:
        anim.insert(obj, f"pose.{b}", float(frame))
    if obj.props.get("pose_drop") is not None or "location" in anim.curves(obj):
        anim.insert(obj, "location", float(frame))
    if with_hands:
        for side in ("L", "R"):
            for k in hands.KEYS:
                anim.insert(obj, f"hand.{side}.{k}", float(frame))


def _changed(before, after):
    return sorted(b for b in set(before) | set(after) if before.get(b) != after.get(b))


@operator("human.pose_preset", "Pose Preset",
          "Put a human in a ready-made pose that fits its body: " + ", ".join(
              f"{k} ({v[1].lower()})" for k, v in posing.POSES.items()) +
          ". Bent-leg poses keep the feet on the floor (the human moves up or down). keyframe: key the pose. "
          "keep_hands: keep the current finger shapes.",
          params=schema(["pose"], object=HUMAN, pose=enum(*posing.POSES), keyframe=KEY, keep_hands=BOOL))
def op_pose_preset(ctx, object=None, pose=None, keyframe=None, keep_hands=False):
    obj = human(ctx, object)
    before = dict(obj.props.get("pose") or {})
    after = posing.apply_pose(ctx.scene, obj, pose, keep_hands=bool(keep_hands))
    _key(obj, sorted(set(before) | set(after)), keyframe, with_hands=not keep_hands)
    events.emit("object")
    return {"object": obj.name, "pose": str(pose).upper(), "bones": after,
            "location": [round(c, 4) for c in obj.location]}


@operator("human.reach", "Reach",
          "Bend a human's arm or leg so the hand (wrist) or foot (ankle) reaches a point: limb arm.L, arm.R, "
          "leg.L or leg.R; target (an object) or point [x, y, z]. pole: the way the elbow or knee points, in the "
          "human's own axes (default: elbows back and out, knees forward). Returns how far short it fell "
          "(0 when reached). Use it to put hands on handles, tables, other people.",
          params=schema(["limb"], object=HUMAN, limb=enum(*posing.LIMBS), target=TARGET, point=POINT,
                        pole=described(VEC3, "direction the elbow / knee points (human's axes)"), keyframe=KEY))
def op_reach(ctx, object=None, limb=None, target=None, point=None, pole=None, keyframe=None):
    obj = human(ctx, object)
    p = _point(ctx, target, point)
    before = dict(obj.props.get("pose") or {})
    short = posing.reach(obj, limb, p, pole=pole)
    _key(obj, _changed(before, obj.props.get("pose") or {}), keyframe)
    events.emit("object")
    end = posing.LIMBS[limb][2]
    return {"object": obj.name, "limb": limb, "short_by_m": round(short, 3),
            "reached": short < 0.01, "end": [round(c, 4) for c in posing.joint_world(obj, end)]}


@operator("human.look_at", "Look At",
          "Turn a human's head and neck towards an object or point (another human: their face) (up to 80 degrees left / right, 55 up / down; "
          "amount 0..1 turns part of the way). keyframe: key the head and neck.",
          params=schema(object=HUMAN, target=TARGET, point=POINT,
                        amount={"type": "number", "minimum": 0, "maximum": 1}, keyframe=KEY))
def op_look_at(ctx, object=None, target=None, point=None, amount=1.0, keyframe=None):
    obj = human(ctx, object)
    out = posing.look_at(obj, _point(ctx, target, point, "head"), float(amount if amount is not None else 1.0))
    _key(obj, ("neck", "head"), keyframe)
    events.emit("object")
    return dict(out, object=obj.name)


@operator("human.aim", "Aim",
          "Point a human's arm at an object or point (another human: their chest); if that hand holds a gun (human.hold) its barrel is put on "
          "the target, and support=true brings the other hand onto the gun. The head looks along. Returns "
          "miss_m: how far the barrel line passes from the target.",
          params=schema(object=HUMAN, side=enum("L", "R"), target=TARGET, point=POINT, support=BOOL, keyframe=KEY))
def op_aim(ctx, object=None, side="R", target=None, point=None, support=False, keyframe=None):
    obj = human(ctx, object)
    before = dict(obj.props.get("pose") or {})
    miss = posing.aim(ctx.scene, obj, side or "R", _point(ctx, target, point, "chest"), support=bool(support))
    _key(obj, _changed(before, obj.props.get("pose") or {}), keyframe, with_hands=bool(support))
    events.emit("object")
    out = {"object": obj.name, "side": side or "R"}
    if miss is not None:
        out["miss_m"] = round(miss, 3)
    else:
        out["note"] = "No gun in that hand: the arm points at the target (human.hold puts one in it)"
    return out


@operator("human.pose_mirror", "Mirror Pose",
          "Copy one side of a human's pose (arms, legs, fingers) to the other, mirrored. from_side L or R.",
          params=schema(object=HUMAN, from_side=enum("L", "R"), keyframe=KEY))
def op_pose_mirror(ctx, object=None, from_side="L", keyframe=None):
    obj = human(ctx, object)
    before = dict(obj.props.get("pose") or {})
    pose = posing.mirror(obj, from_side or "L")
    _key(obj, _changed(before, pose), keyframe)
    events.emit("object")
    return {"object": obj.name, "pose": pose}


@operator("human.act", "Act",
          "Animate a person with a list of actions, keyed one after another from `start` (default: the current "
          "frame). Each step is an object with one action: {\"walk_to\": object or [x,y,z], \"gait\": WALK/JOG/RUN/"
          "SNEAK, \"speed\": m/s, \"stop\": m short}, {\"turn_to\": ...}, {\"pose\": WAVE/HANDS_UP/CROUCH/...}, "
          "{\"reach\": target, \"limb\": \"arm.R\"}, {\"look_at\": target}, {\"aim\": target, \"support\": true}, "
          "{\"pick_up\": object, \"side\": \"R\"} (reaches, grips, and the object goes with the hand from then on), "
          "{\"release\": object}, {\"hand\": FIST/OPEN/POINT/...}, {\"wait\": frames}. Any step can have \"frames\" "
          "(its length). Walking uses the walk cycle. Returns each step's frames; render_views at those frames to "
          "check.",
          params=schema(["steps"], object=HUMAN,
                        steps={"type": "array", "items": {"type": "object"}, "minItems": 1, "maxItems": 200},
                        start=described(NUMBER, "first frame (default: the current frame)")))
def op_act(ctx, object=None, steps=None, start=None):
    from ..core import actions
    obj = human(ctx, object)
    out = actions.act(ctx.scene, obj, steps, start)
    events.emit("object")
    events.emit("scene")
    return out

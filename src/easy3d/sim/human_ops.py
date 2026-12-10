"""Human operators for agents and the UI: body shape, poses, motion capture (core/humanoid.py,
core/mocap.py). Ragdoll, muscle and crowd operators live with their simulations."""

from ..core import anim, events, humanoid, mocap
from ..core.operators import BOOL, INTEGER, NUMBER, STRING, VEC3, described, enum, operator, schema

HUMAN = described(STRING, "Human object; default: the active object")
BONE = described(STRING, "Bone: " + ", ".join(humanoid.BONES))


def human(ctx, name=None):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if obj.type != "HUMAN":
        raise ValueError(f"{obj.name} is not a human (object.add kind=HUMAN)")
    return obj


def _bone(name):
    if name not in humanoid.INDEX:
        raise ValueError(f"Unknown bone {name!r}: {', '.join(humanoid.BONES)}")
    return name


@operator("human.set", "Human Body",
          "Set a human's body: height in metres (default 1.8) and build (width factor, default 1; 0.8 slim, "
          "1.2 broad). The skeleton, skin and ragdoll follow.",
          params=schema(object=HUMAN, height=described(NUMBER, "metres (0.5..2.5)"),
                        build=described(NUMBER, "width factor (0.6..1.6)")))
def op_set(ctx, object=None, height=None, build=None):
    obj = human(ctx, object)
    if height is not None:
        obj.props["height"] = max(0.5, min(2.5, float(height)))
    if build is not None:
        obj.props["build"] = max(0.6, min(1.6, float(build)))
    events.emit("object")
    return {"object": obj.name, "height": float(obj.props.get("height", 1.8)),
            "build": float(obj.props.get("build", 1.0))}


@operator("human.pose", "Pose Bones",
          "Rotate a human's bones. pose maps bone -> [x, y, z] Euler degrees about the object's own axes as they "
          "are at rest, turning the bone around its joint (children follow): the human faces -Y with its left at "
          "+X, so thigh.L [-60, 0, 0] lifts the left leg forward, shin.L [90, 0, 0] bends the knee, "
          "upper_arm.R [0, 80, 0] raises the right arm sideways, forearm.L [-90, 0, 0] bends the left elbow, "
          "head [0, 0, 30] turns the head to its left. keyframe: also key the posed bones at that frame. "
          "replace: unlisted bones go back to rest.",
          params=schema(["pose"], object=HUMAN,
                        pose={"type": "object", "additionalProperties": VEC3,
                              "description": "bone -> [x, y, z] degrees"},
                        keyframe=described(NUMBER, "frame to key the posed bones at"),
                        replace=BOOL))
def op_pose(ctx, object=None, pose=None, keyframe=None, replace=False):
    obj = human(ctx, object)
    new = {} if replace else dict(obj.props.get("pose") or {})
    for name, rot in (pose or {}).items():
        new[_bone(name)] = [float(c) for c in rot][:3]
    obj.props["pose"] = new
    if keyframe is not None:
        for name in (pose or {}):
            anim.insert(obj, f"pose.{name}", float(keyframe))
    events.emit("object")
    return {"object": obj.name, "pose": {k: list(v) for k, v in new.items()}}


@operator("human.pose_reset", "Reset Pose",
          "Put a human's bones back to the rest pose (keyed pose channels stay; clear_keys removes them too).",
          params=schema(object=HUMAN, clear_keys=BOOL))
def op_pose_reset(ctx, object=None, clear_keys=False):
    obj = human(ctx, object)
    obj.props.pop("pose", None)
    if clear_keys:
        for path in [p for p in anim.curves(obj) if p.startswith("pose.")]:
            anim.clear(obj, path)
    events.emit("object")
    return {"object": obj.name}


@operator("human.bones", "Human Bones",
          "A human's bones now: per bone its parent, its joint (head) and end (tail) in world space and its pose "
          "rotation.",
          params=schema(object=HUMAN))
def op_bones(ctx, object=None):
    obj = human(ctx, object)
    m = obj.matrix_world()
    pose = obj.props.get("pose") or {}
    out = {}
    for name, (head, tail) in humanoid.joints(obj).items():
        parent = humanoid.PARENT[humanoid.INDEX[name]]
        out[name] = {"parent": humanoid.BONES[parent] if parent >= 0 else None,
                     "head": [round(c, 4) for c in m.transform3(head)],
                     "tail": [round(c, 4) for c in m.transform3(tail)],
                     "rotation": [round(float(c), 3) for c in pose.get(name, (0.0, 0.0, 0.0))]}
    return {"object": obj.name, "bones": out, "ragdoll": getattr(obj, "_ragdoll_pose", None) is not None}


@operator("human.mocap_search", "Search Motion Capture",
          "Find motion capture clips in the library (CMU: walks, runs, jumps, dances, sports, fights...) by words "
          "in their description. Returns ids for human.mocap_apply.",
          params=schema(query=STRING, limit=INTEGER))
def op_mocap_search(ctx, query="", limit=20):
    clips = mocap.search(query, max(1, min(200, int(limit))))
    return {"clips": clips, "library": len(mocap.manifest())}


@operator("human.mocap_apply", "Apply Motion Capture",
          "Play a motion capture clip on a human, retargeted to its body: clip is a library id (human.mocap_search) "
          "or an .amc file path (its .asf beside it). frame_start: the scene frame the clip starts on; speed; loop "
          "repeats it carrying the walk forward; root_motion false plays it in place; weight 0..1 blends with the "
          "keyed pose (keyable as props.mocap_weight). The keyed pose adds on top of the clip.",
          params=schema(["clip"], object=HUMAN, clip=STRING, frame_start=NUMBER, speed=NUMBER, loop=BOOL,
                        root_motion=BOOL, weight=NUMBER))
def op_mocap_apply(ctx, object=None, clip=None, frame_start=None, speed=None, loop=None, root_motion=None,
                   weight=None):
    obj = human(ctx, object)
    c = mocap.clip_for(clip, humanoid.rig_of(obj))   # raises for unknown clips
    p = obj.props
    p["mocap"] = str(clip)
    p["mocap_start"] = float(ctx.scene.frame_start if frame_start is None else frame_start)
    for key, value in (("mocap_speed", speed), ("mocap_weight", weight)):
        if value is not None:
            p[key] = float(value)
        else:
            p.setdefault(key, 1.0)
    p["mocap_loop"] = bool(loop) if loop is not None else bool(p.get("mocap_loop", False))
    p["mocap_root_motion"] = bool(root_motion) if root_motion is not None else bool(p.get("mocap_root_motion", True))
    obj._fps = ctx.scene.fps
    obj._frame = float(ctx.scene.frame_current)
    events.emit("object")
    seconds = c.duration / max(1e-6, float(p["mocap_speed"]))
    return {"object": obj.name, "clip": p["mocap"], "frames": int(round(seconds * ctx.scene.fps)) + 1,
            "seconds": round(seconds, 3), "distance": round(_distance(c), 3)}


def _distance(c):
    a, b = c.roots[0], c.roots[-1]
    return ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5


@operator("human.mocap_clear", "Clear Motion Capture", "Stop a human playing a motion capture clip.",
          params=schema(object=HUMAN))
def op_mocap_clear(ctx, object=None):
    obj = human(ctx, object)
    for key in [k for k in obj.props if k.startswith("mocap")]:
        del obj.props[key]
    events.emit("object")
    return {"object": obj.name}


@operator("human.mocap_bake", "Bake Motion Capture to Keys",
          "Turn a human's clip into keyframes on its bones (pose.<bone>) and location, one key every `step` "
          "frames over the clip, then stop playing the clip, so it can be edited like any animation.",
          params=schema(object=HUMAN, step=INTEGER))
def op_mocap_bake(ctx, object=None, step=1):
    obj = human(ctx, object)
    if not obj.props.get("mocap"):
        raise ValueError(f"{obj.name} plays no motion capture clip")
    r = humanoid.rig_of(obj)
    c = mocap.clip_for(obj.props["mocap"], r)
    obj._fps = ctx.scene.fps
    start = float(obj.props.get("mocap_start", ctx.scene.frame_start))
    speed = max(1e-6, float(obj.props.get("mocap_speed", 1.0)))
    last = start + c.duration / speed * ctx.scene.fps
    m = obj.matrix_world()
    base = obj.location
    frames = []
    f = start
    while f <= last + 1e-6:   # sample everything first: the new keys must not feed back
        frames.append((f, humanoid.bone_transforms(obj, f)))
        f += max(1, int(step))
    near = {}
    for f, (R, t) in frames:
        local = humanoid.to_locals(R)
        root = humanoid.mvec(R[0], r.head[0])
        root = (root[0] + t[0][0] - r.head[0][0], root[1] + t[0][1] - r.head[0][1], root[2] + t[0][2] - r.head[0][2])
        for i, name in enumerate(humanoid.BONES):
            e = humanoid.matrix_euler(local[i])
            prev = near.get(name)
            if prev is not None:   # keep angles continuous
                e = tuple(v + 360.0 * round((p - v) / 360.0) for v, p in zip(e, prev))
            near[name] = e
            anim.insert(obj, f"pose.{name}", f, list(e))
        world = m.transform_dir(root)
        anim.insert(obj, "location", f, [base.x + world.x, base.y + world.y, base.z + world.z])
    keyed = len(frames)
    for key in [k for k in obj.props if k.startswith("mocap")]:
        del obj.props[key]
    events.emit("object")
    return {"object": obj.name, "keys": keyed, "frames": [frames[0][0], frames[-1][0]] if frames else []}


# -- ragdoll ---------------------------------------------------------------------------------------------
ACTIVATE = {"START": "Start", "FRAME": "Frame", "IMPACT": "Impact"}


@operator("human.ragdoll", "Ragdoll",
          "Give a human a ragdoll (or change it): it follows its animation until it activates, then falls and "
          "collides as jointed rigid parts. activate_on START (limp from the first frame), FRAME (at "
          "activate_frame) or IMPACT (a bullet, or anything hitting it faster than 2 m/s; the default). "
          "stiffness 0..1: muscles pulling toward the animated pose (0 limp, 0.3 stumbling, 1 nearly holds "
          "it); damping: joint friction; mass in kg; blend_from_animation keeps the animation's momentum. It "
          "lands on the scene's meshes, rigid bodies and Collision objects. scene.frame_set plays it.",
          params=schema(object=HUMAN, activate_on=enum(*ACTIVATE), activate_frame=INTEGER,
                        stiffness=described(NUMBER, "0..1 (default 0.3)"),
                        damping=described(NUMBER, "joint friction (default 0.5)"),
                        mass=described(NUMBER, "kg (default 75)"), blend_from_animation=BOOL))
def op_ragdoll(ctx, object=None, activate_on=None, activate_frame=None, stiffness=None, damping=None, mass=None,
               blend_from_animation=None):
    from . import base
    obj = human(ctx, object)
    sim = base.add_simulation(obj, "ragdoll")
    st = sim.settings
    if activate_on is not None:
        key = str(activate_on).upper()
        if key not in ACTIVATE:
            raise ValueError(f"activate_on: {', '.join(ACTIVATE)}")
        st["activate_on"] = ACTIVATE[key]
    if activate_frame is not None:
        st["activate_frame"] = int(activate_frame)
    for key, value, lo, hi in (("joint_stiffness", stiffness, 0.0, 1.0), ("joint_damping", damping, 0.0, 10.0),
                               ("body_mass_kg", mass, 1.0, 1000.0)):
        if value is not None:
            st[key] = max(lo, min(hi, float(value)))
    if blend_from_animation is not None:
        st["blend_from_animation"] = bool(blend_from_animation)
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}


@operator("human.ragdoll_state", "Ragdoll State",
          "Whether a human's ragdoll has activated by the current frame (and on which frame), and where its "
          "pelvis and head are (world).",
          params=schema(object=HUMAN))
def op_ragdoll_state(ctx, object=None):
    from . import rigid
    obj = human(ctx, object)
    if "ragdoll" not in obj.simulations:
        raise ValueError(f"{obj.name} has no ragdoll (human.ragdoll)")
    state = rigid.world(ctx.scene).ragdoll_state(obj) if rigid.available() else None
    active, since = state if state else (False, None)
    active = active and getattr(obj, "_ragdoll_pose", None) is not None
    m = obj.matrix_world()
    j = humanoid.joints(obj)
    return {"object": obj.name, "active": bool(active), "activated_frame": since if active else None,
            "pelvis": [round(c, 4) for c in m.transform3(j["pelvis"][0])],
            "head": [round(c, 4) for c in m.transform3(j["head"][1])]}


@operator("human.ragdoll_remove", "Remove Ragdoll", "Take a human's ragdoll away (it only follows its animation).",
          params=schema(object=HUMAN))
def op_ragdoll_remove(ctx, object=None):
    obj = human(ctx, object)
    obj.simulations.pop("ragdoll", None)
    obj._ragdoll_pose = None
    events.emit("simulation")
    return {"object": obj.name}


# -- muscle / skin -----------------------------------------------------------------------------------
@operator("human.muscle", "Muscle / Skin",
          "Give a human soft tissue (or change it): jiggle (0..1+, how far the belly, chest, glutes, thighs and "
          "upper arms swing when the body starts, stops, lands or is hit), fat_layer (0..1, how much of the "
          "body is soft), muscle_stiffness (0..1, quicker smaller wobbles), damping (0..1, how soon they settle) "
          "and bulge (0..1, biceps and calves swelling as elbows and knees bend). remove=true takes it away. "
          "Joints always keep their volume when bent.",
          params=schema(object=HUMAN, jiggle=NUMBER, fat_layer=NUMBER, muscle_stiffness=NUMBER, damping=NUMBER,
                        bulge=NUMBER, remove=BOOL))
def op_muscle(ctx, object=None, jiggle=None, fat_layer=None, muscle_stiffness=None, damping=None, bulge=None,
              remove=False):
    from . import base
    obj = human(ctx, object)
    if remove:
        obj.simulations.pop("muscle", None)
        obj._jiggle = None
        events.emit("simulation")
        return {"object": obj.name, "removed": True}
    st = base.add_simulation(obj, "muscle").settings
    for key, value in (("jiggle", jiggle), ("fat_layer", fat_layer), ("muscle_stiffness", muscle_stiffness),
                       ("damping", damping), ("bulge", bulge)):
        if value is not None:
            st[key] = max(0.0, min(3.0 if key == "jiggle" else 1.0, float(value)))
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}

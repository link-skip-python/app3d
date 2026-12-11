"""Human operators for agents and the UI: body shape, poses, motion capture (core/humanoid.py,
core/mocap.py). Ragdoll, muscle and crowd operators live with their simulations."""

import math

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


# -- crowds and procedural walking -------------------------------------------------------------------
BEHAVIORS = {"WANDER": "Wander", "GO_TO_GOAL": "Go To Goal", "GOAL": "Go To Goal", "FLEE": "Flee",
             "FOLLOW_PATH": "Follow Path", "PATH": "Follow Path"}
GAITS = {"WALK": "Walk", "JOG": "Jog", "RUN": "Run", "SNEAK": "Sneak"}


def _crowd(ctx, name=None):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if "crowd" not in obj.simulations:
        if obj.type == "HUMAN" and obj.props.get("crowd"):
            return _crowd(ctx, obj.props["crowd"])
        raise ValueError(f"{obj.name} is not a crowd emitter (object.add kind=CROWD)")
    return obj


def _choice(table, value, what):
    key = str(value).upper().replace(" ", "_")
    if key not in table:
        raise ValueError(f"{what}: {', '.join(sorted(set(table.values())))}")
    return table[key]


@operator("crowd.set", "Crowd",
          "Set up a crowd emitter (object.add kind=CROWD) and make its agents: agent_count humans spawned within "
          "spawn_radius metres of it, walking at walk_speed m/s (each a little faster or slower: "
          "speed_variation) and keeping avoidance_radius metres from each other and from obstacles (the "
          "scene's meshes standing in the way). behavior WANDER (roam), GO_TO_GOAL (walk to the goal object "
          "and gather round it), FLEE (run from the goal object, or the emitter) or FOLLOW_PATH (walk path: "
          "object names separated by commas, in order, looping). gait WALK, JOG, RUN or SNEAK. seed varies "
          "the spawn spots, bodies and choices. scene.frame_set plays it; agents walk with a procedural gait.",
          params=schema(object=described(STRING, "Crowd emitter; default: the active object"),
                        agent_count=INTEGER, spawn_radius=NUMBER, walk_speed=NUMBER, speed_variation=NUMBER,
                        avoidance_radius=NUMBER, behavior=enum("WANDER", "GO_TO_GOAL", "FLEE", "FOLLOW_PATH"),
                        goal=STRING, path=STRING, gait=enum(*GAITS), height_variation=NUMBER, seed=INTEGER,
                        bodies=enum("MANNEQUINS", "AVATARS", "PEOPLE",
                                    description="MANNEQUINS; AVATARS: random downloaded Rocketbox avatars "
                                                "(download: how many random ones to fetch first); PEOPLE: "
                                                "random blank bodies in swimwear (humans/shape.py)"),
                        download=INTEGER))
def op_crowd_set(ctx, object=None, agent_count=None, spawn_radius=None, walk_speed=None, speed_variation=None,
                 avoidance_radius=None, behavior=None, goal=None, path=None, gait=None, height_variation=None,
                 seed=None, bodies=None, download=0):
    from . import crowd as C
    obj = _crowd(ctx, object)
    st = obj.simulations["crowd"].settings
    if agent_count is not None:
        st["agent_count"] = max(0, min(500, int(agent_count)))
    for key, value, lo, hi in (("spawn_radius", spawn_radius, 0.5, 500.0), ("walk_speed", walk_speed, 0.0, 12.0),
                               ("speed_variation", speed_variation, 0.0, 1.0),
                               ("avoidance_radius", avoidance_radius, 0.1, 3.0),
                               ("height_variation", height_variation, 0.0, 0.3)):
        if value is not None:
            st[key] = max(lo, min(hi, float(value)))
    if behavior is not None:
        st["behavior"] = _choice(BEHAVIORS, behavior, "behavior")
    if gait is not None:
        st["gait"] = _choice(GAITS, gait, "gait")
    for key, value in (("goal", goal), ("path", path)):
        if value is not None:
            st[key] = str(value)
    if seed is not None:
        st["seed"] = int(seed)
    if bodies is not None:
        st["bodies"] = _choice({"MANNEQUINS": "Mannequins", "AVATARS": "Avatars", "PEOPLE": "People"}, bodies,
                               "bodies")
    if download:
        import random
        from ..humans import rocketbox
        missing = [i["name"] for i in rocketbox.search(age="adult") if not i["textured"]]
        for name in random.Random(int(st["seed"])).sample(missing, min(len(missing), max(0, int(download)))):
            rocketbox.fetch(name)
    made = C.populate(ctx.scene, obj)
    events.emit("simulation")
    return {"object": obj.name, "agents": [o.name for o in made], "settings": dict(st)}


@operator("crowd.state", "Crowd State",
          "Where a crowd's agents are at the current frame: name, world xy, heading (degrees about Z; 0 faces "
          "-Y) and speed (m/s); plus the closest any two agents come right now.",
          params=schema(object=described(STRING, "Crowd emitter (or one of its agents); default: the active object")))
def op_crowd_state(ctx, object=None):
    from . import crowd as C
    obj = _crowd(ctx, object)
    r = C.run(ctx.scene, obj)
    if r is None:
        return {"object": obj.name, "agents": []}
    states = r.at(ctx.scene.frame_current)
    names = [ref().name if ref() else None for ref in r.members]
    closest = min((math.dist(a[:2], b[:2]) for k, a in enumerate(states) for b in states[k + 1:]), default=None)
    return {"object": obj.name, "frame": ctx.scene.frame_current,
            "agents": [{"name": n, "xy": [round(s[0], 3), round(s[1], 3)], "heading": round(s[2], 1),
                        "speed": round(s[3], 3)} for n, s in zip(names, states)],
            "closest": round(closest, 3) if closest is not None else None,
            "obstacles": len(r.polys)}


@operator("crowd.clear", "Remove Crowd Agents", "Delete a crowd's agents (the emitter stays; crowd.set makes them again).",
          params=schema(object=described(STRING, "Crowd emitter; default: the active object")), destructive=True)
def op_crowd_clear(ctx, object=None):
    from . import crowd as C
    obj = _crowd(ctx, object)
    gone = C.agents(ctx.scene, obj)
    for o in gone:
        ctx.scene.unlink(o)
    C._CACHE.pop(id(obj), None)
    events.emit("simulation")
    return {"object": obj.name, "removed": [o.name for o in gone]}


@operator("human.walk", "Procedural Walk",
          "Make a human walk along its keyed location: a walk, jog, run or sneak cycle (gait) whose pace follows "
          "how fast it moves, with feet that do not skate; it stands when it stops. stride_length in metres (0 = "
          "from its height), arm_swing 0..2. Key the location (and rotation, to face the way it walks) with "
          "anim.keyframe_insert. remove=true stops it.",
          params=schema(object=HUMAN, gait=enum(*GAITS), stride_length=NUMBER, arm_swing=NUMBER, remove=BOOL))
def op_walk(ctx, object=None, gait=None, stride_length=None, arm_swing=None, remove=False):
    from . import base
    obj = human(ctx, object)
    if remove:
        obj.simulations.pop("locomotion", None)
        events.emit("simulation")
        return {"object": obj.name, "removed": True}
    st = base.add_simulation(obj, "locomotion").settings
    if gait is not None:
        st["gait"] = _choice(GAITS, gait, "gait")
    if stride_length is not None:
        st["stride_length"] = max(0.0, min(3.0, float(stride_length)))
    if arm_swing is not None:
        st["arm_swing"] = max(0.0, min(2.0, float(arm_swing)))
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}

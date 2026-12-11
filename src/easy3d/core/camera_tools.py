"""Camera tools: aim, shake, orbit, dolly and focus pulls.

* Track To (``props["track_to"]`` = an object's name): the object turns to look at the target
  every frame (cameras and lights look down their local -Z with +Y up; others point -Y at it),
  keeping any shake (noise modifiers on rotation) on top. ``track_roll`` tilts it (degrees).
* Focus (``props["focus_object"]``): depth of field focuses on that object as it moves.
* Shake: noise modifiers on rotation and location (core/anim.py) at preset strengths, optionally
  for a frame range with a fade (an explosion's jolt).
* Orbit and dolly: keyframed moves (a circle round a point; a push in or pull out, optionally a
  dolly zoom whose lens keeps the subject the same size while the background stretches).
"""

import math

from . import anim
from .mathutils import Vec3

SHAKES = {     # rotation degrees, location metres, frames per wobble
    "HANDHELD": (0.35, 0.006, 22.0),
    "WALK": (0.9, 0.02, 12.0),
    "RUN": (2.2, 0.05, 6.0),
    "VEHICLE": (0.6, 0.015, 3.0),
    "EARTHQUAKE": (3.0, 0.08, 2.5),
    "EXPLOSION": (5.0, 0.12, 2.0),
}


MAX_ORBIT = 36000.0   # degrees: 100 turns (a key every 30 degrees)


def _find(scene_objects, name):
    return next((o for o in scene_objects if o.name == name), None) if name else None


def aim(eye, target, roll=0.0, kind="CAMERA"):
    """Euler XYZ degrees that point an object at `target` from `eye`. Cameras and lights look down
    local -Z (up +Y); other objects point their -Y (the way humans face) at it, staying upright."""
    dx, dy, dz = target[0] - eye[0], target[1] - eye[1], target[2] - eye[2]
    if kind in ("CAMERA", "LIGHT"):
        rx = math.degrees(math.atan2(math.hypot(dx, dy), -dz))
        rz = math.degrees(math.atan2(-dx, dy)) if abs(dx) + abs(dy) > 1e-12 else 0.0
        return (rx, float(roll), rz) if not roll else _roll(rx, rz, roll)
    rz = math.degrees(math.atan2(dx, -dy)) if abs(dx) + abs(dy) > 1e-12 else 0.0
    return (0.0, 0.0, rz)


def _roll(rx, rz, roll):
    """A camera aimed by (rx, 0, rz) turned about its own view axis: Rz(rz) Rx(rx) Rz_local(roll)
    re-expressed as XYZ Euler."""
    from .mathutils import Mat4
    m = Mat4.rotation_euler(rx, 0.0, rz) @ Mat4.rotation_euler(0.0, 0.0, roll)
    a = m.m
    # R = Rz Ry Rx: r20 = -sin(y)
    y = math.asin(max(-1.0, min(1.0, -a[8])))
    if abs(math.cos(y)) > 1e-6:
        x = math.atan2(a[9], a[10])
        z = math.atan2(a[4], a[0])
    else:
        x, z = math.atan2(-a[6], a[5]), 0.0
    return (math.degrees(x), math.degrees(y), math.degrees(z))


class _TrackTo:
    """anim.MATRIX_HOOKS entry: the aimed rotation at any frame."""

    scene = None   # set by the evaluator: target lookup for matrix_at

    @staticmethod
    def applies(obj):
        return bool(obj.props.get("track_to"))

    def transform(self, obj, frame, loc, rot, scale):
        scene = self.scene
        target = _find(scene.objects, obj.props["track_to"]) if scene is not None else None
        if target is None or target is obj:
            return loc, rot, scale
        t = anim.matrix_at(target, frame) if anim.moves(target) else target.matrix_world()
        at = (t.m[3], t.m[7], t.m[11])
        r = aim(loc, at, float(obj.props.get("track_roll", 0.0)), obj.type)
        off = anim.modifier_offset(obj, "rotation", frame)
        if off:
            r = tuple(a + b for a, b in zip(r, off))
        return loc, Vec3(*r), scale


TRACK = _TrackTo()


class _Evaluator:
    """After the keys and simulations (core/anim.py EVALUATORS): aim tracking objects, focus cameras."""

    @staticmethod
    def evaluate(scene, frame):
        TRACK.scene = scene
        for o in scene.objects:
            if o.props.get("track_to"):
                target = _find(scene.objects, o.props["track_to"])
                if target is not None and target is not o:
                    r = aim(tuple(o.location), tuple(target.location), float(o.props.get("track_roll", 0.0)), o.type)
                    off = anim.modifier_offset(o, "rotation", frame)
                    if off:
                        r = tuple(a + b for a, b in zip(r, off))
                    o.rotation = Vec3(*r)
            if o.type == "CAMERA" and o.props.get("focus_object"):
                target = _find(scene.objects, o.props["focus_object"])
                if target is not None:
                    d = (target.location - o.location).length()
                    o.props["focus_distance"] = round(max(0.05, d), 4)

    @staticmethod
    def moves(scene):
        return any(o.props.get("track_to") or o.props.get("focus_object") for o in scene.objects)


def _register():
    if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
        anim.EVALUATORS.append(_Evaluator())
    if TRACK not in anim.MATRIX_HOOKS:
        anim.MATRIX_HOOKS.append(TRACK)


_register()


# -- moves ---------------------------------------------------------------------------------------------
def shake(obj, preset="HANDHELD", intensity=1.0, frame_start=None, frame_end=None, seed=0, frame=1):
    """Noise on rotation and location (replaces an earlier shake). Returns the strengths used."""
    rot, loc, scale = SHAKES[preset]
    anim.remove_modifiers(obj, "rotation", "NOISE")
    anim.remove_modifiers(obj, "location", "NOISE")
    for path in ("rotation", "location"):
        if not anim.curves(obj).get(path):
            anim.insert(obj, path, frame)
    k = max(0.0, float(intensity))
    common = dict(scale=scale, seed=int(seed), frame_start=frame_start, frame_end=frame_end,
                  blend=4.0 if preset in ("EXPLOSION", "EARTHQUAKE") else 8.0)
    anim.add_modifier(obj, "rotation", "NOISE", strength=rot * k, **common)
    anim.add_modifier(obj, "location", "NOISE", strength=loc * k, octaves=2, **common)
    return {"rotation_deg": rot * k, "location_m": loc * k, "wobble_frames": scale}


def orbit(obj, center, radius, height, frame_start, frame_end, degrees=360.0, start_angle=None):
    """Key a circle round `center` (counter-clockwise seen from above), `height` above it. The
    start angle defaults to where the object is now. Returns the number of keys."""
    cx, cy, cz = center
    if start_angle is None:
        start_angle = math.degrees(math.atan2(obj.location.y - cy, obj.location.x - cx))
    if abs(degrees) > MAX_ORBIT:
        raise ValueError(f"An orbit turns at most {MAX_ORBIT:.0f} degrees ({MAX_ORBIT / 360:.0f} times round)")
    steps = max(2, int(math.ceil(abs(degrees) / 30.0)))
    anim.clear(obj, "location")
    for k in range(steps + 1):
        u = k / steps
        a = math.radians(start_angle + degrees * u)
        f = frame_start + (frame_end - frame_start) * u
        anim.insert(obj, "location", f, [cx + radius * math.cos(a), cy + radius * math.sin(a), cz + height],
                    interpolation="BEZIER")
    # keys on a circle: bezier through them, flat at the ends; make the inside segments linear in
    # angle by sampling densely enough (every 30 degrees keeps the radius within ~1%)
    return steps + 1


def dolly(obj, target, distance_start, distance_end, frame_start, frame_end, zoom=False, ease="EASE_IN_OUT"):
    """Key a straight move toward (or away from) `target` along the current line of sight. With
    zoom (a dolly zoom), the lens is keyed so the target stays the same size."""
    eye = tuple(obj.location)
    d = [eye[i] - target[i] for i in range(3)]
    n = math.sqrt(sum(c * c for c in d)) or 1.0
    d = [c / n for c in d]
    anim.clear(obj, "location")
    for f, dist in ((frame_start, distance_start), (frame_end, distance_end)):
        anim.insert(obj, "location", f, [target[i] + d[i] * dist for i in range(3)], interpolation=ease)
    if zoom and obj.type == "CAMERA":
        lens = float(obj.props.get("lens", 50.0))
        anim.clear(obj, "props.lens")
        anim.insert(obj, "props.lens", frame_start, [lens], interpolation=ease)
        anim.insert(obj, "props.lens", frame_end, [lens * distance_end / max(1e-6, distance_start)], interpolation=ease)
    return {"from": [target[i] + d[i] * distance_start for i in range(3)],
            "to": [target[i] + d[i] * distance_end for i in range(3)]}


# -- operators -----------------------------------------------------------------------------------------
from . import events  # noqa: E402
from .operators import BOOL, INTEGER, NUMBER, STRING, VEC3, described, enum, operator, schema  # noqa: E402

OBJ = described(STRING, "Camera (or any object); default: the scene camera, else the active object")


def _subject(ctx, name):
    s = ctx.scene
    if name:
        o = _find(s.objects, name)
        if o is None:
            raise ValueError(f"No object named {name}")
        return o
    cam = getattr(s, "camera", None)
    if cam is not None and cam in s.objects:
        return cam
    o = next((o for o in s.objects if o.type == "CAMERA"), None) or s.active
    if o is None:
        raise ValueError("No camera in the scene (object.add kind=CAMERA)")
    return o


def _point(ctx, target=None, point=None):
    if target:
        o = _find(ctx.scene.objects, target)
        if o is None:
            raise ValueError(f"No object named {target}")
        return tuple(o.location), o
    if point is not None:
        return tuple(float(c) for c in point), None
    raise ValueError("Give a target object or a point")


def _done(ctx, obj):
    anim.evaluate(obj, ctx.scene.frame_current)
    for ev in anim.EVALUATORS:
        if isinstance(ev, _Evaluator):
            ev.evaluate(ctx.scene, ctx.scene.frame_current)
    events.emit("scene")
    events.emit("frame", ctx.scene.frame_current)


@operator("camera.track_to", "Track To",
          "Make an object (a camera by default) keep looking at a target object as either moves; roll tilts "
          "it about the view axis (degrees). Shake on its rotation stays on top. clear=true stops tracking.",
          params=schema(object=OBJ, target=STRING, roll=NUMBER, clear=BOOL))
def op_track_to(ctx, object=None, target=None, roll=None, clear=False):
    obj = _subject(ctx, object)
    if clear:
        obj.props.pop("track_to", None)
        obj.props.pop("track_roll", None)
        events.emit("scene")
        return {"object": obj.name, "tracking": None}
    if not target or _find(ctx.scene.objects, target) is None:
        raise ValueError(f"No target object named {target!r}")
    if target == obj.name:
        raise ValueError("An object cannot track itself")
    obj.props["track_to"] = target
    if roll is not None:
        obj.props["track_roll"] = float(roll)
    _done(ctx, obj)
    return {"object": obj.name, "tracking": target, "rotation": [round(c, 3) for c in obj.rotation]}


@operator("camera.shake", "Camera Shake",
          "Shake a camera (or any object): preset HANDHELD (gentle), WALK, RUN, VEHICLE (fast buzz), EARTHQUAKE "
          "or EXPLOSION, scaled by intensity; frame_start / frame_end limit it (with a short fade), seed varies "
          "it. Noise on rotation and location (anim modifiers, seen in the Graph Editor). clear=true removes it.",
          params=schema(object=OBJ, preset=enum(*SHAKES), intensity=NUMBER, frame_start=NUMBER, frame_end=NUMBER,
                        seed=INTEGER, clear=BOOL))
def op_shake(ctx, object=None, preset="HANDHELD", intensity=1.0, frame_start=None, frame_end=None, seed=0,
             clear=False):
    obj = _subject(ctx, object)
    if clear:
        n = anim.remove_modifiers(obj, "rotation", "NOISE") + anim.remove_modifiers(obj, "location", "NOISE")
        _done(ctx, obj)
        return {"object": obj.name, "removed": n}
    preset = str(preset).upper()
    if preset not in SHAKES:
        raise ValueError(f"preset: {', '.join(SHAKES)}")
    out = shake(obj, preset, intensity, frame_start, frame_end, seed, ctx.scene.frame_current)
    _done(ctx, obj)
    return {"object": obj.name, "preset": preset, **out}


@operator("camera.orbit", "Orbit",
          "Key a circular move round a target object (or point): radius and height in metres, degrees of turn "
          "(negative = clockwise) between frame_start and frame_end (default: the scene range). track=true (the "
          "default) keeps it looking at the target (an Empty is made for a bare point).",
          params=schema(object=OBJ, target=STRING, point=VEC3, radius=NUMBER, height=NUMBER, degrees=NUMBER,
                        frame_start=NUMBER, frame_end=NUMBER, track=BOOL))
def op_orbit(ctx, object=None, target=None, point=None, radius=None, height=None, degrees=360.0, frame_start=None,
             frame_end=None, track=True):
    from .scene import Object
    obj = _subject(ctx, object)
    center, tobj = _point(ctx, target, point if point is not None else (None if target else (0, 0, 0)))
    dx, dy = obj.location.x - center[0], obj.location.y - center[1]
    radius = float(radius) if radius is not None else max(0.5, math.hypot(dx, dy))
    height = float(height) if height is not None else obj.location.z - center[2]
    fs = float(ctx.scene.frame_start if frame_start is None else frame_start)
    fe = float(ctx.scene.frame_end if frame_end is None else frame_end)
    if fe <= fs:
        raise ValueError("frame_end must come after frame_start")
    keys = orbit(obj, center, radius, height, fs, fe, float(degrees))
    if track:
        if tobj is None:
            tobj = Object("Orbit Target", "EMPTY")
            tobj.location = Vec3(*center)
            ctx.scene.link(tobj, select=False)
        obj.props["track_to"] = tobj.name
    _done(ctx, obj)
    return {"object": obj.name, "keys": keys, "radius": radius, "height": height,
            "tracking": obj.props.get("track_to")}


@operator("camera.dolly", "Dolly",
          "Key a straight push in (or pull out) toward a target object or point along the current line of "
          "sight, from distance_start to distance_end metres between the frames (eased). zoom=true makes it a "
          "dolly zoom: the lens changes so the target keeps its size while the background stretches.",
          params=schema(["distance_end"], object=OBJ, target=STRING, point=VEC3, distance_start=NUMBER,
                        distance_end=NUMBER, frame_start=NUMBER, frame_end=NUMBER, zoom=BOOL))
def op_dolly(ctx, distance_end, object=None, target=None, point=None, distance_start=None, frame_start=None,
             frame_end=None, zoom=False):
    obj = _subject(ctx, object)
    center, _ = _point(ctx, target, point if point is not None or target else (0, 0, 0))
    ds = float(distance_start) if distance_start is not None else (obj.location - Vec3(*center)).length()
    fs = float(ctx.scene.frame_start if frame_start is None else frame_start)
    fe = float(ctx.scene.frame_end if frame_end is None else frame_end)
    out = dolly(obj, center, ds, float(distance_end), fs, fe, bool(zoom))
    _done(ctx, obj)
    return {"object": obj.name, **out, "zoom": bool(zoom)}


@operator("camera.focus", "Focus On",
          "Depth of field focused on a target object, following it as it moves (a focus pull); fstop sets "
          "how shallow (lower = blurrier background, default 2.8). clear=true turns depth of field off.",
          params=schema(object=OBJ, target=STRING, fstop=NUMBER, clear=BOOL))
def op_focus(ctx, object=None, target=None, fstop=None, clear=False):
    obj = _subject(ctx, object)
    if obj.type != "CAMERA":
        raise ValueError(f"{obj.name} is not a camera")
    if clear:
        obj.props.pop("focus_object", None)
        obj.props["dof"] = False
        events.emit("scene")
        return {"object": obj.name, "dof": False}
    if not target or _find(ctx.scene.objects, target) is None:
        raise ValueError(f"No target object named {target!r}")
    obj.props.update(dof=True, focus_object=target)
    if fstop is not None:
        obj.props["fstop"] = max(0.1, float(fstop))
    _done(ctx, obj)
    return {"object": obj.name, "focus_object": target, "focus_distance": obj.props.get("focus_distance"),
            "fstop": obj.props.get("fstop", 2.8)}

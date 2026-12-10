"""Keyframe operators (core/anim.py does the work)."""

from . import anim, events, log
from .operators import BOOL, INTEGER, NUMBER, STRING, described, enum, operator, schema

NAMES = described({"type": "array", "items": STRING}, "Object names; default: the selected objects")
CHANNELS = described(
    {"type": "array", "items": STRING},
    "Keying sets (" + ", ".join(anim.KEYING_SETS) + ") or channel paths: location, rotation, scale, "
    "visible, props.<name> (e.g. props.power, props.lens, props.color)")
FRAME = described(NUMBER, "Frame; default: the current frame")


def _objects(ctx, names):
    if names:
        found = {o.name: o for o in ctx.scene.objects}
        missing = [n for n in names if n not in found]
        if missing:
            raise ValueError(f"No object named {', '.join(missing)}")
        return [found[n] for n in names]
    objs = list(ctx.scene.selected)
    if not objs:
        raise ValueError("Nothing selected - select objects or pass 'names'")
    return objs


def _paths(channels, default=("LOC_ROT_SCALE",)):
    out = []
    for c in channels or default:
        for p in anim.KEYING_SETS.get(c.upper(), (c,)):
            if p not in out:
                out.append(p)
    return out


def _refresh(ctx, objs):
    for o in objs:
        anim.evaluate(o, ctx.scene.frame_current)
    events.emit("scene")
    events.emit("frame", ctx.scene.frame_current)


@operator("anim.keyframe_insert", "Insert Keyframe",
          "Key channels of objects at a frame. Without 'value' the current values are keyed (move the "
          "object, then key); with 'value' (one channel: a number, or a list per component) that value is "
          "keyed without moving anything first. Keys use auto-clamped Bezier unless 'interpolation' says "
          "LINEAR or CONSTANT.",
          shortcut="I",
          params=schema(names=NAMES, channels=CHANNELS, frame=FRAME,
                        value=described({"type": ["number", "array"], "items": NUMBER},
                                        "Value to key (one channel only)"),
                        interpolation=enum(*anim.INTERPOLATIONS),
                        index=described(INTEGER, "Key only this component (0 = x / red ...)")))
def keyframe_insert(ctx, names=None, channels=None, frame=None, value=None, interpolation=None, index=-1):
    objs = _objects(ctx, names)
    paths = _paths(channels)
    if value is not None and len(paths) != 1:
        raise ValueError("'value' keys one channel: pass exactly one channel path")
    frame = float(ctx.scene.frame_current if frame is None else frame)
    for o in objs:
        for p in paths:
            anim.insert(o, p, frame, value, interpolation, index if index is not None else -1)
    _refresh(ctx, objs)
    log.info(f"Keyed {', '.join(paths)} on {len(objs)} object(s) at frame {frame:g}")
    return {"frame": frame, "channels": paths, "objects": [o.name for o in objs]}


@operator("anim.keyframe_delete", "Delete Keyframe",
          "Remove the keys on a frame (all channels, or the given ones).", shortcut="Alt I",
          params=schema(names=NAMES, channels=CHANNELS, frame=FRAME))
def keyframe_delete(ctx, names=None, channels=None, frame=None):
    objs = _objects(ctx, names)
    frame = float(ctx.scene.frame_current if frame is None else frame)
    removed = 0
    for o in objs:
        for p in (_paths(channels) if channels else list(anim.curves(o))):
            removed += anim.delete(o, p, frame)
    _refresh(ctx, objs)
    if not removed:
        log.info(f"No keys on frame {frame:g}")
    return {"removed": removed}


@operator("anim.clear", "Clear Animation", "Remove all keys of the objects (or of some channels).",
          destructive=True, params=schema(names=NAMES, channels=CHANNELS))
def clear(ctx, names=None, channels=None):
    objs = _objects(ctx, names)
    for o in objs:
        if channels:
            for p in _paths(channels):
                anim.clear(o, p)
        else:
            anim.clear(o)
    _refresh(ctx, objs)
    return f"cleared {[o.name for o in objs]}"


@operator("anim.interpolation_set", "Set Keyframe Interpolation",
          "Interpolation of keys (all of them, or those on the given frames) towards the next key.",
          params=schema(["interpolation"], interpolation=enum(*anim.INTERPOLATIONS), names=NAMES,
                        channels=CHANNELS,
                        frames=described({"type": "array", "items": NUMBER}, "Only keys on these frames")))
def interpolation_set(ctx, interpolation, names=None, channels=None, frames=None):
    objs = _objects(ctx, names)
    for o in objs:
        for p in (_paths(channels) if channels else [None]):
            anim.set_interpolation(o, interpolation, p, frames)
    _refresh(ctx, objs)
    return interpolation


@operator("anim.keyframes_get", "Get Keyframes",
          "An object's animation: per channel, per component, [frame, value, interpolation] keys.",
          params=schema(name=described(STRING, "Object name; default: the active object")), undo=False)
def keyframes_get(ctx, name=None):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    return {"object": obj.name, "channels": anim.curves(obj), "frames": anim.frames(obj),
            "modifiers": anim.modifiers(obj)}


def _one(ctx, name):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    return obj


@operator("anim.key_set", "Edit Keyframe",
          "Change one key of one component of a channel (component 0 = x / red ...): move it to new_frame, "
          "give it a value, and / or an interpolation for the segment after it.",
          params=schema(["channel", "frame"], name=described(STRING, "Object; default: the active object"),
                        channel=STRING, component=INTEGER, frame=NUMBER, new_frame=NUMBER, value=NUMBER,
                        interpolation=enum(*anim.INTERPOLATIONS)))
def key_set(ctx, channel, frame, name=None, component=0, new_frame=None, value=None, interpolation=None):
    obj = _one(ctx, name)
    key = anim.set_key(obj, channel, int(component), frame, new_frame, value, interpolation)
    _refresh(ctx, [obj])
    return {"object": obj.name, "channel": channel, "component": int(component), "key": key}


@operator("anim.keys_move", "Move Keyframes",
          "Move every key of the objects (or of the given channels) on the given frames by `offset` frames "
          "(and channel values by `value_offset`): retime a section of the animation.",
          params=schema(["frames"], names=NAMES, channels=CHANNELS,
                        frames=described({"type": "array", "items": NUMBER}, "Keys on these frames"),
                        offset=NUMBER, value_offset=NUMBER))
def keys_move(ctx, frames, names=None, channels=None, offset=0.0, value_offset=0.0):
    objs = _objects(ctx, names)
    moved = 0
    paths = _paths(channels) if channels else None
    for o in objs:
        sel = [(p, i, k[0]) for p, comps in anim.curves(o).items() if paths is None or p in paths
               for i, keys in enumerate(comps) for k in keys if any(abs(k[0] - f) < 1e-6 for f in frames)]
        moved += len(anim.move_keys(o, sel, offset, value_offset))
    _refresh(ctx, objs)
    return {"moved": moved}


@operator("anim.modifier_add", "Add F-Curve Modifier",
          "Add a modifier to an animated channel (keys it at its current value first if it has none). NOISE: "
          "smooth random wobble added on top (strength in the channel's units, scale = frames per wobble, "
          "seed, frame_start / frame_end limit it with a fade): handheld cameras, shakes, flicker. CYCLES: the "
          "keys repeat forever before and after their range. component: one component only (default all).",
          params=schema(["channel", "type"], name=described(STRING, "Object; default: the active object"),
                        channel=STRING, type=enum(*anim.MODIFIER_TYPES), component=INTEGER, strength=NUMBER,
                        scale=NUMBER, seed=INTEGER, frame_start=NUMBER, frame_end=NUMBER))
def modifier_add(ctx, channel, type, name=None, component=-1, strength=None, scale=None, seed=None,
                 frame_start=None, frame_end=None):
    obj = _one(ctx, name)
    if not anim.curves(obj).get(channel):
        anim.insert(obj, channel, ctx.scene.frame_current)
    i = anim.add_modifier(obj, channel, type, index=component, strength=strength, scale=scale, seed=seed,
                          frame_start=frame_start, frame_end=frame_end)
    _refresh(ctx, [obj])
    return {"object": obj.name, "channel": channel, "modifiers": anim.modifiers(obj, channel), "added": i}


@operator("anim.modifier_remove", "Remove F-Curve Modifiers",
          "Remove F-curve modifiers: of one channel (all channels without it), only of one type when given.",
          params=schema(name=described(STRING, "Object; default: the active object"), channel=STRING,
                        type=enum(*anim.MODIFIER_TYPES)))
def modifier_remove(ctx, name=None, channel=None, type=None):
    obj = _one(ctx, name)
    n = anim.remove_modifiers(obj, channel, type)
    _refresh(ctx, [obj])
    return {"object": obj.name, "removed": n}


@operator("screen.keyframe_jump", "Jump to Keyframe",
          "Go to the next (or previous) frame holding a key of the selected objects (all objects when "
          "nothing is selected).",
          params=schema(next=BOOL), undo=False)
def keyframe_jump(ctx, next=True):
    s = ctx.scene
    objs = s.selected or s.objects
    frames = sorted({f for o in objs for f in anim.frames(o)})
    cur = s.frame_current
    target = (min((f for f in frames if f > cur + 1e-6), default=None) if next
              else max((f for f in frames if f < cur - 1e-6), default=None))
    if target is None:
        log.info("No more keyframes")
        return cur
    s.set_frame(int(round(target)))
    return s.frame_current


# -- ready-made motions ----------------------------------------------------------------------------
MOTIONS = ("SPIN", "BOUNCE", "PULSE", "FLOAT", "SWING", "FLIP", "POP_IN", "POP_OUT", "SLIDE_IN", "DROP_IN",
           "WOBBLE", "JITTER")


def _motion(obj, motion, f0, f1, amount, loop):
    loc, rot, scl = (anim.get_value(obj, p) for p in ("location", "rotation", "scale"))
    mid = (f0 + f1) / 2.0

    def key(path, frame, value, interp):
        anim.insert(obj, path, frame, list(value), interp)

    def add(v, i, d):
        v = list(v)
        v[i] += d
        return v

    looped = []
    if motion == "SPIN":
        key("rotation", f0, rot, "LINEAR")
        key("rotation", f1, add(rot, 2, 360.0 * amount), "LINEAR")
        looped.append("rotation")
    elif motion == "BOUNCE":
        key("location", f0, loc, "EASE_OUT")
        key("location", mid, add(loc, 2, 1.0 * amount), "EASE_IN")
        key("location", f1, loc, "EASE_OUT")
        looped.append("location")
    elif motion == "PULSE":
        k = 1.0 + 0.2 * amount
        key("scale", f0, scl, "EASE_IN_OUT")
        key("scale", mid, [c * k for c in scl], "EASE_IN_OUT")
        key("scale", f1, scl, "EASE_IN_OUT")
        looped.append("scale")
    elif motion == "FLOAT":
        key("location", f0, loc, "EASE_IN_OUT")
        key("location", mid, add(loc, 2, 0.15 * amount), "EASE_IN_OUT")
        key("location", f1, loc, "EASE_IN_OUT")
        looped.append("location")
    elif motion == "SWING":
        q1, q3 = f0 + (f1 - f0) / 4.0, f0 + 3 * (f1 - f0) / 4.0
        key("rotation", f0, rot, "EASE_IN_OUT")
        key("rotation", q1, add(rot, 1, 20.0 * amount), "EASE_IN_OUT")
        key("rotation", q3, add(rot, 1, -20.0 * amount), "EASE_IN_OUT")
        key("rotation", f1, rot, "EASE_IN_OUT")
        looped.append("rotation")
    elif motion == "FLIP":
        key("rotation", f0, rot, "EASE_IN_OUT")
        key("rotation", f1, add(rot, 0, 360.0 * amount), "EASE_IN_OUT")
    elif motion == "POP_IN":
        key("scale", f0, [0.0, 0.0, 0.0], "BACK")
        key("scale", f1, scl, "BEZIER")
    elif motion == "POP_OUT":
        key("scale", f0, scl, "EASE_IN")
        key("scale", f1, [0.0, 0.0, 0.0], "CONSTANT")
    elif motion == "SLIDE_IN":
        key("location", f0, add(loc, 0, -5.0 * amount), "EASE_OUT")
        key("location", f1, loc, "BEZIER")
    elif motion == "DROP_IN":
        key("location", f0, add(loc, 2, 3.0 * amount), "BOUNCE")
        key("location", f1, loc, "BEZIER")
    elif motion == "WOBBLE":
        anim.insert(obj, "rotation", f0)
        anim.add_modifier(obj, "rotation", "NOISE", strength=6.0 * amount, scale=12.0, seed=1)
    elif motion == "JITTER":
        anim.insert(obj, "location", f0)
        anim.add_modifier(obj, "location", "NOISE", strength=0.04 * amount, scale=2.0, seed=1)
    if loop:
        for path in looped:
            anim.remove_modifiers(obj, path, "CYCLES")
            anim.add_modifier(obj, path, "CYCLES")


@operator("anim.motion", "Add Motion",
          "Give objects a ready-made motion, relative to where they are now: SPIN (turns about Z), BOUNCE (up and "
          "back down), PULSE (grows and shrinks), FLOAT (hovers), SWING (pendulum), FLIP (somersault), POP_IN / "
          "POP_OUT (scale from / to nothing), SLIDE_IN (from the left), DROP_IN (falls in and bounces), WOBBLE / "
          "JITTER (random rotation / position noise). frame_start / frame_end give one cycle (default the next "
          "48 frames); amount scales it (turns, metres...); loop repeats it forever.",
          params=schema(["motion"], motion=enum(*MOTIONS), names=NAMES, frame_start=NUMBER, frame_end=NUMBER,
                        amount=NUMBER, loop=described(BOOL, "Repeat forever (default true for SPIN, BOUNCE, PULSE, "
                                                            "FLOAT, SWING)")))
def motion(ctx, motion, names=None, frame_start=None, frame_end=None, amount=1.0, loop=None):
    objs = _objects(ctx, names)
    f0 = float(ctx.scene.frame_current if frame_start is None else frame_start)
    f1 = float(f0 + 48 if frame_end is None else frame_end)
    if f1 <= f0:
        raise ValueError("frame_end must come after frame_start")
    loop = motion in ("SPIN", "BOUNCE", "PULSE", "FLOAT", "SWING") if loop is None else bool(loop)
    for o in objs:
        _motion(o, motion, f0, f1, float(amount), loop)
    _refresh(ctx, objs)
    return {"motion": motion, "objects": [o.name for o in objs], "frames": [f0, f1], "loop": loop}

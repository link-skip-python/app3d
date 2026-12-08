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
    return {"object": obj.name, "channels": anim.curves(obj), "frames": anim.frames(obj)}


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

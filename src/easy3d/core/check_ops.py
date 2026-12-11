"""Scene Check operators (core/scene_check.py): find floating, sunk, overlapping, wrongly sized
objects and a camera that sees nothing; drop objects onto what is under them."""

from . import events, placing, scene_check
from .operators import BOOL, NUMBER, STRING, described, enum, operator, schema

NAMES = described({"type": "array", "items": STRING}, "Object names")


@operator("scene.check", "Check Scene",
          "Look for mistakes a screenshot hides: objects floating above what should hold them up, objects sunk "
          "into the floor or into each other, two objects in the same space, sizes that look like a scale mistake "
          "(units are metres), and a camera that sees none of the objects. Each problem comes with a fix. Run it "
          "before saying a scene is done. objects: check only these; ignore: names that float or overlap on "
          "purpose (a flying bird, a lamp on the ceiling).",
          params=schema(objects=NAMES, ignore=NAMES, camera=described(BOOL, "check what the camera sees (default true)")),
          undo=False)
def op_check(ctx, objects=None, ignore=None, camera=True):
    issues = scene_check.check(ctx.scene, objects=objects, ignore=ignore or (), camera=camera is not False)
    return {"ok": not issues, "problems": len(issues), "issues": issues, "report": scene_check.report(issues)}


@operator("object.drop", "Drop to Surface",
          "Move objects straight down onto whatever is under them (a table, the floor), or up out of what they "
          "sink into. objects: names (default: the selected objects, or the active one).",
          params=schema(objects=NAMES))
def op_drop(ctx, objects=None):
    if objects:
        found = {o.name: o for o in ctx.scene.objects}
        missing = [n for n in objects if n not in found]
        if missing:
            raise ValueError(f"No object named {', '.join(missing)}")
        targets = [found[n] for n in objects]
    else:
        targets = list(ctx.scene.selected) or (
            [ctx.active_object] if ctx.active_object is not None else [])
    if not targets:
        raise ValueError("Pass objects, or select the objects to drop")
    moved = {}
    for o in targets:
        if o.props.get("held_by"):
            continue
        d = scene_check.drop(ctx.scene, o)
        moved[o.name] = round(d, 4)
    events.emit("transform")
    return {"moved_m": moved}


@operator("object.place", "Place Relative",
          "Put an object in relation to another, using their real surfaces: ON (rests on the reference's top, "
          "e.g. a cup on a table), NEXT_TO / LEFT_OF / RIGHT_OF / IN_FRONT_OF / BEHIND (beside it with `gap` "
          "metres between, standing on the floor or whatever is there; sides are the reference's own: its front "
          "is the way it faces), UNDER (below it, e.g. a box under a table). offset: extra distance (for ON: "
          "towards the reference's front). face: an object to turn towards. Better than guessing coordinates.",
          params=schema(["object", "relation", "reference"], object=STRING, relation=enum(*placing.RELATIONS),
                        reference=STRING, gap=NUMBER, offset=NUMBER,
                        face=described(STRING, "turn to face this object")))
def op_place(ctx, object=None, relation=None, reference=None, gap=0.02, offset=0.0, face=None):
    obj = placing._find(ctx.scene, object)
    ref = placing._find(ctx.scene, reference)
    if obj.props.get("held_by"):
        raise ValueError(f"{obj.name} is held by {obj.props['held_by'].get('human')}: human_release it first")
    out = placing.place(ctx.scene, obj, relation, ref, gap=0.02 if gap is None else float(gap),
                        offset=float(offset or 0.0), face=face)
    events.emit("transform")
    return out

"""Hand operators: finger poses, gripping and holding objects (core/hands.py, core/grip.py)."""

from ..core import anim, events, grip, hands
from ..core.operators import BOOL, NUMBER, STRING, described, enum, operator, schema
from ..sim.human_ops import HUMAN, human

SIDE = enum("L", "R", "BOTH")
ITEM = described(STRING, "The object held")
CURL = {"type": "number", "minimum": hands.CURL_MIN, "maximum": hands.CURL_MAX}


def _sides(side):
    s = str(side or "BOTH").upper()
    if s in ("BOTH", "B", "LR"):
        return ["L", "R"]
    if s in ("L", "LEFT"):
        return ["L"]
    if s in ("R", "RIGHT"):
        return ["R"]
    raise ValueError(f"side must be L, R or BOTH, not {side!r}")


def _one_side(side):
    s = _sides(side or "R")
    if len(s) != 1:
        raise ValueError("Give one hand: side L or R")
    return s[0]


def _need_fingers(obj):
    from ..core import humanoid
    if not hands.rest_of(humanoid.rig_of(obj)):
        raise ValueError(f"{obj.name}'s body has no finger joints (this avatar's skeleton has no fingers)")


def _key(obj, side, keys, frame):
    for k in keys:
        anim.insert(obj, f"hand.{side}.{k}", float(frame))


@operator("human.hand", "Hand Pose",
          "Shape a human's fingers. preset: " + ", ".join(hands.PRESETS) + ". Then per finger curls (thumb, "
          "index, middle, ring, pinky: 0 straight, 1 a fist, down to -0.3 bent back) and spread (0 together, 1 "
          "wide) on top. side L, R or BOTH (default). keyframe: key the fingers at that frame (hand.<side>."
          "<finger> channels), so hands animate. To hold an object use human.hold, which closes the fingers "
          "until they touch it; a GRIP preset alone does not fit the object.",
          params=schema(object=HUMAN, side=SIDE, preset=enum(*hands.PRESETS), thumb=CURL, index=CURL,
                        middle=CURL, ring=CURL, pinky=CURL,
                        spread={"type": "number", "minimum": hands.SPREAD_MIN, "maximum": hands.SPREAD_MAX},
                        keyframe=described(NUMBER, "frame to key the fingers at")))
def op_hand(ctx, object=None, side="BOTH", preset=None, thumb=None, index=None, middle=None, ring=None,
            pinky=None, spread=None, keyframe=None):
    obj = human(ctx, object)
    _need_fingers(obj)
    vals = {}
    if preset is not None:
        p = str(preset).upper()
        if p not in hands.PRESETS:
            raise ValueError(f"Unknown hand preset {preset!r}: {', '.join(hands.PRESETS)}")
        vals.update(hands.PRESETS[p])
    for k, v in (("thumb", thumb), ("index", index), ("middle", middle), ("ring", ring), ("pinky", pinky),
                 ("spread", spread)):
        if v is not None:
            vals[k] = float(v)
    if not vals:
        raise ValueError("Give a preset or finger values (thumb, index, middle, ring, pinky, spread)")
    out = {}
    for s in _sides(side):
        out[s] = hands.set_values(obj, s, vals)
        if keyframe is not None:
            _key(obj, s, list(vals), keyframe)
    events.emit("object")
    return {"object": obj.name, "hands": out}


@operator("human.hand_info", "Hand Info",
          "Where a human's hands are now: per hand the palm centre and the direction the palm faces (world), "
          "the finger values and what each hand seems to hold (with a grip check). Put an object at the palm "
          "centre, a little along the palm direction, before human.grip.",
          params=schema(object=HUMAN))
def op_hand_info(ctx, object=None):
    obj = human(ctx, object)
    _need_fingers(obj)
    out = {}
    held = {(h.name, s): it for h, s, it in grip.held_candidates(ctx.scene) if h is obj}
    for s in ("L", "R"):
        hp = grip.HandPose(obj, s)
        palm, n = hp.palm()
        entry = {"palm": [round(c, 4) for c in palm], "palm_faces": [round(c, 3) for c in n],
                 "fingers": {k: hands.get(obj, s, k) for k in hands.KEYS}}
        item = held.get((obj.name, s))
        if item is not None:
            c = grip.check(obj, item, s)
            entry["holding"] = {k: c[k] for k in ("object", "verdict", "advice", "touching", "inside")}
        out[s] = entry
    return {"object": obj.name, "hands": out}


@operator("human.grip", "Grip Object",
          "Close a human's fingers on an object already in the hand until each one touches it (none go "
          "through it). Fingers that cannot reach it curl loosely. tightness 0..1 squeezes a little more. "
          "keyframe: key the fingers at that frame. Returns the curls and a grip check.",
          params=schema(["item"], object=HUMAN, item=ITEM, side=enum("L", "R"),
                        tightness={"type": "number", "minimum": 0, "maximum": 1},
                        keyframe=described(NUMBER, "frame to key the fingers at")))
def op_grip(ctx, object=None, item=None, side="R", tightness=0.0, keyframe=None):
    obj = human(ctx, object)
    _need_fingers(obj)
    s = _one_side(side)
    it = grip.find(ctx.scene, item)
    curls = grip.grip(obj, it, s, tightness=float(tightness or 0.0))
    if keyframe is not None:
        _key(obj, s, list(hands.KEYS), keyframe)
    events.emit("object")
    c = grip.check(obj, it, s)
    return {"object": obj.name, "side": s, "item": it.name, "curls": curls, "verdict": c["verdict"],
            "touching": c["touching"], "advice": c["advice"]}


@operator("human.hold", "Hold Object",
          "Make a human hold an object in one hand: align (default true) turns it so its grip lies across the "
          "palm (a gun: its grip in the hand, barrel along the hand; anything else: its longest side across), "
          "snap (default true) moves it so the grip rests on the palm, then it is attached to the hand (it follows the hand in every pose and "
          "frame, like a child of the hand bone) and the fingers close on it (human.grip). Pose the arm "
          "first; with align=false, rotate the object yourself. human.release lets go.",
          params=schema(["item"], object=HUMAN, item=ITEM, side=enum("L", "R"), align=BOOL, snap=BOOL, grip=BOOL,
                        tightness={"type": "number", "minimum": 0, "maximum": 1},
                        keyframe=described(NUMBER, "frame to key the fingers at")))
def op_hold(ctx, object=None, item=None, side="R", align=True, snap=True, grip=True, tightness=0.0,
            keyframe=None):
    from ..core import grip as G
    obj = human(ctx, object)
    _need_fingers(obj)
    s = _one_side(side)
    it = G.find(ctx.scene, item)
    if it is obj or it.type == "HUMAN":
        raise ValueError("A human cannot hold a human")
    G.release(it)
    if snap or align:
        hands.set_values(obj, s, hands.PRESETS["FLAT"])
    if align:
        G.align(obj, it, s)
    if snap:
        G.snap(obj, it, s)
    G.attach(obj, it, s)
    out = {"object": obj.name, "side": s, "item": it.name, "location": [round(c, 4) for c in it.location]}
    if grip:
        out["curls"] = G.grip(obj, it, s, tightness=float(tightness or 0.0))
        if keyframe is not None:
            _key(obj, s, list(hands.KEYS), keyframe)
    c = G.check(obj, it, s)
    out.update(verdict=c["verdict"], touching=c["touching"], advice=c["advice"])
    events.emit("object")
    return out


@operator("human.release", "Release Object",
          "Let go of a held object: it stays where it is and stops following the hand. open: also open the hand "
          "(RELAXED).",
          params=schema(["item"], item=ITEM, open=BOOL))
def op_release(ctx, item=None, open=False):
    it = grip.find(ctx.scene, item)
    h = dict(it.props.get("held_by") or {})
    if not grip.release(it):
        raise ValueError(f"{it.name} is not held")
    if open:
        who = next((o for o in ctx.scene.objects if o.name == h.get("human")), None)
        if who is not None:
            hands.set_values(who, h.get("side", "R"), hands.PRESETS["RELAXED"])
    events.emit("object")
    return {"item": it.name, "released_from": h.get("human"), "side": h.get("side")}


@operator("human.grip_check", "Check Grip",
          "Is a human's hand really holding an object? Per finger: touching, gap (mm) or sunk into it, and a "
          "verdict: holding, not touching, loose (nothing holds it from the other side) or fingers inside. "
          "Without item: every object that sits at a hand as if held.",
          params=schema(object=HUMAN, item=ITEM, side=enum("L", "R")))
def op_grip_check(ctx, object=None, item=None, side=None):
    if item is None:
        found = grip.held_candidates(ctx.scene)
        if object is not None:
            found = [f for f in found if f[0].name == object]
        return {"checks": [grip.check(h, it, s) for h, s, it in found]}
    obj = human(ctx, object)
    it = grip.find(ctx.scene, item)
    sides = [_one_side(side)] if side else ["L", "R"]
    checks = [grip.check(obj, it, s) for s in sides]
    if not side:   # the hand nearer the object
        checks.sort(key=lambda c: c["palm_gap_mm"] if c["palm_gap_mm"] is not None else 1e9)
        checks = checks[:1]
    return checks[0]

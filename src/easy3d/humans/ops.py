"""Operators for real bodies: browse, download and wear the Rocketbox avatars (humans/rocketbox.py)."""

from ..core import events, humanoid
from ..core.operators import BOOL, INTEGER, STRING, VEC3, enum, operator, schema
from ..sim.human_ops import HUMAN, human
from . import face as _face, rocketbox, shape as _shape  # noqa: F401  (register the face hook, blank body)


def _avatar(name):
    """'rocketbox:Male_Adult_01' / 'Male_Adult_01' / 'male adult 01' -> 'Male_Adult_01'."""
    n = str(name).strip()
    if n.startswith("rocketbox:"):
        n = n[len("rocketbox:"):]
    if n in rocketbox.FOLDER:
        return n
    low = {k.lower(): k for k in rocketbox.NAMES}
    import re
    key = "_".join(tok.zfill(2) if tok.isdigit() else tok for tok in re.split(r"[\s_\-]+", n.lower()) if tok)
    if key in low:
        return low[key]
    import difflib
    near = difflib.get_close_matches(key, list(low), 3, 0.6)
    hint = f" Did you mean {', '.join(low[k] for k in near)}?" if near else " (human.avatars lists them)"
    raise ValueError(f"No Rocketbox avatar {name!r}.{hint}")


@operator("human.avatars", "Rocketbox Avatars",
          "List the 115 Microsoft Rocketbox avatars (real, textured, rigged humans: adults, professions such as "
          "Police / Fire / Medical / Military / Business / Construction, and children). Filter by words in the name, "
          "sex and age. Each says whether it is downloaded yet; human.wear / human.avatar_add download on demand.",
          params=schema(query=STRING, sex=enum("female", "male"), age=enum("adult", "child"), limit=INTEGER))
def op_avatars(ctx, query="", sex=None, age=None, limit=200):
    found = rocketbox.search(query, sex, age, max(1, min(200, int(limit))))
    return {"avatars": found, "count": len(found), "library": len(rocketbox.NAMES),
            "downloaded": sum(1 for n in rocketbox.NAMES if rocketbox.info(n)["downloaded"]),
            "license": rocketbox.LICENSE}


@operator("human.avatar_fetch", "Download Avatars",
          "Download Rocketbox avatars into the asset library: names (list; 'all' for every one). textures: also "
          "their colour textures (about 7 s and 2 MB each; without them the body is drawn in clay). Already "
          "downloaded files are skipped.",
          params=schema(["names"], names={"type": "array", "items": {"type": "string"}},
                        textures=BOOL), undo=False)
def op_avatar_fetch(ctx, names=None, textures=True):
    names = list(names or [])
    todo = rocketbox.NAMES if names in (["all"], ["*"]) else [_avatar(n) for n in names]
    done, failed = [], {}
    for n in todo:
        try:
            done.append(rocketbox.fetch(n, with_textures=bool(textures)))
        except OSError as e:
            failed[n] = str(e)
    events.emit("object")
    return {"fetched": done, "failed": failed}


def _wear(ctx, obj, body, fetch=True, textures=True, keep_height=False):
    """Put a body on a HUMAN: 'rocketbox:<name>' (or a bare avatar name), or 'mannequin'."""
    b = str(body or "").strip()
    if b.lower() in ("", "mannequin", "none", "default"):
        obj.props.pop("body", None)
        if not keep_height:
            obj.props["height"] = 1.8
        return None
    if b.lower() == "blank" or b.startswith("blank:"):
        key = b if b.startswith("blank") else "blank"
    else:
        name = _avatar(b)
        if fetch:
            rocketbox.fetch(name, with_textures=bool(textures))
        elif not rocketbox.info(name)["downloaded"]:
            raise ValueError(f"{name} is not downloaded (fetch=true downloads it)")
        key = f"rocketbox:{name}"
    found = humanoid.body_for(key, obj.props)
    if found is None:
        raise ValueError(f"Cannot load the body {key}")
    obj.props["body"] = key
    if not keep_height:
        obj.props["height"] = round(found.height, 4)
    obj.props.setdefault("build", 1.0)
    return found


@operator("human.wear", "Wear Body",
          "Give a human a real body: body is a Rocketbox avatar ('Police_Female_01', 'rocketbox:Male_Adult_04'; "
          "human.avatars lists them), 'blank' (the parametric body the Human Editor shapes) or 'mannequin'. It "
          "keeps walking, mocap, poses and ragdoll. fetch: download it first if needed (default true). "
          "keep_height: keep the human's height instead of the avatar's own.",
          params=schema(["body"], object=HUMAN, body=STRING, fetch=BOOL, textures=BOOL, keep_height=BOOL))
def op_wear(ctx, object=None, body=None, fetch=True, textures=True, keep_height=False):
    obj = human(ctx, object)
    found = _wear(ctx, obj, body, fetch, textures, keep_height)
    events.emit("object")
    return {"object": obj.name, "body": obj.props.get("body", "mannequin"),
            "height": float(obj.props.get("height", 1.8)),
            "vertices": len(found.verts) if found is not None else None}


@operator("human.avatar_add", "Add Avatar",
          "Add a human wearing a Rocketbox avatar (downloaded on demand) at location, facing -Y. name: the avatar "
          "('Business_Male_03'), or 'random' with optional sex / age for a random one.",
          params=schema(["name"], name=STRING, location=VEC3, sex=enum("female", "male"),
                        age=enum("adult", "child"), textures=BOOL))
def op_avatar_add(ctx, name=None, location=None, sex=None, age=None, textures=True):
    from ..core import operators
    if str(name).lower() == "random":
        import random
        pool = [i["name"] for i in rocketbox.search("", sex, age)]
        if not pool:
            raise ValueError("No avatar matches that sex / age")
        name = random.choice(pool)
    avatar = _avatar(name)
    obj = operators.call("object.add", raise_errors=True, kind="HUMAN", name=avatar,
                         location=list(location) if location else [0.0, 0.0, 0.0])
    _wear(ctx, obj, avatar, True, textures)
    events.emit("object")
    return {"object": obj.name, "avatar": avatar, "height": obj.props["height"]}



# -- the blank body (humans/shape.py) ------------------------------------------------------------------------
def _scaled_measurements(obj):
    """Tape measurements (cm) of a human as it stands (its body scaled to its height and build), or
    None for the mannequin."""
    from . import measure
    body = humanoid.rig_of(obj).body
    if body is None:
        return None
    m = measure.measurements(body)
    s = float(obj.props.get("height", body.height)) / max(body.height, 1e-6)
    w = float(obj.props.get("build", 1.0))
    girth = ("chest", "waist", "hips", "neck", "upper_arm", "forearm", "thigh", "calf")
    return {k: round(v * s * (w if k in girth or k == "shoulders" else 1.0), 1) for k, v in m.items()}


@operator("human.shape_sliders", "Body Shape Sliders",
          "The Human Editor's sliders for the blank body (human.shape): key, label, section, range and what each "
          "does; the bases; and the Rocketbox statistics the data sliders come from.")
def op_shape_sliders(ctx):
    from . import measure
    st = measure.stats()
    groups = {}
    if st:
        for g, v in st["groups"].items():
            groups[g] = {"avatars": len(v["members"]),
                         "measurements_cm": {k: {"mean": m["mean"], "sd": m["sd"]} for k, m in v["measurements"].items()},
                         "variations": [c["where"] for c in v["components"]]}
    return {"bases": dict(_shape.BASES), "sliders": [
        {"key": k, "label": label, "section": sec, "min": lo, "max": hi, "description": d}
        for k, label, sec, lo, hi, d in _shape.SLIDERS], "statistics": groups}


@operator("human.shape", "Shape Body",
          "Shape a human with the blank parametric body (the Human Editor): it wears 'blank' and values sets "
          "sliders (human.shape_sliders lists them: weight, muscle, chest, belly, waist, hips, shoulders, "
          "leg_length, head_size... -1..1; average 0..1 and pc1..pc6 -3..3 from the Rocketbox statistics). base: "
          "female / male / girl / boy (bodies in swimwear), or any Rocketbox avatar's name to reshape that person, "
          "clothes and all (downloaded first if needed). like: an avatar name to look like (its measured shape). "
          "reset: start from the plain base. Height follows the proportions (human.set sets it). Returns the "
          "measurements in cm and the nearest real avatars.",
          params=schema(object=HUMAN, values={"type": "object", "additionalProperties": {"type": "number"}},
                        base=STRING, like=STRING, reset=BOOL))
def op_shape(ctx, object=None, values=None, base=None, like=None, reset=False):
    obj = human(ctx, object)
    if base and base not in _shape.BASES:
        base = _avatar(base)
        rocketbox.fetch(base)
    wearing = obj.props.get("body") == "blank"
    old = _shape.clean(obj.props.get("shape") if wearing and not reset else {"base": base or "female"})
    new = dict(old)
    if like:
        new = _shape.like(_avatar(like), new)
    if base:
        new["base"] = base
    for k, v in (values or {}).items():
        if k not in _shape.RANGE:
            raise ValueError(f"Unknown slider {k!r}: {', '.join(_shape.KEYS)}")
        new[k] = v
    new = _shape.clean(new)
    before = _shape.natural_height(old) if wearing else None
    after = _shape.natural_height(new)
    if before is None or new["base"] != old["base"]:
        obj.props["height"] = round(after, 4)
    else:
        obj.props["height"] = round(float(obj.props.get("height", before)) * after / before, 4)
    obj.props["body"] = "blank"
    obj.props["shape"] = new
    obj.props.setdefault("build", 1.0)
    events.emit("object")
    return {"object": obj.name, "shape": new, "height": obj.props["height"],
            "measurements_cm": _scaled_measurements(obj),
            "closest_avatars": [{"name": n, "distance": d} for n, d in _shape.closest(new)]}


@operator("human.measure", "Measure Human",
          "Tape measurements of a human wearing a real body (cm): height, chest, waist, hips, neck, upper arm, "
          "forearm, thigh, calf, shoulder width, leg and arm length, with the Rocketbox averages to compare.",
          params=schema(object=HUMAN))
def op_measure(ctx, object=None):
    from . import measure
    obj = human(ctx, object)
    m = _scaled_measurements(obj)
    if m is None:
        raise ValueError(f"{obj.name} is the mannequin: human.wear or human.shape gives it a real body")
    body = humanoid.rig_of(obj).body
    st = measure.stats()
    group = "child" if body.age == "child" else body.sex
    avg = {k: v["mean"] for k, v in st["groups"][group]["measurements"].items()} if st and group in st["groups"] else {}
    return {"object": obj.name, "body": obj.props.get("body"), "measurements_cm": m, "rocketbox_average_cm": avg}


# -- faces (humans/face.py) ------------------------------------------------------------------------------------
@operator("human.face_shapes", "Facial Shapes",
          "The facial shapes a human with a real body can make: the 52 ARKit blend shapes (browInnerUp, "
          "eyeBlinkLeft, jawOpen, mouthSmileLeft...), 15 visemes for lip sync (viseme_aa, viseme_PP...) and "
          "ready-made expressions (smile, laugh, surprise, angry, sad, blink, wink, kiss...).")
def op_face_shapes(ctx):
    return {"shapes": list(_face.NAMES), "expressions": {k: dict(v) for k, v in _face.EXPRESSIONS.items()}}


@operator("human.face", "Facial Expression",
          "Set a human's face (it needs a real body: human.wear or human.shape). expression: a ready-made one "
          "(smile, laugh, surprise, angry, sad, disgust, fear, blink, wink, kiss, shout, tongue, neutral) at "
          "amount (0..1, default 1); values: shape -> weight 0..1 (human.face_shapes lists them), on top. "
          "replace: unlisted shapes go back to 0. keyframe: key the shapes set at that frame (face.<shape> "
          "channels), so expressions animate.",
          params=schema(object=HUMAN, expression=STRING, amount={"type": "number"},
                        values={"type": "object", "additionalProperties": {"type": "number"}},
                        replace=BOOL, keyframe={"type": "number"}))
def op_face(ctx, object=None, expression=None, amount=1.0, values=None, replace=False, keyframe=None):
    from ..core import anim
    obj = human(ctx, object)
    if humanoid.rig_of(obj).body is None:
        raise ValueError(f"{obj.name} is the mannequin, which has no face: human.wear or human.shape first")
    new = {} if replace or expression else dict(obj.props.get("face") or {})
    changed = set()
    if expression:
        e = str(expression).lower()
        if e not in _face.EXPRESSIONS:
            raise ValueError(f"Unknown expression {expression!r}: {', '.join(_face.EXPRESSIONS)}")
        if e != "neutral":
            for k, v in _face.EXPRESSIONS[e].items():
                new[k] = max(0.0, min(1.0, v * float(amount)))
        changed |= set(_face.NAMES) if e == "neutral" or replace else set(_face.EXPRESSIONS[e])
        changed |= set(obj.props.get("face") or {})
    for k, v in (values or {}).items():
        if k not in _face.NAMES:
            raise ValueError(f"Unknown facial shape {k!r} (human.face_shapes lists them)")
        new[k] = max(0.0, min(1.0, float(v)))
        changed.add(k)
    obj.props["face"] = {k: v for k, v in new.items() if v > 0}
    if keyframe is not None:
        for k in sorted(changed):
            if k in _face.NAMES:
                face = dict(obj.props["face"])
                obj.props["face"] = dict(face, **{k: face.get(k, 0.0)})
                anim.insert(obj, f"face.{k}", float(keyframe))
        obj.props["face"] = {k: v for k, v in obj.props["face"].items() if v > 0}
    events.emit("object")
    events.emit("redraw")
    return {"object": obj.name, "face": dict(obj.props["face"]), "has_shapes": _face.has_face(obj)}

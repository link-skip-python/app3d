"""Keyframe animation: F-curves on object channels, evaluated when the frame changes.

An object's animation is plain data in ``obj.props["animation"]`` (so undo, files and copies carry
it like any other prop)::

    {"location": [[[frame, value, interpolation], ...],   # x
                  [...],                                   # y
                  [...]],                                  # z
     "props.power": [[[1, 1000.0, "BEZIER"], [24, 50.0, "BEZIER"]]]}

Channel paths: ``location`` / ``rotation`` (Euler degrees) / ``scale`` (3 components each),
``visible`` (stepped), ``props.<key>`` for numbers or colour tuples (light power, camera lens...)
and, on humans, ``pose.<bone>`` (the bone's Euler rotation, core/humanoid.py) and ``face.<shape>`` (a facial
shape's weight, humans/face.py).
A key's interpolation covers the segment to the next key: BEZIER (auto-clamped handles, never
overshooting between keys), LINEAR, CONSTANT, or an easing: EASE_IN / EASE_OUT / EASE_IN_OUT
(cubic), BACK (overshoots a little), BOUNCE and ELASTIC (settle at the next key). Before the first
and after the last key the curve holds its end value.

F-curve modifiers (``obj.props["anim_modifiers"]``, ``{path: [{"type": ..., "index": -1 | i}]}``)
change a keyed channel after its keys: NOISE adds smooth fractal noise (``strength``, ``scale`` in
frames per wobble, ``seed``, optional ``frame_start`` / ``frame_end`` with a short fade; camera
shake), CYCLES repeats the keys before and after their range.

Frames are floats: motion blur samples sub-frames with ``matrix_at`` / ``evaluate_scene``.
"""

import copy
import math

from .mathutils import Mat4, Vec3

KEY = "animation"
MODS = "anim_modifiers"
INTERPOLATIONS = ("BEZIER", "LINEAR", "CONSTANT", "EASE_IN", "EASE_OUT", "EASE_IN_OUT", "BACK", "BOUNCE", "ELASTIC")
MODIFIER_TYPES = ("NOISE", "CYCLES")
TRANSFORMS = ("location", "rotation", "scale")
KEYING_SETS = {
    "LOCATION": ("location",), "ROTATION": ("rotation",), "SCALE": ("scale",),
    "LOC_ROT": ("location", "rotation"), "LOC_ROT_SCALE": ("location", "rotation", "scale"),
}


# -- channel values ----------------------------------------------------------------------------
def get_value(obj, path):
    """Current value of a channel as a list of floats."""
    if path in TRANSFORMS:
        v = getattr(obj, path)
        return [v.x, v.y, v.z]
    if path == "visible":
        return [1.0 if obj.visible else 0.0]
    if path.startswith("pose."):
        return list(_pose_value(obj, path[5:]))
    if path.startswith("face."):
        return [_face_value(obj, path[5:])]
    if path.startswith("hand."):
        return [_hand_value(obj, path)]
    if path.startswith("props."):
        key = path[6:]
        if key not in obj.props:
            raise ValueError(f"{obj.name} has no property {key!r}")
        v = obj.props[key]
        if isinstance(v, bool) or not isinstance(v, (int, float, tuple, list, Vec3)):
            raise ValueError(f"{obj.name}.{key} is not a number or a colour; it cannot be animated")
        return [float(x) for x in v] if isinstance(v, (tuple, list, Vec3)) else [float(v)]
    raise ValueError(f"Unknown channel {path!r}: location, rotation, scale, visible, props.<name>, "
                     "pose.<bone>, face.<shape> or hand.<L|R>.<finger> (humans)")


def _face_value(obj, shape):
    """A human's facial shape weight (0..1, humans/face.py)."""
    from . import humanoid
    if obj.type != "HUMAN":
        raise ValueError(f"{obj.name} is not a human; face.<shape> channels need one")
    if humanoid.FACE_NAMES and shape not in humanoid.FACE_NAMES:
        raise ValueError(f"Unknown facial shape {shape!r} (human.face_shapes lists them)")
    return float((obj.props.get("face") or {}).get(shape, 0.0))


def _hand_value(obj, path):
    """A human's finger curl or spread: hand.L.index, hand.R.spread (core/hands.py)."""
    from . import hands
    if obj.type != "HUMAN":
        raise ValueError(f"{obj.name} is not a human; hand.<side>.<finger> channels need one")
    parts = path.split(".")
    if len(parts) != 3:
        raise ValueError(f"Unknown hand channel {path!r}: hand.<L|R>.<{'|'.join(hands.KEYS)}>")
    return hands.get(obj, parts[1], parts[2])


def _pose_value(obj, bone):
    """A human bone's pose rotation (Euler degrees, core/humanoid.py)."""
    from . import humanoid
    if obj.type != "HUMAN":
        raise ValueError(f"{obj.name} is not a human; pose.<bone> channels need one")
    if bone not in humanoid.INDEX:
        raise ValueError(f"Unknown bone {bone!r}: {', '.join(humanoid.BONES)}")
    return [float(v) for v in (obj.props.get("pose") or {}).get(bone, (0.0, 0.0, 0.0))]


def set_value(obj, path, values):
    if path in TRANSFORMS:
        setattr(obj, path, Vec3(*values[:3]))
    elif path == "visible":
        obj.visible = values[0] >= 0.5
    elif path.startswith("pose."):
        bone = path[5:]
        _pose_value(obj, bone)
        pose = dict(obj.props.get("pose") or {})
        pose[bone] = [float(v) for v in values[:3]]
        obj.props["pose"] = pose
    elif path.startswith("face."):
        shape = path[5:]
        _face_value(obj, shape)
        face = dict(obj.props.get("face") or {})
        face[shape] = max(0.0, min(1.0, float(values[0])))
        obj.props["face"] = face
    elif path.startswith("hand."):
        from . import hands
        _hand_value(obj, path)
        _, side, key = path.split(".")
        hands.set_values(obj, side, {key: values[0]})
    elif path.startswith("props."):
        key = path[6:]
        old = obj.props.get(key)
        if isinstance(old, (tuple, list)):
            obj.props[key] = type(old)(values)
        elif isinstance(old, int) and not isinstance(old, bool):
            obj.props[key] = int(round(values[0]))
        else:
            obj.props[key] = float(values[0])


# -- curves --------------------------------------------------------------------------------------
def curves(obj):
    """The object's channels (read only: change them through the functions here)."""
    return obj.props.get(KEY) or {}


def _editable(obj):
    """A private copy to change and store back (object copies share props values)."""
    return copy.deepcopy(curves(obj))


def _store(obj, data):
    data = {p: c for p, c in data.items() if any(c)}
    if data:
        obj.props[KEY] = data
    else:
        obj.props.pop(KEY, None)


def is_animated(obj):
    return bool(curves(obj))


def _slopes(keys):
    """Auto-clamped tangents (value per frame): flat at the ends and at extremes, otherwise the
    neighbours' secant limited Fritsch-Carlson style so a segment never overshoots its keys."""
    n = len(keys)
    m = [0.0] * n
    for i in range(1, n - 1):
        (f0, v0), (f1, v1), (f2, v2) = keys[i - 1][:2], keys[i][:2], keys[i + 1][:2]
        d0 = (v1 - v0) / max(f1 - f0, 1e-9)
        d1 = (v2 - v1) / max(f2 - f1, 1e-9)
        if d0 * d1 <= 0.0:
            continue
        s = (v2 - v0) / max(f2 - f0, 1e-9)
        m[i] = max(s, 3 * d0, 3 * d1) if s < 0 else min(s, 3 * d0, 3 * d1)   # |m| <= 3 |secant|
    return m


def _bounce_out(t):
    n, d = 7.5625, 2.75
    if t < 1 / d:
        return n * t * t
    if t < 2 / d:
        t -= 1.5 / d
        return n * t * t + 0.75
    if t < 2.5 / d:
        t -= 2.25 / d
        return n * t * t + 0.9375
    t -= 2.625 / d
    return n * t * t + 0.984375


EASINGS = {
    "EASE_IN": lambda t: t * t * t,
    "EASE_OUT": lambda t: 1 - (1 - t) ** 3,
    "EASE_IN_OUT": lambda t: 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2,
    "BACK": lambda t: 1 + 2.70158 * (t - 1) ** 3 + 1.70158 * (t - 1) ** 2,
    "BOUNCE": _bounce_out,
    "ELASTIC": lambda t: 0.0 if t <= 0 else 1.0 if t >= 1 else
    2 ** (-10 * t) * math.sin((t * 10 - 0.75) * (2 * math.pi / 3)) + 1,
}


def evaluate_keys(keys, frame):
    """Value of one component's sorted keys at a (fractional) frame."""
    if not keys:
        return None
    if frame <= keys[0][0]:
        return keys[0][1]
    if frame >= keys[-1][0]:
        return keys[-1][1]
    lo, hi = 0, len(keys) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if keys[mid][0] <= frame:
            lo = mid
        else:
            hi = mid
    f0, v0, interp = keys[lo][0], keys[lo][1], keys[lo][2] if len(keys[lo]) > 2 else "BEZIER"
    f1, v1 = keys[hi][0], keys[hi][1]
    h = f1 - f0
    t = (frame - f0) / h
    if interp == "CONSTANT":
        return v0
    if interp == "LINEAR":
        return v0 + (v1 - v0) * t
    ease = EASINGS.get(interp)
    if ease is not None:
        return v0 + (v1 - v0) * ease(t)
    m = _slopes(keys[max(0, lo - 1):hi + 2])
    i = 1 if lo > 0 else 0
    m0, m1 = m[i] * h, m[i + 1] * h
    t2, t3 = t * t, t * t * t
    return ((2 * t3 - 3 * t2 + 1) * v0 + (t3 - 2 * t2 + t) * m0
            + (-2 * t3 + 3 * t2) * v1 + (t3 - t2) * m1)


def modifiers(obj, path=None):
    """F-curve modifiers: all ({path: [...]}) or one channel's list (read only)."""
    mods = obj.props.get(MODS) or {}
    return mods if path is None else mods.get(path, [])


def _hash(i, seed):
    x = math.sin(i * 127.1 + seed * 311.7) * 43758.5453
    return (x - math.floor(x)) * 2 - 1


def noise1(x, seed=0, octaves=3):
    """Smooth fractal value noise in about [-1, 1]."""
    total, amp, norm = 0.0, 1.0, 0.0
    for o in range(octaves):
        i = math.floor(x)
        f = x - i
        u = f * f * (3 - 2 * f)
        a, b = _hash(i, seed + 17 * o), _hash(i + 1, seed + 17 * o)
        total += amp * (a + (b - a) * u)
        norm += amp
        amp *= 0.5
        x *= 2.03
    return total / norm


def _apply_modifiers(mods, i, keys, frame, value_at):
    for m in mods:
        if m.get("type") == "CYCLES" and m.get("index", -1) in (-1, i) and keys and len(keys) > 1:
            f0, f1 = keys[0][0], keys[-1][0]
            if f1 > f0 and not f0 <= frame <= f1:
                frame = f0 + (frame - f0) % (f1 - f0)
    v = value_at(frame)
    for m in mods:
        if m.get("type") != "NOISE" or m.get("index", -1) not in (-1, i):
            continue
        fs, fe = m.get("frame_start"), m.get("frame_end")
        if (fs is not None and frame < fs) or (fe is not None and frame > fe):
            continue
        fade = 1.0
        blend = float(m.get("blend", 6.0))
        if fs is not None and blend > 0:
            fade = min(fade, (frame - fs) / blend)
        if fe is not None and blend > 0:
            fade = min(fade, (fe - frame) / blend)
        scale = max(1e-3, float(m.get("scale", 12.0)))
        v += float(m.get("strength", 1.0)) * max(0.0, min(1.0, fade)) * noise1(
            frame / scale + float(m.get("phase", 0.0)), int(m.get("seed", 0)) * 13 + i * 101, int(m.get("octaves", 3)))
    return v


def evaluate_path(obj, path, frame):
    """A channel's animated value at `frame` (unanimated components keep the current value), or
    None when the channel has no keys. F-curve modifiers apply on top."""
    comps = curves(obj).get(path)
    if not comps or not any(comps):
        return None
    current = get_value(obj, path)
    mods = modifiers(obj, path)
    out = []
    for i, cur in enumerate(current):
        keys = comps[i] if i < len(comps) else None
        if mods and keys:
            out.append(_apply_modifiers(mods, i, keys, frame, lambda f, k=keys: evaluate_keys(k, f)))
        else:
            out.append(evaluate_keys(keys, frame) if keys else cur)
    return out


def evaluate(obj, frame):
    """Set the object's animated channels to their values at `frame`. Returns True if any."""
    data = curves(obj)
    for path in data:
        v = evaluate_path(obj, path, frame)
        if v is not None:
            try:
                set_value(obj, path, v)
            except (ValueError, TypeError):
                pass
    return bool(data)


# Other things that move objects over time (rigid body caches, sim/rigid.py): objects with
# ``evaluate(scene, frame)`` (called after the keyframes) and ``moves(scene)`` (anything to do).
EVALUATORS = []


def evaluate_scene(scene, frame):
    from . import busy
    with busy.task(f"Simulating to frame {frame:g}"):
        for obj in scene.objects:
            if is_animated(obj):
                evaluate(obj, frame)
        for ev in EVALUATORS:
            ev.evaluate(scene, frame)


def scene_moves(scene):
    """Does anything in the scene change over time (keyframes or a simulation cache)?"""
    return any(is_animated(o) for o in scene.objects) or any(ev.moves(scene) for ev in EVALUATORS)


# Things that change an object's transform after its keys (constraints, core/camera_tools.py):
# objects with ``applies(obj)`` and ``transform(obj, frame, loc, rot, scale) -> (loc, rot, scale)``.
MATRIX_HOOKS = []


def moves(obj):
    """Does the object's transform change over time (keys or a constraint)?"""
    return is_animated(obj) or any(h.applies(obj) for h in MATRIX_HOOKS)


def matrix_at(obj, frame):
    """World matrix at a (sub-)frame, without changing the object (constraints included)."""
    loc, rot, scale = (evaluate_path(obj, p, frame) for p in TRANSFORMS)
    loc = Vec3(*loc) if loc else obj.location
    rot = Vec3(*rot) if rot else obj.rotation
    scale = Vec3(*scale) if scale else obj.scale
    for h in MATRIX_HOOKS:
        if h.applies(obj):
            loc, rot, scale = h.transform(obj, frame, loc, rot, scale)
    return Mat4.compose(loc, rot, scale)


def modifier_offset(obj, path, frame):
    """What a channel's modifiers add at a frame (per component; zeros without modifiers)."""
    comps = curves(obj).get(path)
    mods = modifiers(obj, path)
    if not comps or not mods:
        return None
    out = []
    for i, keys in enumerate(comps):
        if not keys:
            out.append(0.0)
            continue
        base = evaluate_keys(keys, frame)
        out.append(_apply_modifiers(mods, i, keys, frame, lambda f, k=keys: evaluate_keys(k, f)) - base)
    return out


def snapshot(scene):
    """Animated channels' current values, to put back with ``restore`` (sub-frame evaluation for
    motion blur must not lose edits that are not keyed yet)."""
    return [(o, p, get_value(o, p)) for o in scene.objects for p in curves(o) if _has_value(o, p)]


def restore(snap):
    for obj, path, value in snap:
        set_value(obj, path, value)


def _has_value(obj, path):
    try:
        get_value(obj, path)
        return True
    except ValueError:
        return False


# -- editing -------------------------------------------------------------------------------------
def _check_interp(interpolation):
    interpolation = (interpolation or "BEZIER").upper()
    if interpolation not in INTERPOLATIONS:
        raise ValueError(f"interpolation must be one of {', '.join(INTERPOLATIONS)}")
    return interpolation


def insert(obj, path, frame, value=None, interpolation=None, index=-1):
    """Key a channel at `frame` with `value` (default: its current value). `index` keys one
    component only. Replaces a key already on that frame (keeping its interpolation unless one is
    given)."""
    current = get_value(obj, path)
    if value is None:
        value = current
    elif not isinstance(value, (list, tuple, Vec3)):
        value = [float(value)] * len(current) if index < 0 else [float(value)]
    value = [float(v) for v in value]
    frame = float(frame)
    data = _editable(obj)
    comps = data.setdefault(path, [])
    while len(comps) < len(current):
        comps.append([])
    targets = range(len(current)) if index < 0 else [index]
    if index >= len(current):
        raise ValueError(f"{path} has {len(current)} components")
    stepped = path == "visible"
    for n, i in enumerate(targets):
        v = value[n] if index >= 0 else (value[i] if i < len(value) else current[i])
        keys = comps[i]
        existing = next((k for k in keys if abs(k[0] - frame) < 1e-6), None)
        interp = "CONSTANT" if stepped else (
            _check_interp(interpolation) if interpolation or existing is None else existing[2])
        if existing is not None:
            existing[1], existing[2] = v, interp
        else:
            keys.append([frame, v, interp])
            keys.sort(key=lambda k: k[0])
    _store(obj, data)


def delete(obj, path, frame):
    """Remove the channel's keys on `frame`. Returns how many were removed."""
    data = _editable(obj)
    removed = 0
    for keys in data.get(path, []):
        before = len(keys)
        keys[:] = [k for k in keys if abs(k[0] - float(frame)) > 1e-6]
        removed += before - len(keys)
    _store(obj, data)
    return removed


def clear(obj, path=None):
    """Remove the keys (and the F-curve modifiers) of one channel or of all."""
    data = _editable(obj)
    if path is None:
        data = {}
    else:
        data.pop(path, None)
    _store(obj, data)
    if obj.props.get(MODS):
        remove_modifiers(obj, path)


def set_interpolation(obj, interpolation, path=None, frames=None):
    interpolation = _check_interp(interpolation)
    data = _editable(obj)
    for p, comps in data.items():
        if (path is None or p == path) and p != "visible":
            for keys in comps:
                for k in keys:
                    if frames is None or any(abs(k[0] - f) < 1e-6 for f in frames):
                        k[2] = interpolation
    _store(obj, data)


def move_keys(obj, keys, dframe=0.0, dvalue=0.0, snap=True):
    """Move keys [(path, component, frame)] by dframe frames and dvalue; keys landing on another
    key's frame replace it. Returns the moved keys' new (path, component, frame)."""
    data = _editable(obj)
    moved = []
    for path, i, frame in keys:
        comps = data.get(path)
        if not comps or i >= len(comps):
            continue
        k = next((k for k in comps[i] if abs(k[0] - frame) < 1e-6), None)
        if k is None:
            continue
        nf = k[0] + float(dframe)
        if snap:
            nf = float(round(nf))
        moved.append((path, i, k, nf))
    for path, i, k, nf in moved:
        comps = data[path][i]
        comps[:] = [o for o in comps if o is k or abs(o[0] - nf) > 1e-6 or any(o is m[2] for m in moved)]
        k[0] = nf
        k[1] += float(dvalue) if path != "visible" else 0.0
        comps.sort(key=lambda q: q[0])
    _store(obj, data)
    return [(path, i, nf) for path, i, _, nf in moved]


def set_key(obj, path, index, frame, new_frame=None, value=None, interpolation=None):
    """Change one key of a component: its frame, value and / or interpolation."""
    data = _editable(obj)
    comps = data.get(path)
    if not comps or index >= len(comps):
        raise ValueError(f"{path}[{index}] has no keys")
    k = next((k for k in comps[index] if abs(k[0] - float(frame)) < 1e-6), None)
    if k is None:
        raise ValueError(f"{path}[{index}] has no key on frame {frame}")
    if new_frame is not None:
        nf = float(new_frame)
        comps[index][:] = [o for o in comps[index] if o is k or abs(o[0] - nf) > 1e-6]
        k[0] = nf
        comps[index].sort(key=lambda q: q[0])
    if value is not None:
        k[1] = float(value)
    if interpolation is not None:
        k[2] = _check_interp(interpolation)
    _store(obj, data)
    return list(k)


def add_modifier(obj, path, type, **settings):
    """Add an F-curve modifier to a channel; returns its index in the channel's list."""
    type = str(type).upper()
    if type not in MODIFIER_TYPES:
        raise ValueError(f"modifier type: {', '.join(MODIFIER_TYPES)}")
    mods = copy.deepcopy(obj.props.get(MODS) or {})
    entry = {"type": type, "index": int(settings.pop("index", -1))}
    entry.update({k: v for k, v in settings.items() if v is not None})
    mods.setdefault(path, []).append(entry)
    obj.props[MODS] = mods
    return len(mods[path]) - 1


def remove_modifiers(obj, path=None, type=None):
    """Remove a channel's modifiers (all channels without a path; only `type` when given)."""
    mods = copy.deepcopy(obj.props.get(MODS) or {})
    removed = 0
    for p in list(mods):
        if path is None or p == path:
            keep = [m for m in mods[p] if type is not None and m.get("type") != str(type).upper()]
            removed += len(mods[p]) - len(keep)
            if keep:
                mods[p] = keep
            else:
                del mods[p]
    if mods:
        obj.props[MODS] = mods
    else:
        obj.props.pop(MODS, None)
    return removed


def frames(obj, path=None):
    """Sorted frames that hold a key (any channel, or one)."""
    out = set()
    for p, comps in curves(obj).items():
        if path is None or p == path:
            for keys in comps:
                out.update(k[0] for k in keys)
    return sorted(out)


def shift(obj, offset):
    """Move every key by `offset` frames."""
    data = _editable(obj)
    for comps in data.values():
        for keys in comps:
            for k in keys:
                k[0] += float(offset)
    _store(obj, data)

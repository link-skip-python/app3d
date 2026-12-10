"""Keyframe animation: F-curves on object channels, evaluated when the frame changes.

An object's animation is plain data in ``obj.props["animation"]`` (so undo, files and copies carry
it like any other prop)::

    {"location": [[[frame, value, interpolation], ...],   # x
                  [...],                                   # y
                  [...]],                                  # z
     "props.power": [[[1, 1000.0, "BEZIER"], [24, 50.0, "BEZIER"]]]}

Channel paths: ``location`` / ``rotation`` (Euler degrees) / ``scale`` (3 components each),
``visible`` (stepped), ``props.<key>`` for numbers or colour tuples (light power, camera lens...)
and, on humans, ``pose.<bone>`` (the bone's Euler rotation, core/humanoid.py).
A key's interpolation covers the segment to the next key: BEZIER (auto-clamped handles, never
overshooting between keys), LINEAR or CONSTANT. Before the first and after the last key the curve
holds its end value.

Frames are floats: motion blur samples sub-frames with ``matrix_at`` / ``evaluate_scene``.
"""

import copy

from .mathutils import Mat4, Vec3

KEY = "animation"
INTERPOLATIONS = ("BEZIER", "LINEAR", "CONSTANT")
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
    if path.startswith("props."):
        key = path[6:]
        if key not in obj.props:
            raise ValueError(f"{obj.name} has no property {key!r}")
        v = obj.props[key]
        if isinstance(v, bool) or not isinstance(v, (int, float, tuple, list, Vec3)):
            raise ValueError(f"{obj.name}.{key} is not a number or a colour; it cannot be animated")
        return [float(x) for x in v] if isinstance(v, (tuple, list, Vec3)) else [float(v)]
    raise ValueError(f"Unknown channel {path!r}: location, rotation, scale, visible, props.<name> or "
                     "pose.<bone> (humans)")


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
    m = _slopes(keys[max(0, lo - 1):hi + 2])
    i = 1 if lo > 0 else 0
    m0, m1 = m[i] * h, m[i + 1] * h
    t2, t3 = t * t, t * t * t
    return ((2 * t3 - 3 * t2 + 1) * v0 + (t3 - 2 * t2 + t) * m0
            + (-2 * t3 + 3 * t2) * v1 + (t3 - t2) * m1)


def evaluate_path(obj, path, frame):
    """A channel's animated value at `frame` (unanimated components keep the current value), or
    None when the channel has no keys."""
    comps = curves(obj).get(path)
    if not comps or not any(comps):
        return None
    current = get_value(obj, path)
    out = []
    for i, cur in enumerate(current):
        keys = comps[i] if i < len(comps) else None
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
    for obj in scene.objects:
        if is_animated(obj):
            evaluate(obj, frame)
    for ev in EVALUATORS:
        ev.evaluate(scene, frame)


def scene_moves(scene):
    """Does anything in the scene change over time (keyframes or a simulation cache)?"""
    return any(is_animated(o) for o in scene.objects) or any(ev.moves(scene) for ev in EVALUATORS)


def matrix_at(obj, frame):
    """World matrix at a (sub-)frame, without changing the object."""
    loc, rot, scale = (evaluate_path(obj, p, frame) for p in TRANSFORMS)
    return Mat4.compose(Vec3(*loc) if loc else obj.location, Vec3(*rot) if rot else obj.rotation,
                        Vec3(*scale) if scale else obj.scale)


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
    data = _editable(obj)
    if path is None:
        data = {}
    else:
        data.pop(path, None)
    _store(obj, data)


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

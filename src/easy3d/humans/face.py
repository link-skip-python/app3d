"""Facial expressions from the Rocketbox blend shapes.

Every Rocketbox avatar comes with a ``_facial.fbx``: the same mesh with 175 blend shapes. We use the
52 ARKit ones (``browInnerUp``, ``eyeBlinkLeft``, ``jawOpen``, ``mouthSmileLeft``...) and the 15
visemes (``viseme_aa``, ``viseme_PP``...). A HUMAN's ``props["face"]`` maps shape -> weight (0..1);
``face.<shape>`` channels are keyable (core/anim.py), so faces animate and lip-sync.

Shapes are added after skinning (a skin hook, core/humanoid.py), turned with the head, so they
cost nothing until used and never rebuild the rig. The base bodies' shapes ship with Easy3D
(``assets/humans/base/<name>_face.json.gz``); other avatars read their facial FBX once fetched
(``rocketbox.fetch(name, facial=True)``).
"""

import gzip
import json
import os

from ..core import humanoid as H

ARKIT = ["browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight", "cheekPuff",
         "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft", "eyeBlinkRight", "eyeLookDownLeft",
         "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
         "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight", "eyeWideLeft", "eyeWideRight",
         "jawForward", "jawLeft", "jawOpen", "jawRight", "mouthClose", "mouthDimpleLeft", "mouthDimpleRight",
         "mouthFrownLeft", "mouthFrownRight", "mouthFunnel", "mouthLeft", "mouthLowerDownLeft",
         "mouthLowerDownRight", "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight", "mouthRollLower",
         "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper", "mouthSmileLeft", "mouthSmileRight",
         "mouthStretchLeft", "mouthStretchRight", "mouthUpperUpLeft", "mouthUpperUpRight", "noseSneerLeft",
         "noseSneerRight", "tongueOut"]
VISEMES = ["sil", "PP", "FF", "TH", "DD", "kk", "CH", "SS", "nn", "RR", "aa", "E", "I", "O", "U"]
NAMES = ARKIT + [f"viseme_{v}" for v in VISEMES]

# ready-made expressions: shape weights
EXPRESSIONS = {
    "neutral": {},
    "smile": {"mouthSmileLeft": 1.0, "mouthSmileRight": 1.0, "cheekSquintLeft": 0.45, "cheekSquintRight": 0.45,
              "eyeSquintLeft": 0.2, "eyeSquintRight": 0.2},
    "laugh": {"mouthSmileLeft": 1.0, "mouthSmileRight": 1.0, "jawOpen": 0.45, "cheekSquintLeft": 0.6,
              "cheekSquintRight": 0.6, "eyeSquintLeft": 0.5, "eyeSquintRight": 0.5},
    "surprise": {"browInnerUp": 0.9, "browOuterUpLeft": 0.8, "browOuterUpRight": 0.8, "eyeWideLeft": 0.8,
                 "eyeWideRight": 0.8, "jawOpen": 0.4, "mouthFunnel": 0.2},
    "angry": {"browDownLeft": 0.9, "browDownRight": 0.9, "eyeSquintLeft": 0.4, "eyeSquintRight": 0.4,
              "noseSneerLeft": 0.5, "noseSneerRight": 0.5, "mouthPressLeft": 0.5, "mouthPressRight": 0.5},
    "sad": {"browInnerUp": 0.8, "mouthFrownLeft": 0.8, "mouthFrownRight": 0.8, "mouthShrugLower": 0.4,
            "eyeLookDownLeft": 0.3, "eyeLookDownRight": 0.3},
    "disgust": {"noseSneerLeft": 0.9, "noseSneerRight": 0.9, "mouthUpperUpLeft": 0.7, "mouthUpperUpRight": 0.7,
                "browDownLeft": 0.4, "browDownRight": 0.4},
    "fear": {"browInnerUp": 1.0, "eyeWideLeft": 1.0, "eyeWideRight": 1.0, "mouthStretchLeft": 0.6,
             "mouthStretchRight": 0.6, "jawOpen": 0.2},
    "blink": {"eyeBlinkLeft": 1.0, "eyeBlinkRight": 1.0},
    "wink": {"eyeBlinkLeft": 1.0, "mouthSmileLeft": 0.5, "cheekSquintLeft": 0.4},
    "kiss": {"mouthPucker": 1.0, "mouthFunnel": 0.3},
    "shout": {"jawOpen": 0.9, "mouthStretchLeft": 0.5, "mouthStretchRight": 0.5, "browDownLeft": 0.6,
              "browDownRight": 0.6, "mouthUpperUpLeft": 0.4, "mouthUpperUpRight": 0.4},
    "tongue": {"jawOpen": 0.4, "tongueOut": 1.0},
}

SHIPPED = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "humans", "base"))


def our_name(label):
    """'blendShape1.AK_25_JawOpen' -> 'jawOpen'; 'blendShape1.AA_VI_10_aa' -> 'viseme_aa'; else None."""
    tail = label.rsplit(".", 1)[-1]
    parts = tail.split("_")
    if tail.startswith("AK_") and len(parts) >= 3:
        n = parts[2]
        n = n[0].lower() + n[1:]
        return n if n in ARKIT else None
    if tail.startswith("AA_VI_") and len(parts) >= 4:
        return {v.lower(): f"viseme_{v}" for v in VISEMES}.get(parts[3].lower())
    return None


def extract(path):
    """{shape: [(vertex, dx, dy, dz)]} in metres, Z up, from a facial FBX (deltas of the mesh the body
    is made from: humans/body.py places vertices the same way)."""
    from ..io import fbx
    from .body import _yup_to_zup
    sc = fbx.Scene(path)
    mesh = max((m for m in sc.meshes.values() if m.skin or m.shapes), key=lambda m: len(m.positions))
    m = mesh.model.geometry_matrix() if mesh.model is not None else None
    unit = sc.unit_scale / 100.0
    out = {}
    for label, deltas in mesh.shapes.items():
        name = our_name(label)
        if name is None:
            continue
        rows = []
        for vi, d in deltas.items():
            if max(abs(d[0]), abs(d[1]), abs(d[2])) < 0.005:   # under 0.05 mm: noise
                continue
            if m is not None:
                d = tuple(m[r][0] * d[0] + m[r][1] * d[1] + m[r][2] * d[2] for r in range(3))
            if sc.up_axis == 1:
                d = _yup_to_zup(d)
            rows.append((vi, round(d[0] * unit, 6), round(d[1] * unit, 6), round(d[2] * unit, 6)))
        out[name] = rows
    return out


def shipped_path(name):
    return os.path.join(SHIPPED, f"{name}_face.json.gz")


def write_shipped(name, path):
    """Store an avatar's shapes compactly beside the shipped base bodies."""
    data = extract(path)
    with gzip.open(shipped_path(name), "wt", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    return shipped_path(name)


_cache = {}


def shapes_for(name):
    """The shapes of an avatar's mesh ({} when it has none here)."""
    if name in _cache:
        return _cache[name]
    data = {}
    p = shipped_path(name)
    if os.path.isfile(p):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            data = {k: [tuple(r) for r in v] for k, v in json.load(f).items()}
    else:
        from . import rocketbox
        fp = os.path.join(rocketbox.folder(name), f"{name}_facial.fbx")
        if os.path.isfile(fp):
            data = extract(fp)
    _cache[name] = data
    return data


def has_face(obj):
    body = H.rig_of(obj).body
    return body is not None and bool(shapes_for(getattr(body, "source", body.name)))


# -- applying ----------------------------------------------------------------------------------------------
def _weights(obj):
    w = obj.props.get("face")
    return {k: float(v) for k, v in w.items() if abs(float(v)) > 1e-4} if w else {}


def _hook(obj, index, sp, posed, R, t):
    """Skin hook: add the face's shapes to one posed part, turned with the bones they ride on."""
    weights = _weights(obj)
    src = getattr(sp, "source", None)
    if not weights or src is None:
        return
    r = H.rig_of(obj)
    body = r.body
    shapes = shapes_for(getattr(body, "source", body.name))
    if not shapes:
        return
    inv = getattr(sp, "_inverse", None)
    if inv is None:
        inv = sp._inverse = {vi: j for j, vi in enumerate(src)}
    s = r.height / max(body.height, 1e-6)
    sx, sz = s * r.w, s
    nI = H.INFLUENCES
    for name, w in weights.items():
        for vi, dx, dy, dz in shapes.get(name, ()):
            j = inv.get(vi)
            if j is None:
                continue
            d = (dx * sx * w, dy * sx * w, dz * sz * w)
            ox = oy = oz = 0.0
            for k in range(nI):
                wk = sp.weights[nI * j + k]
                if wk <= 0:
                    continue
                m = R[sp.bones[nI * j + k]]
                ox += wk * (m[0][0] * d[0] + m[0][1] * d[1] + m[0][2] * d[2])
                oy += wk * (m[1][0] * d[0] + m[1][1] * d[1] + m[1][2] * d[2])
                oz += wk * (m[2][0] * d[0] + m[2][1] * d[1] + m[2][2] * d[2])
            posed[3 * j] += ox
            posed[3 * j + 1] += oy
            posed[3 * j + 2] += oz


def _key(obj):
    w = _weights(obj)
    return tuple(sorted((k, round(v, 4)) for k, v in w.items())) if w else None


if _hook not in H.SKIN_HOOKS:
    H.SKIN_HOOKS.append(_hook)
    H.SKIN_KEYS.append(_key)
H.FACE_NAMES[:] = NAMES
